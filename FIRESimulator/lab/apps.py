from django.apps import AppConfig
from django.contrib.auth.signals import user_logged_in


class LabConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'lab'

    def ready(self):
        from .views import claim_on_login
        user_logged_in.connect(claim_on_login, dispatch_uid='lab.claim_on_login')
