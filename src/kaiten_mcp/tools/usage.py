# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Usage metering: reporting consumption, and reading it against the limits."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from kaitencloud import (
    EntitlementIsCombinedError,
    ResourceLimitReachedError,
    ThresholdExceededError,
    TransactionIdReusedError,
    UnprocessableEntityError,
)
from kaitencloud.types import UsageBehavior
from pydantic import Field

from .. import ai_policy, sdk, shapes, views
from . import READ, WRITE

State = Literal["ok", "warning", "at_limit", "overage", "over", "unlimited"]

# Kaiten pages a usage history oldest first, so its latest reports end a walk of the range. A walk
# stops at WALK reports, and says so: a later `since` reaches the end of a busier range.
WALK = 2000
# Resources one instance may hold for one entitlement run to thousands: a listing reads at most this
# many per instance, in key order, and says so.
RESOURCE_WALK = 1000


def _row(inst: Any, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "instance": inst.slug,
        "customer": inst.customer_slug,
        "license": inst.license_slug,
        **row,
    }


def _not_per_resource(eslug: str, definition: Any) -> str:
    """Why an entitlement has no resources, and where its usage is read instead."""
    if definition is None:
        return f"No entitlement {eslug!r}. Use kaiten_search to find the right slug."
    if shapes.is_combined(definition):
        return (
            f"{eslug} is combined: the weighted sum of {shapes.sources_text(definition)}, read per "
            "instance. It has no resources; read it without resource or by_resource."
        )
    return (
        f"{eslug} counts per instance (limit_scope {definition.limit_scope or 'INSTANCE'}): it has no "
        "resources. Read it without resource or by_resource. Whether an entitlement counts per resource "
        "is set when it is created (kaiten_save_entitlement limit_scope='RESOURCE') and never changes."
    )


def register(mcp: FastMCP, *, writes: bool, ai_enabled: bool = False) -> None:
    async def kaiten_get_usage(
        entitlement: Annotated[
            str | None, Field(description="Only this entitlement (slug)")
        ] = None,
        customer: Annotated[str | None, Field(description="Only this customer's instances")] = None,
        instance: Annotated[str | None, Field(description="Only this instance (slug)")] = None,
        plan: Annotated[
            str | None, Field(description="Only instances on this plan (license family slug)")
        ] = None,
        by_resource: Annotated[
            bool,
            Field(
                description=(
                    "For an entitlement that counts per resource (limit_scope RESOURCE): one row per resource "
                    "(a project, a site...) of each instance instead of one per instance, so that min_percent, "
                    "states and the order find the resources nearest their limit. Needs entitlement"
                )
            ),
        ] = False,
        resource: Annotated[
            str | None,
            Field(
                description=(
                    "One resource of an entitlement that counts per resource: its counter against the limit. "
                    "A resource nothing was reported for reads 0. Needs entitlement and instance"
                )
            ),
        ] = None,
        min_percent: Annotated[
            float | None, Field(description="Only rows at or above this percentage of their limit")
        ] = None,
        states: Annotated[
            list[State] | None, Field(description="Only rows in these states")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 50,
    ) -> dict:
        """Usage of metered (NUMBER and AI credit) entitlements across instances, highest percentage first: who is
        close to a limit, who is in overage, how much of a quota a customer has left. Each row is measured against
        the instance's effective limit, as Kaiten enforces it: its License's grant with its add-ons, voucher boosts
        and entitlement exception applied (limit_includes names them). States: ok, warning (past the entitlement's
        warning threshold), at_limit, overage (past the included value but within the overage allowance), over,
        unlimited. The row of an entitlement that resets carries its window: period_start and resets_at.
        An entitlement that counts per resource reads, per instance, as its highest resource, with resources
        {count, at_limit}; by_resource lists every resource, and resource reads one. A combined entitlement reads
        as the weighted sum of its sources, each listed under sources with its own usage and limit; it is shown,
        never enforced (enforced: false), and its state only compares the sum with the summed limits."""
        k = sdk.kaiten()
        islug = shapes.slug(instance, "instance") if instance else None
        key = shapes.resource_key(resource) if resource is not None else None
        if (key is not None or by_resource) and not entitlement:
            raise ToolError(
                "resource and by_resource read the resources of one entitlement: pass entitlement too."
            )
        if key is not None and not islug:
            raise ToolError(
                "A resource key belongs to one instance: pass instance with resource, or use "
                "by_resource=true to list the resources of every instance."
            )
        snap = await views.snapshot(
            await k.instances.list(),
            keep=lambda i: (
                (not customer or i.customer_slug == customer) and (not islug or i.slug == islug)
            ),
            ai_enabled=ai_enabled,
        )
        definition = None
        if entitlement:
            eslug = shapes.slug(entitlement, "entitlement")
            definition = snap.entitlements.get(eslug)
            # The catalogue definition is what classifies a pool, and every
            # entitlement an instance can hold is in it: the grants this used to
            # walk as well said nothing more, and the snapshot no longer carries
            # them -- a usage row states its value's type, not the entitlement's.
            ai_policy.require_available(definition, enabled=ai_enabled)
            if (key is not None or by_resource) and not shapes.is_per_resource(definition):
                raise ToolError(_not_per_resource(eslug, definition))
        if islug and not snap.instances:
            raise ToolError(
                f"No instance {islug!r} found. Use kaiten_search to find the right slug."
            )
        warn = definition.warning_threshold_percent if definition else None
        reads: list[tuple[Any, Any]] = []  # (instance, its usage read of the entitlement)
        rows = []
        for i in snap.instances:
            if plan and snap.plan_of(i) != plan:
                continue
            if key is not None or by_resource:
                read = next(
                    (u for u in snap.usage.get(i.slug, []) if u.entitlement_slug == eslug), None
                )
                if read is not None:
                    reads.append((i, read))
                continue
            for row in views.entitlements_view(snap, i)["limits"]:
                if entitlement and row["entitlement"] != entitlement:
                    continue
                rows.append(_row(i, row))
        notes: list[str] = []
        if key is not None:
            if not reads:
                raise ToolError(
                    f"Instance {islug} does not hold {eslug!r}: neither its License, an add-on nor an "
                    "exception grants it, so its resources have no limit to be read against."
                )
            i, read = reads[0]
            one = await k.instances.get_resource_usage(i.slug, eslug, key)
            row = {"entitlement": eslug, **shapes.effective_usage(one, warn), "resource": key}
            row.update(shapes.window(one))
            rows.append(_row(i, row))
        elif by_resource:
            listed = await views.gather_bounded(
                k.instances.list_entitlement_resources(i.slug, eslug, limit=RESOURCE_WALK)
                for i, _ in reads
            )
            for (i, read), resources in zip(reads, listed, strict=True):
                if len(resources) == RESOURCE_WALK:
                    notes.append(
                        f"{i.slug}: only its first {RESOURCE_WALK} resources, in key order, were read; it "
                        f"holds {read.resources.count if read.resources else 'more'}"
                    )
                for r in resources:
                    rows.append(
                        _row(i, {"entitlement": eslug, **shapes.resource_usage(r, read, warn)})
                    )
        rows = [
            r
            for r in rows
            if not (states and r["state"] not in states)
            and not (
                min_percent is not None and (r.get("percent") is None or r["percent"] < min_percent)
            )
        ]
        rows.sort(key=lambda r: -(r.get("percent") or 0))
        return shapes.drop_none(
            {
                "total": len(rows),
                "usage": rows[:limit],
                "truncated": len(rows) > limit or None,
                "notes": notes or None,
            }
        )

    # While the rollout is off, the tool a client discovers says nothing of AI
    # credits: a pool is invisible to it, so naming one here would only describe
    # rows this deployment never returns.
    if not ai_enabled and kaiten_get_usage.__doc__:
        kaiten_get_usage.__doc__ = kaiten_get_usage.__doc__.replace(
            "metered (NUMBER and AI credit) entitlements", "metered NUMBER entitlements", 1
        )
    mcp.tool(title="Get usage", annotations=READ)(kaiten_get_usage)

    @mcp.tool(title="Get usage reports", annotations=READ)
    async def kaiten_get_usage_reports(
        instance: Annotated[str, Field(description="Instance slug")],
        entitlement: Annotated[str, Field(description="Metered entitlement slug")],
        idempotency_key: Annotated[
            str | None,
            Field(
                description="Only the report sent with this idempotency_key (Kaiten's transactionId)"
            ),
        ] = None,
        resource: Annotated[
            str | None,
            Field(
                description=(
                    "Only the reports of this resource, for an entitlement that counts per resource. Without "
                    "it, such an entitlement's history holds every resource's reports, each naming its resource"
                )
            ),
        ] = None,
        since: Annotated[
            str | None, Field(description="ISO date or timestamp; the last 30 days when omitted")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 25,
    ) -> dict:
        """The usage reports Kaiten accepted for one instance's entitlement, newest first: when, append or set, the
        amount, the counter before and after it, the limit in force, the transaction_id it was sent under, and for
        an entitlement that counts per resource the resource it counted for. With idempotency_key, whether the
        report sent under it was recorded. A refused report is not in this history: kaiten_get_audit_trail lists
        those. A combined entitlement has no history of its own: read its sources'."""
        islug, eslug = shapes.slug(instance, "instance"), shapes.slug(entitlement, "entitlement")
        key = shapes.idempotency_key(idempotency_key) if idempotency_key is not None else None
        rkey = shapes.resource_key(resource) if resource is not None else None
        k = sdk.kaiten()
        try:
            reports = await sdk.require(
                k.instances.list_usage_reports(
                    islug,
                    eslug,
                    from_=shapes.parse_time(since, "since") if since else None,
                    transaction_id=key,
                    resource_key=rkey,
                    limit=WALK,
                ),
                f"instance {islug!r} or entitlement {eslug!r}",
            )
        except EntitlementIsCombinedError as e:
            definition = await sdk.get_or_none(k.entitlements.get(eslug))
            sources = shapes.sources_text(definition) if definition else "its sources"
            raise ToolError(
                f"{eslug} is combined: its usage is the weighted sum of {sources}, computed when read, so it "
                "has no usage history of its own. Read the history of each source with "
                f"kaiten_get_usage_reports(entitlement=<source>). ({e.code})"
            ) from e
        cut = [
            f"only the first {WALK} reports of the range were read, oldest first: pass a later since "
            "to reach the latest"
        ]
        return shapes.drop_none(
            {
                "instance": islug,
                "entitlement": eslug,
                "resource": rkey,
                "reports": [shapes.usage_report(r) for r in reversed(reports[-limit:])],
                "more": len(reports) > limit or None,
                "notes": cut if len(reports) == WALK else None,
            }
        )

    if not writes:
        return

    @mcp.tool(title="Report usage", annotations={**WRITE, "idempotentHint": False})
    async def kaiten_report_usage(
        instance: Annotated[str, Field(description="Instance slug")],
        entitlement: Annotated[str, Field(description="Metered entitlement slug")],
        amount: Annotated[float, Field(description="Quantity to report")],
        behavior: Annotated[
            UsageBehavior,
            Field(
                description="append: an event of this size, aggregated by the entitlement's method (SUM, COUNT, LATEST...). set: replace the current value"
            ),
        ],
        metadata: Annotated[
            dict[str, Any] | None, Field(description="Context recorded with the report")
        ] = None,
        idempotency_key: Annotated[
            str | None,
            Field(
                description=(
                    "The id of the business event the report counts: 1 to 128 letters, digits, '.', '_', ':' "
                    "or '-', e.g. 'llm-call-9f2c:tokens'. Kaiten counts it once per instance and entitlement "
                    "(and resource) within its idempotency window (35 days by default): sent again with the same "
                    "behavior and amount, the report counts nothing more"
                )
            ),
        ] = None,
        resource: Annotated[
            str | None,
            Field(
                description=(
                    "Required for an entitlement that counts per resource (limit_scope RESOURCE), refused for any "
                    "other: the resource the usage counts for, your own key for the object (a project, a site, a "
                    "workspace): 1 to 128 letters, digits, '.', '_', ':' or '-', e.g. 'project:4812'. Its first "
                    "accepted report opens its counter; every resource is measured against the same limit"
                )
            ),
        ] = None,
    ) -> dict:
        """Report consumption of a metered entitlement for an instance, and say where it now stands against its limit.
        A report the grant refuses (past a hard limit, or past the overage allowance) comes back with status
        'rejected' and is not recorded. Without an idempotency_key, each call is a separate report: never repeat one
        that answered. With one, a repeat is safe: Kaiten answers it 'unchanged' and replayed, having counted it
        once, and refuses ('rejected') a key already spent on a report of another behavior or amount.
        An entitlement that counts per resource is reported for one resource at a time (resource=...), and the
        answer is that resource's counter; a report that would open a resource past the ceiling of resources is
        'rejected', and kaiten_delete(kind='entitlement_resource') frees a place. A combined entitlement takes no
        report: report on its sources."""
        key = shapes.idempotency_key(idempotency_key) if idempotency_key is not None else None
        rkey = shapes.resource_key(resource) if resource is not None else None
        k = sdk.kaiten()
        inst = await views.instance(instance)
        eslug = shapes.slug(entitlement, "entitlement")
        snap = await views.snapshot([inst], ai_enabled=ai_enabled)
        definition = snap.entitlements.get(eslug)
        if shapes.is_combined(definition):
            raise ToolError(
                f"{eslug} is combined: its usage is the weighted sum of {shapes.sources_text(definition)}, "
                "computed when read, and it takes no report. Report on its sources instead; nothing was sent."
            )
        prior = next(
            (u for u in snap.usage.get(inst.slug, []) if u.entitlement_slug == eslug), None
        )
        if prior is None:
            raise ToolError(
                f"Instance {inst.slug} does not hold {eslug!r}: neither its License {inst.license_slug}, an add-on "
                "nor an exception grants it; nothing to report against."
            )
        ai_policy.require_available(prior, enabled=ai_enabled, definition=definition)
        if prior.value.type != "number":
            raise ToolError(
                f"{eslug} is a {definition.type if definition else prior.value.type} entitlement: only NUMBER and "
                "NUMBER_AI_CREDIT are metered."
            )
        if ai_policy.is_ai(prior, definition) and behavior != "append":
            raise ToolError(
                "AI credit adjustments accept only append; use kaiten_report_ai_usage for model quantities."
            )
        per_resource = (
            shapes.is_per_resource(definition) or getattr(prior, "resources", None) is not None
        )
        if per_resource and rkey is None:
            raise ToolError(
                f"{eslug} counts per resource: one counter per project, site or workspace of the instance, each "
                "against the same limit. Pass resource=<your key for the object> to say which one this usage "
                "counts for; nothing was sent."
            )
        if not per_resource and rkey is not None:
            raise ToolError(
                f"{eslug} counts per instance (limit_scope INSTANCE): it has no resources. Report without "
                "resource; nothing was sent."
            )
        if rkey is not None:
            prior = await k.instances.get_resource_usage(inst.slug, eslug, rkey)
        target = {"instance": inst.slug, "entitlement": eslug}
        if rkey is not None:
            target["resource"] = rkey
        warn = definition.warning_threshold_percent if definition else None
        before = shapes.effective_usage(prior, warn)

        def rejected(e: Any, note: str) -> dict:
            return shapes.report(
                "rejected",
                "usage",
                {**target, **before},
                reason=f"{e.code}: {e.detail}",
                notes=[note],
            )

        try:
            result = await k.instances.report_usage_detailed(
                inst.slug,
                eslug,
                amount,
                behavior=behavior,
                metadata=metadata,
                transaction_id=key,
                resource_key=rkey,
            )
        except TransactionIdReusedError as e:
            return rejected(
                e,
                f"idempotency_key {key!r} was already spent on a report of another behavior or amount: "
                "nothing was recorded. Give this report a key of its own; kaiten_get_usage_reports "
                "shows the report recorded under it.",
            )
        except ThresholdExceededError as e:
            return rejected(
                e,
                "The report was refused and not recorded. Raise the grant, or move the instance to a bigger plan.",
            )
        except ResourceLimitReachedError as e:
            return rejected(
                e,
                f"The report would open a new resource past the ceiling of resources {eslug} may count on one "
                "instance: it was refused and no counter was opened. The resources already counted keep "
                "counting. Forget the counter of a resource that no longer exists with "
                "kaiten_delete(kind='entitlement_resource', ...) to free a place; "
                f"kaiten_get_usage(entitlement='{eslug}', instance='{inst.slug}', by_resource=true) lists them.",
            )
        except EntitlementIsCombinedError as e:
            return rejected(
                e,
                "A combined entitlement takes no report: report on its sources. Nothing was recorded.",
            )
        except UnprocessableEntityError as e:
            # The catalogue moved under us: Kaiten says whether a resource was required or not allowed.
            reason = (e.code or "").rpartition(".")[2]
            if reason not in ("ResourceKeyRequired", "ResourceKeyNotAllowed"):
                raise
            return rejected(
                e,
                "Nothing was recorded. "
                + (
                    "This entitlement counts per resource: report again with resource=<key>."
                    if reason == "ResourceKeyRequired"
                    else "This entitlement counts per instance: report again without resource."
                ),
            )
        reported = result.usage
        if result.replayed:
            # Kaiten answers a replay with the first report's answer, whose window may have closed
            # since: the usage read just before is where the instance stands.
            return shapes.report(
                "unchanged",
                "usage",
                {**target, **before},
                transaction_id=reported.transaction_id,
                replayed=True,
                **shapes.window(prior),
                notes=[
                    "Kaiten had already recorded this report under its idempotency_key: nothing was counted again"
                ],
            )
        after = shapes.effective_usage(reported, warn)
        notes = (
            [f"crossed from {before['state']} to {after['state']}"]
            if after["state"] != before["state"]
            else []
        )
        if result.metadata_dropped:
            notes.append("its metadata is over 4 KiB and was not stored; the report counted")
        return shapes.report(
            "recorded",
            "usage",
            {**target, **after},
            before=before.get("used"),
            transaction_id=reported.transaction_id,
            replayed=False,
            **shapes.window(reported),
            notes=notes,
        )
