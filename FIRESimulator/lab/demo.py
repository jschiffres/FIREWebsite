"""A sample life plan whose real results power the interactive charts on the home page."""
from django.db import transaction

from . import starters

_cache = {}


def _build():
    from .views import state
    with transaction.atomic():
        sc = starters.create_from_starter('single')
        res = state(sc, premium=True)['results']
        transaction.set_rollback(True)
    keys = ('ages', 'p10', 'p50', 'p90', 'magic', 'saved', 'withdrawn', 'defl', 'fi_age', 'sankey', 'node_kinds',
            'success_pct', 'fi_number')
    data = {k: res[k] for k in keys}
    data['accounts'] = [{'label': a['label'], 'runs': {p: {'balances': r['balances']} for p, r in a['runs'].items()}}
                        for a in res['breakdown']['account']]
    data['start_age'] = starters.STARTERS['single']['age']
    return data


def demo_data():
    """Computed once per process; the plan never touches the database after the build."""
    if 'data' not in _cache:
        _cache['data'] = _build()
    return _cache['data']
