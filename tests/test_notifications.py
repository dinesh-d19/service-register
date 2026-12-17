"""The bell (15 Oct 2026): notifications go to the people whose operational role does the next
step — never to someone who only has the Admin role, never to the person who caused it."""

import pytest
from django.contrib.auth.models import Group

from accounts import roles
from core.models import Notification
from service import services
from service.constants import Outcome

from .conftest import inward_data, job_row, make_user


def inbox(user):
    return list(Notification.objects.filter(recipient=user).values_list("message", flat=True))


def test_new_inward_notifies_technicians_only(coordinator, technician, store, admin_user, product):
    inward = services.create_inward(coordinator, inward_data(), [job_row(product)])
    job = inward.jobs.get()
    assert inbox(technician) == [
        f"New inward {job.job_no} ({job.product}) received and awaiting diagnosis."
    ]
    assert inbox(store) == [] and inbox(coordinator) == []  # not theirs / they made it
    assert inbox(admin_user) == []  # the Admin role alone gets nothing
    # A box of several fans is one notification.
    services.create_inward(coordinator, inward_data(), [job_row(product)] * 4)
    assert "4 fans" in inbox(technician)[0]


def test_admin_who_also_holds_the_role_is_notified(coordinator, admin_user, product):
    admin_user.groups.add(Group.objects.get(name=roles.TECHNICIAN))
    services.create_inward(coordinator, inward_data(), [job_row(product)])
    assert len(inbox(admin_user)) == 1


def test_spare_request_notifies_the_store(technician, store, coordinator, flow, new_job):
    job = flow.diagnose(new_job())
    tech = technician.get_full_name() or technician.username
    assert inbox(store) == [f"Spare request {job.job_no} raised by {tech} for {job.product}."]
    assert all("Spare request" not in m for m in inbox(coordinator))


def test_ready_for_packing_and_packed_notices(technician, store, coordinator, flow, new_job):
    job = flow.to_under_repair(new_job())
    Notification.objects.all().delete()
    services.complete_repair(job, technician, work_done="")
    assert inbox(store) == [f"Job {job.job_no} is ready for packing."]
    services.mark_packed(job, store)
    assert inbox(coordinator) == [f"Job {job.job_no} has been packed and is ready for review."]
    # No fault found goes straight to packing too.
    other = new_job()
    services.record_diagnosis(other, technician, fault_description="x", outcome=Outcome.NO_FAULT)
    assert f"Job {other.job_no} is ready for packing." in inbox(store)


def test_replacement_issued_notifies_packing(technician, store, coordinator, product, new_job):
    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    services.approve_replacement(job, coordinator)
    Notification.objects.all().delete()
    services.issue_replacement(job, store, product=product)
    # The store person who issued it is left out; other packers get it.
    assert inbox(store) == []
    packer = make_user("packer2", roles.STORE)
    services.mark_packed(job, store)
    assert inbox(packer) == []  # "packed" goes to the desk, not the store
    assert inbox(coordinator) == [f"Job {job.job_no} has been packed and is ready for review."]


def test_inactive_users_get_nothing(coordinator, technician, product):
    technician.is_active = False
    technician.save()
    services.create_inward(coordinator, inward_data(), [job_row(product)])
    assert inbox(technician) == []


def test_failed_step_sends_nothing(coordinator, technician, product, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(services.workflow, "transition", boom)
    with pytest.raises(RuntimeError):
        services.create_inward(coordinator, inward_data(), [job_row(product)])
    assert not Notification.objects.exists()


def test_bell_badge_open_and_mark_all_read(login, coordinator, technician, product):
    services.create_inward(coordinator, inward_data(), [job_row(product)])
    services.create_inward(coordinator, inward_data(), [job_row(product)])
    c = login(technician)
    page = c.get("/help/").content.decode()
    assert "notices(2, " in page and "2 unread notifications" not in page  # set by Alpine
    assert "New inward" in page and "Mark all read" in page
    # The poll: unread count and anything newer than `after`.
    data = c.get("/notifications/", {"after": 0}).json()
    assert data["unread"] == 2 and len(data["new"]) == 2
    newest = max(n["id"] for n in data["new"])
    assert c.get("/notifications/", {"after": newest}).json()["new"] == []
    # Opening one marks it read and goes to the workshop.
    first = Notification.objects.filter(recipient=technician).last()
    r = c.get(f"/notifications/{first.pk}/")
    assert r["Location"] == "/workshop/?stage=diagnose"
    first.refresh_from_db()
    assert first.read_at is not None
    assert c.get("/notifications/").json()["unread"] == 1
    # Someone else's notification can't be opened.
    other = login(coordinator)
    assert other.get(f"/notifications/{first.pk}/").status_code == 404
    c = login(technician)
    c.post("/notifications/read-all/", {"next": "/workshop/"})
    assert c.get("/notifications/").json()["unread"] == 0
