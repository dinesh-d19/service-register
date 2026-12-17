from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from simple_history.models import HistoricalRecords

from core.models import AuditedModel

from ..constants import EstimateResponse, PaymentMode
from .job import JobUnit

ZERO = Decimal("0.00")


class Estimate(AuditedModel):
    """Cost estimate for a chargeable job. Amounts are typed in by hand for now."""

    job_unit = models.ForeignKey(JobUnit, on_delete=models.PROTECT, related_name="estimates")
    spares_amount = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    labour_amount = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    shared_on = models.DateField(default=timezone.localdate)
    customer_response = models.CharField(
        max_length=10, choices=EstimateResponse, default=EstimateResponse.PENDING
    )
    responded_on = models.DateField(null=True, blank=True)
    remarks = models.CharField(max_length=255, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Estimate ₹{self.total_amount} for {self.job_unit}"

    def save(self, *args, **kwargs):
        self.total_amount = self.spares_amount + self.labour_amount + self.tax_amount
        super().save(*args, **kwargs)


class Payment(AuditedModel):
    job_unit = models.ForeignKey(JobUnit, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    mode = models.CharField(max_length=10, choices=PaymentMode, default=PaymentMode.UPI)
    reference_no = models.CharField(max_length=60, blank=True)
    received_on = models.DateField(default=timezone.localdate)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    history = HistoricalRecords()

    class Meta:
        ordering = ["-received_on", "-id"]

    def __str__(self):
        return f"₹{self.amount} for {self.job_unit}"
