"""
Explicit EDW filter backend built directly on ``django_filters.rest_framework``.

``django-filter`` 26.x resolves a filterset from ``view.filterset_class`` /
``filterset_fields``. The backend below keeps one explicit, type-checked and
model-checked compatibility path for third-party EDW views that still declare
``filter_class``. Product views use ``filterset_class``.
"""

from django_filters.rest_framework import DjangoFilterBackend as _FilterBackendBase


class EDWFilterBackend(_FilterBackendBase):
    """
    RestFramework-compatible filterset backend with an explicit legacy alias.

    ``filterset_class`` is the supported attribute. ``filter_class`` is kept
    as a documented compatibility path: it must be a filterset class, and its
    ``Meta.model`` must accept the filtered queryset.
    """

    legacy_filter_class_attr = 'filter_class'

    def get_filterset_class(self, view, queryset=None):
        filterset_class = super().get_filterset_class(view, queryset)
        if filterset_class is not None:
            return filterset_class

        legacy = getattr(view, self.legacy_filter_class_attr, None)
        if legacy is None:
            return None
        if not isinstance(legacy, type) or not issubclass(legacy, self.filterset_base):
            raise TypeError(
                f'{self.legacy_filter_class_attr} must be a {self.filterset_base.__name__} '
                f'subclass, got {legacy!r}'
            )
        model = getattr(getattr(legacy, '_meta', None), 'model', None)
        if model is not None and queryset is not None:
            if not issubclass(queryset.model, model):
                raise TypeError(
                    f'{self.legacy_filter_class_attr} model {model!r} does not match '
                    f'queryset model {queryset.model!r}'
                )
        return legacy


# Keep the historical import name used by EDW views/templatetags.
DjangoFilterBackend = EDWFilterBackend
