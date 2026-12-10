"""Server-only Plaid pilot. Only explicit link and refresh actions request balances."""
import builtins
import json
import os
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from FIRE.models import Profile
from .models import BalanceRefreshWindow, ConnectedAccount, Item, PlaidConnection


class ConnectionError(builtins.ConnectionError):
    """Safe to display. Never include a Plaid response, credential or account ID."""


REFRESH_INTERVAL = timedelta(days=7)


def next_refresh_at(user):
    last = BalanceRefreshWindow.objects.filter(owner=user).values_list('last_attempt_at', flat=True).first()
    return last + REFRESH_INTERVAL if last else None


def _environment():
    environment = os.environ.get('PLAID_ENV', 'sandbox').strip().lower()
    if environment not in ('sandbox', 'production'):
        raise ConnectionError('Invalid Plaid environment.')
    return environment


def enabled(user):
    if not settings.LAB_ENABLED or not user.is_authenticated or not user.is_active or user.pk is None:
        return False
    try:
        production = _environment() == 'production'
        if production:
            _redirect()
    except ConnectionError:
        return False
    username = os.environ.get('CONNECTED_PILOT_USERNAME', '').strip()
    user_id = os.environ.get('CONNECTED_PILOT_USER_ID', '').strip()
    if username and user.get_username() == username and (not production or user_id) and (not user_id or str(user.pk) == user_id):
        return True
    if not member_access_configured():
        return False
    profile = Profile.objects.filter(user=user).first()
    return bool(profile and profile.is_connected)


def member_access_configured():
    if not (settings.LAB_ENABLED and settings.CONNECTED_MEMBERS_ENABLED and os.environ.get('PLAID_ENV', '').strip()):
        return False
    try:
        env = _environment()
        if settings.STRIPE_SECRET_KEY.startswith(('sk_live_', 'rk_live_')) and env != 'production':
            return False
        _redirect()
        _cipher()
    except ConnectionError:
        return False
    return bool(os.environ.get('PLAID_CLIENT_ID', '').strip() and os.environ.get(f'PLAID_{env.upper()}_SECRET', '').strip())


def _require_enabled(user):
    if not enabled(user):
        raise ConnectionError('Connected accounts are not enabled for this user.')


def _redirect():
    uri = os.environ.get('PLAID_REDIRECT_URI', '').strip()
    production = _environment() == 'production'
    if production and settings.DEBUG:
        raise ConnectionError('Production connections require debug mode to be off.')
    if not uri and not production:
        return ''
    try:
        parts = urlsplit(uri)
        if (parts.scheme in (('https',) if production else ('http', 'https')) and parts.hostname
                and not (parts.username or parts.password or parts.query or parts.fragment)
                and parts.path == '/lab/connected/'):
            return uri
    except ValueError:
        pass
    raise ConnectionError('Configure a registered Plaid redirect URI for the Connected accounts page.')


@sensitive_variables()
def _cipher():
    try:
        return Fernet(os.environ['PLAID_TOKEN_KEY'].encode('ascii'))
    except (ValueError, KeyError):
        raise ConnectionError('Configure a valid Plaid token encryption key.') from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@sensitive_variables()
def _post(path, payload):
    environment = _environment()
    _redirect()
    client = os.environ.get('PLAID_CLIENT_ID', '').strip()
    secret = os.environ.get(f'PLAID_{environment.upper()}_SECRET', '').strip()
    if not client or not secret:
        raise ConnectionError('Plaid credentials are not configured.')
    request = Request(f'https://{environment}.plaid.com{path}', data=json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json', 'PLAID-CLIENT-ID': client, 'PLAID-SECRET': secret})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=30) as response:
            data = json.load(response, parse_float=Decimal)
        if isinstance(data, dict) and 'error_code' not in data:
            return data
    except HTTPError as exc:
        # Plaid's free-text message can echo request data; expose only its diagnostic identifiers.
        with exc:
            try:
                details = json.loads(exc.read(16384))
            except (OSError, HTTPException, ValueError):
                details = None
        message = f'Plaid returned HTTP {exc.code}.'
        if isinstance(details, dict):
            for field, pattern in [('error_code', r'[A-Z][A-Z0-9_]{0,79}'), ('request_id', r'[A-Za-z0-9_-]{1,80}')]:
                value = details.get(field)
                if isinstance(value, str) and re.fullmatch(pattern, value):
                    message += f' {field}: {value}.'
        raise ConnectionError(message) from None
    except (OSError, HTTPException, ValueError):
        pass
    raise ConnectionError('The institution request failed. Please try again later.')


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip()) and '\x00' not in value


@sensitive_variables()
def link_token(user):
    _require_enabled(user)
    _cipher()
    body = {'user': {'client_user_id': str(user.pk)}, 'client_name': 'Michifi', 'products': ['investments'],
            'country_codes': ['US'], 'language': 'en'}
    redirect = _redirect()
    if redirect:
        body['redirect_uri'] = redirect
    token = _post('/link/token/create', body).get('link_token')
    if not _text(token, 2048):
        raise ConnectionError('Plaid did not issue a Link token.')
    return token


def _balance(value):
    if not isinstance(value, (Decimal, int, float)) or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal('0.01'))
        if amount.is_finite() and abs(amount) < Decimal('1e12'):
            return amount
    except InvalidOperation:
        pass
    return None


@sensitive_variables()
def _fetch(token, ids):
    rows = _post('/accounts/balance/get', {'access_token': token, 'options': {'account_ids': sorted(ids)}}).get('accounts')
    if not isinstance(rows, list):
        raise ConnectionError('Plaid did not return account balances.')
    found = {}
    for row in rows:
        if not isinstance(row, dict) or not _text(row.get('account_id'), 128):
            raise ConnectionError('Plaid returned an invalid account.')
        key = row['account_id']
        if key not in ids:
            continue
        if key in found:
            raise ConnectionError('Plaid returned duplicate accounts.')
        balances = row.get('balances')
        balances = balances if isinstance(balances, dict) else {}
        currency = balances.get('iso_currency_code') or balances.get('unofficial_currency_code')
        amount = _balance(balances.get('current'))
        if not _text(currency, 32) or amount is None:
            raise ConnectionError('A selected account has no usable current balance. No balances were updated.')
        found[key] = (row['name'][:128] if _text(row.get('name'), 1024) else 'Connected account',
                      currency, amount)
    if not ids or found.keys() != ids:
        raise ConnectionError('Plaid did not return all selected accounts. No balances were updated.')
    return found


@sensitive_variables()
def _account_identifiers(token, ids):
    rows = _post('/accounts/get', {'access_token': token, 'options': {'account_ids': sorted(ids)}}).get('accounts')
    if not isinstance(rows, list):
        raise ConnectionError('Could not verify the selected accounts. No connection was added.')
    result = {}
    for row in rows:
        if isinstance(row, dict) and _text(row.get('account_id'), 128) and row['account_id'] in ids:
            result[row['account_id']] = (row.get('persistent_account_id'), row.get('mask'))
    if result.keys() != ids:
        raise ConnectionError('Could not verify the selected accounts. No connection was added.')
    return result


@sensitive_variables()
def _check_overlap(existing, token, ids):
    selected = _account_identifiers(token, ids)
    for conn in existing:
        prior_ids = set(conn.accounts.values_list('plaid_account_id', flat=True))
        if ids & prior_ids:
            raise ConnectionError('An account is already linked. Start again and select only unlinked accounts.')
        prior = _account_identifiers(_access_token(conn), prior_ids)
        for stable, mask in selected.values():
            for other_stable, other_mask in prior.values():
                if _text(stable, 256) and _text(other_stable, 256):
                    if stable != other_stable:
                        continue
                elif not (isinstance(mask, str) and re.fullmatch(r'[0-9]{2,5}', mask) and
                          isinstance(other_mask, str) and re.fullmatch(r'[0-9]{2,5}', other_mask)):
                    raise ConnectionError('Plaid did not provide enough information to distinguish these accounts. '
                                          'Keep the existing connection and enter the other balance manually.')
                elif not (mask.endswith(other_mask) or other_mask.endswith(mask)):
                    continue
                raise ConnectionError('A selected account appears to be already linked. '
                                      'Start again and select only unlinked accounts.')


@sensitive_variables()
def exchange(user, public_token, institution_name, account_ids):
    _require_enabled(user)
    cipher = _cipher()
    _redirect()
    if (not _text(public_token, 2048) or not _text(institution_name, 128)
            or not isinstance(account_ids, (list, tuple)) or not 1 <= len(account_ids) <= 250
            or not all(_text(key, 128) for key in account_ids)):
        raise ConnectionError('Select an institution and at least one valid account.')
    ids = set(account_ids)
    token = _post('/item/public_token/exchange', {'public_token': public_token}).get('access_token')
    if not _text(token, 2048):
        raise ConnectionError('Plaid did not issue an access token.')
    try:
        item = _post('/item/get', {'access_token': token}).get('item')
        if not isinstance(item, dict) or not _text(item.get('institution_id'), 128):
            raise ConnectionError('Could not verify the linked institution.')
        with transaction.atomic():
            # Serialize even the first two simultaneous Links, when no connection row exists to lock.
            get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)
            existing = list(PlaidConnection.objects.filter(owner=user, institution_id=item['institution_id'],
                                                          environment=_environment()))
            if existing:
                _check_overlap(existing, token, ids)
            conn = PlaidConnection.objects.create(owner=user, institution_id=item['institution_id'],
                institution_name=institution_name.strip(), encrypted_token=cipher.encrypt(token.encode()).decode(),
                environment=_environment(), last_attempt_at=timezone.now())
            found = _fetch(token, ids)
            checked = timezone.now()
            ConnectedAccount.objects.bulk_create([ConnectedAccount(connection=conn, plaid_account_id=key, name=name,
                currency=currency, balance=balance, checked_at=checked) for key, (name, currency, balance) in found.items()])
            conn.stale = False
            conn.last_success_at = checked
            conn.save(update_fields=['stale', 'last_success_at'])
        return conn
    except Exception as exc:
        _post('/item/remove', {'access_token': token})
        if isinstance(exc, ConnectionError):
            raise
        raise ConnectionError('Could not save this connection.') from None


@sensitive_variables()
def _access_token(connection):
    if connection.environment != _environment():
        raise ConnectionError('This connection belongs to another Plaid environment.')
    try:
        return _cipher().decrypt(connection.encrypted_token.encode()).decode()
    except (InvalidToken, ValueError):
        raise ConnectionError('Could not unlock this institution connection.') from None


@sensitive_variables()
def refresh_all(user):
    _require_enabled(user)
    institutions = list(PlaidConnection.objects.filter(owner=user).order_by('pk'))
    if not institutions:
        raise ConnectionError('Link an institution before refreshing balances.')
    now = timezone.now()
    try:
        # A unique first insert or a conditional update claims the window before any provider I/O.
        _, created = BalanceRefreshWindow.objects.get_or_create(owner=user, defaults={'last_attempt_at': now})
        if not created and not BalanceRefreshWindow.objects.filter(
                owner=user, last_attempt_at__lte=now - REFRESH_INTERVAL).update(last_attempt_at=now):
            raise ConnectionError('Balances can only be refreshed once every seven days.')
    except DatabaseError:
        raise ConnectionError('Could not reserve a balance refresh. No balances were requested.') from None
    errors = []
    for connection in institutions:
        try:
            _refresh_institution(connection, now)
        except ConnectionError as exc:
            errors.append(f'{connection.display_name}: {exc}')
    return len(institutions) - len(errors), errors


@sensitive_variables()
def _refresh_institution(connection, now):
    owned = PlaidConnection.objects.filter(pk=connection.pk, owner_id=connection.owner_id)
    try:
        if not owned.update(last_attempt_at=now, stale=True):
            raise ConnectionError('This institution is no longer connected.')
        accounts = list(connection.accounts.all())
        found = _fetch(_access_token(connection), {a.plaid_account_id for a in accounts})
        checked = timezone.now()
        with transaction.atomic():
            if not owned.filter(last_attempt_at=now).update(last_success_at=checked, stale=False):
                raise ConnectionError('This refresh is no longer current.')
            for account in accounts:
                name, currency, balance = found[account.plaid_account_id]
                account.name, account.currency, account.balance, account.checked_at = name, currency, balance, checked
                account.save(update_fields=['name', 'currency', 'balance', 'checked_at'])
                if currency == 'USD' and balance >= 0:
                    Item.objects.filter(connected_account=account, scenario__owner_id=connection.owner_id,
                                        kind=Item.ACCOUNT).update(amount=balance)
    except DatabaseError:
        raise ConnectionError('Could not update this connection. Please try again later.') from None


@sensitive_variables()
def disconnect(connection):
    # Revocation must also work after a user is removed from the pilot.
    try:
        with transaction.atomic():
            current = PlaidConnection.objects.select_for_update().filter(pk=connection.pk, owner_id=connection.owner_id).first()
            if current is None:
                return
            _post('/item/remove', {'access_token': _access_token(current)})
            current.delete()
    except DatabaseError:
        raise ConnectionError('Could not disconnect the institution. Please try again later.') from None
