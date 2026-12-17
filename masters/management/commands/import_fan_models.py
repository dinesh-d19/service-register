"""python manage.py import_fan_models "fan names.xlsx" — adds new fan models from a sheet."""

from django.core.management.base import BaseCommand

from masters.importers import import_fan_models


class Command(BaseCommand):
    help = "Add fan models from the first column of an Excel sheet (existing names are skipped)."

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, path, **options):
        added, skipped = import_fan_models(path)
        self.stdout.write(self.style.SUCCESS(f"Added {len(added)} fan models, skipped {skipped}."))
