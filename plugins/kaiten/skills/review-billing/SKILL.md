---
name: review-billing
description: Review billing in a Kaiten organization - overdue invoices, invoices held or waiting for the accounting system, and what the next invoice of a customer's Instance will contain - for a month-end close or a customer call. Use when the person asks which invoices are overdue or waiting, what a customer will be billed next, or for a billing review. It reads, and changes nothing unless asked.
---

# Review billing

The person's own instructions come first. This review only reads. It writes only when the person asks
for a precise change, after stating it.

## Steps

1. Call `kaiten_get_billing` without arguments. If billing is off, say why, as the answer states, and
   stop.
2. Call `kaiten_get_invoices` three times, with `view` set to:
   - `overdue`: issued, unpaid past the due date;
   - `held`: a draft held for its usage journal;
   - `handoff`: issued with no payment provider, waiting for the organization's accounting system.
   Add `customer` when the person names one.
3. For an invoice the person asks about, call `kaiten_get_invoices` with `invoice` (its id): its lines,
   each with the arithmetic Kaiten composed it from.
4. For the next invoice of an Instance, call `kaiten_get_billing` with `instance`: the subscription, its
   next boundary, the invoice that boundary will issue from the usage so far, and a scheduled change or
   cancellation. Do it for the Instances the person names, or for those of the customers found in step 2.
   Usage can still grow before the boundary: say "so far".

Amounts are in the currency's minor units: 4900 EUR is 49.00 EUR. Show them in the currency's usual
form, and never add up amounts in different currencies.

## Answer

One table per group, leaving out the empty ones: overdue (invoice, customer, amount, due date, days
late), held, waiting for the accounting system, then the next invoices (Instance, boundary date,
amount so far, a scheduled change). End with the totals per currency.

## Changes, only when asked

- Recording a payment: `kaiten_mark_invoice_paid` applies only to an invoice the organization collects
  itself, with no payment provider. Before calling it, state the invoice id, its amount and the date
  it was paid (`paid_at`), and pass the accounting system's number as `external_reference` if the
  person gives it. An invoice a payment provider collects is settled there.
- A review never cancels a subscription, changes a price or redeems a voucher.
