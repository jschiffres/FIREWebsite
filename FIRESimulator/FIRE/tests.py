from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import resolve, reverse
from unittest import mock

from django.test import client as _test_client

from .engine import PlanObject, money
from .models import Plan, Profile
# Django 4.2's test client copies template contexts, which breaks on Python 3.14+.
# These tests don't inspect response.context, so skip that bookkeeping.
_test_client.store_rendered_templates = lambda *args, **kwargs: None


def make_plan(savings, current_age=30, retirement_age=35, salary=100000, expense=40000):
    return SimpleNamespace(
        current_age=current_age,
        retirement_age=retirement_age,
        incomes=[{
            'income_category': 'Salary', 'income_name': 'Job', 'starting_amount': salary, 'yearly_change': 0.0,
            'bonus_rate': 0.0, 'tax_rate': 20.0, 'tax_rate_change': 0.0,
            'start_age': 'Current Age', 'stop_age': 'Target Retirement Age',
        }],
        expenses=[{
            'expense_category': 'Recurring', 'expense_name': 'Living', 'starting_amount': expense,
            'yearly_change': 0.0, 'start_age': 'Current Age', 'stop_age': 'Target Retirement Age',
        }],
        savings=savings,
    )


ESRP = {'saving_category': 'ESRP', 'saving_name': '401k', 'current_value': 0, 'yearly_growth': 0.0,
        'employer_contribution_rate': 5.0, 'contribution_limit': 10000, 'contribution_limit_step': 0}
HSA = {'saving_category': 'HSA', 'saving_name': 'HSA', 'current_value': 0, 'yearly_growth': 0.0,
       'contribution_limit': 4000, 'contribution_limit_step': 0}
TBA = {'saving_category': 'TBA', 'saving_name': 'Brokerage', 'current_value': 0, 'yearly_growth': 0.0}


class EngineTests(TestCase):
    def test_simple_plan_projects_net_worth(self):
        plan = make_plan(['Simple', {'simple_net_worth': 1000, 'simple_yearly_growth': 0.0}])
        fi = PlanObject(plan).run()
        self.assertEqual(fi.total_savings, [40000] * 5)
        self.assertEqual(fi.net_worths[-1], 1000 + 5 * 40000)
        self.assertEqual(fi.magic_numbers[-1], 40000 * 25)

    def test_employer_match_not_double_counted(self):
        fi = PlanObject(make_plan(['Custom', dict(ESRP), dict(HSA), dict(TBA)])).run()
        esrp = fi.accounts[1]
        self.assertEqual(esrp['employer_contribution_amounts'], [5000] * 5)
        self.assertEqual(esrp['contribution_amounts'], [10000] * 5)
        self.assertEqual(fi.accounts[2]['contribution_amounts'], [4000] * 5)
        self.assertEqual(fi.accounts[3]['contribution_amounts'], [26000] * 5)
        self.assertEqual(fi.unallocated_total, 0)

    def test_custom_allocation_modes_and_order(self):
        roth = dict(HSA, saving_name='Roth', allocation_mode='fixed', allocation_value=6000)
        pct = dict(TBA, saving_name='Pct', allocation_mode='percent', allocation_value=50)
        fi = PlanObject(make_plan(['Custom', roth, pct, dict(TBA)])).run()
        self.assertEqual(fi.accounts[1]['contribution_amounts'], [4000] * 5)  # fixed capped by limit
        self.assertEqual(fi.accounts[2]['contribution_amounts'], [20000] * 5)  # 50% of 40000
        self.assertEqual(fi.accounts[3]['contribution_amounts'], [16000] * 5)  # the rest
        self.assertEqual(fi.unallocated_total, 0)

    def test_custom_match_only_and_summary(self):
        esrp = dict(ESRP, allocation_mode='match')
        fi = PlanObject(make_plan(['Custom', esrp])).run()
        self.assertEqual(fi.accounts[1]['contribution_amounts'], [5000] * 5)
        self.assertEqual(fi.accounts[1]['employer_contribution_amounts'], [5000] * 5)
        self.assertEqual(fi.allocation_summary['unallocated'], 35000)
        self.assertEqual(fi.allocation_summary['placed'], 5000)

    def test_dormant_account_gets_nothing_and_surplus_goes_to_hysa(self):
        old_401k = dict(ESRP, saving_name='Old 401k', current_value=50000, yearly_growth=10.0, allocation_mode='none')
        hysa = {'saving_category': 'HYSA', 'saving_name': 'Savings', 'current_value': 0, 'yearly_growth': 0.0}
        fi = PlanObject(make_plan(['Custom', old_401k, dict(HSA), hysa])).run()
        self.assertEqual(fi.accounts[1]['contribution_amounts'], [0] * 5)
        self.assertEqual(fi.accounts[1]['employer_contribution_amounts'], [0] * 5)
        self.assertEqual(fi.accounts[1]['end_amounts'][0], 55000)
        self.assertEqual(fi.accounts[2]['contribution_amounts'], [4000] * 5)
        self.assertEqual(fi.accounts[3]['contribution_amounts'], [36000] * 5)
        self.assertEqual(fi.unallocated_total, 0)
        self.assertEqual(fi.allocation_summary['unallocated'], 0)

    def test_shortfall_draws_hysa_first_then_other_accounts(self):
        hysa = {'saving_category': 'HYSA', 'saving_name': 'Savings', 'current_value': 15000, 'yearly_growth': 0.0}
        brokerage = dict(TBA, current_value=20000)
        fi = PlanObject(make_plan(['Custom', brokerage, hysa], expense=90000)).run()
        self.assertEqual(fi.accounts[2]['contribution_amounts'][:3], [-10000, -5000, 0])
        self.assertEqual(fi.accounts[1]['contribution_amounts'][:3], [0, -5000, -10000])

    def test_unallocated_savings_reported(self):
        fi = PlanObject(make_plan(['Custom', dict(ESRP)])).run()
        self.assertEqual(fi.unallocated_savings, [30000] * 5)

    def test_plan_is_not_mutated(self):
        plan = make_plan(['Simple', {'simple_net_worth': 0, 'simple_yearly_growth': 5.0}])
        PlanObject(plan).run()
        self.assertNotIn('gross_amounts', plan.incomes[0])

    def test_coast_fi_age_computed(self):
        rich = PlanObject(make_plan(['Simple', {'simple_net_worth': 600000, 'simple_yearly_growth': 10.0}])).run()
        self.assertEqual(rich.coast_fi_age, 30)
        poor = PlanObject(make_plan(['Simple', {'simple_net_worth': 1000, 'simple_yearly_growth': 0.0}])).run()
        self.assertEqual(poor.coast_fi_age, 'N/A')
        middle = PlanObject(make_plan(['Simple', {        'simple_net_worth': 500000, 'simple_yearly_growth': 10.0}])).run()
        self.assertIsInstance(middle.coast_fi_age, int)
        self.assertGreater(middle.coast_fi_age, 30)

    def test_money_negative(self):
        self.assertEqual(money(-1500), '-$1,500')


def survey_post(**overrides):
    data = {
        'plan_name': 'My Plan', 'current_age': '30', 'retirement_age': '35',
        'income_name': ['Job'], 'income_category': ['Salary'],
        'salary_starting_amount': ['100000'], 'salary_yearly_change': ['3'], 'salary_bonus_rate': ['0'],
        'salary_tax_rate': ['20'], 'salary_tax_rate_change': ['0'],
        'salary_start_age': ['Current Age'], 'salary_stop_age': ['Target Retirement Age'],
        'expense_name': ['Living'], 'expense_category': ['Recurring'],
        'recurring_expense_starting_amount': ['40000'], 'recurring_expense_yearly_change': ['2'],
        'recurring_expense_start_age': ['Current Age'], 'recurring_expense_stop_age': ['Target Retirement Age'],
        'saving_option': 'Simple', 'simple_net_worth': '1000', 'simple_yearly_growth': '6',
    }
    data.update(overrides)
    return data


class EmailVerificationAndGoogleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('sam', 'sam@example.com', 'pw-12345-xyz')

    def test_token_verifies_and_goes_stale_when_email_changes(self):
        from . import auth_flows
        token = auth_flows.make_verification_token(self.user)
        self.assertFalse(Profile.objects.get_or_create(user=self.user)[0].email_verified)
        self.client.get(reverse('verify_email', args=[token]))
        self.assertTrue(Profile.objects.get(user=self.user).email_verified)
        self.user.email = 'new@example.com'
        self.user.save()
        self.assertIsNone(auth_flows.read_verification_token(token))
        self.assertIsNone(auth_flows.read_verification_token('garbage'))

    def test_signup_sends_verification_and_blocks_upgrade_until_verified(self):
        from django.core import mail
        self.client.post(reverse('signupuser'), {'email': 'newbie@example.com',
                                                 'password1': 'Str0ng-pass-99', 'password2': 'Str0ng-pass-99'})
        welcome, confirmation = mail.outbox
        self.assertEqual(welcome.subject, 'Welcome to michifi')
        self.assertIn(reverse('lab_home'), welcome.body)
        self.assertEqual(confirmation.subject, 'Confirm your michifi email')
        self.assertIn('expires in 3 days', confirmation.body)
        for message in (welcome, confirmation):
            self.assertIn('favicon-192.png', message.alternatives[0][0])
        user = User.objects.get(email='newbie@example.com')
        self.assertEqual(user.username, 'newbie')
        with self.settings(PREMIUM_DEMO_UPGRADE=True):
            self.client.post(reverse('myaccount'), {'action': 'upgrade'})
            self.assertFalse(Profile.objects.get(user=user).is_premium)
            Profile.objects.filter(user=user).update(email_verified=True)
            self.client.post(reverse('myaccount'), {'action': 'upgrade'})
            self.assertTrue(Profile.objects.get(user=user).is_premium)

    def test_login_with_email_and_unique_generated_usernames(self):
        for _ in range(2):
            self.client.logout()
        self.client.post(reverse('signupuser'), {'email': 'sam@other.com', 'password1': 'Str0ng-pass-99', 'password2': 'Str0ng-pass-99'})
        self.assertEqual(User.objects.get(email='sam@other.com').username, 'sam2')
        self.client.logout()
        self.client.post(reverse('loginuser'), {'email': 'SAM@OTHER.com', 'password': 'Str0ng-pass-99'})
        self.assertIn('_auth_user_id', self.client.session)

    def test_check_email_endpoint(self):
        url = reverse('check_email')
        self.assertFalse(self.client.get(url, {'email': 'SAM@example.com'}).json()['available'])
        self.assertTrue(self.client.get(url, {'email': 'free@example.com'}).json()['available'])

    def test_password_complexity_enforced_on_signup(self):
        base = {'email': 'pw@example.com'}
        for weak in ('alllowercase-pass', 'NoNumbers-here', 'NoSpecial1234x'):
            self.client.post(reverse('signupuser'), {**base, 'password1': weak, 'password2': weak})
            self.assertFalse(User.objects.filter(email='pw@example.com').exists(), weak)
        good = 'Str0ng-pass-99'
        self.client.post(reverse('signupuser'), {**base, 'password1': good, 'password2': good})
        self.assertTrue(User.objects.filter(email='pw@example.com').exists())

    def test_google_login_disabled_without_credentials(self):
        response = self.client.get(reverse('google_login'))
        self.assertRedirects(response, reverse('loginuser'), fetch_redirect_response=False)

    def test_google_callback_creates_and_links_accounts(self):
        from unittest import mock
        session = self.client.session
        session['google_state'] = 'abc'
        session.save()
        info = {'email': 'sam@example.com', 'email_verified': True, 'given_name': 'Sam'}
        with mock.patch('FIRE.auth_flows.fetch_google_profile', return_value=info):
            self.client.get(reverse('google_callback'), {'state': 'wrong', 'code': 'x'})
            self.assertNotIn('_auth_user_id', self.client.session)
            session = self.client.session
            session['google_state'] = 'abc'
            session.save()
            self.client.get(reverse('google_callback'), {'state': 'abc', 'code': 'x'})
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())
        self.assertTrue(Profile.objects.get(user=self.user).email_verified)

        self.client.logout()
        session = self.client.session
        session['google_state'] = 'def'
        session['google_destination'] = 'connected'
        session.save()
        info = {'email': 'fresh@example.com', 'email_verified': True}
        with mock.patch('FIRE.auth_flows.fetch_google_profile', return_value=info):
            response = self.client.get(reverse('google_callback'), {'state': 'def', 'code': 'x'})
            self.assertEqual(response.url, reverse('myaccount') + '#connected')
        fresh = User.objects.get(email='fresh@example.com')
        self.assertTrue(Profile.objects.get(user=fresh).email_verified)


@override_settings(STRIPE_ENABLED=False, PREMIUM_DEMO_UPGRADE=True)
class SurveyAndPermissionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner', 'owner@example.com', 'pw-12345-xyz')
        self.other = User.objects.create_user('other', 'other@example.com', 'pw-12345-xyz')

    def make_premium(self, *users):
        for user in users:
            Profile.objects.update_or_create(user=user, defaults={'is_premium': True, 'email_verified': True})

    def create_plan(self):
        response = self.client.post(reverse('newplan'), survey_post())
        self.assertEqual(response.status_code, 302)
        return Plan.objects.get(pk=resolve(response.url).kwargs['plan_id'])

    def test_survey_creates_plan_and_dashboard_renders(self):
        plan = self.create_plan()
        response = self.client.get(reverse('runplan', args=[plan.id]))
        self.assertEqual(response.status_code, 200)

    def test_survey_validation(self):
        for field, value in {'retirement_age': '30', 'salary_tax_rate': ['150'], 'simple_net_worth': 'abc'}.items():
            response = self.client.post(reverse('newplan'), survey_post(**{field: value}))
            self.assertEqual(response.status_code, 200, field)
        self.assertEqual(Plan.objects.count(), 0)

    def test_survey_ignores_coast_fire_age_and_dashboard_shows_coast_fi(self):
        plan_response = self.client.post(reverse('newplan'), survey_post(coast_fire_age='32'))
        self.assertEqual(plan_response.status_code, 302)
        plan = Plan.objects.latest('created_at')
        page = self.client.get(reverse('runplan', args=[plan.id])).content.decode()
        self.assertIn('id="kpi-coast-fi"', page)
        self.assertNotIn('name="coast_fire_age"', page)

    def test_dashboard_modals_have_guard_and_hidden_errors(self):
        self.client.force_login(self.owner)
        plan = self.create_plan()
        page = self.client.get(reverse('runplan', args=[plan.id])).content.decode()
        self.assertNotIn('fireModalGuard', page)
        self.assertNotIn('<form method="post" action="/lab', page)
        self.assertIn('Coast FI age', page)

    def test_csv_download(self):
        self.make_premium(self.owner)
        self.client.force_login(self.owner)
        plan = self.create_plan()
        response = self.client.get(reverse('downloadplan', args=[plan.id]))
        self.assertEqual(response['Content-Type'], 'text/csv')

    def test_pdf_download(self):
        self.make_premium(self.owner)
        self.client.force_login(self.owner)
        plan = self.create_plan()
        response = self.client.get(reverse('downloadpdf', args=[plan.id]))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_free_users_are_paywalled(self):
        self.client.force_login(self.owner)
        plan = self.create_plan()
        for url in (reverse('downloadplan', args=[plan.id]), reverse('downloadpdf', args=[plan.id]), reverse('compareplans')):
            response = self.client.get(url)
            self.assertRedirects(response, reverse('myaccount'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('whatif', args=[plan.id])).status_code, 403)
        page = self.client.get(reverse('runplan', args=[plan.id])).content.decode()
        self.assertNotIn('id="whatif-retirement"', page)
        self.assertIn('Unlock with Premium', page)

    def test_free_plan_limit_and_premium_lifts_it(self):
        self.client.force_login(self.owner)
        self.create_plan()
        blocked = self.client.post(reverse('newplan'), survey_post())
        self.assertEqual(blocked.status_code, 200)
        self.assertRedirects(self.client.get(reverse('newplan')), reverse('lab_home'), fetch_redirect_response=False)
        self.assertEqual(Plan.objects.filter(user=self.owner).count(), 1)
        self.make_premium(self.owner)
        self.assertEqual(self.client.post(reverse('newplan'), survey_post()).status_code, 302)

    def test_membership_counts_only_owned_life_plans(self):
        from lab.models import Scenario

        self.client.force_login(self.owner)
        self.create_plan()  # Legacy survey plan
        Scenario.objects.create(owner=self.other, age=35)
        Scenario.objects.create(age=30)
        self.assertContains(self.client.get(reverse('myaccount')), 'Saved life plans: <strong>0</strong> of 1')
        Scenario.objects.create(owner=self.owner, age=40)
        self.assertContains(self.client.get(reverse('myaccount')), 'Saved life plans: <strong>1</strong> of 1')
        self.make_premium(self.owner)
        self.assertContains(self.client.get(reverse('myaccount')), 'Saved life plans: <strong>1</strong> of 50')

    def test_my_account_upgrade_downgrade_and_details(self):
        self.assertEqual(self.client.get(reverse('myaccount')).status_code, 302)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse('myaccount')), 'Upgrade to Premium')
        self.client.post(reverse('myaccount'), {'action': 'upgrade'})
        self.assertFalse(Profile.objects.get(user=self.owner).is_premium)
        Profile.objects.filter(user=self.owner).update(email_verified=True)
        self.client.post(reverse('myaccount'), {'action': 'upgrade'})
        self.assertTrue(Profile.objects.get(user=self.owner).is_premium)
        with self.settings(PREMIUM_DEMO_UPGRADE=False):
            self.client.post(reverse('myaccount'), {'action': 'downgrade'})
            self.client.post(reverse('myaccount'), {'action': 'upgrade'})
        self.assertFalse(Profile.objects.get(user=self.owner).is_premium)
        bad = self.client.post(reverse('myaccount'), {'action': 'profile', 'email': 'other@example.com'})
        self.assertContains(bad, 'already associated')
        self.client.post(reverse('myaccount'), {'action': 'profile', 'email': 'new@example.com', 'first_name': 'Sam'})
        self.owner.refresh_from_db()
        self.assertEqual((self.owner.email, self.owner.first_name), ('new@example.com', 'Sam'))

    def test_delete_account_requires_password(self):
        self.client.force_login(self.owner)
        self.client.post(reverse('myaccount'), {'action': 'delete', 'password': 'wrong'})
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())
        self.client.post(reverse('myaccount'), {'action': 'delete', 'password': 'pw-12345-xyz'})
        self.assertFalse(User.objects.filter(pk=self.owner.pk).exists())

    def test_delete_cancels_stripe_subscription(self):
        from unittest import mock
        profile = Profile.objects.get_or_create(user=self.owner)[0]
        profile.stripe_customer_id = 'cus_123'
        profile.save()
        self.client.force_login(self.owner)
        with self.settings(STRIPE_ENABLED=True), \
                mock.patch('FIRE.billing._client') as client:
            client.return_value.Subscription.list.return_value = {'data': [{'id': 'sub_1'}]}
            self.client.post(reverse('myaccount'), {'action': 'delete', 'password': 'pw-12345-xyz'})
            client.return_value.Subscription.cancel.assert_called_once_with('sub_1')
        self.assertFalse(User.objects.filter(pk=self.owner.pk).exists())

    def test_delete_keeps_account_if_plaid_revocation_fails(self):
        from unittest.mock import patch
        from lab.models import PlaidConnection

        conn = PlaidConnection.objects.create(owner=self.owner, institution_id='sandbox-bank',
                                              encrypted_token='test-ciphertext', environment='sandbox')
        self.client.force_login(self.owner)
        with patch('lab.connections.disconnect', side_effect=ConnectionError) as remove:
            response = self.client.post(reverse('myaccount'), {'action': 'delete', 'password': 'pw-12345-xyz'})
        remove.assert_called_once_with(conn)
        self.assertContains(response, 'disconnect all linked institutions')
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())
        self.assertTrue(PlaidConnection.objects.filter(pk=conn.pk).exists())

    def test_delete_blocked_if_stripe_cancel_fails(self):
        from unittest import mock
        profile = Profile.objects.get_or_create(user=self.owner)[0]
        profile.stripe_customer_id = 'cus_123'
        profile.save()
        self.client.force_login(self.owner)
        with self.settings(STRIPE_ENABLED=True), \
                mock.patch('FIRE.billing._client', side_effect=RuntimeError('boom')):
            self.client.post(reverse('myaccount'), {'action': 'delete', 'password': 'pw-12345-xyz'})
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())

    def test_google_only_user_gets_password_reset_email(self):
        google = User.objects.create_user('g_user', 'g@example.com')
        google.set_unusable_password()
        google.save()
        from django.core import mail
        self.client.post(reverse('password_reset'), {'email': 'g@example.com'})
        self.assertEqual(len(mail.outbox), 1)

    def test_other_users_cannot_touch_owned_plan(self):
        self.client.force_login(self.owner)
        plan = self.create_plan()
        self.client.logout()
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse('deleteplan', args=[plan.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse('downloadplan', args=[plan.id])).status_code, 404)
        self.assertTrue(Plan.objects.filter(pk=plan.pk).exists())

    def test_signup_rejects_duplicate_email(self):
        response = self.client.post(reverse('signupuser'), {
            'email': 'OWNER@example.com', 'password1': 'Str0ng-pass-99', 'password2': 'Str0ng-pass-99'})
        self.assertEqual(User.objects.filter(email__iexact='owner@example.com').count(), 1)
        self.assertEqual(response.status_code, 200)

    @override_settings(STRIPE_ENABLED=True, STRIPE_MONTHLY_PRICE_ID='price_m')
    def test_landing_varies_by_auth_state(self):
        anon = self.client.get(reverse('landing')).content.decode()
        self.assertNotIn('Quick estimate', anon)
        self.assertIn('Sign up to get Premium', anon)
        self.client.force_login(self.owner)
        self.create_plan()
        page = self.client.get(reverse('landing')).content.decode()
        self.assertIn('Open dashboard', page)
        self.assertIn('Upgrade to Premium', page)
        self.make_premium(self.owner)
        self.assertNotIn('Upgrade to Premium', self.client.get(reverse('landing')).content.decode())

    def test_myplans_redirects_signed_in_user_without_plans(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse('landing')).status_code, 200)
        self.assertRedirects(self.client.get(reverse('userplans')), reverse('myaccount') + '#premium', fetch_redirect_response=False)

    def test_legacy_domain_redirects_to_current_site(self):
        response = self.client.get('/faq/?x=1', HTTP_HOST='fiplanner.app')
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], 'https://michifi.com/faq/?x=1')
        self.assertEqual(self.client.post('/stripe/webhook/', HTTP_HOST='www.fiplanner.app').status_code, 308)

    def test_dashboard_embeds_chart_json_and_lists_show_fi_age(self):
        self.client.force_login(self.owner)
        plan = self.create_plan()
        page = self.client.get(reverse('runplan', args=[plan.id])).content.decode()
        self.assertIn('id="plan-chart-data"', page)
        self.assertNotIn('data-networths', page)
        self.assertContains(self.client.get(reverse('legacy_plans')), 'FI Age')

    def test_about_page_is_public(self):
        self.assertContains(self.client.get(reverse('about')), 'not financial')

    def test_whatif_returns_projection_and_enforces_access(self):
        self.make_premium(self.owner)
        self.client.force_login(self.owner)
        plan = self.create_plan()
        url = reverse('whatif', args=[plan.id])
        base = self.client.get(url).json()
        more = self.client.get(url, {'extra_savings': 20000}).json()
        self.assertEqual(set(['ages', 'net_worths', 'magic_numbers', 'fi_age']) - set(more), set())
        self.assertGreater(more['net_worths'][-1], base['net_worths'][-1])
        self.client.logout()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_withdrawal_is_premium_and_models_depletion(self):
        self.client.force_login(self.owner)
        plan = self.create_plan()
        url = reverse('withdrawal', args=[plan.id])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertContains(self.client.get(reverse('runplan', args=[plan.id])), 'Unlock with Premium')
        self.make_premium(self.owner)
        base = self.client.get(url, {'end_age': 95}).json()
        heavy = self.client.get(url, {'end_age': 110, 'spending': 200, 'return': 0}).json()
        self.assertEqual(len(base['ages']), base['end_age'] - base['start_age'])
        self.assertTrue(0 <= base['success_probability'] <= 100)
        self.assertIsNotNone(heavy['depleted_age'])
        self.assertLessEqual(heavy['success_probability'], base['success_probability'])
        self.assertContains(self.client.get(reverse('runplan', args=[plan.id])), 'WithdrawalChart')
        self.client.logout()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_dashboard_has_scenarios_and_whatif_panel(self):
        self.client.force_login(self.owner)
        plan = self.create_plan()
        page = self.client.get(reverse('runplan', args=[plan.id])).content.decode()
        self.assertIn('whatif-panel', page)
        self.assertIn('"p10"', page)
        self.assertIn('success_probability', page)

    def test_userplans_search_and_sort(self):
        self.client.force_login(self.owner)
        self.make_premium(self.owner)
        first = self.create_plan()
        first.plan_name = 'Alpha'
        first.save()
        second = self.create_plan()
        second.plan_name = 'Zeta'
        second.save()
        found = self.client.get(reverse('legacy_plans'), {'q': 'zet'}).content.decode()
        self.assertIn('Zeta', found)
        self.assertNotIn('Alpha', found)
        ordered = self.client.get(reverse('legacy_plans'), {'sort': 'name', 'dir': 'desc'}).content.decode()
        self.assertLess(ordered.index('Zeta'), ordered.index('Alpha'))

    def test_anonymous_plan_limit(self):
        from .views import MAX_ANONYMOUS_PLANS
        for _ in range(MAX_ANONYMOUS_PLANS):
            self.assertEqual(self.client.post(reverse('newplan'), survey_post()).status_code, 302)
        self.assertEqual(Plan.objects.count(), MAX_ANONYMOUS_PLANS)
        blocked = self.client.post(reverse('newplan'), survey_post())
        self.assertEqual(Plan.objects.count(), MAX_ANONYMOUS_PLANS)
        self.assertNotEqual(blocked.status_code, 500)

    def test_password_reset_pages_and_custom_404(self):
        self.assertContains(self.client.get(reverse('password_reset')), 'Reset password')
        self.assertContains(self.client.get(reverse('loginuser')), 'Forgot your password?')
        self.client.raise_request_exception = False
        missing = self.client.get('/no-such-page/')
        self.assertContains(missing, 'Page not found', status_code=404)

    def test_compare_plans_requires_own_plans(self):
        self.make_premium(self.owner, self.other)
        self.client.force_login(self.owner)
        first, second = self.create_plan(), self.create_plan()
        ok = self.client.get(reverse('compareplans'), {'plans': [first.id, second.id]})
        self.assertEqual(ok.status_code, 200)
        self.assertContains(ok, 'compare-data')
        self.client.logout()
        self.client.force_login(self.other)
        denied = self.client.get(reverse('compareplans'), {'plans': [first.id, second.id]})
        self.assertEqual(denied.status_code, 302)
        self.assertEqual(self.client.get(reverse('compareplans'), {'plans': ['nope', first.id]}).status_code, 302)



@override_settings(STRIPE_ENABLED=True, STRIPE_SECRET_KEY='sk_test_x', STRIPE_WEBHOOK_SECRET='whsec_x',
                   STRIPE_MONTHLY_PRICE_ID='price_m', STRIPE_YEARLY_PRICE_ID='price_y', PREMIUM_DEMO_UPGRADE=False)
class StripeBillingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('payer', 'payer@example.com', 'Str0ng-pass-99')
        Profile.objects.update_or_create(user=self.user, defaults={'email_verified': True, 'stripe_customer_id': 'cus_1'})
        self.client.force_login(self.user)

    def send(self, kind, obj, event_id='evt_1', subscriptions=()):
        event = {'id': event_id, 'type': kind, 'data': {'object': obj}}
        with mock.patch('stripe.Webhook.construct_event', return_value=event), \
                mock.patch('FIRE.billing._subscriptions', return_value=subscriptions), \
                self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('stripe_webhook'), '{}', content_type='application/json',
                                    HTTP_STRIPE_SIGNATURE='sig')

    def sub(self, price='price_m', status='active', sub_id='sub_1', product='prod_example'):
        return {'id': sub_id, 'customer': 'cus_1', 'status': status, 'created': 1,
                'items': {'data': [{'id': 'si_1', 'price': {'id': price, 'product': product}, 'quantity': 1}]}}

    def test_checkout_redirects_to_stripe_and_requires_verified_email(self):
        with mock.patch('FIRE.billing.create_checkout_url', return_value='https://checkout.stripe.test/s') as create:
            response = self.client.post(reverse('start_checkout'), {'interval': 'year'})
        self.assertEqual(response['Location'], 'https://checkout.stripe.test/s')
        create.assert_called_once()
        self.assertEqual(create.call_args[0][1], 'year')
        Profile.objects.filter(user=self.user).update(email_verified=False)
        with mock.patch('FIRE.billing.create_checkout_url') as create:
            response = self.client.post(reverse('start_checkout'), {'interval': 'month'})
        create.assert_not_called()
        self.assertRedirects(response, reverse('myaccount'), fetch_redirect_response=False)

    def test_webhook_grants_and_revokes_premium(self):
        sub = self.sub()
        self.assertEqual(self.send('customer.subscription.created', sub, subscriptions=[sub]).status_code, 200)
        self.assertTrue(Profile.objects.get(user=self.user).is_premium)
        sub['status'] = 'canceled'
        self.send('customer.subscription.deleted', sub, 'evt_2', [sub])
        profile = Profile.objects.get(user=self.user)
        self.assertFalse(profile.is_premium)
        self.assertEqual(profile.stripe_status, 'canceled')

    def test_premium_emails_sent_only_on_transitions(self):
        from django.core import mail
        def send(event_type, status):
            sub = self.sub(status=status)
            self.send(event_type, sub, 'evt_' + event_type, [sub])
        mail.outbox.clear()
        send('customer.subscription.created', 'active')
        send('customer.subscription.updated', 'active')
        self.assertEqual([m.subject for m in mail.outbox], ['Welcome to michifi Premium'])
        self.assertIn('Premium', mail.outbox[0].body)
        self.assertNotIn('<', mail.outbox[0].body)
        send('customer.subscription.deleted', 'canceled')
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('ended', mail.outbox[1].subject)

    def test_payment_failed_email(self):
        from django.core import mail
        mail.outbox.clear()
        for _ in range(2):
            self.send('invoice.payment_failed', {'customer': 'cus_1'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('payment', mail.outbox[0].subject.lower())

    @override_settings(STRIPE_CONNECTED_YEARLY_PRICE_ID='price_connected', STRIPE_MONTHLY_PRODUCT_ID='prod_legacy')
    def test_connected_entitlement_reconciles_current_prices_not_event_order_or_metadata(self):
        premium = self.sub(price='price_legacy', product='prod_legacy')
        connected = self.sub(price='price_connected', status='trialing', sub_id='sub_replacement')
        unrelated = self.sub(price='price_unknown', sub_id='sub_other')
        unrelated['metadata'] = {'tier': 'connected'}
        def check(event_id, snapshot, current, expected):
            response = self.send('customer.subscription.updated', snapshot, event_id, current)
            self.assertEqual(response.status_code, 200)
            profile = Profile.objects.get(user=self.user)
            self.assertEqual(profile.membership_tier, expected)
            self.assertEqual(profile.is_premium, expected != 'free')
        with mock.patch('FIRE.emails.connected_welcome_email', create=True) as welcome, \
                mock.patch('FIRE.emails.connected_ended_email', create=True) as ended:
            check('evt_1', premium, [premium], 'premium')
            check('evt_2', connected, [connected, premium], 'connected')
            check('evt_3', premium, [premium, connected], 'connected')
            check('evt_3', premium, [premium, connected], 'connected')
            welcome.assert_called_once_with(self.user)
            connected['status'] = 'past_due'
            check('evt_4', premium, [premium, connected], 'premium')
            ended.assert_called_once_with(self.user, 'premium')
            check('evt_5', self.sub(price='price_connected'), [unrelated, connected], 'free')

    @override_settings(STRIPE_CONNECTED_MONTHLY_PRICE_ID='price_con_m')
    def test_connected_checkout_selects_price_and_changes_existing_subscription_in_portal(self):
        from . import billing
        profile = Profile.objects.get(user=self.user)
        with mock.patch('lab.connections.member_access_configured', return_value=True), \
                mock.patch('FIRE.billing._client') as stripe_client:
            client = stripe_client.return_value
            checkout = client.checkout.Session
            checkout.create.return_value = {'url': 'https://checkout.stripe.test/go'}
            portal = client.billing_portal.Session
            portal.create.return_value = {'url': 'https://billing.stripe.test/go'}
            self.assertContains(self.client.get(reverse('myaccount')), 'Upgrade to Connected')
            self.assertIsNone(billing.create_checkout_url(profile, 'year', 'connected'))
            self.assertEqual(billing.create_checkout_url(profile, 'month', 'connected'), checkout.create.return_value['url'])
            self.assertEqual(checkout.create.call_args.kwargs['line_items'], [{'price': 'price_con_m', 'quantity': 1}])
            client.Subscription.list.return_value.auto_paging_iter.return_value = [self.sub()]
            self.assertEqual(billing.create_checkout_url(profile, 'month', 'connected'), portal.create.return_value['url'])
            self.assertEqual(portal.create.call_args.kwargs['flow_data']['subscription_update_confirm'],
                             {'subscription': 'sub_1', 'items': [{'id': 'si_1', 'price': 'price_con_m', 'quantity': 1}]})
            self.assertEqual(checkout.create.call_count, 1)

    def test_lapsed_member_can_only_revoke_owned_items(self):
        from lab.models import PlaidConnection
        mine = PlaidConnection.objects.create(owner=self.user, institution_name='My Institution')
        other = PlaidConnection.objects.create(owner=User.objects.create_user('other'), institution_name='Other Bank')
        path = reverse('myaccount')
        with self.settings(LAB_ENABLED=False), mock.patch('lab.connections.disconnect') as disconnect:
            page = self.client.get(path)
            self.assertContains(page, 'Disconnect My Institution')
            self.assertNotContains(page, 'Other Bank')
            self.assertEqual(self.client.get(reverse('connected_accounts')).status_code, 404)
            self.client.post(path, {'action': 'disconnect', 'connection_id': mine.pk})
            payload = {'action': 'disconnect', 'connection_id': other.pk, 'confirm': 'yes'}
            self.assertEqual(self.client.post(path, payload).status_code, 404)
            disconnect.assert_not_called()
            self.client.post(path, {**payload, 'connection_id': mine.pk})
            disconnect.assert_called_once_with(mine)

    def test_webhook_rejects_bad_signature(self):
        response = self.client.post(reverse('stripe_webhook'), '{}', content_type='application/json',
                                    HTTP_STRIPE_SIGNATURE='bad')
        self.assertEqual(response.status_code, 400)


class LegalAndEmailTemplateTests(TestCase):
    @override_settings(SITE_URL='https://planner.example')
    def test_connected_membership_messages(self):
        from django.core import mail
        from .emails import connected_ended_email, connected_welcome_email
        user = User.objects.create_user('connected', 'connected@example.com')
        self.assertTrue(connected_welcome_email(user))
        message = mail.outbox[-1]
        self.assertIn('once every seven days', message.body)
        self.assertIn('https://planner.example' + reverse('myaccount') + '#connected', message.body)
        self.assertIn('src="https://planner.example/static/favicon-192.png"', message.alternatives[0][0])
        for tier, copy in [('premium', 'Premium planning tools'), ('free', 'now on the Free plan')]:
            self.assertTrue(connected_ended_email(user, tier))
            self.assertIn(copy, mail.outbox[-1].body)

    @override_settings(STRIPE_ENABLED=True, STRIPE_MONTHLY_PRICE_ID='', STRIPE_MONTHLY_PRODUCT_ID='',
                       STRIPE_YEARLY_PRICE_ID='price_y')
    def test_pricing_distinguishes_unavailable_intervals(self):
        with mock.patch('lab.connections.member_access_configured', return_value=True), self.settings(
            STRIPE_WEBHOOK_SECRET='test', STRIPE_CONNECTED_YEARLY_PRICE_ID='price_connected_year',
            STRIPE_CONNECTED_MONTHLY_PRICE_ID='',
        ):
            home = self.client.get(reverse('landing'))
            for price in ('$2.99', '$5.99'):
                self.assertContains(home, f'{price}</strong> / month<small>Monthly billing unavailable')
            for price in ('$17.99', '$35.99'):
                self.assertContains(home, f'{price}</strong> / year</p>')
            self.client.force_login(User.objects.create_user('pricing-reader'))
            account = self.client.get(reverse('myaccount'))
            self.assertContains(account, '$2.99/month or $17.99/year')
            self.assertContains(account, '$5.99/month or $35.99/year')
            for response in (home, account):
                self.assertContains(response, 'Save about 50% compared with 12 monthly payments.')

    @override_settings(GOOGLE_CLIENT_ID='client', GOOGLE_CLIENT_SECRET='secret')
    def test_signup_preserves_connected_destination(self):
        url = reverse('signupuser') + '?next=connected'
        self.assertContains(self.client.get(url), reverse('google_login') + '?next=connected')
        password = 'Str0ng-pass-99!'
        response = self.client.post(url, {'email': 'new@example.com', 'password1': password, 'password2': password})
        self.assertRedirects(response, reverse('myaccount') + '#connected', fetch_redirect_response=False)

    def test_legal_pages_and_footer_links(self):
        for name in ('privacy', 'terms'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        html = self.client.get(reverse('about')).content.decode()
        self.assertIn(reverse('privacy'), html)
        self.assertIn(reverse('terms'), html)

    def test_password_reset_email_is_branded_html(self):
        from django.core import mail
        User.objects.create_user('reset', 'reset@example.com', 'Str0ng-pass-99')
        self.client.post(reverse('password_reset'), {'email': 'reset@example.com'})
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertIn('michifi', message.subject)
        self.assertNotIn('FIRE Simulator', message.body)
        self.assertEqual(message.alternatives[0][1], 'text/html')
        self.assertIn('/password-reset/', message.alternatives[0][0])


class FaqFeedbackTests(TestCase):
    def test_faq_page_has_schema_and_footer_link(self):
        r = self.client.get('/faq/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('application/ld+json', html)
        self.assertIn('FAQPage', html)
        self.assertIn('href="/faq/"', self.client.get('/about/').content.decode())

    def test_share_preview_tags(self):
        html = self.client.get('/').content.decode()
        self.assertIn('property="og:image" content="', html)
        self.assertIn('og-image.png', html)
        self.assertIn('twitter:card" content="summary_large_image"', html)

    def test_robots_and_sitemap(self):
        self.assertIn('Sitemap:', self.client.get('/robots.txt').content.decode())
        self.assertIn('/faq/', self.client.get('/sitemap.xml').content.decode())

    def test_signup_from_upgrade_button_lands_on_premium_section(self):
        data = {'email': 'up@example.com', 'password1': 'Str0ng-pass-99!', 'password2': 'Str0ng-pass-99!'}
        r = self.client.post(reverse('signupuser') + '?next=upgrade', data)
        self.assertEqual(r.url, reverse('myaccount') + '#premium')
        self.assertContains(self.client.get(reverse('myaccount')), 'id="premium"')

    def test_public_learn_and_calculator_pages(self):
        for url in ['/learn/', '/fire-calculator/', '/coast-fire-calculator/', '/learn/what-is-coast-fire/', '/learn/having-kids-on-the-path-to-fire/', '/learn/retirement-expenses-and-healthcare-costs/']:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get('/learn/nope/').status_code, 404)
        sitemap = self.client.get('/sitemap.xml').content.decode()
        self.assertIn('/learn/what-is-fire/', sitemap)
        self.assertIn('/coast-fire-calculator/', sitemap)

    def test_private_pages_are_noindex_not_disallowed(self):
        self.assertNotIn('Disallow', self.client.get('/robots.txt').content.decode())
        self.assertEqual(self.client.get('/myplans/')['X-Robots-Tag'], 'noindex, nofollow')
        self.assertNotIn('X-Robots-Tag', self.client.get('/'))

    def test_feedback_sends_email(self):
        from django.core import mail
        from .models import Feedback
        r = self.client.post('/feedback/', {'category': 'Bug Report', 'feedback': 'Broken', 'reply_email': 'a@b.com'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Feedback.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['hello@michifi.com'])

    def test_feedback_honeypot_and_invalid(self):
        from django.core import mail
        from .models import Feedback
        self.client.post('/feedback/', {'category': 'Bug Report', 'feedback': 'x', 'website': 'spam'})
        self.client.post('/feedback/', {'category': 'Nope', 'feedback': 'x'})
        self.assertEqual(Feedback.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_premium_copy_mentions_pdf(self):
        self.assertIn('PDF', self.client.get('/').content.decode())



class RenamePlanTests(TestCase):
    def test_rename_only_own_plan(self):
        u = User.objects.create_user('r1', 'r1@x.com', 'Passw0rd!x')
        o = User.objects.create_user('r2', 'r2@x.com', 'Passw0rd!x')
        p = Plan.objects.create(user=u, plan_name='Old', current_age=30, retirement_age=65)
        self.client.login(username='r2', password='Passw0rd!x')
        self.assertEqual(self.client.post(f'/renameplan/{p.id}', {'plan_name': 'X'}).status_code, 404)
        self.client.login(username='r1', password='Passw0rd!x')
        self.client.post(f'/renameplan/{p.id}', {'plan_name': ' New '})
        p.refresh_from_db()
        self.assertEqual(p.plan_name, 'New')



class RateLimitTests(TestCase):
    def test_login_is_rate_limited(self):
        from django.core.cache import cache
        cache.clear()
        with override_settings(RATELIMIT_ENABLED=True):
            codes = [self.client.post('/login/', {'email': 'a@b.com', 'password': 'x'}).status_code for _ in range(12)]
        cache.clear()
        self.assertEqual(codes[0], 200)
        self.assertEqual(codes[-1], 429)

class ClientIpTests(TestCase):
    def test_forwarded_ip_used_only_with_trusted_hops(self):
        from django.test import RequestFactory, override_settings
        from .ratelimit import _client_ip
        req = RequestFactory().get('/', HTTP_X_FORWARDED_FOR='6.6.6.6, 1.2.3.4', REMOTE_ADDR='10.0.0.1')
        with override_settings(TRUSTED_PROXY_HOPS=0):
            self.assertEqual(_client_ip(req), '10.0.0.1')
        with override_settings(TRUSTED_PROXY_HOPS=1):
            self.assertEqual(_client_ip(req), '1.2.3.4')


class CustomSavingsPremiumTests(TestCase):
    def custom_post(self):
        return survey_post(saving_option='Custom', saving_name=['Mine'], saving_category=['TBA'],
                           tba_current_value=['500'], tba_yearly_growth=['6'])

    def setUp(self):
        self.user = User.objects.create_user('cust', 'cust@example.com', 'pw-12345-xyz')
        self.client.force_login(self.user)

    def test_free_user_cannot_use_custom(self):
        self.assertEqual(self.client.get(reverse('savings-method'), {'saving_option': 'Custom'}).status_code, 200)
        page = self.client.get(reverse('savings-method'), {'saving_option': 'Custom'}).content.decode()
        self.assertIn('Premium feature', page)
        self.assertNotIn('id="saving-div"', page)
        response = self.client.post(reverse('newplan'), self.custom_post())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Plan.objects.count(), 0)

    def test_premium_user_can_use_custom(self):
        Profile.objects.update_or_create(user=self.user, defaults={'is_premium': True})
        page = self.client.get(reverse('savings-method'), {'saving_option': 'Custom'}).content.decode()
        self.assertIn('data-sortable', page)
        self.assertEqual(self.client.post(reverse('newplan'), self.custom_post()).status_code, 302)

    def test_custom_allows_multiple_accounts_per_type_with_rules(self):
        Profile.objects.update_or_create(user=self.user, defaults={'is_premium': True})
        post = survey_post(saving_option='Custom', saving_name=['A', 'B', 'Cash'],
                           saving_category=['TBA', 'TBA', 'HYSA'],
                           tba_current_value=['0', '5'], tba_yearly_growth=['6', '5'],
                           hysa_current_value=['100'], hysa_yearly_growth=['4'],
                           allocation_mode=['fixed', 'none', 'limit'], allocation_value=['1000', '0', '0'])
        self.assertEqual(self.client.post(reverse('newplan'), post).status_code, 302)
        saved = Plan.objects.latest('created_at').savings
        self.assertEqual([s['saving_name'] for s in saved[1:]], ['A', 'B', 'Cash'])
        self.assertEqual(saved[1]['allocation_mode'], 'fixed')
        self.assertEqual(saved[1]['allocation_value'], 1000)
        self.assertEqual(saved[2]['allocation_mode'], 'none')
        self.assertEqual(saved[2]['current_value'], 5)
        self.assertEqual(saved[3]['saving_category'], 'HYSA')

    def test_hysa_is_custom_only(self):
        post = survey_post(saving_option='Recommended', saving_name=['Cash'], saving_category=['HYSA'],
                           hysa_current_value=['1'], hysa_yearly_growth=['4'])
        self.assertEqual(self.client.post(reverse('newplan'), post).status_code, 200)
        self.assertEqual(Plan.objects.count(), 0)

    def test_recommended_is_fixed_order_and_not_sortable(self):
        page = self.client.get(reverse('savings-method'), {'saving_option': 'Recommended'}).content.decode()
        self.assertNotIn('data-sortable', page)
        post = survey_post(saving_option='Recommended', saving_name=['T', 'E'], saving_category=['TBA', 'ESRP'],
                           tba_current_value=['1'], tba_yearly_growth=['6'], esrp_current_value=['1'],
                           esrp_yearly_growth=['6'], esrp_contribution_rate=['3'], esrp_contribution_limit=['23000'],
                           esrp_contribution_limit_step=['500'])
        self.assertEqual(self.client.post(reverse('newplan'), post).status_code, 302)
        saved = Plan.objects.latest('created_at').savings
        self.assertEqual([s['saving_category'] for s in saved[1:]], ['ESRP', 'TBA'])

    def test_favicon_linked(self):
        self.assertIn('rel="icon"', self.client.get('/', follow=True).content.decode())
        self.assertEqual(self.client.get('/favicon.ico').status_code, 301)


class AnonymousLiveTableTests(TestCase):
    def test_anonymous_entries_include_live_table_hooks(self):
        page = self.client.get(reverse('income-fields'), {'income_category': 'Salary', 'min_age': 30, 'max_age': 40, 'salary_count': 0}).content.decode()
        self.assertIn('hx-get="/', page)
        self.assertIn('income-table', page)
        table = self.client.get(reverse('income-table'), {
            'income_category': 'Salary', 'min_age': 30, 'max_age': 35, 'starting_amount': 75000, 'yearly_change': 3,
            'bonus_rate': 1, 'tax_rate': 15, 'tax_rate_change': 0, 'start_age': 30, 'stop_age': 34})
        self.assertEqual(table.status_code, 200)
        self.assertIn('<table', table.content.decode())


class TemplatePlanTests(TestCase):
    def test_anonymous_template_plan_opens_dashboard(self):
        page = self.client.get(reverse('landing'))
        self.assertNotContains(page, 'Find my number')
        self.assertNotContains(page, 'Try a sample plan')
        response = self.client.post(reverse('templateplan'))
        self.assertEqual(response.status_code, 302)
        plan = Plan.objects.get()
        self.assertIsNone(plan.user)
        self.assertEqual(self.client.get(response['Location']).status_code, 200)
        self.assertEqual(self.client.get(reverse('templateplan')).status_code, 405)

    def test_template_plan_attaches_to_signed_in_user(self):
        user = User.objects.create_user('t', 't@example.com', 'pw-12345-xyz')
        self.client.force_login(user)
        self.client.post(reverse('templateplan'))
        self.assertEqual(Plan.objects.get().user, user)


class AnonymousTrialTests(TestCase):
    def setUp(self):
        self.client.post(reverse('newplan'), survey_post())
        self.plan = Plan.objects.latest('created_at')

    def test_anonymous_can_create_and_view_plan(self):
        self.assertIsNone(self.plan.user)
        page = self.client.get(reverse('runplan', args=[self.plan.id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Sign-up to gain access')

    def test_anonymous_cannot_edit_plan(self):
        before = self.plan.retirement_age
        response = self.client.post(reverse('runplan', args=[self.plan.id]), survey_post(retirement_age='40'))
        self.assertRedirects(response, reverse('signupsave', args=[self.plan.id]), fetch_redirect_response=False)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.retirement_age, before)
        htmx = self.client.post(reverse('runplan', args=[self.plan.id]), survey_post(retirement_age='40'), HTTP_HX_REQUEST='true')
        self.assertEqual(htmx['HX-Redirect'], reverse('signupsave', args=[self.plan.id]))

    def test_anonymous_cannot_download_or_copy(self):
        for name in ('downloadplan', 'downloadpdf', 'copyplan'):
            response = self.client.get(reverse(name, args=[self.plan.id]))
            self.assertEqual(response.status_code, 302, name)
            self.assertNotIn('csv', response.get('Content-Type', ''), name)

    def test_signup_claims_the_plan(self):
        response = self.client.post(reverse('signupsave', args=[self.plan.id]), {
            'email': 'new@example.com', 'first_name': 'New', 'password1': 'Str0ng!Pass99', 'password2': 'Str0ng!Pass99',
            'terms': 'on'})
        self.assertEqual(response.status_code, 302)
        self.plan.refresh_from_db()
        self.assertIsNotNone(self.plan.user)


class AnalyticsTests(TestCase):
    def test_banner_only_when_configured(self):
        self.assertNotContains(self.client.get(reverse('faq')), 'consent-banner')
        with override_settings(GA_MEASUREMENT_ID='G-TEST123'):
            page = self.client.get(reverse('faq'))
        self.assertContains(page, 'consent-banner')
        self.assertContains(page, 'G\\u002DTEST123')


class AutomaticTaxTests(TestCase):
    AUTO = {'mode': 'auto', 'filing_status': 'single', 'state': 'NONE'}

    def tax_plan(self, settings=None, salary=100000):
        plan = make_plan(['Simple', {'simple_net_worth': 0, 'simple_yearly_growth': 0.0}], salary=salary)
        if settings is not None:
            plan.tax_settings = settings
        return plan

    def test_federal_brackets_match_hand_calculation(self):
        from . import taxes
        # 100,000 - 15,750 deduction = 84,250 taxable: 10% / 12% / 22% brackets
        self.assertEqual(round(taxes.federal_income_tax(100000, 'single')), 13449)
        self.assertEqual(taxes.federal_income_tax(10000, 'single'), 0)
        self.assertLess(taxes.federal_income_tax(100000, 'married'), taxes.federal_income_tax(100000, 'single'))

    def test_plans_without_settings_keep_manual_rates(self):
        for settings in (None, {'mode': 'manual'}):
            fi = PlanObject(self.tax_plan(settings)).run()
            self.assertEqual(fi.total_taxes, [20000] * 5)
            self.assertIsNone(fi.tax_summary())

    def test_auto_taxes_include_federal_fica_and_state(self):
        from . import taxes
        fi = PlanObject(self.tax_plan(self.AUTO)).run()
        factor = taxes.index_factor(0)
        federal = int(taxes.federal_income_tax(100000, 'single', factor))
        fica = int(taxes.social_security_tax(100000, factor)) + int(taxes.medicare_tax(100000))
        self.assertEqual(fi.tax_breakdown['federal'][0], federal)
        self.assertEqual(fi.tax_breakdown['fica'][0], fica)
        self.assertEqual(fi.total_taxes[0], federal + fica)
        self.assertEqual(fi.total_net_income[0], 100000 - federal - fica)
        self.assertEqual(fi.tax_summary()['total'], sum(fi.total_taxes))

        with_state = PlanObject(self.tax_plan(dict(self.AUTO, state='NY'))).run()
        self.assertGreater(with_state.total_taxes[0], fi.total_taxes[0])
        self.assertGreater(with_state.tax_breakdown['state'][0], 0)
        self.assertEqual(with_state.tax_summary()['state_name'], 'New York')
        self.assertIsInstance(with_state.tax_summary()['state'], int)

    def test_social_security_stops_at_wage_base(self):
        fi = PlanObject(self.tax_plan(self.AUTO, salary=400000)).run()
        low = PlanObject(self.tax_plan(self.AUTO, salary=200000)).run()
        # Past the wage base only Medicare keeps growing, so FICA is far below 7.65% of pay
        self.assertLess(fi.tax_breakdown['fica'][0], 400000 * 0.0765)
        self.assertGreater(fi.tax_breakdown['fica'][0], low.tax_breakdown['fica'][0])

    def test_survey_saves_tax_settings(self):
        self.client.post(reverse('newplan'), survey_post(tax_mode='auto', tax_filing_status='married', tax_state='CA'))
        self.assertEqual(Plan.objects.get().tax_settings, {'mode': 'auto', 'filing_status': 'married', 'state': 'CA'})

    def test_survey_without_toggle_is_manual_and_bad_values_rejected(self):
        self.client.post(reverse('newplan'), survey_post())
        self.assertEqual(Plan.objects.get().tax_settings, {'mode': 'manual'})
        Plan.objects.all().delete()
        for bad in ({'tax_state': 'ZZ'}, {'tax_filing_status': 'bogus'}):
            response = self.client.post(reverse('newplan'), survey_post(tax_mode='auto', **bad))
            self.assertEqual(response.status_code, 200)
        self.assertEqual(Plan.objects.count(), 0)

    def test_dashboard_shows_estimated_taxes(self):
        self.client.post(reverse('newplan'), survey_post(tax_mode='auto'))
        response = self.client.get(reverse('runplan', args=[Plan.objects.get().id]))
        self.assertContains(response, 'Estimated taxes over the plan')