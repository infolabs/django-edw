"""Incremental, external-source, and full-corpus knowledge indexer (`edw.knowledge`)."""
from __future__ import annotations

import base64
import logging
import time
from typing import Any

from django.apps import apps
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Count, Q

from . import conf
from .chunker import ChunkSpec, build_entity_chunks, sanitize_chunk_specs
from .embedders import (
    BaseEmbedder,
    NoopEmbedder,
    PullWorkerEmbedder,
    _edw_accel,
    bump_vector_index_generation,
    get_embedder,
)

logger = logging.getLogger(__name__)


def combined_search_vector() -> Any:
    from django.contrib.postgres.search import SearchVector

    return (
        SearchVector("title", weight="A", config="russian")
        + SearchVector("heading_path", weight="B", config="russian")
        + SearchVector("content", weight="C", config="russian")
        + SearchVector("title", weight="B", config="simple")
        + SearchVector("content", weight="D", config="simple")
    )


def detect_pgvector_installed() -> bool:
    if connection.vendor != "postgresql":
        return False
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector' LIMIT 1;")
            avail = cur.fetchone() is not None
            cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector' LIMIT 1;")
            active = cur.fetchone() is not None
            return bool(avail and active)
    except Exception:
        return False


def resolve_indexed_entity_models(cfg: dict[str, Any] | None = None) -> list[tuple[str, Any]]:
    raw_cfg = cfg if cfg is not None else conf.knowledge_settings()
    configured = raw_cfg.get("indexed_entity_models")
    out: list[tuple[str, Any]] = []
    if isinstance(configured, dict):
        for kind, model_ref in configured.items():
            if not model_ref:
                continue
            try:
                Model = apps.get_model(str(model_ref)) if isinstance(model_ref, str) else model_ref
                out.append((str(kind).strip().lower(), Model))
            except Exception:
                continue
        return out
    if isinstance(configured, (list, tuple)):
        for item in configured:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                kind, model_ref = item
            else:
                model_ref = item
                kind = ""
            if not model_ref:
                continue
            try:
                Model = apps.get_model(str(model_ref)) if isinstance(model_ref, str) else model_ref
                eff_kind = str(kind or Model._meta.model_name).strip().lower()
                out.append((eff_kind, Model))
            except Exception:
                continue
        return out

    try:
        from edw.models.entity import EntityModel

        mat = getattr(EntityModel, "materialized", EntityModel)
        out.append(("entity", mat))
    except Exception:
        pass
    return out


def delete_entity_chunks(entity_id: int) -> int:
    ChunkModel = conf.get_chunk_model()
    if ChunkModel is None or not entity_id:
        return 0
    writer = conf.resolve_callable(conf.knowledge("chunk_writer"))
    if writer is not None:
        res = writer(ChunkModel, [], delete_filter={"entity_id": int(entity_id)})
        deleted = int((res or {}).get("deleted", 0)) if isinstance(res, dict) else 0
        if deleted:
            bump_vector_index_generation()
        return deleted
    deleted, _ = ChunkModel.objects.filter(entity_id=int(entity_id)).delete()
    if deleted:
        bump_vector_index_generation()
    return int(deleted)


def delete_source_chunks(source_key: str) -> int:
    ChunkModel = conf.get_chunk_model()
    if ChunkModel is None or not source_key:
        return 0
    writer = conf.resolve_callable(conf.knowledge("chunk_writer"))
    if writer is not None:
        res = writer(ChunkModel, [], delete_filter={"source_key": str(source_key)})
        deleted = int((res or {}).get("deleted", 0)) if isinstance(res, dict) else 0
        if deleted:
            bump_vector_index_generation()
        return deleted
    deleted, _ = ChunkModel.objects.filter(source_key=str(source_key)).delete()
    if deleted:
        bump_vector_index_generation()
    return int(deleted)


def _persist_chunk_rows(
    ChunkModel: Any,
    rows_to_create: list[Any],
    *,
    delete_filter: dict[str, Any],
    cfg: dict[str, Any],
) -> list[int]:
    writer = conf.resolve_callable(cfg.get("chunk_writer"))
    if writer is not None:
        res = writer(ChunkModel, rows_to_create, delete_filter=delete_filter)
        bump_vector_index_generation()
        if isinstance(res, dict) and isinstance(res.get("chunk_ids"), list):
            return [int(x) for x in res["chunk_ids"]]
        return list(ChunkModel.objects.filter(**delete_filter).values_list("id", flat=True))

    model_field_names = {f.name for f in ChunkModel._meta.get_fields() if hasattr(f, "attname")}
    with transaction.atomic():
        ChunkModel.objects.filter(**delete_filter).delete()
        created = ChunkModel.objects.bulk_create(rows_to_create, batch_size=100)
        if connection.vendor == "postgresql" and "search_vector" in model_field_names:
            ChunkModel.objects.filter(**delete_filter).update(search_vector=combined_search_vector())
    bump_vector_index_generation()
    return [int(r.pk) for r in created if getattr(r, "pk", None)]


def enqueue_missing_vector_batches(
    *,
    chunk_ids: list[int] | None = None,
    batch_size: int = 24,
    max_batches: int = 250,
) -> dict[str, Any]:
    """Enqueue `AIJob(kind='embed_chunks')` batches for chunks missing `embedding_f16`."""
    ChunkModel = conf.get_chunk_model()
    if ChunkModel is None:
        return {"ok": False, "queued_jobs": 0, "queued_chunks": 0}
    try:
        from edw.ai import conf as ai_conf

        Job = ai_conf.get_ai_model("job")
    except Exception:
        Job = None
    if Job is None:
        return {"ok": False, "queued_jobs": 0, "queued_chunks": 0, "reason": "ai_job_model_missing"}

    qs = ChunkModel.objects.filter(embedding_f16__isnull=True).order_by("id")
    if chunk_ids is not None:
        qs = qs.filter(pk__in=[int(x) for x in chunk_ids])

    limit_rows = max(1, int(batch_size)) * max(1, int(max_batches))
    rows = list(qs.values("id", "content", "content_hash")[:limit_rows])
    if not rows:
        return {"ok": True, "queued_jobs": 0, "queued_chunks": 0}

    cfg = conf.knowledge_settings()
    dim = int(cfg.get("embedding_dim") or 1024)
    jobs_to_create = []
    b_sz = max(1, min(int(batch_size), 64))
    for start in range(0, len(rows), b_sz):
        sub = rows[start : start + b_sz]
        jobs_to_create.append(
            Job(
                entity_id=None,
                kind="embed_chunks",
                state="queued",
                payload={
                    "chunk_ids": [int(r["id"]) for r in sub],
                    "content_hashes": [str(r["content_hash"]) for r in sub],
                    "texts": [str(r["content"] or "")[:8000] for r in sub],
                    "is_query": False,
                    "dim": dim,
                },
            )
        )
    Job.objects.bulk_create(jobs_to_create, batch_size=50)
    return {
        "ok": True,
        "queued_jobs": len(jobs_to_create),
        "queued_chunks": len(rows),
    }


def apply_embedded_chunk_vectors(job_payload: dict[str, Any], worker_result: dict[str, Any]) -> dict[str, Any]:
    """Persist `vectors_b64_f16` returned by `edw-ai-worker` onto `KnowledgeChunk` rows."""
    ChunkModel = conf.get_chunk_model()
    if ChunkModel is None:
        return {"updated": 0}
    chunk_ids = [int(x) for x in (job_payload.get("chunk_ids") or []) if int(x) > 0]
    hashes = [str(x or "") for x in (job_payload.get("content_hashes") or [])]
    b64_list = worker_result.get("vectors_b64_f16") or []
    model_name = str(worker_result.get("model") or "")[:80]
    dim = int(worker_result.get("dim") or 0)
    if not chunk_ids or not isinstance(b64_list, list) or len(b64_list) != len(chunk_ids) or dim <= 0:
        return {"updated": 0}

    decoded_rows: list[dict[str, Any]] = []
    for idx, (cid, b64_vec) in enumerate(zip(chunk_ids, b64_list)):
        raw_bytes = base64.b64decode(b64_vec)
        if len(raw_bytes) != dim * 2:
            continue
        decoded_rows.append(
            {
                "chunk_id": cid,
                "content_hash": hashes[idx] if idx < len(hashes) else "",
                "embedding_f16": raw_bytes,
                "embedding_model": model_name,
                "embedding_dim": dim,
            }
        )
    if not decoded_rows:
        return {"updated": 0}

    cfg = conf.knowledge_settings()
    vec_writer = conf.resolve_callable(cfg.get("vector_writer"))
    if vec_writer is not None:
        res = vec_writer(ChunkModel, decoded_rows)
        bump_vector_index_generation()
        return res if isinstance(res, dict) else {"updated": len(decoded_rows)}

    updated = 0
    with transaction.atomic():
        for item in decoded_rows:
            q = ChunkModel.objects.filter(pk=item["chunk_id"])
            if item["content_hash"]:
                q = q.filter(content_hash=item["content_hash"])
            updated += q.update(
                embedding_f16=item["embedding_f16"],
                embedding_model=item["embedding_model"],
                embedding_dim=item["embedding_dim"],
            )
    if updated:
        bump_vector_index_generation()
    return {"updated": int(updated)}


def index_specs(
    specs: list[ChunkSpec],
    *,
    delete_filter: dict[str, Any],
    embed: bool = True,
    force: bool = False,
    embedder: BaseEmbedder | None = None,
    batch_size: int = 2,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Index a sanitized group of `ChunkSpec` items sharing `delete_filter` (`entity_id` or `source_key`)."""
    ChunkModel = conf.get_chunk_model()
    eff_cfg = cfg if cfg is not None else conf.knowledge_settings()
    if ChunkModel is None or not eff_cfg.get("package_enabled"):
        return {"ok": False, "skipped": True, "reason": "knowledge_disabled"}

    clean_specs = sanitize_chunk_specs(specs, cfg=eff_cfg)
    if not clean_specs:
        writer = conf.resolve_callable(eff_cfg.get("chunk_writer"))
        if writer is not None:
            res = writer(ChunkModel, [], delete_filter=delete_filter)
            removed = int((res or {}).get("deleted", 0)) if isinstance(res, dict) else 0
        else:
            removed, _ = ChunkModel.objects.filter(**delete_filter).delete()
        return {"ok": True, "chunks": 0, "embedded": 0, "removed": int(removed)}

    async_pull = bool(eff_cfg.get("async_pull_embed", False))
    active_embedder: BaseEmbedder = (
        embedder if embedder is not None else (get_embedder(eff_cfg) if embed else NoopEmbedder())
    )
    use_async_queue = embed and (
        async_pull or isinstance(active_embedder, PullWorkerEmbedder)
    )
    sync_embedder: BaseEmbedder = NoopEmbedder() if use_async_queue else active_embedder
    target_model_name = (
        ""
        if isinstance(active_embedder, NoopEmbedder)
        else str(active_embedder.model_name or eff_cfg.get("embedding_model_name") or "")
    )

    existing_rows = list(ChunkModel.objects.filter(**delete_filter))
    existing_by_hash = {r.content_hash: r for r in existing_rows}

    vectors_by_idx: dict[int, tuple[bytes | None, str, int]] = {}
    need_embed_indices: list[int] = []

    for i, sp in enumerate(clean_specs):
        prev = existing_by_hash.get(sp.content_hash)
        if (
            not force
            and prev is not None
            and prev.embedding_f16
            and (not target_model_name or prev.embedding_model == target_model_name)
        ):
            vectors_by_idx[i] = (bytes(prev.embedding_f16), prev.embedding_model, int(prev.embedding_dim or 0))
        elif embed and not isinstance(sync_embedder, NoopEmbedder):
            need_embed_indices.append(i)
        else:
            vectors_by_idx[i] = (None, "", 0)

    newly_embedded = 0
    if need_embed_indices and not isinstance(sync_embedder, NoopEmbedder):
        eff_batch = max(1, int(batch_size))
        for start in range(0, len(need_embed_indices), eff_batch):
            batch_idxs = need_embed_indices[start : start + eff_batch]
            batch_texts = [clean_specs[idx].content for idx in batch_idxs]
            vecs = sync_embedder.embed_f16(batch_texts, is_query=False)
            if vecs and len(vecs) == len(batch_idxs):
                for idx, v_bytes in zip(batch_idxs, vecs):
                    vectors_by_idx[idx] = (v_bytes, sync_embedder.model_name, int(sync_embedder.dim))
                    newly_embedded += 1
            else:
                for idx in batch_idxs:
                    prev = existing_by_hash.get(clean_specs[idx].content_hash)
                    if prev is not None and prev.embedding_f16:
                        vectors_by_idx[idx] = (bytes(prev.embedding_f16), prev.embedding_model, int(prev.embedding_dim or 0))
                    else:
                        vectors_by_idx[idx] = (None, "", 0)

    model_field_names = {f.name for f in ChunkModel._meta.get_fields() if hasattr(f, "attname")}
    rows_to_create = []
    for i, sp in enumerate(clean_specs):
        v_bytes, v_model, v_dim = vectors_by_idx.get(i, (None, "", 0))
        row_kwargs: dict[str, Any] = {
            "entity_id": sp.entity_id,
            "entity_kind": sp.entity_kind,
            "block_id": sp.block_id,
            "block_type": sp.block_type,
            "chunk_index": sp.chunk_index,
            "title": sp.title,
            "heading_path": sp.heading_path,
            "url": sp.url,
            "published_year": sp.published_year,
            "term_ids": sp.term_ids,
            "key_facts": sp.key_facts,
            "content": sp.content,
            "content_hash": sp.content_hash,
            "embedding_model": v_model,
            "embedding_dim": v_dim,
            "embedding_f16": v_bytes,
        }
        if "source_key" in model_field_names:
            row_kwargs["source_key"] = sp.source_key
        if "visibility_scope" in model_field_names:
            row_kwargs["visibility_scope"] = sp.visibility_scope
        if "metadata" in model_field_names:
            row_kwargs["metadata"] = sp.metadata
        rows_to_create.append(ChunkModel(**row_kwargs))

    created_ids = _persist_chunk_rows(
        ChunkModel,
        rows_to_create,
        delete_filter=delete_filter,
        cfg=eff_cfg,
    )

    queued_async = 0
    if use_async_queue and created_ids:
        missing_count = sum(1 for r in rows_to_create if not r.embedding_f16)
        if missing_count > 0:
            q_rep = enqueue_missing_vector_batches(chunk_ids=created_ids, batch_size=24, max_batches=16)
            queued_async = int(q_rep.get("queued_chunks") or 0)

    return {
        "ok": True,
        "entity_id": clean_specs[0].entity_id,
        "source_key": clean_specs[0].source_key,
        "entity_kind": clean_specs[0].entity_kind,
        "chunks": len(rows_to_create),
        "embedded": newly_embedded,
        "queued_async_embed": queued_async,
        "vector_ready": sum(1 for r in rows_to_create if r.embedding_f16),
    }


def index_entity(
    entity: Any,
    *,
    embed: bool = True,
    force: bool = False,
    embedder: BaseEmbedder | None = None,
    batch_size: int = 2,
) -> dict[str, Any]:
    """Incrementally index a single `BaseEntity` subclass instance."""
    ChunkModel = conf.get_chunk_model()
    cfg = conf.knowledge_settings()
    if ChunkModel is None or not cfg.get("package_enabled"):
        return {"ok": False, "skipped": True, "reason": "knowledge_disabled"}

    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    if not getattr(real, "pk", None):
        return {"ok": False, "skipped": True, "reason": "unsaved_entity"}

    if not getattr(real, "active", True):
        removed = delete_entity_chunks(int(real.pk))
        return {"ok": True, "entity_id": int(real.pk), "chunks": 0, "embedded": 0, "removed": removed}

    specs = build_entity_chunks(real, cfg=cfg)
    return index_specs(
        specs,
        delete_filter={"entity_id": int(real.pk)},
        embed=embed,
        force=force,
        embedder=embedder,
        batch_size=batch_size,
        cfg=cfg,
    )


def rebuild_knowledge_index(
    *,
    entity_kinds: list[str] | None = None,
    embed: bool = True,
    force: bool = False,
    batch_size: int = 2,
) -> dict[str, Any]:
    """Rebuild the entire knowledge index across configured `Entity` models and optional `extra_sources_builder`."""
    t0 = time.perf_counter()
    cfg = conf.knowledge_settings()
    ChunkModel = conf.get_chunk_model(cfg=cfg)
    if ChunkModel is None:
        return {"ok": False, "error": "EDW_KNOWLEDGE['chunk_model'] не настроен."}

    domain_models = resolve_indexed_entity_models(cfg)
    allowed_kinds = (
        {k.strip().lower() for k in entity_kinds if k and str(k).strip()}
        if entity_kinds
        else None
    )
    active_embedder = get_embedder(cfg) if embed else NoopEmbedder()

    seen_entity_ids: set[int] = set()
    seen_source_keys: set[str] = set()
    entities_indexed = 0
    sources_indexed = 0
    total_chunks = 0
    newly_embedded = 0
    queued_async_total = 0
    vector_ready = 0

    # Preserve async batching until the end of rebuild so one bulk queue flush covers all chunks
    per_item_cfg = {**cfg, "async_pull_embed": False} if isinstance(active_embedder, PullWorkerEmbedder) else cfg
    per_item_embedder = NoopEmbedder() if isinstance(active_embedder, PullWorkerEmbedder) else active_embedder

    for kind, Model in domain_models:
        if allowed_kinds is not None and kind not in allowed_kinds:
            continue
        qs = Model.objects.filter(active=True).order_by("id")
        if hasattr(Model, "terms"):
            qs = qs.prefetch_related("terms")
        if hasattr(Model, "content_blocks"):
            qs = qs.prefetch_related("content_blocks")
        for obj in qs:
            seen_entity_ids.add(int(obj.pk))
            specs = build_entity_chunks(obj, cfg=per_item_cfg)
            res = index_specs(
                specs,
                delete_filter={"entity_id": int(obj.pk)},
                embed=embed and not isinstance(active_embedder, PullWorkerEmbedder),
                force=force,
                embedder=per_item_embedder,
                batch_size=batch_size,
                cfg=per_item_cfg,
            )
            if res.get("ok"):
                entities_indexed += 1
                total_chunks += int(res.get("chunks") or 0)
                newly_embedded += int(res.get("embedded") or 0)
                vector_ready += int(res.get("vector_ready") or 0)

    extra_builder = conf.resolve_callable(cfg.get("extra_sources_builder"))
    if extra_builder is not None:
        for group_key, raw_specs in extra_builder(entity_kinds=allowed_kinds, cfg=cfg) or []:
            if not group_key:
                continue
            seen_source_keys.add(str(group_key))
            res = index_specs(
                list(raw_specs),
                delete_filter={"source_key": str(group_key)},
                embed=embed and not isinstance(active_embedder, PullWorkerEmbedder),
                force=force,
                embedder=per_item_embedder,
                batch_size=batch_size,
                cfg=per_item_cfg,
            )
            if res.get("ok"):
                sources_indexed += 1
                total_chunks += int(res.get("chunks") or 0)
                newly_embedded += int(res.get("embedded") or 0)
                vector_ready += int(res.get("vector_ready") or 0)

    pruned = 0
    if allowed_kinds is None:
        writer = conf.resolve_callable(cfg.get("chunk_writer"))
        if writer is None:
            if domain_models:
                p_ent, _ = ChunkModel.objects.filter(entity_id__isnull=False).exclude(entity_id__in=seen_entity_ids).delete()
                pruned += int(p_ent)
            if extra_builder is not None:
                p_src, _ = ChunkModel.objects.filter(entity_id__isnull=True).exclude(source_key__in=seen_source_keys).delete()
                pruned += int(p_src)

    if pruned:
        bump_vector_index_generation()
    if embed and (isinstance(active_embedder, PullWorkerEmbedder) or bool(cfg.get("async_pull_embed", False))):
        q_rep = enqueue_missing_vector_batches(batch_size=32, max_batches=500)
        queued_async_total = int(q_rep.get("queued_chunks") or 0)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "ok": True,
        "entities_indexed": entities_indexed,
        "extra_sources_indexed": sources_indexed,
        "total_chunks": total_chunks,
        "newly_embedded": newly_embedded,
        "queued_async_embed": queued_async_total,
        "vector_ready_chunks": vector_ready,
        "pruned_orphan_chunks": int(pruned),
        "embedding_backend": active_embedder.backend_key,
        "embedding_model": active_embedder.model_name,
        "embedding_dim": active_embedder.dim,
        "embedder_online": active_embedder.is_available(),
        "pgvector_installed": detect_pgvector_installed(),
        "elapsed_ms": elapsed_ms,
    }


def get_knowledge_status(*, use_cache: bool = False) -> dict[str, Any]:
    """Return index health, chunk counts, vector coverage, and active backend diagnostics."""
    cache_key = "edw:kb:status:v1"
    if use_cache:
        cached = cache.get(cache_key)
        if isinstance(cached, dict) and "total_chunks" in cached:
            return cached

    cfg = conf.knowledge_settings()
    ChunkModel = conf.get_chunk_model(cfg=cfg)
    if ChunkModel is None:
        return {
            "enabled": False,
            "mode": "off",
            "public_ui_enabled": False,
            "total_chunks": 0,
            "vector_chunks": 0,
            "by_kind": {},
            "by_scope": {},
        }

    agg = ChunkModel.objects.aggregate(
        total=Count("id"),
        vec=Count("id", filter=Q(embedding_f16__isnull=False)),
        entities=Count("entity_id", distinct=True),
    )
    by_kind = {
        row["entity_kind"]: int(row["cnt"])
        for row in ChunkModel.objects.values("entity_kind").annotate(cnt=Count("id"))
    }
    model_fields = {f.name for f in ChunkModel._meta.get_fields() if hasattr(f, "attname")}
    by_scope: dict[str, int] = {}
    if "visibility_scope" in model_fields:
        by_scope = {
            row["visibility_scope"]: int(row["cnt"])
            for row in ChunkModel.objects.values("visibility_scope").annotate(cnt=Count("id"))
        }

    models_present = list(
        ChunkModel.objects.exclude(embedding_model="")
        .values_list("embedding_model", flat=True)
        .distinct()[:5]
    )
    embedder = get_embedder(cfg)
    embedder_online = embedder.is_available() if cfg.get("enabled") else False
    total = int(agg.get("total") or 0)
    vec = int(agg.get("vec") or 0)

    result = {
        "enabled": bool(cfg.get("enabled")),
        "mode": str(cfg.get("mode") or "off"),
        "public_ui_enabled": bool(cfg.get("public_ui_enabled")),
        "embedding_backend": embedder.backend_key if embedder_online else str(cfg.get("embedding_backend") or embedder.backend_key),
        "embedding_preset": str(cfg.get("embedding_preset") or "pro"),
        "embedding_model": embedder.model_name if embedder_online else (models_present[0] if models_present else str(cfg.get("embedding_model_name") or "")),
        "embedding_dim": int(embedder.dim or cfg.get("embedding_dim") or 0),
        "embedder_online": embedder_online,
        "pgvector_installed": detect_pgvector_installed(),
        "vector_engine": "pgvector_hnsw" if detect_pgvector_installed() else "float16_simd",
        "rust_accel_active": bool(
            _edw_accel is not None
            and hasattr(_edw_accel, "Float16VectorIndex")
            and bool(cfg.get("use_rust_accel", True))
        ),
        "total_entities": int(agg.get("entities") or 0),
        "total_chunks": total,
        "vector_chunks": vec,
        "vector_coverage_pct": round((vec / total) * 100.0, 1) if total > 0 else 0.0,
        "by_kind": by_kind,
        "by_scope": by_scope,
    }
    if use_cache and embedder_online:
        try:
            cache.set(cache_key, result, 30)
        except Exception:
            pass
    return result
