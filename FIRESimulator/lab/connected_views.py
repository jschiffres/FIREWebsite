from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponseNotFound, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from . import connections
from .models import PlaidConnection


def _private(view):
    @never_cache
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not settings.LAB_ENABLED or not request.user.is_authenticated or not connections.enabled(request.user):
            response = HttpResponseNotFound()
        else:
            response = view(request, *args, **kwargs)
        # Native form POSTs need their same-site origin for Django's CSRF check.
        response['Referrer-Policy'] = 'same-origin'
        response['X-Robots-Tag'] = 'noindex, nofollow'
        return response
    return wrapped


@_private
@require_GET
def accounts(request):
    items = (PlaidConnection.objects.filter(owner=request.user).defer('encrypted_token')
             .prefetch_related('accounts').order_by('pk'))
    now = timezone.now()
    next_refresh = connections.next_refresh_at(request.user)
    return render(request, 'lab/connected_accounts.html', {
        'connections': items,
        'stale_before': now - connections.REFRESH_INTERVAL,
        'refresh_locked_until': next_refresh if next_refresh and next_refresh > now else None,
        'ga_measurement_id': '',
        # Don't resume another signed-in user's Link session in a reused tab.
        'resume_key': salted_hmac('plaid.link.resume', f'{request.user.pk}:{request.session.session_key}').hexdigest(),
    })


@_private
@require_POST
@csrf_protect
def link_token(request):
    try:
        return JsonResponse({'link_token': connections.link_token(request.user)})
    except connections.ConnectionError as exc:
        return JsonResponse({'error': str(exc)}, status=400)


@_private
@require_POST
@csrf_protect
@sensitive_post_parameters()
@sensitive_variables()
def exchange(request):
    token = request.POST.get('public_token', '').strip()
    name = request.POST.get('institution_name', '').strip()
    ids = request.POST.getlist('account_ids')
    if not token or not ids:
        return JsonResponse({'error': 'No valid account selection was received. Please start again.'}, status=400)
    try:
        connections.exchange(request.user, token, name, ids)
    except connections.ConnectionError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    return JsonResponse({'ok': True})


@_private
@require_POST
@csrf_protect
def refresh(request):
    try:
        refreshed, errors = connections.refresh_all(request.user)
    except connections.ConnectionError as exc:
        messages.error(request, str(exc))
    else:
        if errors:
            messages.warning(request, f'Refreshed {refreshed} of {refreshed + len(errors)} institutions. '
                             'Previous balances were kept for institutions that could not refresh.')
            for error in errors:
                messages.error(request, error)
        else:
            messages.success(request, 'All connected balances refreshed.')
    return redirect('connected_accounts')


@_private
@require_POST
@csrf_protect
def label(request, pk):
    connection = PlaidConnection.objects.filter(pk=pk, owner=request.user).first()
    if connection is None:
        return HttpResponseNotFound()
    value = request.POST.get('label', '').strip()
    if len(value) > 80 or '\x00' in value:
        messages.error(request, 'Use a connection label of up to 80 characters without null characters.')
    else:
        connection.label = value
        connection.save(update_fields=['label'])
        messages.success(request, 'Connection label saved.')
    return redirect('connected_accounts')


@_private
@require_POST
@csrf_protect
def disconnect(request, pk):
    connection = PlaidConnection.objects.filter(pk=pk, owner=request.user).first()
    if connection is None:
        return HttpResponseNotFound()
    if request.POST.get('confirm') != 'yes':
        messages.error(request, 'Confirm that you want to disconnect this institution.')
    else:
        try:
            connections.disconnect(connection)
        except connections.ConnectionError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Institution disconnected. Amounts already in your plans were retained.')
    return redirect('connected_accounts')
