# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Signed OAuth exchange fixtures across the gateway and real MCP worker."""

import asyncio
import time
from dataclasses import replace
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastmcp.utilities.tests import ASGIServer, run_asgi_lifespan
from test_hosted import AUTHORIZATION
from test_metadata_fields import field

from kaiten_mcp import server
from kaiten_mcp.hosted import gateway_client
from kaiten_mcp_gateway.__main__ import create_app
from kaiten_mcp_gateway.clerk import ClerkOAuth

ISSUER = "https://clerk.example.test"
BASE = "https://mcp.example.test"
API = BASE + "/api"
RESOURCE = BASE + "/mcp"
WORKER = "http://worker:8000/mcp"
METADATA = "/.well-known/oauth-protected-resource/mcp"


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def pilot(monkeypatch, key):
    oauth = ClerkOAuth(
        RESOURCE, ISSUER, API, frozenset({"codealta"}), "org_test", "broker", "test-secret"
    )
    monkeypatch.setattr(
        server, "settings", replace(server.settings, api_base_url=API, api_token="")
    )
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "mcp.example.test")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", BASE)

    def issue(typ="at+jwt", **changes):
        payload = {
            "sub": "caller",
            "org_id": "org_test",
            "iss": ISSUER,
            "exp": int(time.time()) + 240,
            "aud": [RESOURCE],
            "client_id": "codealta",
            "scope": "user:org:read",
        }
        return jwt.encode(
            payload | changes, key, algorithm="RS256", headers={"kid": "test", "typ": typ}
        )

    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True) | {"kid": "test"}
    source, issued, seen, behavior = {}, {}, [], {}

    async def core(req):
        assert req.url.host == "mcp.example.test"
        bearer = req.headers["authorization"].removeprefix("Bearer ")
        assert bearer not in source
        user = issued[bearer]
        seen.append((req.url.path, user))
        await asyncio.sleep(0)
        if req.url.path == "/api/authorization":
            return httpx.Response(200, json=AUTHORIZATION | {"subject": user})
        assert req.url.path == "/api/metadata-fields"
        return httpx.Response(200, json=[field(user, 0)])

    monkeypatch.setattr(
        server, "gateway_client", lambda: gateway_client(transport=httpx.MockTransport(core))
    )
    worker = server.hosted_http_app(writes=False)

    async def route(req):
        if req.url.host == "worker":
            assert req.headers["host"] == "mcp.example.test"
            assert not req.headers.get("cookie")
            assert not req.headers.get("x-auth-request-user")
            response = await httpx.ASGITransport(app=worker).handle_async_request(req)
            return response
        assert req.url.host == "clerk.example.test"
        if req.url.path == "/.well-known/jwks.json":
            return httpx.Response(200, json={"keys": [jwk]})
        assert req.url.path == "/oauth/token"
        data = parse_qs(req.content.decode())
        if data["grant_type"] == ["authorization_code"]:
            user = data["code"][0]
            token = issue(sub=user)
            source[token] = user
            return httpx.Response(200, json={"access_token": token, "token_type": "Bearer"})
        assert req.headers["authorization"].startswith("Basic ")
        assert data["resource"] == [API]
        assert data["organization_id"] == ["org_test"]
        original = data["subject_token"][0]
        user = source[original]
        if behavior.get("outage"):
            return httpx.Response(302, headers={"Location": "https://wrong.example.test"})
        token = issue(
            aud=API,
            sub=behavior.get("subject", user),
            act={"sub": "broker"},
            exp=int(time.time()) + 60,
        )
        if behavior.get("replay"):
            token = original
        issued[token] = user
        return httpx.Response(200, json={"access_token": token, "token_type": "Bearer"})

    transport = httpx.MockTransport(route)
    app = create_app(oauth, WORKER, gateway_client(transport=transport))
    return app, worker, transport, issue, source, seen, behavior


async def test_stateless_discovery_and_concurrent_reads(pilot):
    app, worker, transport, _, _, seen, _ = pilot
    async with run_asgi_lifespan(worker), run_asgi_lifespan(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=BASE
        ) as client:
            meta = await client.get(METADATA)
            assert meta.status_code == 200
            assert meta.headers["content-type"] == "application/json"
            assert meta.json()["resource"] == RESOURCE
            assert meta.json()["authorization_servers"] == [ISSUER]
            assert (await client.get(METADATA + "/")).status_code == 404
            missing = await client.post("/mcp")
            assert missing.status_code == 401
            assert f'resource_metadata="{BASE}{METADATA}"' in missing.headers["www-authenticate"]
        mcp = ASGIServer(url=RESOURCE, app=app, transport_type="http")

        async def read(user):
            async with httpx.AsyncClient(transport=transport) as provider:
                grant = await provider.post(
                    ISSUER + "/oauth/token", data={"grant_type": "authorization_code", "code": user}
                )
            async with mcp.client(
                headers={
                    "Authorization": "Bearer " + grant.json()["access_token"],
                    "Cookie": "discard",
                    "X-Auth-Request-User": "discard",
                }
            ) as client:
                assert "kaiten_save_customer" not in {
                    tool.name for tool in await client.list_tools()
                }
                for _ in range(2):
                    result = await client.call_tool("kaiten_get_metadata_fields", {})
                    assert result.structured_content["fields"][0]["key"] == user

        await asyncio.gather(read("viewer_one"), read("viewer_two"))
        assert sorted(user for path, user in seen if path == "/api/metadata-fields") == [
            "viewer_one",
            "viewer_one",
            "viewer_two",
            "viewer_two",
        ]


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "session",
        "expired",
        "wrong-audience",
        "wrong-issuer",
        "wrong-org",
        "unapproved",
        "opaque",
    ],
)
async def test_invalid_bearer_never_reaches_worker(pilot, kind):
    app, _, _, issue, _, seen, _ = pilot
    token = {
        "missing": "",
        "session": issue("JWT"),
        "expired": issue(exp=1),
        "wrong-audience": issue(aud=API),
        "wrong-issuer": issue(iss="https://other.example.test"),
        "wrong-org": issue(org_id="org_other"),
        "unapproved": issue(client_id="unknown"),
        "opaque": "opaque_test",
    }[kind]
    async with (
        run_asgi_lifespan(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client,
    ):
        result = await client.post(
            "/mcp", headers={"Authorization": "Bearer " + token} if token else {}
        )
    assert result.status_code == 401
    assert "resource_metadata" in result.headers["www-authenticate"]
    assert not seen


@pytest.mark.parametrize(
    ("failure", "value"), [("subject", "another"), ("outage", True), ("replay", True)]
)
async def test_invalid_exchange_is_not_forwarded(pilot, failure, value):
    app, _, _, issue, source, seen, behavior = pilot
    token = issue()
    source[token] = "caller"
    behavior[failure] = value
    async with (
        run_asgi_lifespan(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client,
    ):
        result = await client.post("/mcp", headers={"Authorization": "Bearer " + token})
    assert result.status_code == 503
    assert not seen
