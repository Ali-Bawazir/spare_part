"""Which asset an issue belongs to.

The issue form used to list every machine in the plant — including
retired ones, sub-assemblies and components — so an operator could pick a
component as the "machine" and the issue (and the work order made from
it) was attributed to the wrong node in every machine-level report. The
three ways into the form (a QR scan, ?machine= and ?component=) also
resolved differently: a QR of a component made the form unsatisfiable,
and a sub-assembly selected nothing at all.
"""
from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from maintenance.forms import IssueReportForm
from maintenance.models import Machine, MaintenanceIssue
from maintenance.views import _resolve_asset_target


class AssetTargetTests(TestCase):
    def setUp(self):
        self.area = Machine.objects.create(
            name="Area", qr_code="AR-1", asset_level=1, is_active=True,
        )
        self.line = Machine.objects.create(
            name="Line", qr_code="LN-1", asset_level=2, parent=self.area, is_active=True,
        )
        self.machine = Machine.objects.create(
            name="Press", qr_code="PR-1", asset_level=3, parent=self.line, is_active=True,
        )
        self.sub = Machine.objects.create(
            name="Spindle", qr_code="SP-1", asset_level=4, parent=self.machine, is_active=True,
        )
        self.component = Machine.objects.create(
            name="Bearing", qr_code="BR-1", asset_level=5, parent=self.sub, is_active=True,
        )
        self.retired = Machine.objects.create(
            name="Old Press", qr_code="PR-9", asset_level=3, parent=self.line, is_active=False,
        )

    def test_a_level3_machine_resolves_to_itself(self):
        machine, component = _resolve_asset_target(machine_id=self.machine.pk)
        self.assertEqual(machine.pk, self.machine.pk)
        self.assertIsNone(component)

    def test_a_component_resolves_to_its_machine(self):
        machine, component = _resolve_asset_target(component_id=self.component.pk)
        self.assertEqual(machine.pk, self.machine.pk)
        self.assertEqual(component.pk, self.component.pk)

    def test_a_subassembly_resolves_to_its_machine(self):
        machine, component = _resolve_asset_target(machine_id=self.sub.pk)
        self.assertEqual(machine.pk, self.machine.pk)
        self.assertIsNone(component)

    def test_a_qr_of_a_component_resolves_to_both(self):
        machine, component = _resolve_asset_target(qr_code="BR-1")
        self.assertEqual(machine.pk, self.machine.pk)
        self.assertEqual(component.pk, self.component.pk)

    def test_a_qr_of_a_machine_resolves_to_the_machine(self):
        machine, component = _resolve_asset_target(qr_code="PR-1")
        self.assertEqual(machine.pk, self.machine.pk)
        self.assertIsNone(component)

    def test_a_retired_machine_is_not_offered(self):
        machine, _component = _resolve_asset_target(machine_id=self.retired.pk)
        self.assertIsNone(machine)

    def test_the_form_only_offers_active_level3_machines(self):
        form = IssueReportForm()
        offered = set(form.fields["machine"].queryset.values_list("pk", flat=True))
        self.assertIn(self.machine.pk, offered)
        self.assertNotIn(self.sub.pk, offered)
        self.assertNotIn(self.component.pk, offered)
        self.assertNotIn(self.retired.pk, offered)


class IssueFormMachineChoiceTests(TestCase):
    """The form and the entry points agree on the machine."""

    def setUp(self):
        self.operator = User.objects.create_user(
            username="op_asset", password="pass1234", role=User.Role.OPERATOR,
        )
        self.line = Machine.objects.create(
            name="Line", qr_code="LN-2", asset_level=2, is_active=True,
        )
        self.machine = Machine.objects.create(
            name="Press", qr_code="PR-2", asset_level=3, parent=self.line, is_active=True,
        )
        self.sub = Machine.objects.create(
            name="Spindle", qr_code="SP-2", asset_level=4, parent=self.machine, is_active=True,
        )
        self.component = Machine.objects.create(
            name="Bearing", qr_code="BR-2", asset_level=5, parent=self.sub, is_active=True,
        )

    def test_the_form_prefills_the_machine_from_a_deep_link(self):
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("issue_create"), {"machine": str(self.machine.pk)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].initial.get("machine"), self.machine.pk)

    def test_a_component_deep_link_prefills_both(self):
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("issue_create"), {"component": str(self.component.pk)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].initial.get("machine"), self.machine.pk)
        self.assertEqual(response.context["form"].initial.get("component"), self.component.pk)

    def test_a_subassembly_deep_link_prefills_its_machine(self):
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("issue_create"), {"machine": str(self.sub.pk)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].initial.get("machine"), self.machine.pk)

    def test_an_issue_can_only_be_raised_against_a_level3_machine(self):
        """A component cannot be posted as the machine."""
        self.client.force_login(self.operator)
        response = self.client.post(reverse("issue_create"), {
            "machine": str(self.component.pk),
            "description": "Wrong level",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MaintenanceIssue.objects.exists())


class FailureCategoryTests(TestCase):
    """The failure category follows the machine, the mode follows the category.

    The category used to be read from the *instance* — on a fresh form the
    instance is unsaved, so the machine's own category was never
    preselected — and the mode list held every mode of every category, so
    an issue could be saved with a mode that belonged to a different
    category.
    """

    def setUp(self):
        from maintenance.models import FailureCategory, FailureMode

        self.category_a = FailureCategory.objects.create(
            code="TSTMECH", name="Mechanical", is_active=True,
        )
        self.category_b = FailureCategory.objects.create(
            code="TSTELEC", name="Electrical", is_active=True,
        )
        self.mode_a = FailureMode.objects.create(
            code="TSTMECH-BRG", name="Bearing failure",
            category=self.category_a, is_active=True,
        )
        self.mode_b = FailureMode.objects.create(
            code="TSTELEC-NS", name="No start",
            category=self.category_b, is_active=True,
        )
        self.machine = Machine.objects.create(
            name="Press", qr_code="PR-3", asset_level=3, is_active=True,
            failure_category=self.category_a,
        )
        self.operator = User.objects.create_user(
            username="op_fail", password="pass1234", role=User.Role.OPERATOR,
        )

    def test_the_machine_category_is_preselected(self):
        form = IssueReportForm(initial={"machine": self.machine.pk})
        self.assertEqual(form.fields["issue_type"].initial, self.category_a.pk)

    def test_the_mode_list_follows_the_machine_category(self):
        form = IssueReportForm(initial={"machine": self.machine.pk})
        offered = set(form.fields["failure_mode"].queryset.values_list("pk", flat=True))
        self.assertIn(self.mode_a.pk, offered)
        self.assertNotIn(self.mode_b.pk, offered)

    def test_a_mode_from_another_category_is_refused(self):
        form = IssueReportForm(data={
            "machine": self.machine.pk,
            "issue_type": self.category_b.pk,
            "failure_mode": self.mode_a.pk,
            "description": "Mixed up",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("failure_mode", form.errors)

    def test_a_mode_of_the_chosen_category_is_accepted(self):
        form = IssueReportForm(data={
            "machine": self.machine.pk,
            "issue_type": self.category_a.pk,
            "failure_mode": self.mode_a.pk,
            "description": "Bearing noise",
        })
        self.assertTrue(form.is_valid(), form.errors)
