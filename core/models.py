from django.conf import settings
from django.db import models
from django.utils import timezone


class HardDeleteForbidden(Exception):
    """Records are never deleted. Cancel or deactivate them instead."""


class NoDeleteQuerySet(models.QuerySet):
    def delete(self):
        raise HardDeleteForbidden(f"{self.model.__name__} rows cannot be deleted.")


class AuditedModel(models.Model):
    """Base for every business table: who created/changed it and when, and no hard deletes."""

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
    )
    updated_at = models.DateTimeField(auto_now=True)

    objects = NoDeleteQuerySet.as_manager()

    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        raise HardDeleteForbidden(f"{type(self).__name__} rows cannot be deleted.")

    def stamp(self, user):
        """Set the audit user fields. Call before save() whenever a user changes the row."""
        if self.created_by_id is None and self._state.adding:
            self.created_by = user
        self.updated_by = user


class NumberSequence(models.Model):
    """Last number used per document kind per counter. See core/numbering.py."""

    kind = models.CharField(max_length=20)
    # The counter: "all" for job numbers (one continuous counter), the financial year ("26-27")
    # for the other documents.
    financial_year = models.CharField(max_length=10)
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "financial_year"], name="unique_sequence"),
        ]

    def __str__(self):
        return f"{self.kind} {self.financial_year}: {self.last_value}"


class NumberingSetting(models.Model):
    """How job numbers look (Master data › Job numbering): a plain prefix and the digit
    padding — FW + 5 digits = FW00001. The counter never restarts. See core/numbering.py."""

    kind = models.CharField(max_length=20, unique=True)
    prefix = models.CharField(max_length=10, default="FW")
    digits = models.PositiveSmallIntegerField(default=5)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.kind}: {self.prefix} + {self.digits} digits"


class Notification(models.Model):
    """One in-app message for one person — the bell in the top bar (15 Oct 2026). Sent by
    core/notify.py to the people whose operational role does the next step; read when opened
    (or "Mark all read")."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    message = models.CharField(max_length=255)
    url = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["recipient", "read_at"], name="notification_unread_idx")]

    def __str__(self):
        return f"{self.recipient}: {self.message}"


class PushSubscription(models.Model):
    """One browser/device that turned on notifications for this person (Web Push). The
    endpoint and keys come from the browser; a subscription the push service reports gone
    (404/410) is deleted when a push fails. See core/push.py."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_subscriptions"
    )
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    user_agent = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    last_sent_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user} · {self.user_agent[:40]}"
