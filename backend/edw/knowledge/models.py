"""Optional deferred models for Ontology-Grounded Hybrid RAG (`edw.knowledge`).

Host projects materialize either:
- `BaseKnowledgeChunk` (standard Django + `django.contrib.postgres` `SearchVectorField` + `GinIndex`), or
- `BaseKnowledgeChunkCore` (pure scalar heap columns without `tsvector` / `django.contrib.postgres`,
  paired with a functional `pg_catalog` GIN index — ideal for strict PG16 schemas such as GoGen MDM).
"""
from __future__ import annotations

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models

from edw import deferred


def functional_fts_tsvector_sql(table_prefix: str = "") -> str:
    """Return deterministic PostgreSQL `pg_catalog` `tsvector` SQL expression (with `Ё/ё -> е` folding)."""
    p = f"{table_prefix}." if table_prefix else ""
    return (
        "("
        f"setweight(to_tsvector('russian'::regconfig, translate(coalesce({p}title, ''), 'Ёё', 'ее')), 'A') || "
        f"setweight(to_tsvector('russian'::regconfig, translate(coalesce({p}heading_path, ''), 'Ёё', 'ее')), 'B') || "
        f"setweight(to_tsvector('russian'::regconfig, translate(coalesce({p}content, ''), 'Ёё', 'ее')), 'C') || "
        f"setweight(to_tsvector('simple'::regconfig, coalesce({p}title, '')), 'B') || "
        f"setweight(to_tsvector('simple'::regconfig, coalesce({p}content, '')), 'D')"
        ")"
    )


class BaseKnowledgeChunkCore(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Scalar-only ontology-grounded RAG chunk (zero `tsvector` heap column, zero `pg_extension`)."""

    entity = deferred.ForeignKey(
        "BaseEntity",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="knowledge_chunks",
        verbose_name="Объект",
    )
    source_key = models.CharField(
        "Ключ источника",
        max_length=160,
        blank=True,
        default="",
        db_index=True,
    )
    visibility_scope = models.CharField(
        "Контур видимости",
        max_length=32,
        default="public",
        db_index=True,
    )
    entity_kind = models.CharField("Тип объекта", max_length=32, default="entity", db_index=True)
    block_id = models.IntegerField("ID блока", null=True, blank=True, db_index=True)
    block_type = models.CharField("Тип блока", max_length=40, blank=True, default="header")
    chunk_index = models.PositiveIntegerField("Индекс фрагмента", default=0)

    title = models.CharField("Заголовок объекта", max_length=300)
    heading_path = models.CharField("Путь секции", max_length=500, blank=True)
    url = models.CharField("URL фрагмента", max_length=500, blank=True, default="", db_index=True)
    published_year = models.PositiveSmallIntegerField("Год публикации", null=True, blank=True, db_index=True)

    term_ids = models.JSONField("Активные термины EDW", default=list, blank=True)
    key_facts = models.JSONField("Ключевые факты (GEO)", default=list, blank=True)
    metadata = models.JSONField("Доменные метаданные", default=dict, blank=True)

    content = models.TextField("Чистый текст фрагмента")
    content_hash = models.CharField("SHA-256 текста", max_length=64, db_index=True)

    embedding_model = models.CharField("Модель эмбеддингов", max_length=80, blank=True, db_index=True)
    embedding_dim = models.PositiveSmallIntegerField("Размерность вектора", default=0)
    embedding_f16 = models.BinaryField("Вектор L2 float16", null=True, blank=True)

    updated_at = models.DateTimeField("Обновлён", auto_now=True)

    class Meta:
        abstract = True
        ordering = ("entity_id", "source_key", "chunk_index", "id")
        verbose_name = "Фрагмент базы знаний (RAG)"
        verbose_name_plural = "База знаний (RAG-индекс)"

    def __str__(self) -> str:
        ref = f"#{self.entity_id}" if self.entity_id else (self.source_key or "ext")
        sec = f" · {self.heading_path}" if self.heading_path else ""
        return f"[{self.entity_kind} {ref}] {self.title}{sec} (#{self.chunk_index})"


class BaseKnowledgeChunk(BaseKnowledgeChunkCore):
    """Ontology-grounded RAG chunk with persisted `SearchVectorField` + `GinIndex` (`django.contrib.postgres`)."""

    search_vector = SearchVectorField("Полнотекстовый вектор (FTS)", null=True, blank=True)

    class Meta(BaseKnowledgeChunkCore.Meta):
        abstract = True
        indexes = [
            GinIndex(fields=["search_vector"], name="%(app_label)s_kb_fts_gin"),
        ]


KnowledgeChunkCoreModel = deferred.MaterializedModel(BaseKnowledgeChunkCore)
KnowledgeChunkModel = deferred.MaterializedModel(BaseKnowledgeChunk)
