from django.template import Context, RequestContext, Template
from django_filters.constants import EMPTY_VALUES
from django_filters.fields import BaseCSVField
from django_filters.filters import BaseInFilter, Filter, NumberFilter
from rest_framework.exceptions import ValidationError

from edw.rest.filters.widgets import CSVWidget as CustomCSVWidget


class CustomCSVField(BaseCSVField):
    widget = CustomCSVWidget


class NumberInFilter(BaseInFilter, NumberFilter):
    base_field_class = CustomCSVField

    def __init__(self, *args, **kwargs):
        if 'name' in kwargs and 'field_name' not in kwargs:
            kwargs['field_name'] = kwargs.pop('name')
        super().__init__(*args, **kwargs)


class MethodFilter(Filter):
    """
    Runs a method ``filter_<field_name>(name, queryset, value)`` (or explicit
    ``action``) defined on the parent ``FilterSet``.
    """

    def __init__(self, *args, **kwargs):
        self.action = kwargs.pop('action', '')
        if 'name' in kwargs and 'field_name' not in kwargs:
            kwargs['field_name'] = kwargs.pop('name')
        super().__init__(*args, **kwargs)

    @property
    def name(self):
        return self.field_name

    @name.setter
    def name(self, value):
        self.field_name = value

    def resolve_action(self):
        if callable(self.action):
            return
        parent_action = self.action or f'filter_{self.field_name}'
        parent = getattr(self, 'parent', None)
        resolved = getattr(parent, parent_action, None)
        if not callable(resolved):
            raise TypeError(
                f'Expected parent FilterSet `{parent.__class__.__module__}.{parent.__class__.__name__}` '
                f'to have a `.{parent_action}()` method.'
            )
        self.action = resolved

    def filter(self, qs, value):
        if value in EMPTY_VALUES:
            return qs
        self.resolve_action()
        return self.action(self.field_name, qs, value)


def parse_null_boolean(value):
    """
    Разбирает «мягкое» булево значение: True / False / None.

    Заменяет удалённое в DRF 3.15 поле с нестрогим разбором булева значения:
    TRUE  - 't', 'T', 'true', 'True', 'TRUE', '1', 1, True
    FALSE - 'f', 'F', 'false', 'False', 'FALSE', '0', 0, 0.0, False
    NULL  - 'n', 'N', 'null', 'Null', 'NULL', '', None
    """
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ('t', 'true', '1'):
            return True
        if normalized in ('f', 'false', '0', '0.0'):
            return False
        if normalized in ('n', 'null', ''):
            return None
    elif value is None:
        return None
    elif isinstance(value, bool):
        return value
    elif isinstance(value, (int, float)):
        return bool(value)

    raise ValidationError(f'“{value}” is not a valid boolean.')


def template_render(template, context=None, request=None):
    """Render either a raw ``django.template.Template`` or a backend template."""
    if isinstance(template, Template):
        if request:
            context = RequestContext(request, context)
        else:
            context = Context(context)
        return template.render(context)
    return template.render(context, request=request)
