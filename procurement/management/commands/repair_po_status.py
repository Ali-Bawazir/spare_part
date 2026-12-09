"""Repair purchase orders that claim a receipt that never happened.

Workstream D (2026-12): the PO status used to be a free-text dropdown on
the PO form. A procurement officer could create a PO and pick "Fully
received", which

* locked the PO (``PurchaseOrder.is_locked``),
* blocked the receive view — the only code path that puts stock into
  inventory, and
* left the line invariant ``ordered = received + backordered`` broken.

This command finds those rows, reports what it would change, and (unless
``--dry-run``) repairs them: the PO goes back to "sent" with no receipt
date, and every line's ``backordered_qty`` is restored to the quantity
the supplier still owes.

It never creates or deletes stock movements — inventory is reconciled by
receiving the PO properly afterwards (or by a manual stock-in, decided
by a person).
"""
from __future__ import annotations

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from inventory.models import StockMovement
from procurement.models import PurchaseOrder


class Command(BaseCommand):
    help = (
        "Repair POs whose status claims a receipt that never happened. "
        "Use --dry-run first."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without changing anything.",
        )
        parser.add_argument(
            "--po-number",
            help="Only consider this purchase order number.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        po_number = options.get("po_number")

        qs = PurchaseOrder.objects.filter(
            status__in=[
                PurchaseOrder.Status.RECEIVED,
                PurchaseOrder.Status.PARTIAL_RECEIVED,
            ]
        ).prefetch_related("items")
        if po_number:
            qs = qs.filter(po_number=po_number)

        broken = [po for po in qs if not po.has_receipts]
        if not broken:
            self.stdout.write(self.style.SUCCESS("No POs need repair."))
            return

        self.stdout.write(
            self.style.WARNING(
                f"{len(broken)} purchase order(s) claim a receipt that never happened."
            )
        )

        for po in broken:
            movements = StockMovement.objects.filter(
                invoice_ref__in=[po.po_number],
                movement_type=StockMovement.MovementType.STOCK_IN,
            ).count()
            self.stdout.write("")
            self.stdout.write(
                f"  {po.po_number}  status={po.status}  received_at={po.received_at or '—'}"
            )
            for item in po.items.all():
                self.stdout.write(
                    f"      line {item.pk}: {item.part.sku if item.part_id else '?'} "
                    f"ordered={item.ordered_qty} received={item.received_qty} "
                    f"backordered={item.backordered_qty}"
                )
            self.stdout.write(
                f"      stock_in movements for this PO: {movements}"
                + ("  ← inventory was already added; do not receive it again"
                   if movements else "")
            )
            if dry_run:
                self.stdout.write(
                    self.style.NOTICE(
                        "      would set status=sent, received_at=NULL and "
                        "backordered_qty=ordered-received"
                    )
                )
                continue

            with transaction.atomic():
                po.status = PurchaseOrder.Status.SENT
                po.received_at = None
                po.save(update_fields=["status", "received_at", "updated_at"])
                for item in po.items.all():
                    expected = max(
                        Decimal("0"),
                        (item.ordered_qty or Decimal("0")) - (item.received_qty or Decimal("0")),
                    )
                    if item.backordered_qty != expected:
                        item.backordered_qty = expected
                        item.save(update_fields=["backordered_qty"])
            self.stdout.write(self.style.SUCCESS("      repaired"))

        if dry_run:
            self.stdout.write("")
            self.stdout.write(self.style.NOTICE("Dry run — nothing was changed."))
        else:
            self.stdout.write("")
            self.stdout.write(
                self.style.SUCCESS("Repair complete. Receive the repaired POs to add their stock.")
            )
