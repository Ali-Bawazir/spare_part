"""The issue report: one report, one record, and nothing lost on the way.

What was wrong:

1. The issue was committed first and its photos afterwards. A storage
   failure answered 500 and left the issue behind — the operator retried
   and reported the same thing twice.

2. The ten-files-per-record limit was enforced on the other upload paths
   but not here.

3. An issue without a priority is invisible to the counters that look
   for stale work, and the counters compared the priority in upper case
   against the lower case that is stored, so they never matched at all.
"""
from __future__ import annotations

import io
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from maintenance.models import (
    Attachment,
    FailureCategory,
    FailureMode,
    MaintenanceIssue,
    Machine,
)
from maintenance.views import MAX_ATTACHMENTS_PER_ENTITY


PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05"
    b"\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def a_png(name="shot.png"):
    return SimpleUploadedFile(name, PNG, content_type="image/png")


class IssueIntegrityTests(TestCase):
    def setUp(self):
        self.operator = User.objects.create_user(
            username="op_int", password="pass1234", role=User.Role.OPERATOR,
        )
        self.category = FailureCategory.objects.create(
            code="INT", name="Integrity", is_active=True,
        )
        self.mode = FailureMode.objects.create(
            code="INT-1", name="Broken", category=self.category, is_active=True,
        )
        self.machine = Machine.objects.create(
            name="Line 1", qr_code="LINE-1", asset_level=3, is_active=True,
        )
        self.client.force_login(self.operator)

    def _post(self, **extra):
        payload = {
            "machine": self.machine.pk,
            "issue_type": self.category.pk,
            "failure_mode": self.mode.pk,
            "description": "Something is wrong",
        }
        payload.update(extra)
        return self.client.post(reverse("issue_create"), payload)

    def test_a_plain_issue_gets_a_priority(self):
        response = self._post()
        self.assertEqual(response.status_code, 302)
        issue = MaintenanceIssue.objects.get()
        self.assertEqual(issue.priority, MaintenanceIssue.Priority.MEDIUM)

    def test_an_emergency_issue_is_critical(self):
        response = self._post(is_emergency="on")
        self.assertEqual(response.status_code, 302)
        issue = MaintenanceIssue.objects.get()
        self.assertEqual(issue.priority, MaintenanceIssue.Priority.CRITICAL)

    def test_a_photo_that_fails_to_save_does_not_lose_the_issue(self):
        """The report is the point; a photo that cannot be stored is a warning."""
        real_create = Attachment.objects.create
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("storage is not reachable")
            return real_create(*args, **kwargs)

        with mock.patch.object(
            Attachment.objects, "create", side_effect=flaky,
        ):
            response = self._post(issue_photos=[a_png("a.png"), a_png("b.png"), a_png("c.png")])

        self.assertEqual(response.status_code, 302)
        issue = MaintenanceIssue.objects.get()
        self.assertTrue(issue.pk)
        # The photos that could be saved are still there.
        self.assertEqual(
            Attachment.objects.filter(
                entity_type="maintenance_issue", entity_id=issue.pk,
            ).count(),
            2,
        )

    def test_at_most_ten_photos_are_attached(self):
        photos = [a_png(f"{i}.png") for i in range(MAX_ATTACHMENTS_PER_ENTITY + 4)]
        response = self._post(issue_photos=photos)
        self.assertEqual(response.status_code, 302)
        issue = MaintenanceIssue.objects.get()
        self.assertEqual(
            Attachment.objects.filter(
                entity_type="maintenance_issue", entity_id=issue.pk,
            ).count(),
            MAX_ATTACHMENTS_PER_ENTITY,
        )

    def test_the_stale_counter_sees_a_lower_case_priority(self):
        """The counters read the priority in upper case; the rows hold it
        in lower case, so no issue was ever counted as stale."""
        from django.utils import timezone

        issue = MaintenanceIssue.objects.create(
            machine=self.machine,
            reported_by=self.operator,
            description="Waiting",
            priority=MaintenanceIssue.Priority.MEDIUM,
        )
        # created_at is stamped by the database, so it is moved afterwards.
        MaintenanceIssue.objects.filter(pk=issue.pk).update(
            created_at=timezone.now() - timezone.timedelta(days=3),
        )
        manager = User.objects.create_user(
            username="mgr_int", password="pass1234", role=User.Role.MANAGER,
        )
        self.client.force_login(manager)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        stale = response.context.get("stale_issues_by_priority") or {}
        self.assertGreaterEqual(
            stale.get("medium", 0), 1,
            "the medium issue must be counted as stale",
        )
        self.assertTrue(issue.pk)
