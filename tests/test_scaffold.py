"""Step 1 smoke tests: the scaffold is wired up correctly before any app logic exists."""

import pytest
from django.conf import settings
from django.db import connection


@pytest.mark.django_db
def test_database_is_sqlite_wal_with_immediate_transactions():
    assert connection.vendor == "sqlite"
    assert settings.DATABASES["default"]["OPTIONS"]["transaction_mode"] == "IMMEDIATE"
    with connection.cursor() as cursor:
        assert cursor.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_time_zone_is_india():
    assert settings.TIME_ZONE == "Asia/Kolkata"
    assert settings.USE_TZ is True


def test_audit_and_lockout_apps_installed():
    assert "simple_history" in settings.INSTALLED_APPS
    assert "axes" in settings.INSTALLED_APPS


@pytest.mark.django_db
def test_health_endpoint(client):
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_weasyprint_renders_pdf():
    from weasyprint import HTML

    pdf = HTML(string="<h1>Job card FZ/SRV/26-27/00001</h1><p>&#8377; 1,250.00</p>").write_pdf()
    assert pdf.startswith(b"%PDF")
