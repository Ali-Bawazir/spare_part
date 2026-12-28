
from django import template
from django.utils.safestring import mark_safe
from django.utils.translation import gettext

from accounts.utils import role_display_name

from maintenance.models import Attachment

register = template.Library()

WO_STATUS_BADGE = {
    "assigned": "mms-badge mms-badge--info",
    "in_progress": "mms-badge mms-badge--primary",
    "pending_review": "mms-badge mms-badge--accent",
    "closed": "mms-badge mms-badge--success",
    "cancelled": "mms-badge mms-badge--muted",
    "paused": "mms-badge mms-badge--warning",
    "pending_parts": "mms-badge mms-badge--warning",
    "waiting_vendor": "mms-badge mms-badge--warning",
    "active": "mms-badge mms-badge--info",
}


@register.filter
def wo_status_badge_class(value):
    return WO_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


@register.filter
def dict_get(d, key):
    """Get a value from a dict by key, returning None if missing or non-dict."""
    if isinstance(d, dict):
        return d.get(key)
    return None


ISSUE_STATUS_BADGE = {
    "new": "mms-badge mms-badge--accent",
    "validated": "mms-badge mms-badge--info",
    "converted": "mms-badge mms-badge--success",
}


@register.filter
def issue_status_badge_class(value):
    return ISSUE_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


PRIORITY_BADGE = {
    "critical": "mms-badge mms-badge--danger",
    "high": "mms-badge mms-badge--warning",
    "medium": "mms-badge mms-badge--info",
    "low": "mms-badge mms-badge--muted",
}


@register.filter
def priority_badge_class(value):
    return PRIORITY_BADGE.get(value, "mms-badge mms-badge--muted")


PART_STATUS_BADGE = {
    "pending": "mms-badge mms-badge--warning",
    "approved": "mms-badge mms-badge--success",
    "allocated": "mms-badge mms-badge--info",
    "issued": "mms-badge mms-badge--primary",
    "rejected": "mms-badge mms-badge--muted",
    # A manager withdrew a line they had already approved. Muted like a
    # rejection, but the wording on the badge differs (see get_status_display).
    "cancelled": "mms-badge mms-badge--muted",
}


@register.filter
def part_status_badge_class(value):
    return PART_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


ERR_STATUS_BADGE = {
    "pending": "mms-badge mms-badge--warning",
    "approved": "mms-badge mms-badge--success",
    "rejected": "mms-badge mms-badge--muted",
}


@register.filter
def err_status_badge_class(value):
    return ERR_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


ERO_STATUS_BADGE = {
    "draft": "mms-badge mms-badge--muted",
    "pending_vendor": "mms-badge mms-badge--warning",
    "sent_to_vendor": "mms-badge mms-badge--info",
    "returned": "mms-badge mms-badge--accent",
    "closed": "mms-badge mms-badge--success",
    "rejected": "mms-badge mms-badge--danger",
}


@register.filter
def ero_status_badge_class(value):
    return ERO_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


PR_STATUS_BADGE = {
    "pending": "mms-badge mms-badge--warning",
    "partially_converted": "mms-badge mms-badge--info",
    "converted_to_po": "mms-badge mms-badge--info",
    "partially_fulfilled": "mms-badge mms-badge--accent",
    "fulfilled": "mms-badge mms-badge--success",
    "cancelled": "mms-badge mms-badge--danger",
}


@register.filter
def pr_status_badge_class(value):
    return PR_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


@register.filter
def pr_number(request):
    """How a purchase request is named.

    The number is the name — PR-2026-0013 is what the procurement
    officer reads out over the phone. A request from before the numbers
    existed has only its id, and that is what is shown for it.
    """
    if request is None:
        return ""
    number = getattr(request, "number", "") or ""
    if number:
        return number
    return "PR #%s" % getattr(request, "pk", "")


# A request line's badge says how far the *line* has got. Committing a
# promise and receiving the goods are different things, and the badge
# tells which one has happened.
PR_LINE_STATUS_BADGE = {
    "pending": "mms-badge mms-badge--warning",
    "partially_ordered": "mms-badge mms-badge--info",
    "ordered": "mms-badge mms-badge--info",
    "partially_received": "mms-badge mms-badge--accent",
    "received": "mms-badge mms-badge--success",
    "cancelled": "mms-badge mms-badge--muted",
}


@register.filter
def pr_line_status_badge_class(value):
    return PR_LINE_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


PO_STATUS_BADGE = {
    "draft": "mms-badge mms-badge--muted",
    "sent": "mms-badge mms-badge--info",
    "partial": "mms-badge mms-badge--accent",
    "received": "mms-badge mms-badge--success",
    "closed_short": "mms-badge mms-badge--danger",
    "cancelled": "mms-badge mms-badge--danger",
}


@register.filter
def po_status_badge_class(value):
    return PO_STATUS_BADGE.get(value, "mms-badge mms-badge--muted")


@register.filter
def role_name(value):
    """Display a role code as its friendly name (e.g. 'procurement' -> 'Maintenance Supply Officer')."""
    return role_display_name(value)


@register.filter
def user_role(value):
    """Display the friendly role name for a User object (or its .role)."""
    if hasattr(value, "role"):
        return role_display_name(getattr(value, "role", "") or "")
    return role_display_name(value or "")


@register.simple_tag
def part_primary_image(part):
    """Return the primary image URL for a spare part, or None."""
    if not part or not part.pk:
        return None
    att = Attachment.objects.filter(
        entity_type='spare_part',
        entity_id=part.pk,
        is_primary=True
    ).first()
    if att:
        if att.thumbnail:
            return att.thumbnail.url
        return att.file.url
    return None


@register.simple_tag
def part_qr_url(part):
    """Public URL of a spare part's QR PNG (CDN in prod, local /media in dev).

    The QR file lives in the object store under
    ``<MEDIA_ROOT_PREFIX>/_qr/part/PART_<sku>.png``; the URL has to come
    from the storage backend. Templates used to hardcode
    ``/media/qr/parts/PART_<sku>.png``, which 404s in production because
    Django does not serve media there.
    """
    if not part or not getattr(part, "sku", None):
        return ""
    try:
        from inventory.qr_utils import get_part_qr_url

        return get_part_qr_url(part.sku)
    except Exception:
        return ""


@register.simple_tag
def supplier_qr_url(supplier):
    """Public URL of a supplier's QR PNG (CDN in prod, local /media in dev)."""
    if not supplier or not getattr(supplier, "code", None):
        return ""
    try:
        from inventory.qr_utils import get_supplier_qr_url

        return get_supplier_qr_url(supplier.code)
    except Exception:
        return ""


@register.filter
def get_item(dictionary, key):
    """Template filter: dict lookup with variable key."""
    if dictionary is None:
        return None
    try:
        return dictionary.get(key)
    except (AttributeError, TypeError):
        return None


@register.filter
def qty_no_zeros(value):
    """Render a Decimal (or numeric) as a clean string without
    trailing zeros: Decimal('2.000') -> '2', Decimal('1.500') -> '1.5'.
    Falls back to str() for non-Decimal inputs.
    """
    from decimal import Decimal
    if value is None or value == "":
        return ""
    if isinstance(value, Decimal):
        if value == 0:
            return "0"
        try:
            return format(value.normalize(), "f")
        except Exception:
            return str(value)
    return str(value)


@register.simple_tag
def i18n_json(*pairs, element_id="i18n-json"):
    """Render a JSON object containing translated strings for use by embedded JS.

    Usage:
        {% i18n_json "recording" "● recording" "uploading" "uploading…" ... %}
        {% i18n_json element_id="i18n-json-voice" "recording" "● recording" ... %}
    Renders:
        <script type="application/json" id="i18n-json">{"recording": "● recording", ...}</script>

    The script tag is hidden (no rendering effect) and is read by JS as:
        const T = JSON.parse(document.getElementById('i18n-json').textContent);

    A page that needs two bundles gives the second one its own id
    (element_id) — two elements with the same id are invalid, and
    getElementById then hands back whichever came first, so the second
    bundle was never read.
    """
    import json
    if len(pairs) % 2 != 0:
        raise template.TemplateSyntaxError(
            "i18n_json requires an even number of arguments (key, value pairs)."
        )
    data = {pairs[i]: gettext(pairs[i + 1]) for i in range(0, len(pairs), 2)}
    return mark_safe(
        f'<script type="application/json" id="{element_id}">'
        f'{json.dumps(data, ensure_ascii=False)}'
        f'</script>'
    )


# --- 12-hour Standard Time filters -----------------------------------------
#
# Project rule (per CONTEXT.md + team decision): render every datetime the
# user sees using 12-hour Standard Time with AM/PM (e.g. "Jul 21, 2026
# 7:45 PM"). Database values stay ISO; only display strings change.
#
# Use these filters everywhere instead of `|date:"Y-m-d H:i"` /
# `|date:"Y-m-d"` so the format stays consistent across the WO page,
# part-movement surfaces, dashboards, and procurement views.

# The three filters below convert to the site's timezone before
# formatting. A datetime straight out of the database is UTC-aware, and
# strftime() on it prints the UTC wall clock — three hours behind the
# plant clock, which is what the issue page was showing ("12:56 PM" when
# the wall clock said 3:56 PM). Django converts a datetime *variable* on
# its own, but never inside a filter, so the conversion has to be
# explicit here.

@register.filter
def mms_datetime(value):
    """Render `value` as 'M d, Y h:i A' (12-hour with AM/PM), e.g.
    'Jul 21, 2026 07:45 PM' in the site's timezone.
    Returns '—' for None / empty."""
    from mms.utils.time import format_datetime

    return format_datetime(value)


@register.filter
def mms_time(value):
    """Render `value` as 'h:i A' (12-hour with AM/PM), e.g. '07:45 PM',
    in the site's timezone."""
    from mms.utils.time import format_time

    return format_time(value)


@register.filter
def mms_date(value):
    """Render `value` as 'M d, Y' (e.g. 'Jul 21, 2026') in the site's
    timezone."""
    from mms.utils.time import format_date

    return format_date(value)
