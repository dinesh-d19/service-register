"""Dispatch freight was removed (16 Oct 2026): the built-in Logistics role's description no
longer mentions it."""

from django.db import migrations


def update(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Role.objects.filter(group__name="Logistics", is_builtin=True).update(
        description="Dispatch: courier, docket / LR no."
    )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_store_pack_feature")]
    operations = [migrations.RunPython(update, migrations.RunPython.noop)]
