"""Test helpers for building purchase requests.

A request is a document with lines: most requests are about one part, so
the helper creates the request and its one line. A test that needs more
than one part creates the lines itself.

    from procurement.factories import make_request

    pr = make_request(part=part, quantity=Decimal("5"), created_by=manager)
"""
from decimal import Decimal

from procurement.models import PurchaseRequest, PurchaseRequestLine


def make_request(
    *,
    part,
    quantity=Decimal("1"),
    created_by=None,
    status=PurchaseRequest.Status.PENDING,
    work_order=None,
    machine=None,
    component=None,
    unit_price=None,
    source_shortage_report=None,
    **kwargs,
):
    """A purchase request with one line."""
    pr = PurchaseRequest.objects.create(
        created_by=created_by,
        **kwargs,
    )
    PurchaseRequestLine.objects.create(
        purchase_request=pr,
        part=part,
        quantity=quantity,
        work_order=work_order,
        machine=machine,
        component=component,
        unit_price=unit_price,
        source_shortage_report=source_shortage_report,
    )
    # The status is what the caller asked for; the app derives it from
    # the allocations as they change.
    pr.status = status
    pr.save(update_fields=["status"])
    return pr


def make_line(*, request, part, quantity=Decimal("1"), **kwargs):
    """One more line on an existing request."""
    return PurchaseRequestLine.objects.create(
        purchase_request=request,
        part=part,
        quantity=quantity,
        **kwargs,
    )


def link_request_to_order(*, pr, po, quantity=None, actor=None, note="linked in a test"):
    """Link a request to an order the way the app does: with an allocation.

    The link used to be a column on the request. It is an allocation now,
    because a request may be answered by several orders.
    """
    from procurement.allocation import allocate
    from procurement.models import PurchaseOrderItem

    line = pr.lines.first()
    item = po.items.filter(part=line.part).first()
    if item is None:
        # The order does not carry the part yet: put it on the order,
        # the way creating an order from a request does.
        item = PurchaseOrderItem.objects.create(
            purchase_order=po,
            part=line.part,
            ordered_qty=quantity if quantity is not None else line.quantity,
            negotiated_unit_price=line.unit_price or Decimal("0"),
        )
    return allocate(
        item=item,
        quantity=quantity if quantity is not None else line.quantity,
        purchase_request=pr,
        purchase_request_line=line,
        work_order=line.work_order,
        actor=actor,
        note=note,
    )
