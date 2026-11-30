# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""An instance's metadata, changed key by key.

Driven through a real MCP client and the real SDK, over a mocked Kaiten that holds one instance.
A Kaiten whose PATCH /instances/{slug} takes metadata (26.11.4 or later) merges it on its side; an
older one refuses the member, and the tool then writes the merged metadata back whole with a PUT.
"""

import json

import pytest
from test_billing import api, sent
from test_tools import INSTANCE, call, fresh_client  # noqa: F401  -- fresh_client is autouse

HELD = {"region": "eu-west", "tier": "gold", "owner": "ops"}

# What a Kaiten before 26.11.4, whose PATCH body has no metadata member, answers one: the body's
# schema refuses it before anything is applied.
NO_METADATA_MEMBER = (
    422,
    {
        "status": 422,
        "code": "UNPROCESSABLE",
        "detail": "validation failed",
        "errors": [{"location": "body.metadata", "message": "unexpected property", "value": {}}],
    },
)


def tako(*, merges: bool, meanwhile: dict | None = None) -> tuple[list, dict]:
    """tako-prod, holding HELD as metadata, on a Kaiten whose PATCH merges metadata or not, and
    where another caller sets the `meanwhile` keys right after the first read. Returns the
    requests it got, and the instance as it holds it."""
    state = {**INSTANCE, "metadata": dict(HELD)}
    reads = []

    def get(r):
        answer = json.loads(json.dumps(state))
        if not reads and meanwhile:
            state["metadata"].update(meanwhile)
        reads.append(r)
        return answer

    def patch(r):
        body = json.loads(r.content)
        if "metadata" in body:
            if not merges:
                return NO_METADATA_MEMBER
            for key, value in body["metadata"].items():
                if value is None:
                    state["metadata"].pop(key, None)
                else:
                    state["metadata"][key] = value
        if "status" in body:
            state["status"] = body["status"]
        if "lifecycleStage" in body:
            state["lifecycleStage"] = body["lifecycleStage"]
        return 204, None

    def put(r):
        body = json.loads(r.content)
        state.update(
            name=body["name"],
            description=body.get("description", ""),
            licenseId=body["licenseId"],
            startLicenseDate=body["startLicenseDate"],
            endLicenseDate=body["endLicenseDate"],
            metadata=body.get("metadata") or {},
        )
        return 204, None

    seen = api(
        {
            ("GET", "/instances/tako-prod"): get,
            ("PATCH", "/instances/tako-prod"): patch,
            ("PUT", "/instances/tako-prod"): put,
            # The answer's summary reads the catalogue and the usage; empty ones will do here.
            ("GET", "/licenses"): [],
            ("GET", "/entitlements"): [],
            ("GET", "/license-families"): [],
            ("GET", "/instances/tako-prod/entitlements/usage"): [],
        }
    )
    return seen, state


async def update(**args) -> dict:
    result = await call("kaiten_update_instance", instance="tako-prod", **args)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def test_metadata_keys_are_merged_by_kaiten():
    seen, state = tako(merges=True)
    out = await update(metadata={"tier": "platinum", "owner": None, "seats": 40})
    # Only the keys passed travel, the one to remove as null; nothing is written back whole.
    assert sent(seen, "PATCH", "instances/tako-prod") == [
        {"metadata": {"tier": "platinum", "owner": None, "seats": 40}}
    ]
    assert sent(seen, "PUT", "instances/tako-prod") == []
    assert state["metadata"] == {"region": "eu-west", "tier": "platinum", "seats": 40}
    assert out["status"] == "updated"
    assert out["changes"]["metadata"]["to"] == state["metadata"]
    assert not out.get("notes")


@pytest.mark.parametrize("merges", [True, False], ids=["merge", "no-merge"])
async def test_a_key_another_caller_sets_meanwhile(merges):
    # Another caller sets a key between the tool's read and its write: the merge keeps it, and
    # only a Kaiten without the merge loses it, as the answer's note says.
    _, state = tako(merges=merges, meanwhile={"contact": "sakura@example.com"})
    out = await update(metadata={"tier": "platinum"})
    kept = {**HELD, "tier": "platinum", "contact": "sakura@example.com"}
    assert state["metadata"] == (kept if merges else {**HELD, "tier": "platinum"})
    assert bool(out.get("notes")) is not merges


async def test_without_the_merge_the_metadata_is_written_back_whole():
    seen, state = tako(merges=False)
    out = await update(metadata={"tier": "platinum", "owner": None})
    # The merge is asked for first; refused, the tool merges what it read and writes it back.
    assert [r.method for r in seen if r.method in ("PATCH", "PUT")] == ["PATCH", "PUT"]
    assert sent(seen, "PUT", "instances/tako-prod")[0]["metadata"] == {
        "region": "eu-west",
        "tier": "platinum",
    }
    assert state["metadata"] == {"region": "eu-west", "tier": "platinum"}
    assert out["status"] == "updated"
    assert any("does not merge metadata" in n for n in out["notes"])


async def test_without_the_merge_a_change_that_changes_nothing_writes_nothing():
    seen, _ = tako(merges=False)
    out = await update(metadata={"tier": "gold", "gone": None})
    assert sent(seen, "PUT", "instances/tako-prod") == []
    assert out["status"] == "unchanged" and not out.get("notes")


@pytest.mark.parametrize("merges", [True, False], ids=["merge", "no-merge"])
async def test_other_fields_and_metadata_go_in_one_put(merges):
    # A PUT the name needs anyway carries the merged metadata too: one write, no PATCH of the
    # metadata, whichever Kaiten it is, and the answer says the metadata was written back whole.
    seen, state = tako(merges=merges)
    out = await update(
        name="Tako Prod", metadata={"tier": "platinum", "owner": None}, status="DEGRADED"
    )
    puts = sent(seen, "PUT", "instances/tako-prod")
    assert len(puts) == 1
    assert puts[0]["name"] == "Tako Prod"
    assert puts[0]["metadata"] == {"region": "eu-west", "tier": "platinum"}
    assert sent(seen, "PATCH", "instances/tako-prod") == [{"status": "DEGRADED"}]
    assert state["metadata"] == {"region": "eu-west", "tier": "platinum"}
    assert (state["name"], state["status"]) == ("Tako Prod", "DEGRADED")
    assert set(out["changes"]) == {"name", "metadata", "status"}
    assert any("written back whole with the other fields" in n for n in out["notes"])


async def test_other_fields_and_metadata_refused_write_nothing():
    # Kaiten refuses the metadata, on whichever write carries it: neither the rename nor the
    # metadata nor the status is applied, and the caller reads Kaiten's refusal.
    refusal = (
        422,
        {
            "status": 422,
            "code": "MetadataValidation.Failed",
            "detail": "metadata does not satisfy the resource schema",
        },
    )
    state = {**INSTANCE, "metadata": dict(HELD)}

    def put(r):
        body = json.loads(r.content)
        if body.get("metadata") != HELD:
            return refusal
        state.update(name=body["name"], metadata=body["metadata"])
        return 204, None

    def patch(r):
        body = json.loads(r.content)
        if "metadata" in body:
            return refusal
        state.update(body)
        return 204, None

    seen = api(
        {
            ("GET", "/instances/tako-prod"): lambda r: json.loads(json.dumps(state)),
            ("PUT", "/instances/tako-prod"): put,
            ("PATCH", "/instances/tako-prod"): patch,
        }
    )
    result = await call(
        "kaiten_update_instance",
        instance="tako-prod",
        name="Tako Prod",
        metadata={"seats": "x"},
        status="DEGRADED",
    )
    assert result.is_error
    assert "MetadataValidation.Failed" in result.content[0].text
    assert len(sent(seen, "PUT", "instances/tako-prod")) == 1
    assert sent(seen, "PATCH", "instances/tako-prod") == []
    assert (state["name"], state["metadata"]) == (INSTANCE["name"], HELD)
    assert state.get("status") == INSTANCE.get("status")


async def test_a_metadata_refusal_stands_as_kaiten_gave_it():
    refusal = (
        422,
        {
            "status": 422,
            "code": "MetadataValidation.Failed",
            "detail": "metadata does not match the declared fields",
            "errors": [{"location": "metadata.seats", "message": "expected integer"}],
        },
    )
    api(
        {
            ("GET", "/instances/tako-prod"): {**INSTANCE, "metadata": HELD},
            ("PATCH", "/instances/tako-prod"): refusal,
        }
    )
    result = await call("kaiten_update_instance", instance="tako-prod", metadata={"seats": "x"})
    assert result.is_error
    assert "MetadataValidation.Failed" in result.content[0].text


async def test_no_metadata_no_patch_of_it():
    seen, _ = tako(merges=True)
    out = await update(status="DEGRADED")
    assert sent(seen, "PATCH", "instances/tako-prod") == [{"status": "DEGRADED"}]
    assert out["changes"] == {"status": {"from": None, "to": "DEGRADED"}}
