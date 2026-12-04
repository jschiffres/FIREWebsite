"""Pre-filled example scenarios offered on the lab start page."""
from .models import Item, Scenario


def _inc(name, amount, frequency='yearly', growth=3, **kw):
    return dict(kind='income', name=name, amount=amount, frequency=frequency, growth_pct=growth, **kw)


def _exp(name, amount, frequency='monthly', growth=3, **kw):
    return dict(kind='expense', name=name, amount=amount, frequency=frequency, growth_pct=growth,
                **{'end_mode': 'life', **kw})


def _acct(name, balance, account_type, contribution_type='posttax', **kw):
    return dict(kind='account', name=name, amount=balance, frequency='yearly', account_type=account_type,
                contribution_type=contribution_type, **kw)


STARTERS = {
    'single': {
        'title': 'Single saver',
        'blurb': 'Age 30, $75k salary until FI, rent and a 401k with a match.',
        'age': 30, 'filing_status': 'single', 'name': 'Single saver',
        'items': [
            _inc('Salary', 75000, end_mode='fi'),
            _exp('Rent', 1800), _exp('Living costs', 1500),
            _acct('401k', 40000, 'employer', 'pretax', savings_level='match', employer_match_pct=4, link='Salary'),
            _acct('Roth IRA', 15000, 'ira', 'posttax', savings_level='max'),
            _acct('Brokerage', 20000, 'taxable', allocation_pct=100),
            _acct('Emergency fund', 10000, 'cash', 'none'),
        ],
    },
    'couple': {
        'title': 'Couple, two incomes',
        'blurb': 'Age 35, married filing jointly, $145k combined. You stop working at FI, your partner at 62, Social Security from 67.',
        'age': 35, 'filing_status': 'married', 'name': 'Couple',
        'items': [
            _inc('Salary (you)', 90000, end_mode='fi'), _inc('Salary (partner)', 55000, end_mode='age', end_age=62),
            _inc('Social Security', 36000, growth=2, start_age=67, end_mode='life', payroll_taxed=False),
            _exp('Mortgage and home', 2800), _exp('Living costs', 2600), _exp('Travel and fun', 500),
            _acct('401k (you)', 85000, 'employer', 'pretax', savings_level='max', employer_match_pct=4, link='Salary (you)'),
            _acct('401k (partner)', 30000, 'employer', 'pretax', savings_level='match', employer_match_pct=3,
                  link='Salary (partner)'),
            _acct('Brokerage', 40000, 'taxable', allocation_pct=100),
            _acct('Emergency fund', 25000, 'cash', 'none'),
        ],
    },
    'family': {
        'title': 'Family with kids',
        'blurb': 'Age 38, married, two kids, childcare ending at 50. You stop at FI, your partner at 62.',
        'age': 38, 'filing_status': 'married', 'name': 'Family',
        'items': [
            _inc('Salary (you)', 120000, end_mode='fi'), _inc('Salary (partner)', 60000, end_mode='age', end_age=62),
            _inc('Social Security', 40000, growth=2, start_age=67, end_mode='life', payroll_taxed=False),
            _exp('Mortgage and home', 3200), _exp('Living costs', 3000),
            _exp('Childcare and kids', 2000, end_mode='age', end_age=50),
            _acct('401k (you)', 120000, 'employer', 'pretax', savings_level='max', employer_match_pct=4, link='Salary (you)'),
            _acct('529 plan', 20000, 'education', 'posttax', savings_level='none'),
            _acct('Brokerage', 30000, 'taxable', allocation_pct=100),
            _acct('Emergency fund', 30000, 'cash', 'none'),
        ],
    },
    'catchup': {
        'title': 'Mid-career catch-up',
        'blurb': 'Age 45, $120k salary, started saving late. Works until FI, Social Security from 67.',
        'age': 45, 'filing_status': 'single', 'name': 'Catch-up plan',
        'items': [
            _inc('Salary', 120000, end_mode='fi'),
            _inc('Social Security', 26000, growth=2, start_age=67, end_mode='life', payroll_taxed=False),
            _exp('Housing', 2000), _exp('Living costs', 2000),
            _acct('401k', 90000, 'employer', 'pretax', savings_level='max', employer_match_pct=5, link='Salary'),
            _acct('Brokerage', 40000, 'taxable', allocation_pct=100),
            _acct('Emergency fund', 20000, 'cash', 'none'),
        ],
    },
}

TOUR_SAMPLE = [
    _inc('Sample salary', 75000, end_mode='fi'),
    _exp('Sample bills', 1750), _exp('Sample cost of living', 1800),
    _acct('Sample 401k', 75000, 'employer', 'pretax', savings_level='match', employer_match_pct=4, link='Sample salary'),
    _acct('Sample brokerage', 75000, 'taxable', allocation_pct=100),
]

_FIELDS = {f.name for f in Item._meta.get_fields() if hasattr(f, 'column')} - {'id', 'scenario', 'linked_income'}


def create_from_starter(key, owner=None):
    """Build a scenario from STARTERS[key]; returns None for an unknown key."""
    spec = STARTERS.get(key)
    if not spec:
        return None
    sc = Scenario.objects.create(age=spec['age'], filing_status=spec['filing_status'], name=spec['name'], owner=owner)
    add_items(sc, spec['items'])
    return sc


def add_items(sc, specs):
    by_name = {}
    for n, raw in enumerate(specs):
        d = {k: v for k, v in raw.items() if k in _FIELDS}
        it = Item.objects.create(scenario=sc, priority=n, linked_income=by_name.get(raw.get('link')), **d)
        by_name[it.name] = it
    from .views import rebalance
    rebalance(sc)


def create_tour_sample(age, owner=None):
    """A new plan pre-filled with example items so the guide has something to point at."""
    sc = Scenario.objects.create(age=age, owner=owner, sample_data=True)
    add_items(sc, TOUR_SAMPLE)
    return sc
