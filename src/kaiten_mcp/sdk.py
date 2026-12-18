# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Kaiten, reached through the official SDK.

The MCP server declares no API contract of its own: paths, request bodies,
models, enums and the enforcement arithmetic all come from ``kaitencloud``,
which is generated from Kaiten's OpenAPI document. Each transport shares an SDK
client whose credential callable is read before every request: HTTP reads the
caller's bearer token, while stdio reads the configured process token.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

import httpx
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_request
from kaitencloud import APIStatusError, AsyncKaitenClient, NotFoundError

from .config import settings

_client_override: AsyncKaitenClient | None = None


def caller_token() -> str:
    """HTTP uses only the caller's Bearer token, even without request context."""
    error = "No Kaiten credential: send 'Authorization: Bearer ksh_...' to the MCP server."
    try:
        request = get_http_request()
    except RuntimeError:
        raise ToolError(error) from None
    token = request.headers.get("authorization") or ""
    if not token.lower().startswith("bearer ") or len(token[7:].split()) != 1:
        raise ToolError(error)
    return token[7:].strip()


def stdio_token() -> str:
    """Only stdio uses KAITEN_API_TOKEN."""
    token = settings.api_token
    if token.lower().startswith("bearer "):
        token = token[7:]
    if not token.strip():
        raise ToolError("No Kaiten credential: set KAITEN_API_TOKEN for the stdio transport.")
    return token.strip()


_bound_client: ContextVar[Callable[[], AsyncKaitenClient] | None] = ContextVar(
    "bound_client", default=None
)


@functools.cache
def _client_for(token_source: Callable[[], str]) -> AsyncKaitenClient:
    return AsyncKaitenClient(
        token=token_source, base_url=settings.api_base_url, timeout=settings.timeout
    )


def hosted_client(base_url: str, gateway: httpx.AsyncClient) -> AsyncKaitenClient:
    return AsyncKaitenClient(
        token=caller_token, base_url=base_url, timeout=settings.timeout, http_client=gateway
    )


def _standalone_client(token_source: Callable[[], str]) -> AsyncKaitenClient:
    if _client_override is not None:
        return _client_override
    return _client_for(token_source)


def kaiten() -> AsyncKaitenClient:
    client = _bound_client.get()
    return client() if client is not None else _standalone_client(caller_token)


def use(client: AsyncKaitenClient | None) -> None:
    """Override the SDK client for tests; None also clears the cached clients."""
    global _client_override
    _client_override = client
    if client is None:
        _client_for.cache_clear()


async def get_or_none(call: Any) -> Any:
    """Await an SDK read, mapping 404 to None."""
    try:
        return await call
    except NotFoundError:
        return None


async def require(call: Any, what: str) -> Any:
    """Await an SDK read, mapping 404 to an error that tells the agent how to recover."""
    try:
        return await call
    except NotFoundError as e:
        raise ToolError(
            f"No {what} found ({e.detail}). Use kaiten_search to find the right slug."
        ) from e


# The SDK wraps every operation an application calls; the targeting authoring
# endpoints, AI control-plane endpoints and OFREP evaluation need a transport fallback.
# These go through the SDK's own transport (credential, retries, typed errors)
# and decode to plain JSON, until sdk-python grows methods for them.


async def call_unwrapped(
    method: str,
    path: str,
    body: Any = None,
    *,
    idempotent: bool | None = None,
    params: dict[str, Any] | None = None,
) -> Any:
    data, _ = await call_unwrapped_with_headers(
        method, path, body, idempotent=idempotent, params=params
    )
    return data


async def call_unwrapped_with_headers(
    method: str,
    path: str,
    body: Any = None,
    *,
    idempotent: bool | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[Any, Any]:
    """call_unwrapped, with request headers of its own and the response's headers back.

    The extra headers ride on a copy of the transport that shares its connection pool and its
    credential, so they apply to this one request only.
    """
    api = kaiten()._api
    if headers:
        api = api.copy(default_headers={**api.default_headers, **headers})
    response = await api.request(method, path, body=body, idempotent=idempotent, params=params)
    return api.decode(response), response.headers


# What an agent does next after a refusal Kaiten 26.12.0 answers from more than one operation, by the
# last segment of its code (<Operation>.<reason>). The tools that meet one routinely say it in their own
# answer; this is for the others: a grant, a price, an add-on, a voucher or an exception.
NEXT_STEP = {
    "EntitlementIsCombined": (
        "This entitlement is combined: its usage is the weighted sum of its sources', computed when read. "
        "It is never granted, reported, priced, boosted or given an exception, and has no usage history: "
        "do this on its sources instead (kaiten_get_catalog lists them under sources)."
    ),
    "UnsupportedLimitScope": (
        "This entitlement counts per resource, and a metered or overage price cannot meter it: an "
        "invoice has no line per resource. Meter an entitlement that counts per instance, or sell this "
        "one through the version's flat fee."
    ),
    "ResourceLimitReached": (
        "The instance already counts as many resources of this entitlement as Kaiten allows. Forget the "
        "counter of a resource that no longer exists with kaiten_delete(kind='entitlement_resource') to "
        "free a place."
    ),
    "ResourceKeyRequired": (
        "This entitlement counts per resource: pass resource=<key> to say which one the usage counts for."
    ),
    "ResourceKeyNotAllowed": "This entitlement counts per instance: leave resource out.",
    "NotPerResource": "This entitlement counts per instance: it has no resources.",
    "CellsToDecide": (
        "The License matrix marks these entitlements 'to decide' on the draft; kaiten_get_catalog(plan=...) "
        "shows them with their notes. Grant each with kaiten_save_license, which clears its mark, or have the "
        "mark lifted in the console (no tool writes marks); then publish again."
    ),
}


def describe(e: APIStatusError) -> str:
    message = f"Kaiten API {e.status_code} {e.code or ''}: {e.detail or e.title or ''}".replace(
        "  ", " "
    )
    if e.error_id:  # the only handle on what a 5xx withheld
        message += f" (errorId: {e.error_id})"
    for err in e.errors or []:
        where = getattr(err, "location", None) or ""
        message += f"\n  - {where}: {getattr(err, 'message', err)}"
    hint = NEXT_STEP.get((e.code or "").rpartition(".")[2])
    if hint:
        message += f"\n{hint}"
    return message


def answering(
    tool: Callable[..., Awaitable[Any]], client: Callable[[], AsyncKaitenClient]
) -> Callable[..., Awaitable[Any]]:
    """A tool whose refusals from Kaiten leave it as its own errors, shaped by describe().

    FastMCP takes any other exception out of a tool for a crash: it logs its traceback, and hands
    the agent a wrapper of its own ("Error calling tool ..."), before any middleware runs. A refusal
    is an answer: as a ToolError, it is logged on one line, and the agent reads its code, its detail
    and each field at fault. Any other exception stays FastMCP's, logged with its traceback.
    """

    @functools.wraps(tool)
    async def run(*args: Any, **kwargs: Any) -> Any:
        binding = _bound_client.set(client)
        try:
            return await tool(*args, **kwargs)
        except APIStatusError as e:
            raise ToolError(describe(e)) from e
        finally:
            _bound_client.reset(binding)

    return run


class Tools:
    """The server as the tool modules see it: what they use of it, tool(), with every tool answering."""

    def __init__(
        self,
        mcp: FastMCP,
        token_source: Callable[[], str],
        client: AsyncKaitenClient | None = None,
    ) -> None:
        self.mcp = mcp
        self.client = (
            (lambda: client)
            if client is not None
            else functools.partial(_standalone_client, token_source)
        )

    def tool(
        self, *, title: str, annotations: dict[str, Any], **settings: Any
    ) -> Callable[[Callable[..., Awaitable[Any]]], Any]:
        # The title is in the annotations too, where clients of older MCP revisions read it.
        register = self.mcp.tool(
            title=title, annotations={**annotations, "title": title}, **settings
        )
        return lambda tool: register(answering(tool, self.client))
