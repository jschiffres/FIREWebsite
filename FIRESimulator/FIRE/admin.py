from django.contrib import admin
from .admin_helpers import ReadOnlyModelAdmin
from .models import Plan, Feedback, Profile, StripeEventReceipt

admin.site.register(Profile)

admin.site.register(Plan)
admin.site.register(Feedback)


@admin.register(StripeEventReceipt)
class StripeEventReceiptAdmin(ReadOnlyModelAdmin):
    list_display = fields = ('event_id', 'received_at')
    search_fields = ('=event_id',)
    ordering = ('-received_at',)
