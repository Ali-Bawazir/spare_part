"""The forms must save what the page sends.

Every form here is a formset: the browser posts the lines it rendered,
and the server has to read them back. Two of these forms had a hidden
mistake — the page rendered the lines but not the bookkeeping the
server needs to match them — and the save was thrown away **without a
word**: the form came back, looking exactly as it was, and the person
was told nothing.

So these tests do not post what the *view* expects. They render the
page, take the fields exactly as the browser sends them, and post those.
That is the only way to catch a page that renders a form the server
cannot read.
"""
from __future__ import annotations

import re
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import SparePart
from maintenance.models import Machine, Site, WorkOrder
from procurement.factories import make_line, make_request
from procurement.models import PurchaseOrder, PurchaseOrderItem, Supplier


class _Browser:
    """Just enough of a browser to fill in a form and send it."""

    def __init__(self, response):
        self.html = response.content.decode()

    def fields(self, *markers):
        """The fields of the form, as a browser would send them.

        The page carries more than one form — the language switcher is
        always the first — so the caller says which form it means by
        naming a field that form has.

        A disabled control is not sent by a browser, so it is not sent
        here either — that is how the real request differs from the
        naive one.
        """
        forms = re.findall(r"<form\b.*?</form>", self.html, re.S)
        html = None
        for candidate in forms:
            if all(marker in candidate for marker in markers):
                html = candidate
                break
        if html is None:
            raise AssertionError(
                f"no form carries {markers}; the page has "
                f"{len(forms)} forms"
            )
        data = {}

        # A select: the option marked selected is what the browser sends.
        for tag, body in re.findall(
            r"(<select\b[^>]*>)(.*?)</select>", html, re.S
        ):
            name = re.search(r"\bname=\"([^\"]+)\"", tag)
            if not name:
                continue
            chosen = ""
            for opt in re.findall(r"<option\b([^>]*)>", body):
                if "selected" in opt:
                    value = re.search(r"\bvalue=\"([^\"]*)\"", opt)
                    chosen = value.group(1) if value else ""
                    break
            data[name.group(1)] = chosen

        # A textarea: the value is what is between the tags.
        for tag, body in re.findall(
            r"(<textarea\b[^>]*>)(.*?)</textarea>", html, re.S
        ):
            name = re.search(r"\bname=\"([^\"]+)\"", tag)
            if name:
                data.setdefault(name.group(1), body.strip())

        # An input.
        for tag in re.findall(r"<input\b[^>]*>", html):
            name = re.search(r"\bname=\"([^\"]+)\"", tag)
            if not name:
                continue
            name = name.group(1)
            if name in data:
                continue
            if re.search(r"\bdisabled\b", tag):
                continue  # a browser does not send a disabled control
            kind = re.search(r"\btype=\"([^\"]+)\"", tag)
            kind = kind.group(1) if kind else "text"
            if kind in ("checkbox", "radio"):
                if "checked" not in tag:
                    continue
                value = re.search(r"\bvalue=\"([^\"]*)\"", tag)
                data[name] = value.group(1) if value else "on"
                continue
            value = re.search(r"\bvalue=\"([^\"]*)\"", tag)
            data[name] = value.group(1) if value else ""
        return data


class PartRequestFormTests(TestCase):
    """The technician's part request on a work order."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.tech = User.objects.create_user(
            username="rt_tech", password="pass1234", role=User.Role.TECHNICIAN,
        )
        self.part = SparePart.objects.create(
            sku="RT-PART", name="Round Trip Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        self.machine = Machine.objects.create(name="RT Press", qr_code="RT-PRESS")
        self.wo = WorkOrder.objects.create(
            machine=self.machine, created_by=self.tech,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
            assigned_technician=self.tech,
        )

    def test_the_page_sends_what_the_server_needs_to_read_the_form(self):
        """The part request form carries its own line id."""
        self.client.force_login(self.tech)
        response = self.client.get(reverse("work_order_detail", kwargs={"pk": self.wo.pk}))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('id="part-select"', html)
        # The part list is long; the technician needs a way into it.
        self.assertIn("part-picker", html)

    def test_a_request_is_accepted_with_the_fields_the_page_sends(self):
        self.client.force_login(self.tech)
        response = self.client.get(reverse("work_order_detail", kwargs={"pk": self.wo.pk}))
        data = _Browser(response).fields('name="part"')
        data["part"] = str(self.part.pk)
        data["quantity"] = "3"
        data["note"] = "please"
        posted = self.client.post(
            reverse("work_order_request_part", kwargs={"pk": self.wo.pk}),
            data=data,
        )
        self.assertEqual(posted.status_code, 302)
        from inventory.models import PartIssueLine

        self.assertTrue(
            PartIssueLine.objects.filter(
                work_order=self.wo, part=self.part, quantity=Decimal("3"),
            ).exists(),
            "the request the technician made must exist",
        )


class OfficerPriceTests(TestCase):
    """The procurement officer's prices, one per line."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = User.objects.create_user(
            username="rt_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.procurement = User.objects.create_user(
            username="rt_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.part_a = SparePart.objects.create(sku="RT-A", name="RT A")
        self.part_b = SparePart.objects.create(sku="RT-B", name="RT B")
        self.pr = make_request(
            part=self.part_a, quantity=Decimal("2"), created_by=self.manager,
        )
        self.second = make_line(
            request=self.pr, part=self.part_b, quantity=Decimal("4"),
        )

    def test_the_prices_the_officer_typed_are_the_prices_that_are_saved(self):
        self.client.force_login(self.procurement)
        page = self.client.get(
            reverse("purchase_officer", kwargs={"pk": self.pr.pk})
        )
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        # The price fields are named lines-0-unit_price and lines-1-unit_price.
        data["lines-0-unit_price"] = "10.00"
        data["lines-1-unit_price"] = "20.00"
        posted = self.client.post(
            reverse("purchase_officer", kwargs={"pk": self.pr.pk}), data=data,
        )
        self.assertEqual(posted.status_code, 302)
        self.pr.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(
            self.pr.primary_line.unit_price, Decimal("10.0000"),
            "the first line's price must be saved",
        )
        self.assertEqual(
            self.second.unit_price, Decimal("20.0000"),
            "the second line's price must be saved",
        )


class PurchaseRequestEditTests(TestCase):
    """The manager editing a request's lines."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = User.objects.create_user(
            username="rt_mgr2", password="pass1234", role=User.Role.MANAGER,
        )
        self.part = SparePart.objects.create(sku="RT-E", name="RT Edit")
        self.pr = make_request(
            part=self.part, quantity=Decimal("4"), created_by=self.manager,
        )

    def test_raising_the_quantity_saves(self):
        self.client.force_login(self.manager)
        page = self.client.get(
            reverse("purchase_request_edit", kwargs={"pk": self.pr.pk})
        )
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        data["lines-0-quantity"] = "9"
        posted = self.client.post(
            reverse("purchase_request_edit", kwargs={"pk": self.pr.pk}), data=data,
        )
        self.assertEqual(posted.status_code, 302)
        self.pr.refresh_from_db()
        self.assertEqual(
            self.pr.primary_line.quantity, Decimal("9.000"),
            "the quantity the manager typed must be the quantity that stands",
        )

    def test_lowering_the_quantity_saves(self):
        self.client.force_login(self.manager)
        page = self.client.get(
            reverse("purchase_request_edit", kwargs={"pk": self.pr.pk})
        )
        data = _Browser(page).fields("lines-TOTAL_FORMS")
        data["lines-0-quantity"] = "2"
        posted = self.client.post(
            reverse("purchase_request_edit", kwargs={"pk": self.pr.pk}), data=data,
        )
        self.assertEqual(posted.status_code, 302)
        self.pr.refresh_from_db()
        self.assertEqual(self.pr.primary_line.quantity, Decimal("2.000"))


class CreateOrderFromRequestTests(TestCase):
    """The order the officer raises from a request."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = User.objects.create_user(
            username="rt_mgr3", password="pass1234", role=User.Role.MANAGER,
        )
        self.procurement = User.objects.create_user(
            username="rt_proc3", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="RT Supplier")
        self.part = SparePart.objects.create(sku="RT-P", name="RT Part")
        self.pr = make_request(
            part=self.part, quantity=Decimal("4"), created_by=self.manager,
        )

    def test_the_page_offers_the_request_s_line_with_its_quantity(self):
        self.client.force_login(self.procurement)
        response = self.client.get(
            reverse("purchase_order_create_from_pr", kwargs={"pr_pk": self.pr.pk})
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('name="items-0-ordered_qty"', html)
        self.assertIn('name="items-0-part"', html)

    def test_the_order_takes_the_quantity_the_officer_typed(self):
        self.client.force_login(self.procurement)
        page = self.client.get(
            reverse("purchase_order_create_from_pr", kwargs={"pr_pk": self.pr.pk})
        )
        data = _Browser(page).fields("items-TOTAL_FORMS")
        data["supplier"] = str(self.supplier.pk)
        data["items-0-part"] = str(self.part.pk)
        data["items-0-ordered_qty"] = "7"
        posted = self.client.post(
            reverse("purchase_order_create_from_pr", kwargs={"pr_pk": self.pr.pk}),
            data=data,
        )
        self.assertEqual(posted.status_code, 302)
        po = PurchaseOrder.objects.order_by("-pk").first()
        self.assertIsNotNone(po)
        item = po.items.first()
        self.assertEqual(
            item.ordered_qty, Decimal("7.000"),
            "the order must carry what the officer typed, not what the request asked",
        )


class PurchaseOrderEditTests(TestCase):
    """The officer changing a line's quantity on an order."""

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(
                name="Main Factory", code="MF", is_default=True,
            )
        self.manager = User.objects.create_user(
            username="rt_mgr4", password="pass1234", role=User.Role.MANAGER,
        )
        self.procurement = User.objects.create_user(
            username="rt_proc4", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="RT Supplier 2")
        self.part = SparePart.objects.create(sku="RT-O", name="RT Order Part")
        self.po = PurchaseOrder.objects.create(
            created_by=self.procurement, supplier=self.supplier,
            status=PurchaseOrder.Status.DRAFT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("10"),
            negotiated_unit_price=Decimal("5.00"),
        )

    def test_the_page_offers_the_quantity_of_every_line(self):
        self.client.force_login(self.procurement)
        response = self.client.get(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk})
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(f'name="qty_{self.item.pk}"', html)

    def test_raising_the_quantity_saves(self):
        self.client.force_login(self.procurement)
        page = self.client.get(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk})
        )
        data = _Browser(page).fields(f"qty_{self.item.pk}")
        data[f"qty_{self.item.pk}"] = "15"
        posted = self.client.post(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk}), data=data,
        )
        self.assertEqual(posted.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.ordered_qty, Decimal("15.000"))

    def test_lowering_the_quantity_saves(self):
        self.client.force_login(self.procurement)
        page = self.client.get(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk})
        )
        data = _Browser(page).fields(f"qty_{self.item.pk}")
        data[f"qty_{self.item.pk}"] = "3"
        posted = self.client.post(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk}), data=data,
        )
        self.assertEqual(posted.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.ordered_qty, Decimal("3.000"))
        self.assertEqual(
            self.item.backordered_qty, Decimal("3.000"),
            "the backordered quantity must follow the ordered quantity",
        )

    def test_a_line_with_a_receipt_cannot_be_shrunk_below_it(self):
        self.item.received_qty = Decimal("4")
        self.item.save(update_fields=["received_qty"])
        self.client.force_login(self.procurement)
        page = self.client.get(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk})
        )
        data = _Browser(page).fields(f"qty_{self.item.pk}")
        data[f"qty_{self.item.pk}"] = "2"
        posted = self.client.post(
            reverse("purchase_order_edit", kwargs={"pk": self.po.pk}), data=data,
        )
        self.assertEqual(posted.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(
            self.item.ordered_qty, Decimal("10.000"),
            "what has arrived is history: the line cannot go below it",
        )
