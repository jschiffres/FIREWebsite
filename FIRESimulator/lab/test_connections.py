import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.error import HTTPError
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.db import connections as database_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from . import connections
from .models import BalanceRefreshWindow, ConnectedAccount, Item, PlaidConnection, Scenario


class MembershipAccessTests(TestCase):
    def test_paid_production_access_requires_config_and_active_connected_price(self):
        from FIRE.models import Profile
        owner = get_user_model().objects.create_user('paid-user')
        profile, _ = Profile.objects.update_or_create(user=owner, defaults={
            'is_premium': True, 'stripe_status': 'active', 'stripe_price_id': 'price_member',
        })
        with patch.dict(os.environ, {'PLAID_ENV': 'production', 'PLAID_PRODUCTION_SECRET': 'test-only',
                                    'PLAID_CLIENT_ID': 'client', 'PLAID_TOKEN_KEY': Fernet.generate_key().decode(),
                                    'PLAID_REDIRECT_URI': 'https://example.test/lab/connected/',
                                    'CONNECTED_PILOT_USERNAME': 'another-user', 'CONNECTED_PILOT_USER_ID': ''}), \
                self.settings(DEBUG=False, LAB_ENABLED=True, CONNECTED_MEMBERS_ENABLED=True,
                              STRIPE_CONNECTED_MONTHLY_PRICE_ID='price_member'):
            self.assertTrue(connections.enabled(owner))
            with self.settings(DEBUG=True):
                self.assertFalse(connections.enabled(owner))
            with self.settings(CONNECTED_MEMBERS_ENABLED=False):
                self.assertFalse(connections.enabled(owner))
            with self.settings(STRIPE_CONNECTED_MONTHLY_PRICE_ID='new-price'):
                self.assertFalse(connections.enabled(owner))
            profile.stripe_status = 'past_due'
            profile.save()
            self.assertFalse(connections.enabled(owner))
            with patch.dict(os.environ, {'CONNECTED_PILOT_USERNAME': owner.username}):
                self.assertFalse(connections.enabled(owner))
                with patch.dict(os.environ, {'CONNECTED_PILOT_USER_ID': str(owner.pk)}):
                    self.assertTrue(connections.enabled(owner))


class BalanceRefreshTests(TestCase):
    def test_plaid_http_error_shows_code_but_not_raw_response(self):
        body = b'{"error_code":"INVALID_FIELD","request_id":"r123","error_message":"private request details"}'
        with patch.object(connections, 'build_opener') as opener:
            opener.return_value.open.side_effect = HTTPError('https://sandbox.plaid.com/link/token/create',
                                                            400, 'Bad Request', {}, BytesIO(body))
            with self.assertRaises(connections.ConnectionError) as caught:
                connections._post('/link/token/create', {})
        self.assertEqual(str(caught.exception), 'Plaid returned HTTP 400. error_code: INVALID_FIELD. request_id: r123.')

    def setUp(self):
        self.owner = get_user_model().objects.create_user('sandbox-tester')
        self.enterContext(patch.object(connections, 'enabled', return_value=True))
        self.key = Fernet.generate_key()
        env = patch.dict(os.environ, {
            'PLAID_ENV': 'sandbox', 'PLAID_CLIENT_ID': 'client', 'PLAID_SANDBOX_SECRET': 'test-only',
            'PLAID_TOKEN_KEY': self.key.decode(), 'CONNECTED_PILOT_USERNAME': self.owner.username,
        })
        env.start()
        self.addCleanup(env.stop)
        self.conn = PlaidConnection.objects.create(
            owner=self.owner, institution_id='ins_test', institution_name='Test institution', environment='sandbox',
            encrypted_token=Fernet(self.key).encrypt(b'access-sandbox-test').decode())
        self.account = ConnectedAccount.objects.create(connection=self.conn, plaid_account_id='acct-test',
                                                      name='IRA', balance=10, currency='USD', checked_at=timezone.now())
        plan = Scenario.objects.create(owner=self.owner, age=35)
        self.synced = Item.objects.create(scenario=plan, kind='account', name='Synced', amount=10,
                                          tax_deferred=True, connected_account=self.account)
        self.copied = Item.objects.create(scenario=plan, kind='account', name='Snapshot', amount=10)

    def test_refresh_updates_only_sync_and_disconnect_preserves_last_amount(self):
        row = {'account_id': 'acct-test', 'name': 'IRA', 'type': 'investment', 'subtype': 'ira',
               'balances': {'current': Decimal('23631.9805'), 'available': 17, 'iso_currency_code': 'USD'}}
        with patch.object(connections, '_post', return_value={'accounts': [row]}) as api:
            self.assertEqual(connections.refresh_all(self.owner), (1, []))
            self.conn.refresh_from_db()
            updated = self.conn.last_success_at
            self.assertIsNotNone(updated)
            with self.assertRaises(connections.ConnectionError):
                connections.refresh_all(self.owner)
            self.assertEqual(api.call_count, 1)
            self.conn.refresh_from_db()
            self.assertEqual(self.conn.last_success_at, updated)
        self.synced.refresh_from_db()
        self.copied.refresh_from_db()
        self.assertEqual(self.synced.amount, Decimal('23631.98'))
        self.assertTrue(self.synced.tax_deferred)
        self.assertEqual(self.copied.amount, Decimal('10.00'))
        with patch.object(connections, '_post', return_value={}):
            connections.disconnect(self.conn)
        self.synced.refresh_from_db()
        self.assertIsNone(self.synced.connected_account_id)
        self.assertEqual(self.synced.amount, Decimal('23631.98'))
        self.assertFalse(ConnectedAccount.objects.exists())

    def test_failed_fetch_retains_last_success_and_snapshot(self):
        previous = timezone.now() - timedelta(days=1)
        PlaidConnection.objects.filter(pk=self.conn.pk).update(last_success_at=previous)
        with patch.object(connections, '_post', side_effect=connections.ConnectionError('Institution unavailable')):
            refreshed, errors = connections.refresh_all(self.owner)
            self.assertEqual((refreshed, errors), (0, ['Test institution: Institution unavailable']))
            with self.assertRaisesRegex(connections.ConnectionError, 'seven days'):
                connections.refresh_all(self.owner)
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.stale)
        self.assertEqual(self.conn.last_success_at, previous)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal('10.00'))

    def test_partial_response_does_not_replace_a_good_snapshot(self):
        with patch.object(connections, '_post', return_value={'accounts': []}):
            refreshed, errors = connections.refresh_all(self.owner)
            self.assertEqual(refreshed, 0)
            self.assertIn('did not return all selected accounts', errors[0])
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal('10.00'))
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.stale)

    def test_batch_continues_after_failure_and_limits_only_its_owner(self):
        second = PlaidConnection.objects.create(owner=self.owner, institution_id='second',
            institution_name='Second', encrypted_token=self.conn.encrypted_token, environment='sandbox')
        account = second.accounts.create(name='Checking', plaid_account_id='acct-2', balance=2, currency='USD')
        other = get_user_model().objects.create_user('another')
        third = PlaidConnection.objects.create(owner=other, institution_id='third',
            encrypted_token=self.conn.encrypted_token, environment='sandbox')
        third.accounts.create(plaid_account_id='third-account')
        row = {'account_id': 'acct-2', 'name': 'Checking', 'balances': {'iso_currency_code': 'USD', 'current': 50}}
        with patch.object(connections, '_post', side_effect=[
                connections.ConnectionError('Unavailable'), {'accounts': [row]},
                {'accounts': [{**row, 'account_id': 'third-account'}]}]) as post:
            self.assertEqual(connections.refresh_all(self.owner), (1, ['Test institution: Unavailable']))
            self.assertEqual(post.call_count, 2)
            self.assertEqual(connections.refresh_all(other), (1, []))
        account.refresh_from_db()
        self.assertEqual(account.balance, 50)

    def test_window_expires_at_exactly_seven_days(self):
        now = timezone.now()
        BalanceRefreshWindow.objects.create(owner=self.owner, last_attempt_at=now)
        boundary = now + timedelta(days=7)
        with patch.object(connections, '_post', side_effect=connections.ConnectionError('Unavailable')) as post:
            with patch.object(connections.timezone, 'now', return_value=boundary - timedelta(microseconds=1)):
                with self.assertRaisesRegex(connections.ConnectionError, 'seven days'):
                    connections.refresh_all(self.owner)
            post.assert_not_called()
            with patch.object(connections.timezone, 'now', return_value=boundary):
                connections.refresh_all(self.owner)
            post.assert_called_once()

    def test_relink_keeps_existing_window_and_initial_snapshot(self):
        now = timezone.now()
        BalanceRefreshWindow.objects.create(owner=self.owner, last_attempt_at=now)
        with patch.object(connections, '_post', return_value={}):
            connections.disconnect(self.conn)
        row = {'account_id': 'selected', 'name': '401(k)', 'type': 'investment',
               'balances': {'iso_currency_code': 'USD', 'current': Decimal('300.2101')}}
        with patch.object(connections, '_post', side_effect=[
                {'access_token': 'access-sandbox-new'}, {'item': {'institution_id': 'ins_new'}},
                {'accounts': [row, {**row, 'account_id': 'not-selected'}]}]) as post:
            conn = connections.exchange(self.owner, 'public-sandbox-example', 'Example', ['selected'])
        self.assertNotIn('access-sandbox-new', conn.encrypted_token)
        self.assertEqual(Fernet(self.key).decrypt(conn.encrypted_token.encode()), b'access-sandbox-new')
        self.assertEqual(list(conn.accounts.values_list('plaid_account_id', 'balance')), [('selected', Decimal('300.21'))])
        self.assertEqual(post.call_args.args[1]['options']['account_ids'], ['selected'])
        self.assertEqual(connections.next_refresh_at(self.owner), now + timedelta(days=7))
        with patch.object(connections, '_post') as post, self.assertRaisesRegex(connections.ConnectionError, 'seven days'):
            connections.refresh_all(self.owner)
        post.assert_not_called()

    def test_incomplete_exchange_removes_new_item_and_rolls_back(self):
        with patch.object(connections, '_post', side_effect=[
                {'access_token': 'access-sandbox-new'}, {'item': {'institution_id': 'ins_new'}},
                {'accounts': []}, {}]) as post:
            with self.assertRaises(connections.ConnectionError):
                connections.exchange(self.owner, 'public-sandbox-example', 'Example', ['missing'])
        self.assertEqual(post.call_args.args, ('/item/remove', {'access_token': 'access-sandbox-new'}))
        self.assertFalse(PlaidConnection.objects.filter(institution_id='ins_new').exists())

    def test_household_can_link_and_revoke_second_login_independently(self):
        partner = {'account_id': 'partner', 'mask': '4321', 'name': 'IRA',
                   'balances': {'iso_currency_code': 'USD', 'current': 20}}
        with patch.object(connections, '_post', side_effect=[
                {'access_token': 'partner-token'}, {'item': {'institution_id': 'ins_test'}},
                {'accounts': [partner]}, {'accounts': [{'account_id': 'acct-test', 'mask': '1234'}]},
                {'accounts': [partner]}, {}]) as post:
            conn = connections.exchange(self.owner, 'public-partner', 'Test institution', ['partner'])
            self.assertEqual(conn.accounts.get().balance, 20)
            connections.disconnect(conn)
            self.assertEqual(post.call_args.args, ('/item/remove', {'access_token': 'partner-token'}))
        self.synced.refresh_from_db()
        self.assertEqual(self.synced.connected_account_id, self.account.pk)
        self.assertEqual(list(self.owner.plaid_connections.all()), [self.conn])

    def test_overlapping_or_unverifiable_accounts_revoke_only_the_new_item(self):
        for new, old, reason in [
                ({'persistent_account_id': 'shared'}, {'persistent_account_id': 'shared'}, 'already linked'),
                ({'mask': '1234'}, {'mask': '1234'}, 'already linked'),
                ({'mask': '34'}, {'mask': '1234'}, 'already linked'),
                ({'mask': '1234'}, {}, 'distinguish')]:
            with self.subTest(reason=reason), patch.object(connections, '_post', side_effect=[
                    {'access_token': 'new-token'}, {'item': {'institution_id': 'ins_test'}},
                    {'accounts': [{'account_id': 'new-id', **new}, {'account_id': 'other', 'mask': '5678'}]},
                    {'accounts': [{'account_id': 'acct-test', **old}]}, {}]) as post:
                with self.assertRaisesRegex(connections.ConnectionError, reason):
                    connections.exchange(self.owner, 'public', 'Different display name', ['new-id', 'other'])
                self.assertEqual(post.call_args.args, ('/item/remove', {'access_token': 'new-token'}))
                self.assertEqual(list(self.owner.plaid_connections.all()), [self.conn])


class ConcurrentRefreshTests(TransactionTestCase):
    def test_another_worker_cannot_claim_a_batch_while_provider_request_is_running(self):
        user = get_user_model().objects.create_user('two-workers')
        PlaidConnection.objects.create(owner=user)

        def second_request():
            try:
                connections.refresh_all(user)
            finally:
                database_connections.close_all()

        def overlapping_request(*args):
            self.assertEqual(refresh.call_count, 1, 'Second worker reached the provider')
            with ThreadPoolExecutor(max_workers=1) as pool:
                with self.assertRaisesRegex(connections.ConnectionError, 'seven days'):
                    pool.submit(second_request).result(timeout=10)

        with patch.object(connections, 'enabled', return_value=True), patch.object(
                connections, '_refresh_institution', side_effect=overlapping_request) as refresh:
            self.assertEqual(connections.refresh_all(user), (1, []))
            refresh.assert_called_once()
