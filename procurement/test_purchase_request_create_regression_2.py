"""Regression: a request must be raisable with several lines at once.

The create page rendered exactly one row and had no way to ask for
another, while the page's own hint said "add a line for each part". The
page now carries the row to copy and the button that copies it, so the
number of lines is the person raising the request to decide — and the
line's hidden id is in the row, which is the one piece of bookkeeping a
formset needs to tell the lines apart. It is harmless while every line is
new, and it is exactly what made the request's *edit* page refuse every
save last time.

The rows nobody fills in cost nothing: a formset's extra forms are
optional, so an empty row is ignored on the save.

Regression: ISSUE-002 — the request page could not offer a second line
Regression: ISSUE-004 — the request page left the line's hidden id out
Found by /qa on 2026-12-28
Report: .gstack/qa-reports/run-20261228T201404Z/
"""
from __future__ import annotations

import pathlib
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Site
from procurement.models import PurchaseRequest
from procurement.test_form_roundtrip import _Browser

FORMSET_JS = (
    pathlib.Path(__file__).resolve().parent.parent
    / "static" / "js" / "mms-formset.js"
)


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

    def test_the_request_page_offers_a_row_to_copy(self):
        """One line to start with, and the button that adds another."""
        html = self._page().content.decode()
        self.assertIn("data-formset-add", html)
        self.assertIn("data-formset-template", html)
        self.assertIn("data-formset-rows", html)
        # The row the button copies carries the formset's placeholder:
        # that is what the button replaces with the number the row will have.
        self.assertIn('name="lines-__prefix__-part"', html)

    def test_the_page_sends_the_line_id(self):
        """The hidden id is how a formset tells its lines apart."""
        html = self._page().content.decode()
        self.assertIn(
            'name="lines-0-id"', html,
            "the row must carry the line's hidden id — without it the "
            "formset cannot tell the lines apart",
        )

    def test_a_request_with_two_lines_saves(self):
        """Two rows filled in is a request with two lines.

        The page shows one line and the browser's button adds the second:
        it copies the row and tells the formset how many rows there are.
        The POST here is what that button produces.
        """
        self.client.force_login(self.manager)
        page = self.client.get(reverse("purchase_create"))
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        data["lines-TOTAL_FORMS"] = "2"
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

    def test_a_line_marked_for_removal_is_not_saved(self):
        """The ✕ marks the row, and the server skips the row it marks.

        The formset carries a DELETE field for every row, and a row that
        is marked for deletion is skipped whole: its errors are ignored
        and it is never saved. That is what lets a line be taken away
        without renumbering the lines around it.
        """
        self.client.force_login(self.manager)
        page = self.client.get(reverse("purchase_create"))
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        data["lines-TOTAL_FORMS"] = "2"
        data["lines-0-part"] = str(self.part.pk)
        data["lines-0-quantity"] = "4"
        data["lines-1-part"] = str(self.other.pk)
        data["lines-1-quantity"] = "6"
        data["lines-1-DELETE"] = "True"
        posted = self.client.post(reverse("purchase_create"), data=data)
        self.assertEqual(posted.status_code, 302)
        request = PurchaseRequest.objects.get()
        self.assertEqual(
            request.lines.count(), 1,
            "a line marked for removal must not be saved",
        )


class FormsetScriptTests(TestCase):
    """The script does what the page promises."""

    def setUp(self):
        self.script = FORMSET_JS.read_text(encoding="utf-8")
        self.manager = User.objects.create_user(
            username="fs_mgr", password="pass1234", role=User.Role.MANAGER,
        )

    def test_the_page_ships_the_script(self):
        self.client.force_login(self.manager)
        html = self.client.get(reverse("purchase_create")).content.decode()
        self.assertIn("mms-formset", html)

    def test_adding_a_line_tells_the_formset_about_it(self):
        """The server counts the rows it is sent."""
        self.assertIn("TOTAL_FORMS", self.script)
        self.assertIn("total.value = String(index + 1)", self.script)

    def test_the_copied_row_is_given_the_number_it_will_have(self):
        """The placeholder in the row's field names becomes the index."""
        self.assertIn("__prefix__", self.script)
        self.assertIn('replace(/__prefix__/g, String(index))', self.script)

    def test_a_line_is_removed_by_marking_it_not_by_renumbering(self):
        """The lines around it keep their names, so the server reads them."""
        self.assertIn("input[name$='-DELETE']", self.script)
        self.assertIn('marker.value = "True"', self.script)

    def test_the_last_line_stays(self):
        """A document always keeps one line."""
        self.assertIn("visible.length <= 1", self.script)
