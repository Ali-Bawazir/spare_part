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
            Status.CONVERTED_TO_PO,
            Status.PARTIALLY_FULFILLED,
            Status.FULFILLED,
            Status.CANCELLED,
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
    quantity_manually_edited = models.BooleanField(
        default=False,
        help_text=_(
            "Set when a manager changes the requested quantity by hand. "
            "The shortage flow stops managing an edited request, so a "
            "later shortage decision cannot silently overwrite what the "
            "manager decided."
        ),
    )

    part = models.ForeignKey(SparePart, on_delete=models.PROTECT, related_name="purchase_requests")
    work_order = models.ForeignKey(
        "maintenance.WorkOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_requests",
    )
    machine = models.ForeignKey(
        "maintenance.Machine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_requests",
    )
    component = models.ForeignKey(
        "maintenance.Machine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="component_purchase_requests",
        limit_choices_to={"asset_level": 5},
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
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
    purchase_order = models.ForeignKey(
        "PurchaseOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_requests",
    )
    source_shortage_report = models.ForeignKey(
        "inventory.PartShortageReport",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="purchase_requests",
        help_text=_(
            "Set when this PR was auto-created from a shortage decision. "
            "Null for manual PRs. SET_NULL on delete (closing the shortage "
            "does not delete the PR)."
        ),
    )
    unit_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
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
        return f"PR {label} — {self.part.sku} x{self.quantity}"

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
            return f"PR #{self.purchase_request_id}"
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
