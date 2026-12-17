"""Job-list filtering and sorting shared by the desk table, its Excel export and the reports."""

import datetime

from django.db.models import Case, Exists, IntegerField, OuterRef, Q, Value, When
from django.utils import timezone

from .constants import FINAL_STATUSES, PROGRESS_STEPS, STATUS_STEP, ReceiptStatus, Status
from .models import JobUnit, SpareReceipt
from .stages import PIPELINE, STAGES


def filter_jobs(queryset, data):
    """Apply JobFilterForm.cleaned_data to a JobUnit queryset."""
    q = (data.get("q") or "").strip().lstrip("#").strip()
    if q:
        queryset = queryset.filter(
            Q(job_no__icontains=q)
            | Q(inward__inward_no__icontains=q)
            | Q(inward__sender_mobile__icontains=q)
            | Q(inward__sender_name__icontains=q)
            | Q(product__name__icontains=q)
        )
    status = data.get("status")
    stage = data.get("stage")
    step = data.get("step")
    if step:
        queryset = queryset.filter(current_status__in=PIPELINE[step][1])
    elif stage:
        queryset = queryset.filter(STAGES[stage][1])
    elif status == "all":
        pass
    elif status == "completed":
        # Repair finished — whatever happened next (packing, dispatch, closed).
        queryset = queryset.filter(repair_completed_at__isnull=False)
    elif status == "dispatched":
        # Left on a dispatch, closed or not (a cancelled dispatch clears the date).
        queryset = queryset.filter(dispatched_date__isnull=False)
    elif not q:
        queryset = queryset.exclude(current_status__in=FINAL_STATUSES)
    if data.get("warranty"):
        queryset = queryset.filter(warranty_status=data["warranty"])
    if data.get("sender_type"):
        queryset = queryset.filter(inward__sender_type=data["sender_type"])
    if data.get("priority"):
        queryset = queryset.filter(priority=data["priority"])
    if data.get("date_from"):
        queryset = queryset.filter(inward__received_date__gte=data["date_from"])
    if data.get("date_to"):
        queryset = queryset.filter(inward__received_date__lte=data["date_to"])
    if data.get("ageing"):
        # Age counts from the inward (entry) date, as the Age column does (15 Oct 2026) — not
        # the typed received date, which the two filters above use.
        low, high = data["ageing"].split("-")
        today = timezone.localdate()
        queryset = queryset.filter(
            inward__created_at__date__lte=today - datetime.timedelta(days=int(low))
        )
        if high:
            queryset = queryset.filter(
                inward__created_at__date__gte=today - datetime.timedelta(days=int(high))
            )
    return queryset


# Numbered receipts still live: a job with one has a requisition slip to download.
SLIPS = SpareReceipt.objects.exclude(status=ReceiptStatus.CANCELLED).exclude(receipt_no=None)


def job_list_queryset(user):
    return (
        JobUnit.objects.visible_to(user)
        .with_list_related()
        # Replacement rows link their requisition slip (computed in the same query).
        .annotate(has_slip=Exists(SLIPS.filter(job_unit=OuterRef("pk"))))
        .order_by("inward__received_date", "id")
    )


# Desk table columns: (key, heading). Each heading sorts the table; see sort_jobs.
JOB_COLUMNS = [
    ("job", "Job"),
    ("model", "Model"),
    ("sender", "Sender"),
    ("status", "Status"),
    ("warranty", "Warranty"),
    ("progress", "Progress"),
    ("age", "Age"),
]
# Newest job number first (#00019, #00018, …): a fixed order that never reshuffles when a job
# changes stage. Other orders only when a column heading is clicked.
DEFAULT_SORT = "-job"


def _progress_expr():
    """The progress % as SQL, matching JobUnit.progress (a held job keeps its step)."""

    def pct(field):
        return Case(
            *[
                When(**{field: status}, then=Value(PROGRESS_STEPS[step][0]))
                for status, step in STATUS_STEP.items()
            ],
            default=Value(-1),  # cancelled: no progress, sorts below 0 %
            output_field=IntegerField(),
        )

    return Case(
        When(current_status=Status.ON_HOLD, then=pct("held_from_status")),
        default=pct("current_status"),
        output_field=IntegerField(),
    )


def _status_label_expr():
    """Status shown as its label, so Status sorts A–Z the way it reads."""
    labels = sorted(Status.choices, key=lambda choice: str(choice[1]).lower())
    return Case(
        *[When(current_status=value, then=Value(rank)) for rank, (value, _l) in enumerate(labels)],
        output_field=IntegerField(),
    )


def sort_jobs(queryset, sort):
    """Order the job table by a column key ("model", "-age", ...). Returns (queryset, sort),
    falling back to DEFAULT_SORT for an unknown key."""
    key = (sort or "").lstrip("-")
    if key not in dict(JOB_COLUMNS):
        sort, key = DEFAULT_SORT, DEFAULT_SORT.lstrip("-")
    fields = {
        "job": ["job_no"],
        "model": ["product__name"],
        "sender": ["inward__sender_name"],
        "status": ["status_rank"],
        "warranty": ["warranty_status"],
        "progress": ["progress_pct"],
        "age": ["inward__created_at"],  # age counts from the inward (entry) date
    }[key]
    if key == "status":
        queryset = queryset.annotate(status_rank=_status_label_expr())
    elif key == "progress":
        queryset = queryset.annotate(progress_pct=_progress_expr())
    prefix = "-" if sort.startswith("-") else ""
    # Urgent jobs pinned on top whatever the sort; ties fall back to the job's id in the same
    # direction, so paging is stable.
    return queryset.urgent_first(*[prefix + f for f in fields], prefix + "id"), sort
