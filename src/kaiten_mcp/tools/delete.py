# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Deletion, traced first.

An agent traces before it changes: without confirm, this tool only reports
what a deletion would touch. With confirm, it deletes, and a deletion Kaiten
refuses (something still depends on it) comes back as 'rejected' with that
same impact, rather than as an opaque error.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from kaitencloud import ConflictError, NotFoundError, UnprocessableEntityError
from pydantic import Field

from .. import ai_policy, sdk, shapes, views
from . import WRITE

Kind = Literal[
    "customer",
    "instance",
    "license",
    "entitlement",
    "entitlement_group",
    "feature_flag",
    "deployment_zone",
    "release",
    "component",
    "entitlement_resource",
]

# kind -> SDK resource holding get() and delete()
_RESOURCE = {
    "customer": "customers",
    "instance": "instances",
    "license": "licenses",
    "entitlement": "entitlements",
    "entitlement_group": "entitlement_groups",
    "feature_flag": "feature_flags",
    "deployment_zone": "deployment_zones",
    "release": "releases",
    "component": "components",
}


async def impact(kind: str, slug: str, resource: Any, *, ai_enabled: bool = False) -> dict:
    """What depends on the resource, as far as the API lets us see."""
    k = sdk.kaiten()
    if kind in ("customer", "license", "deployment_zone"):
        attr = {
            "customer": "customer_slug",
            "license": "license_slug",
            "deployment_zone": "deployment_zone_slug",
        }[kind]
        out: dict[str, Any] = {
            "instances": [i.slug for i in await k.instances.list() if getattr(i, attr) == slug]
        }
        if kind == "license":
            definitions = {e.slug: e for e in await k.entitlements.list()}
            out["grants"] = [
                g.entitlement_slug
                for g in await k.licenses.list_entitlements(slug)
                if ai_policy.visible(
                    g, enabled=ai_enabled, definition=definitions.get(g.entitlement_slug)
                )
            ]
        return out
    if kind == "instance":
        snap = await views.snapshot([resource], ai_enabled=ai_enabled)
        used = [
            r["entitlement"]
            for r in views.entitlements_view(snap, resource)["limits"]
            if r.get("used")
        ]
        return {"customer": resource.customer_slug, "usage_history_lost_for": used}
    if kind == "entitlement":
        licenses = await k.licenses.list()
        grants = await views.gather_bounded(
            k.licenses.list_entitlements(lic.slug) for lic in licenses
        )
        flags = await k.feature_flags.list()
        return {
            "granted_by_licenses": [
                lic.slug
                for lic, gs in zip(licenses, grants, strict=True)
                if any(g.entitlement_slug == slug for g in gs)
            ],
            "flags_reading_it": [
                f.slug
                for f in flags
                if any(slug in (t.get("rule") or "") for t in f.to_dict().get("targetings") or [])
            ],
        }
    if kind == "release":
        return {
            "running_in_zones": [
                z.slug for z in await k.deployment_zones.list() if z.release_id == resource.id
            ]
        }
    if kind == "component":
        return {
            "in_releases": [
                r.version
                for r in await views.releases()
                if any(c.slug == slug for c in r.components or [])
            ]
        }
    if kind == "feature_flag":
        return {
            "note": "applications evaluating this flag will get FLAG_NOT_FOUND and fall back to their code default"
        }
    return {}


async def _resource_count(instance: str, entitlement: str) -> int | None:
    """How many resources hold a counter for the pair; None when the instance no longer holds it."""
    try:
        read = await sdk.kaiten().instances.get_usage(instance, entitlement)
    except (NotFoundError, UnprocessableEntityError):
        return None
    return read.resources.count if read.resources else None


async def _delete_resource(
    instance: str | None, entitlement: str | None, key: str, confirm: bool, *, ai_enabled: bool
) -> dict:
    """Forget one resource's counter of an entitlement that counts per resource."""
    if not instance or not entitlement:
        raise ToolError(
            "An entitlement_resource is named by its instance, its entitlement and its key: pass "
            "instance=<instance slug>, entitlement=<entitlement slug> and slug=<resource key>."
        )
    k = sdk.kaiten()
    rkey = shapes.resource_key(key)
    inst = await views.instance(instance)
    eslug = shapes.slug(entitlement, "entitlement")
    definition = await sdk.require(k.entitlements.get(eslug), f"entitlement {eslug!r}")
    ai_policy.require_available(definition, enabled=ai_enabled)
    if not shapes.is_per_resource(definition):
        raise ToolError(
            f"{eslug} counts per instance (limit_scope {definition.limit_scope or 'INSTANCE'}): it has no "
            "resource counters to forget. An instance's usage is corrected with "
            "kaiten_report_usage(behavior='set')."
        )
    target = {"instance": inst.slug, "entitlement": eslug, "resource": rkey}
    count = await _resource_count(inst.slug, eslug)
    try:
        read = await k.instances.get_resource_usage(inst.slug, eslug, rkey)
        counter = shapes.plain(read.value)
    except (NotFoundError, UnprocessableEntityError):
        counter = None  # the instance no longer holds the entitlement: its resources outlive that
    blast = shapes.drop_none(
        {
            "counter": counter,
            "resources_counted": count,
            "effect": (
                "the counter is forgotten and frees a place under the ceiling of resources; the "
                "entitlement then reads as its highest remaining resource; the resource's past reports "
                "stay in the usage history; a later report for it starts a new counter at zero"
            ),
        }
    )
    if not confirm:
        return shapes.report(
            "preview",
            "entitlement_resource",
            target,
            impact=blast,
            notes=[
                "Nothing was deleted. Call again with confirm=true once the object it counted for is gone "
                "from your product. A key that holds no counter reads 0 here, and deleting it changes nothing."
            ],
        )
    await k.instances.delete_entitlement_resource(inst.slug, eslug, rkey)
    after = await _resource_count(inst.slug, eslug)
    # Kaiten answers a deletion the same whether or not the key held a counter. A counter read
    # above zero held one. At zero, the key may hold none, and the count of resources is the
    # only sign of it: a report on the instance between the two reads can move that count, so
    # an unmoved count is not proof, and the answer says so.
    if not counter and count is not None and after is not None and after == count:
        return shapes.report(
            "unchanged",
            "entitlement_resource",
            target,
            resources_counted=after,
            notes=[
                f"{rkey!r} most likely held no counter for {eslug} on {inst.slug}: it read 0 and the "
                "number of resources counted did not move. Kaiten answers a deletion the same either way, "
                "and deleting again is safe."
            ],
        )
    return shapes.report(
        "deleted", "entitlement_resource", target, impact=blast, resources_counted=after
    )


def register(mcp: FastMCP, *, writes: bool, ai_enabled: bool = False) -> None:
    if not writes:
        return

    @mcp.tool(title="Delete a resource", annotations=WRITE)
    async def kaiten_delete(
        kind: Annotated[Kind, Field(description="What to delete")],
        slug: Annotated[
            str, Field(description="Its slug; for an entitlement_resource, the resource's key")
        ],
        confirm: Annotated[
            bool,
            Field(
                description="false (default): only report what the deletion would affect. true: delete"
            ),
        ] = False,
        instance: Annotated[
            str | None, Field(description="entitlement_resource only: the instance (slug)")
        ] = None,
        entitlement: Annotated[
            str | None,
            Field(description="entitlement_resource only: the per-resource entitlement (slug)"),
        ] = None,
    ) -> dict:
        """Delete a customer, instance, license version, entitlement, group, flag, zone, release or component. Call it
        first without confirm to see what depends on it, then again with confirm=true. Kaiten refuses to delete what
        is still in use (a license an instance is on, a release a zone runs, an entitlement a license grants); that
        comes back as 'rejected' with the dependents to deal with first.
        kind='entitlement_resource' forgets one resource's counter of an entitlement that counts per resource, once
        the project, site or workspace it counted for is gone: pass instance, entitlement and the resource key as
        slug. It frees a place under the ceiling of resources; the past reports stay in the usage history."""
        if kind == "entitlement_resource":
            return await _delete_resource(
                instance, entitlement, slug, confirm, ai_enabled=ai_enabled
            )
        resource_api = getattr(sdk.kaiten(), _RESOURCE[kind])
        s = shapes.slug(slug, kind)
        resource = await sdk.require(resource_api.get(s), f"{kind} {s!r}")
        if kind == "entitlement":
            ai_policy.require_available(resource, enabled=ai_enabled)
        if confirm and not ai_enabled:
            if kind == "license":
                await ai_policy.require_license_available(s, enabled=ai_enabled)
            elif kind == "instance":
                await ai_policy.require_license_available(resource.license_slug, enabled=ai_enabled)
            elif kind == "customer":
                for inst in await sdk.kaiten().instances.list():
                    if inst.customer_slug == s:
                        await ai_policy.require_license_available(
                            inst.license_slug, enabled=ai_enabled
                        )
            elif kind == "entitlement_group":
                for e in await sdk.kaiten().entitlements.list():
                    if any(g.slug == s for g in e.entitlement_groups or []):
                        ai_policy.require_available(e, enabled=ai_enabled)
        label = getattr(resource, "name", None) or getattr(resource, "version", None) or s
        blast = {
            key: v
            for key, v in (await impact(kind, s, resource, ai_enabled=ai_enabled)).items()
            if v
        }
        if not confirm:
            return shapes.report(
                "preview",
                kind,
                {"slug": s, "name": label},
                impact=blast,
                notes=["Nothing was deleted. Call again with confirm=true to delete."],
            )
        try:
            await resource_api.delete(s)
        except ConflictError as e:
            return shapes.report(
                "rejected",
                kind,
                {"slug": s, "name": label},
                reason=f"{e.code}: {e.detail}",
                impact=blast,
            )
        return shapes.report("deleted", kind, {"slug": s, "name": label}, impact=blast)
