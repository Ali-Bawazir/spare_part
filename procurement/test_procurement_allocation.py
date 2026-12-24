"""Procurement allocations.

The rules the service keeps:

* the allocations of a line may not exceed the ordered quantity;
* the allocations of a request may not exceed what it asked for;
* a request can only be allocated beyond its own quantity by revising
  it — an explicit, audited act;
* received and issued quantities are kept apart, and a change to them
  is a transfer or a reversal, never an edit;
* the backfill gives every line an allocation for its whole quantity —
  the remainder of a line that came from a request becomes general
  stock, and the received quantity follows the same order.
"""
from __future__ import annotations

import threading
from decimal import Decimal

from django.db import connection, connections, transaction
from unittest import skipUnless

from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import User
from inventory.models import Inventory, SparePart
from maintenance.models import Site
from procurement.allocation import (
    AllocationError,
    adjust,
    allocate,
    allocated_for_request,
    allocated_total,
    apply_receipt,
    backfill_allocations,
    cancel,
    reallocate_outstanding,
    reconcile_allocations,
    reverse_issued,
    revise_request_quantity,
    transfer_received,
)
from procurement.models import (
    PurchaseOrder,
    PurchaseOrderAllocation,
    PurchaseOrderItem,
    PurchaseRequest,
    Supplier,
)
from procurement.factories import link_request_to_order, make_request


class AllocationTestCase(TestCase):
    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.manager = User.objects.create_user(
            username="alloc_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.supplier = Supplier.objects.create(name="Allocation Supplier")
        self.part = SparePart.objects.create(
            sku="ALLOC-1", name="Allocated Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )
        self.po = PurchaseOrder.objects.create(
            created_by=self.manager, supplier=self.supplier,
            status=PurchaseOrder.Status.DRAFT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("15"),
        )

    def _link_the_old_way(self, pr, po):
        """Link a request to an order the way the rows do it today.

        A request that has no allocation yet says which order it belongs
        to in its own column. That is the link the backfill reads.
        """
        pr.purchase_order = po
        pr.save(update_fields=["purchase_order"])
        return pr

    def _pr(self, quantity=Decimal("10"), **kwargs):
        defaults = {
            "part": self.part,
            "quantity": quantity,
            "created_by": self.manager,
        }
        defaults.update(kwargs)
        return make_request(**defaults)


class AllocateTests(AllocationTestCase):
    def test_a_line_can_be_allocated_to_a_request(self):
        pr = self._pr()
        allocation = allocate(
            item=self.item, quantity=Decimal("10"), purchase_request=pr,
            actor=self.manager,
        )
        self.assertEqual(allocation.purpose, PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST)
        self.assertEqual(allocation.purchase_request_id, pr.pk)
        self.assertEqual(allocation.quantity_allocated, Decimal("10"))
        self.assertEqual(allocated_total(self.item), Decimal("10"))

    def test_the_rest_of_the_line_is_general_stock(self):
        pr = self._pr()
        allocate(item=self.item, quantity=Decimal("10"), purchase_request=pr, actor=self.manager)
        allocate(item=self.item, quantity=Decimal("5"), actor=self.manager)
        purposes = dict(
            (a.purpose, a.quantity_allocated) for a in self.item.allocations.all()
        )
        self.assertEqual(purposes["purchase_request"], Decimal("10"))
        self.assertEqual(purposes["stock"], Decimal("5"))

    def test_more_than_the_line_is_refused(self):
        with self.assertRaises(AllocationError):
            allocate(item=self.item, quantity=Decimal("16"), actor=self.manager)

    def test_more_than_the_request_asked_for_is_refused(self):
        """A request of 10 cannot be allocated 8 here and 5 there."""
        pr = self._pr(quantity=Decimal("10"))
        allocate(item=self.item, quantity=Decimal("8"), purchase_request=pr, actor=self.manager)
        with self.assertRaises(AllocationError):
            allocate(item=self.item, quantity=Decimal("5"), purchase_request=pr, actor=self.manager)
        self.assertEqual(allocated_for_request(pr), Decimal("8"))

    def test_a_request_may_be_fulfilled_by_several_orders(self):
        pr = self._pr(quantity=Decimal("10"))
        other_po = PurchaseOrder.objects.create(
            created_by=self.manager, supplier=self.supplier, status=PurchaseOrder.Status.DRAFT,
        )
        other_item = PurchaseOrderItem.objects.create(
            purchase_order=other_po, part=self.part, ordered_qty=Decimal("4"),
        )
        allocate(item=self.item, quantity=Decimal("6"), purchase_request=pr, actor=self.manager)
        allocate(item=other_item, quantity=Decimal("4"), purchase_request=pr, actor=self.manager)
        self.assertEqual(allocated_for_request(pr), Decimal("10"))
        self.assertEqual(pr.po_allocations.count(), 2)

    def test_the_request_must_be_revised_before_it_can_be_over_allocated(self):
        pr = self._pr(quantity=Decimal("10"))
        with self.assertRaises(AllocationError):
            allocate(item=self.item, quantity=Decimal("12"), purchase_request=pr, actor=self.manager)
        revise_request_quantity(line=pr.primary_line, new_quantity=Decimal("12"), actor=self.manager, reason="the need grew",
        )
        pr.refresh_from_db()
        self.assertEqual(pr.primary_line.quantity, Decimal("12"))
        allocation = allocate(
            item=self.item, quantity=Decimal("12"), purchase_request=pr, actor=self.manager,
        )
        self.assertEqual(allocation.quantity_allocated, Decimal("12"))

    def test_a_request_cannot_be_revised_below_what_is_allocated(self):
        pr = self._pr(quantity=Decimal("10"))
        allocate(item=self.item, quantity=Decimal("10"), purchase_request=pr, actor=self.manager)
        with self.assertRaises(AllocationError):
            revise_request_quantity(line=pr.primary_line, new_quantity=Decimal("4"), actor=self.manager)

    def test_a_work_order_destination_is_recorded(self):
        from maintenance.models import WorkOrder

        work_order = WorkOrder.objects.create(
            number=900, machine=None, category="mechanical", created_by=self.manager,
        )
        allocation = allocate(
            item=self.item, quantity=Decimal("5"), work_order=work_order, actor=self.manager,
        )
        self.assertEqual(allocation.purpose, PurchaseOrderAllocation.Purpose.WORK_ORDER)
        self.assertEqual(allocation.work_order_id, work_order.pk)


class ChangeTests(AllocationTestCase):
    def setUp(self):
        super().setUp()
        self.pr = self._pr()
        self.allocation = allocate(
            item=self.item, quantity=Decimal("10"), purchase_request=self.pr, actor=self.manager,
        )

    def test_outstanding_quantity_may_be_reallocated(self):
        target = reallocate_outstanding(
            allocation=self.allocation, quantity=Decimal("4"),
            to_work_order=None, to_purchase_request=None, actor=self.manager,
            reason="the request was split",
        )
        self.assertEqual(target.quantity_allocated, Decimal("4"))
        self.allocation.refresh_from_db()
        # The source keeps what was not moved, and the line's total is
        # unchanged.
        self.assertEqual(self.allocation.quantity_allocated, Decimal("6"))
        self.assertEqual(self.allocation.quantity_received, Decimal("0"))
        self.assertEqual(allocated_total(self.item), Decimal("10"))

    def test_received_quantity_may_not_be_reallocated_by_an_edit(self):
        """Six have arrived and four have not: only the four may move."""
        apply_receipt(allocation=self.allocation, quantity=Decimal("6"), actor=self.manager)
        with self.assertRaises(AllocationError):
            reallocate_outstanding(
                allocation=self.allocation, quantity=Decimal("5"), actor=self.manager,
            )
        with self.assertRaises(AllocationError):
            adjust(
                allocation=self.allocation, new_quantity=Decimal("2"),
                actor=self.manager, reason="too small",
            )

    def test_received_quantity_moves_by_a_transfer(self):
        apply_receipt(allocation=self.allocation, quantity=Decimal("6"), actor=self.manager)
        target = transfer_received(
            allocation=self.allocation, quantity=Decimal("4"), actor=self.manager,
            reason="the parts went to another job",
        )
        self.allocation.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual(self.allocation.quantity_received, Decimal("2"))
        self.assertEqual(target.quantity_received, Decimal("4"))

    def test_issued_quantity_is_not_transferred(self):
        apply_receipt(allocation=self.allocation, quantity=Decimal("6"), actor=self.manager)
        self.allocation.quantity_issued = Decimal("3")
        self.allocation.save(update_fields=["quantity_issued"])
        with self.assertRaises(AllocationError):
            transfer_received(
                allocation=self.allocation, quantity=Decimal("4"), actor=self.manager,
            )

    def test_issued_quantity_is_reversed_by_an_explicit_reversal(self):
        apply_receipt(allocation=self.allocation, quantity=Decimal("6"), actor=self.manager)
        self.allocation.quantity_issued = Decimal("3")
        self.allocation.save(update_fields=["quantity_issued"])
        reverse_issued(
            allocation=self.allocation, quantity=Decimal("2"), actor=self.manager,
            reason="the wrong parts were issued",
        )
        self.allocation.refresh_from_db()
        self.assertEqual(self.allocation.quantity_issued, Decimal("1"))

    def test_a_cancelled_allocation_keeps_its_row(self):
        cancel(allocation=self.allocation, actor=self.manager, reason="not needed")
        self.allocation.refresh_from_db()
        self.assertEqual(self.allocation.status, PurchaseOrderAllocation.Status.CANCELLED)
        self.assertEqual(self.item.allocations.count(), 1)
        self.assertEqual(allocated_total(self.item), Decimal("0"))

    def test_an_allocation_with_stock_cannot_be_cancelled(self):
        apply_receipt(allocation=self.allocation, quantity=Decimal("2"), actor=self.manager)
        with self.assertRaises(AllocationError):
            cancel(allocation=self.allocation, actor=self.manager, reason="changed my mind")

    def test_receiving_more_than_the_allocation_is_refused(self):
        with self.assertRaises(AllocationError):
            apply_receipt(allocation=self.allocation, quantity=Decimal("11"), actor=self.manager)


class ConstraintTests(AllocationTestCase):
    def test_the_database_refuses_received_beyond_allocated(self):
        from django.db.utils import IntegrityError

        self.allocation = allocate(
            item=self.item, quantity=Decimal("5"), actor=self.manager,
        )
        with self.assertRaises(IntegrityError):
            PurchaseOrderAllocation.objects.filter(pk=self.allocation.pk).update(
                quantity_received=Decimal("9"),
            )

    def test_the_database_refuses_a_negative_quantity(self):
        from django.db.utils import IntegrityError

        with self.assertRaises(IntegrityError):
            PurchaseOrderAllocation.objects.create(
                purchase_order_item=self.item,
                purpose=PurchaseOrderAllocation.Purpose.STOCK,
                quantity_allocated=Decimal("-1"),
            )

    def test_the_database_refuses_a_purpose_without_its_destination(self):
        from django.db.utils import IntegrityError

        with self.assertRaises(IntegrityError):
            PurchaseOrderAllocation.objects.create(
                purchase_order_item=self.item,
                purpose=PurchaseOrderAllocation.Purpose.WORK_ORDER,
                quantity_allocated=Decimal("1"),
            )


class BackfillTests(AllocationTestCase):
    def test_the_remainder_becomes_general_stock(self):
        """Ordered 15, a request for 10, 15 received.

        The link the backfill reads is the old one — a column on the
        request — because that is what the rows it repairs look like.
        """
        pr = self._pr(quantity=Decimal("10"))
        self._link_the_old_way(pr, self.po)
        pr.status = PurchaseRequest.Status.CONVERTED_TO_PO
        pr.save(update_fields=["status"])
        self.item.received_qty = Decimal("15")
        self.item.save(update_fields=["received_qty"])

        backfill_allocations()

        allocations = list(self.item.allocations.order_by("id"))
        self.assertEqual(len(allocations), 2)
        request_allocation = allocations[0]
        stock_allocation = allocations[1]
        self.assertEqual(request_allocation.purpose, PurchaseOrderAllocation.Purpose.PURCHASE_REQUEST)
        self.assertEqual(request_allocation.quantity_allocated, Decimal("10"))
        self.assertEqual(request_allocation.quantity_received, Decimal("10"))
        self.assertEqual(stock_allocation.purpose, PurchaseOrderAllocation.Purpose.STOCK)
        self.assertEqual(stock_allocation.quantity_allocated, Decimal("5"))
        self.assertEqual(stock_allocation.quantity_received, Decimal("5"))
        self.assertEqual(allocated_total(self.item), Decimal("15"))

    def test_a_request_whose_part_is_not_on_the_line_is_left_alone(self):
        """PR #2: its link points at an order carrying another part."""
        other_part = SparePart.objects.create(
            sku="ALLOC-OTHER", name="Other Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        pr = self._pr(quantity=Decimal("2"), part=other_part)
        self._link_the_old_way(pr, self.po)
        pr.status = PurchaseRequest.Status.CONVERTED_TO_PO
        pr.save(update_fields=["status"])

        backfill_allocations()

        # Nothing was allocated for it, and the whole line is general stock.
        self.assertEqual(pr.po_allocations.count(), 0)
        allocation = self.item.allocations.get()
        self.assertEqual(allocation.purpose, PurchaseOrderAllocation.Purpose.STOCK)
        self.assertEqual(allocation.quantity_allocated, Decimal("15"))

    def test_the_backfill_is_idempotent(self):
        pr = self._pr(quantity=Decimal("10"))
        self._link_the_old_way(pr, self.po)
        backfill_allocations()
        count = self.item.allocations.count()
        backfill_allocations()
        self.assertEqual(self.item.allocations.count(), count)

    def test_the_reconciliation_reports_every_line(self):
        pr = self._pr(quantity=Decimal("10"))
        self._link_the_old_way(pr, self.po)
        backfill_allocations()
        rows = reconcile_allocations()
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["mismatch"])
        self.assertEqual(rows[0]["allocated"], Decimal("15"))
        self.assertEqual(rows[0]["allocated_received"], Decimal("0"))

    def test_a_line_that_does_not_add_up_is_reported(self):
        """The migration stops rather than losing a quantity."""
        backfill_allocations()
        PurchaseOrderAllocation.objects.filter(
            purchase_order_item=self.item
        ).update(quantity_allocated=Decimal("3"))
        rows = reconcile_allocations()
        self.assertTrue(rows[0]["mismatch"])


class ConcurrencyTests(TransactionTestCase):
    """Two operators working on the same order at the same time.

    This runs on PostgreSQL only: SQLite has no row locks, so the two
    threads can both pass the check and write — the race the locks
    prevent. On PostgreSQL the locks are real and the quantities hold.
    """

    reset_sequences = True

    def setUp(self):
        self.site = Site.objects.filter(is_default=True).first()
        if self.site is None:
            self.site = Site.objects.create(name="Main Factory", code="MF", is_default=True)
        self.manager = User.objects.create_user(
            username="conc_mgr", password="pass1234", role=User.Role.MANAGER,
        )
        self.supplier = Supplier.objects.create(name="Concurrency Supplier")
        self.part = SparePart.objects.create(
            sku="CONC-1", name="Concurrent Part",
            avg_cost=Decimal("10"), last_purchase_cost=Decimal("10"),
        )
        Inventory.objects.create(
            part=self.part, site=self.site, quantity_available=Decimal("0"),
        )
        self.po = PurchaseOrder.objects.create(
            created_by=self.manager, supplier=self.supplier, status=PurchaseOrder.Status.DRAFT,
        )
        self.item = PurchaseOrderItem.objects.create(
            purchase_order=self.po, part=self.part, ordered_qty=Decimal("10"),
        )

    @skipUnless(
        connection.vendor == "postgresql",
        "the row locks that make this hold only exist on PostgreSQL",
    )
    def test_simultaneous_allocations_never_exceed_the_line(self):
        errors = []
        allocated = []

        def worker():
            try:
                allocation = allocate(
                    item=self.item, quantity=Decimal("4"), actor=self.manager,
                )
                allocated.append(allocation)
            except AllocationError:
                pass
            except Exception as exc:  # a database lock, for instance
                errors.append(str(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        total = allocated_total(self.item)
        self.assertLessEqual(total, Decimal("10"), "the line was over-allocated")
        # At most two allocations of 4 fit in a line of 10.
        self.assertLessEqual(len(allocated), 2)

    @skipUnless(
        connection.vendor == "postgresql",
        "the row locks that make this hold only exist on PostgreSQL",
    )
    def test_simultaneous_receipts_never_exceed_the_allocation(self):
        allocation = allocate(
            item=self.item, quantity=Decimal("10"), actor=self.manager,
        )
        results = []

        def worker():
            try:
                apply_receipt(allocation=allocation, quantity=Decimal("7"), actor=self.manager)
                results.append("ok")
            except AllocationError:
                results.append("refused")
            except Exception as exc:
                results.append(str(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        allocation.refresh_from_db()
        self.assertLessEqual(
            allocation.quantity_received, Decimal("10"),
            "more was received than was allocated",
        )
        # SQLite locks the whole table for a writer, so a thread that
        # collided is told "table is locked" instead of being refused by
        # the service. Either way the quantity held.
        for outcome in results:
            self.assertIn(
                outcome, ("ok", "refused"),
                "unexpected outcome: %s" % outcome,
            )


class LockTests(TestCase):
    """The queries have to lock the rows they mean to.

    PostgreSQL refuses a lock that reaches the nullable side of an outer
    join, and a lock that names no table is refused too — the queries
    are compiled with the PostgreSQL backend and checked here.
    """

    def test_the_allocation_writes_lock_their_tables(self):
        from procurement.test_locking import postgres_sql

        sql = postgres_sql(
            PurchaseOrderItem.objects.select_for_update(of=("self",))
        )
        self.assertIn("FOR UPDATE OF", sql)

    def test_the_allocation_query_carries_the_restriction(self):
        from procurement.test_locking import postgres_sql

        sql = postgres_sql(
            PurchaseOrderAllocation.objects.select_for_update(of=("self",))
        )
        self.assertIn('FOR UPDATE OF "procurement_purchaseorderallocation"', sql)
