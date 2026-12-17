"""Workshop screens for the repair technician (built for a phone at the workbench).

The Workshop page is the technician's queue: diagnose (Step 3), spares listed (Steps 4–5),
collect parts, repair. Diagnosis opens in a modal that covers Steps 3–5 in one go.
"""

import json
from urllib.parse import urldefrag, urlsplit

from django.contrib import messages
from django.db.models import Max, Prefetch
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.permissions import feature_required
from accounts.roles import can
from masters.models import Spare

from .. import services
from ..constants import Outcome, Priority, ReceiptStatus, ReplacementItem, Status
from ..forms import CompleteRepairForm, DiagnosisForm
from ..models import DispatchLine, JobUnit, SpareIssue, SpareReceiptLine, StatusHistory
from ..queue import queue_for
from ..workflow import WorkflowError
from .helpers import back_to, get_job, go

# key, tile name, section heading, statuses — in the order the work flows.
SECTIONS = [
    (
        "diagnose",
        "To diagnose",
        "Step 3 · Workshop pool — to diagnose",
        [Status.RECEIVED, Status.PENDING_INSPECTION, Status.UNDER_DIAGNOSIS, Status.DIAGNOSED],
    ),
    (
        "listed",
        "Spares requested",
        "Step 4–5 · Spares requested — waiting for the desk",
        [
            Status.SPARES_REQUESTED,
            Status.AWAITING_ESTIMATE_APPROVAL,
            Status.AWAITING_PAYMENT,
            Status.PAYMENT_RECEIVED,
        ],
    ),
    ("parts", "Collect parts", "Collect parts from store", [Status.RECEIPT_APPROVED]),
    ("repair", "In repair", "In repair", [Status.SPARES_ISSUED, Status.UNDER_REPAIR]),
    ("held", "On hold", "On hold", [Status.ON_HOLD]),
    # History (read-only, not part of "All stages"): the technician's part is done — repaired
    # (waiting for store packing, with the desk, or with logistics) or replacement requested /
    # issued — and fans already dispatched (closed ones too, so a job doesn't vanish).
    (
        "done",
        "Repair completed",
        "Repair completed",
        [
            Status.REPAIR_COMPLETED,
            Status.REPLACEMENT_PENDING,
            Status.REPLACEMENT_REQUESTED,
            Status.REPLACEMENT_ISSUED,
            Status.PACKED,
            Status.READY_FOR_DISPATCH,
        ],
    ),
    ("dispatched", "Dispatched", "Dispatched", [Status.DISPATCHED, Status.CLOSED]),
]
HISTORY = {"done", "dispatched"}
# A phone's default stage: the first of these with work (see workshop()).
PRIORITY_ORDER = ["diagnose", "listed", "parts", "repair", "done"]
# What an emptied stage says (the page stays on it after an action, see workshop()).
EMPTY = {
    "diagnose": "Nothing left to diagnose.",
    "listed": "No spares requests waiting for the desk.",
    "parts": "No parts to collect.",
    "repair": "Nothing in repair.",
    "held": "Nothing on hold.",
    "done": "No completed repairs waiting for the desk.",
    "dispatched": "No dispatched fans yet.",
}
# How many dispatched jobs the Dispatched tab lists (latest dispatch first).
DISPATCHED_HISTORY = 50


# Stage colour dot on the tabs, headers and board columns.
# Same hues as the stage sections' tints in workshop.html.
STAGE_DOTS = {
    "diagnose": "bg-amber-400",
    "listed": "bg-purple-400",
    "parts": "bg-sky-400",
    "repair": "bg-indigo-400",
    "held": "bg-rose-400",
    "done": "bg-emerald-400",
    "dispatched": "bg-slate-400",
}


def _board_moves(job, key, allowed):
    """Drops this card may make on the Kanban board, keyed by target column.

    A drop never sets a status itself: it opens the same step the card's button would
    (the diagnosis modal, or "I received the parts"), so every workflow rule and form still
    applies. Holds stay with the desk and store, so technicians get no On hold drops.
    """
    diagnose = reverse("service:diagnose", args=[job.pk])
    moves = {}
    if key == "diagnose" and "diagnose" in allowed:
        if "request" in allowed:
            moves["listed"] = {"url": f"{diagnose}?spares=1", "mode": "modal"}
        moves["repair"] = {"url": diagnose, "mode": "modal"}  # repairable without spares
    elif key == "parts" and job.pending_issue and "repair" in allowed:
        moves["repair"] = {
            "url": reverse("service:acknowledge", args=[job.pending_issue.pk]),
            "mode": "post",
            "confirm": f"Confirm you have the parts for {job.display_no} in hand?",
        }
    elif (
        key == "repair"
        and job.current_status == Status.UNDER_REPAIR
        and {
            "diagnose",
            "request",
        }
        <= allowed
    ):
        moves["listed"] = {"url": f"{diagnose}?spares=1", "mode": "modal"}  # more spares
    return moves


def _parts_ready(job):
    """The store has issued the parts and they wait for the technician to confirm."""
    receipts = [r for r in job.receipts.all() if r.status == ReceiptStatus.APPROVED]
    return any(not i.acknowledged_at for r in receipts for i in r.issues.all())


@feature_required("workshop.view")
def workshop(request):
    repaired = Prefetch(  # who marked the repair done (history rows show the technician)
        "status_history",
        queryset=StatusHistory.objects.filter(to_status=Status.REPAIR_COMPLETED).select_related(
            "changed_by"
        ),
        to_attr="repair_rows",
    )
    live = Prefetch(
        "dispatch_lines",
        queryset=DispatchLine.objects.filter(dispatch__is_cancelled=False).select_related(
            "dispatch"
        ),
    )
    queue = queue_for(request)  # a coordinator on My Queue: their own and shared jobs
    base = (
        queue.lock(JobUnit.objects.visible_to(request.user))
        .with_list_related()
        .prefetch_related("receipts__lines__spare", "receipts__issues", live, repaired)
    )
    statuses = [s for key, *_n, group in SECTIONS if key != "dispatched" for s in group]
    # Urgent jobs pinned on top of every stage; then oldest job number first — first in, first
    # out (16 Oct 2026; it was newest first). A stable order that doesn't reshuffle after a step.
    jobs = list(base.filter(current_status__in=statuses).urgent_first("job_no", "id"))
    # Dispatched history: only fans that actually left on a dispatch, latest first.
    jobs += list(
        base.filter(
            current_status__in=[Status.DISPATCHED, Status.CLOSED],
            dispatch_lines__dispatch__is_cancelled=False,
        )
        .annotate(dispatched_on=Max("dispatch_lines__dispatch__dispatch_date"))
        .order_by("-dispatched_on", "-job_no", "-id")
        .distinct()[:DISPATCHED_HISTORY]
    )

    # Coordinators/managers see the queue; only technicians (and admin) act on it.
    # What this user may do on the cards (feature permissions); others just see the queue.
    can_diagnose = can(request.user, "workshop.diagnose")
    can_request = can(request.user, "workshop.request_spares")
    can_repair = can(request.user, "workshop.repair")
    can_act = can_diagnose or can_repair
    allowed = {
        name
        for name, ok in (
            ("diagnose", can_diagnose),
            ("request", can_request),
            ("repair", can_repair),
        )
        if ok
    }
    sections = []
    for key, short, label, group in SECTIONS:
        items = [j for j in jobs if j.current_status in group]
        if key == "parts":
            # Parts the store has handed out come first; those it hasn't issued yet follow,
            # under "Waiting for the store" (19 Oct 2026).
            for j in items:
                j.parts_ready = _parts_ready(j)
            items.sort(key=lambda j: not j.parts_ready)
            waiting = [j for j in items if not j.parts_ready]
            if waiting:
                waiting[0].first_waiting = True
        if key == "done":  # Repair completed is a record: the latest on top (urgent first)
            items.sort(key=lambda j: (j.priority != Priority.URGENT, -j.pk))
        for j in items:
            receipts = [r for r in j.receipts.all() if r.status != ReceiptStatus.CANCELLED]
            j.current_receipt = receipts[-1] if receipts else None
            j.pending_issue = None
            if j.current_receipt and j.current_receipt.status == ReceiptStatus.APPROVED:
                j.pending_issue = next(
                    (i for i in j.current_receipt.issues.all() if not i.acknowledged_at), None
                )
            if key in HISTORY:
                rows = j.repair_rows
                j.repaired_by = rows[-1].changed_by if rows else None
            j.board_moves = (
                json.dumps(_board_moves(j, key, allowed))
                if can_act and key not in HISTORY
                else "{}"
            )
        sections.append(
            {
                "key": key,
                "short": short,
                "label": label,
                "jobs": items,
                "dot": STAGE_DOTS[key],
                "history": key in HISTORY,
                "empty": EMPTY[key],
            }
        )
    # Phones open on ONE stage (20 Oct 2026): the first with work in this order — To diagnose →
    # Spares requested → Collect parts → In repair → Repair completed; To diagnose when all
    # are empty. (On hold and Dispatched are never the default.)
    by_key = {sec["key"]: sec for sec in sections}
    priority = next(
        (by_key[k] for k in PRIORITY_ORDER if by_key.get(k, {}).get("jobs")), by_key["diagnose"]
    )
    # A stage in the URL (?stage=…, "all" included) is kept as is — after an action the page
    # comes back to the same address, so the technician stays on the stage they were on.
    asked = request.GET.get("stage", "")
    stage = asked if asked == "all" or any(sec["key"] == asked for sec in sections) else ""

    repaired_today = queue.lock(JobUnit.objects.visible_to(request.user)).filter(
        repair_completed_at__date=timezone.localdate()
    )
    return render(
        request,
        "service/workshop.html",
        {
            "sections": sections,
            # From the top bar's search: starts in the page's Find box (which filters the
            # cards as typed), so the person sees what is filtered and can clear it.
            "q": request.GET.get("q", "").strip(),
            "repaired_today": repaired_today.count(),
            "can_act": can_act,
            "can_diagnose": can_diagnose,
            "can_request": can_request,
            "can_repair": can_repair,
            # "All stages" is the live work; the history tabs keep their own counts.
            "total": sum(len(sec["jobs"]) for sec in sections if not sec["history"]),
            # The greeting line: what's waiting at the bench right now.
            "to_diagnose": next(len(x["jobs"]) for x in sections if x["key"] == "diagnose"),
            # Parts ready at the store (handed out, waiting for "I received the parts").
            "to_collect": sum(
                1 for x in sections if x["key"] == "parts" for j in x["jobs"] if j.parts_ready
            ),
            # The phone drawer lists the stages in place of its single "Workshop" item — one
            # stage at a time, so no "All stages" (20 Oct 2026).
            "drawer_stages": [(sec["key"], sec["short"], len(sec["jobs"])) for sec in sections],
            # Initial tab ("" = none asked: phones take priority_stage, larger screens "all")
            # and layout; the page keeps both in the URL as you switch.
            "stage": stage,
            "priority_stage": priority["key"],
            "priority": priority,
            "view": "board" if request.GET.get("view") == "board" else "focus",
        },
    )


@feature_required("workshop.diagnose")
def diagnose(request, pk):
    """Modal: diagnosed fault + spares yes/no → receipt raised, or straight to repaired."""
    job = get_job(request, pk)
    if job.current_status not in services.DIAGNOSABLE_STATUSES:
        messages.warning(
            request,
            f"{job.display_no} is {job.get_current_status_display()} — nothing to diagnose.",
        )
        return go(request, f"/jobs/{job.pk}/")

    # Editing an earlier diagnosis: start from what was entered last time.
    initial = {"finish": "now", "replacement_remarks": job.replacement_remarks}
    picked = []
    last = job.latest_diagnosis
    if last:
        initial.update(fault_description=last.fault_description, outcome=last.outcome)
        raised = job.receipts.filter(status=ReceiptStatus.RAISED).first()
        if raised:
            picked = [
                (str(line.spare_id), str(line.qty_required), "") for line in raised.lines.all()
            ]

    if request.GET.get("spares") and job.current_status != Status.SPARES_REQUESTED:
        initial["outcome"] = Outcome.REPAIRABLE_SPARES
    form = DiagnosisForm(request.POST or None, initial=initial)
    if request.method == "POST":
        picked = form.posted_lines()
        if form.is_valid():
            data = form.cleaned_data
            no_spares_done_now = (
                data["outcome"] == Outcome.REPAIRABLE_NO_SPARES and data.get("finish") != "later"
            )
            try:
                services.record_diagnosis(
                    job,
                    request.user,
                    fault_description=data["fault_description"],
                    outcome=data["outcome"],
                    spare_lines=form.spare_lines,
                    work_done=data["work_done"] if no_spares_done_now else "",
                    replacement=data.get("replacement_type") or ReplacementItem.FULL_FAN,
                    replacement_remarks=data.get("replacement_remarks", ""),
                )
            except WorkflowError as exc:
                form.add_error(None, str(exc))
            else:
                if job.current_status == Status.REPAIR_COMPLETED:  # fixed on the spot
                    done = _repair_done_text(job)
                else:
                    done = f"{job.display_no}: {job.get_current_status_display()}."
                back = urldefrag(request.htmx.current_url).url if request.htmx else None
                if back and urlsplit(back).path == reverse("service:workshop"):
                    # From the Workshop (23 Oct 2026): no reload. The window closes and the
                    # page's own list refreshes in place, on the same stage (app.js,
                    # "workshop-refresh"), with the toast.
                    response = HttpResponse(status=204)
                    response["HX-Trigger"] = json.dumps(
                        {"workshop-refresh": True, "toast": {"message": done, "level": "success"}}
                    )
                    return response
                messages.success(request, done)
                return go(request, back or "/workshop/")

    # Parts already on the list (editing a request, or re-shown after a form error).
    by_id = Spare.objects.in_bulk([int(sid) for sid, *_ in picked if sid.isdigit()])
    picked_rows = []
    for sid, qty, name in picked:
        spare = by_id.get(int(sid)) if sid.isdigit() else None
        if spare:
            picked_rows.append({"id": spare.pk, "name": spare.spare_name, "qty": qty})
        elif sid == "new" and name.strip():  # typed-in part, re-shown after a form error
            picked_rows.append(
                {"id": f"new:{name.strip().lower()}", "name": name.strip(), "new": True, "qty": qty}
            )
    context = {
        "form": form,
        "job": job,
        "badge": job.display_no,
        "title": "Diagnose Fan",
        # The customer's complaint, unless it's only the "awaiting diagnosis" placeholder.
        "subtitle": f"{job.product} • {job.reported_issue}"
        if job.has_reported_issue
        else str(job.product),
        # The accessories that came with the fan, under the model (23 Oct 2026).
        "subnote": f"Acc: {(job.accessories_received or '').strip() or 'None'}",
        "body_template": "service/partials/diagnose_form.html",
        "custom_buttons": True,
        "modal_size": "sm:max-w-xl",
        "picked": picked_rows,
        "outcomes": Outcome,
    }
    template = "components/modal.html" if request.htmx else "components/modal_page.html"
    return render(request, template, context)


@feature_required("workshop.repair")
@require_POST
def acknowledge(request, issue_pk):
    issue = get_object_or_404(SpareIssue.objects.select_related("receipt__job_unit"), pk=issue_pk)
    job = get_job(request, issue.receipt.job_unit_id)  # 404 unless it's visible to this user
    try:
        services.acknowledge_issue(issue, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Parts received for {job.display_no}. Repair started.")
    return back_to(request, "service:workshop")


@feature_required("workshop.repair")
def complete(request, pk):
    job = get_job(request, pk)
    if job.current_status != Status.UNDER_REPAIR:
        raise Http404
    lines = SpareReceiptLine.objects.filter(
        receipt__job_unit=job, receipt__status=ReceiptStatus.ISSUED
    ).select_related("spare")
    form = CompleteRepairForm(request.POST or None, lines=lines)
    # Back to where the technician came from — the Workshop on the same stage.
    back = request.POST.get("next") or request.GET.get("next") or ""
    if not (back and url_has_allowed_host_and_scheme(back, {request.get_host()})):
        back = reverse("service:workshop")
    if request.method == "POST" and form.is_valid():
        try:
            services.complete_repair(
                job,
                request.user,
                work_done=form.cleaned_data["work_done"],
                returned_qty=form.returned_qty(),
            )
        except WorkflowError as exc:
            form.add_error(None, str(exc))
        else:
            _repair_done_toast(request, job)
            return redirect(back)
    return render(request, "service/complete_repair.html", {"job": job, "form": form, "back": back})


def _repair_done_text(job):
    return f"Repair completed for Job {job.display_no} ({job.product}). Pending store packing."


def _repair_done_toast(request, job):
    """After "Repair done": the technician's part ends here. The store is told through its
    Packing page and the bell (services._ready_for_packing)."""
    messages.success(request, _repair_done_text(job))


@feature_required("store.pack")
@require_POST
def packed(request, pk):
    """Store: the repaired (or replacement) fan is checked and packed — it goes to the desk
    for review (15 Oct 2026; the desk used to pack)."""
    job = get_job(request, pk)
    try:
        services.mark_packed(job, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{job.display_no} packed — sent to the desk for review.")
    return back_to(request, "service:store_packing")
