import datetime

from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from accounts.permissions import feature_required
from core.excel import formatted_xlsx_response, xlsx_response

from . import export as custom
from .queries import REPORTS


def _range(request, default_days=90):
    today = timezone.localdate()
    try:
        date_from = datetime.date.fromisoformat(request.GET["from"])
    except (KeyError, ValueError):
        date_from = today - datetime.timedelta(days=default_days)
    try:
        date_to = datetime.date.fromisoformat(request.GET["to"])
    except (KeyError, ValueError):
        date_to = today
    return date_from, date_to


def dashboard(request):
    """The old Reports page was merged into the Dashboard (13 Oct 2026); keep the address."""
    return redirect("service:dashboard")


@feature_required("reports.export")
def report(request, slug):
    if slug not in REPORTS:
        raise Http404
    title, description, builder, dated = REPORTS[slug]
    date_from, date_to = _range(request)
    result = builder(date_from, date_to)
    if request.GET.get("format") == "xlsx":
        return xlsx_response(slug, title, result.columns, result.rows)
    return render(
        request,
        "reports/report.html",
        {
            "slug": slug,
            "title": title,
            "description": description,
            "dated": dated,
            "date_from": date_from,
            "date_to": date_to,
            "report": result,
            "reports": REPORTS,
        },
    )


@feature_required("reports.export")
def custom_export(request):
    """Custom filtered Excel export: filters + column picker → a formatted .xlsx. Without
    ?download the page shows how many jobs match, so the filters can be tried first."""
    data = None
    if request.GET:
        data = request.GET.copy()
        if not data.getlist("columns"):  # none picked = every column; show them ticked
            data.setlist("columns", list(custom.COLUMNS))
    form = custom.ExportForm(
        data, initial={"date_from": custom.default_from(), "date_to": custom.today()}
    )
    matched = None
    if form.is_bound and form.is_valid():
        data = form.cleaned_data
        if "download" in request.GET:
            columns, rows = custom.build(data)
            return formatted_xlsx_response("acme-jobs", "Jobs", columns, rows)
        matched = len(custom.export_jobs(data))
    return render(
        request,
        "reports/export.html",
        {"form": form, "matched": matched, "ages": custom.AGE_PRESETS},
    )
