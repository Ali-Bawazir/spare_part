import json
import logging
import uuid
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import models, transaction
from django.db.models import Q
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from accounts.models import User
from accounts.permissions import role_required
from inventory.models import Inventory, StockMovement
from inventory.services import stock_in
from inventory.services_allocation import PartAllocationService
from maintenance.models import Machine, Site
from maintenance.services import log_audit
from maintenance.services_notifications import notify_po_received_summary

from .forms import (
    NEW_DOCUMENT_LINE_ROWS, PurchaseOfficerForm, PurchaseRequestForm,
    PurchaseOrderForm, SupplierQuickForm,
)
from .models import (
    PurchaseOrder, PurchaseOrderItem, PurchaseRequest, PurchaseRequestLine,
    Supplier,
)
from mms.utils.time import format_date

logger = logging.getLogger(__name__)


def _apply_asset_to_lines(pr, *, machine_id=None, component_id=None) -> None:
    """Point each line at the asset it is for.

    A line names a work order more often than not, and the work order
    knows its machine. Only a line with no work order falls back to the
    machine the request was raised from.
    """
    for line in pr.lines.select_related("work_order").all():
        machine = None
        component = None
        if line.work_order_id:
            machine = line.work_order.machine_id
            component = getattr(line.work_order, "component_id", None)
        elif machine_id:
            machine = machine_id
            component = component_id
        if machine and (line.machine_id != machine or line.component_id != component):
            line.machine_id = machine
            line.component_id = component
            line.save(update_fields=["machine", "component"])


def _posted_as_one_line(post) -> bool:
    """Was the request posted in the old, one-part shape?

    A request used to be one part and one quantity. A link from the work
    order page, a bookmarked form or a script still posts that way, and
    it must keep working: it becomes a request with one line.
    """
    if post.get("lines-TOTAL_FORMS"):
        return False
    return bool(post.get("part"))


def _posted_id(value):
    """The id a posted field carries, or None."""
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


@login_required
@role_required(User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_request_create(request):
    """Raise a purchase request.

    A request holds one or more lines: a part and how much of it is
    needed. The warehouse keeper's list of parts to restock is one
    request with several lines, not several requests.
    """
    from procurement.forms import (
        PurchaseRequestForm, PurchaseRequestLineForm, PurchaseRequestLineFormSet,
    )

    # Where the request came from: a machine, a component, a work order.
    machine_param = request.GET.get("machine")
    component_param = request.GET.get("component")
    wo_param = request.GET.get("wo")
    resolved_machine_id = None
    resolved_component_id = None
    # Pre-fill from URL params. If component is level-5, walk the parent
    # chain to find the level-3 Machine.
    if component_param:
        try:
            comp = Machine.objects.get(pk=int(component_param))
            resolved_component_id = comp.pk
            root_machine = comp.get_ancestor_machines()
            if root_machine:
                resolved_machine_id = root_machine[0].pk
            elif comp.asset_level == 3:
                resolved_machine_id = comp.pk
        except (Machine.DoesNotExist, ValueError, TypeError):
            pass
    if machine_param and not resolved_machine_id:
        try:
            m = Machine.objects.get(pk=int(machine_param))
            if m.asset_level == 3:
                resolved_machine_id = m.pk
            elif m.asset_level == 5:
                resolved_machine_id = m.pk
                resolved_component_id = m.pk
        except (Machine.DoesNotExist, ValueError, TypeError):
            pass
    # Determine if the user came from a deep-link (asset page). If so,
    # LOCK the asset so the user cannot accidentally attach the request
    # to a different one.
    has_deep_link = bool(machine_param and component_param)
    lock_asset = has_deep_link

    if request.method == "POST":
        form = PurchaseRequestForm(request.POST)
        pr = form.save(commit=False)
        pr.created_by = request.user
        one_line_form = None
        if _posted_as_one_line(request.POST):
            # The old shape: the part, the quantity and the work order on
            # the request itself. A link from the work order page, a
            # bookmarked form or a script still posts that way, and it
            # must keep working — it becomes a request with one line.
            one_line_form = PurchaseRequestLineForm(request.POST)
            formset = None
        else:
            one_line_form = None
            formset = PurchaseRequestLineFormSet(request.POST, instance=pr)
        forms_ok = form.is_valid() and (
            one_line_form.is_valid() if one_line_form is not None
            else formset.is_valid()
        )
        if forms_ok:
            pr.save()
            if one_line_form is not None:
                line = one_line_form.save(commit=False)
                line.purchase_request = pr
                line.save()
            else:
                formset.save()
            # The asset a line is for follows the work order it names, or
            # the machine the request came from. Nobody types it.
            _apply_asset_to_lines(
                pr,
                machine_id=_posted_id(request.POST.get("machine"))
                or resolved_machine_id,
                component_id=_posted_id(request.POST.get("component"))
                or resolved_component_id,
            )
            from maintenance.notifications import notify_procurement_request

            notify_procurement_request(pr)

            # v4.9 B3: link pending voice attachment to this PR (manager records)
            pending_voice_id = request.POST.get("voice_attachment_id", "").strip()
            if pending_voice_id and pending_voice_id.isdigit():
                try:
                    from maintenance.models import Attachment
                    att = Attachment.objects.get(
                        pk=int(pending_voice_id),
                        entity_type='pending_voice',
                        uploaded_by=request.user,
                    )
                    att.entity_type = 'purchase_request'
                    att.entity_id = pr.pk
                    att.save(update_fields=['entity_type', 'entity_id'])
                except Attachment.DoesNotExist:
                    pass

            messages.success(request, _("Purchase request sent to procurement."))
            return redirect("purchase_list")
        # If the form is invalid, fall through and render it with errors.
        line_forms = [one_line_form] if one_line_form is not None else formset
    else:
        initial = {}
        if wo_param and wo_param.isdigit():
            initial["work_order"] = int(wo_param)
        form = PurchaseRequestForm()
        # The first line starts from what the URL said; the rest are blank.
        formset = PurchaseRequestLineFormSet(
            initial=[initial] if initial else None
        )
        # A request carries several lines, so the page offers a row for
        # each of them. The rows left empty are ignored on the save.
        formset.extra = NEW_DOCUMENT_LINE_ROWS
        line_forms = formset

    locked_asset = None

    def _ancestors(node):
        result = []
        current = node.parent
        while current is not None:
            result.insert(0, current.name)
            current = current.parent
        return result

    if has_deep_link and resolved_machine_id:
        target = Machine.objects.filter(
            pk=resolved_component_id or resolved_machine_id
        ).first()
        if target:
            breadcrumb = _ancestors(target) + [target.name]
            locked_asset = {
                "machine_pk": resolved_machine_id,
                "component_pk": resolved_component_id,
                "breadcrumb": " > ".join(breadcrumb),
            }

    # Live stock badge: build {part_id: quantity_available} from the
    # line form's part queryset. Manager/procurement see current stock
    # before raising a purchase request.
    stock_data = {
        inv.part_id: float(inv.quantity_available)
        for inv in Inventory.objects.filter(
            part__in=formset.form.base_fields["part"].queryset
        )
    }
    import json
    stock_data_json = json.dumps(stock_data)

    return render(
        request,
        "procurement/pr_form.html",
        {
            "form": form,
            "formset": formset,
            "line_forms": line_forms,
            "locked_asset": locked_asset,
            "machine": Machine.objects.filter(pk=resolved_machine_id).first() if resolved_machine_id else Machine.objects.filter(parent__isnull=True, is_active=True).order_by("pk").first(),
            "ancestors": [],
            "stock_data_json": stock_data_json,
        },
    )


@login_required
@role_required(User.Role.MANAGER, User.Role.PROCUREMENT, User.Role.SUPERVISOR, User.Role.SUPER_ADMIN)
def purchase_list(request):
    requests = PurchaseRequest.objects.select_related(
        "created_by", "supplier",
    ).prefetch_related(
        "lines__part", "lines__work_order",
    ).order_by("-created_at")[:300]
    # The stage each request has reached, and the counters above the list.
    from procurement.flow import stage_label, stage_of_pr, summary_for_requests

    stages = {pr.pk: stage_label(stage_of_pr(pr)) for pr in requests}
    # One row per line. A request may hold several parts, and each line
    # is a separate demand with its own state — the warehouse keeper's
    # list of parts to restock is one request with several lines.
    rows = []
    for pr in requests:
        for line in pr.lines.all():
            rows.append({"pr": pr, "line": line})
    context = {
        "requests": requests,
        "request_rows": rows,
        "stages": stages,
        "flow_summary": summary_for_requests(requests),
    }
    return render(request, "procurement/pr_list.html", context)


def _apply_price_to_primary_line(pr, price) -> None:
    """Write a posted price onto the request's first line.

    The officer's price belongs to a part, and a part lives on a line.
    The old form had one price for one part; that price goes to the
    line the old code would have read.
    """
    from decimal import Decimal as _Decimal

    price = (price or "").strip()
    if not price:
        return
    try:
        amount = _Decimal(price)
    except Exception:
        return
    line = pr.lines.order_by("pk").first()
    if line is None:
        return
    line.unit_price = amount
    line.save(update_fields=["unit_price"])


@login_required
@role_required(User.Role.MANAGER, User.Role.PROCUREMENT, User.Role.SUPER_ADMIN)
def purchase_officer(request, pk):
    """The procurement officer's view of a request.

    The header carries the supplier and the state; the prices are per
    line, because a request may hold several parts.
    """
    from procurement.forms import PurchaseRequestOfficerLineFormSet

    pr = get_object_or_404(PurchaseRequest, pk=pk)
    if request.method == "POST":
        form = PurchaseOfficerForm(request.POST, instance=pr)
        if request.POST.get("lines-TOTAL_FORMS"):
            formset = PurchaseRequestOfficerLineFormSet(request.POST, instance=pr)
            lines_ok = formset.is_valid()
        else:
            # The old shape: the price on the request itself. It belongs
            # to the request's line — the one the old code would have
            # read — so that is where it goes.
            formset = None
            lines_ok = True
        if form.is_valid() and lines_ok:
            inst = form.save(commit=False)
            inst.handled_by = request.user
            inst.save()
            if formset is not None:
                formset.save()
            else:
                _apply_price_to_primary_line(pr, request.POST.get("unit_price"))
            # v4.9.4: link pending voice attachment to this PR (officer's voice)
            pending_voice_id = request.POST.get("voice_attachment_id", "").strip()
            if pending_voice_id and pending_voice_id.isdigit():
                try:
                    from maintenance.models import Attachment
                    att = Attachment.objects.get(
                        pk=int(pending_voice_id),
                        entity_type='pending_voice',
                        uploaded_by=request.user,
                    )
                    att.entity_type = 'purchase_request'
                    att.entity_id = pr.pk
                    att.save(update_fields=['entity_type', 'entity_id'])
                except Attachment.DoesNotExist:
                    pass
            messages.success(request, _("Purchase request updated."))
            return redirect("purchase_list")
    else:
        form = PurchaseOfficerForm(instance=pr)
        formset = PurchaseRequestOfficerLineFormSet(instance=pr)
    return render(
        request, "procurement/pr_officer.html",
        {"pr": pr, "form": form, "formset": formset},
    )


@login_required
@role_required(User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_request_edit(request, pk):
    """Change what a request asks for.

    A request that is finished or withdrawn is locked — its history is
    not editable. One that is still waiting can have lines added, removed
    or given a different quantity, as long as the quantity does not fall
    below what is already on an order.
    """
    from procurement.allocation import AllocationError
    from procurement.forms import PurchaseRequestLineFormSet
    from procurement.services import edit_purchase_request_lines

    pr = get_object_or_404(
        PurchaseRequest.objects.prefetch_related("lines__part"), pk=pk,
    )
    if pr.status in (
        PurchaseRequest.Status.CANCELLED,
        PurchaseRequest.Status.FULFILLED,
    ):
        messages.error(
            request,
            _("This request is finished and cannot be edited."),
        )
        return redirect("pr_detail", pk=pk)

    if request.method == "POST":
        formset = PurchaseRequestLineFormSet(request.POST, instance=pr)
        if formset.is_valid():
            changed = []
            deleted = []
            for form in formset.forms:
                line = form.instance
                if form.cleaned_data.get("DELETE"):
                    if line.pk:
                        deleted.append(line)
                    continue
                if line.pk:
                    changed.append((line, form.cleaned_data.get("quantity")))
                elif form.cleaned_data.get("part"):
                    new_line = form.save(commit=False)
                    new_line.purchase_request = pr
                    new_line.save()
            try:
                edit_purchase_request_lines(
                    pr=pr, lines_to_save=changed, lines_to_delete=deleted,
                    actor=request.user,
                    reason=request.POST.get("reason", ""),
                )
            except (ValueError, AllocationError) as e:
                messages.error(request, str(e))
                return redirect("pr_detail", pk=pk)
            messages.success(request, _("Request updated."))
            return redirect("pr_detail", pk=pk)
    else:
        formset = PurchaseRequestLineFormSet(instance=pr)

    return render(
        request, "procurement/pr_edit.html",
        {"pr": pr, "formset": formset},
    )


@login_required
@require_POST
@role_required(User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_request_cancel(request, pk):
    """Withdraw a request that is no longer needed."""
    from procurement.services import cancel_purchase_request

    pr = get_object_or_404(PurchaseRequest, pk=pk)
    reason = (request.POST.get("reason") or "").strip()
    try:
        cancel_purchase_request(
            pr=pr, actor=request.user, reason=reason,
        )
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("pr_detail", pk=pk)
    messages.success(request, _("Purchase request cancelled."))
    return redirect("purchase_list")


@login_required
@role_required(User.Role.MANAGER, User.Role.PROCUREMENT, User.Role.SUPER_ADMIN)
def purchase_request_detail(request, pk):
    pr = get_object_or_404(PurchaseRequest, pk=pk)

    # The request's lines carry the parts, and the assets they are for.
    # A request is usually about one asset, so the tree follows the first
    # line; the related records cover every line.
    request_lines = list(pr.lines.select_related(
        "part", "machine", "component", "work_order"
    ).all())
    primary_line = pr.primary_line

    # Compute the vertical chain (ancestors) for the asset tree
    ancestors = []
    current = (
        primary_line.component if primary_line and primary_line.component_id
        else (primary_line.machine if primary_line else None)
    )
    if current is not None:
        parent = current.parent
        while parent is not None:
            ancestors.insert(0, parent)
            parent = parent.parent

    tree_node = current

    from maintenance.models import (
        MaintenanceIssue, WorkOrder, PMSchedule, ExternalRepairOrder,
    )

    def _asset_q():
        """The machine/component pairs the request's lines point at."""
        q = Q(pk__in=[])
        for line in request_lines:
            if line.component_id:
                q |= Q(machine_id=line.machine_id, component_id=line.component_id)
            elif line.machine_id:
                q |= Q(machine_id=line.machine_id, component_id__isnull=True)
        return q

    asset_q = _asset_q()

    related_issues = MaintenanceIssue.objects.filter(asset_q)[:10]
    related_wos = WorkOrder.objects.filter(asset_q)[:10]
    related_pms = PMSchedule.objects.filter(asset_q)[:10]
    related_eros = ExternalRepairOrder.objects.filter(asset_q)[:10]
    related_prs = PurchaseRequest.objects.filter(
        lines__machine_id__in=[l.machine_id for l in request_lines if l.machine_id],
    ).exclude(pk=pr.pk).distinct()[:10]

    from maintenance.models import Attachment
    pr_voice_attachments = Attachment.objects.filter(
        entity_type='purchase_request',
        entity_id=pr.pk,
        mime_type__startswith='audio',
    ).order_by('-uploaded_at')

    from procurement.flow import flow_for_pr, orders_of_request
    from procurement.models import PurchaseOrderAllocation

    context = {
        "pr": pr,
        "request_lines": request_lines,
        "primary_line": primary_line,
        "ancestors": ancestors,
        "related_issues": related_issues,
        "related_wos": related_wos,
        "related_pms": related_pms,
        "related_eros": related_eros,
        "related_prs": related_prs,
        "pr_voice_attachments": pr_voice_attachments,
        # The steps a request has passed through, with their real state.
        "flow_steps": flow_for_pr(pr),
        # The orders it was allocated on, and the allocations themselves.
        "orders": orders_of_request(pr),
        "request_allocations": list(
            pr.po_allocations.select_related(
                "purchase_order_item__purchase_order",
            ).order_by("id")
        ),
    }
    if tree_node is not None:
        context["machine"] = tree_node
    return render(request, "procurement/pr_detail.html", context)


@login_required
@require_POST
@role_required(User.Role.MANAGER, User.Role.PROCUREMENT, User.Role.SUPER_ADMIN)
def create_pr_from_shortage(request, shortage_id):
    """Create a PurchaseRequest from a closed shortage report (one-click manual).

    Auto-creating a PR when a shortage closes is the wrong default: a shortage
    does not always mean "buy more" (cancelled, retired, alternative part,
    transfer from another warehouse, another WO already purchasing, etc.).
    The manager decides. This view is the manual trigger: one click from the
    WO shortage card, gated to roles that can create a PR.
    """
    from inventory.models import PartShortageReport

    shortage = get_object_or_404(PartShortageReport, pk=shortage_id)
    if shortage.status != PartShortageReport.Status.CLOSED:
        messages.error(
            request,
            _("Shortage must be closed before creating a backorder PR."),
        )
        return redirect("work_order_detail", pk=shortage.work_order_id)
    if shortage.shortage_qty <= 0:
        messages.error(request, _("No shortage to backorder."))
        return redirect("work_order_detail", pk=shortage.work_order_id)

    pr = PurchaseRequest.objects.create(
        status=PurchaseRequest.Status.PENDING,
        created_by=request.user,
        notes=_(
            "Backorder PR created from shortage #%(shortage)s on WO-%(wo)s."
        )
        % {"shortage": shortage.pk, "wo": shortage.work_order.number},
    )
    PurchaseRequestLine.objects.create(
        purchase_request=pr,
        part=shortage.part,
        # The work order as well as the machine: without it the request
        # cannot take part in the auto-issue path, and the cost rollup
        # would not find it.
        work_order=shortage.work_order if shortage.work_order_id else None,
        machine=shortage.work_order.machine if shortage.work_order_id else None,
        quantity=shortage.shortage_qty,
        source_shortage_report=shortage,
    )
    log_audit(
        actor=request.user,
        action="pr_created_from_shortage",
        entity="PurchaseRequest",
        object_id=pr.pk,
        payload={
            "shortage_id": shortage.pk,
            "quantity": float(pr.quantity_requested),
            "work_order_id": shortage.work_order_id,
        },
    )
    messages.success(
        request,
        _("Purchase Request #%(pk)s created (qty %(qty)s) for shortage #%(shortage)s.")
        % {"pk": pr.pk, "qty": pr.quantity_requested, "shortage": shortage.pk},
    )
    return redirect("pr_detail", pk=pr.pk)


@login_required
@role_required(User.Role.MANAGER, User.Role.PROCUREMENT, User.Role.SUPERVISOR, User.Role.SUPER_ADMIN)
def purchase_request_add_voice(request, pk):
    """v4.9.4: Add a voice comment to an existing PR.

    POST-only. The voice is uploaded via /attachments/upload-pending/ which
    creates a pending Attachment. This view re-links it to the PR and
    optionally stores a short note in the attachment's note field.
    """
    pr = get_object_or_404(PurchaseRequest, pk=pk)
    if request.method != "POST":
        return redirect("pr_detail", pk=pk)
    pending_voice_id = request.POST.get("voice_attachment_id", "").strip()
    note = request.POST.get("note", "").strip()
    if not (pending_voice_id and pending_voice_id.isdigit()):
        messages.error(request, _("Please record a voice note before submitting."))
        return redirect("pr_detail", pk=pk)
    try:
        from maintenance.models import Attachment
        att = Attachment.objects.get(
            pk=int(pending_voice_id),
            entity_type='pending_voice',
            uploaded_by=request.user,
        )
        att.entity_type = 'purchase_request'
        att.entity_id = pr.pk
        if note:
            att.note = note[:500]
            att.save(update_fields=['entity_type', 'entity_id', 'note'])
        else:
            att.save(update_fields=['entity_type', 'entity_id'])
    except Attachment.DoesNotExist:
        messages.error(request, _("Voice attachment not found or not owned by you."))
        return redirect("pr_detail", pk=pk)
    messages.success(request, _("Voice note added to PR #%(pk)d.") % {"pk": pr.pk})
    return redirect("pr_detail", pk=pk)


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_list(request):
    """List POs with optional ?status=, ?group_by=supplier, ?period=YYYY-MM."""
    import re
    from django.db.models import Count, Sum

    from procurement.flow import summary_for_orders

    qs = PurchaseOrder.objects.select_related(
        "supplier", "created_by", "handled_by"
    ).prefetch_related("items")

    # Status filter
    status_filter = request.GET.get("status", "").strip()
    if status_filter and status_filter in dict(PurchaseOrder.Status.choices):
        qs = qs.filter(status=status_filter)

    # Period filter (YYYY-MM)
    period = request.GET.get("period", "").strip()
    if re.match(r"^\d{4}-\d{2}$", period):
        year, month = map(int, period.split("-"))
        qs = qs.filter(created_at__year=year, created_at__month=month)

    # Group-by-supplier flag
    group_by_supplier = request.GET.get("group_by", "").strip() == "supplier"

    base_ctx = {
        "status_filter": status_filter,
        "status_choices": PurchaseOrder.Status.choices,
        "group_by_supplier": group_by_supplier,
        "period": period,
        "period_choices": _recent_month_choices(12),
    }

    if group_by_supplier:
        # Items with part=NULL are legacy orphans from the deleted
        # PurchaseOrderItem.tool field. Skip them in line_count + total.
        supplier_rows = (
            qs.values("supplier__id", "supplier__name", "supplier__code")
              .annotate(
                  po_count=Count("id", distinct=True),
                  line_count=Count(
                      "items", distinct=True,
                      filter=Q(items__part__isnull=False),
                  ),
                  total=Sum(
                      "items__total_price",
                      filter=Q(items__part__isnull=False),
                  ),
              )
              .order_by("-total", "supplier__name")
        )
        supplier_rows = list(supplier_rows)
        supplier_grand_total = sum((row["total"] or 0) for row in supplier_rows)
        pos = list(qs.order_by("-created_at"))
        return render(
            request,
            "procurement/po_list.html",
            {
                **base_ctx,
                "pos": pos,
                "supplier_rows": supplier_rows,
                "supplier_grand_total": supplier_grand_total,
                "flow_summary": summary_for_orders(pos),
            },
        )

    rows = list(qs.order_by("-created_at")[:200])
    return render(
        request,
        "procurement/po_list.html",
        {**base_ctx, "pos": rows, "flow_summary": summary_for_orders(rows)},
    )


def _recent_month_choices(n: int) -> list[tuple[str, str]]:
    """Return [(value, label), ...] for the last n months (most recent first).

    value='YYYY-MM', label='Jun 2026'.
    """
    from datetime import date
    today = date.today().replace(day=1)
    out: list[tuple[str, str]] = []
    y, m = today.year, today.month
    for _ in range(n):
        out.append((f"{y:04d}-{m:02d}", date(y, m, 1).strftime("%b %Y")))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return out


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def supplier_quick_create(request):
    """AJAX endpoint: quick-create a supplier and return JSON."""
    if request.method == "POST":
        form = SupplierQuickForm(request.POST)
        if form.is_valid():
            supplier = form.save()
            return JsonResponse({"id": supplier.pk, "name": supplier.name, "code": supplier.code})
        return JsonResponse({"error": form.errors.as_json()}, status=400)
    return JsonResponse({"error": _("POST required")}, status=405)


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_by_supplier(request):
    """Always-grouped supplier view. ?period=YYYY-MM honored."""
    request_get = request.GET.copy()
    request_get["group_by"] = "supplier"
    request.GET = request_get
    return purchase_order_list(request)


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_supplier_csv(request, supplier_id):
    """Download all POs + line items for a single supplier as CSV.

    Writes UTF-8 with BOM so Excel auto-detects encoding and renders
    Arabic (and other non-ASCII) supplier names, PO notes, and part
    names correctly. Filename uses RFC 5987 for UTF-8 support.
    """
    import csv
    import re
    from urllib.parse import quote

    from django.http import HttpResponse

    supplier = get_object_or_404(Supplier, pk=supplier_id)

    qs = PurchaseOrder.objects.filter(supplier=supplier).prefetch_related(
        "items__part", "items__allocations",
    )
    period = request.GET.get("period", "").strip()
    if re.match(r"^\d{4}-\d{2}$", period):
        year, month = map(int, period.split("-"))
        qs = qs.filter(created_at__year=year, created_at__month=month)
    qs = qs.order_by("-created_at")

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    ascii_name = f"POs_{supplier.code or supplier.pk}_{period or 'all'}.csv"
    utf8_name = ascii_name
    # RFC 5987 encoding for non-ASCII filename support
    response["Content-Disposition"] = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(utf8_name)}"
    )

    # Bug fix: prepend UTF-8 BOM so Excel auto-detects encoding.
    # Without BOM, Excel reads the file as Windows-1252 and shows
    # Arabic as garbled text (mojibake). All modern tools (LibreOffice,
    # Google Sheets, Numbers) ignore the BOM and read UTF-8 directly.
    response.write("\ufeff")

    writer = csv.writer(response)
    writer.writerow([
        "PO Number", "Status", "Created", "Supplier Invoice",
        "Expected Delivery", "Notes",
        "Part SKU", "Part Name", "Ordered Qty", "Received Qty",
        "Negotiated Unit Price", "Actual Unit Price", "Line Total",
        "Going to", "Allocated Qty", "Allocated Received", "Allocated Issued",
    ])
    for po in qs:
        for item in po.items.all():
            # Skip legacy orphan rows (part=NULL — leftover from the
            # deleted PurchaseOrderItem.tool field). Their other fields are
            # meaningless without a part reference.
            if item.part_id is None:
                continue
            # A line may be split over several destinations, so the
            # export has one row per allocation.
            allocations = [
                a for a in item.allocations.all()
                if a.status != "cancelled"
            ] or [None]
            for allocation in allocations:
                writer.writerow([
                    po.po_number,
                    po.get_status_display(),
                    po.created_at.date().isoformat(),
                    po.supplier_invoice_number or "",
                    po.expected_delivery.isoformat() if po.expected_delivery else "",
                    (po.notes or "").replace("\n", " "),
                    item.part.sku,
                    item.part.name,
                    str(item.ordered_qty),
                    str(item.received_qty),
                    str(item.negotiated_unit_price or ""),
                    str(item.actual_unit_price or ""),
                    str(item.total_price or ""),
                    allocation.destination_label if allocation else "",
                    str(allocation.quantity_allocated) if allocation else "",
                    str(allocation.quantity_received) if allocation else "",
                    str(allocation.quantity_issued) if allocation else "",
                ])
    return response


def _make_line_allocator(request):
    """Build the "allocate part of this line to a destination" helper.

    A line says how much was ordered; an allocation says where a slice of
    it is meant to go. Every path that creates a PO line has to allocate
    it, or the quantity arrives with nowhere to land and nothing is ever
    issued to a work order.
    """
    from procurement.allocation import AllocationError, allocated_total, allocate

    def _allocate_line(line, *, work_order=None, purchase_request=None,
                       purchase_request_line=None, quantity=None, note=""):
        if quantity is None:
            quantity = (line.ordered_qty or Decimal("0")) - allocated_total(line)
        if quantity <= 0:
            return None
        try:
            return allocate(
                item=line,
                quantity=quantity,
                work_order=work_order,
                purchase_request=purchase_request,
                purchase_request_line=purchase_request_line,
                actor=request.user,
                note=note,
            )
        except AllocationError as exc:
            messages.warning(request, str(exc))
            return None

    return _allocate_line


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_create(request):
    """Create a new purchase order with inline line items and optional multi-PR merge."""
    from procurement.allocation import AllocationError, allocated_total, allocate
    from procurement.forms import POItemFormSet

    # PurchaseRequest and PurchaseRequestLine are imported at the top of
    # this module. Importing them *here* would make them local names for
    # the whole function, and the branch below that handles the lines a
    # request answers only runs on a POST — so on a GET the name would
    # never be bound and the page would die with an UnboundLocalError.

    pr_id = request.GET.get("pr")

    if request.method == "POST":
        form = PurchaseOrderForm(request.POST)
        formset = POItemFormSet(request.POST, prefix="items")
    else:
        initial = {}
        if pr_id:
            initial["purchase_request"] = pr_id
        supplier_id = request.GET.get("supplier")
        if supplier_id:
            try:
                if Supplier.objects.filter(pk=supplier_id, is_active=True).exists():
                    initial["supplier"] = int(supplier_id)
            except (ValueError, TypeError):
                pass
        form = PurchaseOrderForm(initial=initial)
        formset = POItemFormSet(prefix="items", queryset=PurchaseOrderItem.objects.none())
        # An order carries several lines, so the page offers a row for
        # each of them. The rows left empty are ignored on the save.
        formset.extra = NEW_DOCUMENT_LINE_ROWS

        # Legacy `?tool_id=` query (from old Tool dashboard) is ignored now:
        # Tools are no longer ordered via POs — manager issues them from
        # inventory directly via the "Issue to Tool Pool" action.
        tool_id = request.GET.get("tool_id")
        if tool_id:
            from django.http import HttpResponseRedirect
            messages.info(
                request,
                _("Replacement procurement for tools now goes through the "
                  "'Issue to Tool Pool' flow on the inventory page."),
            )
            return HttpResponseRedirect(reverse("stock_dashboard") + "?reusable_tool=1")

    # Live stock badge: per-row badge needs {row_idx: {part_id: qty}}.
    # Walk the formset forms and build one dict per row.
    stock_data_per_row = {}
    for row_idx, item_form in enumerate(formset.forms):
        part_ids = list(item_form.fields["part"].queryset.values_list("pk", flat=True))
        invs = Inventory.objects.filter(part_id__in=part_ids)
        stock_data_per_row[str(row_idx)] = {
            inv.part_id: float(inv.quantity_available) for inv in invs
        }
    stock_data_json = json.dumps(stock_data_per_row)

    if request.method == "POST":
        if form.is_valid() and formset.is_valid():
            po = form.save(commit=False)
            po.created_by = request.user
            po.save()
            instances = formset.save(commit=False)
            for inst in instances:
                inst.purchase_order = po
                inst.sync_backordered()
                inst.save()
            for inst in formset.deleted_objects:
                inst.delete()

            # The destinations of each line: the work order the line was
            # ordered for, the requests merged into it, and whatever is
            # left over — which is general stock.
            from procurement.allocation import allocate
            from procurement.models import PurchaseOrderAllocation

            _allocate_line = _make_line_allocator(request)

            # The work order each line was ordered for (the line form's
            # "Going to").
            for item_form in formset.forms:
                line = item_form.instance
                if not line or not line.pk:
                    continue
                work_order = item_form.cleaned_data.get("work_order")
                if work_order is not None:
                    _allocate_line(line, work_order=work_order, note="ordered for")

            # Handle the request line selections. A request may hold
            # several parts, so it is a line the order answers.
            selected_pr_ids = request.POST.getlist("selected_prs")
            if selected_pr_ids:
                pr_lines = PurchaseRequestLine.objects.filter(
                    pk__in=selected_pr_ids,
                    purchase_request__status=PurchaseRequest.Status.PENDING,
                ).select_related("part", "purchase_request")
                for pr_line in pr_lines:
                    pr = pr_line.purchase_request
                    # Aggregate same-part request lines into one PO line;
                    # create a new line for new parts.
                    existing = po.items.filter(part=pr_line.part).first()
                    if existing:
                        existing.ordered_qty = (
                            (existing.ordered_qty or Decimal("0"))
                            + (pr_line.quantity or Decimal("0"))
                        )
                        existing.sync_backordered()
                        if existing.negotiated_unit_price is not None:
                            existing.total_price = (
                                existing.ordered_qty * existing.negotiated_unit_price
                            )
                        existing.save(update_fields=[
                            "ordered_qty", "backordered_qty", "total_price",
                        ])
                    else:
                        unit_price = (
                            pr_line.unit_price
                            or pr_line.part.last_purchase_cost
                            or Decimal("0")
                        )
                        existing = PurchaseOrderItem(
                            purchase_order=po,
                            part=pr_line.part,
                            ordered_qty=pr_line.quantity,
                            negotiated_unit_price=unit_price,
                            total_price=pr_line.quantity * unit_price,
                        )
                        existing.sync_backordered()
                        existing.save()
                    _allocate_line(
                        existing,
                        purchase_request=pr,
                        purchase_request_line=pr_line,
                        work_order=pr_line.work_order,
                        quantity=pr_line.quantity,
                        note="from request",
                    )
                    pr_line.sync_status()
                    pr.sync_status()

            # Whatever is left of a line is general stock: it is never
            # charged to a work order.
            for line in po.items.all():
                _allocate_line(line, note="general stock")

            messages.success(request, _("Purchase order %(po)s created.") % {"po": po.po_number})
            return redirect("purchase_order_detail", pk=po.pk)

    # The PENDING request lines available for selection — a request may
    # hold several parts, and it is a line the order answers.
    pending_prs = PurchaseRequestLine.objects.filter(
        purchase_request__status=PurchaseRequest.Status.PENDING,
    ).select_related("part", "purchase_request", "purchase_request__created_by"
    ).order_by("-purchase_request__created_at")[:50]

    return render(request, "procurement/po_form.html", {
        "form": form,
        "formset": formset,
        "po": None,
        # The form shows which request it was created from; without it
        # the page could not be rendered at all.
        "pr": None,
        "page_heading": _("New purchase order"),
        "pending_prs": pending_prs,
        "stock_data_json": stock_data_json,
    })


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_create_from_pr(request, pr_pk):
    """Create a PO from a purchase request.

    The request's lines become the order's lines, and the officer may
    change the quantity of any of them: the supplier can offer less, or
    more, than the request asked for. Whatever the order carries above
    the request's demand becomes general stock; whatever it carries
    below leaves the request's line partly ordered, and still purchasable.
    """
    from procurement.forms import POItemFormSet

    pr = get_object_or_404(PurchaseRequest, pk=pr_pk)
    pr_lines = list(pr.lines.select_related("part").all())

    # The lines the form starts from: the request's own lines.
    def _initial_lines():
        return [
            {
                "part": line.part_id,
                "ordered_qty": line.quantity,
                "negotiated_unit_price": (
                    line.unit_price
                    or line.part.last_purchase_cost
                    or Decimal("0")
                ),
                "work_order": line.work_order_id,
            }
            for line in pr_lines
        ]

    if request.method == "POST":
        form = PurchaseOrderForm(request.POST)
        # The lines the officer posted — or, when the request came in the
        # old shape with no lines of its own, the request's own lines.
        posted_lines = request.POST.get("items-TOTAL_FORMS")
        if posted_lines:
            formset = POItemFormSet(request.POST)
            lines_ok = formset.is_valid()
        else:
            formset = POItemFormSet(initial=_initial_lines())
            lines_ok = True
        if form.is_valid() and lines_ok:
            po = form.save(commit=False)
            po.created_by = request.user
            po.save()
            _allocate_line = _make_line_allocator(request)

            # The order's lines, as the officer typed them — or the
            # request's own lines when the request came in the old shape.
            ordered = []
            if posted_lines:
                wanted = [
                    (
                        item_form.cleaned_data.get("part"),
                        item_form.cleaned_data.get("ordered_qty"),
                        item_form.cleaned_data.get("negotiated_unit_price"),
                        item_form.cleaned_data.get("work_order"),
                    )
                    for item_form in formset.forms
                ]
            else:
                wanted = [
                    (
                        line.part,
                        line.quantity,
                        line.unit_price,
                        line.work_order_id,
                    )
                    for line in pr_lines
                ]
            for part, qty, price, work_order in wanted:
                if not part or not qty:
                    continue
                new_line = PurchaseOrderItem(
                    purchase_order=po,
                    part=part,
                    ordered_qty=qty,
                    negotiated_unit_price=(
                        price or part.last_purchase_cost or Decimal("0")
                    ),
                )
                new_line.sync_backordered()
                new_line.save()
                ordered.append((new_line, work_order))

            # Each order line answers the request line for the same part.
            for new_line, work_order in ordered:
                for pr_line in pr_lines:
                    if pr_line.part_id != new_line.part_id:
                        continue
                    # The promise to the request is what the request
                    # asked for, up to what the line carries.
                    promised = min(pr_line.quantity or Decimal("0"), new_line.ordered_qty)
                    if promised > 0:
                        _allocate_line(
                            new_line,
                            work_order=pr_line.work_order or work_order,
                            purchase_request=pr,
                            purchase_request_line=pr_line,
                            quantity=promised,
                            # A note is stored, so it is not translated at
                            # write time — the same convention the other
                            # allocation paths use.
                            note="from request",
                        )
                    # Whatever is left of the line is general stock.
                    _allocate_line(new_line, note="general stock")
                    pr_line.sync_status()
            pr.sync_status()

            messages.success(request, _("PO %(po)s created from PR #%(pk)d.") % {"po": po.po_number, "pk": pr.pk})
            return redirect("purchase_order_detail", pk=po.pk)
    else:
        form = PurchaseOrderForm()
        formset = POItemFormSet(initial=_initial_lines())

    # Live stock badge: the per-row data the form's JavaScript reads.
    import json

    stock_data_per_row = {}
    for index, item_form in enumerate(formset.forms):
        part_id = item_form.initial.get("part") if hasattr(item_form, "initial") else None
        if not part_id:
            part_id = pr_lines[index].part_id if index < len(pr_lines) else None
        if not part_id:
            continue
        stock_data_per_row[index] = {
            str(part_id): float(
                Inventory.objects.filter(part_id=part_id).aggregate(
                    total=__import__("django.db.models", fromlist=["Sum"]).Sum("quantity_available")
                )["total"] or 0
            )
        }
    stock_data_json = json.dumps(stock_data_per_row)

    return render(request, "procurement/po_form.html", {
        "form": form,
        "formset": formset,
        "po": None,
        "page_heading": _("New PO from PR #%(pk)d") % {"pk": pr.pk},
        "pr": pr,
        "pending_prs": [],
        "stock_data_json": stock_data_json,
    })


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
@require_POST
def purchase_order_allocation_action(request, allocation_pk):
    """Change what a destination was promised.

    Three kinds of change, kept apart:

    * **outstanding** quantity may be moved to another destination;
    * quantity that has **arrived** moves by a transfer, which reverses
      the old allocation and creates a new one — the inventory
      transaction is not rewritten;
    * quantity already **issued** is never moved; it is reversed
      explicitly, through the stock and the cost ledger.

    Every change is audited with its reason.
    """
    from decimal import Decimal as _Decimal

    from procurement.allocation import (
        AllocationError,
        adjust,
        cancel,
        reallocate_outstanding,
        transfer_received,
    )
    from procurement.models import PurchaseOrderAllocation

    allocation = get_object_or_404(
        PurchaseOrderAllocation.objects.select_related(
            "purchase_order_item__purchase_order",
            "work_order",
            "purchase_request",
        ),
        pk=allocation_pk,
    )
    po = allocation.purchase_order_item.purchase_order

    action = (request.POST.get("action") or "").strip()
    quantity = _to_decimal(request.POST.get("quantity"))
    reason = (request.POST.get("reason") or "").strip()
    work_order = None
    work_order_id = request.POST.get("work_order")
    if work_order_id and work_order_id.isdigit():
        from maintenance.models import WorkOrder

        work_order = WorkOrder.objects.filter(pk=int(work_order_id)).first()

    try:
        if action == "adjust":
            adjust(
                allocation=allocation, new_quantity=quantity,
                actor=request.user, reason=reason,
            )
            messages.success(request, _("The allocation was adjusted."))
        elif action == "reallocate":
            reallocate_outstanding(
                allocation=allocation, quantity=quantity,
                to_work_order=work_order,
                actor=request.user, reason=reason,
            )
            messages.success(request, _("The outstanding quantity was moved."))
        elif action == "transfer":
            transfer_received(
                allocation=allocation, quantity=quantity,
                to_work_order=work_order,
                actor=request.user, reason=reason,
            )
            messages.success(request, _("The received quantity was transferred."))
        elif action == "cancel":
            cancel(allocation=allocation, actor=request.user, reason=reason)
            messages.success(request, _("The allocation was cancelled."))
        else:
            messages.error(request, _("Unknown action."))
    except AllocationError as exc:
        messages.error(request, str(exc))
    return redirect("purchase_order_detail", pk=po.pk)


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_detail(request, pk):
    """View and edit a purchase order."""
    po = get_object_or_404(
        PurchaseOrder.objects.prefetch_related(
            "items", "items__part", "supplier", "created_by", "handled_by",
        ),
        pk=pk
    )
    sites = Site.objects.filter(is_active=True).order_by("name")
    selected_site = sites.filter(is_default=True).first()

    # Phase C: the stock of every line was fetched with its own query.
    # One query for the whole order now.
    items_with_inventory = []
    if selected_site:
        _stock_by_part = dict(
            Inventory.objects
            .filter(
                part_id__in=[i.part_id for i in po.items.all() if i.part_id],
                site=selected_site,
            )
            .values_list("part_id", "quantity_available")
        )
    else:
        _stock_by_part = {}
    for item in po.items.all():
        items_with_inventory.append({
            "item": item,
            "inventory_qty": (
                _stock_by_part.get(item.part_id, Decimal("0"))
                if item.part_id else Decimal("0")
            ),
        })

    if request.method == "POST":
        if po.is_locked:
            messages.error(request, _("This PO is locked and cannot be edited."))
            return redirect("purchase_order_detail", pk=pk)
        form = PurchaseOrderForm(request.POST, instance=po)
        if form.is_valid():
            form.save()
            messages.success(request, _("Purchase order updated."))
            return redirect("purchase_order_detail", pk=pk)
    else:
        form = PurchaseOrderForm(instance=po)
    from procurement.flow import flow_for_po
    from procurement.models import PurchaseOrderAllocation

    allocations_by_line = []
    for item in po.items.all():
        allocations_by_line.append({
            "item": item,
            "allocations": list(
                item.allocations.select_related(
                    "work_order", "purchase_request",
                ).order_by("id")
            ),
        })

    return render(request, "procurement/po_detail.html", {
        "po": po,
        "form": form,
        "items_with_inventory": items_with_inventory,
        "sites": sites,
        "selected_site": selected_site,
        # The steps the order has passed through, and the requests it
        # came from — an order without its request is a dead end.
        "flow_steps": flow_for_po(po),
        "linked_requests": list(po.linked_requests),
        "linked_request_lines": list(po.linked_request_lines),
        "allocations_by_line": allocations_by_line,
    })


def _locked_po_items(po_id):
    """The lines of an order, locked for the duration of a receipt.

    ``of=("self",)`` is not a detail: the part of a line is a nullable
    relation, so ``select_related`` makes a LEFT OUTER JOIN, and
    PostgreSQL refuses to lock the nullable side of an outer join —
    "FOR UPDATE cannot be applied to the nullable side of an outer
    join". Without the restriction every goods receipt answered 500.
    Naming the table keeps the lock on the lines, which is what the
    receipt needs, and leaves the joined part alone.
    """
    return (
        PurchaseOrderItem.objects
        .select_for_update(of=("self",))
        .filter(purchase_order_id=po_id)
        .select_related("part")
    )


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_receive(request, pk):
    """Receive items against a PO with v2 features: per-line condition,
    supplier invoice capture, reallocation, atomic transaction, and
    summary notification.

    POST form fields per line item:
      - good_qty_<pk>: units received in good condition
      - damaged_qty_<pk>: units received damaged (go to quarantine)
      - rejected_qty_<pk>: units rejected at inspection (no stock change;
        audit-only counter, does NOT count toward received_qty)
      - actual_unit_price_<pk>: actual invoiced unit price (overrides negotiated)

    PO-level:
      - supplier_invoice_ref: vendor invoice number (free text)

    Safety properties (Workstream D, 2026-12):
      - Idempotent: the form carries a one-time token. A double submit, a
        browser retry or a back-button resubmit with the same token changes
        nothing — the receipt is not applied twice.
      - Transactional: the receipt commits or rolls back as a whole. Each
        line is wrapped in a savepoint so the failing line's own work is
        undone cleanly before the whole receipt is aborted — no partial
        receipt is ever committed.
      - Concurrency-safe: the PO and its lines are locked for the duration
        of the receipt, so two users receiving the same PO at the same time
        cannot both add the same quantities.
    """
    from procurement.allocation import apply_receipt
    from procurement.models import PurchaseOrderAllocation

    po = get_object_or_404(
        PurchaseOrder.objects.prefetch_related(
            "items", "items__part", "items__allocations"
        ),
        pk=pk,
    )
    if po.status in {PurchaseOrder.Status.RECEIVED, PurchaseOrder.Status.CLOSED_SHORT, PurchaseOrder.Status.CANCELLED}:
        if po.status == PurchaseOrder.Status.RECEIVED and not po.has_receipts:
            # A PO that was typed as "Fully received" without a receipt (the
            # old free-text status dropdown). Reopen it so it can be
            # received properly.
            po.status = PurchaseOrder.Status.SENT
            po.received_at = None
            po.save(update_fields=["status", "received_at", "updated_at"])
            messages.info(
                request,
                _("This PO was marked as received but no stock was ever received. "
                  "It has been reopened so you can receive it now."),
            )
        else:
            messages.warning(request, _("PO is %(status)s — cannot receive.") % {"status": po.get_status_display().lower()})
            return redirect("purchase_order_detail", pk=pk)

    if request.method != "POST":
        receive_token = uuid.uuid4().hex
        form_tokens = dict(request.session.get("po_receive_form_tokens") or {})
        form_tokens[str(pk)] = receive_token
        request.session["po_receive_form_tokens"] = form_tokens
        # The receipt is recorded against the allocations: each line
        # shows where its quantity is meant to go.
        from procurement.models import PurchaseOrderAllocation

        lines = []
        for item in po.items.all():
            allocations = list(
                item.allocations
                .exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
                .select_related("work_order", "purchase_request")
            )
            lines.append({"item": item, "allocations": allocations})
        return render(
            request,
            "procurement/po_receive.html",
            {"po": po, "receive_token": receive_token, "lines": lines},
        )

    # Idempotency: a token that was already processed for this PO means the
    # receipt was submitted twice. Applying it again would double-count the
    # stock that was received.
    receive_token = (request.POST.get("receive_token") or "").strip()
    processed = dict(request.session.get("po_receive_processed_tokens") or {})
    if receive_token and receive_token in (processed.get(str(pk)) or []):
        messages.info(
            request,
            _("This receipt has already been recorded — nothing was changed."),
        )
        return redirect("purchase_order_detail", pk=pk)

    # Pre-flight: validate totals
    site = Site.objects.filter(is_default=True).first()
    if not site:
        messages.error(request, _("No default site configured."))
        return redirect("purchase_order_detail", pk=pk)

    # Pre-flight: what is asked for must fit what was allocated. A
    # quantity beyond the allocation is the warehouse's mistake, not a
    # broken system: it is answered with a message and nothing is
    # written.
    from procurement.models import PurchaseOrderAllocation as _Allocation

    for _item in po.items.all():
        for _allocation in _item.allocations.exclude(
            status=_Allocation.Status.CANCELLED,
        ):
            _good = _to_decimal(request.POST.get(f"good_qty_{_allocation.pk}")) or Decimal("0")
            _damaged = _to_decimal(request.POST.get(f"damaged_qty_{_allocation.pk}")) or Decimal("0")
            if _good + _damaged > (_allocation.quantity_allocated or Decimal("0")):
                messages.error(
                    request,
                    _("%(sku)s: %(qty)s was entered for %(where)s, which has only %(left)s allocated.") % {
                        "sku": _item.part.sku if _item.part_id else "",
                        "qty": _good + _damaged,
                        "where": _allocation.destination_label,
                        "left": _allocation.quantity_allocated,
                    },
                )
                return redirect("purchase_order_detail", pk=pk)

    supplier_invoice_ref = (request.POST.get("supplier_invoice_ref") or "").strip()
    line_changes: list[dict] = []  # for the summary notification
    line_errors: list[str] = []  # per-line problems that did not stop the rest

    with transaction.atomic():
        # Lock the PO and its lines: two receipts of the same PO running at
        # the same time must not both add the same quantities.
        PurchaseOrder.objects.select_for_update().get(pk=po.pk)
        items = list(_locked_po_items(po.pk))
        # Persist supplier invoice ref to the PO (fix invoice-capture bug).
        if supplier_invoice_ref:
            po.supplier_invoice_number = supplier_invoice_ref
            po.save(update_fields=["supplier_invoice_number", "updated_at"])
        for item in items:
            # Each line is wrapped in a savepoint so its own work is undone
            # cleanly; the receipt as a whole stays atomic (see below).
            try:
                with transaction.atomic():
                    allocations = list(
                        item.allocations
                        .exclude(status=PurchaseOrderAllocation.Status.CANCELLED)
                        .select_related("work_order", "purchase_request")
                    )
                    if allocations:
                        # The quantities are recorded against each
                        # destination, so the line's received total is the
                        # sum of its allocations' receipts.
                        good = sum(
                            (_to_decimal(request.POST.get(f"good_qty_{a.pk}")) or Decimal("0"))
                            for a in allocations
                        )
                        damaged = sum(
                            (_to_decimal(request.POST.get(f"damaged_qty_{a.pk}")) or Decimal("0"))
                            for a in allocations
                        )
                        rejected = sum(
                            (_to_decimal(request.POST.get(f"rejected_qty_{a.pk}")) or Decimal("0"))
                            for a in allocations
                        )
                    else:
                        # A line with no allocation (an order made before
                        # the allocations existed) is received as a whole
                        # into the stock.
                        good = _to_decimal(request.POST.get(f"good_qty_{item.pk}")) or Decimal("0")
                        damaged = _to_decimal(request.POST.get(f"damaged_qty_{item.pk}")) or Decimal("0")
                        rejected = _to_decimal(request.POST.get(f"rejected_qty_{item.pk}")) or Decimal("0")
                    actual_price = _to_decimal(request.POST.get(f"actual_unit_price_{item.pk}"))

                    # What physically arrived at the warehouse (excludes rejected units
                    # which never made it past the dock). PO status is derived from
                    # this — PO only flips to RECEIVED when arrived >= ordered.
                    arrived = good + damaged

                    if arrived <= 0 and rejected <= 0 and not actual_price:
                        continue  # nothing to do for this line

                    remaining = item.ordered_qty - item.received_qty
                    if remaining < 0:
                        remaining = Decimal("0")
                    if arrived > remaining:
                        # Everything is capped by what is still owed — also
                        # when the line is already fully received. The old
                        # condition ("and remaining > 0") let a line that
                        # was complete receive more than it was ordered for,
                        # and the stock was over-added.
                        messages.warning(
                            request,
                            _("%(sku)s: receiving %(arrived)s exceeds remaining %(remaining)s — capped.") % {
                                "sku": item.part.sku, "arrived": arrived, "remaining": remaining,
                            },
                        )
                        # proportionally scale (or just cap the good portion)
                        ratio = remaining / arrived
                        good = (good * ratio).quantize(Decimal("0.001"))
                        damaged = (damaged * ratio).quantize(Decimal("0.001"))
                        arrived = good + damaged

                    # Update item fields
                    # received_qty = units that physically arrived (good + damaged).
                    # Rejected units do NOT count as received — they are an audit-only
                    # counter tracked separately via rejected_qty.
                    item.received_qty += arrived
                    item.damaged_qty += damaged
                    item.rejected_qty += rejected
                    # Phase 4 BUG-5 fix: maintain the backordered_qty invariant
                    # ordered_qty = received_qty + backordered_qty. Previously
                    # backordered_qty was never updated and the invariant was
                    # silently violated on every partial receive.
                    remaining_after = item.ordered_qty - item.received_qty
                    item.backordered_qty = (
                        remaining_after if remaining_after > 0 else Decimal("0")
                    )
                    if actual_price and actual_price > 0:
                        item.actual_unit_price = actual_price
                    # Use plain save() (no update_fields) so the model's custom
                    # save() method runs and recomputes total_price from the
                    # effective unit price (actual_unit_price if set, else
                    # negotiated_unit_price). With update_fields=, Django skips
                    # the model's save() and total_price would stay stale.
                    item.save()

                    # What arrived is recorded against each destination.
                    for allocation in allocations:
                        arrived_here = (
                            (_to_decimal(request.POST.get(f"good_qty_{allocation.pk}")) or Decimal("0"))
                            + (_to_decimal(request.POST.get(f"damaged_qty_{allocation.pk}")) or Decimal("0"))
                        )
                        if arrived_here <= 0:
                            continue
                        apply_receipt(
                            allocation=allocation,
                            quantity=arrived_here,
                            actor=request.user,
                        )

                    # Stock in good units (to available)
                    if good > 0:
                        stock_in(
                            part=item.part,
                            quantity=good,
                            performed_by=request.user,
                            supplier=po.supplier,
                            supplier_name=po.supplier.name if po.supplier else "",
                            unit_cost=actual_price or item.negotiated_unit_price,
                            invoice_ref=supplier_invoice_ref or f"{po.po_number}",
                            note=f"Received against PO {po.po_number} (good)",
                            site=site,
                            # Scope the duplicate guard to this exact receipt, so
                            # two lines of the same part on one PO are both
                            # received while a genuine double submit is still
                            # rejected.
                            dedupe_key=(
                                f"po{po.pk}:line{item.pk}:"
                                f"{receive_token or 'manual'}"
                            ),
                        )

                    # Damaged → quarantine
                    if damaged > 0:
                        inv, _created = Inventory.objects.select_for_update().get_or_create(
                            part=item.part, site=site,
                            defaults={"quantity_available": Decimal("0")},
                        )
                        inv.quantity_quarantine += damaged
                        inv.save(update_fields=["quantity_quarantine"])
                        StockMovement.objects.create(
                            part=item.part,
                            movement_type=StockMovement.MovementType.ADJUSTMENT,
                            quantity=damaged,
                            quantity_before=inv.quantity_quarantine - damaged,
                            quantity_after=inv.quantity_quarantine,
                            work_order=None,
                            site=site,
                            performed_by=request.user,
                            supplier=po.supplier,
                            supplier_name=po.supplier.name if po.supplier else "",
                            unit_cost=actual_price or item.negotiated_unit_price,
                            invoice_ref=supplier_invoice_ref or f"{po.po_number}",
                            reference={
                                "destination": "quarantine",
                                "reason": "damaged on receipt",
                                "po_number": po.po_number,
                            },
                        )

                    # Reallocate any part whose stock changed
                    if good > 0 or damaged > 0:
                        try:
                            PartAllocationService.reallocate_for_part(item.part)
                        except Exception as e:
                            logger.warning("reallocate_for_part(%s) failed: %s", item.part.sku, e)

                    # Per-line notification: one for each destination the
                    # quantity was meant for, with the quantity that was
                    # received for it.
                    from maintenance.notifications import notify_wo_part_received
                    for allocation in allocations:
                        work_order = allocation.work_order
                        if work_order is None and allocation.purchase_request_id:
                            work_order = allocation.purchase_request.work_order
                        good_here = _to_decimal(
                            request.POST.get(f"good_qty_{allocation.pk}")
                        ) or Decimal("0")
                        if work_order is not None and good_here > 0:
                            notify_wo_part_received(
                                work_order=work_order,
                                part=item.part,
                                qty=good_here,
                                po=po,
                                actor=request.user,
                            )

                    if arrived > 0 or rejected > 0 or actual_price:
                        line_changes.append({
                            "sku": item.part.sku,
                            "name": item.part.name,
                            "good": good,
                            "damaged": damaged,
                            "rejected": rejected,
                        })
            except Exception as exc:
                logger.exception(
                    "Receiving PO %s line %s failed", po.po_number, item.pk,
                )
                line_errors.append(
                    _("%(sku)s: %(error)s") % {
                        "sku": item.part.sku if item.part_id else "?",
                        "error": str(exc),
                    }
                )
                continue

        # A receipt is all-or-nothing: if any line failed, the whole
        # receipt is rolled back (the savepoint above already undid that
        # line's work). The error is raised with the line summary so the
        # log says which line failed and why.
        if line_errors:
            raise RuntimeError(
                "Receiving PO %s failed on %d line(s): %s" % (
                    po.po_number, len(line_errors), "; ".join(line_errors),
                )
            )

        # Update PO status — derived from the receipts, never typed by hand.
        if not PurchaseOrderItem.objects.filter(
            purchase_order_id=po.pk, received_qty__lt=models.F("ordered_qty")
        ).exists():
            po.status = PurchaseOrder.Status.RECEIVED
            po.received_at = timezone.now()
        else:
            po.status = PurchaseOrder.Status.PARTIAL_RECEIVED
        po.save(update_fields=["status", "received_at", "updated_at"])

        # Update the request statuses. A request line is fulfilled by
        # what was received **for it** — its own allocations — not by the
        # order's state: one order can serve several requests, and a
        # request line can be answered by several orders.
        #
        # Committing a promise and receiving the goods are different
        # things. A line that is on an order but has nothing arrived
        # yet is *ordered*; it is not *received*. The line says which,
        # and the request says how far its lines have got.
        from procurement.allocation import allocated_for_line

        request_lines = PurchaseRequestLine.objects.filter(
            po_allocations__purchase_order_item__purchase_order=po,
        ).distinct()
        for pr_line in request_lines:
            pr_line.sync_status()
            pr_line.purchase_request.sync_status()

        # Phase 7.7: auto-fulfill open PartIssueLines on WOs the linked
        # PRs are attached to. This closes the loop between the receive
        # and the WO warehouse-issue step so the user no longer has to
        # click "📤 Issue N from stock" manually after every receive.
        try:
            from inventory.services import auto_fulfill_wo_lines_from_po
            auto_fulfill_summary = auto_fulfill_wo_lines_from_po(
                po=po, actor=request.user,
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).exception(
                f"Auto-fulfill from PO {po.po_number} failed: {e}"
            )
            auto_fulfill_summary = {"enabled": True, "actions": [], "error": str(e)}

        # Phase 7.9: notify any open SHORTAGE WO Blockers linked to the
        # WO-bound PRs on this PO that the procurement is fulfilled.
        # The handler at WorkOrderBlockerService.sync_from_external_event
        # resolves SHORTAGE blockers matching the source PartShortageReport.
        # This block is BEST-EFFORT — any exception here must NOT roll back
        # the parent PO receive (Phase 1 v1.0.0 hardening — P0-4).
        try:
            from procurement.models import PurchaseRequest as _PR
            from maintenance.services_blocker import WorkOrderBlockerService
            for _pr in _PR.objects.filter(purchase_order=po, work_order__isnull=False).exclude(work_order=None):
                _report = getattr(_pr, "source_shortage_report", None)
                if _report is None:
                    continue
                try:
                    WorkOrderBlockerService.sync_from_external_event(
                        external_obj=_report,
                        event_type="SHORTAGE_FULFILLED",
                        actor=request.user,
                        payload={"note": _("Auto-fulfilled via PO %s") % po.po_number},
                    )
                except Exception:
                    logger.exception(
                        "sync_from_external_event(SHORTAGE_FULFILLED) failed "
                        "for PR pk=%s on PO %s; receive not rolled back.",
                        _pr.pk, po.po_number,
                    )
                # Also transition the shortage report itself to
                # FULFILLED — the PO has been received in full, the report
                # is in IN_FULFILLMENT with qty_issued already at the
                # approved level. This keeps the report and its blocker
                # in lock-step; without it the report stays stuck at
                # IN_FULFLEMENT even though the underlying blocker is
                # resolved.
                if _report.status == "in_fulfillment":
                    try:
                        from inventory.services import transition_shortage_status
                        transition_shortage_status(
                            _report, "fulfilled",
                            actor=request.user,
                            note=_(f"Auto-fulfilled via PO {po.po_number}"),
                        )
                    except Exception:
                        logger.exception(
                            "transition_shortage_status(fulfilled) failed "
                            "for shortage pk=%s on PO %s; receive not rolled back.",
                            _report.pk, po.po_number,
                        )
        except Exception:
            # Outer catch-all: anything we missed above (e.g. unexpected
            # exception during the iteration) must not roll back the
            # receive. The receive itself succeeded; only the side-effects
            # are best-effort.
            logger.exception(
                "Unexpected error in shortage-resolve loop for PO %s; "
                "receive not rolled back.", po.po_number,
            )

    # Outside atomic: remember the token so a repeat of the same form is
    # ignored, and report any line that could not be received.
    if receive_token:
        processed = dict(request.session.get("po_receive_processed_tokens") or {})
        seen = list(processed.get(str(pk)) or [])
        if receive_token not in seen:
            seen.append(receive_token)
        processed[str(pk)] = seen[-5:]
        request.session["po_receive_processed_tokens"] = processed

    for problem in line_errors:
        messages.error(request, problem)

    # Outside atomic: fire summary notification
    if line_changes:
        notify_po_received_summary(po, request.user)
        items_str = ", ".join(
            f"{c['sku']} ({c['good']}g/{c['damaged']}d/{c['rejected']}r)"
            for c in line_changes
        )
        messages.success(request, _("Received: %(items)s") % {"items": items_str})
        if supplier_invoice_ref:
            messages.info(request, _("Supplier invoice ref: %(ref)s") % {"ref": supplier_invoice_ref})
        # Show auto-fulfill summary if any actions ran
        auto_actions = auto_fulfill_summary.get("actions", []) if auto_fulfill_summary else []
        issued = [a for a in auto_actions if a.get("type") == "auto_issued"]
        if issued:
            issue_str = ", ".join(
                f"{a['qty']} × {a['part']} → WO-{a['wo']}"
                for a in issued
            )
            messages.info(
                request,
                _("Auto-issued to WOs: %(items)s") % {"items": issue_str},
            )

    return redirect("purchase_order_detail", pk=pk)


def _to_decimal(value) -> Decimal:
    """Parse a Decimal from a string, returning Decimal('0') for None/empty/invalid."""
    if not value:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_request_pdf(request, pk):
    """The purchase request as a document.

    What was asked for, who asked for it, and what it became. The
    maintenance manager can download it as well as the procurement
    officer.
    """
    pr = get_object_or_404(
        PurchaseRequest.objects.select_related(
            "part", "created_by", "handled_by", "work_order", "machine",
            "component", "purchase_order", "purchase_order__supplier",
        ),
        pk=pk,
    )

    from maintenance.pdf_utils import (
        _field_table,
        _safe_paragraph,
        _section,
        build_document,
        money,
        signature_block,
        site_currency,
    )
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    from decimal import Decimal

    styles = getSampleStyleSheet()
    elements = []

    default_site = (
        Site.objects.filter(is_default=True, is_active=True).first()
        or Site.objects.filter(is_active=True).first()
    )
    site_name = default_site.name if default_site else ""

    reference = f"PR-{pr.pk}"
    currency = site_currency()
    notes = []

    # --- the request --------------------------------------------------------
    elements += _section("Request details")
    requester = pr.created_by.get_full_name() or pr.created_by.username
    rows = [
        ("Request", reference),
        ("Date", format_date(pr.created_at, "%Y-%m-%d")),
        ("Requested by", requester),
        ("Status", pr.get_status_display()),
    ]
    if pr.handled_by_id:
        rows.append((
            _("Handled by"),
            pr.handled_by.get_full_name() or pr.handled_by.username,
        ))
    request_lines = list(
        pr.lines.select_related("part", "work_order", "machine").all()
    )
    primary_line = pr.primary_line
    if primary_line is not None:
        if primary_line.work_order_id:
            rows.append((
                "Work order", "WO-%s" % primary_line.work_order.number
            ))
        if primary_line.machine_id:
            rows.append(("Machine", primary_line.machine.name))
        if primary_line.component_id:
            rows.append(("Component", primary_line.component.name))
    rows.append(("Notes", pr.notes or "—"))
    elements.append(_field_table(rows))

    # --- what was asked for -------------------------------------------------
    elements += _section("Requested items")
    if len(request_lines) > 1:
        lines_data = [[
            Paragraph("<b>Part</b>", styles["Normal"]),
            Paragraph("<b>Qty</b>", styles["Normal"]),
            Paragraph("<b>For</b>", styles["Normal"]),
            Paragraph("<b>Unit price</b>", styles["Normal"]),
        ]]
        for line in request_lines:
            lines_data.append([
                f"{line.part.sku} — {line.part.name}" if line.part_id else "—",
                f"{line.quantity} {line.part.unit if line.part_id else ''}".strip(),
                ("WO-%s" % line.work_order.number) if line.work_order_id else "—",
                money(line.unit_price, currency) if line.unit_price is not None
                else _("not priced yet"),
            ])
        lines_table = Table(
            lines_data,
            colWidths=[62 * mm, 30 * mm, 28 * mm, 38 * mm],
            repeatRows=1,
        )
        lines_table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#d5dce2")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2a3f83")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.6),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("ALIGN", (3, 0), (3, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        elements.append(lines_table)
    else:
        line = primary_line
        total = None
        if line is not None and line.unit_price is not None:
            total = (line.quantity or Decimal("0")) * line.unit_price
        item_rows = [
            ("Part", f"{line.part.sku} — {line.part.name}" if line and line.part_id else "—"),
            ("Quantity", f"{line.quantity} {line.part.unit if line and line.part_id else ''}".strip()),
        ]
        if line is not None and line.unit_price is not None:
            item_rows.append(("Unit price", money(line.unit_price, currency)))
            item_rows.append(("Total", money(total, currency)))
        else:
            item_rows.append(("Unit price", _("not priced yet")))
        elements.append(_field_table(item_rows))

    # --- where it is going ---------------------------------------------------
    request_allocations = list(
        pr.po_allocations.select_related(
            "purchase_order_item__purchase_order",
        ).order_by("id")
    )
    if request_allocations:
        elements += _section("Allocations")
        allocation_data = [[
            Paragraph("<b>Order</b>", styles["Normal"]),
            Paragraph("<b>Going to</b>", styles["Normal"]),
            Paragraph("<b>Allocated</b>", styles["Normal"]),
            Paragraph("<b>Received</b>", styles["Normal"]),
        ]]
        for allocation in request_allocations:
            allocation_data.append([
                allocation.purchase_order_item.purchase_order.po_number,
                allocation.destination_label,
                money(allocation.quantity_allocated),
                money(allocation.quantity_received),
            ])
        allocation_table = Table(
            allocation_data,
            colWidths=[44 * mm, 60 * mm, 37 * mm, 37 * mm],
            repeatRows=1,
        )
        allocation_table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#d5dce2")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2a3f83")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.6),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        elements.append(allocation_table)
        elements.append(Spacer(1, 2 * mm))

    # --- what it became -----------------------------------------------------
    elements += _section("Order")
    # A request may be answered by several orders — one for part of it,
    # another for the rest — so this is a list.
    request_orders = list(pr.orders)
    po = request_orders[0] if request_orders else None
    if len(request_orders) > 1:
        elements.append(_field_table([
            ("Purchase orders", ", ".join(o.po_number for o in request_orders)),
        ]))
        po = None
    if po is not None:
        elements.append(_field_table([
            ("Purchase order", po.po_number),
            ("Supplier", po.supplier.name if po.supplier_id else "—"),
            ("Status", po.get_status_display()),
            ("Ordered value", money(po.total_ordered_value, po.currency or currency)),
            ("Received value", money(po.total_received_value, po.currency or currency)),
            ("Supplier invoice", (
                money(po.supplier_invoice_total, po.currency or currency)
                if po.supplier_invoice_number else _("not recorded")
            )),
        ]))
    elif pr.status in (
        PurchaseRequest.Status.CONVERTED_TO_PO,
        PurchaseRequest.Status.PARTIALLY_FULFILLED,
        PurchaseRequest.Status.FULFILLED,
    ):
        elements.append(_field_table([
            ("Purchase order", _("status says converted, but the order link is missing")),
        ]))
    else:
        elements.append(_field_table([("Purchase order", _("no order yet"))]))

    # --- authorisation ------------------------------------------------------
    elements += _section("Authorisation")
    elements.append(Paragraph(f"Requested by: {requester}", styles["Normal"]))
    elements.append(Spacer(1, 4 * mm))
    elements.append(signature_block([_("Authorised by"), _("Date")]))

    return build_document(
        filename=f"{reference}.pdf",
        doc_type=_("Purchase request"),
        doc_number=reference,
        title=_("PURCHASE REQUEST"),
        elements=elements,
        reference=reference,
        site_name=site_name,
        currency_note=" · ".join(notes),
    )


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_pdf(request, pk):
    """The purchase order as a document: what was ordered, what arrived,
    what the supplier invoiced, and what it booked against.

    Every amount carries the currency of the order itself; the currency
    of the plant is only mentioned in the footer when the two differ.
    """
    po = get_object_or_404(
        PurchaseOrder.objects.prefetch_related("items", "items__part", "supplier"),
        pk=pk,
    )

    from maintenance.pdf_utils import (
        _field_table,
        _safe_paragraph,
        _section,
        build_document,
        signature_block,
        money,
        site_currency,
    )
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    from decimal import Decimal

    styles = getSampleStyleSheet()
    elements = []

    default_site = (
        Site.objects.filter(is_default=True, is_active=True).first()
        or Site.objects.filter(is_active=True).first()
    )
    site_name = default_site.name if default_site else ""
    if default_site and default_site.address:
        delivery_location = f"{default_site.name} — {default_site.address}"
    elif default_site:
        delivery_location = default_site.name
    else:
        delivery_location = "Main Factory"

    # The currency of the order. It is the document's own currency and is
    # printed as it is; the plant's currency is only mentioned when the
    # two differ, so nothing is rewritten.
    currency = (po.currency or "").strip() or site_currency()
    notes = []
    if currency != site_currency():
        notes.append(f"Amounts in {currency} · plant currency {site_currency()}")

    elements += _section("Order details")
    elements.append(_field_table([
        ("PO number", po.po_number),
        ("Date", format_date(po.created_at, "%Y-%m-%d")),
        ("Supplier", po.supplier.name if po.supplier else "—"),
        ("Expected delivery", po.expected_delivery.strftime("%Y-%m-%d") if po.expected_delivery else "—"),
        ("Invoice ref", po.invoice_ref or "—"),
        ("Currency", currency),
        ("Status", po.get_status_display()),
        ("Created by", po.created_by.get_full_name() or po.created_by.username),
        ("Notes", po.notes or "—"),
    ]))

    # --- the lines ---------------------------------------------------------
    elements += _section("Items")
    header = [
        Paragraph("<b>SKU</b>", styles["Normal"]),
        Paragraph("<b>Part</b>", styles["Normal"]),
        Paragraph("<b>Ordered</b>", styles["Normal"]),
        Paragraph("<b>Received</b>", styles["Normal"]),
        Paragraph("<b>Unit cost</b>", styles["Normal"]),
        Paragraph("<b>Total</b>", styles["Normal"]),
    ]
    item_data = [header]
    grand_total = Decimal("0")
    received_total = Decimal("0")
    has_discrepancy = False

    for item in po.items.all():
        unit_cost = item.actual_unit_price if item.actual_unit_price is not None else item.negotiated_unit_price
        total = item.ordered_qty * unit_cost
        grand_total += total
        received_total += item.received_qty * unit_cost
        if item.actual_unit_price is not None and item.actual_unit_price != item.negotiated_unit_price:
            has_discrepancy = True
            cost_cell = Paragraph(
                f"{money(item.actual_unit_price)} <font color='#b91c1c' size='8'>(was {money(item.negotiated_unit_price)})</font>",
                styles["Normal"],
            )
        else:
            cost_cell = money(unit_cost)
        item_data.append([
            item.part.sku if item.part_id else "—",
            _safe_paragraph(item.part.name if item.part_id else "—", styles["Normal"]),
            f"{item.ordered_qty:.3f}",
            f"{item.received_qty:.3f}",
            cost_cell,
            money(total),
        ])
    item_data.append(["", "", "", "", "Total ordered", money(grand_total)])

    item_table = Table(
        item_data,
        colWidths=[32 * mm, 54 * mm, 20 * mm, 21 * mm, 26 * mm, 25 * mm],
        repeatRows=1,
    )
    item_table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#d5dce2")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 8.6),
        ("FONTSIZE", (0, 1), (-1, -1), 8.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#eef1f4")),
        ("FONTNAME", (4, -1), (-1, -1), "Helvetica-Bold"),
    ]))
    elements.append(item_table)

    if has_discrepancy:
        elements.append(Spacer(1, 2.5 * mm))
        elements.append(Paragraph(
            "<font color='#b91c1c'><b>Note:</b></font> prices reflect actual invoiced amounts; "
            "negotiated price shown in parentheses where different.",
            styles["Normal"],
        ))

    # --- where the quantity is meant to go -----------------------------------
    allocation_rows = []
    for item in po.items.all():
        for allocation in item.allocations.select_related(
            "work_order", "purchase_request",
        ).order_by("id"):
            allocation_rows.append({
                "sku": item.part.sku if item.part_id else "—",
                "destination": allocation.destination_label,
                "allocated": allocation.quantity_allocated,
                "received": allocation.quantity_received,
                "issued": allocation.quantity_issued,
            })
    if allocation_rows:
        elements += _section("Allocations")
        allocation_data = [[
            Paragraph("<b>SKU</b>", styles["Normal"]),
            Paragraph("<b>Going to</b>", styles["Normal"]),
            Paragraph("<b>Allocated</b>", styles["Normal"]),
            Paragraph("<b>Received</b>", styles["Normal"]),
            Paragraph("<b>Issued</b>", styles["Normal"]),
        ]]
        for row in allocation_rows:
            allocation_data.append([
                row["sku"],
                row["destination"],
                money(row["allocated"]),
                money(row["received"]),
                money(row["issued"]),
            ])
        allocation_table = Table(
            allocation_data,
            colWidths=[38 * mm, 62 * mm, 26 * mm, 26 * mm, 26 * mm],
            repeatRows=1,
        )
        allocation_table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#d5dce2")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2a3f83")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.6),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        elements.append(allocation_table)
        elements.append(Spacer(1, 2 * mm))

    # --- what was ordered, received, invoiced, booked ------------------------
    elements += _section("Ordered · received · invoiced · booked")
    invoiced = po.supplier_invoice_total
    summary_rows = [
        ("Ordered value", f"{money(po.total_ordered_value, currency)}"),
        ("Received value", f"{money(po.total_received_value, currency)}"),
    ]
    if invoiced:
        summary_rows.append((
            "Supplier invoice",
            f"{po.supplier_invoice_number} · {money(invoiced, currency)}",
        ))
        variance = Decimal(invoiced) - po.total_received_value
        summary_rows.append((
            _("Difference against the receipt"),
            f"{money(variance, currency)}",
        ))
    else:
        summary_rows.append(("Supplier invoice", _("not recorded")))

    # The work order the receipt booked against — the trail from the
    # machine to the money.
    booked = []
    for item in po.items.prefetch_related(
        "allocations", "allocations__work_order",
    ).all():
        for allocation in item.allocations.all():
            work_order = allocation.work_order
            if work_order is None:
                continue
            if all(existing[0].pk != work_order.pk for existing in booked):
                booked.append((work_order, item.part))
    if booked:
        summary_rows.append((
            _("Booked against"),
            ", ".join(
                "WO-%s" % work_order.number for work_order, _ in booked
            ),
        ))
    else:
        summary_rows.append(("Booked against", _("no work order linked")))
    elements.append(_field_table(summary_rows))

    # --- delivery -----------------------------------------------------------
    elements += _section("Delivery & notes")
    elements.append(Paragraph(f"Delivery location: {delivery_location}", styles["Normal"]))
    elements.append(Spacer(1, 2 * mm))
    if po.notes:
        elements.append(Paragraph("Notes:", styles["Normal"]))
        elements.append(_safe_paragraph(po.notes, styles["Normal"]))
    else:
        elements.append(Paragraph("Notes: —", styles["Normal"]))

    # --- authorisation ------------------------------------------------------
    elements += _section("Authorisation")
    elements.append(Spacer(1, 4 * mm))
    elements.append(signature_block([_("Authorised by"), _("Date")]))

    return build_document(
        filename=f"PO-{po.po_number}.pdf",
        doc_type=_("Purchase order"),
        doc_number=po.po_number,
        title=_("PURCHASE ORDER"),
        elements=elements,
        reference=f"PO-{po.po_number}",
        site_name=site_name,
        currency_note=" · ".join(notes),
    )


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_close_short(request, pk):
    """Phase 4 (BUG-5 fix): close a PO as short (cancel remaining quantities).

    Improvements over the previous version:
      - Wrapped in transaction.atomic so a mid-loop failure rolls back
        the PO status change AND PR updates atomically.
      - Skips PR statuses that should not be touched: FULFILLED,
        CANCELLED, CONVERTED_TO_PO (the previous version only skipped
        FULFILLED, so a manager-cancelled PR was silently flipped to
        PARTIALLY_FULFILLED).
      - Zeroes backordered_qty on every PO line that wasn't cancelled,
        matching the invariant ordered_qty = received_qty + backordered_qty.
    """
    po = get_object_or_404(PurchaseOrder, pk=pk)
    if not po.can_transition_to(PurchaseOrder.Status.CLOSED_SHORT):
        messages.error(request, _("PO cannot be closed short in current status."))
        return redirect("purchase_order_detail", pk=pk)
    if request.method != "POST":
        # The button on the order page is a link, so the first request is a
        # GET — show the confirmation page (the lines and what will be
        # cancelled). The view used to be @require_POST, so the link
        # answered 405 and the button did nothing at all.
        return render(request, "procurement/po_close_short.html", {"po": po})

    with transaction.atomic():
        po.status = PurchaseOrder.Status.CLOSED_SHORT
        po.save(update_fields=["status", "updated_at"])
        # What arrived decides what happens to the linked requests: some
        # received means the request was partly fulfilled, nothing received
        # means procurement has to order again — the same treatment the
        # cancel flow gives them.
        # The part of the order that never arrived will not arrive. The
        # promise is released so the demand is visible again — what did
        # arrive is never touched, and neither are the receipts, the
        # issues or the cost ledger.
        from procurement.allocation import release_unreceived

        release_unreceived(
            purchase_order=po, actor=request.user,
            reason="order closed short",
        )
        # The lines now say what is left to buy: what arrived stays
        # received, and the rest is uncommitted again.
        for pr_line in po.linked_request_lines:
            pr_line.sync_status()
            pr_line.purchase_request.sync_status()
        for pr in po.linked_requests:
            # Phase UC-06: the SHORTAGE blocker may have been waiting on
            # this order. tell the SHORTAGE WO Blocker (if any) that this
            # PR's wait ended via PO close-short. Missing this event left
            # the "Awaiting Procurement" panel stuck OPEN.
            try:
                from procurement.services import sync_shortage_blocker_after_pr_change
                sync_shortage_blocker_after_pr_change(
                    pr=pr, event_type="PO_CLOSED_SHORT", actor=request.user,
                )
            except Exception as _e:
                logger.exception("Failed to sync SHORTAGE blocker on PO close-short for PR #%s: %s", pr.pk, _e)
        # Phase 4: clear backordered_qty on items that weren't cancelled
        # (the line is closed — there's no future shipment expected).
        for item in po.items.all():
            item.backordered_qty = Decimal("0")
            item.save(update_fields=["backordered_qty"])
    messages.success(request, _("PO %(po)s closed short.") % {"po": po.po_number})
    return redirect("purchase_order_detail", pk=pk)



@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_edit(request, pk):
    """Edit PO-level fields + per-line item.negotiated_unit_price.

    Allowed only when not locked (status ∈ {DRAFT, SENT, PARTIAL_RECEIVED}).
    """
    from django.db import transaction

    po = get_object_or_404(
        PurchaseOrder.objects.prefetch_related("items", "items__part", "supplier"),
        pk=pk,
    )
    if po.is_locked:
        messages.error(request, _("This PO is locked and cannot be edited."))
        return redirect("purchase_order_detail", pk=pk)

    items_with_inventory = []
    sites = Site.objects.filter(is_active=True).order_by("name")
    selected_site = sites.filter(is_default=True).first()
    # Phase C: one query for the stock of every line (was: one per line).
    if selected_site:
        _stock_by_part = dict(
            Inventory.objects
            .filter(
                part_id__in=[i.part_id for i in po.items.all() if i.part_id],
                site=selected_site,
            )
            .values_list("part_id", "quantity_available")
        )
    else:
        _stock_by_part = {}
    for item in po.items.all():
        items_with_inventory.append({
            "item": item,
            "inventory_qty": (
                _stock_by_part.get(item.part_id, Decimal("0"))
                if item.part_id else Decimal("0")
            ),
        })

    if request.method == "POST":
        with transaction.atomic():
            form = PurchaseOrderForm(request.POST, instance=po)
            if form.is_valid():
                form.save()

                # ---- The lines: their quantity, and any line added or
                # taken away. A line that has arrived, or that is
                # promised to a destination, is refused with a reason
                # rather than quietly changed. ----
                from procurement.services import (
                    add_purchase_order_line, change_purchase_order_line,
                    remove_purchase_order_line,
                )

                _allocate_line = _make_line_allocator(request)
                reason = (request.POST.get("reason") or "").strip()

                for item in list(po.items.all()):
                    key = f"qty_{item.pk}"
                    if key not in request.POST:
                        continue
                    raw = (request.POST.get(key) or "").strip()
                    if not raw:
                        continue
                    try:
                        new_quantity = Decimal(raw)
                    except Exception:
                        messages.error(
                            request,
                            _("The quantity of %(sku)s is not a number.") % {
                                "sku": item.part.sku if item.part_id else "",
                            },
                        )
                        continue

                    if request.POST.get(f"remove_{item.pk}"):
                        try:
                            remove_purchase_order_line(
                                item=item, actor=request.user, reason=reason,
                            )
                        except ValueError as exc:
                            messages.error(request, str(exc))
                        continue

                    if new_quantity == (item.ordered_qty or Decimal("0")):
                        continue
                    try:
                        change_purchase_order_line(
                            item=item, new_quantity=new_quantity,
                            actor=request.user, reason=reason,
                        )
                    except ValueError as exc:
                        messages.error(request, str(exc))
                        continue
                    # What is above the promise becomes general stock, so
                    # the extra quantity has a home of its own.
                    item.refresh_from_db()
                    _allocate_line(item, note="general stock")

                # ---- A line added here. ----
                new_part_id = (request.POST.get("new_part") or "").strip()
                new_qty = (request.POST.get("new_qty") or "").strip()
                if new_part_id and new_qty:
                    from inventory.models import SparePart

                    try:
                        part = SparePart.objects.get(pk=int(new_part_id))
                    except (SparePart.DoesNotExist, ValueError):
                        part = None
                    try:
                        new_quantity = Decimal(new_qty)
                    except Exception:
                        new_quantity = Decimal("0")
                    if part is not None and new_quantity > 0:
                        price_raw = (request.POST.get("new_price") or "").strip()
                        try:
                            price = Decimal(price_raw) if price_raw else None
                        except Exception:
                            price = None
                        item = add_purchase_order_line(
                            purchase_order=po, part=part,
                            quantity=new_quantity, unit_price=price,
                            actor=request.user, reason=reason,
                        )
                        _allocate_line(item, note="general stock")

                for item in po.items.all():
                    key = f"unit_price_{item.pk}"
                    val = request.POST.get(key)
                    if val not in (None, ""):
                        try:
                            new_price = Decimal(val)
                            if new_price != item.negotiated_unit_price:
                                item.negotiated_unit_price = new_price
                                item.save()
                        except Exception:
                            pass
                log_audit(
                    actor=request.user, action="po_edited",
                    entity="PurchaseOrder", object_id=str(po.pk),
                    payload={
                        "supplier": po.supplier.name if po.supplier_id else None,
                        "expected_delivery": str(po.expected_delivery),
                        "notes": (po.notes or "")[:200],
                    },
                )
                messages.success(request, _("PO updated."))
                return redirect("purchase_order_detail", pk=pk)
    else:
        form = PurchaseOrderForm(instance=po)

    # The parts a new line may be for.
    from inventory.models import SparePart

    active_parts = SparePart.objects.filter(status="active").order_by("name")

    return render(request, "procurement/po_edit.html", {
        "po": po,
        "form": form,
        "items_with_inventory": items_with_inventory,
        "active_parts": active_parts,
    })


@login_required
@require_POST
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_mark_sent(request, pk):
    """Record that the PO was issued to the supplier (DRAFT → SENT).

    The status used to be a free-text dropdown on the PO form, which let
    anyone put a PO into a terminal state ("Fully received") without a
    receipt — locking the PO and blocking the receive flow, the only code
    path that puts stock into inventory. The status is now derived from
    the receipts; this action replaces the one legitimate use of that
    dropdown.
    """
    po = get_object_or_404(PurchaseOrder, pk=pk)
    if not po.can_transition_to(PurchaseOrder.Status.SENT):
        messages.error(request, _("Only a draft PO can be marked as sent."))
        return redirect("purchase_order_detail", pk=pk)
    po.status = PurchaseOrder.Status.SENT
    po.save(update_fields=["status", "updated_at"])
    messages.success(request, _("PO %(po)s marked as sent.") % {"po": po.po_number})
    return redirect("purchase_order_detail", pk=pk)


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_link_pr(request, pk):
    """Attach pending Purchase Requests to an existing PO.

    A PO created directly (not from a PR) could not be linked to a work
    order afterwards, so the receive flow had no PR to auto-issue the
    stock to and the "Awaiting Procurement" blocker stayed open.

    Linking is deliberately strict: a PR may only be attached when its
    part is on the PO and its quantity fits the quantity the PO still
    orders for that part. That prevents attaching an unrelated request
    (different part, or a much larger quantity) by accident.

    A request may already be allocated on another order — it can be
    fulfilled by several orders — so what is checked here is the
    quantity, not the link.
    """
    po = get_object_or_404(
        PurchaseOrder.objects.prefetch_related("items", "items__part"),
        pk=pk,
    )
    if po.is_locked:
        messages.error(request, _("This PO is locked and cannot be changed."))
        return redirect("purchase_order_detail", pk=pk)

    # Quantity still open per part on this PO.
    open_qty_by_part: dict[int, Decimal] = {}
    for item in po.items.all():
        if item.part_id is None:
            continue
        open_qty_by_part[item.part_id] = open_qty_by_part.get(item.part_id, Decimal("0")) + max(
            Decimal("0"),
            (item.ordered_qty or Decimal("0")) - (item.received_qty or Decimal("0")),
        )

    if request.method == "POST":
        pr_ids = request.POST.getlist("pr_ids")
        linked = 0
        rejected = []
        for pr_id in pr_ids:
            pr_line = PurchaseRequestLine.objects.filter(
                pk=pr_id,
                purchase_request__status=PurchaseRequest.Status.PENDING,
            ).select_related("part", "purchase_request").first()
            if pr_line is None:
                rejected.append(_("Purchase request #%(pk)s is no longer pending.") % {"pk": pr_id})
                continue
            pr = pr_line.purchase_request
            if pr_line.part_id not in open_qty_by_part:
                rejected.append(
                    _("Purchase request #%(pk)s is for a part that is not on this PO.") % {
                        "pk": pr.pk,
                    }
                )
                continue
            # What is left of the line after what it already has
            # allocated elsewhere.
            from procurement.allocation import allocated_for_line

            wanted = (
                pr_line.quantity or Decimal("0")
            ) - allocated_for_line(pr_line)
            if wanted > open_qty_by_part[pr_line.part_id]:
                rejected.append(
                    _("Purchase request #%(pk)s asks for %(qty)s but this PO only orders "
                      "%(open)s left.") % {
                        "pk": pr.pk,
                        "qty": wanted,
                        "open": open_qty_by_part[pr_line.part_id],
                    }
                )
                continue
            if wanted <= 0:
                rejected.append(
                    _("Purchase request #%(pk)s is already fully allocated.") % {"pk": pr.pk}
                )
                continue

            # The allocation is what the receipt and the cost follow.
            from procurement.allocation import allocate

            item = po.items.filter(part=pr_line.part).first()
            if item is None:
                rejected.append(
                    _("Purchase request #%(pk)s is for a part that is not on this PO.") % {
                        "pk": pr.pk,
                    }
                )
                continue
            try:
                allocate(
                    item=item, quantity=wanted, purchase_request=pr,
                    purchase_request_line=pr_line,
                    work_order=pr_line.work_order, actor=request.user,
                    note="allocated to this order",
                )
            except Exception as exc:
                rejected.append(
                    _("Purchase request #%(pk)s could not be allocated: %(error)s") % {
                        "pk": pr.pk, "error": str(exc),
                    }
                )
                continue
            pr_line.sync_status()
            pr.sync_status()
            open_qty_by_part[pr_line.part_id] -= wanted
            linked += 1
        if linked:
            messages.success(
                request,
                _("Allocated %(count)s purchase request(s) to %(po)s.") % {
                    "count": linked, "po": po.po_number,
                },
            )
        for problem in rejected:
            messages.warning(request, problem)
        return redirect("purchase_order_detail", pk=pk)

    # The candidates are request *lines*: a request may hold several
    # parts, and it is a line that the order answers.
    candidates = PurchaseRequestLine.objects.filter(
        purchase_request__status=PurchaseRequest.Status.PENDING,
        part_id__in=[pid for pid, q in open_qty_by_part.items() if q > 0],
    ).select_related(
        "part", "work_order", "purchase_request",
    ).order_by("-purchase_request__created_at")[:50]
    return render(
        request,
        "procurement/po_link_pr.html",
        {
            "po": po,
            "candidates": candidates,
            "open_qty_by_part": open_qty_by_part,
        },
    )


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_cancel(request, pk):
    """Cancel a PO with a mandatory reason (min 15 chars).

    Allowed only when status ∈ {DRAFT, SENT}. Releases linked PRs back to PENDING.
    """
    from django.db import transaction

    po = get_object_or_404(PurchaseOrder, pk=pk)
    if not po.can_transition_to(PurchaseOrder.Status.CANCELLED):
        messages.error(request, _("PO can only be cancelled from DRAFT or SENT status."))
        return redirect("purchase_order_detail", pk=pk)

    if request.method == "POST":
        reason = (request.POST.get("reason") or "").strip()
        if len(reason) < 15:
            messages.error(request, _("Cancellation reason must be at least 15 characters."))
            return render(request, "procurement/po_cancel.html", {"po": po, "min_chars": 15})
        with transaction.atomic():
            po.status = PurchaseOrder.Status.CANCELLED
            po.cancellation_reason = reason
            po.save(update_fields=["status", "cancellation_reason", "updated_at"])
            # The order is gone, so its promises go with it: the demand
            # is visible again and can be bought on another order. What
            # already arrived is never touched — a received order cannot
            # be cancelled at all.
            from procurement.allocation import release_unreceived

            release_unreceived(
                purchase_order=po, actor=request.user,
                reason="order cancelled",
            )
            released = 0
            for pr_line in po.linked_request_lines:
                pr_line.sync_status()
                pr_line.purchase_request.sync_status()
            for pr in po.linked_requests:
                # A fulfilled or cancelled request is not reopened: the
                # goods arrived, or the request was already finished.
                if pr.can_transition_to(PurchaseRequest.Status.PENDING):
                    pr.status = PurchaseRequest.Status.PENDING
                    pr.save(update_fields=["status", "updated_at"])
                    released += 1
                    # Phase UC-06: when a PO is cancelled, the wait that the
                    # SHORTAGE WO Blocker was tracking has shifted vehicle
                    # (the cancelled PO is gone; PR goes back to PENDING for
                    # a fresh PO attempt). Resolve the blocker — it does
                    # not need to stay OPEN across the PO replacement.
                    try:
                        from procurement.services import sync_shortage_blocker_after_pr_change
                        sync_shortage_blocker_after_pr_change(
                            pr=pr, event_type="PO_CANCELLED", actor=request.user,
                        )
                    except Exception as _e:
                        logger.exception("Failed to sync SHORTAGE blocker on PO cancel for PR #%s: %s", pr.pk, _e)
            log_audit(
                actor=request.user, action="po_cancelled",
                entity="PurchaseOrder", object_id=str(po.pk),
                payload={
                    "reason": reason[:200],
                    "released_prs": released,
                },
            )
        messages.success(request, _("PO %(po)s cancelled. %(n)d PR(s) released.") % {
            "po": po.po_number, "n": released,
        })
        return redirect("purchase_order_list")

    return render(request, "procurement/po_cancel.html", {"po": po, "min_chars": 15})


@login_required
@role_required(User.Role.PROCUREMENT, User.Role.MANAGER, User.Role.SUPER_ADMIN)
def purchase_order_reorder(request, pk):
    from procurement.services import PurchaseOrderService
    source_po = get_object_or_404(PurchaseOrder, pk=pk)
    if request.method != "POST":
        messages.error(request, _("Use the Reorder button to reorder this PO."))
        return redirect("purchase_order_detail", pk=pk)
    try:
        new_po = PurchaseOrderService.reorder(source_po=source_po, created_by=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("purchase_order_detail", pk=pk)
    messages.success(
        request,
        _("Reorder created. New PO %(po)s is in Draft — review line items and send.") % {"po": new_po.po_number},
    )
    return redirect("purchase_order_detail", pk=new_po.pk)


@login_required
@role_required(User.Role.MANAGER, User.Role.PROCUREMENT, User.Role.SUPER_ADMIN)
def supplier_analytics(request):
    """Phase 2: supplier performance dashboard.

    Metrics per supplier over the last N days (default 90):
    - PO count
    - Total spend (sum of received_qty * actual_unit_price)
    - On-time delivery rate (% of POs fully received within expected window)
    - Average cycle time (days from PO creation to full receipt)

    Sorted by total spend DESC.
    """
    from datetime import timedelta
    from django.db.models import Sum, F, Avg, Count, Q

    days_options = [7, 30, 90, 365]
    try:
        days = int(request.GET.get("days", 90))
    except (TypeError, ValueError):
        days = 90
    if days not in days_options:
        days = 90
    cutoff = timezone.now() - timedelta(days=days)

    suppliers_qs = (
        Supplier.objects
        .annotate(
            po_count=Count(
                "purchase_orders",
                filter=Q(purchase_orders__created_at__gte=cutoff),
            ),
            total_spend=Sum(
                F("purchase_orders__items__received_qty") * F("purchase_orders__items__actual_unit_price"),
                filter=Q(
                    purchase_orders__created_at__gte=cutoff,
                    purchase_orders__items__received_qty__gt=0,
                ),
            ),
            avg_cycle=Avg(
                F("purchase_orders__received_at") - F("purchase_orders__created_at"),
                filter=Q(
                    purchase_orders__created_at__gte=cutoff,
                    purchase_orders__received_at__isnull=False,
                ),
            ),
        )
        .filter(po_count__gt=0)
        .order_by("-total_spend")
    )

    rows = []
    for s in suppliers_qs:
        pos = s.purchase_orders.filter(
            created_at__gte=cutoff,
            received_at__isnull=False,
        )
        total_pos = pos.count()
        on_time = 0
        for po in pos:
            deadline = po.expected_delivery if po.expected_delivery else (po.created_at.date() + timedelta(days=14))
            if po.received_at and po.received_at.date() <= deadline:
                on_time += 1
        on_time_rate = (on_time / total_pos * 100) if total_pos > 0 else 0.0
        cycle_days = s.avg_cycle.total_seconds() / 86400 if s.avg_cycle else 0.0
        rows.append({
            "supplier": s,
            "po_count": s.po_count,
            "total_spend": s.total_spend or Decimal("0"),
            "on_time_rate": on_time_rate,
            "avg_cycle_days": cycle_days,
        })

    totals = {
        "suppliers": len(rows),
        "pos": sum(r["po_count"] for r in rows),
        "spend": sum(r["total_spend"] for r in rows),
        "on_time": sum(r["on_time_rate"] for r in rows) / len(rows) if rows else 0.0,
    }

    return render(request, "procurement/supplier_analytics.html", {
        "rows": rows,
        "days": days,
        "days_options": days_options,
        "totals": totals,
    })
