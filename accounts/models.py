from django.contrib.auth.models import AbstractUser, Group
from django.db import models
from simple_history.models import HistoricalRecords

from . import roles


class User(AbstractUser):
    mobile = models.CharField(max_length=15, blank=True)
    history = HistoricalRecords()

    class Meta:
        ordering = ["first_name", "username"]

    def __str__(self):
        return self.get_full_name() or self.username

    @property
    def role_names(self):
        # Built-in roles in their usual order, then any made by an admin, A–Z.
        order = {name: i for i, name in enumerate(roles.ALL_ROLES)}
        return sorted(roles.user_roles(self), key=lambda n: (order.get(n, len(order)), n))


class Role(models.Model):
    """A role = an auth Group + the features it grants (accounts/features.py). The built-in
    roles are made by migration; admins add their own on Users › Roles."""

    group = models.OneToOneField(Group, on_delete=models.CASCADE, related_name="role")
    features = models.JSONField(default=list, blank=True)
    description = models.CharField(max_length=200, blank=True)
    is_builtin = models.BooleanField(default=False)

    class Meta:
        ordering = ["-is_builtin", "group__name"]

    def __str__(self):
        return self.group.name

    @property
    def name(self):
        return self.group.name
