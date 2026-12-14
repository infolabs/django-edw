from collections.abc import Mapping

from django.db import DEFAULT_DB_ALIAS, router
from django.http import Http404
from django.utils.translation import gettext_lazy as _
from rest_framework import permissions, viewsets
from rest_framework.exceptions import ValidationError

from edw import settings as edw_settings
from edw.models.data_mart import DataMartModel
from edw.models.related.data_mart_image import DataMartImageModel
from edw.rest.filters.backends import EDWFilterBackend
from edw.rest.filters.related.data_mart_image import DataMartImageFilter
from edw.rest.permissions import IsFilerFileOwnerOrReadOnly
from edw.views.related.attachment_mixin import cleanup_orphan_filer_object
from edw.rest.serializers.related.data_mart_image import DataMartImageSerializer
from edw.rest.viewsets import (
    EdwConfigurableViewSetMixin,
    SingleWriteAliasGuardMixin,
    enforce_url_scope,
    remove_empty_params_from_request,
)


class DataMartImageViewSet(EdwConfigurableViewSetMixin, SingleWriteAliasGuardMixin, viewsets.ModelViewSet):
    rest_resource_name = 'data_mart_image'
    _edw_default_permission_classes = (permissions.IsAuthenticatedOrReadOnly, IsFilerFileOwnerOrReadOnly)
    permission_classes = _edw_default_permission_classes

    queryset = DataMartImageModel.objects.all()
    serializer_class = DataMartImageSerializer
    filterset_class = DataMartImageFilter
    filter_backends = (EDWFilterBackend,)

    @remove_empty_params_from_request()
    def initialize_request(self, *args, **kwargs):
        return super().initialize_request(*args, **kwargs)

    def _authorized_data_marts_queryset(self):
        return edw_settings.filter_rest_queryset(
            'data_mart_queryset_filter',
            DataMartModel.objects.all(),
            request=getattr(self, 'request', None),
            view=self,
        )

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        data_mart_pk = self.kwargs.get('data_mart_pk')
        if data_mart_pk is not None:
            enforce_url_scope(request, 'data_mart', data_mart_pk, 'data_mart')
            try:
                pk = int(data_mart_pk)
            except (TypeError, ValueError) as exc:
                raise Http404(_('Data mart not found.')) from exc
            if not self._authorized_data_marts_queryset().filter(pk=pk).exists():
                raise Http404(_('Data mart not found.'))

    def get_queryset(self):
        queryset = super().get_queryset().select_related('image')
        if edw_settings.resolve_rest_callable('data_mart_queryset_filter') is not None:
            queryset = queryset.filter(
                data_mart_id__in=self._authorized_data_marts_queryset().values('pk')
            )
        data_mart_pk = self.kwargs.get('data_mart_pk')
        if data_mart_pk is not None:
            queryset = queryset.filter(data_mart_id=data_mart_pk)
        return queryset

    def get_serializer(self, *args, **kwargs):
        if 'data' in kwargs and kwargs['data'] is not None:
            raw_data = kwargs['data']
            data_mart_pk = self.kwargs.get('data_mart_pk')
            if data_mart_pk is not None and isinstance(raw_data, Mapping):
                supplied = raw_data.get('data_mart')
                if supplied not in (None, '') and str(supplied) != str(data_mart_pk):
                    raise ValidationError({
                        'data_mart': _('The URL data_mart scope cannot be overridden by the request body.'),
                    })
                if supplied in (None, ''):
                    copied = {key: raw_data.get(key) for key in raw_data.keys()}
                    copied['data_mart'] = int(data_mart_pk)
                    kwargs['data'] = copied
        return super().get_serializer(*args, **kwargs)

    def perform_destroy(self, instance):
        filer_obj = getattr(instance, 'image', None)
        write_alias = router.db_for_write(type(instance), instance=instance) or DEFAULT_DB_ALIAS
        instance.delete(using=write_alias)
        if filer_obj is not None and bool(
            edw_settings.get_rest_setting('attachments_cleanup_orphan_files_on_delete', True)
        ):
            cleanup_orphan_filer_object(filer_obj, using=write_alias)
