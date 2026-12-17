from django.db import migrations, models
import django.db.models.deletion

BUILTIN = [
    "Service coordinator",
    "Repair technician",
    "Store manager",
    "Logistics",
    "Manager",
    "Admin",
]


def create_roles(apps, schema_editor):
    """A Role (feature set) for each built-in group, with its default features."""
    from accounts import features, roles

    Group = apps.get_model("auth", "Group")
    Role = apps.get_model("accounts", "Role")
    for name in BUILTIN:
        group, _ = Group.objects.get_or_create(name=name)
        Role.objects.update_or_create(
            group=group,
            defaults={
                "features": sorted(features.BUILTIN[name]),
                "description": roles.ROLE_DESCRIPTIONS.get(name, ""),
                "is_builtin": True,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_logistics_group"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    operations = [
        migrations.CreateModel(
            name="Role",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("features", models.JSONField(blank=True, default=list)),
                ("description", models.CharField(blank=True, max_length=200)),
                ("is_builtin", models.BooleanField(default=False)),
                (
                    "group",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="role",
                        to="auth.group",
                    ),
                ),
            ],
            options={"ordering": ["-is_builtin", "group__name"]},
        ),
        migrations.RunPython(create_roles, migrations.RunPython.noop),
    ]
