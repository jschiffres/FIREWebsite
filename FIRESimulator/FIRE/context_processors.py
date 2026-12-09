import os

from django.conf import settings
from lab import connections

from . import billing, taxes
from .models import Profile

_CSS_PATH = os.path.join(os.path.dirname(__file__), 'static', 'main.css')

PLAN_PRICING = {
    'premium': {'month': '$2.99', 'year': '$17.99'},
    'connected': {'month': '$5.99', 'year': '$35.99'},
    'annual_note': 'Save about 50% compared with 12 monthly payments.',
}

def _css_version():
    try:
        return int(os.path.getmtime(_CSS_PATH))
    except OSError:
        return 0


def premium(request):
    user = request.user
    profile = Profile.objects.get_or_create(user=user)[0] if user.is_authenticated else None
    return {
        'css_version': _css_version(),
        'site_url': settings.SITE_URL.rstrip('/'),
        'ga_measurement_id': settings.GA_MEASUREMENT_ID,
        'is_premium': bool(profile and profile.is_premium),
        'is_connected': bool(profile and profile.is_connected),
        'plan_pricing': PLAN_PRICING,
        'connected_billing_intervals': billing.available_intervals('connected'),
        'lab_enabled': settings.LAB_ENABLED,
        'can_use_connections': settings.LAB_ENABLED and user.is_authenticated and connections.enabled(user),
        'free_plan_limit': settings.FREE_PLAN_LIMIT,
        'email_unverified': bool(profile and user.email and not profile.email_verified),
        'google_enabled': bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
        'tax_filing_statuses': list(taxes.FILING_STATUSES.items()),
        'tax_states': taxes.state_choices(),
        'tax_defaults': taxes.DEFAULT_SETTINGS,
    }
