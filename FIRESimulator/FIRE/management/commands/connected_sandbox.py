import os
from getpass import getpass

from cryptography.fernet import Fernet

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import BaseCommand, CommandError, call_command


class Command(BaseCommand):
    help = 'Run the private Connected accounts pilot on localhost with Plaid Sandbox.'

    def add_arguments(self, parser):
        parser.add_argument('username', help='Existing local Django username')

    def handle(self, username, **options):
        if not settings.DEBUG or settings.DATABASES['default']['ENGINE'] != 'django.db.backends.sqlite3':
            raise CommandError('Use a local development SQLite database with DEBUG enabled.')
        user = get_user_model().objects.filter(username=username, is_active=True).first()
        if not user:
            raise CommandError('Create the test user in the local app first.')
        if os.environ.get('PLAID_ENV', 'sandbox') != 'sandbox':
            raise CommandError('This command only supports PLAID_ENV=sandbox.')
        os.environ['CONNECTED_PILOT_USERNAME'] = user.username
        os.environ['CONNECTED_PILOT_USER_ID'] = str(user.pk)
        os.environ['PLAID_ENV'] = 'sandbox'
        for key, prompt in [('PLAID_CLIENT_ID', 'Plaid client ID'),
                            ('PLAID_SANDBOX_SECRET', 'Plaid Sandbox secret'),
                            ('PLAID_TOKEN_KEY', 'Your saved Fernet encryption key')]:
            if not os.environ.get(key):
                os.environ[key] = getpass(f'{prompt} (hidden): ').strip()
            if not os.environ[key]:
                raise CommandError(f'{key} is required.')
        try:
            Fernet(os.environ['PLAID_TOKEN_KEY'])
        except ValueError:
            raise CommandError('PLAID_TOKEN_KEY must be a Fernet key; reuse the same key across runs.') from None
        self.stdout.write('Sign in at http://127.0.0.1:8000/lab/connected/ to connect a Sandbox institution.')
        call_command('runserver', '127.0.0.1:8000', use_reloader=False)
