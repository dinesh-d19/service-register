"""15 Oct 2026 batch: technicians card, inward drafts, Franchise, sender-name look-up, field
order, physical condition Good / Not good, urgent pinning, the "Yesterday" button."""

import datetime

from django.template.loader import render_to_string
from django.utils import timezone

from masters.models import SenderType
from service import services
from service.constants import Priority, Status
from service.models import JobUnit

from .conftest import inward_data, job_row
from .test_job_card import _inward_post


def test_technicians_card_leaves_out_admins_without_open_work(
    login, admin_user, technician, new_job, flow
):
    from service.views.dashboard import _technicians

    since = timezone.localdate() - datetime.timedelta(days=30)
    names = [r["name"] for r in _technicians(since)[0]]
    assert technician.first_name in names and admin_user.first_name not in names
    # An admin who picked up a job that is still open in the workshop does show.
    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(assigned_technician=admin_user)
    assert admin_user.first_name in [r["name"] for r in _technicians(since)[0]]
    page = login(admin_user).get("/dashboard/").content.decode()
    assert technician.first_name in page.split("Technicians", 1)[1][:4000]


def test_inward_page_layout_franchise_default_yesterday_and_drafts(login, coordinator):
    assert SenderType.BRANCH.label == "Franchise"
    page = login(coordinator).get("/inward/new/").content.decode()
    # Sender name first (with the name type-ahead), then the mobile number.
    assert page.index('name="sender_name"') < page.index('name="sender_mobile"')
    assert "senderNames('/lookup/sender-names/')" in page
    # Franchise is pre-selected; Customer and Dealer are still there.
    assert '<option value="branch" selected>Franchise</option>' in page
    assert ">Customer</option>" in page and ">Dealer</option>" in page
    assert '<option value="showroom">Showroom</option>' in page  # 16 Oct 2026
    # "Yesterday" fills the received date with yesterday's date.
    yesterday = timezone.localdate() - datetime.timedelta(days=1)
    assert "Yesterday" in page and f"'{yesterday:%Y-%m-%d}'" in page
    # Drafts: kept per user in this browser; Save as draft; the Resume / Start new banner.
    assert f"inwardDraft('fz-inward-draft:{coordinator.pk}', false)" in page
    assert "Save as draft" in page and "You have an unsaved inward draft." in page
    assert "Resume draft" in page and "Start new inward" in page


def test_inward_page_with_errors_does_not_offer_the_draft(login, coordinator, product):
    data = _inward_post(product)
    del data["sender_name"]
    page = login(coordinator).post("/inward/new/", data).content.decode()
    assert "inwardDraft('fz-inward-draft:" in page and "', true)" in page


def test_sender_name_lookup(login, coordinator, store, product):
    services.create_inward(
        coordinator,
        inward_data(sender_name="Sharma Electricals", sender_mobile="9000000002"),
        [job_row(product)] * 2,
    )
    c = login(coordinator)
    assert c.get("/lookup/sender-names/", {"q": "s"}).json() == {"results": []}  # 2+ letters
    hit = c.get("/lookup/sender-names/", {"q": "sharma"}).json()["results"]
    assert hit == [
        {
            "name": "Sharma Electricals",
            "mobile": "9000000002",
            "type": "dealer",
            "type_label": "Dealer",
            "city": "Jaipur",
            "address": "",
            "fans": 2,
        }
    ]
    assert login(store).get("/lookup/sender-names/", {"q": "sharma"}).status_code == 403


def test_physical_condition_good_or_not_good_with_note(login, coordinator, product):
    from service.views.documents import sheet_context

    c = login(coordinator)
    # Not good needs the defects written down.
    data = _inward_post(product, accessories_received="Blades", condition_good="False")
    page = c.post("/inward/new/", data).content.decode()
    assert "Describe the physical condition / defects." in page and not JobUnit.objects.exists()
    data["jobs-0-physical_condition"] = "scratches on canopy, bent rod"
    c.post("/inward/new/", data)
    bad = JobUnit.objects.get()
    # Not good: just the note, no mark or label.
    assert bad.condition_good is False and bad.condition_text == "Scratches on canopy, bent rod"
    # Good: a note typed earlier is dropped.
    c.post("/inward/new/", {**data, "jobs-0-condition_good": "True"})
    good = JobUnit.objects.order_by("-id").first()
    assert good.condition_good is True and good.physical_condition == ""
    assert good.condition_text == "✓ Good"

    def sheet(job):
        ctx = {**sheet_context(job), "fit": "", "clip": 100000, "max_parts_slice": ":1000"}
        return render_to_string("service/pdf/job_sheet.html", ctx)

    assert "Scratches on canopy, bent rod" in sheet(bad)
    assert "✕" not in sheet(bad) and "Not Good" not in sheet(bad)
    assert "✓ Good" in sheet(good)
    assert "Scratches on canopy" in c.get(f"/jobs/{bad.pk}/").content.decode()
    # Jobs from before the choice keep their free text.
    JobUnit.objects.filter(pk=good.pk).update(condition_good=None, physical_condition="Dent")
    good.refresh_from_db()
    assert good.condition_text == "Dent"


def test_urgent_jobs_are_pinned_on_top_everywhere(
    login, admin_user, coordinator, product, flow, new_job
):
    normal_old = new_job()
    urgent = new_job()
    normal_new = new_job()
    JobUnit.objects.filter(pk=urgent.pk).update(priority=Priority.URGENT)
    c = login(admin_user)

    def order(html, *jobs):
        return sorted(jobs, key=lambda j: html.index(j.job_no))

    workshop = c.get("/workshop/").content.decode()
    assert order(workshop, normal_old, urgent, normal_new)[0] == urgent
    assert "🚨 Urgent" in workshop and "ring-rose-300" in workshop
    ops = c.get("/ops/").content.decode()
    assert order(ops, normal_old, urgent, normal_new)[0] == urgent and "🚨 URGENT" in ops
    for sort in ("", "-job", "job", "model", "-age"):
        desk = c.get("/desk/", {"sort": sort, "status": "all"}).content.decode()
        assert order(desk, normal_old, urgent, normal_new)[0] == urgent, sort
    # Store: the urgent job's parts come first in "To issue".
    for job in (normal_old, urgent):
        flow.to_receipt_approved(JobUnit.objects.get(pk=job.pk))
    store = c.get("/store/spares/").content.decode()
    assert store.index(urgent.job_no) < store.index(normal_old.job_no)
    assert JobUnit.objects.get(pk=urgent.pk).current_status == Status.RECEIPT_APPROVED


def test_job_edit_keeps_the_condition_choice(login, coordinator, new_job):
    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(condition_good=None, physical_condition="Dent")
    page = login(coordinator).get(f"/jobs/{job.pk}/edit/").content.decode()
    # An older free-text condition opens as "Not good" with the text as its note.
    assert '<option value="False" selected>Not good</option>' in page and "Dent" in page


def test_job_sheet_shows_invoice_and_purchase_date_on_two_lines(new_job):
    from service.views.documents import sheet_context

    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(
        purchase_invoice_ref="FR265256142", purchase_date=datetime.date(2026, 5, 14)
    )
    job.refresh_from_db()
    ctx = {**sheet_context(job), "fit": "", "clip": 100000, "max_parts_slice": ":1000"}
    html = render_to_string("service/pdf/job_sheet.html", ctx)
    assert '<td class="k2">Inv. No.</td><td class="note">FR265256142</td>' in html
    assert '<td class="k2">Purchase Date</td><td class="note">14 May 2026</td>' in html
    assert "Purchase Details" not in html
    # Only the one that was recorded shows.
    JobUnit.objects.filter(pk=job.pk).update(purchase_date=None)
    job.refresh_from_db()
    html = render_to_string("service/pdf/job_sheet.html", {**ctx, **sheet_context(job)})
    assert "Inv. No." in html and "Purchase Date" not in html


def test_job_sheet_inward_date_is_entry_day_and_received_date_is_shown(new_job):
    import datetime

    from service.views.documents import sheet_context

    job = new_job()
    inward = job.inward
    # A box received two days before it was entered in the app.
    type(inward).objects.filter(pk=inward.pk).update(
        received_date=timezone.localdate() - datetime.timedelta(days=2)
    )
    job.refresh_from_db()
    ctx = {**sheet_context(job), "fit": "", "clip": 100000, "max_parts_slice": ":1000"}
    html = render_to_string("service/pdf/job_sheet.html", ctx)
    entered = timezone.localtime(job.inward.created_at)
    inward_row = html.split('<td class="k3">Inward Date</td>', 1)[1].split("</tr>", 1)[0]
    assert f"{entered:%d %b %Y, %H:%M}" in inward_row  # the day (and time) of entry
    received = job.inward.received_date
    assert f'<td class="k2">Received Date</td><td class="note">{received:%d %b %Y}</td>' in html


def test_showroom_sender_type_is_saved_and_shown(login, coordinator, product):
    from service import services

    from .conftest import inward_data, job_row

    inward = services.create_inward(
        coordinator, {**inward_data(), "sender_type": SenderType.SHOWROOM}, [job_row(product)]
    )
    assert inward.get_sender_type_display() == "Showroom"
    page = login(coordinator).get(f"/inward/{inward.pk}/").content.decode()
    assert "Showroom" in page


def test_workshop_is_first_in_first_out(login, technician, new_job, flow):
    """16 Oct 2026: within each workshop stage the oldest job comes first (urgent still on
    top); Repair completed, a record, keeps the latest on top."""
    first, second, third = new_job(), new_job(), new_job()
    JobUnit.objects.filter(pk=third.pk).update(priority=Priority.URGENT)
    page = login(technician).get("/workshop/?stage=diagnose").content.decode()
    pool = page.split('data-stage="diagnose"')[-1]
    assert pool.index(third.job_no) < pool.index(first.job_no) < pool.index(second.job_no)
    done_old, done_new = (flow.to_ready(new_job()) for _ in range(2))
    page = login(technician).get("/workshop/?stage=done").content.decode()
    assert page.index(done_new.job_no) < page.index(done_old.job_no)


def test_to_diagnose_cards_show_accessories_after_the_issue(login, technician, new_job, flow):
    """16 Oct 2026: “Not working” | Acc: Blades, canopy — on the To diagnose cards only."""
    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(
        reported_issue="Not working", accessories_received="Blades, canopy"
    )
    bare = new_job()
    JobUnit.objects.filter(pk=bare.pk).update(accessories_received="")
    page = login(technician).get("/workshop/").content.decode()
    line = (
        '“Not working” <span class="text-slate-400">|</span> '
        '<span class="text-xs font-semibold text-slate-900">Acc: Blades, canopy</span>'
    )
    assert line in page
    card = page.split(f'{bare.job_no} <span class="font-medium', 1)[1].split("</article>", 1)[0]
    assert "Acc:" not in card and 'text-slate-400">|</span>' not in card  # nothing written
    # Later stages keep just the complaint.
    flow.diagnose(JobUnit.objects.get(pk=job.pk))
    page = login(technician).get("/workshop/").content.decode()
    assert "Acc: Blades, canopy" not in page
