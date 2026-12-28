"""Regression: the order page must open, and offer a row for each line.

`purchase_order_create` imported `PurchaseRequestLine` inside the
branch that handles the lines a purchase request answers — a POST-only
branch. Because the name was bound somewhere in the function, Python
treated it as local for the whole function, and the GET path — where
that branch never runs — died with an UnboundLocalError before the
page could be rendered. The page answered 500 from the day the
purchase-request lines landed, and every test *posted* to this view, so
nothing ever took the GET that broke.

A request may hold several parts, and the order that answers it may
carry several lines, so the page shows a row for each. The rows left
empty are ignored on save: a formset's extra forms are optional.

Regression: ISSUE-001 — the order page answered 500
Regression: ISSUE-002 — the page could not offer a second line
Found by /qa on 2026-12-28
Report: .gstack/qa-reports/run-20261228T201404Z/
"""
from __future__ import annotations

import re
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Site
from procurement.models import PurchaseOrder, Supplier
from procurement.test_form_roundtrip import _Browser


class PurchaseOrderCreatePageTests(TestCase):
    """The page an officer raises an order on."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.procurement = User.objects.create_user(
            username="po_create_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="Regression Supplier")
        self.part = SparePart.objects.create(
            sku="REG-A", name="Regression Part A", avg_cost=Decimal("10"),
        )
        self.other = SparePart.objects.create(
            sku="REG-B", name="Regression Part B", avg_cost=Decimal("20"),
        )
        for part in (self.part, self.other):
            Inventory.objects.create(
                part=part, site=self.site, quantity_available=Decimal("5"),
            )

    def _page(self):
        self.client.force_login(self.procurement)
        return self.client.get(reverse("purchase_order_create"))

    def test_the_order_page_opens(self):
        """The page must render. It answered 500 for four days."""
        response = self._page()
        self.assertEqual(response.status_code, 200)

    def test_the_order_page_offers_a_row_for_each_line(self):
        """One row per line the order may carry."""
        html = self._page().content.decode()
        rows = set(re.findall(r'name="items-(\d+)-part"', html))
        self.assertEqual(
            rows, {"0", "1", "2", "3", "4"},
            "the page must offer a row for each line the order may carry",
        )

    def test_an_order_with_two_lines_saves(self):
        """Two rows filled in is an order with two lines."""
        self.client.force_login(self.procurement)
        page = self.client.get(reverse("purchase_order_create"))
        data = _Browser(page).fields("items-TOTAL_FORMS")
        data["supplier"] = str(self.supplier.pk)
        data["items-0-part"] = str(self.part.pk)
        data["items-0-ordered_qty"] = "3"
        data["items-1-part"] = str(self.other.pk)
        data["items-1-ordered_qty"] = "4"
        posted = self.client.post(reverse("purchase_order_create"), data=data)
        self.assertEqual(posted.status_code, 302)
        order = PurchaseOrder.objects.get()
        self.assertEqual(order.items.count(), 2)

    def test_the_rows_left_empty_are_not_lines(self):
        """A row nobody filled in is not a line of the order."""
        self.client.force_login(self.procurement)
        page = self.client.get(reverse("purchase_order_create"))
        data = _Browser(page).fields("items-TOTAL_FORMS")
        data["supplier"] = str(self.supplier.pk)
        data["items-0-part"] = str(self.part.pk)
        data["items-0-ordered_qty"] = "3"
        posted = self.client.post(reverse("purchase_order_create"), data=data)
        self.assertEqual(posted.status_code, 302)
        order = PurchaseOrder.objects.get()
        self.assertEqual(order.items.count(), 1)
