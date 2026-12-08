from django.contrib import admin

from payments.models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "borrowing", "type", "status", "money_to_pay")
    list_select_related = ("borrowing",)
    list_filter = ("status", "type")
    search_fields = ("session_id", "borrowing__user__email")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
