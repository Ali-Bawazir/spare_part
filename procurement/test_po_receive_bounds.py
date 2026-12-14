"""Receiving goods: what may be received against an order.

The cap that keeps a receipt inside the ordered quantity had a hole:
``if arrived > remaining and remaining > 0`` — so on a line that was
already fully received (nothing left to order) the excess was accepted
and the stock was over-added.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart, StockMovement
from maintenance.models import Site
from procurement.models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier


class ReceiveBoundsTests(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Test Factory", code="TST", is_default=True)
        self.procurement = User.objects.create_user(
            username="rec_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="ACME Rec")
        self.part = SparePart.objects.create(
            sku="REC-PART", name="Received Part",
            avg_cost=Decimal("20"), last_purchase_cost=Decimal("20"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )
        self.po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.SENT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("6"),
        )

    def _receive(self, good, *, token="token-1", **extra):
        payload = {
            "receive_token": token,
            f"good_qty_{self.item.pk}": str(good),
            f"damaged_qty_{self.item.pk}": "0",
            f"rejected_qty_{self.item.pk}": "0",
            f"actual_unit_price_{self.item.pk}": "20",
        }
        payload.update(extra)
        self.client.force_login(self.procurement)
        return self.client.post(
            reverse("purchase_order_receive", kwargs={"pk": self.po.pk}), payload,
        )

    def test_the_ordered_quantity_is_received(self):
        self._receive("6")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("6"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("6"))

    def test_more_than_ordered_is_capped(self):
        self._receive("9")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("6"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("6"))

    def test_a_line_that_is_already_complete_receives_nothing_more(self):
        """The hole: with nothing left to order, the excess was accepted."""
        self.item.received_qty = Decimal("6")
        self.item.save(update_fields=["received_qty"])
        self._receive("2", token="token-2")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("6"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("0"))

    def test_the_same_receipt_token_twice_receives_once(self):
        """A double submit with the same token must not receive twice."""
        self._receive("3", token="token-x")
        self._receive("3", token="token-x")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("3"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("3"))

    def test_the_stock_never_goes_above_what_was_ordered(self):
        self._receive("9")
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertLessEqual(
            inv.quantity_available,
            self.item.ordered_qty,
            "the stock must not exceed what was ordered",
        )
        self.assertEqual(
            StockMovement.objects.filter(
                part=self.part, movement_type=StockMovement.MovementType.STOCK_IN,
            ).count(),
            1,
        )

    def test_a_second_receipt_only_takes_what_is_left(self):
        self._receive("4", token="token-1")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("4"))
        # A second delivery: the page hands out a new token, so it is a
        # different event and is allowed.
        self._receive("4", token="token-2")
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, Decimal("6"))
        inv = Inventory.objects.get(part=self.part, site=self.site)
        self.assertEqual(inv.quantity_available, Decimal("6"))
