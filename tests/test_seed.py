import pytest
from django.core.management import call_command

from service.models import JobUnit, StatusHistory


@pytest.mark.django_db
def test_seed_demo_builds_a_consistent_workshop():
    call_command("seed_demo", password="Demo#2026x")
    jobs = JobUnit.objects.all()
    assert jobs.count() == 15
    assert len(set(jobs.values_list("current_status", flat=True))) >= 9
    # Shared workshop: diagnosed jobs record who picked them up; the rest are in the pool.
    assert set(jobs.values_list("assigned_technician__username", flat=True)) <= {"ravi", None}
    # Every job's status matches the last entry of its timeline.
    for job in jobs:
        last = StatusHistory.objects.filter(job_unit=job).order_by("-changed_at", "-id").first()
        assert last.to_status == job.current_status
