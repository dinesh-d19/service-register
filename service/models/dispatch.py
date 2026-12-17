from django.conf import settings
from django.db import models
from django.utils import timezone
from simple_history.models import HistoricalRecords

from core.models import AuditedModel
from masters.models import Courier

from .job import JobUnit


class Dispatch(AuditedModel):
    """One outgoing box/consignment. Several repaired fans can leave together."""

    dispatch_no = models.CharField(max_length=30, unique=True)
    dispatch_date = models.DateField(default=timezone.localdate)
    # 16 Oct 2026: "dispatched to", contact mobile, address and freight were removed — who it
    # went to comes from the fans in it (consignees), courier / docket / invoice stay.
    courier = models.ForeignKey(
        Courier, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    docket_lr_no = models.CharField("docket / LR no.", max_length=60, blank=True)
    invoice_ref = models.CharField(max_length=60, blank=True)
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    remarks = models.TextField(blank=True)
    is_cancelled = models.BooleanField(default=False)
    cancel_reason = models.CharField(max_length=255, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["-dispatch_date", "-id"]
        verbose_name_plural = "dispatches"

    def __str__(self):
        return self.dispatch_no

    @property
    def consignees(self):
        """Who it went to: the senders of the fans in it ("Exim, MBS"). Uses prefetched
        lines (lines__job_unit__inward) when the view loaded them."""
        names = []
        for line in self.lines.all():
            name = line.job_unit.inward.sender_name
            if name not in names:
                names.append(name)
        return ", ".join(names)


class DispatchLine(AuditedModel):
    dispatch = models.ForeignKey(Dispatch, on_delete=models.PROTECT, related_name="lines")
    job_unit = models.ForeignKey(JobUnit, on_delete=models.PROTECT, related_name="dispatch_lines")

    history = HistoricalRecords()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.dispatch} – {self.job_unit}"
