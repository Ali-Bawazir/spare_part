"""Procurement services (v4.8).

Auto-creates a PurchaseRequest when a shortage decision commits a
procurement quantity. Idempotent on (source_shortage_report).
"""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from maintenance.services import log_audit

from .models import PurchaseOrderItem, PurchaseRequest, PurchaseRequestLine
from mms.utils.time import format_date


@transaction.atomic
def auto_create_pr_for_shortage(*, report, decision, actor) -> PurchaseRequest | None:
    """Auto-create a PurchaseRequest from a shortage decision.

    Idempotent: if a PR already exists for this report, return it.

    The source_shortage_report FK is the explicit link from PR back to the
    shortage. Closing the shortage does NOT cascade-delete the PR (SET_NULL).
    """
    if decision.approved_procurement_qty <= 0:
        return None

    existing = PurchaseRequest.objects.filter(
        lines__source_shortage_report=report,
    ).first()
    if existing is not None:
        return existing

    pr = PurchaseRequest.objects.create(
        notes=_(
            "Auto-created from shortage decision #%(decision_pk)s "
            "(qty requested: %(qty_requested)s, "
            "procurement qty: %(approved_qty)s)"
        ) % {
            "decision_pk": decision.pk,
            "qty_requested": f"{report.qty_requested:g}",
            "approved_qty": f"{decision.approved_procurement_qty:g}",
        },
        status=PurchaseRequest.Status.PENDING,
        created_by=actor,
    )
    PurchaseRequestLine.objects.create(
        purchase_request=pr,
        part=report.part,
        work_order=report.work_order,
        quantity=decision.approved_procurement_qty,
        source_shortage_report=report,
    )
    log_audit(
        actor=actor, action="purchase_request_auto_created",
        entity="PurchaseRequest", object_id=str(pr.pk),
        payload={
            "source_shortage_report": str(report.pk),
            "part": report.part.sku,
            "qty": str(decision.approved_procurement_qty),
            "source_wo": str(report.work_order.number) if report.work_order_id else "",
        },
    )
    # Phase 7.9: open a SHORTAGE WO Blocker so the WO page shows the
    # "Awaiting Procurement" badge distinctly from the PART blocker.
    # The SHORTAGE blocker resolves when the PR transitions to FULFILLED
    # (see procurement/views.py purchase_order_receive and the SHORTAGE_FULFILLED
    # event emitter wired there).
    if report.work_order_id and report is not None:
        try:
            from maintenance.models import WorkOrderBlocker
            from maintenance.services_blocker import WorkOrderBlockerService
            WorkOrderBlockerService.open_blocker(
                work_order=report.work_order,
                kind=WorkOrderBlocker.Kind.SHORTAGE,
                external_obj=report,
                opened_by=actor,
                note=decision.decision_note or "",
                external_label=(
                    f"{report.part.name} (SKU {report.part.sku}) × "
                    f"{decision.approved_procurement_qty}"
                ),
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(
                f"Failed to open SHORTAGE blocker for PR #{pr.pk}: {e}"
            )
    return pr



@transaction.atomic
def cancel_purchase_request(*, pr, actor, reason: str = "") -> PurchaseRequest:
    """Withdraw a request that is no longer needed.

    Only a request with nothing on order can be withdrawn this way: once a
    line is on a purchase order, the commitment is the supplier's, and
    undoing it is cancelling the order — a decision for the procurement
    officer, not for the manager who raised the request.

    The lines keep their history; only the request's state changes.
    """
    from .models import PurchaseRequestLine

    committed = PurchaseRequestLine.objects.filter(
        purchase_request=pr,
    ).exclude(
        po_allocations__isnull=True,
    )
    if committed.exists():
        raise ValueError(
            _("Part of this request is already on a purchase order. "
              "Cancel the order instead — the supplier has been asked "
              "for it.")
        )
    if pr.status == PurchaseRequest.Status.CANCELLED:
        return pr

    pr.status = PurchaseRequest.Status.CANCELLED
    pr.handled_by = actor
    pr.save(update_fields=["status", "handled_by", "updated_at"])
    PurchaseRequestLine.objects.filter(purchase_request=pr).update(
        status=PurchaseRequestLine.Status.CANCELLED,
        cancelled_at=timezone.now(),
    )
    log_audit(
        actor=actor, action="purchase_request_cancelled",
        entity="PurchaseRequest", object_id=str(pr.pk),
        payload={"reason": reason[:200]},
    )
    return pr


@transaction.atomic
def edit_purchase_request_lines(
    *, pr, lines_to_save, lines_to_delete, actor, reason: str = "",
) -> PurchaseRequest:
    """Change what a request asks for.

    A line may be added, removed or given a different quantity. What a
    line may not do is fall below what is already committed to an order —
    that quantity belongs to the supplier now, and only changing the order
    can release it.

    A line with nothing committed may be removed outright.
    """
    from procurement.allocation import allocated_for_line, revise_request_quantity
    from .models import PurchaseRequestLine

    for line in lines_to_delete:
        if allocated_for_line(line) > 0:
            raise ValueError(
                _("%(sku)s is already on a purchase order and cannot be "
                  "removed from the request.") % {"sku": line.part.sku}
            )
        line.delete()

    for line, new_quantity in lines_to_save:
        if new_quantity is None:
            continue
        # The quantity the line had is read from the database, not from
        # the form: a bound form has already put the posted quantity on
        # the instance it was given.
        current = (
            PurchaseRequestLine.objects.values_list("quantity", flat=True)
            .get(pk=line.pk)
        )
        if new_quantity != current:
            revise_request_quantity(
                line=line, new_quantity=new_quantity, actor=actor,
                reason=reason or "request edited",
            )

    pr.refresh_from_db()
    pr.sync_status()
    return pr


# --- the purchase order's lines ---------------------------------------------
#
# An order line says how much was ordered. It may be raised — the
# supplier can offer more — and it may be trimmed before the rest
# arrives. Two things it may never cross, because both of them already
# happened: what has arrived on the line, and what is already promised
# to a destination.


@transaction.atomic
def change_purchase_order_line(
    *, item, new_quantity: Decimal, actor=None, reason: str = "",
):
    """Change how much of an order line is on order.

    * **Not below what has arrived.** A receipt is history: the goods
      are in the warehouse, and the order says so.
    * **Not below what is already promised.** A promise may not exceed
      the order; to lower a promise the officer uses the allocation
      action, which is audited on its own.
    * **Above the promise** the difference becomes general stock, so the
      extra quantity has a home of its own rather than inflating what
      the order was for.

    The line's backordered quantity follows the ordered quantity, so
    ``ordered = received + backordered`` keeps holding.
    """
    from procurement.allocation import allocated_total

    new_quantity = Decimal(new_quantity)
    if new_quantity <= 0:
        raise ValueError(_("The ordered quantity must be more than zero."))

    item = PurchaseOrderItem.objects.select_for_update().get(pk=item.pk)
    received = item.received_qty or Decimal("0")
    if new_quantity < received:
        raise ValueError(
            _("%(received)s has already arrived on this line; the ordered "
              "quantity cannot go below it.") % {"received": received}
        )
    promised = allocated_total(item)
    if new_quantity < promised:
        raise ValueError(
            _("%(promised)s of this line is already promised to a "
              "destination; the ordered quantity cannot go below it. "
              "Change the allocation first.") % {"promised": promised}
        )

    before = item.ordered_qty
    if before == new_quantity:
        return item
    item.ordered_qty = new_quantity
    item.sync_backordered()
    item.save(update_fields=["ordered_qty", "backordered_qty", "total_price"])
    log_audit(
        actor=actor, action="po_line_quantity_changed",
        entity="PurchaseOrderItem", object_id=str(item.pk),
        payload={
            "po_number": item.purchase_order.po_number,
            "before": str(before), "after": str(new_quantity),
            "reason": reason[:200],
        },
    )
    return item


@transaction.atomic
def add_purchase_order_line(
    *, purchase_order, part, quantity: Decimal, unit_price=None,
    actor=None, reason: str = "",
):
    """Add a line to an order that is not locked.

    The new line is general stock: the officer allocates a request to it
    afterwards if that is where the quantity is meant to go.
    """
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValueError(_("The ordered quantity must be more than zero."))
    price = unit_price if unit_price is not None else (
        part.last_purchase_cost or Decimal("0")
    )
    item = PurchaseOrderItem(
        purchase_order=purchase_order,
        part=part,
        ordered_qty=quantity,
        negotiated_unit_price=price,
    )
    item.sync_backordered()
    item.save()
    log_audit(
        actor=actor, action="po_line_added",
        entity="PurchaseOrderItem", object_id=str(item.pk),
        payload={
            "po_number": purchase_order.po_number,
            "part": part.sku, "quantity": str(quantity),
            "reason": reason[:200],
        },
    )
    return item


@transaction.atomic
def remove_purchase_order_line(*, item, actor=None, reason: str = ""):
    """Take a line off an order that is not locked.

    A line that has received something, or that is promised to a
    destination, is not removed: it carries history, or a promise.
    """
    from procurement.allocation import allocated_total

    item = PurchaseOrderItem.objects.select_for_update().get(pk=item.pk)
    received = item.received_qty or Decimal("0")
    if received > 0:
        raise ValueError(
            _("%(received)s has already arrived on this line; it cannot be "
              "removed.") % {"received": received}
        )
    promised = allocated_total(item)
    if promised > 0:
        raise ValueError(
            _("%(promised)s of this line is promised to a destination; it "
              "cannot be removed until the promise is released.") % {
                "promised": promised,
            }
        )
    po_number = item.purchase_order.po_number
    part_sku = item.part.sku if item.part_id else ""
    item.delete()
    log_audit(
        actor=actor, action="po_line_removed",
        entity="PurchaseOrderItem", object_id="",
        payload={
            "po_number": po_number, "part": part_sku,
            "reason": reason[:200],
        },
    )


import logging
log = logging.getLogger(__name__)


def sync_shortage_blocker_after_pr_change(*, pr, event_type: str, actor):
    """Tell the SHORTAGE WO Blocker keyed to a PR's source PSR that the
    wait state changed. Single chokepoint mirroring the SHORTAGE_FULFILLED
    pattern already used by purchase_order_receive (procurement/views.py).

    Called from every view/service that mutates PurchaseRequest.status
    (purchase_order_cancel, purchase_order_close_short). Returns the
    affected WorkOrderBlocker or None.
    """
    from maintenance.services_blocker import WorkOrderBlockerService
    report = getattr(pr, "source_shortage_report", None)
    if report is None:
        return None
    return WorkOrderBlockerService.sync_from_external_event(
        external_obj=report, event_type=event_type, actor=actor,
    )


class PurchaseOrderService:
    """Domain services for PurchaseOrder workflows."""

    @staticmethod
    @transaction.atomic
    def reorder(*, source_po, created_by):
        """Create a new draft PurchaseOrder by cloning a terminal source PO.

        Copies: supplier, all line items (part, ordered_qty, negotiated_unit_price),
        any linked PRs.
        Source PO must be in a terminal state (RECEIVED, CLOSED_SHORT, or CANCELLED).
        Active POs are rejected with `ValueError` — caller should catch and render
        a message.

        Returns the new `PurchaseOrder` instance (not yet saved — caller decides
        where to redirect).
        """
        from procurement.models import PurchaseOrder, PurchaseOrderItem

        if source_po.status not in (
            PurchaseOrder.Status.RECEIVED,
            PurchaseOrder.Status.CLOSED_SHORT,
            PurchaseOrder.Status.CANCELLED,
        ):
            raise ValueError(
                f"Cannot reorder PO-{source_po.po_number}: "
                f"status is {source_po.status}, must be RECEIVED, CLOSED_SHORT, or CANCELLED."
            )

        new_po = PurchaseOrder(
            supplier=source_po.supplier,
            created_by=created_by,
            reorder_source=source_po,
            notes=(
                f"Reordered from PO-{source_po.po_number} on "
                f"{format_date(timezone.now(), '%Y-%m-%d')}."
            ),
        )
        # Trigger the auto-generated `po_number` save logic from the model.
        new_po.save()

        for src_line in source_po.items.all():
            # Prefer the last actual_unit_price if the source was RECEIVED or CLOSED_SHORT
            # (those are the terminal states where the actual invoice price is locked in),
            # else fall back to the negotiated price.
            unit_price = src_line.actual_unit_price or src_line.negotiated_unit_price or Decimal("0")
            qty = src_line.ordered_qty
            new_line = PurchaseOrderItem(
                purchase_order=new_po,
                part=src_line.part,
                ordered_qty=qty,
                negotiated_unit_price=unit_price,
                total_price=qty * unit_price,
            )
            new_line.sync_backordered()
            new_line.save()

        # Audit log
        try:
            from maintenance.services import log_audit
            log_audit(
                actor=created_by,
                action="po_reorder_created",
                entity="PurchaseOrder",
                object_id=new_po.pk,
                payload={
                    "source_po_id": source_po.pk,
                    "source_po_number": source_po.po_number,
                    "new_po_id": new_po.pk,
                    "new_po_number": new_po.po_number,
                    "supplier_id": source_po.supplier_id,
                    "lines_cloned": new_po.items.count(),
                },
            )
        except Exception:
            log.warning("Failed to write audit log for po_reorder_created", exc_info=True)

        return new_po
