"""19 Oct 2026: the Daily Packing Manifest — a printable A4 list of the day's packing, printed
from the desk."""

import datetime

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone

from service import services
from service.constants import Outcome
from service.models import JobUnit


def test_the_desk_prints_it_and_packing_no_longer_does(login, coordinator, store):
    desk = login(coordinator).get("/desk/").content.decode()
    assert 'href="/store/packing/daily-summary.pdf" target="_blank"' in desk
    # In the greeting row (top right of the desk), under "Print Manifests" (23 Oct 2026).
    greeting = desk.split("Hello ", 1)[1].split("All jobs", 1)[0]
    assert "Print Manifests" in greeting and "Packing Manifest</span>" in greeting
    packing = login(store).get("/store/packing/").content.decode()
    assert "daily-summary.pdf" not in packing and "Print daily manifest" not in packing


def test_packing_cards_sit_in_a_grid_inside_the_scroll_area(login, store):
    page = login(store).get("/store/packing/").content.decode()
    # The scroll area is a plain block; the grid (1 / 2 / 3 columns) is inside it.
    assert 'class="fit-scroll lg:-mx-1 lg:px-1 lg:pb-1">' in page
    assert 'class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3"' in page
    assert "fit-scroll grid" not in page


def test_manifest_rows_and_items_to_pack(
    login, coordinator, store, technician, product, flow, new_job, monkeypatch
):
    from service.views import store as store_views

    repaired = flow.to_under_repair(new_job())
    services.complete_repair(repaired, technician, work_done="Rewound")
    JobUnit.objects.filter(pk=repaired.pk).update(accessories_received="Motor, remote, blades")
    packed = new_job()
    services.record_diagnosis(packed, technician, fault_description="x", outcome=Outcome.NO_FAULT)
    services.mark_packed(packed, store)  # packed today
    part = new_job()
    services.record_diagnosis(
        part,
        technician,
        fault_description="x",
        outcome=Outcome.REPLACEMENT,
        replacement="part",
        spare_lines=[("Capacitor 2.2uf", 1, ""), ("Remote 2.2f", 1, "")],
    )
    services.approve_replacement(part, coordinator)
    part.refresh_from_db()
    services.issue_replacement(part, store)
    whole = new_job()
    services.record_diagnosis(whole, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    services.approve_replacement(whole, coordinator)
    whole.refresh_from_db()
    services.issue_replacement(whole, store, product=product)
    seen = {}

    def capture(request, template, context, filename):
        seen.update(context, template=template, filename=filename)
        return HttpResponse(b"%PDF")

    monkeypatch.setattr(store_views, "pdf_response", capture)
    assert login(coordinator).get("/store/packing/daily-summary.pdf").status_code == 200
    rows = {row["job"].pk: row for row in seen["rows"]}
    # 28 Oct 2026: customers' own fans only — replacements have their own handover sheet.
    assert set(rows) == {repaired.pk, packed.pk}
    # Repaired / no fault: the accessories it came in with.
    assert (rows[repaired.pk]["kind"], rows[repaired.pk]["items"]) == (
        "Repaired fan",
        "Motor, remote, blades",
    )
    assert rows[packed.pk]["kind"] == "No fault — tested"
    today = timezone.localdate()
    assert seen["day"] == today and seen["filename"] == f"packing-manifest-{today:%Y-%m-%d}"

    html = render_to_string(seen["template"], {k: v for k, v in seen.items() if k != "template"})
    assert ">Store Packing Manifest</div>" in html and "A4 portrait" in html
    assert "Daily Store" not in html
    assert "PACKING DATE" in html and "TOTAL ITEMS" in html and "2 items" in html
    for gone in ("GENERATED", "CHANNEL / COORDINATOR", "Sign-off", "Packed by", "Checked by"):
        assert gone not in html, gone
    heads = ["Sl no.", "Job no.", "Model / item", "Sender / customer", "Type"]
    for head in [*heads, "Items to pack / accessories"]:
        assert head in html, head
    assert "Motor, remote, blades" in html and "Capacitor 2.2uf" not in html

    # An earlier day: only what was packed that day (none here).
    seen.clear()
    yesterday = today - datetime.timedelta(days=1)
    login(coordinator).get("/store/packing/daily-summary.pdf", {"date": yesterday.isoformat()})
    assert seen["rows"] == [] and seen["day"] == yesterday


def test_manifest_is_a_real_pdf_for_desk_and_store(login, coordinator, store, technician):
    for user in (coordinator, store):
        r = login(user).get("/store/packing/daily-summary.pdf", {"date": "not-a-date"})
        assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert login(technician).get("/store/packing/daily-summary.pdf").status_code == 403


def test_desk_print_menu_offers_the_three_manifests(
    login, coordinator, technician, technician2, flow, new_job
):
    """28 Oct 2026: Daily Packing, Spares to Handover to Workshop (one per technician with
    requests, plus all of them when there are several) and Replacement Handover."""

    def menu():
        desk = login(coordinator).get("/desk/").content.decode()
        return desk.split("Print Manifests", 1)[1].split('aria-label="Action required"', 1)[0]

    empty = menu()
    assert 'href="/store/packing/daily-summary.pdf" target="_blank"' in empty
    assert "Daily Packing Manifest</span>" in empty
    assert 'href="/store/replacements/handover.pdf" target="_blank"' in empty
    assert "Replacement Handover Manifest</span>" in empty
    assert "No approved spares are waiting to go to the workshop." in empty
    assert "/store/spares/daily-summary.pdf" not in empty

    flow.to_receipt_approved(new_job())
    one = menu()
    assert f'href="/store/spares/workshop-handover.pdf?technician={technician.pk}"' in one
    assert "Spares to Handover to Workshop (Ravi)</span>" in one and "1 job waiting" in one
    assert "All technicians" not in one

    other = flow.to_receipt_approved(new_job())
    other.active_receipt.__class__.objects.filter(pk=other.active_receipt.pk).update(
        listed_by_technician=technician2
    )
    both = menu()
    assert "Spares to Handover to Workshop (Suresh)</span>" in both
    assert 'href="/store/spares/workshop-handover.pdf" target="_blank"' in both
    assert "All technicians" in both


def _capture(monkeypatch):
    from service.views import store as store_views

    seen = {}

    def capture(request, template, context, filename):
        seen.update(context, template=template, filename=filename)
        return HttpResponse(b"%PDF")

    monkeypatch.setattr(store_views, "pdf_response", capture)
    return seen


def _html(seen):
    return render_to_string(
        seen["template"], {k: v for k, v in seen.items() if k not in ("template", "filename")}
    )


def test_workshop_handover_is_one_sheet_per_technician(
    login, coordinator, store, technician, technician2, spare, flow, new_job, monkeypatch
):
    """Approved repair spares not yet handed out, grouped by the technician who asked; the
    technician's name is in the title. Replacements and handed-out spares are not on it."""
    mine = flow.to_receipt_approved(new_job())
    theirs = flow.to_receipt_approved(new_job())
    theirs.active_receipt.__class__.objects.filter(pk=theirs.active_receipt.pk).update(
        listed_by_technician=technician2
    )
    issued = flow.to_receipt_approved(new_job())
    services.issue_spares(issued.active_receipt, store)  # handed out: not on it
    flow.diagnose(new_job())  # not approved yet: not on it
    whole = new_job()
    services.record_diagnosis(whole, technician, fault_description="", outcome=Outcome.REPLACEMENT)
    services.approve_replacement(whole, coordinator)  # a replacement: its own sheet
    seen = _capture(monkeypatch)
    c = login(coordinator)

    url = "/store/spares/workshop-handover.pdf"
    assert c.get(url, {"technician": technician.pk}).status_code == 200
    [group] = seen["groups"]
    assert group["technician"] == "Ravi"
    assert [r["job"].pk for r in group["rows"]] == [mine.pk]
    assert [line.spare for line in group["rows"][0]["lines"]] == [spare]
    assert seen["filename"].startswith("spares-handover-ravi-")
    html = _html(seen)
    assert ">Spares to be handover to workshop (Ravi)</div>" in html and "Acme —" not in html
    for head in ("Sl no.", "Job no.", "Model / fan", "Spare part", "Qty"):
        assert head in html, head
    assert "Rack" not in html
    assert "Handed over by" not in html and "Received by" not in html

    seen.clear()
    c.get(url)  # everyone: a page each
    assert [g["technician"] for g in seen["groups"]] == ["Ravi", "Suresh"]
    assert [g["rows"][0]["job"].pk for g in seen["groups"]] == [mine.pk, theirs.pk]
    html = _html(seen)
    assert "(Suresh)</div>" in html and 'class="page-break"' in html


def test_replacement_handover_lists_approved_replacements(
    login, coordinator, store, technician, product, flow, new_job, monkeypatch
):
    """Approved replacements to issue (parts, or the full fan), then those issued and waiting
    to be packed and dispatched. Spares requests and unapproved replacements are not on it."""
    flow.to_receipt_approved(new_job())  # a repair spare: the workshop sheet
    part = new_job()
    services.record_diagnosis(
        part,
        technician,
        fault_description="",
        outcome=Outcome.REPLACEMENT,
        replacement="part",
        spare_lines=[("Motor", 1, ""), ("Remote", 2, "")],
    )
    services.approve_replacement(part, coordinator)
    whole = new_job()
    services.record_diagnosis(whole, technician, fault_description="", outcome=Outcome.REPLACEMENT)
    services.approve_replacement(whole, coordinator)
    whole.refresh_from_db()
    services.issue_replacement(whole, store, product=product)
    pending = new_job()  # not approved yet: not on it
    services.record_diagnosis(
        pending, technician, fault_description="", outcome=Outcome.REPLACEMENT
    )
    seen = _capture(monkeypatch)
    assert login(coordinator).get("/store/replacements/handover.pdf").status_code == 200
    rows = {row["job"].pk: row for row in seen["rows"]}
    assert list(rows) == [part.pk, whole.pk]  # to issue first
    assert rows[part.pk]["kind"] == "Replacement part"
    assert {name: int(q) for name, q in rows[part.pk]["lines"]} == {"Motor": 1, "Remote": 2}
    assert rows[whole.pk]["kind"] == "Replacement fan"
    assert rows[whole.pk]["lines"] == [(f"Full fan unit — {product}", 1)]
    html = _html(seen)
    assert ">Replacement Handover Manifest</div>" in html and "Acme —" not in html
    assert "A4 portrait" in html
    assert "TOTAL REPLACEMENTS" in html and "2 jobs" in html
    assert 'rowspan="2"' in html  # the two parts sit under one numbered row
    assert "Stage" not in html


def test_handover_sheets_are_pdfs_for_desk_and_store(login, coordinator, store, technician):
    for url in ("/store/spares/workshop-handover.pdf", "/store/replacements/handover.pdf"):
        for user in (coordinator, store):
            r = login(user).get(url)
            assert r.status_code == 200 and r.content.startswith(b"%PDF"), url
        assert login(technician).get(url).status_code == 403, url
    assert login(coordinator).get("/store/spares/daily-summary.pdf").status_code == 404
