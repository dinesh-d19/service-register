"""N+1 guard: each page runs the same number of queries whether there is one fan at each
workflow stage or four. A page whose query count grows with its rows fails here, naming the
page and the counts."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from service import services
from service.models import JobUnit

PAGES = [
    "/desk/",
    "/desk/?step=hold",
    "/ops/",
    "/workshop/",
    "/workshop/?stage=done",
    "/workshop/?stage=dispatched",
    "/store/spares/",
    "/store/packing/",
    "/store/spares/?tab=issue",
    "/store/spares/?tab=hold",
    "/store/spares/?tab=returns",
    "/dispatch/",
    "/dispatch/new/",
    "/dashboard/",
    "/reports/export/?download=1",
    "/reports/pending/",
    "/reports/turnaround/",
    "/reports/technicians/",
    "/reports/spares/",
    "/reports/warranty/",
]


def _one_of_each(new_job, flow, store, logistics):
    """One fan at each stage: in the pool, spares requested, at the store, on hold for a part,
    in repair, ready, and dispatched."""
    new_job()
    flow.diagnose(new_job())
    flow.to_receipt_approved(new_job())
    held = flow.to_receipt_approved(new_job())
    receipt = held.active_receipt
    services.report_shortage(
        receipt, store, short_line_ids=[receipt.lines.get().pk], remarks="Out of stock"
    )
    flow.to_under_repair(new_job())
    flow.to_ready(new_job())
    sent = flow.to_ready(new_job())
    services.create_dispatch(logistics, [sent], {"dispatch_date": timezone.localdate()})


def _counts(client):
    counts = {}
    for url in PAGES:
        with CaptureQueriesContext(connection) as ctx:
            response = client.get(url)
        assert response.status_code == 200, url
        counts[url] = len(ctx.captured_queries)
    job = JobUnit.objects.order_by("id").first()
    with CaptureQueriesContext(connection) as ctx:
        assert client.get(f"/jobs/{job.pk}/").status_code == 200
    counts["/jobs/<first>/"] = len(ctx.captured_queries)
    return counts


@pytest.mark.django_db
def test_page_query_counts_do_not_grow_with_rows(
    login, admin_user, new_job, flow, store, logistics
):
    client = login(admin_user)
    _one_of_each(new_job, flow, store, logistics)
    before = _counts(client)
    for _ in range(3):
        _one_of_each(new_job, flow, store, logistics)
    after = _counts(client)
    grew = {url: (before[url], after[url]) for url in before if after[url] > before[url]}
    assert not grew, f"query count grows with rows (1 vs 4 per stage): {grew}"
