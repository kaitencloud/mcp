# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""How Kaiten resources are shown to an agent, and how its inputs are read.

The SDK's models carry everything a console needs: ids, audit users,
timestamps. An agent reasons better over less, so every tool projects a model
onto the fields that carry meaning and names it by slug -- the identifier
every tool accepts back. The enforcement arithmetic is the SDK's own
(``kaitencloud.usage``), so a limit reads here exactly as the server applies it.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastmcp.exceptions import ToolError
from kaitencloud import usage as enforcement

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._:-]{1,128}")
# A resource of an entitlement that counts per resource: the vendor's own key for the object.
RESOURCE_KEY = re.compile(r"[A-Za-z0-9._:-]{1,128}")
UNLIMITED = enforcement.UNLIMITED
METERED = ("NUMBER", "NUMBER_AI_CREDIT")


def slug(value: str, what: str = "slug") -> str:
    value = (value or "").strip()
    if not SLUG.match(value) or len(value) > 100:
        raise ToolError(
            f"{what} {value!r} is not a Kaiten slug: lowercase letters, digits and dashes, "
            "2-100 characters, starting and ending with a letter or digit."
        )
    return value


def idempotency_key(value: str) -> str:
    """A usage report's idempotency key. Kaiten matches it exactly, so it is never trimmed."""
    if not IDEMPOTENCY_KEY.fullmatch(value):
        raise ToolError(
            f"idempotency_key {value!r} is not a Kaiten idempotency key: 1 to 128 letters, digits, "
            "'.', '_', ':' or '-', e.g. 'llm-call-9f2c:tokens'."
        )
    return value


def resource_key(value: str) -> str:
    """A resource's key. Kaiten matches it exactly and case-sensitively, so it is never trimmed."""
    if not RESOURCE_KEY.fullmatch(value or "") or value in (".", ".."):
        raise ToolError(
            f"resource {value!r} is not a resource key: 1 to 128 letters, digits, '.', '_', ':' or "
            "'-', matched exactly and case-sensitively, never '.' or '..', e.g. 'project:4812'. It "
            "is your own identifier for the object (a project, a site, a workspace) the usage counts for."
        )
    return value


def is_combined(e: Any) -> bool:
    """Whether a catalogue entitlement is combined: the weighted sum of other entitlements' usage."""
    return getattr(e, "usage_source", None) == "COMBINED_USAGE"


def is_per_resource(e: Any) -> bool:
    """Whether a catalogue entitlement keeps one counter per resource of an instance."""
    return getattr(e, "limit_scope", None) == "RESOURCE"


def sources_of(e: Any) -> list[dict[str, Any]]:
    """A combined entitlement's sources, each with its weight, as the catalogue holds them."""
    return [
        {"entitlement": s.entitlement_slug, "weight": s.weight}
        for s in getattr(e, "sources", None) or []
    ]


def sources_text(e: Any) -> str:
    """A combined entitlement's sources in a sentence: 'orders (x1), reservations (x0.5)'."""
    return ", ".join(f"{s.entitlement_slug} (x{s.weight})" for s in e.sources or []) or "none"


def drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


# --- time -------------------------------------------------------------------


def now() -> datetime:
    return datetime.now(UTC)


def rfc3339(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value: str, what: str = "date") -> datetime:
    """Accept '2027-01-31', '2027-01-31T12:00:00Z' or any ISO 8601 timestamp."""
    raw = value.strip()
    try:
        if len(raw) == 10:
            d = date.fromisoformat(raw)
            return datetime(d.year, d.month, d.day, tzinfo=UTC)
        t = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except ValueError as e:
        raise ToolError(f"{what} {value!r} is not an ISO 8601 date or timestamp") from e


def as_time(value: datetime | str | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def iso(value: datetime | str | None) -> str | None:
    t = as_time(value)
    return rfc3339(t) if t else None


def days_until(value: datetime | str | None) -> int | None:
    t = as_time(value)
    return None if t is None else (t - now()).days


def plus_days(t: datetime, days: int) -> datetime:
    return t + timedelta(days=days)


# --- values and limits ------------------------------------------------------


def plain(value: Any) -> Any:
    """Unwrap a typed entitlement value ({type, value[, event_count]}) to the value itself."""
    if value is None:
        return None
    if isinstance(value, dict):
        return value.get("value", value)
    return getattr(value, "value", value)


def grant_value(raw: Any) -> Any:
    """Read a grant value an agent wrote: 'unlimited' is the SDK's UNLIMITED sentinel."""
    return UNLIMITED if raw == "unlimited" else raw


def usage_state(
    used: float | None,
    limit: float | None,
    overage_percent: int | None = None,
    warning_percent: int | None = None,
) -> dict[str, Any]:
    """Where a metered usage stands against its grant.

    States: ok; warning (at or past the entitlement's warning threshold);
    at_limit (exactly the included value); overage (past the value, within the
    grant's allowance); over (past what the server accepts); unlimited.
    """
    used = used or 0
    if limit is None:
        return {"used": used, "limit": None, "state": "not_granted"}
    if enforcement.is_unlimited(limit) or overage_percent == UNLIMITED:
        # The numbers behind it, as Kaiten gives them: -1 and -1.
        return {
            "used": used,
            "limit": "unlimited",
            "raw_limit": limit,
            "overage_percent": overage_percent,
            "state": "unlimited",
        }
    out: dict[str, Any] = {"used": used, "limit": limit}
    pct = enforcement.percentage_used(limit, used)
    out["percent"] = round(pct, 1) if pct is not None else None
    if enforcement.is_soft_limit(limit, overage_percent):
        out["hard_ceiling"] = enforcement.maximum_allowed_usage(limit, overage_percent)
    if not enforcement.accepts(limit, used, overage_percent):
        state = "over"
    elif used > limit:
        state = "overage"
    elif used == limit:
        state = "at_limit"
    elif warning_percent and pct is not None and pct >= warning_percent:
        state = "warning"
    else:
        state = "ok"
    out["state"] = state
    return out


def effective_usage(u: Any, warning_percent: int | None = None) -> dict[str, Any]:
    """A usage read against the limit Kaiten enforces on the instance.

    That limit is the read's own: the License's grant with the instance's add-ons, voucher boosts
    and entitlement exception applied, and the allowance that goes with it -- never the License's
    grant alone. limit_includes names the layers above the License that apply to it.
    """
    wire = u.to_dict()  # the wire shape, members this SDK does not type yet included
    out = usage_state(
        plain(wire.get("value")),
        plain(wire.get("limit")),
        wire.get("limitCapExceededOveragePercent"),
        warning_percent,
    )
    layers = wire.get("provenance") or {}
    above = [
        name
        for key, name in (("addons", "add-ons"), ("boosts", "vouchers"), ("exception", "exception"))
        if layers.get(key)
    ]
    if above:
        out["limit_includes"] = above
    if wire.get("resourceKey"):
        out["resource"] = wire["resourceKey"]
    resources = wire.get("resources")
    if resources is not None:
        # Per resource: used is the highest resource's counter, and limit each resource's.
        out["resources"] = {"count": resources.get("count"), "at_limit": resources.get("atLimit")}
    if wire.get("sources") is not None:
        # Combined: used is the weighted sum of the sources' usage, limit of their limits.
        out["enforced"] = False
        out["sources"] = [
            {
                "entitlement": src.get("entitlementSlug"),
                "weight": src.get("weight"),
                "used": src.get("usage"),
                "limit": "unlimited"
                if enforcement.is_unlimited(src.get("limit"))
                else src.get("limit"),
            }
            for src in wire["sources"]
        ]
    return out


def resource_usage(r: Any, u: Any, warning_percent: int | None = None) -> dict:
    """One resource of a per-resource entitlement, against the limit of the instance's usage read u.

    Every resource is measured against the entitlement's effective limit on the instance, with the
    same overage allowance: raising the limit raises it for each of them.
    """
    wire = u.to_dict()
    out = {
        "resource": r.resource_key,
        **usage_state(
            plain(r.value),
            plain(wire.get("limit")),
            wire.get("limitCapExceededOveragePercent"),
            warning_percent,
        ),
    }
    out.update(window(r))
    return out


def window(u: Any) -> dict[str, str]:
    """The usage window a usage read or report counts in; none for a lifetime counter."""
    return drop_none(
        {"period_start": iso(u.current_period_start), "resets_at": iso(u.current_period_end)}
    )


ATTENTION_STATES = {"warning", "at_limit", "overage", "over"}


# --- projections ------------------------------------------------------------


def customer(c: Any) -> dict:
    return drop_none(
        {
            "slug": c.slug,
            "name": c.name,
            "domain": c.domain,
            "external_customer_id": c.external_customer_id,
            "billing_email": c.billing_email,
            "integrations": {
                k: getattr(v, "external_id", v) for k, v in (c.integrations or {}).items()
            }
            or None,
        }
    )


def instance(i: Any) -> dict:
    return drop_none(
        {
            "slug": i.slug,
            "name": i.name,
            "description": i.description or None,
            "customer": i.customer_slug,
            "license": i.license_slug,
            "deployment_zone": i.deployment_zone_slug,
            "status": i.status,
            "lifecycle_stage": i.lifecycle_stage,
            "license_start": iso(i.start_license_date),
            "license_end": iso(i.end_license_date),
            "license_days_left": days_until(i.end_license_date),
            "metadata": i.metadata or None,
        }
    )


def license_(lic: Any, plan: str | None = None) -> dict:
    return drop_none(
        {
            "slug": lic.slug,
            "name": lic.name,
            "plan": plan or lic.family_slug,
            "version": lic.version,
            "version_name": lic.version_name,
            "type": lic.type,
            "state": lic.lifecycle_state,
            "is_default": lic.is_default,
            "description": lic.description or None,
            # How the version is sold. CUSTOM, a new plan's default, is never sold self-serve.
            "pricing": lic.pricing_type,
            "requires_payment_method": lic.requires_payment_method,
            "trial_days": lic.trial_period_days,
            "self_serve_cta_url": lic.self_serve_cta_url,
        }
    )


def plan_settings(f: Any) -> dict:
    """A plan's own settings: its License family's, the same for every version of it."""
    return drop_none(
        {
            "plan": f.slug,
            "public": f.is_public,
            "fallback_plan": f.fallback_license_family_slug,
            "trial_end_without_payment_method": f.trial_end_without_payment_method,
            "trial_reminder_days": f.trial_reminder_days,
        }
    )


def listed_version(f: Any) -> str | None:
    """The version a public plan's public catalogue offers: its default, which Kaiten keeps PUBLISHED.

    None when the plan is private or has no default. The plan's current version is no guide on its
    own: without a default it is the highest PUBLISHED version, which the catalogue does not list.
    """
    current = f.current_version
    return current.slug if f.is_public and current is not None and current.is_default else None


def entitlement(e: Any) -> dict:
    return drop_none(
        {
            "slug": e.slug,
            "name": e.name,
            "type": e.type,
            "description": e.description or None,
            "aggregation": e.aggregation_method,
            "reset_period": e.reset_period,
            "reset_anchor": e.reset_anchor,
            "unit": e.unit_plural or e.unit_singular,
            "warning_threshold_percent": e.warning_threshold_percent or None,
            "user_facing": e.user_facing,
            "groups": [g.slug for g in e.entitlement_groups or []] or None,
            # INSTANCE: one counter per instance; RESOURCE: one per resource of an instance.
            "limit_scope": getattr(e, "limit_scope", None),
            # CALCULATED_USAGE: reported; COMBINED_USAGE: the weighted sum of its sources.
            "usage_source": getattr(e, "usage_source", None),
            "sources": sources_of(e) or None,
        }
    )


def grant(g: Any) -> dict:
    value = plain(g.value)
    out: dict[str, Any] = {
        "entitlement": g.entitlement_slug,
        "type": g.entitlement_type,
        "value": value,
    }
    pct = g.limit_cap_exceeded_overage_percent
    if g.entitlement_type in METERED:
        if enforcement.is_unlimited(value):
            # The numbers Kaiten stores for it, as it stores them: -1 and -1.
            out.update(value="unlimited", raw_value=value, overage_percent=pct)
        elif enforcement.is_soft_limit(value, pct):
            out["overage_percent"] = pct
        else:
            out["limit"] = "hard"
    return out


def zone(z: Any) -> dict:
    return drop_none(
        {
            "slug": z.slug,
            "name": z.name,
            "type": z.type,
            "description": z.description or None,
            "metadata": z.metadata or None,
        }
    )


def release(r: Any) -> dict:
    return drop_none(
        {
            "slug": r.slug,
            "version": r.version,
            "description": r.description or None,
            "created_at": iso(r.created_at),
            "components": [f"{c.name}@{c.version}" for c in r.components or []] or None,
        }
    )


def usage_report(r: Any) -> dict:
    """A report Kaiten accepted, as its usage history keeps it: the numbers are its exact decimals."""
    return drop_none(
        {
            "at": iso(r.reported_at),
            "behavior": r.behavior,
            "amount": r.reported_value,
            "before": r.value_before,
            "after": r.value_after,
            "limit": "unlimited" if r.limit_value is None else r.limit_value,
            "transaction_id": r.transaction_id,
            "resource": r.resource_key,
            "metadata": r.properties,
        }
    )


# --- write reports ----------------------------------------------------------


def changes(before: dict, after: dict) -> dict[str, dict[str, Any]]:
    """Field-by-field difference between two flat projections."""
    return {
        key: {"from": before.get(key), "to": after.get(key)}
        for key in sorted(set(before) | set(after))
        if before.get(key) != after.get(key)
    }


def merge_map(current: dict | None, patch: dict | None) -> dict:
    """Merge patch into current; a key set to null is removed."""
    merged = dict(current or {})
    for key, value in (patch or {}).items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged


def report(
    status: str,
    kind: str,
    resource: dict | None,
    *,
    changes: dict | None = None,
    notes: list[str] | None = None,
    **extra: Any,
) -> dict:
    """The answer every write gives: what happened, to what, and what changed.

    status is created, updated, unchanged, recorded, deleted, rejected or
    preview. 'unchanged' is a real outcome, not a failure: the resource was
    already in the requested state and nothing was written. 'rejected' means
    Kaiten (or a pre-flight check) refused, and nothing was written either.
    """
    out: dict[str, Any] = {"status": status, "kind": kind}
    if resource is not None:
        out[kind] = resource
    if changes:
        out["changes"] = changes
    out.update(drop_none(extra))
    if notes:
        out["notes"] = notes
    return out
