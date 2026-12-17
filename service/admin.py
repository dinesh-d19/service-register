"""Read-mostly admin for the transactional tables. Day-to-day work happens in the app;
status is changed only through the workflow, so it is read-only here."""

from django.contrib import admin

from core.admin import AuditedAdmin

from .models import (
    Diagnosis,
    Dispatch,
    DispatchLine,
    Estimate,
    Inward,
    JobUnit,
    Payment,
    SpareIssue,
    SpareReceipt,
    SpareReceiptLine,
    StatusHistory,
)


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class StatusHistoryInline(ReadOnlyInline):
    model = StatusHistory
    fields = ("changed_at", "from_status", "to_status", "changed_by", "remarks")
    readonly_fields = fields


@admin.register(Inward)
class InwardAdmin(AuditedAdmin):
    list_display = ("inward_no", "received_date", "sender_name", "sender_mobile", "no_of_boxes")
    search_fields = ("inward_no", "sender_name", "sender_mobile")
    date_hierarchy = "received_date"


@admin.register(JobUnit)
class JobUnitAdmin(AuditedAdmin):
    list_display = ("job_no", "product", "warranty_status", "current_status", "assigned_technician")
    list_filter = ("current_status", "warranty_status", "priority")
    search_fields = ("job_no", "inward__sender_name", "inward__sender_mobile")
    readonly_fields = AuditedAdmin.readonly_fields + (
        "current_status",
        "status_changed_at",
        "hold_reason",
        "held_from_status",
        "held_at",
    )
    list_select_related = ("product", "assigned_technician")
    inlines = [StatusHistoryInline]

    def has_add_permission(self, request):
        return False  # jobs are created through the inward screen


class SpareReceiptLineInline(ReadOnlyInline):
    model = SpareReceiptLine
    fields = ("spare", "qty_required", "qty_approved", "qty_issued", "qty_returned", "unit_rate")
    readonly_fields = fields


@admin.register(SpareReceipt)
class SpareReceiptAdmin(AuditedAdmin):
    list_display = ("__str__", "job_unit", "status", "approved_at")
    list_filter = ("status",)
    inlines = [SpareReceiptLineInline]


for model in (Diagnosis, SpareIssue, Estimate, Payment, Dispatch, DispatchLine):
    admin.site.register(model, AuditedAdmin)


@admin.register(StatusHistory)
class StatusHistoryAdmin(admin.ModelAdmin):
    list_display = ("job_unit", "from_status", "to_status", "changed_by", "changed_at")
    list_filter = ("to_status",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
