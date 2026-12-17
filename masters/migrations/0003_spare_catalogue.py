"""Self-learning spare parts catalogue: source / review flag, and a unique normalised name.

name_key is added empty, filled from spare_name, then made unique. Should two existing parts
normalise to the same key, the later one gets a "#<id>" suffix so the migration still runs;
the store can merge or rename them afterwards.
"""

from django.db import migrations, models

from masters.models import spare_name_key


def fill_name_keys(apps, schema_editor):
    Spare = apps.get_model("masters", "Spare")
    seen = set()
    for spare in Spare.objects.order_by("id"):
        key = spare_name_key(spare.spare_name)
        if key in seen:
            key = f"{key[:150]}#{spare.pk}"
        seen.add(key)
        Spare.objects.filter(pk=spare.pk).update(name_key=key)


class Migration(migrations.Migration):
    dependencies = [
        ("masters", "0002_remove_historicalproduct_finishes_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="spare",
            name="name_key",
            field=models.CharField(default="", editable=False, max_length=160),
            preserve_default=False,
        ),
        migrations.RunPython(fill_name_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="spare",
            name="name_key",
            field=models.CharField(editable=False, max_length=160, unique=True),
        ),
        migrations.AddField(
            model_name="historicalspare",
            name="name_key",
            field=models.CharField(db_index=True, default="", editable=False, max_length=160),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="spare",
            name="source",
            field=models.CharField(
                choices=[("manual", "Manual entry"), ("diagnosis", "Auto-learned from diagnosis")],
                default="manual",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="historicalspare",
            name="source",
            field=models.CharField(
                choices=[("manual", "Manual entry"), ("diagnosis", "Auto-learned from diagnosis")],
                default="manual",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="spare",
            name="learned_from",
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name="historicalspare",
            name="learned_from",
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name="spare",
            name="needs_review",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="historicalspare",
            name="needs_review",
            field=models.BooleanField(default=False),
        ),
    ]
