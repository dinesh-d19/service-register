from django.db import migrations, models


def backfill(apps, schema_editor):
    """Jobs already dispatched: the date of their (earliest) non-cancelled dispatch."""
    JobUnit = apps.get_model("service", "JobUnit")
    DispatchLine = apps.get_model("service", "DispatchLine")
    for line in (
        DispatchLine.objects.filter(dispatch__is_cancelled=False)
        .select_related("dispatch")
        .order_by("dispatch__dispatch_date", "id")
    ):
        JobUnit.objects.filter(pk=line.job_unit_id, dispatched_date__isnull=True).update(
            dispatched_date=line.dispatch.dispatch_date
        )


class Migration(migrations.Migration):
    dependencies = [("service", "0007_receipt_line_billing")]
    operations = [
        migrations.AddField(
            model_name="jobunit",
            name="dispatched_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="historicaljobunit",
            name="dispatched_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
