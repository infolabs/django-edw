


from django.utils.translation import gettext_lazy as _

from django_filters import rest_framework as filters

from edw.models.data_mart import DataMartModel

from .common import MethodFilter, NumberInFilter


class DataMartFilter(filters.FilterSet):
    """
    DataMartFilter
    """
    parent_id = MethodFilter(label=_("Parent Id"))
    id__in = NumberInFilter(field_name='id', label=_("IDs"))
    slug = filters.CharFilter(lookup_expr='iexact', label=_("Slug"))
    slug__icontains = filters.CharFilter(field_name='slug', lookup_expr='icontains', label=_("Slug (icontains)"))
    path = filters.CharFilter(lookup_expr='iexact', label=_("Path"))
    path__icontains = filters.CharFilter(field_name='path', lookup_expr='icontains', label=_("Path (icontains)"))

    class Meta:
        #model = BaseDataMart
        model = DataMartModel.materialized
        fields = ['active']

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
