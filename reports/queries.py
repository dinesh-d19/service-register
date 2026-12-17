"""Report builders. Each returns a Report: columns + rows, plus optional summary tiles.

The same Report renders as an HTML table and as an Excel download, so every report is
exportable without extra code.
"""

import datetime
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Count, Min, OuterRef, Q, Subquery
from django.utils import timezone

from accounts.models import User
from accounts.roles import granting
from service.constants import FINAL_STATUSES, Outcome, Status, Warranty
from service.models import Diagnosis, JobUnit, SpareReceiptLine, StatusHistory


@dataclass
class Report:
    columns: list
    rows: list
    summary: list = field(default_factory=list)  # [(label, value)]
    numeric: set = field(default_factory=set)  # column indexes to right-align


AGE_BUCKETS = [(0, 3), (4, 7), (8, 15), (16, 30), (31, None)]


def _bucket_label(low, high):
    return f"{low}+ days" if high is None else f"{low}–{high} days"


def _dispatched_at():
    return Subquery(
        StatusHistory.objects.filter(job_unit=OuterRef("pk"), to_status=Status.DISPATCHED)
        .order_by("changed_at")
        .values("changed_at")[:1]
    )


def turnaround(date_from, date_to):
    jobs = (
        JobUnit.objects.annotate(dispatched_at=_dispatched_at())
        .filter(
            dispatched_at__date__gte=date_from,
            dispatched_at__date__lte=date_to,
        )
        .exclude(current_status=Status.CANCELLED)
        .select_related("product", "inward", "assigned_technician")
        .order_by("dispatched_at")
    )
    rows, days = [], []
    for j in jobs:
        d = (timezone.localtime(j.dispatched_at).date() - j.inward.inward_date).days
        days.append(d)
        rows.append(
            [
                j.job_no,
                j.product.name,
                j.get_warranty_status_display(),
                j.inward.inward_date,
                timezone.localtime(j.dispatched_at).date(),
                d,
                str(j.assigned_technician or "—"),
            ]
        )
    summary = [("Fans dispatched", len(days))]
    if days:
        summary += [
            ("Average days", f"{statistics.mean(days):.1f}"),
            ("Median days", f"{statistics.median(days):g}"),
            ("Within 7 days", f"{sum(1 for d in days if d <= 7) * 100 // len(days)}%"),
        ]
    return Report(
        ["Job no.", "Model", "Warranty", "Inward", "Dispatched", "Days", "Technician"],
        rows,
        summary,
        {5},
    )


def stage_ageing(date_from=None, date_to=None):
    """Open jobs by current status × days spent in that status."""
    now = timezone.now()
    matrix = defaultdict(Counter)
    for status, changed_at in JobUnit.objects.open().values_list(
        "current_status", "status_changed_at"
    ):
        age = (now - changed_at).days
        for low, high in AGE_BUCKETS:
            if age >= low and (high is None or age <= high):
                matrix[status][(low, high)] += 1
    rows = []
    for status in Status:
        if status in matrix:
            counts = [matrix[status][b] for b in AGE_BUCKETS]
            rows.append([status.label] + counts + [sum(counts)])
    totals = [sum(r[i] for r in rows) for i in range(1, len(AGE_BUCKETS) + 2)]
    if rows:
        rows.append(["Total"] + totals)
    return Report(
        ["Status"] + [_bucket_label(*b) for b in AGE_BUCKETS] + ["Total"],
        rows,
        [
            ("Open jobs", totals[-1] if rows else 0),
            ("Stuck over 15 days", (totals[-2] + totals[-3]) if rows else 0),
        ],
        set(range(1, len(AGE_BUCKETS) + 2)),
    )


def pending_register(date_from=None, date_to=None):
    jobs = (
        JobUnit.objects.open()
        .select_related("product", "inward", "assigned_technician")
        .order_by("inward__created_at", "id")
    )
    now = timezone.now()
    rows = [
        [
            j.job_no,
            j.inward.inward_date,
            j.age_days,
            j.inward.sender_name,
            j.inward.sender_mobile,
            j.product.name,
            j.get_warranty_status_display(),
            j.get_current_status_display(),
            (now - j.status_changed_at).days,
            str(j.assigned_technician or "—"),
            j.get_hold_reason_display() if j.hold_reason else "",
        ]
        for j in jobs
    ]
    return Report(
        [
            "Job no.",
            "Inward",
            "Age",
            "Sender",
            "Mobile",
            "Model",
            "Warranty",
            "Status",
            "Days in status",
            "Technician",
            "Hold",
        ],
        rows,
        [("Pending fans", len(rows)), ("Older than 10 days", sum(1 for r in rows if r[2] > 10))],
        {2, 8},
    )


def hold_list(date_from=None, date_to=None):
    jobs = (
        JobUnit.objects.filter(current_status=Status.ON_HOLD)
        .select_related("product", "inward", "assigned_technician")
        .order_by("held_at")
    )
    rows = [
        [
            j.job_no,
            j.product.name,
            j.inward.sender_name,
            j.get_hold_reason_display(),
            j.hold_remarks,
            Status(j.held_from_status).label,
            timezone.localtime(j.held_at).date(),
            j.hold_age_days,
            str(j.assigned_technician or "—"),
        ]
        for j in jobs
    ]
    reasons = Counter(r[3] for r in rows)
    return Report(
        [
            "Job no.",
            "Model",
            "Sender",
            "Reason",
            "Details",
            "Held at step",
            "Held since",
            "Days on hold",
            "Technician",
        ],
        rows,
        [("On hold", len(rows))] + list(reasons.most_common(2)),
        {7},
    )


def spares_consumption(date_from, date_to):
    lines = (
        SpareReceiptLine.objects.filter(
            receipt__issues__acknowledged_at__date__gte=date_from,
            receipt__issues__acknowledged_at__date__lte=date_to,
        )
        .select_related("spare", "receipt")
        .distinct()
    )
    totals = defaultdict(lambda: [Decimal(0), Decimal(0), Decimal(0), set()])
    for line in lines:
        t = totals[line.spare]
        t[0] += line.qty_issued
        t[1] += line.qty_returned
        t[2] += (line.qty_issued - line.qty_returned) * (line.unit_rate or 0)
        t[3].add(line.receipt.job_unit_id)
    rows = sorted(
        (
            [
                s.spare_name,
                s.get_category_display(),
                issued,
                returned,
                issued - returned,
                len(jobs),
                value,
            ]
            for s, (issued, returned, value, jobs) in totals.items()
        ),
        key=lambda r: -r[4],
    )
    return Report(
        ["Spare", "Category", "Issued", "Returned", "Consumed", "Jobs", "Value (₹)"],
        rows,
        [
            ("Parts consumed", sum(r[4] for r in rows)),
            ("Value consumed", sum((r[6] for r in rows), Decimal(0))),
        ],
        {2, 3, 4, 5, 6},
    )


def faults_by_model(date_from, date_to):
    """Diagnosis results per fan model (repairable with / without spares, beyond repair, no
    fault) — fault categories were retired on 2026-10-14."""
    diagnoses = Diagnosis.objects.filter(
        diagnosed_at__date__gte=date_from, diagnosed_at__date__lte=date_to
    ).values_list("job_unit__product__name", "outcome")
    labels = dict(Outcome.choices)
    pivot = defaultdict(Counter)
    results = Counter()
    for model, outcome in diagnoses:
        result = labels.get(outcome, outcome)
        pivot[model][result] += 1
        results[result] += 1
    names = [r for r, _ in results.most_common()]
    rows = sorted(
        ([m] + [pivot[m][r] for r in names] + [sum(pivot[m].values())] for m in pivot),
        key=lambda r: -r[-1],
    )
    top = results.most_common(1)
    return Report(
        ["Model"] + names + ["Total"],
        rows,
        [("Diagnoses", sum(results.values()))]
        + ([("Most common result", top[0][0])] if top else []),
        set(range(1, len(names) + 2)),
    )


def repeat_repairs(date_from, date_to, window_days=180):
    """Fans that came back: same sender mobile + same model within `window_days`."""
    jobs = list(
        JobUnit.objects.exclude(current_status=Status.CANCELLED)
        .select_related("product", "inward")
        .prefetch_related("diagnoses")
        .order_by("inward__received_date", "id")
    )
    last_seen = {}
    rows = []
    for j in jobs:
        key = (j.inward.sender_mobile, j.product_id)
        prev = last_seen.get(key)
        received = j.inward.received_date
        if prev and date_from <= received <= date_to:
            gap = (received - prev.inward.received_date).days
            if 0 < gap <= window_days or (gap == 0 and prev.inward_id != j.inward_id):
                diag = next(iter(prev.diagnoses.all()), None)
                rows.append(
                    [
                        j.job_no,
                        j.product.name,
                        j.inward.sender_name,
                        j.inward.sender_mobile,
                        prev.job_no,
                        prev.inward.received_date,
                        gap,
                        diag.fault_description[:60] if diag else "—",
                    ]
                )
        last_seen[key] = j
    return Report(
        [
            "Job no.",
            "Model",
            "Sender",
            "Mobile",
            "Previous job",
            "Previous inward",
            "Days apart",
            "Previous fault",
        ],
        rows,
        [("Repeat repairs", len(rows)), ("Window", f"{window_days} days")],
        {6},
    )


def warranty_mix(date_from, date_to):
    jobs = (
        JobUnit.objects.filter(
            inward__received_date__gte=date_from, inward__received_date__lte=date_to
        )
        .exclude(current_status=Status.CANCELLED)
        .values_list("inward__received_date", "warranty_status")
    )
    months = defaultdict(Counter)
    for received, warranty in jobs:
        months[received.strftime("%Y-%m")][warranty] += 1
    rows = []
    for month in sorted(months):
        c = months[month]
        total = c[Warranty.IN_WARRANTY] + c[Warranty.CHARGEABLE]
        label = datetime.date.fromisoformat(month + "-01").strftime("%b %Y")
        rows.append(
            [
                label,
                c[Warranty.IN_WARRANTY],
                c[Warranty.CHARGEABLE],
                total,
                f"{c[Warranty.CHARGEABLE] * 100 // total}%" if total else "—",
            ]
        )
    all_in = sum(r[1] for r in rows)
    all_ch = sum(r[2] for r in rows)
    total = all_in + all_ch
    return Report(
        ["Month", "In warranty", "Chargeable", "Total", "Chargeable %"],
        rows,
        [
            ("Fans received", total),
            ("In warranty", f"{all_in * 100 // total}%" if total else "—"),
            ("Chargeable", f"{all_ch * 100 // total}%" if total else "—"),
        ],
        {1, 2, 3, 4},
    )


def technician_output(date_from, date_to):
    """Per technician, in a fixed number of queries (not a handful per person). Technicians are
    anyone whose role can complete repairs — custom roles too — plus anyone with work here."""
    diag = {
        r["technician"]: r
        for r in Diagnosis.objects.filter(
            diagnosed_at__date__gte=date_from, diagnosed_at__date__lte=date_to
        )
        .values("technician")
        .annotate(
            n=Count("id"),
            # Unrepairable either way: returned as it is, or replaced from the store.
            beyond=Count("id", filter=Q(outcome__in=[Outcome.BEYOND_REPAIR, Outcome.REPLACEMENT])),
            no_fault=Count("id", filter=Q(outcome=Outcome.NO_FAULT)),
        )
    }
    repaired, repair_days = Counter(), defaultdict(list)
    for tech, done_at, started in (
        JobUnit.objects.filter(
            assigned_technician__isnull=False,
            repair_completed_at__date__gte=date_from,
            repair_completed_at__date__lte=date_to,
        )
        .annotate(started=Min("diagnoses__diagnosed_at"))
        .values_list("assigned_technician", "repair_completed_at", "started")
    ):
        repaired[tech] += 1
        if started:
            repair_days[tech].append((done_at - started).total_seconds() / 86400)
    open_now = {
        r["assigned_technician"]: r
        for r in JobUnit.objects.exclude(current_status__in=FINAL_STATUSES)
        .exclude(assigned_technician=None)
        .values("assigned_technician")
        .annotate(n=Count("id"), hold=Count("id", filter=Q(current_status=Status.ON_HOLD)))
    }
    people = (
        User.objects.filter(
            granting("workshop.repair", "groups__role__features") & Q(is_active=True)
            | Q(pk__in=[*diag, *repaired, *open_now])
        )
        .distinct()
        .order_by("first_name", "username")
    )
    rows = []
    for tech in people:
        d, o, days = diag.get(tech.pk, {}), open_now.get(tech.pk, {}), repair_days[tech.pk]
        rows.append(
            [
                str(tech),
                d.get("n", 0),
                repaired[tech.pk],
                d.get("beyond", 0),
                d.get("no_fault", 0),
                f"{statistics.mean(days):.1f}" if days else "—",
                o.get("n", 0),
                o.get("hold", 0),
            ]
        )
    return Report(
        [
            "Technician",
            "Diagnosed",
            "Repaired",
            "Beyond repair",
            "No fault",
            "Avg days diag→done",
            "Open now",
            "On hold now",
        ],
        rows,
        [("Repairs completed", sum(r[2] for r in rows)), ("Diagnoses", sum(r[1] for r in rows))],
        {1, 2, 3, 4, 5, 6, 7},
    )


# slug: (title, description, builder, uses the date range)
REPORTS = {
    "pending": (
        "Pending register",
        "Every open fan with its age, stage and hold.",
        pending_register,
        False,
    ),
    "holds": (
        "Hold list",
        "Fans on hold, why, since when, and where they resume.",
        hold_list,
        False,
    ),
    "ageing": (
        "Stage ageing",
        "Open fans by status and how long they've sat in it.",
        stage_ageing,
        False,
    ),
    "turnaround": ("Turnaround time", "Days from inward to dispatch.", turnaround, True),
    "spares": (
        "Spares consumption",
        "Parts issued, returned and consumed.",
        spares_consumption,
        True,
    ),
    "faults": (
        "Diagnosis results by model",
        "Repairable, beyond repair or no fault — per fan model.",
        faults_by_model,
        True,
    ),
    "repeats": (
        "Repeat repairs",
        "Same customer, same model, back within 180 days.",
        repeat_repairs,
        True,
    ),
    "warranty": ("Warranty mix", "In-warranty vs chargeable fans per month.", warranty_mix, True),
    "technicians": (
        "Technician output",
        "Diagnoses, repairs and workload per technician.",
        technician_output,
        True,
    ),
}
