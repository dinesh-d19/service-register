"""Inward form rules (accessories required, purchase age) and the job card PDF."""

import datetime

import pytest

from core.dates import calendar_age

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "start, end, expected",
    [
        (datetime.date(2026, 9, 18), datetime.date(2026, 10, 6), "18 days"),
        (datetime.date(2026, 4, 1), datetime.date(2026, 10, 6), "6 months 5 days"),
        (datetime.date(2023, 9, 12), datetime.date(2026, 10, 6), "3 years 0 months 24 days"),
        (datetime.date(2025, 10, 6), datetime.date(2026, 10, 6), "1 year 0 months 0 days"),
        (datetime.date(2026, 1, 31), datetime.date(2026, 3, 1), "1 month 1 day"),
        (datetime.date(2024, 2, 29), datetime.date(2025, 2, 28), "1 year 0 months 0 days"),
        (datetime.date(2026, 1, 31), datetime.date(2026, 2, 27), "27 days"),
        (datetime.date(2026, 10, 6), datetime.date(2026, 10, 6), "0 days"),
    ],
)
def test_calendar_age(start, end, expected):
    assert calendar_age(start, end) == expected


def test_calendar_age_rejects_future():
    assert calendar_age(datetime.date(2026, 10, 7), datetime.date(2026, 10, 6)) is None


def _inward_post(product, **row):
    data = {
        "sender_mobile": "9000000001",
        "sender_type": "dealer",
        "sender_name": "Sharma",
        "sender_city": "Jaipur",
        "received_date": "2026-10-06",
        "no_of_boxes": "1",
        "jobs-TOTAL_FORMS": "1",
        "jobs-INITIAL_FORMS": "0",
        "jobs-MIN_NUM_FORMS": "1",
        "jobs-MAX_NUM_FORMS": "1000",
        "jobs-0-product": product.pk,
        "jobs-0-warranty_status": "in_warranty",
        "jobs-0-priority": "normal",
    }
    data.update({f"jobs-0-{k}": v for k, v in row.items()})
    return data


def test_inward_requires_accessories_and_no_promised_date(login, coordinator, product):
    c = login(coordinator)
    page = c.get("/inward/new/").content.decode()
    assert "promised_date" not in page
    # Accessories received comes before reported issue on the form.
    assert page.index("jobs-0-accessories_received") < page.index("jobs-0-reported_issue")
    r = c.post("/inward/new/", _inward_post(product))
    assert r.status_code == 200 and "This field is required" in r.content.decode()
    r = c.post(
        "/inward/new/",
        _inward_post(product, accessories_received="None", purchase_date="2099-01-01"),
    )
    assert "can&#x27;t be in the future" in r.content.decode()


def test_purchase_age_is_kept_on_the_job(login, coordinator, product):
    from service.models import JobUnit

    login(coordinator).post(
        "/inward/new/",
        _inward_post(product, accessories_received="Blades", purchase_date="2023-09-12"),
    )
    job = JobUnit.objects.get()
    assert job.purchase_age == "3 years 0 months 24 days"
    assert (
        "3 years 0 months 24 days old at inward"
        in login(coordinator).get(f"/jobs/{job.pk}/").content.decode()
    )


def _sheet_html(job):
    from django.template.loader import render_to_string

    from service.views.documents import FIT_LEVELS, sheet_context

    level = FIT_LEVELS[0]
    return render_to_string(
        "service/pdf/job_sheet.html",
        {
            **sheet_context(job),
            **level,
            "max_parts_slice": f":{level['max_parts']}",
            "more_parts": 0,
            "font_url": "",
        },
    )


def test_job_card_omits_blank_fields(login, coordinator, new_job):
    from service import services

    job = new_job()  # no courier, purchase date, invoice, diagnosis or payment
    services.update_job_details(job, coordinator, {"accessories_received": "Blades, canopy"})
    pdf = login(coordinator).get(f"/jobs/{job.pk}/card.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    html = _sheet_html(job)
    for absent in ("Purchase</td>", "Received via", "Amount Paid", "Payment Method"):
        assert absent not in html, absent
    for present in (
        f"JOB NO. {job.display_no}",
        "Service Job Sheet",
        "Accessories Received",
        "Blades, canopy",
        "Not diagnosed yet.",
        "In warranty — covered (FOC), no charge",
        "CUT HERE / TEAR LINE",
        "Received product details",
        "Model Name",
    ):
        assert present in html, present
    for gone in (
        "Workshop / Office copy",
        "Customer / Filing copy",
        "Head Office",
        'class="stamp"',
    ):
        assert gone not in html, gone
    assert html.count("Service Job Sheet") == 2  # both copies
    # Not dispatched yet → no Dispatch & Delivery box; no recorded complaint/note → no notes box.
    assert "Dispatch &amp; Delivery Details" not in html
    assert "data:image/svg+xml" not in html  # no QR code on the A5 copies
    # Empty fields are left out; no signatures, part numbers or inward reference.
    for absent in ("Condition</td>", "Customer Signature", "Part No.", "Inward Ref No", ">—<"):
        assert absent not in html, absent
    assert html.count(f"JOB NO. {job.display_no}") == 2  # two identical copies
    assert (
        "CUSTOMER JOB NO" not in html and '<div class="sheet-title">Service Job Sheet</div>' in html
    )


def test_job_card_always_fits_one_sheet(login, coordinator, new_job, flow, spare, spare2):
    """Very long notes and many parts still print on a single page per fan."""
    from decimal import Decimal

    from masters.models import Spare
    from service import services

    job = new_job()
    long_text = "Customer reports intermittent stopping, humming and burning smell. " * 30
    services.update_job_details(
        job,
        coordinator,
        {
            "accessories_received": long_text[:255],
            "physical_condition": long_text[:255],
            "reported_issue": long_text,
        },
    )
    parts = [Spare.objects.create(spare_name=f"Part number {i}") for i in range(20)]
    services.record_diagnosis(
        job,
        flow_tech(),
        fault_description=long_text,
        outcome="spares_needed",
        spare_lines=[(p, Decimal(1), "") for p in parts],
    )
    pdf = login(coordinator).get(f"/jobs/{job.pk}/card.pdf").content
    assert page_count(pdf) == 1
    # Two fans in one inward -> exactly two sheets.
    pdf = login(coordinator).get(f"/inward/{job.inward_id}/cards.pdf").content
    assert page_count(pdf) == job.inward.jobs.count()


def flow_tech():
    from accounts.models import User

    return User.objects.get(username="ravi")


def page_count(pdf):

    import re
    import zlib

    from weasyprint import HTML  # noqa: F401  (ensures the PDF stack is present)

    # WeasyPrint writes a page tree with /Count; it may sit in a compressed object stream.
    text = pdf
    for stream in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            text += zlib.decompress(stream)
        except zlib.error:
            pass
    # Only the page tree's /Count — outlines (bookmarks) have a /Count of their own.
    return max(int(n) for n in re.findall(rb"<</Type /Pages[^>]*?/Count (\d+)", text))


def test_job_card_prints_desk_and_technician_names(login, coordinator, technician, flow, new_job):
    job = flow.diagnose(new_job())  # coordinator logged the inward, technician diagnosed it
    html = _sheet_html(job)
    assert f'<td class="k3">Received By</td><td>{coordinator}</td>' in html
    assert f'<td class="k3">Technician</td><td>{technician}</td>' in html
    assert "Customer Signature" not in html  # the bottom block is dispatch details now


def test_purchase_details_kept_for_chargeable_and_in_warranty(login, coordinator, product):
    from service.models import JobUnit

    c = login(coordinator)
    data = _inward_post(
        product,
        accessories_received="Blades",
        purchase_date="2024-10-08",
        purchase_invoice_ref="FR123",
    )
    data["jobs-0-warranty_status"] = "chargeable"
    c.post("/inward/new/", data)
    job = JobUnit.objects.get()
    # Kept for chargeable fans too (15 Oct 2026).
    assert job.purchase_invoice_ref == "FR123" and str(job.purchase_date) == "2024-10-08"
    data["jobs-0-warranty_status"] = "in_warranty"
    c.post("/inward/new/", data)
    job = JobUnit.objects.order_by("-id").first()
    assert job.purchase_invoice_ref == "FR123" and job.purchase_age


def test_inward_rows_layout_order(login, coordinator):
    page = login(coordinator).get("/inward/new/").content.decode()
    order = [
        "jobs-0-product",
        "jobs-0-warranty_status",
        "jobs-0-accessories_received",
        "jobs-0-reported_issue",
        "jobs-0-condition_good",
        "jobs-0-physical_condition",
        "jobs-0-priority",
        "jobs-0-purchase_invoice_ref",  # invoice no. left, purchase date right
        "jobs-0-purchase_date",
    ]
    positions = [page.index(f'name="{name}"') for name in order]
    assert positions == sorted(positions)
    # Line 3 (invoice no. · purchase date) once any warranty is chosen, chargeable too.
    assert 'x-show="warranty"' in page and "warranty === 'in_warranty'" not in page
    # Sender name comes before the mobile number.
    assert page.index('name="sender_name"') < page.index('name="sender_mobile"')


def test_work_completed_defaults_when_left_blank(login, technician, flow, new_job):
    """Repair done with no notes → the sheet says "Fan tested and working fine"."""
    from service import services

    job = flow.diagnose(new_job(), outcome="no_spares")
    services.complete_repair(job, technician, work_done="   ")
    job.refresh_from_db()
    html = _sheet_html(job)
    assert "Work completed" in html and "Fan tested and working fine" in html
