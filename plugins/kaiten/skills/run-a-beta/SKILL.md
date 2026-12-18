---
name: run-a-beta
description: Run a feature's beta on a Kaiten feature flag - a private beta for invited Instances, a public beta customers opt in to, an open beta on for everyone who did not opt out, then general availability - by writing the flag's stage and rules and the Instances' beta lists. Use when the person asks to start a beta, invite or remove a customer from one, open a beta to opt-ins or to everyone, release a feature in beta, or turn a beta off.
---

# Run a beta

The person's own instructions come first. Every write below is made only when the person asked for it,
and only after stating the exact call and what it changes. To explain why an Instance gets a beta or
not, without changing anything, use the `explain-feature-access` skill instead.

A beta is one flag. Its metadata `stage` (`private_beta`, `public_beta`, `open_beta`) is a label no rule
reads; the rules decide. They read three lists of flag slugs on each Instance's metadata: `betaAccess`
(the vendor's invitations), `betaOptIn` and `betaOptOut` (the customer's choices). The default variant
stays `off` at every stage.

## 1. Read before anything

1. Call `kaiten_get_flags` with `flag` (its slug): its stage, ordered rules,
   default and, under `beta`, whether the three lists are declared and accept the slug.
2. Find each Instance the person names with `kaiten_search` (`query`). A customer with several
   Instances: `kaiten_get_customer` lists them; ask which ones. An invitation is per Instance.

## 2. The rules, each guarded

Here `<flag>` is the flag's slug:

```text
Opted out  -> off  has(__kaiten.instance) && has(__kaiten.instance.metadata.betaOptOut) && '<flag>' in __kaiten.instance.metadata.betaOptOut
Invited    -> on   has(__kaiten.instance) && has(__kaiten.instance.metadata.betaAccess) && '<flag>' in __kaiten.instance.metadata.betaAccess
Opted in   -> on   has(__kaiten.instance) && has(__kaiten.instance.metadata.betaOptIn) && '<flag>' in __kaiten.instance.metadata.betaOptIn
Everyone   -> on   has(__kaiten.instance)
```

The `has()` guards make a rule answer a clean no when the evaluation names no Instance, or the Instance
has no such list. Before saving a new rule, call `kaiten_test_rule` with `rule` and `instance` for an
Instance it should match and one it should not.

`kaiten_save_flag` with `rules` replaces the whole list, first match first: always pass every rule, in
order. Its `metadata` merges: pass `{"stage": ...}` alone.

## 3. The stages

1. **Private beta**: `kaiten_save_flag` with `flag`, `name` (to create it), `metadata`
   `{"stage": "private_beta"}` and `rules` [Invited]. If the answer is `rejected` with `beta.fix`, the
   lists are missing or refuse the slug: state the `kaiten_save_metadata_field` calls it lists, make
   them when the person agrees, then save again.
2. **Invite** each Instance, one at a time: read its `betaAccess` with `kaiten_get_instance`
   (`instance`), then call `kaiten_update_instance` with `instance` and `metadata`
   `{"betaAccess": [...]}`, the current list plus the slug. The value replaces the whole list; other
   keys are kept. Pass `metadata` alone in that call, so that Kaiten merges it; with another field, the
   metadata is written back whole.
3. **Public beta**: `kaiten_save_flag` with `metadata` `{"stage": "public_beta"}` and `rules`
   [Opted out, Invited, Opted in]. Opted out comes first so that any customer, an invited one included,
   can turn the beta off. The customer's choice is written by the vendor's product; write `betaOptIn` or
   `betaOptOut` here only when the person says the customer asked, both lists in one call, never a slug
   in both.
4. **"To all"** has two meanings: ask which.
   - **Open beta**: `{"stage": "open_beta"}`, and Everyone added last. Customers who opted out stay out.
     Going back is `{"stage": "public_beta"}` and the rules without Everyone; no choice is lost.
   - **General availability**: `metadata` `{"stage": null}` and `rules` [Everyone] with the rule `true`.
     Opt-outs are no longer read.

Never change the default to `on`: `kaiten_save_flag` with `enabled: false`, the kill switch, serves the
default to everyone.

## 4. Check the outcome

After each change, call `kaiten_evaluate_flags` with `instance` and `flags` (the slug), for an invited
Instance, one that opted out and one untouched. `TARGETING_MATCH` names the rule that served;
`DEFAULT` means none matched. An evaluation naming only a `customer` gets the default, by design.

Report each answer's status. Never delete the flag, reuse its slug or remove a slug from the lists'
enumerations as part of this.
