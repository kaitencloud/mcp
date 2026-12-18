---
name: change-a-license
description: Change what a Kaiten plan's License grants - a quota, a feature, a configuration value or a price - without surprising the customers already on it. Use when the person asks to raise or lower a limit, add or remove a feature, reprice a plan, publish a new License version or move Instances to it, or asks what such a change would do to existing customers.
---

# Change a License without surprising its customers

The person's own instructions come first. Every write below is made only when the person asked for it,
and only after stating the exact call and what it changes. When the person only asks what a change
would do, stop after step 2.

## 1. Read before anything

1. Find the plan with `kaiten_search` (`query`) if the person did not give its slug.
2. Call `kaiten_get_catalog` with `plan`: each version with its state (DRAFT, PUBLISHED, ARCHIVED), how it
   is sold, the Instances on it and its grants. A DRAFT lists under `to_decide` the entitlements its
   License matrix still marks to decide.
3. Call `kaiten_get_billing` without arguments: it says whether billing is on.

## 2. Say what the change would touch

Tell the person, before any write:

- which version is current, and whether one is pinned as the default;
- how many Instances, and which customers, sit on each version;
- if billing is on, that an Instance with a live subscription cannot change License, and that a version
  a subscription bills takes no new price. Check an Instance with `kaiten_get_billing` and `instance`.

Then offer the two ways, and let the person choose:

- **A new version (recommended).** Nobody moves until an Instance is moved. This is the default.
- **An edit in place** of a published version. It changes every Instance on that version at once.
  Offer it only when the person wants exactly that, and name the Instances it changes.

## 3. A new version

1. Call `kaiten_save_license` with `new_version_of` (the plan), `draft: true`, the `grants` to change
   and, if the person gave one, `version_name`. It copies the current version's grants; only those passed
   change, and `null` removes a grant. A NUMBER grant takes a number, `-1` for unlimited, or
   `{"value": v, "overage_percent": p}`.
2. Read it back with `kaiten_get_catalog` and `plan`: check the grants, and that `to_decide` is empty.
   Granting a marked entitlement clears its mark; a mark the person wants lifted otherwise is lifted in
   the Kaiten console.
3. If billing is on: call `kaiten_get_prices` with `license` (the draft). Change prices now, with
   `kaiten_save_prices`, if the person asks: once a subscription bills the version, Kaiten refuses new
   prices. `kaiten_get_prices` with `license` and `instance` previews what that Instance would be billed
   on the draft, and writes nothing.
4. Publish when the person says so: `kaiten_set_license_state` with `license` and `action: "publish"`.
   Say first that a plan without a pinned default serves its highest published version, so new
   Instances on the plan get this one. To keep new Instances on the old version, pin it with
   `action: "make_default"` on the old version.

## 4. Move Instances

Move only the Instances the person names, or a list they approved.

1. List them with `kaiten_list_instances` and `license` (the old version).
2. For each one, call `kaiten_update_instance` with `instance` and `license` (the new version), one at a
   time, and report each answer's status. An Instance with a live subscription is refused: report it,
   never work around it.

## 5. An edit in place

Only after the person confirmed it, with the Instances named: `kaiten_save_license` with `license`
(the version) and the `grants` to change. Report the Instances its answer lists.

Archiving the old version (`kaiten_set_license_state`, `action: "archive"`) withdraws it from sale;
Instances on it keep it. Do it only when asked.
