"""Job numbers become a plain prefix + continuous counter (FW00001): the date-token template
and the reset rule go, a short `prefix` (default "FW") takes their place."""

from django.db import migrations, models


def fw_defaults(apps, schema_editor):
    apps.get_model("core", "NumberingSetting").objects.filter(kind="job").update(
        prefix="FW", digits=5
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0002_job_numbering_settings")]

    operations = [
        migrations.RemoveField(model_name="numberingsetting", name="template"),
        migrations.RemoveField(model_name="numberingsetting", name="reset"),
        migrations.AddField(
            model_name="numberingsetting",
            name="prefix",
            field=models.CharField(default="FW", max_length=10),
        ),
        migrations.RunPython(fw_defaults, migrations.RunPython.noop),
    ]
