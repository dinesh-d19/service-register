"""Coordinator queues (16 Oct 2026): each job belongs to the coordinator who entered it; in
"My Queue" a teammate's jobs are hidden on every page; "All" shows them, tagged ON LEAVE
COVERAGE, with "Take Over Job"; store cards and the requisition slip name the owner and show
the channel (Franchise / Dealer or Customer / Showroom / Site)."""

import importlib
import re

import pytest
from django.apps import apps

from accounts import roles
from core.models import Notification
from masters.models import Channel, SenderType, channel_of
from service import services
from service.constants import Status
from service.models import JobUnit, StatusHistory
from service.workflow import NotPermitted

from .conftest import inward_data, job_row, make_user


@pytest.fixture
def meena(db):
    """The second service coordinator (Channel B, say). The technician fixture is Ravi."""
    return make_user("meena", roles.COORDINATOR)


def _job(user, product, sender_type=SenderType.BRANCH, **extra):
    data = inward_data(sender_type=sender_type, **extra)
    return services.create_inward(user, data, [job_row(product)]).jobs.get()


@pytest.fixture
def three(coordinator, meena, admin_user, product):
    """One job each: the coordinator's (Franchise), Meena's (Customer) and a shared one."""
    mine = _job(coordinator, product, SenderType.BRANCH, sender_name="Mine Franchise")
    theirs = _job(meena, product, SenderType.CUSTOMER, sender_name="Meenas Customer")
    shared = _job(admin_user, product, SenderType.SHOWROOM, sender_name="Shared Showroom")
    return mine, theirs, shared


def test_sender_types_map_to_two_channels():
    assert channel_of(SenderType.BRANCH) == channel_of(SenderType.DEALER)
    assert channel_of(SenderType.DEALER) == Channel.FRANCHISE_DEALER
    for t in (SenderType.CUSTOMER, SenderType.SHOWROOM, SenderType.SITE):
        assert channel_of(t) == Channel.CUSTOMER_SHOWROOM_SITE


def test_the_coordinator_who_enters_the_inward_owns_its_fans(three, coordinator, meena):
    mine, theirs, shared = three
    assert mine.assigned_coordinator == coordinator and theirs.assigned_coordinator == meena
    assert shared.assigned_coordinator is None  # an admin's entry is shared
    assert mine.channel == Channel.FRANCHISE_DEALER
    assert shared.channel == Channel.CUSTOMER_SHOWROOM_SITE
    assert roles.coordinates_jobs(coordinator) and not roles.coordinates_jobs(
        make_user("store2", roles.STORE)
    )


@pytest.mark.parametrize("url", ["/desk/", "/ops/", "/workshop/?stage=all"])
def test_my_queue_hides_a_teammates_jobs(login, three, coordinator, url):
    mine, theirs, shared = three
    page = login(coordinator).get(url).content.decode()
    assert mine.inward.sender_name.upper() in page.upper()
    assert shared.inward.sender_name.upper() in page.upper()
    assert "MEENAS CUSTOMER" not in page.upper()


def test_one_switch_my_queue_or_all_no_channel_tabs(login, three, coordinator):
    """Simplified the same day: one My Queue | All switch in the top bar; the channel tabs
    (Franchise & Dealer, Customer / Showroom / Site) and the "All Jobs" tab are gone."""
    for url in ("/desk/", "/ops/", "/workshop/"):
        page = login(coordinator).get(url).content.decode()
        assert 'aria-label="Which jobs to show"' in page, url
        # "Mine" on phones, "My Queue" from sm up.
        mine = '<span class="sm:hidden">Mine</span><span class="hidden sm:inline">My Queue</span>'
        assert re.search(r"</svg>\s*" + re.escape(mine) + "</button>", page), url
        assert re.search(r"</svg>\s*All</button>", page), url
        for gone in ("Franchise &amp; Dealer", "Customer / Showroom / Site</a>", "All Jobs</a>"):
            assert gone not in page, (url, gone)
        assert "Cover Absentee Duty" not in page and "My Queue Only" not in page
    # The default is My Queue (pressed).
    page = login(coordinator).get("/desk/").content.decode()
    switch = page.split('aria-label="Which jobs to show"', 1)[1][:1200]
    assert switch.index('aria-pressed="true"') < switch.index("My Queue")


def test_people_without_a_queue_see_every_job(login, three, technician, admin_user):
    for user in (technician, admin_user):
        page = login(user).get("/workshop/?stage=all").content.decode().upper()
        assert "MINE FRANCHISE" in page and "MEENAS CUSTOMER" in page and "SHARED SHOWROOM" in page
    page = login(technician).get("/workshop/").content.decode()
    assert 'aria-label="Which jobs to show"' not in page  # no switch for them


def test_menu_badges_count_only_my_queue(login, three, coordinator, store, flow):
    mine, theirs, shared = three
    for job in three:
        flow.diagnose(JobUnit.objects.get(pk=job.pk))  # spares waiting for the desk
    page = login(coordinator).get("/help/").content.decode()
    assert "Spares pending approval" in page
    assert 'title="Desk · Waiting for the desk (2)"' in page  # mine + shared, not Meena's
    page = login(coordinator).get("/desk/").content.decode()
    assert "Spares Pending Approval (2)" in page


def test_all_shows_the_absent_teammates_jobs_to_take_over(login, three, coordinator, meena):
    mine, theirs, shared = three
    c = login(coordinator)
    page = c.get("/desk/").content.decode()
    r = c.post("/queue/", {"all": "1", "next": "/desk/"})
    assert r["Location"] == "/desk/"
    page = c.get("/desk/").content.decode()
    assert "Meenas Customer" in page and "ON LEAVE COVERAGE · MEENA" in page
    assert f"/jobs/{theirs.pk}/take-over/" in page and "⚡ Take Over Job" in page
    assert f"/jobs/{mine.pk}/take-over/" not in page  # already mine
    # The job page offers it too.
    job_page = c.get(f"/jobs/{theirs.pk}/").content.decode()
    assert "Coordinator: <b" in job_page and "Meena" in job_page and "⚡ Take Over Job" in job_page
    assert "ON LEAVE COVERAGE" in job_page
    # Back to My Queue.
    c.post("/queue/", {"all": "0"})
    assert "Meenas Customer" not in c.get("/desk/").content.decode()


def test_take_over_moves_the_job_and_logs_it(login, three, coordinator, meena, store, flow):
    mine, theirs, shared = three
    c = login(coordinator)
    c.post("/queue/", {"all": "1"})
    r = c.post(f"/jobs/{theirs.pk}/take-over/", {"next": "/desk/"})
    assert r["Location"] == "/desk/"
    theirs.refresh_from_db()
    assert theirs.assigned_coordinator == coordinator
    note = StatusHistory.objects.filter(job_unit=theirs).latest("id")
    assert note.is_note and note.to_status == "" and note.changed_by == coordinator
    assert note.remarks == "Job reassigned from Meena to Desk via Absentee Coverage."
    page = c.get(f"/jobs/{theirs.pk}/").content.decode()
    assert "Reassigned" in page and "via Absentee Coverage" in page
    assert "⚡ Take Over Job" not in page  # it's theirs now
    # Now in their queue, back on My Queue.
    c.post("/queue/", {"all": "0"})
    assert "Meenas Customer" in c.get("/desk/").content.decode()
    # A shared job: "Assign to me".
    assert "Assign to me" in c.get(f"/jobs/{shared.pk}/").content.decode()
    services.take_over_job(shared, coordinator)
    assert StatusHistory.objects.filter(job_unit=shared).latest("id").remarks == (
        "Job taken into Desk's queue (it was shared)."
    )


def test_notices_follow_the_owner(three, coordinator, meena, store, technician, flow):
    mine, theirs, shared = three
    job = flow.to_under_repair(JobUnit.objects.get(pk=theirs.pk))
    services.complete_repair(job, technician, work_done="")
    Notification.objects.all().delete()
    services.mark_packed(job, store)
    packed = f"Job {job.job_no} has been packed and is ready for review."
    assert list(Notification.objects.values_list("recipient__username", "message")) == [
        ("meena", packed)
    ]
    # After a take-over they go to the new owner.
    job.refresh_from_db()
    services.take_over_job(job, coordinator)
    assert job.assigned_coordinator == coordinator
    # Shared jobs (and owners who can't get it) notify every coordinator, as before.
    other = flow.to_under_repair(JobUnit.objects.get(pk=shared.pk))
    services.complete_repair(other, technician, work_done="")
    Notification.objects.all().delete()
    services.mark_packed(other, store)
    assert set(Notification.objects.values_list("recipient__username", flat=True)) == {
        coordinator.username,
        "meena",
    }
    meena.is_active = False
    meena.save()
    third = _job(coordinator, JobUnit.objects.get(pk=mine.pk).product)
    JobUnit.objects.filter(pk=third.pk).update(assigned_coordinator=meena)
    third = flow.to_under_repair(JobUnit.objects.get(pk=third.pk))
    services.complete_repair(third, technician, work_done="")
    Notification.objects.all().delete()
    services.mark_packed(third, store)
    assert list(Notification.objects.values_list("recipient__username", flat=True)) == [
        coordinator.username
    ]


def test_take_over_rules(three, coordinator, store, admin_user):
    mine, theirs, shared = three
    with pytest.raises(NotPermitted):
        services.take_over_job(theirs, store)  # not the desk
    with pytest.raises(NotPermitted):
        services.take_over_job(theirs, admin_user)  # the Admin role alone has no queue
    from service.workflow import InvalidTransition

    with pytest.raises(InvalidTransition):
        services.take_over_job(mine, coordinator)  # already theirs
    from service import workflow

    workflow.cancel(theirs, coordinator, "Customer took it back")
    with pytest.raises(InvalidTransition):
        services.take_over_job(theirs, coordinator)  # finished jobs stay where they were


def test_reassignment_notes_never_count_as_a_step(three, coordinator, technician, flow, login):
    mine, theirs, shared = three
    job = flow.to_under_repair(JobUnit.objects.get(pk=theirs.pk))
    services.complete_repair(job, technician, work_done="")
    before = StatusHistory.objects.filter(to_status=Status.REPAIR_COMPLETED).count()
    services.take_over_job(JobUnit.objects.get(pk=job.pk), coordinator)
    assert StatusHistory.objects.filter(to_status=Status.REPAIR_COMPLETED).count() == before
    dashboard = login(coordinator).get("/dashboard/").content.decode()
    assert "via Absentee Coverage" in dashboard  # recent activity shows the note's text


def test_store_cards_and_slip_name_the_owner(login, three, store, technician, flow):
    from django.template.loader import render_to_string

    from service.views.documents import _receipts, slip_context

    mine, theirs, shared = three
    for job in (theirs, shared):
        flow.to_receipt_approved(JobUnit.objects.get(pk=job.pk))
    page = login(store).get("/store/spares/?tab=issue").content.decode()
    assert "Coordinator: <b" in page and ">Meena</b>" in page and ">Shared</b>" in page
    tech = technician.first_name
    assert f'Technician: <b class="font-semibold text-slate-800">{tech}</b>' in page
    assert "Customer / Showroom / Site" not in page  # no channel badge on store cards (26 Oct)
    receipt = _receipts().get(job_unit=theirs)
    html = render_to_string("service/pdf/spares_receipt.html", slip_context(receipt))
    assert '<td class="k">Coordinator</td><td class="v">Meena</td>' in html
    assert '<td class="k">Channel</td><td class="v">Customer / Showroom / Site</td>' in html


def test_existing_jobs_go_to_whoever_entered_them(three, coordinator, meena):
    mine, theirs, shared = three
    JobUnit.objects.update(assigned_coordinator=None)
    migration = importlib.import_module("service.migrations.0019_job_assigned_coordinator")
    migration.assign_existing_jobs(apps, None)
    owners = dict(JobUnit.objects.values_list("pk", "assigned_coordinator"))
    assert owners == {mine.pk: coordinator.pk, theirs.pk: meena.pk, shared.pk: None}
