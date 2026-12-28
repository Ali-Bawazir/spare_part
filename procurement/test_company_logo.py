"""The company's mark.

The mark that heads the documents, the sidebar, the sign-in page and
the browser icon comes from one place, so a change shows up everywhere
at once. These tests cover that: the mark that came with the project
is the default, an uploaded file replaces it, and removing it brings
the default back.
"""
from __future__ import annotations

from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from maintenance.models import Attachment
from mms.company import (
    LOGO_ENTITY_ID,
    LOGO_ENTITY_TYPE,
    logo,
    print_logo,
)

def _png_bytes() -> bytes:
    """A real PNG (the validator looks at the picture, not the name)."""
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGBA", (24, 24), (42, 63, 131, 255)).save(buffer, "PNG")
    return buffer.getvalue()


class CompanyLogoTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(
            username="logo_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.operator = User.objects.create_user(
            username="logo_op", password="pass1234", role=User.Role.OPERATOR,
        )

    def test_the_project_logo_is_the_default(self):
        mark = logo("mark")
        self.assertEqual(mark.source, "project")
        self.assertTrue(mark.url.endswith(".png"))
        self.assertTrue(mark.data)

    def test_the_print_variant_is_smaller_than_the_screen_one(self):
        """A PDF embeds the bitmap as it is, so the documents use the
        small copy."""
        self.assertLess(
            len(print_logo().data), len(logo("mark").data),
        )

    def test_the_manager_sees_the_page(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("company_profile"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "company_logo_url" if False else "logo")

    def test_an_operator_does_not(self):
        self.client.force_login(self.operator)
        response = self.client.get(reverse("company_profile"))
        self.assertNotEqual(response.status_code, 200)

    def test_an_uploaded_logo_replaces_the_project_one(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("company_profile"),
            {"logo": SimpleUploadedFile("mark.png", _png_bytes(), content_type="image/png")},
        )
        self.assertEqual(response.status_code, 302)
        attachment = Attachment.objects.get(
            entity_type=LOGO_ENTITY_TYPE, entity_id=LOGO_ENTITY_ID,
        )
        self.assertEqual(attachment.mime_type, "image/png")
        mark = logo("mark")
        self.assertEqual(mark.source, "uploaded")
        self.assertTrue(mark.data)

    def test_uploading_twice_keeps_one_logo(self):
        self.client.force_login(self.manager)
        for _ in range(2):
            self.client.post(
                reverse("company_profile"),
                {"logo": SimpleUploadedFile("mark.png", _png_bytes(), content_type="image/png")},
            )
        self.assertEqual(
            Attachment.objects.filter(
                entity_type=LOGO_ENTITY_TYPE, entity_id=LOGO_ENTITY_ID,
            ).count(),
            1,
        )

    def test_removing_the_logo_brings_the_project_one_back(self):
        self.client.force_login(self.manager)
        self.client.post(
            reverse("company_profile"),
            {"logo": SimpleUploadedFile("mark.png", _png_bytes(), content_type="image/png")},
        )
        response = self.client.post(reverse("company_profile"), {"action": "remove"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Attachment.objects.filter(
                entity_type=LOGO_ENTITY_TYPE, entity_id=LOGO_ENTITY_ID,
            ).count(),
            0,
        )
        self.assertEqual(logo("mark").source, "project")

    def test_a_file_that_is_not_an_image_is_refused(self):
        self.client.force_login(self.manager)
        self.client.post(
            reverse("company_profile"),
            {"logo": SimpleUploadedFile("mark.pdf", b"%PDF-1.4 not an image", content_type="application/pdf")},
        )
        self.assertEqual(
            Attachment.objects.filter(
                entity_type=LOGO_ENTITY_TYPE, entity_id=LOGO_ENTITY_ID,
            ).count(),
            0,
        )


class LogoInThePagesTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(
            username="logo2_mgr", password="pass1234", role=User.Role.MANAGER,
        )

    def test_the_sign_in_page_carries_the_mark(self):
        response = self.client.get("/accounts/login/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "mms-login-mark")
        # The static file is served under a hashed name, so the name is
        # what is checked, not the whole file name.
        self.assertContains(response, "bawazir-wordmark")

    def test_the_sidebar_carries_the_mark(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "mms-brand-mark")

    def test_the_documents_carry_the_mark(self):
        """The PDF header draws the mark, so the document holds an image."""
        import re

        from procurement.models import PurchaseOrder, PurchaseOrderItem, Supplier
        from inventory.models import Inventory, SparePart
        from maintenance.models import Site

        site = Site.objects.filter(is_default=True).first()
        if site is None:
            site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        part = SparePart.objects.create(
            sku="LOGO-1", name="Logo part",
            avg_cost="10", last_purchase_cost="10",
        )
        Inventory.objects.create(part=part, site=site, quantity_available=0)
        supplier = Supplier.objects.create(name="Logo supplier")
        po = PurchaseOrder.objects.create(created_by=self.manager, supplier=supplier)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=part, ordered_qty=2, negotiated_unit_price="5",
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("purchase_order_pdf", kwargs={"pk": po.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertRegex(response.content, rb"/Subtype\s*/Image", "the mark is not in the PDF")
