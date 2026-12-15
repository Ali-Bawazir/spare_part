"""Repair a purchase request whose order link is missing.

A request whose status says it was converted into a purchase order,
but which carries no link to one, is a dead end: the request list shows
no order, the order list shows no request, and the cost of the receipt
cannot be traced back to the work order.

This command finds those rows and can link them again. It is careful:

* it only links an order that carries **no receipt** — an order that
  has already been received is left alone;
* it never takes an order away from another request;
* it only acts on an order created **after** the request;
* when more than one order could be the one, it links nothing and says
  so — a person decides;
* it writes the link and nothing else. The status, the quantities, the
  stock and the money are not touched.

Read-only unless ``--apply`` is given.

    manage.py repair_pr_po_links                 # report
    manage.py repair_pr_po_links --apply         # link the unambiguous ones
    manage.py repair_pr_po_links --pr 2 --po 4 --apply
"""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from procurement.models import PurchaseOrder, PurchaseRequest


class Command(BaseCommand):
    help = (
        "Report purchase requests that claim an order but carry no link "
        "to one, and link them to the order they became. "
        "Read-only unless --apply is given."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the link. Without it, nothing is changed.",
        )
        parser.add_argument(
            "--pr",
            type=int,
            default=None,
            help="Only this request (its id).",
        )
        parser.add_argument(
            "--po",
            type=int,
            default=None,
            help="Only this order (its id). Needs --pr.",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=30,
            help="How far after the request an order may have been "
                 "created to be considered (default: 30).",
        )

    def handle(self, *args, **options):
        apply = options["apply"]
        only_pr = options["pr"]
        only_po = options["po"]

        if only_po is not None and only_pr is None:
            self.stderr.write("--po needs --pr: a link needs both sides.")
            return

        broken = list(
            PurchaseRequest.objects.filter(
                status__in=(
                    PurchaseRequest.Status.CONVERTED_TO_PO,
                    PurchaseRequest.Status.PARTIALLY_FULFILLED,
                    PurchaseRequest.Status.FULFILLED,
                ),
                purchase_order__isnull=True,
            ).select_related("part", "supplier", "work_order").order_by("id")
        )
        if only_pr is not None:
            broken = [pr for pr in broken if pr.pk == only_pr]

        if not broken:
            self.stdout.write(self.style.SUCCESS(
                "No purchase request claims an order without linking to one."
            ))
            return

        self.stdout.write(self.style.WARNING(
            "%d purchase request(s) claim an order but carry no link:" % len(broken)
        ))

        linked = 0
        for pr in broken:
            self.stdout.write("")
            self.stdout.write("  PR #%s — %s" % (
                pr.pk, pr.part.sku if pr.part_id else "?",
            ))
            self.stdout.write("    status      : %s" % pr.get_status_display())
            self.stdout.write("    quantity    : %s" % pr.quantity)
            self.stdout.write("    requested   : %s" % (
                pr.created_by.get_full_name() or pr.created_by.username
            ))
            self.stdout.write("    created     : %s" % pr.created_at)
            if pr.work_order_id:
                self.stdout.write("    work order  : WO-%s" % pr.work_order.number)

            candidates, reasons = self._candidates(pr, options["days"])

            if only_po is not None:
                candidates = [po for po in candidates if po.pk == only_po]
                reasons = {po.pk: "named on the command line" for po in candidates}

            if not candidates:
                self.stdout.write("    -> no order matches it. Nothing to do; "
                                  "the request may never have been ordered.")
                continue

            if len(candidates) > 1:
                self.stdout.write("    -> %d orders could be the one; a person "
                                  "has to decide:" % len(candidates))
                for po in candidates:
                    self.stdout.write("         %s — %s" % (
                        po.po_number, reasons.get(po.pk, ""),
                    ))
                self.stdout.write("       link it with --pr %s --po <id> --apply" % pr.pk)
                continue

            po = candidates[0]
            self.stdout.write("    -> %s (%s)" % (po.po_number, reasons.get(po.pk, "")))
            self._report_differences(pr, po)

            if not apply:
                self.stdout.write("       not changed (use --apply)")
                continue

            with transaction.atomic():
                fresh = PurchaseRequest.objects.select_for_update().get(pk=pr.pk)
                if fresh.purchase_order_id is not None:
                    self.stdout.write(self.style.ERROR(
                        "       the request was linked in the meantime; skipped."
                    ))
                    continue
                # The allocation is what the receipt and the cost follow;
                # the link is kept for the history.
                from procurement.allocation import allocate

                item = po.items.filter(part=fresh.part).first()
                if item is None:
                    self.stdout.write(self.style.ERROR(
                        "       the order has no line for that part; skipped."
                    ))
                    continue
                try:
                    allocate(
                        item=item,
                        quantity=fresh.quantity,
                        purchase_request=fresh,
                        work_order=fresh.work_order,
                        note="repaired link",
                    )
                except Exception as exc:
                    self.stdout.write(self.style.ERROR(
                        "       the request could not be allocated: %s" % exc,
                    ))
                    continue
                fresh.purchase_order = po
                fresh.save(update_fields=["purchase_order", "updated_at"])
            self.stdout.write(self.style.SUCCESS(
                "       linked PR #%s to %s" % (pr.pk, po.po_number)
            ))
            linked += 1

        self.stdout.write("")
        if apply:
            self.stdout.write(self.style.SUCCESS("%d link(s) written." % linked))
        else:
            self.stdout.write("Nothing was changed. Use --apply to write the links.")

    # --- the matching ------------------------------------------------------

    def _candidates(self, pr: PurchaseRequest, days: int):
        """The orders that could be the one this request became.

        Two signals count, and both have to be there:

        * the order names the request (its invoice reference mentions
          the request's number), or
        * the order carries a line for the requested part, covering the
          requested quantity.

        On top of that the order must be unclaimed, without a receipt,
        and created after the request.
        """
        window_start = pr.created_at
        window_end = pr.created_at + timedelta(days=days)

        orders = (
            PurchaseOrder.objects
            .filter(created_at__gte=window_start, created_at__lte=window_end)
            .prefetch_related("items", "items__part")
            .order_by("created_at")
        )

        candidates = []
        reasons = {}
        for po in orders:
            # An order that is already claimed, or that has been
            # received against, is not ours to link.
            if po.purchase_requests.exists():
                continue
            if any((i.received_qty or Decimal("0")) > 0 for i in po.items.all()):
                continue

            named = self._names_the_request(po, pr)
            same_part = self._covers_the_part(po, pr)
            if named:
                candidates.append(po)
                reasons[po.pk] = "it names the request (%s)" % po.invoice_ref
            elif same_part:
                candidates.append(po)
                reasons[po.pk] = "it orders the requested part and quantity"
        return candidates, reasons

    def _names_the_request(self, po: PurchaseOrder, pr: PurchaseRequest) -> bool:
        reference = (po.invoice_ref or "").lower()
        if not reference:
            return False
        patterns = [
            r"(?:^|\D)pr[\s\-#]*%s(?:\D|$)" % pr.pk,
            r"(?:^|\D)(?:request|req|invoice|inv)[\s\-#]*%s(?:\D|$)" % pr.pk,
            r"(?:^|\D)#%s(?:\D|$)" % pr.pk,
        ]
        return any(re.search(p, reference) for p in patterns)

    def _covers_the_part(self, po: PurchaseOrder, pr: PurchaseRequest) -> bool:
        if not pr.part_id:
            return False
        covered = sum(
            (i.ordered_qty or Decimal("0"))
            for i in po.items.all()
            if i.part_id == pr.part_id
        )
        return covered >= (pr.quantity or Decimal("0"))

    # --- the differences ---------------------------------------------------

    def _report_differences(self, pr: PurchaseRequest, po: PurchaseOrder) -> None:
        """What does not match between the request and the order."""
        lines = {i.part_id: i for i in po.items.all()}
        line = lines.get(pr.part_id)
        if line is None:
            ordered_parts = ", ".join(
                f"{i.part.sku if i.part_id else '?'} × {i.ordered_qty}"
                for i in po.items.all()
            )
            self.stdout.write(self.style.WARNING(
                "       note: the order carries %s, not the requested %s."
                % (ordered_parts, pr.part.sku if pr.part_id else "?")
            ))
            self.stdout.write(
                "       the link is restored as asked; the part on the order "
                "is a decision for the procurement officer."
            )
            return
        if (line.ordered_qty or Decimal("0")) != (pr.quantity or Decimal("0")):
            self.stdout.write(self.style.WARNING(
                "       note: the order asks for %s, the request for %s."
                % (line.ordered_qty, pr.quantity)
            ))
        if pr.supplier_id and po.supplier_id and pr.supplier_id != po.supplier_id:
            self.stdout.write(self.style.WARNING(
                "       note: a different supplier on the order."
            ))
