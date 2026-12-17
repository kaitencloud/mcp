# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""The tool catalogue, one module per area of Kaiten.

Every module registers its read tools always, and its write tools only when
the server is not read-only. Annotations tell the client which is which.
"""

from __future__ import annotations

from fastmcp import FastMCP

# Every tool states all four hints. A tool that only adds (creates a record, issues a token) is not
# destructive; any write that can overwrite, deprecate, archive, cancel, revoke, delete, replace what
# runs, mark an invoice paid or start billing is. Kaiten is the world these tools touch, so they are
# closed-world, except those that send data to, or configure, a system outside it (a webhook's URL, a
# connector's settings): those set {"openWorldHint": True} on top of their preset.
READ = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
ADD = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
WRITE = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "idempotentHint": True,
    "openWorldHint": False,
}
# A write whose repetition is not a no-op (a usage report counts every time) sets
# {"idempotentHint": False} on top of its preset.


def register_all(
    mcp: FastMCP,
    *,
    writes: bool,
    ai_enabled: bool = False,
    hide_ai_entitlements: bool = False,
    hosted: bool = False,
) -> None:
    """Register the catalogue.

    ai_enabled registers the AI credit tools (models, rules, history, charges, refunds). It does
    not change the generic tools: since 0.2.0 they list, create and meter NUMBER_AI_CREDIT
    entitlements like any other, and turning the AI tools off must not take that away.
    hide_ai_entitlements is the stricter projection, off unless a caller asks for it: the generic
    tools then omit and refuse AI credit entitlements.
    hosted is the server Kaiten runs for its users: it handles no secret, so the tools that would
    take or show one are left out or answer without it.
    """
    from . import (
        access,
        accounts,
        billing,
        catalog,
        delete,
        flags,
        overview,
        releases,
        settings,
        usage,
        webhooks,
    )

    ai_enabled = ai_enabled is True
    # The generic modules' ai_enabled says whether AI entitlements are visible to them.
    visible = hide_ai_entitlements is not True
    aware = (overview, accounts, usage, catalog, flags, delete)
    secrets = (access, settings, webhooks)
    for module in (
        overview,
        accounts,
        usage,
        catalog,
        billing,
        flags,
        releases,
        access,
        settings,
        webhooks,
        delete,
    ):
        if module in aware:
            module.register(mcp, writes=writes, ai_enabled=visible)
        elif module in secrets:
            module.register(mcp, writes=writes, hosted=hosted)
        else:
            module.register(mcp, writes=writes)
    if ai_enabled:
        from . import ai

        ai.register(mcp, writes=writes)
