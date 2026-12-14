import hashlib
from datetime import datetime, time as dt_time, timedelta

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from accounts.capabilities import get_mms_capabilities
from accounts.models import User
from maintenance.models import (
    ExternalRepairOrder, MaintenanceIssue, Notification, PMSchedule, WorkOrder,
)
from inventory.models import PartShortageReport
from procurement.models import PurchaseOrder, PurchaseRequest


def mms_nav(request):
    caps = get_mms_capabilities(getattr(request, "user", None))
    perm = {f"perm_{k}": v for k, v in caps.items()}

    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {
            "current_url_name": "",
            "nav_issues_new": 0,
            "nav_wo_review": 0,
            "nav_pr_pending": 0,
            "nav_my_open_wo": 0,
            "nav_notif_unread": 0,
            "nav_ero_returned": 0,
            "nav_ero_draft": 0,
            "nav_po_open": 0,
            "nav_wo_overdue": 0,
            "nav_shortage_pending": 0,
            "nav_shortage_in_fulfillment": 0,
            "nav_shortage_blocked": 0,
            "nav_shortage_overdue": 0,
            "nav_my_issues_30d": 0,
            "nav_my_issues_unresolved": 0,
            "nav_legacy_count": 0,
            "nav_pm_overdue": 0,
            **perm,
        }

    u = request.user
    role = getattr(u, "role", "")

    # The badges are counted on every single page. They are cached per
    # user (never shared between users) for a short window: a badge that
    # is 30 seconds late is acceptable, one that is minutes late is not.
    # The key includes the user's role and capabilities, so a user whose
    # permissions change never reads another user's counts.
    cache_key = _nav_cache_key(u, caps)
    cached = cache.get(cache_key)
    if cached is not None:
        ctx = dict(cached)
        ctx.update(perm)
        ctx["current_url_name"] = getattr(request.resolver_match, "url_name", "") or ""
        return ctx

    ctx = {
        "current_url_name": getattr(request.resolver_match, "url_name", "") or "",
        "nav_issues_new": 0,
        "nav_wo_review": 0,
        "nav_pr_pending": 0,
        "nav_my_open_wo": 0,
        "nav_ero_returned": 0,
        "nav_ero_draft": 0,
        "nav_po_open": 0,
        "nav_wo_overdue": 0,
        "nav_shortage_pending": 0,
        "nav_shortage_in_fulfillment": 0,
        "nav_shortage_blocked": 0,
        "nav_shortage_overdue": 0,
        "nav_my_issues_30d": 0,
        "nav_my_issues_unresolved": 0,
        "nav_legacy_count": 0,
        "nav_notif_unread": Notification.objects.filter(recipient=u, read_at__isnull=True).count(),
        "nav_pm_overdue": PMSchedule.objects.filter(
            is_active=True,
            next_due_at__lt=timezone.now(),
        ).count(),
        **perm,
    }

    issue_staff = role in (User.Role.SUPERVISOR, User.Role.MANAGER, User.Role.SUPER_ADMIN) or u.is_superuser
    if issue_staff:
        ctx["nav_issues_new"] = MaintenanceIssue.objects.filter(status=MaintenanceIssue.Status.NEW).count()

    if caps.get("close_or_review_wo") or caps.get("repair_officer"):
        ctx["nav_ero_returned"] = ExternalRepairOrder.objects.filter(
            status=ExternalRepairOrder.Status.RETURNED
        ).count()
    if caps.get("close_or_review_wo"):
        ctx["nav_wo_review"] = WorkOrder.objects.filter(lifecycle_status=WorkOrder.LifecycleStatus.PENDING_REVIEW).count()
        seven_days_ago = timezone.now() - timedelta(days=7)
        ctx["nav_wo_overdue"] = WorkOrder.objects.filter(
            created_at__lt=seven_days_ago,
        ).exclude(
            lifecycle_status=WorkOrder.LifecycleStatus.CLOSED,
        ).count()

    if caps.get("view_procurement_requests"):
        ctx["nav_pr_pending"] = PurchaseRequest.objects.filter(status=PurchaseRequest.Status.PENDING).count()
        ctx["nav_ero_draft"] = ExternalRepairOrder.objects.filter(
            status=ExternalRepairOrder.Status.DRAFT
        ).count()

    if caps.get("view_purchase_orders"):
        ctx["nav_po_open"] = PurchaseOrder.objects.filter(
            status__in=[
                PurchaseOrder.Status.DRAFT,
                PurchaseOrder.Status.SENT,
                PurchaseOrder.Status.PARTIAL_RECEIVED,
            ]
        ).count()

    if role == User.Role.TECHNICIAN:
        ctx["nav_my_open_wo"] = WorkOrder.objects.filter(assigned_technician=u).exclude(
            lifecycle_status=WorkOrder.LifecycleStatus.CLOSED
        ).count()

    # Phase 6: per-user reporting counters. Operators and technicians can
    # both report issues from the field — surface a 30-day and unresolved
    # count as nav badges so they can see "how many have I reported?".
    # "Unresolved" here = not yet converted to a work order (still NEW or
    # VALIDATED awaiting conversion).
    if role in (User.Role.OPERATOR, User.Role.TECHNICIAN):
        my_issues_qs = MaintenanceIssue.objects.filter(reported_by=u)
        ctx["nav_my_issues_30d"] = my_issues_qs.filter(
            created_at__gte=timezone.now() - timedelta(days=30),
        ).count()
        ctx["nav_my_issues_unresolved"] = my_issues_qs.exclude(
            status=MaintenanceIssue.Status.CONVERTED,
        ).count()

    # v4.8 shortage counters (for users who can decide shortage reports)
    if caps.get("decide_part_shortage_report") or caps.get("close_or_review_wo"):
        from datetime import timedelta as _td
        ctx["nav_shortage_pending"] = PartShortageReport.objects.filter(
            status=PartShortageReport.Status.PENDING_REVIEW,
        ).count()
        ctx["nav_shortage_in_fulfillment"] = PartShortageReport.objects.filter(
            status=PartShortageReport.Status.IN_FULFILLMENT,
        ).count()
        ctx["nav_shortage_blocked"] = PartShortageReport.objects.filter(
            status=PartShortageReport.Status.BLOCKED,
        ).count()
        # Overdue = IN_FULFILLMENT for more than 7 days (Sprint 4 will refine)
        seven_days_ago = timezone.now() - _td(days=7)
        ctx["nav_shortage_overdue"] = PartShortageReport.objects.filter(
            status=PartShortageReport.Status.IN_FULFILLMENT,
            reviewed_at__lt=seven_days_ago,
        ).count()

    # Legacy-state reconciliation counter for managers.
    if role in (User.Role.MANAGER, User.Role.SUPER_ADMIN):
        ctx["nav_legacy_count"] = WorkOrder.objects.filter(blocker_system_version=0).count()

    # Phase 8 PM workflow nav badges
    from maintenance.models import PMExecution
    today = timezone.now().date()
    if role in (User.Role.MANAGER, User.Role.SUPER_ADMIN):
        ctx["nav_pm_reviews_pending"] = PMExecution.objects.filter(
            status=PMExecution.Status.SUBMITTED,
            work_order__lifecycle_status="pending_review",
        ).count()
    if role in (User.Role.TECHNICIAN, User.Role.SUPERVISOR, User.Role.SUPER_ADMIN):
        # Sargable date range instead of scheduled_due_at__date=today:
        # the __date lookup cannot use an index and scans the table.
        day_start = timezone.make_aware(datetime.combine(today, dt_time.min))
        day_end = day_start + timedelta(days=1)
        ctx["nav_pm_today_count"] = PMExecution.objects.filter(
            scheduled_due_at__gte=day_start,
            scheduled_due_at__lt=day_end,
            pm_schedule__is_active=True,
        ).filter(
            Q(assigned_technician=u) | Q(assigned_technician__isnull=True)
        ).exclude(status=PMExecution.Status.APPROVED).count()

    cache.set(cache_key, {k: v for k, v in ctx.items() if k != "current_url_name"}, 30)
    return ctx


def _nav_cache_key(user, caps) -> str:
    """Cache key for a user's navigation badges.

    Includes the user id (so no user ever reads another user's counts),
    the role, a digest of the capabilities (so a permission change
    invalidates the entry immediately) and the badge version (bumped by
    every write to a model the badges read, so a badge is never stale
    after the thing it counts changed).
    """
    from maintenance.signals import NAV_BADGE_VERSION_KEY

    digest = hashlib.sha1(
        "|".join(f"{k}={v}" for k, v in sorted(caps.items())).encode("utf-8")
    ).hexdigest()[:12]
    version = cache.get(NAV_BADGE_VERSION_KEY, 1)
    return (
        f"mms.nav.badges.v{version}.{user.pk}."
        f"{getattr(user, 'role', '')}.{digest}"
    )


def company_logo(request):
    """The company's mark, for the sidebar, the login page and the favicon.

    The uploaded one wins; the one that came with the project is the
    fallback. It is asked for once per request and answered from the
    storage, not from a database query: the mark is read from the
    object store or from the project files.
    """
    from mms.company import company_name, company_tagline, logo, logo_url

    mark = logo("mark")
    return {
        "company_logo_url": mark.url,
        "company_wordmark_url": logo_url("wordmark"),
        "company_lockup_url": logo_url("lockup"),
        "company_name": company_name(),
        "company_tagline": company_tagline(),
    }
