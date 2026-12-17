"""Printable PDFs (WeasyPrint): the job sheet (per fan or per inward) and the spares
requisition slip. There is no dispatch note (removed 14 Oct 2026; not needed)."""

from decimal import Decimal
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.utils import timezone
from weasyprint import HTML

from accounts.permissions import feature_required
from core.notify import person
from masters.models import Channel

from ..constants import ReceiptStatus
from ..models import Inward, JobUnit, SpareReceipt, SpareReceiptLine
from .helpers import get_job


def _document_context(request):
    return {
        "font_url": (settings.BASE_DIR / "static/fonts/inter-latin-wght-normal.woff2").as_uri(),
        "logo_url": (settings.BASE_DIR / "static/img/logo.svg").as_uri(),
        "printed_at": timezone.localtime(),
        "printed_by": request.user,
    }


def _pdf(content, filename):
    response = HttpResponse(content, content_type="application/pdf")
    safe = filename.replace("/", "-")
    response["Content-Disposition"] = f'inline; filename="{safe}.pdf"'
    return response


def pdf_response(request, template, context, filename):
    html = render_to_string(template, {**context, **_document_context(request)}, request=request)
    return _pdf(HTML(string=html, base_url=str(settings.BASE_DIR)).write_pdf(), filename)


# One A4 sheet (two A5 copies) per fan. Each is tried at these levels in turn and the first that
# renders to a single page is kept: normal, then tighter spacing, then smaller type with long
# free text clipped and the parts list capped (the full list is on the spares receipt).
FIT_LEVELS = [
    {"fit": "", "clip": 100000, "max_parts": 1000},
    {"fit": "compact", "clip": 100000, "max_parts": 1000},
    {"fit": "tight", "clip": 220, "max_parts": 8},
]


def sheet_context(job):
    """Everything the job sheet (pdf/job_sheet.html) shows about one fan."""
    lines = list(
        SpareReceiptLine.objects.filter(receipt__job_unit=job)
        .exclude(receipt__status=ReceiptStatus.CANCELLED)
        .select_related("spare", "receipt")
        .order_by("receipt_id", "id")
    )
    diagnosis = job.diagnoses.select_related("technician").order_by("-diagnosed_at", "-id").first()
    # Unrepairable → replacement (19 Oct 2026): the table is the replacement item — the parts,
    # or for the entire fan one row naming it (the model handed out, once issued).
    replacing = bool(job.replacement_item_type or job.replacement_product_id)
    fan_item = ""
    if replacing and not job.replaces_part:
        fan_item = f"Entire fan unit — {job.replacement_product or job.product}"
    company = dict(settings.COMPANY)
    company["address"] = company["address"].replace("\\n", "\n")
    return {
        "job": job,
        "inward": job.inward,
        "sender": job.inward.sender,
        "lines": lines,
        "replacing": replacing,
        "fan_item": fan_item,
        "diagnosis": diagnosis,
        "technician": job.assigned_technician or (diagnosis.technician if diagnosis else None),
        "payments": list(job.payments.select_related("recorded_by")),
        # The fan's dispatch (not a cancelled one), for the Dispatch & Delivery block.
        "dispatch": next(
            (
                line.dispatch
                for line in job.dispatch_lines.select_related("dispatch__courier").order_by("-id")
                if not line.dispatch.is_cancelled
            ),
            None,
        ),
        # Only chargeable lines are paid for (Covered (FOC) lines cost the customer nothing).
        "spares_charge": sum((line.charge for line in lines), Decimal("0.00")),
        "company": company,
        "wordmark_url": (settings.BASE_DIR / "static/img/acme-wordmark.png").as_uri(),
        # Two identical A5 copies side by side on one A4 landscape sheet, cut down the middle.
        "copies": ["Workshop / Office copy", "Customer / Filing copy"],
    }


def job_cards_response(request, jobs, filename):
    """The job sheet for each fan — two A5 copies on exactly one A4 landscape page per fan —
    in one PDF."""
    base = _document_context(request)
    pages, first = [], None
    for job in jobs:
        sheet = sheet_context(job)
        for level in FIT_LEVELS:
            context = {
                **base,
                **sheet,
                **level,
                "max_parts_slice": f":{level['max_parts']}",
                "more_parts": len(sheet["lines"]) - level["max_parts"],
            }
            html = render_to_string("service/pdf/job_sheet.html", context, request=request)
            document = HTML(string=html, base_url=str(settings.BASE_DIR)).render()
            if len(document.pages) == 1:
                break
        first = first or document
        pages.extend(document.pages)
    return _pdf(first.copy(pages).write_pdf(), filename)


@feature_required("desk.view")
def inward_cards(request, pk):
    inward = get_object_or_404(Inward, pk=pk)
    jobs = [_sheet_job(j) for j in inward.jobs.order_by("id")]
    return job_cards_response(request, jobs, inward.inward_no)


@login_required
def job_sheet(request, pk):
    """Printable A4 Service & Repair Sheet for one fan, at /jobs/<id>/print/ and (the older
    address, same sheet) /jobs/<id>/card.pdf. Anyone who can see the job can print it."""
    job = get_job(request, pk)
    return job_cards_response(request, [_sheet_job(job)], f"job-sheet-{job.job_no}")


job_card = job_sheet


def _sheet_job(job):
    return (
        JobUnit.objects.filter(pk=job.pk)
        .with_list_related()
        .select_related("inward__courier", "inward__sender")
        .get()
    )


@login_required
def receipt_pdf(request, pk):
    return _receipt_pdf(request, get_object_or_404(_receipts(), pk=pk))


@login_required
def job_receipt_pdf(request, pk):
    """The job's current spares receipt (the latest one not cancelled) — the same PDF as
    receipt_pdf, at a stable per-job address: /jobs/<id>/spares-receipt.pdf. Available before
    and after approval, at every later stage."""
    job = get_job(request, pk)
    receipt = (
        _receipts()
        .filter(job_unit=job, receipt_no__gt="")
        .exclude(status=ReceiptStatus.CANCELLED)
        .order_by("-id")
        .first()
    )
    if receipt is None:
        raise Http404("This job has no spares receipt.")
    return _receipt_pdf(request, receipt)


def _receipts():
    return SpareReceipt.objects.select_related(
        "job_unit__product",
        "job_unit__inward",
        "job_unit__assigned_technician",
        "job_unit__assigned_coordinator",
        "job_unit__replacement_product",
        "listed_by_technician",
        "raised_by",
        "approved_by",
    ).prefetch_related(
        "lines__spare",
        "issues__issued_by",
        "issues__received_by_technician",
        "job_unit__payments",
    )


# Parts per A5 copy of the Spare Sheet; a longer list continues on another A4 sheet.
SLIP_ROWS = 16


def slip_context(receipt):
    """Context for the Spare Sheet: each part with the quantity to hand over — the approved qty
    once the desk has approved (parts approved at 0 left out), before that the qty the
    technician asked for — split into sheets of SLIP_ROWS parts; a short serial ("00012" for
    FZ/SR/26-27/0012); and the two copies printed side by side on each A4 sheet."""
    approved = receipt.approved_at is not None
    lines = []
    for line in receipt.lines.all():
        line.qty = line.qty_approved if approved else line.qty_required
        if line.qty > 0:
            lines.append(line)
    if receipt.fan_item:  # a whole-fan replacement: the fan is its one item (19 Oct 2026)
        lines = [SimpleNamespace(spare=SimpleNamespace(spare_name=receipt.fan_item), qty=1)]
    for i, line in enumerate(lines, 1):
        line.sl = i  # numbering runs on across sheets
    sheets = [lines[i : i + SLIP_ROWS] for i in range(0, len(lines), SLIP_ROWS)] or [[]]
    number = (receipt.receipt_no or "").rsplit("/", 1)[-1]
    return {
        "receipt": receipt,
        "job": receipt.job_unit,
        "lines": lines,
        "sheets": sheets,
        "copies": ["Store copy", "Technician copy"],
        "serial": number.zfill(5) if number.isdigit() else "",
        "requested_by": person(receipt.listed_by_technician or receipt.raised_by),
        "coordinator": person(receipt.job_unit.assigned_coordinator)
        if receipt.job_unit.assigned_coordinator
        else "Shared",
        "channel": Channel(receipt.job_unit.channel).label,
        "logo_wordmark_url": (settings.BASE_DIR / "static/img/acme-logo.png").as_uri(),
    }


def _receipt_pdf(request, receipt):
    get_job(request, receipt.job_unit_id)  # same visibility rule as the job
    return pdf_response(
        request,
        "service/pdf/spares_receipt.html",
        slip_context(receipt),
        receipt.receipt_no or "spares-list",
    )
