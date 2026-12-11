from django.db import models
from django.conf import settings
from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
import uuid

class Profile(models.Model):
    class Avatar(models.TextChoices):
        COMPASS = 'compass', 'Compass'
        TREE = 'tree', 'Pine tree'
        SUN = 'sun', 'Sun'
        WAVES = 'water', 'Waves'

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    display_name = models.CharField(max_length=40, blank=True, default='')
    bio = models.CharField(max_length=240, blank=True, default='')
    avatar = models.CharField(max_length=12, choices=Avatar.choices, default=Avatar.COMPASS)
    profile_visible = models.BooleanField(default=False)
    share_achievement_badges = models.BooleanField(default=False)
    link = models.URLField(max_length=200, blank=True, default='')
    share_bio = models.BooleanField(default=True)
    share_posts = models.BooleanField(default=False)
    share_comments = models.BooleanField(default=False)
    share_net_worth = models.BooleanField(default=False)
    share_fi_age = models.BooleanField(default=False)
    is_premium = models.BooleanField(default=False)
    premium_since = models.DateTimeField(null=True, blank=True)
    email_verified = models.BooleanField(default=False)
    stripe_customer_id = models.CharField(max_length=64, blank=True, default='')
    stripe_subscription_id = models.CharField(max_length=64, blank=True, default='')
    stripe_status = models.CharField(max_length=32, blank=True, default='')
    stripe_price_id = models.CharField(max_length=128, blank=True, default='')

    @property
    def is_connected(self):
        return bool(self.is_premium and self.stripe_status in ('trialing', 'active') and self.stripe_price_id
                    and self.stripe_price_id in (settings.STRIPE_CONNECTED_MONTHLY_PRICE_ID,
                                                settings.STRIPE_CONNECTED_YEARLY_PRICE_ID))

    @property
    def membership_tier(self):
        return 'connected' if self.is_connected else 'premium' if self.is_premium else 'free'

    def __str__(self):
        return f"{self.user.username} ({self.membership_tier.title()})"


class StripeEventReceipt(models.Model):
    event_id = models.CharField(max_length=128, primary_key=True)
    received_at = models.DateTimeField(auto_now_add=True)


def user_is_premium(user):
    """True for an authenticated user on the Premium tier; the profile is created on first use."""
    if not getattr(user, 'is_authenticated', False):
        return False
    profile, _ = Profile.objects.get_or_create(user=user)
    return profile.is_premium


class Feedback(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True)
    category = models.CharField(max_length=30, null=True)
    feedback = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    status = models.CharField(max_length=25, null=True)
    response = models.TextField(null=True)


class Plan(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan_name = models.CharField(max_length=50)
    user = user = models.ForeignKey(User, on_delete=models.CASCADE, null=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)
    current_age = models.PositiveSmallIntegerField(validators=[MaxValueValidator(100), MinValueValidator(1)])
    retirement_age = models.PositiveSmallIntegerField(validators=[MaxValueValidator(101), MinValueValidator(2)])
    incomes = models.JSONField(null=True)
    expenses = models.JSONField(null=True)
    savings = models.JSONField(null=True)
    tax_settings = models.JSONField(null=True, blank=True)
    final_net_worth = models.CharField(max_length=25, null=True)
