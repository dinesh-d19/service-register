"""16 Oct 2026: "Edit job details" also corrects the inward — the sender (name, mobile, type,
city) and the logistics (received date, courier, docket, boxes, remarks) — beside the fan's own
details. The inward's part is shared by every fan that came in on it."""

import datetime

from django.utils import timezone

from masters.models import Courier, Product, Sender, SenderType
from service import services
from service.constants import Priority, Warranty
from service.models import JobUnit

from .conftest import inward_data, job_row


def _post(job, **changes):
    """The window as it opens (every field at its current value), with `changes` typed in."""
    inward = job.inward
    data = {
        "inward-sender_name": inward.sender_name,
        "inward-sender_mobile": inward.sender_mobile,
        "inward-sender_type": inward.sender_type,
        "inward-sender_city": inward.sender_city,
        "inward-received_date": inward.received_date.isoformat(),
        "inward-courier": inward.courier_id or "",
        "inward-docket_lr_no": inward.docket_lr_no,
        "inward-no_of_boxes": inward.no_of_boxes,
        "inward-remarks": inward.remarks,
        "product": job.product_id,
        "sweep_size": job.sweep_size,
        "warranty_status": job.warranty_status,
        "purchase_date": job.purchase_date.isoformat() if job.purchase_date else "",
        "purchase_invoice_ref": job.purchase_invoice_ref,
        "priority": job.priority,
        "reported_issue": job.reported_issue,
        "accessories_received": job.accessories_received or "None",
        "condition_good": "True",
        "physical_condition": "",
    }
    data.update(changes)
    return data


def test_window_has_sender_inward_and_fan_sections(login, coordinator, product):
    inward = services.create_inward(coordinator, inward_data(), [job_row(product)] * 2)
    job = inward.jobs.order_by("id").first()
    page = login(coordinator).get(f"/jobs/{job.pk}/edit/", HTTP_HX_REQUEST="true")
    html = page.content.decode()
    assert "A. Customer &amp; sender" in html and "B. Inward &amp; logistics" in html
    assert "C. Fan &amp; product" in html
    for label in [
        "Sender name",
        "Mobile number",
        "Sender type",
        "City / location",
        "Received date",
        "Courier",
        "Docket / LR number",
        "No. of boxes",
        "Inward remarks",
        "Product / fan model",
        "Sweep size",
        "Warranty",
        "Purchase date",
        "Purchase invoice ref.",
        "Priority",
        "Reported issue",
        "Accessories received",
        "Physical condition",
        "Defects / notes",
    ]:
        assert label in html, label
    assert 'name="inward-sender_mobile"' in html and 'value="9000000002"' in html
    yesterday = timezone.localdate() - datetime.timedelta(days=1)
    assert "Yesterday" in html and f"'{yesterday:%Y-%m-%d}'" in html
    assert "apply to all 2 fans in it" in html
    assert 'x-show="!good"' in html  # the defects note shows only for "Not good"


def test_saving_corrects_the_inward_sender_and_fan(login, coordinator, product):
    inward = services.create_inward(coordinator, inward_data(), [job_row(product)] * 2)
    job, other = inward.jobs.order_by("id")
    dtdc = Courier.objects.create(name="DTDC")
    zephyr = Product.objects.create(name="Zephyr 900", sweep_size="900 mm")
    received = timezone.localdate() - datetime.timedelta(days=1)
    r = login(coordinator).post(
        f"/jobs/{job.pk}/edit/",
        _post(
            job,
            **{
                "inward-sender_name": "Exim Traders",
                "inward-sender_mobile": "90000 00001",
                "inward-sender_type": SenderType.SHOWROOM,
                "inward-sender_city": "Ajmer",
                "inward-received_date": received.isoformat(),
                "inward-courier": dtdc.pk,
                "inward-docket_lr_no": "D-4471",
                "inward-no_of_boxes": 3,
                "inward-remarks": "Two boxes taped together",
                "product": zephyr.pk,
                "sweep_size": "900 mm",
                "warranty_status": Warranty.CHARGEABLE,
                "purchase_date": "2026-05-14",
                "purchase_invoice_ref": "INV-77",
                "priority": Priority.URGENT,
                "reported_issue": "Noise at high speed",
                "accessories_received": "Blades, canopy",
                "condition_good": "False",
                "physical_condition": "Cracked canopy",
            },
        ),
        HTTP_HX_REQUEST="true",
    )
    assert r.status_code == 200 and r["HX-Redirect"] == f"/jobs/{job.pk}/"
    inward.refresh_from_db()
    assert (inward.sender_name, inward.sender_mobile, inward.sender_city) == (
        "Exim Traders",
        "9000000001",
        "Ajmer",
    )
    assert inward.sender_type == SenderType.SHOWROOM and inward.received_date == received
    assert inward.courier == dtdc and inward.docket_lr_no == "D-4471"
    assert inward.no_of_boxes == 3 and inward.remarks == "Two boxes taped together"
    # The sender master follows the new mobile number; the old sender stays as it was.
    assert inward.sender.mobile == "9000000001" and inward.sender.name == "Exim Traders"
    assert Sender.objects.get(mobile="9000000002").name == "Sharma Electricals"
    job.refresh_from_db()
    assert job.product == zephyr and job.sweep_size == "900 mm"
    assert job.warranty_status == Warranty.CHARGEABLE and job.priority == Priority.URGENT
    assert job.purchase_date == datetime.date(2026, 5, 14) and job.purchase_invoice_ref == "INV-77"
    assert job.reported_issue == "Noise at high speed"
    assert job.accessories_received == "Blades, canopy"
    assert job.condition_good is False and job.physical_condition == "Cracked canopy"
    # The other fan in the box shares the inward, but keeps its own fan details.
    other = JobUnit.objects.get(pk=other.pk)
    assert other.inward.sender_name == "Exim Traders" and other.product == product
    assert other.priority == Priority.NORMAL


def test_errors_in_either_part_save_nothing(login, coordinator, new_job):
    job = new_job()
    c = login(coordinator)
    r = c.post(
        f"/jobs/{job.pk}/edit/",
        _post(
            job,
            **{
                "inward-sender_mobile": "12345",
                "inward-sender_name": "Changed",
                "condition_good": "False",
                "physical_condition": "",
                "purchase_date": (timezone.localdate() + datetime.timedelta(days=2)).isoformat(),
            },
        ),
        HTTP_HX_REQUEST="true",
    )
    html = r.content.decode()
    assert "Enter a 10-digit mobile number." in html
    assert "Describe the physical condition / defects." in html
    assert "Purchase date can&#x27;t be in the future." in html
    job.refresh_from_db()
    assert job.inward.sender_name == "Sharma Electricals" and job.condition_good is not False


def test_only_edited_inward_fields_touch_the_sender(login, coordinator, new_job):
    job = new_job()
    sender = job.inward.sender
    stamped = sender.updated_at
    login(coordinator).post(
        f"/jobs/{job.pk}/edit/",
        _post(job, **{"inward-docket_lr_no": "LR-9"}),
        HTTP_HX_REQUEST="true",
    )
    job.inward.refresh_from_db()
    assert job.inward.docket_lr_no == "LR-9" and job.inward.sender == sender
    sender.refresh_from_db()
    assert sender.updated_at == stamped  # the sender master was left alone


def test_inward_edit_needs_the_desk_role(login, technician, new_job):
    job = new_job()
    r = login(technician).post(f"/jobs/{job.pk}/edit/", _post(job, **{"inward-sender_name": "X"}))
    assert r.status_code == 403
    job.inward.refresh_from_db()
    assert job.inward.sender_name == "Sharma Electricals"
