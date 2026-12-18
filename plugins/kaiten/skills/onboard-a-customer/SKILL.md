---
name: onboard-a-customer
description: Onboard a newly signed customer in Kaiten - the customer, its Instance on the right License version and deployment zone with its License term and, where billing is on, its subscription - after reading what exists and previewing the bill. Use when the person says a customer signed a plan, asks to onboard or provision a customer or a new Instance, or asks what a new customer on a plan would be billed.
---

# Onboard a customer

The person's own instructions come first. Every write below is made only when the person asked for it,
and only after stating the exact call and what it changes. When the person only asks what onboarding
would do or cost, stop after step 2.

## 1. Read before anything

1. Call `kaiten_search` with `query` (the customer's name or domain). A match means the customer
   exists: call `kaiten_get_customer` with `customer`, and check it runs no Instance for this deal yet.
2. Call `kaiten_get_catalog` with `plan`. The plan serves its pinned default version, else its highest
   PUBLISHED one: `current_version` names it. Name that exact version to the person.
3. Call `kaiten_get_deployments` without arguments: the zones, and the Release each runs.
4. Call `kaiten_get_billing` without arguments: whether billing is on, and the add-ons on sale.
5. If billing is on, call `kaiten_get_prices` with `license` (the version) and `preview: true`: its flat
   fees, and the invoice a subscription would issue now, with `add_ons` or `voucher_code` only if the
   person named them. A preview writes and redeems nothing.

## 2. Say what will be written

List the calls in order, with the customer and Instance slugs, the License version, the zone, the term
and the flat fee, and what the reads showed: an existing customer, a missing zone, billing off.

## 3. The writes, one at a time

1. **The customer**, if new or if the person gave details to add: `kaiten_save_customer` with `customer`,
   `name`, and `domain`, `external_customer_id`, `billing_email` when given. On an existing customer it
   changes only the fields passed. Stripe sending invoices to the customer needs a `billing_email`.
2. **The Instance**: `kaiten_provision_instance` with `customer`, `name`, `slug`, `license` (the exact
   version named in step 1, not `plan`, which resolves at the moment of the call), `deployment_zone`,
   `license_start`, and `license_end` or `term_days` (365 when omitted).
   - Always pass `slug`. This call is not safe to repeat: without a slug, a second call creates a second
     Instance; with one, it is refused as a slug conflict. After an error or a timeout, check with
     `kaiten_list_instances` and `customer` before calling again.
   - A DRAFT version can be assigned, to try it, but cannot be subscribed; an ARCHIVED one is refused.
   - Kaiten Cloud refuses a customer or an Instance past the organization's own plan limit
     (`EntitlementLimitReached`): report it, never work around it.
   - An Instance can later move to another zone, never leave its zone.
3. **The subscription**, only where billing is on and the person asked: `kaiten_subscribe_instance` with
   `instance` and `billing_period` (or `price`, an id from `kaiten_get_prices`), `provider` (`NOOP` by
   default: the organization's accounting system collects; `STRIPE` only if connected), and
   `collection_method`, `days_until_due`, `trial_days` or `start_at` if given. Say first:
   - the version must be PUBLISHED;
   - a base billed in advance issues the first invoice at once;
   - while the subscription lives, the Instance's License and customer cannot change, so the version
     must be right before this call.
4. **Add-ons and a voucher**, only when the person asked for them: `add_ons` and `voucher_code` on the
   subscription, or afterwards `kaiten_set_instance_addon` (`instance`, `addon`, `quantity`) and
   `kaiten_redeem_voucher` (`instance`, `code`). An add-on raises the Instance's effective limits at once
   and is billed at each boundary. A voucher code is a secret: never repeat it in the answer.

Report each answer's status (`created`, `updated`, `unchanged`, `rejected`) before the next call.

## 4. Check and hand over

Call `kaiten_get_instance` with `instance`: its License version, zone, the Release running there and its
entitlements. If subscribed, `kaiten_get_billing` with `instance` shows the subscription and next invoice.

A token for the customer's own integration is not issued by this server: it is created in the Kaiten
console.
