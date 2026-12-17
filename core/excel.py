"""Excel (.xlsx) download used by the job list and every report."""

import datetime
from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def xlsx_response(filename, title, columns, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(columns)
    header_fill = PatternFill("solid", fgColor="7445E0")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")
    for row in rows:
        ws.append([_cell(v) for v in row])
    for i, column in enumerate(columns, start=1):
        values = [str(column)] + [str(r[i - 1]) for r in rows[:500] if r[i - 1] is not None]
        ws.column_dimensions[get_column_letter(i)].width = min(max(len(v) for v in values) + 2, 50)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    buffer = BytesIO()
    wb.save(buffer)
    stamp = timezone.localtime().strftime("%Y-%m-%d")
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}-{stamp}.xlsx"'
    return response


def _cell(value):
    if isinstance(value, Decimal):
        return float(value)  # Excel stores numbers as floats; the Decimal maths is done already
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).replace(tzinfo=None)
    return value


# Number formats for formatted_xlsx_response column kinds.
MONEY_FORMAT = '"₹"#,##0.00'
DATE_FORMAT = "yyyy-mm-dd"


def formatted_xlsx_response(filename, title, columns, rows):
    """A polished workbook for custom exports. `columns` = [(label, kind)], kind one of
    "text", "int", "money" (₹#,##0.00) or "date" (yyyy-mm-dd). Bold dark headers on a light
    grey fill, widths fitted to the content, the header row frozen and auto-filters on."""
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append([label for label, _kind in columns])
    header_fill = PatternFill("solid", fgColor="E5E7EB")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="111827")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 20
    for row in rows:
        ws.append([_cell(v) for v in row])
    for i, (label, kind) in enumerate(columns, start=1):
        letter = get_column_letter(i)
        if kind in ("money", "date", "int"):
            fmt = {"money": MONEY_FORMAT, "date": DATE_FORMAT, "int": "0"}[kind]
            for (cell,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                cell.number_format = fmt
        sample = [_shown(r[i - 1], kind) for r in rows[:1000]]
        width = max([len(label)] + [len(s) for s in sample]) + 2
        ws.column_dimensions[letter].width = min(max(width, 8), 60)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    buffer = BytesIO()
    wb.save(buffer)
    stamp = timezone.localtime().strftime("%Y-%m-%d")
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}-{stamp}.xlsx"'
    return response


def _shown(value, kind):
    """Roughly how a value reads in Excel, for fitting the column width."""
    if value is None:
        return ""
    if kind == "money":
        return f"₹{value:,.2f}"
    if kind == "date":
        return "0000-00-00"
    return str(value)
