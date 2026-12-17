"""Ops board (/ops/): every open fan as an ATC-style flight strip, in four bays as columns,
left to right — Inwarded → In workshop → In store → Ready for dispatch.

Dragging a strip to another bay never sets a status: like the Workshop board, it opens the
real next step for this user's role (diagnose, approve spares, issue parts, complete repair,
return unrepaired), so every workflow rule and form still applies.
"""

import json

from django.db.models import Prefetch
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import feature_required
from accounts.roles import can

from ..constants import ReceiptStatus, Status
from ..models import DispatchLine, JobUnit, SpareReceipt
from ..queue import queue_for

# Bays in flow order, left to right: key, name, statuses (a held fan sits in the bay it was
# held from).
BAYS = [
    ("inward", "Inwarded", [Status.RECEIVED, Status.PENDING_INSPECTION]),
    (
        "workshop",
        "In workshop",
        [
            Status.UNDER_DIAGNOSIS,
            Status.DIAGNOSED,
            Status.SPARES_REQUESTED,
            Status.AWAITING_ESTIMATE_APPROVAL,
            Status.AWAITING_PAYMENT,
            Status.PAYMENT_RECEIVED,
            Status.SPARES_ISSUED,
            Status.UNDER_REPAIR,
            Status.BEYOND_REPAIR,
            Status.REPLACEMENT_PENDING,
        ],
    ),
    # 15 Oct 2026: the store also hands out replacements and packs repaired fans.
    (
        "store",
        "In store",
        [
            Status.RECEIPT_APPROVED,
            Status.REPLACEMENT_REQUESTED,
            Status.REPAIR_COMPLETED,
            Status.REPLACEMENT_ISSUED,
        ],
    ),
    # Packed fans wait here for the desk's review, then for logistics.
    (
        "ready",
        "Ready for dispatch",
        [Status.PACKED, Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED],
    ),
]
BAY_OF = {status: key for key, _name, statuses in BAYS for status in statuses}

# The strip's "squawk": a short code for what the fan is waiting on, and its colour.
SQUAWK = {
    Status.RECEIVED: ("NEW", "slate"),
    Status.PENDING_INSPECTION: ("NEW", "slate"),
    Status.UNDER_DIAGNOSIS: ("DIAG", "sky"),
    Status.DIAGNOSED: ("DIAGNOSED", "sky"),
    Status.SPARES_REQUESTED: ("REQ SPARES", "amber"),
    Status.AWAITING_ESTIMATE_APPROVAL: ("EST SENT", "amber"),
    Status.AWAITING_PAYMENT: ("AWAIT PAY", "amber"),
    Status.PAYMENT_RECEIVED: ("PAID", "amber"),
    Status.RECEIPT_APPROVED: ("TO ISSUE", "purple"),
    Status.SPARES_ISSUED: ("PARTS OUT", "purple"),
    Status.UNDER_REPAIR: ("REPAIR", "sky"),
    Status.REPAIR_COMPLETED: ("TO PACK", "green"),
    Status.REPLACEMENT_PENDING: ("REPL APPR", "amber"),
    Status.REPLACEMENT_REQUESTED: ("REPLACE", "purple"),
    Status.REPLACEMENT_ISSUED: ("TO PACK", "green"),
    Status.PACKED: ("REVIEW", "green"),
    Status.BEYOND_REPAIR: ("BER", "orange"),
    Status.READY_FOR_DISPATCH: ("READY", "green"),
    Status.RETURNED_UNREPAIRED: ("RTN UNREP", "orange"),
}


def _moves(job, bay, user, receipt):
    """Drops this strip may make, keyed by target bay — only steps this user can take."""
    url = lambda name, *args: reverse(f"service:{name}", args=args or [job.pk])  # noqa: E731
    moves = {}
    s = job.current_status
    if s == Status.ON_HOLD or not can(user, "ops.update"):
        return moves
    if bay == "inward" and can(user, "workshop.diagnose"):
        moves["workshop"] = {"url": url("diagnose"), "mode": "modal"}
    elif bay == "workshop":
        if can(user, "desk.approve_spares") and s in (
            Status.SPARES_REQUESTED,
            Status.PAYMENT_RECEIVED,
        ):
            if receipt and receipt.status == ReceiptStatus.RAISED:
                moves["store"] = {"url": url("receipt"), "mode": "modal"}
        if can(user, "workshop.repair") and s == Status.UNDER_REPAIR:  # repaired -> store packing
            moves["store"] = {"url": url("complete"), "mode": "link"}
        if can(user, "desk.manage_jobs") and s == Status.BEYOND_REPAIR:
            moves["ready"] = {"url": url("return_unrepaired"), "mode": "modal"}
    elif bay == "store" and s in (Status.REPAIR_COMPLETED, Status.REPLACEMENT_ISSUED):
        if can(user, "store.pack"):  # checked and packed -> the desk reviews it
            moves["ready"] = {
                "url": url("packed"),
                "mode": "post",
                "confirm": f"Checked and packed — send {job.display_no} to the desk?",
            }
    elif bay == "store" and receipt and receipt.status == ReceiptStatus.APPROVED:
        pending = next((i for i in receipt.issues.all() if not i.acknowledged_at), None)
        if pending is None and can(user, "store.issue"):
            moves["workshop"] = {
                "url": url("issue", receipt.pk),
                "mode": "post",
                "confirm": f"Issue the parts for {job.display_no} ({receipt.receipt_no})?",
            }
        elif pending and can(user, "workshop.repair"):
            moves["workshop"] = {
                "url": url("acknowledge", pending.pk),
                "mode": "post",
                "confirm": f"Confirm you have the parts for {job.display_no} in hand?",
            }
    return moves


def _departures(queue):
    """Rows for the "Dispatches of the day" board in the header: fans dispatched today only
    (green — yesterday's drop off at midnight), fans ready to go out (amber; returning
    unrepaired in orange) and ready fans put on hold (red), latest first. date = when it
    left / became ready (dd/mm); gate (LOG/STG) = the courier it left with, or where it
    waits (PACKING / RET HOLD / HOLD-BAY)."""
    today = timezone.localdate()
    rows = []

    def when(moment):
        return timezone.localtime(moment).strftime("%d/%m")

    def gate(courier):
        """The courier logistics entered; hand delivery (or none) reads HAND DEL."""
        if courier is None or courier.name.lower().startswith("hand"):
            return "HAND DEL"
        return courier.name.upper()

    lines = queue.lock(
        DispatchLine.objects.filter(dispatch__is_cancelled=False, dispatch__dispatch_date=today),
        "job_unit__",
    ).select_related("job_unit__inward", "dispatch__courier")
    for line in lines:
        courier = line.dispatch.courier
        rows.append(
            {
                "at": line.dispatch.created_at,
                "time": when(line.dispatch.created_at),
                "job": line.job_unit,
                # LOG/STG: the courier it left with.
                "gate": gate(courier),
                "info": "DISPATCHED",
                "tone": "green",
            }
        )
    ready = [Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED]
    waiting = queue.lock(JobUnit.objects.filter(current_status__in=ready)).select_related("inward")
    held = queue.lock(
        JobUnit.objects.filter(current_status=Status.ON_HOLD, held_from_status__in=ready)
    ).select_related("inward")
    for job in [*waiting, *held]:
        # LOG/STG for fans not gone yet: where they wait — packing (ready), the returns
        # hold (going back unrepaired), or the hold bay.
        if job.current_status == Status.ON_HOLD:
            info, tone, stage = "HOLD", "red", "HOLD-BAY"
        elif job.current_status == Status.RETURNED_UNREPAIRED:
            info, tone, stage = "RTN UNREP", "orange", "RET HOLD"
        else:
            info, tone, stage = "READY", "amber", "PACKING"
        rows.append(
            {
                "at": job.status_changed_at,
                "time": when(job.status_changed_at),
                "job": job,
                "gate": stage,
                "info": info,
                "tone": tone,
            }
        )
    # Latest activity on top.
    return sorted(rows, key=lambda r: r["at"], reverse=True)


@feature_required("ops.view")
def board(request):
    statuses = [*BAY_OF, Status.ON_HOLD]
    queue = queue_for(request)  # coordinator queues (16 Oct 2026)
    jobs = (
        queue.lock(JobUnit.objects.visible_to(request.user))
        .filter(current_status__in=statuses)
        .with_list_related()
        .prefetch_related(
            Prefetch(
                "receipts",
                queryset=SpareReceipt.objects.exclude(status=ReceiptStatus.CANCELLED)
                .order_by("id")
                .prefetch_related("issues"),
            )
        )
        # Urgent strips pinned on top; then newest job number first, so strips never reshuffle
        # within a bay after an action.
        .urgent_first("-job_no", "-id")
    )
    departures = _departures(queue)
    bays = {key: {"key": key, "name": name, "strips": []} for key, name, _s in BAYS}
    technicians = {}
    for job in jobs:
        held = job.current_status == Status.ON_HOLD
        status = job.held_from_status if held else job.current_status
        bay = BAY_OF.get(status)
        if bay is None:
            continue
        receipts = list(job.receipts.all())
        receipt = receipts[-1] if receipts else None
        code, tone = ("HOLD", "rose") if held else SQUAWK.get(status, ("—", "slate"))
        tech = job.assigned_technician
        if tech:
            technicians[tech.pk] = tech.get_full_name() or tech.username
        bays[bay]["strips"].append(
            {
                "job": job,
                "squawk": code,
                "tone": tone,
                "tech_id": tech.pk if tech else "",
                "moves": json.dumps(_moves(job, bay, request.user, receipt)),
                "search": " ".join(
                    [
                        job.job_no,
                        job.inward.sender_name,
                        str(job.product),
                        job.inward.sender_mobile,
                    ]
                ).lower(),
            }
        )
    return render(
        request,
        "service/ops.html",
        {
            "bays": bays,
            "total": sum(len(b["strips"]) for b in bays.values()),
            "technicians": sorted(technicians.items(), key=lambda t: t[1].lower()),
            "models": sorted({str(s["job"].product) for b in bays.values() for s in b["strips"]}),
            "departures": departures,
            # Fill the 3-row board with blank rows when there are fewer departures.
            "departure_blanks": range(max(0, 3 - len(departures))),
        },
    )
