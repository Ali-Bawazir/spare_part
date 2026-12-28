"""A purchase request is a document with lines.

The rules these tests hold to:

* a request may carry **several lines**, each for its own part, and the
  request says how far its lines have got;
* a line may be answered by **several orders** — one order for part of
  the demand, another for the rest;
* an order may ask for **more** than the request asked for: the surplus
  is general stock, with a home of its own;
* an order may ask for **less**: the line stays open and can still be
  bought;
* committing a promise (ordered) and receiving the goods (received) are
  **different things**, and the status says which has happened;
* a part of the demand that is already on an order cannot be edited
  away — only the order can release it;
* what has arrived is never rewritten: a receipt, an issue and the cost
  ledger are history.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import SparePart
from maintenance.models import Machine, Site, WorkOrder
from procurement.allocation import (
    AllocationError,
    allocate,
    apply_receipt,
    release_unreceived,
    revise_request_quantity,
)
from procurement.factories import make_line, make_request
from procurement.models import (
    PurchaseOrder,
    PurchaseOrderAllocation,
    PurchaseOrderItem,
    PurchaseRequest,
    PurchaseRequestLine,
    Supplier,
)


def _user(username, role):
    return User.objects.create_user(
        username=username, password="pass1234", role=role,
    )


def _part(sku, name):
    return SparePart.objects.create(
        sku=sku, name=name,
        avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
    )


class RequestLinesTests(TestCase):
    """The request, its lines, and what they say."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = _user("p1_mgr", User.Role.MANAGER)
        self.procurement = _user("p1_proc", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME P1")
        self.machine = Machine.objects.create(name="Press", qr_code="PRESS-P1")
        self.wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.manager,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
        )
        self.part_a = _part("P1-A", "Bearing A")
        self.part_b = _part("P1-B", "Seal B")
        self.part_c = _part("P1-C", "Circlip C")

    def _po(self, part, qty):
        po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        item = PurchaseOrderItem.objects.create(
            purchase_order=po, part=part, ordered_qty=Decimal(qty),
            negotiated_unit_price=Decimal("5.00"),
        )
        return po, item

    # -- several lines -----------------------------------------------------

    def test_a_request_may_carry_several_lines(self):
        """The warehouse keeper's list of parts is one request."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        make_line(
            request=pr, part=self.part_b, quantity=Decimal("4"),
        )
        make_line(
            request=pr, part=self.part_c, quantity=Decimal("6"),
        )
        self.assertEqual(pr.lines.count(), 3)
        self.assertEqual(pr.quantity_requested, Decimal("12"))

    def test_the_request_says_how_far_its_lines_have_got(self):
        """One line on an order, one line not: partly converted."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        second = make_line(
            request=pr, part=self.part_b, quantity=Decimal("4"),
        )
        po, item = self._po(self.part_a, "2")
        allocate(
            item=item, quantity=Decimal("2"), purchase_request=pr,
            purchase_request_line=pr.primary_line,
            actor=self.procurement,
        )
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.PARTIALLY_CONVERTED)
        self.assertEqual(
            pr.primary_line.status, PurchaseRequestLine.Status.ORDERED,
        )
        self.assertEqual(
            second.status, PurchaseRequestLine.Status.PENDING,
        )

    # -- one line, several orders -------------------------------------------

    def test_one_line_may_be_answered_by_several_orders(self):
        """Two orders together cover the demand."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po_a, item_a = self._po(self.part_a, "6")
        po_b, item_b = self._po(self.part_a, "4")
        allocate(
            item=item_a, quantity=Decimal("6"), purchase_request=pr,
            actor=self.procurement,
        )
        allocate(
            item=item_b, quantity=Decimal("4"), purchase_request=pr,
            actor=self.procurement,
        )
        line = pr.primary_line
        self.assertEqual(line.quantity_ordered, Decimal("10"))
        self.assertEqual(line.status, PurchaseRequestLine.Status.ORDERED)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.CONVERTED_TO_PO)

    def test_more_than_the_demand_becomes_general_stock(self):
        """Ordered 15 for a demand of 10: the extra 5 is stock."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "15")
        allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        # What is left of the order is not for the request.
        from procurement.allocation import allocate as allocate_again

        allocate_again(
            item=item, quantity=Decimal("5"), work_order=None,
            purpose=PurchaseOrderAllocation.Purpose.STOCK,
            actor=self.procurement,
        )
        allocations = list(item.allocations.order_by("id"))
        self.assertEqual(len(allocations), 2)
        self.assertEqual(
            allocations[0].purpose,
            PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST,
        )
        self.assertEqual(allocations[0].quantity_allocated, Decimal("10"))
        self.assertEqual(
            allocations[1].purpose, PurchaseOrderAllocation.Purpose.STOCK,
        )
        self.assertEqual(allocations[1].quantity_allocated, Decimal("5"))

    def test_an_order_for_less_leaves_the_line_open(self):
        """Ordered 6 of 10: the rest can still be bought."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "6")
        allocate(
            item=item, quantity=Decimal("6"), purchase_request=pr,
            actor=self.procurement,
        )
        line = pr.primary_line
        self.assertEqual(line.quantity_ordered, Decimal("6"))
        self.assertEqual(
            line.status, PurchaseRequestLine.Status.PARTIALLY_ORDERED,
        )
        self.assertEqual(line.quantity_uncommitted, Decimal("4"))

    def test_an_order_beyond_the_demand_is_refused(self):
        """The request has to be revised before it is over-committed."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "20")
        with self.assertRaises(AllocationError):
            allocate(
                item=item, quantity=Decimal("12"), purchase_request=pr,
                actor=self.procurement,
            )
        # The manager raises the demand, and then it is allowed.
        revise_request_quantity(
            line=pr.primary_line, new_quantity=Decimal("12"),
            actor=self.manager, reason="the need grew",
        )
        allocation = allocate(
            item=item, quantity=Decimal("12"), purchase_request=pr,
            actor=self.procurement,
        )
        self.assertEqual(allocation.quantity_allocated, Decimal("12"))

    # -- ordered is not received -------------------------------------------

    def test_ordered_and_received_are_different_things(self):
        """A promise is not a delivery."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "10")
        allocation = allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        line = pr.primary_line
        self.assertEqual(line.status, PurchaseRequestLine.Status.ORDERED)
        self.assertEqual(line.quantity_received, Decimal("0"))

        apply_receipt(allocation=allocation, quantity=Decimal("4"), actor=self.procurement)
        line.refresh_from_db()
        self.assertEqual(
            line.status, PurchaseRequestLine.Status.PARTIALLY_RECEIVED,
        )
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.PARTIALLY_FULFILLED)

        apply_receipt(allocation=allocation, quantity=Decimal("6"), actor=self.procurement)
        line.refresh_from_db()
        self.assertEqual(line.status, PurchaseRequestLine.Status.RECEIVED)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.FULFILLED)

    def test_a_line_partly_received_is_not_partly_ordered(self):
        """The two states are apart from each other."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "10")
        allocation = allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        apply_receipt(allocation=allocation, quantity=Decimal("4"), actor=self.procurement)
        line = pr.primary_line
        self.assertNotEqual(
            line.status, PurchaseRequestLine.Status.PARTIALLY_ORDERED,
        )
        self.assertEqual(
            line.status, PurchaseRequestLine.Status.PARTIALLY_RECEIVED,
        )

    # -- the demand that is committed cannot be edited away ----------------

    def test_a_committed_quantity_cannot_be_edited_away(self):
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "10")
        allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        with self.assertRaises(AllocationError):
            revise_request_quantity(
                line=pr.primary_line, new_quantity=Decimal("4"),
                actor=self.manager,
            )

    def test_what_arrived_is_never_rewritten(self):
        """Closing an order short does not touch what arrived."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "10")
        allocation = allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        apply_receipt(allocation=allocation, quantity=Decimal("6"), actor=self.procurement)
        release_unreceived(purchase_order=po, actor=self.procurement)
        allocation.refresh_from_db()
        self.assertEqual(allocation.quantity_received, Decimal("6"))
        self.assertEqual(allocation.quantity_allocated, Decimal("6"))
        line = pr.primary_line
        self.assertEqual(line.quantity_received, Decimal("6"))
        self.assertEqual(
            line.status, PurchaseRequestLine.Status.PARTIALLY_RECEIVED,
        )

    def test_a_released_demand_shows_again(self):
        """Nothing arrived: the demand is open for buying again."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po, item = self._po(self.part_a, "10")
        allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        release_unreceived(purchase_order=po, actor=self.procurement)
        line = pr.primary_line
        self.assertEqual(line.status, PurchaseRequestLine.Status.PENDING)
        self.assertEqual(line.quantity_uncommitted, Decimal("10"))
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.PENDING)


class RequestPagesTests(TestCase):
    """The pages show the lines."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = _user("p1m_mgr", User.Role.MANAGER)
        self.part_a = _part("P1P-A", "Bearing A")
        self.part_b = _part("P1P-B", "Seal B")
        self.client.force_login(self.manager)

    def test_the_request_list_shows_every_line(self):
        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        make_line(request=pr, part=self.part_b, quantity=Decimal("4"))
        response = self.client.get(reverse("purchase_list"))
        self.assertEqual(response.status_code, 200)
        rows = response.context["request_rows"]
        # One row per line: a line is a demand, and a demand is what
        # the officer buys.
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            {row["pr"].pk for row in rows}, {pr.pk},
        )

    def test_the_request_detail_shows_the_lines(self):
        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        make_line(request=pr, part=self.part_b, quantity=Decimal("4"))
        response = self.client.get(
            reverse("pr_detail", kwargs={"pk": pr.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["request_lines"]), 2)
        self.assertContains(response, self.part_a.sku)
        self.assertContains(response, self.part_b.sku)

    def test_a_request_is_raised_with_several_lines(self):
        """The form takes several parts at once."""
        response = self.client.post(
            reverse("purchase_create"),
            data={
                "notes": "Restock",
                "lines-TOTAL_FORMS": "2",
                "lines-INITIAL_FORMS": "0",
                "lines-MIN_NUM_FORMS": "0",
                "lines-MAX_NUM_FORMS": "1000",
                "lines-0-part": str(self.part_a.pk),
                "lines-0-quantity": "2",
                "lines-0-work_order": "",
                "lines-0-unit_price": "",
                "lines-0-notes": "",
                "lines-1-part": str(self.part_b.pk),
                "lines-1-quantity": "4",
                "lines-1-work_order": "",
                "lines-1-unit_price": "",
                "lines-1-notes": "",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        pr = PurchaseRequest.objects.order_by("-pk").first()
        self.assertIsNotNone(pr)
        self.assertEqual(pr.lines.count(), 2)
        self.assertEqual(pr.quantity_requested, Decimal("6"))

    def test_an_officer_gives_each_line_its_own_price(self):
        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        second = make_line(request=pr, part=self.part_b, quantity=Decimal("4"))
        response = self.client.post(
            reverse("purchase_officer", kwargs={"pk": pr.pk}),
            data={
                "supplier": "",
                "status": "pending",
                "notes": "",
                "lines-TOTAL_FORMS": "2",
                "lines-INITIAL_FORMS": "2",
                "lines-MIN_NUM_FORMS": "0",
                "lines-MAX_NUM_FORMS": "1000",
                "lines-0-id": str(pr.primary_line.pk),
                "lines-0-part": str(self.part_a.pk),
                "lines-0-quantity": "2",
                "lines-0-unit_price": "10.00",
                "lines-1-id": str(second.pk),
                "lines-1-part": str(self.part_b.pk),
                "lines-1-quantity": "4",
                "lines-1-unit_price": "20.00",
            },
        )
        self.assertEqual(response.status_code, 302)
        pr.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(pr.primary_line.unit_price, Decimal("10.0000"))
        self.assertEqual(second.unit_price, Decimal("20.0000"))


class RequestEditingTests(TestCase):
    """The manager changes what the request asks for."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = _user("p1e_mgr", User.Role.MANAGER)
        self.procurement = _user("p1e_proc", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME P1E")
        self.part_a = _part("P1E-A", "Bearing A")
        self.part_b = _part("P1E-B", "Seal B")
        self.client.force_login(self.manager)

    def test_a_line_can_be_added(self):
        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        response = self.client.post(
            reverse("purchase_request_edit", kwargs={"pk": pr.pk}),
            data={
                "notes": "",
                "lines-TOTAL_FORMS": "2",
                "lines-INITIAL_FORMS": "1",
                "lines-MIN_NUM_FORMS": "0",
                "lines-MAX_NUM_FORMS": "1000",
                "lines-0-id": str(pr.primary_line.pk),
                "lines-0-part": str(self.part_a.pk),
                "lines-0-quantity": "2",
                "lines-0-work_order": "",
                "lines-0-unit_price": "",
                "lines-0-notes": "",
                "lines-1-part": str(self.part_b.pk),
                "lines-1-quantity": "4",
                "lines-1-work_order": "",
                "lines-1-unit_price": "",
                "lines-1-notes": "",
            },
        )
        self.assertIn(response.status_code, (200, 302))
        pr.refresh_from_db()
        self.assertEqual(pr.lines.count(), 2)

    def test_a_committed_quantity_is_not_editable_away(self):
        """The request may not ask for less than is on an order."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        item = PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part_a, ordered_qty=Decimal("10"),
        )
        allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        response = self.client.post(
            reverse("purchase_request_edit", kwargs={"pk": pr.pk}),
            data={
                "notes": "",
                "lines-TOTAL_FORMS": "1",
                "lines-INITIAL_FORMS": "1",
                "lines-MIN_NUM_FORMS": "0",
                "lines-MAX_NUM_FORMS": "1000",
                "lines-0-id": str(pr.primary_line.pk),
                "lines-0-part": str(self.part_a.pk),
                "lines-0-quantity": "4",
                "lines-0-work_order": "",
                "lines-0-unit_price": "",
                "lines-0-notes": "",
            },
        )
        # The edit is refused with a message, and the demand stands.
        self.assertEqual(response.status_code, 302)
        messages = [str(m) for m in response.wsgi_request._messages]
        self.assertTrue(
            any("allocated against this line" in m for m in messages),
            f"the refusal must be said: {messages}",
        )
        pr.refresh_from_db()
        self.assertEqual(pr.primary_line.quantity, Decimal("10"))

    def test_a_request_can_be_withdrawn(self):
        """Withdrawing a request that is on no order."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        response = self.client.post(
            reverse("purchase_request_cancel", kwargs={"pk": pr.pk}),
            data={"reason": "the stock turned up"},
        )
        self.assertEqual(response.status_code, 302)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseRequest.Status.CANCELLED)
        self.assertEqual(
            pr.primary_line.status, PurchaseRequestLine.Status.CANCELLED,
        )

    def test_a_request_on_an_order_is_not_withdrawn(self):
        """The supplier has been asked for it: the order is cancelled."""
        pr = make_request(
            part=self.part_a, quantity=Decimal("10"), created_by=self.manager,
        )
        po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        item = PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part_a, ordered_qty=Decimal("10"),
        )
        allocation = allocate(
            item=item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.procurement,
        )
        response = self.client.post(
            reverse("purchase_request_cancel", kwargs={"pk": pr.pk}),
            data={"reason": "the stock turned up"},
        )
        self.assertEqual(response.status_code, 302)
        pr.refresh_from_db()
        self.assertNotEqual(pr.status, PurchaseRequest.Status.CANCELLED)
        allocation.refresh_from_db()
        self.assertNotEqual(
            allocation.status, PurchaseOrderAllocation.Status.CANCELLED,
        )


class ReconciliationTests(TestCase):
    """The reconciliation command reports; it never repairs."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = _user("p1r_mgr", User.Role.MANAGER)
        self.procurement = _user("p1r_proc", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME P1R")
        self.part_a = _part("P1R-A", "Bearing A")

    def test_it_reports_every_line(self):
        from io import StringIO

        from django.core.management import call_command

        pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        pr2 = make_request(
            part=self.part_a, quantity=Decimal("3"), created_by=self.manager,
        )
        out = StringIO()
        call_command("reconcile_procurement", stdout=out, stderr=out)
        output = out.getvalue()
        # The command reports the state it finds, and invents nothing.
        self.assertIn("requests         2", output)
        self.assertIn(self.part_a.sku, output)
        self.assertIn("nothing inconsistent found", output)


class LineStateFollowsTheQuantitiesTests(TestCase):
    """The line's own state follows what was promised and what arrived.

    The reconciliation compares a line's stored state with its
    quantities and reports the difference. These are the two ways they
    could drift apart — a demand raised above what is on an order, and
    a promise reduced — and both are now impossible.
    """

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = User.objects.create_user(
            username="p1s_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.procurement = User.objects.create_user(
            username="p1s_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="P1S Supplier")
        self.part = SparePart.objects.create(sku="P1S", name="P1S Part")
        self.pr = make_request(
            part=self.part, quantity=Decimal("10"), created_by=self.manager,
        )
        self.line = self.pr.primary_line
        self.po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("10"),
        )
        self.allocation = allocate(
            item=self.item, quantity=Decimal("10"), purchase_request=self.pr,
            actor=self.procurement,
        )

    def test_raising_the_demand_above_the_order_makes_the_line_partly_ordered(self):
        revise_request_quantity(
            line=self.line, new_quantity=Decimal("15"), actor=self.manager,
            reason="the need grew",
        )
        self.line.refresh_from_db()
        self.assertEqual(
            self.line.status, PurchaseRequestLine.Status.PARTIALLY_ORDERED,
            "a demand above what is on an order is only partly ordered",
        )

    def test_reducing_a_promise_makes_the_line_partly_ordered(self):
        from procurement.allocation import adjust

        adjust(
            allocation=self.allocation, new_quantity=Decimal("4"),
            actor=self.procurement, reason="the supplier will send less",
        )
        self.line.refresh_from_db()
        self.assertEqual(
            self.line.status, PurchaseRequestLine.Status.PARTIALLY_ORDERED,
            "a promise below the demand is only partly ordered",
        )

    def test_a_withdrawn_line_stays_withdrawn(self):
        """The status says withdrawn, and the quantities say so too."""
        from procurement.services import cancel_purchase_request

        # A request that is on no order — nothing is promised for it.
        pr = make_request(
            part=self.part, quantity=Decimal("3"), created_by=self.manager,
        )
        cancel_purchase_request(
            pr=pr, actor=self.manager, reason="the stock turned up",
        )
        self.pr = pr
        self.line = pr.primary_line
        self.line.refresh_from_db()
        self.assertEqual(self.line.status, PurchaseRequestLine.Status.CANCELLED)
        self.assertEqual(
            self.line.derived_status, PurchaseRequestLine.Status.CANCELLED,
            "a withdrawn line derives withdrawn, not pending",
        )
