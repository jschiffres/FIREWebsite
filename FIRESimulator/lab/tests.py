import json

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse

from . import nlp, simulation
from .models import Item, Scenario

SC = {'age': 30, 'plan_to_age': 95, 'filing_status': 'single', 'state': 'NONE', 'seed': 1}


def inc(**kw):
    d = dict(id=1, kind='income', name='Job', amount=6000, frequency='monthly', growth_pct=2, bonus_pct=0,
             taxed=True, payroll_taxed=True, tax_deferred=False, start_age=None, end_mode='fi', end_age=None,
             account_type='', contribution_type='posttax', contribution_limit=None, fixed_growth=False,
             fixed_growth_pct=None, allocation_pct=0, savings_level='none', priority=0)
    d.update(kw)
    return d


class SimulationTests(TestCase):
    def test_tax_rate_in_working_withdrawal_and_no_inflow_years(self):
        items = [inc(end_mode='age', end_age=30),
                 inc(id=2, kind='expense', amount=1000, frequency='once', start_age=31),
                 inc(id=3, kind='account', amount=50000, account_type='taxable')]
        r = simulation.run({**SC, 'plan_to_age': 32}, items)
        self.assertAlmostEqual(r['tax_rate'][0], 100 * r['taxes'][0] / r['income'][0], delta=0.06)
        self.assertEqual(r['tax_rate'][1:], [7.5, None])

    def test_auto_brokerage_saved_node_is_account_not_tax(self):
        r = simulation.run(SC, [inc(end_mode='age', end_age=60), inc(id=2, kind='expense', amount=2000)])
        node = 'Taxable brokerage (automatic) (saved)'
        self.assertTrue(any(l[1] == node for l in r['sankey'][0]))
        self.assertEqual(r['node_kinds'][node], 'account')

    def test_empty(self):
        r = simulation.run(SC, [])
        self.assertEqual(r['status'], 'empty')
        self.assertIsNone(r['fi_age'])
        self.assertIsNone(r['rule_success_pct'])

    def test_timeline_odds_model_retirement_at_each_milestone(self):
        items = [inc(), inc(id=2, kind='expense', amount=2500, end_mode='life', growth_pct=2.5),
                 inc(id=3, kind='account', amount=50000, account_type='taxable', allocation_pct=100)]
        r = simulation.run(SC, items, extras=False)
        self.assertNotEqual(r['fi_age'], r['rule_age'])
        for age, pct in [('fi_age', 'success_pct'), ('rule_age', 'rule_success_pct')]:
            ruin = simulation.simulate(SC, items, r[age], 1000, SC['seed'])['ruin']
            self.assertEqual(r[pct], round(100 * (1 - ruin)))
        items[-1]['amount'] = 2000000
        r = simulation.run(SC, items, extras=False)
        self.assertEqual(r['fi_age'], r['rule_age'])
        self.assertEqual(r['success_pct'], r['rule_success_pct'])

    def test_saver_reaches_fi_and_sankey_balances(self):
        items = [inc(), inc(id=2, kind='expense', name='Rent', amount=2500, end_mode='life', growth_pct=2.5),
                 inc(id=3, kind='account', name='Brokerage', amount=50000, account_type='taxable',
                     allocation_pct=100)]
        r = simulation.run(SC, items)
        self.assertIsNotNone(r['fi_age'])
        self.assertGreater(r['fi_age'], 30)
        for links in r['sankey'][:3]:
            into = sum(v for a, b, v in links if b == 'Money in')
            out = sum(v for a, b, v in links if a == 'Money in')
            self.assertAlmostEqual(into, out, delta=10)

    def test_priority_fills_in_order_then_taxable_gets_rest(self):
        items = [inc(), inc(id=2,         kind='expense', name='Rent', amount=1500, end_mode='life'),
                 inc(id=3, kind='account', name='401k', amount=0, account_type='employer',
                     contribution_type='pretax', savings_level='max', priority=1),
                 inc(id=4, kind='account', name='IRA', amount=0, account_type='ira', contribution_type='posttax',
                     savings_level='max', priority=0),
                 inc(id=5, kind='account', name='Brokerage', amount=0, account_type='taxable', allocation_pct=50)]
        cf = simulation.cashflows(SC, items, 60)
        f = cf['factor'][0]
        self.assertAlmostEqual(cf['contrib'][4][0], 7000 * f)
        self.assertAlmostEqual(cf['contrib'][3][0], 23500 * f)
        left = cf['spendable'][0] - (7000 + 23500) * f
        self.assertAlmostEqual(cf['contrib'][5][0], max(left, 0), places=2)
        self.assertAlmostEqual(cf['free'][0], 0, places=1)

    def test_no_employer_match_without_contribution(self):
        for level, expected in (('none', 0), ('match', 3600)):
            items = [inc(amount=6000), inc(id=3, kind='account', name='401k', amount=0, account_type='employer',
                                          contribution_type='pretax', savings_level=level, employer_match_pct=5,
                                          linked_income=1)]
            cf = simulation.cashflows(SC, items, 60)
            self.assertAlmostEqual(cf['employer'][3][0], expected * 0.05 * 20 if level == 'match' else 0, places=1)

    def test_user_limit_is_not_inflated_in_first_year(self):
        items = [inc(), inc(id=3, kind='account', name='HSA', amount=0, account_type='hsa',
                            contribution_type='pretax', savings_level='max', contribution_limit=4500)]
        cf = simulation.cashflows(SC, items, 60)
        self.assertAlmostEqual(cf['contrib'][3][0], 4500)

    def test_account_activity_includes_match_and_final_year_withdrawal_and_growth(self):
        account = inc(id=3, kind='account', amount=10000, account_type='employer', savings_level='match',
                      employer_match_pct=5, linked_income=1, fixed_growth=True, fixed_growth_pct=10)
        items = [inc(end_mode='age', end_age=30), account,
                 inc(id=2, kind='expense', amount=55000, frequency='once', start_age=31, end_mode='life', growth_pct=0)]
        r = simulation.run({**SC, 'plan_to_age': 31}, items)
        row = next(a for a in r['breakdown']['account'] if a['id'] == 3)
        self.assertEqual(row['contributions'], [7200, 0])
        self.assertEqual(r['acct_bal']['3'][1], [10000, 18920])
        self.assertEqual(row['balances'][:2], [10000, 18920])
        self.assertAlmostEqual(row['balances'][-1], (18920 - row['withdrawals'][1]) * 1.1, delta=0.01)

    def test_plan_path_draws_cash_then_ira_each_year(self):
        items = [inc(id=1, kind='expense', amount=1000, frequency='yearly', end_mode='life', growth_pct=0),
                 inc(id=2, kind='account', amount=2200, account_type='cash', fixed_growth=True, fixed_growth_pct=0),
                 inc(id=3, kind='account', amount=10000, account_type='ira', fixed_growth=True, fixed_growth_pct=0)]
        out = simulation.simulate({**SC, 'plan_to_age': 32, 'rmds': False}, items, 30, 1, 1, detail=True,
                                  account_activity=True, deterministic=True)
        cash, ira = out['activity'][2], out['activity'][3]
        for t, draw in enumerate(ira['withdrawals']):
            self.assertAlmostEqual(draw + cash['withdrawals'][t], 1000, delta=0.01)
            self.assertAlmostEqual(ira['balances'][t] - ira['balances'][t + 1], draw, delta=0.011)

    def test_plan_uses_mean_return_and_rmds_move_money_to_taxable(self):
        items = [inc(id=3, kind='account', amount=100000, account_type='ira', contribution_type='pretax', fixed_growth=True, fixed_growth_pct=0),
                 inc(id=4, kind='account', amount=0, account_type='taxable', fixed_growth=True, fixed_growth_pct=0)]
        sc = {**SC, 'age': 74, 'plan_to_age': 78, 'rmds': True, 'rmd_age': 75}
        on = simulation.simulate(sc, items, 74, 1, 1, detail=True, account_activity=True, deterministic=True)
        off = simulation.simulate({**sc, 'rmds': False}, items, 74, 1, 1, detail=True, account_activity=True,
                                  deterministic=True)
        self.assertEqual(sum(off['rmd']), 0)
        self.assertGreater(on['rmd'][1], 0)
        self.assertLess(on['activity'][3]['balances'][-1], off['activity'][3]['balances'][-1])
        self.assertGreater(on['activity'][4]['balances'][-1], 0)

    def test_deferred_first_order_draws_ira_before_taxable(self):
        items = [inc(id=1, kind='expense', amount=1000, frequency='yearly', end_mode='life', growth_pct=0),
                 inc(id=2, kind='account', amount=5000, account_type='taxable', fixed_growth=True, fixed_growth_pct=0),
                 inc(id=3, kind='account', amount=50000, account_type='ira', contribution_type='pretax', fixed_growth=True, fixed_growth_pct=0)]
        sc = {**SC, 'plan_to_age': 31, 'rmds': False}
        std = simulation.simulate(sc, items, 30, 1, 1, detail=True, account_activity=True, deterministic=True)
        alt = simulation.simulate({**sc, 'withdrawal_order': 'deferred_first'}, items, 30, 1, 1, detail=True,
                                  account_activity=True, deterministic=True)
        self.assertGreater(std['activity'][2]['withdrawals'][1], 0)
        self.assertEqual(alt['activity'][2]['withdrawals'][1], 0)
        self.assertGreater(alt['activity'][3]['withdrawals'][1], 0)
    def test_amount_basis_controls_inflation_before_future_start(self):
        base = dict(kind='expense', amount=1000, frequency='yearly', start_age=40, end_mode='life', growth_pct=3)
        today = simulation.cashflows(SC, [inc(), inc(id=2, **base)], 60)
        future = simulation.cashflows(SC, [inc(), inc(id=2, amount_basis='future', **base)], 60)
        i = list(today['ages']).index(40)
        self.assertAlmostEqual(today['expenses'][i], 1000 * 1.03 ** 10, places=2)
        self.assertAlmostEqual(future['expenses'][i], 1000, places=2)
        self.assertAlmostEqual(future['expenses'][i + 1], 1030, places=2)

    def test_start_at_fi_expense_only_after_fi(self):
        items = [inc(), inc(id=2, kind='expense', name='Insurance', amount=500, end_mode='life', start_at_fi=True)]
        cf = simulation.cashflows(SC, items, 40)
        ages = cf['ages']
        self.assertEqual(cf['expenses'][ages < 40].sum(), 0)
        self.assertGreater(cf['expenses'][ages == 40][0], 0)

    def test_run_chart_series_lengths(self):
        items = [inc(), inc(id=2, kind='expense', name='Life', amount=2000, end_mode='life')]
        r = simulation.run(SC, items, retirement_table=True)
        n = len(r['ages'])
        for key in ('income', 'expenses', 'taxes', 'savings_rate'):
            self.assertEqual(len(r[key]), n)
        self.assertTrue(r['retire_options'])
        self.assertTrue(all(0 <= o['success'] <= 100 for o in r['retire_options']))

    def test_dashboard_breakdown_uses_projected_yearly_flows(self):
        items = [inc(bonus_pct=10), inc(id=2, kind='income', name='Job', amount=5000, frequency='once',
                                         start_age=37, growth_pct=0, end_mode='life'),
                 inc(id=3, kind='expense', amount=2000, start_age=36, end_mode='life')]
        r = simulation.run(SC, items)
        detail = r['breakdown']
        salary, gift = detail['income']
        self.assertNotEqual(salary['label'], gift['label'])
        self.assertEqual(salary['values'][0], 6000 * 12 * 1.1)
        self.assertEqual(sum(gift['values']), gift['values'][r['ages'].index(37)])
        self.assertEqual(sum(gift['values']), 5000)
        self.assertEqual(detail['expense'][0]['values'][0], 0)
        for value, total in zip(detail['expense'][0]['values'], r['expenses'], strict=True):
            self.assertAlmostEqual(value, total, delta=0.5)
        self.assertTrue(all(str(row['id']) in r['acct_bal'] for row in detail['account']))
        self.assertEqual(r['retire_options'], [])

    def test_no_savings_never_fi(self):
        items = [inc(), inc(id=2, kind='expense', name='Life', amount=6000, end_mode='life')]
        self.assertIsNone(simulation.run(SC, items)['fi_age'])


class StateTaxStructureTests(SimpleTestCase):
    def test_structure_groups(self):
        from FIRE import taxes
        none = 'AK FL NV NH SD TN TX WA WY'.split()
        flat = 'AZ CO GA ID IL IN IA KY LA MI MS NC PA UT'.split()
        for code in taxes.STATE_RATES:
            expected = 'none' if code in none else 'flat' if code in flat else 'graduated'
            self.assertEqual(taxes.state_structure(code), expected, code)
            self.assertEqual(taxes.state_rate(code) == 0, code in none, code)
        self.assertEqual(taxes.state_rate('CO'), 4.4)
        self.assertEqual(taxes.state_structure('NONE'), 'none')


class PlainEnglishTests(SimpleTestCase):
    def test_similar_words_can_describe_different_items(self):
        examples = [
            ('I collect $900 a month in rent', 'income', 'Rental income', 900, 'monthly', None),
            ('I pay 900 a month in rent from checking', 'expense', 'Rent', 900, 'monthly', None),
            ('My partner is paid $1,850 every other week', 'income', 'Salary (partner)', 1850, 'biweekly', None),
            ('My salary is $80k a year, paid biweekly', 'income', 'Salary', 80000, 'yearly', None),
            ('My pension pays me $2k monthly starting at 65', 'income', 'Pension', 2000, 'monthly', 65),
            ('My 529 has $24,000 for college', 'account', '529 plan', 24000, 'yearly', None),
            ('My savings balance is $401k', 'account', 'Cash savings', 401000, 'yearly', None),
            ('College tuition costs $2,400 per quarter', 'expense', 'Education', 2400, 'quarterly', None),
            ('I will pay $24k for college at age 55', 'expense', 'Education', 24000, 'once', 55),
            ("When I'm 60, I'll sell my house for $250k", 'income', 'Home sale proceeds', 250000, 'once', 60),
            ('In 5 years I plan to buy a car for $25k', 'expense', 'Car purchase', 25000, 'once', 35),
            ('In five years I plan to sell a boat for $12k', 'income', 'Sale proceeds', 12000, 'once', 35),
        ]
        for text, kind, name, amount, frequency, start in examples:
            with self.subTest(text=text):
                items, notes = nlp.parse(text, Scenario(age=30))
                self.assertEqual(notes, [])
                item, = items
                self.assertEqual((item['kind'], item['name'], item['amount'], item['frequency'], item.get('start_age')),
                                 (kind, name, amount, frequency, start))

    def test_unclear_amounts_and_unscheduled_events_do_not_become_salary(self):
        for text, hint in [('$700', 'whether'), ('My 401(k) matches 5%', 'percentage'),
                           ('I contribute $300 a month to my IRA', 'balance'), ('I will inherit $40k', 'when'),
                           ('A $20k wedding at age 25', 'between 31 and 94'),
                           ('I earn $20 per hour', 'hourly'), ('My mortgage balance is $320k', 'payment'),
                           ("I don't earn $75k", 'leave out')]:
            with self.subTest(text=text):
                items, notes = nlp.parse(text, Scenario(age=30))
                self.assertEqual(items, [])
                self.assertIn(hint, notes[0])


class ViewTests(TestCase):
    def setUp(self):
        self.sc = Scenario.objects.create(age=30)

    def post(self, name, body, **kw):
        return self.client.post(reverse(name, kwargs={'pk': self.sc.pk, **kw}), json.dumps(body),
                                content_type='application/json')

    @override_settings(ACHIEVEMENTS_PREVIEW=True)
    def test_account_milestones_use_current_balances_and_do_not_repeat(self):
        account = dict(kind='account', name='Cash', amount='1000', account_type='cash', contribution_type='dormant')
        data = self.post('lab_item_add', account).json()
        self.assertEqual([a['title'] for a in data['achievements']], ['Fresh Start!'])
        pk = data['items'][0]['id']
        data = self.post('lab_item_edit', dict(account, amount='500000.01'), item_pk=pk).json()
        self.assertEqual([a['title'] for a in data['achievements']],
                         ['First Steps!', 'Double Digits!', 'Six Digits', 'Halfway There'])
        self.post('lab_item_delete', {}, item_pk=pk)
        self.assertEqual(self.post('lab_item_add', dict(account, amount='600000')).json()['achievements'], [])
        self.sc = Scenario.objects.create(age=30)
        self.assertEqual(len(self.post('lab_item_add', account).json()['achievements']), 1)

    @override_settings(ACHIEVEMENTS_PREVIEW=True)
    def test_bulk_add_crosses_item_milestones_without_counting_income_as_wealth(self):
        from unittest.mock import patch
        job = dict(kind='income', name='Job', amount='110000', frequency='yearly', end_mode='fi',
                   growth_pct=0, bonus_pct=0)
        with patch('lab.views.user_is_premium', return_value=True):
            preview = self.post('lab_quick_add', {'text': 'I earn $50,000 a year.'}).json()
            self.assertNotIn('achievements', preview)
            for added, expected in [(10, [1, 5, 10]), (10, [20]), (5, [25])]:
                data = self.post('lab_quick_add', {'items': [job] * added}).json()
                self.assertEqual([a['body'].split()[2] for a in data['achievements']], list(map(str, expected)))

    @override_settings(ACHIEVEMENTS_PREVIEW=True)
    def test_tour_examples_do_not_count_as_user_additions(self):
        response = self.client.post(reverse('lab_home'), {'age': 35})
        self.sc = Scenario.objects.get(pk=resolve(response.url).kwargs['pk'])
        self.assertTrue(self.sc.sample_data)
        data = self.post('lab_item_add', dict(kind='account', name='Savings', amount='1001',
                                             account_type='cash', contribution_type='dormant')).json()
        self.assertEqual([a['title'] for a in data['achievements']], ['Fresh Start!', 'First Steps!'])

    def test_flow(self):
        self.client.cookies['labTourDone'] = '1'
        r = self.client.post(reverse('lab_home'), {'age': 35})
        self.assertEqual(r.status_code, 302)
        self.sc = Scenario.objects.get(pk=resolve(r.url).kwargs['pk'])
        self.assertEqual(self.client.get(r.url).status_code, 200)
        r = self.post('lab_item_add', {'kind': 'income', 'name': 'Job', 'amount': '5000', 'frequency': 'monthly',
                                       'growth_pct': '2', 'bonus_pct': '0', 'taxed': True, 'payroll_taxed': True,
                                       'end_mode': 'fi'})
        self.assertEqual(r.status_code, 200)
        item = r.json()['items'][0]
        r = self.post('lab_item_edit', {'name': 'Job 2', 'amount': '6000', 'frequency': 'monthly', 'growth_pct': '2',
                                        'bonus_pct': '0', 'end_mode': 'age', 'end_age': '40'}, item_pk=item['id'])
        self.assertEqual(r.json()['items'][0]['name'], 'Job 2')
        r = self.post('lab_item_add', {'kind': 'income', 'name': 'x', 'amount': '1', 'frequency': 'monthly',
                                       'growth_pct': '0', 'bonus_pct': '0', 'end_mode': 'age'})
        self.assertEqual(r.status_code, 400)
        r = self.post('lab_item_delete', {}, item_pk=item['id'])
        self.assertEqual(r.json()['items'], [])

    def test_age_bounds_and_employer_match(self):
        base = {'kind': 'income', 'name': 'Job', 'amount': '5000', 'frequency': 'biannual', 'growth_pct': '0',
                'bonus_pct': '0', 'end_mode': 'age'}
        for extra in ({'start_age': 30, 'end_age': 40}, {'end_age': 95}, {'start_age': 40, 'end_age': 35}):
            self.assertEqual(self.post('lab_item_add', {**base, **extra}).status_code, 400, extra)
        r = self.post('lab_item_add', {**base, 'start_age': 31, 'end_age': 94})
        self.assertEqual(r.status_code, 200)
        income_id = r.json()['items'][0]['id']
        acct = {'kind': 'account', 'name': '401k', 'amount': '0', 'account_type': 'employer',
                'contribution_type': 'pretax', 'employer_match_pct': '5'}
        self.assertEqual(self.post('lab_item_add', acct).status_code, 400)
        r = self.post('lab_item_add', {**acct, 'linked_income': income_id})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['items'][1]['linked_income'], income_id)

    @override_settings(LAB_ENABLED=False)
    def test_disabled_404(self):
        self.assertEqual(self.client.get(reverse('lab_home')).status_code, 404)

    def test_plain_english_preview_then_save(self):
        text = ('I currently make $75k a year with a 8% bonus. I have $85k in my 401k with a 4% employer match, '
                '$20k in a Roth IRA. Rent is $1,800 a month')
        r = self.post('lab_quick_add', {'text': text})
        self.assertEqual(r.status_code, 200)
        drafts = r.json()['items']
        self.assertEqual([d['kind'] for d in drafts], ['income', 'account', 'account', 'expense'])
        self.assertEqual(Item.objects.count(), 0)
        r = self.post('lab_quick_add', {'items': drafts})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['added'], 4)
        items = {i['name']: i for i in r.json()['items']}
        self.assertEqual(items['Salary']['bonus_pct'], 8)
        self.assertEqual(items['401(k)']['linked_income'], items['Salary']['id'])
        self.assertEqual(items['401(k)']['savings_level'], 'match')
        self.assertEqual(items['Rent']['amount'], 1800)

    def test_mixed_description_previews_and_saves_events_once(self):
        text = ("I'll inherit $25k at age 55. My 401(k) balance is $82,500 with a 4% match. "
                "I earn $75k and spend 85.50 a week on groceries and at age 40, I'll spend $30k on a wedding. "
                "I want to buy a house for $350k.")
        result = self.post('lab_quick_add', {'text': text}).json()
        drafts = result['items']
        self.assertEqual(len(result['notes']), 1)
        self.assertIn('when', result['notes'][0])
        self.assertEqual([(i['kind'], i['frequency'], i['amount']) for i in drafts],
                         [('income', 'once', 25000), ('account', 'yearly', 82500), ('income', 'yearly', 75000),
                          ('expense', 'weekly', 85.50), ('expense', 'once', 30000)])
        self.assertFalse(self.sc.items.exists())
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.nl_uses, 0)
        saved = self.post('lab_quick_add', {'items': drafts}).json()
        self.assertEqual((saved['added'], saved['skipped']), (5, []))
        inheritance = self.sc.items.get(name='Inheritance')
        self.assertEqual((inheritance.frequency, inheritance.start_age, inheritance.taxed), ('once', 55, False))
        self.assertEqual(self.sc.items.get(name='Wedding').start_age, 40)
        self.assertEqual(self.sc.items.get(kind='account').linked_income.name, 'Salary')
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.nl_uses, 1)

    def test_match_cannot_use_an_inheritance_as_salary(self):
        drafts = self.post('lab_quick_add', {'text': 'I will inherit $10k at 40. My 401k holds $80k with a 3% match.'}).json()['items']
        rejected = self.post('lab_quick_add', {'items': [drafts[1]]})
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('401(k)', rejected.json()['error'])
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.nl_uses, 0)
        saved = self.post('lab_quick_add', {'items': drafts}).json()
        self.assertEqual(saved['added'], 1)
        self.assertIn('which income', saved['skipped'][0])
        self.assertEqual(self.sc.items.get().name, 'Inheritance')


class OwnershipAndPremiumTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from FIRE.models import Profile
        self.User, self.Profile = User, Profile
        self.u = User.objects.create_user('a', 'a@example.com', 'pw-12345-xyz')
        self.o = User.objects.create_user('b', 'b@example.com', 'pw-12345-xyz')

    def premium(self, user):
        self.Profile.objects.update_or_create(user=user, defaults={'is_premium': True, 'email_verified': True})

    def test_owner_only_access(self):
        sc = Scenario.objects.create(age=30, owner=self.u)
        self.client.force_login(self.o)
        self.assertEqual(self.client.get(reverse('lab_scenario', args=[sc.pk])).status_code, 404)
        self.client.force_login(self.u)
        self.assertEqual(self.client.get(reverse('lab_scenario', args=[sc.pk])).status_code, 200)

    def test_share_link_lifecycle(self):
        sc = Scenario.objects.create(age=30, owner=self.u)
        post = lambda a, user=self.u: (self.client.force_login(user), self.client.post(
            reverse('lab_share', args=[sc.pk]), json.dumps({'action': a}), content_type='application/json'))[1]
        self.assertEqual(post('enable', self.o).status_code, 404)
        sc.refresh_from_db()
        self.assertIsNone(sc.share_token)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('lab_shared', args=['nope'])).status_code, 404)
        old = post('enable').json()['url']
        self.client.logout()
        r = self.client.get(old)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Shared plan')
        self.assertNotContains(r, 'id="shareBox"')
        self.assertEqual(r['X-Robots-Tag'], 'noindex, nofollow')
        new = post('regenerate').json()['url']
        self.client.logout()
        self.assertEqual(self.client.get(old).status_code, 404)
        self.assertEqual(self.client.get(new).status_code, 200)
        self.assertFalse(post('disable').json()['enabled'])
        self.client.logout()
        self.assertEqual(self.client.get(new).status_code, 404)
        # shared viewers cannot write
        self.client.force_login(self.o)
        self.assertEqual(self.client.post(reverse('lab_settings', args=[sc.pk]), '{}', content_type='application/json').status_code, 404)

    def test_withdrawal_preferences_save_and_validate(self):
        self.client.force_login(self.u)
        sc = Scenario.objects.create(age=30, owner=self.u)
        url = reverse('lab_settings', args=[sc.pk])
        r = self.client.post(url, {'withdrawal_order': 'deferred_first', 'rmds': False, 'rmd_age': 73},
                             content_type='application/json')
        self.assertEqual(r.status_code, 200)
        sc.refresh_from_db()
        self.assertEqual((sc.withdrawal_order, sc.rmds, sc.rmd_age), ('deferred_first', False, 73))
        self.assertEqual(self.client.post(url, {'rmd_age': 60}, content_type='application/json').status_code, 400)
        self.client.post(url, {'pre_fi_order': 'bogus'}, content_type='application/json')
        sc.refresh_from_db()
        self.assertEqual(sc.pre_fi_order, 'standard')
        sc.delete()

    def test_free_limit_and_premium(self):
        self.client.force_login(self.u)
        self.assertEqual(self.client.post(reverse('lab_home'), {'age': 30}).status_code, 302)
        r = self.client.post(reverse('lab_home'), {'age': 30})
        self.assertRedirects(r, reverse('lab_scenario', args=[self.u.lab_scenarios.get().pk]), fetch_redirect_response=False)
        self.assertEqual(self.u.lab_scenarios.count(), 1)
        self.premium(self.u)
        self.assertEqual(self.client.post(reverse('lab_home'), {'age': 30}).url, r.url)
        self.assertEqual(self.u.lab_scenarios.count(), 1)

    def test_claim_session_scenario_on_login(self):
        self.client.post(reverse('lab_home'), {'age': 33})
        sc = Scenario.objects.get()
        self.assertIsNone(sc.owner)
        self.client.force_login(self.u)
        self.assertRedirects(self.client.get(reverse('lab_home')), reverse('lab_scenario', args=[sc.pk]))
        sc.refresh_from_db()
        self.assertEqual(sc.owner, self.u)

    def test_deleting_only_plan_leaves_free_slot_with_pending_browser_plan(self):
        owned = Scenario.objects.create(age=30, owner=self.u)
        self.client.post(reverse('lab_home'), {'age': 35})
        draft = Scenario.objects.get(owner=None)
        self.client.force_login(self.u)
        self.client.get(reverse('userplans'))
        response = self.client.post(reverse('lab_remove', args=[owned.pk]), follow=True)
        self.assertContains(response, 'Start your main plan here')
        self.assertFalse(Scenario.objects.filter(pk=owned.pk).exists())
        self.assertRedirects(self.client.get(reverse('userplans')), reverse('myaccount') + '#premium', fetch_redirect_response=False)
        draft.refresh_from_db()
        self.assertIsNone(draft.owner)
        self.client.post(reverse('lab_home'), {'age': 42})
        self.assertEqual(self.u.lab_scenarios.get().age, 42)

    def test_duplicate_copies_items_and_respects_limit(self):
        sc = Scenario.objects.create(age=30, owner=self.u, name='Base')
        inc = Item.objects.create(scenario=sc, kind='income', name='Job', amount=5000)
        Item.objects.create(scenario=sc, kind='account', name='401k', amount=1000, account_type='employer', linked_income=inc)
        self.client.force_login(self.u)
        self.client.post(reverse('lab_duplicate', args=[sc.pk]))
        self.assertEqual(self.u.lab_scenarios.count(), 1)  # free limit
        self.premium(self.u)
        self.client.post(reverse('lab_duplicate', args=[sc.pk]))
        copy = self.u.lab_scenarios.exclude(pk=sc.pk).get()
        self.assertTrue(copy.is_alternate)
        self.assertEqual(copy.name, 'Base (copy)')
        acct = copy.items.get(kind='account')
        self.assertEqual(copy.items.count(), 2)
        self.assertEqual(acct.linked_income.scenario_id, copy.pk)
        self.assertEqual(sc.items.count(), 2)
        self.assertContains(self.client.get(reverse('lab_mine')), 'Base (copy)')
        alt_url = reverse('lab_scenario', args=[copy.pk])
        self.assertContains(self.client.get(alt_url), 'Scenario workspace')
        self.assertNotContains(self.client.get(alt_url), 'id="scenario-tab"')
        self.assertRedirects(self.client.get(reverse('lab_home')), reverse('lab_scenario', args=[sc.pk]))
        self.client.post(reverse('lab_settings', args=[copy.pk]), {'age': 40}, content_type='application/json')
        sc.refresh_from_db()
        self.assertEqual(sc.age, 30)
        self.Profile.objects.filter(user=self.u).update(is_premium=False)
        self.assertRedirects(self.client.get(alt_url), reverse('myaccount') + '#premium', fetch_redirect_response=False)
        self.assertEqual(self.client.post(reverse('lab_settings', args=[copy.pk]), {'age': 45},
                                          content_type='application/json').status_code, 404)
        self.client.force_login(self.o)
        self.assertEqual(self.client.post(reverse('lab_duplicate', args=[sc.pk])).status_code, 404)

    def test_mine_requires_login(self):
        self.assertEqual(self.client.get(reverse('lab_mine')).status_code, 302)

    def test_scenario_table_keeps_main_separate_and_selectable(self):
        self.premium(self.u)
        self.client.force_login(self.u)
        main = Scenario.objects.create(age=30, owner=self.u, name='Main')
        url = reverse('lab_mine')
        self.assertContains(self.client.get(url), 'No alternate scenarios yet')
        alt = Scenario.objects.create(age=30, owner=self.u, name='Retire early', is_alternate=True)
        before, table = self.client.get(url).content.decode().split('<table ', 1)
        self.assertIn(f'name="plans" value="{main.pk}"', before)
        table = table.split('</table>', 1)[0]
        self.assertNotIn(str(main.pk), table)
        self.assertIn(f'name="plans" value="{alt.pk}"', table)
        for route in ('lab_scenario', 'lab_rename', 'lab_remove'):
            self.assertIn(reverse(route, args=[alt.pk]), table)
        self.assertNotIn('confirm(', table)
        self.assertNotContains(self.client.get(url), 'Previously saved quick plans')

    def test_guest_returns_to_same_main_without_overwriting_existing_account_main(self):
        guest = self.client.post(reverse('lab_home'), {'age': 38})
        self.assertContains(self.client.get(guest.url), 'Leave your dashboard?')
        self.assertEqual(self.client.post(reverse('lab_home'), {'age': 55}).url, guest.url)
        self.assertEqual(self.client.get(reverse('lab_home')).url, guest.url)
        main = Scenario.objects.create(owner=self.u, age=45)
        self.premium(self.u)
        self.client.force_login(self.u)
        self.assertRedirects(self.client.get(guest.url), reverse('lab_scenario', args=[main.pk]))
        self.assertEqual(self.u.lab_scenarios.count(), 1)
        self.assertEqual(Scenario.objects.filter(owner=None).get().age, 38)

    def test_guest_signup_keeps_the_same_plan_and_dismisses_leave_prompt(self):
        guest = self.client.post(reverse('lab_home'), {'age': 38})
        plan = Scenario.objects.get(pk=resolve(guest.url).kwargs['pk'])
        item = Item.objects.create(scenario=plan, kind='expense', name='Housing', amount=950)
        self.assertContains(self.client.get(guest.url), 'Sign up and keep my plan')
        self.client.post(reverse('signupuser'), {'email': 'newowner@example.test',
                         'password1': 'Str0ng-pass-99!', 'password2': 'Str0ng-pass-99!'})
        plan.refresh_from_db()
        self.assertEqual(plan.owner.email, 'newowner@example.test')
        self.assertEqual(plan.items.get(pk=item.pk).amount, 950)
        self.assertEqual(self.client.get(reverse('lab_home')).url, guest.url)
        self.assertNotContains(self.client.get(guest.url), 'id="guestLeave"')

    def test_extras_stripped_for_free(self):
        sc = Scenario.objects.create(age=30, owner=self.u)
        self.client.force_login(self.u)
        body = json.dumps({'kind': 'income', 'name': 'Job', 'amount': '9000', 'frequency': 'monthly',
                           'growth_pct': '0', 'bonus_pct': '0', 'taxed': True, 'payroll_taxed': True, 'end_mode': 'fi'})
        r = self.client.post(reverse('lab_item_add', args=[sc.pk]), body, content_type='application/json')
        res = r.json()['results']
        self.assertEqual(res['retire_options'], [])
        self.assertEqual(res['acct_bal'], {})
        self.assertEqual(res['breakdown']['account'], [])
        self.assertEqual([r['label'] for r in res['breakdown']['income']], ['Job'])
        self.assertIsNone(res['tax_receipt'])

    def test_exports_gated(self):
        sc = Scenario.objects.create(age=30, owner=self.u)
        self.client.force_login(self.u)
        for name in ('lab_export_csv', 'lab_export_pdf'):
            self.assertEqual(self.client.get(reverse(name, args=[sc.pk])).status_code, 302)
        self.premium(self.u)
        from .models import Item
        Item.objects.create(scenario=sc, kind='income', name='Job', amount=9000, frequency='monthly')
        Item.objects.create(scenario=sc, kind='expense', name='Rent', amount=2000, frequency='monthly')
        r = self.client.get(reverse('lab_export_csv', args=[sc.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Job', r.content)
        r = self.client.get(reverse('lab_export_pdf', args=[sc.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))

class AutoBrokerageTests(TestCase):
    def test_leftover_savings_are_invested_without_taxable_account(self):
        from .models import Item  # noqa: F401
        items = [inc(id=1, amount=150000), {**inc(id=2), 'kind': 'expense', 'amount': 40000, 'end_mode': 'life',
                                            'name': 'Rent'}]
        r = simulation.run(SC, items)
        self.assertEqual(r['unallocated_now'], 0)
        self.assertTrue(any('automatic taxable brokerage' in n for n in r['notes']))

    def test_one_off_income_does_not_zero_magic_number(self):
        items = [inc(id=1, amount=100000), {**inc(id=2), 'kind': 'expense', 'amount': 40000, 'end_mode': 'life',
                                            'name': 'Rent'},
                 {**inc(id=3), 'name': 'Gift', 'amount': 500000, 'start_age': 40, 'end_mode': 'age', 'end_age': 40}]
        r = simulation.run(SC, items)
        self.assertTrue(all(m > 0 for m in r['magic']))

class WithdrawalTests(TestCase):
    def test_pretax_withdrawals_are_fully_funded_and_magic_is_25x(self):
        items = [inc(id=1, name='Salary', amount=75000, frequency='yearly', growth_pct=5, end_mode='fi'),
                 inc(id=2, name='Bills', amount=62000, frequency='yearly', kind='expense', growth_pct=2.5, end_mode='life'),
                 inc(id=3, name='401k', amount=75000, kind='account', account_type='employer', contribution_type='pretax', savings_level='max'),
                 inc(id=4, name='Inv', amount=50000, kind='account', account_type='taxable', contribution_type='posttax', allocation_pct=100)]
        r = simulation.run(SC, items)
        self.assertEqual(r['magic'][0], 62000 * 25)
        self.assertLessEqual(r['fi_age'], 72)

class RefundConvergenceTests(TestCase):
    def test_max_401k_leaves_nothing_unallocated_when_savings_below_limit(self):
        for expense in (52000, 55000, 57000):
            items = [inc(id=1, name='Salary', amount=75000, frequency='yearly', growth_pct=5, end_mode='fi'),
                     inc(id=2, name='Bills', amount=expense, frequency='yearly', kind='expense', end_mode='life'),
                     inc(id=3, name='401k', amount=0, kind='account', account_type='employer',
                         contribution_type='pretax', savings_level='max')]
            r = simulation.run(SC, items)
            self.assertEqual(r['unallocated_now'], 0, expense)


@override_settings(LAB_ENABLED=True)
class StarterTests(TestCase):
    def test_every_starter_builds_and_runs(self):
        from . import starters
        from .views import state
        for key in starters.STARTERS:
            r = self.client_class().post(reverse('lab_home'), {'template': key})
            self.assertEqual(r.status_code, 302, key)
            sc = Scenario.objects.latest('created')
            self.assertTrue(sc.items.exists())
            res = state(sc)['results']
            self.assertIsNotNone(res['fi_age'], key)
            self.assertEqual(round(sum(i.allocation_pct for i in sc.items.filter(account_type='taxable'))), 100)
            match = sc.items.filter(employer_match_pct__gt=0)
            self.assertTrue(all(m.linked_income_id for m in match), key)

    def test_unknown_template_falls_back_to_age_error(self):
        r = self.client.post(reverse('lab_home'), {'template': 'nope'})
        self.assertEqual(r.status_code, 200)


@override_settings(LAB_ENABLED=True)
class TourSampleTests(TestCase):
    def _new(self, client=None, age=34):
        c = client or self.client
        r = c.post(reverse('lab_home'), {'age': age})
        self.assertEqual(r.status_code, 302)
        return Scenario.objects.get(pk=resolve(r.url).kwargs['pk'])

    def test_first_visit_gets_sample_items_and_guide(self):
        sc = self._new()
        self.assertEqual(sc.name, 'My Plan')
        self.assertTrue(sc.sample_data)
        self.assertEqual(sc.items.count(), 5)
        page = self.client.get(reverse('lab_scenario', args=[sc.pk])).content.decode()
        self.assertIn('id="guideBubble"', page)
        self.assertIn('const SAMPLE = true', page)

    def test_no_sample_for_templates_second_plan_or_finished_guide(self):
        self.client.post(reverse('lab_home'), {'template': 'single'})
        sc = Scenario.objects.latest('created')
        self.assertFalse(sc.sample_data)
        self.assertNotIn('id="guideBubble"', self.client.get(reverse('lab_scenario', args=[sc.pk])).content.decode())
        self.assertFalse(self._new().sample_data)  # already has a plan in this session
        other = self.client_class()
        other.cookies['labTourDone'] = '1'
        self.assertFalse(self._new(other).sample_data)

    def test_clear_and_keep_examples(self):
        sc = self._new()
        r = self.client.post(reverse('lab_sample', args=[sc.pk]), json.dumps({'action': 'clear'}), content_type='application/json')
        self.assertEqual(r.status_code, 200)
        sc.refresh_from_db()
        self.assertFalse(sc.sample_data)
        self.assertFalse(sc.items.exists())

        c = self.client_class()
        sc2 = self._new(c)
        c.post(reverse('lab_sample', args=[sc2.pk]), json.dumps({'action': 'keep'}), content_type='application/json')
        sc2.refresh_from_db()
        self.assertFalse(sc2.sample_data)
        self.assertEqual(sc2.items.count(), 5)

    def test_clear_cannot_wipe_real_plan(self):
        sc = self.client.post(reverse('lab_home'), {'template': 'single'}) and Scenario.objects.latest('created')
        n = sc.items.count()
        self.client.post(reverse('lab_sample', args=[sc.pk]), json.dumps({'action': 'clear'}), content_type='application/json')
        self.assertEqual(sc.items.count(), n)


@override_settings(LAB_ENABLED=True)
class IntegrationTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.u = User.objects.create_user('ia', 'ia@example.com', 'pw12345!x')

    def test_home_page_offers_lab_for_anonymous_and_signed_in(self):
        for signed_in in (False, True):
            body = self.client.get(reverse('landing'), follow=True).content.decode()
            self.assertIn(reverse('lab_home'), body)
            self.client.force_login(self.u)

    def test_quick_plan_and_take_into_lab(self):
        post = {'plan_name': 'Quick', 'current_age': '30', 'retirement_age': '55', 'annual_income': '100000',
                'annual_spending': '50000', 'current_savings': '60000', 'expected_return': '6',
                'filing_status': 'single'}
        r = self.client.post(reverse('newplan'), post)
        self.assertEqual(r.status_code, 302)
        from FIRE.models import Plan
        plan = Plan.objects.get(plan_name='Quick')
        self.assertEqual(plan.savings[0], 'Simple')
        self.assertEqual(self.client.get(r.url).status_code, 200)
        plan.user = self.u
        plan.save()
        self.client.force_login(self.u)
        edit = self.client.post(reverse('runplan', args=[plan.id]), {
            'current_age': '31', 'retirement_age': '55', 'annual_income': '120000', 'annual_spending': '50000',
            'current_savings': '60000', 'filing_status': 'single'})
        self.assertNotIn('Invalid age', edit.content.decode())
        self.assertEqual(edit.status_code, 200)
        plan.refresh_from_db()
        self.assertEqual(plan.incomes[0]['starting_amount'], 120000)
        self.assertEqual(self.client.post(reverse('newplan'), {**post, 'annual_income': 'x'}).status_code, 200)
        r = self.client.post(reverse('lab_from_plan', args=[plan.id]))
        sc = Scenario.objects.get(name='Quick')
        self.assertRedirects(r, reverse('lab_scenario', args=[sc.pk]), fetch_redirect_response=False)
        self.assertEqual(sorted(sc.items.values_list('kind', flat=True)), ['account', 'expense', 'income'])
        self.assertEqual(self.client.get(r.url).status_code, 200)

    def test_home_page_summarizes_latest_life_plan(self):
        Scenario.objects.create(age=30, owner=self.u, name='Early retirement')
        self.client.force_login(self.u)
        body = self.client.get(reverse('landing')).content.decode()
        self.assertIn('Your main plan', body)
        self.assertIn('Early retirement', body)
        self.assertNotIn("haven't started yet", body)

    def test_coast_page_uses_main_plan_and_target_age(self):
        from FIRE.models import Profile
        Profile.objects.update_or_create(user=self.u, defaults={'is_premium': True, 'email_verified': True})
        self.client.force_login(self.u)
        main = Scenario.objects.create(age=30, owner=self.u, name='Main')
        Item.objects.create(scenario=main, kind='income', name='Job', amount=9000, frequency='monthly')
        Item.objects.create(scenario=main, kind='expense', name='Rent', amount=2000, frequency='monthly')
        Item.objects.create(scenario=main, kind='account', name='Brokerage', amount=150000, account_type='taxable')
        url = reverse('lab_coast')
        page = self.client.get(url)
        self.assertContains(page, 'Target retirement age')
        self.assertContains(page, '4% rule age')
        self.assertNotContains(page, 'Coast FI number today')
        self.assertContains(self.client.get(url, {'retire_age': 10}), 'Enter a retirement age between 31 and 94')
        result = self.client.get(url, {'retire_age': 60})
        self.assertContains(result, 'Coast FI number today')
        self.assertContains(result, 'Year by year to age 60')
        self.assertEqual(self.client.session['coast_target_age'], 60)
        self.assertContains(self.client.get(url), 'Coast FI number today')

    def test_scenario_list_is_paid_and_home_returns_main(self):
        sc = Scenario.objects.create(age=30, owner=self.u, name='Early retirement')
        self.client.force_login(self.u)
        for route in ['userplans', 'lab_mine', 'lab_coast']:
            self.assertRedirects(self.client.get(reverse(route)), reverse('myaccount') + '#premium', fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('lab_home')), reverse('lab_scenario', args=[sc.pk]))
        self.client.post(reverse('lab_remove', args=[sc.pk]))
        self.assertEqual(self.u.lab_scenarios.count(), 0)

    @override_settings(LAB_ENABLED=False)
    def test_lab_hidden_when_disabled(self):
        self.client.force_login(self.u)
        self.assertNotIn('My Labs', self.client.get(reverse('userplans')).content.decode())
        self.assertNotIn('New Lab', self.client.get(reverse('landing')).content.decode())
