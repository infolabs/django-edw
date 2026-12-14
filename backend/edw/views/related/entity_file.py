from django.conf import settings
from rest_framework import viewsets

from edw.models.related.entity_file import EntityFileModel
from edw.rest.filters.backends import EDWFilterBackend
from edw.rest.filters.related.entity_file import EntityFileFilter as DefaultEntityFileFilter
from edw.rest.serializers.related.entity_file import EntityFileSerializer
from edw.views.related.attachment_mixin import BaseEntityAttachmentViewSetMixin


entity_file_filter_class = getattr(settings, 'ENTITY_FILE_FILTER_CLASS', None)
if entity_file_filter_class:
    from django.utils.module_loading import import_string
    EntityFileFilter = import_string(entity_file_filter_class)
else:
    EntityFileFilter = DefaultEntityFileFilter


class EntityFileViewSet(BaseEntityAttachmentViewSetMixin, viewsets.ModelViewSet):
    rest_resource_name = 'entity_file'
    attachment_field_name = 'file'

    queryset = EntityFileModel.objects.all()
    serializer_class = EntityFileSerializer
    filterset_class = EntityFileFilter
    filter_backends = (EDWFilterBackend,)
