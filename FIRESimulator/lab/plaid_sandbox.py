"""Local smoke test: python -m lab.plaid_sandbox (from FIRESimulator)."""
import getpass
import json
import os
import sys
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def create_item(post):
    public = post('/sandbox/public_token/create', {
        'institution_id': 'ins_109508',  # First Platypus Bank
        'initial_products': ['investments'],
    })['public_token']
    return {'access_token': post('/item/public_token/exchange', {'public_token': public})['access_token']}


def smoke_test(post):
    item = create_item(post)
    try:
        accounts = post('/accounts/balance/get', item)['accounts']
        investments = [a for a in accounts if a['type'] == 'investment']
        if not investments:
            raise ValueError('The test institution returned no investment accounts.')
        for account in investments:
            balances = account['balances']
            value = balances['current']
            currency = balances.get('iso_currency_code') or balances.get('unofficial_currency_code') or ''
            print(f"{account['name']}: {value if value is not None else 'unavailable'} {currency}".rstrip())
        if all(a['balances']['current'] is None for a in investments):
            raise ValueError('No investment account returned a current balance.')
    finally:
        post('/item/remove', item)


def sandbox_client():
    client_id = os.environ.get('PLAID_CLIENT_ID') or input('Plaid client ID: ').strip()
    secret = os.environ.get('PLAID_SANDBOX_SECRET') or getpass.getpass('Plaid Sandbox secret (hidden): ').strip()
    if not client_id or not secret:
        sys.exit('Both the client ID and Sandbox secret are required.')

    def post(path, body):
        req = Request('https://sandbox.plaid.com' + path,
                      data=json.dumps(dict(body, client_id=client_id, secret=secret)).encode(),
                      headers={'Content-Type': 'application/json'})
        try:
            with urlopen(req, timeout=40) as response:
                return json.load(response, parse_float=Decimal)
        except HTTPError as exc:
            try:
                code = json.load(exc).get('error_code', 'unknown')
            except ValueError:
                code = 'unknown'
            raise RuntimeError(f'{path}: HTTP {exc.code}, Plaid error: {code}') from None

    return post


def main():
    try:
        smoke_test(sandbox_client())
    except (RuntimeError, ValueError, URLError, TimeoutError, KeyError) as exc:
        sys.exit(f'Sandbox test failed: {exc}')


if __name__ == '__main__':
    main()
