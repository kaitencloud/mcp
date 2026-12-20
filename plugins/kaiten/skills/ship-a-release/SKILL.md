---
name: ship-a-release
description: Record a release of the product in Kaiten - create the Release with its component versions, then deploy it to deployment zones one at a time, saying what each zone runs and which Instances it holds before and after. Use when the person asks to ship, deploy, roll out or roll back a release or a version, asks what runs in a zone or where a release runs, or asks to cut a release from component versions.
---

# Ship a release

The person's own instructions come first. Every write below is made only when the person asked for it,
and only after stating the exact call and what it changes. When the person only asks what runs where,
stop after step 1.

**What Kaiten does.** Kaiten records which Release each zone runs; it does not perform the deployment.
Deploying through Kaiten appends an entry to the zone's deployment journal and publishes the event
`RELEASE_DEPLOYED`. The vendor's own pipeline ships the artifacts, before Kaiten records the landing, or
after, when its runner acts on that event. Ask the person which, and never say Kaiten deployed the code.

## 1. Read what runs now

1. Call `kaiten_get_deployments` without arguments: every zone with the Release it runs and how many
   Instances it holds, and every Release with its components and the zones running it.
2. For each zone the person named, call `kaiten_get_deployments` with `deployment_zone`: its Release, its
   components and its Instances. A name such as "staging" may match several zones, or none: ask which
   slugs, in which order.

## 2. Create the Release

1. If the version already exists, step 1 shows it with its components. A Release is immutable: the same
   version with the same components reports `unchanged`, with other components it is refused. A change
   means a new version.
2. Otherwise, state the version and each component as `name@version`, and compare the names with the
   components of the Release the zones run now: a component name that does not exist yet is registered
   as a new component, so a misspelt name creates one.
3. Call `kaiten_create_release` with `version`, `components` and, if the person gave one, `description`.
   Report the components its answer says it registered.

## 3. Deploy, one zone at a time

In the order the person gave, and only to the zones they named. For each zone:

1. State the zone, the Release it runs now, the Release it will run, and the Instances it holds: every
   Instance in the zone runs what the zone runs, so deploying replaces what they all run.
2. Call `kaiten_deploy_release` with `deployment_zone` and `release` (its version or slug). Report its
   status: `updated` with the Release it replaced and the affected Instances, or `unchanged` if the zone
   already ran it.
3. Call `kaiten_get_deployments` with `deployment_zone` and confirm the zone runs the new Release.
4. Before the next zone, wait for the person to say to go on, unless they asked for every zone in one go.

## Going back

A rollback is a deployment of the earlier Release: `kaiten_deploy_release` with the zone and that
Release's version. The journal keeps both entries; nothing is rewritten. Name the Release the zone goes
back to and its Instances first, as for any deployment.

## Never, as part of this

- Delete a Release, even one that turned out wrong: a deployed Release stays in the journal, and a new
  version replaces it.
- Move an Instance to another zone to work around a deployment: that is `kaiten_update_instance`, and
  only when the person asks for it.
- Change a zone's name, type or metadata with `kaiten_save_deployment_zone`.

## Answer

One row per zone the person named: the zone, the Release before, the Release after, the status of the
call and the number of Instances. End with the zones that still run the earlier Release.
