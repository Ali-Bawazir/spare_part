"""Report the state of purchasing, and what does not add up.

**This command never writes.** It reads and reports. It does not repair,
it does not modify, and it does not touch production records — a
reconciliation that silently fixes things is a reconciliation nobody can
trust.

It answers two questions:

1. *What is the state?* The counts and the money: how many requests,
   orders, order lines and allocations there are, how much was requested,
   ordered, received and issued, and what that is worth.

2. *What does not add up?* Every inconsistency it can detect, each with
   the entity, what is wrong, and why it matters.

The four quantities are kept apart on purpose, because they answer
different questions:

    requested   what the business asked for          (the request)
    ordered     what procurement put on an order    (the order line)
    received    what actually arrived               (the receipt)
    issued      what was moved onto a work order    (the issue)

They are independent. A purchase order may legitimately carry a different
quantity from the request it answers, and a receipt may be a different
quantity again from what was ordered.

Usage:
    python manage.py reconcile_procurement
"""
from decimal import Decimal

from django.core.management.base import BaseCommand

ZERO = Decimal("0")


class Command(BaseCommand):
    help = (
        "Report the state of purchasing and every inconsistency found. "
        "Read-only: it never writes."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--part",
            help="Only report on one part (SKU).",
        )
        parser.add_argument(
            "--work-order",
            type=int,
            help="Only report on one work order.",
        )

    def handle(self, *args, **options):
        from procurement.models import (
            PurchaseOrder, PurchaseOrderAllocation, PurchaseOrderItem,
            PurchaseRequest, PurchaseRequestLine,
        )

        only_part = (options.get("part") or "").strip()
        only_wo = options.get("work_order")

        problems = []

        # --- 1. The state ---------------------------------------------
        self.stdout.write(self.style.MIGRATE_HEADING("=== Purchasing state ==="))
        rows = [
            ("requests", PurchaseRequest.objects.count()),
            ("orders", PurchaseOrder.objects.count()),
            ("order lines", PurchaseOrderItem.objects.count()),
            ("allocations", PurchaseOrderAllocation.objects.count()),
        ]
        for label, count in rows:
            self.stdout.write(f"  {label:<16} {count}")

        received_value = ZERO
        for alloc in PurchaseOrderAllocation.objects.select_related(
            "purchase_order_item", "purchase_order_item__purchase_order"
        ):
            price = alloc.purchase_order_item.actual_unit_price or ZERO
            received_value += (alloc.quantity_received or ZERO) * price
        self.stdout.write(f"  {'received value':<16} {received_value:.2f} SAR")

        from inventory.models import StockMovement
        from maintenance.models import CostTransaction

        self.stdout.write(
            f"  {'issue movements':<16} "
            f"{StockMovement.objects.filter(work_order_id__isnull=False).count()}"
        )
        self.stdout.write(
            f"  {'material costs':<16} "
            f"{CostTransaction.objects.filter(category='material').count()}"
        )

        # --- 2. Requested / ordered / received / issued, per part ----
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("=== Per part ==="))
        self.stdout.write(
            f"  {'part':<24} {'requested':>10} {'ordered':>10} "
            f"{'received':>10} {'issued':>10}"
        )

        requested = {}
        for pr_line in PurchaseRequestLine.objects.select_related(
            "part", "purchase_request"
        ).exclude(purchase_request__status=PurchaseRequest.Status.CANCELLED):
            if only_part and pr_line.part.sku != only_part:
                continue
            if only_wo and pr_line.work_order_id != only_wo:
                continue
            requested.setdefault(pr_line.part_id, [pr_line.part.sku, ZERO])[1] += (
                pr_line.quantity or ZERO
            )

        ordered = {}
        for item in PurchaseOrderItem.objects.select_related("part"):
            if only_part and item.part.sku != only_part:
                continue
            ordered.setdefault(item.part_id, [item.part.sku, ZERO])[1] += (
                item.ordered_qty or ZERO
            )

        received = {}
        issued = {}
        for alloc in PurchaseOrderAllocation.objects.select_related(
            "purchase_order_item__part"
        ):
            sku = alloc.purchase_order_item.part.sku
            if only_part and sku != only_part:
                continue
            received.setdefault(alloc.purchase_order_item.part_id, [sku, ZERO])[1] += (
                alloc.quantity_received or ZERO
            )
            issued.setdefault(alloc.purchase_order_item.part_id, [sku, ZERO])[1] += (
                alloc.quantity_issued or ZERO
            )

        part_ids = set(requested) | set(ordered) | set(received) | set(issued)
        for part_id in sorted(part_ids):
            bucket = requested.get(part_id) or ordered.get(part_id) or (
                received.get(part_id) or issued.get(part_id)
            )
            sku = bucket[0]
            self.stdout.write(
                f"  {sku:<24} "
                f"{requested.get(part_id, ['', ZERO])[1]:>10} "
                f"{ordered.get(part_id, ['', ZERO])[1]:>10} "
                f"{received.get(part_id, ['', ZERO])[1]:>10} "
                f"{issued.get(part_id, ['', ZERO])[1]:>10}"
            )

        # --- 3. What does not add up ----------------------------------
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("=== Inconsistencies ==="))

        def note(code, subject, detail):
            problems.append((code, subject, detail))

        # A request that claims an order — by its status, or by naming
        # an order in its own column — with no allocation pointing back
        # at it. The claim is what the reconciliation reads: the request
        # says it was converted, but nothing links the two, so the
        # quantity has nowhere to land and nothing can be issued to the
        # work order.
        for pr in PurchaseRequest.objects.prefetch_related("lines"):
            if pr.status == PurchaseRequest.Status.CANCELLED:
                continue
            claims = (
                pr.status != PurchaseRequest.Status.PENDING
                or pr.purchase_order_id is not None
            )
            if not claims:
                continue
            if PurchaseOrderAllocation.objects.filter(
                purchase_request_line__purchase_request=pr
            ).exists():
                continue
            line = pr.lines.order_by("pk").first()
            note(
                "request-ordered-without-allocation",
                f"{pr.number or ('PR #%s' % pr.pk)}"
                + (f" line #{line.pk}" if line else "")
                + (f" ({line.part.sku if line and line.part_id else '?'})"
                   if line else ""),
                "the request says it was converted to an order, but no "
                "allocation points at its line — the quantity has nowhere "
                "to land and nothing can be issued to the work order",
            )

        # A request line says nothing is on order, but something is.
        for pr_line in PurchaseRequestLine.objects.filter(
            purchase_request__status=PurchaseRequest.Status.PENDING
        ):
            if PurchaseOrderAllocation.objects.filter(
                purchase_request_line=pr_line
            ).exists():
                pr = pr_line.purchase_request
                note(
                    "request-pending-with-allocation",
                    f"{pr.number or ('PR #%s' % pr.pk)} line #{pr_line.pk} "
                    f"({pr_line.part.sku if pr_line.part_id else '?'})",
                    "the request says nothing is on order, but an "
                    "allocation promises its quantity",
                )

        # A line whose stored status disagrees with its own quantities.
        for pr_line in PurchaseRequestLine.objects.select_related(
            "part", "purchase_request"
        ):
            derived = pr_line.derived_status
            if derived != pr_line.status:
                note(
                    "line-status-disagrees-with-its-quantities",
                    f"{pr_line.purchase_request.number or ('PR #%s' % pr_line.purchase_request_id)}"
                    f" line #{pr_line.pk} ({pr_line.part.sku if pr_line.part_id else '?'})",
                    f"the line says {pr_line.status} but its quantities say "
                    f"{derived}",
                )

        for alloc in PurchaseOrderAllocation.objects.select_related(
            "purchase_order_item__part", "purchase_order_item__purchase_order"
        ):
            sku = alloc.purchase_order_item.part.sku
            got = alloc.quantity_received or ZERO
            promised = alloc.quantity_allocated or ZERO
            moved = alloc.quantity_issued or ZERO
            if got > promised:
                note(
                    "received-over-allocated",
                    f"PO {alloc.purchase_order_item.purchase_order.po_number} / {sku}",
                    f"{got} arrived against a promise of {promised}",
                )
            if moved > got:
                note(
                    "issued-over-received",
                    f"PO {alloc.purchase_order_item.purchase_order.po_number} / {sku}",
                    f"{moved} was issued to a work order but only {got} "
                    "arrived",
                )

        for item in PurchaseOrderItem.objects.select_related("purchase_order"):
            ordered_qty = item.ordered_qty or ZERO
            got = item.received_qty or ZERO
            backordered = item.backordered_qty or ZERO
            if ordered_qty != got + backordered:
                note(
                    "line-invariant-broken",
                    f"PO {item.purchase_order.po_number} / "
                    f"{item.part.sku if item.part_id else '?'}",
                    f"ordered {ordered_qty} != received {got} + backordered "
                    f"{backordered}",
                )
            allocated = sum(
                (a.quantity_allocated or ZERO)
                for a in item.allocations.exclude(
                    status=PurchaseOrderAllocation.Status.CANCELLED
                )
            )
            if allocated > ordered_qty:
                note(
                    "allocated-over-ordered",
                    f"PO {item.purchase_order.po_number} / "
                    f"{item.part.sku if item.part_id else '?'}",
                    f"{allocated} is promised to destinations but only "
                    f"{ordered_qty} was ordered",
                )

        # An order whose lines carry no destination at all: the quantity
        # arrives and nobody is waiting for it.
        for po in PurchaseOrder.objects.prefetch_related("items__allocations"):
            if not po.items.exists():
                continue
            unallocated = [
                item for item in po.items.all()
                if not item.allocations.filter(
                    status__in=[
                        PurchaseOrderAllocation.Status.OPEN,
                        PurchaseOrderAllocation.Status.PARTIALLY_RECEIVED,
                        PurchaseOrderAllocation.Status.RECEIVED,
                    ]
                ).exists()
            ]
            if unallocated:
                note(
                    "line-without-destination",
                    f"PO {po.po_number}",
                    "line(s) "
                    + ", ".join(
                        (i.part.sku if i.part_id else "?")
                        for i in unallocated
                    )
                    + " have no allocation — the quantity arrives with "
                    "nowhere to land",
                )

        # The order's status against what actually arrived.
        for po in PurchaseOrder.objects.prefetch_related("items"):
            lines = list(po.items.all())
            if not lines:
                continue
            all_received = all(
                (i.received_qty or ZERO) >= (i.ordered_qty or ZERO)
                for i in lines
            )
            any_received = any((i.received_qty or ZERO) > ZERO for i in lines)
            if po.status == PurchaseOrder.Status.RECEIVED and not all_received:
                note(
                    "order-says-received-but-is-not",
                    f"PO {po.po_number}",
                    "the order says it is fully received, but a line is "
                    "not",
                )
            if (
                po.status in (
                    PurchaseOrder.Status.DRAFT,
                    PurchaseOrder.Status.SENT,
                    PurchaseOrder.Status.PARTIAL_RECEIVED,
                )
                and all_received
            ):
                note(
                    "order-fully-received-but-not-marked",
                    f"PO {po.po_number}",
                    "every line is fully received, but the order says "
                    f"{po.status}",
                )
            if po.status == PurchaseOrder.Status.PARTIAL_RECEIVED and not any_received:
                note(
                    "order-says-partial-but-nothing-arrived",
                    f"PO {po.po_number}",
                    "the order says it is partly received, but no line has "
                    "anything against it",
                )

        if not problems:
            self.stdout.write(self.style.SUCCESS("  nothing inconsistent found."))
        else:
            for code, subject, detail in problems:
                self.stdout.write(f"  [{code}] {subject}")
                self.stdout.write(f"      {detail}")
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    f"  {len(problems)} inconsistency(ies) found. "
                    "Nothing was changed."
                )
            )
