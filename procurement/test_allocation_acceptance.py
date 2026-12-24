"""The procurement acceptance checklist, one test at a time.

Every line of the checklist that can be proven without a browser
session, proved here:

1. one order, two work orders
2. one order, a work order and the stock
3. an order without a request (stock replenishment)
4. a partial receipt
5. several receipts, and no duplicate issue
6. a receipt beyond the allocation
7. the outstanding quantity moved to another destination
8. the received quantity moved by a transfer
9. the issued quantity reversed
10. a work order charged only for what was received for it
11. the request document carries its allocation history
12. the order document carries the destination breakdown
13. somebody without the right may not do any of it

The thirteenth item is here in the form the automated suite can prove:
the views refuse. What a browser session adds is the page itself — the
visual check of the order page, the receive page and the two documents
— which the QA account is still needed for.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import (
    Inventory,
    PartIssueLine,
    SparePart,
    StockMovement,
)
from maintenance.models import (
    CostTransaction,
    Machine,
    Site,
    WorkOrder,
)
from procurement.allocation import (
    AllocationError,
    apply_receipt,
    allocate,
    reverse_issued,
    transfer_received,
)
from procurement.models import (
    PurchaseOrder,
    PurchaseOrderAllocation,
    PurchaseOrderItem,
    PurchaseRequest,
    Supplier,
)
from procurement.factories import make_request


class AcceptanceTestCase(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.manager = User.objects.create_user(
            username="acc_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.procurement = User.objects.create_user(
            username="acc_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.warehouse = User.objects.create_user(
            username="acc_wh", password="pass1234", role=User.Role.TECHNICIAN,
        )
        self.operator = User.objects.create_user(
            username="acc_op", password="pass1234", role=User.Role.OPERATOR,
        )
        self.supplier = Supplier.objects.create(name="Acceptance Supplier")
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-ACC")
        self.part = SparePart.objects.create(
            sku="ACC-1", name="Acceptance Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )
        self.wo_a = self._work_order(801)
        self.wo_b = self._work_order(802)

    def _work_order(self, number):
        return WorkOrder.objects.create(
            machine=self.machine, created_by=self.manager, number=number,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )

    def _po(self, ordered=Decimal("10")):
        po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        item = PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=ordered,
            negotiated_unit_price=Decimal("10"),
        )
        return po, item

    def _receive(self, po, token="acceptance-token", **quantities):
        self.client.force_login(self.procurement)
        payload = {
            "supplier_invoice_ref": "",
            "receive_token": token,
            f"actual_unit_price_{po.items.first().pk}": "10",
        }
        payload.update(quantities)
        return self.client.post(
            reverse("purchase_order_receive", kwargs={"pk": po.pk}), payload,
        )


class AllocationShapeTests(AcceptanceTestCase):
    """1, 2 and 3: what an order may be for."""

    def test_one_order_two_work_orders(self):
        """A line split over two work orders."""
        po, item = self._po()
        allocate(item=item, quantity=Decimal("6"), work_order=self.wo_a, actor=self.manager)
        allocate(item=item, quantity=Decimal("4"), work_order=self.wo_b, actor=self.manager)
        allocations = item.allocations.order_by("id")
        self.assertEqual(len(allocations), 2)
        self.assertEqual(
            [a.work_order_id for a in allocations], [self.wo_a.pk, self.wo_b.pk],
        )
        self.assertEqual(
            sum(a.quantity_allocated for a in allocations), Decimal("10"),
        )

    def test_one_order_a_work_order_and_the_stock(self):
        """A line split over a work order and the general stock."""
        po, item = self._po()
        allocate(item=item, quantity=Decimal("6"), work_order=self.wo_a, actor=self.manager)
        allocate(item=item, quantity=Decimal("4"), actor=self.manager)
        purposes = sorted(a.purpose for a in item.allocations.all())
        self.assertEqual(
            purposes,
            ["stock", "work_order"],
            "the two destinations must be kept apart",
        )
        stock = item.allocations.get(purpose="stock")
        self.assertIsNone(stock.work_order_id)
        self.assertEqual(stock.quantity_allocated, Decimal("4"))

    def test_an_order_without_a_request_is_stock_replenishment(self):
        """Stock replenishment needs no request."""
        po, item = self._po()
        allocation = allocate(item=item, quantity=Decimal("10"), actor=self.manager)
        self.assertEqual(allocation.purpose, "stock")
        self.assertIsNone(allocation.purchase_request_id)
        self.assertIsNone(allocation.work_order_id)


class ReceiptAcceptanceTests(AcceptanceTestCase):
    """4, 5 and 6: receipts."""

    def setUp(self):
        super().setUp()
        self.po, self.item = self._po()
        self.to_wo = allocate(
            item=self.item, quantity=Decimal("6"), work_order=self.wo_a, actor=self.manager,
        )
        self.to_stock = allocate(item=self.item, quantity=Decimal("4"), actor=self.manager)

    def test_a_partial_receipt_leaves_the_right_remaining(self):
        self._receive(po=self.po, **{f"good_qty_{self.to_wo.pk}": "2"})
        self.to_wo.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("2"))
        self.assertEqual(self.to_wo.quantity_outstanding, Decimal("4"))
        self.assertEqual(self.item.received_qty, Decimal("2"))

    def test_several_receipts_and_no_duplicate_issue(self):
        """Two deliveries: six units arrive, and no unit is issued twice.

        The second delivery waits in the warehouse: a line that the
        warehouse has issued from is closed to further automatic issue
        (that is the warehouse rule, not the allocation's), so the four
        units need a person to issue them. What matters here is that
        nothing is issued twice and that the two deliveries are two
        movements.
        """
        self.line = PartIssueLine.objects.create(
            work_order=self.wo_a, part=self.part,
            quantity=Decimal("10"), unit_cost=Decimal("10"),
            status=PartIssueLine.Status.APPROVED,
            requested_by=self.warehouse, issued_by=self.warehouse,
            requested_qty=Decimal("10"), approved_qty=Decimal("10"),
        )
        self._receive(po=self.po, **{f"good_qty_{self.to_wo.pk}": "2"})
        self._receive(
            po=self.po, token="second-delivery", **{f"good_qty_{self.to_wo.pk}": "4"},
        )
        self.to_wo.refresh_from_db()
        self.line.refresh_from_db()
        # Six arrived...
        self.assertEqual(self.to_wo.quantity_received, Decimal("6"))
        # ...and the work order was issued the first two, once.
        self.assertEqual(self.line.issued_qty, Decimal("2"))
        self.assertEqual(self.to_wo.quantity_issued, Decimal("2"))
        # The second delivery is in the warehouse, waiting for a person.
        self.assertEqual(
            Inventory.objects.get(part=self.part, site=self.site).quantity_available,
            Decimal("4"),
        )
        # Two deliveries, two movements.
        movements = StockMovement.objects.filter(
            part=self.part, movement_type=StockMovement.MovementType.STOCK_IN,
        )
        self.assertEqual(movements.count(), 2)

    def test_a_receipt_beyond_the_allocation_is_refused(self):
        with self.assertRaises(AllocationError):
            apply_receipt(
                allocation=self.to_wo, quantity=Decimal("7"), actor=self.manager,
            )
        self.to_wo.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("0"))

    def test_a_receipt_beyond_the_allocation_is_refused_through_the_page(self):
        """The warehouse is told what is wrong; nothing is written."""
        response = self._receive(po=self.po, **{f"good_qty_{self.to_wo.pk}": "9"})
        self.assertEqual(response.status_code, 302)
        self.to_wo.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("0"))
        self.assertEqual(self.item.received_qty, Decimal("0"))
        self.assertEqual(
            Inventory.objects.get(part=self.part, site=self.site).quantity_available,
            Decimal("0"),
        )


class ChangeAcceptanceTests(AcceptanceTestCase):
    """7, 8 and 9: what may be changed, and what may not."""

    def setUp(self):
        super().setUp()
        self.po, self.item = self._po()
        self.to_wo = allocate(
            item=self.item, quantity=Decimal("6"), work_order=self.wo_a, actor=self.manager,
        )
        self.to_stock = allocate(item=self.item, quantity=Decimal("4"), actor=self.manager)

    def test_the_outstanding_quantity_may_be_moved_and_the_audit_kept(self):
        from procurement.allocation import reallocate_outstanding

        target = reallocate_outstanding(
            allocation=self.to_wo, quantity=Decimal("3"),
            to_work_order=self.wo_b, actor=self.manager, reason="the other job needs it",
        )
        self.to_wo.refresh_from_db()
        self.assertEqual(target.work_order_id, self.wo_b.pk)
        self.assertEqual(target.quantity_allocated, Decimal("3"))
        # The audit keeps what was moved and why.
        from maintenance.models import AuditEntry

        entry = AuditEntry.objects.filter(action="po_allocation_reallocated").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.payload["quantity"], "3")
        self.assertEqual(entry.payload["reason"], "the other job needs it")

    def test_the_received_quantity_moves_by_a_transfer_and_the_stock_stays(self):
        self._receive(po=self.po, **{f"good_qty_{self.to_wo.pk}": "6"})
        before = StockMovement.objects.filter(part=self.part).count()
        target = transfer_received(
            allocation=self.to_wo, quantity=Decimal("4"),
            to_work_order=self.wo_b, actor=self.manager, reason="wrong job",
        )
        self.to_wo.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_received, Decimal("2"))
        self.assertEqual(target.quantity_received, Decimal("4"))
        # The inventory transaction is not rewritten.
        after = StockMovement.objects.filter(part=self.part).count()
        self.assertEqual(before, after)
        self.assertEqual(
            Inventory.objects.get(part=self.part, site=self.site).quantity_available,
            Decimal("6"),
        )

    def test_the_issued_quantity_is_reversed_in_the_ledger(self):
        """A reversal is a new row, never a deleted one."""
        self.line = PartIssueLine.objects.create(
            work_order=self.wo_a, part=self.part,
            quantity=Decimal("10"), unit_cost=Decimal("10"),
            status=PartIssueLine.Status.APPROVED,
            requested_by=self.warehouse, issued_by=self.warehouse,
            requested_qty=Decimal("10"), approved_qty=Decimal("10"),
        )
        self._receive(po=self.po, **{f"good_qty_{self.to_wo.pk}": "6"})
        self.line.refresh_from_db()
        self.assertEqual(self.line.issued_qty, Decimal("6"))
        material = CostTransaction.objects.filter(
            source_type="part_issue_line", source_id=str(self.line.pk),
        )
        self.assertTrue(material.exists(), "the issue was charged")

        reverse_issued(
            allocation=self.to_wo, quantity=Decimal("6"), actor=self.manager,
            reason="issued to the wrong work order",
        )
        self.to_wo.refresh_from_db()
        self.assertEqual(self.to_wo.quantity_issued, Decimal("0"))
        # The ledger keeps both rows: the charge and its reversal.
        rows = CostTransaction.objects.filter(
            source_type="part_issue_line", source_id=str(self.line.pk),
        )
        self.assertTrue(
            any(r.is_reversal for r in rows),
            "the reversal must be recorded in the ledger",
        )


class CostAcceptanceTests(AcceptanceTestCase):
    """10: what a work order is charged."""

    def test_a_work_order_is_charged_only_for_its_own_quantity(self):
        po, item = self._po()
        to_wo = allocate(
            item=item, quantity=Decimal("6"), work_order=self.wo_a, actor=self.manager,
        )
        allocate(item=item, quantity=Decimal("4"), actor=self.manager)
        from maintenance.models import WorkOrderCost

        WorkOrderCost.objects.create(work_order=self.wo_a)
        # The procurement cost follows the price the supplier invoiced.
        item.actual_unit_price = Decimal("10")
        item.save(update_fields=["actual_unit_price"])
        apply_receipt(allocation=to_wo, quantity=Decimal("6"), actor=self.manager)
        # The stock allocation received nothing.
        self.wo_a.refresh_from_db()
        self.assertEqual(self.wo_a.cost_record.procurement_cost, Decimal("60.00"))

    def test_the_stock_is_charged_to_nobody(self):
        po, item = self._po()
        to_stock = allocate(item=item, quantity=Decimal("10"), actor=self.manager)
        from maintenance.models import WorkOrderCost

        WorkOrderCost.objects.create(work_order=self.wo_a)
        item.actual_unit_price = Decimal("10")
        item.save(update_fields=["actual_unit_price"])
        apply_receipt(allocation=to_stock, quantity=Decimal("10"), actor=self.manager)
        self.wo_a.refresh_from_db()
        self.assertEqual(self.wo_a.cost_record.procurement_cost, Decimal("0.00"))


class DocumentAcceptanceTests(AcceptanceTestCase):
    """11 and 12: the documents."""

    def test_the_request_document_carries_its_allocation_history(self):
        from procurement.test_procurement_pdf import pdf_text

        po, item = self._po()
        pr = make_request(
            part=self.part, quantity=Decimal("6"), created_by=self.manager,
            work_order=self.wo_a,
        )
        allocate(
            item=item, quantity=Decimal("6"), purchase_request=pr,
            work_order=self.wo_a, actor=self.manager,
        )
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("purchase_request_pdf", kwargs={"pk": pr.pk}),
        )
        self.assertEqual(response.status_code, 200)
        text = pdf_text(response.content)
        self.assertIn("Allocations", text)
        self.assertIn(po.po_number, text)

    def test_the_order_document_carries_the_destination_breakdown(self):
        from procurement.test_procurement_pdf import pdf_text

        po, item = self._po()
        allocate(item=item, quantity=Decimal("6"), work_order=self.wo_a, actor=self.manager)
        allocate(item=item, quantity=Decimal("4"), actor=self.manager)
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("purchase_order_pdf", kwargs={"pk": po.pk}),
        )
        self.assertEqual(response.status_code, 200)
        text = pdf_text(response.content)
        self.assertIn("Allocations", text)
        self.assertIn("General stock", text)
        self.assertIn("WO-801", text)


class PermissionAcceptanceTests(AcceptanceTestCase):
    """13: the doors."""

    def setUp(self):
        super().setUp()
        self.po, self.item = self._po()
        self.allocation = allocate(
            item=self.item, quantity=Decimal("10"), actor=self.manager,
        )

    def test_an_operator_cannot_download_the_documents(self):
        self.client.force_login(self.operator)
        for name, kwargs in (
            ("purchase_order_pdf", {"pk": self.po.pk}),
            ("purchase_request_pdf", {"pk": 1}),
        ):
            response = self.client.get(reverse(name, kwargs=kwargs))
            self.assertNotEqual(response.status_code, 200)
            self.assertFalse(response.content.startswith(b"%PDF"))

    def test_an_operator_cannot_change_an_allocation(self):
        """The operator is sent away and nothing is changed."""
        self.client.force_login(self.operator)
        response = self.client.post(
            reverse("purchase_order_allocation_action",
                    kwargs={"allocation_pk": self.allocation.pk}),
            {"action": "adjust", "quantity": "5", "reason": "not mine"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("dashboard"), response["Location"])
        self.allocation.refresh_from_db()
        self.assertEqual(self.allocation.quantity_allocated, Decimal("10"))

    def test_a_technician_cannot_receive_against_an_order(self):
        self.client.force_login(self.warehouse)
        response = self.client.get(
            reverse("purchase_order_receive", kwargs={"pk": self.po.pk}),
        )
        self.assertNotEqual(response.status_code, 200)

    def test_a_technician_cannot_open_the_order_page(self):
        self.client.force_login(self.warehouse)
        response = self.client.get(
            reverse("purchase_order_detail", kwargs={"pk": self.po.pk}),
        )
        self.assertNotEqual(response.status_code, 200)
