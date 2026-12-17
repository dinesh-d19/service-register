"""Service coordinator screens: the desk (job list), inward entry, job page, search."""

import datetime
import json
import re
from urllib.parse import urlencode, urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts import roles
from accounts.permissions import feature_required
from accounts.roles import can, can_view_all_jobs
from core.excel import xlsx_response
from masters.models import Sender, SenderType

from .. import services
from ..constants import FINAL_STATUSES, Status
from ..forms import PAGE_SIZES, InwardForm, JobFilterForm, JobRowFormSet
from ..models import Diagnosis, Inward, JobUnit, SpareReceipt, StatusHistory
from ..next_steps import job_actions
from ..queries import JOB_COLUMNS, filter_jobs, job_list_queryset, sort_jobs
from ..queue import ALL_KEY, queue_for
from ..stages import DESK_ICONS, DESK_TILES, PIPELINE, STAGES, TONE_TILE
from ..workflow import WorkflowError
from .helpers import back_to, get_job
from .store import handover_technicians

DESK_LIST_KEY = "desk_list"


def desk_list_url(request):
    """The desk list as the user last left it (its stage, filters, sort and page)."""
    query = request.session.get(DESK_LIST_KEY, "")
    return reverse("service:desk") + (f"?{query}" if query else "")


@feature_required("desk.view")
def desk(request):
    """Stage cards over the full job table. The cards are stage filters for the table
    below them, so picking one narrows the same page rather than opening another.

    This is also the all-jobs list (the separate Jobs page was removed), so managers and the
    store can open it too; the inward button shows only for the desk. Dispatching is the
    logistics team's job, so the desk has no dispatch form."""
    if roles.is_storekeeper(request.user):
        # The store works from its own pages (26 Oct 2026): a link or Back to the desk lands
        # on Spare issue instead.
        return redirect("service:store_home")
    # Remembered so "Back to desk" (and the redirect after a desk step) returns to this very
    # list — e.g. Replacement Approval — not the default one (19 Oct 2026).
    request.session[DESK_LIST_KEY] = request.GET.urlencode()
    # The table pages and re-filters in place: only the table is built then, not the cards.
    if request.htmx and request.htmx.target == "job-results":
        return render(request, "service/partials/job_results.html", _job_table_context(request))
    queue = queue_for(request)  # a coordinator on My Queue: their own and shared jobs
    jobs = queue.lock(JobUnit.objects.all())
    counts = jobs.aggregate(
        **{key: Count("pk", filter=stage[1]) for key, stage in STAGES.items()},
        open=Count("pk", filter=~Q(current_status__in=FINAL_STATUSES)),
        urgent=Count("pk", filter=Q(priority="urgent") & ~Q(current_status__in=FINAL_STATUSES)),
    )
    # Only stages that actually have fans in them. An empty queue is not work, and a
    # row of zeroes pushed the table below the fold.
    tiles = [
        {
            "key": key,
            "label": STAGES[key][0],
            "tone": STAGES[key][2],
            "hint": STAGES[key][3],
            "count": counts[key],
            "icon": DESK_ICONS[key],
            "chip": TONE_TILE.get(STAGES[key][2], TONE_TILE["zinc"])[0],
            "bar": TONE_TILE.get(STAGES[key][2], TONE_TILE["zinc"])[1],
        }
        for key in DESK_TILES
        if counts[key]
    ]
    today = timezone.localdate()
    context = {
        "tiles": tiles,
        "counts": counts,
        "received_today": jobs.filter(inward__received_date=today).count(),
        "dispatched_today": queue.lock(
            StatusHistory.objects.filter(to_status=Status.DISPATCHED, changed_at__date=today),
            "job_unit__",
        ).count(),
        # Print Manifests: a workshop handover sheet per technician with spares waiting.
        "handover_techs": handover_technicians(),
    }
    context.update(_job_table_context(request))
    return render(request, "service/desk.html", context)


def _job_table_context(request):
    """The filtered, paged job table shown under the desk's stage cards."""
    form = JobFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    listed = queue_for(request).lock(job_list_queryset(request.user))
    jobs, sort = sort_jobs(filter_jobs(listed, data), data.get("sort"))
    per = data.get("per") or PAGE_SIZES[0]
    page = Paginator(jobs, per).get_page(request.GET.get("page"))
    return {
        "form": form,
        "page_obj": page,
        "jobs": page.object_list,
        "sort": sort,
        "per": per,
        "page_sizes": PAGE_SIZES,
        "page_links": _page_links(page),
        "columns": _sort_headers(sort),
        # Fans the store has packed get a "Send to dispatch" button in their row (desk only).
        "can_review": can(request.user, "desk.manage_jobs"),
        # Replacement requests can be approved from the row too.
        "can_approve": can(request.user, "desk.approve_spares"),
        # Customer response / payment from the row (19 Oct 2026).
        "can_estimate": can(request.user, "desk.estimates"),
        # Only the fields inside the collapsible "Filters" panel.
        "active_filters": sum(
            1
            for k, v in data.items()
            if v and k not in ("q", "stage", "status", "step", "sort", "per")
        ),
        "stage": data.get("stage") or "",
        "stage_label": (
            PIPELINE[data["step"]][0]
            if data.get("step")
            else STAGES[data["stage"]][0]
            if data.get("stage")
            else None
        ),
    }


def _page_links(page):
    """Page numbers for the table footer: the first, the last and two either side of the
    current one, with None where numbers are skipped (shown as …)."""
    last, current = page.paginator.num_pages, page.number
    shown = sorted({1, last, *range(max(1, current - 2), min(last, current + 2) + 1)})
    links, previous = [], 0
    for number in shown:
        if number - previous > 1:
            links.append(None)
        links.append(number)
        previous = number
    return links


def _sort_headers(sort):
    """Table headings with the sort each one applies when clicked. The sorted column flips
    direction; another column starts ascending (A–Z, low–high), except Age, which starts with
    the newest fans as the table does by default."""
    key, desc = sort.lstrip("-"), sort.startswith("-")
    headers = []
    for col, label in JOB_COLUMNS:
        if col == key:
            next_sort = col if desc else f"-{col}"
        else:
            next_sort = "-age" if col == "age" else col
        headers.append(
            {"key": col, "label": label, "active": col == key, "desc": desc, "next": next_sort}
        )
    return headers


@feature_required("desk.inward")
def inward_new(request):
    form = InwardForm(
        request.POST or None,
        # Most boxes come from franchises (15 Oct 2026); Customer / Dealer are one click away.
        initial={"received_date": timezone.localdate(), "sender_type": SenderType.BRANCH},
    )
    formset = JobRowFormSet(request.POST or None, prefix="jobs")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        rows = [
            {k: v for k, v in f.cleaned_data.items() if k != "DELETE"}
            for f in formset.forms
            if f.cleaned_data and not f.cleaned_data.get("DELETE")
        ]
        try:
            inward = services.create_inward(request.user, form.cleaned_data, rows)
        except WorkflowError as exc:
            form.add_error(None, str(exc))
        else:
            n = len(rows)
            messages.success(
                request, f"Inward {inward.inward_no} saved — {n} job{'s' if n > 1 else ''} created."
            )
            return redirect("service:inward_detail", inward.pk)
    return render(
        request,
        "service/inward_form.html",
        {
            "form": form,
            "formset": formset,
            # The page keeps an unsaved draft in this browser (inwardDraft in app.js).
            "draft_key": f"fz-inward-draft:{request.user.pk}",
            "yesterday": timezone.localdate() - datetime.timedelta(days=1),
        },
    )


@feature_required("desk.inward")
def sender_names(request):
    """JSON for the sender-name type-ahead on New Inward: known senders whose name contains
    what was typed (2+ letters), each with mobile, type, city, address and past fan count."""
    q = request.GET.get("q", "").strip()
    rows = []
    if len(q) >= 2:
        senders = (
            Sender.objects.filter(name__icontains=q, is_active=True)
            .annotate(fans=Count("inwards__jobs"))
            .order_by("-updated_at")[:8]
        )
        rows = [
            {
                "name": s.name,
                "mobile": s.mobile,
                "type": s.sender_type,
                "type_label": s.get_sender_type_display(),
                "city": s.city,
                "address": s.address,
                "fans": s.fans,
            }
            for s in senders
        ]
    return JsonResponse({"results": rows})


@feature_required("desk.inward")
def sender_lookup(request):
    """HTMX: typing a known mobile number offers the sender's details and repair history."""
    mobile = "".join(ch for ch in request.GET.get("sender_mobile", "") if ch.isdigit())[-10:]
    sender, history = None, []
    if len(mobile) == 10:
        sender = Sender.objects.filter(mobile=mobile).order_by("-updated_at").first()
        history = (
            JobUnit.objects.filter(inward__sender_mobile=mobile)
            .with_list_related()
            .order_by("-id")[:20]
        )
    sender_json = (
        json.dumps(
            {
                "sender_name": sender.name,
                "sender_type": sender.sender_type,
                "sender_city": sender.city,
            }
        )
        if sender
        else ""
    )
    return render(
        request,
        "service/partials/sender_lookup.html",
        {
            "sender": sender,
            "sender_json": sender_json,
            "history": history,
            "mobile": mobile,
            "total": JobUnit.objects.filter(inward__sender_mobile=mobile).count() if sender else 0,
        },
    )


@login_required
def inward_detail(request, pk):
    if not can(request.user, "desk.view") or roles.is_storekeeper(request.user):
        return redirect("home")
    inward = get_object_or_404(Inward.objects.select_related("courier", "created_by"), pk=pk)
    jobs = inward.jobs.with_list_related().order_by("id")
    return render(request, "service/inward_detail.html", {"inward": inward, "jobs": jobs})


@feature_required("desk.view")
def job_export(request):
    form = JobFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    listed = queue_for(request).lock(job_list_queryset(request.user))  # the table as shown
    jobs, _sort = sort_jobs(filter_jobs(listed, data), data.get("sort"))
    columns = [
        "Job no.",
        "Inward no.",
        "Received",
        "Age (days)",
        "Sender",
        "Mobile",
        "City",
        "Model",
        "Warranty",
        "Reported issue",
        "Status",
        "Hold reason",
        "Picked up by",
        "Priority",
        "Progress %",
    ]
    rows = [
        [
            j.job_no,
            j.inward.inward_no,
            j.inward.received_date,
            j.age_days,
            j.inward.sender_name,
            j.inward.sender_mobile,
            j.inward.sender_city,
            j.product.name,
            j.get_warranty_status_display(),
            j.reported_issue,
            j.get_current_status_display(),
            j.get_hold_reason_display() if j.hold_reason else "",
            str(j.assigned_technician or ""),  # who picked it up in the workshop
            j.get_priority_display(),
            j.progress,
        ]
        for j in jobs
    ]
    return xlsx_response("jobs", "Jobs", columns, rows)


@login_required
def job_detail(request, pk):
    job = get_job(request, pk)
    job = (
        JobUnit.objects.filter(pk=job.pk)
        .with_list_related()
        .select_related("inward__courier", "inward__sender")
        .prefetch_related(
            Prefetch(
                "diagnoses",
                queryset=Diagnosis.objects.select_related("technician"),
            ),
            Prefetch(
                "receipts",
                queryset=SpareReceipt.objects.select_related(
                    "listed_by_technician", "raised_by", "approved_by", "return_confirmed_by"
                ).prefetch_related(
                    "lines__spare", "issues__issued_by", "issues__received_by_technician"
                ),
            ),
            "estimates__created_by",
            "payments__recorded_by",
            "dispatch_lines__dispatch__courier",
            Prefetch(
                "status_history",
                queryset=StatusHistory.objects.select_related("changed_by").order_by(
                    "-changed_at", "-id"
                ),
            ),
        )
        .get()
    )
    primary, secondary = job_actions(job, request.user)
    siblings = []
    if can_view_all_jobs(request.user):
        siblings = job.inward.jobs.exclude(pk=job.pk).select_related("product")
    return render(
        request,
        "service/job_detail.html",
        {
            "job": job,
            "primary_actions": primary,
            "secondary_actions": secondary,
            "siblings": siblings,
            "paid_total": sum(p.amount for p in job.payments.all()),
            "can_view_all": can_view_all_jobs(request.user),
            # The inward page is the desk's (not the store's or logistics', 26 Oct 2026).
            "can_open_inward": can(request.user, "desk.view")
            and not roles.is_storekeeper(request.user),
            "can_open_dispatch": can(request.user, "dispatch.view"),
            **_back_link(request),
            # Cover duty: "Take Over Job" (or "Assign to me" on a shared job).
            "can_take_over": job.is_open
            and job.assigned_coordinator_id != request.user.pk
            and can(request.user, "desk.manage_jobs")
            and roles.coordinates_jobs(request.user),
        },
    )


# Pages a job page is opened from, by role, for its "Back to …" link: (path, label).
STORE_PAGES = (("/store/spares/", "Spare issue"), ("/store/packing/", "Packing"))
DISPATCH_PAGES = (("/dispatch/new/", "Dispatch desk"), ("/dispatch/", "Dispatches"))


def _back_link(request):
    """The job page's "Back to …" link, always to a page of the person's own work (26 Oct
    2026): the desk list as it was left (desk roles, managers); the store page the store came
    from, with its list; the dispatch page logistics came from; else the workshop."""
    user = request.user
    came_from = urlsplit(request.META.get("HTTP_REFERER", ""))
    here = came_from.netloc == request.get_host()

    def back(pages, fallback):
        for path, label in pages:
            if here and came_from.path == path:
                query = f"?{came_from.query}" if came_from.query else ""
                return {"back_url": path + query, "back_label": label}
        return {"back_url": fallback[0], "back_label": fallback[1]}

    if roles.is_storekeeper(user):
        return back(STORE_PAGES, STORE_PAGES[0])
    if can(user, "desk.view"):
        return {"back_url": desk_list_url(request), "back_label": "desk"}
    if can(user, "dispatch.view", "dispatch.book"):
        if here and re.fullmatch(r"/dispatch/\d+/", came_from.path):  # one dispatch's page
            return {"back_url": came_from.path, "back_label": "dispatch"}
        books = can(user, "dispatch.book")
        return back(DISPATCH_PAGES, DISPATCH_PAGES[0] if books else DISPATCH_PAGES[1])
    return {"back_url": reverse("service:workshop"), "back_label": "workshop"}


@login_required
def search(request):
    """The top bar's search. A job number ("FW00003", "00003" or just "3") or an inward number
    opens that page; anything else becomes a search of the person's own list — the desk
    table, or the workshop's Find box. Roles with neither (store, logistics) are told nothing
    matched, on the search page."""
    q = request.GET.get("q", "").strip().lstrip("#").strip()
    if q:
        visible = JobUnit.objects.visible_to(request.user)
        exact = visible.filter(job_no__iexact=q).first()
        if exact is None and q.isdigit():
            # Typing just "123" opens the latest job whose running number is 123 (any template).
            exact = visible.filter(job_no__regex=rf"(^|[^0-9])0*{int(q)}$").order_by("-id").first()
        if exact:
            return redirect("service:job_detail", exact.pk)
        inward = Inward.objects.filter(inward_no__iexact=q).first()
        if inward and can(request.user, "desk.view"):
            return redirect("service:inward_detail", inward.pk)
        if can(request.user, "desk.view") and not roles.is_storekeeper(request.user):
            return redirect("/desk/?" + urlencode({"q": q, "status": "all"}))
        if can(request.user, "workshop.view"):
            return redirect("/workshop/?" + urlencode({"q": q}))
    return render(request, "service/search.html", {"q": q})


@feature_required("desk.manage_jobs")
@require_POST
def send_to_dispatch(request, pk):
    """Desk: the store has packed the fan; after review it goes to the logistics team."""
    job = get_job(request, pk)
    try:
        services.send_to_dispatch(job, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{job.display_no} reviewed — sent to logistics to dispatch.")
    return back_to(request, desk_list_url(request))


@feature_required("desk.approve_spares")
@require_POST
def approve_replacement(request, pk):
    """Desk: approve the technician's replacement request — it goes to the store to issue."""
    job = get_job(request, pk)
    try:
        services.approve_replacement(job, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Replacement approved for {job.display_no} — sent to the store.")
    return back_to(request, desk_list_url(request))


@feature_required("desk.manage_jobs")
@require_POST
def take_over(request, pk):
    """Cover duty: "Take Over Job" moves a teammate's job into this coordinator's queue."""
    job = get_job(request, pk)
    try:
        services.take_over_job(job, request.user)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{job.display_no} is now in your queue.")
    return back_to(request, f"/jobs/{job.pk}/")


@login_required
@require_POST
def queue_switch(request):
    """The top bar's switch: My Queue <-> All (service/queue.py)."""
    if roles.coordinates_jobs(request.user):
        request.session[ALL_KEY] = request.POST.get("all") == "1"
    return back_to(request, "/")
