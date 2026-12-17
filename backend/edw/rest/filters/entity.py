
from collections import OrderedDict
import datetime

from django_filters import rest_framework as filters

from django.apps import apps
from django.conf import settings as django_settings
from django.db.models.expressions import BaseExpression
from django.db.models import F, Q
from django.db.models.query import QuerySet as DjangoQuerySet
from django.template import loader
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers
from rest_framework.filters import OrderingFilter, BaseFilterBackend

from edw import settings as edw_settings
from edw.rest.filters.common import parse_null_boolean, template_render
from edw.rest.filters.filters import BeforeDateRangeFilter
from edw.models.data_mart import DataMartModel
from edw.models.entity import (
    BaseEntity,
    EntityModel
)
from edw.models.rest import (
    DynamicFilterSetMixin,
    DynamicFilterMixin,
    DynamicGroupByMixin
)
from edw.models.term import TermModel
from edw.rest.filters.decorators import get_from_underscore_or_data
from edw.rest.filters.widgets import CSVWidget
from edw.utils.hash_helpers import get_data_mart_cookie_setting
from edw.views.generics import get_object_or_404

from .widgets import parse_query
from .common import MethodFilter, NumberInFilter


class BaseEntityFilter(filters.FilterSet):
    """
    BaseEntityFilter
    """
    terms = MethodFilter(widget=CSVWidget(), label=_("Terms"))
    exclude_terms = MethodFilter(widget=CSVWidget(), label=_("Excluded terms"))
    data_mart_pk = MethodFilter(label=_("Data mart"))

    def __init__(self, data, **kwargs):
        try:
            data['_mutable'] = True
        except AttributeError:
            data = data.copy()
        self._data_mart = data.get('_data_mart', None)
        self.patch_data(data, **kwargs)
        super().__init__(data, **kwargs)

    def patch_data(self, data, **kwargs):
        tree = TermModel.cached_decompress([], fix_it=True)
        data.update({
            '_initial_filter_meta': tree,
            '_terms_filter_meta': tree,
            '_data_mart': None,
            '_terms_ids': []
        })

    @cached_property
    @get_from_underscore_or_data('terms', [], parse_query)
    def term_ids(self, value):
        """
        :return: `term_ids` value parse from `self._term_ids` or `self.data['terms']`, default: []
        """
        return serializers.ListField(child=serializers.IntegerField()).to_internal_value(value)

    @cached_property
    @get_from_underscore_or_data('exclude_terms', [], parse_query)
    def raw_exclude_terms(self, value):
        """
        :return: raw string tokens from `self._exclude_terms` or `self.data['exclude_terms']`, default: []
        """
        return serializers.ListField(child=serializers.CharField()).to_internal_value(value)

    def filter_terms(self, name, queryset, value):
        msg = "Method filter_terms() must be implemented by subclass: `{}`"
        raise NotImplementedError(msg.format(self.__class__.__name__))

    def filter_exclude_terms(self, name, queryset, value):
        msg = "Method filter_exclude_terms() must be implemented by subclass: `{}`"
        raise NotImplementedError(msg.format(self.__class__.__name__))

    @cached_property
    @get_from_underscore_or_data('data_mart_pk', None)
    def data_mart_id(self, value):
        """
        :return: `data_mart_id` value parse from `self._data_mart_id` or
            `self.data['data_mart_pk']`, default: None
        """
        return serializers.CharField().to_internal_value(value)

    @cached_property
    def data_mart(self):
        """
        :return: active `DataMartModel` instance from `self.data_mart_id`
        """
        if self._data_mart is not None:
            return self._data_mart

        value = self.data_mart_id
        if value is not None:
            key = 'pk'
            # it was a string, not an int. Try find object by `slug`
            try:
                value = int(value)
            except ValueError:
                key = 'slug'
            return get_object_or_404(
                edw_settings.filter_rest_queryset(
                    'data_mart_queryset_filter',
                    DataMartModel.objects.active(),
                    request=getattr(self, 'request', None),
                ),
                **{key: value},
            )
        return None

    @cached_property
    def data_mart_term_ids(self):
        return self.data_mart.active_terms_ids if self.data_mart else []

    @cached_property
    def data_mart_exclude_term_ids(self):
        return self.data_mart.active_exclude_terms_ids if self.data_mart else []

    def filter_data_mart_pk(self, name, queryset, value):
        msg = "Method filter_data_mart_pk() must be implemented by subclass: `{}`"
        raise NotImplementedError(msg.format(self.__class__.__name__))

    @cached_property
    @get_from_underscore_or_data('use_cached_decompress', True)
    def use_cached_decompress(self, value):
        """
        :return: `use_cached_decompress` value parse from `self._use_cached_decompress` or
            `self.data['use_cached_decompress']`, default: True
        """
        return serializers.BooleanField().to_internal_value(value)


_COMPARISONS_LABELS = {
    'exact': _('equal'),
    'lt': _('less than'),
    'lte': _('less than or equal'),
    'gt': _('greater than'),
    'gte': _('greater than or equal'),
    'date_range': _('date range'),
    'before_date_range': _('before date range')
}

_FIELDS_LABELS = {
    'created_at': _("Created at"),
    'updated_at': _("Updated at"),
}


def _format_label(*args):
    return '{} ({})'.format(*args)


class EntityFilter(BaseEntityFilter):
    """
    EntityFilter
    """
    id__in = NumberInFilter(field_name='id', label=_("IDs"))
    entity_model = MethodFilter(label=_("Entity model"))
    active = MethodFilter(label=_("Active"))
    subj = MethodFilter(widget=CSVWidget(), label=_("Subjects"))
    rel = MethodFilter(widget=CSVWidget(), label=_("Relations"))
    rel_targets = MethodFilter(widget=CSVWidget(), label=_("Relation targets"))
    # Пример: created_at=2019-10-10T00:00:00Z
    created_at = filters.IsoDateTimeFilter(field_name='created_at', lookup_expr='exact', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['exact']))
    # Пример: created_at__date_range=today
    # 'today' - сегодня, 'week' - последние 7 дней, 'month' - это месяц, 'year' - этот год, 'yesterday' - вчера
    created_at__date_range = filters.DateRangeFilter(field_name='created_at', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['date_range']))
    # Пример: created_at__before_date_range=last_week
    created_at__before_date_range = BeforeDateRangeFilter(field_name='created_at', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['before_date_range']))
    created_at__lt = filters.IsoDateTimeFilter(field_name='created_at', lookup_expr='lt', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['lt']))
    created_at__lte = filters.IsoDateTimeFilter(field_name='created_at', lookup_expr='lte', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['lte']))
    created_at__gt = filters.IsoDateTimeFilter(field_name='created_at', lookup_expr='gt', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['gt']))
    created_at__gte = filters.IsoDateTimeFilter(field_name='created_at', lookup_expr='gte', label=_format_label(
        _FIELDS_LABELS['created_at'], _COMPARISONS_LABELS['gte']))
    updated_at = filters.IsoDateTimeFilter(field_name='updated_at', lookup_expr='exact', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['exact']))
    updated_at__date_range = filters.DateRangeFilter(field_name='updated_at', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['date_range']))
    updated_at__before_date_range = BeforeDateRangeFilter(field_name='updated_at', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['before_date_range']))
    updated_at__lt = filters.IsoDateTimeFilter(field_name='updated_at', lookup_expr='lt', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['lt']))
    updated_at__lte = filters.IsoDateTimeFilter(field_name='updated_at', lookup_expr='lte', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['lte']))
    updated_at__gt = filters.IsoDateTimeFilter(field_name='updated_at', lookup_expr='gt', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['gt']))
    updated_at__gte = filters.IsoDateTimeFilter(field_name='updated_at', lookup_expr='gte', label=_format_label(
        _FIELDS_LABELS['updated_at'], _COMPARISONS_LABELS['gte']))
    date_from = MethodFilter(label=_("Date from"))
    date_to = MethodFilter(label=_("Date to"))

    class Meta:
        model = BaseEntity
        fields = {}

    def patch_data(self, data, **kwargs):
        data.update({
            '_initial_queryset': kwargs['queryset'],
            '_subj_ids': []
        })
        super().patch_data(data, **kwargs)

    @cached_property
    @get_from_underscore_or_data('active', None)
    def is_active(self, value):
        """
        TRUE - 't', 'T', 'true', 'True', 'TRUE', '1', 1, True
        FALSE - 'f', 'F', 'false', 'False', 'FALSE', '0', 0, 0.0, False
        NULL - 'n', 'N', 'null', 'Null', 'NULL', '', None
        :return: `is_active` value parse from `self._active` or
            `self.data['active']`, default: None
        """
        return parse_null_boolean(value)

    def filter_active(self, name, queryset, value):
        self._is_active = value
        if self.is_active is None:
            return queryset
        if self.is_active:
            self.data['_initial_queryset'] = self.data['_initial_queryset'].active()
            queryset = queryset.active()
        else:
            self.data['_initial_queryset'] = self.data['_initial_queryset'].unactive()
            queryset = queryset.unactive()
        return queryset

    @staticmethod
    def _parse_iso_date_bound(value, param_name, is_end=False):
        if value in (None, ''):
            return None
        token = str(value).strip()[:10]
        try:
            parsed_date = datetime.date.fromisoformat(token)
        except ValueError:
            raise serializers.ValidationError({param_name: _('Enter a valid date (YYYY-MM-DD).')})
        dt_val = datetime.datetime.combine(
            parsed_date,
            datetime.time.max if is_end else datetime.time.min,
        )
        if getattr(django_settings, 'USE_TZ', False):
            dt_val = timezone.make_aware(dt_val, timezone.get_current_timezone())
        return dt_val

    def _apply_date_bound(self, queryset, dt_val, lookup):
        if dt_val is None:
            return queryset
        dm = getattr(self, 'data_mart', None)
        target_model = dm.entities_model if dm is not None else queryset.model
        custom_field = getattr(target_model, 'EDW_DATE_FILTER_FIELD', None)
        if custom_field and custom_field != 'created_at':
            try:
                field_obj = target_model._meta.get_field(custom_field)
            except Exception:
                field_obj = None
            if field_obj is not None:
                orm_path = (
                    f'{target_model._meta.model_name}__{custom_field}'
                    if target_model != queryset.model and issubclass(target_model, queryset.model)
                    else custom_field
                )
                if getattr(field_obj, 'null', False) or orm_path != custom_field:
                    return queryset.filter(
                        Q(**{f'{orm_path}__isnull': False, f'{orm_path}__{lookup}': dt_val})
                        | Q(**{f'{orm_path}__isnull': True, f'created_at__{lookup}': dt_val})
                    )
                return queryset.filter(**{f'{orm_path}__{lookup}': dt_val})
        return queryset.filter(**{f'created_at__{lookup}': dt_val})

    def filter_date_from(self, name, queryset, value):
        dt_val = self._parse_iso_date_bound(value, 'date_from', is_end=False)
        return self._apply_date_bound(queryset, dt_val, 'gte')

    def filter_date_to(self, name, queryset, value):
        dt_val = self._parse_iso_date_bound(value, 'date_to', is_end=True)
        return self._apply_date_bound(queryset, dt_val, 'lte')

    @cached_property
    @get_from_underscore_or_data('entity_model', None)
    def entity_model_name(self, value):
        return serializers.CharField().to_internal_value(value)

    def filter_entity_model(self, name, queryset, value):
        self._entity_model_name = value
        if not self.entity_model_name:
            return queryset
        raw_name = str(self.entity_model_name).strip()
        allowed = edw_settings.get_rest_setting('allowed_entity_models')
        if '.' in raw_name or (allowed is not None and raw_name.lower() not in {str(m).lower() for m in allowed}):
            raise serializers.ValidationError({'entity_model': _('Invalid entity model.')})
        try:
            model_class = apps.get_model(EntityModel._meta.app_label, raw_name)
        except (LookupError, ValueError):
            raise serializers.ValidationError({'entity_model': _('Invalid entity model.')})
        if not issubclass(model_class, BaseEntity):
            raise serializers.ValidationError({'entity_model': _('Invalid entity model.')})
        if model_class != DataMartModel.get_base_entity_model():
            self.data['_initial_queryset'] = self.data['_initial_queryset'].instance_of(model_class)
            queryset = queryset.instance_of(model_class)
        return queryset

    @cached_property
    def data_mart_relations(self):
        return list(self.data_mart.relations.all()) if self.data_mart else []

    @cached_property
    def is_data_mart_has_relations(self):
        return any(self.data_mart_relations)

    @cached_property
    def data_mart_relations_subjects(self):
        return DataMartModel.get_relations_subjects(self.data_mart_relations)

    @cached_property
    def is_data_mart_relations_has_subjects(self):
        return any(self.data_mart_relations_subjects.values())

    @cached_property
    def data_mart_rel_ids(self):
        return DataMartModel.separate_relations(self.data_mart_relations)

    def filter_data_mart_pk(self, name, queryset, value):
        self._data_mart_id = value
        if self.data_mart_id is None:
            return queryset
        self.data['_data_mart'] = self.data_mart

        if self.is_data_mart_has_relations and 'rel' not in self.data:
            # patch rel_ids
            self.rel_ids = self.data_mart_rel_ids
            queryset = self.filter_rel(name, queryset, None)

        initial_queryset = self.data['_initial_queryset']

        # optimization, add filtration by `polymorphic_ctype_id`
        dm_entities_model = self.data_mart.entities_model
        if dm_entities_model != DataMartModel.get_base_entity_model():
            initial_queryset = initial_queryset.instance_of(dm_entities_model)
            queryset = queryset.instance_of(dm_entities_model)

        self.data['_initial_queryset'] = initial_queryset = initial_queryset.semantic_filter(
            self.data_mart_term_ids,
            use_cached_decompress=self.use_cached_decompress,
            fix_it=True,
            exclude_value=self.data_mart_exclude_term_ids or None,
        )

        self.data['_initial_filter_meta'] = initial_queryset.semantic_filter_meta
        if 'terms' in self.data or 'exclude_terms' in self.data:
            return queryset

        queryset = queryset.semantic_filter(
            self.data_mart_term_ids,
            use_cached_decompress=self.use_cached_decompress,
            fix_it=True,
            exclude_value=self.data_mart_exclude_term_ids or None,
        )

        self.data['_terms_filter_meta'] = queryset.semantic_filter_meta
        return queryset

    def _resolve_exclude_term_ids(self):
        """
        Resolve `exclude_terms` tokens (integer IDs or authorized term paths/slugs).
        Returns `(resolved_ids, failed_closed)`.
        """
        from edw.rest.analytics import authorized_active_terms, resolve_authorized_term

        tokens = self.raw_exclude_terms
        if not tokens:
            return [], False
        auth_terms = None
        resolved = []
        for raw_item in tokens:
            raw_str = str(raw_item).strip()
            if not raw_str:
                continue
            cleaned = raw_str[1:].strip() if raw_str[:1] in ('-', '!') else raw_str
            if not cleaned:
                raise serializers.ValidationError({'exclude_terms': _('Invalid term reference.')})
            if cleaned.lstrip('-').isascii() and cleaned.lstrip('-').isdigit():
                pk = int(cleaned)
                if pk <= 0:
                    return [], True
                resolved.append(pk)
            else:
                if auth_terms is None:
                    auth_terms = authorized_active_terms(request=getattr(self, 'request', None))
                term = resolve_authorized_term(cleaned, auth_terms, 'exclude_terms')
                resolved.append(term.pk)
        return resolved, False

    def _apply_terms_and_exclusions(self, queryset):
        if getattr(self, '_terms_and_exclusions_applied', False):
            return queryset
        self._terms_and_exclusions_applied = True

        selected_signed = list(self.term_ids)
        explicit_excl, failed_closed = self._resolve_exclude_term_ids()
        if failed_closed or any(pk == 0 for pk in selected_signed):
            return queryset.none()

        if not selected_signed and not explicit_excl:
            if self.data_mart_id is not None:
                queryset = queryset.semantic_filter(
                    self.data_mart_term_ids,
                    use_cached_decompress=self.use_cached_decompress,
                    fix_it=True,
                    exclude_value=self.data_mart_exclude_term_ids or None,
                )
                self.data['_terms_filter_meta'] = queryset.semantic_filter_meta
            return queryset

        if edw_settings.resolve_rest_callable('term_queryset_filter') is not None:
            candidate_ids = {abs(pk) for pk in selected_signed} | {abs(pk) for pk in explicit_excl}
            if candidate_ids:
                scoped_ids = set(
                    edw_settings.filter_rest_queryset(
                        'term_queryset_filter',
                        TermModel.objects.filter(pk__in=candidate_ids),
                        request=getattr(self, 'request', None),
                    ).values_list('pk', flat=True)
                )
                if not candidate_ids.issubset(scoped_ids):
                    return queryset.none()

        combined_user_signed = list(selected_signed)
        seen_neg = {-pk for pk in combined_user_signed if pk < 0}
        for pk in explicit_excl:
            if pk not in seen_neg:
                combined_user_signed.append(-pk)
                seen_neg.add(pk)
        self.data['_terms_ids'] = combined_user_signed

        filter_input = list(combined_user_signed)
        filter_input.extend(self.data_mart_term_ids)

        queryset = queryset.semantic_filter(
            filter_input,
            use_cached_decompress=self.use_cached_decompress,
            fix_it=False,
            trim_ids=self.data_mart_term_ids if self.data_mart_term_ids else None,
            exclude_value=self.data_mart_exclude_term_ids or None,
        )
        self.data['_terms_filter_meta'] = queryset.semantic_filter_meta
        return queryset

    def filter_terms(self, name, queryset, value):
        self._term_ids = value
        return self._apply_terms_and_exclusions(queryset)

    def filter_exclude_terms(self, name, queryset, value):
        self._raw_exclude_terms = value
        return self._apply_terms_and_exclusions(queryset)

    @cached_property
    @get_from_underscore_or_data('subj', [], parse_query)
    def subj_ids(self, value):
        """
        :return: `subj_ids` value parse from `self._subj_ids` or `self.data['subj']`, default: []
        """
        return serializers.ListField(child=serializers.IntegerField()).to_internal_value(value)

    @cached_property
    def rel_subj(self):
        """
        :return: `subj` value parse from `self.subj_ids` or dict of {relation: subject_ids...}
        """
        if self.is_data_mart_relations_has_subjects:
            if self.subj_ids:
                cleaned_relations_subjects = {}
                for rel_id, subj_ids in self.data_mart_relations_subjects.items():
                    if subj_ids:
                        cleaned_subj_ids = list(set(self.subj_ids) & set(subj_ids))
                        if not cleaned_subj_ids:
                            cleaned_subj_ids = subj_ids
                        cleaned_relations_subjects[rel_id] = cleaned_subj_ids
                    else:
                        cleaned_relations_subjects[rel_id] = self.subj_ids
                return cleaned_relations_subjects
            else:
                return self.data_mart_relations_subjects
        return self.subj_ids

    def filter_subj(self, name, queryset, value):
        self._subj_ids = value
        if not self.rel_subj:
            return queryset

        self.data['_subj_ids'] = self.subj_ids
        if self.rel_ids is None:
            self.data['_initial_queryset'] = self.data['_initial_queryset'].subj(self.subj_ids)
            return queryset.subj(self.subj_ids)
        else:
            self.data['_initial_queryset'] = self.data['_initial_queryset'].subj_and_rel(self.rel_subj, *self.rel_ids)
            return queryset.subj_and_rel(self.rel_subj, *self.rel_ids)

    @staticmethod
    def separate_rel_by_key(rel, key):
        i = rel.find(key)
        return int(rel[:i] + rel[i + 1:]) if i != -1 else None

    @cached_property
    @get_from_underscore_or_data('rel', None, parse_query)
    def rel_ids(self, value):
        """
        `value` - raw relations list
        raw relation item: `id` + `direction`
        direction:
            "b", "" - bidirectional
            "f" - forward
            "r" - reverse
        :return: `relations` ([forward...], [reverse...])
        value parse from `self._rel_ids` or `self.data['rel']`, default: None
        """
        raw_rel = serializers.ListField(child=serializers.RegexField(r'^\d+[bfr]?$')).to_internal_value(value)
        rel_b_ids, rel_f_ids, rel_r_ids = [], [], []
        for x in raw_rel:
            rel_id = EntityFilter.separate_rel_by_key(x, 'b')
            if rel_id is None:
                rel_id = EntityFilter.separate_rel_by_key(x, 'f')
                if rel_id is None:
                    rel_id = EntityFilter.separate_rel_by_key(x, 'r')
                    if rel_id is None:
                        rel_b_ids.append(int(x))
                    else:
                        rel_r_ids.append(rel_id)
                else:
                    rel_f_ids.append(rel_id)
            else:
                rel_b_ids.append(rel_id)

        if rel_b_ids:
            rel_f_ids.extend(rel_b_ids)
            rel_r_ids.extend(rel_b_ids)

        # Sanitize relations
        if self.is_data_mart_has_relations:
            rel_f_ids = list(set(rel_f_ids) & set(self.data_mart_rel_ids[0]))
            rel_r_ids = list(set(rel_r_ids) & set(self.data_mart_rel_ids[1]))
            if not any((rel_f_ids, rel_r_ids)):
                return self.data_mart_rel_ids

        return rel_f_ids, rel_r_ids

    def filter_rel(self, name, queryset, value):
        self._rel_ids = value
        if self.rel_ids is None or 'subj' in self.data:
            return queryset

        if self.is_data_mart_relations_has_subjects:
            # patch rel_subj
            self.rel_subj = self.data_mart_relations_subjects
            return self.filter_subj(name, queryset, [])
        else:
            self.data['_initial_queryset'] = self.data['_initial_queryset'].rel(*self.rel_ids)
            return queryset.rel(*self.rel_ids)

    def filter_rel_targets(self, name, queryset, value):
        """
        Filter entities by forward ``EntityRelation(term=rel_term, to_entity=target_id)`` pairs.
        Tokens: ``<rel_term_id_or_slug>:<target_entity_id>`` (prefix ``!`` or ``-`` for NOT).
        Multiple targets under the same relation combine by OR; distinct relations combine by AND.
        """
        from django.db.models import Exists, OuterRef
        from edw.models.related import EntityRelationModel
        from edw.rest.analytics import authorized_active_terms, resolve_authorized_term

        raw_items = value if isinstance(value, (list, tuple)) else parse_query(value)
        if not raw_items:
            return queryset

        auth_terms = authorized_active_terms(request=getattr(self, 'request', None))
        allowed_entities_qs = edw_settings.filter_rest_queryset(
            'entity_queryset_filter',
            EntityModel.objects.using(queryset.db).active(),
            request=getattr(self, 'request', None),
        )
        pos_by_rel = {}
        neg_by_rel = {}
        all_target_ids = set()

        for raw_tok in raw_items:
            tok = str(raw_tok or '').strip()
            if not tok:
                continue
            neg = False
            if tok[0] in ('!', '-'):
                neg = True
                tok = tok[1:].strip()
            sep = ':' if ':' in tok else ('/' if '/' in tok else None)
            if sep is None:
                raise serializers.ValidationError({'rel_targets': _("Expected '<relation>:<entity_id>' format.")})
            rel_ref, ent_ref = tok.rsplit(sep, 1)
            rel_ref = rel_ref.strip()
            ent_ref = ent_ref.strip()
            if not rel_ref or not ent_ref.isascii() or not ent_ref.isdigit():
                raise serializers.ValidationError({'rel_targets': _("Expected positive integer target entity id.")})
            target_id = int(ent_ref)
            if target_id <= 0:
                raise serializers.ValidationError({'rel_targets': _("Expected positive integer target entity id.")})
            rel_term = resolve_authorized_term(rel_ref, auth_terms, 'rel_targets')
            if not (rel_term.attributes and rel_term.attributes.is_relation):
                raise serializers.ValidationError({
                    'rel_targets': _("Term '%(ref)s' is not an EntityRelation term.") % {'ref': rel_ref}
                })
            all_target_ids.add(target_id)
            bucket = neg_by_rel if neg else pos_by_rel
            bucket.setdefault(rel_term.pk, set()).add(target_id)

        if not pos_by_rel and not neg_by_rel:
            return queryset

        authorized_targets = set(
            allowed_entities_qs.filter(pk__in=all_target_ids).values_list('pk', flat=True)
        )
        rel_cls = EntityRelationModel.materialized
        for rel_tid, t_ids in sorted(pos_by_rel.items()):
            valid_ids = sorted(t_ids & authorized_targets)
            if not valid_ids:
                self.data['_initial_queryset'] = self.data['_initial_queryset'].none()
                return queryset.none()
            sub_q = rel_cls.objects.using(queryset.db).filter(
                from_entity=OuterRef('pk'),
                term_id=rel_tid,
                to_entity_id__in=valid_ids,
            )
            cond = Exists(sub_q)
            self.data['_initial_queryset'] = self.data['_initial_queryset'].filter(cond)
            queryset = queryset.filter(cond)

        for rel_tid, t_ids in sorted(neg_by_rel.items()):
            valid_ids = sorted(t_ids & authorized_targets)
            if not valid_ids:
                continue
            sub_q = rel_cls.objects.using(queryset.db).filter(
                from_entity=OuterRef('pk'),
                term_id=rel_tid,
                to_entity_id__in=valid_ids,
            )
            cond = ~Exists(sub_q)
            self.data['_initial_queryset'] = self.data['_initial_queryset'].filter(cond)
            queryset = queryset.filter(cond)

        return queryset


class EntityMetaFilter(BaseFilterBackend):

    alike_param = 'alike'

    template = 'edw/entities/filters/meta.html'

    def get_alike_param(self, request, view):
        param = request.query_params.get(self.alike_param, None)
        if param is not None:
            if view.action in ('list', 'pivot', 'facet_counts'):
                return serializers.IntegerField().to_internal_value(param)
            elif view.action == 'retrieve':
                return True if serializers.BooleanField().to_internal_value(param) else None
        return None

    def filter_queryset(self, request, queryset, view):
        alike = self.get_alike_param(request, view)
        data_mart = request.GET['_data_mart']
        annotation_meta, aggregation_meta = None, None

        # annotation
        if view.action == 'list' or alike is not None:

            if alike is True:
                # Perform the lookup filtering.
                lookup_url_kwarg = view.lookup_url_kwarg or view.lookup_field
                assert lookup_url_kwarg in view.kwargs, (
                    'Expected view %s to be called with a URL keyword argument '
                    'named "%s". Fix your URL conf, or set the `.lookup_field` '
                    'attribute on the view correctly.' %
                    (view.__class__.__name__, lookup_url_kwarg)
                )
                filter_kwargs = {view.lookup_field: view.kwargs[lookup_url_kwarg]}
                obj = get_object_or_404(queryset, **filter_kwargs)
                model_class = obj.__class__
            else:
                model_class = data_mart.entities_model if data_mart is not None else queryset.model

            annotation = model_class.get_summary_annotation(request)
            if isinstance(annotation, dict):
                annotation_meta, annotate_kwargs = {}, {}
                for key, value in annotation.items():
                    if isinstance(value, (tuple, list)):
                        annotate = value[0]
                        if isinstance(annotate, BaseExpression):
                            annotate_kwargs[key] = annotate
                        n = len(value)
                        if n > 1:
                            field = value[1]
                            if isinstance(field, str):
                                field = import_string(field)()
                            name = value[2] if n > 2 else None
                            annotation_meta[key] = (annotate, field, name)
                    else:
                        assert isinstance(value, BaseExpression), (
            "value getting from dictionary key '%s' should be instance of a class or of a subclass `BaseExpression`"
                                % key
                        )
                        annotate_kwargs[key] = value
                if annotate_kwargs:
                    queryset = queryset.annotate(**annotate_kwargs)

        else:
            model_class = data_mart.entities_model if data_mart is not None else queryset.model

            if view.action in ("bulk_update", "partial_bulk_update"):
                if data_mart is not None:
                    model_class = data_mart.entities_model
                else:
                    # в случаи списка пытаемся определить модель по полю 'entity_model' первого элемента
                    if isinstance(request.data, list):
                        entity_model = request.data[0].get('entity_model', None) if len(request.data) else None
                    else:
                        entity_model = request.data.get('entity_model', None)
                    # пытаемся определить модель по параметру 'entity_model' словаря GET
                    if entity_model is None:
                        entity_model = request.GET.get('entity_model', None)
                    if entity_model is not None:
                        try:
                            model_class = apps.get_model(EntityModel._meta.app_label, str(entity_model))
                        except LookupError:
                            pass
                # modify queryset for `bulk_update` and `partial_bulk_update`
                queryset = model_class.objects.filter(id__in=queryset.values_list('id', flat=True))

        # aggregation
        if view.action == 'list':
            aggregation = model_class.get_summary_aggregation(request)
            if isinstance(aggregation, dict):
                aggregation_meta = OrderedDict()
                for key, value in aggregation.items():
                    assert isinstance(value, (tuple, list)), (
                        "type of value getting from dictionary key '%s' should be `tuple` or `list`"
                        % key
                    )
                    aggregate = value[0]
                    n = len(value)
                    if n > 1:
                        field = value[1]
                        if isinstance(field, str):
                            field = import_string(field)()
                        name = value[2] if n > 2 else None
                    else:
                        field, name = None, None
                    aggregation_meta[key] = (aggregate, field, name)

        request.GET.update({
            '_annotation_meta': annotation_meta,
            '_aggregation_meta': aggregation_meta,
            '_filter_queryset': queryset,
            '_alike': alike,
            '_alike_param': self.alike_param,
            '_entity_model': model_class
        })

        # select view component
        raw_view_component = request.GET.get('view_component', None)
        if raw_view_component is None:
            raw_view_component = get_data_mart_cookie_setting(request, "view_component")
        if raw_view_component is None:
            view_component = data_mart.view_component if data_mart is not None else None
        else:
            view_component = serializers.CharField().to_internal_value(raw_view_component)
        request.GET['_view_component'] = view_component
        return queryset

    def to_html(self, request, queryset, view):
        data_mart = request.GET.get('_data_mart', None)

        # annotation & aggregation
        annotation_meta, aggregation_meta = [], []
        if view.action == 'list':
            model_class = data_mart.entities_model if data_mart is not None else queryset.model

            annotation = model_class.get_summary_annotation(request)
            if isinstance(annotation, dict):
                annotation_meta = list(annotation.keys())

            aggregation = model_class.get_summary_aggregation(request)
            if isinstance(aggregation, dict):
                aggregation_meta = [key for key, value in aggregation.items() if isinstance(value[0], BaseExpression)]

        context = {
            'annotation_meta': annotation_meta,
            'aggregation_meta': aggregation_meta
        }
        template = loader.get_template(self.template)
        return template_render(template, context)


class EntityDynamicFilterSet(DynamicFilterSetMixin, filters.FilterSet):

    class Meta:
        model = BaseEntity
        fields = {}


class EntityDynamicFilter(DynamicFilterMixin, BaseFilterBackend):

    dynamic_filter_set_class = EntityDynamicFilterSet

    template = 'edw/entities/filters/dynamic.html'

    def to_html(self, request, queryset, view):
        dynamic_filter_set = self.dynamic_filter_set_class(request.GET, queryset)
        rest_meta = getattr(dynamic_filter_set, '_rest_meta', None)
        if view.action == 'list' and rest_meta is not None and rest_meta.filters:
            for filter_name in rest_meta.filters.keys():
                dynamic_filter_set.data.setdefault(filter_name, '')
            context = {
                'form': dynamic_filter_set.form
            }
            template = loader.get_template(self.template)
            return template_render(template, context)
        return ''


class EntityGroupByFilter(DynamicGroupByMixin, BaseFilterBackend):

    template = 'edw/entities/filters/group_by.html'

    def _get_group_by(self, request, queryset, view):
        self.initialize(request, queryset, view)
        return self.get_group_by()

    def filter_queryset(self, request, queryset, view):
        group_by = []
        active_mode = None
        options = []
        total_entities_count = None

        if view.action in ('list', 'pivot', 'facet_counts'):
            self.initialize(request, queryset, view)
            options = self.get_group_by_options()
            active_mode = self.get_active_group_by_mode()
            query_params = getattr(request, 'query_params', request.GET)
            explicit_analytics_group = (
                view.action == 'list'
                or bool(str(query_params.get('group_by') or '').strip())
                or request.GET.get('_alike') is not None
            )
            group_by = self.get_group_by() if explicit_analytics_group else []
            if group_by:
                queryset = self.apply_group_by_preparation(queryset, active_mode)
                request.GET['_filter_queryset'] = queryset
                alike_id = request.GET.get('_alike', None)
                if alike_id is not None:
                    queryset = queryset.alike(alike_id, *group_by)
                    request.GET['_filter_queryset'] = queryset
                    total_entities_count = int(queryset.order_by().values('pk').distinct().count())
                    group_by = []
                else:
                    total_entities_count = int(queryset.order_by().values('pk').distinct().count())
                    queryset_with_counts = queryset.group_by(*group_by)
                    if isinstance(queryset_with_counts, DjangoQuerySet):
                        if options:
                            queryset = queryset_with_counts
                        else:
                            count_value = queryset_with_counts.count()
                            if count_value > 1:
                                queryset = queryset_with_counts
                            else:
                                group_by = []
                    else:
                        # В случае списка (например, при EmptyResultSet) просто сбрасываем group_by
                        group_by = []
            elif options and view.action == 'list':
                total_entities_count = int(queryset.order_by().values('pk').distinct().count())
        elif view.action == 'retrieve':
            self.initialize(request, queryset, view)
            options = self.get_group_by_options()
            active_mode = self.get_active_group_by_mode()
            group_by = self.get_group_by()
            if group_by:
                prepared_filter_qs = request.GET.get('_filter_queryset')
                if prepared_filter_qs is not None:
                    request.GET['_filter_queryset'] = self.apply_group_by_preparation(prepared_filter_qs, active_mode)

        request.GET['_group_by'] = group_by
        request.GET['_group_by_mode'] = active_mode
        request.GET['_group_by_options'] = options
        request.GET['_total_entities_count'] = total_entities_count
        return queryset

    def to_html(self, request, queryset, view):
        if view.action == 'list':
            group_by = self._get_group_by(request, queryset, view)
            if group_by:
                alike_id = request.GET.get('_alike')
                alike_param = request.GET.get('_alike_param')
                context = {
                    'alike': alike_id if alike_id is not None else '',
                    'group_by': group_by,
                    'alike_param': alike_param
                }
                template = loader.get_template(self.template)
                return template_render(template, context)
        return ''


class EntityOrderingFilter(OrderingFilter):

    def __init__(self):
        self._extra_ordering = None

    def get_ordering(self, request, queryset, view):
        ordering = get_data_mart_cookie_setting(request, "ordering")
        if ordering is not None:
            # %2C is an ASCII keycode in hexadecimal for a comma
            ordering = ordering.split("%2C")
        data_mart = request.GET['_data_mart']
        if data_mart is not None:
            self._extra_ordering = data_mart.entities_model.get_ordering_modes(context={'request': request})
            if ordering is None:
                ordering = data_mart.ordering.split(',')
        if ordering is not None:
            setattr(view, 'ordering', ordering)
        result = super().get_ordering(request, queryset, view)
        request.GET['_ordering'] = result
        return result

    def get_valid_fields(self, queryset, view, *arg, **kwargs):
        result = super().get_valid_fields(queryset, view, *arg, **kwargs)
        extra_ordering = self._extra_ordering
        if extra_ordering is not None:
            fields = dict(result)
            valid_fields = []
            for item in extra_ordering:
                valid_fields.extend([(x.lstrip('-'), item[1]) for x in item[0].split(',')])
            fields.update(dict(valid_fields))
            result = list(fields.items())
        model_class = getattr(view, 'model_class', None) or queryset.model
        rest_meta = getattr(model_class, '_rest_meta', None)
        if rest_meta is not None:
            request = kwargs.get('context', {}).get('request') or getattr(view, 'request', None)
            allowed = None
            getter = getattr(rest_meta, 'get_ordering_fields', None)
            if callable(getter):
                allowed = set(getter(request))
            elif getattr(rest_meta, 'ordering_fields', None) is not None:
                allowed = set(rest_meta.ordering_fields)
            excluded = set(getattr(rest_meta, 'exclude', ()) or ())
            result = [
                (name, label) for name, label in result
                if name not in excluded and (allowed is None or name in allowed)
            ]
        else:
            request = kwargs.get('context', {}).get('request') or getattr(view, 'request', None)
        if request is not None and request.GET.get('_group_by'):
            if not any(name == 'group_size' for name, _ in result):
                result.append(('group_size', _('Group size')))
        return result

    def _translate_child_ordering_field(self, field_name, request, queryset):
        base_fields = {f.name for f in queryset.model._meta.get_fields()}
        annotations = set(getattr(queryset.query, "annotations", {}).keys())
        if "__" in field_name or field_name in base_fields or field_name in annotations:
            return field_name
        data_mart = request.GET.get("_data_mart") if hasattr(request, "GET") else None
        dm_model = getattr(data_mart, "entities_model", None) if data_mart is not None else None
        if dm_model is not None and dm_model != queryset.model and issubclass(dm_model, queryset.model):
            child_fields = {f.name for f in dm_model._meta.get_fields()}
            if field_name in child_fields:
                return f"{dm_model._meta.model_name}__{field_name}"
        return field_name

    def filter_queryset(self, request, queryset, view):
        if view.action in ("bulk_update", "partial_bulk_update"):
            return queryset
        ordering = self.get_ordering(request, queryset, view)
        if not ordering:
            return queryset
        f_ordering = []
        for o in ordering:
            if not o:
                continue
            desc = o[0] == '-'
            raw_field = o[1:] if desc else o
            target = self._translate_child_ordering_field(raw_field, request, queryset)
            if desc:
                f_ordering.append(F(target).desc(nulls_last=True))
            else:
                f_ordering.append(F(target).asc(nulls_last=True))
        return queryset.order_by(*f_ordering)
