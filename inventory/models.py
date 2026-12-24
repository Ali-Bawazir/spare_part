from decimal import Decimal
import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _


class Inventory(models.Model):
    """Per-site stock truth. Unique per (part, site)."""
    part = models.ForeignKey("SparePart", on_delete=models.PROTECT, related_name="inventory_items")
    site = models.ForeignKey("maintenance.Site", on_delete=models.PROTECT, related_name="inventory_items")
    quantity_available = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    quantity_quarantine = models.DecimalField(max_digits=14, decimal_places=3, default=0,
        help_text=_("Damaged units received from suppliers. Not visible to maintenance. "
                  "Distinct from quantity_available (usable) and quantity_rejected (audit only)."))
    quantity_rejected   = models.DecimalField(max_digits=14, decimal_places=3, default=0,
        help_text=_("Units rejected at inspection. Not in inventory; tracked for audit only."))
    rack_location = models.CharField(max_length=64, blank=True)
    last_counted_at = models.DateTimeField(null=True, blank=True)
    last_counted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="inventory_counts",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ["part", "site"]
        verbose_name_plural = _("inventories")

    def __str__(self) -> str:
        return f"{self.part.name} @ {self.site.code} ({self.quantity_available})"

    def compute_quantity_reserved(self) -> Decimal:
        """Source-of-truth reserved quantity: sum of ACTIVE InventoryReservation rows
        for this (part, site). Use this instead of the deprecated
        `quantity_reserved` DB field for any decision that needs the live
        value (free-stock computation, shortage decisions, etc.).
        """
        from django.db.models import Sum
        from .models import InventoryReservation
        agg = (
            InventoryReservation.objects
            .filter(part=self.part, status=InventoryReservation.Status.ACTIVE)
            .aggregate(total=Sum("quantity"))["total"]
        )
        return agg or Decimal("0")


class SparePart(models.Model):
    class ItemType(models.TextChoices):
        SPARE_PART = "spare_part", _("Spare Part")
        CONSUMABLE = "consumable", _("Consumable")
        REUSABLE_TOOL = "reusable_tool", _("Reusable Tool")

    sku = models.SlugField(max_length=64, unique=True)
    qr_code = models.CharField(
        max_length=128,
        blank=True,
        help_text=_("Auto-generated from SKU. Used in PART QR format."),
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=64, blank=True)
    unit = models.CharField(max_length=32, blank=True)
    item_type = models.CharField(
        max_length=20,
        choices=ItemType.choices,
        default=ItemType.SPARE_PART,
        db_index=True,
        help_text=_(
            "spare_part = normal inventory item; "
            "consumable = decreases when issued; "
            "reusable_tool = managed as physical units in a tool pool."
        ),
    )
    is_consumable = models.BooleanField(default=False, db_index=True)
    allow_operator_consumption = models.BooleanField(
        default=False,
        db_index=True,
        help_text=_("When True, operators can self-log this item via /consumables/"),
    )
    quantity_on_hand = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    min_stock_level = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("0"))
    max_stock_level = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    is_repairable = models.BooleanField(default=False)
    avg_cost = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    supplier = models.ForeignKey(
        "procurement.Supplier",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="parts",
    )
    last_purchase_cost = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text=_("Most recent unit purchase price."),
    )
    status = models.CharField(
        max_length=20,
        choices=[
            ("active", _("Active")),
            ("obsolete", _("Obsolete")),
            ("discontinued", _("Discontinued")),
        ],
        default="active",
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["qr_code"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.sku})"

    def is_low_stock(self, site=None) -> bool:
        from maintenance.models import Site
        default_site = Site.objects.filter(is_default=True).first()
        target_site = site or default_site
        if target_site:
            inv = self.inventory_items.filter(site=target_site).first()
            if inv:
                # Phase 7.8: use live aggregate (sum of ACTIVE reservations)
                # instead of the deprecated DB field.
                return (inv.quantity_available - inv.compute_quantity_reserved()) <= self.min_stock_level
        total = sum(
            inv.quantity_available - inv.compute_quantity_reserved()
            for inv in self.inventory_items.all()
        )
        return total <= self.min_stock_level

    @property
    def image_status(self):
        """Return 'COMPLETE' if a primary image is attached, else 'MISSING'."""
        from maintenance.models import Attachment
        has_primary = Attachment.objects.filter(
            entity_type="spare_part",
            entity_id=self.pk,
            is_primary=True,
        ).exists()
        return "COMPLETE" if has_primary else "MISSING"

    @property
    def has_primary_image(self):
        """True if a primary image is attached."""
        return self.image_status == "COMPLETE"

    @property
    def image_url(self):
        """Full-size URL of the primary image attachment, or None.

        Returns the original-size file URL (NOT the thumbnail). The
        primary thumbnail should be displayed via the
        ``{% part_primary_image %}`` template tag; this property is
        intended for "open full size" links.
        """
        from maintenance.models import Attachment
        att = Attachment.objects.filter(
            entity_type="spare_part",
            entity_id=self.pk,
            is_primary=True,
        ).first()
        if att and att.file:
            return att.file.url
        return None

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        old_sku = None
        if not is_new and self.__class__.objects.filter(pk=self.pk).exists():
            old_sku = self.__class__.objects.get(pk=self.pk).sku
        if is_new or (old_sku and old_sku != self.sku):
            self.qr_code = f"PART:{self.sku}"
        super().save(*args, **kwargs)
        if is_new or (old_sku and old_sku != self.sku):
            try:
                from .qr_utils import save_part_qr
                save_part_qr(self.sku)
            except Exception:
                pass


class StockMovement(models.Model):
    class MovementType(models.TextChoices):
        STOCK_IN = "stock_in", _("Stock in")
        STOCK_OUT = "stock_out", _("Stock out")
        ISSUE_TO_WO = "issue_wo", _("Issue to work order")
        CONSUMABLE_USE = "consumable", _("Consumable use")
        ADJUSTMENT = "adjustment", _("Adjustment")

    part = models.ForeignKey(SparePart, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=20, choices=MovementType.choices, db_index=True)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    quantity_before = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    quantity_after = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    work_order = models.ForeignKey(
        "maintenance.WorkOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stock_movements",
    )
    site = models.ForeignKey(
        "maintenance.Site",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    supplier = models.ForeignKey(
        "procurement.Supplier",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
        help_text=_(
            "Supplier that provided (or received) the part. Nullable for "
            "adjustments, consumable self-service, and historical rows. "
            "See `supplier_name` for the immutable audit snapshot."
        ),
    )
    supplier_name = models.CharField(
        max_length=255, blank=True,
        help_text=_(
            "Immutable audit snapshot of the supplier name at the time of "
            "the movement. Kept even when `supplier` is renamed or deleted."
        ),
    )
    unit_cost = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    invoice_ref = models.CharField(max_length=120, blank=True)
    reference = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    class ActiveManager(models.Manager):
        def get_queryset(self):
            return super().get_queryset().filter(is_archived=False)

    class ArchivedManager(models.Manager):
        def get_queryset(self):
            return super().get_queryset().filter(is_archived=True)

    objects = ActiveManager()
    all_objects = models.Manager()
    archived = ArchivedManager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["supplier", "movement_type"], name="stockmv_supplier_mvmt_idx"),
            models.Index(fields=["part", "supplier"], name="stockmv_part_supplier_idx"),
            # Phase 1 v1.0.0 — covers the "last stock-in price per part"
            # and WO timeline queries (filter by part, order by created_at).
            models.Index(fields=["part", "-created_at"], name="stockmv_part_created_idx"),
        ]


class PartIssueLine(models.Model):
    """Parts requested/issued against a work order.

    Hybrid approval workflow (Phase 2.1):
    - A technician on the assigned WO creates a PENDING request (no
      inventory change).
    - A manager approves (deducts stock + StockMovement) or rejects
      (no inventory change). Managers can also edit qty before approval.
    - Manager can also create a directly-APPROVED line via the legacy
      "issue part" flow.
    - Emergency exception: when the WO is_emergency, the technician's
      request auto-deducts stock and is flagged for manager post-review.
    """

    class Status(models.TextChoices):
        PENDING   = "pending",   _("Pending")
        APPROVED  = "approved",  _("Approved")
        ALLOCATED = "allocated", _("Allocated")
        ISSUED    = "issued",    _("Issued")
        REJECTED  = "rejected",  _("Rejected")
        # A manager withdrew a line that had already been approved but not
        # yet issued from stock. Distinct from REJECTED, which means the
        # manager said no to the technician's request before approving it.
        # Both are inactive for duplicate prevention and excluded from
        # every cost/commitment aggregate (they filter on status).
        CANCELLED = "cancelled", _("Cancelled")

    work_order = models.ForeignKey(
        "maintenance.WorkOrder",
        on_delete=models.CASCADE,
        related_name="part_issues",
    )
    part = models.ForeignKey(SparePart, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=4)
    invoice_ref = models.CharField(max_length=120, blank=True)
    supplier_name = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name="part_issues_requested",
        help_text=_("Technician who added the request (null when created by manager)."),
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="part_issues_issued",
        help_text=_(
            "The actor who caused the stock deduction. For manager direct-issue, "
            "this is the manager. For technician emergency auto-approve, this is the "
            "technician. Set at approval time for non-emergency approvals."
        ),
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name="part_issues_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    manager_note = models.TextField(
        blank=True,
        help_text=_("Manager's free-text comment attached to this part line."),
    )
    related_shortage_report = models.ForeignKey(
        "PartShortageReport",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="issue_lines",
        help_text=_(
            "Set when this line is the execution record for a shortage report. "
            "Set atomically in request_part_on_wo. Used by execute_warehouse_issue "
            "to find the report via explicit FK link, not by (wo, part) lookup."
        ),
    )
    is_emergency_auto_approved = models.BooleanField(
        default=False,
        help_text=_(
            "True when the line was auto-approved due to the parent WO being an "
            "emergency. Manager should review the cost and edit the qty if needed."
        ),
    )
    # Phase 3: emergency post-review state. Set only on lines with
    # is_emergency_auto_approved=True. Three outcomes — none of them revert
    # the inventory deduction or the cost posting (the user's emergency
    # design is one-way: issue → audit → review).
    emergency_review_status = models.CharField(
        max_length=16,
        blank=True,
        choices=[
            ("approved", _("Approve")),
            ("exception", _("Mark as Exception")),
            ("investigate", _("Investigate Misuse")),
        ],
        help_text=_(
            "Manager post-review on an emergency auto-issued line. "
            "Empty until reviewed. None of the three outcomes reverts the "
            "inventory or the cost — stock stays consumed, cost stays posted."
        ),
    )
    emergency_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name="part_issues_emergency_reviewed",
    )
    emergency_reviewed_at = models.DateTimeField(null=True, blank=True)
    emergency_review_note = models.CharField(max_length=1000, blank=True)
    requested_qty = models.DecimalField(
        max_digits=14, decimal_places=3, default=0,
        help_text=_(
            "What the technician originally requested. Mirrors `quantity` at "
            "request time. Preserved through edits so audit trail is intact."
        ),
    )
    allocated_qty = models.DecimalField(
        max_digits=14, decimal_places=3, default=0,
        help_text=_("Stage 3: units reserved in inventory. Set by approve_part_request. "
                  "PART WO Blocker resolves when issued_qty == approved_qty (not at allocation)."),
    )
    approved_qty = models.DecimalField(
        max_digits=14, decimal_places=3, default=0,
        help_text=_(
            "Quantity the manager approved (may differ from requested_qty). "
            "Set on approval. 0 while PENDING."
        ),
    )
    issued_qty = models.DecimalField(
        max_digits=14, decimal_places=3, default=0,
        help_text=_(
            "Quantity actually deducted from stock on approval. May be less "
            "than approved_qty if stock ran out between request and approval."
        ),
    )
    shortage_qty = models.DecimalField(
        max_digits=14, decimal_places=3, default=0,
        help_text=_(
            "Quantity covered by an auto-created PurchaseRequest. Computed as "
            "max(0, requested_qty - approved_qty - trimmed_qty). Independent of "
            "whether the manager edits approved_qty — PR is a separate "
            "procurement doc."
        ),
    )
    trimmed_qty = models.DecimalField(
        max_digits=14, decimal_places=3, default=0,
        help_text=_(
            "Quantity the manager deliberately cut from an approved line, after "
            "approval but before warehouse issue. A trim is NOT a shortage: it "
            "must never raise a PurchaseRequest, so it is excluded from the "
            "canonical shortage formula "
            "(shortage_qty = max(0, requested_qty - approved_qty - trimmed_qty))."
        ),
    )
    # --- Cancellation (manager withdrew an already-approved line) -----------
    cancelled_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_("When the manager cancelled this approved line."),
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="part_issues_cancelled",
        help_text=_("The manager who cancelled this approved line."),
    )
    cancel_reason = models.TextField(
        blank=True,
        help_text=_(
            "Why the manager withdrew this approved line. Required when status "
            "is CANCELLED. Distinct from rejection_reason, which records a "
            "refusal of the technician's request."
        ),
    )
    # Soft replace lineage: the new line that took this line's place.
    # The forward direction (new line -> old line) already exists as
    # previous_attempt; this is the reverse, kept so the substitution report
    # and the UI do not have to search the reverse relation.
    replaced_by = models.ForeignKey(
        "self",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="replaces",
        help_text=_(
            "The line that replaced this one, when a manager swapped the part "
            "after approval. Set only on lines cancelled by a replace."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    previous_attempt = models.ForeignKey(
        "self",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="re_reviews",
        help_text=_(
            "v4.9 A5: If this line is a re-review request, points to the refused "
            "line it replaces. Preserves the audit trail of the original decision."
        ),
    )
    # Phase 5: per-line activity_uuid. Stable identity used for grouping
    # lines of the same maintenance activity (e.g. "Bearing replacement
    # — motor 3" might later become multiple lines for the same logical
    # activity). Server-generated; NOT a uniqueness key. Duplicate
    # prevention is enforced at the service layer in request_part_on_wo().
    activity_uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        db_index=True,
        help_text=_(
            "Stable identity for this line's maintenance activity. "
            "Not part of any uniqueness constraint — duplicate prevention "
            "is handled at the service layer. Used for grouping lines of "
            "the same activity, audit cross-references, and Phase 2.5+ "
            "Activity model extraction."
        ),
    )
    activity_label = models.CharField(
        max_length=120,
        blank=True,
        help_text=_(
            "Display label for the activity (free text, optional). Used "
            "for human readability in lists and the WO detail timeline."
        ),
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # Phase 1 v1.0.0 hardening — DB-level duplicate prevention.
            # Service layer in request_part_on_wo() uses SELECT-FOR-UPDATE
            # on the WO row to serialize duplicates; this constraint is the
            # safety net so a future code path that forgets the lock can
            # never create two ACTIVE lines for the same (wo, part).
            # ACTIVE = PENDING|APPROVED|ALLOCATED (see results.ACTIVE_REQUEST_STATUSES).
            models.UniqueConstraint(
                fields=["work_order", "part"],
                condition=models.Q(status__in=["pending", "approved", "allocated"]),
                name="unique_active_pil_per_wo_part",
            ),
        ]

        # Phase C: the allocation and shortage services filter on the part
        # (and the work order) together with the line status.
        indexes = [
            models.Index(fields=["part", "status"], name="pil_part_status_idx"),
            models.Index(fields=["work_order", "status"], name="pil_wo_status_idx"),
        ]

    def clean(self):
        if self.quantity <= 0:
            raise ValidationError(_("Quantity must be positive."))
        if self.status == self.Status.REJECTED and not self.rejection_reason.strip():
            raise ValidationError(_("Rejection reason is required when status is REJECTED."))
        if self.status == self.Status.CANCELLED and not self.cancel_reason.strip():
            raise ValidationError(_("Cancellation reason is required when status is CANCELLED."))

    # Phase 3 BUG-11: canonical shortage_qty computation. Replaces divergent
    # ad-hoc assignments scattered across request_part_on_wo, approve_part_request,
    # edit_part_request_qty, create_shortage_decision. The canonical formula
    # (per CONTEXT.md) is: max(0, requested_qty − approved_qty − trimmed_qty).
    #
    # trimmed_qty is subtracted so that a manager's deliberate cut (a trim)
    # is never mistaken for a stock gap. Without it, trimming an approved
    # line from 10 to 6 would read as a 4-unit shortage and could raise a
    # PurchaseRequest for a part the manager decided not to order.
    def compute_shortage_qty(self) -> Decimal:
        """Return canonical shortage_qty for this line.

        Formula: max(0, requested_qty − approved_qty − trimmed_qty).
        approved_qty defaults to 0 while PENDING, in which case shortage =
        requested_qty.
        """
        requested = self.requested_qty or self.quantity
        approved = self.approved_qty or Decimal("0")
        trimmed = self.trimmed_qty or Decimal("0")
        diff = requested - approved - trimmed
        return diff if diff > Decimal("0") else Decimal("0")


class ConsumableAssignment(models.Model):
    """Business accountability record when an operator self-logs an approved consumable."""

    class Source(models.TextChoices):
        SELF_SERVICE = "SELF_SERVICE", _("Self Service")
        SUPERVISOR_ISSUE = "SUPERVISOR_ISSUE", _("Supervisor Issue")
        WO_CONSUMPTION = "WO_CONSUMPTION", _("Work Order Consumption")

    part = models.ForeignKey(
        "SparePart",
        on_delete=models.PROTECT,
        related_name="consumable_assignments",
    )
    consumed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="consumed_assignments",
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="issued_consumables",
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    source = models.CharField(
        max_length=32,
        choices=Source.choices,
        default=Source.SELF_SERVICE,
        db_index=True,
    )
    approved = models.BooleanField(default=True)
    site = models.ForeignKey(
        "maintenance.Site",
        on_delete=models.PROTECT,
        related_name="consumable_assignments",
    )
    machine = models.ForeignKey(
        "maintenance.Machine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    note = models.CharField(max_length=500, blank=True)
    stock_movement = models.OneToOneField(
        "StockMovement",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Consumable Assignment")
        verbose_name_plural = _("Consumable Assignments")

    def __str__(self) -> str:
        return f"{self.consumed_by.username} consumed {self.quantity} x {self.part.name}"


class PartShortageReport(models.Model):
    """Tech-reported (or explicit) shortage of a part on a work order.

    Distinct from PartIssueLine (which tracks the request/approval
    flow) and from StockMovement (which only logs actual inventory
    deductions).

    The report is created ONLY when the technician presses the
    "📦 Raise Shortage Request" button — not on the initial part
    request. Two layers of uniqueness protection:
      1. App-level get_or_create() in raise_shortage_request() service
      2. DB-level UniqueConstraint (partial, status='pending') below
    """

    class Status(models.TextChoices):
        PENDING_REVIEW = "pending",         _("Pending manager decision")
        APPROVED       = "approved",        _("Manager decision recorded (editable, no execution yet)")
        IN_FULFILLMENT = "in_fulfillment",  _("Execution started (warehouse issue or PR in progress)")
        FULFILLED      = "fulfilled",       _("All committed units issued and/or procured (manager-verified)")
        BLOCKED        = "blocked",         _("Operational problem (PR cancelled, reservation conflict, etc.)")
        CLOSED         = "closed",          _("Manager-verified closure (terminal)")
        REJECTED       = "rejected",        _("Manager rejected (terminal)")

    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING_REVIEW,
        db_index=True,
    )

    # Generic source — WO today, PM/Inspection/Direct tomorrow
    content_type = models.ForeignKey(
        ContentType, on_delete=models.PROTECT, related_name="part_shortage_reports"
    )
    object_id = models.PositiveIntegerField()
    source    = GenericForeignKey("content_type", "object_id")

    # Convenience FK for WO-sourced reports (null for future sources)
    work_order = models.ForeignKey(
        "maintenance.WorkOrder", on_delete=models.PROTECT,
        null=True, blank=True, related_name="shortage_reports",
        help_text=_("Set when source is a WO. Null for other sources."),
    )
    part = models.ForeignKey(SparePart, on_delete=models.PROTECT, related_name="shortage_reports")
    qty_requested = models.DecimalField(max_digits=14, decimal_places=3)
    qty_issued    = models.DecimalField(max_digits=14, decimal_places=3, default=0)

    # Inventory snapshots — state at report time
    available_qty_snapshot = models.DecimalField(max_digits=14, decimal_places=3)
    reserved_qty_snapshot  = models.DecimalField(max_digits=14, decimal_places=3)
    usable_qty_snapshot    = models.DecimalField(max_digits=14, decimal_places=3)

    # Operational context snapshots
    machine_criticality_snapshot = models.CharField(max_length=20, blank=True,
        help_text=_("Snapshot of the source machine's criticality at report time."))
    part_criticality_snapshot     = models.CharField(max_length=20, blank=True,
        help_text=_("Snapshot of the part's criticality. Empty until part-criticality is added in Sprint 4+."))
    wo_priority_snapshot          = models.CharField(max_length=20, blank=True,
        help_text=_("Snapshot of the source WO's priority at report time. Managers approve based on urgency."))

    shortage_qty              = models.DecimalField(max_digits=14, decimal_places=3)
    expected_availability_date = models.DateField(
        null=True, blank=True,
        help_text=_("Manager's estimate of when the part will be back. Visible to the technician as '📦 Awaiting Procurement'."),
    )
    reason       = models.TextField(blank=True, help_text=_("Tech's note when raising the report."))
    reported_by  = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     related_name="shortage_reports_made")
    reviewed_by  = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL,
                                     related_name="shortage_reports_reviewed")
    reviewed_at  = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(
        blank=True,
        help_text=_("Manager's reason for rejection. Required when status=REJECTED. Shown to the technician."),
    )
    decision_note = models.TextField(
        blank=True,
        help_text=_("Manager's free-text decision note (used for both approve and reject)."),
    )
    is_emergency = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
            models.Index(fields=["part", "status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "part"],
                condition=Q(status="pending"),
                name="unique_pending_shortage_per_source_part",
            ),
        ]

    @property
    def purchase_request(self):
        """The purchase request raised for this shortage, if any.

        One shortage raises one request. The request holds the shortage
        on its line — the request's own column is only kept for one
        release, for the sake of a rollback.
        """
        line = self.purchase_request_lines.order_by("pk").first()
        return line.purchase_request if line else None

    @property
    def is_decision_locked(self) -> bool:
        """True when the manager's decision can no longer be edited.

        Rule (v4.8): once execution has started (status moved past APPROVED),
        the decision is locked. Edits require manual closure + a new report.
        """
        return self.status in {
            self.Status.IN_FULFILLMENT,
            self.Status.FULFILLED,
            self.Status.BLOCKED,
            self.Status.CLOSED,
            self.Status.REJECTED,
        }

    def __str__(self) -> str:
        try:
            wo_or_id = f"WO-{self.work_order.number}" if self.work_order_id else f"#{self.object_id}"
        except Exception:
            wo_or_id = f"#{self.object_id}"
        return f"PSR-{self.pk} ({wo_or_id} · {self.part.sku} · {self.status})"


class PartShortageDecision(models.Model):
    """Manager's decision on a PartShortageReport (v4.8).

    Editable while the parent report is in APPROVED state. Once the report
    moves to IN_FULFILLMENT (or any terminal state), the decision is locked
    -- edits are refused. The manager must close the report and create a new
    shortage if fulfillment needs to change after execution begins.

    One-to-one with the report. Once recorded, the decision's three
    qty fields are immutable from the report's perspective. The manager
    can edit them only while the report is in APPROVED state, in which
    case reservation is adjusted atomically.
    """

    class DecisionType(models.TextChoices):
        APPROVE = "approve", _("Approve (issue and/or procure committed)")
        REJECT  = "reject",  _("Reject (nothing committed, full qty rejected)")

    report = models.OneToOneField(
        PartShortageReport, on_delete=models.PROTECT, related_name="decision",
    )

    decision_type = models.CharField(max_length=16, choices=DecisionType.choices)

    # Books-must-balance numbers
    approved_issue_qty       = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    approved_procurement_qty = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    rejected_qty             = models.DecimalField(max_digits=14, decimal_places=3, default=0)

    expected_availability_date = models.DateField(null=True, blank=True)

    decided_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="shortage_decisions_made",
    )
    decided_at  = models.DateTimeField(auto_now_add=True)
    last_edited_at = models.DateTimeField(auto_now=True)
    last_edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="shortage_decisions_edited",
    )

    rejection_reason = models.TextField(blank=True)
    decision_note    = models.TextField(blank=True)

    def clean(self):
        if any(v < 0 for v in (self.approved_issue_qty, self.approved_procurement_qty, self.rejected_qty)):
            raise ValidationError(_("Quantities cannot be negative."))
        total = self.approved_issue_qty + self.approved_procurement_qty + self.rejected_qty
        if total != self.report.qty_requested:
            raise ValidationError(
                _("Books must balance: issue(%(issue)s) + "
                "procure(%(procure)s) + "
                "reject(%(reject)s) = %(total)s "
                "!= requested(%(requested)s).") % {
                    "issue": self.approved_issue_qty,
                    "procure": self.approved_procurement_qty,
                    "reject": self.rejected_qty,
                    "total": total,
                    "requested": self.report.qty_requested,
                }
            )
        if self.decision_type == self.DecisionType.APPROVE:
            if self.approved_issue_qty == 0 and self.approved_procurement_qty == 0:
                raise ValidationError(
                    _("Approve decision must commit at least one unit to issue or procure. "
                    "Use REJECT instead.")
                )
        elif self.decision_type == self.DecisionType.REJECT:
            if self.approved_issue_qty != 0 or self.approved_procurement_qty != 0:
                raise ValidationError(_("Reject decision must have issue_qty=0 and procurement_qty=0."))
            if self.rejected_qty != self.report.qty_requested:
                raise ValidationError(
                    _("Reject decision must reject all requested units "
                    "(%(rejected)s != %(requested)s).") % {
                        "rejected": self.rejected_qty,
                        "requested": self.report.qty_requested,
                    }
                )

    def __str__(self) -> str:
        return f"PSD-{self.pk} (report={self.report_id} · {self.decision_type})"


class InventoryReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE    = "active",    _("Active")
        RELEASED  = "released",  _("Released")
        CANCELLED = "cancelled", _("Cancelled")

    part        = models.ForeignKey("SparePart", on_delete=models.PROTECT, related_name="reservations")
    work_order  = models.ForeignKey("maintenance.WorkOrder", on_delete=models.CASCADE,
                                    null=True, blank=True, related_name="reservations",
                                    help_text=_("Nullable for legacy/synthetic reservations"))
    quantity    = models.DecimalField(max_digits=14, decimal_places=3)
    status      = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    source_line = models.ForeignKey("PartIssueLine", on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="reservations",
                                    help_text=_("The PartIssueLine that created this reservation"))
    created_at  = models.DateTimeField(auto_now_add=True, db_index=True)
    released_at = models.DateTimeField(null=True, blank=True)
    release_reason = models.CharField(max_length=200, blank=True)
    priority_at_creation = models.PositiveIntegerField(default=0,
        help_text=_("Snapshot of WO priority rank when the reservation was created"))

    class Meta:
        indexes = [
            models.Index(fields=["part", "status"]),
            models.Index(fields=["work_order", "status"]),
        ]
        constraints = [
            # Phase 1 v1.0.0 hardening — at most one ACTIVE reservation per
            # source PartIssueLine. Releases/cancellations are recorded as
            # separate rows with status=released/cancelled, not by mutating
            # the active row, so this constraint never blocks legitimate
            # lifecycle transitions.
            models.UniqueConstraint(
                fields=["source_line"],
                condition=models.Q(status="active"),
                name="uniq_active_reservation_per_line",
            ),
        ]


class ReusableToolInstance(models.Model):
    """One physical unit of a reusable tool issued from inventory.

    A SparePart of ``item_type=reusable_tool`` is just a catalog entry.
    Each physical unit (e.g. "Knife Punch #7") is a row in this table.

    The unit was created by a StockMovement (source_stock_movement) when
    the manager pressed "Issue to Tool Pool" on the inventory row. The
    StockMovement is the source of truth for cost, date, supplier, PO,
    and audit. This row only tracks the unit's lifecycle status and
    human-readable number.
    """

    class Status(models.TextChoices):
        AVAILABLE     = "available",     _("Available")
        IN_USE        = "in_use",        _("In Use")
        OUT_OF_SERVICE = "out_of_service", _("Out of Service")

    part = models.ForeignKey(
        SparePart,
        on_delete=models.PROTECT,
        related_name="tool_instances",
        limit_choices_to={"item_type": "reusable_tool"},
    )
    tool_number = models.PositiveIntegerField(
        help_text=_("Human-readable sequence number, unique per part. "
                  "Displayed as '{part.name} #{tool_number}'."),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.AVAILABLE,
        db_index=True,
    )
    source_stock_movement = models.ForeignKey(
        "StockMovement",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tool_instances",
        help_text=_(
            "The 'Issue to Tool Pool' StockMovement that created this unit. "
            "Source of truth for cost/date/supplier/PO via JOIN. "
            "May be null for legacy or manually-created instances."
        ),
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        help_text=_(
            "Inactive instances are hidden from default listings but "
            "history is preserved. Use this for written-off tools instead "
            "of deleting the row."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["part_id", "tool_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["part", "tool_number"],
                name="unique_tool_number_per_part",
            ),
        ]
        indexes = [
            models.Index(fields=["part", "status"]),
            models.Index(fields=["status", "is_active"]),
        ]

    def __str__(self) -> str:
        return f"{self.part.name} #{self.tool_number}"

    @property
    def display_name(self) -> str:
        """Human-readable label, e.g. 'Knife Punch #7'."""
        return f"{self.part.name} #{self.tool_number}"

    @property
    def active_assignment(self):
        """The currently-open ToolAssignment for this instance, if any.

        Defined here as a property (with a forward reference) to avoid a
        circular import with the assignment model. The assignment model
        defines a matching reverse accessor.
        """
        from inventory.models_tools import ToolAssignment
        return (
            ToolAssignment.objects
            .filter(instance=self, return_at__isnull=True)
            .order_by("-checkout_at")
            .first()
        )

    @property
    def current_holder(self):
        """Operator holding this unit, derived from the active assignment."""
        a = self.active_assignment
        return a.operator if a else None

    @property
    def current_machine(self):
        """Machine where this unit is being used, derived from active assignment."""
        a = self.active_assignment
        return a.machine if a else None

    @property
    def purchase_cost(self):
        """Cost of this unit, derived from the source StockMovement."""
        m = self.source_stock_movement
        if m and m.unit_cost is not None:
            return m.unit_cost
        return None

    @property
    def purchase_date(self):
        """Date this unit was issued to the pool."""
        m = self.source_stock_movement
        return m.created_at if m else self.created_at
