
from collections import OrderedDict

from django.core.cache import cache
from django.core.exceptions import (
    ValidationError,
    ObjectDoesNotExist,
    MultipleObjectsReturned,
    ImproperlyConfigured
)
from django.db import models
from django.db.models.functions import Coalesce
from django.template import TemplateDoesNotExist
from django.template.loader import select_template
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.html import strip_spaces_between_tags
from django.utils.safestring import mark_safe, SafeText
from django.utils.text import Truncator
from django.utils.translation import get_language_from_request
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.fields import empty
from edw.rest.serializers.recursive import RecursiveField

from edw.utils.common import unicode_to_repr
from edw import settings as edw_settings
from edw.models.data_mart import DataMartModel
from edw.models.entity import EntityModel
from edw.models.related import DataMartRelationModel
from edw.models.term import TermModel
from edw.models.rest import (
    DynamicFieldsSerializerMixin,
    DynamicFieldsListSerializerMixin,
    DynamicCreateUpdateValidateSerializerMixin,
    DynamicCreateUpdateValidateListSerializerMixin,
    CheckPermissionsSerializerMixin,
    CheckPermissionsBulkListSerializerMixin
)
from edw.rest.serializers.bulk import ScopedBulkAdmissionMixin, apply_nested_scope
from edw.rest.serializers.decorators import get_from_context_or_request
from rest_framework_bulk.serializers import BulkListSerializer, BulkSerializerMixin


#==============================================================================
# DataMartDynamicMetaMixin
#==============================================================================
class DataMartDynamicMetaMixin:
    _meta_cache = {}

    @staticmethod
    def _get_meta_class(base, model_class):
        class Meta(base):
            model = model_class
        if hasattr(Meta, 'exclude') and hasattr(Meta, 'fields'):
           Meta.fields = None
        if not hasattr(Meta, 'exclude') and not hasattr(Meta, 'fields'):
           Meta.fields = '__all__'
        return Meta

    @classmethod
    def _update_meta(cls, it, model_class):
        # E11/S1: key by the concrete base Meta as well as the model name.
        # Different serializer classes carry different Metas for the same
        # model (the list serializer's Meta is deliberately bare); a cache
        # entry created from one class's Meta must never be adopted by
        # another class, or attributes such as
        # ``need_add_lookup_fields_request_methods`` are silently lost.
        key = (it.Meta, model_class.__name__)
        meta_class = cls._meta_cache.get(key, None)
        if meta_class is None:
            cls._meta_cache[key] = meta_class = DataMartDynamicMetaMixin._get_meta_class(it.Meta, model_class)
        setattr(it, 'Meta', meta_class)

    def __new__(cls, *args, **kwargs):
        it = super().__new__(cls, *args, **kwargs)
        if args and isinstance(args[0], models.Model):
            cls._update_meta(it, args[0].__class__)
        else:
            # todo: необходимо проработать определение подкласов витрины данных
            #  по аналогии с определением модели сущьности
            cls._update_meta(it, DataMartModel)
        return it


#==============================================================================
# DataMartBulkListSerializer
#==============================================================================
class DataMartBulkListSerializer(DataMartDynamicMetaMixin,
                                 CheckPermissionsBulkListSerializerMixin,
                                 DynamicFieldsListSerializerMixin,
                                 DynamicCreateUpdateValidateListSerializerMixin,
                                 ScopedBulkAdmissionMixin,
                                 BulkListSerializer):
    """
    Data-mart list serializer: bulk POST is admitted for the whole batch inside
    the view's queryset, never through ``DataMartModel.objects`` globally.
    """

    bulk_admission_new_required_fields = ('slug',)
    bulk_admission_natural_key = 'slug'

    class Meta:
        model = None


#==============================================================================
# DataMartValidator
#==============================================================================
class DataMartValidator:
    """
    DataMart Validator

    DRF 3.15+ calls a validator as ``validator(attrs, serializer)`` when it
    declares ``requires_context``.  POST identity and object permissions are
    handled by ``ScopedBulkAdmissionMixin`` for the complete batch, not by a
    global manager lookup inside a single validator.
    """
    requires_context = True

    def __call__(self, attrs, serializer):
        model = serializer.Meta.model
        # Determine the existing instance, if this is an update operation.
        instance = getattr(serializer, 'instance', None)
        validated_data = dict(attrs)

        attr_errors = {}

        # parent__slug & write-only / M2M fields (handled after instance save)
        parent__slug = validated_data.pop('parent__slug', None)
        for extra_key in ('terms_paths', 'exclude_terms_paths', 'relations_spec'):
            validated_data.pop(extra_key, None)
        for m2m_field in model._meta.many_to_many:
            validated_data.pop(m2m_field.name, None)
        if parent__slug is not None:
            try:
                DataMartModel.objects.get(slug=parent__slug)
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


class DataMartRelationSpecSerializer(serializers.Serializer):
    term = serializers.CharField()
    direction = serializers.ChoiceField(choices=('f', 'r', 'b'), default='b', required=False)
    subjects = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        default=list,
    )


class DataMartLimitField(serializers.IntegerField):
    def __init__(self, **kwargs):
        kwargs.setdefault('min_value', 1)
        kwargs.setdefault('required', False)
        kwargs.setdefault('allow_null', True)
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        val = getattr(instance, 'limit', None)
        if val is not None:
            return val
        return edw_settings.REST_PAGINATION['entity_default_limit']


class DataMartCommonSerializer(CheckPermissionsSerializerMixin,
                               BulkSerializerMixin,
                               serializers.ModelSerializer):
    """
    A simple serializer to convert the data mart items for rendering.
    """
    name = serializers.CharField()
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    slug = serializers.SlugField(max_length=50, min_length=None, allow_blank=False)
    path = serializers.CharField(max_length=255, allow_blank=False, read_only=True)
    active = serializers.BooleanField(required=False, default=True)
    description = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    data_mart_model = serializers.CharField(read_only=True)
    data_mart_url = serializers.SerializerMethodField()
    is_leaf = serializers.SerializerMethodField()
    short_description = serializers.SerializerMethodField()
    parent__slug = serializers.SlugField(max_length=50, min_length=None, allow_null=True,
                                         allow_blank=True, write_only=True, required=False)
    terms_paths = serializers.ListField(
        child=serializers.CharField(),
        write_only=True,
        required=False,
    )
    exclude_terms_paths = serializers.ListField(
        child=serializers.CharField(),
        write_only=True,
        required=False,
    )
    relations_spec = DataMartRelationSpecSerializer(
        many=True,
        write_only=True,
        required=False,
    )

    class Meta:
        fields = '__all__'
        model = DataMartModel
        extra_kwargs = {'url': {'view_name': 'edw:{}-detail'.format(model._meta.model_name)}}
        list_serializer_class = DataMartBulkListSerializer
        validators = [DataMartValidator()]
        need_add_lookup_fields_request_methods = True

    def _scoped_terms_queryset(self):
        qs = TermModel.objects.active()
        return edw_settings.filter_rest_queryset(
            'term_queryset_filter',
            qs,
            request=self.context.get('request'),
            view=self.context.get('view'),
        )

    def _resolve_term_ref(self, raw_ref, field_name, relation_only=False):
        qs = self._scoped_terms_queryset()
        if relation_only:
            qs = qs.filter(attributes=TermModel.attributes.is_relation)
        token = str(raw_ref).strip()
        if not token:
            raise serializers.ValidationError({field_name: _('Empty term reference.')})
        try:
            if token.isdigit():
                term = qs.get(pk=int(token))
            elif '/' in token:
                term = qs.get(path=token)
            else:
                term = qs.get(slug=token)
        except (ObjectDoesNotExist, MultipleObjectsReturned) as exc:
            raise serializers.ValidationError({field_name: str(exc)})
        return term

    def _extract_m2m_and_relations(self, validated_data):
        terms_direct = validated_data.pop('terms', empty)
        excl_direct = validated_data.pop('exclude_terms', empty)
        terms_paths = validated_data.pop('terms_paths', empty)
        excl_paths = validated_data.pop('exclude_terms_paths', empty)
        relations_spec = validated_data.pop('relations_spec', empty)

        final_terms = None
        if terms_direct != empty or terms_paths != empty:
            merged_ids = []
            if terms_direct != empty and terms_direct is not None:
                for t in terms_direct:
                    tid = t.pk if hasattr(t, 'pk') else int(t)
                    if tid not in merged_ids:
                        merged_ids.append(tid)
            if terms_paths != empty and terms_paths is not None:
                for ref in terms_paths:
                    term = self._resolve_term_ref(ref, 'terms_paths')
                    if term.pk not in merged_ids:
                        merged_ids.append(term.pk)
            final_terms = merged_ids

        final_excl = None
        if excl_direct != empty or excl_paths != empty:
            merged_excl = []
            if excl_direct != empty and excl_direct is not None:
                for t in excl_direct:
                    tid = t.pk if hasattr(t, 'pk') else int(t)
                    if tid not in merged_excl:
                        merged_excl.append(tid)
            if excl_paths != empty and excl_paths is not None:
                for ref in excl_paths:
                    term = self._resolve_term_ref(ref, 'exclude_terms_paths')
                    if term.pk not in merged_excl:
                        merged_excl.append(term.pk)
            final_excl = merged_excl

        final_rels = None
        if relations_spec != empty and relations_spec is not None:
            parsed_rels = []
            seen_keys = set()
            subj_qs = edw_settings.filter_rest_queryset(
                'entity_queryset_filter',
                EntityModel.objects.all(),
                request=self.context.get('request'),
                view=self.context.get('view'),
            )
            for item in relations_spec:
                rel_term = self._resolve_term_ref(item['term'], 'relations_spec', relation_only=True)
                direction = item.get('direction') or 'b'
                key = (rel_term.pk, direction)
                if key in seen_keys:
                    raise serializers.ValidationError({
                        'relations_spec': _('Duplicate relation term and direction pair.')
                    })
                seen_keys.add(key)
                subj_ids = sorted({int(pk) for pk in (item.get('subjects') or ())})
                if subj_ids:
                    found_cnt = subj_qs.filter(pk__in=subj_ids).count()
                    if found_cnt != len(subj_ids):
                        raise serializers.ValidationError({
                            'relations_spec': _('One or more relation subject entities do not exist or are not accessible.')
                        })
                parsed_rels.append((rel_term, direction, subj_ids))
            final_rels = parsed_rels

        return final_terms, final_excl, final_rels

    def _apply_m2m_and_relations(self, instance, final_terms, final_excl, final_rels):
        if final_terms is not None:
            instance.terms.set(final_terms)
        if final_excl is not None:
            instance.exclude_terms.set(final_excl)
        if final_rels is not None:
            DataMartRelationModel.objects.filter(data_mart=instance).delete()
            for rel_term, direction, subj_ids in final_rels:
                rel_obj = DataMartRelationModel.objects.create(
                    data_mart=instance,
                    term=rel_term,
                    direction=direction,
                )
                if subj_ids:
                    rel_obj.subjects.set(subj_ids)

    def __prepare_validated_data(self, validated_data):
        parent__slug = validated_data.pop('parent__slug', empty)
        if parent__slug != empty:
            if parent__slug is not None:
                try:
                    parent = DataMartModel.objects.get(slug=parent__slug)
                except (ObjectDoesNotExist, MultipleObjectsReturned) as e:
                    raise serializers.ValidationError({'parent__slug': str(e)})
                else:
                    validated_data['parent_id'] = parent.id
            else:
                validated_data['parent_id'] = None
        return validated_data

    def validate(self, attrs):
        """
        E9/R2: the nested URL data-mart parent is mandatory for writes.

        The body may not re-point a create/update outside the URL scope; the
        URL parent is written as ``parent_id``.
        """
        attrs = super().validate(attrs)
        return apply_nested_scope(self, attrs, validated=True)

    def create(self, validated_data):
        """
        Create a single object.  Bulk POST upsert is admitted only by the list
        serializer's scoped admission hook; this method never looks an object
        up through the global manager.
        """
        validated_data = self.__prepare_validated_data(validated_data)
        final_terms, final_excl, final_rels = self._extract_m2m_and_relations(validated_data)
        instance = DataMartModel.objects.create(**validated_data)
        self._apply_m2m_and_relations(instance, final_terms, final_excl, final_rels)
        return instance

    def update(self, instance, validated_data):
        validated_data = self.__prepare_validated_data(validated_data)
        final_terms, final_excl, final_rels = self._extract_m2m_and_relations(validated_data)
        instance = super().update(instance, validated_data)
        self._apply_m2m_and_relations(instance, final_terms, final_excl, final_rels)
        return instance

    HTML_SNIPPET_CACHE_KEY_PATTERN = 'data_mart:{0}|{1}-{2}-{3}-{4}-{5}'

    def render_html(self, data_mart, postfix):
        """
        Return a HTML snippet containing a rendered summary for this data mart.
        Build a template search path with `postfix` distinction.
        """
        if not self.label:
            msg = "The DataMart Serializer must be configured using a `label` field."
            raise ImproperlyConfigured(msg)
        app_label = data_mart._meta.app_label.lower()
        request = self.context['request']
        cache_key = self.HTML_SNIPPET_CACHE_KEY_PATTERN.format(data_mart.id, app_label, self.label,
                                                               data_mart.data_mart_model,
                                                               postfix, get_language_from_request(request))
        content = cache.get(cache_key)
        if content:
            return mark_safe(content)
        params = [
            (app_label, self.label, data_mart.data_mart_model, postfix),
            (app_label, self.label, 'data_mart', postfix),
            ('edw', self.label, 'data_mart', postfix),
        ]
        try:
            template = select_template(['{0}/data_marts/{1}-{2}-{3}.html'.format(*p) for p in params])
        except TemplateDoesNotExist:
            return SafeText("<!-- no such template: `{0}/data_marts/{1}-{2}-{3}.html` -->".format(*params[0]))
        # when rendering emails, we require an absolute URI, so that media can be accessed from
        # the mail client
        absolute_base_uri = request.build_absolute_uri('/').rstrip('/')
        context = {
            'data_mart': data_mart,
            'ABSOLUTE_BASE_URI': absolute_base_uri
        }
        content = strip_spaces_between_tags(template.render(context, request).strip())
        cache.set(cache_key, content, edw_settings.CACHE_DURATIONS['data_mart_html_snippet'])
        return mark_safe(content)

    def get_data_mart_url(self, instance):
        return instance.get_absolute_url(request=self.context.get('request'), format=self.context.get('format'))

    def get_is_leaf(self, instance):
        return instance.is_leaf_node()

    def get_short_description(self, instance):
        if not instance.description:
            return ''
        return mark_safe(
            Truncator(Truncator(instance.description).words(10, truncate=" ...")).chars(80, truncate="..."))

    @cached_property
    def request_method(self):
        return getattr(getattr(self.context.get('view'), 'request'), 'method', '')


class SerializerRegistryMetaclass(serializers.SerializerMetaclass):
    """
    Keep a global reference onto the class implementing `DataMartSummarySerializerBase`.
    There can be only one class instance, because the data marts summary is the lowest common
    denominator for all data marts of this edw instance. Otherwise we would be unable to mix
    different polymorphic data mart types in the all list views.
    """
    def __new__(cls, clsname, bases, attrs):
        global data_mart_summary_serializer_class
        if data_mart_summary_serializer_class:
            msg = "Class `{}` inheriting from `DataMartSummarySerializerBase` already registred."
            raise ImproperlyConfigured(msg.format(data_mart_summary_serializer_class.__name__))
        new_class = super(cls, SerializerRegistryMetaclass).__new__(cls, clsname, bases, attrs)
        if clsname != 'DataMartSummarySerializerBase':
            data_mart_summary_serializer_class = new_class
        return new_class


data_mart_summary_serializer_class = None


class DataMartDetailSerializerBase(DataMartDynamicMetaMixin,
                                   DynamicFieldsSerializerMixin,
                                   DynamicCreateUpdateValidateSerializerMixin,
                                   DataMartCommonSerializer):
    """
    Serialize all fields of the DataMart model, for the data mart detail view.
    """
    REMOVE_VIEW_COMPONENT_PREFIX = 'remove_view_component__'
    REMOVE_ORDERING_MODE_PREFIX = 'remove_ordering_mode__'

    ordering_modes = serializers.SerializerMethodField()
    view_components = serializers.SerializerMethodField()
    rel = serializers.SerializerMethodField()
    relations_detail = serializers.SerializerMethodField()
    limit = DataMartLimitField()
    max_limit = serializers.SerializerMethodField()
    date_bounds = serializers.SerializerMethodField()

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('label', 'detail')
        super().__init__(*args, **kwargs)

    def get_ordering_modes(self, instance):
        ordering_modes = OrderedDict(
            instance.entities_model.get_ordering_modes(context=self.context)
        )
        if instance.view_class:
            n = len(self.REMOVE_ORDERING_MODE_PREFIX)
            ordering_modes_to_remove = [
                x[n:] for x in instance.view_class.split(' ') if x.startswith(self.REMOVE_ORDERING_MODE_PREFIX)
            ]
            for name in ordering_modes_to_remove:
                try:
                    del ordering_modes[name]
                except KeyError:
                    pass
        return ordering_modes

    def get_view_components(self, instance):
        view_components = OrderedDict(
            instance.entities_model.get_view_components(context=self.context)
        )
        if instance.view_class:
            n = len(self.REMOVE_VIEW_COMPONENT_PREFIX)
            components_to_remove = [
                x[n:] for x in instance.view_class.split(' ') if x.startswith(self.REMOVE_VIEW_COMPONENT_PREFIX)
            ]
            for name in components_to_remove:
                try:
                    del view_components[name]
                except KeyError:
                    pass
        return view_components

    def get_rel(self, instance):
        return ['{}{}'.format(relation.term_id, relation.direction) for relation in instance.relations.all()]

    def get_relations_detail(self, instance):
        out = []
        for relation in instance.relations.select_related('term').prefetch_related('subjects').all():
            out.append({
                'id': relation.id,
                'term_id': relation.term_id,
                'term_slug': relation.term.slug,
                'direction': relation.direction,
                'subjects': [s.pk for s in relation.subjects.all()],
            })
        return out

    def get_max_limit(self, instance):
        return edw_settings.REST_PAGINATION['entity_max_limit']

    def get_date_bounds(self, instance):
        import calendar
        import datetime as _dt
        from django.db.models.functions import TruncMonth

        request = self.context.get('request')
        view = self.context.get('view')
        is_staff = bool(request and getattr(getattr(request, 'user', None), 'is_staff', False))
        cache_key = f'edw:dm:date_bounds:v2:{instance.pk}:{"staff" if is_staff else "pub"}'
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        dm_model = instance.entities_model
        base_qs = self.context.get('initial_queryset')
        if base_qs is None:
            base_qs = EntityModel.objects.active()
            if dm_model != DataMartModel.get_base_entity_model():
                base_qs = base_qs.instance_of(dm_model)
            base_qs = base_qs.semantic_filter(
                instance.active_terms_ids,
                fix_it=True,
                exclude_value=getattr(instance, 'active_exclude_terms_ids', None) or None,
            )
            base_qs = edw_settings.filter_rest_queryset(
                'entity_queryset_filter', base_qs, request=request, view=view
            )

        custom_field = getattr(dm_model, 'EDW_DATE_FILTER_FIELD', None)
        field_name = 'created_at'
        expr = models.F('created_at')
        if custom_field and custom_field != 'created_at':
            try:
                field_obj = dm_model._meta.get_field(custom_field)
            except Exception:
                field_obj = None
            if field_obj is not None:
                field_name = custom_field
                orm_path = (
                    f'{dm_model._meta.model_name}__{custom_field}'
                    if dm_model != base_qs.model and issubclass(dm_model, base_qs.model)
                    else custom_field
                )
                expr = (
                    Coalesce(orm_path, 'created_at')
                    if getattr(field_obj, 'null', False) or orm_path != custom_field
                    else models.F(orm_path)
                )

        try:
            agg = base_qs.order_by().aggregate(
                min_dt=models.Min(expr),
                max_dt=models.Max(expr),
            )
        except Exception:
            agg = {'min_dt': None, 'max_dt': None}

        datetime_date_only_types = (_dt.date, _dt.datetime)

        def _to_local_date(dt_obj):
            if dt_obj is None:
                return None
            if isinstance(dt_obj, datetime_date_only_types):
                if hasattr(dt_obj, 'tzinfo') and dt_obj.tzinfo is not None:
                    dt_obj = timezone.localtime(dt_obj)
                if hasattr(dt_obj, 'date'):
                    return dt_obj.date()
                return dt_obj
            try:
                return _dt.date.fromisoformat(str(dt_obj)[:10])
            except ValueError:
                return None

        min_date = _to_local_date(agg.get('min_dt'))
        max_date = _to_local_date(agg.get('max_dt'))

        years_payload = []
        histogram_payload = []
        granularity = 'month'

        if min_date is not None and max_date is not None:
            try:
                month_rows = list(
                    base_qs.order_by()
                    .annotate(_dm_month=TruncMonth(expr))
                    .values('_dm_month')
                    .annotate(cnt=models.Count('pk', distinct=True))
                    .order_by('_dm_month')
                )
            except Exception:
                month_rows = []

            year_counts = {}
            month_counts = {}
            for row in month_rows:
                m_date = _to_local_date(row.get('_dm_month'))
                cnt = int(row.get('cnt') or 0)
                if m_date is None or cnt <= 0:
                    continue
                year_counts[m_date.year] = year_counts.get(m_date.year, 0) + cnt
                ym_key = (m_date.year, m_date.month)
                month_counts[ym_key] = month_counts.get(ym_key, 0) + cnt

            for yr in sorted(year_counts.keys(), reverse=True):
                years_payload.append({
                    'year': yr,
                    'count': year_counts[yr],
                    'from': f'{yr:04d}-01-01',
                    'to': f'{yr:04d}-12-31',
                })

            total_months = (max_date.year - min_date.year) * 12 + (max_date.month - min_date.month) + 1
            total_years = max_date.year - min_date.year + 1

            if total_months <= 20:
                granularity = 'month'
                cy, cm = min_date.year, min_date.month
                while (cy, cm) <= (max_date.year, max_date.month):
                    last_day = calendar.monthrange(cy, cm)[1]
                    histogram_payload.append({
                        'from': f'{cy:04d}-{cm:02d}-01',
                        'to': f'{cy:04d}-{cm:02d}-{last_day:02d}',
                        'label': f'{cm:02d}.{cy:04d}',
                        'count': month_counts.get((cy, cm), 0),
                    })
                    if cm == 12:
                        cy += 1
                        cm = 1
                    else:
                        cm += 1
            elif total_years <= 6:
                granularity = 'quarter'
                start_q = (min_date.month - 1) // 3 + 1
                end_q = (max_date.month - 1) // 3 + 1
                cy, cq = min_date.year, start_q
                while (cy, cq) <= (max_date.year, end_q):
                    m1 = (cq - 1) * 3 + 1
                    m3 = m1 + 2
                    last_day = calendar.monthrange(cy, m3)[1]
                    q_cnt = sum(month_counts.get((cy, m), 0) for m in (m1, m1 + 1, m3))
                    histogram_payload.append({
                        'from': f'{cy:04d}-{m1:02d}-01',
                        'to': f'{cy:04d}-{m3:02d}-{last_day:02d}',
                        'label': f'Q{cq} {cy:04d}',
                        'count': q_cnt,
                    })
                    if cq == 4:
                        cy += 1
                        cq = 1
                    else:
                        cq += 1
            else:
                granularity = 'year'
                for cy in range(min_date.year, max_date.year + 1):
                    histogram_payload.append({
                        'from': f'{cy:04d}-01-01',
                        'to': f'{cy:04d}-12-31',
                        'label': f'{cy:04d}',
                        'count': year_counts.get(cy, 0),
                    })

        label = str(getattr(dm_model, 'EDW_DATE_FILTER_LABEL', _('Период')))
        payload = {
            'min': min_date.isoformat() if min_date else None,
            'max': max_date.isoformat() if max_date else None,
            'field': field_name,
            'label': label,
            'granularity': granularity,
            'years': years_payload,
            'histogram': histogram_payload,
        }
        cache.set(cache_key, payload, 300)
        return payload


class DataMartDetailSerializer(DataMartDetailSerializerBase):
    media = serializers.SerializerMethodField()

    class Meta(DataMartCommonSerializer.Meta):
        exclude = ('polymorphic_ctype', '_relations', 'lft', 'rght', 'tree_id', 'level',)

    def get_media(self, data_mart):
        return self.render_html(data_mart, 'media')


class DataMartSummarySerializerBase(DataMartCommonSerializer, metaclass=SerializerRegistryMetaclass):
    """
    Serialize a summary of the polymorphic DataMart model.
    """
    data_mart_type = serializers.CharField(read_only=True)

    extra = serializers.SerializerMethodField()

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('label', 'summary')
        super().__init__(*args, **kwargs)

    def get_extra(self, instance):
        return instance.get_summary_extra(self.context)


class DataMartSummarySerializer(DataMartSummarySerializerBase):
    media = serializers.SerializerMethodField()

    class Meta(DataMartCommonSerializer.Meta):
        fields = ('id', 'parent_id', 'name', 'slug', 'data_mart_url', 'data_mart_model', 'is_leaf',
                  'active', 'view_class', 'short_description', 'media', 'extra')

    def get_media(self, data_mart):
        return self.render_html(data_mart, 'media')


class DataMartTreeSerializerBase(DataMartCommonSerializer):
    """
    Serialize a tree summary of the polymorphic DataMart model.
    """
    extra = serializers.SerializerMethodField()

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('label', 'tree')
        super().__init__(*args, **kwargs)

    def get_extra(self, instance):
        return instance.get_tree_extra(self.context)


class _DataMartFilterMixin:
    """
    If `active_only` parameter set `True`, then add filtering by `active` = `True`
    """
    @cached_property
    @get_from_context_or_request('active_only', True)
    def is_active_only(self, value):
        '''
        :return: `active_only` value in context or request, default: True
        '''
        return serializers.BooleanField().to_internal_value(value)

    def active_only_filter(self, data):
        data = edw_settings.filter_rest_queryset(
            'data_mart_queryset_filter',
            data,
            request=self.context.get('request'),
            view=self.context.get('view'),
        )
        if self.is_active_only:
            return data.active()
        else:
            return data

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

    @cached_property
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
        buf = DataMartModel.get_children_buffer()
        old_key = buf.record(key)
        if old_key != buf.empty:
            cache.delete(old_key)

    def prepare_data(self, data):
        if (
            self.cached
            and edw_settings.resolve_rest_callable('data_mart_queryset_filter') is None
            and edw_settings.resolve_rest_callable('data_mart_principal_scope') is None
        ):
            return data.cache(on_cache_set=_DataMartFilterMixin.on_cache_set,
                              timeout=DataMartModel.CHILDREN_CACHE_TIMEOUT)
        else:
            return list(data)

    def to_representation(self, data):
        max_depth = self.max_depth
        next_depth = self.depth + 1
        if max_depth is not None and next_depth > max_depth:
            data_marts = []
        else:
            data_marts = self.prepare_data(self.active_only_filter(data))
            for data_mart in data_marts:
                data_mart._depth = next_depth
        return super().to_representation(data_marts)


class DataMartTreeListField(_DataMartFilterMixin, serializers.ListField):
    """
    DataMartTreeListField
    """
    @cached_property
    def depth(self):
        return self.parent._depth


class _DataMartTreeRootSerializer(_DataMartFilterMixin, serializers.ListSerializer):
    """
    Data Mart Tree Root Serializer
    """
    @cached_property
    def depth(self):
        return 0


class DataMartTreeSerializer(DataMartTreeSerializerBase):
    """
    Data Mart Tree Serializer
    """
    media = serializers.SerializerMethodField()
    children = DataMartTreeListField(child=RecursiveField(), source='get_children', read_only=True)

    class Meta(DataMartTreeSerializerBase.Meta):
        fields = ('id', 'name', 'slug', 'active', 'view_class', 'data_mart_url', 'data_mart_model', 'media',
                  'is_leaf', 'children', 'extra')
        list_serializer_class = _DataMartTreeRootSerializer

    def get_media(self, data_mart):
        return self.render_html(data_mart, 'media')

    def to_representation(self, data):
        """
        Prepare some data for children serialization
        """
        self._depth = data._depth
        return super().to_representation(data)
