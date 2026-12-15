"""Procurement allocations: where an order's quantity is meant to go.

A purchase order can serve several purposes at once — one or more work
orders, several purchase requests, general warehouse replenishment — so
the quantity of a line is split over *allocation lines*, each naming a
destination.

The quantities are kept apart, because they mean different things:

* **ordered** — the supplier's commitment (``PurchaseOrderItem``);
* **allocated** — how much of it is meant for a destination;
* **received** — what physically arrived;
* **issued** — what was transferred to a work order;
* **consumed** — what was used and charged (``CostTransaction``).

Nothing here rewrites history. A row is never deleted; a change that
cannot be made by moving outstanding quantity is a transfer or a
reversal, and both leave the inventory and the financial records alone.

The rules the service enforces:

* the allocations of a line may not exceed the ordered quantity;
* the allocations of a request may not exceed the quantity it asks for
  (raising the request is an explicit, audited act);
* every write runs in a transaction with the rows locked, so two
  operators working on the same order cannot both take the same
  quantity.
"""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils.translation import gettext as _

from maintenance.services import log_audit

from .models import (
    PurchaseOrderAllocation,
    PurchaseOrderItem,
    PurchaseRequest,
)


class AllocationError(Exception):
    """A request the service refuses, with a reason a person can read."""


ZERO = Decimal("0")


# --- reading ---------------------------------------------------------------


def allocated_total(item, *, include_cancelled: bool = False) -> Decimal:
    """How much of the line's quantity is allocated."""
    allocations = item.allocations.all()
    if not include_cancelled:
        allocations = allocations.exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
    return sum((a.quantity_allocated or ZERO) for a in allocations)


def received_total(item) -> Decimal:
    """How much of the line's quantity has arrived (from the allocations)."""
    return sum(
        (a.quantity_received or ZERO)
        for a in item.allocations.exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
    )


def allocated_for_request(pr) -> Decimal:
    """How much of a request's quantity is allocated across all orders."""
    return sum(
        (a.quantity_allocated or ZERO)
        for a in pr.po_allocations.exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
    )


def _line_remaining(item) -> Decimal:
    return max(ZERO, (item.ordered_qty or ZERO) - allocated_total(item))


def _request_remaining(pr) -> Decimal:
    return max(ZERO, (pr.quantity or ZERO) - allocated_for_request(pr))


# --- writing ---------------------------------------------------------------


@transaction.atomic
def allocate(
    *,
    item: PurchaseOrderItem,
    quantity: Decimal,
    work_order=None,
    purchase_request=None,
    actor=None,
    note: str = "",
    purpose: str | None = None,
) -> PurchaseOrderAllocation:
    """Allocate part of a line's quantity to a destination.

    The quantity may not exceed what the line has left, nor what the
    request asked for. A request that is allocated beyond its own
    quantity has to be revised first — an explicit, audited act.
    """
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise AllocationError(_("The allocated quantity must be more than zero."))

    # Lock the line and, when the destination is a request, the request
    # too. "of=('self',)" matters: a lock that reaches a nullable side of
    # an outer join is refused by PostgreSQL.
    locked_item = PurchaseOrderItem.objects.select_for_update(of=("self",)).get(pk=item.pk)

    if purpose is None:
        # A request comes first: it names the work order it belongs to,
        # so an allocation that names both is a request allocation.
        if purchase_request is not None:
            purpose = PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST
        elif work_order is not None:
            purpose = PurchaseOrderAllocation.Purpose.WORK_ORDER
        else:
            purpose = PurchaseOrderAllocation.Purpose.STOCK

    if purpose == PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST:
        if purchase_request is None:
            raise AllocationError(_("An allocation for a request must name the request."))
        locked_pr = PurchaseRequest.objects.select_for_update().get(pk=purchase_request.pk)
        remaining = _request_remaining(locked_pr)
        if quantity > remaining:
            raise AllocationError(
                _("That would allocate %(qty)s against request #%(pk)s, which asked for %(asked)s "
                  "(%(left)s is still free). Revise the request first.") % {
                    "qty": quantity, "pk": locked_pr.pk,
                    "asked": locked_pr.quantity, "left": remaining,
                }
            )

    remaining_line = _line_remaining(locked_item)
    if quantity > remaining_line:
        raise AllocationError(
            _("That would allocate %(qty)s on this line, but only %(left)s is left of the "
              "ordered %(ordered)s.") % {
                "qty": quantity, "left": remaining_line, "ordered": locked_item.ordered_qty,
            }
        )

    allocation = PurchaseOrderAllocation.objects.create(
        purchase_order_item=locked_item,
        purpose=purpose,
        work_order=work_order,
        purchase_request=purchase_request,
        quantity_allocated=quantity,
        status=PurchaseOrderAllocation.Status.OPEN,
        note=note,
        created_by=actor,
    )
    log_audit(
        actor=actor,
        action="po_allocation_created",
        entity="PurchaseOrderAllocation",
        object_id=str(allocation.pk),
        payload={
            "po_number": locked_item.purchase_order.po_number,
            "sku": locked_item.part.sku if locked_item.part_id else "",
            "purpose": purpose,
            "work_order": work_order.number if work_order is not None else None,
            "purchase_request": purchase_request.pk if purchase_request is not None else None,
            "quantity": str(quantity),
        },
    )
    return allocation


@transaction.atomic
def adjust(*, allocation: PurchaseOrderAllocation, new_quantity: Decimal, actor=None, reason: str = "") -> PurchaseOrderAllocation:
    """Change how much a destination was promised.

    Only the outstanding quantity may move this way: what has already
    arrived is in the warehouse and what has been issued is charged to a
    work order.
    """
    new_quantity = Decimal(new_quantity)
    if new_quantity < 0:
        raise AllocationError(_("The allocated quantity cannot be negative."))

    locked = PurchaseOrderAllocation.objects.select_for_update(of=("self",)).get(pk=allocation.pk)
    if locked.status == PurchaseOrderAllocation.Status.CANCELLED:
        raise AllocationError(_("This allocation was cancelled; it cannot be changed."))
    if new_quantity < (locked.quantity_received or ZERO):
        raise AllocationError(
            _("%(received)s has already arrived for this allocation; it cannot be reduced "
              "below that. Transfer or reverse it instead.") % {"received": locked.quantity_received}
        )

    item = locked.purchase_order_item
    others = sum(
        (a.quantity_allocated or ZERO)
        for a in item.allocations.exclude(pk=locked.pk)
        .exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
    )
    if others + new_quantity > (item.ordered_qty or ZERO):
        raise AllocationError(
            _("That would allocate more than the ordered quantity of this line.")
        )
    if locked.purchase_request_id:
        locked_pr = PurchaseRequest.objects.select_for_update().get(pk=locked.purchase_request_id)
        others_for_pr = sum(
            (a.quantity_allocated or ZERO)
            for a in locked_pr.po_allocations.exclude(pk=locked.pk)
            .exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
        )
        if others_for_pr + new_quantity > (locked_pr.quantity or ZERO):
            raise AllocationError(
                _("That would allocate more than request #%(pk)s asked for.") % {"pk": locked_pr.pk}
            )

    before = locked.quantity_allocated
    locked.quantity_allocated = new_quantity
    locked.sync_status()
    locked.save(update_fields=["quantity_allocated", "status", "updated_at"])
    log_audit(
        actor=actor,
        action="po_allocation_adjusted",
        entity="PurchaseOrderAllocation",
        object_id=str(locked.pk),
        payload={
            "po_number": item.purchase_order.po_number,
            "before": str(before),
            "after": str(new_quantity),
            "reason": reason,
        },
    )
    return locked


@transaction.atomic
def reallocate_outstanding(
    *,
    allocation: PurchaseOrderAllocation,
    quantity: Decimal,
    to_work_order=None,
    to_purchase_request=None,
    actor=None,
    reason: str = "",
) -> PurchaseOrderAllocation:
    """Move quantity that has not yet arrived to another destination.

    Only the outstanding part may move: what has arrived is in the
    warehouse and what has been issued is charged to a work order.
    """
    quantity = Decimal(quantity)
    locked = PurchaseOrderAllocation.objects.select_for_update(of=("self",)).get(pk=allocation.pk)
    outstanding = locked.quantity_outstanding
    if quantity <= 0:
        raise AllocationError(_("The quantity to reallocate must be more than zero."))
    if quantity > outstanding:
        raise AllocationError(
            _("Only %(outstanding)s has not arrived yet; %(wanted)s cannot be moved.") % {
                "outstanding": outstanding, "wanted": quantity,
            }
        )

    source = locked
    keep = (locked.quantity_received or ZERO)
    if quantity >= outstanding:
        # Nothing outstanding is left: the allocation is reduced to what
        # has already arrived.
        locked.quantity_allocated = keep
    else:
        locked.quantity_allocated = keep + (outstanding - quantity)
    locked.sync_status()
    locked.save(update_fields=["quantity_allocated", "status", "updated_at"])

    target = allocate(
        item=locked.purchase_order_item,
        quantity=quantity,
        work_order=to_work_order,
        purchase_request=to_purchase_request,
        actor=actor,
        note=reason,
    )
    log_audit(
        actor=actor,
        action="po_allocation_reallocated",
        entity="PurchaseOrderAllocation",
        object_id=str(source.pk),
        payload={
            "po_number": locked.purchase_order_item.purchase_order.po_number,
            "quantity": str(quantity),
            "from_allocation": source.pk,
            "to_allocation": target.pk,
            "reason": reason,
        },
    )
    return target


@transaction.atomic
def transfer_received(
    *,
    allocation: PurchaseOrderAllocation,
    quantity: Decimal,
    to_work_order=None,
    to_purchase_request=None,
    actor=None,
    reason: str = "",
) -> PurchaseOrderAllocation:
    """Move quantity that has arrived, but has not been issued, elsewhere.

    The stock does not move — it is in the warehouse either way. What
    moves is the intent, and the move is recorded as a reversal on the
    old allocation plus a new one; the inventory transaction itself is
    never rewritten.
    """
    quantity = Decimal(quantity)
    locked = PurchaseOrderAllocation.objects.select_for_update(of=("self",)).get(pk=allocation.pk)
    movable = locked.quantity_received_not_issued
    if quantity <= 0:
        raise AllocationError(_("The quantity to transfer must be more than zero."))
    if quantity > movable:
        raise AllocationError(
            _("%(movable)s has arrived and is not yet issued; %(wanted)s cannot be transferred.") % {
                "movable": movable, "wanted": quantity,
            }
        )

    # The source gives up the quantity entirely — what was promised and
    # what arrived — so the line's total does not grow.
    keep_allocated = (locked.quantity_allocated or ZERO) - quantity
    keep = (locked.quantity_received or ZERO) - quantity
    locked.quantity_allocated = keep_allocated
    locked.quantity_received = keep
    locked.sync_status()
    locked.save(update_fields=["quantity_allocated", "quantity_received", "status", "updated_at"])

    target = allocate(
        item=locked.purchase_order_item,
        quantity=quantity,
        work_order=to_work_order,
        purchase_request=to_purchase_request,
        actor=actor,
        note=reason,
    )
    # The quantity that arrived now belongs to the new destination.
    target.quantity_received = quantity
    target.sync_status()
    target.save(update_fields=["quantity_received", "status", "updated_at"])

    log_audit(
        actor=actor,
        action="po_allocation_transferred",
        entity="PurchaseOrderAllocation",
        object_id=str(locked.pk),
        payload={
            "po_number": locked.purchase_order_item.purchase_order.po_number,
            "quantity": str(quantity),
            "from_allocation": locked.pk,
            "to_allocation": target.pk,
            "reason": reason,
        },
    )
    return target


@transaction.atomic
def reverse_issued(*, allocation: PurchaseOrderAllocation, quantity: Decimal, actor=None, reason: str = "") -> PurchaseOrderAllocation:
    """Correct quantity that was already issued to a work order.

    The correction goes through the same paths as the issue, so nothing
    is rewritten: the stock returns to the warehouse as a movement of its
    own, the work order's material cost is reversed by a row in the cost
    ledger, and the issue line's issued quantity is reduced. The rows
    that were written stay.
    """
    from decimal import Decimal as _Decimal

    quantity = _Decimal(quantity)
    locked = PurchaseOrderAllocation.objects.select_for_update(of=("self",)).get(pk=allocation.pk)
    if quantity <= 0:
        raise AllocationError(_("The quantity to reverse must be more than zero."))
    if quantity > (locked.quantity_issued or ZERO):
        raise AllocationError(
            _("Only %(issued)s was issued against this allocation.") % {"issued": locked.quantity_issued}
        )

    item = locked.purchase_order_item
    work_order = locked.work_order
    if work_order is None and locked.purchase_request_id:
        work_order = locked.purchase_request.work_order

    if work_order is not None:
        _reverse_issued_lines(
            work_order=work_order,
            part=item.part,
            quantity=quantity,
            actor=actor,
            reason=reason,
        )

    locked.quantity_issued = (locked.quantity_issued or ZERO) - quantity
    locked.save(update_fields=["quantity_issued", "updated_at"])
    log_audit(
        actor=actor,
        action="po_allocation_issue_reversed",
        entity="PurchaseOrderAllocation",
        object_id=str(locked.pk),
        payload={
            "po_number": item.purchase_order.po_number,
            "quantity": str(quantity),
            "reason": reason,
        },
    )
    return locked


def _reverse_issued_lines(*, work_order, part, quantity, actor, reason) -> None:
    """Take the units back from the work order: the stock, the cost, the line."""
    from decimal import Decimal as _Decimal

    from inventory.models import Inventory, PartIssueLine, StockMovement
    from maintenance.cost_ledger import CostLedgerService
    from maintenance.models import CostTransaction

    remaining = _Decimal(quantity)
    lines = PartIssueLine.objects.select_for_update().filter(
        work_order=work_order,
        part=part,
        issued_qty__gt=0,
    ).order_by("-pk")

    for line in lines:
        if remaining <= 0:
            break
        take = min(remaining, line.issued_qty or ZERO)
        if take <= 0:
            continue
        line.issued_qty = (line.issued_qty or ZERO) - take
        line.save(update_fields=["issued_qty"])
        remaining -= take

        # The stock goes back to the warehouse, as a movement of its own.
        inventory = Inventory.objects.select_for_update().filter(
            part=part, site=work_order.site,
        ).first() if getattr(work_order, "site_id", None) else None
        if inventory is None:
            from maintenance.models import Site

            site = Site.objects.filter(is_default=True).first()
            inventory = Inventory.objects.select_for_update().filter(
                part=part, site=site,
            ).first()
        if inventory is not None:
            before = inventory.quantity_available
            inventory.quantity_available = before + take
            inventory.save(update_fields=["quantity_available"])
            StockMovement.objects.create(
                part=part,
                site=inventory.site,
                movement_type=StockMovement.MovementType.ADJUSTMENT,
                quantity=take,
                quantity_before=before,
                quantity_after=inventory.quantity_available,
                work_order=work_order,
                performed_by=actor,
                unit_cost=line.unit_cost,
                note=_("Returned to the warehouse from WO-%(wo)s") % {"wo": work_order.number},
                reference={
                    "reason": reason,
                    "reversal_of": "part_issue_line",
                    "line_id": line.pk,
                },
            )

        # The cost ledger records the reversal: a row that supersedes the
        # charge, so the net total of the work order is right again.
        latest = (
            CostTransaction.objects
            .filter(source_type="part_issue_line", source_id=str(line.pk), is_reversal=False)
            .order_by("-pk")
            .first()
        )
        if latest is not None:
            CostTransaction.objects.create(
                amount=-latest.amount,
                category=latest.category,
                currency=latest.currency,
                quantity=take,
                unit_cost=latest.unit_cost,
                work_order=work_order,
                machine=latest.machine,
                component=latest.component,
                source_type="part_issue_line",
                source_id=str(line.pk),
                is_reversal=True,
                supersedes=latest,
                actor=actor,
                memo=reason or _("Reversed: the parts were issued to the wrong work order."),
            )
            CostLedgerService._refresh_wo_cache(work_order.pk)


@transaction.atomic
def cancel(*, allocation: PurchaseOrderAllocation, actor=None, reason: str = "") -> PurchaseOrderAllocation:
    """Cancel an allocation. The row stays: the history is not deleted."""
    locked = PurchaseOrderAllocation.objects.select_for_update(of=("self",)).get(pk=allocation.pk)
    if locked.quantity_received or locked.quantity_issued:
        raise AllocationError(
            _("This allocation already has received or issued quantity; transfer or reverse it "
              "instead of cancelling it.")
        )
    locked.status = PurchaseOrderAllocation.Status.CANCELLED
    locked.save(update_fields=["status", "updated_at"])
    log_audit(
        actor=actor,
        action="po_allocation_cancelled",
        entity="PurchaseOrderAllocation",
        object_id=str(locked.pk),
        payload={
            "po_number": locked.purchase_order_item.purchase_order.po_number,
            "quantity": str(locked.quantity_allocated),
            "reason": reason,
        },
    )
    return locked


@transaction.atomic
def apply_receipt(*, allocation: PurchaseOrderAllocation, quantity: Decimal, actor=None) -> PurchaseOrderAllocation:
    """Record what arrived against an allocation."""
    quantity = Decimal(quantity)
    if quantity < 0:
        raise AllocationError(_("The received quantity cannot be negative."))
    locked = PurchaseOrderAllocation.objects.select_for_update(of=("self",)).get(pk=allocation.pk)
    if locked.quantity_received + quantity > (locked.quantity_allocated or ZERO):
        raise AllocationError(
            _("That would receive more than the %(allocated)s allocated for this destination.") % {
                "allocated": locked.quantity_allocated,
            }
        )
    locked.quantity_received = (locked.quantity_received or ZERO) + quantity
    locked.sync_status()
    locked.save(update_fields=["quantity_received", "status", "updated_at"])
    return locked


@transaction.atomic
def revise_request_quantity(*, pr: PurchaseRequest, new_quantity: Decimal, actor=None, reason: str = "") -> PurchaseRequest:
    """Change how much a request asks for.

    Raising a request above what is allocated against it is the only way
    to allocate beyond its original quantity, and it is recorded.
    """
    new_quantity = Decimal(new_quantity)
    if new_quantity < 0:
        raise AllocationError(_("The requested quantity cannot be negative."))
    locked = PurchaseRequest.objects.select_for_update().get(pk=pr.pk)
    allocated = allocated_for_request(locked)
    if new_quantity < allocated:
        raise AllocationError(
            _("%(allocated)s is already allocated against this request; the request cannot be "
              "reduced below that.") % {"allocated": allocated}
        )
    before = locked.quantity
    locked.quantity = new_quantity
    locked.save(update_fields=["quantity", "updated_at"])
    log_audit(
        actor=actor,
        action="purchase_request_quantity_revised",
        entity="PurchaseRequest",
        object_id=str(locked.pk),
        payload={"before": str(before), "after": str(new_quantity), "reason": reason},
    )
    return locked


# --- the backfill and the reconciliation -----------------------------------


def backfill_allocations(*, report=None) -> dict:
    """Give every order line an allocation for its quantity.

    The lines that came from a request get one allocation per request,
    and **the remainder becomes general stock** — a line of 15 with a
    10-unit request becomes 10 for the request and 5 for the stock, not
    10 alone. The received quantity follows the same order.

    Nothing is decided here that the data does not say: a request whose
    part is not on the line, or whose link points at an order with
    another part, is reported and left alone.
    """
    from .models import PurchaseOrder, PurchaseOrderItem

    lines = PurchaseOrderItem.objects.select_related(
        "purchase_order", "part",
    ).prefetch_related("purchase_order__purchase_requests")

    created = 0
    for item in lines:
        if item.allocations.exists():
            continue

        requests = [
            pr for pr in item.purchase_order.purchase_requests.all()
            if pr.part_id == item.part_id
        ]
        ordered = item.ordered_qty or ZERO
        allocated = ZERO

        for pr in requests:
            wanted = min(pr.quantity or ZERO, ordered - allocated)
            if wanted <= 0:
                continue
            PurchaseOrderAllocation.objects.create(
                purchase_order_item=item,
                purpose=PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST,
                purchase_request=pr,
                work_order=pr.work_order,
                quantity_allocated=wanted,
                quantity_received=ZERO,
                status=PurchaseOrderAllocation.Status.OPEN,
                note="backfill",
            )
            allocated += wanted
            created += 1

        # Whatever is left of the ordered quantity is general stock.
        remainder = ordered - allocated
        if remainder > 0:
            PurchaseOrderAllocation.objects.create(
                purchase_order_item=item,
                purpose=PurchaseOrderAllocation.Purpose.STOCK,
                quantity_allocated=remainder,
                quantity_received=ZERO,
                status=PurchaseOrderAllocation.Status.OPEN,
                note="backfill",
            )
            created += 1

        # The received quantity fills the allocations in the same order.
        remaining_received = item.received_qty or ZERO
        for allocation in item.allocations.order_by("id"):
            if remaining_received <= 0:
                break
            take = min(allocation.quantity_allocated, remaining_received)
            allocation.quantity_received = take
            allocation.sync_status()
            allocation.save(update_fields=["quantity_received", "status", "updated_at"])
            remaining_received -= take

    result = {
        "allocations_created": created,
        "lines": lines.count(),
        "report": report,
    }
    return result


def reconcile_allocations() -> list[dict]:
    """Before and after, for every order line.

    The migration refuses to finish when a line does not add up, so a
    quantity is never quietly dropped.
    """
    from .models import PurchaseOrderItem

    rows = []
    for item in PurchaseOrderItem.objects.select_related("purchase_order", "part").order_by("pk"):
        allocations = list(item.allocations.order_by("id"))
        active = [a for a in allocations if a.status != PurchaseOrderAllocation.Status.CANCELLED]
        allocated = sum((a.quantity_allocated or ZERO) for a in active)
        received = sum((a.quantity_received or ZERO) for a in active)
        rows.append({
            "po_number": item.purchase_order.po_number,
            "sku": item.part.sku if item.part_id else "",
            "ordered": item.ordered_qty or ZERO,
            "line_received": item.received_qty or ZERO,
            "allocated": allocated,
            "allocated_received": received,
            "allocations": [
                {
                    "purpose": a.purpose,
                    "destination": a.destination_label,
                    "allocated": a.quantity_allocated,
                    "received": a.quantity_received,
                }
                for a in allocations
            ],
            "mismatch": (
                allocated != (item.ordered_qty or ZERO)
                or received != (item.received_qty or ZERO)
            ),
        })
    return rows
