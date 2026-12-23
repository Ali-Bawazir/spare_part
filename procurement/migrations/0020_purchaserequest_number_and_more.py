"""Give purchase requests a number of their own, and let a manager claim one.

A request used to be identified only by its row id (#12), which was fine
when a request was always about one part. It is also the kind of number a
procurement officer writes on a piece of paper, so it is worth having
before a request can hold several lines.

The backfill gives every existing request a number in id order, so the
sequence reads the same as the order the requests were created in. No
other field is touched: the part, quantity, work order, status and every
allocation stay exactly as they were.

`quantity_manually_edited` records that a manager has changed a
request's quantity by hand. From then on the shortage flow leaves that
request alone — it is no longer the shortage's to manage, and a later
shortage decision must not silently overwrite what the manager decided.
"""
from django.db import migrations, models


def backfill_numbers(apps, schema_editor):
    """Give every request without a number one, in id order."""
    PurchaseRequest = apps.get_model("procurement", "PurchaseRequest")
    year = 2026
    prefix = f"PR-{year}-"
    number = 0
    for pk in PurchaseRequest.objects.order_by("pk").values_list("pk", flat=True):
        number += 1
        PurchaseRequest.objects.filter(pk=pk).update(
            number=f"{prefix}{number:04d}"
        )


def noop_reverse(apps, schema_editor):
    """The numbers are only labels; there is nothing to undo."""


class Migration(migrations.Migration):

    dependencies = [
        ("procurement", "0019_purchaseorderallocation"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaserequest",
            name="number",
            field=models.CharField(
                blank=True,
                db_index=True,
                editable=False,
                help_text=(
                    "PR-YYYY-NNNN, generated automatically. The human-facing "
                    "identity of the request."
                ),
                max_length=20,
                null=True,
                unique=True,
            ),
        ),
        migrations.AddField(
            model_name="purchaserequest",
            name="quantity_manually_edited",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Set when a manager changes the requested quantity by hand. "
                    "The shortage flow stops managing an edited request, so a "
                    "later shortage decision cannot silently overwrite what the "
                    "manager decided."
                ),
            ),
        ),
        migrations.RunPython(backfill_numbers, noop_reverse),
    ]
