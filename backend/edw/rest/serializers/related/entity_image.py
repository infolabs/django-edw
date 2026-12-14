from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from edw.models.related.entity_image import EntityImageModel
from edw.rest.serializers.attachment_validators import guess_attachment_mime_type
from edw.rest.serializers.filer_fields import FilerImageField
from edw.rest.serializers.related.entity_file import AttachmentDownloadUrlSerializerMixin


class EntityImageSerializer(AttachmentDownloadUrlSerializerMixin, serializers.ModelSerializer):
    """
    Common serializer for the EntityImage model.
    """
    attachment_attr_name = 'image'

    image = FilerImageField(max_length=None, use_url=True, upload_folder_name=_('Entities images'))
    is_public = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    sha1 = serializers.SerializerMethodField()
    file = serializers.SerializerMethodField()
    original_filename = serializers.SerializerMethodField()
    file_size = serializers.SerializerMethodField()
    author = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()
    default_caption = serializers.SerializerMethodField()
    alt = serializers.SerializerMethodField()
    description = serializers.SerializerMethodField()
    subject_location = serializers.SerializerMethodField()
    mime_type = serializers.SerializerMethodField()

    class Meta:
        model = EntityImageModel
        extra_kwargs = {'url': {'view_name': f'edw:{model._meta.model_name}-detail'}}
        fields = '__all__'

    def get_file_size(self, instance):
        return instance.image.size if instance.image_id and instance.image else 0

    def get_original_filename(self, instance):
        return instance.image.original_filename if instance.image_id and instance.image else ''

    def get_file(self, instance):
        if not instance.image_id or not instance.image:
            return ''
        if not getattr(instance.image, 'is_public', True):
            return ''
        return str(instance.image.file)

    def get_author(self, instance):
        return f'{instance.image.author}' if (instance.image_id and instance.image and instance.image.author) else ''

    def get_name(self, instance):
        return f'{instance.image.name}' if (instance.image_id and instance.image and instance.image.name) else ''

    def get_default_caption(self, instance):
        return (
            f'{instance.image.default_caption}'
            if (instance.image_id and instance.image and instance.image.default_caption)
            else ''
        )

    def get_alt(self, instance):
        return (
            f'{instance.image.default_alt_text}'
            if (instance.image_id and instance.image and instance.image.default_alt_text)
            else ''
        )

    def get_description(self, instance):
        return (
            f'{instance.image.description}'
            if (instance.image_id and instance.image and instance.image.description)
            else ''
        )

    def get_subject_location(self, instance):
        return (
            f'{instance.image.subject_location}'
            if (instance.image_id and instance.image and instance.image.subject_location)
            else ''
        )

    def get_mime_type(self, instance):
        if not instance.image_id or not instance.image:
            return ''
        source_name = instance.image.original_filename or str(instance.image.file)
        return guess_attachment_mime_type(source_name)
