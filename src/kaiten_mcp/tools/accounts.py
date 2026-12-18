# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Customers and their instances: who bought what, and where it runs."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from kaitencloud import UnprocessableEntityError
from kaitencloud.types import InstanceStatus
from pydantic import Field

from .. import ai_policy, sdk, shapes, views
from . import ADD, READ, WRITE


def _comparable(i: Any) -> dict:
    """The instance fields an update can change, with timestamps as instants."""
    return {
        "name": i.name,
        "description": i.description or "",
        "license": i.license_slug,
        "deployment_zone": i.deployment_zone_slug,
        "metadata": i.metadata or {},
        "license_start": shapes.as_time(i.start_license_date),
        "license_end": shapes.as_time(i.end_license_date),
        "status": i.status,
        "lifecycle_stage": i.lifecycle_stage,
    }


def _no_metadata_patch(e: UnprocessableEntityError) -> bool:
    """A Kaiten before 26.11.4, whose PATCH /instances/{slug} has no metadata member, refuses one
    before applying anything, as an unexpected property of the body."""
    return any(
        d.location == "body.metadata" and d.message == "unexpected property" for d in e.errors
    )


async def _patch_metadata(slug: str, metadata: dict[str, Any]) -> bool:
    """Merge metadata keys into an instance's metadata on Kaiten's side: a key set is replaced, a
    key set to null removed, the others kept (Kaiten 26.11.4 or later). False when this Kaiten
    is older and cannot."""
    try:
        # Not in the SDK yet; a merge is safe to repeat.
        await sdk.call_unwrapped(
            "PATCH", f"instances/{slug}", {"metadata": metadata}, idempotent=True
        )
    except UnprocessableEntityError as e:
        if _no_metadata_patch(e):
            return False
        raise
    return True


async def _summary(inst: Any, *, ai_enabled: bool = False) -> dict:
    snap = await views.snapshot([inst], ai_enabled=ai_enabled)
    return views.instance_summary(snap, inst)


def register(mcp: FastMCP, *, writes: bool, ai_enabled: bool = False) -> None:
    @mcp.tool(title="Get a customer", annotations=READ)
    async def kaiten_get_customer(
        customer: Annotated[str, Field(description="Customer slug")],
    ) -> dict:
        """A customer's 360 view: who they are, every instance they run, the plan and license version each one is
        on, usage against every limit, the features they are entitled to, and what needs attention."""
        k = sdk.kaiten()
        cslug = shapes.slug(customer, "customer")
        c, instances = await asyncio.gather(
            sdk.require(k.customers.get(cslug), f"customer {cslug!r}"), k.instances.list()
        )
        snap = await views.snapshot(
            instances, keep=lambda i: i.customer_slug == cslug, ai_enabled=ai_enabled
        )
        return {
            "customer": shapes.customer(c),
            "instances": [views.instance_summary(snap, i) for i in snap.instances],
            "attention": {i.slug: r for i in snap.instances if (r := views.attention(snap, i))},
        }

    @mcp.tool(title="Get an instance", annotations=READ)
    async def kaiten_get_instance(
        instance: Annotated[str, Field(description="Instance slug")],
        recent_events: Annotated[
            int, Field(ge=0, le=50, description="How many recent audit events to include")
        ] = 5,
    ) -> dict:
        """Everything about one instance: its customer, license version and plan, deployment zone and the release
        running there, usage against each limit (with its window's start and reset date), entitled features and
        config, what needs attention, and its most recent audit events."""
        k = sdk.kaiten()
        inst = await views.instance(instance)
        snap = await views.snapshot([inst], ai_enabled=ai_enabled)
        out: dict[str, Any] = views.instance_summary(snap, inst)
        if inst.deployment_zone_slug:
            z = await k.deployment_zones.get(inst.deployment_zone_slug)
            out["deployment_zone"] = {"slug": z.slug, "name": z.name, "type": z.type}
            if z.release_id:
                rel = next((r for r in await k.releases.list() if r.id == z.release_id), None)
                if rel:
                    out["deployment_zone"]["release"] = rel.version
        out["attention"] = views.attention(snap, inst)
        if recent_events:
            events = await k.instances.list_audit_trails(inst.slug, limit=recent_events)
            out["recent_events"] = [
                {"event": e.event_name, "at": shapes.iso(e.timestamp)}
                for e in events[:recent_events]
            ]
        return out

    @mcp.tool(title="List instances", annotations=READ)
    async def kaiten_list_instances(
        customer: Annotated[str | None, Field(description="Only this customer's instances")] = None,
        plan: Annotated[
            str | None,
            Field(description="Only instances on this plan (license family slug), any version"),
        ] = None,
        license: Annotated[
            str | None, Field(description="Only instances on this exact license version slug")
        ] = None,
        deployment_zone: Annotated[
            str | None, Field(description="Only instances in this deployment zone")
        ] = None,
        status: Annotated[
            InstanceStatus | None, Field(description="Only instances with this operational status")
        ] = None,
        lifecycle_stage: Annotated[
            str | None,
            Field(
                description="Only instances at this commercial lifecycle stage, whatever its case (beta finds Beta)"
            ),
        ] = None,
        license_ends_within_days: Annotated[
            int | None,
            Field(
                description="Only instances whose license ends within this many days (ended ones included)"
            ),
        ] = None,
        needs_attention: Annotated[
            bool,
            Field(
                description="Only instances that need a look: unhealthy, license ending in 30 days, archived license, or a limit in warning/overage"
            ),
        ] = False,
        limit: Annotated[int, Field(ge=1, le=500)] = 50,
    ) -> dict:
        """Find instances by customer, plan, license version, zone, status, lifecycle stage, license end date or
        attention. Returns one compact row each; use kaiten_get_instance for the full picture."""
        k = sdk.kaiten()

        def keep(i: Any) -> bool:
            left = shapes.days_until(i.end_license_date)
            return not (
                (customer and i.customer_slug != customer)
                or (license and i.license_slug != license)
                or (deployment_zone and i.deployment_zone_slug != deployment_zone)
                or (status and i.status != status)
                or (
                    lifecycle_stage
                    and (i.lifecycle_stage or "").casefold() != lifecycle_stage.casefold()
                )
                or (
                    license_ends_within_days is not None
                    and (left is None or left > license_ends_within_days)
                )
            )

        snap = await views.snapshot(
            await k.instances.list(), keep=keep, with_usage=needs_attention, ai_enabled=ai_enabled
        )
        rows = []
        for i in snap.instances:
            if plan and snap.plan_of(i) != plan:
                continue
            reasons = views.attention(snap, i)
            if needs_attention and not reasons:
                continue
            row = views.instance_summary(snap, i, with_entitlements=False)
            row.pop("metadata", None)
            row.pop("description", None)
            if reasons:
                row["attention"] = reasons
            rows.append(row)
        return shapes.drop_none(
            {"total": len(rows), "instances": rows[:limit], "truncated": len(rows) > limit or None}
        )

    if not writes:
        return

    @mcp.tool(title="Save a customer", annotations=WRITE)
    async def kaiten_save_customer(
        customer: Annotated[
            str, Field(description="Customer slug. Created when it does not exist yet")
        ],
        name: Annotated[str | None, Field(description="Display name (required to create)")] = None,
        domain: Annotated[
            str | None, Field(description="The customer's domain, e.g. sakura-tokyo.example")
        ] = None,
        external_customer_id: Annotated[
            str | None,
            Field(description="The id your CRM or billing system uses for this customer"),
        ] = None,
        billing_email: Annotated[
            str | None,
            Field(
                description="Where invoices sent to the customer go: Stripe needs one to send them "
                "(SEND_INVOICE collection). '' removes it"
            ),
        ] = None,
    ) -> dict:
        """Create a customer, or update the fields you pass on an existing one (others are kept).
        Reports created / updated / unchanged, and exactly which fields changed."""
        k = sdk.kaiten()
        cslug = shapes.slug(customer, "customer")
        cur = await sdk.get_or_none(k.customers.get(cslug))
        if cur is None:
            if not name:
                raise ToolError(f"Customer {cslug!r} does not exist yet: pass a name to create it.")
            created = await k.customers.create(
                name=name,
                slug=cslug,
                domain=domain,
                external_customer_id=external_customer_id,
                billing_email=billing_email,
            )
            return shapes.report("created", "customer", shapes.customer(created))
        wanted = {
            "name": cur.name if name is None else name,
            "domain": cur.domain if domain is None else domain,
            "external_customer_id": cur.external_customer_id
            if external_customer_id is None
            else external_customer_id,
        }
        # Kaiten keeps the billing e-mail an update leaves out, and removes it for "": it is sent
        # only when given, and this is the address Kaiten holds afterwards.
        email = cur.billing_email if billing_email is None else billing_email or None
        if email == cur.billing_email and wanted == {
            "name": cur.name,
            "domain": cur.domain,
            "external_customer_id": cur.external_customer_id,
        }:
            return shapes.report("unchanged", "customer", shapes.customer(cur))
        await k.customers.update(cslug, **wanted, billing_email=billing_email)
        after = await k.customers.get(cslug)
        diff = shapes.changes(shapes.customer(cur), shapes.customer(after))
        return shapes.report(
            "updated" if diff else "unchanged", "customer", shapes.customer(after), changes=diff
        )

    @mcp.tool(title="Provision an instance", annotations={**ADD, "idempotentHint": False})
    async def kaiten_provision_instance(
        customer: Annotated[str, Field(description="Slug of the customer the instance belongs to")],
        name: Annotated[
            str, Field(description="Instance display name, e.g. 'Sakura Tokyo Production'")
        ],
        plan: Annotated[
            str | None,
            Field(
                description="Plan (license family slug); the instance gets the plan's current version"
            ),
        ] = None,
        license: Annotated[
            str | None, Field(description="Exact license version slug, instead of plan")
        ] = None,
        slug: Annotated[
            str | None, Field(description="Instance slug; generated from the name when omitted")
        ] = None,
        deployment_zone: Annotated[
            str | None, Field(description="Deployment zone slug the instance runs in")
        ] = None,
        license_start: Annotated[
            str | None, Field(description="License start, ISO date; defaults to now")
        ] = None,
        license_end: Annotated[
            str | None, Field(description="License end, ISO date; defaults to start + term_days")
        ] = None,
        term_days: Annotated[
            int, Field(ge=1, description="License term when license_end is omitted")
        ] = 365,
        description: Annotated[str, Field(description="Free-text description")] = "",
        metadata: Annotated[
            dict[str, Any] | None,
            Field(
                description="Instance metadata, validated against the organization's INSTANCE metadata fields"
            ),
        ] = None,
        customer_name: Annotated[
            str | None,
            Field(description="Creates the customer with this name if it does not exist yet"),
        ] = None,
    ) -> dict:
        """Give a customer a new instance on a plan: resolves the plan to its current license version, optionally
        places it in a deployment zone, and sets its license term. Creates the customer too when customer_name is
        given and the customer is new. Subject to the organization's own limits."""
        k = sdk.kaiten()
        cslug = shapes.slug(customer, "customer")
        notes = []
        lic = await views.resolve_license(plan=plan, license=license)
        await ai_policy.require_license_available(lic.slug, enabled=ai_enabled)
        cust = await sdk.get_or_none(k.customers.get(cslug))
        if cust is None:
            if not customer_name:
                raise ToolError(
                    f"Customer {cslug!r} does not exist. Pass customer_name to create it, or use kaiten_save_customer."
                )
            cust = await k.customers.create(name=customer_name, slug=cslug)
            notes.append(f"created customer {cslug}")
        zone_id = None
        if deployment_zone:
            zslug = shapes.slug(deployment_zone, "deployment_zone")
            zone_id = (
                await sdk.require(k.deployment_zones.get(zslug), f"deployment zone {zslug!r}")
            ).id
        start = shapes.parse_time(license_start, "license_start") if license_start else shapes.now()
        end = (
            shapes.parse_time(license_end, "license_end")
            if license_end
            else shapes.plus_days(start, term_days)
        )
        if end <= start:
            raise ToolError("license_end must be after license_start.")
        created = await k.instances.create(
            name=name,
            slug=shapes.slug(slug, "instance") if slug else None,
            description=description,
            customer_id=cust.id,
            license_id=lic.id,
            deployment_zone_id=zone_id,
            start_license_date=start,
            end_license_date=end,
            metadata=metadata,
        )
        return shapes.report(
            "created", "instance", await _summary(created, ai_enabled=ai_enabled), notes=notes
        )

    @mcp.tool(title="Update an instance", annotations=WRITE)
    async def kaiten_update_instance(
        instance: Annotated[str, Field(description="Instance slug")],
        name: str | None = None,
        description: str | None = None,
        plan: Annotated[
            str | None,
            Field(
                description="Move to this plan's current version (license family slug): an upgrade, downgrade or catch-up to the latest version"
            ),
        ] = None,
        license: Annotated[
            str | None,
            Field(description="Move to this exact license version slug, instead of plan"),
        ] = None,
        deployment_zone: Annotated[
            str | None,
            Field(
                description="Deploy to (or migrate to) this zone slug. Kaiten has no way to take an instance out of its zone"
            ),
        ] = None,
        license_start: Annotated[
            str | None, Field(description="New license start, ISO date")
        ] = None,
        license_end: Annotated[str | None, Field(description="New license end, ISO date")] = None,
        extend_license_days: Annotated[
            int | None, Field(description="Push the license end out by this many days (a renewal)")
        ] = None,
        metadata: Annotated[
            dict[str, Any] | None,
            Field(
                description="Keys to set, each value replacing the key's whole value; a key set to null "
                "is removed. Other keys are kept. Passed alone, Kaiten merges them (26.11.4 or later); "
                "with a field the instance's PUT carries, they are merged here and written back whole "
                "with it"
            ),
        ] = None,
        status: Annotated[InstanceStatus | None, Field(description="Operational status")] = None,
        lifecycle_stage: Annotated[
            str | None,
            Field(description="Commercial lifecycle stage, e.g. onboarding, active, churning"),
        ] = None,
    ) -> dict:
        """Change an instance: rename it, change its plan or license version, deploy or migrate it to a zone, renew or
        move its license term, edit metadata keys, or set its status and lifecycle stage. Only what you pass changes.
        Metadata keys changed alone are merged by Kaiten into what it holds (Kaiten 26.11.4 or later). They are merged
        here and written back whole, which loses a change another caller made in between, when the same call also
        changes the name, description, plan, license, zone or term (one write, so a refusal changes nothing), or on an
        older Kaiten; the answer then notes it. The answer reports what Kaiten now holds: a call that changes nothing
        says 'unchanged'."""
        if license_end and extend_license_days:
            raise ToolError("Pass license_end or extend_license_days, not both.")
        k = sdk.kaiten()
        cur = await views.instance(instance)

        license_id = cur.license_id
        if plan or license:
            target = await views.resolve_license(plan=plan, license=license)
            if target.id != cur.license_id:
                await ai_policy.require_license_available(cur.license_slug, enabled=ai_enabled)
                await ai_policy.require_license_available(target.slug, enabled=ai_enabled)
            license_id = target.id
        zone_id = cur.deployment_zone_id
        if deployment_zone is not None:
            zslug = shapes.slug(deployment_zone, "deployment_zone")
            zone_id = (
                await sdk.require(k.deployment_zones.get(zslug), f"deployment zone {zslug!r}")
            ).id
        start = (
            shapes.parse_time(license_start, "license_start")
            if license_start
            else shapes.as_time(cur.start_license_date)
        )
        end = shapes.as_time(cur.end_license_date)
        if license_end:
            end = shapes.parse_time(license_end, "license_end")
        if extend_license_days:
            end = shapes.plus_days(end, extend_license_days)
        new = {
            "name": cur.name if name is None else name,
            "description": (cur.description or "") if description is None else description,
            "license_id": license_id,
            "deployment_zone_id": zone_id,
            "start": start,
            "end": end,
        }
        old = {
            "name": cur.name,
            "description": cur.description or "",
            "license_id": cur.license_id,
            "deployment_zone_id": cur.deployment_zone_id,
            "start": shapes.as_time(cur.start_license_date),
            "end": shapes.as_time(cur.end_license_date),
        }

        async def put(meta: dict) -> None:
            await k.instances.update(
                cur.slug,
                name=new["name"],
                description=new["description"],
                customer_id=cur.customer_id,
                license_id=new["license_id"],
                deployment_zone_id=new["deployment_zone_id"],
                start_license_date=new["start"],
                end_license_date=new["end"],
                metadata=meta,
            )

        notes = []
        if new != old:
            # A PUT replaces the whole instance, metadata included. When one is needed anyway, it
            # carries the merged metadata too, so that a refusal writes nothing at all.
            merged = shapes.merge_map(cur.metadata, metadata) if metadata else (cur.metadata or {})
            await put(merged)
            if merged != (cur.metadata or {}):
                notes.append(
                    "the metadata was read, merged and written back whole with the other fields, so "
                    "a change another caller made to it in between is lost"
                )
        elif metadata and not await _patch_metadata(cur.slug, metadata):
            # A Kaiten before 26.11.4: its PATCH takes no metadata, so merge here what was read and
            # write it back whole.
            merged = shapes.merge_map(cur.metadata, metadata)
            if merged != (cur.metadata or {}):
                await put(merged)
                notes.append(
                    "this Kaiten does not merge metadata on PATCH (it needs 26.11.4 or later): the "
                    "metadata was read and written back whole, so a change another caller made to it "
                    "in between is lost"
                )
        if status and status != cur.status:
            await k.instances.update_status(cur.slug, status)
        if lifecycle_stage is not None and lifecycle_stage != cur.lifecycle_stage:
            await k.instances.update_lifecycle_stage(cur.slug, lifecycle_stage)

        # Report what Kaiten now holds, not what was asked: a field the API
        # kept as it was must never be announced as changed.
        after = await k.instances.get(cur.slug)
        actual = shapes.changes(_comparable(cur), _comparable(after))
        for _key, change in actual.items():
            for end_ in ("from", "to"):
                if hasattr(change[end_], "isoformat"):
                    change[end_] = shapes.rfc3339(change[end_])
        if "deployment_zone" in actual:
            notes.append(
                "deployed to a zone (INSTANCE_DEPLOYED)"
                if actual["deployment_zone"]["from"] is None
                else "migrated between zones (INSTANCE_MIGRATED)"
            )
        if "license" in actual:
            notes.append("usage is now measured against the new license version's grants")
        return shapes.report(
            "updated" if actual else "unchanged",
            "instance",
            await _summary(after, ai_enabled=ai_enabled),
            changes=actual,
            notes=notes,
        )
