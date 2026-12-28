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
    PurchaseRequestLine,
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


def allocated_for_line(line) -> Decimal:
    """How much of a request line's quantity is allocated across all orders.

    A line may be answered by several purchase orders — one order for
    part of it, another for the rest — so this is the sum over every
    allocation that names the line.
    """
    return sum(
        (a.quantity_allocated or ZERO)
        for a in line.po_allocations.exclude(
            status=PurchaseOrderAllocation.Status.CANCELLED
        )
    )


def allocated_for_request(pr) -> Decimal:
    """How much of a request's quantity is allocated across all orders."""
    return sum(
        (line.quantity_ordered for line in pr.lines.all()), ZERO
    )


def _line_remaining(item) -> Decimal:
    """How much of an order line is still free to allocate."""
    return max(ZERO, (item.ordered_qty or ZERO) - allocated_total(item))


def _request_remaining(line) -> Decimal:
    """How much of a request line's demand is not committed to an order yet.

    A line may be answered by several orders, so this is the demand less
    everything allocated against it across all of them.
    """
    return max(ZERO, (line.quantity or ZERO) - allocated_for_line(line))


# --- writing ---------------------------------------------------------------


@transaction.atomic
def allocate(
    *,
    item: PurchaseOrderItem,
    quantity: Decimal,
    work_order=None,
    purchase_request=None,
    purchase_request_line=None,
    actor=None,
    note: str = "",
    purpose: str | None = None,
) -> PurchaseOrderAllocation:
    """Allocate part of an order line's quantity to a destination.

    The quantity may not exceed what the order line has left, nor what
    the request line asked for. A request line allocated beyond its own
    demand has to be revised first — an explicit, audited act.

    Ordering MORE than the demand is not a mistake: the surplus is
    allocated to general stock (or to a work order the officer names), so
    the extra quantity has a home of its own rather than inflating what
    the request is owed.
    """
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise AllocationError(_("The allocated quantity must be more than zero."))

    # Lock the line and, when the destination is a request line, that
    # line too. "of=('self',)" matters: a lock that reaches a nullable
    # side of an outer join is refused by PostgreSQL.
    locked_item = PurchaseOrderItem.objects.select_for_update(of=("self",)).get(pk=item.pk)

    if purchase_request_line is not None and purchase_request is None:
        purchase_request = purchase_request_line.purchase_request

    if purchase_request_line is None and purchase_request is not None:
        # The caller named a request but not a line. When the request has
        # one line, that line is the only thing it could have meant.
        # Several lines, though, and the caller must say which one.
        lines = list(purchase_request.lines.all())
        if len(lines) == 1:
            purchase_request_line = lines[0]
        elif len(lines) > 1:
            raise AllocationError(
                _("That request has several lines: name the line you mean.")
            )

    if purpose is None:
        # A request comes first: it names the work order it belongs to,
        # so an allocation that names both is a request allocation.
        if purchase_request_line is not None or purchase_request is not None:
            purpose = PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST
        elif work_order is not None:
            purpose = PurchaseOrderAllocation.Purpose.WORK_ORDER
        else:
            purpose = PurchaseOrderAllocation.Purpose.STOCK

    if purpose == PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST:
        if purchase_request_line is None:
            raise AllocationError(
                _("An allocation for a request must name the line of the request.")
            )
        locked_line = PurchaseRequestLine.objects.select_for_update().get(
            pk=purchase_request_line.pk
        )
        remaining = _request_remaining(locked_line)
        if quantity > remaining:
            raise AllocationError(
                _("That would allocate %(qty)s against request #%(pk)s, which asked for "
                  "%(asked)s (%(left)s is still free). Revise the request first.") % {
                    "qty": quantity, "pk": locked_line.purchase_request_id,
                    "asked": locked_line.quantity, "left": remaining,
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
        purchase_request_line=purchase_request_line,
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
            "purchase_request_line": (
                purchase_request_line.pk if purchase_request_line is not None else None
            ),
            "quantity": str(quantity),
        },
    )
    if purchase_request_line is not None:
        _sync_line_and_request_status(purchase_request_line)
    return allocation


def _sync_line_and_request_status(line) -> None:
    """Keep a request line and its request in step with the allocations.

    The line says how far it has got — ordered, partly received, received
    — and the request says how far its lines have got. Committing a
    promise and receiving the goods are different things, and neither is
    confused with the other.
    """
    line.sync_status()
    line.purchase_request.sync_status()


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
    if locked.purchase_request_line_id:
        locked_line = PurchaseRequestLine.objects.select_for_update().get(
            pk=locked.purchase_request_line_id
        )
        others_for_line = sum(
            (a.quantity_allocated or ZERO)
            for a in locked_line.po_allocations.exclude(pk=locked.pk)
            .exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
        )
        if others_for_line + new_quantity > (locked_line.quantity or ZERO):
            raise AllocationError(
                _("That would allocate more than request #%(pk)s asked for.") % {
                    "pk": locked_line.purchase_request_id,
                }
            )

    before = locked.quantity_allocated
    locked.quantity_allocated = new_quantity
    locked.sync_status()
    locked.save(update_fields=["quantity_allocated", "status", "updated_at"])
    # The line the allocation answers says how far it has got, and that
    # just changed.
    if locked.purchase_request_line_id:
        _sync_line_and_request_status(locked.purchase_request_line)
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
    if work_order is None and locked.purchase_request_line_id:
        work_order = locked.purchase_request_line.work_order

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
    if locked.purchase_request_line_id:
        _sync_line_and_request_status(locked.purchase_request_line)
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
def release_unreceived(*, purchase_order, actor=None, reason: str = "") -> list:
    """Give back the quantity an order will not deliver.

    When an order is closed short, the part of it that never arrived
    will not arrive. The promise is released so the demand is visible
    again — and the rows stay, because the history is not rewritten.

    What has already arrived is never touched: only the outstanding part
    moves. An allocation with nothing against it is cancelled outright;
    one with some of it has its promise reduced to what arrived.

    Neither the receipts nor the issues are touched, and neither is the
    cost ledger.
    """
    released = []
    allocations = PurchaseOrderAllocation.objects.select_for_update(
        of=("self",)
    ).filter(
        purchase_order_item__purchase_order=purchase_order,
    ).exclude(status=PurchaseOrderAllocation.Status.CANCELLED)

    for allocation in allocations:
        received = allocation.quantity_received or ZERO
        if allocation.quantity_allocated <= received:
            # Nothing outstanding — the promise is already what arrived.
            continue
        if received <= 0:
            allocation.status = PurchaseOrderAllocation.Status.CANCELLED
            allocation.save(update_fields=["status", "updated_at"])
            released.append(allocation)
            log_audit(
                actor=actor,
                action="po_allocation_released",
                entity="PurchaseOrderAllocation",
                object_id=str(allocation.pk),
                payload={
                    "po_number": purchase_order.po_number,
                    "quantity": str(allocation.quantity_allocated),
                    "reason": reason,
                },
            )
        else:
            before = allocation.quantity_allocated
            allocation.quantity_allocated = received
            allocation.sync_status()
            allocation.save(update_fields=[
                "quantity_allocated", "status", "updated_at",
            ])
            released.append(allocation)
            log_audit(
                actor=actor,
                action="po_allocation_reduced",
                entity="PurchaseOrderAllocation",
                object_id=str(allocation.pk),
                payload={
                    "po_number": purchase_order.po_number,
                    "before": str(before),
                    "after": str(received),
                    "reason": reason,
                },
            )
        if allocation.purchase_request_line_id:
            _sync_line_and_request_status(allocation.purchase_request_line)
    return released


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
    if locked.purchase_request_line_id:
        _sync_line_and_request_status(locked.purchase_request_line)
    return locked


@transaction.atomic
def revise_request_quantity(*, line, new_quantity: Decimal, actor=None, reason: str = "") -> PurchaseRequestLine:
    """Change how much a request line asks for.

    Raising a line above what is allocated against it is the only way to
    allocate beyond its original quantity, and it is recorded. It cannot
    go below what is already committed: that quantity belongs to an
    order, and only changing that order can release it.
    """
    new_quantity = Decimal(new_quantity)
    if new_quantity < 0:
        raise AllocationError(_("The requested quantity cannot be negative."))
    locked = PurchaseRequestLine.objects.select_for_update().get(pk=line.pk)
    allocated = allocated_for_line(locked)
    if new_quantity < allocated:
        raise AllocationError(
            _("%(allocated)s is already allocated against this line; it cannot be reduced "
              "below that.") % {"allocated": allocated}
        )
    before = locked.quantity
    locked.quantity = new_quantity
    locked.quantity_manually_edited = True
    locked.save(update_fields=[
        "quantity", "quantity_manually_edited", "updated_at",
    ])
    # The demand just changed, so the line's own state may have changed
    # with it: a demand raised above what is on an order is only partly
    # ordered now.
    locked.sync_status()
    locked.save(update_fields=["status", "updated_at"])
    log_audit(
        actor=actor,
        action="purchase_request_quantity_revised",
        entity="PurchaseRequestLine",
        object_id=str(locked.pk),
        payload={
            "purchase_request": locked.purchase_request_id,
            "before": str(before), "after": str(new_quantity), "reason": reason,
        },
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
    ).prefetch_related(
        "allocations__purchase_request_line",
    )

    created = 0
    for item in lines:
        if item.allocations.exists():
            continue

        # The request lines this order answers: the ones for the same
        # part that are allocated (or were) against this order.
        request_lines = [
            a.purchase_request_line
            for a in item.allocations.all()
            if a.purchase_request_line_id
            and a.purchase_request_line.part_id == item.part_id
        ]
        request_lines = [rl for rl in request_lines if rl is not None]
        # Lines that are linked to this order but have no allocation yet
        # (a request converted before the allocations existed).
        if not request_lines:
            for pr_line in PurchaseRequestLine.objects.filter(
                part_id=item.part_id,
                purchase_request__purchase_order=item.purchase_order,
            ).distinct():
                request_lines.append(pr_line)

        ordered = item.ordered_qty or ZERO
        allocated = ZERO

        for pr_line in request_lines:
            wanted = min(pr_line.quantity or ZERO, ordered - allocated)
            if wanted <= 0:
                continue
            PurchaseOrderAllocation.objects.create(
                purchase_order_item=item,
                purpose=PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST,
                purchase_request=pr_line.purchase_request,
                purchase_request_line=pr_line,
                work_order=pr_line.work_order,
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
