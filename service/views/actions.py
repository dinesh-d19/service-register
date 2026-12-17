"""Desk actions on a single job, each shown in the HTMX modal."""

import datetime
from urllib.parse import urldefrag

from django.contrib import messages
from django.http import Http404
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from accounts.permissions import feature_required
from accounts.roles import can

from .. import services, workflow
from ..constants import HoldReason, ReceiptStatus, Status
from ..forms import (
    CancelForm,
    EstimateForm,
    EstimateResponseForm,
    HoldForm,
    JobDetailsForm,
    PaymentForm,
    RemarksForm,
    ReplacementApprovalForm,
    SparesApprovalForm,
)
from .helpers import get_job, go, modal_action


def _job_url(job):
    return reverse("service:job_detail", args=[job.pk])


def _back(request, job):
    """Where to land after a modal step: the page it was opened from (e.g. the ops board or
    the dispatch screen) when that's on this site, else the job page."""
    current = request.htmx.current_url if request.htmx else None
    if current and url_has_allowed_host_and_scheme(current, {request.get_host()}):
        # Without the #tab: redirecting to the same address *with* its fragment only switches
        # tab in the browser — the page never reloads and the modal stays open (then a second
        # click finds the request already approved).
        return urldefrag(current).url
    return _job_url(job)


@feature_required("desk.manage_jobs")
def edit(request, pk):
    job = get_job(request, pk)
    # Sender, inward logistics and the fan, all in one window (16 Oct 2026).
    form = JobDetailsForm(request.POST or None, job=job)

    def perform(data):
        inward_changes, job_changes = form.changes()
        # Reload so the ModelForms' in-place edits don't leak into the service call.
        fresh = get_job(request, pk)
        services.update_job_details(fresh, request.user, job_changes, inward_changes)

    return modal_action(
        request,
        form=form,
        perform=perform,
        success_message="Details saved.",
        success_url=_job_url(job),
        title="Edit job details",
        # The inward takes its first fan's number; name it only when it differs.
        subtitle=job.display_no
        if job.inward.inward_no == job.job_no
        else f"{job.display_no} · inward {job.inward.inward_no}",
        body_template="service/partials/job_edit_form.html",
        modal_size="sm:max-w-3xl",
        fans_in_inward=job.inward.jobs.count(),
        yesterday=timezone.localdate() - datetime.timedelta(days=1),
    )


@feature_required("desk.manage_jobs", "store.issue")
def hold(request, pk):
    job = get_job(request, pk)
    initial = {
        "reason": HoldReason.PAYMENT if job.current_status == Status.AWAITING_PAYMENT else None
    }
    form = HoldForm(request.POST or None, initial=initial)
    return modal_action(
        request,
        form=form,
        perform=lambda d: workflow.put_on_hold(job, d["reason"], request.user, d["remarks"]),
        success_message=(
            f"{job.display_no} is on hold. It will resume at '{job.get_current_status_display()}'."
        ),
        success_url=_job_url(job),
        title="Put on hold",
        subtitle=f"Resumes at: {job.get_current_status_display()}",
        intro="The job stays on the pending list with this reason and its age.",
        button_label="Put on hold",
        button_class="btn-warning",
    )


@feature_required("desk.manage_jobs", "store.issue")
def release(request, pk):
    job = get_job(request, pk)
    if job.current_status != Status.ON_HOLD:
        raise Http404
    if not can(request.user, "desk.manage_jobs") and job.hold_reason != HoldReason.SPARE:
        raise Http404
    resume_at = Status(job.held_from_status).label
    form = RemarksForm(request.POST or None)
    return modal_action(
        request,
        form=form,
        perform=lambda d: workflow.release_hold(job, request.user, d["remarks"]),
        success_message=f"Hold released — back to '{resume_at}'.",
        success_url=_job_url(job),
        title="Release hold",
        subtitle=f"{job.get_hold_reason_display()} · {job.hold_remarks}",
        intro=f"The job goes back to '{resume_at}', exactly where it was held.",
        button_label="Release hold",
    )


@feature_required("desk.manage_jobs")
def cancel(request, pk):
    job = get_job(request, pk)
    form = CancelForm(request.POST or None)
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.cancel_job(job, request.user, d["reason"]),
        success_message=f"{job.display_no} cancelled.",
        success_url=_job_url(job),
        title="Cancel job",
        subtitle=job.display_no,
        intro=(
            "Use this for mistakes (duplicate entry, wrong box). "
            "The job stays visible as cancelled."
        ),
        button_label="Cancel job",
        button_class="btn-danger",
    )


@feature_required("desk.estimates")
def estimate(request, pk):
    job = get_job(request, pk)
    # Only a real suggestion is pre-filled; zero amounts start empty (0.00 placeholder) so
    # typing never lands after a "0".
    suggested = services.suggested_spares_amount(job)
    form = EstimateForm(
        request.POST or None,
        initial={"spares_amount": suggested or None},
    )
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.create_estimate(
            job,
            request.user,
            spares_amount=d["spares_amount"],
            labour_amount=d["labour_amount"],
            tax_amount=d["tax_amount"],
            shared_on=d["shared_on"],
            remarks=d["remarks"],
        ),
        success_message="Estimate saved. Waiting for the customer's answer.",
        success_url=_job_url(job),
        title="Estimate for customer",
        subtitle=f"{job.display_no} · chargeable",
        intro="Spares amount is pre-filled from standard rates of the technician's list.",
        button_label="Save estimate",
    )


@feature_required("desk.estimates")
def estimate_response(request, pk):
    job = get_job(request, pk)
    form = EstimateResponseForm(request.POST or None)
    est = job.latest_estimate
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.record_estimate_response(
            job,
            request.user,
            approved=d["response"] == "approved",
            responded_on=d["responded_on"],
            remarks=d["remarks"],
        ),
        success_message="Customer response recorded.",
        success_url=_back(request, job),  # back to the desk list when opened from a row
        title="Customer's answer",
        subtitle=f"Estimate ₹{est.total_amount}" if est else "",
        intro="If the customer declines, the fan is returned unrepaired.",
        body_template="service/partials/estimate_response_form.html",
    )


@feature_required("desk.estimates")
def payment(request, pk):
    job = get_job(request, pk)
    est = job.latest_estimate
    form = PaymentForm(
        request.POST or None, initial={"amount": (est.total_amount or None) if est else None}
    )
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.record_payment(
            job,
            request.user,
            amount=d["amount"],
            mode=d["mode"],
            reference_no=d["reference_no"],
            received_on=d["received_on"],
        ),
        success_message="Payment recorded.",
        # Back to where the popup was opened (e.g. the dispatch screen), else the job page.
        success_url=_back(request, job),
        title="Record payment",
        subtitle=job.display_no,
        button_label="Save payment",
    )


@feature_required("desk.approve_spares")
def receipt(request, pk):
    """Review the technician's spares request, take payment if chargeable, approve."""
    job = get_job(request, pk)
    requested = (
        job.receipts.filter(status=ReceiptStatus.RAISED).prefetch_related("lines__spare").first()
    )
    if requested is None:
        # Usually a second click after it was already approved: say so instead of erroring.
        messages.info(request, f"{job.display_no}: the spares request is already approved.")
        return go(request, _job_url(job))
    payments = list(job.payments.all())
    form = SparesApprovalForm(
        request.POST or None,
        lines=requested.lines.all(),
        job=job,
        # Money is taken here for the chargeable parts unless it was already paid (estimate).
        collect_payment=not payments,
    )
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.approve_spares_request(
            job,
            request.user,
            approved_qty=form.approved_qty(),
            line_billing=form.line_billing(),
            remarks=d["remarks"],
            payment=form.payment(),
            **form.billing_kwargs(),
        ),
        success_message="Spares request approved — it is now in the store's queue.",
        success_url=_back(request, job),
        title="Approve spares request",
        badge=f"Requested by {requested.listed_by_technician}",
        badge_tone="slate",
        subtitle=f"{job.display_no} • {job.product}",
        body_template="service/partials/receipt_approval_form.html",
        button_label="Approve spares request",
        button_class="btn-exec",
        modal_size="sm:max-w-lg",
        job=job,
        receipt=requested,
        payments=payments,
    )


@feature_required("desk.approve_spares")
def replacement_payment(request, pk):
    """Approve a replacement on a chargeable fan: take the customer's payment, then approve
    (23 Oct 2026). In-warranty replacements are approved in one click (desk.approve_replacement)."""
    job = get_job(request, pk)
    if job.current_status != Status.REPLACEMENT_PENDING:
        messages.info(request, f"{job.display_no}: the replacement is already approved.")
        return go(request, _job_url(job))
    paid = sum((p.amount for p in job.payments.all()), 0)
    charge = services.replacement_charge(job)
    form = ReplacementApprovalForm(
        request.POST or None, paid=bool(paid), initial={"amount": charge or None}
    )
    if paid:
        intro = f"Already paid ₹{paid:.2f} — approve to send it to the store."
    else:
        intro = (
            f"Chargeable fan: record the customer's payment for the replacement "
            f"({job.replacement_item}) to approve it."
        )
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.approve_replacement(job, request.user, payment=form.payment()),
        success_message=f"Replacement approved for {job.display_no} — sent to the store.",
        success_url=_back(request, job),
        title="Approve replacement",
        subtitle=f"{job.display_no} • {job.product}",
        intro=intro,
        button_label="Approve replacement",
        button_class="btn-exec",
    )


@feature_required("desk.manage_jobs")
def return_unrepaired(request, pk):
    job = get_job(request, pk)
    form = RemarksForm(request.POST or None)
    return modal_action(
        request,
        form=form,
        perform=lambda d: services.mark_returned_unrepaired(job, request.user, d["remarks"]),
        success_message=f"{job.display_no} will be returned unrepaired. Add it to a dispatch.",
        success_url=_back(request, job),
        title="Return as it is"
        if job.current_status in (Status.REPLACEMENT_PENDING, Status.REPLACEMENT_REQUESTED)
        else "Return unrepaired",
        subtitle=job.display_no,
        intro="Confirm the customer has been told. The fan then goes to the dispatch list.",
        button_label="Confirm",
    )
