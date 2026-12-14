from collections.abc import Mapping
import json
import os

from django.db import DEFAULT_DB_ALIAS, router
from django.http import FileResponse, Http404, HttpResponse
from django.utils.http import content_disposition_header
from django.utils.translation import gettext_lazy as _
from rest_framework import permissions
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response

from edw import settings as edw_settings
from edw.models.entity import EntityModel
from edw.rest.permissions import IsFilerFileOwnerOrReadOnly
from edw.rest.serializers.attachment_validators import (
    OPEN_WORD_EXTENSIONS,
    extract_open_word_preview_text,
    guess_attachment_mime_type,
    normalize_extension,
)
from edw.rest.viewsets import (
    EdwConfigurableViewSetMixin,
    SingleWriteAliasGuardMixin,
    enforce_url_scope,
    remove_empty_params_from_request,
)


PROTECTED_PREVIEW_CSP = (
    "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; "
    "media-src 'self'; object-src 'self'; frame-ancestors 'self'"
)


class _WildcardBinaryRenderer(BaseRenderer):
    """
    Fallback renderer for ``/download/`` so clients sending strict ``Accept``
    headers (e.g. ``Accept: application/pdf`` or ``Accept: image/png``) never
    trip DRF 406 content negotiation before ``FileResponse`` is returned,
    while still serializing DRF error ``Response`` payloads cleanly as JSON.
    """
    media_type = '*/*'
    format = 'bin'
    charset = None

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if isinstance(data, (bytes, bytearray)):
            return bytes(data)
        if data is None:
            return b''
        if isinstance(data, str):
            return data.encode('utf-8')
        response = (renderer_context or {}).get('response')
        if response is not None:
            response['Content-Type'] = 'application/json; charset=utf-8'
        return json.dumps(data, ensure_ascii=False).encode('utf-8')


def cleanup_orphan_filer_object(filer_obj, using=None):
    """
    Delete ``filer_obj`` (``filer.File`` or ``filer.Image``) and its underlying
    storage bytes when no remaining model row references it.
    """
    if filer_obj is None or not getattr(filer_obj, 'pk', None):
        return False

    from filer.models.filemodels import File as FilerFile
    from filer.models.imagemodels import Image as FilerImage

    db_alias = (
        using
        or getattr(filer_obj._state, 'db', None)
        or router.db_for_write(type(filer_obj))
        or DEFAULT_DB_ALIAS
    )
    base_file = FilerFile.objects.using(db_alias).filter(pk=filer_obj.pk).first()
    if base_file is None:
        return False

    def _has_external_references(target_model, pk_value):
        for rel in target_model._meta.related_objects:
            rel_model = rel.related_model
            if not getattr(rel_model._meta, 'managed', True):
                continue
            if (
                getattr(rel.field.remote_field, 'parent_link', False)
                or rel.field in set(rel_model._meta.parents.values())
            ):
                continue
            lookup = {rel.field.name: pk_value}
            if rel_model._default_manager.using(db_alias).filter(**lookup).exists():
                return True
        return False

    if _has_external_references(FilerFile, base_file.pk):
        return False

    image_obj = FilerImage.objects.using(db_alias).filter(pk=base_file.pk).first()
    if image_obj is not None and _has_external_references(FilerImage, image_obj.pk):
        return False

    target_to_delete = image_obj if image_obj is not None else base_file
    file_field = getattr(target_to_delete, 'file', None)
    storage = getattr(file_field, 'storage', None) if file_field is not None else None
    rel_name = str(getattr(file_field, 'name', '') or '')

    delete_thumbs = getattr(file_field, 'delete_thumbnails', None)
    if callable(delete_thumbs):
        try:
            delete_thumbs()
        except Exception:
            pass

    target_to_delete.delete(using=db_alias)

    if storage is not None and rel_name:
        try:
            if storage.exists(rel_name):
                storage.delete(rel_name)
        except Exception:
            pass
    return True


class BaseEntityAttachmentViewSetMixin(EdwConfigurableViewSetMixin, SingleWriteAliasGuardMixin):
    """
    Shared ``EDW_REST`` policy, Zero-Trust ``entity_queryset_filter`` scoping,
    nested ``/entities/<entity_pk>/...`` R2 admission, and dual-mode
    (``public`` / ``protected`` / ``hybrid``) streaming for Entity attachments.
    """
    attachment_field_name = 'file'
    _edw_default_permission_classes = (
        permissions.IsAuthenticatedOrReadOnly,
        IsFilerFileOwnerOrReadOnly,
    )
    permission_classes = _edw_default_permission_classes

    @remove_empty_params_from_request()
    def initialize_request(self, *args, **kwargs):
        return super().initialize_request(*args, **kwargs)

    def get_renderers(self):
        renderers = list(super().get_renderers())
        if getattr(self, 'action', None) == 'download':
            renderers.append(_WildcardBinaryRenderer())
        return renderers

    def _authorized_entities_queryset(self):
        queryset = EntityModel.objects.all()
        return edw_settings.filter_rest_queryset(
            'entity_queryset_filter',
            queryset,
            request=getattr(self, 'request', None),
            view=self,
        )

    def _resolve_authorized_entity(self, raw_pk):
        try:
            pk = int(raw_pk)
        except (TypeError, ValueError):
            return None
        return self._authorized_entities_queryset().filter(pk=pk).first()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self._nested_target_entity = None
        self._resolved_target_entity = None
        entity_pk = self.kwargs.get('entity_pk')
        if entity_pk is not None:
            enforce_url_scope(request, 'entity', entity_pk, 'entity')
            target = self._resolve_authorized_entity(entity_pk)
            if target is None:
                raise Http404(_('Entity not found.'))
            self._nested_target_entity = target
            self._resolved_target_entity = target

    def get_queryset(self):
        queryset = super().get_queryset().select_related(self.attachment_field_name)
        if edw_settings.resolve_rest_callable('entity_queryset_filter') is not None:
            queryset = queryset.filter(
                entity_id__in=self._authorized_entities_queryset().values('pk')
            )
        entity_pk = self.kwargs.get('entity_pk')
        if entity_pk is not None:
            queryset = queryset.filter(entity_id=entity_pk)
        return queryset

    def _prepare_write_payload(self, raw_data, instance=None):
        if not isinstance(raw_data, Mapping):
            raise ValidationError({'detail': _('Expected a key-value object payload.')})

        nested_entity = getattr(self, '_nested_target_entity', None)
        supplied_entity = raw_data.get('entity', None)

        if nested_entity is not None:
            if supplied_entity not in (None, '') and str(supplied_entity) != str(nested_entity.pk):
                raise ValidationError({
                    'entity': _('The URL entity scope cannot be overridden by the request body.'),
                })
            self._resolved_target_entity = nested_entity
            if supplied_entity in (None, ''):
                copied = {key: raw_data.get(key) for key in raw_data.keys()}
                copied['entity'] = nested_entity.pk
                return copied
            return raw_data

        if supplied_entity not in (None, ''):
            target = self._resolve_authorized_entity(supplied_entity)
            if target is None:
                raise ValidationError({
                    'entity': _('Target entity does not exist or is outside authorized scope.'),
                })
            self._resolved_target_entity = target
        elif instance is not None:
            target = self._resolve_authorized_entity(instance.entity_id)
            if target is None:
                raise Http404(_('Entity not found.'))
            self._resolved_target_entity = target
        return raw_data

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        target = getattr(self, '_resolved_target_entity', None) or getattr(
            self, '_nested_target_entity', None
        )
        if target is not None:
            ctx['target_entity'] = target
        return ctx

    def get_serializer(self, *args, **kwargs):
        if 'data' in kwargs and kwargs['data'] is not None:
            instance = args[0] if args else kwargs.get('instance')
            kwargs['data'] = self._prepare_write_payload(kwargs['data'], instance=instance)
        return super().get_serializer(*args, **kwargs)

    def perform_destroy(self, instance):
        filer_obj = getattr(instance, self.attachment_field_name, None)
        write_alias = router.db_for_write(type(instance), instance=instance) or DEFAULT_DB_ALIAS
        instance.delete(using=write_alias)
        if filer_obj is not None and bool(
            edw_settings.get_rest_setting('attachments_cleanup_orphan_files_on_delete', True)
        ):
            cleanup_orphan_filer_object(filer_obj, using=write_alias)

    def _get_filer_object_or_404(self, instance):
        filer_obj = getattr(instance, self.attachment_field_name, None)
        if filer_obj is None or not getattr(filer_obj, 'file', None):
            raise Http404(_('Attachment file not found.'))
        return filer_obj

    @action(detail=True, methods=['get'], url_path='download', url_name='download')
    def download(self, request, *args, **kwargs):
        instance = self.get_object()
        filer_obj = self._get_filer_object_or_404(instance)

        download_name = os.path.basename(
            filer_obj.original_filename or str(filer_obj.file) or f'attachment-{instance.pk}'
        )
        mime_type = (
            guess_attachment_mime_type(download_name)
            or guess_attachment_mime_type(str(filer_obj.file))
            or 'application/octet-stream'
        )
        inline_requested = str(request.query_params.get('inline', '')).strip().lower() in (
            '1', 'true', 'yes'
        )
        allowed_inline = set(edw_settings.get_rest_setting('attachments_inline_mime_types') or ())
        as_attachment = not (inline_requested and mime_type in allowed_inline)

        is_public = bool(getattr(filer_obj, 'is_public', True))
        mode = str(edw_settings.get_rest_setting('attachments_access_mode', 'public') or 'public').lower()
        is_protected = (not is_public) or (mode == 'protected')

        accel_prefix = edw_settings.get_rest_setting('protected_files_accel_prefix')
        if is_protected and accel_prefix:
            rel_storage_path = str(filer_obj.file.name).lstrip('/')
            response = HttpResponse(content_type=mime_type)
            response['X-Accel-Redirect'] = f"{str(accel_prefix).rstrip('/')}/{rel_storage_path}"
        else:
            try:
                file_handle = filer_obj.file.open('rb')
            except FileNotFoundError as exc:
                raise Http404(_('Stored attachment bytes not found.')) from exc
            response = FileResponse(file_handle, content_type=mime_type)

        disposition = content_disposition_header(as_attachment=as_attachment, filename=download_name)
        if disposition:
            response['Content-Disposition'] = disposition
        if not as_attachment:
            # Allow same-origin <iframe src=".../download/?inline=1"> preview
            # when Django's XFrameOptionsMiddleware (default DENY) is active.
            response['X-Frame-Options'] = 'SAMEORIGIN'
        response['X-Content-Type-Options'] = 'nosniff'
        if is_protected:
            response['Cache-Control'] = 'private, no-store'
            response['Content-Security-Policy'] = PROTECTED_PREVIEW_CSP
        return response

    @action(detail=True, methods=['get'], url_path='preview', url_name='preview')
    def preview(self, request, *args, **kwargs):
        instance = self.get_object()
        filer_obj = self._get_filer_object_or_404(instance)

        download_name = os.path.basename(
            filer_obj.original_filename or str(filer_obj.file) or f'attachment-{instance.pk}'
        )
        ext = normalize_extension(download_name) or normalize_extension(str(filer_obj.file))
        mime_type = (
            guess_attachment_mime_type(download_name)
            or guess_attachment_mime_type(str(filer_obj.file))
            or 'application/octet-stream'
        )
        allowed_inline = set(edw_settings.get_rest_setting('attachments_inline_mime_types') or ())
        is_public = bool(getattr(filer_obj, 'is_public', True))
        mode = str(edw_settings.get_rest_setting('attachments_access_mode', 'public') or 'public').lower()
        is_protected = (not is_public) or (mode == 'protected')

        payload = {
            'id': instance.pk,
            'entity': instance.entity_id,
            'original_filename': download_name,
            'mime_type': mime_type,
            'extension': ext,
            'is_public': is_public,
        }
        if mime_type in allowed_inline:
            payload['preview_kind'] = 'inline'
        elif ext in OPEN_WORD_EXTENSIONS:
            try:
                with filer_obj.file.open('rb') as fh:
                    payload['text'] = extract_open_word_preview_text(fh, ext)
                payload['preview_kind'] = 'text'
            except (FileNotFoundError, OSError, ValueError):
                payload['preview_kind'] = 'download_only'
        else:
            payload['preview_kind'] = 'download_only'

        response = Response(payload)
        if is_protected:
            response['Cache-Control'] = 'private, no-store'
        return response
