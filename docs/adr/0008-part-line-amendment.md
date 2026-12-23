# ADR-0008: Manager Amendment of Approved Work Order Part Lines

**Date:** 2026-12-19
**Status:** Accepted
**Deciders:** System Architect

---

## Context

A technician raises a part request on a work order and a manager approves
it. The manager can then discover the request was wrong: the machine needs
four bearings rather than ten, the part is not needed at all any more, or
the machine takes a different bearing series than the technician assumed.

Today the manager has exactly two options on an approved line:

- **Issue it from stock** — the full approved quantity, even when only a
  fraction is needed.
- **Cancel it** — the whole line, which is all or nothing.

There is no way to approve *part* of a request, and no way to swap the part
for another one. The workarounds are all bad: the manager cancels and asks
the technician to re-submit (a human round-trip, often across shifts), or
the manager issues the wrong quantity and the surplus is consumed.

A second problem sits underneath: cancelling an approved line set its
status to `REJECTED`, the same status used when the manager refuses a
technician's request before approving it. "The technician asked for the
wrong part" and "the manager approved it and then changed their mind"
became indistinguishable in every report. `CONTEXT.md` and
`inventory/results.py` already referred to a `CANCELLED` status that did
not exist.

A third problem: the part request pipeline is
Requested → Approved → Allocated → Issued, and the **shortage** flow adds a
second record (`PartShortageReport`) whose total is split into
issue / procure / reject. Those three buckets must always add back up to
the report's total (`PartShortageDecision.clean`). Any feature that changes
"how much does this work order need" has to move both records together, or
the books stop balancing and a Purchase Request is raised for a part the
manager deliberately did not order.

---

## Decision

### 1. The amendable window is "approved but not issued"

Approval does not deduct stock. `approve_part_request` sets `approved_qty`
and runs `PartAllocationService.allocate_one`, which creates an
`InventoryReservation` — a soft claim. The physical deduction, the
`StockMovement` and the cost posting happen later, in
`execute_warehouse_issue`.

So an `APPROVED`/`ALLOCATED` line has no stock movement and no posted
cost, and can be amended cheaply and safely. An `ISSUED` line has all
three. **Amendment applies to `APPROVED`/`ALLOCATED` lines with
`issued_qty == 0` and nothing else.**

Emergency lines are auto-issued at request time (`request_part_on_wo`), so
they are already `ISSUED` and are excluded by the same rule. This keeps the
existing one-way emergency design intact: the stock stays consumed and the
cost stays posted.

### 2. Three operations, one service module

`inventory/services_amendment.py`:

- **`reduce_approved_part_request`** — cut the quantity.
- **`cancel_approved_part_request`** — withdraw the part (the existing
  service, changed).
- **`replace_approved_part_request`** — swap the part.

Manager-only (`role_required(MANAGER, SUPER_ADMIN)` plus a new
`amend_approved_part_request` capability), POST-only, and every one of them
requires a reason of at least 15 characters. The audit trail is the point
of an amendment: "why did the manager change an approved request" has to be
answerable months later.

### 3. A trim is not a shortage

The canonical shortage formula was `max(0, requested_qty − approved_qty)`.
Trimming an approved line from 10 to 4 would make it read as a 6-unit
stock gap, and a gap raises a Purchase Request — ordering parts the manager
just decided not to have.

So `PartIssueLine.trimmed_qty` was added, and the formula became:

```
shortage_qty = max(0, requested_qty − approved_qty − trimmed_qty)
```

A trim is recorded as a trim. It never becomes a shortage, and it never
raises a Purchase Request.

### 4. Cancelled is not rejected

`PartIssueLine.Status` gained `CANCELLED`. A cancelled line is one the
manager approved and then withdrew; a rejected one is one the manager
refused before approving it. The reason moves to a new `cancel_reason`
field (with `cancelled_at` and `cancelled_by`), leaving `rejection_reason`
to mean what it says.

`approved_qty` is deliberately **kept** on a cancelled line: it is the
historical record of what the manager had approved before withdrawing it.
Every commitment and cost aggregate filters on status, so a `CANCELLED`
line drops out of them regardless — no aggregate needs to know about the
new status.

No data migration backfills the old behaviour: legacy `REJECTED` rows stay
as they are, so historical rejection rates still mix the two. This is
recorded rather than hidden.

### 5. Replace is soft, never in place

Mutating `line.part` in place would be simpler, and it was rejected: it
erases the record of what the technician actually asked for, which is the
only way to answer "how often does the manager substitute parts, and which
ones" and to check whether technicians are picking the wrong parts.

Instead the old line is cancelled and a **new line takes its place**,
linked both ways:

- `previous_attempt` (new → old) — the lineage link, already used by the
  technician's re-review flow.
- `replaced_by` (old → new) — so the substitution report and the UI do not
  have to search the reverse relation.

The new line inherits `requested_by` (who originally asked), `activity_uuid`
and `activity_label` (so both lines still read as **one** maintenance
activity on the work order timeline), and is created directly `APPROVED`
with the manager as the approver.

`unique_active_pil_per_wo_part` forbids two active lines for the same
(work order, part), so a replacement into a part that already has an
active line on that work order is refused with a message naming the
conflicting line, rather than silently merging.

### 6. The shortage report moves with the line

On a shortage-backed line the work order's real need is the report's
`qty_requested`, not the line's `approved_qty` (which, after a decision,
holds the *issue* bucket). Reducing the total is therefore a two-object
operation:

| Shortage report state | What happens |
|---|---|
| `PENDING_REVIEW` (no decision yet) | The report's total is lowered to the new total. The manager's upcoming decision must balance against the new number. |
| `APPROVED` (a decision exists) | The caller must supply a new issue/procure/reject split summing to the new total. The decision, the line and any Purchase Request are re-balanced together. |
| `IN_FULFILLMENT` / `FULFILLED` / `BLOCKED` / `CLOSED` / `REJECTED` | Refused. Execution has started; the decision is locked. |

Cancelling a shortage-backed line retires the report: a `PENDING_REVIEW`
report is rejected, anything else moves to `CLOSED`, which releases the
reservation and cancels the pending Purchase Requests. A withdrawn part
must not leave a live shortage holding stock and a purchase order.

The Purchase Request is kept in step rather than left stale: a
procurement quantity of zero cancels the request, a changed quantity
updates it, and a request already converted to a Purchase Order is left
alone — cancelling a raised PO is the procurement officer's call.

### 7. Freed stock is re-offered

`PartAllocationService.reallocate_for_part` was already there but was only
wired to goods receipt. Every amendment now calls it, so the units freed
by a reduction or a cancellation reach the next work order waiting for
that part instead of sitting in free stock.

### 8. The controls live on the parts table

The first version put the amendment actions inside the *Lines Awaiting
Warehouse Issue* panel. That panel only appears when a line is
APPROVED/ALLOCATED **and** has not been issued from stock — a narrow
window. A manager looking at a work order whose part had already been
issued saw the ordinary *Manager actions* card and a parts table with no
action column at all, and concluded the feature was missing.

So the actions moved onto the *Parts issued / requested* table: one
column, per line, showing what can be done to that line. A line that
cannot be amended says why (`Issued — not amendable`) instead of
silently offering nothing. The column is rendered only for managers, so a
technician's table is unchanged.

The markup lives in one partial, `templates/maintenance/_part_line_actions.html`,
included from the table **and** from the warehouse panel — so the panel
keeps its warehouse controls and offers the same amendment actions, with
one copy of the markup.

### 9. A request awaiting a decision may have its part replaced

The original decision covered APPROVED/ALLOCATED lines only. But the
most common substitution of all — the technician asked for the wrong part
and it has not been approved yet — was still impossible: the manager's
only option was to reject and let the technician re-request, which is
exactly the round-trip this feature was meant to remove.

A PENDING request is the cheapest moment to swap: nothing is approved,
nothing is reserved, no stock has moved and no cost has been posted. The
old request is refused (reason recorded, the technician's original ask
stays on the record) and a new request is raised for the replacement
part, linked by `previous_attempt` and inheriting the `activity_uuid`.

**The replacement stays a request.** A substitution does not approve
anything — the replacement goes through the same approval gate as any
other request. `replace_part_request` dispatches on the line's status, so
there is one button and one endpoint either way.

### 10. The direct-issue path left an issued line saying "approved"

`_deduct_and_record_issue` — the manager's *Issue to WO* override —
deducts the stock and posts the cost in one step, but left the line's
status at APPROVED. A line like that was wrong in three ways:

* it **looked amendable** when it was not — the stock was gone and the
  cost was posted, which is the exact confusion that started this work;
* it **blocked a legitimate re-request**: `request_part_on_wo` treats a
  line as "already requested" when its status is in
  `ACTIVE_REQUEST_STATUSES`, and the database enforces the same set with
  the `unique_active_pil_per_wo_part` index — so the same part could not
  be requested again on that work order, weeks after the first request
  had been issued and consumed;
* it **skewed the impact score**: `PartImpactService` counts work orders
  still waiting for a part from the same status set, so a consumed part
  kept counting as an open wait and inflated the procurement
  prioritisation.

The status is now ISSUED at the source, matching
`execute_warehouse_issue`, which sets ISSUED for any physical issue. The
blast radius was checked: the warehouse queue and the PO auto-fulfil both
filter APPROVED/ALLOCATED, so the line correctly leaves both;
`committed_material_cost` filters APPROVED/ALLOCATED/**ISSUED**, so the
cost still counts.

`manage.py repair_issued_part_lines` repairs the rows already written the
wrong way. It changes the status and nothing else — not the quantities,
not the stock, not the ledger — and only for **fully** issued lines: a
partially issued line still has a remainder in the warehouse queue, and
moving it would strand that remainder.

---

## Consequences

**What the manager gains**

- Approve part of a request instead of all of it.
- Withdraw a part without losing the record of what had been approved.
- Swap a part while keeping the technician's original request visible and
  the two lines grouped as one activity.

**What the reporting gains**

- "Requests rejected" and "approved requests withdrawn" are separate
  numbers.
- A substitution report is possible, because the old part, the new part
  and the technician who asked are all still on the record.

**What it costs**

- `PartIssueLine.Status` has one more member. Every `status__in` query was
  swept; `CANCELLED` was already excluded by construction from
  `ACTIVE_REQUEST_STATUSES` and from the unique constraint, so no
  aggregate needed changing.
- The shortage interaction is the most intricate part of the feature and
  is the part most likely to need refinement once managers use it.
- Historical `REJECTED` rows still mix the two behaviours. Backfilling
  them would need the audit log as a discriminator, which was judged not
  worth the risk at this stage.
- The amendment actions are now on the parts table as well as the
  warehouse panel, so the same controls appear twice on a page. One
  partial, two call sites — but two.
- The repair command is a permanent piece of the toolkit, not a one-off:
  it will catch any future row that ends up in the wrong state.

**Follow-up found while building**

`inventory/migrations/0025_wipe_seed_data_for_production.py` cannot apply
to a database that has rows referencing the six seed SKUs: it deletes the
`SparePart` rows while every FK to them is `on_delete=PROTECT`, and its
own docstring wrongly assumes "cascades handle" the dependents. It works
on a fresh production database (which is what it is for) but fails on a
populated development database. Left alone here — it is a shipped
migration — but worth fixing on its own terms.
