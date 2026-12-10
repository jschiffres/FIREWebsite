from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import connections
from .models import BalanceRefreshWindow, PlaidConnection


class ConnectedPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user('connected-owner')
        cls.other = get_user_model().objects.create_user('other-owner')
        now = timezone.now()
        cls.mine = PlaidConnection.objects.create(
            owner=cls.owner, institution_name='My Institution', last_success_at=now,
            encrypted_token='private-test-ciphertext', stale=False,
        )
        cls.mine.accounts.create(name='Checking', plaid_account_id='internal-id', balance=0,
                                 currency='USD', checked_at=now)
        cls.foreign = PlaidConnection.objects.create(owner=cls.other, institution_name='Other Institution')

    def setUp(self):
        self.client.force_login(self.owner)
        self.enabled = self.enterContext(patch('lab.connected_views.connections.enabled', return_value=True))
        self.page = reverse('connected_accounts')
        self.mutations = [
            reverse('connected_link_token'), reverse('connected_exchange'),
            reverse('connected_refresh'), reverse('connected_disconnect', args=[self.mine.pk]),
            reverse('connected_label', args=[self.mine.pk]),
        ]

    def test_all_routes_require_authenticated_allowed_user(self):
        self.enabled.return_value = False
        self.assertEqual(self.client.get(self.page).status_code, 404)
        for path in self.mutations:
            self.assertEqual(self.client.post(path).status_code, 404)
        self.client.logout()
        self.enabled.return_value = True
        self.assertEqual(self.client.get(self.page).status_code, 404)
        for path in self.mutations:
            self.assertEqual(self.client.post(path).status_code, 404)

    def test_mutations_require_post_csrf_and_ownership(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        for path in self.mutations:
            self.assertEqual(strict.get(path).status_code, 405)
            self.assertEqual(strict.post(path).status_code, 403)
        response = self.client.post(reverse('connected_disconnect', args=[self.foreign.pk]), {'confirm': 'yes'})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.post(f'{self.page}{self.mine.pk}/refresh/').status_code, 404)

    @override_settings(GA_MEASUREMENT_ID='G-TESTPRIVATE')
    def test_private_snapshots_and_staleness(self):
        response = self.client.get(self.page)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])
        self.assertEqual(response['Referrer-Policy'], 'same-origin')
        for text in ('My Institution', 'Checking', 'USD 0.00', 'Last refreshed', '<table', '<time datetime=',
                     'aria-current="page">Connected accounts'):
            self.assertContains(response, text)
        for text in ('Other Institution', 'private-test-ciphertext', 'internal-id', 'G-TESTPRIVATE', 'googletagmanager', 'Stale balance'):
            self.assertNotContains(response, text)
        self.mine.stale = True
        self.mine.save(update_fields=['stale'])
        self.assertContains(self.client.get(self.page), 'Stale balance')
        self.mine.stale = False
        self.mine.save(update_fields=['stale'])
        self.mine.accounts.update(checked_at=timezone.now() - timedelta(days=8))
        self.assertContains(self.client.get(self.page), 'Stale balance')

    def test_link_token_and_only_selected_accounts_exchanged(self):
        with patch.object(connections, 'link_token', return_value='short-lived') as create:
            response = self.client.post(reverse('connected_link_token'))
            self.assertEqual(response.json(), {'link_token': 'short-lived'})
            self.assertIn('no-store', response['Cache-Control'])
            create.assert_called_once_with(self.owner)
        with patch.object(connections, 'exchange') as exchange:
            path = reverse('connected_exchange')
            self.assertEqual(self.client.post(path, {'public_token': 'one-time'}).status_code, 400)
            exchange.assert_not_called()
            response = self.client.post(path, {
                'public_token': 'one-time', 'institution_name': 'Bank', 'account_ids': ['account-1', 'account-2'],
            })
            self.assertEqual(response.json(), {'ok': True})
            exchange.assert_called_once_with(self.owner, 'one-time', 'Bank', ['account-1', 'account-2'])

    def test_label_is_owner_only_and_can_be_cleared(self):
        path = reverse('connected_label', args=[self.mine.pk])
        self.assertEqual(self.client.post(reverse('connected_label', args=[self.foreign.pk]),
                                          {'label': 'Partner'}).status_code, 404)
        self.assertContains(self.client.post(path, {'label': 'Partner'}, follow=True), '<h2 class="h4">Partner</h2>')
        self.assertContains(self.client.post(path, {'label': ''}, follow=True), '<h2 class="h4">My Institution</h2>')

    def test_refresh_failure_and_disconnect_confirmation(self):
        with patch.object(connections, 'refresh_all', return_value=(0, ['My Institution: Unavailable'])):
            response = self.client.post(reverse('connected_refresh'), follow=True)
            self.assertContains(response, 'Refreshed 0 of 1 institutions')
            self.assertContains(response, 'My Institution: Unavailable')
            self.assertContains(response, 'USD 0.00')
        with patch.object(connections, 'disconnect') as disconnect:
            path = reverse('connected_disconnect', args=[self.mine.pk])
            self.client.post(path)
            disconnect.assert_not_called()
            response = self.client.post(path, {'confirm': 'yes'}, follow=True)
            disconnect.assert_called_once_with(self.mine)
            self.assertContains(response, 'Amounts already in your plans were retained.')

    def test_cooldown_shows_next_available_time_without_requesting_balances(self):
        BalanceRefreshWindow.objects.create(owner=self.owner, last_attempt_at=timezone.now())
        with patch.object(connections, '_post') as post:
            page = self.client.get(self.page)
            self.assertContains(page, 'disabled>Refresh all balances')
            self.assertContains(page, 'Next refresh:')
            response = self.client.post(reverse('connected_refresh'), follow=True)
            self.assertContains(response, 'only be refreshed once every seven days')
            post.assert_not_called()
