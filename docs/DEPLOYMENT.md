# MMS — production deployment & rollback procedure

Applies to the CranL deployment `spare_part`
(app `4d179af1-eded-4a23-bd96-97b004672895`, `https://spare-part-dlwmgk.cranl.net`,
GitHub `Ali-Bawazir/spare_part@main`, database `mms-prod-db`).

Every deploy follows the same six steps. Nothing in this document changes
production data — the data repair is a separate, explicitly approved step
(step 7).

---

## 1. Before the deploy

| Check | How |
|---|---|
| Database backup exists and is restorable | `manage.py` — from the platform: create a backup and verify it by restoring it into a scratch database (`restore_backup` with `into: "new"`). Record the backup id. |
| Current production commit is recorded | `git log -1` on the deployed branch; write it into the deploy notes. It is the rollback target. |
| Migrations in the change set are additive | Index-only migrations can be rolled back with the code. A data migration cannot — those need their own plan. |
| Test suite is green for the change | `python manage.py test mms maintenance inventory procurement accounts` — compare against the recorded baseline; the repo carries pre-existing, SQLite-only failures. |
| `manage.py check` and `manage.py makemigrations --check` are clean | |

## 2. Deploy

**The push is the deployment.** Pushing to `main` starts the automatic
build and deploy; the container's entrypoint applies the migrations
itself — serialised by a PostgreSQL advisory lock (`entrypoint.sh`), so
several instances booting at once cannot race each other.

```bash
git push origin main
```

This matters when the change carries a migration: the migration runs in
production **without anyone asking for it**, in the same push. Two
consequences worth remembering:

* a push that includes a migration is a **production data change** —
  take the backup first (§1), and do not treat it as a code-only
  change;
* if a deployment is not wanted yet, the push is not the way to stage
  it — the commits can sit on a branch, or the change can be pushed
  with the migration removed and the migration added in a later push.

A manual deployment (`deploy_app`) is a separate act and needs its own
approval; it is not needed when the automatic one has run.

## 3. Verify the deploy

1. `GET /health/` → 200 (`ok`).
2. `GET /accounts/login/` → 200 (the app booted).
3. `manage.py showmigrations` → every migration applied.
4. Read the runtime log: no `ERROR`, no traceback.
5. Check the request log: the p95 latency of the page you changed
   (before: `/stock/` p95 8.2 s).

## 4. Rollback

The deployment keeps the previous successful deployment, so a rollback is
one action:

```bash
# from the platform: roll the app back to the previous deployment
```

- Code-only rollback: safe. The migrations in this cycle are index-only
  (`AddIndex`), so the previous code keeps working against the new
  schema — an unused index costs nothing.
- If the rollback must also undo a migration, do it explicitly and in
  this order: stop writes → roll the code back → revert the migration
  (only if it is safe to do so) → verify.
- Data changes are **never** rolled back with the code. If a deploy
  changed data, the data is restored from the backup taken in step 1.

## 5. Production data repair (separate, needs approval)

Data repairs are never mixed into a code deploy. The sequence:

1. Deploy the corrected code and verify it (steps 2 and 3).
2. Run the repair command with `--dry-run` and read its output.
3. Run it for real.
4. Reconcile the affected records (inventory quantities, movements).
5. Verify the complete workflow end to end.

Current repair: `manage.py repair_po_status` — finds the purchase
orders whose status claims a receipt that never happened (the old free
status dropdown), reports them, and — only when it is run without
`--dry-run` — puts them back to "sent" and restores the
`ordered = received + backordered` invariant on their lines. It never
creates or deletes a stock movement.

A read-only report (never a repair): `manage.py reconcile_procurement`
— reports the state of purchasing (requests, orders, order lines,
allocations, the money) and every inconsistency it can find: a request
that says it was converted to an order but has no allocation pointing
back at it, a line whose stored status disagrees with its own
quantities, an order line where `ordered != received + backordered`, an
order line with nowhere to land. It **never writes** — a reconciliation
that silently fixes things is a reconciliation nobody can trust.

Second repair: `manage.py repair_issued_part_lines` — finds the part
lines whose stock was issued but whose status still says "approved" or
"allocated" (the direct-issue path used to leave it that way). It sets
the status to "issued", writes an audit entry and recomputes the work
order's operational status. It touches the status and nothing else — not
the quantities, not the stock, not the cost ledger — and only for fully
issued lines, because a partially issued line still has a remainder in
the warehouse queue. Use `--dry-run` first, as with the repair above.

## 6. Secrets

- The S3/R2 credentials live in the app environment (never in the
  repository, never in a log, never in a screenshot).
- Rotate them through the platform; the app picks the new value on the
  next restart.
- OpenBao (or an equivalent secret store) is the long-term home for
  these values.

## 7. Media storage incident (2026-12)

The bucket `mms-media` (`2970cf26-90d7-4b2b-a409-a52d2fc0e77f`, R2 bucket
name `cranl-f59338ca-mms-media`, CDN `storage-mms-media.cranl.net`) had
its access key revoked at the R2 account level: every upload returned
`401 Unauthorized` and the app answered `500`. The bucket, its 354
objects and the CDN configuration were left untouched.

Restoring writes needs a new bucket-scoped key. The storage account is
at its limit of 50 access keys and the plan allows one bucket, so the
limit has to be raised by the platform's support before a new key can be
created. After the limit is raised:

1. `create_bucket_key(bucket_id=2970cf26-…, permission="read-write")`.
2. Verify it independently with boto3 (`head_bucket`, `put_object`,
   `get_object`) before it is used anywhere.
3. Set `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` on the app and
   restart it.
4. Upload a test file through the app and check the runtime log.
