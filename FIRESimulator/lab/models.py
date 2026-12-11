import uuid

from django.conf import settings
from django.db import models


class Scenario(models.Model):
    FILING = [('single', 'Single'), ('married', 'Married filing jointly')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Null for anonymous scenarios, which stay reachable by their link until a signed-in user claims them.
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                              related_name='lab_scenarios')
    name = models.CharField(max_length=60, default='My Plan')
    is_alternate = models.BooleanField(default=False)
    simulation_seed = models.PositiveBigIntegerField(null=True, editable=False)
    age = models.PositiveSmallIntegerField()
    plan_to_age = models.PositiveSmallIntegerField(default=95)
    filing_status = models.CharField(max_length=10, choices=FILING, default='single')
    state = models.CharField(max_length=4, default='NONE')
    ORDERS = [('standard', 'Cash, taxable, then retirement accounts'),
              ('deferred_first', 'Tax-deferred accounts first (smaller RMDs later)')]
    # How accounts are drawn on to cover a shortfall, before and after financial independence.
    pre_fi_order = models.CharField(max_length=16, choices=ORDERS, default='standard')
    withdrawal_order = models.CharField(max_length=16, choices=ORDERS, default='standard')
    # Required minimum distributions from tax-deferred accounts, starting at rmd_age (73 or 75).
    rmds = models.BooleanField(default=True)
    rmd_age = models.PositiveSmallIntegerField(default=75)
    created = models.DateTimeField(auto_now_add=True)
    # Times the plain-English entry has been used (Free accounts get a few per plan).
    nl_uses = models.PositiveSmallIntegerField(default=0)
    # True while the example items added for a first-time visitor's tour are still on the plan.
    sample_data = models.BooleanField(default=False)
    # Random token for the read-only share link; null while sharing is off.
    share_token = models.CharField(max_length=32, unique=True, null=True, blank=True, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner'], condition=models.Q(is_alternate=False),
                                               name='lab_one_main_plan')]


class PlanAchievement(models.Model):
    scenario = models.ForeignKey(Scenario, on_delete=models.CASCADE)
    code = models.CharField(max_length=32)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('scenario', 'code'), name='lab_unique_plan_achievement')]


class PlanVariant(models.Model):
    """A saved what-if for a plan (shown as a "scenario" in the UI). Only the values that differ from the plan are
    stored, so everything else keeps following the plan."""
    plan = models.ForeignKey(Scenario, on_delete=models.CASCADE, related_name='variants')
    name = models.CharField(max_length=60)
    retire_age = models.PositiveSmallIntegerField()
    # {"<item id>": {"amount": 1234.0, "end_age": 60, ...}}
    changes = models.JSONField(default=dict, blank=True)
    # [{"kind": "income"|"expense", "name": "...", "amount": 1000.0, "age": 50, "taxed": true}]
    onetimes = models.JSONField(default=list, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created', 'id']


class BalanceRefreshWindow(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True)
    last_attempt_at = models.DateTimeField()


class PlaidConnection(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='plaid_connections')
    institution_id = models.CharField(max_length=128)
    institution_name = models.CharField(max_length=128)
    label = models.CharField(max_length=80, blank=True)
    encrypted_token = models.TextField(editable=False)
    environment = models.CharField(max_length=10)
    last_attempt_at = models.DateTimeField(null=True)
    last_success_at = models.DateTimeField(null=True)
    stale = models.BooleanField(default=True)

    @property
    def display_name(self):
        return self.label or self.institution_name


class ConnectedAccount(models.Model):
    connection = models.ForeignKey(PlaidConnection, on_delete=models.CASCADE, related_name='accounts')
    plaid_account_id = models.CharField(max_length=128)
    name = models.CharField(max_length=128)
    currency = models.CharField(max_length=32, blank=True)
    balance = models.DecimalField(max_digits=14, decimal_places=2, null=True)
    checked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['connection', 'plaid_account_id'], name='lab_one_plaid_account')]


class Item(models.Model):
    INCOME, EXPENSE, ACCOUNT = 'income', 'expense', 'account'
    KINDS = [(INCOME, 'Income'), (EXPENSE, 'Expense'), (ACCOUNT, 'Account')]
    FREQUENCIES = [('weekly', 'Weekly'), ('biweekly', 'Bi-weekly'), ('bimonthly', 'Twice a month'),
                   ('monthly', 'Monthly'), ('quarterly', 'Quarterly'), ('biannual', 'Twice a year'),
                   ('yearly', 'Yearly'), ('once', 'One time')]
    END_MODES = [('fi', 'Until FI'), ('age', 'Specific age'), ('life', 'For life')]
    ACCOUNT_TYPES = [('cash', 'Cash / savings'), ('employer', 'Employer retirement (401k, 403b, 457b, TSP)'),
                     ('ira', 'Individual retirement (IRA)'), ('hsa', 'Health savings (HSA)'),
                     ('taxable', 'Taxable investment'), ('education', 'Education savings (529)'),
                     ('alt', 'Alternative (crypto, private equity)')]
    CONTRIBUTION_TYPES = [('pretax', 'Pre-tax'), ('posttax', 'Post-tax'), ('none', 'N/A'), ('dormant', 'Dormant')]

    scenario = models.ForeignKey(Scenario, on_delete=models.CASCADE, related_name='items')
    added_in_plan = models.BooleanField(default=False, editable=False)
    connected_account = models.ForeignKey(ConnectedAccount, null=True, blank=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=8, choices=KINDS)
    name = models.CharField(max_length=60)
    # Income/expense: amount per period. Account: current balance.
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    frequency = models.CharField(max_length=10, choices=FREQUENCIES, default='monthly')
    # Income: annual raise. Expense: annual inflation.
    growth_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    bonus_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    taxed = models.BooleanField(default=True)
    payroll_taxed = models.BooleanField(default=True)
    tax_deferred = models.BooleanField(default=False)
    start_age = models.PositiveSmallIntegerField(null=True, blank=True)
    start_at_fi = models.BooleanField(default=False)
    # For items that start later: is the amount in today's dollars or in dollars of the start year?
    amount_basis = models.CharField(max_length=6, default='today', choices=[('today', "Today's dollars"), ('future', 'Start-year dollars')])
    end_mode = models.CharField(max_length=4, choices=END_MODES, default='life')
    end_age = models.PositiveSmallIntegerField(null=True, blank=True)
    account_type = models.CharField(max_length=10, choices=ACCOUNT_TYPES, blank=True)
    contribution_type = models.CharField(max_length=8, choices=CONTRIBUTION_TYPES, default='posttax')
    contribution_limit = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    fixed_growth = models.BooleanField(default=False)
    fixed_growth_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Premium: overrides the assumed market volatility for this account.
    volatility_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Premium: overrides the assumed average yearly return for this account.
    return_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    allocation_pct = models.PositiveSmallIntegerField(default=0)
    employer_match_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    savings_level = models.CharField(max_length=5, default='none',
                                     choices=[('none', 'None'), ('match', 'Up to employer match'), ('max', 'Up to max')])
    priority = models.PositiveIntegerField(default=0)
    linked_income = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created', 'id']
