# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from collections import OrderedDict
import types
import random

try:
    from rest_framework_filters import MethodFilter
except ImportError:
    from edw.rest.filters.common import MethodFilter
from django.apps import apps
from django.core.exceptions import (
    ObjectDoesNotExist,
    MultipleObjectsReturned,
)
from django.db import models
from django.db.models.base import ModelBase
from django.utils.functional import cached_property
from django.utils.module_loading import import_string
from rest_framework import exceptions
from rest_framework import serializers

from edw import settings as edw_settings


class RESTOptions(object):
    """
    ENG: Options class for REST models. Use this as an inner class called ``RESTMeta``::

        class MyModel(Model):
            class RESTMeta:
                exclude = ['name']

                include = {
                    'test_id': ('rest_framework.serializers.IntegerField', {
                        'write_only': True
                        'model': 'Full model name' | Class  # optional parameter for EntityDetailSerializer class,
                                can be Class or full import class string (nash_region.models.person.private_person.ResponsiblePerson)
                    }),
                }

                filters = {
                    'published_at': filters.IsoDateTimeFilter(
                        name='published_at', lookup_expr='exact'),
                    'close_at': ('rest_framework_filters.IsoDateTimeFilter', {
                        'name': 'close_at',
                        'lookup_expr': 'exact',
                        # 'action': lambda qs, value: qs
                        }),
                        'is_id__in__18_19': ('rest_framework_filters.MethodFilter', {
                        })
                }

                def filter_is_id__in__18_19(self, name, qs, value):
                    return qs.filter(id__in=[18, 19])

                def filter_queryset(self, request, queryset, view):
                    # if view.action == 'list':
                    #    pass
                    return queryset

                validators = []

                def create(self, validated_data):
                    test_id = validated_data.pop('test_id', None)
                    # print ("Get test_id", test_id)
                    instance = super(self.__class__, self).create(validated_data)
                    # print("Created instance", instance)
                    return instance

                def update(self, instance, validated_data):
                    test_id = validated_data.pop('test_id', None)
                    # print ("Get test_id", test_id)
                    instance = super(self.__class__, self).update(instance, validated_data)
                    # print("Updated instance", self.partial, instance)
                    return instance

                def validate_key(self, value):
                    # print ("+ Validate key +", value)
                    if 'x' not in value.lower():
                        raise serializers.ValidationError("Key must have `x`")
                    return value

                def validate(self, data):
                    try:
                        ControllerActivity.objects.get(key=data['key'])
                    except ControllerActivity.DoesNotExist:
                        raise serializers.ValidationError(_('Invalid controller key'))
                    return data

                group_by = ['particularproblem__name', 'is_solved']

                def get_group_by(self):
                    if self.data_mart is not None and self.queryset.count() <= self.data_mart.limit:
                        return []
                    return self.group_by
    RUS: Класс опций для REST модели.
    """

    exclude = []
    include = {}

    permission_classes = []

    lookup_fields = ('id',)

    filters = {}

    create = None
    update = None
    validate = None

    DB_FOR_READ = None
    @staticmethod
    def db_for_read(self, model, **hints):
        return model._rest_meta.DB_FOR_READ

    validators = None

    _fields_validators = []

    group_by = []
    get_group_by = None
    group_by_modes = None
    default_group_by_mode = None
    get_group_by_modes = None
    prepare_group_by_queryset = None
    ordering_fields = None
    get_ordering_fields = None

    def __init__(self, opts=None, **kwargs):
        """
        ENG: Override defaults with options provided
        RUS: Переопределяет значение опций по умолчанию.
        """
        if opts:
            opts = list(opts.__dict__.items())
        else:
            opts = []
        opts.extend(list(kwargs.items()))

        for key, value in opts:
            if key[:2] == '__':
                continue
            setattr(self, key, value)

    def __iter__(self):
        """
        ENG: Override defaults with options provided
        RUS: Возвращает объект итератора. Переписываем опции по умолчанию передоставленными данными
        """
        return ((k, v) for k, v in self.__dict__.items() if k[0] != '_')


class RESTModelBase(ModelBase):
    """
    ENG: Metaclass for REST models.
    RUS: Метакласс для REST моделей.
    """
    def __new__(cls, name, bases, attrs):
        """
        ENG: Create subclasses of Model. This:
         - adds the RESTMeta fields to the class
        RUS: Создает подклассы Модели.
        Добавляет метакласс RESTMeta поля для класса.
        Расширяет RESTMeta с базовыми классами.
        """
        new = super(RESTModelBase, cls).__new__(cls, name, bases, attrs)
        # Grab `Model.RESTMeta`, and rename it `_rest_meta`
        RESTMeta = attrs.pop('RESTMeta', None)
        if not RESTMeta:
            class RESTMeta:
                pass

        initial_options = frozenset(dir(RESTMeta))

        # extend RESTMeta from base classes
        for base in bases:
            if hasattr(base, '_rest_meta'):
                for name, value in base._rest_meta:
                    if name not in initial_options:
                        setattr(RESTMeta, name, value)

        opts = RESTOptions(RESTMeta)

        # parce fields validator
        include_fields = opts.include.copy()
        for field_name in [field.name for field in new._meta.fields]:
            include_fields[field_name] = None
        for field_name in opts.exclude:
            include_fields.pop(field_name, None)
        field_level_validators_names = ["validate_{}".format(field_name) for field_name in include_fields.keys()]

        fields_validators = []
        for name in field_level_validators_names:
            validator = getattr(opts, name, None)
            if validator is not None:
                fields_validators.append(name)
        opts._fields_validators = fields_validators

        setattr(new, '_rest_meta', opts)
        return new


class RESTMetaSerializerMixin(object):

    def __init__(self, *args, **kwargs):
        """
        RUS: Конструктор объектов класса.
        Переопределяет значение rest_meta.
        """
        # Это нужно для того, чтобы при наличии в сериалайзере параметра model не вызывалась
        # ошибка ключа, это самый быстрый способ извлечь эти данные из kwargs. Параметр model
        # нужен для того, чтобы можно было при конструировании метаданных сериалайзера указать
        # конкретную модель для Detail сериалайзера.
        kwargs.pop('model', None)

        instance = args[0] if args else None
        if instance is not None and hasattr(instance, '_rest_meta'):
            self.rest_meta = instance._rest_meta
        else:
            if hasattr(self, 'Meta'):
                self.rest_meta = getattr(self.Meta.model, '_rest_meta', None)
            else:
                self.rest_meta = None
                context = kwargs.get('context', None)
                if context is not None:
                    data_mart = context.get('data_mart', None)
                    if data_mart is not None:
                        model = data_mart.entities_model
                        self.rest_meta = model._rest_meta

        super(RESTMetaSerializerMixin, self).__init__(*args, **kwargs)

    def get_serializer_to_patch(self):
        """
        RUS: Определяет путь к сериалайзеру который необходимо пропатчить
        """
        return self


class RESTMetaListSerializerPatchMixin(object):

    def get_serializer_to_patch(self):
        """
        RUS: В случае списочного сериалайзера патчим `self.child`
        """
        return self.child


class DynamicFieldsSerializerMixin(RESTMetaSerializerMixin):
    """
    RUS: Миксин для динамической сериализации полей базы данных.
    Позволяет удалять и добавлять поля в сериализованное представление объекта.
    """

    def __init__(self, *args, **kwargs):
        super(DynamicFieldsSerializerMixin, self).__init__(*args, **kwargs)

        if self.rest_meta:
            remove_fields, include_fields = self.rest_meta.exclude, self.rest_meta.include

            patch_target = self.get_serializer_to_patch()

            for field_name, field in include_fields.items():
                # Конструктор сериалайзера в формате
                # ('rest_framework.serializers.CharField', <(arg1, arg2)>, <{kwarg1: val1, kwarg2: val2}>)
                if isinstance(field, (tuple, list)):
                    if isinstance(field[1], (tuple, list)):
                        if len(field) == 3:
                            field = import_string(field[0])(*field[1], **field[2])
                        else:
                            field = import_string(field[0])(*field[1])
                    else:
                        field = import_string(field[0])(**field[1])

                if isinstance(field, serializers.SerializerMethodField):
                    default_method_name = 'get_{field_name}'.format(field_name=field_name)
                    if field.method_name is None:
                        method_name = default_method_name
                    else:
                        method_name = field.method_name
                        # hack for SerializerMethodField.bind method
                        if field.method_name == default_method_name:
                            field.method_name = None
                    method = getattr(self.rest_meta, method_name)

                    setattr(patch_target, method_name, types.MethodType(method, patch_target))

                elif isinstance(field, serializers.ListField):
                    # hack for ListField.__init__ method
                    field.child.source = None
                # elif getattr(field, 'many', False): # todo: не работает когда вызывается описание поля в виде строки
                #     # hack for `many=True`
                #     field.source = None
                patch_target.fields[field_name] = field
            for field_name in remove_fields:
                patch_target.fields.pop(field_name, None)


class DynamicFieldsListSerializerMixin(RESTMetaListSerializerPatchMixin, DynamicFieldsSerializerMixin):
    pass


class DynamicCreateUpdateValidateSerializerMixin(RESTMetaSerializerMixin):
    """
    RUS: Миксин для динамической модификации процедуры создания, обновления и проверки в сериалайзере.
    """

    def get_id_attrs(self):
        """
        RUS: Возвращает поле для поиска с метаданными.
        """
        return self.rest_meta.lookup_fields if self.rest_meta is not None else RESTOptions.lookup_fields

    def __init__(self, *args, **kwargs):
        """
        RUS: Конструктор объектов класса.
        Добавляет методы создания, обновления, проверки по метаданным rest_meta.
        """
        super(DynamicCreateUpdateValidateSerializerMixin, self).__init__(*args, **kwargs)
        if self.rest_meta:
            patch_target = self.get_serializer_to_patch()

            if self.rest_meta.validators is not None:
                patch_target.validators = self.rest_meta.validators

            for method_name in ('create', 'update', 'validate'):
                method = getattr(self.rest_meta, method_name, None)
                if method is not None:
                    setattr(patch_target, method_name, types.MethodType(
                        getattr(method, '__func__', method), patch_target))

            for method_name in self.rest_meta._fields_validators:
                method = getattr(self.rest_meta, method_name)
                setattr(patch_target, method_name, types.MethodType(method, patch_target))


class DynamicCreateUpdateValidateListSerializerMixin(RESTMetaListSerializerPatchMixin,
                                                     DynamicCreateUpdateValidateSerializerMixin):
    pass


class BasePermissionsSerializerMixin(object):
    """
    RUS: Базовы миксин для проверки разрешений в сериалайзере.
    """

    @staticmethod
    def _get_permissions(permission_classes):
        """
        ENG: Instantiates and returns the list of permissions that view requires.
        RUS: Создает и возвращает список разрешений.
        """
        # todo: Добавить в permission_class информацию о вызове
        return [permission() for permission in permission_classes]

    def permission_denied(self, request, message=None):
        """
        ENG: If request is not permitted, determine what kind of exception to raise.
        RUS: Возбуждает исключение если доступ запрещен, либо при отсутствии аутентификации.
        """
        if not request.successful_authenticator:
            raise exceptions.NotAuthenticated()
        raise exceptions.PermissionDenied(detail=message)

    def get_permission_classes(self, data):
        # Пытаемся получить права доступа из метаданных '_rest_meta' в противном случае из настроек/представления 'view'.
        if hasattr(data, '_rest_meta') and data._rest_meta.permission_classes:
            return data._rest_meta.permission_classes
        configured = edw_settings.resolve_rest_classes('default_permission_classes')
        if configured is not None:
            return configured
        return data._rest_meta.permission_classes if hasattr(data, '_rest_meta') else self.__view.permission_classes

    @cached_property
    def __request(self):
        request = self.context.get('request', None)
        assert request is not None, (
            "'%s' `.__init__()` method parameter `context` should include a `request` attribute."
            % self.__class__.__name__
        )
        return request

    @cached_property
    def __view(self):
        return self.context.get('view')

    def check_object_permissions(self, data):
        permission_classes = self.get_permission_classes(data)
        for permission in self._get_permissions(permission_classes):
            if not permission.has_object_permission(self.__request, self.__view, data):
                self.permission_denied(
                    self.__request, message=getattr(permission, 'message', None)
                )
        return permission_classes

    def check_permissions(self, data):
        permission_classes = self.get_permission_classes(data)
        for permission in self._get_permissions(permission_classes):
            if not permission.has_permission(self.__request, self.__view):
                self.permission_denied(
                    self.__request, message=getattr(permission, 'message', None)
                )
        return permission_classes


class CheckPermissionsSerializerMixin(BasePermissionsSerializerMixin):
    """
    Миксин проверки прав доступа на уровне сериалайзера.
    """

    def __init__(self, *args, **kwargs):
        super(CheckPermissionsSerializerMixin, self).__init__(*args, **kwargs)
        # Если сериалайзер создается не под конкретный объект - инициализируем кеш
        self._permissions_cache = None if self.instance and isinstance(self.instance, models.Model) else {}

    def to_representation(self, data):
        """
        Check permissions
        RUS: Проверка разрешений. Для конкретного объекта вызываем 'check_object_permissions',
        иначе 'check_permissions'. Кешуруем результат проверки по классу переданных данных 'data'
        """
        if self._permissions_cache is None:
            """
            Check if the request should be permitted for a given object.
            Raises an appropriate exception if the request is not permitted.
            """
            self.check_object_permissions(data)
        else:
            """
            Check if the request should be permitted for list.
            Raises an appropriate exception if the request is not permitted.
            """
            permission_classes = self._permissions_cache.get(data.__class__, None)
            if permission_classes is None:
                permission_classes = self.check_permissions(data)
                self._permissions_cache[data.__class__] = permission_classes

        return super(CheckPermissionsSerializerMixin, self).to_representation(data)


class CheckPermissionsBulkListSerializerMixin(BasePermissionsSerializerMixin):
    """
    RUS: Миксин разрешений доступа к массовому обновлению списка объектов сериалайзера.
    """

    def validate_bulk_update(self, objects):
        """
        ENG: Hook to ensure that the bulk update should be allowed.
        RUS: Проверка массового обновления.
        Объект запроса должен содержать атрибут.
        Проверка пользовательских разрешений.
        """
        for obj in objects:
            self.check_object_permissions(obj)


class DynamicFilterSetMixin(object):
    """
    RUS: Миксин для динамического фильтра.
    """

    def __new__(cls, data=None, queryset=None, **kwargs):
        """
        RUS: Извлекает фильтр rest_meta.
        Проверяет наличие и наименование фильтра.
        """
        it = super(DynamicFilterSetMixin, cls).__new__(cls)
        it._extra_method_filters = {}
        if data:
            data_mart = data['_data_mart']
            if data_mart is not None:
                entity_model = data_mart.entities_model
            else:
                entity_model = queryset.model
                raw_entity_model = data.get('entity_model')
                if raw_entity_model:
                    try:
                        candidate = apps.get_model(queryset.model._meta.app_label, str(raw_entity_model))
                    except (LookupError, ValueError):
                        candidate = None
                    if candidate is not None and issubclass(candidate, queryset.model):
                        entity_model = candidate
            it._rest_meta = rest_meta = getattr(entity_model, '_rest_meta', None)
            if rest_meta:
                for filter_name, filter_ in rest_meta.filters.items():
                    if isinstance(filter_, (tuple, list)):
                        filter_ = import_string(filter_[0])(**filter_[1])

                    if isinstance(filter_, MethodFilter):
                        method_name = 'filter_{0}'.format(filter_name)
                        filter_.action = method_name
                        it._extra_method_filters[method_name] = getattr(rest_meta, method_name)
                    else:
                        assert filter_.name, 'Expected `name` argument in `{0}` filter constructor of {1} class'.format(
                            filter_name, filter_.__class__.__name__)

                    it.base_filters[filter_name] = filter_
        return it

    def __init__(self, *arg, **kwargs):
        """
        RUS: Конструктор класса.
        """
        for method_name, method in self._extra_method_filters.items():
            setattr(self, method_name, types.MethodType(method, self))
        super(DynamicFilterSetMixin, self).__init__(*arg, **kwargs)


class DynamicFilterMixin(object):
    dynamic_filter_set_class = None

    def __init__(self):
        """
        RUS: Производится проверка доступа к динамическому фильтру класса.
        """
        assert self.dynamic_filter_set_class, \
            'Using DynamicFilterMixin, but `dynamic_filter_set_class` is is not defined'

    def filter_queryset(self, request, queryset, view):
        """
        RUS: Запрос к базе данных с применением фильтра.
        Добавляет фильтр к запросу к базе данных объекта rest_meta.
        """
        self.dynamic_filter_set = self.dynamic_filter_set_class(request.GET, queryset)

        queryset = self.dynamic_filter_set.qs

        # add extra `filter_queryset` from RESTMeta
        rest_meta = getattr(self.dynamic_filter_set, '_rest_meta', None)
        if rest_meta:
            filter_qs = getattr(rest_meta, 'filter_queryset', None)
            if filter_qs:
                setattr(self, '_extra_filter_queryset', types.MethodType(filter_qs, self))
                queryset = self._extra_filter_queryset(request, queryset, view)

        return queryset


class DynamicGroupByMixin(object):

    _DISABLE_MODE_TOKENS = frozenset(('none', 'off', '0', 'false'))

    def initialize(self, request, queryset, view):
        """
        RUS: Объект запроса, который передается методу-обработчику, является экземпляром Request инфраструктуры REST,
        а не обычным Django HttpRequest.
        Переопределяет значения объектов.
        """
        self.request = request
        self.queryset = queryset
        self.view = view
        self.data_mart = request.GET['_data_mart']
        self.entity_model = request.GET.get(
            '_entity_model', self.data_mart.entities_model if self.data_mart is not None else queryset.model)
        rest_meta = self.entity_model._rest_meta
        self.group_by = rest_meta.group_by
        self.group_by_modes = rest_meta.group_by_modes
        self.default_group_by_mode = rest_meta.default_group_by_mode
        self._has_custom_get_group_by = rest_meta.get_group_by is not None

        for attr_name in ('get_group_by', 'get_group_by_modes', 'prepare_group_by_queryset'):
            method = getattr(rest_meta, attr_name, None)
            if method is not None:
                setattr(self, attr_name, types.MethodType(method, self))
        if callable(self.default_group_by_mode):
            self.default_group_by_mode = types.MethodType(self.default_group_by_mode, self)

    def get_group_by_modes(self):
        return self.group_by_modes

    def get_normalized_group_by_modes(self):
        raw_modes = self.get_group_by_modes()
        normalized = OrderedDict()
        if not raw_modes:
            return normalized
        items = raw_modes.items() if isinstance(raw_modes, dict) else raw_modes
        for key, spec in items:
            mode_key = str(key).strip()
            if not mode_key:
                continue
            if isinstance(spec, dict):
                fields = tuple(spec.get('fields') or ())
                label = spec.get('label') or mode_key
                button_label = spec.get('button_label')
            else:
                fields = tuple(spec or ())
                label = mode_key
                button_label = None
            entry = {
                'key': mode_key,
                'label': str(label),
                'fields': fields,
            }
            if button_label:
                entry['button_label'] = str(button_label)
            normalized[mode_key] = entry
        return normalized

    def get_group_by_options(self):
        modes = self.get_normalized_group_by_modes()
        options = []
        for entry in modes.values():
            opt = {'key': entry['key'], 'label': entry['label']}
            if entry.get('button_label'):
                opt['button_label'] = entry['button_label']
            options.append(opt)
        return options

    def get_active_group_by_mode(self):
        modes = self.get_normalized_group_by_modes()
        query_params = getattr(self.request, 'query_params', self.request.GET)
        raw_requested = str(query_params.get('group_by') or '').strip()
        if modes:
            if raw_requested and raw_requested in modes:
                return raw_requested
            default_mode = self.default_group_by_mode() if callable(self.default_group_by_mode) else self.default_group_by_mode
            if default_mode and default_mode in modes:
                return default_mode
            if 'none' in modes:
                return 'none'
            return next(iter(modes.keys()))
        if raw_requested.lower() in self._DISABLE_MODE_TOKENS:
            return 'none'
        return None

    def get_group_by(self):
        """
        RUS: Получает список полей группировки с учётом именованных режимов ``group_by_modes``
        и query-параметра ``?group_by=<mode>``.
        """
        modes = self.get_normalized_group_by_modes()
        if modes:
            active_mode = self.get_active_group_by_mode()
            if active_mode and active_mode in modes:
                return list(modes[active_mode]['fields'])
            return []
        query_params = getattr(self.request, 'query_params', self.request.GET)
        raw_requested = str(query_params.get('group_by') or '').strip().lower()
        if raw_requested in self._DISABLE_MODE_TOKENS:
            return []
        return list(self.group_by or [])

    def apply_group_by_preparation(self, queryset, active_mode=None):
        preparer = getattr(self, 'prepare_group_by_queryset', None)
        if callable(preparer):
            return preparer(queryset, active_mode)
        return queryset


