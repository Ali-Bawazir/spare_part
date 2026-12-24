"""Manager amendment of approved (not yet issued) work-order part lines.

A manager approves a technician's part request and may later change their
mind: reduce the quantity, withdraw the part, or swap it for another part.
This module implements that.

WHY THE WINDOW IS "APPROVED BUT NOT ISSUED"
--------------------------------------------
Approval does NOT deduct stock. `approve_part_request` sets `approved_qty`
and runs `PartAllocationService.allocate_one`, which creates an
`InventoryReservation` — a soft claim on stock. The physical deduction and
the `StockMovement(ISSUE_TO_WO)` happen later, in `execute_warehouse_issue`.
So an APPROVED/ALLOCATED line has no stock movement and no posted cost
yet, and can be amended cheaply and safely.

An ISSUED line has stock gone, a movement written and a cost posted.
Reversing that is a return/write-off, not a WO edit, so it is out of scope.
Emergency lines are auto-issued at request time and are therefore always
out of scope too.

THE THREE OPERATIONS
---------------------
* reduce  — cut the quantity down. The difference is recorded in
            `trimmed_qty` so it is never mistaken for a stock shortage.
* cancel  — withdraw the line entirely. The line becomes CANCELLED (not
            REJECTED: it was approved and then withdrawn).
* replace — swap the part. The old line is cancelled and a new line takes
            its place, linked by `previous_attempt` / `replaced_by`, keeping
            the technician's original request visible in the audit trail.

THE SHORTAGE INTERACTION
-------------------------
A part requested beyond free stock gets a `PartShortageReport`, whose
`qty_requested` is the TOTAL need, split by a `PartShortageDecision` into
issue / procure / reject. Those three buckets must always sum back to the
report's total (`PartShortageDecision.clean`).

That makes "reduce the total" a two-object operation: the line AND the
report have to move together, or the books stop balancing and a
PurchaseRequest is raised for a part the manager decided not to order.

  * report PENDING_REVIEW (no decision yet)
        The report's total is lowered to the new total. The manager's
        upcoming decision must balance against the new number.
  * report APPROVED (a decision exists)
        The caller must supply a new issue/procure/reject split summing to
        the new total. The decision, the line and any PurchaseRequest are
        re-balanced together.
  * report IN_FULFILLMENT / FULFILLED / BLOCKED / CLOSED / REJECTED
        Locked. The amendment is refused: execution has already started.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from maintenance.services import log_audit

from .models import (
    Inventory,
    InventoryReservation,
    PartIssueLine,
    PartShortageReport,
    SparePart,
)
from .services_allocation import PartAllocationService
from .services import _get_default_site

# Minimum length of the manager's reason. The audit trail is the point of
# an amendment — "why did the manager change an approved request" must be
# answerable months later.
MIN_AMENDMENT_REASON = 15

# Shortage report states in which the manager may still change the total.
_SHORTAGE_EDITABLE = {
    PartShortageReport.Status.PENDING_REVIEW,
    PartShortageReport.Status.APPROVED,
}

# Shortage report states in which execution has begun and the decision
# can no longer move.
_SHORTAGE_LOCKED = {
    PartShortageReport.Status.IN_FULFILLMENT,
    PartShortageReport.Status.FULFILLED,
    PartShortageReport.Status.BLOCKED,
    PartShortageReport.Status.CLOSED,
    PartShortageReport.Status.REJECTED,
}


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------

def _assert_amendable(line: PartIssueLine) -> None:
    """Refuse the amendment unless the line is in the amendable window.

    Raises ValueError with a message meant for the manager.
    """
    if line.status not in (
        PartIssueLine.Status.APPROVED,
        PartIssueLine.Status.ALLOCATED,
    ):
        raise ValueError(
            _("Only approved requests that have not been issued yet can be "
              "amended (this line is %(status)s).") % {"status": line.status}
        )
    if (line.issued_qty or Decimal("0")) > 0:
        raise ValueError(
            _("This line has already been issued from stock and can no "
              "longer be amended.")
        )
    if line.is_emergency_auto_approved:
        raise ValueError(
            _("Emergency-issued lines cannot be amended — the stock has "
              "already been consumed.")
        )


def _assert_reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < MIN_AMENDMENT_REASON:
        raise ValueError(
            _("A reason of at least %(min)d characters is required for the "
              "audit trail.") % {"min": MIN_AMENDMENT_REASON}
        )
    return reason


def _lock_line(line: PartIssueLine) -> PartIssueLine:
    """Row-lock the line and return a fresh copy.

    Two managers amending the same line concurrently must not both succeed.
    Mirrors `approve_part_request`'s locking discipline.
    """
    return PartIssueLine.objects.select_for_update().get(pk=line.pk)


def _shortage_report_for(line: PartIssueLine):
    """Return the shortage report attached to this line, if any."""
    report_id = line.related_shortage_report_id
    if not report_id:
        return None
    return PartShortageReport.objects.filter(pk=report_id).first()


def _assert_shortage_amendable(report) -> None:
    """Refuse the amendment when the shortage flow has already committed."""
    if report is None:
        return
    if report.status in _SHORTAGE_LOCKED:
        raise ValueError(
            _("Shortage report #%(pk)s is %(status)s and its decision is "
              "locked. Close the shortage first, then amend the line.") % {
                "pk": report.pk, "status": report.status,
            }
        )


# ---------------------------------------------------------------------------
# Reservation helpers
# ---------------------------------------------------------------------------

def _release_line_reservations(*, line: PartIssueLine, reason: str) -> Decimal:
    """Release every ACTIVE reservation this line holds.

    Returns the quantity released. Uses the same two-pass pattern as
    `cancel_approved_part_request`: line-linked rows and legacy rows
    (source_line=None) are collected separately, because combining
    Q(source_line__isnull=True) with SELECT FOR UPDATE against a join
    raises "FOR UPDATE cannot be applied to the nullable side of an outer
    join" on PostgreSQL.

    Iterating and saving (rather than a bulk .update()) keeps the
    post_save signal firing so the cached Inventory.quantity_reserved
    stays in sync.
    """
    from django.utils import timezone as _tz

    now = _tz.now()
    line_reason = _("Line amended: %(reason)s") % {"reason": reason[:200]}
    legacy_reason = _(
        "Line amended — releasing legacy reservation: %(reason)s"
    ) % {"reason": reason[:200]}

    ids_to_release = set(
        InventoryReservation.objects.filter(
            part=line.part,
            work_order=line.work_order,
            status=InventoryReservation.Status.ACTIVE,
            source_line=line,
        ).values_list("id", flat=True)
    ) | set(
        InventoryReservation.objects.filter(
            part=line.part,
            work_order=line.work_order,
            status=InventoryReservation.Status.ACTIVE,
            source_line__isnull=True,
        ).values_list("id", flat=True)
    )

    released = Decimal("0")
    for res in (
        InventoryReservation.objects
        .select_for_update()
        .filter(pk__in=ids_to_release)
    ):
        released += res.quantity or Decimal("0")
        res.status = InventoryReservation.Status.CANCELLED
        res.released_at = now
        res.release_reason = (
            legacy_reason if res.source_line_id is None else line_reason
        )
        res.save(update_fields=["status", "released_at", "release_reason"])
    return released


def _reallocate_reservation(*, line: PartIssueLine) -> None:
    """Re-derive the reservation for a line whose approved quantity changed.

    Releases the old reservation and lets `allocate_one` create a fresh one
    at the new size. `allocate_one` grants min(gap, free_stock), and the
    units we just released count as free again, so the line keeps exactly
    what it is entitled to.
    """
    line.allocated_qty = Decimal("0")
    line.save(update_fields=["allocated_qty", "updated_at"])
    PartAllocationService.allocate_one(line)


# ---------------------------------------------------------------------------
# Shortage re-balancing
# ---------------------------------------------------------------------------

def _rebalance_shortage(
    *,
    line: PartIssueLine,
    report: PartShortageReport,
    new_total: Decimal,
    split,
    manager,
):
    """Move a shortage report (and its decision) to a new total.

    `split` is a (issue, procure, reject) triple that must sum to
    `new_total`. It is only needed when the report already has a decision
    (status APPROVED); a report still awaiting review is simply re-based.

    Returns the new issue quantity — the part of the total the work order
    takes from stock, which is what the line's `approved_qty` means on a
    shortage-backed line.
    """
    report.qty_requested = new_total

    decision = getattr(report, "decision", None)

    if decision is None:
        # Still awaiting the manager's decision. Re-base the total so the
        # decision that comes next has to balance against the new number.
        usable = report.usable_qty_snapshot or Decimal("0")
        gap = new_total - usable
        report.shortage_qty = gap if gap > Decimal("0") else Decimal("0")
        report.save(update_fields=["qty_requested", "shortage_qty"])
        # The line's own shortage_qty mirrors the report's gap until the
        # decision splits it into issue and procure.
        line.shortage_qty = report.shortage_qty
        return new_total

    if split is None:
        raise ValueError(
            _("This part has an approved shortage decision. Supply the new "
              "issue / procure / reject split so the books keep balancing.")
        )

    issue_qty, procure_qty, reject_qty = (
        Decimal(str(issue_qty)) for issue_qty in split
    )
    if issue_qty + procure_qty + reject_qty != new_total:
        raise ValueError(
            _("The new split must add up to %(total)s (issue %(issue)s + "
              "procure %(procure)s + reject %(reject)s).") % {
                "total": new_total, "issue": issue_qty,
                "procure": procure_qty, "reject": reject_qty,
            }
        )

    old_issue = decision.approved_issue_qty or Decimal("0")
    decision.approved_issue_qty = issue_qty
    decision.approved_procurement_qty = procure_qty
    decision.rejected_qty = reject_qty
    decision.last_edited_by = manager
    decision.full_clean()
    decision.save()

    report.shortage_qty = procure_qty
    report.save(update_fields=["qty_requested", "shortage_qty"])
    # On a shortage-backed line the line's own shortage_qty holds the
    # procure bucket — the same convention `create_shortage_decision`
    # uses. The caller saves the line.
    line.shortage_qty = procure_qty

    # Keep the PurchaseRequest in step with the new procurement quantity.
    _sync_shortage_purchase_request(
        report=report, procure_qty=procure_qty, manager=manager,
    )

    log_audit(
        actor=manager,
        action="shortage_decision_rebalanced",
        entity="PartShortageReport",
        object_id=str(report.pk),
        payload={
            "line_id": line.pk,
            "old_total": str(report.qty_requested),
            "new_total": str(new_total),
            "old_issue_qty": str(old_issue),
            "new_issue_qty": str(issue_qty),
            "new_procurement_qty": str(procure_qty),
            "new_rejected_qty": str(reject_qty),
        },
    )
    return issue_qty


def _sync_shortage_purchase_request(*, report, procure_qty: Decimal, manager) -> None:
    """Match the report's PurchaseRequest to the new procurement quantity.

    A procurement quantity of zero means the manager decided not to buy
    anything, so the Purchase Request is cancelled rather than left at
    zero quantity. Anything already converted to a Purchase Order is left
    alone — cancelling a raised PO is the procurement officer's call.

    A request the manager has edited by hand is NOT touched. The flag
    `quantity_manually_edited` means the manager has taken ownership of
    the request: it is no longer the shortage's to manage, and a later
    shortage decision must not silently overwrite what they decided. The
    skip is recorded, so the disagreement is visible in the audit trail
    rather than hidden.
    """
    from procurement.models import PurchaseRequest, PurchaseRequestLine

    pr_line = PurchaseRequestLine.objects.filter(
        source_shortage_report=report,
    ).first()
    if pr_line is None:
        return
    pr = pr_line.purchase_request

    if pr_line.quantity_manually_edited:
        if pr_line.quantity != procure_qty or procure_qty <= 0:
            log_audit(
                actor=manager,
                action="purchase_request_sync_skipped",
                entity="PurchaseRequestLine",
                object_id=str(pr_line.pk),
                payload={
                    "purchase_request": str(pr.pk),
                    "source_shortage_report": str(report.pk),
                    "requested_by_shortage": str(procure_qty),
                    "request_quantity": str(pr_line.quantity),
                    "reason": (
                        "The request was edited by hand; the shortage flow "
                        "does not manage it."
                    ),
                },
            )
        return

    if procure_qty <= 0:
        if pr.status == PurchaseRequest.Status.PENDING:
            pr.status = PurchaseRequest.Status.CANCELLED
            pr.save(update_fields=["status"])
            log_audit(
                actor=manager,
                action="purchase_request_cancelled",
                entity="PurchaseRequest",
                object_id=str(pr.pk),
                payload={
                    "source_shortage_report": str(report.pk),
                    "reason": "Shortage rebalanced to zero procurement.",
                },
            )
        return
    if pr_line.quantity != procure_qty:
        old_qty = pr_line.quantity
        pr_line.quantity = procure_qty
        pr_line.save(update_fields=["quantity"])
        log_audit(
            actor=manager,
            action="purchase_request_qty_synced",
            entity="PurchaseRequestLine",
            object_id=str(pr_line.pk),
            payload={
                "purchase_request": str(pr.pk),
                "from": str(old_qty),
                "to": str(procure_qty),
                "source_shortage_report": str(report.pk),
            },
        )


def _close_shortage_for_cancelled_line(*, report, line, manager, reason) -> None:
    """Retire the shortage report that belonged to a cancelled line.

    A cancelled line must not leave a live shortage behind: the report
    holds the reservations and the Purchase Request for a part nobody is
    going to use any more.

    PENDING_REVIEW reports cannot transition to CLOSED, so they are
    rejected instead (the manager withdrew the need). Everything else moves
    to CLOSED, which releases the reservations and cancels the pending
    Purchase Requests.
    """
    from inventory.services import transition_shortage_status

    if report.status == PartShortageReport.Status.PENDING_REVIEW:
        report.rejection_reason = reason[:1000]
        report.save(update_fields=["rejection_reason"])
        transition_shortage_status(
            report, PartShortageReport.Status.REJECTED,
            actor=manager, note=reason,
        )
    elif report.status in {
        PartShortageReport.Status.APPROVED,
        PartShortageReport.Status.IN_FULFILLMENT,
        PartShortageReport.Status.FULFILLED,
        PartShortageReport.Status.BLOCKED,
    }:
        transition_shortage_status(
            report, PartShortageReport.Status.CLOSED,
            actor=manager, note=reason,
        )


# ---------------------------------------------------------------------------
# Side effects shared by every amendment
# ---------------------------------------------------------------------------

def _fire_part_event(*, line, event_type: str, manager, payload: dict) -> None:
    """Record a blocker event for an amendment. Best-effort."""
    try:
        from maintenance.models import WorkOrderBlocker
        from maintenance.services_blocker import WorkOrderBlockerEventService

        blocker = WorkOrderBlocker.objects.filter(
            work_order=line.work_order,
            kind=WorkOrderBlocker.Kind.PART,
            status=WorkOrderBlocker.Status.OPEN,
        ).first()
        if blocker:
            WorkOrderBlockerEventService.record(
                blocker=blocker,
                event_type=event_type,
                actor=manager,
                payload=payload,
            )
    except Exception as e:  # pragma: no cover - event log must not break the write
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to fire {event_type} for line {line.pk}: {e}"
        )


def _refresh_wo_side_effects(*, work_order_id: int, line_id: int) -> None:
    """Recompute the WO's operational status and its cost cache."""
    try:
        from maintenance.services_wo_status import WorkOrderService
        from maintenance.models import WorkOrder
        WorkOrderService.recompute_operational_status(
            WorkOrder.objects.get(pk=work_order_id)
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to recompute operational status for line {line_id}: {e}"
        )
    try:
        from maintenance.cost_ledger import CostLedgerService
        CostLedgerService._refresh_wo_cache(work_order_id)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to refresh WO cost cache for line {line_id}: {e}"
        )


def _open_part_blocker(*, line: PartIssueLine, actor, note: str = "") -> None:
    """Open the PART blocker for a line. Best-effort."""
    try:
        from maintenance.models import WorkOrderBlocker
        from maintenance.services_blocker import WorkOrderBlockerService

        WorkOrderBlockerService.open_blocker(
            work_order=line.work_order,
            kind=WorkOrderBlocker.Kind.PART,
            external_obj=line,
            opened_by=actor,
            note=note,
            external_label=(
                f"{line.part.name} (SKU {line.part.sku}) × {line.quantity}"
            ),
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to open PART blocker for line {line.pk}: {e}"
        )


def _notify_technician(*, line, manager, title: str, body: str) -> None:
    """Tell the technician their approved request was changed."""
    try:
        from maintenance.notifications import notify_part_request_amended
        notify_part_request_amended(line=line, manager=manager, title=title, body=body)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to notify about amendment of line {line.pk}: {e}"
        )


# ---------------------------------------------------------------------------
# Operation 1 — reduce
# ---------------------------------------------------------------------------

@transaction.atomic
def reduce_approved_part_request(
    *,
    line: PartIssueLine,
    manager,
    new_approved_qty: Decimal,
    reason: str,
    shortage_split=None,
) -> PartIssueLine:
    """Cut the quantity of an approved line down.

    `new_approved_qty` is the NEW TOTAL the work order needs. On a
    shortage-backed line the total lives on the report (`qty_requested`);
    elsewhere it is the line's `approved_qty`.

    The cut is recorded in `trimmed_qty`, which the canonical shortage
    formula subtracts — so a deliberate trim is never read as a stock gap
    and never raises a Purchase Request.

    `shortage_split` is only needed when the shortage already has a
    manager decision; it is the new (issue, procure, reject) triple and
    must sum to the new total.
    """
    line = _lock_line(line)
    _assert_amendable(line)
    reason = _assert_reason(reason)

    new_qty = Decimal(str(new_approved_qty))
    if new_qty <= 0:
        raise ValueError(_("Quantity must be positive."))

    report = _shortage_report_for(line)
    _assert_shortage_amendable(report)

    old_total = report.qty_requested if report else (line.approved_qty or Decimal("0"))
    if new_qty >= old_total:
        raise ValueError(
            _("The new quantity (%(new)s) must be less than the current "
              "quantity (%(old)s).") % {"new": new_qty, "old": old_total}
        )

    # --- Work out what the line's approved quantity becomes -------------
    if report is None:
        new_approved_qty_for_line = new_qty
    else:
        new_approved_qty_for_line = _rebalance_shortage(
            line=line, report=report, new_total=new_qty,
            split=shortage_split, manager=manager,
        )

    # --- Update the line ------------------------------------------------
    old_approved = line.approved_qty or Decimal("0")
    line.approved_qty = new_approved_qty_for_line
    line.trimmed_qty = (line.trimmed_qty or Decimal("0")) + (old_total - new_qty)
    if report is None:
        line.shortage_qty = line.compute_shortage_qty()
    line.save(update_fields=[
        "approved_qty", "trimmed_qty", "shortage_qty", "updated_at",
    ])

    # --- Shrink the reservation to match --------------------------------
    _release_line_reservations(line=line, reason=reason)
    _reallocate_reservation(line=line)

    log_audit(
        actor=manager,
        action="part_request_qty_reduced",
        entity="WorkOrder",
        object_id=str(line.work_order_id),
        payload={
            "line_id": line.pk,
            "part": line.part.sku,
            "old_total": str(old_total),
            "new_total": str(new_qty),
            "old_approved_qty": str(old_approved),
            "new_approved_qty": str(new_approved_qty_for_line),
            "trimmed_qty": str(line.trimmed_qty),
            "shortage_qty": str(line.shortage_qty),
            "shortage_report": str(report.pk) if report else "",
            "reason": reason[:200],
        },
    )

    _fire_part_event(
        line=line, event_type="PART_AMENDED", manager=manager,
        payload={
            "line_id": line.pk,
            "old_total": str(old_total),
            "new_total": str(new_qty),
            "reason": reason,
        },
    )
    _refresh_wo_side_effects(
        work_order_id=line.work_order_id, line_id=line.pk,
    )

    # The freed stock belongs to whoever else is waiting for this part.
    try:
        PartAllocationService.reallocate_for_part(line.part)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to reallocate freed stock for part {line.part.sku}: {e}"
        )

    _notify_technician(
        line=line, manager=manager,
        title=_("📉 Part request reduced: %(sku)s on WO-%(wo)s") % {
            "sku": line.part.sku, "wo": line.work_order.number,
        },
        body=_(
            "Your request for %(old)s × %(name)s was reduced to %(new)s by "
            "%(actor)s. Reason: %(reason)s"
        ) % {
            "old": old_total, "new": new_qty, "name": line.part.name,
            "actor": manager.get_username(), "reason": reason,
        },
    )

    return line


# ---------------------------------------------------------------------------
# Operation 2 — replace
# ---------------------------------------------------------------------------

def _assert_replaceable_part(*, line: PartIssueLine, new_part: SparePart) -> None:
    """Guard the part swap: a different part, and no other active line for
    it on this work order (the unique_active_pil_per_wo_part index is
    enforced by the database too)."""
    if new_part.pk == line.part_id:
        raise ValueError(
            _("The replacement part is the same part. Change the quantity "
              "instead.")
        )
    existing = PartIssueLine.objects.filter(
        work_order=line.work_order,
        part=new_part,
        status__in=["pending", "approved", "allocated"],
    ).first()
    if existing is not None:
        raise ValueError(
            _("%(sku)s already has an active request on this work order "
              "(line #%(line_id)s). Merge it there instead.") % {
                "sku": new_part.sku, "line_id": existing.pk,
            }
        )


@transaction.atomic
def replace_pending_part_request(
    *,
    line: PartIssueLine,
    manager,
    new_part: SparePart,
    new_quantity: Decimal,
    reason: str,
) -> PartIssueLine:
    """Swap the part on a request that has not been approved yet.

    This is the moment the swap is cheapest: nothing is approved, nothing is
    reserved, no stock has moved and no cost has been posted. The
    technician's request is refused (so it stays on the record, with the
    reason) and a new request is raised for the replacement part.

    The replacement stays a REQUEST. It is not approved by the
    substitution — the manager decides it the same way as any other
    request, so the approval gate is not bypassed.

    Returns the new line.
    """
    line = _lock_line(line)
    if line.status != PartIssueLine.Status.PENDING:
        raise ValueError(
            _("Only a request that is still awaiting a decision can have "
              "its part replaced (this line is %(status)s).") % {
                "status": line.status,
            }
        )
    reason = _assert_reason(reason)

    new_qty = Decimal(str(new_quantity))
    if new_qty <= 0:
        raise ValueError(_("Quantity must be positive."))

    _assert_replaceable_part(line=line, new_part=new_part)

    old_part = line.part
    old_line_id = line.pk

    # Refuse the old request. The technician's original ask stays visible.
    line.status = PartIssueLine.Status.REJECTED
    line.rejection_reason = _("Replaced by %(sku)s: %(reason)s") % {
        "sku": new_part.sku, "reason": reason,
    }
    line.manager_note = _(
        "Replaced by %(sku)s on the manager's instruction. Reason: %(reason)s"
    ) % {"sku": new_part.sku, "reason": reason}
    line.save(update_fields=[
        "status", "rejection_reason", "manager_note", "updated_at",
    ])

    # The replacement stays a request, to be decided the same way.
    new_line = PartIssueLine.objects.create(
        work_order=line.work_order,
        part=new_part,
        quantity=new_qty,
        unit_cost=(
            new_part.last_purchase_cost or new_part.avg_cost or Decimal("0")
        ),
        invoice_ref="",
        supplier_name="",
        status=PartIssueLine.Status.PENDING,
        requested_by=line.requested_by,
        issued_by=line.issued_by,
        requested_qty=new_qty,
        approved_qty=Decimal("0"),
        allocated_qty=Decimal("0"),
        issued_qty=Decimal("0"),
        shortage_qty=Decimal("0"),
        trimmed_qty=Decimal("0"),
        previous_attempt=line,
        activity_uuid=line.activity_uuid,
        activity_label=line.activity_label,
        manager_note=_(
            "Replaces line #%(old_line)s (%(old_sku)s). Reason: %(reason)s"
        ) % {
            "old_line": old_line_id, "old_sku": old_part.sku, "reason": reason,
        },
    )

    log_audit(
        actor=manager,
        action="part_request_replaced",
        entity="WorkOrder",
        object_id=str(line.work_order_id),
        payload={
            "old_line_id": old_line_id,
            "new_line_id": new_line.pk,
            "old_part": old_part.sku,
            "new_part": new_part.sku,
            "old_status": "pending",
            "new_status": "pending",
            "new_quantity": str(new_qty),
            "reason": reason[:200],
        },
    )

    # The refused request's blocker is cancelled; the replacement opens its
    # own, because the work order is waiting on the new part.
    try:
        from maintenance.services_blocker import WorkOrderBlockerService
        WorkOrderBlockerService.sync_from_external_event(
            external_obj=line, event_type="PART_REJECTED",
            actor=manager,
            payload={"line_id": line.pk, "reason": reason},
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to cancel the blocker for refused line {line.pk}: {e}"
        )
    _open_part_blocker(line=new_line, actor=manager, note=reason)

    _refresh_wo_side_effects(
        work_order_id=line.work_order_id, line_id=new_line.pk,
    )

    _notify_technician(
        line=line, manager=manager,
        title=_("🔁 Part request replaced: %(old_sku)s → %(new_sku)s on WO-%(wo)s") % {
            "old_sku": old_part.sku, "new_sku": new_part.sku,
            "wo": line.work_order.number,
        },
        body=_(
            "Your request for %(old)s × %(old_name)s was replaced by %(new)s × "
            "%(new_name)s by %(actor)s. Reason: %(reason)s. The replacement "
            "is a new request — it still needs the manager's decision."
        ) % {
            "old": line.quantity, "old_name": old_part.name,
            "new": new_qty, "new_name": new_part.name,
            "actor": manager.get_username(), "reason": reason,
        },
    )

    return new_line


@transaction.atomic
def replace_part_request(
    *,
    line: PartIssueLine,
    manager,
    new_part: SparePart,
    new_quantity: Decimal,
    reason: str,
) -> PartIssueLine:
    """Swap the part on a line, whatever state the line is in.

    PENDING — the request is refused and a new request is raised for the
    replacement part. Nothing was approved, reserved or spent, so this is
    the cheapest moment to swap, and the replacement stays a request so the
    approval gate is not bypassed.

    APPROVED / ALLOCATED — the approved line is withdrawn and an approved
    line takes its place (see `replace_approved_part_request`).

    Returns the replacement line.
    """
    if line.status == PartIssueLine.Status.PENDING:
        return replace_pending_part_request(
            line=line, manager=manager, new_part=new_part,
            new_quantity=new_quantity, reason=reason,
        )
    return replace_approved_part_request(
        line=line, manager=manager, new_part=new_part,
        new_quantity=new_quantity, reason=reason,
    )


@transaction.atomic
def replace_approved_part_request(
    *,
    line: PartIssueLine,
    manager,
    new_part: SparePart,
    new_quantity: Decimal,
    reason: str,
) -> PartIssueLine:
    """Swap the part on an approved line for a different one.

    The old line is cancelled and a new line takes its place. The old line
    is NOT mutated in place: mutating `line.part` would erase the record of
    what the technician actually asked for, which is the only way to answer
    "how often does the manager substitute parts, and for which ones".

    The new line inherits `previous_attempt` (the lineage link, already used
    by the technician's re-review flow), `activity_uuid` and
    `activity_label` — so the two lines still read as one maintenance
    activity on the work order timeline.
    """
    from inventory.services import cancel_approved_part_request

    line = _lock_line(line)
    _assert_amendable(line)
    reason = _assert_reason(reason)

    new_qty = Decimal(str(new_quantity))
    if new_qty <= 0:
        raise ValueError(_("Quantity must be positive."))

    if new_part.pk == line.part_id:
        raise ValueError(
            _("The replacement part is the same part. Change the quantity "
              "instead.")
        )

    report = _shortage_report_for(line)
    _assert_shortage_amendable(report)

    _assert_replaceable_part(line=line, new_part=new_part)

    old_part = line.part
    old_line_id = line.pk

    # --- Cancel the old line --------------------------------------------
    cancel_approved_part_request(
        line=line, manager=manager,
        reason=_("Replaced by %(sku)s: %(reason)s") % {
            "sku": new_part.sku, "reason": reason,
        },
    )
    line.refresh_from_db()

    # --- Create the replacement line ------------------------------------
    effective_unit_cost = (
        new_part.last_purchase_cost or new_part.avg_cost or Decimal("0")
    )
    new_line = PartIssueLine.objects.create(
        work_order=line.work_order,
        part=new_part,
        quantity=new_qty,
        unit_cost=effective_unit_cost,
        invoice_ref="",
        supplier_name="",
        status=PartIssueLine.Status.APPROVED,
        requested_by=line.requested_by,
        issued_by=line.issued_by,
        approved_by=manager,
        approved_at=timezone.now(),
        requested_qty=new_qty,
        approved_qty=new_qty,
        allocated_qty=Decimal("0"),
        issued_qty=Decimal("0"),
        shortage_qty=Decimal("0"),
        trimmed_qty=Decimal("0"),
        previous_attempt=line,
        activity_uuid=line.activity_uuid,
        activity_label=line.activity_label,
        manager_note=_(
            "Replaces line #%(old_line)s (%(old_sku)s). Reason: %(reason)s"
        ) % {
            "old_line": old_line_id, "old_sku": old_part.sku, "reason": reason,
        },
    )
    line.replaced_by = new_line
    line.save(update_fields=["replaced_by", "updated_at"])

    # --- Open the new line's PART blocker -------------------------------
    # Cancelling the old line cancelled its blocker, so the work order
    # would otherwise stop showing that it is waiting on this part.
    _open_part_blocker(line=new_line, actor=manager, note=reason)

    # --- Allocate the new part ------------------------------------------
    PartAllocationService.allocate_one(new_line)
    new_line.refresh_from_db()

    # --- Raise a shortage for the new part if it is short ----------------
    _raise_shortage_if_needed(line=new_line, manager=manager)

    log_audit(
        actor=manager,
        action="part_request_replaced",
        entity="WorkOrder",
        object_id=str(line.work_order_id),
        payload={
            "old_line_id": old_line_id,
            "new_line_id": new_line.pk,
            "old_part": old_part.sku,
            "new_part": new_part.sku,
            "old_total": str(line.approved_qty),
            "new_quantity": str(new_qty),
            "reason": reason[:200],
        },
    )

    _fire_part_event(
        line=line, event_type="PART_REPLACED", manager=manager,
        payload={
            "old_line_id": old_line_id,
            "new_line_id": new_line.pk,
            "old_part": old_part.sku,
            "new_part": new_part.sku,
            "reason": reason,
        },
    )
    _refresh_wo_side_effects(
        work_order_id=line.work_order_id, line_id=new_line.pk,
    )

    # The old part's stock is free again — offer it to whoever else waits.
    try:
        PartAllocationService.reallocate_for_part(old_part)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f"Failed to reallocate freed stock for part {old_part.sku}: {e}"
        )

    _notify_technician(
        line=line, manager=manager,
        title=_("🔁 Part request replaced: %(old_sku)s → %(new_sku)s on WO-%(wo)s") % {
            "old_sku": old_part.sku, "new_sku": new_part.sku,
            "wo": line.work_order.number,
        },
        body=_(
            "Your request for %(old)s × %(old_name)s was replaced by %(new)s × "
            "%(new_name)s by %(actor)s. Reason: %(reason)s"
        ) % {
            "old": line.approved_qty, "old_name": old_part.name,
            "new": new_qty, "new_name": new_part.name,
            "actor": manager.get_username(), "reason": reason,
        },
    )

    return new_line


def _raise_shortage_if_needed(*, line: PartIssueLine, manager) -> None:
    """Open a shortage report for a line whose part cannot be fully covered.

    Mirrors what `request_part_on_wo` does when a technician asks for more
    than the free stock: the report is created and linked to the line, and
    the manager decides the issue/procure/reject split.
    """
    site = _get_default_site()
    if site is None:
        return
    inv = Inventory.objects.filter(part=line.part, site=site).first()
    on_hand = (inv.quantity_available if inv else Decimal("0"))
    reserved = (inv.compute_quantity_reserved() if inv else Decimal("0"))
    usable = on_hand - reserved
    if usable < 0:
        usable = Decimal("0")

    gap = (line.approved_qty or Decimal("0")) - (line.allocated_qty or Decimal("0"))
    if gap <= 0:
        return

    from django.contrib.contenttypes.models import ContentType
    from maintenance.models import WorkOrder

    wo = line.work_order
    # Same snapshots `request_part_on_wo` captures: the priority lives on
    # the originating issue, not on the work order.
    machine_crit = (wo.machine.criticality or "") if wo.machine_id else ""
    wo_priority = (wo.issue.priority or "") if getattr(wo, "issue_id", None) else ""
    report = PartShortageReport.objects.create(
        content_type=ContentType.objects.get_for_model(WorkOrder),
        object_id=wo.pk,
        work_order=wo,
        part=line.part,
        qty_requested=line.approved_qty,
        qty_issued=Decimal("0"),
        shortage_qty=gap,
        available_qty_snapshot=on_hand,
        reserved_qty_snapshot=reserved,
        usable_qty_snapshot=usable,
        machine_criticality_snapshot=machine_crit,
        part_criticality_snapshot="",
        wo_priority_snapshot=wo_priority,
        reason=_("Raised automatically when the part was replaced."),
        is_emergency=wo.is_emergency,
        reported_by=manager,
        status=PartShortageReport.Status.PENDING_REVIEW,
    )
    line.related_shortage_report = report
    line.save(update_fields=["related_shortage_report", "updated_at"])
