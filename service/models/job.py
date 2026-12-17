from django.conf import settings
from django.db import models
from django.utils import timezone
from simple_history.models import HistoricalRecords

from accounts import roles
from core.dates import calendar_age
from core.models import AuditedModel, NoDeleteQuerySet
from masters.models import Product, channel_of

from ..constants import (
    AWAITING_DIAGNOSIS_TEXT,
    FINAL_STATUSES,
    PROGRESS_STEPS,
    STATUS_STEP,
    STATUS_TONE,
    Billing,
    HoldReason,
    Outcome,
    Priority,
    ReplacementItem,
    Status,
    Warranty,
)
from .inward import Inward


class StatusChangeOutsideWorkflow(Exception):
    """Raised when code tries to change JobUnit.current_status without service.workflow."""


class JobUnitQuerySet(NoDeleteQuerySet):
    def open(self):
        return self.exclude(current_status__in=FINAL_STATUSES)

    def visible_to(self, user):
        """Every role sees every job — the workshop is shared, nobody 'owns' a job."""
        if roles.user_features(user):  # any role at all
            return self
        return self.none()

    def with_list_related(self):
        return self.select_related(
            "product", "inward", "assigned_technician", "assigned_coordinator"
        )

    def urgent_first(self, *ordering):
        """Urgent jobs pinned to the top of a queue, then `ordering` (15 Oct 2026)."""
        rank = models.Case(
            models.When(priority=Priority.URGENT, then=models.Value(0)),
            default=models.Value(1),
            output_field=models.IntegerField(),
        )
        return self.alias(urgent_rank=rank).order_by("urgent_rank", *ordering)


class JobUnit(AuditedModel):
    """ONE physical fan. A box of four fans is one Inward and four JobUnits."""

    job_no = models.CharField(max_length=30, unique=True)
    inward = models.ForeignKey(Inward, on_delete=models.PROTECT, related_name="jobs")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="jobs")
    sweep_size = models.CharField(max_length=20, blank=True)
    warranty_status = models.CharField(max_length=12, choices=Warranty)
    purchase_date = models.DateField(null=True, blank=True)
    purchase_invoice_ref = models.CharField(max_length=60, blank=True)
    # Optional at inward; services.create_inward fills AWAITING_DIAGNOSIS_TEXT when blank.
    reported_issue = models.TextField(blank=True)
    accessories_received = models.CharField(max_length=255, blank=True)
    # Unrepairable fans replaced from the store: the fan model handed out, and when.
    replacement_product = models.ForeignKey(
        Product, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    replacement_issued_at = models.DateTimeField(null=True, blank=True)
    # What the technician asked to replace (16 Oct 2026): a part ("Capacitor 1") or the whole
    # fan. Blank type on requests from before then = the whole fan.
    replacement_item_type = models.CharField(max_length=10, choices=ReplacementItem, blank=True)
    replacement_part_name = models.CharField(max_length=150, blank=True)
    # The technician's note on the replacement request (17 Oct 2026), for the desk and store.
    replacement_remarks = models.CharField(max_length=200, blank=True)
    # Physical condition at inward: Good / Not good (None = recorded before this choice existed,
    # as free text). physical_condition holds the defects note when not good.
    condition_good = models.BooleanField(null=True, blank=True)
    physical_condition = models.CharField(max_length=255, blank=True)
    priority = models.CharField(max_length=10, choices=Priority, default=Priority.NORMAL)
    # Not an assignment: the technician who picked the job up from the shared workshop pool
    # (set when diagnosis starts). Used for history and the technician-output report.
    assigned_technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_jobs",
    )
    # The coordinator whose queue the job is in (16 Oct 2026): whoever entered the inward, if
    # they coordinate jobs; changed by "Take Over Job". NULL = shared, in every queue.
    assigned_coordinator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="coordinated_jobs",
    )
    current_status = models.CharField(
        max_length=30, choices=Status, default=Status.RECEIVED, db_index=True
    )
    status_changed_at = models.DateTimeField(default=timezone.now)
    closed_date = models.DateField(null=True, blank=True)
    # The date the fan left on a dispatch (cleared if that dispatch is cancelled) — its age
    # stops counting here.
    dispatched_date = models.DateField(null=True, blank=True)

    # Hold is a flag on top of the status: held_from_status remembers where to resume.
    # NULL (not "") when not held, as the brief specifies; reports filter on IS NULL.
    hold_reason = models.CharField(max_length=20, choices=HoldReason, null=True, blank=True)  # noqa: DJ001
    hold_remarks = models.CharField(max_length=255, blank=True)
    held_from_status = models.CharField(max_length=30, choices=Status, null=True, blank=True)  # noqa: DJ001
    held_at = models.DateTimeField(null=True, blank=True)

    # Billing, chosen by the desk when approving spares (see constants.Billing). Blank until
    # then: the warranty status alone decides. A partial charge needs a reason and a payment;
    # a waiver needs a reason and the manager who authorised it, and no payment.
    billing = models.CharField(max_length=10, choices=Billing, blank=True)
    billing_reason = models.CharField(max_length=255, blank=True)
    # Who authorised a waiver, as typed by the desk (e.g. "Ops manager – Sadu").
    waived_by = models.CharField("waiver approved by", max_length=80, blank=True)

    work_done = models.TextField(blank=True)
    repair_completed_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)

    objects = JobUnitQuerySet.as_manager()
    history = HistoricalRecords()

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["assigned_technician", "current_status"]),
            # Workshop › Dispatched, the Excel export's "dispatch date" filter.
            models.Index(fields=["dispatched_date"], name="job_dispatched_date_idx"),
        ]

    def __str__(self):
        return self.job_no

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._loaded_status = instance.__dict__.get("current_status")
        return instance

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._loaded_status = self.__dict__.get("current_status")

    def save(self, *args, **kwargs):
        # Status may only change through service.workflow, which writes StatusHistory in the
        # same transaction. This makes "status changed but no history row" impossible.
        loaded = getattr(self, "_loaded_status", None)
        changing = (self._state.adding and self.current_status != Status.RECEIVED) or (
            not self._state.adding and loaded is not None and self.current_status != loaded
        )
        if changing and not getattr(self, "_workflow_change", False):
            raise StatusChangeOutsideWorkflow(
                f"{self.job_no}: use service.workflow to change status."
            )
        super().save(*args, **kwargs)
        self._loaded_status = self.current_status
        self._workflow_change = False

    # --- display helpers ---------------------------------------------------
    @property
    def status_tone(self):
        return STATUS_TONE.get(self.current_status, "slate")

    @property
    def progress_step(self):
        """Workflow step 1–7, or None for a cancelled job. Held jobs keep their step."""
        status = (
            self.held_from_status if self.current_status == Status.ON_HOLD else self.current_status
        )
        return STATUS_STEP.get(status)

    @property
    def progress(self):
        step = self.progress_step
        return PROGRESS_STEPS[step][0] if step else None

    @property
    def is_open(self):
        return self.current_status not in FINAL_STATUSES

    @property
    def is_on_hold(self):
        return self.current_status == Status.ON_HOLD

    @property
    def is_chargeable(self):
        return self.warranty_status == Warranty.CHARGEABLE

    @property
    def condition_text(self):
        """ "✓ Good"; when not good, just the note ("Scratches on canopy"); older free text as
        it was typed."""
        note = (self.physical_condition or "").strip()
        if self.condition_good:
            return "✓ Good"
        if self.condition_good is False:
            return f"{note[:1].upper()}{note[1:]}" if note else "Not good"
        return note

    @property
    def replaces_part(self):
        return self.replacement_item_type == ReplacementItem.PART and bool(
            self.replacement_part_name
        )

    @property
    def replacement_item(self):
        """What the replacement request is for: the part's name, or "Entire fan unit"."""
        return self.replacement_part_name if self.replaces_part else "Entire fan unit"

    @property
    def channel(self):
        """Franchise / Dealer or Customer / Showroom / Site (masters.Channel), from the inward's
        sender type — never stored, so editing the sender type moves the job along with it."""
        return channel_of(self.inward.sender_type)

    @property
    def display_no(self):
        """What people see: the job number itself, FW00023 — the same on screens, sheets and
        in the database (no short form, no "#")."""
        return self.job_no

    @property
    def needs_payment(self):
        """The spares must be paid for before the store issues them (workflow rule 1)."""
        if self.billing == Billing.WAIVED:
            return False
        return self.is_chargeable or self.billing == Billing.PARTIAL

    @property
    def has_reported_issue(self):
        """False when the issue is only the placeholder saved for a blank inward entry."""
        return bool(self.reported_issue) and self.reported_issue != AWAITING_DIAGNOSIS_TEXT

    @property
    def age_days(self):
        """Days in our hands: from the inward date (the day the entry was made — not the typed
        received date, 15 Oct 2026) until it was dispatched (or closed / cancelled); still
        counting while it is with us."""
        end = self.dispatched_date or self.closed_date or timezone.localdate()
        return max(0, (end - self.inward.inward_date).days)

    @property
    def purchase_age(self):
        """How old the fan was when it came in, e.g. '3 years 0 months 24 days' (or None)."""
        return calendar_age(self.purchase_date, self.inward.received_date)

    @property
    def hold_age_days(self):
        if not self.held_at:
            return None
        return (timezone.now() - self.held_at).days

    def _prefetched(self, name):
        """The related rows if a view prefetched them (then no extra query), else None."""
        return getattr(self, "_prefetched_objects_cache", {}).get(name)

    @property
    def latest_diagnosis(self):
        rows = self._prefetched("diagnoses")
        if rows is not None:
            return max(rows, key=lambda d: (d.diagnosed_at, d.id), default=None)
        return self.diagnoses.order_by("-diagnosed_at", "-id").first()

    @property
    def active_receipt(self):
        rows = self._prefetched("receipts")
        if rows is not None:
            live = [r for r in rows if r.status != "cancelled"]
            return max(live, key=lambda r: r.id, default=None)
        return self.receipts.exclude(status="cancelled").order_by("-id").first()

    @property
    def latest_estimate(self):
        rows = self._prefetched("estimates")
        if rows is not None:
            return max(rows, key=lambda e: e.id, default=None)
        return self.estimates.order_by("-id").first()


class Diagnosis(AuditedModel):
    """A technician's finding. Re-diagnosis adds a new row; earlier rows are never edited."""

    job_unit = models.ForeignKey(JobUnit, on_delete=models.PROTECT, related_name="diagnoses")
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    diagnosed_at = models.DateTimeField(default=timezone.now)
    # The fault in the technician's words (fault categories were retired on 2026-10-14).
    # Blank on some older rows; the diagnosis form requires it.
    fault_description = models.TextField(blank=True)
    outcome = models.CharField(max_length=20, choices=Outcome)
    estimated_labour_hours = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )

    history = HistoricalRecords()

    class Meta:
        ordering = ["-diagnosed_at", "-id"]
        verbose_name_plural = "diagnoses"

    def __str__(self):
        return f"{self.job_unit} – {self.get_outcome_display()}"


class StatusHistoryQuerySet(NoDeleteQuerySet):
    def update(self, **kwargs):
        raise StatusChangeOutsideWorkflow("Status history is append-only.")


class StatusHistory(models.Model):
    """Append-only timeline of every status change. Written only by service.workflow.

    A row with no statuses (from and to both blank) is a note on the timeline, not a change —
    e.g. "Job reassigned from … to … via Absentee Coverage" (16 Oct 2026). Reports count rows
    by to_status, so notes never count as a step."""

    job_unit = models.ForeignKey(JobUnit, on_delete=models.PROTECT, related_name="status_history")
    from_status = models.CharField(max_length=30, choices=Status, blank=True)
    to_status = models.CharField(max_length=30, choices=Status)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    changed_at = models.DateTimeField(default=timezone.now, db_index=True)
    remarks = models.CharField(max_length=500, blank=True)

    objects = StatusHistoryQuerySet.as_manager()

    class Meta:
        ordering = ["changed_at", "id"]
        verbose_name_plural = "status history"
        # The dashboard and reports ask "which fans reached step X between these dates".
        indexes = [models.Index(fields=["to_status", "changed_at"], name="history_status_time_idx")]

    def __str__(self):
        return f"{self.job_unit}: {self.from_status} → {self.to_status}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise StatusChangeOutsideWorkflow("Status history is append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise StatusChangeOutsideWorkflow("Status history is append-only.")

    @property
    def is_note(self):
        return not self.to_status
