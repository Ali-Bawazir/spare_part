"""Regression: a request must be raisable with several lines at once.

The create page rendered exactly one row: the formset was built with
`extra=1`, so there was one blank line and no way to ask for another —
while the page's own hint said "add a line for each part". The page
also left the line's hidden id out of the row, which is the one piece
of bookkeeping a formset needs to tell the lines apart; it is harmless
while every line is new, and it is exactly what made the request's
*edit* page refuse every save last time.

The rows left empty are ignored on save: a formset's extra forms are
optional.

Regression: ISSUE-002 — the request page could not offer a second line
Regression: ISSUE-004 — the request page left the line's hidden id out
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
from procurement.models import PurchaseRequest
from procurement.test_form_roundtrip import _Browser


class PurchaseRequestCreatePageTests(TestCase):
    """The page a manager raises a request on."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.manager = User.objects.create_user(
            username="pr_create_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.part = SparePart.objects.create(
            sku="REG-PR-A", name="Regression Request Part A", avg_cost=Decimal("10"),
        )
        self.other = SparePart.objects.create(
            sku="REG-PR-B", name="Regression Request Part B", avg_cost=Decimal("20"),
        )
        for part in (self.part, self.other):
            Inventory.objects.create(
                part=part, site=self.site, quantity_available=Decimal("5"),
            )

    def _page(self):
        self.client.force_login(self.manager)
        return self.client.get(reverse("purchase_create"))

    def test_the_request_page_opens(self):
        self.assertEqual(self._page().status_code, 200)

    def test_the_request_page_offers_a_row_for_each_line(self):
        """One row per part the request may ask for."""
        html = self._page().content.decode()
        rows = set(re.findall(r'name="lines-(\d+)-part"', html))
        self.assertEqual(
            rows, {"0", "1", "2", "3", "4"},
            "the page must offer a row for each part the request may ask for",
        )

    def test_the_page_sends_the_line_id(self):
        """The hidden id is how a formset tells its lines apart."""
        html = self._page().content.decode()
        self.assertIn(
            'name="lines-0-id"', html,
            "the row must carry the line's hidden id — without it the "
            "formset cannot tell the lines apart",
        )

    def test_a_request_with_two_lines_saves(self):
        """Two rows filled in is a request with two lines."""
        self.client.force_login(self.manager)
        page = self.client.get(reverse("purchase_create"))
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        data["lines-0-part"] = str(self.part.pk)
        data["lines-0-quantity"] = "4"
        data["lines-1-part"] = str(self.other.pk)
        data["lines-1-quantity"] = "6"
        posted = self.client.post(reverse("purchase_create"), data=data)
        self.assertEqual(posted.status_code, 302)
        request = PurchaseRequest.objects.get()
        self.assertEqual(request.lines.count(), 2)

    def test_the_rows_left_empty_are_not_lines(self):
        """A row nobody filled in is not a line of the request."""
        self.client.force_login(self.manager)
        page = self.client.get(reverse("purchase_create"))
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        data["lines-0-part"] = str(self.part.pk)
        data["lines-0-quantity"] = "4"
        posted = self.client.post(reverse("purchase_create"), data=data)
        self.assertEqual(posted.status_code, 302)
        request = PurchaseRequest.objects.get()
        self.assertEqual(request.lines.count(), 1)
