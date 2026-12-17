"""19 Oct 2026: older replacement requests get the replacement receipt (and slip) newer ones
get at the request."""

from django.core.management import call_command

from service import services
from service.constants import Outcome, ReceiptStatus, Status
from service.models import JobUnit, SpareReceipt


def _forget_receipts(job):
    """As before receipts existed: the job went through the steps, with no live receipt."""
    SpareReceipt.objects.filter(job_unit=job).update(status=ReceiptStatus.CANCELLED)


def _old_request(job, technician, **fields):
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    _forget_receipts(job)
    JobUnit.objects.filter(pk=job.pk).update(**fields)
    job.refresh_from_db()
    return job


def _live(job):
    return SpareReceipt.objects.filter(job_unit=job).exclude(status=ReceiptStatus.CANCELLED)


def test_backfill_gives_each_old_request_its_receipt(
    technician, coordinator, store, new_job, capsys
):
    waiting = _old_request(new_job(), technician, replacement_item_type="")
    at_store = _old_request(new_job(), technician)
    services.approve_replacement(at_store, coordinator)
    issued = _old_request(
        new_job(),
        technician,
        replacement_item_type="part",
        replacement_part_name="remote 2.2f, Capacitor ×2",
    )
    services.approve_replacement(issued, coordinator)
    issued.refresh_from_db()
    services.issue_replacement(issued, store, remarks="ok")
    returned = _old_request(new_job(), technician)
    services.mark_returned_unrepaired(returned, coordinator, "Customer wants it back")

    call_command("backfill_replacement_receipts", "--dry-run")
    assert "3 would get one." in capsys.readouterr().out
    assert not SpareReceipt.objects.exclude(status=ReceiptStatus.CANCELLED).exists()

    call_command("backfill_replacement_receipts")
    assert not _live(returned).exists()  # returned as it is: left alone
    r = _live(waiting).get()
    assert r.status == ReceiptStatus.RAISED and r.fan_item and r.receipt_no
    assert JobUnit.objects.get(pk=waiting.pk).replacement_item_type == "full_fan"
    r = _live(at_store).get()
    assert r.status == ReceiptStatus.APPROVED and r.approved_by == coordinator
    r = _live(issued).get()
    assert r.status == ReceiptStatus.ISSUED and r.is_replacement
    assert {line.spare.spare_name: line.qty_issued for line in r.lines.all()} == {
        "remote 2.2f": 1,
        "Capacitor": 2,
    }
    issue = r.issues.get()
    assert issue.issued_by == store and issue.acknowledged_at
    assert r.listed_by_technician == technician
    assert JobUnit.objects.get(pk=issued.pk).current_status == Status.REPLACEMENT_ISSUED
    # Running it again changes nothing.
    call_command("backfill_replacement_receipts")
    assert SpareReceipt.objects.exclude(status=ReceiptStatus.CANCELLED).count() == 3
