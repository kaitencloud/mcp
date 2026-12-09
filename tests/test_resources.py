# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Entitlements that count per resource, and combined entitlements (Kaiten 26.12.0).

Driven through a real MCP client and the real SDK, over a mocked Kaiten whose answers are whole.
"""

import json

import httpx
import pytest
from fastmcp import Client
from test_billing import LICENSE, api, problem, sent
from test_plans import family, version
from test_tools import (  # noqa: F401  -- fresh_client is autouse
    INSTANCE,
    STAMPS,
    call,
    drivers,
    fresh_client,
    tako,
)

from kaiten_mcp import server

SEATS = "seats-per-project"
BOTH = "orders-and-reservations"
PAIR = f"/instances/tako-prod/entitlements/{SEATS}"


def ent(slug: str, **extra) -> dict:
    """An entitlement of the catalogue, as GET /entitlements answers it."""
    return {
        "id": f"e-{slug}",
        "slug": slug,
        "name": slug.replace("-", " ").title(),
        "description": "",
        "type": "NUMBER",
        "aggregationMethod": "SUM",
        **STAMPS,
        **extra,
    }


def usage(slug: str, used: float, limit: float, **extra) -> dict:
    """tako-prod's usage read of one entitlement: a hard limit unless said otherwise."""
    return {
        "entitlementId": f"e-{slug}",
        "entitlementSlug": slug,
        "licenseId": "l1",
        "licenseSlug": "standard",
        "value": {"type": "number", "value": used, "event_count": 1},
        "limit": {"type": "number", "value": limit},
        "limitCapExceededOveragePercent": 0,
        "source": "license",
        "provenance": {
            "addons": [],
            "boosts": [],
            "exception": None,
            "license": None,
            "number": None,
        },
        **extra,
    }


CATALOG = [
    ent(SEATS, limitScope="RESOURCE", usageSource="CALCULATED_USAGE"),
    ent("orders", limitScope="INSTANCE", usageSource="CALCULATED_USAGE", resetPeriod="MONTH"),
    ent("reservations", limitScope="INSTANCE", usageSource="CALCULATED_USAGE", resetPeriod="MONTH"),
    ent(
        BOTH,
        limitScope="INSTANCE",
        usageSource="COMBINED_USAGE",
        resetPeriod="MONTH",
        resetAnchor="CALENDAR",
        sources=[
            {"entitlementSlug": "orders", "weight": "1"},
            {"entitlementSlug": "reservations", "weight": "0.5"},
        ],
    ),
]
# Five seats on the fullest of three projects, one of them at the limit of five.
SEATS_ROW = usage(SEATS, 5, 5, resources={"count": 3, "atLimit": 1})
# 100 orders and 60 reservations at half weight: 130 of 150 + 50.
BOTH_ROW = usage(
    BOTH,
    130,
    200,
    sources=[
        {"entitlementSlug": "orders", "weight": "1", "usage": 100, "limit": 150},
        {"entitlementSlug": "reservations", "weight": "0.5", "usage": 60, "limit": 100},
    ],
)


def resource(key: str, used: float) -> dict:
    return {"resourceKey": key, "value": {"type": "number", "value": used}}


def world(routes: dict | None = None) -> list[httpx.Request]:
    """tako-prod, holding seats per project and the combined orders and reservations."""
    base = tako(drivers(8, 15, {}), grant=15)
    base.pop(("POST", "/instances/tako-prod/entitlements/delivery-drivers/usage"))
    base[("GET", "/entitlements")] = CATALOG
    base[("GET", "/instances/tako-prod/entitlements/usage")] = [
        drivers(8, 15, {}),
        SEATS_ROW,
        BOTH_ROW,
    ]
    base[("GET", f"{PAIR}/resources")] = {
        "items": [resource("project-1", 2), resource("project-2", 5), resource("project-3", 4)],
        "hasMore": False,
    }
    for e in CATALOG:
        base[("GET", f"/entitlements/{e['slug']}")] = e
    return api({**base, **(routes or {})})


# --- defining them ----------------------------------------------------------


async def test_an_entitlement_is_created_to_count_per_resource():
    created = ent("sites", limitScope="RESOURCE")
    seen = api(
        {
            ("GET", "/entitlements/sites"): lambda r: (
                created if any(x.method == "POST" for x in seen) else problem(404, "Ent.NotFound")
            ),
            ("POST", "/entitlements"): (201, created),
        }
    )
    out = (
        await call(
            "kaiten_save_entitlement",
            entitlement="sites",
            name="Sites",
            type="NUMBER",
            limit_scope="RESOURCE",
        )
    ).structured_content
    assert sent(seen, "POST", "entitlements")[0]["limitScope"] == "RESOURCE"
    assert (out["status"], out["entitlement"]["limit_scope"]) == ("created", "RESOURCE")


async def test_a_combined_entitlement_is_created_from_its_sources_with_exact_weights():
    created = CATALOG[3]
    seen = world(
        {
            ("GET", f"/entitlements/{BOTH}"): lambda r: (
                created if any(x.method == "POST" for x in seen) else problem(404, "Ent.NotFound")
            ),
            ("POST", "/entitlements"): (201, created),
        }
    )
    out = (
        await call(
            "kaiten_save_entitlement",
            entitlement=BOTH,
            name="Orders and reservations",
            sources={"orders": 1, "reservations": 0.5},
        )
    ).structured_content
    body = sent(seen, "POST", "entitlements")[0]
    # A NUMBER, without a window of its own: it takes its sources'.
    assert body["type"] == "NUMBER" and "resetPeriod" not in body
    assert (body["usageSource"], body["sources"]) == (
        "COMBINED_USAGE",
        [
            {"entitlementSlug": "orders", "weight": "1"},
            {"entitlementSlug": "reservations", "weight": "0.5"},
        ],
    )
    assert out["status"] == "created"
    assert out["entitlement"]["usage_source"] == "COMBINED_USAGE"
    assert out["entitlement"]["sources"] == [
        {"entitlement": "orders", "weight": "1"},
        {"entitlement": "reservations", "weight": "0.5"},
    ]


async def test_new_weights_replace_the_sources_and_leave_the_window_to_them():
    state = dict(CATALOG[3])

    def replace(r):
        state["sources"] = json.loads(r.content)["sources"]
        return 204, None

    seen = world(
        {
            ("GET", f"/entitlements/{BOTH}"): lambda r: state,
            ("PUT", f"/entitlements/{BOTH}"): replace,
        }
    )
    out = (
        await call(
            "kaiten_save_entitlement",
            entitlement=BOTH,
            sources={"orders": "1", "reservations": "0.25"},
        )
    ).structured_content
    [body] = sent(seen, "PUT", f"entitlements/{BOTH}")
    assert body["sources"][1] == {"entitlementSlug": "reservations", "weight": "0.25"}
    assert "resetPeriod" not in body and "resetAnchor" not in body
    assert out["status"] == "updated"
    assert out["changes"]["sources"]["to"][1] == {"entitlement": "reservations", "weight": "0.25"}

    # The same weights, spelled otherwise, write nothing.
    seen = world()
    out = (
        await call(
            "kaiten_save_entitlement",
            entitlement=BOTH,
            sources={"orders": 1, "reservations": "0.50"},
        )
    ).structured_content
    assert out["status"] == "unchanged"
    assert sent(seen, "PUT", f"entitlements/{BOTH}") == []


async def test_a_counter_read_above_zero_is_deleted_even_when_the_count_does_not_move():
    # A report opens another resource between the two reads: the count stays at 3, but the
    # counter read 2 before the deletion, so it held one and was forgotten.
    world(
        {
            ("GET", f"{PAIR}/usage"): usage(SEATS, 5, 5, resources={"count": 3, "atLimit": 1}),
            ("GET", f"{PAIR}/resources/project-1/usage"): usage(
                SEATS, 2, 5, resourceKey="project-1"
            ),
            ("DELETE", f"{PAIR}/resources/project-1"): (204, None),
        }
    )
    done = (
        await call(
            "kaiten_delete",
            kind="entitlement_resource",
            slug="project-1",
            instance="tako-prod",
            entitlement=SEATS,
            confirm=True,
        )
    ).structured_content
    assert done["status"] == "deleted"


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({"entitlement": "new", "name": "N", "sources": {"orders": 1}}, "at least two sources"),
        (
            {"entitlement": "new", "name": "N", "sources": {"orders": 1, "ghost": 1}},
            "No entitlement 'ghost' to combine",
        ),
        (
            {"entitlement": "new", "name": "N", "sources": {"orders": 1, SEATS: 1}},
            f"{SEATS} cannot be a source",
        ),
        (
            {"entitlement": "new", "name": "N", "sources": {"orders": 1, "reservations": 0}},
            "is not one Kaiten takes",
        ),
        (
            {"entitlement": "new", "name": "N", "sources": {"orders": 1, "reservations": 1e-11}},
            "is not one Kaiten takes",
        ),
        (
            {"entitlement": "orders", "sources": {"reservations": 1, BOTH: 1}},
            "cannot become combined",
        ),
        ({"entitlement": "orders", "limit_scope": "RESOURCE"}, "set at creation and never changes"),
        (
            {
                "entitlement": "new",
                "name": "N",
                "type": "NUMBER",
                "limit_scope": "RESOURCE",
                "sources": {"orders": 1, "reservations": 1},
            },
            "cannot count per resource",
        ),
    ],
    ids=[
        "one source",
        "unknown source",
        "per-resource source",
        "zero weight",
        "too many decimals",
        "reported becomes combined",
        "scope changes",
        "combined per resource",
    ],
)
async def test_what_kaiten_would_refuse_is_said_before_anything_is_written(args, says):
    seen = world({("GET", "/entitlements/new"): problem(404, "Ent.NotFound")})
    out = await call("kaiten_save_entitlement", **args)
    assert out.is_error and says in out.content[0].text, out.content[0].text
    assert all(r.method == "GET" for r in seen)


async def test_a_combined_entitlement_is_never_granted():
    seen = world(
        {
            ("GET", "/licenses/standard"): {**LICENSE, "slug": "standard", "familyId": "f1"},
            ("GET", "/licenses/standard/entitlements"): [],
        }
    )
    out = await call("kaiten_save_license", license="standard", grants={BOTH: 200})
    assert out.is_error
    assert out.content[0].text.startswith(
        f"{BOTH} is combined: its usage is the weighted sum of orders (x1), reservations (x0.5)"
    )
    assert "Grant its sources instead; nothing was written." in out.content[0].text
    assert all(r.method == "GET" for r in seen)


# --- reading them -----------------------------------------------------------


async def test_usage_shows_a_per_resource_entitlement_and_a_combined_one():
    world()
    rows = {
        r["entitlement"]: r for r in (await call("kaiten_get_usage")).structured_content["usage"]
    }
    assert rows[SEATS]["resources"] == {"count": 3, "at_limit": 1}
    assert (rows[SEATS]["used"], rows[SEATS]["state"]) == (5, "at_limit")
    assert rows[BOTH]["enforced"] is False
    assert rows[BOTH]["sources"] == [
        {"entitlement": "orders", "weight": "1", "used": 100, "limit": 150},
        {"entitlement": "reservations", "weight": "0.5", "used": 60, "limit": 100},
    ]
    assert (rows[BOTH]["used"], rows[BOTH]["limit"], rows[BOTH]["percent"]) == (130, 200, 65.0)

    # The highest resource is a reason to look; a combined figure is not, its sources speak.
    one = (
        await call("kaiten_get_instance", instance="tako-prod", recent_events=0)
    ).structured_content
    assert one["attention"] == [
        f"{SEATS} at_limit: 5.0/5.0 (100.0%), its highest resource; 1 of 3 resources at the limit"
    ]


async def test_resources_nearest_their_limit_come_first():
    seen = world()
    out = (
        await call("kaiten_get_usage", entitlement=SEATS, by_resource=True, min_percent=80)
    ).structured_content
    assert [(r["instance"], r["resource"], r["used"], r["state"]) for r in out["usage"]] == [
        ("tako-prod", "project-2", 5, "at_limit"),
        ("tako-prod", "project-3", 4, "ok"),
    ]
    assert out["usage"][0]["limit"] == 5
    listing = next(r for r in seen if r.url.path == f"/api{PAIR}/resources")
    assert listing.url.params["limit"] == "200"  # a page; the walk stops at RESOURCE_WALK


async def test_one_resource_is_read_against_the_limit():
    seen = world(
        {("GET", f"{PAIR}/resources/project-9/usage"): usage(SEATS, 0, 5, resourceKey="project-9")}
    )
    out = (
        await call(
            "kaiten_get_usage", entitlement=SEATS, instance="tako-prod", resource="project-9"
        )
    ).structured_content
    assert out["usage"] == [
        {
            "instance": "tako-prod",
            "customer": "tako",
            "license": "standard",
            "entitlement": SEATS,
            "used": 0,
            "limit": 5,
            "percent": 0.0,
            "state": "ok",
            "resource": "project-9",
        }
    ]
    assert any(r.url.path == f"/api{PAIR}/resources/project-9/usage" for r in seen)


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({"by_resource": True}, "pass entitlement too"),
        ({"entitlement": SEATS, "resource": "project-1"}, "pass instance with resource"),
        ({"entitlement": "orders", "by_resource": True}, "orders counts per instance"),
        ({"entitlement": BOTH, "by_resource": True}, f"{BOTH} is combined"),
        (
            {"entitlement": SEATS, "instance": "tako-prod", "resource": "project 1"},
            "not a resource key",
        ),
    ],
)
async def test_a_resource_read_that_cannot_answer_says_why(args, says):
    world()
    out = await call("kaiten_get_usage", **args)
    assert out.is_error and says in out.content[0].text, out.content[0].text


async def test_the_usage_history_narrows_to_one_resource():
    report = {
        "aggregationMethod": "SUM",
        "behavior": "append",
        "delta": "1",
        "entitlementId": f"e-{SEATS}",
        "eventCountAfter": 1,
        "instanceId": "i1",
        "licenseId": "l1",
        "limitValue": "5",
        "overageDelta": "0",
        "overagePercent": 0,
        "properties": None,
        "reportSeq": 1,
        "reportedAt": "2026-12-01T10:00:00Z",
        "reportedValue": "1",
        "resourceKey": "project-2",
        "transactionId": None,
        "valueAfter": "5",
        "valueBefore": "4",
        "windowEnd": None,
        "windowStart": None,
    }
    seen = world({("GET", f"{PAIR}/usage/reports"): {"items": [report]}})
    out = (
        await call(
            "kaiten_get_usage_reports",
            instance="tako-prod",
            entitlement=SEATS,
            resource="project-2",
        )
    ).structured_content
    assert out["resource"] == "project-2"
    assert out["reports"][0]["resource"] == "project-2"
    assert seen[-1].url.params["resourceKey"] == "project-2"


async def test_a_combined_entitlement_has_no_history_but_its_sources_do():
    world(
        {
            ("GET", f"/instances/tako-prod/entitlements/{BOTH}/usage/reports"): problem(
                422, "ListUsageReports.EntitlementIsCombined", "combined"
            )
        }
    )
    out = await call("kaiten_get_usage_reports", instance="tako-prod", entitlement=BOTH)
    assert out.is_error
    assert out.content[0].text.startswith(
        f"{BOTH} is combined: its usage is the weighted sum of orders (x1), reservations (x0.5)"
    )


# --- reporting for a resource -----------------------------------------------


def a_report(post) -> list[httpx.Request]:
    return world(
        {
            ("GET", f"{PAIR}/resources/project-2/usage"): usage(
                SEATS, 4, 5, resourceKey="project-2"
            ),
            ("POST", f"{PAIR}/resources/project-2/usage"): post,
        }
    )


async def test_usage_is_reported_for_one_resource():
    seen = a_report(lambda r: usage(SEATS, 5, 5, resourceKey="project-2", transactionId=None))
    out = (
        await call(
            "kaiten_report_usage",
            instance="tako-prod",
            entitlement=SEATS,
            resource="project-2",
            amount=1,
            behavior="append",
        )
    ).structured_content
    [body] = sent(seen, "POST", f"{PAIR[1:]}/resources/project-2/usage")
    assert body == {"value": {"type": "number", "value": 1}, "behavior": "append"}
    assert out["status"] == "recorded"
    assert (out["usage"]["resource"], out["usage"]["used"], out["before"]) == ("project-2", 5, 4)
    assert out["notes"] == ["crossed from ok to at_limit"]


async def test_the_ceiling_of_resources_is_a_rejection_that_says_how_to_free_a_place():
    a_report(problem(422, "ReportEntitlementUsageMetric.ResourceLimitReached", "too many"))
    out = (
        await call(
            "kaiten_report_usage",
            instance="tako-prod",
            entitlement=SEATS,
            resource="project-2",
            amount=1,
            behavior="append",
        )
    ).structured_content
    assert out["status"] == "rejected"
    assert out["reason"] == "ReportEntitlementUsageMetric.ResourceLimitReached: too many"
    assert "kaiten_delete(kind='entitlement_resource'" in out["notes"][0]


@pytest.mark.parametrize(
    ("entitlement", "resource", "says"),
    [
        (SEATS, None, "counts per resource"),
        ("delivery-drivers", "project-2", "counts per instance"),
        (BOTH, None, "Report on its sources instead; nothing was sent."),
        (SEATS, "..", "not a resource key"),
    ],
    ids=["resource missing", "resource not allowed", "combined", "malformed key"],
)
async def test_a_report_kaiten_would_refuse_is_never_sent(entitlement, resource, says):
    seen = world()
    args = {"resource": resource} if resource is not None else {}
    out = await call(
        "kaiten_report_usage",
        instance="tako-prod",
        entitlement=entitlement,
        amount=1,
        behavior="append",
        **args,
    )
    assert out.is_error and says in out.content[0].text, out.content[0].text
    assert all(r.method == "GET" for r in seen)


# --- forgetting a resource --------------------------------------------------


async def test_a_resource_is_forgotten_after_a_preview():
    count = {"n": 3}

    def forget(r):
        count["n"] -= 1
        return 204, None

    seen = world(
        {
            ("GET", f"{PAIR}/usage"): lambda r: usage(
                SEATS, 5, 5, resources={"count": count["n"], "atLimit": 1}
            ),
            ("GET", f"{PAIR}/resources/project-1/usage"): usage(
                SEATS, 2, 5, resourceKey="project-1"
            ),
            ("DELETE", f"{PAIR}/resources/project-1"): forget,
        }
    )
    args = {"kind": "entitlement_resource", "slug": "project-1", "instance": "tako-prod"}
    preview = (await call("kaiten_delete", entitlement=SEATS, **args)).structured_content
    assert preview["status"] == "preview"
    assert preview["entitlement_resource"] == {
        "instance": "tako-prod",
        "entitlement": SEATS,
        "resource": "project-1",
    }
    assert (preview["impact"]["counter"], preview["impact"]["resources_counted"]) == (2, 3)
    assert not [r for r in seen if r.method == "DELETE"]

    done = (await call("kaiten_delete", entitlement=SEATS, confirm=True, **args)).structured_content
    assert (done["status"], done["resources_counted"]) == ("deleted", 2)

    # A key that held no counter: Kaiten answers the same, and nothing changed.
    count["n"] = 2
    world(
        {
            ("GET", f"{PAIR}/usage"): usage(SEATS, 5, 5, resources={"count": 2, "atLimit": 1}),
            ("GET", f"{PAIR}/resources/project-1/usage"): usage(
                SEATS, 0, 5, resourceKey="project-1"
            ),
            ("DELETE", f"{PAIR}/resources/project-1"): (204, None),
        }
    )
    again = (
        await call("kaiten_delete", entitlement=SEATS, confirm=True, **args)
    ).structured_content
    assert again["status"] == "unchanged"


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({"entitlement": SEATS}, "pass instance=<instance slug>"),
        ({"entitlement": "orders", "instance": "tako-prod"}, "orders counts per instance"),
    ],
)
async def test_forgetting_a_resource_needs_its_whole_name_and_a_per_resource_entitlement(
    args, says
):
    seen = world()
    out = await call(
        "kaiten_delete", kind="entitlement_resource", slug="project-1", confirm=True, **args
    )
    assert out.is_error and says in out.content[0].text, out.content[0].text
    assert all(r.method == "GET" for r in seen)


# --- refusals elsewhere -----------------------------------------------------


async def test_a_draft_with_cells_to_decide_is_not_published_and_says_what_to_do():
    draft = version("growth-v2", version="2", lifecycleState="DRAFT")
    api(
        {
            ("GET", "/licenses/growth-v2"): draft,
            ("GET", "/license-families"): [family(draft)],
            ("GET", "/licenses/growth-v2/entitlement-notes"): [
                note("audit", "waiting for the security review", to_decide=True),
                note("sso", "", to_decide=True),
                note("seats", "priced as in v1"),
            ],
            ("POST", "/licenses/growth-v2/publish"): (
                409,
                {
                    "status": 409,
                    "code": "PublishLicense.CellsToDecide",
                    "detail": "entitlements are still to decide",
                    "errors": [
                        {
                            "location": "body.entitlements[0]",
                            "message": "to decide",
                            "value": "sso",
                        },
                        {
                            "location": "body.entitlements[1]",
                            "message": "to decide",
                            "value": "audit",
                        },
                    ],
                },
            ),
        }
    )
    out = (
        await call("kaiten_set_license_state", license="growth-v2", action="publish")
    ).structured_content
    assert (out["status"], out["to_decide"]) == ("rejected", ["sso", "audit"])
    assert out["license"]["state"] == "DRAFT"
    # The notes of the open cells say why they are open; the others are left out.
    assert out["entitlement_notes"] == [
        {
            "entitlement": "audit",
            "note": "waiting for the security review",
            "to_decide": True,
            "by": "Kenji",
            "at": "2026-12-08T09:00:00Z",
        },
        {"entitlement": "sso", "to_decide": True, "by": "Kenji", "at": "2026-12-08T09:00:00Z"},
    ]
    assert "kaiten_save_license(license='growth-v2'" in out["notes"][0]
    assert "kaiten_get_catalog(plan='growth')" in out["notes"][0]
    assert "no tool writes notes or marks" in out["notes"][0]


async def call_strict(tool: str, **args):
    """A tool of the stricter projection, which omits and refuses AI credit entitlements."""
    async with Client(server.build(writes=True, hide_ai_entitlements=True)) as c:
        return await c.call_tool(tool, args, raise_on_error=False)


def refused_publication(entitlements) -> dict:
    """A draft with an ordinary cell and an AI credit pool still to decide, and the catalogue."""
    draft = version("growth-v2", version="2", lifecycleState="DRAFT")
    return {
        ("GET", "/licenses/growth-v2"): draft,
        ("GET", "/license-families"): [family(draft)],
        ("GET", "/entitlements"): entitlements,
        ("GET", "/licenses/growth-v2/entitlement-notes"): [
            note("audit", "waiting for the security review", to_decide=True),
            note("credits", "pool size for v2?", to_decide=True),
        ],
        ("POST", "/licenses/growth-v2/publish"): (
            409,
            {
                "status": 409,
                "code": "PublishLicense.CellsToDecide",
                "detail": 'License "growth-v2" has entitlements still to decide (audit, credits)',
                "errors": [
                    {"location": "entitlement", "message": "to decide", "value": "audit"},
                    {"location": "entitlement", "message": "to decide", "value": "credits"},
                ],
            },
        ),
    }


async def test_a_refused_publication_shows_no_ai_credit_pool_where_they_are_hidden():
    api(refused_publication([ent("audit"), ent("credits", type="NUMBER_AI_CREDIT")]))
    out = (
        await call_strict("kaiten_set_license_state", license="growth-v2", action="publish")
    ).structured_content
    assert (out["status"], out["to_decide"]) == ("rejected", ["audit"])
    assert [n["entitlement"] for n in out["entitlement_notes"]] == ["audit"]
    # Kaiten's detail names every cell: the code alone stands for it.
    assert out["reason"] == "PublishLicense.CellsToDecide"
    assert "credits" not in json.dumps(out)
    assert "entitlements this deployment does not show" in out["notes"][0]


async def test_cells_are_left_out_where_the_catalogue_cannot_be_read_to_hide_them():
    api(refused_publication(problem(403, "Auth.MissingScope", "read:entitlements")))
    out = (
        await call_strict("kaiten_set_license_state", license="growth-v2", action="publish")
    ).structured_content
    assert (out["status"], out["to_decide"]) == ("rejected", [])
    assert "read:entitlements" in out["to_decide_unavailable"]
    assert "credits" not in json.dumps(out) and "audit" not in json.dumps(out)

    # A plan still reads, as it did before there were cells: its grants carry their own type.
    v1 = version("growth", isDefault=True)
    v2 = version("growth-v2", version="2", lifecycleState="DRAFT")
    seen = api(
        {
            ("GET", "/instances"): [],
            ("GET", "/license-families/growth"): family(v1, v2),
            ("GET", "/licenses/growth/entitlements"): [],
            ("GET", "/licenses/growth-v2/entitlements"): [],
            ("GET", "/entitlements"): problem(403, "Auth.MissingScope", "read:entitlements"),
            ("GET", "/licenses/growth-v2/entitlement-notes"): [note("audit", "", to_decide=True)],
        }
    )
    out = await call_strict("kaiten_get_catalog", plan="growth", notes=True)
    assert not out.is_error, out
    v1_view, v2_view = out.structured_content["versions"]
    assert not {"to_decide", "entitlement_notes"} & (set(v1_view) | set(v2_view))
    assert "read:entitlements" in out.structured_content["to_decide_unavailable"]
    assert not [r for r in seen if r.url.path.endswith("/entitlement-notes")]


def note(entitlement: str, text: str, *, to_decide: bool = False) -> dict:
    """A note of the License matrix, as GET /licenses/{slug}/entitlement-notes answers it."""
    who = {"id": "u1", "name": "Kenji"}
    return {
        "entitlementSlug": entitlement,
        "note": text,
        "toDecide": to_decide,
        "createdBy": who,
        "updatedBy": who,
        "createdAt": "2026-12-08T09:00:00Z",
        "updatedAt": "2026-12-08T09:00:00Z",
    }


def a_plan_with_a_draft(notes_v1=(), notes_v2=()) -> list[httpx.Request]:
    v1 = version("growth", isDefault=True)
    v2 = version("growth-v2", version="2", lifecycleState="DRAFT")
    return api(
        {
            ("GET", "/instances"): [],
            ("GET", "/license-families/growth"): family(v1, v2),
            ("GET", "/licenses/growth/entitlements"): [],
            ("GET", "/licenses/growth-v2/entitlements"): [],
            ("GET", "/licenses/growth/entitlement-notes"): list(notes_v1),
            ("GET", "/licenses/growth-v2/entitlement-notes"): list(notes_v2),
        }
    )


async def test_a_plan_shows_what_its_draft_still_has_to_decide():
    seen = a_plan_with_a_draft(
        notes_v1=[note("seats", "priced as in the 2025 offer")],
        notes_v2=[note("sso", "", to_decide=True), note("seats", "same as v1")],
    )
    out = (await call("kaiten_get_catalog", plan="growth")).structured_content
    v1, v2 = out["versions"]
    assert v2["to_decide"] == ["sso"]
    # Without notes=true, only the draft's marks are read, and no key says there is nothing.
    assert "entitlement_notes" not in v2 and "to_decide" not in v1 and "entitlement_notes" not in v1
    read = [r.url.path for r in seen if r.url.path.endswith("/entitlement-notes")]
    assert read == ["/api/licenses/growth-v2/entitlement-notes"]

    seen = a_plan_with_a_draft(
        notes_v1=[note("seats", "priced as in the 2025 offer")],
        notes_v2=[note("sso", "", to_decide=True)],
    )
    out = (await call("kaiten_get_catalog", plan="growth", notes=True)).structured_content
    v1, v2 = out["versions"]
    assert v1["entitlement_notes"] == [
        {
            "entitlement": "seats",
            "note": "priced as in the 2025 offer",
            "by": "Kenji",
            "at": "2026-12-08T09:00:00Z",
        }
    ]
    assert v2["entitlement_notes"][0]["to_decide"] is True


async def test_a_draft_without_notes_or_an_older_kaiten_adds_nothing():
    a_plan_with_a_draft()
    v1, v2 = (await call("kaiten_get_catalog", plan="growth", notes=True)).structured_content[
        "versions"
    ]
    assert not {"to_decide", "entitlement_notes"} & (set(v1) | set(v2))

    # A Kaiten before 26.12.0 has no notes route: the catalogue reads as it did.
    v1 = version("growth", isDefault=True)
    v2 = version("growth-v2", version="2", lifecycleState="DRAFT")
    api(
        {
            ("GET", "/instances"): [],
            ("GET", "/license-families/growth"): family(v1, v2),
            ("GET", "/licenses/growth/entitlements"): [],
            ("GET", "/licenses/growth-v2/entitlements"): [],
        }
    )
    out = await call("kaiten_get_catalog", plan="growth")
    assert not out.is_error
    assert "to_decide" not in out.structured_content["versions"][1]


async def test_a_price_on_a_per_resource_entitlement_is_refused_with_what_to_do_instead():
    api(
        {
            ("GET", "/licenses/mcp-test-plan"): LICENSE,
            ("GET", "/licenses/mcp-test-plan/prices"): [],
            ("POST", "/licenses/mcp-test-plan/prices"): problem(
                422, "CreateLicensePrice.UnsupportedLimitScope", "per resource"
            ),
        }
    )
    out = (
        await call(
            "kaiten_save_prices",
            license="mcp-test-plan",
            add=[
                {
                    "billing_model": "USAGE_BASED",
                    "unit_amount": 10,
                    "currency": "EUR",
                    "metered_entitlement": SEATS,
                }
            ],
        )
    ).structured_content
    assert out["status"] == "rejected"
    assert "an invoice has no line per resource" in out["reason"]


def test_the_instructions_teach_both_kinds():
    assert "Per resource (limit_scope RESOURCE)" in server.INSTRUCTIONS
    assert "Combined (sources)" in server.INSTRUCTIONS
    assert "kaiten_get_catalog(plan=...) shows them" in server.INSTRUCTIONS
    assert "Only the console\n  writes notes and marks." in server.INSTRUCTIONS
    assert "never granted, reported, priced or enforced" in server.INSTRUCTIONS
