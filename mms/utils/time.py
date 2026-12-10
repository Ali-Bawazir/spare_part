"""Timezone helpers for everything the user sees.

The application stores every timestamp in UTC (``USE_TZ = True``) and the
site lives in one timezone (``settings.TIME_ZONE = "Asia/Riyadh"``).

Django's template engine converts a datetime *variable* to the current
timezone on its own, but that conversion does not happen inside a custom
filter or inside Python code — a datetime that reaches ``strftime()``
directly is printed in UTC. That is three hours behind the plant clock,
and it is how the issue page ended up saying "12:56 PM" when the wall
clock said 3:56 PM.

Everything that formats a timestamp for a human goes through
``to_local()`` first.
"""
from __future__ import annotations

from datetime import date, datetime

from django.utils import timezone


def to_local(value):
    """Return a datetime in the site's timezone.

    * ``None`` / empty stays ``None``.
    * A naive datetime is assumed to be in the current timezone and is
      made aware (it may come from a legacy row or from a caller that
      forgot ``timezone.now()``).
    * An aware datetime is converted to the current timezone.

    ``date`` values are returned unchanged — they carry no time of day.
    """
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        return timezone.localtime(value)
    return value


def local_now() -> datetime:
    """The current moment in the site's timezone."""
    return timezone.localtime(timezone.now())


def local_today() -> date:
    """Today's date in the site's timezone."""
    return timezone.localdate()


def format_datetime(value, fmt: str = "%b %d, %Y %I:%M %p") -> str:
    """Format a datetime in the site's timezone, e.g. 'Jul 21, 2026 07:45 PM'."""
    local = to_local(value)
    if local is None:
        return "—"
    if isinstance(local, (datetime, date)):
        return local.strftime(fmt)
    return str(local)


def format_time(value, fmt: str = "%I:%M %p") -> str:
    """Format the time of day in the site's timezone, e.g. '07:45 PM'."""
    return format_datetime(value, fmt)


def format_date(value, fmt: str = "%b %d, %Y") -> str:
    """Format a date in the site's timezone, e.g. 'Jul 21, 2026'."""
    return format_datetime(value, fmt)
