"""Status machine tests: rules 1–8 from the brief, hold/resume, payment gate, permissions."""

import re
from decimal import Decimal

import pytest

from core.models import HardDeleteForbidden
from service import services, workflow
from service.constants import (
    HoldReason,
    Outcome,
    ReceiptStatus,
    Status,
    Warranty,
)
from service.models import JobUnit, SpareReceipt, StatusChangeOutsideWorkflow, StatusHistory
from service.workflow import InvalidTransition, NotPermitted, StaleJob, TransitionBlocked

from .conftest import inward_data, job_row

pytestmark = pytest.mark.django_db


def statuses(job):
    return list(job.status_history.values_list("to_status", flat=True))


# --- Inward: one physical fan = one job --------------------------------------------


def test_inward_with_four_fans_creates_four_job_units(coordinator, product):
    rows = [job_row(product) for _ in range(4)]
    inward = services.create_inward(coordinator, inward_data(no_of_boxes=1), rows)

    jobs = list(inward.jobs.order_by("id"))
    assert len(jobs) == 4
    assert len({j.job_no for j in jobs}) == 4
    # FW00001-style numbers; the inward takes its first fan's job number.
    assert all(re.fullmatch(r"FW\d{5}", j.job_no) for j in jobs)
    assert inward.inward_no == jobs[0].job_no
    for job in jobs:
        # Straight into the shared workshop pool — no technician assigned.
        assert job.current_status == Status.PENDING_INSPECTION
        assert job.assigned_technician is None
        assert statuses(job) == [Status.RECEIVED, Status.PENDING_INSPECTION]


def test_inward_reuses_sender_by_mobile(coordinator, product):
    services.create_inward(coordinator, inward_data(), [job_row(product)])
    services.create_inward(
        coordinator, inward_data(sender_name="Sharma Electricals Pvt"), [job_row(product)]
    )
    from masters.models import Sender

    assert Sender.objects.filter(mobile="9000000002").count() == 1
    assert Sender.objects.get().name == "Sharma Electricals Pvt"


def test_only_coordinator_can_inward(technician, product):
    with pytest.raises(NotPermitted):
        services.create_inward(technician, inward_data(), [job_row(product)])


# --- Rule 6: status changes only through the workflow, always with history -----------


def test_direct_status_change_is_refused(new_job):
    job = new_job()
    job.current_status = Status.UNDER_REPAIR
    with pytest.raises(StatusChangeOutsideWorkflow):
        job.save()


def test_every_transition_writes_history_in_same_transaction(new_job, flow, coordinator):
    job = new_job()
    flow.assign(job)
    entry = job.status_history.last()
    assert (entry.from_status, entry.to_status) == (Status.RECEIVED, Status.PENDING_INSPECTION)
    assert entry.changed_by == coordinator


def test_blocked_transition_writes_nothing(new_job, flow, coordinator):
    job = flow.diagnose(new_job())  # spares requested, in warranty... but no payment needed
    services.update_job_details(job, coordinator, {"warranty_status": Warranty.CHARGEABLE})
    before = StatusHistory.objects.count()
    # Chargeable without payment -> guard refuses.
    with pytest.raises(TransitionBlocked):
        workflow.transition(job, Status.RECEIPT_APPROVED, coordinator)
    assert StatusHistory.objects.count() == before
    assert JobUnit.objects.get(pk=job.pk).current_status == Status.SPARES_REQUESTED


def test_status_history_is_append_only(new_job):
    entry = new_job().status_history.first()
    entry.remarks = "edited"
    with pytest.raises(StatusChangeOutsideWorkflow):
        entry.save()
    with pytest.raises(StatusChangeOutsideWorkflow):
        entry.delete()
    with pytest.raises(StatusChangeOutsideWorkflow):
        StatusHistory.objects.update(remarks="x")


def test_unknown_transition_is_invalid(new_job, coordinator):
    job = new_job()
    with pytest.raises(InvalidTransition):
        workflow.transition(job, Status.UNDER_REPAIR, coordinator)


def test_stale_copy_is_refused(new_job, flow, coordinator, technician):
    job = flow.assign(new_job())
    stale = JobUnit.objects.get(pk=job.pk)
    services.start_diagnosis(job, technician)
    stale.cancel_reason = "x"
    with pytest.raises(StaleJob):
        workflow.transition(stale, Status.CANCELLED, coordinator)


# --- Rule 2: no spares needed goes straight to repair ---------------------------------


def test_no_spares_outcome_skips_receipt_and_store(new_job, flow):
    job = flow.diagnose(new_job(), outcome=Outcome.REPAIRABLE_NO_SPARES)
    assert job.current_status == Status.UNDER_REPAIR
    assert statuses(job) == [
        Status.RECEIVED,
        Status.PENDING_INSPECTION,
        Status.UNDER_DIAGNOSIS,
        Status.UNDER_REPAIR,
    ]
    assert not job.receipts.exists()


@pytest.mark.parametrize(
    "outcome, expected",
    [
        (Outcome.REPAIRABLE_SPARES, Status.SPARES_REQUESTED),
        (Outcome.BEYOND_REPAIR, Status.BEYOND_REPAIR),
        (Outcome.REPLACEMENT, Status.REPLACEMENT_PENDING),  # the desk approves first
        # No fault: still packed by the store (15 Oct 2026).
        (Outcome.NO_FAULT, Status.REPAIR_COMPLETED),
    ],
)
def test_diagnosis_outcome_routes_job(new_job, flow, outcome, expected):
    job = flow.diagnose(new_job(), outcome=outcome)
    assert job.current_status == expected


def test_spares_needed_without_a_list_is_refused(new_job, flow, technician):
    job = new_job()
    flow.assign(job)
    with pytest.raises(TransitionBlocked):
        services.record_diagnosis(
            job,
            technician,
            fault_description="x",
            outcome=Outcome.REPAIRABLE_SPARES,
            spare_lines=[],
        )


def test_rediagnosis_adds_a_row_and_replaces_unraised_list(new_job, flow, technician):
    job = flow.diagnose(new_job())
    first_receipt = job.active_receipt
    services.record_diagnosis(
        job,
        technician,
        fault_description="Actually just loose wiring",
        outcome=Outcome.REPAIRABLE_NO_SPARES,
    )
    assert job.diagnoses.count() == 2
    first_receipt.refresh_from_db()
    assert first_receipt.status == ReceiptStatus.CANCELLED
    assert job.current_status == Status.UNDER_REPAIR


# --- Rule 3: receipt approval needs real lines ------------------------------------------


def test_receipt_with_all_zero_approved_qty_cannot_be_approved(new_job, flow, coordinator):
    job = flow.diagnose(new_job())
    line = job.receipts.get(status=ReceiptStatus.RAISED).lines.get()
    with pytest.raises(TransitionBlocked, match="at least one line"):
        services.approve_receipt(job, coordinator, approved_qty={line.pk: Decimal(0)})
    # Rolled back: still raised, and the line keeps the technician's quantity.
    assert JobUnit.objects.get(pk=job.pk).current_status == Status.SPARES_REQUESTED
    line.refresh_from_db()
    assert line.qty_approved == 1
    assert line.receipt.status == ReceiptStatus.RAISED


def test_receipt_with_no_lines_cannot_be_approved(new_job, flow, coordinator):
    job = flow.diagnose(new_job())
    receipt = job.receipts.get(status=ReceiptStatus.RAISED)
    # Simulate a raised receipt whose lines were never created.
    receipt.status = ReceiptStatus.CANCELLED
    receipt.save()
    SpareReceipt.objects.create(
        job_unit=job,
        listed_by_technician=receipt.listed_by_technician,
        status="raised",
        receipt_no="TEST-EMPTY",
    )
    with pytest.raises(TransitionBlocked, match="no lines"):
        services.approve_receipt(job, coordinator)


def test_desk_cannot_approve_more_than_listed(new_job, flow, coordinator):
    job = flow.diagnose(new_job())
    line = job.receipts.get().lines.get()
    with pytest.raises(services.WorkflowError):
        services.approve_receipt(job, coordinator, approved_qty={line.pk: Decimal(5)})


def test_technician_spares_list_raises_the_receipt(new_job, flow, technician):
    job = flow.diagnose(new_job())
    receipt = job.receipts.get()
    assert job.current_status == Status.SPARES_REQUESTED
    assert receipt.status == ReceiptStatus.RAISED
    assert receipt.receipt_no.startswith("FZ/SR/")
    assert receipt.raised_by == technician == receipt.listed_by_technician


def test_technician_can_change_spares_until_desk_approves(new_job, flow, technician, spare2):
    job = flow.diagnose(new_job())
    first = job.receipts.get()
    services.record_diagnosis(
        job,
        technician,
        fault_description="Bearing as well",
        outcome=Outcome.REPAIRABLE_SPARES,
        spare_lines=[(spare2, Decimal(2), "")],
    )
    first.refresh_from_db()
    assert first.status == ReceiptStatus.CANCELLED  # stays on record, number not reused
    second = job.receipts.get(status=ReceiptStatus.RAISED)
    assert second.receipt_no != first.receipt_no
    assert second.lines.get().spare == spare2
    assert job.current_status == Status.SPARES_REQUESTED


def test_spares_cannot_be_changed_after_approval(new_job, flow, technician):
    job = flow.to_receipt_approved(new_job())
    with pytest.raises(InvalidTransition):
        services.record_diagnosis(
            job,
            technician,
            fault_description="x",
            outcome=Outcome.REPAIRABLE_NO_SPARES,
        )


def test_no_spares_shortcut_straight_to_repair_completed(
    new_job, flow, technician, coordinator, store
):
    job = flow.assign(new_job())
    services.record_diagnosis(
        job,
        technician,
        fault_description="Loose wire at terminal",
        outcome=Outcome.REPAIRABLE_NO_SPARES,
        work_done="Re-terminated the wire, tested 20 min",
    )
    # Repaired on the spot; it waits at Repair completed until the store packs it.
    assert job.current_status == Status.REPAIR_COMPLETED
    assert statuses(job)[-3:] == [
        Status.UNDER_DIAGNOSIS,
        Status.UNDER_REPAIR,
        Status.REPAIR_COMPLETED,
    ]
    services.mark_packed(job, store)
    assert job.current_status == Status.PACKED
    services.send_to_dispatch(job, coordinator)
    assert job.current_status == Status.READY_FOR_DISPATCH
    assert job.work_done.startswith("Re-terminated")


# --- Rule 1: payment gate for chargeable fans -------------------------------------------


def test_chargeable_receipt_cannot_be_approved_without_payment(new_job, flow, coordinator):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    with pytest.raises(TransitionBlocked, match="payment"):
        services.approve_receipt(job, coordinator)
    assert job.current_status == Status.SPARES_REQUESTED


def test_receipt_approval_blocked_until_payment_recorded(new_job, flow, coordinator):
    # In-warranty job reaches 'receipt raised', then the desk finds the warranty expired.
    job = flow.diagnose(new_job())
    services.update_job_details(job, coordinator, {"warranty_status": Warranty.CHARGEABLE})

    with pytest.raises(TransitionBlocked, match="payment"):
        services.approve_receipt(job, coordinator)
    assert job.current_status == Status.SPARES_REQUESTED

    flow.pay(job)
    services.approve_receipt(job, coordinator)
    assert job.current_status == Status.RECEIPT_APPROVED


def test_full_chargeable_path(new_job, flow):
    job = flow.to_ready(new_job(warranty=Warranty.CHARGEABLE))
    assert job.current_status == Status.READY_FOR_DISPATCH
    path = statuses(job)
    expected = [
        Status.SPARES_REQUESTED,
        Status.AWAITING_ESTIMATE_APPROVAL,
        Status.AWAITING_PAYMENT,
        Status.PAYMENT_RECEIVED,
        Status.RECEIPT_APPROVED,
    ]
    assert [s for s in path if s in expected] == expected


def test_payment_received_needs_a_payment(new_job, flow, coordinator):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    services.create_estimate(
        job, coordinator, spares_amount=Decimal(45), labour_amount=Decimal(0), tax_amount=Decimal(0)
    )
    services.record_estimate_response(job, coordinator, approved=True)
    with pytest.raises(TransitionBlocked, match="payment"):
        workflow.transition(job, Status.PAYMENT_RECEIVED, coordinator)


def test_declined_estimate_returns_fan_unrepaired(new_job, flow, coordinator):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    services.create_estimate(
        job, coordinator, spares_amount=Decimal(45), labour_amount=Decimal(0), tax_amount=Decimal(0)
    )
    services.record_estimate_response(job, coordinator, approved=False, remarks="Too costly")
    assert job.current_status == Status.RETURNED_UNREPAIRED
    assert not job.receipts.exclude(status=ReceiptStatus.CANCELLED).exists()


def test_estimate_total_is_decimal_sum(new_job, flow, coordinator):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    estimate = services.create_estimate(
        job,
        coordinator,
        spares_amount=Decimal("45.10"),
        labour_amount=Decimal("300.20"),
        tax_amount=Decimal("62.15"),
    )
    assert estimate.total_amount == Decimal("407.45")


# --- Rule 4: issue needs the technician's acknowledgement --------------------------------


def test_store_issue_alone_does_not_mark_spares_issued(new_job, flow, store, technician):
    job = flow.to_receipt_approved(new_job())
    services.issue_spares(job.active_receipt, store)
    job.refresh_from_db()
    assert job.current_status == Status.RECEIPT_APPROVED
    with pytest.raises(TransitionBlocked, match="acknowledged"):
        workflow.transition(job, Status.SPARES_ISSUED, technician)


def test_any_technician_can_acknowledge_parts(new_job, flow, store, technician2):
    job = flow.to_receipt_approved(new_job())
    issue = services.issue_spares(job.active_receipt, store)
    services.acknowledge_issue(issue, technician2)  # shared workshop
    issue.refresh_from_db()
    assert issue.received_by_technician == technician2


def test_acknowledgement_moves_job_to_repair(new_job, flow):
    job = flow.to_under_repair(new_job())
    assert job.current_status == Status.UNDER_REPAIR
    receipt = job.receipts.get(status=ReceiptStatus.ISSUED)
    issue = receipt.issues.get()
    assert issue.acknowledged_at is not None
    path = statuses(job)
    assert path[-2:] == [Status.SPARES_ISSUED, Status.UNDER_REPAIR]


def test_store_cannot_issue_twice(new_job, flow, store):
    job = flow.to_receipt_approved(new_job())
    services.issue_spares(job.active_receipt, store)
    with pytest.raises(InvalidTransition):
        services.issue_spares(job.active_receipt, store)


def test_complete_repair_records_returns(new_job, flow, technician):
    job = flow.to_under_repair(
        new_job(),
    )
    line = job.receipts.get(status=ReceiptStatus.ISSUED).lines.get()
    services.complete_repair(
        job, technician, work_done="Swapped capacitor", returned_qty={line.pk: Decimal(1)}
    )
    line.refresh_from_db()
    assert line.qty_returned == 1
    assert line.qty_consumed == 0
    assert job.current_status == Status.REPAIR_COMPLETED


def test_complete_repair_work_done_is_optional(new_job, flow, technician):
    """Work notes are optional since 2026-10-12: a repair can be completed without them."""
    job = flow.diagnose(new_job(), outcome=Outcome.REPAIRABLE_NO_SPARES)
    services.complete_repair(job, technician, work_done="  ")
    job.refresh_from_db()
    assert job.current_status == Status.REPAIR_COMPLETED


# --- Rule 5: dispatch only from ready / returned unrepaired ------------------------------


def test_only_two_statuses_lead_to_dispatched():
    sources = {src for (src, dst) in workflow.TRANSITIONS if dst == Status.DISPATCHED}
    assert sources == {Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED}


def test_cannot_dispatch_a_job_under_repair(new_job, flow, coordinator, logistics):
    job = flow.diagnose(new_job(), outcome=Outcome.REPAIRABLE_NO_SPARES)
    with pytest.raises(InvalidTransition):
        services.create_dispatch(logistics, [job], {})
    from service.models import Dispatch

    assert not Dispatch.objects.exists()  # rolled back — no dispatch number used


def test_dispatch_several_fans_in_one_box_closes_them(coordinator, product, flow, logistics):
    """Dispatching closes each job straight away (through Dispatched, which stays in the
    history) — there is no separate close step."""
    inward = services.create_inward(
        coordinator, inward_data(), [job_row(product), job_row(product)]
    )
    jobs = list(inward.jobs.all())
    for job in jobs:
        flow.no_fault_ready(job)
    dispatch = services.create_dispatch(logistics, jobs, {"docket_lr_no": "DTDC123"})
    assert dispatch.lines.count() == 2
    for job in jobs:
        assert job.current_status == Status.CLOSED and job.closed_date is not None
        assert statuses(job)[-2:] == [Status.DISPATCHED, Status.CLOSED]


def test_beyond_repair_is_returned_then_dispatched(new_job, flow, coordinator, logistics):
    job = flow.diagnose(new_job(), outcome=Outcome.BEYOND_REPAIR)
    services.mark_returned_unrepaired(job, coordinator, "Customer informed")
    services.create_dispatch(logistics, [job], {})
    assert job.current_status == Status.CLOSED


def test_cancelled_dispatch_returns_fans_to_previous_status(new_job, flow, coordinator, logistics):
    job = flow.no_fault_ready(new_job())
    dispatch = services.create_dispatch(logistics, [job], {})
    dispatch.lines.get().job_unit  # noqa: B018
    job_copy = JobUnit.objects.get(pk=job.pk)
    dispatch = services.cancel_dispatch(dispatch, logistics, "Wrong docket")
    job_copy.refresh_from_db()
    # The dispatch had closed it; cancelling reopens it where it was before dispatch.
    assert job_copy.current_status == Status.READY_FOR_DISPATCH
    assert job_copy.closed_date is None and job_copy.dispatched_date is None
    assert dispatch.is_cancelled
    # It can be dispatched again on a new dispatch.
    services.create_dispatch(logistics, [job_copy], {})
    assert job_copy.current_status == Status.CLOSED


# --- Rule 7: hold stores where it was, release resumes there -------------------------------


def test_hold_for_payment_and_resume_at_same_step(new_job, flow, coordinator):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    services.create_estimate(
        job, coordinator, spares_amount=Decimal(45), labour_amount=Decimal(0), tax_amount=Decimal(0)
    )
    services.record_estimate_response(job, coordinator, approved=True)

    workflow.put_on_hold(job, HoldReason.PAYMENT, coordinator, "Dealer asked for 10 days")
    job.refresh_from_db()
    assert job.current_status == Status.ON_HOLD
    assert job.held_from_status == Status.AWAITING_PAYMENT
    assert job.hold_reason == HoldReason.PAYMENT
    assert job.held_at is not None
    assert job.is_open  # stays on the pending list

    workflow.release_hold(job, coordinator)
    assert job.current_status == Status.AWAITING_PAYMENT
    assert job.hold_reason is None and job.held_from_status is None


def test_payment_releases_a_payment_hold_automatically(new_job, flow, coordinator):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    services.create_estimate(
        job, coordinator, spares_amount=Decimal(45), labour_amount=Decimal(0), tax_amount=Decimal(0)
    )
    services.record_estimate_response(job, coordinator, approved=True)
    workflow.put_on_hold(job, HoldReason.PAYMENT, coordinator)
    flow.pay(job)
    assert job.current_status == Status.PAYMENT_RECEIVED
    assert statuses(job)[-3:] == [Status.ON_HOLD, Status.AWAITING_PAYMENT, Status.PAYMENT_RECEIVED]


def test_store_shortage_holds_job_and_resumes_at_store(new_job, flow, store):
    job = flow.to_receipt_approved(new_job())
    receipt = job.active_receipt
    line = receipt.lines.get()
    services.report_shortage(receipt, store, short_line_ids=[line.pk], remarks="PO raised")
    job.refresh_from_db()
    assert job.current_status == Status.ON_HOLD
    assert job.hold_reason == HoldReason.SPARE
    assert "Capacitor" in job.hold_remarks
    assert job.held_from_status == Status.RECEIPT_APPROVED

    workflow.release_hold(job, store, "Parts arrived")
    assert job.current_status == Status.RECEIPT_APPROVED
    services.issue_spares(job.active_receipt, store)  # carries on as normal


def test_release_cannot_jump_to_another_status(new_job, flow, coordinator):
    job = flow.diagnose(new_job())
    workflow.put_on_hold(job, HoldReason.CUSTOMER, coordinator)
    with pytest.raises(TransitionBlocked):
        workflow.transition(job, Status.READY_FOR_DISPATCH, coordinator)
    with pytest.raises(TransitionBlocked):
        workflow.transition(job, Status.PENDING_INSPECTION, coordinator)


def test_hold_needs_a_reason(new_job, flow, coordinator):
    job = flow.diagnose(new_job())
    with pytest.raises(TransitionBlocked):
        workflow.transition(job, Status.ON_HOLD, coordinator)


def test_cannot_hold_a_finished_job(new_job, flow, coordinator, logistics):
    job = flow.no_fault_ready(new_job())
    services.create_dispatch(logistics, [job], {})
    with pytest.raises(InvalidTransition):
        workflow.put_on_hold(job, HoldReason.OTHER, coordinator)


def test_technician_cannot_hold(new_job, flow, technician):
    job = flow.diagnose(new_job())
    with pytest.raises(NotPermitted):
        workflow.put_on_hold(job, HoldReason.OTHER, technician)


# --- Rule 8: nothing is deleted ------------------------------------------------------------


def test_jobs_cannot_be_deleted(new_job):
    job = new_job()
    with pytest.raises(HardDeleteForbidden):
        job.delete()
    with pytest.raises(HardDeleteForbidden):
        JobUnit.objects.all().delete()


def test_cancel_keeps_job_visible_with_reason(new_job, flow, coordinator):
    job = flow.diagnose(new_job())
    services.cancel_job(job, coordinator, "Duplicate entry")
    job = JobUnit.objects.get(pk=job.pk)
    assert job.current_status == Status.CANCELLED
    assert job.cancel_reason == "Duplicate entry"
    assert job.receipts.get().status == ReceiptStatus.CANCELLED


def test_cancel_needs_a_reason(new_job, coordinator):
    job = new_job()
    with pytest.raises(services.WorkflowError):
        services.cancel_job(job, coordinator, "  ")


def test_cancelled_job_is_final(new_job, coordinator):
    job = new_job()
    services.cancel_job(job, coordinator, "Wrong entry")
    with pytest.raises(InvalidTransition):
        workflow.cancel(job, coordinator, "again")


# --- Permissions at the model layer ---------------------------------------------------------


def test_any_technician_picks_up_a_pool_job(new_job, technician, technician2):
    job = new_job()
    assert job.assigned_technician is None
    services.record_diagnosis(job, technician2, fault_description="x", outcome=Outcome.NO_FAULT)
    assert job.assigned_technician == technician2  # noted as picked up by, not assigned
    assert (
        "Picked up from the workshop pool by"
        in job.status_history.get(to_status=Status.UNDER_DIAGNOSIS).remarks
    )


def test_manager_is_read_only(new_job, flow, manager):
    job = new_job()
    with pytest.raises(NotPermitted):
        services.start_diagnosis(job, manager)
    with pytest.raises(NotPermitted):
        services.cancel_job(job, manager, "no")


def test_admin_can_do_any_step(new_job, flow, admin_user):
    job = new_job()
    flow.assign(job)
    services.record_diagnosis(job, admin_user, fault_description="x", outcome=Outcome.NO_FAULT)
    services.mark_packed(job, admin_user)  # store step
    services.send_to_dispatch(job, admin_user)  # desk step
    assert job.current_status == Status.READY_FOR_DISPATCH


def test_store_cannot_approve_receipt(new_job, flow, store):
    job = flow.diagnose(new_job())
    with pytest.raises(NotPermitted):
        services.approve_receipt(job, store)


def test_every_technician_sees_every_job(new_job, technician, technician2, manager):
    new_job()
    new_job()
    assert JobUnit.objects.visible_to(technician).count() == 2
    assert JobUnit.objects.visible_to(technician2).count() == 2
    assert JobUnit.objects.visible_to(manager).count() == 2


def test_can_and_blocked_reason_for_ui(new_job, coordinator, technician):
    job = new_job()
    assert workflow.can(job, Status.UNDER_DIAGNOSIS, technician)
    assert workflow.blocked_reason(job, Status.UNDER_DIAGNOSIS, coordinator) == (
        "Your role does not allow this step."
    )


def test_age_stops_counting_once_dispatched(new_job, flow, logistics):
    """A fan's age runs from inward to dispatch; a cancelled dispatch puts it back on the clock."""
    import datetime

    from django.utils import timezone

    job = flow.to_ready(new_job())
    today = timezone.localdate()
    # Age counts from the inward (entry) date, not the typed received date (15 Oct 2026).
    type(job.inward).objects.filter(pk=job.inward_id).update(
        created_at=timezone.now() - datetime.timedelta(days=12),
        received_date=today - datetime.timedelta(days=30),  # ignored for age
    )
    job.inward.refresh_from_db()
    dispatch = services.create_dispatch(
        logistics,
        [job],
        {"dispatch_date": today - datetime.timedelta(days=4)},
    )
    job.refresh_from_db()
    assert job.dispatched_date == today - datetime.timedelta(days=4) and job.age_days == 8
    services.cancel_dispatch(dispatch, logistics, "Entered by mistake")
    job.refresh_from_db()
    assert job.dispatched_date is None and job.age_days == 12
