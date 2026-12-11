from django.conf import settings
from django.db.models import Count, Q, Sum

from .models import PlanAchievement


ITEM_MILESTONES = [(1, 'Fresh Start!'), (5, 'Building Momentum!'), (10, 'Taking Shape!'),
                   (20, 'Big Picture!'), (25, 'Master Planner!')]
WORTH_MILESTONES = [(1000, 'First Steps!'), (10000, 'Double Digits!'), (100000, 'Six Digits'),
                    (500000, 'Halfway There')]


def earned_titles(scenario):
    titles = {f'items-{n}': t for n, t in ITEM_MILESTONES}
    titles.update({f'worth-{n}': t for n, t in WORTH_MILESTONES})
    codes = PlanAchievement.objects.filter(scenario=scenario).values_list('code', flat=True)
    return [titles[c] for c in sorted(codes) if c in titles]


def progress(scenario):
    if scenario.is_alternate or not getattr(settings, 'ACHIEVEMENTS_PREVIEW', False):
        return None
    accounts = Q(kind='account')
    if scenario.sample_data:
        accounts &= Q(added_in_plan=True)
    totals = scenario.items.aggregate(count=Count('pk', filter=Q(added_in_plan=True)),
                                      worth=Sum('amount', filter=accounts))
    return totals['count'], totals['worth'] or 0


def award_crossings(scenario, before):
    if before is None:
        return []
    count, worth = progress(scenario)
    notices = []

    def award(code, title, body):
        if PlanAchievement.objects.get_or_create(scenario=scenario, code=code)[1]:
            notices.append({'title': title, 'body': body})

    for n, title in ITEM_MILESTONES:
        if before[0] < n <= count:
            award(f'items-{n}', title, f"You've added {n} item{'s' if n != 1 else ''} to your plan.")
    for n, title in WORTH_MILESTONES:
        if before[1] <= n < worth:
            award(f'worth-{n}', title, f"Your net worth is over ${n:,}.")
    return notices
