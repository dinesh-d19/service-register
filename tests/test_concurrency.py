"""Many people saving at the same moment, on real parallel database connections.

Job numbers stay unique and gapless; a step done twice at once (double click, two people on
the same fan) happens exactly once; a save that fails part-way leaves nothing behind."""

import threading

import pytest
from django.db import connection, transaction
from django.utils import timezone

from core.numbering import next_number
from service import services
from service.constants import Status
from service.models import Dispatch, DispatchLine, Inward, JobUnit, SpareIssue, StatusHistory
from service.workflow import WorkflowError

from .conftest import inward_data, job_row

# serialized_rollback: the roles made by data migrations come back after each test.
pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def run_together(*calls):
    """Start every call at the same instant, each on its own connection. Returns
    [(result, None) | (None, exception)] in call order."""
    start = threading.Barrier(len(calls))
    out = [None] * len(calls)

    def worker(i, call):
        try:
            start.wait()
            out[i] = (call(), None)
        except Exception as exc:
            out[i] = (None, exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_parallel_inwards_get_unique_contiguous_job_numbers(coordinator, product):
    results = run_together(
        *[
            lambda: services.create_inward(coordinator, inward_data(), [job_row(product)] * 2)
            for _ in range(8)
        ]
    )
    assert [e for _, e in results if e] == []
    numbers = sorted(JobUnit.objects.values_list("job_no", flat=True))
    assert numbers == [f"FW{n:05d}" for n in range(1, 17)]
    for inward in Inward.objects.all():
        assert inward.inward_no == inward.jobs.order_by("id").first().job_no


def test_double_click_approve_happens_once(coordinator, flow, new_job):
    job = flow.diagnose(new_job())
    results = run_together(
        *[
            lambda: services.approve_receipt(JobUnit.objects.get(pk=job.pk), coordinator)
            for _ in range(2)
        ]
    )
    errors = [e for _, e in results if e]
    assert len(errors) == 1 and isinstance(errors[0], WorkflowError), errors
    assert (
        StatusHistory.objects.filter(job_unit=job, to_status=Status.RECEIPT_APPROVED).count() == 1
    )


def test_two_people_issuing_the_same_parts_issue_once(store, flow, new_job):
    job = flow.to_receipt_approved(new_job())
    receipt_pk = job.active_receipt.pk
    from service.models import SpareReceipt

    results = run_together(
        *[
            lambda: services.issue_spares(SpareReceipt.objects.get(pk=receipt_pk), store)
            for _ in range(2)
        ]
    )
    errors = [e for _, e in results if e]
    assert len(errors) == 1 and isinstance(errors[0], WorkflowError), errors
    assert SpareIssue.objects.filter(receipt_id=receipt_pk).count() == 1


def test_two_logistics_users_dispatch_a_fan_once(logistics, flow, new_job):
    job = flow.to_ready(new_job())
    data = {"dispatch_date": timezone.localdate()}
    results = run_together(
        *[
            lambda: services.create_dispatch(logistics, [JobUnit.objects.get(pk=job.pk)], data)
            for _ in range(2)
        ]
    )
    errors = [e for _, e in results if e]
    assert len(errors) == 1 and isinstance(errors[0], WorkflowError), errors
    assert DispatchLine.objects.filter(job_unit=job).count() == 1
    assert Dispatch.objects.count() == 1


def test_failed_inward_rolls_back_everything(coordinator, product, monkeypatch):
    """The second fan's save fails mid-way: no inward, no fans, no job number used up."""
    real, calls = services.workflow.record_creation, []

    def fail_on_second(job, *args, **kwargs):
        calls.append(job)
        if len(calls) == 2:
            raise RuntimeError("database went away")
        return real(job, *args, **kwargs)

    monkeypatch.setattr(services.workflow, "record_creation", fail_on_second)
    with pytest.raises(RuntimeError):
        services.create_inward(coordinator, inward_data(), [job_row(product)] * 2)
    assert not Inward.objects.exists() and not JobUnit.objects.exists()
    with transaction.atomic():  # the numbers were not used up
        assert next_number("job") == "FW00001"
