"""Dispatch builder, dispatch list / detail and cancel (dispatching closes the job)."""

from collections import OrderedDict

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render

from accounts.permissions import feature_required
from accounts.roles import can

from .. import services
from ..constants import Status
from ..forms import CancelForm, DispatchForm
from ..models import Dispatch, DispatchLine, JobUnit
from ..queue import queue_for
from ..workflow import WorkflowError
from .helpers import modal_action

DISPATCHABLE = [Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED]


def _of_queue(queue, dispatches):
    if not queue.locked:
        return dispatches
    lines = queue.lock(DispatchLine.objects.all(), "job_unit__")
    return dispatches.filter(pk__in=lines.values("dispatch"))


@feature_required("dispatch.view")
def dispatch_list(request):
    queue = queue_for(request)  # a coordinator in My Queue Only: dispatches of their jobs
    dispatches = (
        _of_queue(queue, Dispatch.objects.select_related("courier", "dispatched_by"))
        .prefetch_related("lines__job_unit__inward")  # "To" = the fans' senders
        .annotate(fans=Count("lines", distinct=True))
        .order_by("-dispatch_date", "-id")
    )
    page = Paginator(dispatches, 25).get_page(request.GET.get("page"))
    ready = queue.lock(JobUnit.objects.filter(current_status__in=DISPATCHABLE)).count()
    return render(
        request,
        "service/dispatch_list.html",
        {
            "page_obj": page,
            "dispatches": page,
            "ready": ready,
            "can_create": can(request.user, "dispatch.book"),
        },
    )


@feature_required("dispatch.book")
def dispatch_new(request):
    ready = list(
        queue_for(request)
        .lock(JobUnit.objects.filter(current_status__in=DISPATCHABLE))
        .with_list_related()
        .order_by("inward__sender_name", "-job_no", "-id")
    )
    # Group the ready fans by who sent them — they usually go back together.
    groups = OrderedDict()
    for job in ready:
        key = job.inward.sender_mobile
        groups.setdefault(
            key,
            {
                "name": job.inward.sender_name,
                "mobile": key,
                "city": job.inward.sender_city,
                "jobs": [],
            },
        )["jobs"].append(job)

    preselected = {int(x) for x in request.GET.get("jobs", "").split(",") if x.isdigit()}
    selected = (
        {int(x) for x in request.POST.getlist("jobs")} if request.method == "POST" else preselected
    )
    form = DispatchForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        jobs = [j for j in ready if j.pk in selected]
        if not jobs:
            form.add_error(None, "Tick at least one fan to put in this dispatch.")
        else:
            try:
                dispatch = services.create_dispatch(request.user, jobs, form.cleaned_data)
            except WorkflowError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request, f"{dispatch.dispatch_no} created — {len(jobs)} fan(s) dispatched."
                )
                return redirect("service:dispatch_detail", dispatch.pk)
    return render(
        request,
        "service/dispatch_new.html",
        {"form": form, "groups": groups.values(), "selected": selected},
    )


@feature_required("dispatch.view")
def dispatch_detail(request, pk):
    dispatch = get_object_or_404(Dispatch.objects.select_related("courier", "dispatched_by"), pk=pk)
    lines = dispatch.lines.select_related("job_unit__product", "job_unit__inward")
    live = not dispatch.is_cancelled
    open_jobs = [
        line.job_unit
        for line in lines
        if line.job_unit.current_status in (Status.DISPATCHED, Status.CLOSED)
    ]
    return render(
        request,
        "service/dispatch_detail.html",
        {
            "dispatch": dispatch,
            "lines": lines,
            # Logistics can cancel a dispatch (entered by mistake) while its fans are still
            # dispatched / closed by it.
            "can_cancel": can(request.user, "dispatch.book") and bool(open_jobs) and live,
        },
    )


@feature_required("dispatch.book")
def dispatch_cancel(request, pk):
    dispatch = get_object_or_404(Dispatch, pk=pk)
    form = CancelForm(request.POST or None)
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.cancel_dispatch(dispatch, request.user, d["reason"]),
        success_message=f"{dispatch.dispatch_no} cancelled — fans are back on the dispatch list.",
        success_url=f"/dispatch/{dispatch.pk}/",
        title="Cancel dispatch",
        subtitle=dispatch.dispatch_no,
        intro=(
            "Use this if the dispatch was entered by mistake. The record stays, marked cancelled."
        ),
        button_label="Cancel dispatch",
        button_class="btn-danger",
    )
