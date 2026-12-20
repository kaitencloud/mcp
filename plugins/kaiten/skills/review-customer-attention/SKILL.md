---
name: review-customer-attention
description: Review which customers in a Kaiten organization need attention - Instances at or close to a usage limit, License terms ending or ended, unhealthy Instances, Instances on an archived License version - and say what each one needs. Use when the person asks who needs a look, which customers are close to a limit, whose License ends soon, or wants an account review before renewals or a customer meeting. It reads and changes nothing.
---

# Review the customers that need attention

The person's own instructions come first: a window, a threshold, a customer or a plan they name replaces
the defaults below. This review only reads. It never calls a tool that writes.

## Defaults

- License terms: ending within **30 days**, and those already ended.
- Usage: at or above **80%** of the limit.

## Steps

1. Call `kaiten_overview` with `attention_within_days` set to the window. Its list of Instances that need
   attention is the starting set; keep its counts for the opening line of the answer.
2. Call `kaiten_get_usage` with `min_percent` set to the threshold, and with `customer` or `plan` when the
   person narrowed the review. Keep the rows in the states `warning`, `at_limit`, `overage` and `over`.
   - Each row is measured against the Instance's effective limit. When `limit_includes` names add-ons,
     voucher boosts or an exception, say so: the License alone grants less.
   - A row with `enforced: false` is a combined entitlement. It is shown, never enforced: report it as
     information, never as a limit reached.
   - For an entitlement that counts per resource, the row is the Instance's highest resource. To name the
     resources, call `kaiten_get_usage` again with that `entitlement` and `by_resource: true`.
3. Call `kaiten_list_instances` with `license_ends_within_days` set to the window. The answer includes
   Instances whose term already ended: keep them apart from those that end later.
4. For an Instance at or over a limit, call `kaiten_get_audit_trail` with `instance` and `since` (the
   start of the window) to say since when, and whether usage reports were refused.
5. When the person asks about one customer, call `kaiten_get_customer` with `customer` for the full view
   instead of steps 2 to 4.

## Answer

Open with one line: how many customers and Instances need attention, out of how many. Then one table per
group, most urgent first, and leave out empty groups:

1. License term ended
2. Over a limit, or at a hard limit
3. License term ending in the window
4. Close to a limit
5. Unhealthy, or on an archived License version

Each row gives the customer, the Instance slug, the fact (the entitlement with its usage and limit, or
the end date) and what could be done: a renewal, a move to another plan, an add-on. Name the tool that
would do it (`kaiten_update_instance`, `kaiten_set_instance_addon`) without calling it. If the person
then asks for a change, state the call and the Instance it changes before making it.

Never guess a figure: when a call fails or a field is missing, say so in the row.
