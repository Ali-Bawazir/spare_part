"""Tests for the ``check_storage`` management command.

The command is the smallest possible proof that the app can write to its
media store — it exists because a revoked access key made every upload
fail with a 500 and nothing in the application said why.
"""
from __future__ import annotations

import tempfile
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings


class CheckStorageTests(SimpleTestCase):
    def test_round_trip_succeeds_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                out = StringIO()
                call_command("check_storage", stdout=out)
                output = out.getvalue()

        self.assertIn("write/read      : OK", output)
        self.assertIn("delete          : OK", output)
        self.assertIn("storage self-check passed", output)

        # Nothing is left behind.
        import os

        leftovers = []
        for root, _dirs, files in os.walk(media_root):
            leftovers.extend(files)
        self.assertEqual(leftovers, [])

    def test_reports_the_site_time(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                out = StringIO()
                call_command("check_storage", stdout=out)
                output = out.getvalue()
        self.assertIn("site time", output)
