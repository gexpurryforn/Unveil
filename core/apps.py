from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from .audit import on_user_logged_in

        user_logged_in.connect(
            on_user_logged_in, dispatch_uid="unveil.audit.user_logged_in"
        )

        # Importing the module registers the @receiver rate-limit signal
        # handlers (failed-login counting) exactly once.
        from . import signals as _signals  # noqa: F401
