from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import PlaidConnection, Scenario


class PlanMappingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user('mapping-owner')
        cls.other = get_user_model().objects.create_user('other-owner')
        cls.plan = Scenario.objects.create(owner=cls.owner, age=35, share_token='shared-plan')
        cls.source = PlaidConnection.objects.create(owner=cls.owner, institution_name='Private institution').accounts.create(
            name='Private source', plaid_account_id='provider-secret-id', currency='USD',
            balance='1234.56', checked_at=timezone.now())
        cls.foreign = PlaidConnection.objects.create(owner=cls.other).accounts.create(
            name='Other private source', currency='USD', balance='99.00')

    def setUp(self):
        self.client.force_login(self.owner)
        eligibility = patch('lab.views.connections.enabled', return_value=True)
        self.enabled = eligibility.start()
        self.addCleanup(eligibility.stop)

    def save(self, item=None, plan=None, **changes):
        args = [(plan or self.plan).pk]
        if item:
            args.append(item.pk)
        data = dict(kind='account', name='Plan account', account_type='ira',
                    contribution_type='dormant', amount='10')
        data.update(changes)
        return self.client.post(reverse('lab_item_edit' if item else 'lab_item_add', args=args),
                                data, content_type='application/json')

    def test_sync_and_copy_use_current_snapshot_not_browser_amount(self):
        request = {'connected_account': self.source.pk, 'balance_mode': 'sync'}
        self.assertEqual(self.save(**request).status_code, 200)
        item = self.plan.items.get()
        self.assertEqual((item.amount, item.connected_account_id), (Decimal('1234.56'), self.source.pk))
        self.source.balance = 700
        self.source.save(update_fields=['balance'])
        self.assertEqual(self.save(item, name='Renamed', **request).status_code, 200)
        item.refresh_from_db()
        self.assertEqual((item.name, item.amount, item.connected_account_id), ('Renamed', 700, self.source.pk))
        self.assertEqual(self.save(item).status_code, 409)
        self.source.balance = 0
        self.source.save(update_fields=['balance'])
        self.assertEqual(self.save(item, **{**request, 'balance_mode': 'copy'}).status_code, 200)
        item.refresh_from_db()
        self.assertEqual((item.amount, item.connected_account_id), (0, None))
        self.assertEqual(self.save(item, **request).status_code, 200)
        self.assertEqual(self.save(item, balance_mode='manual', amount=8).status_code, 200)
        item.refresh_from_db()
        self.assertEqual((item.amount, item.connected_account_id), (8, None))

    def test_assignment_requires_owned_plan_owned_usd_snapshot_and_eligibility(self):
        for mode in ('copy', 'sync'):
            with self.subTest(mode=mode):
                self.assertEqual(self.save(balance_mode=mode, connected_account=self.foreign.pk).status_code, 400)
                self.assertEqual(self.save(balance_mode=mode, connected_account=self.source.pk,
                                           plan=Scenario.objects.create(age=30)).status_code, 404)
        self.assertEqual(self.save(balance_mode='sync', connected_account=self.source.pk, kind='expense').status_code, 400)
        self.enabled.return_value = False
        self.assertEqual(self.save(balance_mode='sync', connected_account=self.source.pk).status_code, 403)
        self.enabled.return_value = True
        for balance, currency in [(50, 'CAD'), (None, 'USD'), (-50, 'USD')]:
            self.source.balance, self.source.currency = balance, currency
            self.source.save()
            self.assertEqual(self.save(balance_mode='copy', connected_account=self.source.pk).status_code, 400)
        self.client.force_login(self.other)
        self.assertEqual(self.save(balance_mode='sync', connected_account=self.foreign.pk).status_code, 404)
        self.assertFalse(self.plan.items.exists())

    @override_settings(GA_MEASUREMENT_ID='G-TESTPRIVATE')
    def test_picker_data_stays_private(self):
        self.assertEqual(self.save(balance_mode='sync', connected_account=self.source.pk).status_code, 200)
        page = self.client.get(reverse('lab_scenario', args=[self.plan.pk]))
        self.assertContains(page, 'Copy once')
        self.assertContains(page, reverse('connected_accounts'))
        self.assertContains(page, 'Private source')
        self.assertNotContains(page, 'Other private source')
        self.assertNotContains(page, 'provider-secret-id')
        self.assertNotContains(page, 'G-TESTPRIVATE')
        self.enabled.return_value = False
        disabled = self.client.get(reverse('lab_scenario', args=[self.plan.pk]))
        self.assertNotContains(disabled, 'Private source')
        self.assertNotContains(disabled, 'balance_sources')
        self.assertContains(disabled, f'href="{reverse("myaccount")}#connected">Join Connected')
        self.assertNotContains(disabled, 'Copy once from a connected account')
        self.assertNotContains(disabled, reverse('connected_accounts'))
        self.enabled.return_value = True
        for viewer in (self.owner, self.other, None):
            if viewer:
                self.client.force_login(viewer)
            else:
                self.client.logout()
            shared = self.client.get(reverse('lab_shared', args=[self.plan.share_token]))
            self.assertNotContains(shared, 'Private source')
            self.assertNotContains(shared, 'Copy once')
            self.assertNotContains(shared, 'balance_sources')
            self.assertNotContains(shared, 'id="balanceUpgrade"')
        guest_plan = Scenario.objects.create(age=30)
        guest = self.client.get(reverse('lab_scenario', args=[guest_plan.pk]))
        self.assertNotContains(guest, 'balance_sources')
        self.assertEqual(self.save(plan=guest_plan, balance_mode='sync', connected_account=self.source.pk).status_code, 403)

    @patch('lab.views.user_is_premium', return_value=True)
    def test_connected_copies_keep_sync_but_variants_and_exports_hide_links(self, premium):
        self.assertEqual(self.save(balance_mode='sync', connected_account=self.source.pk).status_code, 200)
        item = self.plan.items.get()
        self.assertEqual(self.client.post(reverse('lab_duplicate', args=[self.plan.pk])).status_code, 302)
        duplicate = Scenario.objects.exclude(pk=self.plan.pk).get().items.get()
        self.assertEqual((duplicate.amount, duplicate.connected_account_id), (Decimal('1234.56'), self.source.pk))
        with patch('lab.views.user_is_premium', return_value=True):
            exported = self.client.get(reverse('lab_export_csv', args=[self.plan.pk]))
            self.assertContains(exported, '1234.56')
            self.assertNotContains(exported, 'Private source')
            variant = self.client.post(reverse('lab_variant_add', args=[self.plan.pk]), {
                'name': 'What if?', 'retire_age': 65,
                'changes': {str(item.pk): {'connected_account': self.source.pk, 'return_pct': 4}},
            }, content_type='application/json')
            self.assertEqual(variant.status_code, 200)
            self.assertEqual(variant.json()['variant']['changes'], {str(item.pk): {'return_pct': 4}})
