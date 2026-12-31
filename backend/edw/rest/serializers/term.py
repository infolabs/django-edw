
from django.core.cache import cache
from django.db import models
from django.core.exceptions import (
    ValidationError,
    ObjectDoesNotExist,
    MultipleObjectsReturned
)
from django.utils.functional import cached_property
from django.utils.safestring import mark_safe
from django.utils.text import Truncator
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers
from rest_framework.fields import empty
from edw.rest.serializers.recursive import RecursiveField

from edw import settings as edw_settings
from edw.utils.common import unicode_to_repr
from edw.rest.filters.common import parse_null_boolean
from edw.models.data_mart import DataMartModel
from edw.models.rest import (
    BasePermissionsSerializerMixin,
    CheckPermissionsBulkListSerializerMixin
)
from edw.rest.serializers.bulk import ScopedBulkAdmissionMixin, apply_nested_scope
from edw.models.term import TermModel
from edw.rest.serializers.decorators import get_from_context_or_request, get_from_context
from edw.views.generics import get_object_or_404

from rest_framework_bulk.serializers import BulkListSerializer, BulkSerializerMixin


#==============================================================================
# TermBulkListSerializer
#==============================================================================
class DataMartBulkListSerializer(ScopedBulkAdmissionMixin,
                                 CheckPermissionsBulkListSerializerMixin,
                                 BulkListSerializer):
    """
    Term list serializer with explicit, view-scoped POST admission.

    The historical class name is kept for API compatibility; it serializes
    ``TermModel`` items, not data marts.
    """

    bulk_admission_new_required_fields = ('slug',)
    bulk_admission_natural_key = 'slug'


#==============================================================================
# TermValidator
#==============================================================================
class TermValidator:
    """
    Term Validator

    DRF 3.15+ passes the serializer to a validator only when it declares
    ``requires_context``; ``set_context`` is no longer called.  The global
    model manager is not consulted here: POST identity and object permissions
    are decided by ``ScopedBulkAdmissionMixin`` for the whole batch.
    """
    requires_context = True

    def __call__(self, attrs, serializer):
        model = serializer.Meta.model
        # Determine the existing instance, if this is an update operation.
        instance = getattr(serializer, 'instance', None)
        validated_data = dict(attrs)

        attr_errors = {}

        # parent__slug
        parent__slug = validated_data.pop('parent__slug', None)
        if parent__slug is not None:
            try:
                TermModel.objects.get(slug=parent__slug)
            except (ObjectDoesNotExist, MultipleObjectsReturned) as e:
                attr_errors['parent__slug'] = str(e)

        if attr_errors:
            raise serializers.ValidationError(attr_errors)

        # model full clean
        if instance is None:
            candidate = model(**validated_data)
            validate_unique = True
        else:
            # PATCH supplies only a subset of fields; validate the complete
            # object state without mutating the admitted instance.
            candidate = model()
            for field in model._meta.fields:
                setattr(candidate, field.attname, getattr(instance, field.attname))
            for name, value in validated_data.items():
                setattr(candidate, name, value)
            validate_unique = False
        try:
            candidate.full_clean(validate_unique=validate_unique)
        except (ObjectDoesNotExist, ValidationError) as e:
            raise serializers.ValidationError(str(e))

    def __repr__(self):
        return unicode_to_repr('<%s>' % (
            self.__class__.__name__
        ))


#==============================================================================
# TermSerializer
#==============================================================================
class TermSerializer(BasePermissionsSerializerMixin,
                     BulkSerializerMixin,
                     serializers.ModelSerializer):
    """
    A simple serializer to convert the terms data for rendering.
    """
    name = serializers.CharField()
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    slug = serializers.SlugField(max_length=50, min_length=None, allow_blank=False)
    path = serializers.CharField(max_length=255, allow_blank=False, read_only=True)
    semantic_rule = serializers.ChoiceField(choices=TermModel.SEMANTIC_RULES, required=False)
    specification_mode = serializers.ChoiceField(choices=TermModel.SPECIFICATION_MODES, required=False)
    active = serializers.BooleanField(required=False, default=True)
    description = serializers.CharField(required=False)
    is_leaf = serializers.SerializerMethodField()
    short_description = serializers.SerializerMethodField()
    url = serializers.SerializerMethodField()
    parent__slug = serializers.SlugField(max_length=50, min_length=None, allow_null=True,
                                         allow_blank=True, write_only=True, required=False)

    class Meta:
        model = TermModel
        list_serializer_class = DataMartBulkListSerializer
        lookup_fields = ('id', 'slug')
        validators = [TermValidator()]
        need_add_lookup_fields_request_methods = True

    def __prepare_validated_data(self, validated_data):
        parent__slug = validated_data.pop('parent__slug', empty)
        if parent__slug != empty:
            if parent__slug is not None:
                try:
                    parent = TermModel.objects.get(slug=parent__slug)
                except (ObjectDoesNotExist, MultipleObjectsReturned) as e:
                    raise serializers.ValidationError({'parent__slug': str(e)})
                else:
                    validated_data['parent_id'] = parent.id
            else:
                validated_data['parent_id'] = None
        return validated_data

    def validate(self, attrs):
        """
        E9/R2: the nested URL parent is mandatory for writes.

        The body may not re-point a create/update outside the URL scope; the
        URL parent is written as ``parent_id``.  ``parent__slug`` is folded into
        ``parent_id`` here, before the state-aware validator sees the data.
        """
        attrs = super().validate(attrs)
        return apply_nested_scope(self, attrs, validated=True)

    def create(self, validated_data):
        """
        Create a single object; upsert identity is admitted only by the bulk
        admission hook of the list serializer (never by the global manager).
        """
        validated_data = self.__prepare_validated_data(validated_data)
        return TermModel.objects.create(**validated_data)

    def update(self, instance, validated_data):
        validated_data = self.__prepare_validated_data(validated_data)
        return super().update(instance, validated_data)

    def get_is_leaf(self, instance):
        return instance.is_leaf_node()

    def get_short_description(self, instance):
        if not instance.description:
            return ''
        return mark_safe(
            Truncator(Truncator(instance.description).words(10, truncate=" ...")).chars(80, truncate="..."))

    def get_url(self, instance):
        return instance.get_absolute_url(request=self.context.get('request'), format=self.context.get('format'))

    @cached_property
    def request_method(self):
        return getattr(getattr(self.context.get('view'), 'request'), 'method', '')


class TermDetailSerializer(TermSerializer):
    '''
    TermDetailSerializer
    '''
    class Meta(TermSerializer.Meta):
        fields = ('id', 'parent_id', 'name', 'slug', 'path', 'semantic_rule', 'specification_mode', 'url', 'active',
                  'description', 'view_class', 'created_at', 'updated_at', 'level', 'attributes', 'is_leaf',
                  'parent__slug')


class TermSummarySerializer(TermSerializer):
    '''
    TermSummarySerializer
    '''
    class Meta(TermSerializer.Meta):
        fields = ('id', 'parent_id', 'name', 'slug', 'semantic_rule', 'specification_mode', 'url', 'active',
                  'view_class', 'attributes', 'is_leaf', 'short_description')


class _TermsFilterMixin:
    '''
    If `active_only` parameter set `True`, then add filtering by `active` = `True`
    '''
    @cached_property
    @get_from_context_or_request('active_only', True)
    def is_active_only(self, value):
        '''
        :return: `active_only` value in context or request, default: True
        '''
        return serializers.BooleanField().to_internal_value(value)

    def active_only_filter(self, data):
        data = edw_settings.filter_rest_queryset(
            'term_queryset_filter',
            data,
            request=self.context.get('request'),
            view=self.context.get('view'),
        )
        if self.is_active_only:
            return data.active()
        else:
            return data

    def get_selected_terms(self):
        '''
        :return: `None` if parent node not selected, or selected child dict
        '''
        raise NotImplementedError(
            '{cls}.get_selected_terms() must be implemented.'.format(
                cls=self.__class__.__name__
            )
        )

    @property
    def is_expanded_specification(self):
        '''
        :return: `True` if parent node specification mode is `expanded`
        '''
        raise NotImplementedError(
            '{cls}.is_expanded_specification must be implemented.'.format(
                cls=self.__class__.__name__
            )
        )

    def _fallback_depth(self):
        request = self.context.get('request')
        if request is not None:
            raw = request.GET.get('depth', None)
            if raw not in (None, ''):
                return serializers.IntegerField().to_internal_value(raw)
        return None

    @cached_property
    @get_from_context_or_request('max_depth', _fallback_depth)
    def max_depth(self, value):
        '''
        :return: `max_depth` value in context or request, default: None
        '''
        return serializers.IntegerField().to_internal_value(value)

    @property
    def depth(self):
        '''
        :return: recursion depth
        '''
        raise NotImplementedError(
            '{cls}.depth must be implemented.'.format(
                cls=self.__class__.__name__
            )
        )

    @cached_property
    @get_from_context_or_request('cached', True)
    def cached(self, value):
        '''
        :return: `cached` value in context or request, default: True
        '''
        return serializers.BooleanField().to_internal_value(value)

    @staticmethod
    def on_cache_set(key):
        buf = TermModel.get_children_buffer()
        old_key = buf.record(key)
        if old_key != buf.empty:
            cache.delete(old_key)

    def _should_expand_level(self, next_depth, is_expanded, selected_terms):
        if self.max_depth is None:
            return bool(is_expanded or selected_terms is not None)
        if next_depth <= self.max_depth:
            return bool(is_expanded or selected_terms is not None or next_depth > 2)
        return False

    def prepare_data(self, data):
        if self.cached and edw_settings.resolve_rest_callable('term_queryset_filter') is None:
            return data.cache(on_cache_set=_TermsFilterMixin.on_cache_set, timeout=TermModel.CHILDREN_CACHE_TIMEOUT)
        else:
            return list(data)

    def to_representation(self, data):
        next_depth = self.depth + 1
        selected_terms = self.get_selected_terms()
        if self._should_expand_level(next_depth, self.is_expanded_specification, selected_terms):
            terms = self.prepare_data(self.active_only_filter(data))
            for term in terms:
                term._depth = next_depth
                try:
                    term._selected_term_info = selected_terms.pop(term.id)
                except (KeyError, AttributeError):
                    term._selected_term_info = None
        else:
            terms = []
        return super().to_representation(terms)


class TermTreeListField(_TermsFilterMixin, serializers.ListField):
    """
    TermTreeListField
    """
    def get_attribute(self, instance):
        if hasattr(instance, '_prefetched_tree_children'):
            return instance._prefetched_tree_children
        return super().get_attribute(instance)

    def to_representation(self, data):
        if isinstance(data, list):
            if not data:
                return []
            return serializers.ListField.to_representation(self, data)
        return super().to_representation(data)

    def get_selected_terms(self):
        term_info = self.parent._selected_term_info
        return None if term_info is None else term_info.get_children_dict()

    @property
    def is_expanded_specification(self):
        return self.parent._is_expanded_specification

    @property
    def depth(self):
        return self.parent._depth


class _TermTreeRootSerializer(_TermsFilterMixin, serializers.ListSerializer):
    """
    Term Tree Root Serializer
    """
    def to_representation(self, data):
        if not isinstance(data, models.QuerySet):
            return super().to_representation(data)

        next_depth = self.depth + 1
        selected_terms = self.get_selected_terms()
        if not self._should_expand_level(next_depth, self.is_expanded_specification, selected_terms):
            return []

        root_terms = list(self.prepare_data(self.active_only_filter(data)))
        if not root_terms:
            return []

        for term in root_terms:
            term._depth = next_depth
            try:
                term._selected_term_info = selected_terms.pop(term.id)
            except (KeyError, AttributeError):
                term._selected_term_info = None

        # Batch-preload visible tree descendants level-by-level (1 SQL query per
        # expanded tree depth instead of N+1 queries and repeated policy filters
        # per folder node).
        db_alias = data.db
        opts = TermModel._mptt_meta
        order_fields = (opts.tree_id_attr, opts.left_attr)
        current_level = root_terms
        cur_depth = next_depth

        while current_level:
            child_depth = cur_depth + 1
            parents_to_fetch = []
            sel_by_parent = {}
            for parent_term in current_level:
                p_info = parent_term._selected_term_info
                p_sel_children = None if p_info is None else p_info.get_children_dict()
                p_expanded = (parent_term.specification_mode == TermModel.EXPANDED_SPECIFICATION)
                if (
                    not parent_term.is_leaf_node()
                    and self._should_expand_level(child_depth, p_expanded, p_sel_children)
                ):
                    parents_to_fetch.append(parent_term)
                    sel_by_parent[parent_term.id] = p_sel_children
                else:
                    parent_term._prefetched_tree_children = []

            if not parents_to_fetch:
                break

            parent_ids = [p.id for p in parents_to_fetch]
            level_qs = TermModel.objects.using(db_alias).filter(parent_id__in=parent_ids).order_by(*order_fields)
            level_rows = list(self.active_only_filter(level_qs))

            by_parent = {}
            for child in level_rows:
                by_parent.setdefault(child.parent_id, []).append(child)

            next_level = []
            for parent_term in parents_to_fetch:
                kids = by_parent.get(parent_term.id, [])
                p_sel = sel_by_parent.get(parent_term.id)
                for kid in kids:
                    kid._depth = child_depth
                    try:
                        kid._selected_term_info = p_sel.pop(kid.id)
                    except (KeyError, AttributeError):
                        kid._selected_term_info = None
                parent_term._prefetched_tree_children = kids
                if kids:
                    next_level.extend(kids)

            current_level = next_level
            cur_depth = child_depth

        return serializers.ListSerializer.to_representation(self, root_terms)
    def get_selected_terms(self):
        selected = [abs(pk) for pk in self.selected if pk != 0]
        has_selected = bool(selected)
        has_data_mart = bool(self.data_mart)

        if has_data_mart:
            trunk = list(self.active_only_filter(self.data_mart.terms.values_list('id', flat=True)))
            selected.extend(trunk)
        else:
            trunk = selected

        decompress = TermModel.cached_decompress if self.cached else TermModel.decompress

        trunk = decompress(trunk, has_data_mart if self.fix_it is None else self.fix_it)
        if has_selected:
            tree = decompress(selected, False if self.fix_it is None else self.fix_it)
            if has_data_mart:
                tree = tree.soft_trim([x.term.id for x in trunk.values() if x.is_leaf])
        else:
            tree = trunk

        for k, v in trunk.items():
            x = tree.get(k)
            if x is not None:
                if v.is_leaf:
                    x.attrs['structure'] = 'limb'
                else:
                    x.attrs['structure'] = 'trunk'

        root_pk = self.context.get('root_pk', None)
        root = tree.pop(root_pk, tree.root)

        return root.get_children_dict()

    @property
    def is_expanded_specification(self):
        return True

    @cached_property
    @get_from_context_or_request('fix_it', None)
    def fix_it(self, value):
        """
        TRUE - 't', 'T', 'true', 'True', 'TRUE', '1', 1, True
        FALSE - 'f', 'F', 'false', 'False', 'FALSE', '0', 0, 0.0, False
        NULL - 'n', 'N', 'null', 'Null', 'NULL', '', None
        :return: `fix_it` value in context or request, default: None
        """
        return parse_null_boolean(value)

    @cached_property
    @get_from_context_or_request('selected', [])
    def selected(self, value):
        '''
        :return: `selected` terms ids in context or request, default: []
        '''
        return serializers.ListField(child=serializers.IntegerField()).to_internal_value(value.split(",")) if value else []

    @cached_property
    @get_from_context('data_mart')
    def data_mart(self):
        '''
        :return: active `DataMartModel` instance from context, if `data_mart` not set, try find object by parsing request
        '''
        value = self.data_mart_pk
        if value is not None:
            key = 'pk'
            # it was a string, not an int. Try find object by `slug`
            try:
                value = int(value)
            except ValueError:
                key = 'slug'
            return get_object_or_404(DataMartModel.objects.active(), **{key: value})
        return None

    @cached_property
    @get_from_context_or_request('data_mart_pk', None)
    def data_mart_pk(self, value):
        '''
        :return: `data_mart_pk` data mart id in context or request, default: None
        '''
        return serializers.CharField().to_internal_value(value)

    @property
    def depth(self):
        return 0


class TermTreeSerializer(TermSerializer):
    """
    Term Tree Serializer
    """
    children = TermTreeListField(child=RecursiveField(), source='get_children', read_only=True)
    structure = serializers.SerializerMethodField()

    class Meta(TermSerializer.Meta):
        fields = ('id', 'name', 'slug', 'semantic_rule', 'specification_mode', 'url', 'active',
                  'attributes', 'is_leaf', 'view_class', 'structure', 'short_description', 'children')
        list_serializer_class = _TermTreeRootSerializer

    def to_representation(self, data):
        """
        Prepare some data for children serialization
        """
        self._depth = data._depth
        self._selected_term_info = data._selected_term_info
        self._is_expanded_specification = data.specification_mode == TermModel.EXPANDED_SPECIFICATION
        return super(TermSerializer, self).to_representation(data)

    def get_structure(self, instance):
        if self._selected_term_info is not None:
            return self._selected_term_info.attrs.get('structure', 'branch')
        return None  # 'twig', node not selected
