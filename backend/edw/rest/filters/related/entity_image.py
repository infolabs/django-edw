

from django_filters import rest_framework as filters

from edw.models.related.entity_image import BaseEntityImage


class EntityImageFilter(filters.FilterSet):
    """
    EntityImageFilter
    """
    entity = filters.NumberFilter()

    class Meta:
        model = BaseEntityImage
        fields = ['entity']
