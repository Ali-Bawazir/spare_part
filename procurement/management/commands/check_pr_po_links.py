"""Report purchase requests whose order link is missing.

A request whose status says it was converted to a purchase order, but
which carries no link to one, is a dead end: the request list shows no
order, the order list shows no request, and the cost of the receipt
cannot be traced back to the work order.

The command only reads. It prints what it finds, with the evidence a
person needs to decide (the part and the quantity, and the order whose
line matches). It repairs nothing — the repair is a decision, not a
routine.
"""
from __future__ import annotations

from decimal import Decimal

from django.core.management.base import BaseCommand

from procurement.models import PurchaseOrder, PurchaseRequest, PurchaseRequestLine


class Command(BaseCommand):
    help = (
        "Report purchase requests that claim an order but carry no link "
        "to one, and the orders that match them. Read-only: it changes "
        "nothing."
    )

    def handle(self, *args, **options):
        converted_statuses = (
            PurchaseRequest.Status.CONVERTED_TO_PO,
            PurchaseRequest.Status.PARTIALLY_FULFILLED,
            PurchaseRequest.Status.FULFILLED,
        )

        # A request claims an order when its status says so, but the
        # link is the allocations: a line with no allocation has nothing
        # on order, whatever the header says.
        broken_lines = list(
            PurchaseRequestLine.objects.filter(
                purchase_request__status__in=converted_statuses,
                po_allocations__isnull=True,
            ).select_related(
                "part", "work_order", "purchase_request",
            ).order_by("id")
        )

        if not broken_lines:
            self.stdout.write(self.style.SUCCESS(
                "No purchase request claims an order without linking to one."
            ))
            return

        self.stdout.write(self.style.WARNING(
            "%d request line(s) claim an order but carry no link:" % len(broken_lines)
        ))

        for pr_line in broken_lines:
            pr = pr_line.purchase_request
            self.stdout.write("")
            self.stdout.write("  %s line #%s — %s" % (
                pr.number or ("PR #%s" % pr.pk), pr_line.pk,
                pr_line.part.sku if pr_line.part_id else "?",
            ))
            self.stdout.write("    status      : %s" % pr.get_status_display())
            self.stdout.write("    quantity    : %s" % pr_line.quantity)
            self.stdout.write("    work order  : %s" % (
                "WO-%s" % pr_line.work_order.number if pr_line.work_order_id else "—"
            ))
            self.stdout.write("    created     : %s" % pr.created_at)

            candidates = self._matching_orders(pr_line)
            if candidates:
                self.stdout.write("    a matching order exists:")
                for po in candidates:
                    self.stdout.write("      %s (status %s)" % (
                        po.po_number, po.get_status_display(),
                    ))
                self.stdout.write(
                    "    -> linking it is a decision for a person: "
                    "check the order first."
                )
            else:
                self.stdout.write(
                    "    no order matches its part and quantity — "
                    "the order may never have been created."
                )

        self.stdout.write("")
        self.stdout.write(
            "This command changed nothing. To repair a link, edit the "
            "request (or use the order's “Link request” action)."
        )

    def _matching_orders(self, pr_line) -> list[PurchaseOrder]:
        """Orders whose lines carry the same part and cover the quantity."""
        if pr_line.part_id is None:
            return []
        orders = (
            PurchaseOrder.objects
            .filter(items__part_id=pr_line.part_id)
            .prefetch_related("items")
            .distinct()
            .order_by("-created_at")[:20]
        )
        matches = []
        for po in orders:
            covered = sum(
                (i.ordered_qty or Decimal("0"))
                for i in po.items.all()
                if i.part_id == pr_line.part_id
            )
            if covered >= (pr_line.quantity or Decimal("0")):
                matches.append(po)
        return matches
