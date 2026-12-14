from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from edw.models.related.entity_file import EntityFileModel
from edw.rest.serializers.attachment_validators import guess_attachment_mime_type
from edw.rest.serializers.filer_fields import FilerFileField


class AttachmentDownloadUrlSerializerMixin:
    """
    Helper mixin for EntityFile / EntityImage serializers providing authorized
    download URL resolution and RESTMeta read_only_fields support.
    """
    attachment_attr_name = 'file'

    def get_fields(self):
        fields_map = super().get_fields()
        rest_meta = getattr(self.Meta.model, 'RESTMeta', None)
        ro_names = getattr(rest_meta, 'read_only_fields', ()) or ()
        for field_name in ro_names:
            if field_name in fields_map:
                fields_map[field_name].read_only = True
        return fields_map

    def _build_download_url_for_pk(self, pk):
        if not pk:
            return None
        model_name = self.Meta.model._meta.model_name
        try:
            rel_url = reverse(f'edw:{model_name}-download', kwargs={'pk': pk})
        except NoReverseMatch:
            return None
        request = self.context.get('request', None)
        if request is not None:
            return request.build_absolute_uri(rel_url)
        return rel_url

    def to_representation(self, instance):
        self._current_serializing_instance = instance
        try:
            return super().to_representation(instance)
        finally:
            self._current_serializing_instance = None

    def resolve_protected_representation_url(self, filer_value):
        current = getattr(self, '_current_serializing_instance', None)
        if current is not None:
            return self._build_download_url_for_pk(current.pk)
        return None

    def get_download_url(self, instance):
        return self._build_download_url_for_pk(instance.pk)

    def get_is_public(self, instance):
        filer_obj = getattr(instance, self.attachment_attr_name, None)
        return bool(getattr(filer_obj, 'is_public', True))

    def get_sha1(self, instance):
        filer_obj = getattr(instance, self.attachment_attr_name, None)
        return str(getattr(filer_obj, 'sha1', '') or '')


class EntityFileSerializer(AttachmentDownloadUrlSerializerMixin, serializers.ModelSerializer):
    """
    Common serializer for the EntityFile model.
    """
    attachment_attr_name = 'file'

    file = FilerFileField(max_length=None, use_url=True, upload_folder_name=_('Entities files'))
    is_public = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    sha1 = serializers.SerializerMethodField()
    file_serial = serializers.SerializerMethodField()
    original_filename = serializers.SerializerMethodField()
    file_size = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()
    description = serializers.SerializerMethodField()
    mime_type = serializers.SerializerMethodField()

    class Meta:
        model = EntityFileModel
        extra_kwargs = {'url': {'view_name': f'edw:{model._meta.model_name}-detail'}}
        fields = '__all__'

    def get_file_size(self, instance):
        return instance.file.size if instance.file_id and instance.file else 0

    def get_original_filename(self, instance):
        return instance.file.original_filename if instance.file_id and instance.file else ''

    def get_file_serial(self, instance):
        if not instance.file_id or not instance.file:
            return ''
        if not getattr(instance.file, 'is_public', True):
            return ''
        return str(instance.file.file)

    def get_name(self, instance):
        return f'{instance.file.name}' if (instance.file_id and instance.file and instance.file.name) else ''

    def get_description(self, instance):
        return (
            f'{instance.file.description}'
            if (instance.file_id and instance.file and instance.file.description)
            else ''
        )

    def get_mime_type(self, instance):
        if not instance.file_id or not instance.file:
            return ''
        source_name = instance.file.original_filename or str(instance.file.file)
        return guess_attachment_mime_type(source_name)
