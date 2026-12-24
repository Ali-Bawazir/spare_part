"""The procurement flow, in one place.

The steps a purchase passes through:

    request -> approval -> order -> receiving -> invoice -> cost

The module builds the state of each step from the records that already
exist. It never invents a step the app does not have:

* **request** - the Purchase Request exists.
* **approval** - the app has no approval action on a request. The step
  therefore reports what is actually recorded: the request is waiting
  for the procurement officer, or an officer has handled it, or nothing
  is recorded. Creating a request is *not* an approval and is never
  shown as one.
* **order** - the Purchase Order the request was converted into. A
  request whose status says it was converted but which carries no link
  is reported as a broken link, not smoothed over.
* **receiving** - what has been received against the order.
* **invoice** - the supplier's invoice for the order.
* **cost** - what the receipt booked against the work order.

Payment is not a step: the app keeps no payment records.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from procurement.models import PurchaseOrder, PurchaseRequest

# Step states the strip understands.
DONE = "done"          # the step happened and is complete
CURRENT = "current"    # the step is where the record is now
WAITING = "waiting"    # the step is expected but has not happened
MISSING = "missing"    # the record says it happened, but the link is gone
NONE = "none"          # nothing is recorded for this step

FLOW_STEPS = ("request", "approval", "order", "receiving", "invoice", "cost")

# Lazy, so the label follows the language of the request and not the
# language of whoever imported the module first.
STEP_LABELS = {
    "request": gettext_lazy("Request"),
    "approval": gettext_lazy("Approval"),
    "order": gettext_lazy("Order"),
    "receiving": gettext_lazy("Receiving"),
    "invoice": gettext_lazy("Invoice"),
    "cost": gettext_lazy("Cost"),
}


def _money(value: Decimal) -> str:
    value = value or Decimal("0")
    return f"{value:,.2f}"


def orders_of_request(pr: PurchaseRequest) -> list[PurchaseOrder]:
    """The orders a request was allocated on.

    A request can be fulfilled by several orders, and an order can serve
    several requests — the allocations say which is which.
    """
    orders: list[PurchaseOrder] = []
    try:
        allocations = pr.po_allocations.select_related(
            "purchase_order_item__purchase_order",
        )
    except Exception:
        allocations = []
    for allocation in allocations:
        if allocation.status == "cancelled":
            continue
        po = allocation.purchase_order_item.purchase_order
        if po is not None and all(existing.pk != po.pk for existing in orders):
            orders.append(po)
    return orders


def _po_of(pr: PurchaseRequest) -> Optional[PurchaseOrder]:
    """The first order a request points at, loaded with its lines."""
    orders = orders_of_request(pr)
    if not orders:
        return None
    po = orders[0]
    # The list views prefetch the relation; a single object may not have
    # its lines cached, and touching .items there would be a query per
    # step.
    if not hasattr(po, "_prefetched_objects_cache"):
        po = PurchaseOrder.objects.prefetch_related("items").filter(pk=po.pk).first() or po
    return po


def _step(key: str, state: str, detail: str = "", url: str = "") -> dict:
    return {
        "key": key,
        "label": STEP_LABELS[key],
        "state": state,
        "detail": detail,
        "url": url,
    }


def flow_for_pr(pr: PurchaseRequest) -> list[dict]:
    """The state of every step, seen from the request."""
    steps = []

    # 1. The request itself — what it asks for, line by line.
    request_lines = list(pr.lines.select_related("part").all())
    if len(request_lines) == 1:
        request_label = "%(sku)s × %(qty)s" % {
            "sku": request_lines[0].part.sku if request_lines[0].part_id else "—",
            "qty": request_lines[0].quantity,
        }
    else:
        request_label = ", ".join(
            "%(sku)s × %(qty)s" % {
                "sku": line.part.sku if line.part_id else "—",
                "qty": line.quantity,
            }
            for line in request_lines
        )
    steps.append(_step(
        "request", DONE,
        "%(number)s · %(items)s" % {
            "number": pr.number or "#%d" % pr.pk,
            "items": request_label,
        },
        reverse("pr_detail", kwargs={"pk": pr.pk}),
    ))

    # 2. Approval — only what is actually recorded. The officer's update
    #    does not move the status, so handled_by is the real signal that
    #    the request was picked up; a request nobody touched is waiting
    #    for the officer.
    if pr.handled_by_id:
        steps.append(_step(
            "approval", DONE,
            _("handled by %(name)s") % {"name": pr.handled_by.get_full_name() or pr.handled_by.username},
            reverse("purchase_officer", kwargs={"pk": pr.pk}),
        ))
    elif pr.status == PurchaseRequest.Status.PENDING:
        steps.append(_step("approval", WAITING, _("waiting for the procurement officer")))
    else:
        steps.append(_step("approval", NONE, _("not recorded")))

    # 3. The order (or orders).
    orders = orders_of_request(pr)
    po = orders[0] if orders else None
    if len(orders) > 1:
        steps.append(_step(
            "order", DONE,
            ", ".join(o.po_number for o in orders),
            reverse("purchase_order_detail", kwargs={"pk": orders[0].pk}),
        ))
    elif po is not None:
        steps.append(_step(
            "order", DONE,
            "%(po)s · %(supplier)s" % {
                "po": po.po_number,
                "supplier": po.supplier.name if po.supplier_id else "—",
            },
            reverse("purchase_order_detail", kwargs={"pk": po.pk}),
        ))
    elif pr.status in (
        PurchaseRequest.Status.CONVERTED_TO_PO,
        PurchaseRequest.Status.PARTIALLY_FULFILLED,
        PurchaseRequest.Status.FULFILLED,
    ):
        # The status says the request was ordered, but the link is gone.
        steps.append(_step(
            "order", MISSING,
            _("status says converted, but the order link is missing"),
        ))
    else:
        steps.append(_step(
            "order", WAITING, _("no order yet"),
            reverse("purchase_order_create_from_pr", kwargs={"pr_pk": pr.pk}),
        ))

    # 4. Receiving.
    if po is not None:
        received = sum((i.received_qty or Decimal("0")) for i in po.items.all())
        ordered = sum((i.ordered_qty or Decimal("0")) for i in po.items.all())
        if received:
            state = DONE if received >= ordered else CURRENT
            detail = "%(received)s of %(ordered)s" % {
                "received": received, "ordered": ordered,
            }
        elif po.status in (PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.SENT):
            state = WAITING
            detail = _("nothing received yet")
        else:
            state = NONE
            detail = _("no receipt recorded")
        steps.append(_step(
            "receiving", state, detail,
            reverse("purchase_order_receive", kwargs={"pk": po.pk}),
        ))

        # 5. Supplier invoice.
        if po.supplier_invoice_number:
            steps.append(_step(
                "invoice", DONE,
                "%(no)s · %(total)s" % {
                    "no": po.supplier_invoice_number,
                    "total": _money(po.supplier_invoice_total or Decimal("0")),
                },
                reverse("purchase_order_detail", kwargs={"pk": po.pk}),
            ))
        else:
            steps.append(_step(
                "invoice", WAITING, _("not recorded"),
                reverse("purchase_order_detail", kwargs={"pk": po.pk}),
            ))

        # 6. Cost booked against the work order. The work order is the
        #    one the request's lines are for.
        _wo = None
        for _line in pr.lines.select_related("work_order").all():
            if _line.work_order_id:
                _wo = _line.work_order
                break
        if _wo is not None:
            steps.append(_step(
                "cost", DONE if received else WAITING,
                _("%(value)s booked to %(wo)s") % {
                    "value": _money(po.total_received_value),
                    "wo": "WO-%s" % _wo.number,
                },
                reverse("work_order_detail", kwargs={"pk": _wo.pk}),
            ))
        else:
            steps.append(_step(
                "cost", NONE, _("no work order to book against"),
            ))
    else:
        steps.append(_step("receiving", WAITING, _("no order yet")))
        steps.append(_step("invoice", WAITING, _("no order yet")))
        steps.append(_step("cost", WAITING, _("no order yet")))

    return steps


def flow_for_po(po: PurchaseOrder) -> list[dict]:
    """The state of every step, seen from the order."""
    prs = list(po.linked_requests)
    ordered = sum((i.ordered_qty or Decimal("0")) for i in po.items.all())
    received = sum((i.received_qty or Decimal("0")) for i in po.items.all())

    steps = []

    if prs:
        first = prs[0]
        steps.append(_step(
            "request", DONE,
            "%(count)s request(s) · %(sku)s" % {
                "count": len(prs),
                "sku": first.part.sku if first.part_id else "—",
            },
            reverse("pr_detail", kwargs={"pk": first.pk}),
        ))
    else:
        steps.append(_step(
            "request", NONE, _("no request linked"),
            reverse("purchase_order_list"),
        ))

    if prs and any(p.handled_by_id for p in prs):
        who = next(p.handled_by for p in prs if p.handled_by_id)
        steps.append(_step(
            "approval", DONE,
            _("handled by %(name)s") % {"name": who.get_full_name() or who.username},
        ))
    elif prs and any(p.status == PurchaseRequest.Status.PENDING for p in prs):
        steps.append(_step("approval", WAITING, _("waiting for the procurement officer")))
    else:
        steps.append(_step("approval", NONE, _("not recorded")))

    steps.append(_step(
        "order", DONE,
        "%(po)s · %(supplier)s" % {
            "po": po.po_number,
            "supplier": po.supplier.name if po.supplier_id else "—",
        },
        reverse("purchase_order_detail", kwargs={"pk": po.pk}),
    ))

    if received:
        state = DONE if received >= ordered else CURRENT
        detail = "%(received)s of %(ordered)s" % {"received": received, "ordered": ordered}
    elif po.status in (PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.SENT):
        state = WAITING
        detail = _("nothing received yet")
    else:
        state = NONE
        detail = _("no receipt recorded")
    steps.append(_step(
        "receiving", state, detail,
        reverse("purchase_order_receive", kwargs={"pk": po.pk}),
    ))

    if po.supplier_invoice_number:
        steps.append(_step(
            "invoice", DONE,
            "%(no)s · %(total)s" % {
                "no": po.supplier_invoice_number,
                "total": _money(po.supplier_invoice_total or Decimal("0")),
            },
        ))
    else:
        steps.append(_step("invoice", WAITING, _("not recorded")))

    wo = None
    for p in prs:
        if p.work_order_id:
            wo = p.work_order
            break
    if wo is not None:
        steps.append(_step(
            "cost", DONE if received else WAITING,
            _("%(value)s booked to %(wo)s") % {
                "value": _money(po.total_received_value),
                "wo": "WO-%s" % wo.number,
            },
            reverse("work_order_detail", kwargs={"pk": wo.pk}),
        ))
    else:
        steps.append(_step("cost", NONE, _("no work order to book against")))

    return steps


STAGE_LABELS = {
    "request": gettext_lazy("Request"),
    "approval": gettext_lazy("Approval"),
    "order": gettext_lazy("Order"),
    "receiving": gettext_lazy("Receiving"),
    "invoice": gettext_lazy("Invoice"),
    "cost": gettext_lazy("Cost"),
}


def stage_label(key: str) -> str:
    return STAGE_LABELS.get(key, key)


def stage_of_pr(pr: PurchaseRequest) -> str:
    """The step a request is at, for the list column.

    The next step that has something to happen. A request waiting for
    the procurement officer is reported at the step that follows it:
    the app has no approval action, so "waiting for the officer" is not
    something the reader can move forward.
    """
    for step in flow_for_pr(pr):
        if step["key"] == "request":
            continue
        if step["key"] == "approval":
            # The app has no approval action, so this step is never the
            # one a reader can move forward.
            continue
        if step["state"] in (MISSING, CURRENT, WAITING, NONE):
            return step["key"]
    # Nothing outstanding: it is at the last step it reached.
    return "cost"


def summary_for_requests(requests) -> dict:
    """Counts for the strip above the request list."""
    summary = {
        "pending": 0, "awaiting_order": 0, "awaiting_receipt": 0,
        "invoiced": 0, "cost_booked": Decimal("0"),
    }
    for pr in requests:
        po = _po_of(pr)
        if pr.status == PurchaseRequest.Status.PENDING:
            summary["pending"] += 1
        if po is None:
            summary["awaiting_order"] += 1
            continue
        received = sum((i.received_qty or Decimal("0")) for i in po.items.all())
        if not received and po.status in (
            PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.SENT,
        ):
            summary["awaiting_receipt"] += 1
        if po.supplier_invoice_number:
            summary["invoiced"] += 1
        summary["cost_booked"] += po.total_received_value
    return summary


def summary_for_orders(orders) -> dict:
    """Counts for the strip above the order list."""
    summary = {
        "draft": 0, "sent": 0, "receiving": 0, "invoiced": 0,
        "ordered_value": Decimal("0"), "received_value": Decimal("0"),
    }
    for po in orders:
        if po.status == PurchaseOrder.Status.DRAFT:
            summary["draft"] += 1
        elif po.status == PurchaseOrder.Status.SENT:
            summary["sent"] += 1
        received = sum((i.received_qty or Decimal("0")) for i in po.items.all())
        if received and received < sum((i.ordered_qty or Decimal("0")) for i in po.items.all()):
            summary["receiving"] += 1
        if po.supplier_invoice_number:
            summary["invoiced"] += 1
        summary["ordered_value"] += po.total_ordered_value
        summary["received_value"] += po.total_received_value
    return summary
