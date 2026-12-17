"""Every screen renders for the roles allowed to see it, and refuses the others."""

import datetime
import json
import re
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from masters.models import Product
from service import services
from service.constants import Outcome, Status, Warranty
from service.models import Dispatch, JobUnit

from .conftest import inward_data, job_row

pytestmark = pytest.mark.django_db


def test_login_page_and_redirect_when_anonymous(client):
    assert client.get("/login/").status_code == 200
    response = client.get("/desk/")
    assert response.status_code == 302 and "/login/" in response["Location"]


def test_health_is_public(client):
    assert client.get("/health/").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "role, expected",
    [
        ("coordinator", "/desk/"),
        ("technician", "/workshop/"),
        ("store", "/store/spares/"),
        ("manager", "/dashboard/"),
        ("admin_user", "/desk/"),
    ],
)
def test_home_redirects_by_role(request, login, role, expected):
    response = login(request.getfixturevalue(role)).get("/")
    assert response.status_code == 302 and response["Location"] == expected


def test_desk_pages(login, coordinator, flow, new_job):
    job = flow.diagnose(new_job())
    c = login(coordinator)
    for url in [
        "/desk/",
        "/inward/new/",
        "/desk/?stage=spares_pending",
        "/desk/?status=all&q=Sharma",
        f"/jobs/{job.pk}/",
        f"/inward/{job.inward_id}/",
        "/dispatch/",
        "/lookup/sender/?sender_mobile=9000000002",
        "/masters/senders/",
        "/search/",
    ]:
        assert c.get(url).status_code == 200, url
    # Modal actions render as HTMX fragments.
    for name in ["edit", "hold", "cancel", "payment", "receipt"]:
        r = c.get(reverse(f"service:{name}", args=[job.pk]), HTTP_HX_REQUEST="true")
        assert r.status_code == 200, name
    # The dispatch form belongs to logistics; the desk only sees the list.
    assert c.get("/dispatch/new/").status_code == 403
    assert "Open dispatch desk" not in c.get("/dispatch/").content.decode()


def test_desk_has_no_n_plus_one(login, coordinator, product, django_assert_max_num_queries):
    """The desk is the all-jobs table, so it must not cost a query per row."""
    services.create_inward(coordinator, inward_data(), [job_row(product) for _ in range(12)])
    c = login(coordinator)
    # 15: one more since 28 Oct 2026 — Print Manifests' technicians with spares waiting.
    with django_assert_max_num_queries(15):
        assert c.get("/desk/").status_code == 200


def test_inward_form_creates_one_job_per_fan(login, coordinator, product, technician):
    data = {
        "sender_mobile": "90000 00001",
        "sender_type": "dealer",
        "sender_name": "Sharma",
        "sender_city": "Jaipur",
        "received_date": "2026-10-01",
        "no_of_boxes": "1",
        "jobs-TOTAL_FORMS": "3",
        "jobs-INITIAL_FORMS": "0",
        "jobs-MIN_NUM_FORMS": "1",
        "jobs-MAX_NUM_FORMS": "1000",
    }
    for i in range(3):
        data.update(
            {
                f"jobs-{i}-product": product.pk,
                f"jobs-{i}-warranty_status": "in_warranty",
                f"jobs-{i}-reported_issue": "Not starting",
                f"jobs-{i}-accessories_received": "Blades, canopy",
                f"jobs-{i}-priority": "normal",
            }
        )
    data["jobs-2-DELETE"] = "on"  # a removed row is ignored
    response = login(coordinator).post("/inward/new/", data)
    assert response.status_code == 302
    jobs = JobUnit.objects.order_by("id")
    assert jobs.count() == 2
    assert jobs[0].current_status == Status.PENDING_INSPECTION  # in the workshop pool
    assert jobs[0].assigned_technician is None
    assert jobs[0].inward.sender_mobile == "9000000001"
    # No technician picker anywhere on the inward form.
    assert b"assigned_technician" not in login(coordinator).get("/inward/new/").content


def test_hold_via_modal_redirects_with_htmx(login, coordinator, new_job):
    job = new_job()
    r = login(coordinator).post(
        reverse("service:hold", args=[job.pk]),
        {"reason": "customer_query", "remarks": "Waiting for photos"},
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and r["HX-Redirect"] == f"/jobs/{job.pk}/"
    job.refresh_from_db()
    assert job.current_status == Status.ON_HOLD


def test_workflow_error_is_shown_on_the_form(login, coordinator, new_job):
    job = new_job()
    r = login(coordinator).post(
        reverse("service:payment", args=[job.pk]),
        {"amount": "100", "mode": "upi", "received_on": "2026-10-01"},
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200  # in-warranty job: payment allowed, no error
    r = login(coordinator).post(
        reverse("service:cancel", args=[job.pk]), {"reason": ""}, HTTP_HX_REQUEST="true"
    )
    assert b"This field is required" in r.content


def test_technician_screens(login, technician, technician2, flow, new_job, spare):
    job = new_job()
    flow.assign(job)
    c = login(technician)
    assert c.get("/tech/")["Location"] == "/workshop/"  # old address still works
    page = c.get("/workshop/")
    assert page.status_code == 200 and job.display_no.encode() in page.content
    assert c.get(f"/jobs/{job.pk}/").status_code == 200
    # Diagnosis modal (HTMX) and its full-page fallback both render.
    assert c.get(f"/jobs/{job.pk}/diagnose/", HTTP_HX_REQUEST="true").status_code == 200
    assert c.get(f"/jobs/{job.pk}/diagnose/").status_code == 200
    r = c.post(
        f"/jobs/{job.pk}/diagnose/",
        {
            "fault_description": "Capacitor weak",
            "outcome": "spares_needed",
            "spare_id": [spare.pk],
            "spare_qty": ["2"],
        },
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and r["HX-Redirect"]
    job.refresh_from_db()
    assert job.current_status == Status.SPARES_REQUESTED
    assert job.receipts.get().lines.get().qty_required == 2
    # Shared workshop: another technician sees it too and could continue it.
    assert login(technician2).get(f"/jobs/{job.pk}/").status_code == 200
    # ...and technicians can't open desk screens.
    assert login(technician).get("/desk/").status_code == 403
    assert login(technician).get("/jobs/").status_code == 302  # old Jobs page → the desk


def test_diagnosis_modal_validation(login, technician, flow, new_job):
    job = flow.assign(new_job())
    c = login(technician)
    base = {"fault_description": "x"}
    # Spares needed but nothing picked.
    r = c.post(
        f"/jobs/{job.pk}/diagnose/", {**base, "outcome": "spares_needed"}, HTTP_HX_REQUEST="true"
    )
    assert b"Add at least one spare part" in r.content
    # No spares + "repair done now" needs the work done.
    r = c.post(
        f"/jobs/{job.pk}/diagnose/",
        {**base, "outcome": "no_spares", "finish": "now"},
        HTTP_HX_REQUEST="true",
    )
    assert b"Describe the repair" in r.content
    job.refresh_from_db()
    assert job.current_status == Status.PENDING_INSPECTION


def test_diagnosis_modal_no_spares_shortcut(login, technician, flow, new_job):
    job = flow.assign(new_job())
    r = login(technician).post(
        f"/jobs/{job.pk}/diagnose/",
        {
            "fault_description": "Loose wire",
            "outcome": "no_spares",
            "finish": "now",
            "work_done": "Tightened terminal, tested",
        },
    )
    assert r.status_code == 302
    job.refresh_from_db()
    assert job.current_status == Status.REPAIR_COMPLETED  # waits to be packed


def test_workshop_is_read_only_for_desk(login, coordinator, flow, new_job):
    flow.assign(new_job())
    page = login(coordinator).get("/workshop/")
    assert page.status_code == 200
    assert b'hx-get="/jobs/' not in page.content  # no Diagnose buttons for non-technicians
    assert b"data-moves=" not in page.content  # and nothing to drag on the board


def test_store_issue_and_technician_acknowledge(login, store, technician, flow, new_job):
    job = flow.to_receipt_approved(new_job())
    receipt = job.active_receipt
    c = login(store)
    assert c.get("/store/spares/").status_code == 200
    assert c.get(f"/store/receipts/{receipt.pk}/").status_code == 200
    r = c.post(f"/store/receipts/{receipt.pk}/issue/")
    assert r["Location"] == "/store/spares/?tab=issue"  # stays on the to-issue list
    issue = receipt.issues.get()
    t = login(technician)
    assert b"I received the parts" in t.get("/workshop/").content
    t.post(f"/issues/{issue.pk}/acknowledge/")
    job.refresh_from_db()
    assert job.current_status == Status.UNDER_REPAIR
    assert t.get(f"/jobs/{job.pk}/complete/").status_code == 200
    line = receipt.lines.get()
    r = t.post(
        f"/jobs/{job.pk}/complete/", {"work_done": "Done", "tested": "on", f"return_{line.pk}": "0"}
    )
    assert r.status_code == 302
    job.refresh_from_db()
    assert job.current_status == Status.REPAIR_COMPLETED


def test_repair_done_store_packs_desk_reviews_then_logistics(
    login, technician, coordinator, store, logistics, flow, new_job
):
    """15 Oct 2026. Technician: Repair done -> Repair completed (no dispatch prompt).
    Store (Packing page): Packed -> the desk. Desk: Send to dispatch (no courier / docket)
    -> Ready for dispatch. Logistics: picks it up on the Dispatch desk."""
    job = flow.to_under_repair(new_job())
    line = job.active_receipt.lines.get()
    t = login(technician)
    r = t.post(
        f"/jobs/{job.pk}/complete/", {"work_done": "", "tested": "on", f"return_{line.pk}": "0"}
    )
    page = t.get(r["Location"]).content.decode()
    done = f"Repair completed for Job {job.display_no} ({job.product}). Pending store packing"
    assert done in page
    assert t.post(f"/jobs/{job.pk}/packed/").status_code == 403  # not the technician's step
    job.refresh_from_db()
    assert job.current_status == Status.REPAIR_COMPLETED

    # The desk no longer packs.
    d = login(coordinator)
    assert d.post(f"/jobs/{job.pk}/packed/").status_code == 403
    assert f"/jobs/{job.pk}/packed/" not in d.get("/desk/").content.decode()

    s = login(store)
    packing = s.get("/store/packing/").content.decode()
    assert job.display_no in packing and "Packed" in packing and "Fans to pack" in packing
    r = s.post(f"/jobs/{job.pk}/packed/", {"next": "/store/packing/"})
    assert r["Location"] == "/store/packing/"
    job.refresh_from_db()
    assert job.current_status == Status.PACKED

    d = login(coordinator)
    desk = d.get("/desk/").content.decode()
    assert "Packed — Review (1)" in desk and f"/jobs/{job.pk}/send-to-dispatch/" in desk
    assert "Packed — review &amp; send to dispatch" in desk  # the bell
    assert 'href="/dispatch/new/"' not in desk  # no dispatch form for the desk
    r = d.post(f"/jobs/{job.pk}/send-to-dispatch/", {"next": "/desk/"})
    assert r["Location"] == "/desk/"
    job.refresh_from_db()
    assert job.current_status == Status.READY_FOR_DISPATCH
    assert "Packed — Review (" not in d.get("/desk/").content.decode()

    queue = login(logistics).get("/dispatch/new/").content.decode()
    assert job.display_no in queue and "Complete Dispatch" in queue


def test_logistics_role_dispatches(login, logistics, flow, new_job):
    """Logistics lands on the Dispatch desk, has Dispatch desk + Dispatches + Ops board in the
    menu, and alone completes a dispatch with courier, docket and date."""
    job = flow.to_ready(new_job())
    c = login(logistics)
    assert c.get("/")["Location"] == "/dispatch/new/"
    page = c.get("/dispatch/").content.decode()
    assert 'href="/dispatch/new/"' in page and 'href="/dispatch/"' in page
    assert 'href="/ops/"' in page and 'href="/desk/"' not in page
    r = c.post(
        "/dispatch/new/",
        {
            "jobs": [job.pk],
            "dispatch_date": timezone.localdate().isoformat(),
            "docket_lr_no": "LR-881",
        },
    )
    assert r.status_code == 302, r.content.decode()[:2000]
    job.refresh_from_db()
    assert job.current_status == Status.CLOSED  # dispatching closes the job
    page = login(logistics).get(f"/jobs/{job.pk}/").content.decode()
    assert "✓ Closed" in page and "Close job" not in page
    board = c.get("/ops/").content.decode()
    assert "DISPATCHED" in board[board.index('aria-label="Dispatches of the day"') :]


def test_desk_default_order_is_newest_job_number(login, coordinator, new_job):
    """The desk lists newest job number first by default, regardless of received date."""
    first, second, third = new_job(), new_job(), new_job()
    # The newest job was received earliest: it still comes first (no reshuffle by date).
    third.inward.received_date = timezone.localdate() - datetime.timedelta(days=9)
    third.inward.save()
    html = login(coordinator).get("/desk/").content.decode()
    assert (
        html.index(third.display_no) < html.index(second.display_no) < html.index(first.display_no)
    )


def test_dispatch_builder(login, logistics, flow, new_job):
    job = flow.no_fault_ready(new_job())
    c = login(logistics)
    assert c.get(f"/dispatch/new/?jobs={job.pk}").status_code == 200
    r = c.post(
        "/dispatch/new/",
        {
            "jobs": [job.pk],
            "dispatch_date": "2026-10-03",
        },
    )
    dispatch = Dispatch.objects.get()
    assert r["Location"] == f"/dispatch/{dispatch.pk}/"
    page = c.get(f"/dispatch/{dispatch.pk}/").content.decode()
    # "To" is who sent the fans in (the dispatch no longer has its own "dispatched to").
    assert f"<dd>{job.inward.sender_name}</dd>" in page and "Freight" not in page


@pytest.mark.parametrize("kind", ["job_card", "receipt"])
def test_pdfs_render(login, coordinator, flow, new_job, kind):
    job = flow.to_receipt_approved(new_job())
    c = login(coordinator)
    if kind == "job_card":
        url = f"/jobs/{job.pk}/card.pdf"
    else:
        url = f"/receipts/{job.active_receipt.pk}.pdf"
    r = c.get(url)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_there_is_no_dispatch_note(login, logistics, flow, new_job):
    # Removed 14 Oct 2026: the dispatch page has no "Dispatch note" button and no PDF.
    job = flow.no_fault_ready(new_job())
    d = services.create_dispatch(logistics, [job], {})
    c = login(logistics)
    page = c.get(f"/dispatch/{d.pk}/").content.decode()
    assert "Dispatch note" not in page and "note.pdf" not in page
    assert c.get(f"/dispatch/{d.pk}/note.pdf").status_code == 404


def test_manager_is_read_only(login, manager, new_job):
    job = new_job()
    c = login(manager)
    assert c.get("/dashboard/").status_code == 200
    assert c.get("/reports/")["Location"] == "/dashboard/"  # Reports merged into the Dashboard
    assert c.get(f"/jobs/{job.pk}/").status_code == 200
    assert c.get("/inward/new/").status_code == 403
    assert c.post(reverse("service:cancel", args=[job.pk]), {"reason": "x"}).status_code == 403


@pytest.mark.parametrize(
    "slug",
    [
        "pending",
        "holds",
        "ageing",
        "turnaround",
        "spares",
        "faults",
        "repeats",
        "warranty",
        "technicians",
    ],
)
def test_reports_render_and_export(login, manager, flow, new_job, slug):
    flow.to_ready(new_job(warranty=Warranty.CHARGEABLE))
    c = login(manager)
    assert c.get(f"/reports/{slug}/").status_code == 200
    r = c.get(f"/reports/{slug}/?format=xlsx")
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_admin_user_management(login, admin_user):
    c = login(admin_user)
    assert c.get("/users/").status_code == 200
    r = c.post(
        "/users/new/",
        {
            "username": "neha",
            "first_name": "Neha",
            "password": "Workshop#2026",
            "roles": [],
            "is_active": "on",
        },
    )
    assert r.status_code == 302
    for kind in ["products", "couriers", "senders", "spares"]:
        assert c.get(f"/masters/{kind}/").status_code == 200
        assert c.get(f"/masters/{kind}/new/").status_code == 200
    # Fault categories were retired (14 Oct 2026): no card, no list.
    assert c.get("/masters/faults/").status_code == 404
    assert "Fault categories" not in c.get("/masters/").content.decode()


def test_store_can_edit_spares_but_not_users(login, store):
    c = login(store)
    assert c.get("/masters/spares/").status_code == 200
    assert c.get("/masters/products/").status_code == 403
    assert c.get("/users/").status_code == 403


def test_dashboard_renders_for_desk_and_manager(
    login, coordinator, manager, technician, flow, new_job
):
    # Works on an empty database too.
    assert login(manager).get("/dashboard/").status_code == 200
    job = flow.diagnose(new_job())
    for user in (coordinator, manager):
        page = login(user).get("/dashboard/")
        assert page.status_code == 200
        assert b"Open fans by step" in page.content
    assert login(technician).get("/dashboard/").status_code == 403
    # Pipeline rows link to the desk's job table filtered by step.
    page = login(coordinator).get("/desk/?step=receipt")
    assert job.display_no.encode() in page.content
    assert job.display_no.encode() not in login(coordinator).get("/desk/?step=repair").content


def test_header_shows_role_pills(login, store, coordinator):
    page = login(store).get("/store/spares/").content.decode()
    menu = r'font-bold text-slate-900">[^<]*</p>\s*<p class="text-xs text-muted">([^<]*)</p>'
    roles = re.search(menu, page).group(1)  # the role line in the account menu
    assert "Store" in roles and "coordinator" not in roles.lower()
    # Just the store's two pages in the nav (no Desk since 26 Oct 2026).
    assert ">Spare issue</span>" in page and ">Packing</span>" in page
    assert ">Desk</span>" not in page and ">Jobs</span>" not in page
    page = login(coordinator).get("/desk/").content
    assert b"New Inward Job" in page


# --- Spares request → desk approval (with payment) → store -------------------------------


def test_blank_reported_issue_awaits_technician(coordinator, product):
    from service import services
    from service.constants import AWAITING_DIAGNOSIS_TEXT

    from .conftest import inward_data, job_row

    inward = services.create_inward(
        coordinator, inward_data(), [job_row(product, reported_issue="")]
    )
    assert inward.jobs.get().reported_issue == AWAITING_DIAGNOSIS_TEXT


def test_store_sees_spares_only_after_desk_approval(login, coordinator, store, flow, new_job):
    job = flow.diagnose(new_job())
    assert job.current_status == Status.SPARES_REQUESTED

    def to_issue():  # the store's To issue list (the bell may already mention the request)
        page = login(store).get("/store/spares/").content.decode()
        start, end = (
            f"<section x-show=\"$store.pageTab.tab === '{k}'" for k in ("issue", "issued")
        )
        return page.split(start, 1)[1].split(end)[0]

    # Requested by the technician but not yet approved: nothing to issue yet.
    assert job.display_no not in to_issue()
    # The desk sees the indicator and the approval modal with the receipt download.
    desk = login(coordinator)
    assert b"Spares Pending Approval (1)" in desk.get("/desk/").content
    modal = desk.get(reverse("service:receipt", args=[job.pk]), HTTP_HX_REQUEST="true")
    assert b"Spares receipt" in modal.content and b"asked for" not in modal.content
    # In warranty: each part starts Covered (FOC); any part can be switched to Chargeable.
    html = modal.content.decode()
    assert "Covered (FOC)" in html and "Chargeable" in html and 'name="rate_' in html
    assert re.search(r'value="foc"[^>]*checked', html)
    line = job.receipts.get().lines.get()
    desk.post(reverse("service:receipt", args=[job.pk]), {f"line_{line.pk}": "1"})
    assert job.display_no in to_issue()


def test_chargeable_approval_requires_payment_and_shows_it(login, coordinator, flow, new_job):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    line = job.receipts.get().lines.get()
    url = reverse("service:receipt", args=[job.pk])
    c = login(coordinator)
    r = c.post(url, {f"line_{line.pk}": "1"}, HTTP_HX_REQUEST="true")
    assert b"Enter the amount received" in r.content  # payment details missing
    job.refresh_from_db()
    assert job.current_status == Status.SPARES_REQUESTED
    r = c.post(
        url,
        {
            f"line_{line.pk}": "1",
            "amount": "450.00",
            "mode": "upi",
            "reference_no": "UTR998877",
            "received_on": "2026-10-05",
        },
        HTTP_HX_REQUEST="true",
    )
    assert r["HX-Redirect"] == f"/jobs/{job.pk}/"
    job.refresh_from_db()
    assert job.current_status == Status.RECEIPT_APPROVED
    payment = job.payments.get()
    assert payment.amount == Decimal("450.00") and payment.reference_no == "UTR998877"
    sheet = c.get(f"/jobs/{job.pk}/").content
    assert b"UTR998877" in sheet and b"Paid" in sheet


def test_request_spares_button_preselects_yes(login, technician, flow, new_job):
    job = flow.assign(new_job())
    modal = login(technician).get(f"/jobs/{job.pk}/diagnose/?spares=1", HTTP_HX_REQUEST="true")
    assert b"'spares_needed'" in modal.content


def test_store_tabs_render(login, store, flow, new_job):
    flow.to_receipt_approved(new_job())
    page = login(store).get("/store/spares/?tab=hold").content
    for label in (b"To issue", b"Issued", b"On hold", b"Returns", b"Issue parts", b"Out of stock"):
        assert label in page


# --- Job list progress column ------------------------------------------------------------


def test_progress_follows_the_seven_steps(flow, new_job, coordinator, store, technician, logistics):
    from service import workflow
    from service.constants import HoldReason

    job = flow.assign(new_job())
    assert job.progress == 14  # inward & warranty
    flow.diagnose(job)
    assert job.progress == 43  # spares listed
    flow.to_receipt_approved(n := new_job())
    assert n.progress == 57
    workflow.put_on_hold(n, HoldReason.SPARE, store)
    assert n.progress == 57  # on hold keeps its step
    flow.to_under_repair(r := new_job())
    assert r.progress == 71
    flow.to_ready(d := new_job())
    assert d.progress == 85
    services.create_dispatch(logistics, [d], {})
    assert d.progress == 100
    shortcut = flow.diagnose(new_job(), outcome=Outcome.REPAIRABLE_NO_SPARES)
    assert shortcut.progress == 71  # skipped steps 3–4
    cancelled = new_job()
    services.cancel_job(cancelled, coordinator, "dup")
    assert cancelled.progress is None


def test_job_table_columns_and_progress_pill(login, coordinator, flow, new_job):
    flow.diagnose(new_job())
    html = login(coordinator).get("/desk/").content.decode()
    head = html[html.index("<thead>") : html.index("</thead>")]
    order = ["Job", "Model", "Sender", "Status", "Warranty", "Progress", "Age"]
    positions = [head.index(f'title="Sort by {name.lower()}"') for name in order]
    assert positions == sorted(positions)
    assert "Technician" not in head
    assert "43%" in html and "from-blue-500 to-indigo-600" in html


def test_progress_bar_colour_follows_the_job():
    """Blue while moving, amber while held (at its held step), emerald when done."""
    from types import SimpleNamespace

    from core.templatetags.ui import progress_bar

    def bar(step, status):
        return progress_bar(SimpleNamespace(progress_step=step, current_status=status))

    moving = bar(3, Status.SPARES_REQUESTED)
    assert ">43%</span>" in moving and "from-blue-500" in moving and "width:43%" in moving
    held = bar(4, Status.ON_HOLD)
    assert "bg-amber-500" in held and "57%" in held and "(on hold)" in held
    assert "bg-emerald-500" in bar(7, Status.DISPATCHED)
    assert "Cancelled" in bar(None, Status.CANCELLED)


def test_desk_shows_workshop_pool_card_not_assignment(login, coordinator, new_job):
    new_job()
    html = login(coordinator).get("/desk/").content.decode()
    assert ">In workshop</p>" in html
    assert "To assign" not in html and "With technician" not in html


def test_desk_cards_skip_empty_stages(login, coordinator, new_job):
    """Only stages holding at least one fan get a card. A queue with nothing in it is
    not work, and a row of zeroes pushed the job table below the fold."""
    new_job()  # lands in "In workshop" and nowhere else
    html = login(coordinator).get("/desk/").content.decode()
    assert ">In workshop</p>" in html
    for empty_stage in (
        "Spares pending approval",
        "Estimate &amp; Payment",
        "At store",
        "In repair",
        "Unrepairable",
        "Ready to dispatch",
        "On hold",
    ):
        assert f">{empty_stage}</p>" not in html


def test_desk_cards_keep_pipeline_order(login, coordinator, new_job, flow):
    """Cards that do render stay in pipeline order, not count order."""
    new_job()
    flow.to_ready(new_job())
    html = login(coordinator).get("/desk/").content.decode()
    assert html.index(">In workshop</p>") < html.index(">Ready to dispatch</p>")


def test_desk_embeds_the_job_table(login, coordinator, new_job):
    """The desk carries the jobs table itself, and a card is a stage filter for it."""
    job = new_job()
    html = login(coordinator).get("/desk/").content.decode()
    assert job.display_no in html and 'id="job-results"' in html
    assert 'name="q"' in html and "Excel" in html
    # The old bottom widgets are gone.
    assert "Oldest open fans" not in html and "Recent inwards" not in html
    # A card filters this page rather than linking away to /jobs/.
    assert 'href="/desk/?stage=in_workshop"' in html
    # Each card carries its stage colour (Workshop teal, 20 Oct 2026): a short bar and the icon
    # chip — In workshop is sky.
    assert "bg-sky-50 text-sky-700 ring-sky-100" in html and "rounded-full bg-sky-400" in html

    filtered = login(coordinator).get("/desk/", {"stage": "on_hold"}).content.decode()
    assert job.display_no not in filtered


def test_animated_logo_in_layout(login, coordinator):
    html = login(coordinator).get("/desk/").content.decode()
    # One logo per placement, each with its own gradient ids; only the blades group animates.
    for uid in ("side", "drawer", "top"):
        assert f'id="animated-blades-{uid}"' in html
        assert f"url(#fz-{uid}-blade)" in html
    assert html.count('class="animated-blades"') == 3


def test_logo_is_the_fan_alone_and_the_wordmark_has_its_technician(login, coordinator):
    """13 Oct 2026: no ring, arcs or wrench round the fan — just the blades and hub, turning —
    and "Acme Service" with the technician (the approved reference drawing) standing by the
    last "e" wherever it is written."""
    from django.template.loader import render_to_string
    from django.test import Client

    logo = render_to_string("components/logo.html", {"uid": "t"})
    for old_frame in ('r="38"', "-teal", "rotate(-25)"):
        assert old_frame not in logo
    assert logo.count("M50.6 15.5") == 3 and 'r="11.5"' in logo  # three blades + hub
    desk = login(coordinator).get("/desk/").content.decode()
    sign_in = Client().get("/login/").content.decode()  # signed out: the login page itself
    for html in (desk, sign_in):  # sidebar + drawer; the login page's two placements
        assert html.count('class="fz-mascot"') == 2
        assert '>Acme<span class="font-semibold' in html
        assert ' Servic<span class="fz-e">e<img class="fz-mascot"' in html
        assert 'aria-hidden="true"' in html.split('class="fz-mascot"', 1)[1][:200]  # decoration
        # the technician is the reference picture itself, used as is
        assert 'src="/static/img/technician.png"' in html.split('class="fz-mascot"', 1)[1][:80]


def test_help_page_and_sidebar_widget(login, coordinator, technician):
    page = login(technician).get("/help/")
    assert page.status_code == 200 and b"The journey of one fan" in page.content
    text = page.content.decode()
    assert "Send to dispatch" in text and "The job closes by itself" in text
    assert "Packing → check the fan" in text and "Replacement" in text
    assert "Yuga" in text and "Dinesh" in text and "Why fear when they are here" in text
    html = login(coordinator).get("/desk/").content.decode()
    assert "Need help?" in html and 'href="/help/"' in html
    assert 'id="global-search"' in html  # Ctrl+K target


def test_new_inward_page_sections(login, coordinator):
    html = login(coordinator).get("/inward/new/").content.decode()
    for text in (
        "New <span",
        "1. Who sent it?",
        "2. Fans in the box",
        "Save inward",
        "Add another fan",
        "Known sender lookup",
    ):
        assert text in html, text
    assert "{#" not in html and "{%" not in html
    # Removed 16 Oct 2026: new fan rows start blank, no "Auto-copy from above" switch.
    assert "Auto-copy" not in html and "autoCopy" not in html and "copy the model" not in html
    assert 'x-data="formset()"' in html


def test_jobs_page_removed_desk_is_the_job_list(login, coordinator, manager, store, technician):
    """The Jobs page is gone: /jobs/ redirects to the desk keeping its filters, the nav has no
    Jobs item, and managers can view the desk without its coordinator-only buttons. The store
    is sent to its own Spare issue page (26 Oct 2026)."""
    r = login(coordinator).get("/jobs/?stage=on_hold&q=abc")
    assert r.status_code == 302 and r["Location"] == "/desk/?stage=on_hold&q=abc"
    desk = login(coordinator).get("/desk/").content.decode()
    assert 'href="/jobs/"' not in desk and "New Inward Job" in desk
    html = login(manager).get("/desk/").content.decode()
    assert 'id="job-results"' in html and 'href="/desk/"' in html
    assert reverse("service:dispatch_new") not in html
    assert reverse("service:inward_new") not in html
    assert login(store).get("/desk/")["Location"] == "/store/spares/"
    assert login(technician).get("/desk/").status_code == 403


def test_desk_greets_the_user(login, coordinator):
    coordinator.first_name = "dinesh"
    coordinator.save()
    html = login(coordinator).get("/desk/").content.decode()
    assert "Hello Dinesh," in html and "Service Desk</h1>" not in html


def test_desk_table_sorts_by_any_column(login, coordinator, product):
    """Headings sort the whole filtered list server side; newest fans come first by default."""
    other_product = Product.objects.create(name="Zephyr 900", sweep_size="900 mm")
    nine_days_ago = timezone.localdate() - datetime.timedelta(days=9)
    old = services.create_inward(
        coordinator, inward_data(received_date=nine_days_ago), [job_row(other_product)]
    ).jobs.get()
    new = services.create_inward(coordinator, inward_data(), [job_row(product)]).jobs.get()
    c = login(coordinator)

    def order(**params):
        html = c.get("/desk/", params).content.decode()
        body = html[html.index("<tbody>") :]
        return sorted([old, new], key=lambda j: body.index(j.display_no))

    assert order() == [new, old]  # default: newest first
    assert order(sort="age") == [old, new]
    by_model = sorted([old, new], key=lambda j: j.product.name.lower())
    assert order(sort="model") == by_model
    assert order(sort="-model") == by_model[::-1]
    for key in ("job", "sender", "status", "warranty", "progress", "-progress", "junk"):
        assert c.get("/desk/", {"sort": key}).status_code == 200, key
    # The active heading shows its direction and offers the reverse; others offer A–Z.
    html = c.get("/desk/", {"sort": "model"}).content.decode()
    assert 'aria-sort="ascending"' in html and "sort=-model" in html and "sort=sender" in html
    # The sort survives filtering: the filter form carries it.
    assert 'name="sort" id="sort-input" value="model"' in html


def test_workshop_stage_tabs_board_and_drag_moves(login, technician, store, flow, new_job):
    """Stage tabs (empty ones inert), Focus/Board layouts, and per-card board moves that only
    open the card's own next step — never a direct status change."""
    import json
    from html import unescape

    waiting = new_job()
    parts = flow.to_receipt_approved(new_job())
    issue = services.issue_spares(parts.active_receipt, store)
    repairing = flow.to_under_repair(new_job())
    html = login(technician).get("/workshop/?view=board&stage=parts").content.decode()

    assert "workshop('board', 'parts', '" in html
    tab = re.search(r'data-stage="held"[^>]*>', html).group(0)
    assert "disabled aria-disabled" in tab  # empty stage: dimmed and inert
    assert "aria-disabled" not in re.search(r'data-stage="parts"[^>]*>', html).group(0)
    assert 'id="col-held"' in html  # ...but still a column on the board
    moves = {
        unescape(m.group(2)): json.loads(unescape(m.group(1)))
        for m in re.finditer(r'data-moves="([^"]*)" data-job="([^"]*)"', html)
    }
    diagnose = f"/jobs/{waiting.pk}/diagnose/"
    assert moves[waiting.display_no] == {
        "listed": {"url": diagnose + "?spares=1", "mode": "modal"},
        "repair": {"url": diagnose, "mode": "modal"},
    }
    assert moves[parts.display_no]["repair"]["url"] == f"/issues/{issue.pk}/acknowledge/"
    assert moves[parts.display_no]["repair"]["mode"] == "post"
    assert set(moves[repairing.display_no]) == {"listed"}  # more spares only
    assert all("held" not in m for m in moves.values())  # holds stay with the desk/store
    # Bad stage/view values fall back to the defaults (no stage: phones take the priority one).
    assert "workshop('focus', '', '" in (
        login(technician).get("/workshop/?view=x&stage=nope").content.decode()
    )


def test_acknowledge_only_redirects_within_the_site(login, technician, store, flow, new_job):
    job = flow.to_receipt_approved(new_job())
    issue = services.issue_spares(job.active_receipt, store)
    r = login(technician).post(
        f"/issues/{issue.pk}/acknowledge/", {"next": "https://evil.example/"}
    )
    assert r["Location"] == "/workshop/"
    job2 = flow.to_receipt_approved(new_job())
    issue2 = services.issue_spares(job2.active_receipt, store)
    r = login(technician).post(
        f"/issues/{issue2.pk}/acknowledge/", {"next": "/workshop/?view=board"}
    )
    assert r["Location"] == "/workshop/?view=board"


def test_diagnose_modal_has_no_fault_category_and_new_header(login, technician, new_job):
    job = new_job()
    html = login(technician).get(f"/jobs/{job.pk}/diagnose/", HTTP_HX_REQUEST="true")
    html = html.content.decode()
    assert "Diagnose Fan" in html and job.display_no in html and str(job.product) in html
    assert "fault_category" not in html and "Fault category" not in html
    assert "Describe the diagnosed fault in detail..." in html
    assert "Not repairable" in html and "backdrop-blur-sm" in html
    assert "items-center justify-center p-4" in html  # centred on phones too


def test_diagnosis_saves_typed_spares_to_the_parts_list(login, technician, new_job, spare):
    """A typed-in part becomes a Spare (auto SP- code) so it is offered next time; a typed
    name that matches an existing part, in any case, reuses it."""
    from masters.models import Spare

    job = new_job()
    r = login(technician).post(
        f"/jobs/{job.pk}/diagnose/",
        {
            "fault_description": "Blades warped, capacitor weak",
            "outcome": "spares_needed",
            "spare_id": ["new", "new", str(spare.pk)],
            "spare_name": ["  Blade set -  Aero ", spare.spare_name.upper(), ""],
            "spare_qty": ["1", "2", "1"],
        },
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and r["HX-Redirect"]
    job.refresh_from_db()
    assert job.current_status == Status.SPARES_REQUESTED
    new = Spare.objects.get(spare_name="Blade set - Aero")
    assert new.category == "blade" and new.is_active and new.created_by == technician
    assert new.source == "diagnosis" and new.needs_review and new.learned_from == job.job_no
    lines = {line.spare_id: line.qty_required for line in job.receipts.get().lines.all()}
    assert lines[new.pk] == 1
    assert Spare.objects.filter(spare_name__iexact=spare.spare_name).count() == 1
    # The new part is offered by the type-ahead from now on.
    found = login(technician).get("/masters/spares/search/", {"q": "blade aero"}).json()
    assert found["results"][0]["name"] == "Blade set - Aero"


def test_diagnosis_not_repairable_fast_track(login, technician, new_job):
    job = new_job()
    r = login(technician).post(
        f"/jobs/{job.pk}/diagnose/",
        {"fault_description": "Motor burnt, body cracked", "outcome": "beyond_repair"},
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and r["HX-Redirect"]
    job.refresh_from_db()
    assert job.current_status == Status.BEYOND_REPAIR and not job.receipts.exists()


def test_typed_spare_is_kept_when_the_form_has_an_error(login, technician, new_job):
    job = new_job()
    r = login(technician).post(
        f"/jobs/{job.pk}/diagnose/",
        {
            "fault_description": "",  # required (23 Oct 2026): the error here
            "outcome": "",
            "spare_id": ["new"],
            "spare_name": ["Switch knob"],
            "spare_qty": ["3"],
        },
        HTTP_HX_REQUEST="true",
    )
    html = r.content.decode()
    picked = re.search(r'id="dx-picked"[^>]*>(.*?)</script>', html).group(1)
    assert "Switch knob" in picked and '"new": true' in picked


def test_workshop_cards_streamlined(login, technician, coordinator, new_job):
    """Greeting on phones, no search or layout switch, customer name beside the job number,
    no placeholder issue / "In workshop" tag, one Diagnose button, tinted stages, and no
    bottom tab bar for a technician (single tab) or on this page."""
    job = new_job()
    technician.first_name = "muthu"
    technician.save()
    html = login(technician).get("/workshop/").content.decode()
    assert "Hi Muthu," in html and ">Workshop</h1>" in html
    assert 'placeholder="Find job no. or model"' not in html and "setView(" not in html
    card = html[html.index("<article") : html.index("</article>")]
    assert f"{job.display_no} <span" in card and f"({job.inward.sender_name})" in card
    assert "Awaiting Technician Diagnosis" not in card and "In workshop" not in card
    assert "Diagnose fault" in card and "Request spares" not in card
    assert "border-amber-400 bg-amber-50/40" in html
    assert "fixed inset-x-3 bottom-3" not in html  # bottom tab bar
    # A real complaint still shows; coordinators keep the bar on other pages.
    job.reported_issue = "Making noise at speed 5"
    job.save()
    assert "Making noise at speed 5" in login(technician).get("/workshop/").content.decode()
    assert "fixed inset-x-3 bottom-3" in login(coordinator).get("/desk/").content.decode()
    assert (
        "fixed inset-x-3 bottom-3" not in login(technician).get(f"/jobs/{job.pk}/").content.decode()
    )


# --- Spares approval billing ----------------------------------------------------------------


def _approve(c, job, **data):
    line = job.receipts.get(status="raised").lines.get()
    return c.post(
        reverse("service:receipt", args=[job.pk]),
        {f"line_{line.pk}": "1", **data},
        HTTP_HX_REQUEST="true",
    )


PAID = {"amount": "300", "mode": "upi", "reference_no": "UTR1", "received_on": "2026-10-08"}


def _lines(job):
    return list(job.receipts.get(status="raised").lines.order_by("id"))


def test_line_items_charge_only_what_is_chargeable(login, coordinator, flow, new_job, spare2):
    """In-warranty fan, two parts: one covered, one chargeable at ₹120 × 2 → only ₹240 is
    collected; the job becomes "partial", the reason is required, the sheet shows each line."""
    job = flow.diagnose(new_job())
    receipt = job.receipts.get(status="raised")
    receipt.lines.create(spare=spare2, qty_required=2, created_by=coordinator)
    covered, charged = _lines(job)
    c = login(coordinator)
    url = reverse("service:receipt", args=[job.pk])
    post = {
        f"line_{covered.pk}": "1", f"bill_{covered.pk}": "foc",
        f"line_{charged.pk}": "2", f"bill_{charged.pk}": "chargeable", f"rate_{charged.pk}": "",
    }  # fmt: skip
    html = c.post(url, post, HTTP_HX_REQUEST="true").content.decode()
    assert "Enter the price." in html and "Say why" in html
    post |= {
        f"rate_{charged.pk}": "120",
        "billing_reason": "Bearing damaged by impact; capacitor covered",
    }
    html = c.post(url, post, HTTP_HX_REQUEST="true").content.decode()
    assert "Enter the amount received" in html  # ₹240 is chargeable, so payment is needed
    post |= {"amount": "240", "mode": "cash", "received_on": "2026-10-12"}
    r = c.post(url, post, HTTP_HX_REQUEST="true")
    assert r["HX-Redirect"], r.content.decode()[:500]
    job.refresh_from_db()
    covered.refresh_from_db()
    charged.refresh_from_db()
    assert job.current_status == Status.RECEIPT_APPROVED and job.billing == "partial"
    assert (covered.billing, charged.billing) == ("foc", "chargeable")
    assert charged.charge == Decimal("240.00") and covered.charge == 0
    assert (
        job.payments.get().amount == Decimal("240") and job.active_receipt.chargeable_total == 240
    )
    sheet = _sheet(job)
    assert "Covered (FOC)" in sheet and "Chargeable (₹240.00)" in sheet
    assert "Chargeable parts total: ₹240.00" in sheet
    assert "Partial charge: Bearing damaged by impact; capacitor covered" in sheet


def test_all_covered_needs_no_payment(login, coordinator, flow, new_job):
    job = flow.diagnose(new_job())  # in warranty: lines default to Covered (FOC)
    (line,) = _lines(job)
    r = _approve(login(coordinator), job)
    assert r["HX-Redirect"]
    job.refresh_from_db()
    line.refresh_from_db()
    assert job.current_status == Status.RECEIPT_APPROVED and job.billing == ""
    assert line.billing == "foc" and not job.payments.exists()


def test_covering_parts_on_a_chargeable_fan_needs_approver_and_reason(
    login, coordinator, flow, new_job
):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    (line,) = _lines(job)
    c = login(coordinator)
    modal = c.get(reverse("service:receipt", args=[job.pk]), HTTP_HX_REQUEST="true")
    assert re.search(r'value="chargeable"[^>]*checked', modal.content.decode())  # default
    post = {f"line_{line.pk}": "1", f"bill_{line.pk}": "foc"}
    html = _approve(c, job, **{f"bill_{line.pk}": "foc"}).content.decode()
    # On a chargeable fan the reason is the FOC waiver's remarks.
    assert "Enter who approved" in html and "Give the waiver remarks" in html
    r = _approve(
        c, job, **post, waived_by="Ops manager – Sadu", billing_reason="Repeat visit, goodwill"
    )
    assert r["HX-Redirect"]
    job.refresh_from_db()
    assert job.billing == "waived" and job.waived_by == "Ops manager – Sadu"
    assert not job.payments.exists() and not job.needs_payment
    sheet = _sheet(job)
    # A chargeable fan's free part is a waiver, printed once — never "Covered (FOC)".
    assert "Waived off (approved by Ops manager – Sadu): Repeat visit, goodwill" in sheet
    assert sheet.count("Repeat visit, goodwill") == 2  # once per copy (two copies)
    assert "Covered (FOC)" not in sheet and "Chargeable — waived (₹0.00)" in sheet
    assert "Chargeable — waived off, no charge" in sheet


def test_line_billing_rules_are_enforced_by_the_service(coordinator, flow, new_job):
    from service.workflow import WorkflowError

    job = flow.diagnose(new_job())
    (line,) = _lines(job)
    with pytest.raises(WorkflowError, match="enter the price"):
        services.approve_spares_request(
            job, coordinator, line_billing={line.pk: ("chargeable", None)}
        )
    with pytest.raises(WorkflowError, match="reason"):
        services.approve_spares_request(
            job, coordinator, line_billing={line.pk: ("chargeable", Decimal("99"))}
        )
    with pytest.raises(WorkflowError, match="Record the payment"):
        services.approve_spares_request(
            job, coordinator, line_billing={line.pk: ("chargeable", Decimal("99"))},
            billing_reason="Impact damage",
        )  # fmt: skip
    chargeable = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    (cline,) = _lines(chargeable)
    with pytest.raises(WorkflowError, match="who approved"):
        services.approve_spares_request(
            chargeable, coordinator, line_billing={cline.pk: ("foc", None)}, billing_reason="x"
        )


def _sheet(job):
    from django.template.loader import render_to_string

    from service.views.documents import sheet_context

    job = JobUnit.objects.with_list_related().get(pk=job.pk)
    return render_to_string(
        "service/pdf/job_sheet.html",
        {
            **sheet_context(job),
            "fit": "",
            "clip": 100000,
            "max_parts_slice": ":1000",
            "more_parts": 0,
        },
    )


def test_spares_receipt_stays_downloadable_after_approval(
    login, coordinator, technician, store, flow, new_job
):
    job = flow.to_receipt_approved(new_job())
    url = f"/jobs/{job.pk}/spares-receipt.pdf"
    for user in (coordinator, technician, store):
        r = login(user).get(url)
        assert r.status_code == 200 and r["Content-Type"] == "application/pdf", user
    page = login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    assert "Download spares receipt" in page and url in page
    assert "Spares receipt</a>" not in page  # no header button beside Job card (23 Oct 2026)
    assert url in login(technician).get("/workshop/").content.decode()
    # The requisition slip: logo, centred "Spare parts Requisition slip" + short serial; job
    # no., customer, model, date & time; a bordered Sl no. / part / qty table; two signatures.
    from django.template.loader import render_to_string

    from service.views.documents import slip_context

    receipt = job.active_receipt
    html = render_to_string("service/pdf/spares_receipt.html", slip_context(receipt))
    serial = receipt.receipt_no.rsplit("/", 1)[-1].zfill(5)
    assert "Spare parts Requisition slip" in html and f"S.No: {serial}" in html
    # Printed like the job sheet's title: bold, uppercase, widely letter-spaced.
    title_css = html.split(".sheet-head .title {", 1)[1].split("}", 1)[0]
    assert "text-transform: uppercase" in title_css and "letter-spacing: .15em" in title_css
    assert "acme-logo.png" in html
    assert receipt.receipt_no not in html  # the long reference is gone
    assert job.display_no in html and job.inward.sender_name in html and str(job.product) in html
    # Two compact boxes of four rows: job, customer, model, channel (left); who requested the
    # spares, the job's coordinator, when, and when the desk approved (right).
    approved, raised = receipt.approved_at.astimezone(), receipt.raised_at.astimezone()
    left, right = (html.split('class="box')[i].split("</table>")[0] for i in (1, 2))
    assert left.count("<tr>") == 4 and right.count("<tr>") == 4
    assert "Job no." in left and "Customer name" in left and "Fan model" in left
    assert '<td class="k">Channel</td><td class="v">Franchise / Dealer</td>' in left
    owner = job.assigned_coordinator
    assert (
        f'<td class="k">Coordinator</td><td class="v">{owner.get_full_name() or owner.username}'
        in right
    )
    assert "Date" not in left  # the dates are on the right
    tech = receipt.listed_by_technician
    assert "Requested by" in right and (tech.get_full_name() or tech.username) in right
    assert "Requested date" in right and f"{raised:%d %b %Y, %H:%M}" in right
    assert "Approved date" in right and f"{approved:%d %b %Y, %H:%M}" in right
    line = receipt.lines.get()
    assert f"<td>{line.spare.spare_name}</td>" in html and 'class="grid-table"' in html
    assert "Issued By" in html and "Received By" in html
    # Two A5 copies side by side on A4 landscape, like the job sheet; one sheet → no page no.
    # No copy labels on either half.
    assert "A4 landscape" in html and "Store copy" not in html and "Technician copy" not in html
    assert html.count('class="copy"') == 2 and "CUT HERE" in html and "Page 1 of" not in html
    for gone in ("(Technician)", "APPROVED", "Billing", "Rack"):
        assert gone not in html, gone
    # No receipt yet → 404.
    fresh = new_job()
    assert login(coordinator).get(f"/jobs/{fresh.pk}/spares-receipt.pdf").status_code == 404


def test_amount_field_is_empty_with_placeholder_not_zero(login, coordinator, flow, new_job):
    """No "0.00" value to type after (it became "0.00500"): empty with a placeholder, and the
    contents are selected on focus."""
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    job.receipts.get().lines.update(unit_rate=None)
    html = login(coordinator).get(reverse("service:receipt", args=[job.pk]), HTTP_HX_REQUEST="true")
    amount = re.search(r'<input[^>]*name="amount"[^>]*>', html.content.decode()).group(0)
    assert 'placeholder="0.00"' in amount and 'onfocus="this.select()"' in amount
    assert 'value="0' not in amount
    pay = login(coordinator).get(reverse("service:payment", args=[job.pk]), HTTP_HX_REQUEST="true")
    assert 'onfocus="this.select()"' in pay.content.decode()


def test_approval_reference_is_optional_for_cash(login, coordinator, flow, new_job):
    job = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    c = login(coordinator)
    modal = c.get(reverse("service:receipt", args=[job.pk]), HTTP_HX_REQUEST="true").content
    assert b"Transaction / UTR ref. no.</label>" in modal and b"(Optional)</label>" not in modal
    assert b'placeholder="Optional (e.g. UTR no., card slip, or cash receipt no.)"' in modal
    r = _approve(c, job, billing="full", amount="300", mode="cash", received_on="2026-10-08")
    assert r["HX-Redirect"]
    job.refresh_from_db()
    assert job.current_status == Status.RECEIPT_APPROVED
    assert job.payments.get().reference_no == ""


def test_screens_show_the_job_number_as_is_and_search_accepts_it(login, coordinator, new_job):
    job = new_job()
    # One format everywhere: FW00001 — no "#", no short form, no FZ/…/year.
    assert re.fullmatch(r"FW\d{5}", job.job_no) and job.display_no == job.job_no
    c = login(coordinator)
    page = c.get(f"/jobs/{job.pk}/").content.decode()
    assert f">{job.job_no}</h1>" in page and f"#{job.job_no[2:]}" not in page
    desk = c.get("/desk/").content.decode()
    assert job.display_no in desk
    for q in (job.job_no, job.job_no.lower(), job.job_no[2:], str(int(job.job_no[2:]))):
        assert c.get("/search/", {"q": q})["Location"] == f"/jobs/{job.pk}/", q
    assert job.display_no in c.get("/desk/", {"q": job.display_no}).content.decode()


def test_job_sheet_prints_for_anyone_who_can_see_the_job(
    login, coordinator, technician, store, flow, new_job, settings
):
    from django.template.loader import render_to_string

    job = flow.to_receipt_approved(new_job())
    url = f"/jobs/{job.pk}/print/"
    for user in (coordinator, technician, store):
        r = login(user).get(url)
        assert r.status_code == 200 and r["Content-Type"] == "application/pdf", user
        assert f"job-sheet-{job.job_no}" in r["Content-Disposition"]
    page = login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    assert page.count(url) >= 2  # top bar icon + "Print job sheet" in the job's menu
    settings.COMPANY = {
        "name": "Acme",
        "unit": "Acme Service Workshop • Head Office",
        "address": "1 MG Road\\nBengaluru",
        "phone": "080 1234",
        "email": "help@acme.example",
        "website": "acme.example",
    }
    from service.views.documents import sheet_context

    rendered = render_to_string(
        "service/pdf/job_sheet.html",
        {
            **sheet_context(job),
            "fit": "",
            "clip": 100000,
            "max_parts_slice": ":1000",
            "more_parts": 0,
        },
    )
    assert f"JOB NO. {job.display_no}" in rendered
    assert "Service Job Sheet" in rendered and "Head Office" not in rendered
    assert (
        "1 MG Road<br>Bengaluru" in rendered and "Tel: 080 1234 | help@acme.example" in rendered
    )
    assert "In warranty — covered (FOC), no charge" in rendered and "Received By" in rendered
    assert "Dispatch &amp; Delivery Details" not in rendered  # not dispatched yet
    assert "satisfaction" not in rendered
    assert job.inward.sender_name in rendered and str(job.product) in rendered


def test_desk_table_pager_and_page_size(login, coordinator, product):
    rows = [job_row(product) for _ in range(23)]
    services.create_inward(coordinator, inward_data(), rows)
    c = login(coordinator)
    html = c.get("/desk/").content.decode()
    assert "fit-screen" not in html  # the desk scrolls like a normal page again
    assert "Showing 1 to 10 of 23 jobs" in html  # 10 rows per page by default
    assert 'aria-current="page">1<' in html and "page=3" in html and "Next" in html
    html = c.get("/desk/", {"per": 25}).content.decode()
    assert "Showing 1 to 23 of 23 jobs" in html and "page=2" not in html
    assert '<option value="25" selected>' in html
    html = c.get("/desk/", {"per": 10, "page": 3}).content.decode()
    assert "Showing 21 to 23 of 23 jobs" in html
    # A size that isn't offered falls back to the default.
    assert "Showing 1 to 10 of 23" in c.get("/desk/", {"per": 999}).content.decode()
    # The filter form carries the size, so filtering keeps it.
    assert 'name="per" id="per-input" value="25"' in c.get("/desk/", {"per": 25}).content.decode()


def test_page_links_skip_with_ellipsis():
    from django.core.paginator import Paginator

    from service.views.desk import _page_links

    page = Paginator(range(200), 10).get_page(10)  # 20 pages, on page 10
    assert _page_links(page) == [1, None, 8, 9, 10, 11, 12, None, 20]
    assert _page_links(Paginator(range(30), 10).get_page(1)) == [1, 2, 3]


def test_ops_board_bays_and_role_moves(login, coordinator, technician, store, flow, new_job):
    """Four bays in U order; each strip's drops are only the steps this user can take."""
    import json
    from html import unescape

    fresh = new_job()  # inwarded
    asked = flow.diagnose(new_job())  # in workshop, spares requested
    approved = flow.to_receipt_approved(new_job())  # in store

    def strips(user):
        html = login(user).get("/ops/").content.decode()
        found = {}
        for m in re.finditer(r'<article data-job="([^"]+)"(.*?)>', html, re.S):
            moves = re.search(r'data-moves="([^"]*)"', m.group(2))
            found[m.group(1)] = json.loads(unescape(moves.group(1))) if moves else {}
        return html, found

    html, tech = strips(technician)
    assert html.index("1 · Inwarded") < html.index("2 · In workshop") < html.index("3 · In store")
    assert html.index("3 · In store") < html.index("4 · Ready for dispatch")
    assert set(tech[fresh.display_no]) == {"workshop"}  # diagnose
    assert tech[asked.display_no] == {}  # approving spares is the desk's job
    _, desk = strips(coordinator)
    assert desk[asked.display_no]["store"]["url"] == f"/jobs/{asked.pk}/receipt/"
    assert desk[fresh.display_no] == {}
    _, st = strips(store)
    issue = st[approved.display_no]["workshop"]
    assert issue["mode"] == "post" and "/issue/" in issue["url"]
    assert "REQ SPARES" in html and "TO ISSUE" in html and "NEW" in html
    # The store's issue POST comes back to the board.
    receipt = approved.active_receipt
    r = login(store).post(f"/store/receipts/{receipt.pk}/issue/", {"next": "/ops/"})
    assert r["Location"] == "/ops/"


def test_ops_header_shows_dispatches_of_the_day(login, coordinator, flow, new_job, logistics):
    """The ops page shows a departures board beside its filters; rows: dispatched today
    (green), ready (amber)."""
    ready = flow.to_ready(new_job())
    gone = flow.to_ready(new_job())
    services.create_dispatch(
        logistics,
        [gone],
        {
            "dispatch_date": timezone.localdate(),
        },
    )
    html = login(coordinator).get("/ops/").content.decode()
    board = html[html.index('aria-label="Dispatches of the day"') :]
    board = board[:6000]
    assert "Dispatches of the day" in board and 'x-text="clock"' in board
    assert f"{ready.display_no} {ready.inward.sender_name}" in board and "PACKING" in board
    assert "READY" in board and "DISPATCHED" in board and "HAND DEL" in board
    assert "BAY-4" not in board and "<span>log/stg</span>" in board
    assert board.count("grid h-[19px]") == 3  # 3 rows: two departures + one blank
    assert 'font-black text-emerald-400">DISPATCHED' in board
    # No global top bar on laptops (phones keep it for the menu); the page has its own header.
    assert re.search(r'<header class="[^"]*\blg:hidden\b', html)
    assert (
        re.search(r"\d+ active jobs?", html)
        and 'placeholder="Search job no., customer, model..."' in html
    )
    assert "Urgent</button>" not in html
    assert not re.search(
        r'<header class="[^"]*\blg:hidden\b', login(coordinator).get("/desk/").content.decode()
    )
    desk = login(coordinator).get("/desk/").content.decode()
    assert "Dispatches of the day" not in desk


def test_approval_redirect_drops_tab_and_repeat_click_is_friendly(
    login, coordinator, flow, new_job
):
    """The bug behind "Something went wrong": the redirect kept the job page's #tab, so the page
    never reloaded and a second click hit an already-approved request (404)."""
    job = flow.diagnose(new_job())
    c = login(coordinator)
    url = reverse("service:receipt", args=[job.pk])
    line = job.receipts.get().lines.get()
    here = f"http://testserver/jobs/{job.pk}/#spares"
    r = c.post(url, {f"line_{line.pk}": "1"}, HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL=here)
    # Back to this same page (the #spares ignored): a refresh — it reloads, and adds no history
    # entry, so one Back leaves the job page (23 Oct 2026).
    assert r["HX-Refresh"] == "true" and not r.has_header("HX-Redirect")
    again = c.post(url, {f"line_{line.pk}": "1"}, HTTP_HX_REQUEST="true")
    assert again.status_code == 200 and again["HX-Redirect"] == f"/jobs/{job.pk}/"
    modal = c.get(f"/jobs/{job.pk}/hold/", HTTP_HX_REQUEST="true").content.decode()
    assert 'hx-disabled-elt="find button[type=submit]"' in modal  # no double submits


def test_dispatch_desk_has_only_five_fields_and_repair_inputs_select_on_focus(
    login, logistics, technician, flow, new_job
):
    """16 Oct 2026: Dispatched to, Contact mobile, Address and Freight charges were removed."""
    from service.forms import DispatchForm
    from service.models import Dispatch

    assert list(DispatchForm().fields) == [
        "dispatch_date",
        "courier",
        "docket_lr_no",
        "invoice_ref",
        "remarks",
    ]
    job = flow.to_ready(new_job())
    c = login(logistics)
    page = c.get(f"/dispatch/new/?jobs={job.pk}").content.decode()
    for label in ["Dispatch date", "Courier name", "Docket / LR no.", "Invoice ref.", "Remarks"]:
        assert label in page, label
    for gone in ["dispatched_to", "contact_mobile", 'name="address"', "freight", "Freight"]:
        assert gone not in page, gone
    r = c.post(
        "/dispatch/new/",
        {
            "jobs": [job.pk],
            "dispatch_date": timezone.localdate().isoformat(),
        },
    )
    assert r.status_code == 302
    dispatch = Dispatch.objects.get()
    assert dispatch.consignees == job.inward.sender_name
    removed = ["dispatched_to", "contact_mobile", "address", "freight_amount"]
    assert not any(hasattr(dispatch, f) for f in removed)
    under = flow.to_under_repair(new_job())
    form = login(technician).get(f"/jobs/{under.pk}/complete/").content.decode()
    qty = re.search(r'<input[^>]*name="return_\d+"[^>]*>', form).group(0)
    assert 'placeholder="0"' in qty and "this.select()" in qty and 'value="0"' not in qty
    assert not re.search(r'<textarea[^>]*name="work_done"[^>]*required', form)


def test_estimate_amounts_select_on_focus_and_blank_is_zero(login, coordinator, flow, new_job):
    """Estimate modal: Spares / Labour / Tax start empty (0.00 placeholder, no literal 0),
    select their text on focus, and a field left blank saves as ₹0."""
    job = flow.diagnose(new_job(Warranty.CHARGEABLE))
    c = login(coordinator)
    form = c.get(f"/jobs/{job.pk}/estimate/", HTTP_HX_REQUEST="true").content.decode()
    for name in ("spares_amount", "labour_amount", "tax_amount"):
        field = re.search(rf'<input[^>]*name="{name}"[^>]*>', form).group(0)
        assert 'placeholder="0.00"' in field and "this.select()" in field, name
        assert 'value="0' not in field and "required" not in field, name
    r = c.post(
        f"/jobs/{job.pk}/estimate/",
        {
            "spares_amount": "500",
            "labour_amount": "",
            "tax_amount": "",
            "shared_on": timezone.localdate().isoformat(),
        },
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code in (200, 204) and "HX-Redirect" in r.headers, r.content.decode()[:500]
    estimate = job.estimates.get()
    assert (estimate.spares_amount, estimate.labour_amount, estimate.tax_amount) == (
        Decimal("500.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )


def test_store_issued_tab_keeps_history_after_dispatch(
    login, store, coordinator, logistics, flow, new_job
):
    """Store › Issued lists every issued receipt — still awaiting the technician, and on
    finished (dispatched) jobs — with ✓ Issued, requested by, inward ref and quantity."""
    waiting = flow.to_receipt_approved(new_job())
    services.issue_spares(waiting.active_receipt, store)
    done = flow.to_ready(new_job())  # issued, acknowledged, repaired, packed
    services.create_dispatch(logistics, [done], {})
    html = login(store).get("/store/spares/").content.decode()
    issued_at, hold_at = (
        f"<section x-show=\"$store.pageTab.tab === '{k}'" for k in ("issued", "hold")
    )
    issued = html[html.index(issued_at) : html.index(hold_at)]
    assert done.display_no in issued and waiting.display_no in issued
    assert "✓ Issued" in issued and "Awaiting technician" in issued
    assert done.inward.inward_no in issued and "Requested by" in issued and "×1" in issued
    assert "<table" in issued  # a dense list, not cards


def test_workshop_history_tabs(login, technician, coordinator, logistics, flow, new_job):
    """Workshop: "Repair completed" (repair done or packed) and "Dispatched" tabs keep finished
    jobs visible read-only, outside "All stages"."""
    repaired = flow.to_under_repair(new_job())
    services.complete_repair(repaired, technician, work_done="Done")
    packed = flow.to_ready(new_job())
    gone = flow.to_ready(new_job())
    services.create_dispatch(logistics, [gone], {"dispatch_date": timezone.localdate()})
    html = login(technician).get("/workshop/").content.decode()
    done = html[html.index('<section id="done"') : html.index('<section id="dispatched"')]
    assert repaired.display_no in done and packed.display_no in done
    assert "✓ Repaired" in done and "Waiting for store packing" in done
    assert "Ready for dispatch · with logistics" in done and "<table" in done
    gone_html = html[html.index('<section id="dispatched"') :]
    gone_html = gone_html[: gone_html.index("</section>")]
    assert gone.display_no in gone_html
    assert f"✈ Dispatched {timezone.localdate():%d %b %Y}" in gone_html
    assert f"/jobs/{gone.pk}/print/" in gone_html and "Job history" in gone_html
    assert "Job sheet PDF" in gone_html and "Technician · Sender" in html
    assert "stage === 'dispatched'\"" in html  # only on its own tab, not under All stages


def test_desk_status_filter_and_merged_cards(login, coordinator, logistics, flow, new_job):
    """Desk: no stage dropdown; the status filter offers only Open / All / Completed /
    Dispatched; "Estimate & Payment" is one card; "Beyond repair" reads "Unrepairable"."""
    estimate = flow.diagnose(new_job(Warranty.CHARGEABLE))
    services.create_estimate(
        estimate,
        coordinator,
        spares_amount=Decimal("100"),
        labour_amount=Decimal("0"),
        tax_amount=Decimal("0"),
    )
    gone = flow.to_ready(new_job())
    services.create_dispatch(logistics, [gone], {})
    closed = flow.to_ready(new_job())
    services.create_dispatch(logistics, [closed], {})
    c = login(coordinator)
    html = c.get("/desk/").content.decode()
    select = html.split('name="status"', 1)[1].split("</select>", 1)[0]
    options = re.findall(r'<option value="([^"]*)"[^>]*>([^<]+)</option>', select)
    assert options == [
        ("", "Open jobs"),
        ("all", "All jobs"),
        ("completed", "Completed jobs"),
        ("dispatched", "Dispatched jobs"),
    ]
    assert '<select name="stage"' not in html and "Any stage" not in html
    assert ">Estimate &amp; Payment</p>" in html and ">Estimate with customer</p>" not in html

    def listed(status):
        page = c.get(
            f"/desk/?status={status}", HTTP_HX_REQUEST="true", HTTP_HX_TARGET="job-results"
        )
        return page.content.decode()

    # Dispatched = left on a dispatch, closed or not; Completed = repair finished, any stage.
    dispatched, completed = listed("dispatched"), listed("completed")
    assert gone.display_no in dispatched and closed.display_no in dispatched
    assert estimate.display_no not in dispatched
    assert gone.display_no in completed and closed.display_no in completed
    assert estimate.display_no not in completed


def test_dashboard_is_the_one_overview(login, coordinator, manager, logistics, flow, new_job):
    """Dashboard + Reports merged: one page with the KPIs, open fans by step (each job counted
    once), technicians, the 8-week trend, recent activity and — for managers — the reports.
    No "Reports" menu item any more."""
    from service.stages import PIPELINE

    flow.diagnose(new_job(Warranty.CHARGEABLE))
    gone = flow.to_ready(new_job())
    services.create_dispatch(logistics, [gone], {})
    html = login(manager).get("/dashboard/").content.decode()
    for text in (
        "Open fans",
        "Older than 10 days",
        "Dispatched · 30d",
        "Avg turnaround · 30d",
        "Open fans by step",
        "Technicians",
        "Warranty mix · 30d",
        "Received vs dispatched, last 8 weeks",
        "Recent activity",
        'href="/reports/turnaround/"',
    ):
        assert text in html, text
    assert "Unrepairable" in html and "Beyond repair" not in html
    assert 'href="/reports/"' not in html  # no Reports menu item
    # Every open job is in exactly one pipeline step.
    steps = [s for _label, statuses, _tone in PIPELINE.values() for s in statuses]
    assert len(steps) == len(set(steps))
    # Coordinators see the overview but not the manager-only report list.
    desk_html = login(coordinator).get("/dashboard/").content.decode()
    assert "Open fans by step" in desk_html and 'href="/reports/turnaround/"' not in desk_html


def test_approval_modal_chargeable_defaults_and_waiver_remarks(login, coordinator, flow, new_job):
    """Chargeable fan: every part starts Chargeable and the summary is the billing total (never
    "no payment needed"); switching a part to Covered (FOC) is a waiver that needs remarks and
    who approved it."""
    job = flow.diagnose(new_job(Warranty.CHARGEABLE))
    line = job.active_receipt.lines.get()
    c = login(coordinator)
    html = c.get(f"/jobs/{job.pk}/receipt/", HTTP_HX_REQUEST="true").content.decode()
    checked = re.search(rf'name="bill_{line.pk}" value="(\w+)"[^>]*checked', html)
    assert checked and checked.group(1) == "chargeable"
    assert "Total spares billing amount:" in html and "will be added to customer estimate" in html
    assert "FOC Waiver Applied: Approved by higher authority / special concession." in html
    post = {f"line_{line.pk}": "1", f"bill_{line.pk}": "foc", "remarks": ""}
    r = c.post(f"/jobs/{job.pk}/receipt/", post, HTTP_HX_REQUEST="true")
    body = r.content.decode()
    assert "Give the waiver remarks" in body and "Enter who approved covering parts free." in body
    job.refresh_from_db()
    assert job.current_status == Status.SPARES_REQUESTED  # not approved without remarks
    post |= {"billing_reason": "FOC goodwill waiver", "waived_by": "Management"}
    r = c.post(f"/jobs/{job.pk}/receipt/", post, HTTP_HX_REQUEST="true")
    job.refresh_from_db()
    assert job.current_status == Status.RECEIPT_APPROVED and job.billing == "waived"


def test_job_sheet_conditional_notes_received_via_and_dispatch(
    login, coordinator, logistics, flow, new_job
):
    """Job sheet: the notes box only when an issue / inward note was recorded; "Received via"
    sits in the Fan / Product box; the Dispatch & Delivery box only once dispatched."""
    from service.constants import AWAITING_DIAGNOSIS_TEXT

    job = flow.to_ready(new_job())
    job.reported_issue = AWAITING_DIAGNOSIS_TEXT  # nothing recorded
    job.save()
    job.inward.remarks = ""
    job.inward.save()
    sheet = _sheet(job)
    assert "Job Notes &amp; Reported Issue" not in sheet
    assert "Dispatch &amp; Delivery Details" not in sheet
    services.create_dispatch(
        logistics,
        [job],
        {"dispatch_date": timezone.localdate(), "docket_lr_no": "LR9"},
    )
    from masters.models import Courier

    job.inward.remarks = "Box slightly dented"
    job.inward.courier = Courier.objects.create(name="SM Express")
    job.inward.docket_lr_no = "726245628"
    job.inward.save()
    job.refresh_from_db()
    sheet = _sheet(job)
    assert "Job Notes &amp; Reported Issue" in sheet and "Box slightly dented" in sheet
    assert "Dispatch &amp; Delivery Details" in sheet and "LR9" in sheet
    fan_box = sheet.split("<h3>Received product details</h3>", 1)[1].split("</div></div>", 1)[0]
    assert "Courier Name" in fan_box and "SM Express" in fan_box
    assert "Docket / LR No." in fan_box and "726245628" in fan_box
    notes = sheet.split("<h3>Job Notes", 1)[1].split("</div></div>", 1)[0]
    assert "SM Express" not in notes
    # Dates carry a short time.
    when = job.dispatch_lines.get().dispatch.created_at.astimezone()
    assert f"{when:%d %b %Y, %H:%M}" in sheet


def test_custom_role_grants_exactly_its_features(login, admin_user, flow, new_job):
    """An admin builds "Lead Technician" (workshop: view + diagnose only), gives it to someone:
    they land on the workshop, can diagnose, but can't approve spares or open the desk."""
    from django.contrib.auth.models import Group

    from accounts.models import Role
    from tests.conftest import make_user

    a = login(admin_user)
    assert "Create New Role" in a.get("/users/new/").content.decode()
    page = a.get("/users/roles/new/").content.decode()
    for group in ("Desk", "Ops Board", "Workshop", "Store", "Dispatches", "Reports"):
        assert group in page
    r = a.post(
        "/users/roles/new/",
        {
            "name": "Lead Technician",
            "description": "Diagnoses only",
            "features": ["workshop.view", "workshop.diagnose", "ops.view"],
        },
    )
    assert r["Location"] == "/users/roles/"
    role = Role.objects.get(group__name="Lead Technician")
    assert role.features == ["ops.view", "workshop.diagnose", "workshop.view"]
    assert not role.is_builtin
    lead = make_user("lead")
    lead.groups.add(Group.objects.get(name="Lead Technician"))
    c = login(lead)
    assert c.get("/")["Location"] == "/workshop/"
    job = flow.assign(new_job())
    assert c.get(f"/jobs/{job.pk}/diagnose/", HTTP_HX_REQUEST="true").status_code == 200
    assert c.get("/desk/").status_code == 403
    assert c.get(f"/jobs/{job.pk}/receipt/", HTTP_HX_REQUEST="true").status_code == 403
    assert c.get("/store/spares/").status_code == 403
    # It shows on the user form and in the user's role list.
    a = login(admin_user)  # the login fixture shares one client
    assert "Lead Technician" in a.get(f"/users/{lead.pk}/").content.decode()
    # Same name twice, or no features → refused.
    r = a.post("/users/roles/new/", {"name": "lead technician", "features": ["ops.view"]})
    assert "already a role with this name" in r.content.decode()
    r = a.post("/users/roles/new/", {"name": "Empty"})
    assert "Tick at least one feature." in r.content.decode()


def test_editing_a_builtin_role_changes_access_and_deletes_are_guarded(
    login, admin_user, coordinator
):
    """Taking "Create Inward Job" off the coordinator role locks them out of New Inward at
    once; built-in roles can't be renamed or deleted; a custom one can once nobody holds it."""
    from django.contrib.auth.models import Group

    from accounts import roles
    from accounts.models import Role

    role = Role.objects.get(group__name=roles.COORDINATOR)
    a = login(admin_user)
    features = [f for f in role.features if f != "desk.inward"]
    a.post(
        f"/users/roles/{role.pk}/",
        {"name": "Renamed", "description": role.description, "features": features},
    )
    role.refresh_from_db()
    assert "desk.inward" not in role.features and role.name == roles.COORDINATOR
    assert login(coordinator).get("/inward/new/").status_code == 403
    a = login(admin_user)  # the login fixture shares one client
    # Admin is not editable; built-ins can't be deleted.
    admin_role = Role.objects.get(group__name=roles.ADMIN)
    assert a.get(f"/users/roles/{admin_role.pk}/")["Location"] == "/users/roles/"
    a.post(f"/users/roles/{role.pk}/delete/")
    assert Role.objects.filter(pk=role.pk).exists()
    custom = Role.objects.create(
        group=Group.objects.create(name="Store Assistant"), features=["store.view"]
    )
    coordinator.groups.add(custom.group)
    a.post(f"/users/roles/{custom.pk}/delete/")
    assert Role.objects.filter(pk=custom.pk).exists()  # still held
    coordinator.groups.remove(custom.group)
    a.post(f"/users/roles/{custom.pk}/delete/")
    assert not Role.objects.filter(pk=custom.pk).exists()
    assert not Group.objects.filter(name="Store Assistant").exists()


def test_custom_excel_export_filters_columns_and_formats(
    login, manager, coordinator, logistics, flow, new_job
):
    """Reports › Custom Excel export: filters pick the jobs, the column picker the columns;
    the workbook has a grey bold header, ₹ and date formats, frozen header and auto-filter."""
    from io import BytesIO

    from openpyxl import load_workbook

    gone = flow.to_ready(new_job())
    services.create_dispatch(logistics, [gone], {})
    waiting = flow.diagnose(new_job(Warranty.CHARGEABLE))
    c = login(manager)
    page = c.get("/reports/export/").content.decode()
    assert "Custom Excel export" in page and "Count matches" in page
    r = c.get("/reports/export/", {"stages": ["dispatched"]})
    assert '<b class="tabular-nums">1</b> job match' in r.content.decode()
    r = c.get(
        "/reports/export/",
        {
            "download": "1",
            "stages": ["dispatched"],
            "columns": ["job_no", "inward_date", "spares_cost", "stage", "courier"],
        },
    )
    assert r["Content-Type"].startswith("application/vnd.openxmlformats")
    ws = load_workbook(BytesIO(r.content)).active
    header = [c.value for c in ws[1]]
    assert header == ["Job No.", "Inward Date", "Spares Cost", "Current Stage", "Courier"]
    assert ws.max_row == 2 and ws["A2"].value == gone.job_no and ws["D2"].value == "Closed"
    assert ws["A1"].font.bold and ws["A1"].fill.fgColor.rgb.endswith("E5E7EB")
    assert ws["B2"].number_format == "yyyy-mm-dd" and "₹" in ws["C2"].number_format
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    # Billing filter: only the chargeable job.
    r = c.get(
        "/reports/export/", {"billing": ["chargeable"], "download": "1", "columns": ["job_no"]}
    )
    rows = [row[0].value for row in load_workbook(BytesIO(r.content)).active.iter_rows(min_row=2)]
    assert rows == [waiting.job_no]
    # Desk staff (no "Detailed Reports & Excel Export") can't use it.
    assert login(coordinator).get("/reports/export/").status_code == 403


def test_job_numbering_settings(login, admin_user, coordinator, new_job):
    """Master data › Job numbering: prefix, padding and next number apply to new jobs (and
    their inwards); search follows; used numbers are skipped; a bad prefix is refused."""
    from core import numbering

    first = new_job()  # the default format
    assert first.job_no == "FW00001" and first.inward.inward_no == "FW00001"
    a = login(admin_user)
    assert "Job numbering" in a.get("/masters/").content.decode()
    page = a.get("/masters/job-numbering/").content.decode()
    assert "Next job number" in page and "FW00002" in page
    assert "{FY}" not in page and "Counter starts again" not in page
    r = a.post("/masters/job-numbering/", {"prefix": "fz", "digits": "3", "next_value": "7"})
    assert r["Location"] == "/masters/job-numbering/"
    job = new_job()
    assert job.job_no == "FZ007" and job.display_no == "FZ007" and job.inward.inward_no == "FZ007"
    c = login(coordinator)
    assert c.get("/search/", {"q": "7"})["Location"] == f"/jobs/{job.pk}/"
    # Lowering the counter onto a used number skips it.
    numbering.set_next("job", 7)
    assert new_job().job_no == "FZ008"
    a = login(admin_user)
    for bad in ("FZ/", "F-W", "FW{FY}", "TOOLONGX"):
        r = a.post("/masters/job-numbering/", {"prefix": bad, "digits": "5"})
        assert "Use letters only" in r.content.decode() or "at most" in r.content.decode(), bad


@pytest.mark.django_db
def test_sign_in_lasts_until_log_out(client, coordinator):
    # A persistent cookie (survives closing the browser), renewed on every request; only
    # "Log out" ends it.
    from django.conf import settings

    assert not settings.SESSION_EXPIRE_AT_BROWSER_CLOSE and settings.SESSION_SAVE_EVERY_REQUEST
    assert settings.SESSION_COOKIE_AGE >= 365 * 24 * 3600
    coordinator.set_password("pass-12345")
    coordinator.save()
    client.post("/login/", {"username": coordinator.username, "password": "pass-12345"})
    cookie = client.cookies[settings.SESSION_COOKIE_NAME]
    assert cookie["max-age"] and int(cookie["max-age"]) >= 365 * 24 * 3600
    assert client.get("/").status_code in (200, 302)
    client.post("/logout/")
    assert client.get("/desk/").status_code == 302  # back to the login page


def test_dispatched_fans_show_no_running_clock(login, admin_user, new_job, flow, logistics):
    # Once dispatched the clock stops and the counter disappears: the job page shows when it
    # left (no "N days"), and the workshop's Dispatched tab shows dates, not "… ago".
    job = flow.to_ready(new_job())
    services.create_dispatch(logistics, [job], {"dispatch_date": timezone.localdate()})
    job.refresh_from_db()
    page = login(admin_user).get(f"/jobs/{job.pk}/").content.decode()
    assert f"Dispatched {job.dispatched_date:%d %b %Y}" in page
    assert f"{job.age_days} day" not in page.split("Received", 1)[1].split("</p>", 1)[0]
    history = login(admin_user).get("/workshop/?stage=dispatched").content.decode()
    assert job.display_no in history
    assert f"Repaired {job.repair_completed_at.astimezone():%d %b %Y}" in history
    assert "Repaired just now" not in history and " ago</span>" not in history


def test_job_sheet_capitalises_typed_text(new_job):
    # Whatever case people type, the job sheet starts each value with a capital letter.
    from django.template.loader import render_to_string

    from service.views.documents import sheet_context

    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(
        accessories_received="full fan",
        physical_condition="dent on the body",
        reported_issue="there is fault in the motor winding",
    )
    job.refresh_from_db()
    html = render_to_string(
        "service/pdf/job_sheet.html",
        {**sheet_context(job), "fit": "", "clip": 100000, "max_parts_slice": ":1000"},
    )
    for text in ("Full fan", "Dent on the body", "There is fault in the motor winding"):
        assert text in html, text
    assert "full fan" not in html


def test_spare_slip_before_approval_says_not_approved_yet(flow, new_job):
    from django.template.loader import render_to_string

    from service.views.documents import slip_context

    receipt = flow.diagnose(new_job()).active_receipt
    assert receipt.approved_at is None
    html = render_to_string("service/pdf/spares_receipt.html", slip_context(receipt))
    right = html.split('class="box')[2]
    assert "Approved date" in right and "Not approved yet" in right


def test_workshop_opens_on_the_most_urgent_stage_with_work(login, technician, flow, new_job):
    # No ?stage: the page is told the first non-empty stage — To diagnose → Spares requested →
    # Collect parts → In repair → Repair completed — and phones open on it (20 Oct 2026: one
    # stage, never "All"; larger screens still open on "All stages").
    c = login(technician)

    def ctx(url="/workshop/"):
        r = c.get(url)
        return r.context["stage"], r.context["priority_stage"]

    assert ctx() == ("", "diagnose")  # nothing anywhere: To diagnose
    parts = flow.to_receipt_approved(new_job())
    assert ctx() == ("", "parts")
    flow.diagnose(new_job())
    assert ctx() == ("", "listed")  # Spares requested beats Collect parts
    new_job()
    assert ctx() == ("", "diagnose")  # To diagnose beats everything
    # A stage in the URL is kept, even "all".
    assert ctx("/workshop/?stage=all") == ("all", "diagnose")
    assert ctx("/workshop/?stage=parts") == ("parts", "diagnose")
    assert ctx("/workshop/?stage=bogus")[0] == ""
    assert parts.job_no in c.get("/workshop/?stage=parts").content.decode()


def test_workshop_only_history_left_falls_back_to_completed(login, technician, flow, new_job):
    job = flow.to_under_repair(new_job())
    from service import services as svc

    svc.complete_repair(job, technician, work_done="")
    assert login(technician).get("/workshop/").context["priority_stage"] == "done"


def test_phones_stay_on_one_workshop_stage(login, technician, new_job):
    """20 Oct 2026: on a phone the workshop never lands on "All stages" — "all" in the address
    (e.g. from a larger screen) opens the priority stage; the phone menu and the section
    headers offer no "All stages"."""
    new_job()
    page = login(technician).get("/workshop/?stage=all").content.decode()
    assert "workshop('focus', 'all', 'diagnose')" in page
    drawer = page.split('href="/workshop/?stage=', 1)[1][:30]
    assert 'href="/workshop/?stage=all"' not in page and drawer.startswith("diagnose")
    show_all = page.split(">Show all stages</button>", 1)[0].rsplit("<button", 1)[1]
    assert "hidden" in show_all and "md:inline" in show_all


def test_an_emptied_stage_says_so_and_offers_the_next_stage(login, technician, flow, new_job):
    new_job()
    html = login(technician).get("/workshop/?stage=parts").content.decode()
    assert "No parts to collect." in html
    assert "pick('diagnose')" in html and "Next: To diagnose (1)" in html


def test_actions_return_to_the_same_workshop_stage(login, technician, flow, new_job):
    c = login(technician)
    # Diagnose (HTMX modal): back to the page it was opened from, stage included.
    job = new_job()
    r = c.post(
        f"/jobs/{job.pk}/diagnose/",
        {"fault_description": "Capacitor weak", "outcome": "no_spares", "finish": "later"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL="http://testserver/workshop/?stage=diagnose",
    )
    # From the Workshop (23 Oct 2026): no reload — the window closes and the list refreshes in
    # place on the same stage, with the toast (HX-Trigger, nothing kept for later).
    assert r.status_code == 204 and not r.has_header("HX-Refresh")
    trigger = json.loads(r["HX-Trigger"])
    assert trigger["workshop-refresh"] is True and trigger["toast"]["level"] == "success"
    assert job.display_no in trigger["toast"]["message"]
    assert "Capacitor" not in c.get("/help/").content.decode()  # no late duplicate toast
    # Complete repair: the card passes ?next=; the form carries it through the POST.
    job = flow.to_under_repair(new_job())
    page = c.get(f"/jobs/{job.pk}/complete/?next=/workshop/%3Fstage%3Drepair").content.decode()
    assert 'name="next" value="/workshop/?stage=repair"' in page

    def done(job, back):
        line = job.active_receipt.lines.get()
        data = {"work_done": "", "tested": "on", f"return_{line.pk}": "0", "next": back}
        return c.post(f"/jobs/{job.pk}/complete/", data)

    assert done(job, "/workshop/?stage=repair")["Location"] == "/workshop/?stage=repair"
    # Somewhere else entirely is refused: plain Workshop instead.
    job = flow.to_under_repair(new_job())
    assert done(job, "https://evil.example/")["Location"] == "/workshop/"


def test_dispatched_tab_shows_no_technician_name(login, technician, flow, new_job, logistics):
    job = flow.to_ready(new_job())
    services.create_dispatch(logistics, [job], {"dispatch_date": timezone.localdate()})
    html = login(technician).get("/workshop/?stage=dispatched").content.decode()
    section = html.split('id="dispatched"', 1)[1].split("</section>", 1)[0]
    name = technician.get_full_name() or technician.username
    assert job.job_no in section and job.inward.sender_name in section
    assert name not in section and "Technician · Sender" not in section
    # Repair completed still names who repaired it.
    done = flow.to_under_repair(new_job())
    services.complete_repair(done, technician, work_done="")
    html = login(technician).get("/workshop/?stage=done").content.decode()
    assert name in html.split('id="done"', 1)[1].split("</section>", 1)[0]


def test_back_to_desk_returns_to_the_list_left(login, coordinator, technician, new_job):
    """19 Oct 2026: open a job from a filtered desk list (e.g. Replacement Approval), act on it,
    and "Back to desk" — or the redirect after the step — returns to that list, not All Jobs."""
    from service.constants import Outcome

    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    c = login(coordinator)
    c.get("/desk/", {"stage": "replacement_pending", "sort": "-age"})
    page = c.get(f"/jobs/{job.pk}/").content.decode()
    assert 'href="/desk/?stage=replacement_pending&amp;sort=-age"' in page
    r = c.post(f"/jobs/{job.pk}/approve-replacement/")  # from the job page: no "next"
    assert r["Location"] == "/desk/?stage=replacement_pending&sort=-age"
    # The table's own re-filters (HTMX) are remembered too; a plain /desk/ resets it.
    c.get(
        "/desk/", {"stage": "spares_pending"}, HTTP_HX_REQUEST="true", HTTP_HX_TARGET="job-results"
    )
    assert 'href="/desk/?stage=spares_pending"' in c.get(f"/jobs/{job.pk}/").content.decode()
    c.get("/desk/")
    assert 'href="/desk/" class="mb-3' in c.get(f"/jobs/{job.pk}/").content.decode()


def test_one_back_leaves_the_job_page(login, technician, store, flow, new_job):
    """23 Oct 2026: the job page has no tabs (one page of sections), and its
    action buttons post through HTMX — back on the same page means a refresh, not a new
    entry — so a single Back (or "Back to desk") leaves the page."""
    job = flow.to_under_repair(new_job())
    services.complete_repair(job, technician, work_done="")  # now waiting to be packed
    c = login(store)
    page = c.get(f"/jobs/{job.pk}/").content.decode()
    # One page, no tabs: every stage is its own section; History opens in place.
    for section in ("details", "diagnosis", "spares", "payment", "repair", "dispatch", "history"):
        assert f'id="{section}"' in page, section
    assert "tab ===" not in page and 'role="tablist"' not in page
    assert f'hx-post="/jobs/{job.pk}/packed/"' in page  # the Packed button
    here = f"http://testserver/jobs/{job.pk}/#details"
    r = c.post(
        f"/jobs/{job.pk}/packed/",
        {"next": f"/jobs/{job.pk}/"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL=here,
    )
    assert r.status_code == 200 and r["HX-Refresh"] == "true"
    # Elsewhere is a normal page move.
    r = c.post(
        f"/jobs/{job.pk}/packed/",
        {"next": "/store/packing/"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL=here,
    )
    assert r["HX-Redirect"] == "/store/packing/"


def test_diagnose_window_shows_accessories_and_plain_fault_label(login, technician, new_job):
    """23 Oct 2026: "Acc: …" under the model in the window's header; "Diagnosed Fault" with no
    "(optional)" tag (it is required again: a red *)."""
    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(accessories_received="blades, canopy, remote")
    page = login(technician).get(f"/jobs/{job.pk}/diagnose/", HTTP_HX_REQUEST="true")
    html = page.content.decode()
    assert (
        '<p class="mt-1 text-[11px] font-bold text-slate-900">Acc: blades, canopy, remote</p>'
        in html
    )
    assert "Diagnosed Fault <span" in html and "(optional)" not in html
    JobUnit.objects.filter(pk=job.pk).update(accessories_received="")
    html = login(technician).get(f"/jobs/{job.pk}/diagnose/", HTTP_HX_REQUEST="true")
    assert "Acc: None</p>" in html.content.decode()
    page = login(technician).get("/workshop/").content.decode()
    assert '<div id="workshop-live" x-data="workshop(' in page


def test_diagnosed_fault_is_required(login, technician, new_job):
    """23 Oct 2026 (later): the fault is mandatory again, for every outcome."""
    job = new_job()
    c = login(technician)
    page = c.get(f"/jobs/{job.pk}/diagnose/", HTTP_HX_REQUEST="true").content.decode()
    assert 'Diagnosed Fault <span class="text-rose-500">*</span>' in page
    assert 'rows="3" required autofocus' in page
    for outcome in ("no_fault", "replacement", "beyond_repair"):
        r = c.post(
            f"/jobs/{job.pk}/diagnose/",
            {"fault_description": "  ", "outcome": outcome},
            HTTP_HX_REQUEST="true",
        )
        assert "Describe the diagnosed fault." in r.content.decode(), outcome
    job.refresh_from_db()
    assert not job.diagnoses.exists()
