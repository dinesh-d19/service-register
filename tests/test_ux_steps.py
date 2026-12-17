"""19 Oct 2026, fewer steps and easier finding for technicians, the desk and the store: a find
box on the workshop; parts that are ready listed first; the store's two pages one tap apart;
the desk's next step in its table rows."""

from decimal import Decimal

from service import services
from service.constants import Warranty
from service.models import JobUnit


def test_workshop_has_a_find_box_and_stage_buttons(login, technician, new_job):
    job = new_job()
    page = login(technician).get("/workshop/").content.decode()
    assert 'x-model="find"' in page and "Find a job — no., model or customer" in page
    # Every card carries what the find box matches: job no., model, customer.
    find = f'data-find="{job.job_no.lower()} {str(job.product).lower()} sharma electricals"'
    assert find in page and 'x-show="found($el)"' in page
    # The phone stage buttons were tried and removed (19 Oct 2026): stages stay in the menu.
    assert 'data-chip="' not in page


def test_parts_ready_come_first_and_are_what_the_greeting_counts(
    login, technician, store, flow, new_job
):
    waiting = flow.to_receipt_approved(new_job())  # approved, not issued yet
    ready = flow.to_receipt_approved(new_job())
    services.issue_spares(ready.active_receipt, store)  # handed out: ready to collect
    page = login(technician).get("/workshop/?stage=parts").content.decode()
    assert (
        '<b class="rounded-md bg-sky-100 px-1.5 font-bold text-sky-800">1</b> in the '
        '<b class="font-bold text-sky-700">collect spare</b>'
    ) in page
    parts = page.split('id="parts"', 1)[1]
    assert parts.index(ready.job_no) < parts.index("Waiting for the store to issue")
    assert parts.index("Waiting for the store to issue") < parts.index(waiting.job_no)


def test_store_pages_switch_in_one_tap_and_find(login, store, flow, new_job):
    job = flow.to_receipt_approved(new_job())
    c = login(store)
    for url in ("/store/spares/", "/store/packing/"):
        page = c.get(url).content.decode()
        switch = page.split("grid grid-cols-2 gap-2 md:hidden", 1)[1].split("</div>", 1)[0]
        assert 'href="/store/spares/"' in switch and 'href="/store/packing/"' in switch, url
        # No find box on the store pages (removed the same day).
        assert 'x-model="find"' not in page and "data-find=" not in page, url
    assert job.job_no in c.get("/store/spares/").content.decode()


def test_desk_rows_carry_the_next_step(login, coordinator, technician, flow, new_job):
    pending = flow.diagnose(new_job())  # spares to approve
    estimate = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    services.create_estimate(
        estimate,
        coordinator,
        spares_amount=Decimal("45"),
        labour_amount=Decimal("300"),
        tax_amount=Decimal("62.10"),
    )
    to_pay = flow.diagnose(new_job(warranty=Warranty.CHARGEABLE))
    services.create_estimate(
        to_pay,
        coordinator,
        spares_amount=Decimal("45"),
        labour_amount=Decimal("300"),
        tax_amount=Decimal("62.10"),
    )
    services.record_estimate_response(to_pay, coordinator, approved=True)
    c = login(coordinator)
    desk = c.get("/desk/").content.decode()
    assert f'hx-get="/jobs/{pending.pk}/receipt/"' in desk and "Approve spares</button>" in desk
    assert f'hx-get="/jobs/{estimate.pk}/estimate/response/"' in desk
    assert f'hx-get="/jobs/{to_pay.pk}/payment/"' in desk and "Record payment</button>" in desk
    # The customer's response, given from the desk row, comes back to the desk list.
    r = c.post(
        f"/jobs/{estimate.pk}/estimate/response/",
        {"response": "approved", "responded_on": "2026-10-19", "remarks": ""},
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL="http://testserver/desk/?stage=estimate_payment",
    )
    # Back to that same list: refreshed in place (23 Oct 2026).
    assert r.headers.get("HX-Refresh") == "true", r.content.decode()[:500]
    assert JobUnit.objects.get(pk=estimate.pk).current_status != estimate.current_status


def test_store_lists_are_in_the_side_menu(login, store, coordinator, technician, new_job):
    """26 Oct 2026: the store pages' lists sit in the phone drawer under the page's item, and
    (27 Oct) as tabs on the page for laptops; replacement cards are tinted violet; no channel
    badge on store cards; To issue is a grid of compact cards."""
    from service.constants import Outcome

    job = new_job()
    services.record_diagnosis(job, technician, fault_description="x", outcome=Outcome.REPLACEMENT)
    services.approve_replacement(job, coordinator)
    c = login(store)
    spares = c.get("/store/spares/").content.decode()
    for key in ("issue", "issued", "hold", "returns"):
        assert f'href="/store/spares/?tab={key}"' in spares, key
    assert 'data-default-tab="issue"' in spares and "grid grid-cols-2 gap-2 sm:flex" not in spares
    assert "from-violet-100" in spares  # the replacement card
    assert spares.count('role="tab"') == 4 and "@6xl:grid-cols-3" in spares
    # The lists are in the drawer's menu only, not the laptop sidebar (the page has tabs there).
    sidebar = spares.split("<aside", 1)[1].split("</aside>", 1)[0]
    assert "?tab=" not in sidebar
    assert "Franchise / Dealer" not in spares and "Customer / Showroom" not in spares
    packing = c.get("/store/packing/").content.decode()
    for key in ("pack", "packed"):
        assert f'href="/store/packing/?tab={key}"' in packing, key
    assert 'data-default-tab="pack"' in packing and 'href="/store/spares/?tab=' not in packing
    assert packing.count('role="tab"') == 2
    # Other pages: just the menu items.
    assert "?tab=" not in c.get("/desk/").content.decode().split("<main", 1)[0]
