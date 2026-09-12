"""
Technician issue reporting + operator_name field.

Covers:
- Technicians can create issues (role_required no longer blocks them).
- operator_name is REQUIRED for technician-reported issues and saved.
- OPERATOR-reported issues keep operator_name optional (empty string).
- Technicians can view the issue list and detail.
"""
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from maintenance.models import Machine, MaintenanceIssue


def _make_user(username, role):
    return User.objects.create_user(username=username, role=role, password="pw")


class TechnicianIssueReportingTests(TestCase):
    def setUp(self):
        self.tech = _make_user("tech1", User.Role.TECHNICIAN)
        self.op = _make_user("op1", User.Role.OPERATOR)
        self.machine = Machine.objects.create(
            name="Test Machine",
            asset_level=3,
            asset_code="T-IR-1",
            qr_code="qr-tir-1",
        )
        self.client.force_login(self.tech)

    def _post_create(self, data):
        payload = {
            "machine": self.machine.pk,
            "component": "",
            "issue_type": "",
            "failure_mode": "",
            "description": "fault on line",
        }
        payload.update(data)
        return self.client.post(reverse("issue_create"), payload)

    def test_technician_can_create_issue_with_operator_name(self):
        resp = self._post_create({"operator_name": "Ahmed Hassan"})
        self.assertEqual(resp.status_code, 302)
        issue = MaintenanceIssue.objects.get(reported_by=self.tech)
        self.assertEqual(issue.operator_name, "Ahmed Hassan")

    def test_technician_requires_operator_name(self):
        resp = self._post_create({"operator_name": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["form"].errors.get("operator_name"))
        self.assertFalse(MaintenanceIssue.objects.filter(reported_by=self.tech).exists())

    def test_operator_reports_without_operator_name(self):
        self.client.force_login(self.op)
        resp = self._post_create({"operator_name": ""})
        self.assertEqual(resp.status_code, 302)
        issue = MaintenanceIssue.objects.get(reported_by=self.op)
        self.assertEqual(issue.operator_name, "")

    def test_technician_sees_issue_list_and_detail(self):
        issue = MaintenanceIssue.objects.create(
            description="x",
            machine=self.machine,
            reported_by=self.tech,
            operator_name="Ali",
        )
        r = self.client.get(reverse("issue_list"))
        self.assertEqual(r.status_code, 200)
        detail = self.client.get(reverse("issue_detail", args=[issue.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Ali")