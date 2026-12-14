"""
Concrete EDW models including EntityFile, EntityImage, and DataMartImage
for runtime testing of dual-mode (public / protected / hybrid) attachments.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _

from edw.models.related import (
    BaseAdditionalEntityCharacteristicOrMark,
    BaseDataMartPermission,
    BaseDataMartRelation,
    BaseEntityRelatedDataMart,
    BaseEntityRelation,
)
from edw.models.related.data_mart_image import BaseDataMartImage
from edw.models.related.entity_file import BaseEntityFile
from edw.models.related.entity_image import BaseEntityImage
from edw.models.defaults.customer import Customer  # noqa: F401


class AdditionalEntityCharacteristicOrMark(BaseAdditionalEntityCharacteristicOrMark):
    class Meta(BaseAdditionalEntityCharacteristicOrMark.Meta):
        abstract = False


class EntityRelation(BaseEntityRelation):
    class Meta(BaseEntityRelation.Meta):
        abstract = False


class DataMartRelation(BaseDataMartRelation):
    class Meta(BaseDataMartRelation.Meta):
        abstract = False


class EntityRelatedDataMart(BaseEntityRelatedDataMart):
    class Meta(BaseEntityRelatedDataMart.Meta):
        abstract = False


class DataMartPermission(BaseDataMartPermission):
    class Meta(BaseDataMartPermission.Meta):
        abstract = False


class EntityFile(BaseEntityFile):
    category = models.CharField(max_length=32, blank=True, default='document')

    class Meta(BaseEntityFile.Meta):
        abstract = False


class EntityImage(BaseEntityImage):
    class Meta(BaseEntityImage.Meta):
        abstract = False


class DataMartImage(BaseDataMartImage):
    class Meta(BaseDataMartImage.Meta):
        abstract = False


from edw.models.defaults.term import Term  # noqa: E402,F401
from edw.models.data_mart import ApiReferenceMixin as DataMartApiReferenceMixin  # noqa: E402
from edw.models.data_mart import BaseDataMart  # noqa: E402


class DataMart(DataMartApiReferenceMixin, BaseDataMart):
    ENTITIES_VIEW_COMPONENTS = (
        (BaseDataMart.ENTITIES_VIEW_COMPONENT_LIST, _('List view')),
    )

    class Meta:
        abstract = False
        verbose_name = _('Data mart')
        verbose_name_plural = _('Data marts')


from edw.models.entity import (  # noqa: E402
    ApiReferenceMixin,
    BaseEntity,
    BaseEntityManager,
    BaseEntityQuerySet,
)


class AttachmentEntityManager(BaseEntityManager):
    queryset_class = BaseEntityQuerySet


class AttachmentEntity(ApiReferenceMixin, BaseEntity):
    name = models.CharField(_('Name'), max_length=255)
    scope_code = models.CharField(max_length=32, default='alpha', db_index=True)
    public_attachments = models.BooleanField(default=True)

    class Meta:
        verbose_name = _('Attachment entity')
        verbose_name_plural = _('Attachment entities')

    objects = AttachmentEntityManager()

    @property
    def entity_name(self):
        return self.name

    def get_absolute_url(self, request=None, format=None):
        return f'/entities/{self.pk}/'

    def get_attachment_is_public(self, attachment_kind='file', request=None):
        return bool(self.public_attachments)
