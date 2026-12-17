"""Custom filtered Excel export (Reports › Custom Excel export): pick filters and columns, get a
formatted workbook (core.excel.formatted_xlsx_response).

Money columns: Spares cost = the chargeable spares (rate × approved qty); Repair cost = the
labour on the customer's accepted estimate; Total billed = the payments recorded against the
job (what was actually collected).
"""

import datetime
from decimal import Decimal

from django import forms
from django.db.models import Prefetch, Q
from django.utils import timezone

from accounts.models import User
from accounts.roles import granting
from core.forms import CHECK, INPUT
from service.constants import Billing, EstimateResponse, ReceiptStatus, Status, Warranty
from service.models import DispatchLine, JobUnit, SpareReceipt

# Stage filter: label → statuses (or, for "dispatched", every job that left on a dispatch).
STAGES = {
    "workshop": (
        "In workshop",
        [Status.RECEIVED, Status.PENDING_INSPECTION, Status.UNDER_DIAGNOSIS, Status.DIAGNOSED],
    ),
    "approval": (
        "Awaiting approval / payment",
        [
            Status.SPARES_REQUESTED,
            Status.AWAITING_ESTIMATE_APPROVAL,
            Status.AWAITING_PAYMENT,
            Status.PAYMENT_RECEIVED,
            Status.REPLACEMENT_PENDING,
        ],
    ),
    "store": ("At store", [Status.RECEIPT_APPROVED, Status.REPLACEMENT_REQUESTED]),
    "repair": ("In repair", [Status.SPARES_ISSUED, Status.UNDER_REPAIR]),
    "pack": ("Packing (store)", [Status.REPAIR_COMPLETED, Status.REPLACEMENT_ISSUED]),
    "review": ("Packed – desk review", [Status.PACKED]),
    "ready": ("Ready to dispatch", [Status.READY_FOR_DISPATCH]),
    "dispatched": ("Dispatched", None),
    "closed": ("Closed", [Status.CLOSED]),
    "hold": ("On hold", [Status.ON_HOLD]),
    "unrepairable": ("Unrepairable", [Status.BEYOND_REPAIR, Status.RETURNED_UNREPAIRED]),
    "cancelled": ("Cancelled", [Status.CANCELLED]),
}

BILLING = {
    "warranty": "In warranty (FOC)",
    "partial": "In warranty – partial charge",
    "chargeable": "Chargeable",
    "waived": "Chargeable – FOC waived",
}

# key: (label, kind) — kind drives the cell format (core.excel.formatted_xlsx_response).
COLUMNS = {
    "job_no": ("Job No.", "text"),
    "inward_date": ("Inward Date", "date"),  # the day the entry was made (job age counts here)
    "received_date": ("Received Date", "date"),  # the day the box arrived, as typed
    "customer": ("Customer Name", "text"),
    "mobile": ("Mobile", "text"),
    "address": ("City / Address", "text"),
    "model": ("Fan Model", "text"),
    "issue": ("Reported Issue", "text"),
    "technician": ("Technician", "text"),
    "diagnosis": ("Diagnosis / Findings", "text"),
    "spares": ("Spares Used", "text"),
    "spares_cost": ("Spares Cost", "money"),
    "repair_cost": ("Repair Cost", "money"),
    "total_billed": ("Total Billed", "money"),
    "warranty": ("Warranty Status", "text"),
    "stage": ("Current Stage", "text"),
    "age": ("Age (Days)", "int"),
    "dispatch_date": ("Dispatch Date", "date"),
    "courier": ("Courier", "text"),
    "docket": ("Docket No.", "text"),
}

DATE_FIELDS = [
    ("inward", "Inward date (entry)"),
    ("received", "Received date"),
    ("completed", "Repair completed date"),
    ("dispatched", "Dispatch date"),
]


class ExportForm(forms.Form):
    date_field = forms.ChoiceField(
        choices=DATE_FIELDS, initial="inward", required=False, label="Date is the"
    )
    date_from = forms.DateField(required=False, label="From", widget=forms.DateInput())
    date_to = forms.DateField(required=False, label="To", widget=forms.DateInput())
    stages = forms.MultipleChoiceField(
        choices=[(k, v[0]) for k, v in STAGES.items()],
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Stage",
    )
    billing = forms.MultipleChoiceField(
        choices=list(BILLING.items()),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Billing & warranty",
    )
    min_age = forms.IntegerField(required=False, min_value=0, label="Older than (days)")
    technician = forms.ModelChoiceField(
        queryset=User.objects.none(), required=False, empty_label="Any technician"
    )
    model = forms.CharField(required=False, label="Fan model contains")
    sender = forms.CharField(required=False, label="Customer / dealer contains")
    city = forms.CharField(required=False, label="City contains")
    columns = forms.MultipleChoiceField(
        choices=[(k, v[0]) for k, v in COLUMNS.items()],
        initial=list(COLUMNS),
        required=False,  # none ticked = every column
        widget=forms.CheckboxSelectMultiple,
        label="Columns",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["technician"].queryset = User.objects.filter(
            granting("workshop.repair", "groups__role__features") | Q(assigned_jobs__isnull=False)
        ).distinct()
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxSelectMultiple):
                field.widget.attrs["class"] = CHECK
            else:
                field.widget.attrs.setdefault("class", INPUT)
        self.fields["min_age"].widget.attrs.update({"placeholder": "e.g. 10", "list": "ages"})

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_from"] > data["date_to"]:
            self.add_error("date_to", "The end date is before the start date.")
        return data


def export_jobs(data):
    """The jobs matching the form's filters, with what the columns need loaded."""
    jobs = (
        JobUnit.objects.select_related("product", "inward__sender", "assigned_technician")
        .prefetch_related(
            "diagnoses",
            "payments",
            "estimates",
            Prefetch(
                "receipts",
                queryset=SpareReceipt.objects.exclude(status=ReceiptStatus.CANCELLED)
                .order_by("id")
                .prefetch_related("lines__spare"),
            ),
            Prefetch(
                "dispatch_lines",
                queryset=DispatchLine.objects.filter(dispatch__is_cancelled=False).select_related(
                    "dispatch__courier"
                ),
            ),
        )
        .order_by("-job_no", "-id")
    )
    field = {
        "inward": "inward__created_at__date",
        "received": "inward__received_date",
        "completed": "repair_completed_at__date",
        "dispatched": "dispatched_date",
    }[data.get("date_field") or "inward"]
    if data.get("date_from"):
        jobs = jobs.filter(**{f"{field}__gte": data["date_from"]})
    if data.get("date_to"):
        jobs = jobs.filter(**{f"{field}__lte": data["date_to"]})
    if data.get("stages"):
        q = Q()
        for key in data["stages"]:
            statuses = STAGES[key][1]
            q |= (
                Q(dispatched_date__isnull=False)
                if statuses is None
                else Q(current_status__in=statuses)
            )
        jobs = jobs.filter(q)
    if data.get("billing"):
        q = Q()
        for key in data["billing"]:
            q |= {
                "warranty": Q(warranty_status=Warranty.IN_WARRANTY) & ~Q(billing=Billing.PARTIAL),
                "partial": Q(warranty_status=Warranty.IN_WARRANTY, billing=Billing.PARTIAL),
                "chargeable": Q(warranty_status=Warranty.CHARGEABLE) & ~Q(billing=Billing.WAIVED),
                "waived": Q(warranty_status=Warranty.CHARGEABLE, billing=Billing.WAIVED),
            }[key]
        jobs = jobs.filter(q)
    if data.get("technician"):
        jobs = jobs.filter(assigned_technician=data["technician"])
    if data.get("model"):
        jobs = jobs.filter(product__name__icontains=data["model"].strip())
    if data.get("sender"):
        jobs = jobs.filter(inward__sender_name__icontains=data["sender"].strip())
    if data.get("city"):
        jobs = jobs.filter(inward__sender_city__icontains=data["city"].strip())
    jobs = list(jobs)
    if data.get("min_age") is not None:
        jobs = [j for j in jobs if j.age_days > data["min_age"]]
    return jobs


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.01"))


def _row(job, keys):
    inward = job.inward
    receipts = list(job.receipts.all())
    lines = [line for r in receipts for line in r.lines.all()]
    used = []
    for line in lines:
        qty = line.qty_consumed if line.qty_issued else line.qty_approved or line.qty_required
        if qty:
            used.append(f"{line.spare.spare_name} ×{qty.normalize():f}")
    diagnoses = sorted(job.diagnoses.all(), key=lambda d: (d.diagnosed_at, d.id))
    accepted = [e for e in job.estimates.all() if e.customer_response == EstimateResponse.APPROVED]
    dispatch = next((dl.dispatch for dl in job.dispatch_lines.all()), None)
    sender = inward.sender
    values = {
        "job_no": job.job_no,
        "inward_date": inward.inward_date,
        "received_date": inward.received_date,
        "customer": inward.sender_name,
        "mobile": inward.sender_mobile,
        "address": ", ".join(
            p for p in (sender.address if sender else "", inward.sender_city) if p
        ),
        "model": str(job.product),
        "issue": job.reported_issue if job.has_reported_issue else "",
        "technician": (
            job.assigned_technician.get_full_name() or job.assigned_technician.username
            if job.assigned_technician
            else ""
        ),
        "diagnosis": (
            f"{diagnoses[-1].get_outcome_display()} — {diagnoses[-1].fault_description}"
            if diagnoses
            else ""
        ),
        "spares": "; ".join(used),
        "spares_cost": _money(sum((r.chargeable_total for r in receipts), Decimal(0))),
        "repair_cost": _money(accepted[-1].labour_amount if accepted else 0),
        "total_billed": _money(sum((p.amount for p in job.payments.all()), Decimal(0))),
        "warranty": (
            job.get_billing_display()
            if job.billing in (Billing.PARTIAL, Billing.WAIVED)
            else job.get_warranty_status_display()
        ),
        "stage": job.get_current_status_display(),
        "age": job.age_days,
        "dispatch_date": job.dispatched_date,
        "courier": str(dispatch.courier) if dispatch and dispatch.courier else "",
        "docket": dispatch.docket_lr_no if dispatch else "",
    }
    return [values[k] for k in keys]


def build(data):
    """(columns [(label, kind)], rows) for the chosen columns, in the catalogue's order."""
    keys = [k for k in COLUMNS if k in (data.get("columns") or COLUMNS)]
    return [COLUMNS[k] for k in keys], [_row(job, keys) for job in export_jobs(data)]


def today():
    return timezone.localdate()


AGE_PRESETS = [5, 10, 15, 30]
DEFAULT_FROM_DAYS = 90


def default_from():
    return today() - datetime.timedelta(days=DEFAULT_FROM_DAYS)
