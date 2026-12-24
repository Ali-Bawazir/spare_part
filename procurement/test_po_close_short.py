"""Closing a purchase order short.

The "Close Short" button on the order page is a link, so the first
request is a GET — and the view used to redirect straight back to the
order page instead of showing the confirmation. The button therefore did
nothing at all: no confirmation, no message, no change.

Behind that sat a second fault. The loop over the order's purchase
requests skipped ``CONVERTED_TO_PO`` — but those are exactly the requests
that were converted into *this* order (conversion sets that status), so
every linked request was skipped: the request kept its old status and the
"Awaiting Procurement" blocker on the work order was never resolved.

These tests cover the flow end to end.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import PartShortageReport
from maintenance.models import Machine, Site, WorkOrder, WorkOrderBlocker
from procurement.models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier
from procurement.factories import make_request


class CloseShortTests(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.procurement = User.objects.create_user(
            username="cs_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.manager = User.objects.create_user(
            username="cs_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-CS")
        self.supplier = Supplier.objects.create(name="ACME CS")
        self.wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.manager,
            lifecycle_status=WorkOrder.LifecycleStatus.IN_PROGRESS,
        )

    def _po(self, *, status=PurchaseOrder.Status.SENT, received="0"):
        po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier, status=status,
        )
        part = self._part()
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=part, ordered_qty=Decimal("10"),
            received_qty=Decimal(received),
        )
        return po, part

    def _part(self):
        from inventory.models import SparePart

        return SparePart.objects.create(
            sku=f"CS-PART-{SparePart.objects.count()}", name="Close Short Part",
            avg_cost=Decimal("20"), last_purchase_cost=Decimal("20"),
        )

    def _pr(self, po, part, *, status=PurchaseRequest.Status.CONVERTED_TO_PO):
        """A request the order answers.

        The link between a request and an order is the allocation: it
        says how much of the order goes to the request, and what arrived
        against it.
        """
        from procurement.allocation import allocate

        pr = make_request(
            part=part, work_order=self.wo, quantity=Decimal("10"),
            created_by=self.procurement, status=status, purchase_order=po,
        )
        item = po.items.filter(part=part).first()
        if item is None:
            # The order does not carry the part: the request is not
            # answered by it.
            return pr
        allocation = allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        if item.received_qty:
            # What arrived is recorded against the allocation, the way
            # a receipt records it.
            allocation.quantity_received = item.received_qty
            allocation.sync_status()
            allocation.save(update_fields=["quantity_received", "status"])
        return pr

    # ------------------------------------------------------------------
    def test_the_button_opens_the_confirmation_page(self):
        """A GET shows the confirmation — it used to redirect and do nothing."""
        po, _part = self._po()
        self.client.force_login(self.procurement)
        response = self.client.get(
            reverse("purchase_order_close_short", kwargs={"pk": po.pk}),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Confirm Close Short")
        # ... and nothing changed.
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrder.Status.SENT)

    def test_confirming_closes_the_order_short(self):
        po, part = self._po()
        self._pr(po, part)
        self.client.force_login(self.procurement)
        response = self.client.post(
            reverse("purchase_order_close_short", kwargs={"pk": po.pk}),
        )
        self.assertEqual(response.status_code, 302)
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrder.Status.CLOSED_SHORT)
        item = po.items.first()
        item.refresh_from_db()
        self.assertEqual(item.backordered_qty, Decimal("0"))

    def test_a_request_of_this_order_is_released_not_skipped(self):
        """The request converted into this order is not skipped any more."""
        po, part = self._po()
        pr = self._pr(po, part)
        self.client.force_login(self.procurement)
        self.client.post(reverse("purchase_order_close_short", kwargs={"pk": po.pk}))
        pr.refresh_from_db()
        self.assertNotEqual(pr.status, PurchaseRequest.Status.CONVERTED_TO_PO)
        # Nothing arrived, so procurement has to order again.
        self.assertEqual(pr.status, PurchaseRequest.Status.PENDING)

    def test_a_partly_received_order_leaves_the_request_partly_fulfilled(self):
        po, part = self._po(received="4")
        pr = self._pr(po, part)
        self.client.force_login(self.procurement)
        self.client.post(reverse("purchase_order_close_short", kwargs={"pk": po.pk}))
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.PARTIALLY_FULFILLED)

    def test_the_shortage_blocker_is_resolved(self):
        """The work order must stop waiting for procurement that is over."""
        po, part = self._po()
        pr = self._pr(po, part)

        from django.contrib.contenttypes.models import ContentType

        report = PartShortageReport.objects.create(
            content_type=ContentType.objects.get_for_model(WorkOrder),
            object_id=self.wo.pk, work_order=self.wo, part=part,
            qty_requested=Decimal("10"), qty_issued=Decimal("0"),
            shortage_qty=Decimal("10"), available_qty_snapshot=Decimal("0"),
            reserved_qty_snapshot=Decimal("0"), usable_qty_snapshot=Decimal("0"),
            machine_criticality_snapshot="", part_criticality_snapshot="",
            wo_priority_snapshot="", reason="", is_emergency=False,
            reported_by=self.procurement, status=PartShortageReport.Status.PENDING_REVIEW,
        )
        line = pr.primary_line
        line.source_shortage_report = report
        line.save(update_fields=["source_shortage_report"])

        # The blocker is opened through the service, so it is linked to the
        # shortage report the way the application does it.
        from maintenance.services_blocker import WorkOrderBlockerService

        blocker = WorkOrderBlockerService.open_blocker(
            work_order=self.wo,
            kind=WorkOrderBlocker.Kind.SHORTAGE,
            external_obj=report,
            opened_by=self.procurement,
        )

        self.client.force_login(self.procurement)
        self.client.post(reverse("purchase_order_close_short", kwargs={"pk": po.pk}))

        blocker.refresh_from_db()
        self.assertNotEqual(
            blocker.status, WorkOrderBlocker.Status.OPEN,
            "the work order still waits for procurement that was cancelled",
        )

    def test_a_finished_order_cannot_be_closed_short(self):
        po, _part = self._po(status=PurchaseOrder.Status.RECEIVED, received="10")
        self.client.force_login(self.procurement)
        response = self.client.get(
            reverse("purchase_order_close_short", kwargs={"pk": po.pk}),
        )
        self.assertEqual(response.status_code, 302)
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrder.Status.RECEIVED)

    def test_a_request_of_another_order_is_untouched(self):
        po_a, part_a = self._po()
        po_b, _part_b = self._po()
        other = self._pr(po_b, part_a, status=PurchaseRequest.Status.PENDING)

        self.client.force_login(self.procurement)
        self.client.post(reverse("purchase_order_close_short", kwargs={"pk": po_a.pk}))

        other.refresh_from_db()
        self.assertEqual(other.status, PurchaseRequest.Status.PENDING)
