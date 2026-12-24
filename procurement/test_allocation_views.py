"""Creating, viewing and printing an order with its allocations.

* an order can be created for several destinations at once — work
  orders, requests and general stock — and with no request at all;
* the order page shows where each line's quantity is meant to go, and
  the changes that may be made to it;
* a request can sit on several orders;
* both documents carry the allocations.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Machine, Site, WorkOrder
from procurement.allocation import allocated_total
from procurement.models import (
    PurchaseOrder,
    PurchaseOrderAllocation,
    PurchaseOrderItem,
    PurchaseRequest,
    Supplier,
)
from procurement.factories import make_request


class AllocationCreationTests(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.procurement = User.objects.create_user(
            username="create_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.manager = User.objects.create_user(
            username="create_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.supplier = Supplier.objects.create(name="Creation Supplier")
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-C")
        self.work_order = WorkOrder.objects.create(
            machine=self.machine, created_by=self.manager, number=701,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )
        self.part = SparePart.objects.create(
            sku="CRE-1", name="Creation Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )

    def _create(self, **extra):
        self.client.force_login(self.procurement)
        payload = {
            "supplier": self.supplier.pk,
            "items-TOTAL_FORMS": "1",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "0",
            "items-MAX_NUM_FORMS": "1000",
            "items-0-part": self.part.pk,
            "items-0-ordered_qty": "10",
            "items-0-negotiated_unit_price": "10",
            "items-0-work_order": self.work_order.pk,
        }
        payload.update(extra)
        return self.client.post(reverse("purchase_order_create"), payload)

    def test_an_order_created_for_a_work_order_allocates_to_it(self):
        response = self._create()
        self.assertEqual(response.status_code, 302)
        po = PurchaseOrder.objects.get()
        line = po.items.get()
        allocation = line.allocations.get()
        self.assertEqual(allocation.purpose, PurchaseOrderAllocation.Purpose.WORK_ORDER)
        self.assertEqual(allocation.work_order_id, self.work_order.pk)
        self.assertEqual(allocation.quantity_allocated, Decimal("10"))

    def test_an_order_created_without_a_destination_is_general_stock(self):
        response = self._create(**{"items-0-work_order": ""})
        self.assertEqual(response.status_code, 302)
        po = PurchaseOrder.objects.get()
        allocation = po.items.get().allocations.get()
        self.assertEqual(allocation.purpose, PurchaseOrderAllocation.Purpose.STOCK)
        self.assertEqual(allocation.quantity_allocated, Decimal("10"))

    def test_a_request_merged_into_an_order_gets_its_own_allocation(self):
        pr = make_request(
            part=self.part, quantity=Decimal("4"), created_by=self.manager,
            work_order=self.work_order, status=PurchaseRequest.Status.PENDING,
        )
        response = self._create(selected_prs=[str(pr.pk)])
        self.assertEqual(response.status_code, 302)
        po = PurchaseOrder.objects.get()
        line = po.items.get()
        allocations = list(line.allocations.all())
        purposes = {a.purpose for a in allocations}
        self.assertIn(PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST, purposes)
        # The request's quantity and the rest of the line.
        request_allocation = [
            a for a in allocations
            if a.purpose == PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST
        ][0]
        self.assertEqual(request_allocation.quantity_allocated, Decimal("4"))
        # The line was ordered for the work order (10) and the merged
        # request added its own 4 — the allocations add up to the line.
        self.assertEqual(allocated_total(line), line.ordered_qty)
        self.assertEqual(allocated_total(line), Decimal("14"))


class AllocationViewTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(
            username="view_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.supplier = Supplier.objects.create(name="View Supplier")
        self.part = SparePart.objects.create(
            sku="VIEW-1", name="View Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        self.po = PurchaseOrder.objects.create(
            created_by=self.manager, supplier=self.supplier,
            status=PurchaseOrder.Status.DRAFT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("5"),
        )
        self.allocation = PurchaseOrderAllocation.objects.create(
            purchase_order_item=self.item,
            purpose=PurchaseOrderAllocation.Purpose.STOCK,
            quantity_allocated=Decimal("5"),
        )

    def test_the_order_page_shows_the_allocations(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_detail", kwargs={"pk": self.po.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Allocations")
        self.assertContains(response, "General stock")

    def test_the_allocation_can_be_adjusted_with_a_reason(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("purchase_order_allocation_action", kwargs={"allocation_pk": self.allocation.pk}),
            {"action": "adjust", "quantity": "3", "reason": "the need shrank"},
        )
        self.assertEqual(response.status_code, 302)
        self.allocation.refresh_from_db()
        self.assertEqual(self.allocation.quantity_allocated, Decimal("3"))

    def test_an_adjustment_is_audited(self):
        from maintenance.models import AuditEntry

        self.client.force_login(self.manager)
        self.client.post(
            reverse("purchase_order_allocation_action", kwargs={"allocation_pk": self.allocation.pk}),
            {"action": "adjust", "quantity": "3", "reason": "the need shrank"},
        )
        self.assertTrue(
            AuditEntry.objects.filter(action="po_allocation_adjusted").exists(),
            "the change must be audited",
        )

    def test_the_order_document_carries_the_allocations(self):
        from procurement.test_procurement_pdf import pdf_text

        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": self.po.pk}))
        self.assertEqual(response.status_code, 200)
        text = pdf_text(response.content)
        self.assertIn("Allocations", text)
        self.assertIn("General stock", text)

    def test_the_request_document_carries_the_allocations(self):
        from procurement.test_procurement_pdf import pdf_text

        pr = make_request(
            part=self.part, quantity=Decimal("5"), created_by=self.manager,
        )
        PurchaseOrderAllocation.objects.create(
            purchase_order_item=self.item,
            purpose=PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST,
            purchase_request=pr,
            quantity_allocated=Decimal("5"),
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        self.assertEqual(response.status_code, 200)
        text = pdf_text(response.content)
        self.assertIn("Allocations", text)

    def test_the_supplier_export_carries_the_destination(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("purchase_order_supplier_csv", kwargs={"supplier_id": self.supplier.pk}),
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8-sig")
        self.assertIn("Going to", body)
        self.assertIn("General stock", body)
