

from django_filters import rest_framework as filters

from edw.models.related.entity_file import BaseEntityFile


class EntityFileFilter(filters.FilterSet):
    """
    EntityImageFilter
    """
    entity = filters.NumberFilter()

    class Meta:
        model = BaseEntityFile
        fields = ['entity']
