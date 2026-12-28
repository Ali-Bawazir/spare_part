from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from inventory.models import SparePart


class Supplier(models.Model):
    class Type(models.TextChoices):
        PARTS_SUPPLIER = "parts_supplier", _("Parts supplier")
        REPAIR_VENDOR = "repair_vendor", _("Repair vendor")

    name = models.CharField(max_length=255, unique=True)
    contact = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    supplier_type = models.CharField(
        max_length=20,
        choices=Type.choices,
        default=Type.PARTS_SUPPLIER,
        db_index=True,
        help_text=_(
            "What this supplier does for us: a parts supplier sells spare parts, "
            "a repair vendor fixes damaged parts. These are mutually exclusive — "
            "if a supplier does both, create two separate Supplier records."
        ),
    )
    is_repair_vendor = models.BooleanField(
        default=False,
        db_index=True,
        help_text=_(
            "DEPRECATED: derived from `supplier_type`. Kept for back-compat in "
            "queries and admin filters. Will be removed once callers are migrated."
        ),
    )
    code = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        blank=True,
        null=True,
        # Bug fix: was SlugField, which only accepts ASCII. CharField allows
        # Arabic and other non-ASCII codes. DB column type is unchanged
        # (VARCHAR(64)); only form-validator behavior changes.
        help_text=_("Unique supplier code. Use letters, digits, and dashes (e.g. SUP-001 or MWRD-001). "
                  "Used in QR format SUPPLIER:{code}."),
    )
    contact_person = models.CharField(max_length=128, blank=True)
    phone = models.CharField(max_length=64, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        if self.code:
            return f"{self.code} — {self.name}"
        return self.name

    def save(self, *args, **kwargs):
        # Keep the deprecated is_repair_vendor boolean in sync with the
        # canonical supplier_type field. This lets existing queries that
        # filter on is_repair_vendor keep working while we migrate callers.
        self.is_repair_vendor = self.supplier_type == self.Type.REPAIR_VENDOR

        is_new = self.pk is None
        old_code = None
        if not is_new and self.__class__.objects.filter(pk=self.pk).exists():
            old_code = self.__class__.objects.get(pk=self.pk).code
        super().save(*args, **kwargs)
        if is_new or (old_code != self.code and self.code):
            try:
                from inventory.qr_utils import save_supplier_qr
                save_supplier_qr(self.code)
            except Exception:
                pass


class PurchaseRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pending officer")
        PARTIALLY_CONVERTED = "partially_converted", _("Partly converted to PO")
        CONVERTED_TO_PO = "converted_to_po", _("Converted to PO")
        PARTIALLY_FULFILLED = "partially_fulfilled", _("Partially fulfilled")
        FULFILLED = "fulfilled", _("Fulfilled")
        CANCELLED = "cancelled", _("Cancelled")

    # The business moves a request forward, and the moves are a small,
    # closed set. They are written down here so that every place that
    # changes a status checks the same table.
    #
    # A request can go back to PENDING when the order it was converted to
    # is cancelled: the demand is still there, but nothing is on order.
    VALID_TRANSITIONS = {
        Status.PENDING: {
            Status.PARTIALLY_CONVERTED,
            Status.CONVERTED_TO_PO,
            Status.PARTIALLY_FULFILLED,
            Status.FULFILLED,
            Status.CANCELLED,
        },
        Status.PARTIALLY_CONVERTED: {
            Status.CONVERTED_TO_PO,
            Status.PARTIALLY_FULFILLED,
            Status.FULFILLED,
            Status.CANCELLED,
            Status.PENDING,
        },
        Status.CONVERTED_TO_PO: {
            Status.PARTIALLY_FULFILLED,
            Status.FULFILLED,
            Status.CANCELLED,
            Status.PENDING,
        },
        Status.PARTIALLY_FULFILLED: {
            Status.FULFILLED,
            Status.CANCELLED,
            Status.PENDING,
        },
        # A fulfilled request is not released back to pending: the goods
        # arrived, and cancelling the order must not reopen the demand.
        Status.FULFILLED: {
            Status.CANCELLED,
        },
        Status.CANCELLED: set(),
    }

    number = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        editable=False,
        db_index=True,
        help_text=_(
            "PR-YYYY-NNNN, generated automatically. The human-facing "
            "identity of the request."
        ),
    )
    notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    # --- Deprecated -------------------------------------------------------
    # The part, the quantity and the asset moved to the request's *lines*.
    # These columns are kept for one release so a rollback needs no schema
    # work and no data movement — the old values are still in them. They
    # are read by nothing. A later migration drops them.
    part = models.ForeignKey(
        SparePart, on_delete=models.PROTECT, related_name="+",
        null=True, blank=True,
        help_text=_("Deprecated — the part lives on the request's lines."),
    )
    quantity = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True,
        help_text=_("Deprecated — the quantity lives on the request's lines."),
    )
    work_order = models.ForeignKey(
        "maintenance.WorkOrder", on_delete=models.SET_NULL, related_name="+",
        null=True, blank=True,
        help_text=_("Deprecated — the work order lives on the request's lines."),
    )
    machine = models.ForeignKey(
        "maintenance.Machine", on_delete=models.SET_NULL, related_name="+",
        null=True, blank=True,
        help_text=_("Deprecated — the machine lives on the request's lines."),
    )
    component = models.ForeignKey(
        "maintenance.Machine", on_delete=models.SET_NULL, related_name="+",
        null=True, blank=True, limit_choices_to={"asset_level": 5},
        help_text=_("Deprecated — the component lives on the request's lines."),
    )
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True,
        help_text=_("Deprecated — the price lives on the request's lines."),
    )
    source_shortage_report = models.ForeignKey(
        "inventory.PartShortageReport", on_delete=models.SET_NULL, related_name="+",
        null=True, blank=True,
        help_text=_("Deprecated — the shortage lives on the request's lines."),
    )
    purchase_order = models.ForeignKey(
        "PurchaseOrder", on_delete=models.SET_NULL, related_name="+",
        null=True, blank=True,
        help_text=_(
            "Deprecated — the orders a request answers are derived from its "
            "allocations, so a request may be answered by several."
        ),
    )
    quantity_manually_edited = models.BooleanField(
        default=False,
        help_text=_(
            "Deprecated — the flag lives on the request's lines."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="purchase_requests_created",
    )
    supplier = models.ForeignKey(
        Supplier,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_requests",
    )
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_requests_handled",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        label = self.number or f"#{self.pk}"
        lines = list(self.lines.all())
        if len(lines) == 1:
            return f"PR {label} — {lines[0].part.sku} x{lines[0].quantity}"
        return f"PR {label} — {len(lines)} lines"

    @property
    def primary_line(self):
        """The first live line — the one a single-line request has.

        Most requests are about one part, and a great deal of the app
        (the PDF, the notifications, the lists) shows one part. This is
        that part, without pretending a multi-line request has a single
        demand.
        """
        return self.lines.exclude(
            cancelled_at__isnull=False, status=PurchaseRequestLine.Status.CANCELLED,
        ).first() or self.lines.first()

    @property
    def quantity_ordered(self) -> Decimal:
        """How much of this request has been committed to a purchase order."""
        return sum(
            (line.quantity_ordered for line in self.lines.all()), Decimal("0")
        )

    @property
    def quantity_received(self) -> Decimal:
        """How much of this request has actually arrived."""
        return sum(
            (line.quantity_received for line in self.lines.all()), Decimal("0")
        )

    @property
    def quantity_requested(self) -> Decimal:
        """What the request asks for, across all its lines."""
        return sum(
            (line.quantity for line in self.lines.all()), Decimal("0")
        )

    @property
    def primary_order(self):
        """The first order this request was allocated on.

        A request may be answered by several orders — one for part of it,
        another for the rest — so this is the first, not the only one.
        """
        orders = self.orders
        return orders[0] if orders else None

    @property
    def orders(self):
        """The purchase orders that answer this request.

        A request may be answered by several orders — one order for part
        of it, another for the rest — so this is a list, not a link.
        """
        return PurchaseOrder.objects.filter(
            items__allocations__purchase_request=self
        ).distinct()

    def sync_status(self) -> str:
        """Recompute the request's status from its lines and save it.

        The request is the document; the lines carry the truth. A request
        is partly converted when some of its lines are on an order and
        some are not, and partly fulfilled when some of the goods have
        arrived. Committing a promise and receiving the goods are
        different things, and the status says which one has happened.
        """
        lines = list(self.lines.all())
        live = [
            line for line in lines
            if not line.cancelled_at and line.status != PurchaseRequestLine.Status.CANCELLED
        ]
        if not live:
            new_status = self.Status.CANCELLED
        elif all(
            line.status == PurchaseRequestLine.Status.RECEIVED for line in live
        ):
            new_status = self.Status.FULFILLED
        elif any(
            line.status in (
                PurchaseRequestLine.Status.PARTIALLY_RECEIVED,
                PurchaseRequestLine.Status.RECEIVED,
            )
            for line in live
        ):
            new_status = self.Status.PARTIALLY_FULFILLED
        elif all(
            line.status in (
                PurchaseRequestLine.Status.ORDERED,
                PurchaseRequestLine.Status.PARTIALLY_RECEIVED,
                PurchaseRequestLine.Status.RECEIVED,
            )
            for line in live
        ):
            new_status = self.Status.CONVERTED_TO_PO
        elif any(line.status != PurchaseRequestLine.Status.PENDING for line in live):
            new_status = self.Status.PARTIALLY_CONVERTED
        else:
            new_status = self.Status.PENDING
        if new_status != self.status:
            self.status = new_status
            self.save(update_fields=["status", "updated_at"])
        return new_status

    def save(self, *args, **kwargs):
        """Generate the PR number if it does not have one yet.

        The same race-safe shape as the purchase order's number: a
        SELECT-MAX-then-INSERT is not atomic for two concurrent creates,
        so a collision is retried with the maximum refreshed between
        attempts.
        """
        from django.db import IntegrityError, transaction

        if not self.number:
            year = timezone.now().year
            prefix = f"PR-{year}-"
            last_integrity_error: IntegrityError | None = None
            for _attempt in range(5):
                last_suffix = None
                for existing in (
                    PurchaseRequest.objects.filter(number__startswith=prefix)
                    .order_by("-number")
                    .values_list("number", flat=True)[:50]
                ):
                    try:
                        n = int(existing[len(prefix):])
                        if last_suffix is None or n > last_suffix:
                            last_suffix = n
                    except (TypeError, ValueError):
                        continue
                next_num = (last_suffix or 0) + 1
                self.number = f"PR-{year}-{next_num:04d}"
                try:
                    with transaction.atomic():
                        super().save(*args, **kwargs)
                    return
                except IntegrityError as exc:
                    last_integrity_error = exc
                    self.number = None  # force regeneration on next loop
                    continue
            raise RuntimeError(
                f"PurchaseRequest.save: exhausted 5 retries on UNIQUE number "
                f"collision ({type(last_integrity_error).__name__}: "
                f"{last_integrity_error})."
            ) from last_integrity_error
        super().save(*args, **kwargs)

    def can_transition_to(self, new_status: str) -> bool:
        """Is this status change one the business allows?

        A request that is already cancelled is finished; everything else
        may move within the set in VALID_TRANSITIONS.
        """
        if new_status == self.status:
            # A status may always be set to what it already is — the
            # derived ones are written on every receipt.
            return True
        # Some older rows were written with the status in capitals. Look
        # the set up by the lower-case name so they can still move.
        allowed = self.VALID_TRANSITIONS.get((self.status or "").lower(), set())
        return new_status in allowed

    def clean(self):
        super().clean()
        from maintenance.validators import validate_component_belongs_to_machine
        if self.machine_id and self.component_id:
            validate_component_belongs_to_machine(self.component, self.machine)



class PurchaseRequestLine(models.Model):
    """One spare-part line on a purchase request.

    A request is the document the business raised; a line is the demand
    for one part. The four quantities are kept apart, because they answer
    different questions:

        quantity          what the business asked for       (here)
        quantity_ordered  what procurement committed       (the allocations)
        quantity_received what actually arrived           (the allocations)
        quantity_issued   what was moved to a work order   (the allocations)

    The last three are derived from the allocations that answer this
    line. A line may be answered by several purchase orders, and one
    purchase order may answer several lines — the allocation is what
    links them, which is why a request can be partly ordered and still
    open for more purchasing.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Not ordered yet")
        PARTIALLY_ORDERED = "partially_ordered", _("Partly ordered")
        ORDERED = "ordered", _("Ordered")
        PARTIALLY_RECEIVED = "partially_received", _("Partly received")
        RECEIVED = "received", _("Received")
        CANCELLED = "cancelled", _("Cancelled")

    purchase_request = models.ForeignKey(
        "PurchaseRequest",
        on_delete=models.CASCADE,
        related_name="lines",
    )
    part = models.ForeignKey(
        SparePart, on_delete=models.PROTECT, related_name="purchase_request_lines",
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    work_order = models.ForeignKey(
        "maintenance.WorkOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_request_lines",
    )
    machine = models.ForeignKey(
        "maintenance.Machine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_request_lines",
    )
    component = models.ForeignKey(
        "maintenance.Machine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="component_purchase_request_lines",
        limit_choices_to={"asset_level": 5},
    )
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True,
    )
    notes = models.TextField(blank=True)
    source_shortage_report = models.ForeignKey(
        "inventory.PartShortageReport",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_request_lines",
        help_text=_(
            "Set when this line was auto-created from a shortage decision. "
            "Null for manual lines. SET_NULL on delete (closing the "
            "shortage does not delete the request)."
        ),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    cancelled_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_("When the manager withdrew this line from the request."),
    )
    quantity_manually_edited = models.BooleanField(
        default=False,
        help_text=_(
            "Set when a manager changes the requested quantity by hand. "
            "The shortage flow stops managing an edited line, so a later "
            "shortage decision cannot silently overwrite what the "
            "manager decided."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self) -> str:
        return f"{self.part.sku} x{self.quantity}"

    # --- the derived quantities ----------------------------------------

    def _allocations(self):
        return PurchaseOrderAllocation.objects.filter(
            purchase_request_line=self
        ).exclude(status=PurchaseOrderAllocation.Status.CANCELLED)

    @property
    def quantity_ordered(self) -> Decimal:
        """How much of this demand is committed to a purchase order."""
        return sum(
            (a.quantity_allocated or Decimal("0")) for a in self._allocations()
        )

    @property
    def quantity_received(self) -> Decimal:
        """How much of this demand has actually arrived."""
        return sum(
            (a.quantity_received or Decimal("0")) for a in self._allocations()
        )

    @property
    def quantity_issued(self) -> Decimal:
        """How much of this demand has been moved onto a work order."""
        return sum(
            (a.quantity_issued or Decimal("0")) for a in self._allocations()
        )

    @property
    def quantity_uncommitted(self) -> Decimal:
        """How much of this demand is not on an order yet.

        This is what may still be bought, and what may still be edited:
        the part of the demand that is already committed belongs to an
        order and can only be changed by changing that order.
        """
        return max(
            Decimal("0"),
            (self.quantity or Decimal("0")) - self.quantity_ordered,
        )

    @property
    def derived_status(self) -> str:
        """The status this line's quantities imply.

        Committing a promise and receiving the goods are different
        things, and the status says which has happened:

            pending            nothing is on order
            partially_ordered  part of the demand is on order
            ordered            all of it is on order
            partially_received some of it has arrived
            received           all of it has arrived
        """
        demand = self.quantity or Decimal("0")
        ordered = self.quantity_ordered
        received = self.quantity_received
        # A withdrawn line is cancelled, whether it was withdrawn by
        # cancelling the request or by clearing the field itself.
        if self.cancelled_at or self.status == self.Status.CANCELLED:
            return self.Status.CANCELLED
        if demand > 0 and received >= demand:
            return self.Status.RECEIVED
        if received > 0:
            return self.Status.PARTIALLY_RECEIVED
        if demand > 0 and ordered >= demand:
            return self.Status.ORDERED
        if ordered > 0:
            return self.Status.PARTIALLY_ORDERED
        return self.Status.PENDING

    def sync_status(self) -> str:
        """Bring the stored status in line with the allocations."""
        derived = self.derived_status
        if derived != self.status:
            self.status = derived
            self.save(update_fields=["status", "updated_at"])
        return derived

    def save(self, *args, **kwargs):
        """Save the line, then let the request's own columns follow it.

        The request used to hold the part, the quantity and the work
        order itself. Those columns stay for one release, so a rollback
        needs no data work, and they now mirror the request's **first
        line** — the one the old code would have read.
        """
        super().save(*args, **kwargs)
        self.mirror_onto_request()

    def mirror_onto_request(self) -> None:
        """Write this line's values into the request's own columns.

        Only the request's first line does it: a request with several
        lines has no single part, and the old columns cannot hold more
        than one.
        """
        request = self.purchase_request
        if request is None:
            return
        primary = request.lines.order_by("pk").first()
        if primary is None or primary.pk != self.pk:
            return
        request.part_id = self.part_id
        request.quantity = self.quantity
        request.work_order_id = self.work_order_id
        request.machine_id = self.machine_id
        request.component_id = self.component_id
        request.unit_price = self.unit_price
        request.source_shortage_report_id = self.source_shortage_report_id
        request.quantity_manually_edited = self.quantity_manually_edited
        request.save(update_fields=[
            "part", "quantity", "work_order", "machine", "component",
            "unit_price", "source_shortage_report", "quantity_manually_edited",
            "updated_at",
        ])


class PurchaseOrder(models.Model):
    """Actual procurement order sent to a supplier."""

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        SENT = "sent", _("Sent to supplier")
        PARTIAL_RECEIVED = "partial", _("Partial received")
        RECEIVED = "received", _("Fully received")
        CLOSED_SHORT = "closed_short", _("Closed short")
        CANCELLED = "cancelled", _("Cancelled")

    # The business moves an order forward, and the moves are a small,
    # closed set. Written down here so that every place that changes a
    # status checks the same table.
    #
    # RECEIVED and PARTIAL_RECEIVED are *derived* from what has actually
    # arrived, not chosen by a person, so they are not in this table. An
    # order that has been received is finished: it cannot be cancelled or
    # closed short, and only the receipts can move it.
    VALID_TRANSITIONS = {
        Status.DRAFT: {
            Status.SENT,
            Status.CANCELLED,
            Status.CLOSED_SHORT,
        },
        Status.SENT: {
            Status.CANCELLED,
            Status.CLOSED_SHORT,
        },
        Status.PARTIAL_RECEIVED: {
            Status.CLOSED_SHORT,
        },
        Status.RECEIVED: set(),
        Status.CLOSED_SHORT: set(),
        Status.CANCELLED: set(),
    }

    po_number = models.CharField(max_length=20, unique=True, editable=False)
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )
    invoice_ref = models.CharField(max_length=120, blank=True)
    expected_delivery = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    cancellation_reason = models.TextField(blank=True, default="")
    notes = models.TextField(blank=True)

    # Supplier invoice (captured at receive time, distinct from PO-level invoice_ref)
    supplier_invoice_number = models.CharField(max_length=120, blank=True)
    supplier_invoice_date   = models.DateField(null=True, blank=True)
    supplier_invoice_total  = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    currency                = models.CharField(max_length=3, default="USD")
    exchange_rate           = models.DecimalField(max_digits=12, decimal_places=6, default=1,
        help_text=_("PO currency → site currency at receive time"))
    invoice_attachment      = models.ForeignKey("maintenance.Attachment", on_delete=models.SET_NULL,
                                                null=True, blank=True, related_name="po_invoice_for")

    # Delivery metadata
    received_by       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name="pos_received")
    inspected_by      = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name="pos_inspected")
    received_at       = models.DateTimeField(null=True, blank=True)
    carrier           = models.CharField(max_length=120, blank=True)
    tracking_number   = models.CharField(max_length=120, blank=True)
    delivery_note_ref = models.CharField(max_length=120, blank=True)
    delivery_date     = models.DateField(null=True, blank=True)
    condition_notes   = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="purchase_orders_created",
    )
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_orders_handled",
    )
    reorder_source = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reorders",
        db_index=True,
        help_text=_("If this PO was created by reordering an earlier PO, the source PO's id. "
                  "Lets the manager trace the lineage and view the original pricing."),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"PO-{self.po_number}"

    def can_transition_to(self, new_status: str) -> bool:
        """Is this status change one the business allows?

        A status may always be set to what it already is — the derived
        ones are written on every receipt.
        """
        if new_status == self.status:
            return True
        allowed = self.VALID_TRANSITIONS.get((self.status or "").lower(), set())
        return new_status in allowed

    @property
    def linked_request_lines(self):
        """The request lines this order answers.

        An order may answer several lines of a request, and a request line
        may be answered by several orders — so this is derived from the
        allocations, not a link on either side.
        """
        return PurchaseRequestLine.objects.filter(
            po_allocations__purchase_order_item__purchase_order=self
        ).distinct()

    @property
    def linked_requests(self):
        """The requests this order answers."""
        return PurchaseRequest.objects.filter(
            lines__po_allocations__purchase_order_item__purchase_order=self
        ).distinct()

    def save(self, *args, **kwargs):
        from django.db import IntegrityError, transaction

        self._guard_received_status(kwargs)

        if not self.po_number:
            year = timezone.now().year
            prefix = f"PO-{year}-"
            # Race-safe numbering: SELECT-MAX-then-INSERT is not atomic for two
            # concurrent creates. Retry on IntegrityError, refreshing max between
            # attempts. Uses portable Python-side cast (int(...)) so the same
            # code path works on Postgres and SQLite (Phase 1 v1.0.0 hardening:
            # the previous RawSQL "CAST(SUBSTRING(po_number FROM n) AS INTEGER)"
            # raised sqlite3.OperationalError on SQLite).
            last_integrity_error: IntegrityError | None = None
            for _attempt in range(5):
                last_suffix = None
                for existing in (
                    PurchaseOrder.objects.filter(po_number__startswith=prefix)
                    .order_by("-po_number")
                    .values_list("po_number", flat=True)[:50]
                ):
                    try:
                        n = int(existing[len(prefix):])
                        if last_suffix is None or n > last_suffix:
                            last_suffix = n
                    except (TypeError, ValueError):
                        continue
                next_num = (last_suffix or 0) + 1
                self.po_number = f"PO-{year}-{next_num:04d}"
                try:
                    with transaction.atomic():
                        super().save(*args, **kwargs)
                    return
                except IntegrityError as exc:
                    last_integrity_error = exc
                    self.po_number = ""  # force regeneration on next loop
                    continue
            raise RuntimeError(
                f"PurchaseOrder.save: exhausted 5 retries on UNIQUE po_number "
                f"collision ({type(last_integrity_error).__name__}: "
                f"{last_integrity_error})."
            ) from last_integrity_error
        super().save(*args, **kwargs)

    @property
    def is_locked(self) -> bool:
        return self.status in (
            self.Status.RECEIVED,
            self.Status.CLOSED_SHORT,
            self.Status.CANCELLED,
        )

    @property
    def has_receipts(self) -> bool:
        """True when at least one line of this PO has a receipt."""
        if not self.pk:
            return False
        return self.items.filter(received_qty__gt=0).exists()

    def _guard_received_status(self, kwargs) -> None:
        """A PO may only claim "received" if something was actually received.

        The status used to be a free-text dropdown on the PO form, so a PO
        could be saved as "Fully received" with no receipt at all. That
        locked the PO (``is_locked``) and blocked the receive flow — the
        only code path that updates stock. The status is now derived from
        the receipt, and this guard heals any row that still claims to be
        received without a receipt.
        """
        if self.status not in (self.Status.RECEIVED, self.Status.PARTIAL_RECEIVED):
            return
        if not self.pk or self.has_receipts:
            return
        # A receipt date means the goods really did arrive (older rows
        # recorded the receipt on the PO only, not on the lines) — leave
        # those alone. A PO with no receipt date and no line receipt was
        # simply *typed* as received, which is what we are healing.
        if self.received_at is not None:
            return
        previous = (
            type(self).objects.filter(pk=self.pk)
            .values_list("status", flat=True)
            .first()
        )
        if previous in (self.Status.RECEIVED, self.Status.PARTIAL_RECEIVED):
            # The stored status was the typed one — the PO was issued to
            # the supplier, so it goes back to "sent" and can be received.
            fallback = self.Status.SENT
        else:
            fallback = previous or self.Status.DRAFT
        import logging

        logging.getLogger(__name__).warning(
            "PO %s claims status=%s but no line has a receipt — falling back to %s",
            self.po_number or self.pk, self.status, fallback,
        )
        self.status = fallback
        self.received_at = None
        # Make sure the corrected status is actually written.
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            fields = list(update_fields)
            if "status" not in fields:
                fields.append("status")
            if "received_at" not in fields:
                fields.append("received_at")
            kwargs["update_fields"] = fields

    @property
    def total_ordered_value(self) -> Decimal:
        return sum(item.total_price or Decimal("0") for item in self.items.all())

    @property
    def total_received_value(self) -> Decimal:
        total = Decimal("0")
        for item in self.items.all():
            price = item.actual_unit_price if item.actual_unit_price is not None else item.negotiated_unit_price
            total += item.received_qty * price
        return total


class PurchaseOrderItem(models.Model):
    """Line item on a purchase order tracking ordered vs received."""

    class Condition(models.TextChoices):
        GOOD     = "good",     _("Good")
        DAMAGED  = "damaged",  _("Damaged (quarantine)")
        REJECTED = "rejected", _("Rejected at inspection")

    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name="items",
    )
    part = models.ForeignKey(
        SparePart,
        on_delete=models.PROTECT,
        related_name="po_items",
        null=True,
        blank=True,
    )
    ordered_qty = models.DecimalField(max_digits=14, decimal_places=3)
    received_qty = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    negotiated_unit_price = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0"),
        help_text=_("Price agreed on the PO. Renamed from unit_price."))
    actual_unit_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True,
        help_text=_("What was actually invoiced by the supplier. Used for weighted-avg cost recompute."))
    total_price = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0"))
    damaged_qty       = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    rejected_qty      = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    backordered_qty   = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"),
        help_text=_(
            "Units the supplier owes but hasn't delivered. "
            "Phase 4 invariant: ordered_qty = received_qty + backordered_qty "
            "(maintained on every receive + on close_short)."
        ))
    condition         = models.CharField(max_length=16, choices=Condition.choices, default=Condition.GOOD)
    line_note         = models.CharField(max_length=500, blank=True)

    class Meta:
        verbose_name_plural = _("purchase order items")

    def __str__(self) -> str:
        return f"{self.part.sku} x{self.ordered_qty} (recv {self.received_qty})"

    def clean(self):
        super().clean()
        if not self.part_id:
            raise ValidationError(_("A PO line item must reference a part."))

    @property
    def remaining_qty(self) -> Decimal:
        return self.ordered_qty - self.received_qty

    def sync_backordered(self) -> None:
        """Keep the line invariant ``ordered = received + backordered`` true.

        A line that has not been received yet owes the supplier the whole
        ordered quantity. The invariant used to be maintained only inside
        the receive flow, so a freshly created PO line carried
        ``backordered_qty = 0`` while ``ordered_qty = 6`` — a silent
        violation of the documented invariant.
        """
        self.backordered_qty = max(
            Decimal("0"),
            (self.ordered_qty or Decimal("0")) - (self.received_qty or Decimal("0")),
        )

    def save(self, *args, **kwargs):
        price = self.actual_unit_price if self.actual_unit_price is not None else self.negotiated_unit_price
        if self.ordered_qty and price:
            self.total_price = self.ordered_qty * price
        super().save(*args, **kwargs)


class PurchaseOrderAllocation(models.Model):
    """Where part of an order line's quantity is meant to go.

    A purchase order can serve several purposes at once: one or more work
    orders, several purchase requests, or general warehouse replenishment.
    The line carries the ordered quantity; the allocations say how much of
    it is meant for each destination, and how much has arrived and been
    issued against it.

    The three quantities are kept apart on purpose:

    * ``quantity_allocated`` — the supplier's commitment, per destination;
    * ``quantity_received`` — what physically arrived;
    * ``quantity_issued`` — what was transferred to a work order.

    Rows are never deleted. A change that cannot be made by moving
    outstanding quantity is a reversal or a transfer, so the history and
    the financial records stay intact.
    """

    class Purpose(models.TextChoices):
        WORK_ORDER = "work_order", _("Work order")
        PURCHASE_REQUEST = "purchase_request", _("Purchase request")
        STOCK = "stock", _("General stock")

    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        PARTIALLY_RECEIVED = "partially_received", _("Partially received")
        RECEIVED = "received", _("Received")
        CANCELLED = "cancelled", _("Cancelled")

    purchase_order_item = models.ForeignKey(
        PurchaseOrderItem,
        on_delete=models.CASCADE,
        related_name="allocations",
    )
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    work_order = models.ForeignKey(
        "maintenance.WorkOrder",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="po_allocations",
    )
    purchase_request = models.ForeignKey(
        PurchaseRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="po_allocations",
    )
    purchase_request_line = models.ForeignKey(
        "PurchaseRequestLine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="po_allocations",
        help_text=_(
            "The line of the request this allocation answers. An order may "
            "answer several lines of a request, and a request may be "
            "answered by several orders."
        ),
    )
    quantity_allocated = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    quantity_received = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    quantity_issued = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="po_allocations_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["purchase_order_item_id", "id"]
        constraints = [
            models.CheckConstraint(
                check=models.Q(quantity_allocated__gte=0),
                name="po_allocation_allocated_not_negative",
            ),
            models.CheckConstraint(
                check=models.Q(quantity_received__gte=0),
                name="po_allocation_received_not_negative",
            ),
            models.CheckConstraint(
                check=models.Q(quantity_issued__gte=0),
                name="po_allocation_issued_not_negative",
            ),
            models.CheckConstraint(
                check=models.Q(quantity_received__lte=models.F("quantity_allocated")),
                name="po_allocation_received_within_allocated",
            ),
            models.CheckConstraint(
                check=models.Q(quantity_issued__lte=models.F("quantity_received")),
                name="po_allocation_issued_within_received",
            ),
            # The purpose has to match the destination it names.
            models.CheckConstraint(
                check=(
                    models.Q(purpose="work_order", work_order__isnull=False, purchase_request__isnull=True)
                    | models.Q(purpose="purchase_request", purchase_request__isnull=False)
                    | models.Q(purpose="stock", work_order__isnull=True, purchase_request__isnull=True)
                ),
                name="po_allocation_purpose_matches_destination",
            ),
        ]
        indexes = [
            models.Index(fields=["purchase_order_item"]),
            models.Index(fields=["work_order"]),
            models.Index(fields=["purchase_request"]),
        ]

    def __str__(self):
        return f"Allocation {self.pk} — {self.get_purpose_display()} {self.quantity_allocated}"

    @property
    def quantity_outstanding(self) -> Decimal:
        """What has been ordered for this destination but has not arrived."""
        return max(
            Decimal("0"),
            (self.quantity_allocated or Decimal("0")) - (self.quantity_received or Decimal("0")),
        )

    @property
    def quantity_received_not_issued(self) -> Decimal:
        """What has arrived and is still in the warehouse."""
        return max(
            Decimal("0"),
            (self.quantity_received or Decimal("0")) - (self.quantity_issued or Decimal("0")),
        )

    @property
    def is_active(self) -> bool:
        return self.status != self.Status.CANCELLED

    @property
    def destination_label(self) -> str:
        if self.purpose == self.Purpose.WORK_ORDER and self.work_order_id:
            return f"WO-{self.work_order.number}"
        if self.purpose == self.Purpose.PURCHASE_REQUEST and self.purchase_request_id:
            # The request's number is its name — PR-2026-0013 is what the
            # procurement officer reads out over the phone. A request from
            # before the numbers existed has only its id.
            request = self.purchase_request
            number = getattr(request, "number", "") or ""
            return number or f"PR #{self.purchase_request_id}"
        return _("General stock")

    def sync_status(self) -> None:
        """Keep the status in step with the quantities."""
        if self.status == self.Status.CANCELLED:
            return
        received = self.quantity_received or Decimal("0")
        if received <= 0:
            self.status = self.Status.OPEN
        elif received >= (self.quantity_allocated or Decimal("0")):
            self.status = self.Status.RECEIVED
        else:
            self.status = self.Status.PARTIALLY_RECEIVED

    def save(self, *args, **kwargs):
        """An allocation that names a request names its line too.

        A request with one line has only one thing it could mean, so the
        line is filled in. A request with several lines is left alone:
        there the caller has to say which line this allocation answers.
        """
        if self.purchase_request_line_id is None and self.purchase_request_id:
            lines = list(
                PurchaseRequestLine.objects.filter(
                    purchase_request_id=self.purchase_request_id
                ).values_list("id", flat=True)[:2]
            )
            if len(lines) == 1:
                self.purchase_request_line_id = lines[0]
        return super().save(*args, **kwargs)
