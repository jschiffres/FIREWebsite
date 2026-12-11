import json

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from FIRE.models import Profile

from . import simulation
from .models import Item, Scenario
from .tests import SC, inc


class PremiumFeatureTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('pf', 'pf@example.com', 'pw-12345-xyz')
        self.client.force_login(self.u)
        self.sc = Scenario.objects.create(age=30, owner=self.u, name='Base')

    def go_premium(self):
        Profile.objects.update_or_create(user=self.u, defaults={'is_premium': True, 'email_verified': True})

    def test_free_export_redirects_to_premium_anchor(self):
        for name in ('lab_export_csv', 'lab_export_pdf'):
            r = self.client.get(reverse(name, args=[self.sc.pk]))
            self.assertRedirects(r, reverse('myaccount') + '#premium', fetch_redirect_response=False)

    def post(self, name, data, sc=None):
        return self.client.post(reverse(name, args=[(sc or self.sc).pk]), json.dumps(data),
                                content_type='application/json')

    def expense(self, **kw):
        d = {'kind': 'expense', 'name': 'Rent', 'amount': '100', 'frequency': 'monthly', 'growth_pct': '0',
             'bonus_pct': '0', 'taxed': False, 'payroll_taxed': False, 'tax_deferred': False, 'end_mode': 'life'}
        d.update(kw)
        return d

    def fill(self, n, sc=None):
        for i in range(n):
            Item.objects.create(scenario=sc or self.sc, kind='expense', name=f'E{i}', amount=10, frequency='monthly')

    def test_free_item_cap_blocks_new_items_only(self):
        self.fill(12)
        r = self.post('lab_item_add', self.expense())
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.json()['upgrade'])
        first = self.sc.items.first()
        self.assertEqual(self.post('lab_item_add', self.expense(name='Renamed'), None).status_code, 403)
        edit = self.client.post(reverse('lab_item_add', args=[self.sc.pk]) + f'{first.pk}/',
                                json.dumps(self.expense(name='Renamed')), content_type='application/json')
        self.assertEqual(edit.status_code, 200)
        self.go_premium()
        self.assertEqual(self.post('lab_item_add', self.expense()).status_code, 200)

    def test_free_plain_english_limited_to_two_saves(self):
        draft = [self.expense(name='Rent', amount=1500)]
        for _ in range(2):
            self.assertEqual(self.post('lab_quick_add', {'items': draft}).status_code, 200)
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.nl_uses, 2)
        self.assertEqual(self.post('lab_quick_add', {'text': 'Rent is $1,800 a month'}).status_code, 403)
        self.assertEqual(self.post('lab_quick_add', {'items': draft}).status_code, 403)
        self.go_premium()
        self.assertEqual(self.post('lab_quick_add', {'items': draft}).status_code, 200)

    def test_plain_english_preview_does_not_use_a_credit(self):
        self.assertEqual(self.post('lab_quick_add', {'text': 'Rent is $1,800 a month'}).status_code, 200)
        self.sc.refresh_from_db()
        self.assertEqual(self.sc.nl_uses, 0)

    def test_account_yield_is_not_income_and_only_premium_saves_the_rates(self):
        text = 'My Roth IRA holds $30k earning 6.5% a year with 12% volatility.'
        free = self.post('lab_quick_add', {'text': text}).json()
        draft, = free['items']
        self.assertEqual((draft['kind'], draft['amount']), ('account', 30000))
        self.assertNotIn('return_pct', draft)
        self.assertNotIn('volatility_pct', draft)
        self.assertIn('Premium', free['notes'][0])
        self.go_premium()
        premium = self.post('lab_quick_add', {'text': text}).json()
        self.assertEqual(premium['notes'], [])
        self.assertEqual(self.post('lab_quick_add', {'items': premium['items']}).json()['added'], 1)
        account = self.sc.items.get()
        self.assertEqual((account.return_pct, account.volatility_pct), (6.5, 12))

    def test_plain_english_cannot_exceed_free_item_cap(self):
        self.fill(11)
        r = self.post('lab_quick_add', {'items': [self.expense(name='A'), self.expense(name='B')]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.sc.items.count(), 11)

    def test_volatility_is_premium_per_account(self):
        acct = {'kind': 'account', 'name': 'Stocks', 'amount': '10000', 'account_type': 'taxable',
                'contribution_type': 'posttax', 'volatility_pct': '25', 'fixed_growth': False}
        self.assertEqual(self.post('lab_item_add', acct).status_code, 403)
        self.go_premium()
        r = self.post('lab_item_add', acct)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(float(self.sc.items.get(name='Stocks').volatility_pct), 25)
        self.assertEqual(self.post('lab_item_add', {**acct, 'volatility_pct': '95'}).status_code, 400)

    def test_engine_honours_account_volatility(self):
        base = [inc(id=1), inc(id=2, kind='expense', name='Rent', amount=2000, end_mode='life')]
        calm = inc(id=3, kind='account', name='Calm', amount=200000, account_type='taxable', allocation_pct=100,
                   volatility_pct=0)
        wild = {**calm, 'volatility_pct': 40}
        r0, r1 = simulation.run(SC, base + [calm]), simulation.run(SC, base + [wild])
        self.assertEqual(r0['p10'][-1], r0['p90'][-1])
        self.assertGreater(r1['p90'][-1], r1['p10'][-1])

    def test_average_return_is_premium_and_drives_growth(self):
        acct = {'kind': 'account', 'name': 'Stocks', 'amount': '10000', 'account_type': 'taxable',
                'contribution_type': 'posttax', 'return_pct': '9', 'fixed_growth': False}
        self.assertEqual(self.post('lab_item_add', acct).status_code, 403)
        self.go_premium()
        self.assertEqual(self.post('lab_item_add', acct).status_code, 200)
        self.assertEqual(float(self.sc.items.get(name='Stocks').return_pct), 9)
        self.assertEqual(self.post('lab_item_add', {**acct, 'return_pct': '50'}).status_code, 400)
        base = [inc(id=1), inc(id=2, kind='expense', name='Rent', amount=2000, end_mode='life')]
        flat = inc(id=3, kind='account', name='A', amount=200000, account_type='taxable', allocation_pct=100,
                   volatility_pct=0)
        low = simulation.run(SC, base + [{**flat, 'return_pct': 2}])
        high = simulation.run(SC, base + [{**flat, 'return_pct': 10}])
        self.assertGreater(high['p50'][-1], low['p50'][-1])

    def test_life_event_needs_age_and_lands_in_one_year(self):
        self.assertEqual(self.post('lab_item_add', self.expense(frequency='once', amount='50000')).status_code, 400)
        ok = self.post('lab_item_add', self.expense(frequency='once', amount='50000', start_age='40'))
        self.assertEqual(ok.status_code, 200)
        items = [inc(), inc(id=2, kind='expense', name='Home', amount=50000, frequency='once', start_age=40,
                            end_mode='life', growth_pct=0)]
        r = simulation.run(SC, items)
        spend = {a: e for a, e in zip(r['ages'], r['expenses'])}
        self.assertEqual(spend[40], 50000)
        self.assertEqual(spend[39], 0)
        self.assertEqual(spend[41], 0)

    def test_one_time_inheritance_does_not_change_magic_number(self):
        base = [inc(id=1, amount=100000, frequency='yearly'),
                inc(id=2, kind='expense', name='Rent', amount=40000, frequency='yearly', end_mode='life')]
        gift = inc(id=3, name='Inheritance', amount=500000, frequency='once', start_age=45, end_mode='life',
                   taxed=False, payroll_taxed=False, growth_pct=0)
        self.assertEqual(simulation.run(SC, base)['magic'], simulation.run(SC, base + [gift])['magic'])

    def scenario_body(self, **kw):
        body = {'name': 'Early', 'retire_age': 50, 'changes': {}, 'onetimes': []}
        body.update(kw)
        return body

    def test_scenarios_are_premium_and_owner_only(self):
        self.fill(2)
        self.assertEqual(self.post('lab_variant_add', self.scenario_body()).status_code, 403)
        self.go_premium()
        r = self.post('lab_variant_add', self.scenario_body())
        self.assertEqual(r.status_code, 200)
        vid = r.json()['variant']['id']
        stranger = Scenario.objects.create(age=30, owner=User.objects.create_user('zz2', 'z2@example.com', 'pw-12345-xyz'))
        self.assertEqual(self.client.post(reverse('lab_variant_add', args=[stranger.pk]), json.dumps(self.scenario_body()),
                                          content_type='application/json').status_code, 404)
        self.assertEqual(self.client.post(reverse('lab_variant_run', args=[stranger.pk, vid])).status_code, 404)

    def test_scenario_stores_only_changed_values_and_validates(self):
        self.go_premium()
        job = Item.objects.create(scenario=self.sc, kind='income', name='Job', amount=8000, frequency='monthly', growth_pct=3)
        Item.objects.create(scenario=self.sc, kind='expense', name='Rent', amount=2000, frequency='monthly')
        body = self.scenario_body(changes={str(job.pk): {'amount': 9000, 'growth_pct': 3, 'bonus_pct': '', 'start_age': 30}})
        saved = self.post('lab_variant_add', body).json()['variant']
        self.assertEqual(saved['changes'], {str(job.pk): {'amount': 9000.0}})
        self.assertEqual(self.post('lab_variant_add', self.scenario_body(name=' ')).status_code, 400)
        self.assertEqual(self.post('lab_variant_add', self.scenario_body(retire_age=20)).status_code, 400)
        bad = {str(job.pk): {'start_age': 50, 'end_age': 40}}
        self.assertEqual(self.post('lab_variant_add', self.scenario_body(changes=bad)).status_code, 400)
        self.assertEqual(self.post('lab_variant_add', self.scenario_body(onetimes=[{'kind': 'income', 'amount': 0, 'age': 40}])).status_code, 400)

    def test_running_a_scenario_applies_changes_and_one_time_items(self):
        self.go_premium()
        Item.objects.create(scenario=self.sc, kind='income', name='Job', amount=8000, frequency='monthly',
                            end_mode='fi')
        rent = Item.objects.create(scenario=self.sc, kind='expense', name='Rent', amount=6500, frequency='monthly',
                                   end_mode='life')
        Item.objects.create(scenario=self.sc, kind='account', name='401k', amount=100000, account_type='employer',
                            contribution_type='pretax')
        base = self.post('lab_variant_add', self.scenario_body(retire_age=40)).json()['variant']
        cheaper = self.post('lab_variant_add', self.scenario_body(name='Cheaper', retire_age=40,
                                                                  changes={str(rent.pk): {'amount': 1000}})).json()['variant']
        windfall = self.post('lab_variant_add', self.scenario_body(name='Gift', retire_age=40, onetimes=[
            {'kind': 'income', 'name': 'Inheritance', 'amount': 4000000, 'age': 45, 'taxed': False}])).json()['variant']

        def run(v):
            r = self.client.post(reverse('lab_variant_run', args=[self.sc.pk, v['id']]))
            self.assertEqual(r.status_code, 200)
            return r.json()

        b, c, w = run(base), run(cheaper), run(windfall)
        self.assertEqual(b['results']['fi_age'], 40)
        self.assertEqual(b['threshold'], 85)
        self.assertGreater(c['results']['success_pct'], b['results']['success_pct'])
        self.assertGreater(w['results']['p50'][-1], b['results']['p50'][-1])
        self.assertEqual(w['results']['status'], 'ok')

    def test_deleting_a_scenario(self):
        self.go_premium()
        self.fill(1)
        vid = self.post('lab_variant_add', self.scenario_body()).json()['variant']['id']
        r = self.client.post(reverse('lab_variant_delete', args=[self.sc.pk, vid]))
        self.assertEqual(r.json()['variants'], [])

    def test_compare_is_premium_and_owner_only(self):
        other = Scenario.objects.create(age=35, owner=self.u, name='Second', is_alternate=True)
        stranger = Scenario.objects.create(age=40, owner=User.objects.create_user('zz', 'z@example.com', 'pw-12345-xyz'),
                                           name='Stranger')
        for sc in (self.sc, other, stranger):
            Item.objects.create(scenario=sc, kind='income', name='Job', amount=8000, frequency='monthly')
            Item.objects.create(scenario=sc, kind='expense', name='Rent', amount=2000, frequency='monthly')
        url = reverse('lab_compare') + f'?plans={self.sc.pk}&plans={other.pk}'
        self.assertRedirects(self.client.get(url), reverse('myaccount'), fetch_redirect_response=False)
        self.go_premium()
        body = self.client.get(url).content.decode()
        self.assertIn('Base', body)
        self.assertIn('Second', body)
        mixed = reverse('lab_compare') + f'?plans={self.sc.pk}&plans={stranger.pk}'
        self.assertRedirects(self.client.get(mixed), reverse('userplans'), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('lab_compare') + f'?plans={self.sc.pk}'), reverse('userplans'),
                             fetch_redirect_response=False)
