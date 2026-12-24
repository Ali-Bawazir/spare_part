"""Repairing a purchase request whose order link is missing.

The command has to be careful: a wrong link is worse than a missing
one. These tests pin down what it links and what it refuses to touch.
"""
from __future__ import annotations

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Site
from procurement.models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier
from procurement.factories import make_request


class RepairPrPoLinksTests(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.manager = User.objects.create_user(
            username="fix_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.officer = User.objects.create_user(
            username="fix_proc", password="pass1234", role=User.Role.PROCUREMENT,
        )
        self.supplier = Supplier.objects.create(name="Repair Supplier")
        self.part = SparePart.objects.create(
            sku="FIX-1", name="Fix Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )

    def _pr(self, **kwargs):
        defaults = {
            "part": self.part,
            "quantity": Decimal("2"),
            "created_by": self.manager,
            "status": PurchaseRequest.Status.CONVERTED_TO_PO,
        }
        defaults.update(kwargs)
        return make_request(**defaults)

    def _po(self, **kwargs):
        defaults = {
            "created_by": self.officer,
            "supplier": self.supplier,
            "status": PurchaseOrder.Status.DRAFT,
        }
        defaults.update(kwargs)
        po = PurchaseOrder.objects.create(**defaults)
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=self.part, ordered_qty=Decimal("2"),
        )
        return po

    def _run(self, *args):
        out = StringIO()
        call_command("repair_pr_po_links", *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_it_reports_and_changes_nothing_by_default(self):
        pr = self._pr()
        po = self._po()
        output = self._run()
        self.assertIn(pr.number, output)
        self.assertIn(po.po_number, output)
        self.assertIn("Nothing was changed", output)
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))

    def test_it_links_the_order_the_request_names(self):
        """The order says which request it is: "invoice 2"."""
        pr = self._pr()
        po = self._po(invoice_ref=f"invoice {pr.pk}")
        self._run("--apply")
        pr.refresh_from_db()
        self.assertEqual((pr.primary_order.pk if pr.primary_order else None), po.pk)

    def test_it_links_the_order_that_orders_the_requested_part(self):
        pr = self._pr()
        po = self._po()
        self._run("--apply")
        pr.refresh_from_db()
        self.assertEqual((pr.primary_order.pk if pr.primary_order else None), po.pk)

    def test_it_refuses_an_order_that_has_been_received(self):
        pr = self._pr()
        po = self._po()
        item = po.items.first()
        item.received_qty = Decimal("1")
        item.save(update_fields=["received_qty"])
        self._run("--apply")
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))

    def test_it_refuses_an_order_that_another_request_already_has(self):
        pr = self._pr()
        other = self._pr()
        po = self._po()
        other.purchase_order = po
        other.save(update_fields=["purchase_order"])
        self._run("--apply")
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))

    def test_it_refuses_an_order_created_before_the_request(self):
        pr = self._pr()
        po = self._po()
        PurchaseOrder.objects.filter(pk=po.pk).update(
            created_at=pr.created_at - __import__("datetime").timedelta(days=1),
        )
        self._run("--apply")
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))

    def test_it_links_nothing_when_two_orders_could_be_the_one(self):
        pr = self._pr()
        po1 = self._po(invoice_ref=f"invoice {pr.pk}")
        po2 = self._po(invoice_ref=f"invoice {pr.pk}")
        output = self._run("--apply")
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))
        self.assertIn("could be the one", output)

    def test_a_named_pair_whose_part_differs_is_not_allocated(self):
        """The order carries another cylinder. The allocation belongs to a
        line, so a request for a different part cannot be allocated to
        it — that is a decision for a person, not for the command."""
        other_part = SparePart.objects.create(
            sku="FIX-2", name="Other Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        pr = self._pr()
        po = self._po(invoice_ref=f"invoice {pr.pk}")
        po.items.all().delete()
        PurchaseOrderItem.objects.create(
            purchase_order=po, part=other_part, ordered_qty=Decimal("2"),
        )
        self._run("--pr", str(pr.pk), "--po", str(po.pk), "--apply")
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))
        self.assertEqual(pr.po_allocations.count(), 0)

    def test_it_leaves_a_request_that_has_no_order_alone(self):
        pr = self._pr()
        self._run("--apply")
        pr.refresh_from_db()
        self.assertIsNone((pr.primary_order.pk if pr.primary_order else None))
        self.assertEqual(pr.status, PurchaseRequest.Status.CONVERTED_TO_PO)

    def test_the_check_command_finds_the_same_rows(self):
        pr = self._pr()
        output = self._run()
        self.assertIn(pr.number, output)
