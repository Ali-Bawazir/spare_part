from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from maintenance.models import Machine, WorkOrder

from .models import (
    PurchaseOrder, PurchaseOrderItem, PurchaseRequest, PurchaseRequestLine,
    Supplier,
)


_CTRL = {"class": "form-control"}
_SEL = {"class": "form-select"}

# A request and an order are raised with several lines at once: the
# warehouse keeper's list of parts to restock is one document with several
# lines, not several documents. The create pages therefore show this many
# rows to fill.
#
# The rows nobody fills in cost nothing: a formset's extra forms are
# optional, so an empty row is ignored on the save instead of being
# complained about.
NEW_DOCUMENT_LINE_ROWS = 5


class PurchaseRequestForm(forms.ModelForm):
    """The request itself.

    A request is the document; the parts and the quantities live on its
    lines. What the manager types here is about the request as a whole.
    """

    class Meta:
        model = PurchaseRequest
        fields = ("notes",)
        labels = {"notes": _("Notes")}
        widgets = {
            "notes": forms.Textarea(attrs={**_CTRL, "rows": 2}),
        }


class PurchaseRequestLineForm(forms.ModelForm):
    """One line of a request: a part, and how much of it is needed.

    A request may hold several lines — the warehouse keeper's list of
    parts to restock is the usual case. The machine and the work order
    are optional: a request may be for a machine, for a work order, or
    for general stock.
    """

    class Meta:
        model = PurchaseRequestLine
        fields = ("part", "work_order", "quantity", "unit_price", "notes")
        labels = {
            "part": _("Part"),
            "work_order": _("Work order"),
            "quantity": _("Quantity"),
            "unit_price": _("Unit price"),
            "notes": _("Notes"),
        }
        widgets = {
            "part": forms.Select(attrs=_SEL),
            "work_order": forms.Select(attrs=_SEL),
            "quantity": forms.NumberInput(attrs=_CTRL),
            "unit_price": forms.NumberInput(attrs=_CTRL),
            "notes": forms.Textarea(attrs={**_CTRL, "rows": 2}),
        }

    def __init__(self, *args, lock_asset=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["quantity"].min_value = Decimal("0.001")
        self.fields["unit_price"].required = False
        self.fields["work_order"].required = False
        # Bug fix: do NOT slice the queryset with [:N]. Slicing caches the
        # result and breaks ModelChoiceField.clean(), which calls
        # `queryset.get(pk=value)` and raises TypeError. The previous code
        # silently turned this into a "Select a valid choice" error, blocking
        # the manager from saving any PR with a work_order selected. We still
        # cap the rendered options via the widget's `choices` so the dropdown
        # stays bounded, while the field's queryset stays un-sliced so
        # `get(pk=value)` works for selected values.
        work_order_qs = (
            WorkOrder.objects.exclude(lifecycle_status=WorkOrder.LifecycleStatus.CLOSED)
            .select_related("machine")
            .order_by("-number")
        )
        self.fields["work_order"].queryset = work_order_qs
        # Bind the rendered dropdown to the first 500 WOs so very large
        # factories don't render thousands of <option> tags. The form
        # validation still accepts any WO in the un-sliced queryset.
        # Prepend a blank ("") option so the user can save a stock-only PR
        # without selecting a work_order — direct assignment to widget.choices
        # would otherwise strip Django's auto-prepended empty option.
        self.fields["work_order"].widget.choices = [
            ("", "---------"),  # blank: no specific work order (stock replenishment)
        ] + [
            (wo.pk, str(wo)) for wo in work_order_qs[:500]
        ]


PurchaseRequestLineFormSet = forms.inlineformset_factory(
    PurchaseRequest,
    PurchaseRequestLine,
    form=PurchaseRequestLineForm,
    extra=1,
    can_delete=True,
)


class PurchaseRequestOfficerLineForm(forms.ModelForm):
    """The procurement officer's view of a line: the price they agreed.

    The part and the quantity are what the business asked for — they are
    shown, not edited. What the officer sets is the price.
    """

    class Meta:
        model = PurchaseRequestLine
        fields = ("part", "quantity", "unit_price")
        labels = {
            "part": _("Part"),
            "quantity": _("Quantity"),
            "unit_price": _("Unit price"),
        }
        widgets = {
            "part": forms.Select(attrs=_SEL),
            "quantity": forms.NumberInput(attrs=_CTRL),
            "unit_price": forms.NumberInput(attrs=_CTRL),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["part"].disabled = True
        self.fields["quantity"].disabled = True
        self.fields["unit_price"].required = False


PurchaseRequestOfficerLineFormSet = forms.inlineformset_factory(
    PurchaseRequest,
    PurchaseRequestLine,
    form=PurchaseRequestOfficerLineForm,
    extra=0,
    can_delete=False,
)


class PurchaseOfficerForm(forms.ModelForm):
    """The procurement officer's view of a request.

    The status dropdown offers only the moves the business allows from
    where the request currently stands (plus the status itself, so the
    officer can leave it alone). It used to offer every status, which
    meant a request could be dropped into a terminal state — or pulled
    back out of one — by accident.
    """

    class Meta:
        model = PurchaseRequest
        fields = ("supplier", "status", "notes")
        labels = {
            "supplier": _("Supplier"),
            "status": _("Status"),
            "notes": _("Notes"),
        }
        widgets = {
            "supplier": forms.Select(attrs=_SEL),
            "status": forms.Select(attrs=_SEL),
            "notes": forms.Textarea(attrs={**_CTRL, "rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = self.instance
        if instance is not None and instance.pk:
            current = (instance.status or "").lower()
            labels = dict(instance.Status.choices)
            # Where it stands, and where it may go. The current status is
            # offered as itself so leaving it alone is always possible.
            allowed = [current] + sorted(
                s for s in instance.VALID_TRANSITIONS.get(current, set())
            )
            self.fields["status"].choices = [
                (s, labels.get(s, s)) for s in allowed
            ]

    def clean_status(self):
        status = self.cleaned_data["status"]
        instance = self.instance
        if instance is not None and instance.pk:
            current = (instance.status or "").lower()
            if (status or "").lower() == current:
                # The same status, spelled the same way. Some older rows
                # were written in capitals; normalise them here.
                return current
            if not instance.can_transition_to(status):
                labels = dict(instance.Status.choices)
                raise forms.ValidationError(
                    _("A request cannot go from %(from)s to %(to)s.") % {
                        "from": labels.get(current, current),
                        "to": labels.get(status, status),
                    }
                )
        return status


class PurchaseOrderForm(forms.ModelForm):
    """Form for creating and editing a purchase order.

    The status is deliberately NOT part of this form. It used to be a
    free-text dropdown, and picking "Fully received" at creation time
    locked the PO (`is_locked`) and blocked the receive flow — the only
    code path that puts stock into inventory. The status is now derived
    from what was actually received; "sent" is set by the dedicated
    "Mark as sent" action.
    """

    class Meta:
        model = PurchaseOrder
        fields = ["supplier", "invoice_ref", "expected_delivery", "notes", "handled_by"]
        labels = {
            "supplier": _("Supplier"),
            "invoice_ref": _("Internal ref"),
            "expected_delivery": _("Expected delivery"),
            "status": _("Status"),
            "notes": _("Notes"),
            "handled_by": _("Handled by"),
        }
        widgets = {
            "expected_delivery": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["handled_by"].required = False
        self.fields["invoice_ref"].required = False


class PurchaseOrderItemForm(forms.ModelForm):
    """Form for a PO line item."""

    class Meta:
        model = PurchaseOrderItem
        fields = ["part", "ordered_qty", "negotiated_unit_price", "line_note"]
        labels = {
            "part": _("Part"),
            "ordered_qty": _("Ordered qty"),
            "negotiated_unit_price": _("Unit price"),
            "line_note": _("Line note"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["negotiated_unit_price"].label = _("Unit price")
        # Where the quantity of this line is meant to go. A line may
        # also be split over several destinations — the requests that
        # are merged into it get their own allocations.
        from maintenance.models import WorkOrder

        # A sliced queryset cannot be filtered, and the choice field
        # filters it to validate the answer.
        self.fields["work_order"] = forms.ModelChoiceField(
            queryset=WorkOrder.objects.exclude(
                lifecycle_status=WorkOrder.LifecycleStatus.CLOSED,
            ).order_by("-created_at"),
            required=False,
            label=_("Going to (work order)"),
            help_text=_(
                "Leave empty for general stock. The quantity of this line is "
                "split over the requests merged into it and the rest."
            ),
        )

    def clean(self):
        cleaned = super().clean()
        qty = cleaned.get("ordered_qty")
        price = cleaned.get("negotiated_unit_price")
        if qty and price:
            cleaned["total_price"] = qty * price
        return cleaned


POItemFormSet = forms.inlineformset_factory(
    PurchaseOrder,
    PurchaseOrderItem,
    form=PurchaseOrderItemForm,
    fields=["part", "ordered_qty", "negotiated_unit_price", "line_note"],
    extra=1,
    can_delete=True,
)


class SupplierForm(forms.ModelForm):
    """Operational supplier form — used in stock module (not Django admin).

    supplier_type is rendered as radio buttons (Parts supplier / Repair vendor)
    via the supplier_form.html template — see the {% for radio in
    form.supplier_type %} loop. The deprecated is_repair_vendor boolean is
    kept in Meta for back-compat with admin import-export but is not exposed
    in this form; it is auto-synced from supplier_type on save.
    """

    class Meta:
        model = Supplier
        fields = (
            "code",
            "name",
            "contact_person",
            "phone",
            "email",
            "address",
            "supplier_type",
            "is_active",
            "notes",
        )
        labels = {
            "code": _("Code"),
            "name": _("Name"),
            "contact_person": _("Contact person"),
            "phone": _("Phone"),
            "email": _("Email"),
            "address": _("Address"),
            "supplier_type": _("Supplier type"),
            "is_active": _("Active"),
            "notes": _("Notes"),
        }
        widgets = {
            "code": forms.TextInput(attrs={**_CTRL, "placeholder": "SUP-001"}),
            "name": forms.TextInput(attrs={**_CTRL, "placeholder": _("ACME Parts Ltd")}),
            "contact_person": forms.TextInput(attrs={**_CTRL}),
            "phone": forms.TextInput(attrs={**_CTRL, "placeholder": "+966 11 555 0100"}),
            "email": forms.EmailInput(attrs={**_CTRL, "placeholder": "contact@acme.com"}),
            "address": forms.Textarea(attrs={**_CTRL, "rows": 3}),
            "supplier_type": forms.RadioSelect(),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "notes": forms.Textarea(attrs={**_CTRL, "rows": 2}),
        }

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().upper()
        if not code:
            raise forms.ValidationError(_("Supplier code is required."))
        if Supplier.objects.filter(code=code).exclude(pk=self.instance.pk if self.instance.pk else None).exists():
            raise forms.ValidationError(_("Supplier code '%(code)s' is already in use.") % {"code": code})
        return code


class SupplierQuickForm(forms.ModelForm):
    """Quick supplier create — name + code (and optional phone/email) used for rapid entry."""

    class Meta:
        model = Supplier
        fields = ("code", "name", "phone", "email")
        widgets = {
            "code": forms.TextInput(attrs={**_CTRL, "placeholder": "SUP-001"}),
            "name": forms.TextInput(attrs={**_CTRL, "placeholder": "Supplier name"}),
            "phone": forms.TextInput(attrs=_CTRL),
            "email": forms.EmailInput(attrs=_CTRL),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phone"].required = False
        self.fields["email"].required = False
