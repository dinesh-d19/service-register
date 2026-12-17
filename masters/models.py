"""Master data. Rows are never deleted — untick is_active to hide them from pickers."""

from django.db import models
from simple_history.models import HistoricalRecords

from core.models import AuditedModel, NoDeleteQuerySet


class ActiveQuerySet(NoDeleteQuerySet):
    def active(self):
        return self.filter(is_active=True)


class Product(AuditedModel):
    """A fan model, e.g. 'Aero 1200 BLDC'."""

    name = models.CharField("fan model", max_length=120, unique=True)
    category = models.CharField(max_length=60, blank=True, help_text="e.g. BLDC, Decorative")
    sweep_size = models.CharField(max_length=20, blank=True, help_text="e.g. 1200 mm")
    is_active = models.BooleanField(default=True)

    objects = ActiveQuerySet.as_manager()
    history = HistoricalRecords()

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def delete_if_unused(self):
        """Permanently delete a fan model that no job has used (e.g. a typo).

        Returns the number of jobs using it; when that is not 0 nothing is deleted — deactivate
        the model instead so its jobs keep their history. Masters are otherwise never deleted.
        """
        used = self.jobs.count()
        if used:
            return used
        self.spares.clear()
        models.Model.delete(self)  # bypasses AuditedModel.delete's no-delete guard on purpose
        return 0


class Courier(AuditedModel):
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    objects = ActiveQuerySet.as_manager()
    history = HistoricalRecords()

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SenderType(models.TextChoices):
    CUSTOMER = "customer", "Customer"
    DEALER = "dealer", "Dealer"
    BRANCH = "branch", "Franchise"  # value kept as "branch"; shown as Franchise (15 Oct 2026)
    SHOWROOM = "showroom", "Showroom"  # 16 Oct 2026
    SITE = "site", "Site"


class Channel(models.TextChoices):
    """The two service channels (16 Oct 2026), decided by the sender type. Each has its own
    coordinator queue on the desk (service/queue.py)."""

    FRANCHISE_DEALER = "franchise_dealer", "Franchise / Dealer"
    CUSTOMER_SHOWROOM_SITE = "customer_showroom_site", "Customer / Showroom / Site"


CHANNEL_SENDER_TYPES = {
    Channel.FRANCHISE_DEALER: (SenderType.BRANCH, SenderType.DEALER),
    Channel.CUSTOMER_SHOWROOM_SITE: (SenderType.CUSTOMER, SenderType.SHOWROOM, SenderType.SITE),
}


def channel_of(sender_type):
    return next(ch for ch, types in CHANNEL_SENDER_TYPES.items() if sender_type in types)


class Sender(AuditedModel):
    """Whoever sends fans in. Created/updated automatically from inward entries."""

    sender_type = models.CharField(max_length=10, choices=SenderType, default=SenderType.CUSTOMER)
    name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=15, db_index=True)
    city = models.CharField(max_length=80, blank=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    objects = ActiveQuerySet.as_manager()
    history = HistoricalRecords()

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.mobile})"


class SpareCategory(models.TextChoices):
    MOTOR = "motor", "Motor / winding"
    CAPACITOR = "capacitor", "Capacitor"
    PCB = "pcb", "PCB / controller"
    REMOTE = "remote", "Remote"
    SENSOR = "sensor", "Sensor"
    BLADE = "blade", "Blade"
    BEARING = "bearing", "Bearing"
    BODY = "body", "Canopy / body / downrod"
    LIGHT = "light", "Light kit"
    HARDWARE = "hardware", "Hardware"
    OTHER = "other", "Other"


class SpareSource(models.TextChoices):
    MANUAL = "manual", "Manual entry"
    DIAGNOSIS = "diagnosis", "Auto-learned from diagnosis"


def spare_name_key(name):
    """Normalised spare name for duplicate checks: 'Blade set – Aero' == 'blade set-aero'.

    Lower case, Unicode-folded (µ/μ, full-width digits), any dash as '-', '×' as 'x', no
    spaces around '-' or '/', single spaces.
    """
    import re
    import unicodedata

    text = unicodedata.normalize("NFKC", name or "").lower()
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text).replace("\u00d7", "x")
    text = re.sub(r"\s*([-/])\s*", r"\1", text)
    return " ".join(text.split())[:160]


class Spare(AuditedModel):
    """Spare part master — a self-learning catalogue (see masters/catalog.py).

    The store adds parts by hand; parts a technician types in that aren't on the list are
    added automatically ("auto-learned") and flagged for the store to review. Stock is not
    tracked here (see docs/decisions.md).
    """

    spare_name = models.CharField(max_length=150)
    # spare_name normalised (spare_name_key); unique, so one part can't be listed twice
    # under slightly different spellings.
    name_key = models.CharField(max_length=160, unique=True, editable=False)
    category = models.CharField(max_length=20, choices=SpareCategory, default=SpareCategory.OTHER)
    uom = models.CharField("unit", max_length=10, default="Nos")
    compatible_models = models.ManyToManyField(Product, blank=True, related_name="spares")
    rack_location = models.CharField(max_length=40, blank=True)
    standard_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    source = models.CharField(max_length=20, choices=SpareSource, default=SpareSource.MANUAL)
    # Where an auto-learned part first came from, e.g. the job number it was typed for.
    learned_from = models.CharField(max_length=60, blank=True)
    # Auto-learned parts wait for the store to check the name, category, rack and rate;
    # saving the part in the master form clears this.
    needs_review = models.BooleanField(default=False)

    objects = ActiveQuerySet.as_manager()
    history = HistoricalRecords(m2m_fields=[compatible_models])

    class Meta:
        ordering = ["spare_name"]

    def __str__(self):
        return self.spare_name

    def save(self, *args, **kwargs):
        self.spare_name = " ".join(self.spare_name.split())
        self.name_key = spare_name_key(self.spare_name)
        super().save(*args, **kwargs)
