"""
Set the status of part lines whose stock has been issued but which still
read "approved" or "allocated".

The direct-issue path (the manager's *Issue to WO* override) deducts the
stock and posts the cost in one step, but it used to leave the line's
status at APPROVED. A line like that is wrong in three ways:

* **It looks amendable.** The parts table shows "Approved" for a line whose
  stock was issued weeks ago — and a manager looking at it concludes that
  the amendment controls should be there. They are not, and cannot be: the
  stock is gone and the cost is posted.

* **It blocks a legitimate re-request.** `request_part_on_wo` treats a line
  as "already requested" when its status is in ACTIVE_REQUEST_STATUSES
  (pending, approved, allocated), and the database enforces the same set
  with the unique_active_pil_per_wo_part index. So the same part cannot be
  requested again on that work order — even though the first request was
  already issued and consumed.

* **It skews the impact score.** `PartImpactService` counts work orders
  still waiting for a part from the same status set, so a consumed part
  keeps counting as an open wait and inflates the procurement
  prioritisation.

The line's *content* is correct — the quantities, the stock movement, the
cost ledger and the reservations all say what really happened. Only the
status label is wrong. This command corrects the label and nothing else:
not the quantities, not the stock, not the ledger.

**Only fully issued lines are touched** (`issued_qty >= approved_qty`). A
line that was issued only in part stays as it is: it is still in the
warehouse's "Lines Awaiting Warehouse Issue" queue with the remainder
outstanding, and a partially issued line has no honest status in the
enum — moving it would take the remainder out of that queue.

It is safe to run more than once — a line that is already ISSUED is not
touched.

Usage:
    python manage.py repair_issued_part_lines --dry-run
    python manage.py repair_issued_part_lines
"""
from decimal import Decimal

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Set status=issued on part lines whose stock was issued but whose "
        "status still says approved/allocated. Use --dry-run first."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without changing anything.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        from inventory.models import PartIssueLine

        # Only fully issued lines. A partially issued line still has a
        # remainder in the warehouse queue and must stay there.
        lines = list(
            PartIssueLine.objects.filter(
                status__in=[
                    PartIssueLine.Status.APPROVED,
                    PartIssueLine.Status.ALLOCATED,
                ],
                issued_qty__gt=0,
            ).select_related("work_order", "part").order_by("pk")
        )
        lines = [
            line for line in lines
            if (line.issued_qty or Decimal("0")) >= (line.approved_qty or Decimal("0"))
            and (line.approved_qty or Decimal("0")) > 0
        ]

        self.stdout.write(
            "Scanning PartIssueLine for lines whose stock was issued but "
            "whose status still says approved/allocated...\n"
        )
        if not lines:
            self.stdout.write(self.style.SUCCESS("  nothing to repair."))
            return

        for line in lines:
            self.stdout.write(
                f"  line #{line.pk}  WO-{line.work_order.number}  "
                f"{line.part.sku}  status={line.status}  "
                f"issued={line.issued_qty}  approved={line.approved_qty}"
            )
            if dry_run:
                self.stdout.write(
                    self.style.NOTICE(
                        "            would set status=issued"
                    )
                )

        if dry_run:
            self.stdout.write(
                self.style.NOTICE(
                    f"\n  {len(lines)} line(s) would change. "
                    "Nothing was written."
                )
            )
            return

        from accounts.models import User
        from maintenance.services import log_audit
        from maintenance.services_wo_status import WorkOrderService

        actor = User.objects.filter(role=User.Role.MANAGER).first()
        changed = 0
        touched_wos = set()

        for line in lines:
            previous = line.status
            line.status = PartIssueLine.Status.ISSUED
            line.save(update_fields=["status", "updated_at"])
            changed += 1
            touched_wos.add(line.work_order_id)
            log_audit(
                actor=actor,
                action="part_line_status_repaired",
                entity="WorkOrder",
                object_id=str(line.work_order_id),
                payload={
                    "line_id": line.pk,
                    "part": line.part.sku,
                    "from": previous,
                    "to": PartIssueLine.Status.ISSUED,
                    "issued_qty": str(line.issued_qty),
                    "approved_qty": str(line.approved_qty),
                },
            )
            self.stdout.write(
                f"  line #{line.pk}  {line.part.sku}  "
                f"{previous} → {PartIssueLine.Status.ISSUED}"
            )

        # A line leaving the approved/allocated set can change the work
        # order's operational status (it may no longer be waiting on parts).
        for wo_id in sorted(touched_wos):
            try:
                from maintenance.models import WorkOrder
                WorkOrderService.recompute_operational_status(
                    WorkOrder.objects.get(pk=wo_id)
                )
            except Exception as e:
                self.stderr.write(
                    self.style.WARNING(
                        f"  could not recompute the operational status of "
                        f"WO #{wo_id}: {e}"
                    )
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"\n  {changed} line(s) changed. Audit entries written and "
                f"{len(touched_wos)} work order(s) recomputed."
            )
        )
