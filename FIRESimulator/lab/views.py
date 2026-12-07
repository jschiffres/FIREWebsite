import json
import secrets
from functools import wraps

import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from FIRE import taxes
from FIRE.models import user_is_premium

from . import exports, nlp, simulation, starters
from .forms import item_form
from .models import Item, Scenario

NUM = ('amount', 'growth_pct', 'bonus_pct', 'contribution_limit', 'fixed_growth_pct', 'employer_match_pct',
       'volatility_pct', 'return_pct')
PREMIUM_SCENARIO_LIMIT = 50
FREE_ITEM_LIMIT = 12
FREE_NL_USES = 2


def lab_only(view):
    @wraps(view)
    def wrapper(request, *a, **kw):
        if not settings.LAB_ENABLED:
            raise Http404
        return view(request, *a, **kw)
    return wrapper


def scenario_limit(user):
    return PREMIUM_SCENARIO_LIMIT if user_is_premium(user) else settings.FREE_PLAN_LIMIT


def get_scenario(request, pk):
    """Anonymous scenarios are reachable by their link; owned ones only by their owner."""
    sc = get_object_or_404(Scenario, pk=pk)
    if sc.owner_id and sc.owner_id != request.user.id:
        raise Http404
    return sc


def remember(request, sc):
    ids = request.session.get('lab_ids', [])
    if str(sc.pk) not in ids:
        request.session['lab_ids'] = ids + [str(sc.pk)]


def claim_on_login(sender, request, user, **kwargs):
    if request is not None and settings.LAB_ENABLED:
        claim_session_scenarios(request, user)


def claim_session_scenarios(request, user, only=None):
    """Attach scenarios started anonymously in this browser to the signed-in user, up to their plan's limit."""
    ids = request.session.get('lab_ids')
    if not ids or not user.is_authenticated:
        return
    room = max(0, scenario_limit(user) - user.lab_scenarios.count())
    pending = Scenario.objects.filter(pk__in=ids, owner__isnull=True).order_by('created')
    if only is not None:
        pending = pending.filter(pk=only)
    claimed = set()
    for sc in pending[:room]:
        sc.owner = user
        sc.save(update_fields=['owner'])
        claimed.add(str(sc.pk))
    left = [value for value in ids if value not in claimed]
    if left:
        request.session['lab_ids'] = left
    else:
        request.session.pop('lab_ids', None)


def serialize_item(it):
    d = {f: (float(getattr(it, f)) if getattr(it, f) is not None else None) for f in NUM}
    d.update(id=it.pk, kind=it.kind, name=it.name, frequency=it.frequency, taxed=it.taxed,
             payroll_taxed=it.payroll_taxed, tax_deferred=it.tax_deferred, start_age=it.start_age,
                          start_at_fi=it.start_at_fi, amount_basis=it.amount_basis,             end_mode=it.end_mode, end_age=it.end_age, account_type=it.account_type,
             contribution_type=it.contribution_type, fixed_growth=it.fixed_growth,
             allocation_pct=it.allocation_pct, linked_income=it.linked_income_id,
             savings_level=it.savings_level, priority=it.priority)
    d['section'] = simulation.section(d)
    return d


def _cfg(sc):
    return {'age': sc.age, 'plan_to_age': sc.plan_to_age, 'filing_status': sc.filing_status,
            'state': sc.state, 'seed': sc.id.int % (2 ** 32), 'pre_fi_order': sc.pre_fi_order,
            'withdrawal_order': sc.withdrawal_order, 'rmds': sc.rmds, 'rmd_age': sc.rmd_age}


def state(sc, premium=False, *, retirement_table=False):
    items = [serialize_item(i) for i in sc.items.all()]
    cfg = _cfg(sc)
    return {'scenario': {**{k: cfg[k] for k in ('age', 'plan_to_age', 'filing_status', 'state', 'pre_fi_order',
                                                'withdrawal_order', 'rmds', 'rmd_age')}, 'name': sc.name},
            'items': items, 'premium': premium, 'results': simulation.run(cfg, items, extras=premium, retirement_table=retirement_table),
            'item_cap': None if premium else FREE_ITEM_LIMIT,
            'nl_left': None if premium else max(0, FREE_NL_USES - sc.nl_uses)}


def _state(request, sc):
    return state(sc, user_is_premium(request.user))


def _body(request):
    try:
        data = json.loads(request.body or '{}')
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


@lab_only
@require_POST
def from_plan(request, plan_id):
    """Carry a quick plan's numbers into a new lab scenario."""
    from FIRE.models import Plan
    from FIRE.views import _can_access_plan
    plan = get_object_or_404(Plan, pk=plan_id)
    if not _can_access_plan(request, plan):
        raise Http404
    user = request.user
    signed_in = user.is_authenticated
    if signed_in and user.lab_scenarios.count() >= scenario_limit(user):
        messages.warning(request, 'You have used all of your life plans. Delete one or upgrade to Premium to start another.')
        return redirect('userplans')
    tax = plan.tax_settings or {}
    sc = Scenario.objects.create(
        owner=user if signed_in else None, name=f'{plan.plan_name}'[:60], age=min(max(plan.current_age, 16), 90),
        filing_status=tax.get('filing_status', 'single') if tax.get('filing_status') in ('single', 'married') else 'single')
    last = plan.retirement_age - 1

    def ages(entry):
        start, stop = entry.get('start_age'), entry.get('stop_age')
        start = None if start in (None, 'Current Age') else int(start)
        stop = last if stop in (None, 'Target Retirement Age') else int(stop)
        return start, stop

    first_salary = None
    order = 0
    for inc in plan.incomes or []:
        if inc.get('income_category') == 'One-time':
            continue
        start, stop = ages(inc)
        first = Item.objects.create(
            scenario=sc, kind='income', name=inc.get('income_name', 'Income')[:60], amount=inc['starting_amount'],
            frequency='yearly', growth_pct=inc.get('yearly_change', 0), bonus_pct=inc.get('bonus_rate', 0),
            start_age=start, end_mode='age', end_age=stop, priority=order,
            payroll_taxed=inc.get('income_category') == 'Salary')
        first_salary = first_salary or (first if inc.get('income_category') == 'Salary' else None)
        order += 1
    for exp in plan.expenses or []:
        if exp.get('expense_category') == 'One-time':
            continue
        start, stop = ages(exp)
        to_life = exp.get('stop_age') in (None, 'Target Retirement Age')
        Item.objects.create(
            scenario=sc, kind='expense', name=exp.get('expense_name', 'Expense')[:60], amount=exp['starting_amount'],
            frequency='yearly', growth_pct=exp.get('yearly_change', 0), start_age=start,
            end_mode='life' if to_life else 'age', end_age=None if to_life else stop, priority=order)
        order += 1
    kinds = {'ESRP': ('employer', 'pretax'), 'HSA': ('hsa', 'posttax'), 'IRA': ('ira', 'posttax'),
             'TBA': ('taxable', 'posttax'), 'HYSA': ('cash', 'posttax')}
    savings = plan.savings or []
    if savings and savings[0] == 'Simple':
        accounts = [{'saving_category': 'TBA', 'saving_name': 'Savings',
                     'current_value': savings[1]['simple_net_worth'], 'yearly_growth': savings[1]['simple_yearly_growth']}]
    else:
        accounts = savings[1:]
    for acct in accounts:
        kind, contribution = kinds.get(acct['saving_category'], ('taxable', 'posttax'))
        match = acct.get('employer_contribution_rate', 0) if kind == 'employer' else 0
        Item.objects.create(
            scenario=sc, kind='account', name=acct.get('saving_name', 'Account')[:60], amount=acct['current_value'],
            frequency='yearly', account_type=kind, contribution_type=contribution,
            fixed_growth=True, fixed_growth_pct=acct.get('yearly_growth', 0), priority=order,
            allocation_pct=100 if kind == 'taxable' else 0,
            savings_level='match' if match else ('max' if kind in ('employer', 'ira', 'hsa') else 'none'),
            employer_match_pct=match, linked_income=first_salary if kind == 'employer' else None)
        order += 1
    rebalance(sc)
    if not signed_in:
        remember(request, sc)
    return redirect('lab_scenario', pk=sc.pk)


@lab_only
def home(request):
    error = ''
    user = request.user
    signed_in = user.is_authenticated
    owned = user.lab_scenarios.count() if signed_in else 0
    limit = scenario_limit(user) if signed_in else None
    if request.method == 'POST':
        template = request.POST.get('template', '')
        try:
            age = int(request.POST.get('age', ''))
        except ValueError:
            age = 0
        if signed_in and owned >= limit:
            error = (f'You have used all {limit} of your life plans. Delete one'
                     f'{"" if user_is_premium(user) else " or upgrade to Premium"} to start another.')
        elif template in starters.STARTERS:
            sc = starters.create_from_starter(template, owner=user if signed_in else None)
            if not signed_in:
                remember(request, sc)
            return redirect('lab_scenario', pk=sc.pk)
        elif 16 <= age <= 90:
            first_visit = not request.COOKIES.get('labTourDone') and not (owned if signed_in else request.session.get('lab_ids'))
            owner = user if signed_in else None
            sc = starters.create_tour_sample(age, owner) if first_visit else Scenario.objects.create(age=age, owner=owner)
            if not signed_in:
                remember(request, sc)
            return redirect('lab_scenario', pk=sc.pk)
        else:
            error = 'Enter an age between 16 and 90.'
    return render(request, 'lab/home.html', {'error': error, 'owned': owned, 'limit': limit, 'starters': starters.STARTERS})


def _dashboard(request, sc, *, readonly=False):
    user = request.user
    premium = user_is_premium(sc.owner if readonly else user)
    others = not readonly and user.is_authenticated and Scenario.objects.filter(owner=user).exclude(pk=sc.pk).exists()
    mine = not readonly and user.is_authenticated and sc.owner_id == user.id
    share_url = request.build_absolute_uri(reverse('lab_shared', args=[sc.share_token])) if mine and sc.share_token else ''
    return render(request, 'lab/scenario.html', {
        'sc': sc, 'state': state(sc, premium), 'states': taxes.state_choices(),
                'state_rates': {code: {'name': name, 'rate': rate, 'structure': taxes.state_structure(code)} for code, (name, rate) in taxes.STATE_RATES.items()},
        'detail_tabs': [('income', 'Incomes'), ('expense', 'Expenses'), ('account', 'Accounts')],
        'orders': Scenario.ORDERS,
        'frequencies': [f for f in Item.FREQUENCIES if f[0] != 'once'], 'account_types': Item.ACCOUNT_TYPES,
        'contribution_types': [c for c in Item.CONTRIBUTION_TYPES if c[0] != 'none'],
        'premium': premium, 'mine': mine, 'readonly': readonly, 'share_url': share_url,
        'limit': scenario_limit(user) if user.is_authenticated else None,
        'guide': not readonly and not others and (sc.sample_data or not sc.items.exists()),
        'sample': sc.sample_data and not readonly,
    })


@lab_only
def scenario(request, pk):
    sc = get_scenario(request, pk)
    if sc.owner_id is None and str(sc.pk) in request.session.get('lab_ids', []):
        claim_session_scenarios(request, request.user, only=sc.pk)
        sc.refresh_from_db()
    rebalance(sc)
    return _dashboard(request, sc)


@lab_only
def shared(request, token):
    """Read-only dashboard for anyone holding the plan's share link."""
    sc = get_object_or_404(Scenario.objects.select_related('owner'), share_token=token, owner__isnull=False)
    response = _dashboard(request, sc, readonly=True)
    response['X-Robots-Tag'] = 'noindex, nofollow'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@lab_only
@login_required
@require_POST
def share_settings(request, pk):
    sc = get_scenario(request, pk)
    if sc.owner_id != request.user.id:
        raise Http404
    action = _body(request).get('action')
    if action == 'disable':
        sc.share_token = None
    elif action in ('enable', 'regenerate') and (action == 'regenerate' or not sc.share_token):
        sc.share_token = secrets.token_urlsafe(16)
    sc.save(update_fields=['share_token'])
    url = request.build_absolute_uri(reverse('lab_shared', args=[sc.share_token])) if sc.share_token else ''
    return JsonResponse({'enabled': bool(sc.share_token), 'url': url})

@lab_only
@require_POST
def end_sample(request, pk):
    """End the guide's example data: 'clear' removes the example items, anything else keeps them as the user's own."""
    sc = get_scenario(request, pk)
    if sc.sample_data:
        if _body(request).get('action') == 'clear':
            sc.items.all().delete()
        sc.sample_data = False
        sc.save(update_fields=['sample_data'])
    return JsonResponse(_state(request, sc))


@lab_only
@login_required
def mine(request):
    return redirect('userplans')


@lab_only
@login_required
@require_POST
def rename(request, pk):
    sc = get_scenario(request, pk)
    name = request.POST.get('name', '').strip()[:60]
    if name:
        sc.name = name
        sc.save(update_fields=['name'])
    return redirect('userplans')


@lab_only
@login_required
@require_POST
def duplicate(request, pk):
    sc = get_scenario(request, pk)
    if sc.owner_id != request.user.id:
        raise Http404
    if request.user.lab_scenarios.count() >= scenario_limit(request.user):
        messages.error(request, 'You have used all of your life plans. Delete one'
                       f'{"" if user_is_premium(request.user) else " or upgrade to Premium"} to make a copy.')
        return redirect('userplans')
    suffix = ' (copy)'
    with transaction.atomic():
        copy = Scenario.objects.create(
            owner=sc.owner, name=sc.name[:60 - len(suffix)] + suffix, age=sc.age, plan_to_age=sc.plan_to_age,
            filing_status=sc.filing_status, state=sc.state, pre_fi_order=sc.pre_fi_order,
            withdrawal_order=sc.withdrawal_order, rmds=sc.rmds, rmd_age=sc.rmd_age)
        made = {}
        for old in sc.items.all():
            fields = {f.name: getattr(old, f.name) for f in Item._meta.concrete_fields
                      if f.name not in ('id', 'scenario', 'linked_income', 'created')}
            made[old.pk] = Item.objects.create(scenario=copy, **fields)
        for old in sc.items.exclude(linked_income=None):
            new = made[old.pk]
            new.linked_income = made.get(old.linked_income_id)
            new.save(update_fields=['linked_income'])
    messages.success(request, f'Copied "{sc.name}".')
    return redirect('userplans')


@lab_only
@login_required
@require_POST
def remove(request, pk):
    sc = get_scenario(request, pk)
    if sc.owner_id == request.user.id:
        sc.delete()
        messages.success(request, 'Life plan deleted.')
    return redirect('userplans')


def _export_blocked(request):
    if user_is_premium(request.user):
        return None
    messages.warning(request, 'Exporting a life plan is a Premium feature. Upgrade your account to unlock it.')
    return redirect('myaccount' if request.user.is_authenticated else 'loginuser')


@lab_only
def export_csv(request, pk):
    sc = get_scenario(request, pk)
    blocked = _export_blocked(request)
    if blocked:
        return blocked
    st = state(sc, True)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="fi-planner-scenario.csv"'
    exports.write_csv(response, sc, st['items'], st['results'])
    return response


@lab_only
def export_pdf(request, pk):
    sc = get_scenario(request, pk)
    blocked = _export_blocked(request)
    if blocked:
        return blocked
    st = state(sc, True, retirement_table=True)
    try:
        pdf = exports.build_pdf(sc, st['items'], st['results'])
    except Exception:
        logging.getLogger(__name__).exception('Lab PDF generation failed')
        messages.warning(request, 'Could not create the PDF. Please try again.')
        return redirect('lab_scenario', pk=sc.pk)
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="fi-planner-scenario.pdf"'
    return response


def _item_cap_message():
    return f'Free life plans hold up to {FREE_ITEM_LIMIT} items. Upgrade to Premium to add more.'


@lab_only
@require_POST
def save_item(request, pk, item_pk=None):
    sc = get_scenario(request, pk)
    data = _body(request)
    kind = data.get('kind')
    inst = get_object_or_404(Item, pk=item_pk, scenario=sc) if item_pk else None
    if inst:
        kind = inst.kind
    if kind not in ('income', 'expense', 'account'):
        return JsonResponse({'errors': {'kind': ['Unknown item type.']}}, status=400)
    premium = user_is_premium(request.user)
    if not inst and not premium and sc.items.count() >= FREE_ITEM_LIMIT:
        return JsonResponse({'error': _item_cap_message(), 'upgrade': True}, status=403)
    for opt, label in (('volatility_pct', 'volatility'), ('return_pct', 'average return')):
        if not premium and data.get(opt) not in (None, ''):
            return JsonResponse({'errors': {opt: [f'Custom {label} is a Premium feature.']}}, status=403)
    form = item_form(kind, data, inst, sc)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)
    obj = form.save(commit=False)
    obj.scenario, obj.kind = sc, kind
    if kind == 'account' and obj.contribution_type not in ('pretax', 'posttax'):
        obj.allocation_pct, obj.savings_level = 0, 'none'
    if not inst:
        obj.priority = sc.items.count()
    obj.save()
    rebalance(sc)
    return JsonResponse(_state(request, sc))


@lab_only
@require_POST
def quick_add(request, pk):
    """Plain-English entry: without 'items' it only previews what was understood; with 'items' it saves them."""
    sc = get_scenario(request, pk)
    data = _body(request)
    drafts = data.get('items')
    premium = user_is_premium(request.user)
    if not premium and sc.nl_uses >= FREE_NL_USES:
        return JsonResponse({'error': f'Free accounts can use plain English {FREE_NL_USES} times per life plan. '
                                      'Upgrade to Premium for unlimited use.', 'upgrade': True}, status=403)
    if drafts is None:
        items, notes = nlp.parse(data.get('text'), sc, premium=premium)
        return JsonResponse({'items': items, 'notes': notes})
    if not isinstance(drafts, list) or not drafts or len(drafts) > 12:
        return JsonResponse({'error': 'Nothing to add.'}, status=400)
    room = None if premium else FREE_ITEM_LIMIT - sc.items.count()
    if room is not None and len(drafts) > room:
        msg = _item_cap_message() if room <= 0 else f'This life plan has room for {room} more item(s) on the free plan. Upgrade to Premium for unlimited items.'
        return JsonResponse({'error': msg, 'upgrade': True}, status=403)
    drafts = [d for d in drafts if isinstance(d, dict)]
    drafts.sort(key=lambda d: d.get('kind') != 'income')
    income = sc.items.filter(kind='income').exclude(frequency='once').order_by('created').first()
    added, skipped = 0, []
    for d in drafts:
        kind = d.get('kind')
        if kind not in ('income', 'expense', 'account'):
            continue
        level = d.get('savings_level')
        d = {k: v for k, v in d.items() if k != 'savings_level' and (premium or k not in ('volatility_pct', 'return_pct'))}
        if kind == 'account':
            d['linked_income'] = income.pk if income and d.get('employer_match_pct') else ''
        form = item_form(kind, d, None, sc)
        if not form.is_valid():
            details = ' '.join(str(message) for errors in form.errors.values() for message in errors)
            skipped.append(f"{d.get('name') or kind}: {details}")
            continue
        obj = form.save(commit=False)
        obj.scenario, obj.kind, obj.priority = sc, kind, sc.items.count()
        if kind == 'account':
            if obj.contribution_type in ('pretax', 'posttax') and level in ('match', 'max'):
                obj.savings_level = level if level != 'match' or obj.employer_match_pct else 'none'
            elif obj.contribution_type not in ('pretax', 'posttax'):
                obj.allocation_pct, obj.savings_level = 0, 'none'
        obj.save()
        if kind == 'income' and obj.frequency != 'once' and income is None:
            income = obj
        added += 1
    if not added:
        return JsonResponse({'error': 'Nothing was added. ' + ' '.join(skipped)}, status=400)
    sc.nl_uses += 1
    sc.save(update_fields=['nl_uses'])
    rebalance(sc)
    out = _state(request, sc)
    out.update(added=added, skipped=skipped)
    return JsonResponse(out)


@lab_only
@require_POST
def what_if(request, pk):
    """Live dashboard sliders. Free: retirement age. Premium: also market return and spending."""
    sc = get_scenario(request, pk)
    data = _body(request)
    premium = user_is_premium(request.user)
    try:
        retire = int(data.get('retire_age', sc.age + 1))
        delta = float(data.get('return_delta', 0))
        spend = float(data.get('spend_pct', 0))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Invalid values.'}, status=400)
    if not premium and (delta or spend):
        return JsonResponse({'error': 'Return and spending sliders are a Premium feature.', 'upgrade': True}, status=403)
    if not (sc.age <= retire <= sc.plan_to_age) or not (-4 <= delta <= 4) or not (-30 <= spend <= 30):
        return JsonResponse({'error': 'Values are out of range.'}, status=400)
    items = [serialize_item(i) for i in sc.items.all()]
    if not items:
        return JsonResponse({'fi_age': None, 'success_pct': None})
    cfg = _cfg(sc)
    return JsonResponse(simulation.what_if(cfg, items, retire, delta, spend))


@lab_only
@login_required
def compare(request):
    """Side-by-side view of two or three of the user's life plans (Premium)."""
    if not user_is_premium(request.user):
        messages.warning(request, 'Comparing life plans is a Premium feature. Upgrade your account to unlock it.')
        return redirect('myaccount')
    ids = [i for i in request.GET.getlist('plans') if i]
    try:
        scs = list(Scenario.objects.filter(owner=request.user, pk__in=ids)) if len(ids) <= 3 else []
    except (ValueError, ValidationError):
        scs = []
    if len(scs) < 2:
        messages.warning(request, 'Select two or three life plans to compare.')
        return redirect('userplans')
    rows = []
    for sc in scs:
        st = state(sc, True)
        r = st['results']
        rows.append({
            'sc': sc, 'r': r, 'items': len(st['items']),
            'income': r['income'][0] if r.get('income') else None,
            'expenses': r['expenses'][0] if r.get('expenses') else None,
            'savings_rate': r['savings_rate'][0] if r.get('savings_rate') else None,
            'at_fi': (r['plan'][r['ages'].index(r['fi_age'])] if r.get('fi_age') in r.get('ages', []) else None),
        })
    chart = {'datasets': [{'label': row['sc'].name,
                           'data': [{'x': a, 'y': v} for a, v in zip(row['r']['ages'], row['r'].get('plan', []))]}
                          for row in rows]}
    return render(request, 'lab/compare.html', {'rows': rows, 'chart': chart})


@lab_only
@require_POST
def delete_item(request, pk, item_pk):
    sc = get_scenario(request, pk)
    get_object_or_404(Item, pk=item_pk, scenario=sc).delete()
    rebalance(sc)
    return JsonResponse(_state(request, sc))


@lab_only
@require_POST
def settings_view(request, pk):
    sc = get_scenario(request, pk)
    data = _body(request)
    try:
        age = int(data.get('age', sc.age))
        plan = int(data.get('plan_to_age', sc.plan_to_age))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Invalid ages.'}, status=400)
    if not (16 <= age <= 90 and age + 5 <= plan <= 110):
        return JsonResponse({'error': 'Plan-to age must be at least 5 years past your age (max 110).'}, status=400)
    if data.get('filing_status') in dict(Scenario.FILING):
        sc.filing_status = data['filing_status']
    if data.get('state') in dict(taxes.state_choices()):
        sc.state = data['state']
    orders = dict(Scenario.ORDERS)
    for key in ('pre_fi_order', 'withdrawal_order'):
        if data.get(key) in orders:
            setattr(sc, key, data[key])
    if 'rmds' in data:
        sc.rmds = bool(data['rmds'])
    if 'rmd_age' in data:
        if data['rmd_age'] not in (73, 75):
            return JsonResponse({'error': 'RMDs start at age 73 or 75.'}, status=400)
        sc.rmd_age = data['rmd_age']
    sc.age, sc.plan_to_age = age, plan
    name = str(data.get('name', '')).strip()[:60]
    if name:
        sc.name = name
    sc.save()
    return JsonResponse(_state(request, sc))


@lab_only
@require_POST
def allocate(request, pk):
    """Body (all optional): {order: [ids], levels: {id: none|match|max}, pct: {id: percent}}.
    Taxable-section percentages are always rebalanced to total 100."""
    sc = get_scenario(request, pk)
    raw = _body(request)
    accounts = {str(i.pk): i for i in sc.items.filter(kind='account', contribution_type__in=['pretax', 'posttax'])}
    changed = set()

    order = raw.get('order') if isinstance(raw.get('order'), list) else []
    for n, k in enumerate(str(x) for x in order):
        if k in accounts:
            accounts[k].priority = n
            changed.add(k)

    levels = raw.get('levels') if isinstance(raw.get('levels'), dict) else {}
    for k, v in levels.items():
        if k in accounts and v in ('none', 'match', 'max'):
            accounts[k].savings_level = v
            changed.add(k)

    pct = raw.get('pct') if isinstance(raw.get('pct'), dict) else {}
    anchor = None
    for k, v in pct.items():
        try:
            anchor = (int(k), max(0, min(100, int(v))))
        except (TypeError, ValueError):
            pass

    for k in changed:
        accounts[k].save(update_fields=['priority', 'savings_level'])
    rebalance(sc, anchor)
    return JsonResponse(_state(request, sc))


def rebalance(sc, anchor=None):
    """Keep taxable-account percentages summing to exactly 100.
    anchor=(item_id, pct) pins one account and rescales the others to fill the rest."""
    accts = [i for i in sc.items.filter(kind='account') if simulation.section(serialize_item(i)) == 'taxable']
    if not accts:
        return
    pcts = {a.pk: float(a.allocation_pct) for a in accts}
    if anchor and anchor[0] in pcts:
        pcts[anchor[0]] = float(anchor[1])
        others = [a.pk for a in accts if a.pk != anchor[0]]
        target = 100 - pcts[anchor[0]]
    else:
        others, target = [a.pk for a in accts], 100.0
    if others:
        osum = sum(pcts[k] for k in others)
        for k in others:
            pcts[k] = pcts[k] * target / osum if osum > 0 else target / len(others)
    else:
        pcts[accts[0].pk] = 100.0
    new = {k: int(v) for k, v in pcts.items()}
    new[others[-1] if others else accts[0].pk] += 100 - sum(new.values())
    for a in accts:
        if a.allocation_pct != new[a.pk]:
            a.allocation_pct = new[a.pk]
            a.save(update_fields=['allocation_pct'])
