"""The job status machine.

TRANSITIONS maps (from_status, to_status) to a Rule: which roles may make the move and an
optional guard. A guard returns None when the move is allowed, or a message explaining why
it is blocked. transition() is the ONLY code that changes JobUnit.current_status, and it
writes the StatusHistory row in the same database transaction.

Business operations (record a diagnosis, issue spares, ...) live in service/services.py and
call transition() after updating their own records.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from accounts import roles

from .constants import (
    FINAL_STATUSES,
    OPEN_STATUSES,
    HoldReason,
    Outcome,
    ReceiptStatus,
    Status,
    Warranty,
)
from .models import JobUnit, StatusHistory


class WorkflowError(Exception):
    """Base for every workflow refusal. The message is shown to the user as-is."""


class InvalidTransition(WorkflowError):
    pass


class TransitionBlocked(WorkflowError):
    pass


class NotPermitted(WorkflowError, PermissionDenied):
    pass


class StaleJob(WorkflowError):
    pass


Guard = Callable[[JobUnit, str], str | None]


@dataclass(frozen=True)
class Rule:
    features: frozenset  # any one of these (accounts/features.py) allows the move
    guard: Guard | None = None


# --- Guards ---------------------------------------------------------------
# Each returns None if the move is allowed, otherwise the reason it is blocked.


def _outcome_is(outcome):
    def guard(job, to):
        diagnosis = job.latest_diagnosis
        if diagnosis is None or diagnosis.outcome != outcome:
            return f"The latest diagnosis must be '{Outcome(outcome).label}'."

    return guard


def _spares_listed(job, to):
    error = _outcome_is(Outcome.REPAIRABLE_SPARES)(job, to)
    if error:
        return error
    if not job.receipts.filter(status=ReceiptStatus.RAISED, lines__isnull=False).exists():
        return "List at least one spare part."


def _chargeable_with_estimate(job, to):
    if job.warranty_status != Warranty.CHARGEABLE:
        return "Only chargeable fans need an estimate."
    estimate = job.latest_estimate
    if estimate is None or estimate.customer_response != "pending":
        return "Create the estimate first."
    if not job.receipts.filter(status=ReceiptStatus.RAISED).exists():
        return "There is no raised spares receipt to estimate."


def _estimate_response(response):
    def guard(job, to):
        estimate = job.latest_estimate
        if estimate is None or estimate.customer_response != response:
            return f"The customer's response to the estimate must be '{response}'."

    return guard


def _payment_exists(job, to):
    if not job.payments.exists():
        return "Record the payment first."


def _receipt_approvable(job, to):
    receipt = job.receipts.filter(status=ReceiptStatus.RAISED).first()
    if receipt is None:
        return "There is no raised spares receipt to approve."
    lines = list(receipt.lines.all())
    # Rule 3: a receipt with no lines, or nothing approved on any line, cannot be approved.
    if not lines:
        return "The spares receipt has no lines."
    if all(line.qty_approved <= 0 for line in lines):
        return "Approve a quantity on at least one line."
    # Rule 1 — the payment gate: spares that are charged for (a chargeable fan, or an
    # in-warranty fan's out-of-warranty part) are never released to the store until money is
    # recorded against the job. A manager's waiver (Billing.WAIVED) lifts it.
    if job.needs_payment and not job.payments.exists():
        return "Chargeable: record the payment (or a manager's waiver) before approving."


def _issue_acknowledged(job, to):
    # Rule 4: the store's issue alone is not enough — the technician must confirm receipt.
    if job.needs_payment and not job.payments.exists():
        return "Chargeable fan has no payment recorded."
    acknowledged = job.receipts.filter(
        status__in=[ReceiptStatus.APPROVED, ReceiptStatus.ISSUED],
        issues__acknowledged_at__isnull=False,
    )
    if not acknowledged.exists():
        return "The technician has not acknowledged receiving the parts."


def _on_active_dispatch(job, to):
    if not job.dispatch_lines.filter(dispatch__is_cancelled=False).exists():
        return "Add the fan to a dispatch first."


def _back_from_cancelled_dispatch(job, to):
    if job.dispatch_lines.filter(dispatch__is_cancelled=False).exists():
        return "The fan is still on an active dispatch."
    last = job.status_history.filter(to_status=Status.DISPATCHED).order_by("-changed_at").first()
    if last is None or last.from_status != to:
        return "A cancelled dispatch returns the fan to the status it had before dispatch."


def _hold_reason_given(job, to):
    if not job.hold_reason:
        return "Give a reason for the hold."


def _resumes_held_status(job, to):
    # Rule 7: releasing a hold returns the job to exactly the step it was held at.
    if to != job.held_from_status:
        return "A held job resumes at the step where it was put on hold."


def _cancel_reason_given(job, to):
    if not job.cancel_reason.strip():
        return "Give a reason for cancelling."


# --- The transition table -------------------------------------------------

# Who may make each move is a feature (accounts/features.py), so admin-made roles work too.
INWARD, APPROVE, ESTIMATES, MANAGE = (
    "desk.inward",
    "desk.approve_spares",
    "desk.estimates",
    "desk.manage_jobs",
)
DIAGNOSE, REQUEST, REPAIR = "workshop.diagnose", "workshop.request_spares", "workshop.repair"
ISSUE, PACK, DISPATCH = "store.issue", "store.pack", "dispatch.book"


def _rule(*features, guard=None):
    return Rule(frozenset(features), guard)


TRANSITIONS: dict[tuple[str, str], Rule] = {
    # Inward puts every fan straight into the shared workshop pool — no technician is assigned.
    (Status.RECEIVED, Status.PENDING_INSPECTION): _rule(INWARD),
    # jobs created before the pool existed
    (Status.RECEIVED, Status.UNDER_DIAGNOSIS): _rule(DIAGNOSE),
    (Status.PENDING_INSPECTION, Status.UNDER_DIAGNOSIS): _rule(DIAGNOSE),
    # Diagnosis outcome decides where the job goes next.
    # Spares needed: the technician's list IS the spares receipt (Step 5 raised).
    (Status.UNDER_DIAGNOSIS, Status.SPARES_REQUESTED): _rule(REQUEST, guard=_spares_listed),
    # Rule 2: "repairable, no spares" skips the receipt/store steps entirely.
    (Status.UNDER_DIAGNOSIS, Status.UNDER_REPAIR): _rule(
        DIAGNOSE, guard=_outcome_is(Outcome.REPAIRABLE_NO_SPARES)
    ),
    # Unrepairable: "return as it is" goes to the desk; "replacement" to the store.
    (Status.UNDER_DIAGNOSIS, Status.BEYOND_REPAIR): _rule(
        DIAGNOSE, guard=_outcome_is(Outcome.BEYOND_REPAIR)
    ),
    # Replacement: the desk approves it first (15 Oct 2026), then it goes to the store.
    (Status.UNDER_DIAGNOSIS, Status.REPLACEMENT_PENDING): _rule(
        DIAGNOSE, guard=_outcome_is(Outcome.REPLACEMENT)
    ),
    (Status.REPLACEMENT_PENDING, Status.REPLACEMENT_REQUESTED): _rule(APPROVE),
    (Status.REPLACEMENT_PENDING, Status.RETURNED_UNREPAIRED): _rule(MANAGE),
    # Like a spares request, the technician may change the diagnosis until the desk decides.
    (Status.REPLACEMENT_PENDING, Status.UNDER_DIAGNOSIS): _rule(DIAGNOSE, APPROVE),
    # No fault found: the fan still goes through store packing (15 Oct 2026).
    (Status.UNDER_DIAGNOSIS, Status.REPAIR_COMPLETED): _rule(
        DIAGNOSE, guard=_outcome_is(Outcome.NO_FAULT)
    ),
    # The technician may change the diagnosis/spares until the desk approves the receipt.
    (Status.SPARES_REQUESTED, Status.UNDER_DIAGNOSIS): _rule(DIAGNOSE, APPROVE),
    # Jobs left at 'diagnosed' by the earlier flow can only be re-diagnosed.
    (Status.DIAGNOSED, Status.UNDER_DIAGNOSIS): _rule(DIAGNOSE, APPROVE),
    # In warranty: the desk approves the receipt straight away.
    (Status.SPARES_REQUESTED, Status.RECEIPT_APPROVED): _rule(APPROVE, guard=_receipt_approvable),
    # Chargeable: estimate -> customer approval -> payment -> approve the receipt.
    (Status.SPARES_REQUESTED, Status.AWAITING_ESTIMATE_APPROVAL): _rule(
        ESTIMATES, guard=_chargeable_with_estimate
    ),
    (Status.AWAITING_ESTIMATE_APPROVAL, Status.AWAITING_PAYMENT): _rule(
        ESTIMATES, guard=_estimate_response("approved")
    ),
    (Status.AWAITING_ESTIMATE_APPROVAL, Status.RETURNED_UNREPAIRED): _rule(
        ESTIMATES, guard=_estimate_response("declined")
    ),
    (Status.AWAITING_PAYMENT, Status.PAYMENT_RECEIVED): _rule(
        ESTIMATES, APPROVE, guard=_payment_exists
    ),
    (Status.AWAITING_PAYMENT, Status.RETURNED_UNREPAIRED): _rule(ESTIMATES),
    (Status.PAYMENT_RECEIVED, Status.RECEIPT_APPROVED): _rule(APPROVE, guard=_receipt_approvable),
    (Status.RECEIPT_APPROVED, Status.SPARES_ISSUED): _rule(REPAIR, guard=_issue_acknowledged),
    (Status.SPARES_ISSUED, Status.UNDER_REPAIR): _rule(REPAIR),
    # Work notes are optional (2026-10-12); the technician may leave them blank.
    (Status.UNDER_REPAIR, Status.REPAIR_COMPLETED): _rule(REPAIR),
    (Status.UNDER_REPAIR, Status.UNDER_DIAGNOSIS): _rule(DIAGNOSE),
    # 15 Oct 2026: "Repair done" -> the STORE checks and packs the fan ("Packed") -> the DESK
    # reviews it and sends it on -> logistics dispatches.
    (Status.REPAIR_COMPLETED, Status.PACKED): _rule(PACK),
    (Status.PACKED, Status.READY_FOR_DISPATCH): _rule(MANAGE),
    # Replacement: the store issues a replacement fan, which is then packed like a repair.
    (Status.REPLACEMENT_REQUESTED, Status.REPLACEMENT_ISSUED): _rule(ISSUE),
    (Status.REPLACEMENT_ISSUED, Status.PACKED): _rule(PACK),
    (Status.BEYOND_REPAIR, Status.RETURNED_UNREPAIRED): _rule(MANAGE),
    # The desk may still settle on returning it as it is instead of a replacement.
    (Status.REPLACEMENT_REQUESTED, Status.RETURNED_UNREPAIRED): _rule(MANAGE),
    # Rule 5: these are the only two ways into DISPATCHED.
    # Only the logistics team dispatches (and cancels a dispatch entered by mistake).
    (Status.READY_FOR_DISPATCH, Status.DISPATCHED): _rule(DISPATCH, guard=_on_active_dispatch),
    (Status.RETURNED_UNREPAIRED, Status.DISPATCHED): _rule(DISPATCH, guard=_on_active_dispatch),
    # Dispatching closes the job straight away (13 Oct 2026) — no separate "Close job" step.
    (Status.DISPATCHED, Status.CLOSED): _rule(DISPATCH, MANAGE),
    (Status.DISPATCHED, Status.READY_FOR_DISPATCH): _rule(
        DISPATCH, guard=_back_from_cancelled_dispatch
    ),
    (Status.DISPATCHED, Status.RETURNED_UNREPAIRED): _rule(
        DISPATCH, guard=_back_from_cancelled_dispatch
    ),
    # A cancelled dispatch reopens a job it had closed, back to where it was before dispatch.
    (Status.CLOSED, Status.READY_FOR_DISPATCH): _rule(
        DISPATCH, guard=_back_from_cancelled_dispatch
    ),
    (Status.CLOSED, Status.RETURNED_UNREPAIRED): _rule(
        DISPATCH, guard=_back_from_cancelled_dispatch
    ),
}

HOLDABLE_STATUSES = [s for s in OPEN_STATUSES if s != Status.ON_HOLD]

for _status in HOLDABLE_STATUSES:
    TRANSITIONS[(_status, Status.ON_HOLD)] = _rule(MANAGE, ISSUE, guard=_hold_reason_given)
    TRANSITIONS[(Status.ON_HOLD, _status)] = _rule(MANAGE, ISSUE, guard=_resumes_held_status)

# Rule 8: nothing is deleted — mistakes are cancelled with a reason.
for _status in OPEN_STATUSES:
    TRANSITIONS[(_status, Status.CANCELLED)] = _rule(MANAGE, guard=_cancel_reason_given)


# --- Checks ---------------------------------------------------------------


def check_permission(job, rule, user):
    # The workshop is shared: any technician may work any job (no per-job assignment).
    if not roles.can(user, *rule.features):
        raise NotPermitted("Your role does not allow this step.")


def blocked_reason(job, to_status, user):
    """None if `user` may move `job` to `to_status` right now, otherwise why not."""
    rule = TRANSITIONS.get((job.current_status, to_status))
    if rule is None:
        return f"Cannot go from {Status(job.current_status).label} to {Status(to_status).label}."
    try:
        check_permission(job, rule, user)
    except NotPermitted as exc:
        return str(exc)
    return rule.guard(job, to_status) if rule.guard else None


def can(job, to_status, user):
    return blocked_reason(job, to_status, user) is None


def lock(job):
    """Lock the job row for this transaction and make sure nobody changed it meanwhile."""
    current = (
        JobUnit.objects.select_for_update().values_list("current_status", flat=True).get(pk=job.pk)
    )
    if current != job.current_status:
        raise StaleJob(f"{job.display_no} was just updated by someone else. Reload and try again.")


# --- The only code that changes status ------------------------------------


def transition(job, to_status, user, remarks=""):
    with transaction.atomic():
        lock(job)
        rule = TRANSITIONS.get((job.current_status, to_status))
        if rule is None:
            raise InvalidTransition(
                f"{job.display_no} cannot go from {Status(job.current_status).label} "
                f"to {Status(to_status).label}."
            )
        check_permission(job, rule, user)
        if rule.guard and (problem := rule.guard(job, to_status)):
            raise TransitionBlocked(problem)
        _apply(job, to_status, user, remarks)
    return job


def _apply(job, to_status, user, remarks):
    StatusHistory.objects.create(
        job_unit=job,
        from_status=job.current_status,
        to_status=to_status,
        changed_by=user,
        remarks=remarks[:500],
    )
    if job.current_status == Status.ON_HOLD:
        job.hold_reason = None
        job.hold_remarks = ""
        job.held_from_status = None
        job.held_at = None
    job.current_status = to_status
    job.status_changed_at = timezone.now()
    if to_status in (Status.CLOSED, Status.CANCELLED):
        job.closed_date = timezone.localdate()
    elif job.closed_date:  # reopened (a cancelled dispatch)
        job.closed_date = None
    job.stamp(user)
    job._workflow_change = True
    job.save()


def record_creation(job, user, remarks=""):
    """Opening timeline entry for a newly created job (status 'received')."""
    StatusHistory.objects.create(
        job_unit=job, from_status="", to_status=Status.RECEIVED, changed_by=user, remarks=remarks
    )


def record_note(job, user, remarks):
    """A timeline entry that is not a status change (both statuses blank), e.g. a
    reassignment. Reports count history rows by to_status, so a note never counts."""
    StatusHistory.objects.create(
        job_unit=job, from_status="", to_status="", changed_by=user, remarks=remarks[:500]
    )


# --- Hold / resume and cancel ---------------------------------------------


def put_on_hold(job, reason, user, remarks=""):
    """Hold is a flag, not a dead end: held_from_status remembers where to resume."""
    if job.current_status not in HOLDABLE_STATUSES:
        raise InvalidTransition(f"{job.display_no} cannot be put on hold now.")
    job.hold_reason = reason
    job.hold_remarks = remarks[:255]
    job.held_from_status = job.current_status
    job.held_at = timezone.now()
    label = HoldReason(reason).label
    return transition(job, Status.ON_HOLD, user, f"{label}. {remarks}".strip())


def release_hold(job, user, remarks=""):
    if job.current_status != Status.ON_HOLD:
        raise InvalidTransition(f"{job.display_no} is not on hold.")
    return transition(job, job.held_from_status, user, remarks or "Hold released")


def cancel(job, user, reason):
    if job.current_status in FINAL_STATUSES:
        raise InvalidTransition(f"{job.display_no} is already {job.get_current_status_display()}.")
    job.cancel_reason = reason.strip()[:255]
    return transition(job, Status.CANCELLED, user, f"Cancelled: {reason}")
