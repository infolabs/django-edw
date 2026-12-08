# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers

import rest_framework_filters as filters
try:
    from rest_framework_filters import MethodFilter
except ImportError:
    from .common import MethodFilter

from edw import settings as edw_settings
from edw.models.term import BaseTerm, TermModel
from edw.models.data_mart import DataMartModel
from edw.views.generics import get_object_or_404
from edw.rest.filters.decorators import get_from_underscore_or_data


class TermFilter(filters.FilterSet):
    """
    TermFilter
    """
    #active = filters.BooleanFilter()
    parent_id = MethodFilter(label=_("Parent Id"))
    semantic_rule = filters.ChoiceFilter(name="semantic_rule", choices=BaseTerm.SEMANTIC_RULES + (('', _('Any')), ))
    specification_mode = filters.ChoiceFilter(name="specification_mode",
                                              choices=BaseTerm.SPECIFICATION_MODES + (('', _('Any')), ))
    attribute = MethodFilter(label=_("Attribute"))
    data_mart_pk = MethodFilter()

    class Meta:
        model = TermModel.materialized
        fields = ['active']

    @cached_property
    @get_from_underscore_or_data('data_mart_pk', None)
    def data_mart_id(self, value):
        '''
        :return: `data_mart_id` value parse from `self._data_mart_id` or
            `self.data['data_mart_pk']`, default: None
        '''
        return serializers.CharField().to_internal_value(value)

    @cached_property
    def data_mart(self):
        '''
        :return: active `DataMartModel` instance from `self.data_mart_id`
        '''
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

    def filter_data_mart_pk(self, name, queryset, value):
        self._data_mart_id = value
        if self.data_mart_id is None:
            return queryset
        return queryset.filter(id__in=TermModel.decompress(self.data_mart_term_ids, fix_it=True).keys())

    def filter_parent_id(self, name, queryset, value):
        key = name
        try:
            value = int(value)
        except ValueError:
            if value.lower() in ('none', 'null'):
                value = None
            else:
                key = 'parent__slug'
        return queryset.filter(**{"{}__exact".format(key): value})

    def filter_attribute(self, name, queryset, value):
        mapping = {
            'characteristic': TermModel.attributes.is_characteristic,
            'mark': TermModel.attributes.is_mark,
            'relation': TermModel.attributes.is_relation,
        }
        flag = mapping.get(str(value).strip().lower())
        if flag is None:
            raise serializers.ValidationError({'attribute': _('Invalid term attribute.')})
        return queryset.attribute_filter(flag)




