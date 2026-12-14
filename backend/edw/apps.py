from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class EdwConfig(AppConfig):
    name = 'edw'
    verbose_name = _("EDW")
    default_auto_field = 'django.db.models.AutoField'

    def ready(self):
        # Monkey patches
        from edw import patches  # noqa: F401

        # Signals handlers
        from edw.signals import handlers  # noqa: F401

        # System checks
        from edw import checks  # noqa: F401

