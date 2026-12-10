"""Lightweight health endpoint for compose healthcheck and uptime monitors.

Returns:
    200 {"status": "ok", "db": "ok"}     — DB reachable.
    503 {"status": "degraded", "db": "error"}  — DB unreachable.

No auth, no CSRF, no per-request DB-side caching. Designed to be hit often
(by container orchestrators and external uptime probes).

The full exception text is logged server-side but NOT returned to anonymous
clients, to avoid leaking internal connection details (host, port, password
error messages, etc.) to the public internet.
"""
from __future__ import annotations

import logging

from django.db import connection
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

log = logging.getLogger(__name__)


def _local_clock() -> dict:
    """The current time, in UTC and in the site's timezone."""
    from django.utils import timezone

    from maintenance.templatetags.mms_extras import mms_datetime

    now = timezone.now()
    try:
        rendered = mms_datetime(now)
    except Exception:  # noqa: BLE001 — the health endpoint must not fail
        rendered = ""
    return {
        "utc": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "site": rendered,
        "timezone": str(timezone.get_current_timezone()),
    }


@csrf_exempt
@require_GET
def health(_request):
    """Return 200 if the app is up and the DB is reachable, 503 otherwise."""
    db_status = "ok"
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception as exc:  # noqa: BLE001 — health endpoint must catch all
        db_status = "error"
        log.warning("health: DB check failed: %s: %s", type(exc).__name__, exc)

    payload = {
        "status": "ok" if db_status == "ok" else "degraded",
        "db": db_status,
        # The plant's clock. Operations reads this to confirm at a glance
        # that the app is on the site's timezone and not on UTC — the
        # display filters were once three hours behind because a custom
        # filter bypassed Django's timezone conversion.
        "time": _local_clock(),
    }

    http_status = 200 if db_status == "ok" else 503
    return JsonResponse(payload, status=http_status)
