"""Store (items manager) screens: approved receipts queue, issue, shortage, returns."""

import datetime

from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Exists, Max, OuterRef, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from accounts.permissions import feature_required
from core.notify import person

from .. import services
from ..constants import HoldReason, Priority, ReceiptStatus, Status
from ..forms import RemarksForm, ReplacementForm, ShortageForm
from ..models import JobUnit, SpareIssue, SpareReceipt, StatusHistory
from ..queue import queue_for
from ..workflow import WorkflowError
from .documents import pdf_response
from .helpers import back_to, modal_action

# How many past issues the Issued tab lists (newest first).
ISSUED_HISTORY = 200
# Fans waiting at Packing: repaired (or no fault) and replacement fans.
TO_PACK = [Status.REPAIR_COMPLETED, Status.REPLACEMENT_ISSUED]


def _receipts():
    return SpareReceipt.objects.select_related(
        "job_unit__product",
        "job_unit__inward",
        "job_unit__assigned_coordinator",
        "job_unit__replacement_product",
        "listed_by_technician",
        "approved_by",
    ).prefetch_related("lines__spare", "issues")


def _menu_tabs(tabs, *, flag, tone):
    """A page's lists for the side menu: (key, label, count, count colours) — the `flag` list's
    count is tinted when it has work."""
    plain = "bg-white/80 text-slate-600 ring-slate-200"
    return [
        (key, label, len(items), f"{tone} ring-transparent" if key == flag and items else plain)
        for key, label, items in tabs
    ]


@feature_required("store.view")
def store_home(request):
    # A coordinator in "My Queue Only" sees only their own and shared jobs (service/queue.py).
    lock = queue_for(request).lock
    unacked = SpareIssue.objects.filter(receipt=OuterRef("pk"), acknowledged_at__isnull=True)
    approved = (
        lock(_receipts(), "job_unit__")
        .filter(status=ReceiptStatus.APPROVED, job_unit__current_status=Status.RECEIPT_APPROVED)
        .annotate(waiting_ack=Exists(unacked))
    )
    to_issue = [r for r in approved.order_by("approved_at") if not r.waiting_ack]
    to_issue.sort(key=lambda r: r.job_unit.priority != Priority.URGENT)  # urgent jobs first
    # Issued: the full history — every receipt the store has handed parts out for, on open
    # and finished (dispatched / closed) jobs alike, latest handover first. Those still
    # waiting for the technician's confirmation are flagged on the card.
    issued = list(
        lock(_receipts(), "job_unit__")
        .filter(issues__isnull=False)
        .exclude(status=ReceiptStatus.CANCELLED)
        .annotate(last_issued_at=Max("issues__issued_at"), waiting_ack=Exists(unacked))
        .select_related("job_unit__inward")
        .order_by("-last_issued_at", "-id")[:ISSUED_HISTORY]
    )
    on_hold = (
        lock(JobUnit.objects.filter(current_status=Status.ON_HOLD, hold_reason=HoldReason.SPARE))
        .with_list_related()
        .prefetch_related(
            Prefetch(  # the parts it is waiting for, listed on its card
                "receipts",
                queryset=SpareReceipt.objects.filter(status=ReceiptStatus.APPROVED)
                .order_by("id")
                .prefetch_related("lines__spare"),
            )
        )
        .urgent_first("held_at")
    )
    returns = [
        r
        for r in lock(_receipts(), "job_unit__")
        .filter(
            status=ReceiptStatus.ISSUED, return_confirmed_at__isnull=True, lines__qty_returned__gt=0
        )
        .distinct()
        .order_by("-id")
    ]
    on_hold = list(on_hold)
    # Unrepairable fans the technician marked for replacement: the store hands out a fan.
    replacements = list(
        lock(JobUnit.objects.filter(current_status=Status.REPLACEMENT_REQUESTED))
        .with_list_related()
        .prefetch_related("receipts__lines__spare")  # the parts listed on its card
        .urgent_first("status_changed_at", "id")
    )
    tabs = [
        ("issue", "To issue", [*replacements, *to_issue]),
        ("issued", "Issued", issued),
        ("hold", "On hold", on_hold),
        ("returns", "Returns", returns),
    ]
    return render(
        request,
        "service/store_home.html",
        {
            "tabs": tabs,
            # Its four lists live in the side menu, under Spare issue (26 Oct 2026).
            "menu_tabs": _menu_tabs(tabs, flag="hold", tone="bg-yellow-100 text-yellow-800"),
            "menu_tabs_url": "/store/spares/",
            "to_issue": to_issue,
            "replacements": replacements,
            "issued": issued,
            "issued_limit": ISSUED_HISTORY,
            "on_hold": on_hold,
            "returns": returns,
        },
    )


@feature_required("store.view")
def store_receipt(request, pk):
    receipt = get_object_or_404(_receipts(), pk=pk)
    job = receipt.job_unit
    pending_issue = receipt.issues.filter(acknowledged_at__isnull=True).first()
    can_issue = (
        receipt.status == ReceiptStatus.APPROVED
        and job.current_status == Status.RECEIPT_APPROVED
        and pending_issue is None
    )
    return render(
        request,
        "service/store_receipt.html",
        {
            "receipt": receipt,
            "job": job,
            "can_issue": can_issue,
            "pending_issue": pending_issue,
            "held_for_spares": job.current_status == Status.ON_HOLD
            and job.hold_reason == HoldReason.SPARE,
        },
    )


@feature_required("store.issue")
@require_POST
def issue(request, pk):
    receipt = get_object_or_404(SpareReceipt.objects.select_related("job_unit"), pk=pk)
    try:
        services.issue_spares(receipt, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"Parts issued for {receipt.job_unit.display_no} — waiting for the workshop to "
            "confirm. It's under Issued.",
        )
    # Back where it was issued from (e.g. the ops board, by dragging a strip); else stay on
    # the to-issue list: the store usually has the next request to hand out.
    return back_to(request, "/store/spares/?tab=issue")


@feature_required("store.issue")
def shortage(request, pk):
    receipt = get_object_or_404(_receipts(), pk=pk)
    form = ShortageForm(request.POST or None, lines=receipt.lines.all())
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.report_shortage(
            receipt, request.user, short_line_ids=form.short_line_ids(), remarks=d["remarks"]
        ),
        success_message="Job put on hold — awaiting procurement.",
        success_url="/store/spares/?tab=hold",
        title="Parts not available",
        subtitle=f"{receipt.receipt_no} · {receipt.job_unit.display_no}",
        intro="Tick what's missing. The job goes on hold and comes back here when you release it.",
        body_template="service/partials/shortage_form.html",
        button_label="Put on hold",
        button_class="btn-warning",
    )


@feature_required("store.returns")
@require_POST
def confirm_returns(request, pk):
    receipt = get_object_or_404(SpareReceipt, pk=pk)
    try:
        services.confirm_returns(receipt, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Returned parts for {receipt.receipt_no} received back.")
    return redirect("/store/spares/?tab=returns")


def store_root(request):
    """/store/ (old bookmarks, the bell) opens the Spare issue page, keeping ?tab=."""
    query = request.META.get("QUERY_STRING", "")
    return redirect("/store/spares/" + (f"?{query}" if query else ""))


@feature_required("store.pack")
def packing(request):
    """Packing (15 Oct 2026): repaired and replacement fans waiting to be checked and packed.
    "Packed" sends each to the desk for review; the Packed tab lists those with the desk."""
    lock = queue_for(request).lock
    to_pack = list(
        lock(JobUnit.objects.filter(current_status__in=TO_PACK))
        .with_list_related()
        .select_related("replacement_product")
        .urgent_first("status_changed_at", "id")
    )
    packed = list(
        lock(JobUnit.objects.filter(current_status=Status.PACKED))
        .with_list_related()
        .select_related("replacement_product")
        .urgent_first("-status_changed_at", "-id")
    )
    tabs = [("pack", "To pack", to_pack), ("packed", "With the desk", packed)]
    return render(
        request,
        "service/store_packing.html",
        {
            "tabs": tabs,
            # Its two lists live in the side menu, under Packing (26 Oct 2026).
            "menu_tabs": _menu_tabs(tabs, flag="pack", tone="bg-emerald-100 text-emerald-800"),
            "menu_tabs_url": "/store/packing/",
        },
    )


def _handover_receipts():
    """Approved repair spares the store hasn't handed out yet — Spare issue › To issue."""
    unacked = SpareIssue.objects.filter(receipt=OuterRef("pk"), acknowledged_at__isnull=True)
    return SpareReceipt.objects.filter(
        status=ReceiptStatus.APPROVED, job_unit__current_status=Status.RECEIPT_APPROVED
    ).exclude(Exists(unacked))


def handover_technicians():
    """[(technician id, name, requests)] with spares waiting to go to the workshop — the desk's
    Print Manifests menu offers one handover sheet each. One query."""
    tech = "listed_by_technician"
    found = (
        _handover_receipts()
        .filter(lines__qty_approved__gt=0)
        .values(tech, f"{tech}__first_name", f"{tech}__last_name", f"{tech}__username")
        .annotate(waiting=Count("pk", distinct=True))
    )
    techs = [
        (
            row[tech],
            f"{row[f'{tech}__first_name']} {row[f'{tech}__last_name']}".strip()
            or row[f"{tech}__username"],
            row["waiting"],
        )
        for row in found
    ]
    return sorted(techs, key=lambda t: t[1].lower())


def _manifest_logo():
    return (settings.BASE_DIR / "static/img/acme-logo.png").as_uri()


@feature_required("store.view", "desk.view")
def workshop_handover(request):
    """Spares to be handed over to the workshop (28 Oct 2026; replaces the combined Spares &
    Replacements Manifest of 23 Oct). One sheet per technician — the approved repair spares
    they asked for, waiting at the store — with their name in the title.
    /store/spares/workshop-handover.pdf?technician=<id>; without it, every technician with
    requests, one page each. Replacements have their own sheet."""
    wanted = request.GET.get("technician", "")
    groups = {}
    receipts = _receipts().filter(pk__in=_handover_receipts().values("pk"))
    for receipt in receipts.order_by("job_unit__job_no"):
        tech = receipt.listed_by_technician
        if wanted and str(tech.pk) != wanted:
            continue
        lines = [line for line in receipt.lines.all() if line.qty_approved]
        if lines:
            group = groups.setdefault(tech.pk, {"technician": person(tech), "rows": []})
            group["rows"].append({"job": receipt.job_unit, "receipt": receipt, "lines": lines})
    groups = sorted(groups.values(), key=lambda g: g["technician"].lower())
    for group in groups:
        group["rows"].sort(key=lambda r: (r["job"].priority != Priority.URGENT, r["job"].job_no))
    day = timezone.localdate()
    name = groups[0]["technician"] if wanted and groups else "all"
    return pdf_response(
        request,
        "service/pdf/workshop_handover.html",
        {"groups": groups, "day": day, "logo_wordmark_url": _manifest_logo()},
        f"spares-handover-{slugify(name)}-{day:%Y-%m-%d}",
    )


def _replacement_lines(job):
    """[(item, qty)] a replacement hands out: its parts, or the full fan."""
    if job.replaces_part:
        live = [r for r in job.receipts.all() if r.is_replacement and r.status != "cancelled"]
        lines = [
            (line.spare.spare_name, line.qty_approved or line.qty_required)
            for r in live[-1:]
            for line in r.lines.all()
        ]
        return lines or [(job.replacement_part_name, 1)]
    fan = job.replacement_product or job.product
    return [(f"Full fan unit — {fan}", 1)]


@feature_required("store.view", "desk.view")
def replacement_handover(request):
    """Replacement Handover Manifest (28 Oct 2026): every approved replacement the store has to
    hand out or send on — those waiting to be issued (Spare issue › To issue), then those
    issued and waiting to be packed and dispatched. The parts, or the full fan, each with its
    qty. /store/replacements/handover.pdf."""
    jobs = (
        JobUnit.objects.filter(
            current_status__in=[Status.REPLACEMENT_REQUESTED, Status.REPLACEMENT_ISSUED]
        )
        .with_list_related()
        .select_related("replacement_product")
        .prefetch_related("receipts__lines__spare")
    )
    rows = [
        {
            "job": job,
            "kind": "Replacement part" if job.replaces_part else "Replacement fan",
            "lines": _replacement_lines(job),
        }
        for job in jobs
    ]
    rows.sort(
        key=lambda r: (
            r["job"].current_status != Status.REPLACEMENT_REQUESTED,
            r["job"].priority != Priority.URGENT,
            r["job"].job_no,
        )
    )
    day = timezone.localdate()
    return pdf_response(
        request,
        "service/pdf/replacement_handover.html",
        {"rows": rows, "day": day, "logo_wordmark_url": _manifest_logo()},
        f"replacement-handover-{day:%Y-%m-%d}",
    )


@feature_required("store.pack", "desk.view")
def packing_manifest(request):
    """Daily Packing Manifest (19 Oct 2026): a printable list of the day's packing — the fans
    packed that day and, for today, those still waiting to be packed.
    /store/packing/daily-summary.pdf?date=YYYY-MM-DD. Printed from the desk; it covers the
    whole store, whatever queue the person printing it is on. Since 28 Oct 2026 only the
    customers' own fans — repaired, or tested with no fault — with the accessories they came
    in with; replacements are on the Replacement Handover Manifest."""
    today = timezone.localdate()
    try:
        day = datetime.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        day = today
    packed = StatusHistory.objects.filter(to_status=Status.PACKED, changed_at__date=day)
    wanted = Q(pk__in=packed.values("job_unit"))
    if day == today:
        wanted |= Q(current_status__in=TO_PACK)
    jobs = (
        JobUnit.objects.filter(wanted)
        .filter(replacement_issued_at__isnull=True)  # replacements have their own sheet
        .with_list_related()
        .urgent_first("job_no", "id")
    )
    rows = [
        {
            "job": job,
            "kind": "Repaired fan" if job.repair_completed_at else "No fault — tested",
            "model": str(job.product),
            "items": job.accessories_received,
        }
        for job in jobs
    ]
    return pdf_response(
        request,
        "service/pdf/packing_manifest.html",
        {
            "rows": rows,
            "day": day,
            "logo_wordmark_url": _manifest_logo(),
        },
        f"packing-manifest-{day:%Y-%m-%d}",
    )


@feature_required("store.issue")
def replacement_issue(request, pk):
    """Modal: the store hands out the replacement — the part the technician named, or a fan
    (same model unless changed)."""
    job = get_object_or_404(JobUnit.objects.with_list_related(), pk=pk)
    part = job.replaces_part
    form = ReplacementForm(
        request.POST or None, part=part, initial={} if part else {"product": job.product_id}
    )
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.issue_replacement(
            job, request.user, product=d.get("product"), remarks=d["remarks"]
        ),
        success_message=f"Replacement issued for {job.display_no} — it's now in Packing.",
        success_url="/store/spares/?tab=issue",
        title="Issue replacement part" if part else "Issue replacement",
        subtitle=f"{job.display_no} · {job.product} · {job.inward.sender_name}",
        intro=f"The technician asked for a replacement {job.replacement_part_name}. Hand it out "
        "from the spares; the fan then goes to Packing."
        if part
        else "The technician marked this fan unrepairable. Hand out a replacement fan; "
        "it then goes to Packing.",
        button_label="Issue part" if part else "Issue replacement",
    )


@feature_required("store.issue")
def replacement_shortage(request, pk):
    """Modal: no replacement fan in store — the job waits under On hold."""
    job = get_object_or_404(JobUnit, pk=pk)
    form = RemarksForm(request.POST or None)
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.replacement_shortage(job, request.user, d["remarks"]),
        success_message=f"{job.display_no} on hold — waiting for a replacement fan.",
        success_url="/store/spares/?tab=hold",
        title="Replacement not in stock",
        subtitle=f"{job.display_no} · {job.product}",
        intro="The job goes on hold and comes back to To issue when you tap Parts arrived.",
        button_label="Put on hold",
        button_class="btn-warning",
    )
