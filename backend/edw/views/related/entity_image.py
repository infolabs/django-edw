from django.conf import settings
from rest_framework import viewsets

from edw.models.related.entity_image import EntityImageModel
from edw.rest.filters.backends import EDWFilterBackend
from edw.rest.filters.related.entity_image import EntityImageFilter as DefaultEntityImageFilter
from edw.rest.serializers.related.entity_image import EntityImageSerializer
from edw.views.related.attachment_mixin import BaseEntityAttachmentViewSetMixin


entity_image_filter_class = getattr(settings, 'ENTITY_IMAGE_FILTER_CLASS', None)
if entity_image_filter_class:
    from django.utils.module_loading import import_string
    EntityImageFilter = import_string(entity_image_filter_class)
else:
    EntityImageFilter = DefaultEntityImageFilter


class EntityImageViewSet(BaseEntityAttachmentViewSetMixin, viewsets.ModelViewSet):
    rest_resource_name = 'entity_image'
    attachment_field_name = 'image'

    queryset = EntityImageModel.objects.all()
    serializer_class = EntityImageSerializer
    filterset_class = EntityImageFilter
    filter_backends = (EDWFilterBackend,)
