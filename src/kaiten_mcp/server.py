# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""The Kaiten MCP server: intent-level tools over Kaiten's API."""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version
from typing import Literal

import httpx
from fastmcp import FastMCP
from mcp.types import Icon
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import settings
from .hosted import HostedAuthorization, gateway_client
from .sdk import Tools, caller_token, hosted_client, stdio_token
from .tools import register_all

try:
    VERSION = version("kaitencloud-mcp")
except PackageNotFoundError:  # running from a source tree
    VERSION = "0.0.0"

INSTRUCTIONS = """\
Kaiten is the control plane of a B2B SaaS vendor: what each customer bought, what they may use, how much
they used, and where it runs. Everything belongs to one organization (the vendor), and is named by slug.

The model, top down:
- Customer: a client of the vendor. It runs one or more Instances (a deployment of the product for it).
- Instance: sits on one exact License version, optionally in a Deployment Zone, with a license term
  (start/end), an operational status and a commercial lifecycle stage.
- Plan = license family (e.g. 'premium'). Its versions are Licenses (e.g. 'premium-v3'), each DRAFT,
  PUBLISHED or ARCHIVED. A plan serves its default version, else its highest published one.
- A License grants Entitlements: BOOLEAN features, NUMBER quotas (and AI credits) metered by usage
  reports, and CONFIG values. A NUMBER grant is unlimited (-1), a hard limit, or soft with an overage %.
- Two kinds of NUMBER entitlement are chosen at creation, for good. Per resource (limit_scope RESOURCE): one
  counter per project, site or workspace of an instance, each against the same limit; usage is reported and
  read with resource=<your key>. Combined (sources): one figure, the weighted sum of other entitlements' usage,
  shown only: never granted, reported, priced or enforced; act on its sources.
- A DRAFT License version may have cells (an entitlement of the version) marked 'to decide' in the console's
  License matrix, and notes on its cells: kaiten_get_catalog(plan=...) shows them (notes=true for the notes).
  It is not published while a cell is to decide; granting the entitlement clears the mark. Only the console
  writes notes and marks.
- What an Instance may use is its effective value: its License's grant with its add-ons, voucher boosts and
  entitlement exception applied. Usage is read against it; kaiten_get_catalog shows the License's grants alone.
- Feature flags are evaluated through OpenFeature, with CEL targeting rules reading the customer's
  license and entitlements, and the instance, customer and zone (under __kaiten).
- Deployment zones run immutable Releases, each a set of versioned Components.
- Where billing is on, a License version carries prices; an Instance has at most one subscription, pinned to
  a flat fee, and an invoice is composed at each boundary of it. Add-ons and vouchers sit on top of the
  License. kaiten_get_billing says whether billing is on, and is the first call for it.
- Kaiten publishes an event for each change (INSTANCE_CREATED, com.kaiten.instance.v1.created). Kaiten Cloud
  delivers the ones a webhook names to its URL; a self-hosted Kaiten publishes them to its event stream.

How to work:
- Start with kaiten_overview, find things with kaiten_search, and read with the kaiten_get_* tools.
- Writes merge: only what you pass changes. Every write answers with status created / updated /
  unchanged / rejected / deleted and exactly what changed; 'unchanged' means nothing was written.
- Look before you change something shared: kaiten_get_catalog(plan=...) shows the instances on each
  license version, and kaiten_delete without confirm previews what a deletion touches.
- Prefer a new license version (kaiten_save_license new_version_of=...) to editing a published version
  in place: editing changes every instance on it immediately.
- A usage report is safe to repeat only with the same idempotency_key; without one, never repeat a report
  that answered.
"""


AI_INSTRUCTIONS = """\
AI tools require an explicit local opt-in, not authorization: the server's AIUsage.Disabled denial is authoritative.
AI reserve/commit uses the same transaction_id and identical phase/body for retries, without Idempotency-Key.
Models are organization-owned identities, not provider integrations. Conversion rules belong to exact license
versions; copied numeric grants do not copy rules. Inspect/configure them explicitly.
A reserve holds and a commit charges a customer's credits: kaiten_report_ai_usage, kaiten_refund_ai_inference and
kaiten_archive_ai_rule only preview until confirm=true. Never reserve to test a price: kaiten_get_ai_rate_card says
which rule would apply, kaiten_explain_ai_charge explains a charge from its own record, and
kaiten_list_ai_inferences(unpriced=true) finds the usage no rule priced.
"""


ICONS = [
    Icon(src="https://kaiten.sh/icon-512.png", mimeType="image/png", sizes=["512x512"]),
    Icon(src="https://kaiten.sh/icon.svg", mimeType="image/svg+xml", sizes=["any"]),
]


def build(
    *,
    transport: Literal["http", "stdio"] = "http",
    writes: bool | None = None,
    ai_enabled: bool | None = None,
    hide_ai_entitlements: bool = False,
    hosted: bool = False,
    _gateway: httpx.AsyncClient | None = None,
) -> FastMCP:
    """Build with caller credentials by default; only explicit stdio uses the env token.

    hosted builds the server Kaiten runs for its users, which handles no secret (see register_all).
    """
    enabled = (settings.enable_ai if ai_enabled is None else ai_enabled) is True
    mcp = FastMCP(
        "Kaiten",
        instructions=(
            INSTRUCTIONS.replace(" (and AI credits)", "") if hide_ai_entitlements else INSTRUCTIONS
        )
        + (AI_INSTRUCTIONS if enabled else ""),
        version=VERSION,
        website_url="https://kaiten.sh",
        icons=ICONS,
    )
    base_url = settings.api_base_url
    sdk_client = hosted_client(base_url, _gateway) if _gateway is not None else None
    register_all(
        Tools(mcp, stdio_token if transport == "stdio" else caller_token, sdk_client),
        writes=not settings.read_only if writes is None else writes,
        ai_enabled=enabled,
        hide_ai_entitlements=hide_ai_entitlements,
        hosted=hosted,
    )

    @mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health(_: Request) -> JSONResponse:
        try:
            url = f"{base_url}/healthz"
            if _gateway is None:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r = await client.get(url)
            else:
                r = await _gateway.get(url, timeout=5.0)
            # A Community Edition gateway serves /healthz to anyone; Kaiten Cloud's asks for a
            # token and answers 401. Either way, Kaiten answered at that address.
            api = {"reachable": r.status_code in (200, 401), "status": r.status_code}
        except httpx.HTTPError as e:
            api = {"reachable": False, "error": str(e)}
        return JSONResponse(
            {
                "status": "ok" if api["reachable"] else "degraded",
                "version": VERSION,
                "read_only": settings.read_only,
                "api": {"url": base_url, **api},
            }
        )

    return mcp


def _allowlist(name: str) -> list[str]:
    return [value for value in os.getenv(name, "").split(",") if value.strip()]


def _http_allowlists() -> tuple[list[str], list[str]]:
    return _allowlist("MCP_ALLOWED_HOSTS"), _allowlist("MCP_ALLOWED_ORIGINS")


def http_app(mcp: FastMCP):
    """Stateless Streamable HTTP, with no process-token fallback for API calls.

    Discovery is public; the SDK requires a caller Bearer token for upstream calls,
    and Kaiten validates it. Host/Origin protection is not caller authentication.
    """
    return _http_app(mcp, *_http_allowlists())


def _http_app(mcp: FastMCP, allowed_hosts: list[str], allowed_origins: list[str]):
    return mcp.http_app(
        path="/mcp",
        stateless_http=True,
        host_origin_protection="auto",
        allowed_hosts=allowed_hosts or None,
        allowed_origins=allowed_origins or None,
    )


def hosted_http_app(*, writes: bool | None = None) -> HostedAuthorization:
    base_url = settings.hosted_gateway()
    hosts, origins = ([value.strip() for value in values] for values in _http_allowlists())
    if not hosts or any("*" in value for value in hosts + origins):
        raise ValueError(
            "Hosted HTTP requires explicit MCP_ALLOWED_HOSTS and no wildcard hosts or origins."
        )
    gateway = gateway_client()
    mcp = build(transport="http", writes=writes, hosted=True, _gateway=gateway)
    return HostedAuthorization(
        _http_app(mcp, hosts, origins),
        gateway,
        base_url,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )
