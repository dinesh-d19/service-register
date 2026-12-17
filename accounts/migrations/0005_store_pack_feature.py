"""Packing moved from the desk to the store (15 Oct 2026): the built-in Store role gets the new
"store.pack" feature (Pack repaired fans). Custom roles are left for the admin to tick."""

from django.db import migrations

STORE = "Store manager"
# Built-in role descriptions as they read after the change (custom roles untouched).
DESCRIPTIONS = {
    "Service coordinator": "Inward, spares approval, estimates & payments, review packed fans",
    "Store manager": "Issue parts and replacements, pack repaired fans, shortages, returns, spares",
    "Logistics": "Dispatch: courier, docket / LR no., freight",
}


def add_pack(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for role in Role.objects.filter(group__name=STORE):
        if "store.pack" not in role.features:
            role.features = [*role.features, "store.pack"]
            role.save(update_fields=["features"])
    for name, text in DESCRIPTIONS.items():
        Role.objects.filter(group__name=name, is_builtin=True).update(description=text)


def remove_pack(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for role in Role.objects.filter(group__name=STORE):
        role.features = [f for f in role.features if f != "store.pack"]
        role.save(update_fields=["features"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0004_role")]
    operations = [migrations.RunPython(add_pack, remove_pack)]
