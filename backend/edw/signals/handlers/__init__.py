import logging

from django.core.exceptions import ImproperlyConfigured
from django.db.utils import ProgrammingError

logger = logging.getLogger(__name__)

try:
    from . import (
        term,
        data_mart,
        entity,
    )

    try:
        from . import boundary
    except (ImproperlyConfigured, ImportError, RuntimeError):
        pass

    try:
        from . import postal_zone
    except (ImproperlyConfigured, ImportError, RuntimeError):
        pass

    try:
        from . import email_category
    except (ImproperlyConfigured, ImportError, RuntimeError):
        pass

except (AttributeError, ProgrammingError) as exc:
    # Tables may not exist yet before initial migrations run.
    logger.debug("Deferred signal handler registration until initial migrations apply: %s", exc)
