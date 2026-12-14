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
