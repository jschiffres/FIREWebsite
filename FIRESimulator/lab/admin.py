from django.contrib import admin

from FIRE.admin_helpers import ReadOnlyModelAdmin
from .models import BalanceRefreshWindow, ConnectedAccount, Item, PlaidConnection, Scenario


class ItemInline(admin.TabularInline):
    model = Item
    extra = 0
    fields = ('kind', 'name', 'amount', 'frequency', 'account_type', 'start_age', 'end_mode', 'end_age')
    show_change_link = True


@admin.register(Scenario)
class ScenarioAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'age', 'plan_to_age', 'filing_status', 'state', 'sample_data', 'created')
    list_filter = ('filing_status', 'sample_data', 'created')
    search_fields = ('name', 'owner__username', 'owner__email')
    raw_id_fields = ('owner',)
    readonly_fields = ('id', 'created')
    inlines = [ItemInline]


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ('name', 'kind', 'scenario', 'amount', 'frequency')
    list_filter = ('kind', 'frequency')
    search_fields = ('name', 'scenario__name', 'scenario__owner__username')
    raw_id_fields = ('scenario', 'linked_income')
    readonly_fields = ('connected_account',)


@admin.register(PlaidConnection)
class PlaidConnectionAdmin(ReadOnlyModelAdmin):
    list_display = fields = ('institution_name', 'owner', 'environment', 'stale', 'last_attempt_at', 'last_success_at')
    list_filter = ('environment', 'stale')
    search_fields = ('institution_name', 'owner__username')


@admin.register(ConnectedAccount)
class ConnectedAccountAdmin(ReadOnlyModelAdmin):
    list_display = ('name', 'institution', 'currency', 'checked_at')
    fields = ('name', 'institution', 'currency', 'balance', 'checked_at')
    search_fields = ('name', 'connection__institution_name', 'connection__owner__username')
    list_select_related = ('connection',)

    @admin.display(ordering='connection__institution_name')
    def institution(self, obj):
        return obj.connection.institution_name


@admin.register(BalanceRefreshWindow)
class BalanceRefreshWindowAdmin(ReadOnlyModelAdmin):
    list_display = fields = ('owner', 'last_attempt_at')
    search_fields = ('owner__username',)
    ordering = ('-last_attempt_at',)
