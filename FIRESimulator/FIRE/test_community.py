from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Profile


class CommunitySettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user('private-handle', 'owner@example.test', first_name='PrivateFirstName')
        cls.profile = Profile.objects.create(user=cls.owner, stripe_customer_id='cus_private_123')
        cls.reader = User.objects.create_user('reader')

    def setUp(self):
        self.settings_url = reverse('myaccount')
        self.preview = reverse('community_profile')
        self.member_url = reverse('community_member_profile', args=[self.profile.pk])

    def test_guest_can_only_read_forum_even_when_profile_is_shared(self):
        Profile.objects.filter(pk=self.profile.pk).update(profile_visible=True, display_name='Forest walker')
        forum = reverse('community_forum')
        page = self.client.get(forum)
        self.assertContains(page, 'Discussions are coming soon')
        self.assertNotContains(page, 'Forest walker')
        self.assertEqual(self.client.post(forum, {'body': 'reply'}).status_code, 405)
        for path in (self.preview, self.member_url, self.settings_url):
            self.assertRedirects(self.client.get(path), f'{reverse("loginuser")}?next={path}')
        self.assertEqual(self.client.post(self.settings_url, {'action': 'privacy'}).status_code, 302)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.profile_visible)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(forum).status_code, 405)
        self.assertEqual(self.client.post(self.member_url, {'bio': 'overwrite'}).status_code, 405)

    def test_guest_navbar_only_offers_forum_login_and_signup(self):
        from django.utils.html import strip_tags

        def menu_text():
            page = self.client.get(reverse('community_forum')).content.decode()
            return strip_tags(page.split('id="navbarText">', 1)[1].split('</nav>', 1)[0]).split()

        self.assertEqual(menu_text(), ['Community', 'Forums', 'Log', 'in', 'Sign-up'])
        self.client.force_login(self.reader)
        member_menu = menu_text()
        for label in ('Dashboard', 'Profile', 'Settings', 'Logout'):
            self.assertIn(label, member_menu)
        self.assertNotIn('Sign-up', member_menu)

    def test_owner_can_edit_on_my_profile_but_member_view_stays_read_only(self):
        self.client.force_login(self.owner)
        data = {'action': 'community_profile', 'avatar': 'tree', 'display_name': 'Trail guide'}
        self.assertRedirects(self.client.post(self.preview, data), self.preview)
        self.assertContains(self.client.post(self.preview, {**data, 'avatar': 'invalid'}), 'Select a valid choice')
        self.assertRedirects(self.client.post(self.preview, {'action': 'privacy', 'profile_visible': 'on'}),
                             self.preview)
        self.client.force_login(self.reader)
        page = self.client.get(self.member_url)
        self.assertContains(page, 'Trail guide')
        self.assertNotContains(page, 'Save community profile')
        self.assertEqual(self.client.post(self.member_url, data).status_code, 405)

    def test_profile_edits_stay_private_and_validate_built_in_avatar_and_lengths(self):
        self.client.force_login(self.owner)
        preview = self.client.get(self.preview)
        self.assertContains(preview, 'Community member')
        self.assertNotContains(preview, self.owner.username)
        self.assertNotContains(preview, self.owner.first_name)
        self.assertNotContains(preview, self.owner.email)
        data = {'action': 'community_profile', 'display_name': 'Moon', 'bio': 'I like hiking.',
                'avatar': 'tree', 'profile_visible': 'on', 'share_achievement_badges': 'on',
                'user_id': self.reader.pk, 'is_premium': 'on'}
        self.assertRedirects(self.client.post(self.settings_url, data), self.settings_url + '#community',
                             fetch_redirect_response=False)
        for invalid in ({'avatar': 'https://example.test/image'}, {'bio': 'x' * 241},
                        {'display_name': 'x' * 41}):
            self.assertContains(self.client.post(self.settings_url, {**data, **invalid}),
                                'data-error-panel="community"')
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.display_name, self.profile.bio, self.profile.avatar),
                         ('Moon', 'I like hiking.', 'tree'))
        self.assertFalse(self.profile.profile_visible or self.profile.share_achievement_badges or self.profile.is_premium)
        self.assertContains(self.client.get(self.preview), 'Only you can see your profile')
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.member_url).status_code, 404)
        self.assertNotContains(self.client.get(self.preview), 'I like hiking.')

    def test_privacy_opt_ins_are_independent_reversible_and_owner_scoped(self):
        from lab.models import ConnectedAccount, PlaidConnection

        connection = PlaidConnection.objects.create(owner=self.owner, institution_name='Private institution')
        linked = ConnectedAccount.objects.create(connection=connection, name='Private savings', balance='786543.21')
        self.client.force_login(self.owner)
        self.client.post(self.settings_url, {'action': 'community_profile', 'avatar': 'sun',
                                            'display_name': 'Trail guide', 'bio': '<b>On the trail</b>'})
        reader = Client()
        reader.force_login(self.reader)

        self.client.post(self.settings_url, {'action': 'privacy', 'share_achievement_badges': 'on'})
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.share_achievement_badges)
        self.assertEqual(reader.get(self.member_url).status_code, 404)

        self.client.post(self.settings_url, {'action': 'privacy', 'profile_visible': 'on', 'share_bio': 'on'})
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.share_achievement_badges)
        page = reader.get(self.member_url)
        for public in ('Trail guide', 'Sun avatar', '&lt;b&gt;On the trail&lt;/b&gt;'):
            self.assertContains(page, public)
        for private in (self.owner.email, self.owner.username, self.owner.first_name, self.profile.stripe_customer_id,
                        connection.institution_name, linked.name, '786543', '786,543'):
            self.assertNotContains(page, private)
        self.assertIn('no-store', page['Cache-Control'])
        self.assertContains(self.client.get(self.preview), self.member_url)

        reader.post(self.settings_url, {'action': 'privacy', 'profile_id': self.profile.pk})
        self.assertEqual(reader.get(self.member_url).status_code, 200)
        self.client.post(self.settings_url, {'action': 'privacy'})
        self.assertEqual(reader.get(self.member_url).status_code, 404)
        self.assertNotContains(self.client.get(self.preview), self.member_url)

    def test_passwordless_deletion_requires_nonempty_matching_email(self):
        self.client.force_login(self.reader)  # Legacy account with neither a password nor an email.
        response = self.client.post(self.settings_url, {'action': 'delete'})
        self.assertContains(response, 'data-error-panel="delete"')
        self.assertTrue(User.objects.filter(pk=self.reader.pk).exists())
        self.client.force_login(self.owner)
        self.client.post(self.settings_url, {'action': 'delete', 'password': self.owner.email.upper()})
        self.assertFalse(User.objects.filter(pk=self.owner.pk).exists())

    @override_settings(LAB_ENABLED=True)
    def test_settings_offer_correct_plan_shortcuts_on_each_tier(self):
        self.client.force_login(self.owner)
        for premium in (False, True):
            Profile.objects.filter(user=self.owner).update(is_premium=premium)
            page = self.client.get(self.settings_url)
            shortcuts = page.content.decode().split('<nav aria-label="Plan shortcuts">')[1].split('</nav>')[0]
            for dest in (reverse('lab_home'), reverse('lab_mine') if premium else '#premium',
                         reverse('lab_coast') if premium else '#premium'):
                self.assertIn(f'href="{dest}"', shortcuts)

    @override_settings(LAB_ENABLED=True, STRIPE_CONNECTED_MONTHLY_PRICE_ID='connected_month')
    def test_navbar_locks_match_tier(self):
        self.client.force_login(self.owner)
        for premium, price, locks in ((False, '', 3), (True, '', 1), (True, 'connected_month', 0)):
            Profile.objects.filter(user=self.owner).update(is_premium=premium, stripe_status='active',
                                                           stripe_price_id=price)
            page = self.client.get(self.settings_url).content.decode()
            nav = page.split('id="navbarText">')[1].split('</nav>')[0]
            self.assertEqual(nav.count('bi-lock-fill'), locks)
            self.assertEqual('Requires Connected membership' in nav, bool(locks))

class ProfileSectionsTests(TestCase):
    def test_sections_and_link_follow_opt_ins(self):
        owner = User.objects.create_user('sections-owner')
        reader = User.objects.create_user('sections-reader')
        profile = Profile.objects.create(user=owner, profile_visible=True, link='https://example.test/me')
        self.client.force_login(reader)
        url = reverse('community_member_profile', args=[profile.pk])
        page = self.client.get(url)
        self.assertContains(page, 'https://example.test/me')
        for hidden in ('Posts', 'Comments', 'Achievements'):
            self.assertNotContains(page, '> ' + hidden + '</h2>')
        Profile.objects.filter(pk=profile.pk).update(share_posts=True, share_comments=True, share_achievement_badges=True)
        page = self.client.get(url)
        for shown in ('No posts yet.', 'No comments yet.', 'No achievements yet.'):
            self.assertContains(page, shown)
