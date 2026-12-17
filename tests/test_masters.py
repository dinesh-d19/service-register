"""Fan model master: Excel import, add/edit, delete-if-unused."""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from masters.importers import import_fan_models
from masters.models import Product, Spare

pytestmark = pytest.mark.django_db


def xlsx(*names):
    wb = Workbook()
    ws = wb.active
    ws.append(["ITEM NAME"])
    ws.append([None])
    for name in names:
        ws.append([name])
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def test_import_skips_header_blanks_and_duplicates():
    added, skipped = import_fan_models(
        xlsx("ASTRA 42 BROWN", "AQUAJET-WALL MOUNT- BLACK  and  WHITE ", "astra 42 brown")
    )
    assert added == ["ASTRA 42 BROWN", "AQUAJET-WALL MOUNT- BLACK and WHITE"]
    assert skipped == 1
    # Re-importing an updated list only adds what's new.
    added, skipped = import_fan_models(xlsx("ASTRA 42 BROWN", "ZEN"))
    assert added == ["ZEN"] and skipped == 1
    assert Product.objects.count() == 3


def test_delete_only_unused_fan_models(new_job, product, coordinator):
    spare_model = Product.objects.create(name="TYPO MODEL")
    assert spare_model.delete_if_unused() == 0
    assert not Product.objects.filter(name="TYPO MODEL").exists()
    new_job()  # uses `product`
    assert product.delete_if_unused() == 1
    assert Product.objects.filter(pk=product.pk).exists()


def test_coordinator_manages_fan_models(login, coordinator, store):
    c = login(coordinator)
    assert c.get("/masters/products/").status_code == 200
    c.post("/masters/products/new/", {"name": "NEW FAN", "is_active": "on"})
    fan = Product.objects.get(name="NEW FAN")
    c.post(f"/masters/products/{fan.pk}/", {"name": "NEW FAN WHITE", "is_active": "on"})
    fan.refresh_from_db()
    assert fan.name == "NEW FAN WHITE"
    c.post(f"/masters/products/{fan.pk}/delete/")
    assert not Product.objects.filter(pk=fan.pk).exists()
    upload = SimpleUploadedFile("fans.xlsx", xlsx("ALPHA WHITE", "BALI").read())
    r = c.post("/masters/products/import/", {"file": upload})
    assert r.status_code == 302
    assert set(Product.objects.values_list("name", flat=True)) >= {"ALPHA WHITE", "BALI"}
    # Store can't touch fan models.
    assert login(store).get("/masters/products/").status_code == 403
    assert login(store).post("/masters/products/import/").status_code == 403


def test_used_fan_model_delete_is_refused(login, coordinator, new_job, product):
    new_job()
    r = login(coordinator).post(f"/masters/products/{product.pk}/delete/")
    assert r["Location"] == f"/masters/products/{product.pk}/"
    assert Product.objects.filter(pk=product.pk).exists()


def test_spare_without_models_fits_every_model(login, technician, new_job, spare2):
    job = new_job()
    data = (
        login(technician)
        .get("/masters/spares/search/", {"q": "", "product": job.product_id})
        .json()
    )
    bearing = next(r for r in data["results"] if r["name"] == "Bearing 6201")
    assert bearing["fits"] is True  # no models ticked = fits every model
    assert "code" not in bearing  # part numbers are gone


# --- Self-learning spare parts catalogue (parts are known by name; no part numbers) --------


def test_spare_names_match_ignoring_case_dashes_and_spacing(db):
    from masters.catalog import find
    from masters.models import spare_name_key

    assert spare_name_key("Blade set – Aero") == spare_name_key(" blade  SET-aero ")
    assert spare_name_key("Capacitor 2.5 µF") == spare_name_key("capacitor 2.5 μF")
    s = Spare.objects.create(spare_name="Blade set – Aero")
    assert s.name_key == "blade set-aero" and str(s) == "Blade set – Aero"
    assert find("BLADE SET - AERO") == s and find("other") is None
    assert not hasattr(s, "spare_code")


def test_learn_guesses_category_and_never_duplicates(db, technician):
    from masters import catalog

    bearing = catalog.learn("Ball bearing 6203", technician, learned_from="FZ/SRV/1")
    assert bearing.category == "bearing"
    assert bearing.source == "diagnosis" and bearing.needs_review
    assert bearing.learned_from == "FZ/SRV/1" and bearing.created_by == technician
    assert catalog.learn("ball  BEARING 6203", technician) == bearing
    assert catalog.guess_category("LED driver 18W") == "light"
    assert catalog.guess_category("BLDC controller board") == "pcb"
    assert catalog.guess_category("Stator winding 1200") == "motor"
    assert catalog.guess_category("Mystery widget") == "other"
    # An archived part is brought back (and flagged) instead of listed twice.
    bearing.is_active = False
    bearing.save()
    again = catalog.learn("Ball bearing 6203", technician)
    assert again == bearing and again.is_active and again.needs_review
    assert Spare.objects.filter(name_key="ball bearing 6203").count() == 1


def test_spare_search_api_ranks_and_reports_exact(login, technician, product, spare, spare2):
    c = login(technician)
    data = c.get("/masters/spares/search/", {"q": "cap", "product": product.pk}).json()
    assert data["results"][0]["name"] == "Capacitor 2.5uF" and data["exact"] is False
    assert c.get("/masters/spares/search/", {"q": "capacitor 2.5UF"}).json()["exact"]
    assert c.get("/masters/spares/search/", {"q": "6201"}).json()["results"][0]["name"] == (
        "Bearing 6201"
    )
    assert c.get("/masters/spares/search/", {"q": "hardware"}).json()["results"] == []
    # Signed-out users get the login page, not the catalogue.
    from django.test import Client

    assert Client().get("/masters/spares/search/").status_code == 302


def test_spare_catalogue_page_filters_and_search(login, store, technician, spare, spare2):
    from masters import catalog

    learned = catalog.learn("Remote holder clip", technician, learned_from="FZ/SRV/9")
    spare2.is_active = False
    spare2.save()
    c = login(store)
    page = c.get("/masters/spares/").content.decode()
    assert "Add spare part" in page and "1 auto-learned part" in page
    assert "Auto-learned from diagnosis" in page and "Manual entry" in page
    assert ">Code<" not in page  # no part-number column
    assert spare.spare_name in page and spare2.spare_name not in page  # archived hidden
    auto = c.get("/masters/spares/", {"show": "auto"}).content.decode()
    assert learned.spare_name in auto and spare.spare_name not in auto
    assert spare2.spare_name in c.get("/masters/spares/", {"show": "archived"}).content.decode()
    # Search by category label and by rack.
    spare.rack_location = "R2-4"
    spare.save()
    assert spare.spare_name in c.get("/masters/spares/", {"q": "r2-4"}).content.decode()
    by_cat = c.get("/masters/spares/", {"q": "capacitor", "show": "all"}).content.decode()
    assert spare.spare_name in by_cat and learned.spare_name not in by_cat


def test_spare_form_dedupes_and_marks_reviewed(login, store, technician, spare):
    from masters import catalog

    c = login(store)
    base = {"category": "bearing", "uom": "Nos", "is_active": "on"}
    assert 'name="spare_code"' not in c.get("/masters/spares/new/").content.decode()
    r = c.post("/masters/spares/new/", {**base, "spare_name": "Bearing 6300"})
    assert r.status_code == 302
    made = Spare.objects.get(spare_name="Bearing 6300")
    assert made.source == "manual" and not made.needs_review
    dup = c.post("/masters/spares/new/", {**base, "spare_name": "capacitor 2.5UF"})
    assert dup.status_code == 200 and "Already listed as Capacitor 2.5uF" in dup.content.decode()
    learned = catalog.learn("Downrod clamp", technician)
    assert "Auto-learned" in c.get(f"/masters/spares/{learned.pk}/").content.decode()
    c.post(
        f"/masters/spares/{learned.pk}/",
        {**base, "category": "hardware", "spare_name": "Downrod clamp"},
    )
    learned.refresh_from_db()
    assert not learned.needs_review and learned.category == "hardware"
    assert learned.source == "diagnosis"  # where it came from is kept
