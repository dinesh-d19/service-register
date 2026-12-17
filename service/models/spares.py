from decimal import Decimal

from django.conf import settings
from django.db import models
from simple_history.models import HistoricalRecords

from core.models import AuditedModel
from masters.models import Spare

from ..constants import LineBilling, ReceiptKind, ReceiptStatus
from .job import JobUnit


class SpareReceipt(AuditedModel):
    """The technician's spares list (draft), raised and approved at the service desk,
    then issued by the store. receipt_no is assigned only when the desk raises it."""

    receipt_no = models.CharField(max_length=30, unique=True, null=True, blank=True)
    job_unit = models.ForeignKey(JobUnit, on_delete=models.PROTECT, related_name="receipts")
    listed_by_technician = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    raised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    raised_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=12, choices=ReceiptStatus, default=ReceiptStatus.DRAFT, db_index=True
    )
    remarks = models.TextField(blank=True)
    kind = models.CharField(max_length=12, choices=ReceiptKind, default=ReceiptKind.SPARES)
    # Store confirms it physically got back the unused parts the technician returned.
    return_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    return_confirmed_at = models.DateTimeField(null=True, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.receipt_no or f"Draft list for {self.job_unit}"

    @property
    def is_replacement(self):
        return self.kind == ReceiptKind.REPLACEMENT

    @property
    def fan_item(self):
        """A whole-fan replacement receipt has no part lines (19 Oct 2026): its one item is
        the fan — the model the store handed out, else the customer's model."""
        if not self.is_replacement or list(self.lines.all()):  # (uses prefetched lines)
            return ""
        job = self.job_unit
        return f"{job.replacement_product or job.product} — complete fan unit"

    @property
    def status_tone(self):
        return {
            ReceiptStatus.DRAFT: "slate",
            ReceiptStatus.RAISED: "violet",
            ReceiptStatus.APPROVED: "violet",
            ReceiptStatus.ISSUED: "indigo",
            ReceiptStatus.CANCELLED: "zinc",
        }[self.status]

    @property
    def latest_issue(self):
        return self.issues.order_by("-id").first()

    @property
    def chargeable_total(self):
        """What the customer pays for this receipt: the chargeable lines only."""
        return sum((line.charge for line in self.lines.all()), Decimal("0.00"))


class SpareReceiptLine(AuditedModel):
    receipt = models.ForeignKey(SpareReceipt, on_delete=models.PROTECT, related_name="lines")
    spare = models.ForeignKey(Spare, on_delete=models.PROTECT, related_name="+")
    qty_required = models.DecimalField(max_digits=8, decimal_places=2)
    qty_approved = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    qty_issued = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    qty_returned = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    unit_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    # Covered (FOC) or Chargeable at unit_rate, chosen per line when the desk approves.
    billing = models.CharField(max_length=12, choices=LineBilling, blank=True)
    remarks = models.CharField(max_length=255, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.spare} × {self.qty_required}"

    @property
    def qty_consumed(self):
        return self.qty_issued - self.qty_returned

    @property
    def charge(self):
        """What the customer pays for this line: unit rate × approved qty, or 0 if covered."""
        if self.billing != LineBilling.CHARGEABLE or not self.unit_rate:
            return Decimal("0.00")
        return (self.unit_rate * self.qty_approved).quantize(Decimal("0.01"))


class SpareIssue(AuditedModel):
    """Store hands parts over. Only counts as issued once the technician acknowledges."""

    issue_no = models.CharField(max_length=30, unique=True)
    receipt = models.ForeignKey(SpareReceipt, on_delete=models.PROTECT, related_name="issues")
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    issued_at = models.DateTimeField()
    received_by_technician = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.issue_no
