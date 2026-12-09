# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Composite reads: the views several tools share, assembled from SDK calls.

The questions an agent asks ("how is Sakura Tokyo doing", "who is near their limit")
span a customer, its instances, their licenses and their usage. Each is one SDK
call; a view fetches them concurrently, and only fetches usage when asked. An
instance's usage read carries its effective entitlements -- the License's grants
with its add-ons, voucher boosts and exceptions applied -- so that is what every
view reads, never the License's grants alone.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from fastmcp.exceptions import ToolError

from . import ai_policy, sdk, shapes

# Concurrent requests a single tool call may have in flight.
FANOUT = 8


async def gather_bounded[T](calls: Iterable[Awaitable[T]]) -> list[T]:
    gate = asyncio.Semaphore(FANOUT)

    async def run(call: Awaitable[T]) -> T:
        async with gate:
            return await call

    return await asyncio.gather(*(run(c) for c in calls))


@dataclass
class Snapshot:
    """Instances with everything needed to judge them, keyed by slug."""

    instances: list[Any]
    licenses: dict[str, Any]
    entitlements: dict[str, Any]
    plans: dict[str, str]  # license family id -> plan slug
    usage: dict[str, list[Any]] = field(default_factory=dict)
    ai_enabled: bool = False

    def license_of(self, inst: Any) -> Any:
        return self.licenses.get(inst.license_slug)

    def plan_of(self, inst: Any) -> str | None:
        lic = self.license_of(inst)
        return self.plans.get(lic.family_id) if lic else None


async def snapshot(
    instances: list[Any] | None = None,
    *,
    keep: Callable[[Any], bool] | None = None,
    with_usage: bool = True,
    ai_enabled: bool = False,
) -> Snapshot:
    k = sdk.kaiten()
    if instances is None:
        instances = await k.instances.list()
    licenses, entitlements, plans = await asyncio.gather(
        k.licenses.list(), k.entitlements.list(), plan_slugs()
    )
    snap = Snapshot(
        instances=[i for i in instances if keep is None or keep(i)],
        licenses={lic.slug: lic for lic in licenses},
        entitlements={e.slug: e for e in entitlements},
        plans=plans,
        ai_enabled=ai_enabled,
    )
    if with_usage:
        rows = await gather_bounded(k.instances.list_usage(i.slug) for i in snap.instances)
        snap.usage = {i.slug: u for i, u in zip(snap.instances, rows, strict=True)}
    return snap


def entitlements_view(snap: Snapshot, inst: Any) -> dict[str, Any]:
    """Split an instance's effective entitlements into limits (with usage), features and config.

    They come from its usage read, which lists every entitlement the instance holds -- one only an
    add-on or an exception grants included -- with the value Kaiten enforces.
    """
    limits, features, config = [], {}, {}
    for u in snap.usage.get(inst.slug, []):
        slug_ = u.entitlement_slug
        # A usage row states the value's type, not the entitlement's, so the AI
        # policy classifies this row from the catalogue definition.
        definition = snap.entitlements.get(slug_)
        if not ai_policy.visible(u, enabled=snap.ai_enabled, definition=definition):
            continue
        if u.value.type == "number":
            row = {
                "entitlement": slug_,
                **shapes.effective_usage(
                    u, definition.warning_threshold_percent if definition else None
                ),
            }
            if definition and (definition.unit_plural or definition.unit_singular):
                row["unit"] = definition.unit_plural or definition.unit_singular
            if "sources" in row and not snap.ai_enabled:
                # A combined entitlement may sum a credit pool this deployment does not show.
                row["sources"] = [
                    src
                    for src in row["sources"]
                    if ai_policy.visible(
                        None, enabled=False, definition=snap.entitlements.get(src["entitlement"])
                    )
                ]
            row.update(shapes.window(u))
            limits.append(row)
        elif u.value.type == "boolean":
            features[slug_] = shapes.plain(u.value)
        else:
            config[slug_] = shapes.plain(u.value)
    return {"limits": limits, "features": features, "config": config}


def instance_summary(
    snap: Snapshot, inst: Any, *, with_entitlements: bool = True
) -> dict[str, Any]:
    out = shapes.instance(inst)
    lic = snap.license_of(inst)
    if lic:
        out["plan"] = snap.plans.get(lic.family_id)
        out["license_version"] = lic.version
    if with_entitlements:
        out.update(entitlements_view(snap, inst))
    return out


def attention(snap: Snapshot, inst: Any, *, expiring_within_days: int = 30) -> list[str]:
    """Why this instance deserves a look, in plain words; empty when it does not."""
    reasons = []
    if inst.status and inst.status != "HEALTHY":
        reasons.append(f"status is {inst.status}")
    left = shapes.days_until(inst.end_license_date)
    if left is not None and left < 0:
        reasons.append(f"license ended {-left} days ago")
    elif left is not None and left <= expiring_within_days:
        reasons.append(f"license ends in {left} days")
    lic = snap.license_of(inst)
    if lic and lic.lifecycle_state == "ARCHIVED":
        reasons.append(f"on archived license version {lic.slug}")
    if snap.usage:
        for row in entitlements_view(snap, inst)["limits"]:
            # A combined entitlement is shown, never enforced: its sources speak for themselves.
            if row.get("enforced") is False:
                continue
            if row["state"] in shapes.ATTENTION_STATES:
                pct = f" ({row['percent']}%)" if row.get("percent") is not None else ""
                reason = f"{row['entitlement']} {row['state']}: {row['used']}/{row['limit']}{pct}"
                if "resources" in row:
                    # Per resource, used is the highest resource's counter.
                    res = row["resources"]
                    reason += (
                        f", its highest resource; {res['at_limit']} of {res['count']} resources "
                        "at the limit"
                    )
                reasons.append(reason)
    return reasons


# --- resolution -------------------------------------------------------------


async def plan_slugs() -> dict[str, str]:
    """License family id -> plan slug. Licenses name their family by id only."""
    return {f.id: f.slug for f in await sdk.kaiten().license_families.list()}


async def instance(slug_: str) -> Any:
    return await sdk.require(
        sdk.kaiten().instances.get(shapes.slug(slug_, "instance")), f"instance {slug_!r}"
    )


async def resolve_license(*, plan: str | None, license: str | None) -> Any:
    """A plan is a license family and resolves to its current version; a license is one exact version."""
    k = sdk.kaiten()
    if plan and license:
        raise ToolError(
            "Pass either plan (a family, resolved to its current version) or license (an exact version), not both."
        )
    if license:
        return await sdk.require(
            k.licenses.get(shapes.slug(license, "license")), f"license version {license!r}"
        )
    if not plan:
        raise ToolError(
            "A plan (license family slug) or a license (exact version slug) is required."
        )
    family = await sdk.require(k.license_families.get(shapes.slug(plan, "plan")), f"plan {plan!r}")
    if not family.current_version:
        raise ToolError(
            f"Plan {plan!r} has no servable version: every version is a draft or archived. "
            "Publish one with kaiten_set_license_state, or pass an exact license."
        )
    return family.current_version


async def releases() -> list[Any]:
    """Every release with its components: the list endpoint carries none, so each is read on its own."""
    k = sdk.kaiten()
    return await gather_bounded(k.releases.get(r.slug) for r in await k.releases.list())
