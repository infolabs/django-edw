

from django_filters import rest_framework as filters

from edw.models.related.data_mart_image import BaseDataMartImage


class DataMartImageFilter(filters.FilterSet):
    """
    DataMartImageFilter
    """
    data_mart = filters.NumberFilter()

    class Meta:
        model = BaseDataMartImage
        fields = ['data_mart']
