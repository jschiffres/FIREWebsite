import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from FIRE.billing import handle_event
from FIRE.models import Profile


@override_settings(CONNECTED_MEMBERS_ENABLED=True, STRIPE_ENABLED=True,
                   STRIPE_MONTHLY_PRICE_ID='price_premium', STRIPE_CONNECTED_MONTHLY_PRICE_ID='price_connected')
class ConnectedMembershipJourneyTests(TestCase):
    def test_paid_upgrade_email_and_navigation_follow_actual_entitlement(self):
        user = get_user_model().objects.create_user('planner', 'planner@example.com')
        Profile.objects.update_or_create(user=user, defaults={'email_verified': True, 'stripe_customer_id': 'cus_test'})
        self.client.force_login(user)
        url = reverse('connected_accounts')
        navbar_link = f'href="{url}"'
        subscription = {'id': 'sub_test', 'customer': 'cus_test', 'status': 'active', 'created': 1}

        def apply_price(price, event_id):
            subscription['items'] = {'data': [{'price': {'id': price}}]}
            with patch('FIRE.billing._subscriptions', return_value=[subscription]), self.captureOnCommitCallbacks(execute=True):
                handle_event({'id': event_id, 'type': 'customer.subscription.updated', 'data': {'object': subscription}})

        with patch.dict(os.environ, {'PLAID_ENV': 'sandbox', 'CONNECTED_PILOT_USERNAME': '', 'PLAID_CLIENT_ID': 'fixture',
                                     'PLAID_SANDBOX_SECRET': 'fixture', 'PLAID_TOKEN_KEY': Fernet.generate_key().decode()}):
            apply_price('price_premium', 'evt_premium')
            self.assertNotContains(self.client.get(reverse('faq')), navbar_link)
            self.assertEqual(self.client.get(url).status_code, 404)

            apply_price('price_connected', 'evt_upgrade')
            apply_price('price_connected', 'evt_upgrade')
            self.assertContains(self.client.get(reverse('faq')), navbar_link)
            self.assertContains(self.client.get(url), 'Link an institution')
            welcomes = [msg for msg in mail.outbox if 'welcome' in msg.subject.lower()]
            self.assertEqual(len(welcomes), 2)
            self.assertIn('Premium', welcomes[0].subject)
            self.assertIn('Connected', welcomes[1].subject)
            self.assertIn(reverse('myaccount') + '#connected', welcomes[1].alternatives[0][0])

            apply_price('price_premium', 'evt_downgrade')
            self.assertNotContains(self.client.get(reverse('faq')), navbar_link)
            self.assertEqual(self.client.get(url).status_code, 404)
