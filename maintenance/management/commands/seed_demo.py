"""Load demo users, master data, and optional transactional sample data."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.staff_admin import assign_staff_model_permissions
from inventory.models import Inventory, ReusableToolInstance, SparePart
from maintenance.models import (
    ExternalRepairOrder,
    Machine,
    MaintenanceIssue,
    Notification,
    PMTemplate,
    PMSchedule,
    QuickMaintenanceLog,
    Site,
    WorkOrder,
)
from maintenance.services import transition_work_order, validate_issue
from procurement.models import PurchaseRequest, PurchaseRequestLine, Supplier


DEMO_ISSUE_PREFIX = "[MMS-DEMO]"


def _seed_transactional_demo(stdout, style) -> None:
    if MaintenanceIssue.objects.filter(description__startswith=DEMO_ISSUE_PREFIX).exists():
        stdout.write("Demo issues already exist (description starts with [MMS-DEMO]). Skipping transactional seed.")
        return

    User = get_user_model()
    operator = User.objects.filter(username="operator").first()
    manager = User.objects.filter(username="manager").first()
    technician = User.objects.filter(username="technician").first()
    if not all([operator, manager, technician]):
        stdout.write(style.WARNING("Need users operator, manager, technician. Run seed without --full first."))
        return

    m1 = Machine.objects.order_by("pk").first()
    m2 = Machine.objects.order_by("pk").last()
    if not m1:
        stdout.write(style.WARNING("No machines; skipping transactional seed."))
        return

    belt = SparePart.objects.filter(sku="BELT-100").first()
    grease = SparePart.objects.filter(sku="GREASE-5L").first()

    from maintenance.notifications import notify_emergency_work_order, notify_procurement_request, notify_wo_assigned

    with transaction.atomic():
        MaintenanceIssue.objects.create(
            machine=m1,
            reported_by=operator,
            description=f"{DEMO_ISSUE_PREFIX} Unusual vibration on main bearing (operator walk-by).",
            status=MaintenanceIssue.Status.NEW,
        )
        i_val = MaintenanceIssue.objects.create(
            machine=m2 or m1,
            reported_by=operator,
            description=f"{DEMO_ISSUE_PREFIX} Grease line seep at coupling guard.",
            status=MaintenanceIssue.Status.NEW,
        )
        validate_issue(i_val, actor=manager, priority=MaintenanceIssue.Priority.HIGH)

        wo = WorkOrder.objects.create(
            category=WorkOrder.Category.BREAKDOWN,
            issue=i_val,
            machine=i_val.machine,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
            operational_status=WorkOrder.OperationalStatus.PAUSED,
            created_by=manager,
            notes=f"{DEMO_ISSUE_PREFIX} Created from validated issue.",
        )
        i_val.status = MaintenanceIssue.Status.CONVERTED
        i_val.save(update_fields=["status"])
        transition_work_order(wo, WorkOrder.LifecycleStatus.ASSIGNED, actor=manager, note="Demo: created from issue")

        wo.assigned_technician = technician
        wo.save(update_fields=["assigned_technician", "updated_at"])
        transition_work_order(wo, WorkOrder.LifecycleStatus.ASSIGNED, actor=manager, note="Demo assign")
        notify_wo_assigned(wo)

        wo_em = WorkOrder.objects.create(
            category=WorkOrder.Category.EMERGENCY,
            is_emergency=True,
            machine=m1,
            lifecycle_status=WorkOrder.LifecycleStatus.ASSIGNED,
            operational_status=WorkOrder.OperationalStatus.PAUSED,
            created_by=manager,
            notes=f"{DEMO_ISSUE_PREFIX} Line stop — motor overtemp trip.",
        )
        transition_work_order(wo_em, WorkOrder.LifecycleStatus.ASSIGNED, actor=manager, note="Demo emergency WO")
        notify_emergency_work_order(wo_em)

        t0 = timezone.now() - timedelta(days=3)
        WorkOrder.objects.create(
            category=WorkOrder.Category.BREAKDOWN,
            machine=m2 or m1,
            lifecycle_status=WorkOrder.LifecycleStatus.CLOSED,
            operational_status=WorkOrder.OperationalStatus.PAUSED,
            created_by=manager,
            notes=f"{DEMO_ISSUE_PREFIX} Historical WO for KPIs / reports.",
            downtime_started_at=t0,
            downtime_ended_at=t0 + timedelta(hours=4),
        )

        if belt:
            pr = PurchaseRequest.objects.create(
                notes=f"{DEMO_ISSUE_PREFIX} Belt stock replenish.",
                status=PurchaseRequest.Status.PENDING,
                created_by=manager,
            )
            # A request is a document; the demand for a part is a line on it.
            PurchaseRequestLine.objects.create(
                purchase_request=pr,
                part=belt,
                work_order=wo,
                quantity=Decimal("2"),
            )
            notify_procurement_request(pr)

        pm_template, _ = PMTemplate.objects.get_or_create(
            code="PMT-MONTHLY-PRESS-01",
            defaults={
                "title": "Monthly press inspection",
                "description": "Monthly visual and lubrication inspection of the press line.",
                "priority": PMTemplate.Priority.MEDIUM,
                "estimated_duration_minutes": 30,
                "is_active": True,
            },
        )

        PMSchedule.objects.create(
            machine=m1,
            template=pm_template,
            frequency_type=PMSchedule.FrequencyType.MONTHLY,
            interval=1,
            start_date=timezone.now().date(),
            next_due_at=timezone.now() - timedelta(days=2),
            is_active=True,
            created_by=manager,
        )

        QuickMaintenanceLog.objects.create(
            machine=m1,
            author=technician,
            summary=f"{DEMO_ISSUE_PREFIX} Greased slides — 10 min.",
            details="No further issues observed.",
        )

        ExternalRepairOrder.objects.create(
            work_order=wo,
            title=f"{DEMO_ISSUE_PREFIX} Spindle encoder",
            description="Vendor calibration after crash; demo repair line.",
            vendor_name="Local Parts Co",
            estimated_cost=Decimal("450.00"),
            status=ExternalRepairOrder.Status.SENT_TO_VENDOR,
            created_by=manager,
            sent_at=timezone.now() - timedelta(days=1),
        )

        Notification.objects.create(
            recipient=manager,
            kind=Notification.Kind.ISSUE_NEW,
            title="(Demo) Sample unread notification",
            body="You can mark notifications read from the Notifications page.",
            link="",
        )

        if grease and grease.is_consumable:
            grease.quantity_on_hand = max(Decimal("0"), grease.quantity_on_hand - Decimal("1"))
            grease.save(update_fields=["quantity_on_hand"])
            site = Site.objects.filter(is_default=True).first() or Site.objects.first()
            if site is not None:
                inv = Inventory.objects.filter(part=grease, site=site).first()
                if inv is not None:
                    inv.quantity_available = max(
                        Decimal("0"), inv.quantity_available - Decimal("1")
                    )
                    inv.save(update_fields=["quantity_available", "updated_at"])

    stdout.write(style.SUCCESS("Transactional demo: issues, WOs (assigned + emergency + closed), PR, PM schedule, quick log, external repair, sample notification."))


class Command(BaseCommand):
    help = "Load demo users, machines, parts, tools, suppliers. Use --full for issues/WOs/PR/PM sample rows."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="demo123", help="Password for demo users (default: demo123 — used by all 8 demo users)")
        parser.add_argument(
            "--full",
            action="store_true",
            help="Also create demo issues, work orders, purchase request, PM schedule, quick log, repair order, notification.",
        )
        parser.add_argument(
            "--allow-in-production",
            action="store_true",
            help=(
                "Acknowledged that this command is being run against a production "
                "database. Refuses to run otherwise. Default password 'demo123' is "
                "intentionally weak; never use the default against prod."
            ),
        )

    def handle(self, *args, **options):
        from django.conf import settings

        if not settings.DEBUG and not options["allow_in_production"]:
            raise CommandError(
                "Refusing to seed demo data when DEBUG=False. "
                "Pass --allow-in-production if you really mean it."
            )

        pwd = options["password"]
        if pwd == "demo123" and not settings.DEBUG:
            raise CommandError(
                "Refusing to seed users with default password 'demo123' against "
                "a non-DEBUG database. Pass --password=<a strong one>."
            )
        User = get_user_model()

        roles = [
            ("operator", User.Role.OPERATOR),
            ("supervisor", User.Role.SUPERVISOR),
            ("technician", User.Role.TECHNICIAN),
            ("manager", User.Role.MANAGER),
            ("procurement", User.Role.PROCUREMENT),
        ]
        for username, role in roles:
            u, _created = User.objects.get_or_create(username=username, defaults={"email": f"{username}@local", "role": role})
            u.role = role
            u.is_staff = username in ("manager", "procurement")
            u.set_password(pwd)
            u.save()
            self.stdout.write(self.style.SUCCESS(f"User {username} / {pwd} ({role})"))

        assign_staff_model_permissions(User)

        site = Site.objects.filter(is_default=True).first() or Site.objects.first()

        if not Machine.objects.exists():
            Machine.objects.create(name="Line A — Press 1", qr_code="PRESS-01", location="Hall A", site=site)
            Machine.objects.create(name="Line B — Conveyor 2", qr_code="CONV-02", location="Hall B", site=site)
            self.stdout.write("Created demo machines (QR: PRESS-01, CONV-02).")

        def _ensure_stock(part, qty):
            """Give the part a site inventory row.

            Inventory is the per-site stock truth; SparePart.quantity_on_hand
            is only the denormalised cache the list pages read. A part with
            no Inventory row looks like it has no stock anywhere.
            """
            if site is None:
                return
            Inventory.objects.get_or_create(
                part=part,
                site=site,
                defaults={"quantity_available": qty},
            )

        def _make_part(sku, name, qty, min_stock=Decimal("2"), **kwargs):
            part, created = SparePart.objects.get_or_create(
                sku=sku,
                defaults={
                    "name": name,
                    "min_stock_level": min_stock,
                    "quantity_on_hand": qty,
                    **kwargs,
                },
            )
            if created:
                _ensure_stock(part, qty)
            return part

        if not SparePart.objects.exists():
            _make_part(
                "BELT-100",
                "Drive belt 100",
                Decimal("5"),
                min_stock=Decimal("2"),
                avg_cost=Decimal("120"),
                last_purchase_cost=Decimal("120"),
            )
            _make_part(
                "GREASE-5L",
                "Grease 5L",
                Decimal("10"),
                min_stock=Decimal("2"),
                is_consumable=True,
                item_type=SparePart.ItemType.CONSUMABLE,
                allow_operator_consumption=True,
                avg_cost=Decimal("35"),
                last_purchase_cost=Decimal("35"),
            )
            self.stdout.write("Created demo spare parts.")

        if options["full"]:
            _make_part(
                "FILTER-A1",
                "Air filter A1",
                Decimal("4"),
                min_stock=Decimal("5"),
                avg_cost=Decimal("45"),
                last_purchase_cost=Decimal("45"),
            )
            self.stdout.write("Added extra part FILTER-A1 (below min for low-stock demos).")

        # Reusable tools live in inventory now: a SparePart of item_type
        # reusable_tool is the catalogue entry, and each physical unit is a
        # ReusableToolInstance. The legacy maintenance.Tool model was
        # dropped in migration 0055.
        for sku, name in (("TORQUE-01", "Torque wrench 01"), ("MULTI-02", "Multimeter 02")):
            tool_part, _created = SparePart.objects.get_or_create(
                sku=sku,
                defaults={
                    "name": name,
                    "item_type": SparePart.ItemType.REUSABLE_TOOL,
                    "min_stock_level": Decimal("0"),
                },
            )
            if not tool_part.tool_instances.exists():
                ReusableToolInstance.objects.create(
                    part=tool_part,
                    tool_number=1,
                    status=ReusableToolInstance.Status.AVAILABLE,
                )
        self.stdout.write("Created demo reusable tools (TORQUE-01, MULTI-02).")

        if not Supplier.objects.exists():
            Supplier.objects.create(name="Local Parts Co", contact="555-0100")
            self.stdout.write("Created demo supplier.")

        if options["full"]:
            _seed_transactional_demo(self.stdout, self.style)

        self.stdout.write(
            self.style.SUCCESS(
                "Done. Staff users received Django model permissions so /admin/ lists apps. "
                "Super Admin: python manage.py create_mms_user NAME --role super_admin (or createsuperuser). "
                "Full sample data: python manage.py seed_demo --full"
            )
        )
