# MMS production release — 2026-12

**Release commit:** `4c5203a5845a29ffa3d6cdda072e8d5f9d61ae6f`
**Archive branch:** `archive/2026-12-09-production` → points at the release commit
**Production tag:** `v1.1.0-production` (annotated) → points at the release commit
**Live deployment:** `RJm0nB_er17STqBYlO9Vp` — succeeded 2026-12-09 17:44:37 UTC
**Restore point:** backup `0b59db41-7cfc-4557-a8fa-e8a96eedc841` (pre-remediation)
**Baseline before this work:** `1e9dd53871151299a37acbd133296fca5482e145`

> The branch and the tag are deliberately left at the release commit. This
> document is committed after them, so `main` may move ahead of the archive
> branch — that is expected and is not a reason to move the tag.

---

## 1. Commits in this release

| Commit | Subject |
|---|---|
| `bfb9eba` | fix(upload): accept real browser MIME types, HEIC photos and 25 MB images |
| `eab9ce6` | fix(auth): let a session resolve its user when axes guards the backend |
| `61012dd` | fix(procurement): derive the PO status, make receiving safe |
| `9249943` | perf: cut the query count of the heavy pages |
| `624dbca` | chore(deploy): serialise the startup migration and document the release procedure |
| `c510aff` | feat(ui): foundation layer, self-hosted type, phone navigation for every role |
| `76a0ca8` | fix(ui): the sign-in page loads the self-hosted typefaces too |
| `ec2a08e` | fix(ui): multi-line {# #} comments were rendered as page text |
| `2c4558a` | feat(ui): the wide tables work on a phone, the desktop stays untouched |
| `d8e0143` | feat(ui): label the hand-written inputs, and mirror the layout properly |
| `ef06f19` | feat(ui): a state is a hue, an icon and a word — never a hue alone |
| `4c5203a` | refactor(ui): one voice recorder for the whole app, and the shell in a file |
| `7293fa5` | fix(time): show every timestamp in the plant's timezone, not UTC |
| `e128648` | feat(health): report the plant's clock with the health check |
| `79fcb9f` | feat(storage): a self-check for the media store |
| `fcf0598` | fix(upload): the product image button on the part page did nothing |
| `519d37e` | fix(parts): an emergency part request must not fail with a 500 |
| `2231b71` | refactor(upload): one attachment manager for the whole app |
| `5591f30` | fix(procurement): the "Close Short" button on an order did nothing |

## 2. Deployments

| Deployment | Commit | Status | Finished (UTC) |
|---|---|---|---|
| `RJm0nB_er17STqBYlO9Vp` | `4c5203a` | succeeded | 2026-12-09 17:44:37 |
| `KLDzqEXZZG66nRGgN1Qa2` | `ef06f19` | succeeded | 2026-12-09 17:17:18 |
| `QvPoOU6DJ8wQof60XiLwz` | `76a0ca8` | succeeded | 2026-12-09 16:19:28 |
| `oJDPYAtYA_n42G3j0dZKu` | `c510aff` | succeeded | 2026-12-09 16:17:47 |
| `zupI0CoJ3Q8S32LUq701S` | `624dbca` | succeeded | 2026-12-09 15:40:11 |
| `TzKj1MTi3vPosz7nKLOUm` | `e128648` | succeeded | 2026-12-10 13:31:52 |
| `KDscKFakXLqnibUplHi3h` | `7293fa5` | succeeded | 2026-12-10 13:19:34 |
| `qdggvrcm5VJ6QcIdW_F3P` | `79fcb9f` | succeeded | 2026-12-10 16:35:58 |
| `xRJkhdQAH-Opf70IcFSbu` | `fcf0598` | succeeded | 2026-12-10 16:46:17 |
| `AZOEuccJqITSBiUkJxy-J` | `519d37e` | succeeded | 2026-12-12 19:43:41 |
| `2yDpj0-ovMRSfYh2hDAOh` | `2231b71` | succeeded | 2026-12-13 13:30:53 |
| `7Dl-wSa22IraVGes64uBC` | `5591f30` | succeeded | 2026-12-14 10:40:06 |

## 3. Migrations

| Migration | Change |
|---|---|
| `maintenance/0058_attachment_category_other` | adds the `OTHER` attachment category |
| `maintenance/0059_phase_c_performance_indexes` | 5 composite indexes |
| `inventory/0026_phase_c_performance_indexes` | 2 composite indexes |

All are **index / choice only** — no data is rewritten, so a code rollback
leaves the schema valid and the indexes simply unused.

## 4. Rollback

* Code: roll the app back to the previous successful deployment
  (`KLDzqEXZZG66nRGgN1Qa2`). Safe — see above.
* Data: never rolled back with the code. Restore from the backup id above.
* A data repair is a separate, explicitly approved step; it runs with
  `--dry-run` first and is recorded in `docs/DEPLOYMENT.md` §5.

## 5. Timing metric (used for every performance gate from now on)

Reported the same way every time, so numbers are comparable:

* **Primary — server-side request duration.** The `duration_ms` the platform
  records per request, aggregated as **p50 and p95 over the review window**
  for each reviewed path.
* **Cross-check — client-side wall clock** per page from the review harness
  (`scripts/ui_review.py`), navigation → load.
* **Gate for a page set:** p95 ≤ **1500 ms** for every reviewed path, no
  single request over **3000 ms**, and no 5xx.

Reference points: before the performance work `/stock/` was p95 **8 176 ms**
and the app overall p50 104 ms / p95 1 913 ms; the same page now runs
**27 queries** instead of 2 542.

## 6. Test baseline (for comparison — not a new target)

| Suite | Result |
|---|---|
| `mms` | 56 tests, OK (1 skipped) |
| `accounts` | 5 tests, OK |
| `maintenance.tests` | 18 tests, OK |
| `inventory` | 67 tests, 11 errors — **pre-existing**, SQLite-specific |
| `procurement` | 56 tests, 1 failure + 10 errors — **pre-existing**, SQLite-specific |

## 6a. Post-release corrections (after the release commit)

The archive branch and the production tag stay at `4c5203a` on purpose.
Two corrections were made after it and are recorded here rather than by
moving the tag:

| Commit | Deployment | What |
|---|---|---|
| `7293fa5` | `KDscKFakXLqnibUplHi3h` | Every timestamp the user sees was printed in **UTC** — three hours behind the plant clock — because the display filters formatted the datetime directly instead of converting it to `Asia/Riyadh`. 121 template call sites and 14 Python paths were corrected, and the dashboard's "this month" window now follows the site's month. |
| `e128648` | `TzKj1MTi3vPosz7nKLOUm` | The health endpoint reports the plant's clock (UTC + site time), so a probe can confirm the deployed code is on the right timezone. |

Live check after the correction:

```json
{"status": "ok", "db": "ok",
 "time": {"utc": "2026-12-10 13:33:35 UTC",
          "site": "Dec 10, 2026 04:33 PM",
          "timezone": "Asia/Riyadh"}}
```

## 6b. Storage restored (Workstream A)

The app's S3 credentials had been revoked at the storage provider: every
`PutObject` returned 401 and every upload returned 500, with nothing in
the application to say so. A new bucket-scoped key (`1a606873…`, label
"spare-part") was issued and put into the app environment
(`set_env`, env version `65e1e98bba51`, restart). The bucket, its 354
objects and the CDN configuration were not changed.

Verified in production:

* `manage.py check_storage` — the app's own storage backend wrote,
  read back and deleted an object in the bucket: **OK**.
* The object it wrote was served through the CDN: **200**.
* The pre-existing attachments still serve: `green_smoke.png` 1945 B,
  the 324 KB screenshot and a QR PNG all **200**.
* The bucket is back to its original state: **354 objects,
  23 296 313 bytes**; the self-test object was removed.
* No `PutObject Unauthorized` in the runtime log any more.

While verifying the upload path with a real browser, a second fault
turned up: the spare part page wrapped its script in a closure while its
buttons call their functions from an inline `onclick`, so the product
photo upload, set-primary and delete buttons had never done anything.
Fixed in `fcf0598`.

**Next:** the secret was shared in a chat, so it should be rotated once
the upload path is confirmed working, and later moved to a vault.

### 6c. Emergency part request (500 on the work order page)

`POST /work-orders/5/request-part/` answered 500. Two defects were
stacked on the emergency path:

1. the request opened the line as PENDING and the emergency branch then
   asked the issue helper to issue it — and the helper created the line a
   second time, which broke the `unique_active_pil_per_wo_part`
   constraint and rolled the whole request back (no line, no stock
   movement, no cost);
2. the emergency result was missing a key the view reads, so even with
   the duplicate fixed the request still ended in a 500.

In production **both** emergency work orders had zero part lines — the
fingerprint of a path that had never once completed. The fix reuses the
line, adds the missing key, and reports an already-open request
honestly instead of claiming a submission that never happened.

Nothing needs repairing: WO 5 has no lines and the stock for the part
was never touched (the rollback protected it). The technician simply
retries the request.

## 6d. One attachment manager (E8b)

The uploader existed in five implementations — the reusable partial, the
spare part page, the purchase request / order / goods receipt pages, the
part adjustment page and the work order / repair officer pages. They had
drifted: the spare part copy hid its functions inside a closure (so its
upload button did nothing), and the purchase request form called a
function that was never defined on that page.

All five now use `static/js/mms-attachments.js` with the profile they
need (full / simple / form). Every endpoint, payload and permission is
unchanged, and the pages that had no "set as primary" button still have
none. Verified in a real browser across all five profiles — upload, set
as primary, delete — with no page errors.

## 6e. "Close Short" did nothing

The button on the order page is a link, so the first request is a GET —
and the view was decorated with `@require_POST`, so the link answered
**405**. The confirmation page existed but was never rendered.

Behind that sat a second fault: the loop over the order's purchase
requests skipped `CONVERTED_TO_PO` — the exact status of the requests
converted into *that* order — so no linked request was released and the
work order's "Awaiting Procurement" blocker stayed open.

Now a GET renders the confirmation page, and confirming closes the order
short: the linked request goes back to PENDING when nothing arrived
(procurement orders again) or PARTIALLY_FULFILLED when something did,
and the shortage blocker is resolved.

## 6f. The issue report: three commits

The operator reported that "the system is figuring out the issue" — the
issue form let the report be wrong in ways nobody was told about. Three
commits, each with its own tests.

**Commit 4 — `988ad9a` (deployment `XMBb0xXWpJ333nakpjwBe`).** The
failure category came from the form's *instance*; on a fresh form the
instance is unsaved, so the machine's own category was never
preselected. The mode dropdown held every mode of every category, so an
issue could be saved with a mode belonging to another category — and the
failure-mode report, which counts the issues that have a mode, silently
ignored them. The modes on offer are now the ones of the chosen category,
a foreign mode is refused with a message, and the choice survives when
the list is rebuilt.

**Commit 5 — `29a49ac` (deployment `HSWz4Plt0jF2O-OEmdF9m`).** The cap
that keeps a receipt inside the ordered quantity read
`if arrived > remaining and remaining > 0`. On a line that was already
fully received — nothing left to order — the excess was accepted: the
line went over its ordered quantity and the stock was over-added. Every
bucket is now capped by what is still owed, and the damaged and rejected
inputs are bounded by it in the browser too.

**Commit 6 — `11e911a` (deployment `P_XcCvlXLk9JaZRcBz18z`).** Five
faults on the issue report:

1. The issue was committed first and its photos afterwards. A storage
   failure answered 500 and left the issue behind — the operator retried
   and reported the same thing twice. The issue and its photos are now
   written together; a photo that cannot be stored is a warning, not a
   lost report.
2. The ten-files-per-record limit was enforced on the other upload paths
   but not here.
3. An issue without a priority is invisible to the counters that look for
   stale work, and those counters compared the priority in upper case
   against the lower case that is stored — so no issue was ever counted
   as stale. A plain report now starts at MEDIUM and the counters match
   what is stored.
4. A file the browser cannot show (a PDF, a document) was listed
   nowhere. It now gets a tile with its name and a remove button.
5. The translation bundles never reached the page: in a template that
   extends `base.html` everything outside a block is thrown away, so the
   bundle was dropped and the page's JavaScript fell back to English.
   The bundles now sit inside the content block, and the voice recorder
   has one of its own.

Tests: `maintenance/test_issue_asset_target.py` (11 → 15),
`maintenance/test_issue_integrity.py` (5, new),
`procurement/test_po_receive_bounds.py` (6, new). The suites keep their
baseline: mms 68, accounts 5, maintenance.tests 18, inventory 77 with
the same 11 SQLite-only errors, procurement 63 + 6 with the same
1 failure and 10 SQLite-only errors.

Verified in a browser: the mode list follows the category and keeps the
choice, the file tile appears for a PDF, and the page carries both
translation bundles.

## 6g. The request and the order are one sequence

`/procurement/` (the requests) and `/procurement/purchase-orders/` (the
orders) were two islands: an order could not show the request it came
from, and a request that said it had been converted showed no order.
Nobody could walk a purchase from one page to the next.

The flow a purchase passes through is now in one place
(`procurement/flow.py`) and is shown on both sides:

    request -> approval -> order -> receiving -> invoice -> cost

Every step reports what the records actually say:

* **approval** never means "the manager created it" — the app has no
  approval action, so the step reports the handling state ("waiting
  for the procurement officer", "handled by ...") or says that nothing
  is recorded;
* a request whose status says it was converted but which carries no
  order link is reported as a broken link, not smoothed over;
* **receiving**, **invoice** and **cost** are read from the receipt,
  the supplier invoice and the work order the request belongs to.

**Payment is not a step**: the app keeps no payment records and none
were invented.

On the pages: both lists carry a switcher (requests | orders | by
supplier) and the same counters, the request list a **stage** column,
the order list a **request** column, the request page the flow, and the
order page the flow plus a card with the requests it came from.

Two capabilities the templates asked for but that did not exist:
`perm_create_purchase_order` — so the "Create PO" button on a request
and the "New PO" button had never appeared for anyone — and
`perm_procurement_pdf` (below).

Commit `565d2f0`. Tests: `procurement/test_procurement_flow.py`, 17.

## 6h. The purchase order as a document

The purchase order PDF was hard to read and hard to trust:

* the section titles were **black on the navy bar** — a Paragraph
  carries its own colour, so the table style could not make them
  white. "Order details", "Items", "Authorisation" were unreadable;
* the table text sat on the grid lines, the bar had padding on one
  side only, there was no footer, no page number and no white paper
  (a PDF without a background is transparent and some viewers print it
  grey);
* the totals printed as `140.0000` with no currency;
* there was no name, no mark, and nothing that said which plant the
  document belonged to;
* the Arabic of a supplier name came out as boxes whenever
  `STATIC_ROOT` was empty — every development machine — because the
  font was only looked for after a `collectstatic`.

There is now one builder for the documents
(`maintenance/pdf_utils.py`): a header with the company name, the type
of document, its number and the plant under a rule; a footer with the
reference, the plant, the currency note and "page 1 of 3"; white
paper, even margins, padded cells, a shaded label column; and money at
two decimals with the currency of the document itself.

The **mark** is drawn as vectors — a gear with a bolt in the teal of
the app — so it is sharp at any zoom and prints cleanly.
`MMS_PDF_LOGO` takes the company's own file when there is one.

The order document gained what it never had: the ordered and received
quantity on every line, the ordered / received / invoiced / booked
summary, the difference between the supplier's invoice and what was
received, and the work order the receipt booked against — the trail
from the machine to the money.

Commit `ce3f039`.

## 6i. The maintenance manager can download the request

Only the purchase order had a document. The request — the thing the
maintenance manager raises and the procurement officer works on — could
not be printed at all.

`/procurement/pr/<id>/pdf/` now renders the request on the same
builder: what was asked for and how much of it, who asked for it and
when, the work order and the machine it belongs to, and the order it
became — with that order's ordered, received and invoiced values. A
request whose status says it was converted but which carries no order
link says so on the document instead of hiding it.

Both documents are open to the maintenance manager, the procurement
officer and the super admin, and to nobody else.

Commit `36cf759`. Tests: `procurement/test_procurement_pdf.py`, 20.

## 6j. A template comment was printed on the page

Django's `{# #}` comment does not span lines: the lexer stops it at the
first line break, so a comment written over several lines was rendered
as text at the top of the page. Seven pages showed their own source
code above the content.

They are `{% comment %}` blocks now, which do span lines.

Commit `7b4d50d`.

## 6k. The missing link in production, repaired

PR #2 said `converted_to_po` but carried no link to an order. The
order it became was **PO-2026-0004**: the same supplier, the same
quantity, the same author, and its invoice reference reads
"invoice 2". The link was never written.

The new command `manage.py repair_pr_po_links` restores it. It is
careful, because a wrong link is worse than a missing one: it only
links an order with no receipt, never takes an order away from
another request, only considers an order created after the request,
and links nothing when two orders could be the one. It writes the link
and nothing else.

It was run in production on 2026-12-14 against a backup
(`8cc79009-1d9c-4dc2-90d3-e5685842b0f6`): PR #2 now points at
PO-2026-0004. Its status, quantity, price, the stock and the money
were not touched.

**One thing for the procurement officer, not for the system:** the
order carries AIR-CYLINDER-LA-20X25-S (20x25-S) while the request
asked for AIR-CYLINDER-30X30, both × 2. That may have been a
deliberate substitution, or the wrong cylinder on the order. The
command reports the difference; it does not change the order.

Commit `d40caee`. Tests: `procurement/test_repair_pr_po_links.py`, 10.

## 6l. Every goods receipt answered 500

`/procurement/purchase-orders/<id>/receive/` failed with

    django.db.utils.NotSupportedError: FOR UPDATE cannot be applied to
    the nullable side of an outer join

The receipt locks the order's lines before it adds anything to the
stock, so two receipts of the same order cannot both count the same
quantities. The lock was written as

    PurchaseOrderItem.objects.select_for_update()
        .filter(...).select_related("part")

The part of a line is a nullable relation, so `select_related` makes a
LEFT OUTER JOIN — and PostgreSQL refuses to lock the nullable side of
an outer join. The lock now names the table it locks
(`select_for_update(of=("self",))`), which is what the receipt needs,
and leaves the joined part alone.

It came in with `61012dd` (2026-12-09) and went unnoticed: the test
suite runs on SQLite, which ignores FOR UPDATE entirely, so the query
passed there and failed in production. The tests now compile the
query with the PostgreSQL backend — no server needed — and check the
lock clause; a sweep over the source catches the next one.

Nothing was half-applied by the failed attempts: the transaction
rolled back, no stock moved. After the fix went live, PO-2026-0005 was
received on the first try (3 units, the stock movement and the status
both recorded).

Commit `289194c`. Tests: `procurement/test_locking.py`, 5.

## 6m. The company's own mark

The documents, the sidebar, the sign-in page and the browser icon now
carry the company's mark — the cube from the artwork, cut out of the
sheet by `scripts/make_logo_assets.py`, with the paper keyed out so it
sits on any background. The company name on the documents is
"Taya Bawazir & Partner Co. For Plastics LTD.", and the documents wear
the colours of the mark: the navy of the cube for the section bars,
the cyan for the accents.

One place decides what the mark is (`mms/company.py`), so a change
shows up everywhere at once.

The mark that came with the project is the default. The manager can
replace it **without a deployment**: `/company/` takes an image, checks
that it is an image, stores it, and the old one goes with its file;
removing it brings the default back. The uploaded mark wins over the
one in the project, and the drawn mark stays the last resort.

Commit `4815677`. Tests: `procurement/test_company_logo.py`, 11.

## 6l. Flexible procurement allocation

A purchase order has to serve several purposes at once — one or more work
orders, several purchase requests, general warehouse replenishment — and a
quantity may be split over them. The line keeps the ordered quantity; the
new **PurchaseOrderAllocation** rows say how much of it is meant for each
destination, and how much has arrived and been issued against it.

The quantities stay apart, because they mean different things:

| | |
|---|---|
| **ordered** | the supplier's commitment (the order line) |
| **allocated** | how much of it is meant for a destination |
| **received** | what physically arrived |
| **issued** | what was transferred to a work order |
| **consumed** | what was used and charged (the cost ledger) |

Nothing that existed changed meaning. The material cost — what was issued
and used — is still posted by the ledger against the issue line. The
procurement cost — what was received — is now bounded by the allocation:
a work order is charged only for what was received *for it*, and the part
of an order meant for general stock, or for another work order, is charged
to nobody.

The rules the service keeps:

* the allocations of a line may not exceed the ordered quantity;
* the allocations of a request may not exceed what it asked for — 6 + 4 is
  accepted, 8 + 5 is refused. Going beyond a request means revising it,
  which is an explicit, audited act;
* received and issued quantities are not moved by an edit. Outstanding
  quantity may be reallocated freely; quantity that has arrived moves by a
  **transfer** (a reversal on the old allocation and a new one, the
  inventory transaction untouched); quantity already issued is reversed
  explicitly, through the stock and the cost ledger;
* rows are never deleted and every change is audited;
* the writes run in a transaction with the rows locked (`of=("self",)`,
  because a lock that reaches the nullable side of an outer join is
  refused by PostgreSQL — the fault that made every goods receipt answer
  500).

The migration gives every line an allocation for its whole quantity: each
linked request gets one, and **the remainder becomes general stock** — a
line of 15 with a 10-unit request becomes 10 for the request and 5 for the
stock, and the received quantity follows the same order. A request whose
part is not on the line is left alone and reported. The migration then
reconciles every line and **refuses to finish** if one does not add up.

**Migration evidence**, run against a copy of the production database:
seven order lines, every one reconciling (allocated = ordered, the
allocations' received = the line's received), no mismatch. PR #2 keeps no
allocation — its order carries another cylinder — and waits for a manager,
as agreed.

Commit `ccd2998` · tests `procurement/test_procurement_allocation.py` (28).

## 6m. A receipt belongs to a destination

The receipt is recorded against each destination — a work order, a request
or general stock — and the line's received quantity is the sum of its
allocations' receipts.

What follows:

* the automatic issue is bounded by the allocation: only what arrived
  **and** is allocated to a work order is issued to it, never more, and the
  general-stock part stays in the warehouse. The allocation remembers what
  it has issued, so a second receipt cannot issue the same units again.
  The old behaviour could issue a whole line to the first work order that
  had a request for that part — and charge it there;
* a request is fulfilled by what arrived for it, not by the order's state:
  one order serves several requests and a request can be fulfilled by
  several orders.

Commit `5b326d4` · tests `procurement/test_allocation_receipt.py` (13).

## 6n. Creating, seeing and printing an order with its allocations

An order is created with its destinations: each line asks where its
quantity is meant to go, the requests merged into it get their own
allocation, and the rest is general stock. An order for the stock alone
needs no request.

The order page carries the allocations and the changes that may be made
to them (change the quantity, move what has not arrived, move what has
arrived, cancel). "Link request" became "allocate a request" — a request
may be fulfilled by several orders, so what is checked is the quantity,
not the link. Both documents carry the allocations, and the supplier
export has one row per allocation with the destination.

Two stale things on the order form were in the way: it asked for a status
(the status is derived) and for a tool (the tool is no longer ordered
through an order) — the page could not be rendered at all.

Commit `75e76a8` · tests `procurement/test_allocation_views.py` (9).

## 7. Open items

* **Storage (A) — blocked.** The R2 access-key limit (50) has to be raised
  by CranL before a new key can be issued; the plan limit allows one bucket.
  The bucket, its 354 objects and the CDN are untouched. Ticket text:
  `docs/DEPLOYMENT.md` §7.
* **Production review** of the front-end foundation — needs the temporary
  QA account (least privilege). Credentials are never written to the
  repository, the logs, the screenshots or this document.
* **E8b** — the attachment uploader exists in five copies; consolidate into
  one module without changing storage. — **done** (`2231b71`, deployment
  `2yDpj0-ovMRSfYh2hDAOh`).
* **E9** — accessibility sweep over the key pages.
* **Public/private attachments** — design note only, no implementation
  without a separate review.
* **E10** — production screenshots and a real iPhone Safari pass.
