"""11 Nov 2026: fixes from the whole-project review (docs/decisions.md)."""

import datetime
from decimal import Decimal

from django.utils import timezone

from service import services
from service.constants import ReceiptStatus, Status, Warranty
from service.models import Inward, StatusHistory
from service.views.dashboard import _dispatched_jobs, _turnaround_days


def test_search_with_no_exact_match_goes_to_the_persons_own_list(
    login, coordinator, technician, store, logistics, new_job
):
    """A name or part of a number is a search of the person's own list. It used to go to the
    desk (unencoded) or to /tech/, which dropped the text — and gave logistics "no access"."""
    new_job()
    # Desk roles: the desk table, with the text encoded.
    r = login(coordinator).get("/search/", {"q": "Sharma & Sons #2"})
    assert r["Location"] == "/desk/?q=Sharma+%26+Sons+%232&status=all"
    # Technicians: the workshop, with the text in its Find box.
    r = login(technician).get("/search/", {"q": "Sharma's"})
    assert r["Location"] == "/workshop/?q=Sharma%27s"
    page = login(technician).get(r["Location"]).content.decode()
    assert "workshop('focus', '', 'diagnose', 'Sharma\\u0027s')" in page
    assert 'data-find="' in page  # every card is still there: the box filters them
    # The store and logistics have no list to search: the search page says so (no 403, and
    # the store is not bounced to Spare issue without a word).
    for user in (store, logistics):
        r = login(user).get("/search/", {"q": "Sharma"})
        assert r.status_code == 200, user
        assert "Nothing found for “Sharma”" in r.content.decode()


def test_ageing_filter_counts_from_the_inward_date_like_the_age_column(login, coordinator, new_job):
    """The desk's Age filter used the typed received date; the Age column (and its sort)
    count from the day the inward was entered (15 Oct 2026)."""
    old = new_job()  # entered 20 days ago, box received today
    Inward.objects.filter(pk=old.inward_id).update(
        created_at=timezone.now() - datetime.timedelta(days=20)
    )
    backdated = new_job()  # entered today, received date typed as 20 days ago
    Inward.objects.filter(pk=backdated.inward_id).update(
        received_date=timezone.localdate() - datetime.timedelta(days=20)
    )
    c = login(coordinator)
    aged = c.get("/desk/", {"ageing": "16-30"}).context["jobs"]
    assert [j.pk for j in aged] == [old.pk] and aged[0].age_days == 20
    fresh = c.get("/desk/", {"ageing": "0-3"}).context["jobs"]
    assert [j.pk for j in fresh] == [backdated.pk]


def test_dashboard_turnaround_and_dispatched_count_share_one_window(
    coordinator, logistics, flow, new_job
):
    """The 30-day turnaround counted its first day in the previous 30 days too."""
    job = flow.no_fault_ready(new_job())
    services.create_dispatch(logistics, [job], {"dispatch_date": timezone.localdate()})
    today = timezone.localdate()
    d30, d60 = today - datetime.timedelta(days=30), today - datetime.timedelta(days=60)
    # Dispatched exactly 30 days ago: the previous period's, not this one's.
    edge = timezone.now() - datetime.timedelta(days=30)
    StatusHistory.objects.create(
        job_unit=job, from_status=Status.READY_FOR_DISPATCH, to_status=Status.DISPATCHED,
        changed_by=logistics, changed_at=edge,
    )  # fmt: skip
    other = flow.no_fault_ready(new_job())
    StatusHistory.objects.create(
        job_unit=other, from_status=Status.READY_FOR_DISPATCH, to_status=Status.DISPATCHED,
        changed_by=logistics, changed_at=edge,
    )  # fmt: skip
    assert _dispatched_jobs(d60, d30) == 2 and _dispatched_jobs(d30, today) == 1
    # `other` (only ever dispatched on the edge day) is in the previous window alone.
    assert _turnaround_days(d30, today) == 0  # just today's dispatch of `job`
    assert _turnaround_days(d60, d30) is not None


def test_returned_from_awaiting_payment_cancels_the_unpaid_spares_request(
    coordinator, flow, new_job
):
    """A fan sent back as it is while waiting for payment kept its spares request live."""
    job = new_job(warranty=Warranty.CHARGEABLE)
    flow.diagnose(job)
    services.create_estimate(
        job,
        coordinator,
        spares_amount=Decimal("45"),
        labour_amount=Decimal("300"),
        tax_amount=Decimal("0"),
    )
    services.record_estimate_response(job, coordinator, approved=True)
    assert job.current_status == Status.AWAITING_PAYMENT
    services.mark_returned_unrepaired(job, coordinator, "Customer did not pay")
    assert job.current_status == Status.RETURNED_UNREPAIRED
    assert not job.receipts.filter(status=ReceiptStatus.RAISED).exists()
    assert job.receipts.get().status == ReceiptStatus.CANCELLED
    assert job.active_receipt is None


def test_the_desk_table_refresh_builds_only_the_table(login, coordinator, new_job):
    """Sorting, paging and filtering reload just the table: the cards' counts, today's
    numbers and the manifests menu are not worked out for it (four queries fewer)."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    new_job()
    c = login(coordinator)
    c.get("/desk/")  # warm up (session, content types)
    with CaptureQueriesContext(connection) as full:
        c.get("/desk/?sort=model")
    with CaptureQueriesContext(connection) as table:
        r = c.get("/desk/?sort=model", HTTP_HX_REQUEST="true", HTTP_HX_TARGET="job-results")
    assert r.status_code == 200 and "handover_techs" not in r.context
    assert len(table) <= len(full) - 4, (len(table), len(full))
    assert c.session["desk_list"] == "sort=model"  # "Back to desk" still remembers the list
