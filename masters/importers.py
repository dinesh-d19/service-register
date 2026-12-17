"""Import fan models from an Excel sheet (first column; an 'ITEM NAME' header is skipped)."""

import re

from openpyxl import load_workbook

from .models import Product

HEADERS = {"ITEM NAME", "NAME", "FAN NAME", "FAN MODEL", "MODEL"}


def clean_name(value):
    """'AQUAJET-WALL MOUNT- BLACK  and  WHITE ' -> 'AQUAJET-WALL MOUNT- BLACK and WHITE'."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def import_fan_models(file, user=None):
    """Add every new name from the sheet; existing names (any letter case) are skipped.

    `file` is a path or an uploaded file. Returns (added_names, skipped_count).
    Re-importing an updated list is safe — nothing is changed or removed.
    """
    sheet = load_workbook(file, read_only=True, data_only=True).worksheets[0]
    existing = {name.upper() for name in Product.objects.values_list("name", flat=True)}
    added, skipped = [], 0
    for value, *_rest in sheet.iter_rows(values_only=True):
        name = clean_name(value)
        if not name or name.upper() in HEADERS:
            continue
        if name.upper() in existing:
            skipped += 1
            continue
        product = Product(name=name[:120])
        product.stamp(user)
        product.save()
        existing.add(name.upper())
        added.append(name)
    return added, skipped
