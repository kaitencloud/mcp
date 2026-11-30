# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Authenticate hosted MCP requests at the installation's public API gateway."""

from __future__ import annotations

import asyncio
import json
import re
from http.cookiejar import CookieJar, DefaultCookiePolicy
from uuid import UUID, uuid5

import httpx
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# Core api/pkg/externalid: UUIDv5(root, "organization"), then UUIDv5(namespace, external ID).
ORGANIZATION_NAMESPACE = UUID("56d5ed37-b36f-57d9-a243-528b92587a56")
AUTH_TIMEOUT = 5.0
MAX_AUTH_RESPONSE = 64 * 1024
# Shape check only; Envoy and Core verify the credential and its current organization membership.
BEARER = re.compile(
    rb"(?i:Bearer) +(ksh_[A-Za-z0-9_-]+|[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)


class _RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False


def gateway_client(*, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """Share connections, but never store upstream cookies or follow redirects."""
    return httpx.AsyncClient(
        cookies=CookieJar(policy=_RejectCookies()),
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    )


def _organization_response(body: bytes) -> bool:
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or data.get("kind") != "organization":
            return False
        subject = data.get("subject")
        external_id = data.get("externalOrganizationId")
        scopes = data.get("scopes")
        return (
            isinstance(subject, str)
            and bool(subject)
            and isinstance(external_id, str)
            and bool(external_id)
            and isinstance(scopes, list)
            and all(isinstance(scope, str) for scope in scopes)
            and UUID(data["userId"]).int != 0
            and UUID(data["organizationId"]) == uuid5(ORGANIZATION_NAMESPACE, external_id)
        )
    except (AttributeError, KeyError, RecursionError, TypeError, ValueError):
        return False


class HostedAuthorization:
    def __init__(
        self,
        app: ASGIApp,
        gateway: httpx.AsyncClient,
        base_url: str,
        *,
        allowed_hosts: list[str],
        allowed_origins: list[str],
    ) -> None:
        self.app = app
        self.gateway = gateway
        self.endpoint = f"{base_url}/authorization"
        self.hosts = {host.lower() for host in allowed_hosts}
        self.origins = set(allowed_origins)

    async def _authorize(self, token: bytes) -> int:
        try:
            async with (
                asyncio.timeout(AUTH_TIMEOUT),
                self.gateway.stream(
                    "GET",
                    self.endpoint,
                    headers={
                        "Authorization": f"Bearer {token.decode('ascii')}",
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                        "Cache-Control": "no-store",
                    },
                    follow_redirects=False,
                    timeout=AUTH_TIMEOUT,
                ) as response,
            ):
                if response.status_code in (401, 403):
                    return response.status_code
                encoding = response.headers.get("content-encoding", "identity").lower()
                if response.status_code != 200 or encoding != "identity":
                    return 503
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=MAX_AUTH_RESPONSE):
                    if len(body) + len(chunk) > MAX_AUTH_RESPONSE:
                        return 503
                    body.extend(chunk)
                return 200 if _organization_response(body) else 503
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL):
            return 503

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            async with self.gateway:
                await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return

        path = scope["path"]
        if scope.get("root_path") or scope.get("raw_path", path.encode()) != path.encode():
            status = 404
        elif path == "/health" and scope["method"] in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        elif path != "/mcp":
            # Never pass aliases or unknown routes to the router (including slash redirects).
            status = 404
        else:
            headers = [(name.lower(), value) for name, value in scope["headers"]]
            hosts = [value.decode("latin-1").lower() for name, value in headers if name == b"host"]
            origins = [value.decode("latin-1") for name, value in headers if name == b"origin"]
            if (
                len(hosts) != 1
                or hosts[0] not in self.hosts
                or (origins and (len(origins) != 1 or origins[0] not in self.origins))
            ):
                status = 403
            else:
                auth = [value for name, value in headers if name == b"authorization"]
                bearer = BEARER.fullmatch(auth[0]) if len(auth) == 1 else None
                status = await self._authorize(bearer[1]) if bearer else 401
                if status == 200:
                    clean = [(name, value) for name, value in headers if name != b"cookie"]
                    await self.app({**scope, "headers": clean}, receive, send)
                    return

        message = {
            401: "Unauthorized",
            403: "Forbidden",
            404: "Not Found",
            503: "Service Unavailable",
        }
        response_headers = {"Cache-Control": "no-store"}
        if status == 401:
            response_headers["WWW-Authenticate"] = "Bearer"
        await PlainTextResponse(message[status], status, headers=response_headers)(
            scope, receive, send
        )
