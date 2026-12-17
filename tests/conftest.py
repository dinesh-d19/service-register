"""Shared fixtures. Jobs are always created and moved through the real services."""

from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from accounts import roles
from accounts.models import User
from masters.models import Product, SenderType, Spare
from service import services
from service.constants import Outcome, PaymentMode, Status, Warranty


def make_user(username, *role_names):
    user = User.objects.create_user(username=username, password="pw", first_name=username.title())
    for name in role_names:
        user.groups.add(Group.objects.get(name=name))
    return user


@pytest.fixture
def coordinator(db):
    return make_user("desk", roles.COORDINATOR)


@pytest.fixture
def technician(db):
    return make_user("ravi", roles.TECHNICIAN)


@pytest.fixture
def technician2(db):
    return make_user("suresh", roles.TECHNICIAN)


@pytest.fixture
def store(db):
    return make_user("store", roles.STORE)


@pytest.fixture
def logistics(db):
    return make_user("lokesh", roles.LOGISTICS)


@pytest.fixture
def manager(db):
    return make_user("boss", roles.MANAGER)


@pytest.fixture
def admin_user(db):
    return make_user("admin", roles.ADMIN)


@pytest.fixture
def product(db):
    return Product.objects.create(name="Aero 1200 BLDC", sweep_size="1200 mm")


@pytest.fixture
def spare(db, product):
    s = Spare.objects.create(spare_name="Capacitor 2.5uF", standard_rate=45)
    s.compatible_models.add(product)
    return s


@pytest.fixture
def spare2(db, product):
    return Spare.objects.create(spare_name="Bearing 6201", standard_rate=120)


def inward_data(**overrides):
    data = {
        "received_date": timezone.localdate(),
        "sender_type": SenderType.DEALER,
        "sender_name": "Sharma Electricals",
        "sender_mobile": "9000000002",
        "sender_city": "Jaipur",
        "no_of_boxes": 1,
    }
    data.update(overrides)
    return data


def job_row(product, **overrides):
    row = {
        "product": product,
        "warranty_status": Warranty.IN_WARRANTY,
        "reported_issue": "Fan not starting",
    }
    row.update(overrides)
    return row


@pytest.fixture
def new_job(coordinator, product):
    """Factory: a freshly inwarded job in status 'received'."""

    def factory(warranty=Warranty.IN_WARRANTY):
        inward = services.create_inward(
            coordinator, inward_data(), [job_row(product, warranty_status=warranty)]
        )
        return inward.jobs.get()

    return factory


@pytest.fixture
def flow(coordinator, technician, store, spare):
    """Helpers that push a job along the real workflow, one business step at a time."""

    class Flow:
        def assign(self, job):
            # No assignment step any more: inward puts the job in the shared workshop pool.
            return job

        def diagnose(self, job, outcome=Outcome.REPAIRABLE_SPARES, qty=1):
            if job.current_status == Status.RECEIVED:
                self.assign(job)
            lines = [(spare, Decimal(qty), "")] if outcome == Outcome.REPAIRABLE_SPARES else []
            services.record_diagnosis(
                job,
                technician,
                fault_description="Capacitor weak",
                outcome=outcome,
                spare_lines=lines,
            )
            return job

        def pay(self, job, amount="500.00"):
            return services.record_payment(
                job, coordinator, amount=Decimal(amount), mode=PaymentMode.UPI
            )

        def to_receipt_approved(self, job):
            self.diagnose(job)
            if job.is_chargeable:
                services.create_estimate(
                    job,
                    coordinator,
                    spares_amount=Decimal("45"),
                    labour_amount=Decimal("300"),
                    tax_amount=Decimal("62.10"),
                )
                services.record_estimate_response(job, coordinator, approved=True)
                self.pay(job)
            services.approve_receipt(job, coordinator)
            return job

        def to_under_repair(self, job):
            self.to_receipt_approved(job)
            receipt = job.active_receipt
            issue = services.issue_spares(receipt, store)
            services.acknowledge_issue(issue, technician)
            job.refresh_from_db()
            return job

        def no_fault_ready(self, job):
            """No fault found -> packed by the store -> sent on by the desk: ready to dispatch."""
            self.diagnose(job, outcome=Outcome.NO_FAULT)
            services.mark_packed(job, store)
            services.send_to_dispatch(job, coordinator)
            return job

        def to_ready(self, job):
            self.to_under_repair(job)
            services.complete_repair(job, technician, work_done="Replaced capacitor, tested 30 min")
            services.mark_packed(job, store)  # the store packs (15 Oct 2026) ...
            services.send_to_dispatch(job, coordinator)  # ... the desk sends it on
            return job

    return Flow()


@pytest.fixture
def login(client):
    """login(user) -> the test client signed in as that user."""

    def as_user(user):
        client.force_login(user)
        return client

    return as_user
