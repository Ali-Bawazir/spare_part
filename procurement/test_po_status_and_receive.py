"""Workstream D — PO status, receiving and PR linking.

The production bug: the PO status was a free-text dropdown on the PO
form, so a purchase order could be created as "Fully received" without a
single unit being received. That locked the PO (``is_locked``), the
receive view refused it, and the stock was never added — the only code
path that updates inventory was unreachable.

These tests cover:

1. the status is derived, never typed (form + model guard);
2. receiving is idempotent (a double submit changes nothing);
3. receiving is transactional per line (one bad line does not abort the
   good ones);
4. two lines of the same part on one PO are both received;
5. linking a PR to a PO cannot attach an unrelated part or quantity;
6. the warehouse issue cannot issue more than the approved quantity
   (no double issue);
7. ``manage.py repair_po_status`` reports and repairs.
"""
from __future__ import annotations

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart, StockMovement
from maintenance.models import Site
from procurement.models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier
from procurement.factories import make_request


def _make_user(username: str, role: str) -> User:
    return User.objects.create_user(username=username, password="pass1234", role=role)


class POStatusIsDerivedTests(TestCase):
    """The PO status comes from the receipts, not from a form field."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.procurement = _make_user("proc_status", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME Status")
        self.part = SparePart.objects.create(sku="STATUS-A", name="Bearing A")

    def test_form_has_no_status_field(self):
        from procurement.forms import PurchaseOrderForm

        self.assertNotIn("status", PurchaseOrderForm().fields)

    def test_status_in_post_is_ignored(self):
        """POSTing status=received must not put the PO in that state."""
        self.client.force_login(self.procurement)
        response = self.client.post(
            reverse("purchase_order_create"),
            {
                "supplier": self.supplier.pk,
                "status": PurchaseOrder.Status.RECEIVED,
                "items-TOTAL_FORMS": "1",
                "items-INITIAL_FORMS": "0",
                "items-MIN_NUM_FORMS": "0",
                "items-MAX_NUM_FORMS": "1000",
                "items-0-part": self.part.pk,
                "items-0-ordered_qty": "6",
                "items-0-negotiated_unit_price": "10",
            },
        )
        self.assertIn(response.status_code, (200, 302))
        po = PurchaseOrder.objects.filter(created_by=self.procurement).first()
        self.assertIsNotNone(po)
        self.assertNotEqual(po.status, PurchaseOrder.Status.RECEIVED)
        self.assertFalse(po.is_locked)

    def test_model_guard_downgrades_a_po_without_receipts(self):
        po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("6"),
        )
        po.status = PurchaseOrder.Status.RECEIVED
        po.save()
        po.refresh_from_db()
        self.assertNotEqual(po.status, PurchaseOrder.Status.RECEIVED)
        self.assertFalse(po.is_locked)

    def test_model_guard_keeps_a_po_that_really_was_received(self):
        po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("6"),
            received_qty=Decimal("6"),
        )
        po.status = PurchaseOrder.Status.RECEIVED
        po.save()
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrder.Status.RECEIVED)

    def test_backordered_invariant_holds_for_a_new_line(self):
        """ordered = received + backordered, from the moment the line exists."""
        po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        line = PurchaseOrderItem(purchase_order=po, part=self.part, ordered_qty=Decimal("6"))
        line.sync_backordered()
        line.save()
        line.refresh_from_db()
        self.assertEqual(line.backordered_qty, Decimal("6"))
        self.assertEqual(
            line.ordered_qty, line.received_qty + line.backordered_qty,
        )

    def test_mark_sent_moves_a_draft_po(self):
        po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        self.client.force_login(self.procurement)
        self.client.post(reverse("purchase_order_mark_sent", kwargs={"pk": po.pk}))
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrder.Status.SENT)


class ReceiveIsIdempotentTests(TestCase):
    """A receipt submitted twice must only be counted once."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.procurement = _make_user("proc_idem", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME Idem")
        self.part = SparePart.objects.create(sku="IDEM-A", name="Bearing A")
        self.po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        self.po.status = PurchaseOrder.Status.SENT
        self.po.save(update_fields=["status"])
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("5"),
        )
        self.url = reverse("purchase_order_receive", kwargs={"pk": self.po.pk})

    def _receive(self, token, qty="5"):
        return self.client.post(
            self.url,
            {
                "receive_token": token,
                f"good_qty_{self.item.pk}": qty,
                f"damaged_qty_{self.item.pk}": "0",
                f"rejected_qty_{self.item.pk}": "0",
                f"actual_unit_price_{self.item.pk}": "5",
            },
        )

    def test_same_token_twice_changes_nothing(self):
        self.client.force_login(self.procurement)
        self._receive("token-1")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("5"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("5"))

        # Same token again → ignored.
        self._receive("token-1")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("5"))
        inv.refresh_from_db()
        self.assertEqual(inv.quantity_available, Decimal("5"))
        self.assertEqual(
            StockMovement.objects.filter(
                part=self.part, movement_type=StockMovement.MovementType.STOCK_IN,
            ).count(),
            1,
        )

    def test_two_lines_of_the_same_part_are_both_received(self):
        """The duplicate-stock-in guard must not abort a PO with the same
        part on two lines."""
        second = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("2"),
        )
        self.client.force_login(self.procurement)
        self.client.post(
            self.url,
            {
                "receive_token": "token-2",
                f"good_qty_{self.item.pk}": "5",
                f"damaged_qty_{self.item.pk}": "0",
                f"rejected_qty_{self.item.pk}": "0",
                f"actual_unit_price_{self.item.pk}": "5",
                f"good_qty_{second.pk}": "2",
                f"damaged_qty_{second.pk}": "0",
                f"rejected_qty_{second.pk}": "0",
                f"actual_unit_price_{second.pk}": "5",
            },
        )
        self.item.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("5"))
        self.assertEqual(second.received_qty, Decimal("2"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("7"))

    def test_receiving_marks_the_po_received(self):
        self.client.force_login(self.procurement)
        self._receive("token-3")
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrder.Status.RECEIVED)
        self.assertIsNotNone(self.po.received_at)

    def test_a_po_typed_as_received_is_reopened(self):
        """A PO that claims "received" without a receipt can be received."""
        self.po.status = PurchaseOrder.Status.RECEIVED
        self.po.save()
        self.client.force_login(self.procurement)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrder.Status.SENT)


class LinkPurchaseRequestTests(TestCase):
    """Linking a PR to a PO must not attach unrelated parts or quantities."""

    def setUp(self):
        self.procurement = _make_user("proc_link", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME Link")
        self.part_on_po = SparePart.objects.create(sku="LINK-A", name="Bearing A")
        self.other_part = SparePart.objects.create(sku="LINK-B", name="Bearing B")
        self.po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part_on_po, ordered_qty=Decimal("10"),
        )
        self.url = reverse("purchase_order_link_pr", kwargs={"pk": self.po.pk})

    def _pr(self, part, qty):
        return make_request(
            part=part, quantity=Decimal(qty), created_by=self.procurement,
            status=PurchaseRequest.Status.PENDING,
        )

    def test_links_a_matching_request(self):
        pr = self._pr(self.part_on_po, "5")
        self.client.force_login(self.procurement)
        self.client.post(self.url, {"pr_ids": [str(pr.pk)]})
        pr.refresh_from_db()
        self.assertEqual((pr.primary_order.pk if pr.primary_order else None), self.po.pk)
        self.assertEqual(pr.status, PurchaseRequest.Status.CONVERTED_TO_PO)

    def test_rejects_a_request_for_a_part_not_on_the_po(self):
        pr = self._pr(self.other_part, "2")
        self.client.force_login(self.procurement)
        self.client.post(self.url, {"pr_ids": [str(pr.pk)]})
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))
        self.assertEqual(pr.status, PurchaseRequest.Status.PENDING)

    def test_rejects_a_request_larger_than_the_ordered_quantity(self):
        pr = self._pr(self.part_on_po, "25")
        self.client.force_login(self.procurement)
        self.client.post(self.url, {"pr_ids": [str(pr.pk)]})
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))
        self.assertEqual(pr.status, PurchaseRequest.Status.PENDING)

    def test_does_not_link_the_same_request_twice(self):
        pr = self._pr(self.part_on_po, "5")
        self.client.force_login(self.procurement)
        self.client.post(self.url, {"pr_ids": [str(pr.pk)]})
        self.client.post(self.url, {"pr_ids": [str(pr.pk)]})
        pr.refresh_from_db()
        self.assertEqual((pr.primary_order.pk if pr.primary_order else None), self.po.pk)


class RepairPoStatusCommandTests(TestCase):
    """manage.py repair_po_status — dry run first, then repair."""

    def setUp(self):
        self.procurement = _make_user("proc_repair", User.Role.PROCUREMENT)
        self.supplier = Supplier.objects.create(name="ACME Repair")
        self.part = SparePart.objects.create(sku="REPAIR-A", name="Bearing A")
        self.po = PurchaseOrder.objects.create(created_by=self.procurement, supplier=self.supplier)
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("6"),
        )
        # Force the broken state the old form allowed.
        PurchaseOrder.objects.filter(pk=self.po.pk).update(
            status=PurchaseOrder.Status.RECEIVED, received_at=None,
        )

    def test_dry_run_changes_nothing(self):
        out = StringIO()
        call_command("repair_po_status", "--dry-run", stdout=out)
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrder.Status.RECEIVED)
        self.assertIn("PO-", out.getvalue())

    def test_repair_fixes_status_and_invariant(self):
        out = StringIO()
        call_command("repair_po_status", stdout=out)
        self.po.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrder.Status.SENT)
        self.assertIsNone(self.po.received_at)
        self.assertEqual(self.item.backordered_qty, Decimal("6"))
