# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Hosted entry authentication through real ASGI with a mocked Kaiten gateway."""

import asyncio
from dataclasses import replace

import httpx
import pytest
from fastmcp import Client
from fastmcp.utilities.tests import ASGIServer, run_asgi_lifespan
from test_credentials import save
from test_tools import CUSTOMER

from kaiten_mcp import server
from kaiten_mcp.hosted import gateway_client

GATEWAY = "https://gateway.test/api"
INGRESS = "http://127.0.0.1"
PAT = "Bearer ksh_caller"
JWT = "Bearer header.payload.signature"
AUTHORIZATION = {
    "kind": "organization",
    "userId": "fca27e1d-2517-4dbd-9eef-f5556c45b11c",
    "organizationId": "33632218-1f4a-5f8c-86a8-b26c3ecc075c",
    "externalOrganizationId": "org_test",
    "subject": "caller",
    "scopes": [],
}


def hosted(monkeypatch, upstream):
    monkeypatch.setattr(
        server, "settings", replace(server.settings, api_base_url=GATEWAY, api_token="")
    )
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "127.0.0.1")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "https://mcp.test")
    monkeypatch.setattr(
        server, "gateway_client", lambda: gateway_client(transport=httpx.MockTransport(upstream))
    )
    return server.hosted_http_app(writes=True)


@pytest.mark.parametrize(
    ("method", "path", "headers", "status"),
    [
        ("POST", "/mcp?x=1", [], 401),
        ("GET", "/mcp", [], 401),
        ("DELETE", "/mcp", [], 401),
        ("OPTIONS", "/mcp", [], 401),
        ("POST", "/mcp", [("Authorization", PAT), ("Authorization", PAT)], 401),
        ("POST", "/mcp", [("Authorization", f"{PAT}, {JWT}")], 401),
        ("POST", "/mcp", [("Authorization", "Bearer public_sdk_key")], 401),
        ("POST", "/mcp", [("Cookie", "session=secret")], 401),
        ("POST", "/mcp", [("Host", "wrong.test"), ("Authorization", PAT)], 403),
        ("POST", "/mcp", [("Origin", "https://wrong.test"), ("Authorization", PAT)], 403),
        ("POST", "/mcp/", [("Authorization", PAT)], 404),
        ("POST", "/%6dcp", [("Authorization", PAT)], 404),
        ("POST", "/prefix/mcp", [("Authorization", PAT)], 404),
    ],
)
async def test_rejects_before_gateway_or_dispatch(monkeypatch, method, path, headers, status):
    def unexpected(_):
        pytest.fail("Invalid ingress request reached the gateway")

    app = hosted(monkeypatch, unexpected)
    async with (
        app.gateway,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=INGRESS) as client,
    ):
        response = await client.request(method, path, headers=headers)
    assert response.status_code == status
    assert response.headers.get("www-authenticate") == ("Bearer" if status == 401 else None)
    assert response.headers["cache-control"] == "no-store"
    assert "secret" not in response.text


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, b"private", 401),
        (403, b"private", 403),
        (302, b"private", 503),
        (204, b"", 503),
        (500, b"private", 503),
        (200, b"private", 503),
        (200, b"x" * (64 * 1024 + 1), 503),
        (200, {**AUTHORIZATION, "kind": "platform"}, 503),
        (200, {**AUTHORIZATION, "organizationId": AUTHORIZATION["userId"]}, 503),
        (200, {**AUTHORIZATION, "scopes": None}, 503),
        (200, {**AUTHORIZATION, "scopes": [123]}, 503),
        (None, None, 503),
    ],
)
@pytest.mark.parametrize("rpc", ["initialize", "tools/list", "notifications/initialized"])
async def test_gateway_denials_are_transport_errors(monkeypatch, status, body, expected, rpc):
    seen = []

    def upstream(req):
        seen.append((req.method, str(req.url)))
        assert req.headers["authorization"] == PAT
        assert req.headers["cache-control"] == "no-store"
        if status is None:
            raise httpx.ReadTimeout("private", request=req)
        kwargs = {"content": body} if isinstance(body, bytes) else {"json": body}
        return httpx.Response(status, headers={"Location": "https://wrong.test"}, **kwargs)

    app = hosted(monkeypatch, upstream)
    async with (
        app.gateway,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=INGRESS) as client,
    ):
        response = await client.post(
            "/mcp",
            headers={"Authorization": "bEaReR  ksh_caller", "Origin": "https://mcp.test"},
            json={"jsonrpc": "2.0", "id": 1, "method": rpc},
        )
    assert seen == [("GET", f"{GATEWAY}/authorization")]
    assert response.status_code == expected
    assert (
        response.text
        == {401: "Unauthorized", 403: "Forbidden", 503: "Service Unavailable"}[expected]
    )
    assert "location" not in response.headers


async def test_healthy_and_hosted_mcp_keep_request_bearers_separate(monkeypatch):
    checks = []
    tools = []
    retry = True
    revoked = set()

    async def upstream(req):
        nonlocal retry
        assert req.url.host == "gateway.test"
        assert "cookie" not in req.headers
        assert "x-kaiten-publishable-key" not in req.headers
        assert "x-user-id" not in req.headers
        auth = req.headers.get("authorization")
        if req.url.path == "/api/healthz":
            assert auth is None
            return httpx.Response(401)
        assert auth in (PAT, JWT)
        await asyncio.sleep(0)
        headers = {"Set-Cookie": "session=private; Path=/"}
        if req.url.path == "/api/authorization":
            checks.append(auth)
            if auth in revoked:
                return httpx.Response(403)
            return httpx.Response(200, json=AUTHORIZATION, headers=headers)
        tools.append(auth)
        if auth == PAT and req.method == "GET" and retry:
            retry = False
            return httpx.Response(503, headers={**headers, "Retry-After": "0"})
        return httpx.Response(200, json=CUSTOMER, headers=headers)

    app = hosted(monkeypatch, upstream)
    async with run_asgi_lifespan(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=INGRESS
        ) as client:
            health = await client.get("/health", headers={"Cookie": "session=inbound"})
            assert health.status_code == 200 and health.json()["api"]["reachable"]
        mcp = ASGIServer(url=f"{INGRESS}/mcp", app=app, transport_type="http")
        results = await asyncio.gather(
            *(
                save(
                    mcp, {"Authorization": auth, "Cookie": "session=inbound", "X-User-Id": "spoof"}
                )
                for auth in (PAT, JWT)
            )
        )
        revoked.add(PAT)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=INGRESS
        ) as client:
            denied = await client.post(
                "/mcp",
                headers={"Authorization": PAT},
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            )
            assert denied.status_code == 403
        assert not app.gateway.cookies
    assert all(not result.is_error for result in results)
    assert all(checks.count(auth) >= 2 for auth in (PAT, JWT))
    assert tools.count(PAT) > tools.count(JWT) >= 1
    assert set(tools) == {PAT, JWT}


@pytest.mark.parametrize(
    ("url", "token"),
    [
        (GATEWAY, "ksh_process"),
        ("http://gateway.test/api", ""),
        ("https://gateway.test/raw/api", ""),
        ("https://user:private@gateway.test/api", ""),
        (f"{GATEWAY}?secret=private", ""),
    ],
)
def test_hosted_startup_rejects_process_tokens_and_non_gateway_urls(monkeypatch, url, token):
    monkeypatch.setattr(
        server, "settings", replace(server.settings, api_base_url=url, api_token=token)
    )
    with pytest.raises(ValueError, match="Hosted HTTP requires") as error:
        server.hosted_http_app()
    assert "private" not in str(error.value)
    assert "ksh_process" not in str(error.value)


async def test_the_hosted_server_offers_every_tool_but_those_that_handle_a_secret(monkeypatch):
    async def upstream(req):
        assert req.url.path == "/api/authorization"
        return httpx.Response(200, json=AUTHORIZATION)

    app = hosted(monkeypatch, upstream)
    async with run_asgi_lifespan(app):
        mcp = ASGIServer(url=f"{INGRESS}/mcp", app=app, transport_type="http")
        async with mcp.client(headers={"Authorization": PAT}) as client:
            served = {t.name: t for t in await client.list_tools()}
            instructions, info = client.instructions, client.server_info
    async with Client(server.build(transport="stdio", writes=True)) as client:
        local = {t.name: t for t in await client.list_tools()}

    absent = {"kaiten_issue_token", "kaiten_configure_connector"}
    assert set(served) == set(local) - absent and len(served) == 44
    assert [n for n in served if served[n].description != local[n].description] == [
        "kaiten_save_webhook"
    ]
    told = instructions + "".join(t.description + str(t.input_schema) for t in served.values())
    assert not [name for name in absent if name in told]
    assert info.name == "Kaiten" and info.icons
