# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""The catalog: entitlements (what can be sold) and plans (what is sold).

A plan is a license family; each of its versions is a license carrying grants,
one value per entitlement. Instances sit on one exact version, so editing a
version in place changes every instance on it at once, while publishing a new
version changes nobody until an instance is moved to it.
"""

from __future__ import annotations

import asyncio
import re
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from kaitencloud import CellsToDecideError, PermissionDeniedError
from kaitencloud.types import (
    AggregationMethod,
    EntitlementType,
    LicenseType,
    LimitScope,
    PricingType,
    ResetAnchor,
    ResetPeriod,
)
from pydantic import Field

from .. import ai_policy, sdk, shapes, views
from . import READ, WRITE

GrantSpec = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Grants by entitlement slug. A value is a number (NUMBER: -1 or 'unlimited' for no cap), true/false "
            "(BOOLEAN), or an object (CONFIG); or {'value': v, 'overage_percent': p} where p=0 is a hard limit and "
            "p>0 lets usage run p% past the value. null removes the grant."
        )
    ),
]


def _parse_grant(spec: Any) -> tuple[Any, int | None]:
    if isinstance(spec, dict) and "value" in spec and set(spec) <= {"value", "overage_percent"}:
        value, overage = shapes.grant_value(spec["value"]), spec.get("overage_percent")
    else:
        value, overage = shapes.grant_value(spec), None
    if isinstance(value, int | float) and not isinstance(value, bool) and value == shapes.UNLIMITED:
        overage = shapes.UNLIMITED
    elif overage is not None and (type(overage) is not int or overage < 0):
        raise ToolError("overage_percent must be a non-negative integer.")
    return value, overage


def _check_type(ent: Any, value: Any) -> None:
    kind = ent.type or "BOOLEAN"
    ok = (
        isinstance(value, bool)
        if kind == "BOOLEAN"
        else isinstance(value, dict)
        if kind == "CONFIG"
        else isinstance(value, int | float) and not isinstance(value, bool)
    )
    if not ok:
        expected = {"BOOLEAN": "true or false", "CONFIG": "a JSON object"}.get(
            kind, "a number (-1 or 'unlimited' for no cap)"
        )
        raise ToolError(f"{ent.slug} is a {kind} entitlement: its value must be {expected}.")


async def _prepare_grants(
    grants: dict[str, Any], existing: dict[str, Any], *, ai_enabled: bool, creating: bool = False
) -> dict[str, tuple[Any, int | None] | None]:
    """Validate the entire patch before a license or any grant is written.

    Keep canonical grants separate from visible projections: omitted grants are
    unchanged, including relations hidden from operational discovery.
    """
    if not grants:
        return {}
    catalog = {e.slug: e for e in await sdk.kaiten().entitlements.list()}
    prepared = {}
    for raw_slug, spec in grants.items():
        ent_slug = shapes.slug(raw_slug, "entitlement")
        definition = catalog.get(ent_slug)
        cur = existing.get(ent_slug)
        ai_policy.require_available(cur, enabled=ai_enabled, definition=definition)
        if definition is None:
            if creating and spec is None and cur is None:
                continue  # Creation has nothing to remove; preserve the ordinary null no-op.
            raise ToolError(
                f"No entitlement {ent_slug!r}. Create it with kaiten_save_entitlement first."
            )
        if spec is None:
            prepared[ent_slug] = None
        else:
            if shapes.is_combined(definition):
                raise ToolError(
                    f"{ent_slug} is combined: its usage is the weighted sum of "
                    f"{shapes.sources_text(definition)}, and its limit the weighted sum of theirs, so it is "
                    "never granted. Grant its sources instead; nothing was written."
                )
            value, overage = _parse_grant(spec)
            _check_type(definition, value)
            prepared[ent_slug] = (value, overage)
    return prepared


async def _apply_grants(
    license_slug: str, prepared: dict[str, tuple[Any, int | None] | None], existing: dict[str, Any]
) -> dict[str, dict]:
    """Apply an already validated patch without deriving writes from a filtered view."""
    k = sdk.kaiten()
    diff: dict[str, dict] = {}
    for ent_slug, spec in prepared.items():
        cur = existing.get(ent_slug)
        if spec is None:
            if cur is not None:
                await k.licenses.delete_entitlement(license_slug, ent_slug)
                diff[ent_slug] = {"from": shapes.grant(cur), "to": None}
            continue
        value, overage = spec
        if cur is None:
            await k.licenses.associate_entitlement(
                license_slug, ent_slug, value, overage_percent=overage
            )
        else:
            if overage is None:
                overage = cur.limit_cap_exceeded_overage_percent
            if (
                shapes.plain(cur.value) == value
                and cur.limit_cap_exceeded_overage_percent == overage
            ):
                continue
            await k.licenses.update_entitlement(
                license_slug, ent_slug, value, overage_percent=overage
            )
        after = await k.licenses.get_entitlement(license_slug, ent_slug)
        diff[ent_slug] = {"from": shapes.grant(cur) if cur else None, "to": shapes.grant(after)}
    return diff


async def _grants_of(license_slug: str) -> dict[str, Any]:
    return {
        g.entitlement_slug: g for g in await sdk.kaiten().licenses.list_entitlements(license_slug)
    }


WEIGHT = re.compile(r"[0-9]{1,8}(\.[0-9]{1,10})?")


def _weight(raw: Any, source: str) -> str:
    """A source's weight as the exact decimal Kaiten stores: 0.4 is '0.4', never 0.40000000000000002."""
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        raise ToolError(f"The weight of {source} must be a number or a decimal string, e.g. 0.5.")
    try:
        text = format(Decimal(str(raw).strip()), "f")
    except InvalidOperation:
        text = ""
    if not WEIGHT.fullmatch(text) or Decimal(text) <= 0:
        raise ToolError(
            f"The weight of {source}, {raw!r}, is not one Kaiten takes: strictly positive, up to 8 "
            "integer digits and 10 decimals, e.g. 1, 0.5 or '0.0001'."
        )
    return text


async def _sources(
    sources: dict[str, Any], catalog: dict[str, Any], *, ai_enabled: bool
) -> list[dict[str, str]]:
    """A combined entitlement's sources, checked against the catalogue before anything is written."""
    if len(sources) < 2:
        raise ToolError(
            "A combined entitlement sums at least two sources: pass sources={'<entitlement>': weight, ...}."
        )
    out = []
    for raw_slug, raw_weight in sources.items():
        src = shapes.slug(raw_slug, "source entitlement")
        definition = catalog.get(src)
        if definition is None:
            raise ToolError(f"No entitlement {src!r} to combine. Create it first.")
        ai_policy.require_available(definition, enabled=ai_enabled)
        if shapes.is_combined(definition) or shapes.is_per_resource(definition):
            raise ToolError(
                f"{src} cannot be a source: a combined entitlement sums counters that apply to the whole "
                f"instance, and {src} "
                + (
                    "is combined itself."
                    if shapes.is_combined(definition)
                    else "counts per resource."
                )
            )
        out.append({"entitlementSlug": src, "weight": _weight(raw_weight, src)})
    return out


# How a version is sold, which a public catalogue offers and a checkout charges: the SDK's argument
# names, each also the License attribute that holds it.
TERMS = ("pricing_type", "requires_payment_method", "trial_period_days", "self_serve_cta_url")
SELF_SERVE = ("FREE", "PAID")


def _terms(
    pricing: str | None,
    requires_payment_method: bool | None,
    trial_days: int | None,
    self_serve_cta_url: str | None,
) -> dict[str, Any]:
    """The terms an agent passed, by the SDK's names; those it did not pass are left out."""
    return shapes.drop_none(
        {
            "pricing_type": pricing,
            "requires_payment_method": requires_payment_method,
            "trial_period_days": trial_days,
            "self_serve_cta_url": self_serve_cta_url,
        }
    )


def _stored(term: str, value: Any) -> Any:
    """A term as a License holds it: a 0-day trial is no trial, and an empty URL no URL."""
    if (term, value) in (("trial_period_days", 0), ("self_serve_cta_url", "")):
        return None
    return value


def _unpriced_note(terms: dict[str, Any]) -> list[str]:
    """What a version just created still lacks to be sold self-serve: no version starts with prices."""
    if terms.get("pricing_type") not in SELF_SERVE:
        return []
    return [
        "it has no price yet: a FREE or PAID version is sold self-serve with a default flat fee "
        "(kaiten_save_prices), and a PAID one only where a provider captures payment methods "
        "(kaiten_get_billing)"
    ]


async def entitlement_notes(
    license_slug: str, *, ai_enabled: bool, definitions: dict[str, Any] | None = None
) -> list[Any]:
    """The working notes on a version's cells, written in the console's License matrix.

    None on a Kaiten older than 26.12.0, which has no notes: an empty list then.
    """
    notes = await sdk.get_or_none(sdk.kaiten().licenses.get_entitlement_notes(license_slug))
    return [
        n
        for n in notes or []
        if ai_policy.visible(
            None, enabled=ai_enabled, definition=(definitions or {}).get(n.entitlement_slug)
        )
    ]


async def cell_definitions(*, ai_enabled: bool) -> dict[str, Any] | None:
    """The catalogue by slug, which tells the AI credit pools among the License matrix's cells.

    A note or a mark names an entitlement and carries no type. With AI entitlements visible, nothing
    is hidden and nothing is read: {}. The stricter projection classifies them from the catalogue,
    and gets None when the token cannot read it: then no cell can be shown.
    """
    if ai_enabled:
        return {}
    try:
        return {e.slug: e for e in await sdk.kaiten().entitlements.list()}
    except PermissionDeniedError:
        return None


# Why a plan view, or a refused publication, shows no cell: the stricter projection could not
# tell the AI credit pools among them.
CELLS_UNAVAILABLE = (
    "The cells still to decide and the notes are not shown: telling the AI credit entitlements "
    "among them apart takes reading the catalogue (read:entitlements), which this token cannot."
)


def note_row(n: Any) -> dict[str, Any]:
    return shapes.drop_none(
        {
            "entitlement": n.entitlement_slug,
            "note": n.note or None,  # empty when the cell is only marked
            "to_decide": True if n.to_decide else None,
            "by": n.updated_by.name if n.updated_by else None,
            "at": shapes.iso(n.updated_at),
        }
    )


async def _version_view(
    lic: Any,
    instances: list[Any],
    *,
    list_instances: bool,
    plan: str | None,
    ai_enabled: bool = False,
    definitions: dict[str, Any] | None = None,
    with_notes: bool = False,
    with_marks: bool = False,
) -> dict:
    """A version with its grants and instances.

    with_marks reads, on a DRAFT, the cells still to decide (only a draft carries any); with_notes
    reads every note of the version, whatever its state. Neither key appears when there is nothing.
    """
    out = shapes.license_(lic, plan)
    if with_notes or (with_marks and lic.lifecycle_state == "DRAFT"):
        cells = await entitlement_notes(lic.slug, ai_enabled=ai_enabled, definitions=definitions)
        undecided = [n.entitlement_slug for n in cells if n.to_decide]
        if undecided:
            out["to_decide"] = undecided
        if with_notes and cells:
            out["entitlement_notes"] = [note_row(n) for n in cells]
    # LicenseEntitlement.entitlementType is the original catalogue discriminator;
    # even older SDKs retain unknown string values. Do not require a new catalogue
    # read permission merely to render a license view (including after a write).
    out["grants"] = [
        shapes.grant(g)
        for g in (await _grants_of(lic.slug)).values()
        if ai_policy.visible(
            g, enabled=ai_enabled, definition=(definitions or {}).get(g.entitlement_slug)
        )
    ]
    on_it = [i.slug for i in instances if i.license_slug == lic.slug]
    if list_instances:
        out["instances"] = on_it
    else:
        out["instance_count"] = len(on_it)
    return out


def register(mcp: FastMCP, *, writes: bool, ai_enabled: bool = False) -> None:
    @mcp.tool(title="Get the catalog", annotations=READ)
    async def kaiten_get_catalog(
        plan: Annotated[
            str | None,
            Field(
                description="A plan (license family slug): show every version with its state, instances and grants"
            ),
        ] = None,
        notes: Annotated[
            bool,
            Field(
                description=(
                    "Also read the working notes people wrote on each version's cells (an entitlement of a "
                    "version) in the console's License matrix: why a cell is what it is, or what is still "
                    "open. One more read per version shown"
                )
            ),
        ] = False,
    ) -> dict:
        """What the organization sells. Without a plan: the entitlement catalog (with groups) and every plan's
        current version with its grants, as a plan comparison; a public plan says whether its public catalogue
        lists it, which takes a default version: without one, the current version is the highest PUBLISHED one,
        and nothing is listed. With a plan: its settings (public listing and the version listed, fallback plan,
        how its trials end) and its versions, oldest first, each with its lifecycle state, how it is sold, the
        instances on it, and its grants. A DRAFT version lists under to_decide the entitlements its License matrix
        still marks to decide: it cannot be published until each is granted (kaiten_save_license, which clears the
        mark) or the mark is lifted in the console. With notes=true, each version also carries its
        entitlement_notes: {entitlement, note, to_decide, by, at}. Notes and marks are written in the console
        only; no tool writes them. Where AI credit entitlements are hidden and the token cannot read the catalogue,
        to_decide_unavailable says why no cell is shown."""
        k = sdk.kaiten()
        instances = await k.instances.list()
        if plan:
            fam = await sdk.require(
                k.license_families.get(shapes.slug(plan, "plan"), include_versions=True),
                f"plan {plan!r}",
            )
            versions = sorted(fam.versions or [], key=lambda v: int(v.version))
            # Notes carry no type: the stricter projection classifies them from the catalogue, read
            # only when there are cells to show. A token that cannot read it still reads the plan,
            # without the cells, as before there were any: the grants carry their own type.
            hide: dict[str, Any] | None = {}
            if notes or any(v.lifecycle_state == "DRAFT" for v in versions):
                hide = await cell_definitions(ai_enabled=ai_enabled)
            cells = hide is not None
            return {
                **shapes.plan_settings(fam),
                **({"listed_version": shapes.listed_version(fam)} if fam.is_public else {}),
                "current_version": fam.current_version.slug if fam.current_version else None,
                "versions": await views.gather_bounded(
                    _version_view(
                        v,
                        instances,
                        list_instances=True,
                        plan=fam.slug,
                        ai_enabled=ai_enabled,
                        definitions=hide or None,
                        with_notes=notes and cells,
                        with_marks=cells,
                    )
                    for v in versions
                ),
                **({} if cells else {"to_decide_unavailable": CELLS_UNAVAILABLE}),
            }
        ents, groups, families = await asyncio.gather(
            k.entitlements.list(), k.entitlement_groups.list(), k.license_families.list()
        )
        definitions = {e.slug: e for e in ents}
        served = [f for f in families if f.current_version]
        current = await views.gather_bounded(
            _version_view(
                f.current_version,
                instances,
                list_instances=False,
                plan=f.slug,
                ai_enabled=ai_enabled,
                definitions=definitions,
                with_notes=notes,
            )
            for f in served
        )
        by_family = {f.slug: {**v, "plan": f.slug} for f, v in zip(served, current, strict=True)}
        return {
            "entitlements": [
                shapes.entitlement(e) for e in ents if ai_policy.visible(e, enabled=ai_enabled)
            ],
            "entitlement_groups": [{"slug": g.slug, "name": g.name} for g in groups],
            "plans": [
                shapes.drop_none(
                    {
                        "plan": f.slug,
                        "public": f.is_public,
                        "listed": shapes.listed_version(f) is not None if f.is_public else None,
                        "fallback_plan": f.fallback_license_family_slug,
                        "versions": f.version_count,
                        "current": by_family.get(f.slug),
                    }
                )
                for f in families
            ],
        }

    if not writes:
        return

    async def kaiten_save_entitlement(
        entitlement: Annotated[
            str, Field(description="Entitlement slug. Created when it does not exist yet")
        ],
        name: Annotated[str | None, Field(description="Display name (required to create)")] = None,
        type: Annotated[
            EntitlementType | None,
            Field(
                description="BOOLEAN feature, NUMBER quota, NUMBER_AI_CREDIT, or CONFIG value. Set at creation"
            ),
        ] = None,
        description: str | None = None,
        aggregation: Annotated[
            AggregationMethod | None,
            Field(description="How reports combine, for metered types (defaults to SUM)"),
        ] = None,
        reset_period: Annotated[
            ResetPeriod | None,
            Field(description="Usage resets every period; omit for a lifetime quota"),
        ] = None,
        reset_anchor: Annotated[
            ResetAnchor | None,
            Field(description="Periods align on the calendar or on each license's start"),
        ] = None,
        unit_singular: str | None = None,
        unit_plural: str | None = None,
        warning_threshold_percent: Annotated[
            int | None,
            Field(
                ge=0, le=100, description="Usage at this percentage of the limit raises a warning"
            ),
        ] = None,
        user_facing: Annotated[bool | None, Field(description="Shown to end customers")] = None,
        display_order: int | None = None,
        icon: str | None = None,
        groups: Annotated[
            list[str] | None,
            Field(
                description="The complete list of group slugs it belongs to; missing groups are created"
            ),
        ] = None,
        limit_scope: Annotated[
            LimitScope | None,
            Field(
                description=(
                    "What a NUMBER quota's limit applies to, set at creation and never changed. INSTANCE (the "
                    "default): one counter per instance. RESOURCE: one counter per resource of the instance (a "
                    "project, a site, a workspace), each measured against the same limit, reported with "
                    "kaiten_report_usage(resource=...). A per-resource entitlement cannot be priced as metered "
                    "usage, nor be a source of a combined one"
                )
            ),
        ] = None,
        sources: Annotated[
            dict[str, int | float | str] | None,
            Field(
                description=(
                    "Makes it a combined entitlement, set at creation: one figure that is the weighted sum of the "
                    "usage of other entitlements, e.g. {'orders': 1, 'reservations': 0.5} (a weight is what one "
                    "unit of the source is worth, up to 10 decimals). At least two NUMBER or AI credit "
                    "entitlements that count per instance, aggregated by SUM or COUNT, on one reset window, which "
                    "it takes. It is shown, never enforced: never granted, reported, priced or boosted. On an "
                    "existing combined entitlement, replaces its sources and weights as a whole, which re-values "
                    "what every instance reads at once"
                )
            ),
        ] = None,
    ) -> dict:
        """Define an entitlement in the catalog, or update the fields you pass on an existing one. groups sets its
        group membership exactly. Reports created / updated / unchanged with the changes.
        Two kinds are chosen at creation, for good: limit_scope='RESOURCE' keeps one counter per resource of an
        instance ("10 projects, each with at most 5 seats"), and sources makes a combined entitlement ("orders and
        reservations as one figure"), read per instance with kaiten_get_usage. To change either, create a new
        entitlement."""
        k = sdk.kaiten()
        eslug = shapes.slug(entitlement, "entitlement")
        given = shapes.drop_none(
            {
                "name": name,
                "description": description,
                "type": type,
                "aggregation_method": aggregation,
                "reset_period": reset_period,
                "reset_anchor": reset_anchor,
                "unit_singular": unit_singular,
                "unit_plural": unit_plural,
                "warning_threshold_percent": warning_threshold_percent,
                "user_facing": user_facing,
                "display_order": display_order,
                "icon": icon,
            }
        )
        if type == "NUMBER_AI_CREDIT" and not ai_enabled:
            raise ToolError("This entitlement type is not available in this MCP deployment.")
        cur = await sdk.get_or_none(k.entitlements.get(eslug))
        ai_policy.require_available(cur, enabled=ai_enabled)
        combined = sources is not None or shapes.is_combined(cur)
        if sources is not None and type is None and cur is None:
            type = "NUMBER"  # a combined entitlement is a NUMBER
            given["type"] = type
        effective_type = type or (cur.type if cur else None)
        effective_aggregation = aggregation or (cur.aggregation_method if cur else None) or "SUM"
        if effective_type == "NUMBER_AI_CREDIT" and effective_aggregation != "SUM":
            raise ToolError("NUMBER_AI_CREDIT entitlements require SUM aggregation.")
        if cur is not None and limit_scope and limit_scope != (cur.limit_scope or "INSTANCE"):
            raise ToolError(
                f"{eslug} counts per {(cur.limit_scope or 'INSTANCE').lower()}, which is set at creation and never "
                "changes. Create a new entitlement with the limit_scope you want; nothing was written."
            )
        if cur is not None and sources is not None and not shapes.is_combined(cur):
            raise ToolError(
                f"{eslug} is reported by your code, which is set at creation and never changes: it cannot become "
                "combined. Create a new entitlement with sources; nothing was written."
            )
        if combined:
            if effective_type not in (None, "NUMBER"):
                raise ToolError("A combined entitlement is a NUMBER entitlement.")
            if limit_scope == "RESOURCE":
                raise ToolError(
                    "A combined entitlement counts per instance: it sums counters that apply to the whole "
                    "instance, so it cannot count per resource."
                )
            if warning_threshold_percent:
                raise ToolError(
                    "A combined entitlement raises no warning: it is shown, never enforced. Leave "
                    "warning_threshold_percent out, or 0."
                )
        wanted_sources = None
        if sources is not None:
            catalog = {e.slug: e for e in await k.entitlements.list()}
            wanted_sources = await _sources(sources, catalog, ai_enabled=ai_enabled)
        if type == "NUMBER_AI_CREDIT" and limit_scope == "RESOURCE":
            raise ToolError("An AI credit pool counts per instance: it cannot count per resource.")
        status = "updated"
        if cur is None:
            if not name or not type:
                raise ToolError(
                    f"Entitlement {eslug!r} does not exist yet: pass name and type to create it."
                )
            if type in shapes.METERED:
                given.setdefault("aggregation_method", "SUM")
            extra: dict[str, Any] = {}
            if limit_scope:
                extra["limit_scope"] = limit_scope
            if wanted_sources is not None:
                extra.update(usage_source="COMBINED_USAGE", sources=wanted_sources)
            cur = await k.entitlements.create(slug=eslug, **given, **extra)
            status = "created"
        else:
            stored_sources = [
                {"entitlementSlug": src.entitlement_slug, "weight": src.weight}
                for src in cur.sources or []
            ]
            new_sources = wanted_sources is not None and [
                (x["entitlementSlug"], Decimal(x["weight"])) for x in wanted_sources
            ] != [(x["entitlementSlug"], Decimal(x["weight"] or "1")) for x in stored_sources]
            if new_sources or any(getattr(cur, f) != v for f, v in given.items()):
                fields = (
                    "name",
                    "description",
                    "type",
                    "aggregation_method",
                    "reset_period",
                    "reset_anchor",
                    "unit_singular",
                    "unit_plural",
                    "sale_unit_singular",
                    "sale_unit_plural",
                    "sale_unit_factor",
                    "warning_threshold_percent",
                    "user_facing",
                    "display_order",
                    "icon",
                )
                body = {**{f: getattr(cur, f) for f in fields}, **given}
                if shapes.is_combined(cur):
                    # Its window is its sources': sent back, the old one would be refused when they move.
                    for f in ("reset_period", "reset_anchor"):
                        if f not in given:
                            body.pop(f)
                    body["sources"] = (
                        wanted_sources if wanted_sources is not None else stored_sources
                    )
                await k.entitlements.update(eslug, **body)

        if groups is not None:
            have = {g.slug for g in cur.entitlement_groups or []}
            want = {shapes.slug(g, "group") for g in groups}
            existing = {g.slug for g in await k.entitlement_groups.list()}
            for g in sorted(want - have):
                if g not in existing:
                    await k.entitlement_groups.create(slug=g, name=g.replace("-", " ").title())
                await k.entitlement_groups.add_entitlement(g, eslug)
            for g in sorted(have - want):
                await k.entitlement_groups.remove_entitlement(g, eslug)

        after = await k.entitlements.get(eslug)
        if status == "created":
            return shapes.report("created", "entitlement", shapes.entitlement(after))
        diff = shapes.changes(shapes.entitlement(cur), shapes.entitlement(after))
        return shapes.report(
            "updated" if diff else "unchanged",
            "entitlement",
            shapes.entitlement(after),
            changes=diff,
        )

    # Project only this tool's write discriminator; do not mutate the SDK's enum.
    #
    # Both the dict and the annotate function, because the server registers a
    # functools.wraps copy of this function (sdk.Tools) and, since PEP 649, that
    # copy carries __annotate__ and recomputes the original annotations from it:
    # replacing __annotations__ alone would leave NUMBER_AI_CREDIT in the schema
    # the client discovers.
    if not ai_enabled:
        projected = dict(kaiten_save_entitlement.__annotations__)
        projected["type"] = Annotated[
            Literal["BOOLEAN", "NUMBER", "CONFIG"] | None,
            Field(description="BOOLEAN feature, NUMBER quota, or CONFIG value. Set at creation"),
        ]
        kaiten_save_entitlement.__annotations__ = projected
        kaiten_save_entitlement.__annotate__ = lambda _format: dict(projected)
    mcp.tool(title="Save an entitlement", annotations=WRITE)(kaiten_save_entitlement)

    @mcp.tool(
        title="Save a plan or License version", annotations={**WRITE, "idempotentHint": False}
    )
    async def kaiten_save_license(
        license: Annotated[
            str | None, Field(description="Edit this existing license version in place (its slug)")
        ] = None,
        new_version_of: Annotated[
            str | None, Field(description="Add the next version to this plan (license family slug)")
        ] = None,
        name: Annotated[
            str | None,
            Field(
                description="Display name. Required for a new plan; a new version keeps the plan's name"
            ),
        ] = None,
        description: str | None = None,
        type: Annotated[LicenseType | None, Field(description="Required for a new plan")] = None,
        version_name: Annotated[
            str | None, Field(description="Label for this version, e.g. '2026 pricing'")
        ] = None,
        slug: Annotated[
            str | None, Field(description="Slug of a new plan (it becomes the plan's slug too)")
        ] = None,
        draft: Annotated[
            bool, Field(description="Create the version as a DRAFT, not on sale until published")
        ] = False,
        pricing: Annotated[
            PricingType | None,
            Field(
                description=(
                    "How the version is sold: FREE or PAID can be bought self-serve; CUSTOM sends a buyer to "
                    "self_serve_cta_url or a conversation. A new plan is CUSTOM unless set; a new version "
                    "keeps the plan's"
                )
            ),
        ] = None,
        requires_payment_method: Annotated[
            bool | None,
            Field(
                description="Self-serve signup captures a payment method before activation. A new version "
                "keeps the plan's"
            ),
        ] = None,
        trial_days: Annotated[
            int | None,
            Field(
                ge=0,
                le=365,
                description="The trial a subscription to the version starts with by default, 0 for none. "
                "A new version keeps the plan's",
            ),
        ] = None,
        self_serve_cta_url: Annotated[
            str | None,
            Field(
                # Kaiten's own check, ^https?://\S+$ up to 2048 characters, and "" to remove it.
                max_length=2048,
                pattern=r"^(https?://\S+)?$",
                description="Where a buyer is sent when the version cannot be bought self-serve, e.g. a "
                "contact-sales page: an http(s) URL, '' for none. A new version keeps the plan's",
            ),
        ] = None,
        grants: GrantSpec = None,
        copy_grants: Annotated[
            bool,
            Field(
                description="For new_version_of: start from the plan's current version's grants, then apply grants on top"
            ),
        ] = True,
    ) -> dict:
        """Shape what a plan includes, and how each version is sold. Three intents:
        - new plan: neither license nor new_version_of; creates a license family with version 1.
        - new version of a plan: new_version_of=<plan>; copies the current version's grants (unless copy_grants is
          false) and how it is sold, and applies yours. Nobody moves to it until an instance is updated, so it is
          the safe way to change pricing.
        - edit a version in place: license=<version slug>; changes every instance on that version immediately, and
          the answer lists them.
        Grants not mentioned are kept; null removes one. Granting an entitlement a draft marks to decide clears
        that mark (kaiten_get_catalog shows the marks; no tool sets them). pricing, requires_payment_method, trial_days and
        self_serve_cta_url are the version's own; a plan's public listing and fallback plan are set with
        kaiten_save_plan_settings, and its prices with kaiten_save_prices. Scopes: write:licenses and
        read:entitlements, with read:instances to edit a version in place."""
        if license and new_version_of:
            raise ToolError(
                "Pass license (edit a version) or new_version_of (add a version), not both."
            )
        k = sdk.kaiten()
        notes: list[str] = []
        asked = _terms(pricing, requires_payment_method, trial_days, self_serve_cta_url)

        if license:
            lslug = shapes.slug(license, "license")
            cur = await sdk.require(k.licenses.get(lslug), f"license {lslug!r}")
            existing_grants = await _grants_of(lslug)
            prepared = await _prepare_grants(grants or {}, existing_grants, ai_enabled=ai_enabled)
            wanted = {
                "name": cur.name if name is None else name,
                "description": cur.description if description is None else description,
                "type": type or cur.type,
                "version_name": cur.version_name if version_name is None else version_name,
            }
            # Only the terms that differ are sent: the API keeps those left out.
            terms = {t: v for t, v in asked.items() if _stored(t, v) != getattr(cur, t)}
            if terms or wanted != {
                "name": cur.name,
                "description": cur.description,
                "type": cur.type,
                "version_name": cur.version_name,
            }:
                await k.licenses.update(lslug, is_default=cur.is_default, **wanted, **terms)
            grant_diff = await _apply_grants(lslug, prepared, existing_grants)
            after = await k.licenses.get(lslug)
            plan = (await views.plan_slugs()).get(after.family_id)
            diff: dict[str, Any] = shapes.changes(
                shapes.license_(cur, plan), shapes.license_(after, plan)
            )
            if grant_diff:
                diff["grants"] = grant_diff
            if not diff:
                return shapes.report("unchanged", "license", shapes.license_(after, plan))
            affected = [i.slug for i in await k.instances.list() if i.license_slug == lslug]
            if grant_diff and affected:
                notes.append(f"{len(affected)} instance(s) on this version see the new grants now")
            return shapes.report(
                "updated",
                "license",
                shapes.license_(after, plan),
                changes=diff,
                affected_instances=affected or None,
                notes=notes,
            )

        if new_version_of:
            fam = await sdk.require(
                k.license_families.get(shapes.slug(new_version_of, "plan"), include_versions=True),
                f"plan {new_version_of!r}",
            )
            base = fam.current_version or max(
                fam.versions or [], key=lambda v: int(v.version), default=None
            )
            # Sold as the version it comes from: one left CUSTOM, the API's default, would stop a plan
            # selling self-serve once made the default, and a plan another one falls back to refuses it.
            kept = {t: getattr(base, t) for t in TERMS if t not in asked} if base else {}
            terms = {t: _stored(t, v) for t, v in {**kept, **asked}.items()}
            start: dict[str, Any] = {}
            if copy_grants and base:
                source_definitions = {e.slug: e for e in await k.entitlements.list()}
                for g in (await _grants_of(base.slug)).values():
                    ai_policy.require_available(
                        g, enabled=ai_enabled, definition=source_definitions.get(g.entitlement_slug)
                    )
                    start[g.entitlement_slug] = (
                        {
                            "value": shapes.plain(g.value),
                            "overage_percent": g.limit_cap_exceeded_overage_percent,
                        }
                        if g.limit_cap_exceeded_overage_percent is not None
                        else shapes.plain(g.value)
                    )
                notes.append(f"grants copied from {base.slug}")
            prepared = await _prepare_grants(
                {**start, **(grants or {})}, {}, ai_enabled=ai_enabled, creating=True
            )
            created = await k.licenses.create(
                family_slug=fam.slug,
                name=name or (base.name if base else fam.slug),
                description=description
                if description is not None
                else (base.description if base else ""),
                type=type or (base.type if base else "PAID"),
                version_name=version_name,
                lifecycle_state="DRAFT" if draft else None,
                **terms,
            )
            if base and any(v is not None for v in kept.values()):
                notes.append(f"how it is sold copied from {base.slug}")
            await _apply_grants(created.slug, prepared, {})
            if not draft:
                notes.append(
                    "the version is PUBLISHED; move instances to it with kaiten_update_instance"
                )
            return shapes.report(
                "created",
                "license",
                await _version_view(
                    created, [], list_instances=True, plan=fam.slug, ai_enabled=ai_enabled
                ),
                notes=notes + _unpriced_note(terms),
            )

        if not name or not type:
            raise ToolError(
                "A new plan needs name and type. To change an existing plan pass license or new_version_of."
            )
        terms = {t: _stored(t, v) for t, v in asked.items()}
        prepared = await _prepare_grants(grants or {}, {}, ai_enabled=ai_enabled, creating=True)
        created = await k.licenses.create(
            name=name,
            type=type,
            description=description or "",
            version_name=version_name,
            slug=shapes.slug(slug, "license") if slug else None,
            lifecycle_state="DRAFT" if draft else None,
            **terms,
        )
        await _apply_grants(created.slug, prepared, {})
        return shapes.report(
            "created",
            "license",
            await _version_view(
                created, [], list_instances=True, plan=created.slug, ai_enabled=ai_enabled
            ),
            notes=_unpriced_note(terms),
        )

    @mcp.tool(title="Set a License version's state", annotations=WRITE)
    async def kaiten_set_license_state(
        license: Annotated[str, Field(description="License version slug")],
        action: Annotated[
            Literal["publish", "archive", "unarchive", "make_default", "unset_default"],
            Field(
                description=(
                    "publish: put a DRAFT on sale. archive: withdraw a PUBLISHED version from sale (instances already on "
                    "it keep it). unarchive: put it back on sale. make_default / unset_default: pin which version the "
                    "plan serves; without a default it serves its highest published version"
                )
            ),
        ],
    ) -> dict:
        """Move a license version through its lifecycle, or pin it as its plan's default version. The default of a
        public plan is the version its public catalogue offers, and a public plan without one is not listed.
        Asking for the state it is already in reports 'unchanged'. A draft whose License matrix (in the console)
        still marks an entitlement 'to decide' is not published: the answer is 'rejected', names them under
        to_decide with their notes, and says what to do; granting one on the version with kaiten_save_license
        clears its mark. kaiten_get_catalog(plan=...) shows a draft's to_decide before you try."""
        k = sdk.kaiten()
        lslug = shapes.slug(license, "license")
        cur = await sdk.require(k.licenses.get(lslug), f"license {lslug!r}")
        fam = next((f for f in await k.license_families.list() if f.id == cur.family_id), None)
        plan = fam.slug if fam else None
        target = {"publish": "PUBLISHED", "archive": "ARCHIVED", "unarchive": "PUBLISHED"}.get(
            action
        )
        if (
            (target and cur.lifecycle_state == target)
            or (action == "make_default" and cur.is_default)
            or (action == "unset_default" and not cur.is_default)
        ):
            return shapes.report("unchanged", "license", shapes.license_(cur, plan))
        if target:
            try:
                await getattr(k.licenses, action)(lslug)
            except CellsToDecideError as e:
                # Kaiten's refusal is the backstop, and the one answer no race can outdate: reading the
                # marks first would cost every publish a call and still need it. Once refused, the
                # notes say why each open cell is open.
                # The stricter projection shows only the cells it can tell are not AI credit pools;
                # Kaiten's detail names every one, so it is left out when any is hidden.
                definitions = await cell_definitions(ai_enabled=ai_enabled)
                undecided = [
                    s
                    for s in e.entitlement_slugs
                    if definitions is not None
                    and ai_policy.visible(None, enabled=ai_enabled, definition=definitions.get(s))
                ]
                hidden = len(undecided) != len(e.entitlement_slugs)
                why = (
                    {}
                    if definitions is None
                    else {
                        n.entitlement_slug: n
                        for n in await entitlement_notes(
                            lslug, ai_enabled=ai_enabled, definitions=definitions
                        )
                        if n.entitlement_slug in undecided
                    }
                )
                marked = ", ".join(undecided) if undecided else "an entitlement"
                if hidden and undecided:
                    marked += ", and entitlements this deployment does not show,"
                return shapes.report(
                    "rejected",
                    "license",
                    shapes.license_(cur, plan),
                    reason=e.code if hidden else f"{e.code}: {e.detail}",
                    to_decide=undecided,
                    entitlement_notes=[note_row(n) for n in why.values()] or None,
                    to_decide_unavailable=CELLS_UNAVAILABLE if definitions is None else None,
                    notes=[
                        "Nothing was published: the License matrix marks "
                        f"{marked} 'to decide' on this draft "
                        "(entitlement_notes says why, where someone wrote it). For each, either grant it with "
                        f"kaiten_save_license(license='{lslug}', grants={{...}}), which clears its mark, or, if "
                        "the version should not grant it, have the mark lifted in the console's License "
                        "matrix: no tool writes notes or marks. Then publish again. "
                        f"kaiten_get_catalog(plan='{plan or '<plan>'}') shows what is still to decide."
                    ],
                )
        else:
            await k.licenses.update(
                lslug,
                name=cur.name,
                type=cur.type,
                description=cur.description,
                version_name=cur.version_name,
                is_default=action == "make_default",
            )
        after = await k.licenses.get(lslug)
        notes: list[str] = []
        if fam and fam.is_public and action == "make_default":
            notes.append(f"{plan} is public: its public catalogue now offers {lslug}")
        elif fam and fam.is_public and action == "unset_default":
            notes.append(
                f"{plan} is no longer in its public catalogue, which lists a plan's default version only: "
                "make a version the default to list it again"
            )
        return shapes.report(
            "updated",
            "license",
            shapes.license_(after, plan),
            changes=shapes.changes(shapes.license_(cur, plan), shapes.license_(after, plan)),
            notes=notes,
        )
