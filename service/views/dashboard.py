"""Dashboard: the one overview page (13 Oct 2026 — the separate Reports page was merged in).

Headline numbers with a comparison to the previous 30 days, open fans by workflow step (with
the oldest fan in each, aged from its inward date), technician load and output, received
vs dispatched for 8 weeks, recent activity, and — for managers — the detailed reports.
Coordinators work from the Desk; this page is for looking at the whole workshop.
"""

import datetime
import statistics

from django.db.models import Count, Min, Q
from django.shortcuts import render
from django.utils import timezone

from accounts import roles
from accounts.models import User
from accounts.permissions import feature_required
from accounts.roles import can
from reports.queries import REPORTS

from ..constants import FINAL_STATUSES, HoldReason, Status, Warranty
from ..models import JobUnit, StatusHistory
from ..stages import PIPELINE

OVERDUE_DAYS = 10  # an open fan older than this is "overdue" on the dashboard


def _turnaround_days(start, end):
    """Average days from inward to dispatch for fans dispatched after start, up to end (the
    same window as _dispatched_jobs, so a day is never counted in two periods)."""
    rows = (
        StatusHistory.objects.filter(
            to_status=Status.DISPATCHED, changed_at__date__gt=start, changed_at__date__lte=end
        )
        .values("job_unit")
        .annotate(first=Min("changed_at"), entered=Min("job_unit__inward__created_at"))
    )
    days = [
        (timezone.localtime(r["first"]).date() - timezone.localtime(r["entered"]).date()).days
        for r in rows
    ]
    return statistics.mean(days) if days else None


def _dispatched_jobs(start, end):
    """Distinct fans dispatched between start and end (a re-dispatch counts once)."""
    return (
        StatusHistory.objects.filter(
            to_status=Status.DISPATCHED, changed_at__date__gt=start, changed_at__date__lte=end
        )
        .values("job_unit")
        .distinct()
        .count()
    )


def _delta(current, previous, *, lower_is_better=False, suffix="", decimals=0):
    """('+3 vs prev. 30d', css class) comparing two numbers; None when not comparable."""
    if current is None or previous is None:
        return None
    change = current - previous
    if abs(change) < (0.05 if decimals else 0.5):
        return ("same as prev. 30d", "delta-flat")
    good = change < 0 if lower_is_better else change > 0
    sign = "+" if change > 0 else "−"
    return (
        f"{sign}{abs(change):.{decimals}f}{suffix} vs prev. 30d",
        "delta-up" if good else "delta-down",
    )


def _weeks(today):
    """Fans received and dispatched per week for the last 8 weeks (weeks start on Monday)."""
    start = today - datetime.timedelta(days=today.weekday() + 7 * 7)
    received = [0] * 8
    for d in (
        JobUnit.objects.exclude(current_status=Status.CANCELLED)
        .filter(inward__received_date__gte=start)
        .values_list("inward__received_date", flat=True)
    ):
        received[(d - start).days // 7] += 1
    dispatched = [0] * 8
    for when in StatusHistory.objects.filter(
        to_status=Status.DISPATCHED, changed_at__date__gte=start
    ).values_list("changed_at", flat=True):
        index = (timezone.localtime(when).date() - start).days // 7
        if 0 <= index < 8:
            dispatched[index] += 1
    weeks = [
        {
            "label": (start + datetime.timedelta(weeks=i)).strftime("%d %b"),
            "received": received[i],
            "dispatched": dispatched[i],
        }
        for i in range(8)
    ]
    return weeks, max([max(w["received"], w["dispatched"]) for w in weeks] + [1])


def _technicians(d30):
    """Per technician: open fans they picked up, and repairs they finished in 30 days."""
    open_by = dict(
        JobUnit.objects.exclude(current_status__in=FINAL_STATUSES)
        .exclude(assigned_technician=None)
        .values_list("assigned_technician")
        .annotate(n=Count("pk"))
    )
    done_by = dict(
        # Repairs only: a no-fault fan reaches "Repair completed" straight from diagnosis.
        StatusHistory.objects.filter(to_status=Status.REPAIR_COMPLETED, changed_at__date__gt=d30)
        .exclude(from_status=Status.UNDER_DIAGNOSIS)
        .values_list("changed_by")
        .annotate(n=Count("job_unit", distinct=True))
    )
    admins = Q(is_superuser=True) | Q(groups__name=roles.ADMIN)
    people = User.objects.filter(
        # Technicians: anyone whose role can complete repairs (custom roles too) or who repaired
        # fans here lately. Admins hold every feature, so they only show while a job in the
        # workshop is open under their name (15 Oct 2026).
        (roles.granting("workshop.repair", "groups__role__features") | Q(pk__in=list(done_by)))
        & ~Q(pk__in=User.objects.filter(admins).values("pk"))
        | Q(pk__in=list(open_by)),
        is_active=True,
    ).distinct()
    rows = [
        {
            "name": u.get_full_name() or u.username,
            "open": open_by.get(u.pk, 0),
            "repaired": done_by.get(u.pk, 0),
        }
        for u in people
    ]
    rows.sort(key=lambda r: (-r["open"], -r["repaired"], r["name"].lower()))
    top = max([max(r["open"], r["repaired"]) for r in rows] + [1])
    return rows, top


@feature_required("reports.view")
def dashboard(request):
    today = timezone.localdate()
    d30 = today - datetime.timedelta(days=30)
    d60 = today - datetime.timedelta(days=60)
    jobs = JobUnit.objects.exclude(current_status=Status.CANCELLED)
    open_jobs = JobUnit.objects.exclude(current_status__in=FINAL_STATUSES)

    # --- headline numbers ------------------------------------------------------------------
    m = jobs.aggregate(
        active=Count("pk", filter=~Q(current_status__in=FINAL_STATUSES)),
        today=Count("pk", filter=Q(inward__received_date=today)),
        on_hold=Count("pk", filter=Q(current_status=Status.ON_HOLD)),
        payment_holds=Count(
            "pk", filter=Q(current_status=Status.ON_HOLD, hold_reason=HoldReason.PAYMENT)
        ),
        stock_holds=Count(
            "pk", filter=Q(current_status=Status.ON_HOLD, hold_reason=HoldReason.SPARE)
        ),
        recv_30=Count("pk", filter=Q(inward__received_date__gt=d30)),
        recv_prev=Count(
            "pk", filter=Q(inward__received_date__gt=d60, inward__received_date__lte=d30)
        ),
        warranty_30=Count(
            "pk", filter=Q(inward__received_date__gt=d30, warranty_status=Warranty.IN_WARRANTY)
        ),
    )
    # Open fans as (status, inward date): the pipeline below and the "older than" count.
    # Age = days since the inward entry, like everywhere else (15 Oct 2026).
    open_rows = [
        (status, timezone.localtime(entered).date())
        for status, entered in open_jobs.values_list("current_status", "inward__created_at")
    ]
    overdue = sum(1 for _status, entered in open_rows if (today - entered).days > OVERDUE_DAYS)
    sent_30, sent_prev = _dispatched_jobs(d30, today), _dispatched_jobs(d60, d30)
    tat_now, tat_prev = _turnaround_days(d30, today), _turnaround_days(d60, d30)
    is_manager = can(request.user, "reports.export")  # the detailed reports
    metrics = [
        {
            "label": "Open fans",
            "value": m["active"],
            "delta": (f"+{m['today']} received today", "delta-up") if m["today"] else None,
            "url": "/desk/",
        },
        {
            "label": "On hold",
            "value": m["on_hold"],
            "tone": "text-rose-600" if m["on_hold"] else "",
            "delta": (f"{m['payment_holds']} payment · {m['stock_holds']} stock", "delta-flat")
            if m["on_hold"]
            else None,
            "url": "/desk/?step=hold",
        },
        {
            "label": f"Older than {OVERDUE_DAYS} days",
            "value": overdue,
            "tone": "text-amber-600" if overdue else "",
            "url": "/reports/pending/" if is_manager else "/desk/?sort=age",
        },
        {
            "label": "Received · 30d",
            "value": m["recv_30"],
            "delta": _delta(m["recv_30"], m["recv_prev"]),
        },
        {
            "label": "Dispatched · 30d",
            "value": sent_30,
            "delta": _delta(sent_30, sent_prev),
            "url": "/dispatch/",
        },
        {
            "label": "Avg turnaround · 30d",
            "value": f"{tat_now:.1f}" if tat_now is not None else "—",
            "unit": "d" if tat_now is not None else "",
            "delta": _delta(tat_now, tat_prev, lower_is_better=True, suffix="d", decimals=1),
            "url": "/reports/turnaround/" if is_manager else None,
        },
    ]

    # --- open fans by workflow step, with the oldest in each --------------------------------
    pipeline = []
    for key, (label, statuses, tone) in PIPELINE.items():
        ages = [(today - entered).days for status, entered in open_rows if status in statuses]
        pipeline.append(
            {
                "key": key,
                "label": label,
                "tone": tone,
                "count": len(ages),
                "oldest": max(ages, default=None),
            }
        )
    pipeline_max = max([p["count"] for p in pipeline] + [1])

    weeks, week_max = _weeks(today)
    technicians, tech_max = _technicians(d30)
    chargeable_pct = (
        round((m["recv_30"] - m["warranty_30"]) * 100 / m["recv_30"]) if m["recv_30"] else None
    )
    activity = StatusHistory.objects.select_related("changed_by", "job_unit__product").order_by(
        "-changed_at", "-id"
    )[:8]

    return render(
        request,
        "service/dashboard.html",
        {
            "metrics": metrics,
            "pipeline": pipeline,
            "pipeline_max": pipeline_max,
            "open_total": m["active"],
            "weeks": weeks,
            "week_max": week_max,
            "technicians": technicians,
            "tech_max": tech_max,
            "mix": {
                "received": m["recv_30"],
                "chargeable_pct": chargeable_pct,
                "warranty": m["warranty_30"],
                "chargeable": m["recv_30"] - m["warranty_30"],
            },
            "activity": activity,
            # The detailed reports are manager pages.
            "reports": REPORTS if is_manager else {},
        },
    )
