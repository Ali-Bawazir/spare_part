# ADR-0009: A Purchase Request Is a Document With Lines

**Date:** 2026-12-24
**Status:** Accepted
**Deciders:** System Architect

---

## Context

A purchase request used to be one part and one quantity. The model carried
`part`, `quantity`, `work_order`, `machine`, `component`, `unit_price` and
`source_shortage_report` on the request itself, and a `purchase_order`
column said which order it became.

That shape runs out of road quickly:

* the warehouse keeper wants to ask for six parts at once — six
  requests, six numbers, six chances to lose one;
* one order can answer only one of them, and a request that is answered
  by two orders has nowhere to put the fact;
* a request that is only partly ordered and a request that is only
  partly received read the same way, so the officer cannot tell
  "promised" from "delivered";
* an order for more than the demand asks for has nowhere to put the
  surplus — it either inflates the request or lands in the warehouse
  with no record of why.

The business was asked, and it answered: a request is a document with
lines; the work order is optional **per line**; one shortage raises one
request; the four quantities — requested, ordered, received, issued —
stay apart; a request may be answered by several orders; a partly
covered line stays purchasable; and nothing that already happened —
a receipt, an issue, a stock movement, a cost posting — is ever
rewritten.

---

## Decision

### The request is a header; the lines carry the truth

`PurchaseRequestLine` holds the part, the quantity, the work order
(optional), the machine, the component, the unit price and the
shortage report it came from. The request keeps its number, its notes,
its supplier, its status and its history.

A line says how far it has got:

| status | meaning |
|---|---|
| `pending` | nothing is on order |
| `partially_ordered` | part of the demand is on an order |
| `ordered` | all of it is on an order |
| `partially_received` | some of it has arrived |
| `received` | all of it has arrived |
| `cancelled` | the line was withdrawn |

The request says how far its lines have got: `pending`,
`partially_converted`, `converted_to_po`, `partially_fulfilled`,
`fulfilled`, `cancelled`. Committing a promise and receiving the goods
are different things, and the status says which has happened.

### The link is the allocation

`PurchaseOrderAllocation` gains `purchase_request_line`. The allocation
says how much of an order line is meant for which line of which
request. From it everything else follows:

* a line may be answered by several orders, and an order may answer
  several lines — the request's own `purchase_order` column could
  never say that;
* a line that is only partly ordered is still purchasable: the rest of
  the demand is visible and free;
* an order for more than the demand puts the surplus into general
  stock, with an allocation of its own;
* a receipt, an issue and the cost ledger all follow the allocation, so
  they follow the line.

### Nothing that happened is rewritten

Closing an order short releases the promise that never arrived and
touches nothing that did. Cancelling a request that is on an order is
refused: the supplier has been asked for it, and undoing that is
cancelling the order — the procurement officer's call, not the
manager's.

### The data is copied, not moved

Migration `procurement.0021_purchase_request_lines` gives every
request exactly one line carrying what it used to hold, and points
every allocation at it. The request's own columns **stay** for one
release, empty of meaning but harmless: the old values are still in
them, so a rollback needs no schema work and no data movement, and the
old code reads them again unchanged. The header's columns now mirror
its first line, which is the one the old code would have read. A later
migration drops them.

The request's **status** is left alone by the migration. It says what
happened to the request — "converted to an order" — and that is history
even where the order it names has no allocation pointing back at it.
Two of the requests in production are in exactly that state, and the
reconciliation reads their claim to find them; a migration that
rewrote the status would take the evidence with it. The lines carry
the truth, the header keeps the record.

### The old shape still works

A link from the work order page, a bookmarked form and a script post
the part and the quantity on the request itself. That is still
accepted, and it becomes a request with one line. The officer's price,
likewise, goes to the line it belongs to.

---

## Consequences

**Good.** The warehouse keeper raises one request for six parts. A line
that is half ordered says so. A request answered by two orders says so.
The reconciliation can say which of the two ways a quantity is wrong.

**Bad.** A request is no longer a single row that names a part: every
screen that showed a request's part now shows its lines. The
`purchase_request` → `purchase_order` link is gone from the model, and
so are the request's own `part`, `quantity`, `work_order`, `machine`,
`component`, `unit_price` and `source_shortage_report` columns — they
are deprecated, empty of meaning, and dropped in a later migration.

**Risk.** The migration is the one moment where the two shapes meet. It
was rehearsed on a copy of production data (PostgreSQL 16, the real
rows): every request kept its number, its status, its part, its
quantity and its work order; the received value stayed at 1090.00 SAR;
the procurement cost per work order stayed at 1000.00 for WO-2 and 0
for every other; and the rollback restored the old rows exactly.

---

## See also

* ADR-0001: Purchase Request vs Purchase Order Separation
* ADR-0008: Part Line Amendment
* `docs/QA-PROCUREMENT.md`
