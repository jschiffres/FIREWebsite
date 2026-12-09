from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from FIRE.models import StripeEventReceipt
from .models import BalanceRefreshWindow, PlaidConnection


class ConnectedAdminTests(TestCase):
    def test_release_records_are_visible_but_cannot_be_modified(self):
        owner = get_user_model().objects.create_superuser(username='operator')
        self.client.force_login(owner)
        connection = PlaidConnection.objects.create(owner=owner, institution_name='Example Bank',
                                                    institution_id='provider-institution', encrypted_token='private-token')
        account = connection.accounts.create(name='Example account', plaid_account_id='provider-account')
        window = BalanceRefreshWindow.objects.create(owner=owner, last_attempt_at=timezone.now())
        receipt = StripeEventReceipt.objects.create(event_id='evt_test')
        index = self.client.get(reverse('admin:index'))
        for obj in (connection, account, window, receipt):
            with self.subTest(model=obj._meta.label):
                route = 'admin:' + obj._meta.label_lower.replace('.', '_')
                listing = reverse(route + '_changelist')
                self.assertContains(index, listing)
                self.assertEqual(self.client.get(listing).status_code, 200)
                detail = reverse(route + '_change', args=[obj.pk])
                response = self.client.get(detail)
                for private in ('private-token', 'provider-institution', 'provider-account'):
                    self.assertNotContains(response, private)
                self.assertEqual(self.client.post(detail, {}).status_code, 403)
                self.assertEqual(self.client.post(reverse(route + '_delete', args=[obj.pk])).status_code, 403)
