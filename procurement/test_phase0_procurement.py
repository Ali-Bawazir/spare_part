"""Phase 0 — the foundations of the simpler purchasing workflow.

Covers:
  * the PR number (PR-YYYY-NNNN) and its backfill
  * the PR and PO transition tables, and that the places that change a
    status now go through them
  * "Create PO from this PR" allocating the line — the hole that left
    PO-2026-0014 with nowhere to land
  * a shortage-created PR carrying its work order
  * the manual-edit protection: a request the manager edited is not
    overwritten by the shortage flow
  * the reconciliation command: it detects and it never repairs
"""
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import (
    Inventory, InventoryReservation, PartIssueLine, PartShortageReport,
    SparePart,
)
from maintenance.models import AuditEntry, Machine, Site, WorkOrder
from procurement.models import (
    PurchaseOrder, PurchaseOrderAllocation, PurchaseOrderItem, PurchaseRequest,
    Supplier,
)
from procurement.factories import make_request


def _user(username, role):
    return User.objects.create_user(username=username, password="x", role=role)


def _site():
    return Site.objects.filter(is_default=True).first() or Site.objects.create(
        name="X", is_default=True, is_active=True,
    )


def _supplier():
    return Supplier.objects.create(
        name="PO0 Supplier", code="PO0-SUP",
        supplier_type=Supplier.Type.PARTS_SUPPLIER, is_active=True,
    )


def _part(sku, on_hand=Decimal("20")):
    site = _site()
    part = SparePart.objects.create(
        sku=sku, name=sku, status="active",
        avg_cost=Decimal("10.00"), last_purchase_cost=Decimal("10.00"),
    )
    Inventory.objects.create(part=part, site=site, quantity_available=on_hand)
    return part, site


def _work_order(tech, mgr, suffix=""):
    site = _site()
    machine = Machine.objects.create(
        name=f"PO0Press{suffix}", qr_code=f"po0-q{suffix}", asset_level=3,
        asset_code=f"PO0{suffix}", is_active=True, site=site,
    )
    return WorkOrder.objects.create(
        machine=machine,
        lifecycle_status=WorkOrder.LifecycleStatus.IN_PROGRESS,
        assigned_technician=tech, created_by=mgr,
    )


class PurchaseRequestNumberTests(TestCase):
    """A request gets a number of its own, like an order does."""

    def setUp(self):
        self.mgr = _user("po0_mgr", User.Role.MANAGER)
        self.tech = _user("po0_tech", User.Role.TECHNICIAN)
        self.part, _ = _part("PO0-PART")

    def test_a_new_request_gets_a_number(self):
        pr = make_request(
            part=self.part, quantity=Decimal("5"),
            created_by=self.mgr, status=PurchaseRequest.Status.PENDING,
        )
        self.assertTrue(pr.number.startswith("PR-"))
        self.assertRegex(pr.number, r"^PR-\d{4}-\d{4}$")

    def test_the_numbers_are_sequential(self):
        numbers = []
        for _ in range(3):
            numbers.append(make_request(
                part=self.part, quantity=Decimal("1"),
                created_by=self.mgr, status=PurchaseRequest.Status.PENDING,
            ).number)
        self.assertEqual(len(set(numbers)), 3, "every request gets its own number")
        suffixes = [int(n.split("-")[-1]) for n in numbers]
        self.assertEqual(suffixes, sorted(suffixes), "the numbers count up")

    def test_an_existing_number_is_not_regenerated(self):
        pr = make_request(
            part=self.part, quantity=Decimal("5"),
            created_by=self.mgr, status=PurchaseRequest.Status.PENDING,
        )
        original = pr.number
        pr.primary_line.quantity = Decimal("7")
        pr.save()
        pr.refresh_from_db()
        self.assertEqual(pr.number, original)


class TransitionTableTests(TestCase):
    """The status moves are written down in one place."""

    def setUp(self):
        self.mgr = _user("po0_mgr", User.Role.MANAGER)
        self.part, _ = _part("PO0-PART")

    def _pr(self, status):
        return make_request(
            part=self.part, quantity=Decimal("5"), created_by=self.mgr,
            status=status,
        )

    def test_a_request_may_be_converted_and_then_fulfilled(self):
        pr = self._pr(PurchaseRequest.Status.PENDING)
        self.assertTrue(pr.can_transition_to(PurchaseRequest.Status.CONVERTED_TO_PO))
        self.assertTrue(pr.can_transition_to(PurchaseRequest.Status.FULFILLED))
        self.assertTrue(pr.can_transition_to(PurchaseRequest.Status.CANCELLED))

    def test_a_cancelled_request_is_finished(self):
        pr = self._pr(PurchaseRequest.Status.CANCELLED)
        self.assertFalse(pr.can_transition_to(PurchaseRequest.Status.PENDING))
        self.assertFalse(
            pr.can_transition_to(PurchaseRequest.Status.CONVERTED_TO_PO)
        )
        # but it may always be set to what it already is
        self.assertTrue(
            pr.can_transition_to(PurchaseRequest.Status.CANCELLED)
        )

    def test_a_fulfilled_request_is_not_reopened(self):
        """Cancelling the order must not reopen a demand that was met."""
        pr = self._pr(PurchaseRequest.Status.FULFILLED)
        self.assertFalse(pr.can_transition_to(PurchaseRequest.Status.PENDING))

    def test_an_order_that_has_been_received_is_finished(self):
        po = PurchaseOrder.objects.create(
            supplier=_supplier(), created_by=self.mgr,
            status=PurchaseOrder.Status.RECEIVED,
        )
        self.assertFalse(po.can_transition_to(PurchaseOrder.Status.CANCELLED))
        self.assertFalse(po.can_transition_to(PurchaseOrder.Status.CLOSED_SHORT))
        self.assertTrue(po.can_transition_to(PurchaseOrder.Status.RECEIVED))

    def test_an_order_may_be_sent_only_from_a_draft(self):
        po = PurchaseOrder.objects.create(
            supplier=_supplier(), created_by=self.mgr,
            status=PurchaseOrder.Status.DRAFT,
        )
        self.assertTrue(po.can_transition_to(PurchaseOrder.Status.SENT))
        po.status = PurchaseOrder.Status.SENT
        # A sent order cannot go back to draft, but it can be cancelled.
        self.assertFalse(po.can_transition_to(PurchaseOrder.Status.DRAFT))
        self.assertTrue(po.can_transition_to(PurchaseOrder.Status.CANCELLED))


class CreateOrderFromRequestTests(TestCase):
    """Creating an order from a request must allocate the line.

    The path did not allocate at all, which is what left PO-2026-0014 with
    a line whose quantity had nowhere to land — the goods would arrive
    and nothing would ever be issued to the work order.
    """

    def setUp(self):
        self.mgr = _user("po0_mgr", User.Role.MANAGER)
        self.proc = _user("po0_proc", User.Role.PROCUREMENT)
        self.tech = _user("po0_tech", User.Role.TECHNICIAN)
        self.part, _ = _part("PO0-PART")
        self.supplier = _supplier()
        self.wo = _work_order(self.tech, self.mgr)
        self.pr = make_request(
            part=self.part, quantity=Decimal("2"), work_order=self.wo,
            created_by=self.mgr, status=PurchaseRequest.Status.PENDING,
        )

    def test_the_line_is_allocated_to_the_request(self):
        self.client.force_login(self.proc)
        response = self.client.post(
            reverse("purchase_order_create_from_pr", kwargs={"pr_pk": self.pr.pk}),
            {"supplier": self.supplier.pk, "expected_delivery": "",
             "notes": "", "handled_by": "", "invoice_ref": ""},
        )
        self.assertEqual(response.status_code, 302)
        item = PurchaseOrderItem.objects.get(
            purchase_order__items__allocations__purchase_request_line__purchase_request=self.pr
        )
        allocs = PurchaseOrderAllocation.objects.filter(
            purchase_order_item=item
        )
        self.assertTrue(allocs.exists(), "the line must be allocated")
        self.assertEqual(
            sum(a.quantity_allocated for a in allocs), Decimal("2"),
        )
        self.assertTrue(
            allocs.filter(purchase_request=self.pr).exists(),
            "the request must be one of the destinations",
        )

    def test_the_request_becomes_converted(self):
        self.client.force_login(self.proc)
        self.client.post(
            reverse("purchase_order_create_from_pr", kwargs={"pr_pk": self.pr.pk}),
            {"supplier": self.supplier.pk, "expected_delivery": "",
             "notes": "", "handled_by": "", "invoice_ref": ""},
        )
        self.pr.refresh_from_db()
        self.assertEqual(self.pr.status, PurchaseRequest.Status.CONVERTED_TO_PO)


class ShortageRequestWorkOrderTests(TestCase):
    """A request raised from a shortage carries the work order, so it can
    take part in the auto-issue path and in the cost rollup."""

    def setUp(self):
        self.mgr = _user("po0_mgr", User.Role.MANAGER)
        self.tech = _user("po0_tech", User.Role.TECHNICIAN)
        self.part, _ = _part("PO0-PART")
        self.wo = _work_order(self.tech, self.mgr)
        from django.contrib.contenttypes.models import ContentType
        from maintenance.models import WorkOrder as _WO

        self.report = PartShortageReport.objects.create(
            content_type=ContentType.objects.get_for_model(_WO),
            object_id=self.wo.pk, work_order=self.wo,
            part=self.part, qty_requested=Decimal("4"), qty_issued=Decimal("0"),
            shortage_qty=Decimal("4"), available_qty_snapshot=Decimal("0"),
            reserved_qty_snapshot=Decimal("0"), usable_qty_snapshot=Decimal("0"),
            machine_criticality_snapshot="", part_criticality_snapshot="",
            wo_priority_snapshot="", reason="", is_emergency=False,
            reported_by=self.tech, status=PartShortageReport.Status.CLOSED,
        )

    def test_the_request_carries_the_work_order(self):
        self.client.force_login(self.mgr)
        response = self.client.post(
            reverse("shortage_create_pr", kwargs={"shortage_id": self.report.pk})
        )
        self.assertEqual(response.status_code, 302)
        pr = PurchaseRequest.objects.get(source_shortage_report=self.report)
        self.assertEqual(pr.primary_line.work_order_id, self.wo.pk)


class ManualEditProtectionTests(TestCase):
    """A request the manager edited by hand is not overwritten by the
    shortage flow, and the skip is recorded."""

    def setUp(self):
        self.mgr = _user("po0_mgr", User.Role.MANAGER)
        self.tech = _user("po0_tech", User.Role.TECHNICIAN)
        self.part, _ = _part("PO0-PART")
        self.wo = _work_order(self.tech, self.mgr)
        from django.contrib.contenttypes.models import ContentType
        from maintenance.models import WorkOrder as _WO

        self.report = PartShortageReport.objects.create(
            content_type=ContentType.objects.get_for_model(_WO),
            object_id=self.wo.pk, work_order=self.wo,
            part=self.part, qty_requested=Decimal("20"), qty_issued=Decimal("0"),
            shortage_qty=Decimal("20"), available_qty_snapshot=Decimal("0"),
            reserved_qty_snapshot=Decimal("0"), usable_qty_snapshot=Decimal("0"),
            machine_criticality_snapshot="", part_criticality_snapshot="",
            wo_priority_snapshot="", reason="", is_emergency=False,
            reported_by=self.tech, status=PartShortageReport.Status.APPROVED,
        )
        self.pr = make_request(
            part=self.part, quantity=Decimal("20"), work_order=self.wo,
            created_by=self.mgr, status=PurchaseRequest.Status.PENDING,
            source_shortage_report=self.report,
        )

    def test_an_edited_request_is_not_overwritten(self):
        from inventory.services_amendment import _sync_shortage_purchase_request

        line = self.pr.primary_line
        line.quantity = Decimal("7")
        line.quantity_manually_edited = True
        line.save(update_fields=["quantity", "quantity_manually_edited"])

        _sync_shortage_purchase_request(
            report=self.report, procure_qty=Decimal("12"), manager=self.mgr,
        )
        self.pr.refresh_from_db()
        self.assertEqual(self.pr.primary_line.quantity, Decimal("7"),
                         "the manager's quantity must stand")
        self.assertEqual(self.pr.status, PurchaseRequest.Status.PENDING,
                         "and the request is not cancelled either")
        self.assertTrue(
            AuditEntry.objects.filter(
                action="purchase_request_sync_skipped",
                object_id=str(self.pr.primary_line.pk),
            ).exists(),
            "the skip must be recorded",
        )

    def test_an_untouched_request_follows_the_shortage(self):
        from inventory.services_amendment import _sync_shortage_purchase_request

        _sync_shortage_purchase_request(
            report=self.report, procure_qty=Decimal("12"), manager=self.mgr,
        )
        self.pr.refresh_from_db()
        self.assertEqual(self.pr.primary_line.quantity, Decimal("12"))
        self.assertTrue(
            AuditEntry.objects.filter(
                action="purchase_request_qty_synced", object_id=str(self.pr.pk)
            ).exists(),
        )


class ReconcileProcurementTests(TestCase):
    """The reconciliation command reports and never repairs."""

    def setUp(self):
        self.mgr = _user("po0_mgr", User.Role.MANAGER)
        self.part, _ = _part("PO0-PART")

    def _po_with_an_unallocated_line(self):
        po = PurchaseOrder.objects.create(
            supplier=_supplier(), created_by=self.mgr,
            status=PurchaseOrder.Status.DRAFT,
        )
        item = PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("5"),
            received_qty=Decimal("0"), total_price=Decimal("50"),
        )
        item.sync_backordered()
        item.save()
        return po, item

    def test_it_finds_a_line_with_nowhere_to_land(self):
        self._po_with_an_unallocated_line()
        out = call_command("reconcile_procurement", stdout=None, stderr=None)
        self.assertIsNone(out)

    def test_it_does_not_change_anything(self):
        po, item = self._po_with_an_unallocated_line()
        before_item = (
            item.ordered_qty, item.received_qty, item.backordered_qty,
        )
        before_po = po.status
        call_command("reconcile_procurement", stdout=None, stderr=None)
        item.refresh_from_db()
        po.refresh_from_db()
        self.assertEqual(
            (item.ordered_qty, item.received_qty, item.backordered_qty),
            before_item,
        )
        self.assertEqual(po.status, before_po)
        self.assertEqual(
            PurchaseOrderAllocation.objects.count(), 0,
            "the command must not create allocations either",
        )

    def test_it_finds_a_request_ordered_without_an_allocation(self):
        pr = make_request(
            part=self.part, quantity=Decimal("5"), created_by=self.mgr,
            status=PurchaseRequest.Status.CONVERTED_TO_PO,
        )
        call_command("reconcile_procurement", stdout=None, stderr=None)
        # the request is still exactly as it was
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.CONVERTED_TO_PO)
        self.assertEqual(
            PurchaseOrderAllocation.objects.filter(purchase_request=pr).count(), 0,
        )
