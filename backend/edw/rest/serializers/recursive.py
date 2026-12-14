import importlib
import inspect

from rest_framework.fields import Field
from rest_framework.serializers import BaseSerializer

_FIELD_INIT_PARAMS = frozenset(inspect.signature(Field.__init__).parameters.keys())


class RecursiveField(Field):
    """
    A DRF field that delegates representation and validation to its enclosing
    (or explicitly named ``to``) serializer class.

    Replaces the unmaintained third-party ``djangorestframework-recursive``
    package with a native DRF 3.18 implementation.
    """

    PROXIED_ATTRS = (
        'get_value',
        'get_initial',
        'run_validation',
        'get_attribute',
        'to_representation',
        'field_name',
        'source',
        'read_only',
        'default',
        'source_attrs',
        'write_only',
    )

    def __init__(self, to=None, **kwargs):
        self.to = to
        self.init_kwargs = kwargs
        self._proxied = None
        self.bind_args = None
        super_kwargs = {k: v for k, v in kwargs.items() if k in _FIELD_INIT_PARAMS}
        super().__init__(**super_kwargs)

    def bind(self, field_name, parent):
        # Defer binding until first access so ListField(child=RecursiveField())
        # already has its own parent serializer attached.
        self.bind_args = (field_name, parent)

    @property
    def proxied(self):
        if self._proxied is None and self.bind_args is not None:
            field_name, parent = self.bind_args
            if hasattr(parent, 'child') and parent.child is self:
                parent_class = parent.parent.__class__
            else:
                parent_class = parent.__class__

            if not issubclass(parent_class, BaseSerializer):
                raise TypeError(f'RecursiveField parent must be a BaseSerializer, got {parent_class!r}')

            if self.to is None:
                proxied_class = parent_class
            else:
                if '.' in self.to:
                    module_name, class_name = self.to.rsplit('.', 1)
                else:
                    module_name, class_name = parent_class.__module__, self.to
                try:
                    proxied_class = getattr(importlib.import_module(module_name), class_name)
                except Exception as exc:
                    raise ImportError(f'Could not locate serializer {self.to!r}') from exc

            proxied = proxied_class(**self.init_kwargs)
            proxied.bind(field_name, parent)
            self._proxied = proxied
        return self._proxied

    def __getattribute__(self, name):
        if name in RecursiveField.PROXIED_ATTRS:
            try:
                proxied = object.__getattribute__(self, 'proxied')
                if proxied is not None:
                    return getattr(proxied, name)
            except AttributeError:
                pass
        return object.__getattribute__(self, name)
