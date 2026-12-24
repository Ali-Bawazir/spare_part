"""Receiving against allocations, and what it charges.

The receipt is recorded against each destination, so:

* the line's received quantity is the sum of its allocations' receipts;
* a work order is charged only for what was received *for it*;
* the general-stock part of an order is charged to nobody and is never
  issued to a work order;
* only the quantity that was received **and** allocated to a work order
  is issued to it — never more, and never twice.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, PartIssueLine, SparePart, StockMovement
from maintenance.models import Machine, Site, WorkOrder
from procurement.models import (
    PurchaseOrder,
    PurchaseOrderAllocation,
    PurchaseOrderItem,
    PurchaseRequest,
    Supplier,
)
from procurement.factories import make_request


class AllocationReceiptTests(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.procurement = User.objects.create_user(
            username="recv_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.manager = User.objects.create_user(
            username="recv_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.supplier = Supplier.objects.create(name="Receipt Supplier")
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-R")
        self.part = SparePart.objects.create(
            sku="RCV-1", name="Receipt Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )
        self.po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("10"),
            negotiated_unit_price=Decimal("10"),
        )
        self.work_order = WorkOrder.objects.create(
            machine=self.machine, created_by=self.manager, number=501,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )
        self.pr = make_request(
            part=self.part, work_order=self.work_order, quantity=Decimal("6"),
            created_by=self.manager, status=PurchaseRequest.Status.CONVERTED_TO_PO,
        )
        # The cost record of the work order (it carries the procurement
        # cost, which is computed from the allocations).
        from maintenance.models import WorkOrderCost

        WorkOrderCost.objects.create(work_order=self.work_order)
        # Six for the work order, four for the stock.
        self.to_wo = PurchaseOrderAllocation.objects.create(
            purchase_order_item=self.item,
            purpose=PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST,
            purchase_request=self.pr, work_order=self.work_order,
            quantity_allocated=Decimal("6"),
        )
        self.to_stock = PurchaseOrderAllocation.objects.create(
            purchase_order_item=self.item,
            purpose=PurchaseOrderAllocation.Purpose.STOCK,
            quantity_allocated=Decimal("4"),
        )
        self.url = reverse("purchase_order_receive", kwargs={"pk": self.po.pk})

    def _receive(self, token="token-1", price="10", **quantities):
        self.client.force_login(self.procurement)
        payload = {
            "supplier_invoice_ref": "",
            "receive_token": token,
            # The supplier's invoiced price. The procurement cost follows
            # the *actual* price, as it always has.
            f"actual_unit_price_{self.item.pk}": price,
        }
        payload.update(quantities)
        return self.client.post(self.url, payload)

    # --- the receipt ------------------------------------------------------

    def test_a_receipt_is_recorded_against_each_destination(self):
        response = self._receive(
            **{f"good_qty_{self.to_wo.pk}": "6", f"good_qty_{self.to_stock.pk}": "4"},
        )
        self.assertEqual(response.status_code, 302)
        self.to_wo.refresh_from_db()
        self.to_stock.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("6"))
        self.assertEqual(self.to_stock.quantity_received, Decimal("4"))
        # The line's received quantity is the sum of its allocations'.
        self.assertEqual(self.item.received_qty, Decimal("10"))

    def test_the_stock_receives_everything_that_arrived(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "6", f"good_qty_{self.to_stock.pk}": "4"})
        inventory = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inventory.quantity_available, Decimal("10"))

    def test_a_partial_receipt_then_the_rest(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "2"})
        self.to_wo.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("2"))
        self.assertEqual(self.item.received_qty, Decimal("2"))
        # The rest arrives later, on its own form (a new token).
        self._receive(token="token-2", **{f"good_qty_{self.to_wo.pk}": "4"})
        self.to_wo.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("6"))
        self.assertEqual(self.item.received_qty, Decimal("6"))

    def test_the_request_is_fulfilled_by_what_arrived_for_it(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "6"})
        self.pr.refresh_from_db()
        self.assertEqual(self.pr.status, PurchaseRequest.Status.FULFILLED)

    def test_a_partial_receipt_leaves_the_request_partly_fulfilled(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "2"})
        self.pr.refresh_from_db()
        self.assertEqual(self.pr.status, PurchaseRequest.Status.PARTIALLY_FULFILLED)

    def test_the_same_token_twice_receives_once(self):
        self.client.force_login(self.procurement)
        payload = {
            f"good_qty_{self.to_wo.pk}": "6",
            "supplier_invoice_ref": "",
            "receive_token": "the-same-token",
        }
        self.client.post(self.url, payload)
        self.client.post(self.url, payload)
        self.to_wo.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("6"))
        movements = StockMovement.objects.filter(
            part=self.part, movement_type=StockMovement.MovementType.STOCK_IN,
        )
        self.assertEqual(movements.count(), 1)

    # --- the cost ----------------------------------------------------------

    def test_the_work_order_is_charged_only_for_what_arrived_for_it(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "6", f"good_qty_{self.to_stock.pk}": "4"})
        self.work_order.refresh_from_db()
        cost = self.work_order.cost_record
        self.assertIsNotNone(cost)
        # Six units at 10 — the four for the stock are charged to nobody.
        self.assertEqual(cost.procurement_cost, Decimal("60.00"))

    def test_the_procurement_cost_follows_the_actual_price(self):
        """The existing behaviour: the procurement cost is what the
        supplier invoiced, so a line without an actual price counts as
        nothing until the invoice is recorded."""
        self._receive(price="", **{f"good_qty_{self.to_wo.pk}": "6"})
        self.work_order.refresh_from_db()
        cost = self.work_order.cost_record
        self.assertEqual(cost.procurement_cost, Decimal("0.00"))
        # The material cost — what was issued — is not affected.
        self.assertEqual(cost.material_cost, Decimal("0.00"))

    def test_the_general_stock_is_charged_to_nobody(self):
        self._receive(**{f"good_qty_{self.to_stock.pk}": "4"})
        self.work_order.refresh_from_db()
        cost = self.work_order.cost_record
        self.assertIsNotNone(cost)
        self.assertEqual(cost.procurement_cost, Decimal("0.00"))


class AllocationAutoIssueTests(TestCase):
    """Only what was received *and* allocated to a work order is issued."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.procurement = User.objects.create_user(
            username="auto_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.manager = User.objects.create_user(
            username="auto_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.tech = User.objects.create_user(
            username="auto_tech", password="pass1234", role=User.Role.TECHNICIAN,
        )
        self.supplier = Supplier.objects.create(name="Auto Supplier")
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-A")
        self.part = SparePart.objects.create(
            sku="AUTO-1", name="Auto Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )
        self.po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("10"),
            negotiated_unit_price=Decimal("10"),
        )
        self.work_order = WorkOrder.objects.create(
            machine=self.machine, created_by=self.manager, number=601,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )
        from maintenance.models import WorkOrderCost

        WorkOrderCost.objects.create(work_order=self.work_order)
        self.line = PartIssueLine.objects.create(
            work_order=self.work_order, part=self.part,
            quantity=Decimal("10"), unit_cost=Decimal("10"),
            status=PartIssueLine.Status.APPROVED,
            requested_by=self.tech, issued_by=self.tech,
            requested_qty=Decimal("10"), approved_qty=Decimal("10"),
        )
        self.to_wo = PurchaseOrderAllocation.objects.create(
            purchase_order_item=self.item,
            purpose=PurchaseOrderAllocation.Purpose.WORK_ORDER,
            work_order=self.work_order,
            quantity_allocated=Decimal("6"),
        )
        self.to_stock = PurchaseOrderAllocation.objects.create(
            purchase_order_item=self.item,
            purpose=PurchaseOrderAllocation.Purpose.STOCK,
            quantity_allocated=Decimal("4"),
        )
        self.url = reverse("purchase_order_receive", kwargs={"pk": self.po.pk})

    def _receive(self, token="token-1", price="10", **quantities):
        self.client.force_login(self.procurement)
        payload = {
            "supplier_invoice_ref": "",
            "receive_token": token,
            f"actual_unit_price_{self.item.pk}": price,
        }
        payload.update(quantities)
        return self.client.post(self.url, payload)

    def test_only_the_allocated_quantity_is_issued_to_the_work_order(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "6", f"good_qty_{self.to_stock.pk}": "4"})
        self.line.refresh_from_db()
        self.to_wo.refresh_from_db()
        # Six for the work order — the four for the stock stay in the
        # warehouse.
        self.assertEqual(self.line.issued_qty, Decimal("6"))
        self.assertEqual(self.to_wo.quantity_issued, Decimal("6"))
        inventory = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inventory.quantity_available, Decimal("4"))

    def test_the_general_stock_is_never_issued(self):
        self._receive(**{f"good_qty_{self.to_stock.pk}": "4"})
        self.line.refresh_from_db()
        self.to_stock.refresh_from_db()
        self.assertEqual(self.line.issued_qty, Decimal("0"))
        self.assertEqual(self.to_stock.quantity_issued, Decimal("0"))
        inventory = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inventory.quantity_available, Decimal("4"))

    def test_a_second_receipt_does_not_issue_the_same_units_again(self):
        self._receive(**{f"good_qty_{self.to_wo.pk}": "6"})
        self.line.refresh_from_db()
        self.assertEqual(self.line.issued_qty, Decimal("6"))
        # Nothing more arrives, so nothing more may be issued.
        self._receive(**{f"good_qty_{self.to_wo.pk}": "0"})
        self.line.refresh_from_db()
        self.assertEqual(self.line.issued_qty, Decimal("6"))

    def test_the_material_cost_still_follows_the_issue(self):
        """Consumption is what the ledger posts: the issue line, not the
        allocation."""
        self._receive(**{f"good_qty_{self.to_wo.pk}": "6"})
        self.work_order.refresh_from_db()
        cost = self.work_order.cost_record
        self.assertIsNotNone(cost)
        self.assertEqual(cost.material_cost, Decimal("60.00"))
        self.assertEqual(cost.procurement_cost, Decimal("60.00"))
