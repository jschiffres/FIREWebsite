"""Stripe Checkout, Customer Portal and subscription syncing."""
import stripe
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Profile, StripeEventReceipt

ACTIVE_STATUSES = {'active', 'trialing'}


def _client():
    stripe.api_key = settings.STRIPE_SECRET_KEY
    return stripe


def _plain(obj):
    """Stripe objects aren't dicts in newer SDKs; convert to plain dicts."""
    return obj.to_dict() if hasattr(obj, 'to_dict') else obj


def resolve_price_id(interval, tier='premium'):
    """Return the price ID for 'month' or 'year', looking it up from the product if needed."""
    if interval not in ('month', 'year') or tier not in ('premium', 'connected'):
        return None
    if tier == 'connected':
        return settings.STRIPE_CONNECTED_YEARLY_PRICE_ID if interval == 'year' else settings.STRIPE_CONNECTED_MONTHLY_PRICE_ID
    direct = settings.STRIPE_YEARLY_PRICE_ID if interval == 'year' else settings.STRIPE_MONTHLY_PRICE_ID
    if direct:
        return direct
    product_id = settings.STRIPE_YEARLY_PRODUCT_ID if interval == 'year' else settings.STRIPE_MONTHLY_PRODUCT_ID
    if not product_id:
        return None
    product = _plain(_client().Product.retrieve(product_id))
    default_price = product.get('default_price')
    if default_price:
        return default_price if isinstance(default_price, str) else default_price['id']
    prices = _plain(_client().Price.list(product=product_id, active=True, type='recurring', limit=1))
    return prices['data'][0]['id'] if prices['data'] else None


def available_intervals(tier='premium'):
    if tier == 'connected':
        from lab.connections import member_access_configured
        if not (settings.STRIPE_ENABLED and settings.STRIPE_WEBHOOK_SECRET and member_access_configured()):
            return []
        return [i for i in ('month', 'year') if resolve_price_id(i, tier)]
    if tier != 'premium':
        return []
    intervals = []
    if settings.STRIPE_MONTHLY_PRICE_ID or settings.STRIPE_MONTHLY_PRODUCT_ID:
        intervals.append('month')
    if settings.STRIPE_YEARLY_PRICE_ID or settings.STRIPE_YEARLY_PRODUCT_ID:
        intervals.append('year')
    return intervals


def get_or_create_customer(profile):
    if profile.stripe_customer_id:
        return profile.stripe_customer_id
    user = profile.user
    customer = _client().Customer.create(email=user.email, metadata={'user_id': str(user.pk)})
    profile.stripe_customer_id = customer['id']
    profile.save(update_fields=['stripe_customer_id'])
    return customer['id']


@transaction.atomic
def create_checkout_url(profile, interval, tier='premium'):
    profile = Profile.objects.select_for_update().get(pk=profile.pk)
    if interval not in available_intervals(tier) or not profile.email_verified:
        return None
    price_id = resolve_price_id(interval, tier)
    if not price_id:
        return None
    if tier == 'premium' and price_id in (settings.STRIPE_CONNECTED_MONTHLY_PRICE_ID, settings.STRIPE_CONNECTED_YEARLY_PRICE_ID):
        raise ValueError('Premium and Connected must use different Stripe prices.')
    site = settings.SITE_URL.rstrip('/')
    customer = get_or_create_customer(profile)
    client = _client()
    # A webhook may not have arrived yet, or a past-due subscriber may look Free locally.
    # Change or recover that subscription in the portal instead of billing for a second one.
    existing = [s for s in _subscriptions(customer) if s['status'] not in ('canceled', 'incomplete_expired')]
    if existing:
        if len(existing) == 1:
            sub = existing[0]
            items = sub['items']['data']
            if (sub['status'] in ACTIVE_STATUSES and not sub.get('cancel_at_period_end')
                    and len(items) == 1 and _membership_price(sub)[0] and items[0]['price']['id'] != price_id):
                return create_portal_url(profile, flow_data={
                    'type': 'subscription_update_confirm',
                    'subscription_update_confirm': {'subscription': sub['id'], 'items': [{
                        'id': items[0]['id'], 'price': price_id, 'quantity': items[0]['quantity'],
                    }]},
                })
        return create_portal_url(profile)
    for session in client.checkout.Session.list(customer=customer, status='open', limit=100).auto_paging_iter():
        if session['mode'] == 'subscription' and session['client_reference_id'] == str(profile.user_id):
            if (_plain(session).get('metadata') or {}).get('membership_price') == price_id:
                return session['url']
            client.checkout.Session.expire(session['id'])
    session = client.checkout.Session.create(
        mode='subscription',
        customer=customer,
        metadata={'membership_price': price_id},
        client_reference_id=str(profile.user_id),
        line_items=[{'price': price_id, 'quantity': 1}],
        allow_promotion_codes=True,
        success_url=f'{site}/account/?checkout=success',
        cancel_url=f'{site}/account/?checkout=cancelled',
    )
    return session['url']


def create_portal_url(profile, **params):
    site = settings.SITE_URL.rstrip('/')
    session = _client().billing_portal.Session.create(
        customer=profile.stripe_customer_id, return_url=f'{site}/account/', **params,
    )
    return session['url']


def cancel_subscriptions(profile):
    """Immediately cancel every open subscription for the profile's Stripe customer (used on account deletion)."""
    if not (settings.STRIPE_ENABLED and profile.stripe_customer_id):
        return
    client = _client()
    subs = _plain(client.Subscription.list(customer=profile.stripe_customer_id, limit=100))
    for sub in subs['data']:
        client.Subscription.cancel(sub['id'])


def _subscriptions(customer):
    rows = _client().Subscription.list(customer=customer, status='all', limit=100)
    return (_plain(row) for row in rows.auto_paging_iter())


def _membership_price(subscription):
    items = subscription['items']
    rows = items['data']
    if items.get('has_more'):
        rows = (_plain(i) for i in _client().SubscriptionItem.list(
            subscription=subscription['id'], limit=100).auto_paging_iter())
    premium = ''
    for row in rows:
        price = row.get('price') or {}
        price_id = price.get('id')
        if not price_id:
            continue
        if price_id in (settings.STRIPE_CONNECTED_MONTHLY_PRICE_ID, settings.STRIPE_CONNECTED_YEARLY_PRICE_ID):
            return 'connected', price_id
        if (price_id in (settings.STRIPE_MONTHLY_PRICE_ID, settings.STRIPE_YEARLY_PRICE_ID)
                or price.get('product') and price['product'] in (settings.STRIPE_MONTHLY_PRODUCT_ID, settings.STRIPE_YEARLY_PRODUCT_ID)):
            premium = price_id
    return ('premium', premium) if premium else ('', '')


def _notify_transition(user, before, after):
    from . import emails
    if after == 'connected':
        emails.connected_welcome_email(user)
    elif before == 'connected':
        emails.connected_ended_email(user, after)
    elif after == 'premium':
        emails.premium_welcome_email(user)
    else:
        emails.premium_ended_email(user)


def _reconcile(profile):
    # Webhooks arrive out of order. Under the customer lock, inspect current Stripe
    # state, including replacement subscriptions, rather than trusting event snapshots.
    candidates = []
    for sub in _subscriptions(profile.stripe_customer_id):
        tier, price = _membership_price(sub)
        if tier or sub['id'] == profile.stripe_subscription_id:
            active = sub['status'] in ACTIVE_STATUSES
            rank = (2 if tier == 'connected' else int(bool(tier))) if active else 0
            candidates.append((rank, sub['created'], sub['id'], sub['status'], price))
    if not candidates and not profile.stripe_subscription_id:
        return
    rank, _, sub_id, status, price = max(candidates, default=(0, 0, '', '', ''))
    before = profile.membership_tier
    profile.stripe_subscription_id, profile.stripe_status, profile.stripe_price_id = sub_id, status, price
    profile.is_premium = bool(rank)
    profile.premium_since = (profile.premium_since or timezone.now()) if rank else None
    profile.save(update_fields=['stripe_subscription_id', 'stripe_status', 'stripe_price_id', 'is_premium', 'premium_since'])
    after = profile.membership_tier
    if before != after:
        transaction.on_commit(lambda: _notify_transition(profile.user, before, after))


@transaction.atomic
def handle_event(event):
    kind = event['type']
    obj = _plain(event['data']['object'])
    if kind not in ('checkout.session.completed', 'customer.subscription.created', 'customer.subscription.updated',
                    'customer.subscription.deleted', 'invoice.payment_failed') or not obj.get('customer'):
        return
    if kind == 'checkout.session.completed' and obj.get('mode') != 'subscription':
        return
    profile = Profile.objects.select_for_update().filter(stripe_customer_id=obj['customer']).first()
    if not profile or not StripeEventReceipt.objects.get_or_create(event_id=event['id'])[1]:
        return
    if kind == 'invoice.payment_failed':
        from . import emails
        transaction.on_commit(lambda: emails.payment_failed_email(profile.user))
    else:
        _reconcile(profile)
