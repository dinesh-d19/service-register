"""15 Oct 2026: the store packs (Packing page), the desk reviews and sends to dispatch, and
unrepairable fans either go back as they are or get a replacement from the store."""

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from accounts import roles
from accounts.models import Role
from masters.models import Spare
from service import services, workflow
from service.constants import Outcome, ReceiptStatus, Status
from service.models import JobUnit, SpareReceipt

from .conftest import make_user

# The store's replacement card tag (26 Oct 2026).
REPLACEMENT_TAG = 'text-white">Replacement</span>'


def _post_diagnosis(client, job, outcome, **extra):
    data = {"fault_description": "Winding burnt, body cracked", "outcome": outcome}
    return client.post(
        f"/jobs/{job.pk}/diagnose/",
        {**data, **extra},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL="http://testserver/workshop/?stage=diagnose",
    )


def test_store_role_can_pack_and_menu_has_both_store_pages(login, store):
    assert "store.pack" in Role.objects.get(group__name=roles.STORE).features
    page = login(store).get("/store/spares/").content.decode()
    assert 'href="/store/spares/"' in page and 'href="/store/packing/"' in page
    assert ">Spare issue</span>" in page and ">Packing</span>" in page
    assert 'aria-label="Open menu"' in page  # the drawer is back on the store pages
    # Old address and the bell still work.
    assert login(store).get("/store/?tab=hold")["Location"] == "/store/spares/?tab=hold"
    # A packing-only role lands on Packing.
    group = Group.objects.create(name="Packer")
    Role.objects.create(group=group, features=["store.pack"])
    packer = make_user("packer")
    packer.groups.add(group)
    assert login(packer).get("/")["Location"] == "/store/packing/"


def test_diagnose_window_offers_return_or_replacement(login, technician, new_job):
    page = login(technician).get(f"/jobs/{new_job().pk}/diagnose/").content.decode()
    assert "Return as it is" in page and "Replacement required" in page
    assert 'value="replacement"' in page and 'value="beyond_repair"' in page


def test_return_as_it_is_goes_to_the_desk_as_before(login, technician, coordinator, new_job):
    job = new_job()
    _post_diagnosis(login(technician), job, Outcome.BEYOND_REPAIR)
    job.refresh_from_db()
    assert job.current_status == Status.BEYOND_REPAIR
    services.mark_returned_unrepaired(job, coordinator, "Customer told")
    assert job.current_status == Status.RETURNED_UNREPAIRED


def test_replacement_store_issues_packs_desk_reviews_logistics_dispatches(
    login, technician, store, coordinator, logistics, product, new_job
):
    job = new_job()
    _post_diagnosis(login(technician), job, Outcome.REPLACEMENT)
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_PENDING

    # The desk approves it first (not yet in the store's To issue list).
    spares = login(store).get("/store/spares/").content.decode()
    assert REPLACEMENT_TAG not in spares and f"/replacements/{job.pk}/" not in spares
    assert login(store).post(f"/jobs/{job.pk}/approve-replacement/").status_code == 403
    d = login(coordinator)
    desk = d.get("/desk/").content.decode()
    assert "Replacement Approval (1)" in desk and "Replacements to approve" in desk
    assert f"/jobs/{job.pk}/approve-replacement/" in desk  # row button
    assert "Approve replacement" in d.get(f"/jobs/{job.pk}/").content.decode()
    d.post(f"/jobs/{job.pk}/approve-replacement/")
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_REQUESTED

    # Store › Spare issue: a violet "Replacement" card at the top of To issue (26 Oct 2026).
    s = login(store)
    spares = s.get("/store/spares/").content.decode()
    card = spares.split(REPLACEMENT_TAG, 1)[1].split("</article>", 1)[0]
    assert "Entire fan · " in card and job.display_no in spares
    assert f"/store/replacements/{job.pk}/issue/" in spares
    # The technician and the desk can't issue it.
    assert login(technician).get(f"/store/replacements/{job.pk}/issue/").status_code == 403
    s = login(store)
    form = s.get(f"/store/replacements/{job.pk}/issue/", HTTP_HX_REQUEST="true").content.decode()
    assert "Replacement fan model" in form
    r = s.post(
        f"/store/replacements/{job.pk}/issue/",
        {"product": product.pk, "remarks": "new fan SN 4471"},
        HTTP_HX_REQUEST="true",
    )
    assert r["HX-Redirect"] == "/store/spares/?tab=issue"
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_ISSUED
    assert job.replacement_product == product and job.replacement_issued_at
    assert "SN 4471" in job.status_history.latest("changed_at").remarks

    # Store › Packing: shown as a replacement; Packed -> the desk.
    packing = s.get("/store/packing/").content.decode()
    assert job.display_no in packing and ">Replacement</span>" in packing
    s.post(f"/jobs/{job.pk}/packed/")
    job.refresh_from_db()
    assert job.current_status == Status.PACKED

    services.send_to_dispatch(job, coordinator)
    services.create_dispatch(logistics, [job], {"dispatch_date": timezone.localdate()})
    job.refresh_from_db()
    assert job.current_status == Status.CLOSED
    page = login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    assert f"Unrepairable — replaced with {product}" in page


def test_replacement_out_of_stock_holds_then_returns_to_the_store(
    login, technician, store, coordinator, new_job
):
    job = new_job()
    _post_diagnosis(login(technician), job, Outcome.REPLACEMENT)
    job.refresh_from_db()
    services.approve_replacement(job, coordinator)
    s = login(store)
    s.post(f"/store/replacements/{job.pk}/out-of-stock/", {"remarks": "due Monday"})
    job.refresh_from_db()
    assert job.current_status == Status.ON_HOLD
    assert job.held_from_status == Status.REPLACEMENT_REQUESTED
    hold = s.get("/store/spares/?tab=hold").content.decode()
    assert "Replacement request: Entire fan unit" in hold and "Replacement not in store" in hold
    # "Parts arrived": back to the store's To issue list.
    workflow.release_hold(job, store, "Replacement fan arrived")
    assert job.current_status == Status.REPLACEMENT_REQUESTED


def test_desk_can_decline_or_switch_to_return_as_it_is(technician, coordinator, new_job):
    # Declined at approval ...
    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    assert job.current_status == Status.REPLACEMENT_PENDING
    services.mark_returned_unrepaired(job, coordinator, "Customer wants it back")
    assert job.current_status == Status.RETURNED_UNREPAIRED
    # ... or after approving, while it is still at the store.
    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    services.approve_replacement(job, coordinator)
    services.mark_returned_unrepaired(job, coordinator, "Customer changed their mind")
    assert job.current_status == Status.RETURNED_UNREPAIRED


def test_technician_can_change_a_replacement_request_before_approval(technician, store, new_job):
    from service.workflow import NotPermitted

    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    services.record_diagnosis(
        job, technician, fault_description="Only the capacitor", outcome=Outcome.NO_FAULT
    )
    assert job.current_status == Status.REPAIR_COMPLETED
    # Approving is the desk's step, not the store's.
    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    with pytest.raises(NotPermitted):
        services.approve_replacement(job, store)


def test_ops_board_puts_packing_in_store_and_review_in_ready(
    login, admin_user, technician, store, flow, new_job
):
    from service.views.ops import BAY_OF

    assert BAY_OF[Status.REPAIR_COMPLETED] == "store"
    assert BAY_OF[Status.REPLACEMENT_PENDING] == "workshop"  # waiting for the desk
    assert BAY_OF[Status.REPLACEMENT_REQUESTED] == "store"
    assert BAY_OF[Status.PACKED] == "ready"
    job = flow.to_under_repair(new_job())
    services.complete_repair(job, technician, work_done="")
    board = login(admin_user).get("/ops/").content.decode()
    store_bay = board.split('data-col="store"', 1)[1].split('data-col="ready"', 1)[0]
    assert job.display_no in store_bay and "TO PACK" in store_bay


# --- What to replace: parts / accessories or the entire fan (16 Oct 2026) --------------


def _parts(*lines):
    """POST fields for the parts picker: (spare id or "new", qty, name) per part."""
    return {
        "spare_id": [str(sid) for sid, *_ in lines],
        "spare_qty": [str(qty) for _sid, qty, _n in lines],
        "spare_name": [name for *_x, name in lines],
    }


def _part_request(client, job, *lines, **extra):
    return _post_diagnosis(client, job, Outcome.REPLACEMENT, **_parts(*lines), **extra)


def _replace(job, technician, *lines):
    services.record_diagnosis(
        job,
        technician,
        fault_description="x",
        outcome=Outcome.REPLACEMENT,
        replacement="part",
        spare_lines=list(lines),
    )


def test_replacement_shows_only_the_part_search_and_remarks(login, technician, new_job):
    """17 Oct 2026: once Replacement is chosen, only "Part to replace" (the catalogue search,
    which also offers Full fan) shows."""
    job = new_job()
    JobUnit.objects.filter(pk=job.pk).update(accessories_received="Blades, canopy & remote")
    page = login(technician).get(f"/jobs/{job.pk}/diagnose/").content.decode()
    assert "x-if=\"outcome === 'replacement'\"" in page
    # The remarks box was removed again (23 Oct 2026).
    assert "Part to replace" in page and 'name="replacement_remarks"' not in page
    assert "Search a part, or leave empty for the full fan" in page
    assert "Full fan — replace the entire unit" in page
    # The helper sentences went (23 Oct 2026): a count shows once parts are picked.
    assert "Nothing picked" not in page and "Pick from the list, or type" not in page
    for gone in (
        "Replace specific part / accessory",
        "Replace entire fan unit",
        "Skips spares and repair",
        "The desk approves it, then the store",
        "The desk informs the customer",
        'data-name="Blades"',
        "addPick(",
    ):
        assert gone not in page, gone


def test_nothing_picked_or_full_fan_means_the_entire_fan(login, technician, coordinator, new_job):
    t = login(technician)
    job = new_job()
    _part_request(t, job, replacement_remarks="  Customer wants a  new one ")
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_PENDING
    assert job.replacement_item_type == "full_fan" and job.replacement_item == "Entire fan unit"
    assert job.replacement_remarks == "Customer wants a new one"
    # A slip for it too (19 Oct 2026): a replacement receipt whose one item is the fan.
    receipt = SpareReceipt.objects.get(job_unit=job)
    assert receipt.is_replacement and not receipt.lines.exists() and receipt.receipt_no
    assert receipt.fan_item == f"{job.product} — complete fan unit"
    assert job.status_history.latest("id").remarks == (
        "Unrepairable – replacement: Entire fan unit — Customer wants a new one"
    )
    page = login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    assert "“Customer wants a new one”" in page
    # "Full fan" typed in (and added as if it were a part) is the entire fan too, and is not
    # learned as a spare part.
    other = new_job()
    _part_request(login(technician), other, ("new", 1, "Full fan"))
    other.refresh_from_db()
    assert other.replacement_item_type == "full_fan"
    assert not Spare.objects.filter(spare_name__iexact="full fan").exists()


def test_several_parts_from_request_to_packing(
    login, technician, coordinator, store, spare, new_job
):
    job = new_job()
    t = login(technician)
    _part_request(t, job, (spare.pk, 1, ""), ("new", 2, "Remote handset"))
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_PENDING
    assert job.replacement_item_type == "part"
    names = f"{spare.spare_name}, Remote handset ×2"
    assert job.replacement_part_name == names
    assert job.status_history.latest("id").remarks == f"Unrepairable – replacement: {names}"
    receipt = SpareReceipt.objects.get(job_unit=job)
    assert receipt.is_replacement and receipt.status == ReceiptStatus.RAISED
    lines = {line.spare.spare_name: line.qty_required for line in receipt.lines.all()}
    assert lines == {spare.spare_name: 1, "Remote handset": 2}
    assert Spare.objects.get(spare_name="Remote handset").needs_review  # learned
    # Re-opening the window shows both parts again.
    again = t.get(f"/jobs/{job.pk}/diagnose/").content.decode()
    assert "Remote handset" in again and f'"id": {spare.pk}' in again

    # The desk sees what it is approving, with the slip.
    d = login(coordinator)
    page = d.get(f"/jobs/{job.pk}/").content.decode()
    assert f'Requested item: <b class="font-bold">{names}</b> (Replacement)' in page
    desk = d.get("/desk/?stage=replacement_pending").content.decode()
    assert f"Requested item: <b>{names}</b>" in desk
    assert f"/jobs/{job.pk}/spares-receipt.pdf" in desk and "📥 Download receipt PDF" in desk
    services.approve_replacement(job, coordinator)
    receipt.refresh_from_db()
    assert receipt.status == ReceiptStatus.APPROVED and receipt.approved_by == coordinator

    # The store: the callout, the slip, an issue window with no fan model.
    s = login(store)
    spares = s.get("/store/spares/?tab=issue").content.decode()
    card = spares.split(REPLACEMENT_TAG, 1)[1].split("</article>", 1)[0]
    # One row per part with its qty, like a spares card; no slip link on the card (26 Oct).
    assert spare.spare_name in card and "Remote handset" in card and "× 2" in card
    assert "spares-receipt.pdf" not in card
    form = s.get(f"/store/replacements/{job.pk}/issue/", HTTP_HX_REQUEST="true").content.decode()
    assert "Replacement fan model" not in form and "Issue part" in form
    s.post(f"/store/replacements/{job.pk}/issue/", {"remarks": "Rack B2"}, HTTP_HX_REQUEST="true")
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_ISSUED and job.replacement_product is None
    receipt.refresh_from_db()
    assert receipt.status == ReceiptStatus.ISSUED
    assert sorted(line.qty_issued for line in receipt.lines.all()) == [1, 2]
    assert receipt.issues.get().acknowledged_at  # no technician step
    note = job.status_history.latest("id").remarks
    assert note.startswith(f"Replacement part issued: {names} ({receipt.receipt_no})")
    assert receipt.receipt_no in s.get("/store/spares/?tab=issued").content.decode()
    packing = s.get("/store/packing/").content.decode()
    assert ">Replacement</span>" in packing and "Replacement part</dt>" in packing
    page = login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    assert f"Unrepairable — replacement part issued: {names}" in page
    assert "handed out for packing with the fan" in page


def test_replacement_slip_says_replacement(login, technician, coordinator, spare, new_job):
    from django.template.loader import render_to_string

    from service.views.documents import _receipts, slip_context

    job = new_job()
    _part_request(login(technician), job, (spare.pk, 1, ""))
    receipt = _receipts().get(job_unit=job)
    html = render_to_string("service/pdf/spares_receipt.html", slip_context(receipt))
    # No "TYPE: …" strip (removed 19 Oct 2026): the boxes follow the title bar directly.
    assert "Type: Replacement request" not in html and 'class="kind' not in html
    assert html.index('class="sheet-head"') < html.index('class="meta"')
    assert f'<td>{spare.spare_name}</td><td class="t">Replacement</td><td class="q">1</td>' in html
    assert '<td class="k">Coordinator</td><td class="v">Desk</td>' in html
    assert '<td class="k">Requested by</td><td class="v">Ravi</td>' in html
    r = login(coordinator).get(f"/jobs/{job.pk}/spares-receipt.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    other = SpareReceipt.objects.create(
        job_unit=job, receipt_no="X1", listed_by_technician=technician, status="raised"
    )
    html = render_to_string("service/pdf/spares_receipt.html", slip_context(other))
    assert "Type: Spares request" not in html and 'class="t"' not in html


def test_rate_comes_with_the_catalogue_search(login, technician, spare):
    from decimal import Decimal

    spare.standard_rate = Decimal("85.00")
    spare.save()
    found = login(technician).get("/masters/spares/search/", {"q": spare.spare_name[:4]}).json()
    assert {"id": spare.pk, "rate": "85.00"}.items() <= found["results"][0].items()


def test_part_replacement_out_of_stock_cancelled_and_changed(
    technician, coordinator, store, spare, new_job
):
    job = new_job()
    _replace(job, technician, ("Remote", 1, ""))
    services.approve_replacement(job, coordinator)
    services.replacement_shortage(job, store, "due Friday")
    assert "Replacement not in store: Remote. due Friday" in job.status_history.latest("id").remarks
    # Changed before approval: the old receipt is cancelled, the new one is live.
    other = new_job()
    _replace(other, technician, (spare, 1, ""))
    first = SpareReceipt.objects.get(job_unit=other)
    _replace(other, technician, ("Remote", 1, ""))
    first.refresh_from_db()
    assert first.status == ReceiptStatus.CANCELLED
    # Returned as it is (after approval): the live one is cancelled too.
    services.approve_replacement(other, coordinator)
    services.mark_returned_unrepaired(other, coordinator, "Customer wants it back")
    assert not SpareReceipt.objects.filter(job_unit=other).exclude(status="cancelled").exists()
    # A diagnosis that's no longer a replacement clears it.
    third = new_job()
    _replace(third, technician, ("Remote", 1, ""))
    services.record_diagnosis(third, technician, fault_description="y", outcome=Outcome.NO_FAULT)
    third.refresh_from_db()
    assert third.replacement_item_type == "" and third.replacement_part_name == ""
    # The entire fan: a replacement receipt with no part lines.
    whole = new_job()
    services.record_diagnosis(
        whole,
        technician,
        fault_description="x",
        outcome=Outcome.REPLACEMENT,
        replacement="full_fan",
    )
    assert SpareReceipt.objects.get(job_unit=whole).fan_item.endswith("complete fan unit")
    assert whole.replacement_item == "Entire fan unit"


def test_full_fan_replacement_has_a_slip_from_request_to_issue(
    login, technician, coordinator, store, product, new_job
):
    """19 Oct 2026: a whole-fan replacement gets a requisition slip too — its one item is the
    fan (the model handed out, once issued)."""
    from django.template.loader import render_to_string

    from masters.models import Product
    from service.views.documents import _receipts, slip_context

    job = new_job()
    _part_request(login(technician), job)  # nothing picked: the entire fan
    receipt = SpareReceipt.objects.get(job_unit=job)
    html = render_to_string("service/pdf/spares_receipt.html", slip_context(_receipts().get()))
    row = (
        f'<td>{product} — complete fan unit</td><td class="t">Replacement</td><td class="q">1</td>'
    )
    assert row in html and "No parts on this sheet" not in html
    desk = login(coordinator).get("/desk/?stage=replacement_pending").content.decode()
    assert f"/jobs/{job.pk}/spares-receipt.pdf" in desk
    assert login(coordinator).get(f"/jobs/{job.pk}/spares-receipt.pdf").content.startswith(b"%PDF")
    job.refresh_from_db()
    services.approve_replacement(job, coordinator)
    s = login(store)
    card = s.get("/store/spares/?tab=issue").content.decode().split(REPLACEMENT_TAG)[1]
    assert "Entire fan · " in card.split("</article>")[0]
    newer = Product.objects.create(name="Aero 1400 BLDC")
    s.post(f"/store/replacements/{job.pk}/issue/", {"product": newer.pk}, HTTP_HX_REQUEST="true")
    receipt.refresh_from_db()
    assert receipt.status == ReceiptStatus.ISSUED and receipt.issues.get().acknowledged_at
    assert receipt.fan_item == "Aero 1400 BLDC — complete fan unit"  # the fan handed out
    assert (
        "Aero 1400 BLDC — complete fan unit" in s.get("/store/spares/?tab=issued").content.decode()
    )
    page = login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    assert "Aero 1400 BLDC — complete fan unit" in page


def test_job_sheet_heads_the_table_by_disposition(technician, coordinator, spare, flow, new_job):
    """19 Oct 2026: "Spares Required / Issued" for a repair, "Replacement Item Required /
    Issued" for a replacement — its parts, or one row for the entire fan."""
    from django.template.loader import render_to_string

    from service.views.documents import sheet_context

    def sheet(job):
        job = JobUnit.objects.get(pk=job.pk)
        ctx = {**sheet_context(job), "fit": "", "clip": 100000, "max_parts_slice": ":1000"}
        return render_to_string("service/pdf/job_sheet.html", ctx)

    repair = flow.diagnose(new_job())
    html = sheet(repair)
    assert "<h3>Spares Required / Issued</h3>" in html and "Replacement Item" not in html
    part = new_job()
    services.record_diagnosis(
        part,
        technician,
        fault_description="x",
        outcome=Outcome.REPLACEMENT,
        replacement="part",
        spare_lines=[(spare, 1, "")],
    )
    html = sheet(part)
    assert "<h3>Replacement Item Required / Issued</h3>" in html
    assert f"<b>{spare.spare_name}</b>" in html and "Spares Required" not in html
    whole = new_job()
    services.record_diagnosis(whole, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    html = sheet(whole)
    assert "<h3>Replacement Item Required / Issued</h3>" in html
    assert f"<b>Entire fan unit — {whole.product}</b>" in html and "req.</span>" in html


def test_chargeable_replacement_takes_the_payment_first(login, coordinator, technician, new_job):
    """23 Oct 2026: approving a replacement on a chargeable fan asks for the customer's payment
    (as spares do); an in-warranty one is still approved in one click."""
    from decimal import Decimal

    from service.constants import Warranty

    job = new_job(warranty=Warranty.CHARGEABLE)
    services.record_diagnosis(
        job,
        technician,
        fault_description="Motor burnt",
        outcome=Outcome.REPLACEMENT,
        replacement="part",
        spare_lines=[("Polo motor", 1, "")],
    )
    with pytest.raises(workflow.WorkflowError, match="payment"):
        services.approve_replacement(job, coordinator)

    c = login(coordinator)
    page = c.get(f"/jobs/{job.pk}/").content.decode()
    assert f'hx-get="/jobs/{job.pk}/approve-replacement/payment/"' in page
    assert (
        f'hx-get="/jobs/{job.pk}/approve-replacement/payment/"'
        in c.get("/desk/", {"stage": "replacement_pending"}).content.decode()
    )
    window = c.get(f"/jobs/{job.pk}/approve-replacement/payment/", HTTP_HX_REQUEST="true")
    html = window.content.decode()
    assert "record the customer&#x27;s payment for the replacement (Polo motor)" in html
    assert 'name="amount"' in html and 'name="mode"' in html
    # No amount: not approved.
    r = c.post(
        f"/jobs/{job.pk}/approve-replacement/payment/",
        {"amount": "", "mode": "cash", "received_on": "2026-10-23"},
        HTTP_HX_REQUEST="true",
    )
    assert JobUnit.objects.get(pk=job.pk).current_status == Status.REPLACEMENT_PENDING
    r = c.post(
        f"/jobs/{job.pk}/approve-replacement/payment/",
        {"amount": "1200", "mode": "cash", "reference_no": "", "received_on": "2026-10-23"},
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and (r.get("HX-Redirect") or r.get("HX-Refresh"))
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_REQUESTED
    assert [p.amount for p in job.payments.all()] == [Decimal("1200.00")]
    assert job.active_receipt.status == "approved"


def test_in_warranty_replacement_is_one_click(login, coordinator, technician, new_job):
    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    c = login(coordinator)
    page = c.get(f"/jobs/{job.pk}/").content.decode()
    assert "approve-replacement/payment/" not in page
    assert f'hx-post="/jobs/{job.pk}/approve-replacement/"' in page
    c.post(f"/jobs/{job.pk}/approve-replacement/")
    job.refresh_from_db()
    assert job.current_status == Status.REPLACEMENT_REQUESTED and not job.payments.exists()


def test_store_menu_is_just_its_pages(login, store, coordinator):
    """26 Oct 2026: the store's menu has no Desk, Ops board or Spare parts; others keep them."""
    nav = login(store).get("/store/spares/").content.decode().split("<main", 1)[0]
    for gone in ('href="/desk/"', 'href="/ops/"', 'href="/masters/spares/"'):
        assert gone not in nav, gone
    assert 'href="/store/spares/"' in nav and 'href="/store/packing/"' in nav
    desk = login(coordinator).get("/desk/").content.decode().split("<main", 1)[0]
    assert 'href="/desk/"' in desk and 'href="/ops/"' in desk


def test_store_goes_back_to_its_own_pages(login, store, coordinator, flow, new_job):
    """26 Oct 2026: from a job page the store goes back to the store page it came from (with
    its list), never the desk; /desk/ itself sends the store to Spare issue."""
    job = flow.to_receipt_approved(new_job())
    c = login(store)
    page = c.get(f"/jobs/{job.pk}/", HTTP_REFERER="http://testserver/store/spares/?tab=issued")
    html = page.content.decode()
    assert 'href="/store/spares/?tab=issued"' in html and "Back to Spare issue" in html
    html = c.get(f"/jobs/{job.pk}/", HTTP_REFERER="http://testserver/store/packing/").content
    assert b'href="/store/packing/"' in html and b"Back to Packing" in html
    assert b"Back to desk" not in c.get(f"/jobs/{job.pk}/").content  # no referrer
    assert c.get("/desk/")["Location"] == "/store/spares/"
    # The desk keeps its own Back to desk, and its desk.
    d = login(coordinator)
    assert b"Back to desk" in d.get(f"/jobs/{job.pk}/").content
    assert d.get("/desk/").status_code == 200


def test_logistics_and_manager_stay_on_pages_they_may_open(
    login, logistics, manager, store, flow, new_job
):
    """26 Oct 2026, links checked role by role: logistics goes back to its dispatch page (it
    has no desk) and gets no inward link; the store and managers get no "Another inward"."""
    job = flow.to_receipt_approved(new_job())
    c = login(logistics)
    html = c.get(f"/jobs/{job.pk}/").content.decode()
    assert 'href="/dispatch/new/"' in html and "Back to Dispatch desk" in html
    assert "Back to desk" not in html and f"/inward/{job.inward_id}/" not in html
    html = c.get(f"/jobs/{job.pk}/", HTTP_REFERER="http://testserver/dispatch/").content
    assert b"Back to Dispatches" in html
    assert b"Back to dispatch<" not in c.get(f"/jobs/{job.pk}/").content
    assert f"/inward/{job.inward_id}/" not in login(store).get(f"/jobs/{job.pk}/").content.decode()
    assert login(store).get(f"/inward/{job.inward_id}/")["Location"] == "/"
    page = login(manager).get(f"/inward/{job.inward_id}/").content.decode()
    assert "Print job cards" in page and "/inward/new/" not in page.split("<main", 1)[1]
