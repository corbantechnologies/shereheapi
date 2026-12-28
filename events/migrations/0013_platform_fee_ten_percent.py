from decimal import Decimal

from django.db import migrations, models
import django.core.validators


def move_to_new_rates(apps, schema_editor):
    # Organizer terms: 10% commission, 5% for premium accounts. Events still on the
    # old 3.5% default move over; rates an admin set by hand are left alone.
    Event = apps.get_model("events", "Event")
    old = Event.objects.filter(platform_fee_percent=Decimal("3.50"))
    old.filter(manager__is_premium=True).update(platform_fee_percent=Decimal("5.00"))
    old.update(platform_fee_percent=Decimal("10.00"))


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0012_alter_event_gate_passcode_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="event",
            name="platform_fee_percent",
            field=models.DecimalField(
                decimal_places=2,
                default=10.0,
                help_text="Platform commission percentage: 10%, or 5% if the organizer is premium when the event is created. Set by Sherehe admins only.",
                max_digits=5,
                validators=[
                    django.core.validators.MinValueValidator(0),
                    django.core.validators.MaxValueValidator(100),
                ],
            ),
        ),
        migrations.RunPython(move_to_new_rates, migrations.RunPython.noop),
    ]
