"""The procurement flow: request -> approval -> order -> receiving -> invoice -> cost.

The steps report what the records actually say. Two rules are tested
here because they are easy to get wrong:

* creating a request is not an approval — the approval step reports the
  handling state, never the creator;
* a request whose status says it was converted but which carries no
  order link is reported as a broken link, not smoothed over.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Site
from procurement.flow import (
    CURRENT,
    DONE,
    MISSING,
    NONE,
    WAITING,
    flow_for_po,
    flow_for_pr,
    stage_of_pr,
    summary_for_orders,
    summary_for_requests,
)
from procurement.models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier
from procurement.factories import link_request_to_order, make_request


class FlowTestCase(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.manager = User.objects.create_user(
            username="flow_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.officer = User.objects.create_user(
            username="flow_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="Flow Supplier")
        self.part = SparePart.objects.create(
            sku="FLOW-1", name="Flow Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )

    def _pr(self, **kwargs):
        defaults = {
            "part": self.part,
            "quantity": Decimal("5"),
            "created_by": self.manager,
        }
        defaults.update(kwargs)
        return make_request(**defaults)

    def _po(self, **kwargs):
        defaults = {
            "created_by": self.officer,
            "supplier": self.supplier,
            "status": PurchaseOrder.Status.DRAFT,
        }
        defaults.update(kwargs)
        return PurchaseOrder.objects.create(**defaults)


class RequestFlowTests(FlowTestCase):
    def test_a_fresh_request_is_at_the_approval_step(self):
        pr = self._pr()
        steps = {s["key"]: s for s in flow_for_pr(pr)}
        self.assertEqual(steps["request"]["state"], DONE)
        # Waiting for the procurement officer — not approved, and not
        # because the manager created it.
        self.assertEqual(steps["approval"]["state"], WAITING)
        self.assertEqual(steps["order"]["state"], WAITING)
        self.assertNotIn(self.manager.username, str(steps["approval"]["detail"]))

    def test_a_handled_request_reports_who_handled_it(self):
        pr = self._pr(handled_by=self.officer)
        steps = {s["key"]: s for s in flow_for_pr(pr)}
        self.assertEqual(steps["approval"]["state"], DONE)
        self.assertIn(self.officer.username, str(steps["approval"]["detail"]))

    def test_a_request_with_no_order_says_so(self):
        pr = self._pr()
        steps = {s["key"]: s for s in flow_for_pr(pr)}
        self.assertEqual(steps["order"]["state"], WAITING)
        self.assertIn("no order yet", str(steps["order"]["detail"]))

    def test_a_converted_request_without_a_link_is_reported_as_broken(self):
        """The historical row: status says converted, the link is gone."""
        pr = self._pr(status=PurchaseRequest.Status.CONVERTED_TO_PO)
        steps = {s["key"]: s for s in flow_for_pr(pr)}
        self.assertEqual(steps["order"]["state"], MISSING)
        self.assertIn("link is missing", str(steps["order"]["detail"]))

    def test_a_request_with_an_order_shows_the_order(self):
        pr = self._pr()
        po = self._po()
        link_request_to_order(pr=pr, po=po)
        pr.save(update_fields=["purchase_order"])
        steps = {s["key"]: s for s in flow_for_pr(pr)}
        self.assertEqual(steps["order"]["state"], DONE)
        self.assertIn(po.po_number, str(steps["order"]["detail"]))

    def test_the_stage_of_a_request(self):
        """A fresh request is waiting for an order, not for an approval:
        the app has no approval action to move it forward."""
        pr = self._pr()
        self.assertEqual(stage_of_pr(pr), "order")

    def test_the_stage_follows_the_order(self):
        pr = self._pr()
        po = self._po()
        link_request_to_order(pr=pr, po=po)
        pr.save(update_fields=["purchase_order"])
        self.assertEqual(stage_of_pr(pr), "receiving")

    def test_the_summary_counts_the_requests(self):
        self._pr()
        self._pr(status=PurchaseRequest.Status.CONVERTED_TO_PO)
        summary = summary_for_requests(list(PurchaseRequest.objects.all()))
        self.assertEqual(summary["pending"], 1)
        self.assertEqual(summary["awaiting_order"], 2)


class OrderFlowTests(FlowTestCase):
    def test_a_draft_order_has_nothing_received(self):
        po = self._po()
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("5"),
        )
        steps = {s["key"]: s for s in flow_for_po(po)}
        self.assertEqual(steps["receiving"]["state"], WAITING)
        self.assertEqual(steps["invoice"]["state"], WAITING)
        self.assertEqual(steps["cost"]["state"], NONE)

    def test_a_received_order_reports_the_receipt(self):
        po = self._po(status=PurchaseOrder.Status.PARTIAL_RECEIVED)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("5"),
            received_qty=Decimal("2"), negotiated_unit_price=Decimal("10"),
        )
        steps = {s["key"]: s for s in flow_for_po(po)}
        self.assertEqual(steps["receiving"]["state"], CURRENT)
        self.assertIn("2", str(steps["receiving"]["detail"]))

    def test_an_invoiced_order_reports_the_invoice(self):
        po = self._po(
            status=PurchaseOrder.Status.RECEIVED,
            supplier_invoice_number="INV-9", supplier_invoice_total=Decimal("50"),
        )
        steps = {s["key"]: s for s in flow_for_po(po)}
        self.assertEqual(steps["invoice"]["state"], DONE)
        self.assertIn("INV-9", str(steps["invoice"]["detail"]))

    def test_the_order_summary_counts_the_orders(self):
        po = self._po(status=PurchaseOrder.Status.DRAFT)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("5"),
            negotiated_unit_price=Decimal("10"),
        )
        summary = summary_for_orders([po])
        self.assertEqual(summary["draft"], 1)
        self.assertEqual(summary["ordered_value"], Decimal("50"))


class CrossLinkTests(FlowTestCase):
    """The two pages have to lead to each other."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def test_the_order_list_shows_the_request_it_came_from(self):
        pr = self._pr()
        po = self._po()
        link_request_to_order(pr=pr, po=po)
        pr.save(update_fields=["purchase_order"])
        response = self.client.get(reverse("purchase_order_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("pr_detail", kwargs={"pk": pr.pk}))
        self.assertEqual(list(response.context["pos"][0].linked_requests), [pr])

    def test_the_order_detail_lists_its_requests(self):
        pr = self._pr()
        po = self._po()
        link_request_to_order(pr=pr, po=po)
        pr.save(update_fields=["purchase_order"])
        response = self.client.get(reverse("purchase_order_detail", kwargs={"pk": po.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["linked_requests"], [pr])

    def test_the_request_list_shows_the_stage(self):
        self._pr()
        response = self.client.get(reverse("purchase_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["stages"]), 1)
        self.assertEqual(list(response.context["stages"].values()), ["Order"])

    def test_both_lists_carry_the_switcher(self):
        for name in ("purchase_list", "purchase_order_list"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "mms-tabs")

    def test_the_request_detail_carries_the_flow(self):
        pr = self._pr()
        response = self.client.get(reverse("pr_detail", kwargs={"pk": pr.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["flow_steps"]), 6)
