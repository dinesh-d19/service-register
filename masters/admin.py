from django.contrib import admin

from core.admin import AuditedAdmin

from .models import Courier, Product, Sender, Spare


@admin.register(Product)
class ProductAdmin(AuditedAdmin):
    list_display = ("name", "category", "sweep_size", "is_active")
    list_filter = ("is_active", "category")
    search_fields = ("name",)


@admin.register(Courier)
class CourierAdmin(AuditedAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)


@admin.register(Sender)
class SenderAdmin(AuditedAdmin):
    list_display = ("name", "sender_type", "mobile", "city", "is_active")
    list_filter = ("sender_type", "is_active")
    search_fields = ("name", "mobile", "city")


@admin.register(Spare)
class SpareAdmin(AuditedAdmin):
    list_display = ("spare_name", "category", "uom", "rack_location", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("spare_name",)
    filter_horizontal = ("compatible_models",)
