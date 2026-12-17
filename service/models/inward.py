from django.db import models
from django.utils import timezone
from simple_history.models import HistoricalRecords

from core.models import AuditedModel
from masters.models import Courier, Sender, SenderType


class Inward(AuditedModel):
    """One arrival at head office (one or more boxes). Each fan inside becomes a JobUnit."""

    inward_no = models.CharField(max_length=30, unique=True)
    received_date = models.DateField(default=timezone.localdate)
    sender = models.ForeignKey(Sender, on_delete=models.PROTECT, related_name="inwards")
    # Snapshot of the sender as written on this inward; the Sender master may change later.
    sender_type = models.CharField(max_length=10, choices=SenderType)
    sender_name = models.CharField(max_length=150)
    sender_mobile = models.CharField(max_length=15, db_index=True)
    sender_city = models.CharField(max_length=80, blank=True)
    courier = models.ForeignKey(
        Courier, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    docket_lr_no = models.CharField("docket / LR no.", max_length=60, blank=True)
    no_of_boxes = models.PositiveSmallIntegerField(default=1)
    remarks = models.TextField(blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["-received_date", "-id"]
        # Date filters on the dashboard, reports and the Excel export.
        indexes = [
            models.Index(fields=["received_date"], name="inward_received_date_idx"),
            # Job age and the age sort count from the inward (entry) date.
            models.Index(fields=["created_at"], name="inward_created_at_idx"),
        ]

    def __str__(self):
        return self.inward_no

    @property
    def inward_date(self):
        """The day the inward was entered in the app (job sheet "Inward Date"); job age counts
        from here (15 Oct 2026). received_date is when the box arrived, as typed."""
        if self.created_at:
            return timezone.localtime(self.created_at).date()
        return self.received_date
