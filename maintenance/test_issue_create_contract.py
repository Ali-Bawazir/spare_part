"""The issue form's submit contract.

The form is submitted with fetch(), so the answer has to say whether the
issue was saved. It used to redirect on every answer — and the request
URL contains "/issues/", so the page treated a rejected issue exactly
like a saved one: the operator was sent to the issue list, the issue did
not exist, and they re-reported it.

These tests pin the contract down: JSON out, `ok` true only when the
issue exists, and the field errors when it does not.
"""
from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from maintenance.forms import IssueReportForm
from maintenance.models import MaintenanceIssue, Machine

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class IssueCreateContractTests(TestCase):
    def setUp(self):
        self.operator = User.objects.create_user(
            username="op_contract", password="pass1234", role=User.Role.OPERATOR,
        )
        self.machine = Machine.objects.create(
            name="Contract Press", qr_code="CP-1", asset_level=3, is_active=True,
        )

    def _post(self, data=None):
        payload = {
            "machine": self.machine.pk,
            "issue_type": "",
            "failure_mode": "",
            "description": "Bearing noise on the spindle",
            "operator_name": "",
        }
        payload.update(data or {})
        return self.client.post(
            reverse("issue_create"), payload, **AJAX,
        )

    def test_a_valid_issue_answers_ok_and_is_created(self):
        self.client.force_login(self.operator)
        response = self._post()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertIn("redirect_url", data)
        self.assertEqual(MaintenanceIssue.objects.count(), 1)
        self.assertEqual(
            MaintenanceIssue.objects.get().machine_id, self.machine.pk,
        )

    def test_an_invalid_issue_answers_with_the_errors_and_creates_nothing(self):
        """The case that used to be silent: no machine → no issue, but the
        operator was told it was saved."""
        self.client.force_login(self.operator)
        response = self._post({"machine": ""})
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertIn("machine", data["errors"])
        self.assertEqual(
            MaintenanceIssue.objects.count(), 0,
            "a rejected issue must not be created",
        )

    def test_a_plain_form_post_keeps_the_old_behaviour(self):
        """Without JavaScript the form posts normally: a redirect on
        success, and the form re-rendered with its errors."""
        self.client.force_login(self.operator)
        response = self.client.post(reverse("issue_create"), {
            "machine": self.machine.pk,
            "description": "A plain post",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(MaintenanceIssue.objects.count(), 1)

    def test_a_plain_form_post_with_errors_re_renders_the_form(self):
        self.client.force_login(self.operator)
        response = self.client.post(reverse("issue_create"), {
            "machine": "",
            "description": "No machine",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "issue-form")
        self.assertEqual(MaintenanceIssue.objects.count(), 0)

    def test_the_emergency_flag_reaches_the_server(self):
        """The operator ticks "Mark as emergency" — the server has to hear it.

        The page used to build its payload from a hand-written list of
        field names that did not include is_emergency, so the emergency was
        dropped: no critical priority, no manager paged.
        """
        self.client.force_login(self.operator)
        response = self._post({"is_emergency": "on"})
        self.assertEqual(response.status_code, 200)
        issue = MaintenanceIssue.objects.get()
        self.assertTrue(issue.is_emergency)
        self.assertEqual(issue.priority, MaintenanceIssue.Priority.CRITICAL)

    def test_a_normal_issue_is_not_an_emergency(self):
        self.client.force_login(self.operator)
        self._post()
        issue = MaintenanceIssue.objects.get()
        self.assertFalse(issue.is_emergency)

    def test_the_form_still_asks_for_a_machine(self):
        """The machine is the field the whole flow depends on."""
        form = IssueReportForm()
        self.assertTrue(form.fields["machine"].required)
