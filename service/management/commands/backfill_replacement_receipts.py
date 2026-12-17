"""Give older replacement requests the replacement receipt (and so the requisition slip) that
requests get since 16–19 Oct 2026.

    python manage.py backfill_replacement_receipts            # does it
    python manage.py backfill_replacement_receipts --dry-run  # only lists what it would do

A replacement request without a live replacement receipt gets one, with the status its job
has reached: raised (awaiting the desk), approved (at the store, or held for stock) or issued
(handed out: an issue is recorded too, already confirmed). Parts come from the part names
saved on the job ("remote 2.2f, Capacitor ×2"), matched to the spare parts list or added to
it. A whole fan has no part lines. Requests returned as they are, or cancelled, are left
alone. Running it again does nothing more.
"""

import re
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Exists, OuterRef

from core.numbering import next_number
from masters import catalog
from masters.models import SpareSource
from service.constants import ReceiptKind, ReceiptStatus, ReplacementItem, Status
from service.models import JobUnit, SpareIssue, SpareReceipt, SpareReceiptLine, StatusHistory

ASKED = (Status.REPLACEMENT_PENDING, Status.REPLACEMENT_REQUESTED)
SKIP = (Status.RETURNED_UNREPAIRED, Status.CANCELLED)
QTY = re.compile(r"^(.*?)\s*×\s*(\d+(?:\.\d+)?)$")


def _parts(text):
    """ "remote 2.2f, Capacitor ×2" → [("remote 2.2f", 1), ("Capacitor", 2)]."""
    parts = []
    for piece in (text or "").split(","):
        piece = " ".join(piece.split())
        if not piece:
            continue
        match = QTY.match(piece)
        parts.append((match[1], Decimal(match[2])) if match else (piece, Decimal(1)))
    return parts


class Command(BaseCommand):
    help = "Create the missing replacement receipts (requisition slips) for older replacements."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List them; change nothing.")

    def handle(self, *args, dry_run=False, **options):
        asked = StatusHistory.objects.filter(to_status__in=ASKED).values("job_unit")
        live = SpareReceipt.objects.filter(
            job_unit=OuterRef("pk"),
            kind=ReceiptKind.REPLACEMENT,
            status__in=[ReceiptStatus.RAISED, ReceiptStatus.APPROVED, ReceiptStatus.ISSUED],
        )
        jobs = (
            JobUnit.objects.filter(pk__in=asked)
            .exclude(current_status__in=SKIP)
            .exclude(Exists(live))
            .select_related("product", "replacement_product")
            .order_by("id")
        )
        made = 0
        for job in jobs:
            history = list(job.status_history.select_related("changed_by").order_by("id"))
            # The technician's request: "awaiting desk approval" (since 15 Oct 2026); before
            # the desk approved replacements it went straight to "requested".
            pending = [h for h in history if h.to_status == Status.REPLACEMENT_PENDING]
            requested = [h for h in history if h.to_status == Status.REPLACEMENT_REQUESTED]
            request = pending[-1] if pending else (requested[0] if requested else None)
            # The desk's approval: "requested" after that request (none for the older flow).
            approved = next((h for h in reversed(requested) if pending and h.id > request.id), None)
            if not pending and requested:
                approved = requested[0]  # the older flow: no desk step — approved as asked
            issued = next(
                (h for h in reversed(history) if h.to_status == Status.REPLACEMENT_ISSUED), None
            )
            if job.replacement_issued_at or issued:
                status = ReceiptStatus.ISSUED
            elif approved and job.current_status != Status.REPLACEMENT_PENDING:
                status = ReceiptStatus.APPROVED
            else:
                status = ReceiptStatus.RAISED
            parts = _parts(job.replacement_part_name) if job.replaces_part else []
            what = ", ".join(n for n, _q in parts) or "entire fan"
            self.stdout.write(f"{job.job_no}: {what} — {status}")
            if dry_run:
                continue
            self._make(job, request, approved, issued, status, parts)
            made += 1
        verb = "would get" if dry_run else "got"
        self.stdout.write(self.style.SUCCESS(f"{jobs.count() if dry_run else made} {verb} one."))

    @transaction.atomic
    def _make(self, job, request, approved, issued, status, parts):
        technician = (request.changed_by if request else None) or job.assigned_technician
        if technician is None:  # can't name who asked: the job's creator stands in
            technician = job.created_by
        raised_at = request.changed_at if request else job.status_changed_at
        receipt = SpareReceipt(
            job_unit=job,
            kind=ReceiptKind.REPLACEMENT,
            receipt_no=next_number("receipt", raised_at.date()),
            listed_by_technician=technician,
            raised_by=technician,
            raised_at=raised_at,
            status=status,
            remarks=job.replacement_remarks or "Added later for the requisition slip",
        )
        if status in (ReceiptStatus.APPROVED, ReceiptStatus.ISSUED) and approved:
            receipt.approved_at = approved.changed_at
            if approved is not request:  # the older flow had no desk approval to name
                receipt.approved_by = approved.changed_by
        receipt.stamp(technician)
        receipt.save()
        for name, qty in parts:
            spare = catalog.learn(
                name, technician, source=SpareSource.DIAGNOSIS, learned_from=job.job_no
            )
            line = SpareReceiptLine(
                receipt=receipt,
                spare=spare,
                qty_required=qty,
                qty_approved=qty,
                qty_issued=qty if status == ReceiptStatus.ISSUED else 0,
                unit_rate=spare.standard_rate,
                remarks="Replacement",
            )
            line.stamp(technician)
            line.save()
        if status == ReceiptStatus.ISSUED:
            when = job.replacement_issued_at or (issued.changed_at if issued else raised_at)
            by = (issued.changed_by if issued else None) or technician
            issue = SpareIssue(
                issue_no=next_number("issue", when.date()),
                receipt=receipt,
                issued_by=by,
                issued_at=when,
                acknowledged_at=when,
            )
            issue.stamp(by)
            issue.save()
        if not job.replacement_item_type:  # requests from before the part / fan choice
            JobUnit.objects.filter(pk=job.pk).update(replacement_item_type=ReplacementItem.FULL_FAN)
