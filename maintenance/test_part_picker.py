"""The technician's part search.

A catalogue of parts is long — three hundred entries in production —
and a dropdown that long is not a way to find a bearing. The picker
puts a search box above the part select and a short list of matches
under it.

These tests hold down the contract the browser depends on: the search
box is there, every part says what it can be found by, and the select
is still the thing the form posts and the stock card listens to.
"""
from __future__ import annotations

import pathlib
import re

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import SparePart
from maintenance.models import Machine, WorkOrder

PICKER_JS = (
    pathlib.Path(__file__).resolve().parent.parent
    / "static" / "js" / "mms-part-picker.js"
)


class PartPickerMarkupTests(TestCase):
    """The page carries what the picker needs."""

    def setUp(self):
        self.tech = User.objects.create_user(
            username="pp_tech", password="pass1234", role=User.Role.TECHNICIAN,
        )
        self.machine = Machine.objects.create(name="PP Press", qr_code="PP-PRESS")
        self.wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
            assigned_technician=self.tech,
        )
        self.bearing = SparePart.objects.create(
            sku="BR-6306", name="BEARING 6306",
            avg_cost="10", last_purchase_cost="10",
        )
        self.seal = SparePart.objects.create(
            sku="OILSEAL-TC", name="Oilseal Tc-110",
            avg_cost="5", last_purchase_cost="5",
        )

    def _page(self):
        self.client.force_login(self.tech)
        response = self.client.get(
            reverse("work_order_detail", kwargs={"pk": self.wo.pk})
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_page_carries_a_search_box(self):
        html = self._page()
        self.assertIn("data-part-picker", html)
        self.assertIn("data-part-search", html)
        self.assertIn("data-part-results", html)

    def test_every_part_can_be_found_by_its_name_or_its_sku(self):
        html = self._page()
        self.assertIn('data-search="BEARING 6306 BR-6306"', html)
        self.assertIn('data-search="Oilseal Tc-110 OILSEAL-TC"', html)

    def test_the_select_is_still_the_thing_the_form_posts(self):
        html = self._page()
        self.assertIn('id="part-select"', html)
        self.assertIn('name="part"', html)
        self.assertIn("data-part-select", html)

    def test_the_page_says_how_many_parts_there_are(self):
        html = self._page()
        self.assertIn("data-part-count", html)

    def test_the_picker_is_shipped_with_the_page(self):
        html = self._page()
        # The script is served under a hashed name, so the name is what
        # is checked, not the whole file name.
        self.assertIn("mms-part-picker", html)


class PartPickerScriptTests(TestCase):
    """The script does what the page promises."""

    def setUp(self):
        self.script = PICKER_JS.read_text(encoding="utf-8")

    def test_a_selection_that_no_longer_matches_is_cleared(self):
        """The form must never submit a part nobody picked."""
        self.assertIn("stillThere", self.script)
        self.assertIn('select.value = ""', self.script)

    def test_picking_a_result_refreshes_the_stock_card(self):
        """The select's change event is what the card listens to."""
        self.assertIn("new Event(\"change\"", self.script)

    def test_the_search_narrows_the_select_itself(self):
        """So the phone's own picker shows only the matches."""
        self.assertIn("appendChild(option)", self.script)

    def test_it_says_when_nothing_matches(self):
        self.assertIn("No part matches", self.script)
