from django.conf import settings
from django.http import HttpResponsePermanentRedirect

PRIVATE_PREFIXES = (
    '/community/profile/',
    '/plan/', '/myplans/', '/account/', '/new/', '/compare/', '/downloadplan/', '/downloadpdf/',
    '/copyplan/', '/renameplan/', '/deleteplan/', '/billing/', '/admin/',     '/password-change/', '/lab/',
)


class NoIndexPrivatePagesMiddleware:
    """Mark signed-in pages noindex. They must stay crawlable (not Disallowed in robots.txt) or Google
    can't see the header and reports them as 'Indexed, though blocked by robots.txt'."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith(PRIVATE_PREFIXES):
            response['X-Robots-Tag'] = 'noindex, nofollow'
        return response


class LegacyDomainRedirectMiddleware:
    """Send visitors on a retired domain (e.g. fiplanner.app) to the same path on the current site."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.META.get('HTTP_HOST', '').split(':')[0].lower()
        if host in settings.LEGACY_REDIRECT_HOSTS:
            response = HttpResponsePermanentRedirect(settings.LEGACY_REDIRECT_TARGET.rstrip('/') + request.get_full_path())
            if request.method not in ('GET', 'HEAD'):
                response.status_code = 308  # keep the method and body for POSTs such as old webhooks
            return response
        return self.get_response(request)
