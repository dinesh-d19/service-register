import datetime
import threading

import pytest
from django.db import connection, transaction

from core.models import NumberSequence
from core.numbering import financial_year, next_number


@pytest.mark.parametrize(
    "day, expected",
    [
        (datetime.date(2026, 3, 31), "25-26"),
        (datetime.date(2026, 4, 1), "26-27"),
        (datetime.date(2026, 10, 3), "26-27"),
        (datetime.date(2027, 3, 31), "26-27"),
        (datetime.date(2099, 4, 1), "99-00"),
    ],
)
def test_indian_financial_year(day, expected):
    assert financial_year(day) == expected


@pytest.mark.django_db
def test_formats_and_padding():
    day = datetime.date(2026, 5, 1)
    with transaction.atomic():
        assert next_number("job", day) == "FW00001"
        assert next_number("receipt", day) == "FZ/SR/26-27/0001"
        assert next_number("issue", day) == "FZ/SI/26-27/0001"
        assert next_number("dispatch", day) == "FZ/DSP/26-27/0001"


@pytest.mark.django_db
def test_job_numbers_never_restart_other_documents_restart_each_financial_year():
    with transaction.atomic():
        assert next_number("job", datetime.date(2027, 3, 30)) == "FW00001"
        assert next_number("job", datetime.date(2027, 3, 31)) == "FW00002"
        assert next_number("job", datetime.date(2027, 4, 1)) == "FW00003"  # no restart
        assert next_number("receipt", datetime.date(2027, 3, 31)) == "FZ/SR/26-27/0001"
        assert next_number("receipt", datetime.date(2027, 4, 1)) == "FZ/SR/27-28/0001"


@pytest.mark.django_db(transaction=True)
def test_must_run_inside_a_transaction():
    with pytest.raises(RuntimeError):
        next_number("job")


@pytest.mark.django_db
def test_rolled_back_save_leaves_no_gap():
    day = datetime.date(2026, 6, 1)
    with transaction.atomic():
        next_number("dispatch", day)
    try:
        with transaction.atomic():
            assert next_number("dispatch", day) == "FZ/DSP/26-27/0002"
            raise ValueError("save failed")
    except ValueError:
        pass
    with transaction.atomic():
        assert next_number("dispatch", day) == "FZ/DSP/26-27/0002"


@pytest.mark.django_db(transaction=True)
def test_concurrent_saves_never_collide():
    """Twelve users saving at the same moment get twelve distinct, contiguous numbers."""
    day = datetime.date(2026, 7, 1)
    results, errors = [], []
    start = threading.Barrier(12)

    def worker():
        try:
            start.wait()
            with transaction.atomic():
                results.append(next_number("job", day))
        except Exception as exc:  # pragma: no cover - surfaced by the assert below
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert sorted(results) == [f"FW{n:05d}" for n in range(1, 13)]
    assert NumberSequence.objects.get(kind="job", financial_year="all").last_value == 12


@pytest.mark.django_db
def test_migration_renumbers_old_jobs_and_inwards_to_fw(coordinator, product):
    """service/0010: FZ/SRV/26-27/00023 -> FW00023, the inward takes its first fan's number,
    notes quoting the old numbers are rewritten, and the job counter carries on."""
    import importlib

    from django.db.migrations.executor import MigrationExecutor

    from service import services
    from service.models import Inward, JobUnit, StatusHistory

    from .conftest import inward_data, job_row

    inward = services.create_inward(coordinator, inward_data(), [job_row(product)] * 2)
    jobs = list(inward.jobs.order_by("id"))
    # Put them back in the old format, as they are on a database from before the change.
    JobUnit.objects.filter(pk=jobs[0].pk).update(job_no="FZ/SRV/26-27/00022")
    JobUnit.objects.filter(pk=jobs[1].pk).update(job_no="FZ/SRV/26-27/00023")
    Inward.objects.filter(pk=inward.pk).update(inward_no="FZ/IN/26-27/0009")
    # The models as the migration sees them (no append-only guard on status history).
    loader = MigrationExecutor(connection).loader
    apps = loader.project_state(("service", "0010_job_numbers_fw")).apps
    apps.get_model("service", "StatusHistory").objects.filter(job_unit_id=jobs[0].pk).update(
        remarks="Inward FZ/IN/26-27/0009"
    )

    migration = importlib.import_module("service.migrations.0010_job_numbers_fw")
    migration.renumber(apps, None)

    assert [j.job_no for j in JobUnit.objects.filter(inward=inward).order_by("id")] == [
        "FW00022",
        "FW00023",
    ]
    assert Inward.objects.get(pk=inward.pk).inward_no == "FW00022"
    notes = set(StatusHistory.objects.filter(job_unit=jobs[0]).values_list("remarks", flat=True))
    assert notes == {"Inward FW00022"}
    assert NumberSequence.objects.get(kind="job", financial_year="all").last_value == 23
    with transaction.atomic():
        assert next_number("job") == "FW00024"
