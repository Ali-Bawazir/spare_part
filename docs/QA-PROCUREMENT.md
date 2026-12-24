# Procurement QA — what a session can prove that a test cannot

The automated acceptance suite
(`procurement/test_allocation_acceptance.py`, 18 tests) covers the
checklist: the allocation shapes, the receipts, the bounded automatic
issue, the three tiers of change, the cost attribution, both documents
and the role permissions. Run it with:

    python manage.py test procurement.test_allocation_acceptance

What is left needs **a browser session with a real account** — the
visual check of the pages, the documents as they are downloaded, and
the permissions as they are experienced. This is the script.

Nothing here writes anything except the two steps marked *writes*.

---

## 1. The procurement manager

Sign in as the maintenance manager.

| # | do | expect |
|---|---|---|
| 1 | open `/procurement/` (the requests) | the list shows a **Stage** column: *Approval*, *Order*, *Receiving*, *Invoice*, *Cost*, and one row per **line** |
| 2 | open a request | the request's **Lines** table shows every line: the part, the quantity, the work order, and how far the line has got (*pending*, *partly ordered*, *ordered*, *partly received*, *received*); the **Orders** row lists the orders that answer it; the **Allocations** table shows the destination, the allocated, the received and the issued quantity |
| 3 | open `/procurement/purchase-orders/` (the orders) | the **Requests** column links back to the request each order came from |
| 4 | open an order | the **Allocations** card shows every destination of every line |
| 5 | press **Allocate a request** on an order | the screen offers the pending requests whose part is on the order; the quantity that is still free is shown |
| 6 | open **New purchase order** | each line asks **Going to (work order)**; leave it empty for general stock |
| 7 | create an order with one line for a work order and one line with no destination | the order page shows a work-order allocation and a general-stock allocation; the stock one is marked *General stock* |
| 8 | press **Download PDF** on the order | the document has the company mark, the **Allocations** table (destination, allocated, received, issued) and the *Ordered · received · invoiced · booked* block |
| 8b | open **New purchase request** and add several lines | the request takes several parts at once — one request, one number, several lines; each line may name its own work order, or none |
| 8c | open a request and press **Edit** | the lines can be added, changed or removed — but a quantity that is already on an order cannot be reduced, and the request says why |

## 2. The warehouse

Sign in as the procurement officer or a warehouse user.

| # | do | expect |
|---|---|---|
| 9 | open an order's **Receive Items** page | one row per **destination**: where the quantity is going, what is still outstanding, and the three buckets |
| 10 | enter a quantity **larger than the allocation** | a message naming the part, the quantity and what is allocated; **nothing is written** |
| 11 | receive part of a line, then the rest (*writes*) | the line's received quantity is the sum; the allocation shows what has arrived for that destination |
| 12 | check the work order | the parts that were allocated to it were issued to it and charged to it — **only** those; the general-stock part stayed in the warehouse |

## 3. The permissions

Sign in as an operator or a technician.

| # | do | expect |
|---|---|---|
| 13 | open `/procurement/purchase-orders/<id>/pdf/` | you are sent to the dashboard; no document |
| 14 | open `/procurement/<pr id>/pdf/` | the same |
| 15 | open the order page and press **Receive Items** | you are sent away; the stock does not move |

## 4. PR #2 — the decision a manager makes

PR #2 asks for 2 × AIR-CYLINDER-30X30 against **WO-6**. Its status says
"converted to PO" but it carries no allocation: the order it was linked
to (PO-2026-0004) carries a *different* cylinder (AIR-CYLINDER-LA-20X25-S),
and the order that delivered the right part (PO-2026-0005, 3 units
received) is already fully allocated to PR #3.

So the system will not attach PR #2 to PO-2026-0005 — that order's line
is fully allocated and fully received, and attaching it would claim more
than the supplier was asked for. That is the rule working, not a fault.

What the manager can do, today:

* **check the facts first** — PO-2026-0005's line is `AIR-CYLINDER-30X30`,
  3 ordered, 3 received, allocated to PR #3; PO-2026-0004's line is
  `AIR-CYLINDER-LA-20X25-S`, 2 ordered, 0 received;
* **if PR #2's two units are still needed**, raise a new order from PR #2
  (**Create PO from this PR** on the request page). The new order gets its
  own allocation, the request is fulfilled when it arrives, and the
  history stays intact;
* **if the stock that PO-2026-0005 delivered already covers PR #2's need**,
  the request can be withdrawn: **Cancel** on the request page asks for a
  reason and records it. A request that is already on an order cannot be
  withdrawn — the order has to be cancelled, which is the procurement
  officer's call;
* whatever is decided, the **reason goes in the audit trail** — the
  allocation actions on the order page ask for one.

---
*Generated with the allocation work (2026-12-15), extended with the
purchase-request lines (2026-12-24). The automated suite covers
everything here that can be proven without a session; this script is
what is left.*

**What changed on 2026-12-24.** A request is now a document with lines,
so the script's rows 1, 2, 8b and 8c are new, and PR #2's line shows
*pending* — nothing is committed to an order, which is the truth, and
the reconciliation still reports the missing allocation.*
