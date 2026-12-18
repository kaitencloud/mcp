---
name: explain-feature-access
description: Explain why a Kaiten customer or Instance does or does not get a feature, a feature flag variant, a beta, a quota or a configuration value, from the flag rules and License grants that decide it. Use when the person asks why a customer sees or does not see something, why a flag serves a given variant, or what would have to change for a customer to get a feature. It reads, and changes nothing unless asked.
---

# Explain why a customer does or does not get a feature

The person's own instructions come first. This explanation only reads; a change is made only when the
person asks for it after reading the explanation.

## 1. Find the Instance and the feature

1. Find the customer or Instance with `kaiten_search` (`query`). A customer that runs several Instances:
   `kaiten_get_customer` lists them; ask which one, or explain each.
2. Find what "the feature" is. It can be a feature flag (`kaiten_get_flags` without arguments lists
   them), an entitlement of the License (`kaiten_get_catalog` without arguments lists the catalog), or
   both: a flag rule can read an entitlement.

## 2. A feature flag

1. Call `kaiten_evaluate_flags` with `instance` and `flags` (the flag's slug). Pass `context` only with
   attributes the person says their product sends, such as a user's role; never invent them. The answer
   gives the value, the variant and the reason:
   - `DISABLED`: the flag is off, and serves its default to everyone.
   - `DEFAULT`: no rule matched.
   - `TARGETING_MATCH`: a rule matched; the answer names it.
   - `SPLIT`: a rollout put the Instance in this variant.
   - `ERROR`, or rules listed as failed: a rule could not run; quote the reason.
2. When the result surprises the person, call `kaiten_get_flags` with `flag` for its ordered rules
   (first match wins). For each rule before the one that served, call `kaiten_test_rule` with `rule`
   (its CEL text) and `instance`: it says whether the rule matched and which facts it read. Name the fact
   that decided, for example the Instance's License version or an entitlement's value.
3. A beta flag reads three lists in the Instance's metadata: `betaAccess` (the vendor's invitation),
   `betaOptIn` and `betaOptOut` (the customer's choice). `kaiten_get_instance` shows them.

## 3. An entitlement

1. Call `kaiten_get_instance` with `instance`: the features it is entitled to, its configuration values
   and its usage against each limit. These are effective values: the License's grant with add-ons,
   voucher boosts and an exception applied.
2. Compare with the grant of its License version: `kaiten_get_catalog` with `plan`. When they differ,
   `kaiten_get_billing` with `instance` lists the add-ons it holds and the vouchers it redeemed.
3. For a quota, `kaiten_get_usage` with `instance` and `entitlement` gives the usage, the limit and the
   state.

## 4. Answer

Give, in this order: what the customer gets, the reason in one sentence, the evidence (the rule, the
grant, the add-on or the voucher, with its slug), and what would change the outcome. Name the call that
would make that change without making it. If the person then asks for it, state the call and every
Instance or customer it affects first. `kaiten_save_flag` replaces the whole list of rules when given
`rules`, so read the current rules and pass them all.
