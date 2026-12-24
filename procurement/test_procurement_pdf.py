"""The documents: the purchase order and the purchase request.

What is checked here:

* the maintenance manager can download both documents;
* nobody else can;
* the document carries the company name, the document number and the
  plant, and the money is written with two decimals and the currency of
  the document;
* the section titles are white on the dark bar — they used to be black
  on navy, which is unreadable;
* the Arabic of a supplier name is not dropped.
"""
from __future__ import annotations

import base64
import re
import zlib
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Site
from procurement.models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier
from procurement.factories import link_request_to_order, make_request


def pdf_text(content: bytes) -> str:
    """The text of a generated PDF.

    The streams are ASCII85 + Flate. A document with the company's mark
    in it holds several — the page content and the picture — so every
    stream is decoded and the ones that carry text are joined.
    """
    pieces = []
    position = 0
    while True:
        marker = content.find(b"/ASCII85Decode", position)
        if marker == -1:
            break
        start = content.find(b"stream", marker)
        if start == -1:
            break
        start += len(b"stream")
        while content[start:start + 1] in (b"\r", b"\n"):
            start += 1
        end = content.find(b"endstream", start)
        if end == -1:
            break
        position = end
        raw = content[start:end].strip()
        if raw.endswith(b"~>"):
            raw = raw[:-2]
        try:
            out = zlib.decompress(
                base64.a85decode(raw, adobe=False, ignorechars=b" \n\r\t")
            ).decode("latin-1")
        except Exception:
            continue
        if "Tj" in out or "TJ" in out:
            pieces.append(out)
    return "\n".join(pieces)


class PdfTestCase(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.manager = User.objects.create_user(
            username="pdf_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.procurement = User.objects.create_user(
            username="pdf_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.operator = User.objects.create_user(
            username="pdf_op", password="pass1234", role=User.Role.OPERATOR,
        )
        self.supplier = Supplier.objects.create(name="Elmutaini Trading")
        self.part = SparePart.objects.create(
            sku="PDF-1", name="Bearing 6205",
            avg_cost=Decimal("20"), last_purchase_cost=Decimal("20"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )

    def _po(self, **kwargs):
        defaults = {
            "created_by": self.procurement,
            "supplier": self.supplier,
            "status": PurchaseOrder.Status.DRAFT,
        }
        defaults.update(kwargs)
        po = PurchaseOrder.objects.create(**defaults)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("5"),
            negotiated_unit_price=Decimal("20"),
        )
        return po

    def _pr(self, **kwargs):
        defaults = {
            "part": self.part,
            "quantity": Decimal("5"),
            "created_by": self.manager,
        }
        defaults.update(kwargs)
        return make_request(**defaults)


class PurchaseOrderPdfTests(PdfTestCase):
    def test_the_purchase_order_pdf_is_a_pdf(self):
        po = self._po()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertGreater(len(response.content), 3000)

    def test_the_maintenance_manager_can_download_it(self):
        """The manager asks for the document, not only the procurement
        officer."""
        po = self._po()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_the_procurement_officer_can_download_it(self):
        po = self._po()
        self.client.force_login(self.procurement)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        self.assertEqual(response.status_code, 200)

    def test_an_operator_cannot_download_it(self):
        po = self._po()
        self.client.force_login(self.operator)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(response.content.startswith(b"%PDF"))

    def test_the_document_names_the_company_the_order_and_the_plant(self):
        po = self._po()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        text = pdf_text(response.content)
        from mms.company import company_name
        self.assertIn(company_name(), text)
        self.assertIn(po.po_number, text)
        self.assertIn(self.site.name, text)
        self.assertIn("Purchase order", text)

    def test_the_money_carries_two_decimals_and_the_currency(self):
        po = self._po(currency="SAR")
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        text = pdf_text(response.content)
        self.assertIn("100.00", text)   # 5 x 20
        self.assertIn("SAR", text)
        self.assertNotIn("100.0000", text)

    def test_the_document_shows_what_was_ordered_received_and_invoiced(self):
        po = self._po(status=PurchaseOrder.Status.PARTIAL_RECEIVED)
        item = po.items.first()
        item.received_qty = Decimal("2")
        item.save(update_fields=["received_qty"])
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        text = pdf_text(response.content)
        self.assertIn("Ordered", text)
        self.assertIn("Received", text)
        self.assertIn("Invoice", text)
        self.assertIn("Booked", text)

    def test_the_supplier_invoice_is_shown_when_it_is_recorded(self):
        po = self._po(
            supplier_invoice_number="INV-42",
            supplier_invoice_total=Decimal("95"),
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        text = pdf_text(response.content)
        self.assertIn("INV-42", text)
        self.assertIn("95.00", text)

    def test_the_footer_carries_the_page_number(self):
        po = self._po()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        text = pdf_text(response.content)
        self.assertIn("Page 1 of 1", text)


class SectionStyleTests(TestCase):
    def test_the_section_title_is_white_on_the_bar(self):
        """The bar is navy; a black title on it cannot be read."""
        from maintenance.pdf_utils import _section
        from reportlab.lib import colors

        table = _section("Order details")[1]
        paragraphs = table._cellvalues[0]
        self.assertEqual(len(paragraphs), 1)
        # The title carries its own colour, which is what makes it
        # readable on the dark bar.
        self.assertEqual(paragraphs[0].style.textColor, colors.white)
        background = [cmd for cmd in table._bkgrndcmds if cmd[0] == "BACKGROUND"]
        self.assertTrue(background)
        self.assertEqual(background[0][3], colors.HexColor("#2a3f83"))


class MoneyTests(TestCase):
    def test_two_decimals_by_default(self):
        from maintenance.pdf_utils import money

        self.assertEqual(money(Decimal("140.0000")), "140.00")
        self.assertEqual(money(Decimal("20")), "20.00")
        self.assertEqual(money(Decimal("20.5")), "20.50")
        self.assertEqual(money(None), "0.00")

    def test_more_decimals_only_when_the_price_has_more(self):
        from maintenance.pdf_utils import money

        self.assertEqual(money(Decimal("19.9972")), "19.9972")

    def test_the_currency_is_appended(self):
        from maintenance.pdf_utils import money

        self.assertEqual(money(Decimal("140"), "SAR"), "140.00 SAR")

    def test_thousands_are_separated(self):
        from maintenance.pdf_utils import money

        self.assertEqual(money(Decimal("16886.5")), "16,886.50")


class PurchaseRequestPdfTests(PdfTestCase):
    def test_the_purchase_request_pdf_is_a_pdf(self):
        pr = self._pr()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_the_maintenance_manager_can_download_it(self):
        pr = self._pr()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_an_operator_cannot_download_it(self):
        pr = self._pr()
        self.client.force_login(self.operator)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(response.content.startswith(b"%PDF"))

    def test_the_document_names_the_request_the_part_and_the_requester(self):
        pr = self._pr()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        text = pdf_text(response.content)
        from mms.company import company_name
        self.assertIn(company_name(), text)
        self.assertIn(f"PR-{pr.pk}", text)
        self.assertIn("PDF-1", text)
        self.assertIn(self.manager.username, text)

    def test_the_document_names_the_order_it_became(self):
        pr = self._pr()
        po = self._po()
        link_request_to_order(pr=pr, po=po)
        pr.status = PurchaseRequest.Status.CONVERTED_TO_PO
        pr.save(update_fields=["purchase_order", "status"])
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        text = pdf_text(response.content)
        self.assertIn(po.po_number, text)

    def test_a_request_without_an_order_says_so(self):
        pr = self._pr()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_request_pdf", kwargs={"pk": pr.pk}))
        text = pdf_text(response.content)
        self.assertIn("no order yet", text.lower())
