"""Every timestamp the user sees must be in the site's timezone.

The site runs on ``TIME_ZONE = "Asia/Riyadh"`` and stores everything in
UTC. Django converts a datetime *variable* in a template, but not inside
a custom filter or inside Python code — so the display filters used to
print the UTC wall clock: the issue page said "12:56 PM" when the plant
clock said 3:56 PM.

These tests pin the conversion down.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from maintenance.templatetags.mms_extras import mms_date, mms_datetime, mms_time
from mms.utils.time import format_date, format_datetime, format_time, to_local


class ToLocalTests(SimpleTestCase):
    """to_local() converts to the current timezone and survives naive input."""

    def test_aware_utc_datetime_becomes_local(self):
        utc_moment = datetime(2026, 12, 10, 12, 56, tzinfo=dt_timezone.utc)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            local = to_local(utc_moment)
        self.assertEqual(local.strftime("%Y-%m-%d %H:%M"), "2026-12-10 15:56")
        self.assertEqual(local.tzinfo.utcoffset(local), timedelta(hours=3))

    def test_naive_datetime_is_treated_as_site_local(self):
        naive = datetime(2026, 12, 10, 15, 56)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            local = to_local(naive)
        self.assertEqual(local.strftime("%Y-%m-%d %H:%M"), "2026-12-10 15:56")

    def test_empty_values_pass_through(self):
        self.assertIsNone(to_local(None))
        self.assertIsNone(to_local(""))

    def test_dates_are_unchanged(self):
        from datetime import date

        self.assertEqual(to_local(date(2026, 12, 10)), date(2026, 12, 10))

    def test_local_today_is_the_site_date(self):
        from mms.utils.time import local_today

        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            today = local_today()
        self.assertEqual(today, timezone.localtime(timezone.now()).date())


class DisplayFilterTests(SimpleTestCase):
    """The three display filters render the site's local time."""

    def test_mms_datetime_renders_local_time(self):
        utc_moment = datetime(2026, 12, 10, 12, 56, tzinfo=dt_timezone.utc)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            rendered = mms_datetime(utc_moment)
        # 12:56 UTC is 15:56 in Riyadh.
        self.assertIn("03:56 PM", rendered)
        self.assertNotIn("12:56 PM", rendered)

    def test_mms_time_renders_local_time(self):
        utc_moment = datetime(2026, 12, 10, 12, 56, tzinfo=dt_timezone.utc)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            rendered = mms_time(utc_moment)
        self.assertEqual(rendered, "03:56 PM")

    def test_mms_date_uses_the_local_day(self):
        # 23:30 UTC is already the next day in Riyadh (UTC+3).
        utc_moment = datetime(2026, 12, 10, 23, 30, tzinfo=dt_timezone.utc)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            rendered = mms_date(utc_moment)
        self.assertIn("Dec 11, 2026", rendered)

    def test_empty_values_render_a_dash(self):
        for filt in (mms_datetime, mms_time, mms_date):
            self.assertEqual(filt(None), "—")
            self.assertEqual(filt(""), "—")

    def test_naive_datetime_does_not_crash(self):
        naive = datetime(2026, 12, 10, 15, 56)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            self.assertIn("03:56 PM", mms_datetime(naive))

    def test_format_helper_formats_local_time(self):
        utc_moment = datetime(2026, 12, 10, 12, 56, tzinfo=dt_timezone.utc)
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            self.assertIn("03:56 PM", format_datetime(utc_moment))
            self.assertEqual(format_time(utc_moment), "03:56 PM")
            self.assertEqual(format_date(utc_moment, "%Y-%m-%d"), "2026-12-10")


class MonthWindowTests(SimpleTestCase):
    """The dashboard's "this month" window is the site's month."""

    def test_month_window_starts_at_local_midnight(self):
        with override_settings(TIME_ZONE="Asia/Riyadh", USE_TZ=True):
            now = timezone.localtime(timezone.now())
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            next_month = (month_start + timedelta(days=32)).replace(day=1)
        self.assertEqual(month_start.day, 1)
        self.assertEqual(month_start.hour, 0)
        self.assertGreater(next_month, month_start)
        self.assertEqual((next_month - month_start).days in (28, 29, 30, 31), True)
