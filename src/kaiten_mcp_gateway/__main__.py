# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""A separate Clerk OAuth edge in front of an unchanged hosted MCP worker."""

from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from kaiten_mcp.hosted import gateway_client

from .clerk import ClerkOAuth, OAuthDenied, OAuthUnavailable

MAX_BODY = 1024 * 1024
# Forward MCP protocol headers only. In particular, do not propagate a caller's
# cookies, identity headers, Host, or Authorization to the private worker.
REQUEST_HEADERS = {
    "accept",
    "content-type",
    "mcp-protocol-version",
    "mcp-session-id",
    "last-event-id",
    "origin",
}
RESPONSE_HEADERS = {
    "cache-control",
    "content-type",
    "mcp-session-id",
    "mcp-protocol-version",
    "retry-after",
}


def create_app(oauth: ClerkOAuth, worker: str, http: httpx.AsyncClient | None = None) -> Starlette:
    http = http if http is not None else gateway_client()
    host = urlsplit(oauth.resource).netloc
    origin = "https://" + host

    @asynccontextmanager
    async def lifespan(_):
        async with http:
            yield

    def reject(status: int, **headers: str) -> Response:
        return Response(status_code=status, headers={"Cache-Control": "no-store", **headers})

    def allowed(request: Request) -> bool:
        path = request.scope["path"]
        return (
            not request.scope.get("root_path")
            and not request.scope.get("query_string")
            and request.scope.get("raw_path", path.encode()) == path.encode()
            and request.headers.getlist("host") == [host]
            and request.headers.getlist("origin") in ([], [origin])
        )

    async def metadata(request: Request) -> Response:
        if not allowed(request):
            return reject(403)
        return JSONResponse(oauth.metadata(), headers={"Cache-Control": "no-store"})

    async def health(_: Request) -> Response:
        return Response(status_code=200)

    async def proxy(request: Request) -> Response:
        if not allowed(request):
            return reject(403)
        values = request.headers.getlist("authorization")
        token = (
            re.fullmatch(r"(?i:Bearer) ([A-Za-z0-9_.-]{1,16384})", values[0])
            if len(values) == 1
            else None
        )
        if not token:
            return reject(401, **{"WWW-Authenticate": oauth.challenge})
        try:
            delegated, _, _ = await oauth.delegate(http, token[1])
        except OAuthDenied:
            return reject(401, **{"WWW-Authenticate": oauth.challenge})
        except OAuthUnavailable:
            return reject(503)

        try:
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY:
                    return reject(413)
                body.extend(chunk)
            headers = {k: v for k, v in request.headers.items() if k in REQUEST_HEADERS}
            headers.update(
                {
                    "host": host,
                    "authorization": "Bearer " + delegated,
                    "accept-encoding": "identity",
                }
            )
            outbound = http.build_request(
                request.method,
                worker,
                headers=headers,
                content=bytes(body),
                timeout=httpx.Timeout(120, connect=5),
            )
            # Streamable HTTP may use SSE; do not buffer/reinterpret the worker response.
            upstream = await http.send(outbound, stream=True, follow_redirects=False)
        except httpx.HTTPError:
            return reject(503)

        if (
            upstream.is_redirect
            or upstream.headers.get("content-encoding", "identity").lower() != "identity"
        ):
            await upstream.aclose()
            return reject(503)
        if upstream.status_code == 401:
            # The incoming credential was valid; the worker rejected our delegation.
            await upstream.aclose()
            return reject(503)
        response_headers = {k: v for k, v in upstream.headers.items() if k in RESPONSE_HEADERS}
        response_headers["cache-control"] = "no-store"

        async def stream():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(stream(), upstream.status_code, response_headers)

    app = Starlette(
        routes=[
            Route(oauth.metadata_path, metadata),
            Route("/health", health),
            Route("/mcp", proxy, methods=["GET", "POST", "DELETE"]),
        ],
        lifespan=lifespan,
    )
    app.router.redirect_slashes = False
    return app


def main() -> None:
    # The private worker gets the public Host for its existing DNS-rebinding guard.
    # Never derive public endpoints from the incoming Host or forwarding headers.
    resource = os.getenv("MCP_GATEWAY_RESOURCE", "")
    worker = os.getenv("MCP_GATEWAY_WORKER", "")
    if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+/mcp", resource) or not re.fullmatch(
        r"http://[a-z0-9-]+(?:\.[a-z0-9-]+)*:8000/mcp", worker
    ):
        raise SystemExit("Configure a canonical HTTPS MCP resource and the private worker URL.")
    oauth = ClerkOAuth.from_env(resource.removesuffix("/mcp") + "/api")
    if oauth is None:
        raise SystemExit("Configure Clerk OAuth before starting the gateway.")
    app = create_app(oauth, worker)
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, proxy_headers=False)
