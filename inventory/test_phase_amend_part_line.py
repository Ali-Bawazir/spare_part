"""Manager amendment of approved work-order part lines.

Covers the three operations — reduce, cancel, replace — and the guard rails
around them:

* an amendment only applies to a line that is APPROVED/ALLOCATED and has
  not been issued from stock yet;
* a reduction is recorded as a trim (`trimmed_qty`), never as a shortage,
  so it can never raise a Purchase Request;
* cancelling leaves the line CANCELLED (approved-then-withdrawn) and not
  REJECTED (refused-before-approval);
* replacing keeps the technician's original request visible through the
  `previous_attempt` / `replaced_by` lineage and the inherited activity;
* a shortage report that belongs to the line is re-based with it, so the
  issue/procure/reject books keep balancing.
"""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import (
    Inventory, InventoryReservation, PartIssueLine, PartShortageDecision,
    PartShortageReport, SparePart,
)
from inventory.services import cancel_approved_part_request
from inventory.services_amendment import (
    reduce_approved_part_request, replace_approved_part_request,
    replace_part_request, replace_pending_part_request,
)
from maintenance.models import AuditEntry, Machine, Site, WorkOrder

REASON = "Only four are needed per drawing revision C"


def _make_user(username, role):
    return User.objects.create_user(
        username=username, password="x", role=role,
    )


def _make_part(sku, cost=Decimal("10.00"), on_hand=Decimal("20")):
    site = Site.objects.filter(is_default=True).first() or Site.objects.create(
        name="X", is_default=True, is_active=True,
    )
    part = SparePart.objects.create(
        sku=sku, name=sku, status="active",
        avg_cost=cost, last_purchase_cost=cost,
    )
    Inventory.objects.create(part=part, site=site, quantity_available=on_hand)
    return part, site


def _make_wo(tech, mgr, suffix=""):
    site = Site.objects.filter(is_default=True).first()
    machine = Machine.objects.create(
        name="AmendPress", qr_code=f"amend-q{suffix}", asset_level=3,
        asset_code=f"AMD{suffix}", is_active=True, site=site,
    )
    return WorkOrder.objects.create(
        machine=machine,
        lifecycle_status=WorkOrder.LifecycleStatus.IN_PROGRESS,
        assigned_technician=tech, created_by=mgr,
    )


def _make_line(wo, part, qty, tech, mgr, status="allocated",
               approved_qty=None, allocated_qty=None):
    return PartIssueLine.objects.create(
        work_order=wo, part=part,
        quantity=qty, requested_qty=qty,
        approved_qty=qty if approved_qty is None else approved_qty,
        allocated_qty=qty if allocated_qty is None else allocated_qty,
        issued_qty=Decimal("0"),
        unit_cost=Decimal("10.00"),
        status=status,
        requested_by=tech, approved_by=mgr, issued_by=mgr,
    )


class AmendmentTestBase(TestCase):
    def setUp(self):
        self.mgr = _make_user("amend_mgr", User.Role.MANAGER)
        self.tech = _make_user("amend_tech", User.Role.TECHNICIAN)
        self.part, self.site = _make_part("AMD-PART", on_hand=Decimal("20"))
        self.wo = _make_wo(self.tech, self.mgr)

    def _reserve(self, line, qty):
        return InventoryReservation.objects.create(
            part=line.part, work_order=line.work_order,
            quantity=qty, source_line=line,
            status=InventoryReservation.Status.ACTIVE,
        )


class ReduceApprovedPartTests(AmendmentTestBase):
    def test_reduce_lowers_approved_qty_and_records_the_trim(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        line.refresh_from_db()
        self.assertEqual(line.approved_qty, Decimal("4"))
        self.assertEqual(line.trimmed_qty, Decimal("6"))
        self.assertEqual(line.requested_qty, Decimal("10"),
                         "the technician's original request is preserved")

    def test_a_trim_is_not_a_shortage(self):
        """The whole point of trimmed_qty: a deliberate cut must not look
        like a stock gap, or it would raise a Purchase Request."""
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        line.refresh_from_db()
        self.assertEqual(line.shortage_qty, Decimal("0"))
        self.assertEqual(line.compute_shortage_qty(), Decimal("0"))

    def test_reduce_shrinks_the_reservation(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        inv = self.part.inventory_items.first()
        self.assertEqual(inv.compute_quantity_reserved(), Decimal("4"))
        self.assertEqual(
            InventoryReservation.objects.filter(
                source_line=line, status=InventoryReservation.Status.ACTIVE,
            ).count(),
            1,
        )

    def test_reduce_reallocates_and_keeps_the_line_allocated(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        line.refresh_from_db()
        self.assertEqual(line.allocated_qty, Decimal("4"))
        self.assertEqual(line.status, PartIssueLine.Status.ALLOCATED)

    def test_reduce_writes_an_audit_entry(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        entry = AuditEntry.objects.filter(
            action="part_request_qty_reduced", object_id=str(self.wo.pk),
        ).first()
        self.assertIsNotNone(entry)
        self.assertEqual(Decimal(entry.payload["old_total"]), Decimal("10"))
        self.assertEqual(Decimal(entry.payload["new_total"]), Decimal("4"))

    def test_reduce_refuses_to_increase(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("10"), reason=REASON,
            )
        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("20"), reason=REASON,
            )

    def test_reduce_requires_a_reason(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("4"), reason="too short",
            )

    def test_reduce_is_refused_once_the_line_has_been_issued(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        line.issued_qty = Decimal("10")
        line.status = PartIssueLine.Status.ISSUED
        line.save(update_fields=["issued_qty", "status"])

        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("4"), reason=REASON,
            )

    def test_reduce_is_refused_on_an_emergency_line(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        line.is_emergency_auto_approved = True
        line.save(update_fields=["is_emergency_auto_approved"])

        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("4"), reason=REASON,
            )

    def test_reduce_is_refused_on_a_pending_line(self):
        line = _make_line(
            self.wo, self.part, 10, self.tech, self.mgr, status="pending",
        )
        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("4"), reason=REASON,
            )


class CancelApprovedPartTests(AmendmentTestBase):
    def test_cancel_marks_the_line_cancelled_not_rejected(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        cancel_approved_part_request(
            line=line, manager=self.mgr, reason=REASON,
        )
        line.refresh_from_db()
        self.assertEqual(line.status, PartIssueLine.Status.CANCELLED)
        self.assertEqual(line.cancel_reason, REASON)
        self.assertEqual(line.cancelled_by, self.mgr)
        self.assertIsNotNone(line.cancelled_at)

    def test_cancel_keeps_the_approved_quantity_as_history(self):
        """approved_qty is the record of what the manager had approved
        before withdrawing it. It stays; the aggregates exclude the line
        by status."""
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        cancel_approved_part_request(
            line=line, manager=self.mgr, reason=REASON,
        )
        line.refresh_from_db()
        self.assertEqual(line.approved_qty, Decimal("10"))

    def test_cancel_releases_the_reservation(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        cancel_approved_part_request(
            line=line, manager=self.mgr, reason=REASON,
        )
        inv = self.part.inventory_items.first()
        self.assertEqual(inv.compute_quantity_reserved(), Decimal("0"))

    def test_cancel_drops_the_line_out_of_the_committed_cost(self):
        from maintenance.cost_ledger import CostLedgerService

        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        CostLedgerService._refresh_wo_cache(self.wo.pk)
        from maintenance.models import WorkOrderCost
        woc = WorkOrderCost.objects.get(work_order=self.wo)
        self.assertGreater(woc.committed_material_cost, Decimal("0"))

        cancel_approved_part_request(
            line=line, manager=self.mgr, reason=REASON,
        )
        woc.refresh_from_db()
        self.assertEqual(woc.committed_material_cost, Decimal("0"))

    def test_cancel_frees_the_stock_for_another_work_order(self):
        """The freed units must reach a work order that is waiting for
        the same part, not sit idle."""
        other_wo = _make_wo(self.tech, self.mgr, suffix="-2")
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        other_line = _make_line(
            other_wo, self.part, 10, self.tech, self.mgr, status="approved",
        )
        other_line.allocated_qty = Decimal("0")
        other_line.save(update_fields=["allocated_qty"])

        cancel_approved_part_request(
            line=line, manager=self.mgr, reason=REASON,
        )
        other_line.refresh_from_db()
        self.assertEqual(other_line.allocated_qty, Decimal("10"))


class ReplaceApprovedPartTests(AmendmentTestBase):
    def setUp(self):
        super().setUp()
        self.new_part, _ = _make_part("AMD-NEW", on_hand=Decimal("20"))
        self.line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(self.line, 10)

    def test_replace_cancels_the_old_line(self):
        replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        self.line.refresh_from_db()
        self.assertEqual(self.line.status, PartIssueLine.Status.CANCELLED)
        self.assertIn("AMD-NEW", self.line.cancel_reason)

    def test_replace_creates_an_approved_line_for_the_new_part(self):
        new_line = replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        self.assertEqual(new_line.part, self.new_part)
        # The stock covers it in full, so the line lands in ALLOCATED —
        # the same state a normally approved line reaches when the
        # warehouse has the parts on the shelf.
        self.assertEqual(new_line.status, PartIssueLine.Status.ALLOCATED)
        self.assertEqual(new_line.approved_qty, Decimal("4"))
        self.assertEqual(new_line.requested_qty, Decimal("4"))
        self.assertEqual(new_line.approved_by, self.mgr)

    def test_replace_keeps_the_original_request_visible(self):
        """Soft replace: the old line is not mutated, so the record of
        what the technician asked for survives."""
        new_line = replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        self.assertEqual(new_line.previous_attempt_id, self.line.pk)
        self.line.refresh_from_db()
        self.assertEqual(self.line.replaced_by_id, new_line.pk)
        self.assertEqual(self.line.part, self.part,
                         "the old line still points at the original part")

    def test_replace_inherits_the_activity(self):
        """Both lines stay one logical maintenance activity."""
        self.line.activity_label = "Bearing replacement — motor 3"
        self.line.save(update_fields=["activity_label"])

        new_line = replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        self.assertEqual(new_line.activity_uuid, self.line.activity_uuid)
        self.assertEqual(new_line.activity_label, "Bearing replacement — motor 3")

    def test_replace_keeps_the_original_requester(self):
        new_line = replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        self.assertEqual(new_line.requested_by, self.tech)

    def test_replace_releases_the_old_reservation(self):
        replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        inv = self.part.inventory_items.first()
        self.assertEqual(inv.compute_quantity_reserved(), Decimal("0"))

    def test_replace_allocates_the_new_part(self):
        new_line = replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        new_line.refresh_from_db()
        self.assertEqual(new_line.allocated_qty, Decimal("4"))

    def test_replace_is_refused_when_the_new_part_already_has_an_active_line(self):
        """The unique_active_pil_per_wo_part constraint allows only one
        active line per (work order, part)."""
        _make_line(self.wo, self.new_part, 2, self.tech, self.mgr)
        with self.assertRaises(ValueError):
            replace_approved_part_request(
                line=self.line, manager=self.mgr,
                new_part=self.new_part, new_quantity=Decimal("4"),
                reason=REASON,
            )

    def test_replace_with_the_same_part_is_refused(self):
        with self.assertRaises(ValueError):
            replace_approved_part_request(
                line=self.line, manager=self.mgr,
                new_part=self.part, new_quantity=Decimal("4"),
                reason=REASON,
            )

    def test_replace_raises_a_shortage_when_the_new_part_is_short(self):
        scarce, _ = _make_part("AMD-SCARCE", on_hand=Decimal("1"))
        new_line = replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=scarce, new_quantity=Decimal("10"),
            reason=REASON,
        )
        new_line.refresh_from_db()
        self.assertIsNotNone(new_line.related_shortage_report_id)
        report = new_line.related_shortage_report
        self.assertEqual(report.status, PartShortageReport.Status.PENDING_REVIEW)
        self.assertEqual(report.qty_requested, Decimal("10"))

    def test_replace_writes_an_audit_entry(self):
        replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        entry = AuditEntry.objects.filter(
            action="part_request_replaced", object_id=str(self.wo.pk),
        ).first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.payload["old_part"], "AMD-PART")
        self.assertEqual(entry.payload["new_part"], "AMD-NEW")

    def test_replace_keeps_the_work_order_waiting_on_a_part(self):
        """Cancelling the old line cancels its PART blocker, so the
        replacement must open one of its own — otherwise the work order
        stops showing that it is waiting for parts."""
        from maintenance.models import WorkOrderBlocker

        replace_approved_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("4"),
            reason=REASON,
        )
        open_blockers = WorkOrderBlocker.objects.filter(
            work_order=self.wo,
            kind=WorkOrderBlocker.Kind.PART,
            status=WorkOrderBlocker.Status.OPEN,
        )
        self.line.refresh_from_db()
        self.assertEqual(open_blockers.count(), 1)
        self.assertEqual(open_blockers.first().object_id, self.line.replaced_by_id)


class ShortageInteractionTests(AmendmentTestBase):
    """A line that carries a shortage report has to move together with it."""

    def _attach_shortage(self, line, qty_requested=Decimal("20"),
                         usable=Decimal("5"), status=PartShortageReport.Status.PENDING_REVIEW):
        from django.contrib.contenttypes.models import ContentType
        from maintenance.models import WorkOrder

        report = PartShortageReport.objects.create(
            content_type=ContentType.objects.get_for_model(WorkOrder),
            object_id=self.wo.pk,
            work_order=self.wo,
            part=line.part,
            qty_requested=qty_requested,
            qty_issued=Decimal("0"),
            shortage_qty=qty_requested - usable,
            available_qty_snapshot=usable,
            reserved_qty_snapshot=Decimal("0"),
            usable_qty_snapshot=usable,
            machine_criticality_snapshot="",
            part_criticality_snapshot="",
            wo_priority_snapshot="",
            reason="",
            is_emergency=False,
            reported_by=self.tech,
            status=status,
        )
        line.related_shortage_report = report
        line.save(update_fields=["related_shortage_report"])
        return report

    def test_reduce_rebases_a_pending_shortage_report(self):
        """The manager realises the work order needs 4, not 20. The
        report's total moves with the line so the books still balance."""
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(line)

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        report.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(report.qty_requested, Decimal("4"))
        self.assertEqual(line.approved_qty, Decimal("4"))

    def test_reduce_is_refused_once_the_shortage_decision_is_locked(self):
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(
            line, status=PartShortageReport.Status.IN_FULFILLMENT,
        )
        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("4"), reason=REASON,
            )

    def test_reduce_with_an_existing_decision_needs_a_new_split(self):
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(
            line, status=PartShortageReport.Status.APPROVED,
        )
        PartShortageDecision.objects.create(
            report=report,
            decision_type=PartShortageDecision.DecisionType.APPROVE,
            approved_issue_qty=Decimal("5"),
            approved_procurement_qty=Decimal("15"),
            rejected_qty=Decimal("0"),
            decided_by=self.mgr,
        )

        with self.assertRaises(ValueError):
            reduce_approved_part_request(
                line=line, manager=self.mgr,
                new_approved_qty=Decimal("4"), reason=REASON,
            )

    def test_reduce_with_a_new_split_keeps_the_books_balanced(self):
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(
            line, status=PartShortageReport.Status.APPROVED,
        )
        PartShortageDecision.objects.create(
            report=report,
            decision_type=PartShortageDecision.DecisionType.APPROVE,
            approved_issue_qty=Decimal("5"),
            approved_procurement_qty=Decimal("15"),
            rejected_qty=Decimal("0"),
            decided_by=self.mgr,
        )

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
            shortage_split=(Decimal("4"), Decimal("0"), Decimal("0")),
        )
        report.refresh_from_db()
        decision = report.decision
        self.assertEqual(report.qty_requested, Decimal("4"))
        self.assertEqual(
            decision.approved_issue_qty
            + decision.approved_procurement_qty
            + decision.rejected_qty,
            report.qty_requested,
            "issue + procure + reject must still equal the report total",
        )
        self.assertEqual(decision.approved_procurement_qty, Decimal("0"))

    def test_cancel_retires_the_shortage_report(self):
        """A withdrawn part must not leave a live shortage holding
        reservations and a Purchase Request."""
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(line)

        cancel_approved_part_request(
            line=line, manager=self.mgr, reason=REASON,
        )
        report.refresh_from_db()
        self.assertIn(
            report.status,
            {
                PartShortageReport.Status.REJECTED,
                PartShortageReport.Status.CLOSED,
            },
            f"the shortage should be retired, got {report.status}",
        )

    def test_reduce_recomputes_the_shortage_gap(self):
        """Cutting the need below what is on the shelf leaves no gap."""
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(line, qty_requested=Decimal("20"),
                                       usable=Decimal("5"))

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
        )
        report.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(report.shortage_qty, Decimal("0"))
        self.assertEqual(line.shortage_qty, Decimal("0"))

    def test_reduce_keeps_the_gap_when_the_need_is_still_short(self):
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(line, qty_requested=Decimal("20"),
                                       usable=Decimal("5"))

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("12"), reason=REASON,
        )
        report.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(report.shortage_qty, Decimal("7"))
        self.assertEqual(line.shortage_qty, Decimal("7"))

    def test_reduce_moves_the_line_shortage_to_the_procure_bucket(self):
        """Once a decision exists, the line's shortage_qty is the
        procure bucket — the same convention create_shortage_decision
        uses."""
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        report = self._attach_shortage(
            line, status=PartShortageReport.Status.APPROVED,
        )
        PartShortageDecision.objects.create(
            report=report,
            decision_type=PartShortageDecision.DecisionType.APPROVE,
            approved_issue_qty=Decimal("5"),
            approved_procurement_qty=Decimal("15"),
            rejected_qty=Decimal("0"),
            decided_by=self.mgr,
        )

        reduce_approved_part_request(
            line=line, manager=self.mgr,
            new_approved_qty=Decimal("4"), reason=REASON,
            shortage_split=(Decimal("4"), Decimal("0"), Decimal("0")),
        )
        line.refresh_from_db()
        self.assertEqual(line.shortage_qty, Decimal("0"))
        self.assertEqual(line.approved_qty, Decimal("4"))


class AmendmentViewTests(AmendmentTestBase):
    """The manager-facing endpoints."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.mgr)

    def test_reduce_endpoint(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        url = reverse("work_order_reduce_part_line",
                      kwargs={"pk": self.wo.pk, "line_id": line.pk})
        response = self.client.post(url, {"new_qty": "4", "reason": REASON})
        self.assertEqual(response.status_code, 302)
        line.refresh_from_db()
        self.assertEqual(line.approved_qty, Decimal("4"))

    def test_reduce_endpoint_rejects_a_short_reason(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        url = reverse("work_order_reduce_part_line",
                      kwargs={"pk": self.wo.pk, "line_id": line.pk})
        self.client.post(url, {"new_qty": "4", "reason": "short"})
        line.refresh_from_db()
        self.assertEqual(line.approved_qty, Decimal("10"),
                         "a rejected form must not change the line")

    def test_replace_endpoint(self):
        new_part, _ = _make_part("AMD-VIEW", on_hand=Decimal("20"))
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        url = reverse("work_order_replace_part_line",
                      kwargs={"pk": self.wo.pk, "line_id": line.pk})
        response = self.client.post(url, {
            "part": new_part.pk, "quantity": "4", "reason": REASON,
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            PartIssueLine.objects.filter(
                work_order=self.wo, part=new_part,
                status__in=["approved", "allocated"],
            ).exists()
        )

    def test_a_technician_cannot_amend(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        self.client.force_login(self.tech)
        url = reverse("work_order_reduce_part_line",
                      kwargs={"pk": self.wo.pk, "line_id": line.pk})
        self.client.post(url, {"new_qty": "4", "reason": REASON})
        line.refresh_from_db()
        self.assertEqual(line.approved_qty, Decimal("10"))


class AmendmentPanelTests(AmendmentTestBase):
    """The manager's work-order page offers the amendment actions."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.mgr)

    def test_the_panel_offers_adjust_and_replace(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)

        response = self.client.get(
            reverse("work_order_detail", kwargs={"pk": self.wo.pk})
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(
            reverse("work_order_reduce_part_line",
                    kwargs={"pk": self.wo.pk, "line_id": line.pk}),
            html,
        )
        self.assertIn(
            reverse("work_order_replace_part_line",
                    kwargs={"pk": self.wo.pk, "line_id": line.pk}),
            html,
        )
        self.assertIn("Adjust qty", html)
        self.assertIn("Replace part", html)

    def test_the_panel_shows_the_current_total_not_the_approved_qty(self):
        """On a shortage-backed line the number to edit is the report's
        total, not the line's approved (issue) quantity."""
        line = _make_line(self.wo, self.part, 20, self.tech, self.mgr)
        self._reserve(line, 20)

        from django.contrib.contenttypes.models import ContentType
        from maintenance.models import WorkOrder

        report = PartShortageReport.objects.create(
            content_type=ContentType.objects.get_for_model(WorkOrder),
            object_id=self.wo.pk,
            work_order=self.wo,
            part=line.part,
            qty_requested=Decimal("20"),
            qty_issued=Decimal("0"),
            shortage_qty=Decimal("15"),
            available_qty_snapshot=Decimal("5"),
            reserved_qty_snapshot=Decimal("0"),
            usable_qty_snapshot=Decimal("5"),
            machine_criticality_snapshot="",
            part_criticality_snapshot="",
            wo_priority_snapshot="",
            reason="",
            is_emergency=False,
            reported_by=self.tech,
            status=PartShortageReport.Status.PENDING_REVIEW,
        )
        line.related_shortage_report = report
        line.save(update_fields=["related_shortage_report"])

        response = self.client.get(
            reverse("work_order_detail", kwargs={"pk": self.wo.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["lines_awaiting_issue"][0]["current_total"],
            Decimal("20"),
        )


class ReplacePendingRequestTests(AmendmentTestBase):
    """A request that has not been approved yet can still have its part
    swapped — the cheapest moment to do it: nothing is approved, nothing
    is reserved, no stock has moved and no cost has been posted."""

    def setUp(self):
        super().setUp()
        self.new_part, _ = _make_part("AMD-SWAP", on_hand=Decimal("20"))
        self.line = _make_line(
            self.wo, self.part, 3, self.tech, self.mgr, status="pending",
        )

    def test_replace_refuses_the_old_request_and_raises_a_new_one(self):
        new_line = replace_pending_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("2"),
            reason=REASON,
        )
        self.line.refresh_from_db()
        self.assertEqual(self.line.status, PartIssueLine.Status.REJECTED)
        self.assertIn("AMD-SWAP", self.line.rejection_reason)
        self.assertIn(REASON, self.line.rejection_reason)

        self.assertEqual(new_line.part, self.new_part)
        self.assertEqual(new_line.status, PartIssueLine.Status.PENDING,
                         "the replacement stays a request — the approval "
                         "gate is not bypassed by a substitution")
        self.assertEqual(new_line.approved_qty, Decimal("0"))
        self.assertEqual(new_line.requested_qty, Decimal("2"))
        self.assertEqual(new_line.quantity, Decimal("2"))

    def test_replace_keeps_the_lineage_and_the_activity(self):
        self.line.activity_label = "Bearing replacement — motor 3"
        self.line.save(update_fields=["activity_label"])

        new_line = replace_pending_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("2"),
            reason=REASON,
        )
        self.assertEqual(new_line.previous_attempt_id, self.line.pk)
        self.assertEqual(new_line.activity_uuid, self.line.activity_uuid)
        self.assertEqual(new_line.activity_label, "Bearing replacement — motor 3")
        self.assertEqual(new_line.requested_by, self.tech)

    def test_replace_touches_no_stock_no_reservation_and_no_cost(self):
        from maintenance.models import CostTransaction

        replace_pending_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("2"),
            reason=REASON,
        )
        inv = self.part.inventory_items.first()
        self.assertEqual(inv.quantity_available, Decimal("20"),
                         "no stock moved")
        self.assertEqual(inv.compute_quantity_reserved(), Decimal("0"),
                         "no reservation taken")
        self.assertEqual(
            InventoryReservation.objects.filter(
                status=InventoryReservation.Status.ACTIVE,
            ).count(),
            0,
        )
        self.assertEqual(CostTransaction.objects.count(), 0, "no cost posted")

    def test_replace_is_refused_when_the_new_part_is_already_active(self):
        """unique_active_pil_per_wo_part allows only one active line per
        (work order, part)."""
        _make_line(self.wo, self.new_part, 2, self.tech, self.mgr)
        with self.assertRaises(ValueError):
            replace_pending_part_request(
                line=self.line, manager=self.mgr,
                new_part=self.new_part, new_quantity=Decimal("2"),
                reason=REASON,
            )

    def test_replace_is_refused_on_a_line_that_is_not_pending(self):
        other_part, _ = _make_part("AMD-OTHER", on_hand=Decimal("20"))
        line = _make_line(self.wo, other_part, 3, self.tech, self.mgr)
        with self.assertRaises(ValueError):
            replace_pending_part_request(
                line=line, manager=self.mgr,
                new_part=self.new_part, new_quantity=Decimal("2"),
                reason=REASON,
            )

    def test_replace_with_the_same_part_is_refused(self):
        with self.assertRaises(ValueError):
            replace_pending_part_request(
                line=self.line, manager=self.mgr,
                new_part=self.part, new_quantity=Decimal("2"),
                reason=REASON,
            )

    def test_the_dispatcher_picks_the_path_by_status(self):
        """One entry point, two behaviours."""
        pending_new = replace_part_request(
            line=self.line, manager=self.mgr,
            new_part=self.new_part, new_quantity=Decimal("2"),
            reason=REASON,
        )
        self.assertEqual(pending_new.status, PartIssueLine.Status.PENDING)

        approved = _make_line(self.wo, self.part, 4, self.tech, self.mgr)
        self._reserve(approved, 4)
        # A different target part: the pending replacement above already
        # holds AMD-SWAP on this work order, and only one active line per
        # (work order, part) is allowed.
        third_part, _ = _make_part("AMD-THIRD", on_hand=Decimal("20"))
        approved_new = replace_part_request(
            line=approved, manager=self.mgr,
            new_part=third_part, new_quantity=Decimal("3"),
            reason=REASON,
        )
        self.assertEqual(approved_new.approved_qty, Decimal("3"))
        self.assertNotEqual(approved_new.status, PartIssueLine.Status.PENDING)
        approved.refresh_from_db()
        self.assertEqual(approved.status, PartIssueLine.Status.CANCELLED)


class AmendmentActionsColumnTests(AmendmentTestBase):
    """The parts table carries the amendment controls, so a manager sees
    what they can do to every line rather than hunting for a panel."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.mgr)

    def _render(self):
        return self.client.get(
            reverse("work_order_detail", kwargs={"pk": self.wo.pk})
        ).content.decode()

    def test_the_actions_column_is_there_for_a_manager(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        html = self._render()
        self.assertIn("Adjust qty", html)
        self.assertIn("Replace part", html)
        self.assertIn(
            reverse("work_order_reduce_part_line",
                    kwargs={"pk": self.wo.pk, "line_id": line.pk}),
            html,
        )
        self.assertIn(
            reverse("work_order_replace_part_line",
                    kwargs={"pk": self.wo.pk, "line_id": line.pk}),
            html,
        )

    def test_the_actions_column_is_absent_for_a_technician(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        self.client.force_login(self.tech)
        html = self._render()
        self.assertNotIn(
            reverse("work_order_reduce_part_line",
                    kwargs={"pk": self.wo.pk, "line_id": line.pk}),
            html,
        )
        self.assertNotIn(
            reverse("work_order_replace_part_line",
                    kwargs={"pk": self.wo.pk, "line_id": line.pk}),
            html,
        )
        self.assertNotIn("Adjust qty", html)

    def test_an_issued_line_says_why_it_cannot_be_amended(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        line.issued_qty = Decimal("10")
        line.status = PartIssueLine.Status.ISSUED
        line.save(update_fields=["issued_qty", "status"])
        html = self._render()
        self.assertIn("not amendable", html)
        self.assertNotIn("Adjust qty", html)

    def test_a_pending_line_offers_a_replacement(self):
        _make_line(self.wo, self.part, 3, self.tech, self.mgr, status="pending")
        html = self._render()
        self.assertIn("Replace part", html)
        self.assertIn("Decide above", html)

    def test_the_table_does_not_leak_template_markup(self):
        """A `{# ... #}` comment that does not close on its own line renders
        as literal text, so the parts table must never show the source."""
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        html = self._render()
        self.assertNotIn("{#", html)
        self.assertNotIn("#}", html)

    def test_a_pending_line_prefills_the_requested_quantity(self):
        """A request that has not been approved yet has no approved
        quantity — the form must offer the quantity the technician asked
        for, not zero."""
        import re

        _make_line(self.wo, self.part, 3, self.tech, self.mgr, status="pending")
        html = self._render()
        m = re.search(r'name="quantity"[^>]*value="([^"]*)"', html)
        self.assertIsNotNone(m, "the replace form should carry a quantity")
        self.assertEqual(Decimal(m.group(1)), Decimal("3"))


class ArabicNumberInputTests(AmendmentTestBase):
    """A number input's value must be a plain number the browser can
    parse.

    Django renders a Decimal through the active locale, and the Arabic
    locale uses "," as the decimal separator — so 2.000 becomes "2,000".
    The browser cannot parse that, so it discards the value: the field
    reads empty and submitting it sends nothing. The English locale has
    the same problem for any value with a thousands separator.
    """

    def setUp(self):
        super().setUp()
        self.client.force_login(self.mgr)

    def _number_input_values(self, html):
        import re

        values = []
        for tag in re.findall(r"<input\b[^>]*>", html):
            if 'type="number"' not in tag:
                continue
            m = re.search(r'value="([^"]*)"', tag)
            if m:
                values.append(m.group(1))
        return values

    def _hidden_quantity_values(self, html):
        """The warehouse-issue button carries the quantity in a hidden
        input, and the server parses it with Decimal() — so in Arabic the
        manager could not issue a part from stock at all."""
        import re

        values = []
        for tag in re.findall(r"<input\b[^>]*>", html):
            if 'type="hidden"' not in tag:
                continue
            if not re.search(r'name="(qty|quantity|amount)"', tag):
                continue
            m = re.search(r'value="([^"]*)"', tag)
            if m:
                values.append(m.group(1))
        return values

    def _render_in(self, language):
        from django.utils import translation

        with translation.override(language):
            return self.client.get(
                reverse("work_order_detail", kwargs={"pk": self.wo.pk})
            ).content.decode()

    def test_the_number_inputs_are_parseable_in_arabic(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        html = self._render_in("ar")
        values = self._number_input_values(html)
        self.assertTrue(values, "the page should carry number inputs")
        for value in values:
            self.assertRegex(
                value, r"^-?\d+(\.\d+)?$",
                f"number input value {value!r} is not a plain number — "
                "the browser cannot parse it",
            )

    def test_the_hidden_quantities_are_parseable_in_arabic(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        html = self._render_in("ar")
        values = self._hidden_quantity_values(html)
        self.assertTrue(values, "the page should carry a hidden quantity")
        for value in values:
            self.assertRegex(
                value, r"^-?\d+(\.\d+)?$",
                f"hidden quantity {value!r} is not a plain number — "
                "the server cannot parse it",
            )

    def test_the_number_inputs_are_parseable_in_english(self):
        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        self._reserve(line, 10)
        html = self._render_in("en")
        for value in self._number_input_values(html):
            self.assertRegex(value, r"^-?\d+(\.\d+)?$")
        for value in self._hidden_quantity_values(html):
            self.assertRegex(value, r"^-?\d+(\.\d+)?$")


class DirectIssueStatusTests(AmendmentTestBase):
    """The manager's direct issue deducts the stock and posts the cost in
    one step, so the line must read ISSUED — an APPROVED line looked
    amendable when it was not, and it blocked the same part being
    requested again on that work order."""

    def test_direct_issue_produces_an_issued_line(self):
        from inventory.services import issue_part_to_work_order

        ok, result = issue_part_to_work_order(
            wo=self.wo, part=self.part, quantity=Decimal("2"),
            unit_cost=Decimal("10.00"), invoice_ref="", supplier_name="",
            issued_by=self.mgr,
        )
        self.assertTrue(ok, result)
        line = PartIssueLine.objects.get(work_order=self.wo, part=self.part)
        self.assertEqual(line.status, PartIssueLine.Status.ISSUED)
        self.assertEqual(line.issued_qty, Decimal("2"))
        self.assertEqual(line.approved_qty, Decimal("2"))

    def test_an_issued_line_is_not_an_open_request_any_more(self):
        """ACTIVE_REQUEST_STATUSES is what stops the same part being
        requested twice on one work order."""
        from inventory.results import ACTIVE_REQUEST_STATUSES

        from inventory.services import issue_part_to_work_order

        issue_part_to_work_order(
            wo=self.wo, part=self.part, quantity=Decimal("2"),
            unit_cost=Decimal("10.00"), invoice_ref="", supplier_name="",
            issued_by=self.mgr,
        )
        line = PartIssueLine.objects.get(work_order=self.wo, part=self.part)
        self.assertNotIn(line.status, ACTIVE_REQUEST_STATUSES)
        self.assertFalse(
            PartIssueLine.objects.filter(
                work_order=self.wo, part=self.part,
                status__in=ACTIVE_REQUEST_STATUSES,
            ).exists()
        )


class RepairIssuedPartLinesCommandTests(AmendmentTestBase):
    """The repair command corrects the status label of lines whose stock
    was issued but which still read approved/allocated."""

    def _make_wrong_line(self):
        line = _make_line(self.wo, self.part, 1, self.tech, self.mgr)
        line.issued_qty = Decimal("1")
        line.status = PartIssueLine.Status.APPROVED
        line.save(update_fields=["issued_qty", "status"])
        return line

    def test_dry_run_changes_nothing(self):
        from django.core.management import call_command

        line = self._make_wrong_line()
        call_command("repair_issued_part_lines", "--dry-run", verbosity=0)
        line.refresh_from_db()
        self.assertEqual(line.status, PartIssueLine.Status.APPROVED)

    def test_it_sets_the_status_to_issued_and_audits_it(self):
        from django.core.management import call_command

        from maintenance.models import AuditEntry

        line = self._make_wrong_line()
        call_command("repair_issued_part_lines", verbosity=0)
        line.refresh_from_db()
        self.assertEqual(line.status, PartIssueLine.Status.ISSUED)
        self.assertTrue(
            AuditEntry.objects.filter(
                action="part_line_status_repaired",
                object_id=str(self.wo.pk),
            ).exists()
        )

    def test_it_leaves_a_partially_issued_line_alone(self):
        """A partially issued line still has a remainder in the warehouse
        queue — moving it would strand that remainder."""
        from django.core.management import call_command

        line = _make_line(self.wo, self.part, 10, self.tech, self.mgr)
        line.issued_qty = Decimal("4")
        line.status = PartIssueLine.Status.APPROVED
        line.save(update_fields=["issued_qty", "status"])
        call_command("repair_issued_part_lines", verbosity=0)
        line.refresh_from_db()
        self.assertEqual(line.status, PartIssueLine.Status.APPROVED)

    def test_it_leaves_an_issued_line_alone(self):
        from django.core.management import call_command

        line = _make_line(self.wo, self.part, 1, self.tech, self.mgr)
        line.issued_qty = Decimal("1")
        line.status = PartIssueLine.Status.ISSUED
        line.save(update_fields=["issued_qty", "status"])
        call_command("repair_issued_part_lines", verbosity=0)
        line.refresh_from_db()
        self.assertEqual(line.status, PartIssueLine.Status.ISSUED)
