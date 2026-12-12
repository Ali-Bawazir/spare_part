"""The emergency part request path.

An emergency work order lets the technician request a part without
waiting for a manager: the line is opened as PENDING and, when the stock
is there, it is auto-issued immediately and flagged for a later manager
review.

That path had never completed once. ``request_part_on_wo`` opened the
line and the emergency branch then asked ``_deduct_and_record_issue`` to
issue it — and that helper created the line *again*, so the second
insert broke the ``unique_active_pil_per_wo_part`` constraint. The
request died with a 500 and the transaction rolled back, leaving no line,
no stock movement and no cost behind. In production both emergency work
orders had zero part lines, which is the fingerprint of this.

These tests pin the behaviour down.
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
from inventory.services import request_part_on_wo
from maintenance.models import Machine, Site, WorkOrder


class EmergencyPartRequestTests(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.tech = User.objects.create_user(
            username="em_tech", password="pass1234", role=User.Role.TECHNICIAN,
        )
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-EM")
        self.part = SparePart.objects.create(
            sku="EM-PART", name="Emergency Part",
            avg_cost=Decimal("50"), last_purchase_cost=Decimal("50"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("10"),
        )

    def _emergency_wo(self):
        return WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech, assigned_technician=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED, is_emergency=True,
        )

    def _normal_wo(self):
        return WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech, assigned_technician=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )

    # ------------------------------------------------------------------
    # the bug
    # ------------------------------------------------------------------
    def test_emergency_request_with_stock_issues_exactly_once(self):
        """No exception, one line, stock deducted once, one movement."""
        wo = self._emergency_wo()

        result = request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )

        line = result["line"]
        self.assertEqual(PartIssueLine.objects.filter(work_order=wo, part=self.part).count(), 1)
        self.assertEqual(line.issued_qty, Decimal("2"))
        self.assertTrue(line.is_emergency_auto_approved)

        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("8"))

        movements = StockMovement.objects.filter(
            part=self.part, movement_type=StockMovement.MovementType.ISSUE_TO_WO,
        )
        self.assertEqual(movements.count(), 1)
        self.assertEqual(movements.first().quantity, Decimal("2"))

    def test_emergency_request_posts_the_cost_once(self):
        """The material cost is posted once, not twice."""
        wo = self._emergency_wo()
        request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )
        from maintenance.models import CostTransaction

        transactions = CostTransaction.objects.filter(
            source_type__icontains="part", amount__gt=0,
        )
        # The cost ledger posts against the part issue line; there must be
        # exactly one transaction for this issue.
        line = PartIssueLine.objects.get(work_order=wo, part=self.part)
        self.assertEqual(
            CostTransaction.objects.filter(source_id=str(line.pk)).count(),
            1,
        )

    def test_emergency_request_without_stock_creates_the_shortage_path(self):
        """No stock → the line stays open and a shortage report is raised."""
        Inventory.objects.filter(part=self.part, site=self.site).update(
            quantity_available=Decimal("0"),
        )
        wo = self._emergency_wo()

        result = request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )

        self.assertEqual(
            PartIssueLine.objects.filter(work_order=wo, part=self.part).count(), 1,
        )
        self.assertEqual(result["line"].status, PartIssueLine.Status.PENDING)
        self.assertTrue(result["shortage"])
        self.assertIsNotNone(result["shortage_report"])
        # Nothing was issued, so nothing was deducted.
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("0"))
        self.assertEqual(
            StockMovement.objects.filter(
                part=self.part, movement_type=StockMovement.MovementType.ISSUE_TO_WO,
            ).count(),
            0,
        )

    # ------------------------------------------------------------------
    # the other paths must not change
    # ------------------------------------------------------------------
    def test_normal_work_order_request_is_pending_and_moves_no_stock(self):
        wo = self._normal_wo()
        result = request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )
        self.assertEqual(result["line"].status, PartIssueLine.Status.PENDING)
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("10"))

    def test_the_same_part_twice_is_reported_not_duplicated(self):
        """A second request for the same part is reported, not created."""
        wo = self._normal_wo()
        request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )
        result = request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("3"),
            technician=self.tech, note="", activity_label="",
        )
        self.assertTrue(result["already_pending"])
        self.assertEqual(
            PartIssueLine.objects.filter(work_order=wo, part=self.part).count(), 1,
        )

    # ------------------------------------------------------------------
    # the view
    # ------------------------------------------------------------------
    def test_the_view_does_not_fail_on_an_emergency_request(self):
        """The endpoint the technician uses answers 302, not 500."""
        wo = self._emergency_wo()
        self.client.force_login(self.tech)
        response = self.client.post(
            reverse("work_order_request_part", kwargs={"pk": wo.pk}),
            {"part": self.part.pk, "quantity": "2", "note": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PartIssueLine.objects.filter(work_order=wo, part=self.part).count(), 1,
        )

    def test_the_view_reports_an_already_open_request(self):
        wo = self._normal_wo()
        request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )
        self.client.force_login(self.tech)
        response = self.client.post(
            reverse("work_order_request_part", kwargs={"pk": wo.pk}),
            {"part": self.part.pk, "quantity": "3", "note": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PartIssueLine.objects.filter(work_order=wo, part=self.part).count(), 1,
        )


class ResultContractTests(TestCase):
    """Every branch of request_part_on_wo must return the same keys.

    The view reads them all: the emergency branch was missing
    ``suggested_action`` and every emergency request ended in a 500 on the
    way to the session summary. This test makes a missing key impossible
    to introduce again.
    """

    KEYS = {
        "line",
        "shortage",
        "shortage_qty",
        "already_pending",
        "available_qty_snapshot",
        "reserved_qty_snapshot",
        "usable_qty_snapshot",
        "suggested_action",
        "shortage_report",
    }

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.tech = User.objects.create_user(
            username="ct_tech", password="pass1234", role=User.Role.TECHNICIAN,
        )
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-CT")
        self.part = SparePart.objects.create(
            sku="CT-PART", name="Contract Part",
            avg_cost=Decimal("50"), last_purchase_cost=Decimal("50"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("10"),
        )

    def _request(self, wo):
        return request_part_on_wo(
            wo=wo, part=self.part, quantity=Decimal("2"),
            technician=self.tech, note="", activity_label="",
        )

    def test_normal_branch_has_every_key(self):
        wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech, assigned_technician=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )
        result = self._request(wo)
        self.assertTrue(self.KEYS.issubset(set(result)), sorted(self.KEYS - set(result)))

    def test_emergency_branch_has_every_key(self):
        wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech, assigned_technician=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED, is_emergency=True,
        )
        result = self._request(wo)
        self.assertTrue(self.KEYS.issubset(set(result)), sorted(self.KEYS - set(result)))

    def test_already_pending_branch_has_every_key(self):
        wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech, assigned_technician=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )
        self._request(wo)
        result = self._request(wo)
        self.assertTrue(result["already_pending"])
        self.assertTrue(self.KEYS.issubset(set(result)), sorted(self.KEYS - set(result)))
