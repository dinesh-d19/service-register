"""Business operations. Views call these; they never change models directly.

Every function takes the acting `user`, checks the role (the model-layer permission check —
views check too), does its work inside one transaction, and moves the status only through
service.workflow.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from accounts.roles import can, coordinates_jobs
from core.notify import notify, person
from core.numbering import next_number
from masters import catalog
from masters.models import Sender, SpareSource

from . import workflow
from .constants import (
    AWAITING_DIAGNOSIS_TEXT,
    Billing,
    EstimateResponse,
    HoldReason,
    LineBilling,
    Outcome,
    ReceiptKind,
    ReceiptStatus,
    ReplacementItem,
    Status,
)
from .models import (
    Diagnosis,
    Dispatch,
    DispatchLine,
    Estimate,
    Inward,
    JobUnit,
    Payment,
    SpareIssue,
    SpareReceipt,
    SpareReceiptLine,
)
from .workflow import InvalidTransition, NotPermitted, TransitionBlocked, WorkflowError


def _require(user, *features):
    """The user's roles must grant one of `features` (accounts/features.py)."""
    if not can(user, *features):
        raise NotPermitted("Your role does not allow this action.")


# --- Inward -----------------------------------------------------------------


def upsert_sender(user, *, sender_type, name, mobile, city="", address=""):
    """Find the sender by mobile number and refresh their details, or create them."""
    sender = Sender.objects.filter(mobile=mobile).order_by("-updated_at").first()
    if sender is None:
        sender = Sender(mobile=mobile)
    sender.sender_type = sender_type
    sender.name = name
    if city:
        sender.city = city
    if address:
        sender.address = address
    sender.is_active = True
    sender.stamp(user)
    sender.save()
    return sender


def _next_job_no():
    """The next free job number (FW00001…). Numbers already on a job or an inward are skipped."""
    return next_number(
        "job",
        taken=lambda n: (
            JobUnit.objects.filter(job_no=n).exists() or Inward.objects.filter(inward_no=n).exists()
        ),
    )


def create_inward(user, inward_data, job_rows):
    """Log a box arrival. Every row in job_rows is one physical fan -> one JobUnit.

    Each fan goes straight into the shared workshop pool ("in workshop – awaiting diagnosis");
    any technician can pick it up from the Workshop page.
    """
    _require(user, "desk.inward")
    if not job_rows:
        raise WorkflowError("Add at least one fan.")

    with transaction.atomic():
        data = dict(inward_data)
        sender = upsert_sender(
            user,
            sender_type=data["sender_type"],
            name=data["sender_name"],
            mobile=data["sender_mobile"],
            city=data.get("sender_city", ""),
        )
        inward = Inward(sender=sender, **data)
        # The inward takes its first fan's job number (FW00007), so both read the same way.
        first_no = _next_job_no()
        inward.inward_no = first_no
        inward.stamp(user)
        inward.save()

        # The fans go into the queue of the coordinator entering them (16 Oct 2026); an
        # admin's entries stay shared.
        owner = user if coordinates_jobs(user) else None
        for index, row in enumerate(job_rows):
            row = dict(row)
            if not (row.get("reported_issue") or "").strip():
                row["reported_issue"] = AWAITING_DIAGNOSIS_TEXT
            job = JobUnit(inward=inward, assigned_coordinator=owner, **row)
            if not job.sweep_size:
                job.sweep_size = job.product.sweep_size
            job.job_no = first_no if index == 0 else _next_job_no()
            job.stamp(user)
            job.save()
            workflow.record_creation(job, user, f"Inward {inward.inward_no}")
            workflow.transition(job, Status.PENDING_INSPECTION, user, "Sent to workshop")
        # Workshop technicians: new fans to diagnose.
        jobs = list(inward.jobs.select_related("product").order_by("id"))
        if len(jobs) == 1:
            text = (
                f"New inward {jobs[0].job_no} ({jobs[0].product}) received and awaiting diagnosis."
            )
        else:
            models = ", ".join(str(j.product) for j in jobs[:3]) + (", …" if len(jobs) > 3 else "")
            text = (
                f"New inward {inward.inward_no}: {len(jobs)} fans ({models}) received and "
                "awaiting diagnosis."
            )
        notify("workshop.diagnose", text, "/workshop/?stage=diagnose", actor=user)
    return inward


def take_over_job(job, user):
    """Cover duty (16 Oct 2026): move a teammate's job (or a shared one) into this
    coordinator's queue. Its notices go to them from now on; the timeline says who had it."""
    _require(user, "desk.manage_jobs")
    if not coordinates_jobs(user):
        raise NotPermitted("Only a service coordinator can take a job into their queue.")
    if not job.is_open:
        raise InvalidTransition(f"{job.display_no} is finished; there is nothing to take over.")
    with transaction.atomic():
        workflow.lock(job)
        before = job.assigned_coordinator
        if before == user:
            raise InvalidTransition(f"{job.display_no} is already in your queue.")
        job.assigned_coordinator = user
        job.stamp(user)
        job.save()
        if before:
            note = f"Job reassigned from {person(before)} to {person(user)} via Absentee Coverage."
        else:
            note = f"Job taken into {person(user)}'s queue (it was shared)."
        workflow.record_note(job, user, note)
    return job


SENDER_FIELDS = ("sender_type", "sender_name", "sender_mobile", "sender_city")


def update_job_details(job, user, data, inward_data=None):
    """Correct desk-entered details (warranty, priority, notes...). inward_data corrects the
    inward the fan came in on (sender, courier, docket...) — shared by every fan in it."""
    _require(user, "desk.manage_jobs")
    if not job.is_open:
        raise InvalidTransition("Closed jobs cannot be edited.")
    with transaction.atomic():
        workflow.lock(job)
        for field, value in data.items():
            setattr(job, field, value)
        job.stamp(user)
        job.save()
        if inward_data:
            inward = Inward.objects.select_for_update().get(pk=job.inward_id)
            for field, value in inward_data.items():
                setattr(inward, field, value)
            if any(f in inward_data for f in SENDER_FIELDS):
                # The sender master follows (a new mobile finds or makes that sender).
                inward.sender = upsert_sender(
                    user,
                    sender_type=inward.sender_type,
                    name=inward.sender_name,
                    mobile=inward.sender_mobile,
                    city=inward.sender_city,
                )
            inward.stamp(user)
            inward.save()
            job.inward = inward
    return job


# --- Technician: diagnosis --------------------------------------------------

NEXT_STATUS_FOR_OUTCOME = {
    Outcome.REPAIRABLE_NO_SPARES: Status.UNDER_REPAIR,
    Outcome.REPAIRABLE_SPARES: Status.SPARES_REQUESTED,
    Outcome.BEYOND_REPAIR: Status.BEYOND_REPAIR,
    Outcome.REPLACEMENT: Status.REPLACEMENT_PENDING,  # the desk approves, then the store
    Outcome.NO_FAULT: Status.REPAIR_COMPLETED,  # still packed by the store
}

# Statuses from which the technician can (re)do the diagnosis.
DIAGNOSABLE_STATUSES = (
    Status.RECEIVED,  # created before the shared pool existed
    Status.PENDING_INSPECTION,
    Status.UNDER_DIAGNOSIS,
    Status.SPARES_REQUESTED,  # list not yet approved by the desk — can still be changed
    Status.REPLACEMENT_PENDING,  # replacement not yet approved by the desk
    Status.DIAGNOSED,  # left over from the earlier flow
    Status.UNDER_REPAIR,
)


def _pick_up(job, user):
    """Note which technician took the job from the shared pool (history, not assignment)."""
    if job.assigned_technician_id is None and can(user, "workshop.diagnose"):
        job.assigned_technician = user


def start_diagnosis(job, user):
    _pick_up(job, user)
    return workflow.transition(
        job, Status.UNDER_DIAGNOSIS, user, f"Picked up from the workshop pool by {user}"
    )


def record_diagnosis(
    job,
    user,
    *,
    fault_description,
    outcome,
    estimated_labour_hours=None,
    spare_lines=(),
    work_done="",
    replacement=ReplacementItem.FULL_FAN,
    replacement_remarks="",
):
    """Save the technician's finding and move the job on (Steps 3–5 in one go).

    replacement: for outcome "replacement", what it is for (16 Oct 2026) — the entire fan, or
    parts (ReplacementItem.PART): then spare_lines are those parts, and they become a
    replacement receipt. replacement_remarks: the technician's note on it.

    spare_lines: iterable of (spare, qty, remarks). Required when outcome is spares_needed;
    they become a numbered spares receipt straight away (status 'receipt raised'). A spare
    given as a plain name (or code) is a part the technician typed in: masters.catalog.learn
    finds it or adds it to the catalogue in the same transaction, so it's offered next time.
    work_done: with outcome no_spares, marks the repair complete in the same step — the
    shortcut straight to Repair Completed.
    """
    spare_lines = [line for line in spare_lines if line[1] and line[1] > 0]
    if outcome == Outcome.REPAIRABLE_SPARES and not spare_lines:
        raise TransitionBlocked("List at least one spare part with a quantity.")
    replace_parts = outcome == Outcome.REPLACEMENT and replacement == ReplacementItem.PART
    if replace_parts and not spare_lines:
        raise TransitionBlocked("Add at least one part to replace.")

    with transaction.atomic():
        if (
            job.current_status in DIAGNOSABLE_STATUSES
            and job.current_status != Status.UNDER_DIAGNOSIS
        ):
            start_diagnosis(job, user)
        if job.current_status != Status.UNDER_DIAGNOSIS:
            raise InvalidTransition(
                f"{job.display_no} is {job.get_current_status_display()} — "
                "it cannot be diagnosed now."
            )

        _pick_up(job, user)  # saved with the status change below
        diagnosis = Diagnosis(
            job_unit=job,
            technician=user,
            fault_description=fault_description,
            outcome=outcome,
            estimated_labour_hours=estimated_labour_hours,
        )
        diagnosis.stamp(user)
        diagnosis.save()

        # A new diagnosis replaces any spares receipt the desk has not approved yet.
        # The old receipt stays on record as cancelled (its number is never reused).
        for old in job.receipts.filter(status__in=[ReceiptStatus.DRAFT, ReceiptStatus.RAISED]):
            old.status = ReceiptStatus.CANCELLED
            old.remarks = "Replaced by a newer diagnosis"
            old.stamp(user)
            old.save()

        remarks = Outcome(outcome).label
        # What a replacement is for, saved with the status change (cleared otherwise).
        job.replacement_item_type = replacement if outcome == Outcome.REPLACEMENT else ""
        job.replacement_part_name = ""
        note = " ".join((replacement_remarks or "").split())[:200]
        job.replacement_remarks = note if outcome == Outcome.REPLACEMENT else ""
        replacing = outcome == Outcome.REPLACEMENT
        if outcome == Outcome.REPAIRABLE_SPARES or replacing:
            # The spares list — or a replacement receipt (16 Oct 2026): the parts it is for,
            # or, with no lines, the entire fan (19 Oct 2026). In the job's spares, on a
            # requisition slip, approved with the replacement and issued by the store with it.
            if replacing and not replace_parts:
                spare_lines = []
            receipt = SpareReceipt(
                job_unit=job,
                kind=ReceiptKind.REPLACEMENT if replacing else ReceiptKind.SPARES,
                remarks=job.replacement_remarks,
                receipt_no=next_number("receipt"),
                listed_by_technician=user,
                raised_by=user,
                raised_at=timezone.now(),
                status=ReceiptStatus.RAISED,
            )
            receipt.stamp(user)
            receipt.save()
            names = []
            for spare, qty, line_remarks in spare_lines:
                if isinstance(spare, str):  # typed in: find it or add it to the catalogue
                    spare = catalog.learn(
                        spare, user, source=SpareSource.DIAGNOSIS, learned_from=job.job_no
                    )
                line = SpareReceiptLine(
                    receipt=receipt,
                    spare=spare,
                    qty_required=qty,
                    qty_approved=qty,
                    unit_rate=spare.standard_rate,
                    remarks=line_remarks or ("Replacement" if replace_parts else ""),
                )
                line.stamp(user)
                line.save()
                many = f" ×{Decimal(qty).normalize():f}" if qty != 1 else ""
                names.append(spare.spare_name + many)
            if replace_parts:
                # "Capacitor 1.8uF, Remote ×2": shown wherever the request is.
                job.replacement_part_name = ", ".join(names)[:150]
                remarks = f"{remarks}: {job.replacement_part_name}"
            elif replacing:
                remarks = f"{remarks}: {job.replacement_item}"
            else:
                remarks = f"Spares listed — receipt {receipt.receipt_no} raised"
        if job.replacement_remarks:
            remarks = f"{remarks} — {job.replacement_remarks}"

        workflow.transition(job, NEXT_STATUS_FOR_OUTCOME[outcome], user, remarks)
        if outcome == Outcome.REPAIRABLE_SPARES:  # the store gets a heads-up
            notify(
                "store.issue",
                f"Spare request {job.job_no} raised by {person(user)} for {job.product}.",
                "/store/spares/",
                actor=user,
            )
        elif outcome == Outcome.NO_FAULT:  # straight to store packing
            _ready_for_packing(job, user)

        if outcome == Outcome.REPAIRABLE_NO_SPARES and work_done.strip():
            complete_repair(job, user, work_done=work_done)
    return diagnosis


# --- Desk: estimate, payment, spares receipt ----------------------------------


def suggested_spares_amount(job):
    receipt = job.receipts.filter(status=ReceiptStatus.RAISED).first()
    if receipt is None:
        return Decimal("0.00")
    total = sum(
        ((line.unit_rate or 0) * line.qty_required for line in receipt.lines.all()),
        Decimal("0.00"),
    )
    return total.quantize(Decimal("0.01"))


def create_estimate(
    job, user, *, spares_amount, labour_amount, tax_amount, shared_on=None, remarks=""
):
    _require(user, "desk.estimates")
    with transaction.atomic():
        estimate = Estimate(
            job_unit=job,
            spares_amount=spares_amount,
            labour_amount=labour_amount,
            tax_amount=tax_amount,
            shared_on=shared_on or timezone.localdate(),
            remarks=remarks,
        )
        estimate.stamp(user)
        estimate.save()
        workflow.transition(
            job,
            Status.AWAITING_ESTIMATE_APPROVAL,
            user,
            f"Estimate ₹{estimate.total_amount} shared with customer",
        )
    return estimate


def record_estimate_response(job, user, *, approved, responded_on=None, remarks=""):
    _require(user, "desk.estimates")
    estimate = job.latest_estimate
    if estimate is None or estimate.customer_response != EstimateResponse.PENDING:
        raise WorkflowError("There is no estimate waiting for a response.")
    with transaction.atomic():
        estimate.customer_response = (
            EstimateResponse.APPROVED if approved else EstimateResponse.DECLINED
        )
        estimate.responded_on = responded_on or timezone.localdate()
        if remarks:
            estimate.remarks = remarks
        estimate.stamp(user)
        estimate.save()
        if approved:
            workflow.transition(job, Status.AWAITING_PAYMENT, user, "Customer approved estimate")
        else:
            for receipt in job.receipts.filter(status=ReceiptStatus.RAISED):
                receipt.status = ReceiptStatus.CANCELLED
                receipt.remarks = "Customer declined the estimate"
                receipt.stamp(user)
                receipt.save()
            workflow.transition(
                job,
                Status.RETURNED_UNREPAIRED,
                user,
                f"Customer declined estimate. {remarks}".strip(),
            )
    return estimate


def record_payment(job, user, *, amount, mode, reference_no="", received_on=None):
    _require(user, "desk.estimates", "desk.approve_spares")
    if amount is None or amount <= 0:
        raise WorkflowError("Enter the amount received.")
    if not job.is_open:
        raise InvalidTransition("This job is closed.")
    with transaction.atomic():
        payment = Payment(
            job_unit=job,
            amount=amount,
            mode=mode,
            reference_no=reference_no,
            received_on=received_on or timezone.localdate(),
            recorded_by=user,
        )
        payment.stamp(user)
        payment.save()
        note = f"₹{amount} received ({payment.get_mode_display()})"
        # A job held for payment resumes by itself once the money is in.
        if job.current_status == Status.ON_HOLD and job.held_from_status == Status.AWAITING_PAYMENT:
            workflow.release_hold(job, user, "Payment received — hold released")
        if job.current_status == Status.AWAITING_PAYMENT:
            workflow.transition(job, Status.PAYMENT_RECEIVED, user, note)
    return payment


def approve_receipt(job, user, *, approved_qty=None, remarks=""):
    """Desk approves the technician's raised receipt and sends it to the store.

    approved_qty: optional {line_id: qty} to approve less than the technician asked for.
    Rule 1 (payment gate) and rule 3 (real lines) are enforced by the workflow guard.
    """
    _require(user, "desk.approve_spares")
    with transaction.atomic():
        receipt = job.receipts.filter(status=ReceiptStatus.RAISED).first()
        if receipt is None:
            raise WorkflowError("There is no raised spares receipt to approve.")
        for line in receipt.lines.select_related("spare"):
            if approved_qty and line.pk in approved_qty:
                qty = approved_qty[line.pk]
                if qty < 0 or qty > line.qty_required:
                    raise WorkflowError(
                        f"{line.spare.spare_name}: approve between 0 and {line.qty_required}."
                    )
                line.qty_approved = qty
                line.stamp(user)
                line.save()
        workflow.transition(
            job,
            Status.RECEIPT_APPROVED,
            user,
            f"Receipt {receipt.receipt_no} approved — sent to store"
            + (f" · {job.get_billing_display()}" if job.billing in BILLING_NOTED else ""),
        )
        receipt.approved_by = user
        receipt.approved_at = timezone.now()
        receipt.status = ReceiptStatus.APPROVED
        if remarks:
            receipt.remarks = remarks
        receipt.stamp(user)
        receipt.save()
    return receipt


# Billing worth a word in the status history (the plain cases need none).
BILLING_NOTED = (Billing.PARTIAL, Billing.WAIVED)


def billing_for_lines(job, charged_any, covered_any):
    """The job-level billing implied by its spares lines, and what that needs from the desk.

    In-warranty fan: all covered → no charge (""), anything chargeable → PARTIAL (reason).
    Chargeable fan: all chargeable → FULL; anything covered free is a concession → PARTIAL
    (some covered) or WAIVED (all covered), needing a reason and who approved it.
    Returns (billing, needs_reason, needs_approver).
    """
    if job.is_chargeable:
        if not covered_any:
            return Billing.FULL, False, False
        return (Billing.PARTIAL if charged_any else Billing.WAIVED), True, True
    if charged_any:
        return Billing.PARTIAL, True, False
    return "", False, False


def approve_spares_request(
    job,
    user,
    *,
    approved_qty=None,
    line_billing=None,
    remarks="",
    payment=None,
    billing_reason="",
    waived_by="",
):
    """Desk approves the technician's spares request; the job then lands in the store's queue.

    line_billing: {line_id: (LineBilling, unit_rate)} — each part Covered (FOC) or Chargeable
    at a unit rate. Only chargeable lines are paid for: the total is their rate × approved qty.
    The job's billing (constants.Billing) follows from the lines (billing_for_lines); a partial
    charge needs a reason, and covering parts free on a chargeable fan needs who approved it.
    payment: {amount, mode, reference_no, received_on} — required when something is charged
    and nothing has been paid yet; recorded first so the payment gate (rule 1) passes.
    """
    reason = " ".join((billing_reason or "").split())[:255]
    waived_by = " ".join((waived_by or "").split())[:80]
    approved_qty = approved_qty or {}
    line_billing = line_billing or {}
    receipt = job.receipts.filter(status=ReceiptStatus.RAISED).first()
    if receipt is None:
        raise WorkflowError("There is no raised spares receipt to approve.")
    lines = list(receipt.lines.select_related("spare"))
    total = Decimal("0.00")
    charged_any = covered_any = False
    for line in lines:
        qty = approved_qty.get(line.pk, line.qty_approved)
        billing, rate = line_billing.get(line.pk, (None, None))
        if billing is None:  # not given: covered on a warranty fan, else chargeable at its rate
            billing = LineBilling.CHARGEABLE if job.is_chargeable else LineBilling.FOC
            rate = line.unit_rate or line.spare.standard_rate
        if billing == LineBilling.CHARGEABLE:
            if qty > 0 and not (rate and rate > 0):
                raise WorkflowError(f"{line.spare.spare_name}: enter the price to charge.")
            total += (rate or 0) * qty
            charged_any = charged_any or qty > 0
        else:
            rate = line.unit_rate
            covered_any = covered_any or qty > 0
        line.billing, line.unit_rate = billing, rate
    billing, needs_reason, needs_approver = billing_for_lines(job, charged_any, covered_any)
    if needs_reason and not reason:
        raise WorkflowError("Give the reason for the charge / free parts.")
    if needs_approver and not waived_by:
        raise WorkflowError("Enter who approved covering parts free on a chargeable fan.")
    if total > 0 and not payment and not job.payments.exists():
        raise WorkflowError(f"Record the payment for the chargeable parts (₹{total:.2f}).")
    with transaction.atomic():
        for line in lines:
            line.stamp(user)
            line.save()
        job.billing = billing
        job.billing_reason = reason if needs_reason else ""
        job.waived_by = waived_by if needs_approver else ""
        job.stamp(user)
        job.save()
        if payment and total > 0:
            record_payment(job, user, **payment)
        note = remarks
        if billing in BILLING_NOTED:
            by = f" (approved by {waived_by})" if waived_by else ""
            note = f"{Billing(billing).label}{by}: {reason}" + (f" · {remarks}" if remarks else "")
        return approve_receipt(job, user, approved_qty=approved_qty, remarks=note)


# --- Store --------------------------------------------------------------------


def issue_spares(receipt, user):
    """Store hands over every approved line. The job moves on only when the technician
    acknowledges (see acknowledge_issue)."""
    _require(user, "store.issue")
    job = receipt.job_unit
    with transaction.atomic():
        workflow.lock(job)
        receipt.refresh_from_db()
        if (
            job.current_status != Status.RECEIPT_APPROVED
            or receipt.status != ReceiptStatus.APPROVED
        ):
            raise InvalidTransition(f"Receipt {receipt.receipt_no} is not waiting to be issued.")
        if receipt.issues.filter(acknowledged_at__isnull=True).exists():
            raise InvalidTransition("These parts were already issued; waiting for the technician.")
        for line in receipt.lines.all():
            line.qty_issued = line.qty_approved
            line.stamp(user)
            line.save()
        issue = SpareIssue(
            issue_no=next_number("issue"),
            receipt=receipt,
            issued_by=user,
            issued_at=timezone.now(),
        )
        issue.stamp(user)
        issue.save()
    return issue


def report_shortage(receipt, user, *, short_line_ids, remarks=""):
    """Parts not in store: hold the job (reason: awaiting procurement) until they arrive."""
    _require(user, "store.issue")
    lines = [line for line in receipt.lines.select_related("spare") if line.pk in short_line_ids]
    if not lines:
        raise WorkflowError("Tick the parts that are not available.")
    names = ", ".join(f"{line.spare.spare_name} ×{line.qty_approved.normalize()}" for line in lines)
    note = f"Not in store: {names}"
    if remarks:
        note += f". {remarks}"
    return workflow.put_on_hold(receipt.job_unit, HoldReason.SPARE, user, note)


def replacement_shortage(job, user, remarks=""):
    """No replacement fan in store: hold the job (awaiting procurement) until one arrives;
    releasing it brings it back to the store's To issue list."""
    _require(user, "store.issue")
    if job.current_status != Status.REPLACEMENT_REQUESTED:
        raise InvalidTransition(f"{job.display_no} is not waiting for a replacement.")
    item = job.replacement_part_name if job.replaces_part else job.product
    note = f"Replacement not in store: {item}"
    if remarks.strip():
        note += f". {remarks.strip()}"
    return workflow.put_on_hold(job, HoldReason.SPARE, user, note)


def acknowledge_issue(issue, user):
    """Technician confirms they physically received the parts (replaces the signature)."""
    job = issue.receipt.job_unit
    with transaction.atomic():
        if issue.acknowledged_at:
            raise InvalidTransition("Already acknowledged.")
        issue.received_by_technician = user
        issue.acknowledged_at = timezone.now()
        issue.stamp(user)
        issue.save()
        receipt = issue.receipt
        receipt.status = ReceiptStatus.ISSUED
        receipt.stamp(user)
        receipt.save()
        workflow.transition(job, Status.SPARES_ISSUED, user, f"Parts received ({issue.issue_no})")
        workflow.transition(job, Status.UNDER_REPAIR, user, "Repair started")
    return issue


def confirm_returns(receipt, user):
    _require(user, "store.returns")
    if receipt.return_confirmed_at:
        raise WorkflowError("Returns already confirmed.")
    receipt.return_confirmed_by = user
    receipt.return_confirmed_at = timezone.now()
    receipt.stamp(user)
    receipt.save()
    return receipt


# --- Technician: repair ---------------------------------------------------------


def complete_repair(job, user, *, work_done, returned_qty=None):
    """Repair done and tested at the bench. returned_qty: {line_id: unused qty handed back}.
    Stops at REPAIR_COMPLETED: mark_packed() then hands the fan to logistics."""
    returned_qty = returned_qty or {}
    with transaction.atomic():
        lines = SpareReceiptLine.objects.filter(
            receipt__job_unit=job, receipt__status=ReceiptStatus.ISSUED
        )
        for line in lines:
            qty = returned_qty.get(line.pk, Decimal("0"))
            if qty < 0 or qty > line.qty_issued:
                raise WorkflowError(
                    f"{line.spare.spare_name}: return between 0 and {line.qty_issued}."
                )
            if qty != line.qty_returned:
                line.qty_returned = qty
                line.stamp(user)
                line.save()
        job.work_done = work_done.strip()
        job.repair_completed_at = timezone.now()
        workflow.transition(job, Status.REPAIR_COMPLETED, user, "Repair completed and tested")
        _ready_for_packing(job, user)
    return job


def _ready_for_packing(job, user):
    notify("store.pack", f"Job {job.job_no} is ready for packing.", "/store/packing/", actor=user)


def mark_packed(job, user):
    """The store has checked the repaired (or replacement) fan and packed it: it goes to the
    desk for review (PACKED)."""
    with transaction.atomic():
        workflow.transition(job, Status.PACKED, user, "Packed at store")
        notify(
            "desk.manage_jobs",
            f"Job {job.job_no} has been packed and is ready for review.",
            f"/jobs/{job.pk}/",
            actor=user,
            only=job.assigned_coordinator,  # the job's coordinator, if it has one
        )
    return job


def send_to_dispatch(job, user):
    """The desk has reviewed the packed fan: it moves to READY_FOR_DISPATCH and shows up in
    the logistics team's dispatch queue."""
    return workflow.transition(job, Status.READY_FOR_DISPATCH, user, "Reviewed — ready to dispatch")


def _replacement_receipt(job, *statuses):
    """The job's live replacement receipt (a part replacement), if any."""
    return (
        job.receipts.filter(kind=ReceiptKind.REPLACEMENT, status__in=statuses)
        .order_by("-id")
        .first()
    )


def replacement_charge(job):
    """A suggested price for a part replacement: its parts at their list rates (0 = unknown,
    as for a whole fan)."""
    receipt = _replacement_receipt(job, ReceiptStatus.RAISED, ReceiptStatus.APPROVED)
    if receipt is None:
        return Decimal("0.00")
    total = sum(
        (
            (line.unit_rate or line.spare.standard_rate or 0) * line.qty_required
            for line in receipt.lines.select_related("spare")
        ),
        Decimal("0.00"),
    )
    return total.quantize(Decimal("0.01"))


def approve_replacement(job, user, *, payment=None):
    """The desk approves the technician's replacement request: it goes to the store's To issue
    list, with its replacement receipt approved. (Declining = "Return as it is",
    mark_returned_unrepaired.)

    A chargeable fan is paid for first, as spares are (rule 1, 23 Oct 2026): payment is
    {amount, mode, reference_no, received_on}, recorded with the approval, unless the job was
    already paid for."""
    if job.needs_payment and not payment and not job.payments.exists():
        raise WorkflowError("Record the customer's payment for the replacement first.")
    with transaction.atomic():
        if payment:
            record_payment(job, user, **payment)
        workflow.transition(
            job, Status.REPLACEMENT_REQUESTED, user, "Replacement approved — sent to the store"
        )
        receipt = _replacement_receipt(job, ReceiptStatus.RAISED)
        if receipt:
            receipt.status = ReceiptStatus.APPROVED
            receipt.approved_by = user
            receipt.approved_at = timezone.now()
            receipt.stamp(user)
            receipt.save()
    return job


def issue_replacement(job, user, *, product=None, remarks=""):
    """The store hands out the replacement — the part named by the technician, or a whole fan
    (`product`, the model handed out) — and it goes to packing."""
    _require(user, "store.issue")
    if not job.replaces_part and product is None:
        raise TransitionBlocked("Choose the replacement fan model.")
    with transaction.atomic():
        job.replacement_issued_at = timezone.now()
        if job.replaces_part:
            note = f"Replacement part issued: {job.replacement_part_name}"
        else:
            job.replacement_product = product
            note = f"Replacement issued: {product}"
        receipt = _replacement_receipt(job, ReceiptStatus.APPROVED)
        if receipt:  # handed out for packing: no technician to confirm
            for line in receipt.lines.all():
                line.qty_issued = line.qty_approved
                line.stamp(user)
                line.save()
            issue = SpareIssue(
                issue_no=next_number("issue"),
                receipt=receipt,
                issued_by=user,
                issued_at=job.replacement_issued_at,
                acknowledged_at=job.replacement_issued_at,
            )
            issue.stamp(user)
            issue.save()
            receipt.status = ReceiptStatus.ISSUED
            receipt.stamp(user)
            receipt.save()
            note += f" ({receipt.receipt_no})"
        if remarks.strip():
            note += f" — {remarks.strip()}"
        workflow.transition(job, Status.REPLACEMENT_ISSUED, user, note)
        _ready_for_packing(job, user)
    return job


# --- Desk: dispatch and close -----------------------------------------------------


def mark_returned_unrepaired(job, user, remarks=""):
    with transaction.atomic():
        workflow.transition(job, Status.RETURNED_UNREPAIRED, user, remarks or "Return unrepaired")
        # A part replacement declined (or withdrawn): its receipt is cancelled, not issued.
        receipt = _replacement_receipt(job, ReceiptStatus.RAISED, ReceiptStatus.APPROVED)
        if receipt:
            receipt.status = ReceiptStatus.CANCELLED
            receipt.remarks = "Returned as it is — replacement not needed"
            receipt.stamp(user)
            receipt.save()
        # Likewise a spares request nobody paid for (returned from Awaiting payment): it is
        # cancelled, as when the customer declines the estimate.
        for receipt in job.receipts.filter(status=ReceiptStatus.RAISED):
            receipt.status = ReceiptStatus.CANCELLED
            receipt.remarks = "Returned as it is — spares not needed"
            receipt.stamp(user)
            receipt.save()
    return job


def create_dispatch(user, jobs, data):
    _require(user, "dispatch.book")
    jobs = list(jobs)
    if not jobs:
        raise WorkflowError("Pick at least one fan to dispatch.")
    with transaction.atomic():
        dispatch = Dispatch(dispatched_by=user, **data)
        dispatch.dispatch_no = next_number("dispatch", dispatch.dispatch_date)
        dispatch.stamp(user)
        dispatch.save()
        for job in jobs:
            line = DispatchLine(dispatch=dispatch, job_unit=job)
            line.stamp(user)
            line.save()
            job.dispatched_date = dispatch.dispatch_date  # its age stops here
            workflow.transition(job, Status.DISPATCHED, user, f"Dispatch {dispatch.dispatch_no}")
            # Dispatched = done: the job closes in the same step.
            workflow.transition(job, Status.CLOSED, user, "Closed on dispatch")
    return dispatch


def cancel_dispatch(dispatch, user, reason):
    _require(user, "dispatch.book")
    if dispatch.is_cancelled:
        raise WorkflowError("This dispatch is already cancelled.")
    if not reason.strip():
        raise WorkflowError("Give a reason for cancelling.")
    with transaction.atomic():
        dispatch.is_cancelled = True
        dispatch.cancel_reason = reason.strip()
        dispatch.stamp(user)
        dispatch.save()
        for line in dispatch.lines.select_related("job_unit"):
            job = line.job_unit
            # Dispatch closes the job, so it is normally Closed here (Dispatched for
            # dispatches made before 13 Oct 2026).
            if job.current_status not in (Status.DISPATCHED, Status.CLOSED):
                raise InvalidTransition(
                    f"{job.display_no} is already {job.get_current_status_display()}; "
                    "the dispatch cannot be cancelled."
                )
            before = (
                job.status_history.filter(to_status=Status.DISPATCHED)
                .order_by("-changed_at", "-id")
                .first()
                .from_status
            )
            job.dispatched_date = None  # back with us: the age counts on
            workflow.transition(
                job, before, user, f"Dispatch {dispatch.dispatch_no} cancelled: {reason}"
            )
    return dispatch


def close_job(job, user, remarks=""):
    """Close a dispatched job by hand — only for jobs dispatched before dispatching closed them
    automatically (13 Oct 2026); there is no button for it any more."""
    return workflow.transition(job, Status.CLOSED, user, remarks or "Closed")


def cancel_job(job, user, reason):
    if not reason or not reason.strip():
        raise WorkflowError("Give a reason for cancelling.")
    with transaction.atomic():
        workflow.cancel(job, user, reason)
        for receipt in job.receipts.filter(
            status__in=[ReceiptStatus.DRAFT, ReceiptStatus.RAISED, ReceiptStatus.APPROVED]
        ):
            receipt.status = ReceiptStatus.CANCELLED
            receipt.remarks = f"Job cancelled: {reason}"
            receipt.stamp(user)
            receipt.save()
    return job
