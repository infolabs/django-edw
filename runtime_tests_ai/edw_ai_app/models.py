"""Concrete EDW & `edw.ai` models for the System-One runtime test suite."""
from django.db import models
from django.utils.translation import gettext_lazy as _

from edw.ai.models import BaseAIDecisionTrace, BaseAIJob, BaseAIModelArtifact
from edw.knowledge.models import BaseKnowledgeChunk
from edw.models.defaults.customer import Customer  # noqa: F401
from edw.models.related import (
    BaseAdditionalEntityCharacteristicOrMark,
    BaseDataMartPermission,
    BaseDataMartRelation,
    BaseEntityRelatedDataMart,
    BaseEntityRelation,
)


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


class AIJob(BaseAIJob):
    class Meta(BaseAIJob.Meta):
        abstract = False


class AIDecisionTrace(BaseAIDecisionTrace):
    class Meta(BaseAIDecisionTrace.Meta):
        abstract = False


class AIModelArtifact(BaseAIModelArtifact):
    class Meta(BaseAIModelArtifact.Meta):
        abstract = False


class KnowledgeChunk(BaseKnowledgeChunk):
    class Meta(BaseKnowledgeChunk.Meta):
        abstract = False


from edw.models.data_mart import ApiReferenceMixin as DataMartApiReferenceMixin  # noqa: E402
from edw.models.data_mart import BaseDataMart  # noqa: E402
from edw.models.defaults.term import Term  # noqa: E402,F401


class DataMart(DataMartApiReferenceMixin, BaseDataMart):
    ENTITIES_VIEW_COMPONENTS = (
        (BaseDataMart.ENTITIES_VIEW_COMPONENT_LIST, _("List view")),
    )

    class Meta:
        abstract = False
        verbose_name = _("Data mart")
        verbose_name_plural = _("Data marts")


from edw.models.entity import (  # noqa: E402
    ApiReferenceMixin,
    BaseEntity,
    BaseEntityManager,
    BaseEntityQuerySet,
)


class AIEntityManager(BaseEntityManager):
    queryset_class = BaseEntityQuerySet


class AIEntity(ApiReferenceMixin, BaseEntity):
    title = models.CharField(_("Title"), max_length=255)
    lead = models.TextField(blank=True, default="")
    text = models.TextField(blank=True, default="")

    class Meta:
        verbose_name = _("AI entity")
        verbose_name_plural = _("AI entities")

    objects = AIEntityManager()

    @property
    def entity_name(self):
        return self.title

    def get_absolute_url(self, request=None, format=None):
        return f"/entities/{self.pk}/"
