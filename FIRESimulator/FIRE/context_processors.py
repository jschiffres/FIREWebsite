import os

from django.conf import settings
from lab import connections

from . import taxes
from .models import Profile, user_is_premium

_CSS_PATH = os.path.join(os.path.dirname(__file__), 'static', 'main.css')


def _css_version():
    try:
        return int(os.path.getmtime(_CSS_PATH))
    except OSError:
        return 0


def premium(request):
    user = request.user
    unverified = False
    if user.is_authenticated and user.email:
        unverified = not Profile.objects.filter(user=user, email_verified=True).exists()
    return {
        'css_version': _css_version(),
        'site_url': settings.SITE_URL.rstrip('/'),
        'ga_measurement_id': settings.GA_MEASUREMENT_ID,
        'is_premium': user_is_premium(user),
        'lab_enabled': settings.LAB_ENABLED,
        'can_use_connections': settings.LAB_ENABLED and user.is_authenticated and connections.enabled(user),
        'free_plan_limit': settings.FREE_PLAN_LIMIT,
        'email_unverified': unverified,
        'google_enabled': bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
        'tax_filing_statuses': list(taxes.FILING_STATUSES.items()),
        'tax_states': taxes.state_choices(),
        'tax_defaults': taxes.DEFAULT_SETTINGS,
    }
