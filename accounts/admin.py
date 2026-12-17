from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from simple_history.admin import SimpleHistoryAdmin

from .models import User


@admin.register(User)
class UserAdmin(SimpleHistoryAdmin, BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (("Contact", {"fields": ("mobile",)}),)
    list_display = ("username", "first_name", "last_name", "mobile", "is_active")

    def has_delete_permission(self, request, obj=None):
        return False
