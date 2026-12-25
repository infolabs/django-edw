"""Automatic incremental `KnowledgeChunk` synchronization signals (`edw.knowledge`)."""
from __future__ import annotations

from contextlib import contextmanager
import logging
import threading
from typing import Any

from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save

from . import conf
from .indexer import delete_entity_chunks, index_entity, resolve_indexed_entity_models

logger = logging.getLogger(__name__)

_CONNECTED = False
_STATE = threading.local()


@contextmanager
def suspend_knowledge_signals():
    """Temporarily suppress per-save `KnowledgeChunk` re-indexing during bulk ETL imports."""
    prev = getattr(_STATE, "suspended", False)
    _STATE.suspended = True
    try:
        yield
    finally:
        _STATE.suspended = prev


def schedule_entity_reindex(entity_id: int) -> None:
    if not entity_id or getattr(_STATE, "suspended", False):
        return
    cfg = conf.knowledge_settings()
    if not cfg.get("package_enabled") or not cfg.get("auto_index_on_save", True):
        return
    if conf.get_chunk_model(cfg=cfg) is None:
        return

    def _run() -> None:
        try:
            from edw.models.entity import EntityModel

            ent = EntityModel.materialized.objects.filter(pk=entity_id).first()
            if ent is None:
                delete_entity_chunks(entity_id)
                return
            index_entity(ent, embed=True, force=False)
        except Exception:
            logger.debug("Knowledge auto-index skipped for entity_id=%s", entity_id, exc_info=True)

    transaction.on_commit(_run)


def _on_entity_saved(sender: Any, instance: Any, **kwargs: Any) -> None:
    if getattr(instance, "pk", None):
        schedule_entity_reindex(int(instance.pk))


def _on_entity_deleted(sender: Any, instance: Any, **kwargs: Any) -> None:
    pk = getattr(instance, "pk", None)
    if pk:
        transaction.on_commit(lambda: delete_entity_chunks(int(pk)))


def _on_terms_changed(sender: Any, instance: Any, action: str, **kwargs: Any) -> None:
    if action in ("post_add", "post_remove", "post_clear") and getattr(instance, "pk", None):
        schedule_entity_reindex(int(instance.pk))


def connect_knowledge_signals(*, extra_block_model: Any = None) -> None:
    global _CONNECTED
    if _CONNECTED:
        return
    cfg = conf.knowledge_settings()
    if conf.get_chunk_model(cfg=cfg) is None:
        return

    for kind, Model in resolve_indexed_entity_models(cfg):
        uid = f"edw_kb_{kind}_{Model._meta.label_lower}"
        post_save.connect(_on_entity_saved, sender=Model, dispatch_uid=f"{uid}_save")
        post_delete.connect(_on_entity_deleted, sender=Model, dispatch_uid=f"{uid}_del")
        if hasattr(Model, "terms"):
            m2m_changed.connect(
                _on_terms_changed,
                sender=Model.terms.through,
                dispatch_uid=f"{uid}_terms",
            )

    if extra_block_model is not None:
        def _on_block_changed(sender: Any, instance: Any, **kwargs: Any) -> None:
            eid = getattr(instance, "entity_id", None)
            if eid:
                schedule_entity_reindex(int(eid))

        post_save.connect(_on_block_changed, sender=extra_block_model, dispatch_uid="edw_kb_block_save")
        post_delete.connect(_on_block_changed, sender=extra_block_model, dispatch_uid="edw_kb_block_del")

    _CONNECTED = True
