import os
from io import BytesIO
from urllib.error import HTTPError
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from . import connections
from .models import ConnectedAccount, Item, PlaidConnection, Scenario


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
            connections.refresh(self.conn)
            self.conn.refresh_from_db()
            updated = self.conn.last_success_at
            self.assertIsNotNone(updated)
            with self.assertRaises(connections.ConnectionError):
                connections.refresh(self.conn)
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
            with self.assertRaises(connections.ConnectionError):
                connections.refresh(self.conn)
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.stale)
        self.assertEqual(self.conn.last_success_at, previous)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal('10.00'))

    def test_partial_response_does_not_replace_a_good_snapshot(self):
        with patch.object(connections, '_post', return_value={'accounts': []}):
            with self.assertRaises(connections.ConnectionError):
                connections.refresh(self.conn)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, Decimal('10.00'))
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.stale)

    def test_exchange_stores_encrypted_token_and_only_selected_accounts(self):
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

    def test_incomplete_exchange_removes_new_item_and_rolls_back(self):
        with patch.object(connections, '_post', side_effect=[
                {'access_token': 'access-sandbox-new'}, {'item': {'institution_id': 'ins_new'}},
                {'accounts': []}, {}]) as post:
            with self.assertRaises(connections.ConnectionError):
                connections.exchange(self.owner, 'public-sandbox-example', 'Example', ['missing'])
        self.assertEqual(post.call_args.args, ('/item/remove', {'access_token': 'access-sandbox-new'}))
        self.assertFalse(PlaidConnection.objects.filter(institution_id='ins_new').exists())
