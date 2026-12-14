import calendar
import os

from django.conf import settings as django_settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from filer.models import File, Folder, Image
from rest_framework import fields

from edw import settings as edw_settings
from edw.rest.serializers.attachment_validators import validate_uploaded_attachment


class BaseFilerFileField(fields.FileField):
    file_model = File
    is_image_field = False

    def __init__(self, *args, **kwargs):
        self._upload_folder_name = kwargs.pop('upload_folder_name', None)
        super().__init__(*args, **kwargs)

    def _use_folders(self):
        return bool(edw_settings.get_rest_setting('attachments_use_folders', True))

    def get_folder(self, data):
        if not self._use_folders() or self._upload_folder_name is None:
            return None
        return Folder.objects.get_or_create(name=self._upload_folder_name)[0]

    def get_owner(self, data):
        request = self.context.get('request', None)
        user = getattr(request, 'user', None) if request is not None else None
        if user is None:
            # Поле может сериализоваться без запроса (management-команды,
            # фоновые задачи) или при UNAUTHENTICATED_USER=None: владелец не назначается.
            return None
        is_authenticated = (
            user.is_authenticated() if callable(user.is_authenticated) else user.is_authenticated
        )
        return user if is_authenticated else None

    def get_original_filename(self, data):
        return os.path.basename(str(getattr(data, 'name', '') or '')).strip()[:255]

    def resolve_is_public(self, data):
        mode = str(edw_settings.get_rest_setting('attachments_access_mode', 'public') or 'public').strip().lower()
        if mode == 'public':
            return True
        if mode == 'protected':
            return False
        if mode == 'hybrid':
            target_entity = self.context.get('target_entity')
            if target_entity is None and getattr(self, 'parent', None) is not None:
                parent_instance = getattr(self.parent, 'instance', None)
                if parent_instance is not None:
                    target_entity = getattr(parent_instance, 'entity', None)
            hook = getattr(target_entity, 'get_attachment_is_public', None) if target_entity is not None else None
            if callable(hook):
                kind = 'image' if self.is_image_field else 'file'
                return bool(hook(attachment_kind=kind, request=self.context.get('request')))
            return bool(getattr(django_settings, 'FILER_IS_PUBLIC_DEFAULT', True))
        raise ImproperlyConfigured(
            f"Unsupported EDW_REST['attachments_access_mode']: {mode!r} "
            "(expected 'public', 'protected', or 'hybrid')."
        )

    def to_internal_value(self, data):
        file_obj = super().to_internal_value(data)
        validated = validate_uploaded_attachment(
            file_obj,
            is_image=self.is_image_field,
            max_bytes=edw_settings.get_rest_setting('attachments_max_upload_bytes'),
            allowed_extensions=edw_settings.get_rest_setting('attachments_allowed_extensions'),
            allow_unsafe_web_types=bool(
                edw_settings.get_rest_setting('attachments_allow_unsafe_web_types', False)
            ),
        )
        return self.file_model.objects.create(
            file=file_obj,
            original_filename=validated['clean_name'],
            owner=self.get_owner(file_obj),
            folder=self.get_folder(file_obj),
            is_public=self.resolve_is_public(file_obj),
        )

    def to_representation(self, value):
        if not value:
            return None

        use_url = getattr(self, 'use_url', True)
        if not getattr(value, 'is_public', True):
            parent = getattr(self, 'parent', None)
            parent_instance = getattr(parent, 'instance', None) if parent is not None else None
            # During list serialization parent.instance may be a list/queryset; prefer context lookup via parent helper
            if parent is not None and hasattr(parent, 'resolve_protected_representation_url'):
                return parent.resolve_protected_representation_url(value)
            return None

        underlying = getattr(value, 'file', None)
        if not underlying:
            return None
        if not use_url:
            return underlying.name
        try:
            url = underlying.url
        except AttributeError:
            return None
        request = self.context.get('request', None)
        if request is not None:
            return request.build_absolute_uri(url)
        return url


class BaseFilerImageField(BaseFilerFileField):
    file_model = Image
    is_image_field = True


class FileSorterByDateMixin:

    def get_or_create_folder(self, parent, name):
        folder = Folder.objects.filter(parent=parent, name=name).first()
        return folder if folder is not None else Folder.objects.create(parent=parent, name=name)

    def get_folder(self, data):
        if not self._use_folders() or self._upload_folder_name is None:
            return None
        root_folder = BaseFilerFileField.get_folder(self, data)
        current_time = timezone.now()

        year_folder = self.get_or_create_folder(root_folder, f'{current_time.year}')
        month_folder = self.get_or_create_folder(year_folder, _(calendar.month_name[current_time.month]))
        day_folder = self.get_or_create_folder(month_folder, f'{current_time.day:02d}')

        return day_folder


class FilerFileField(FileSorterByDateMixin, BaseFilerFileField):
    pass


class FilerImageField(FileSorterByDateMixin, BaseFilerImageField):
    pass
