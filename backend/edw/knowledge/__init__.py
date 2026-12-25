"""Ontology-Grounded Hybrid RAG & Semantic Knowledge Search for `django-edw` (`edw.knowledge`).

Combines PostgreSQL 16 Full-Text Search (`russian` + `simple`), strict word-boundary
token/CURIE/acronym matching, EDW boolean DataMart filtering (`OR / XOR / AND / NOT`),
Zero-PII scrubbers (`edw.ai.scrubbers`), and local ONNX `float16` dense embeddings
(`HttpEmbedder` -> `OnnxEmbedder` -> `PullWorkerEmbedder` -> `NoopEmbedder`) fused via
Anchored Reciprocal Rank Fusion (RRF).

Uses lazy `__getattr__` (like `edw.ai`) so standalone ML worker processes
(`python -m edw.ai.pull_worker --embed-model-dir ...` and `python -m edw.knowledge.serve`)
import `edw.knowledge.embedders` without requiring Django or Django REST Framework.
"""
from __future__ import annotations

_LAZY_SUBMODULE_EXPORTS: dict[str, str] = {
    "ChunkSpec": "chunker",
    "build_entity_chunks": "chunker",
    "strip_html_clean": "chunker",
    "get_chunk_model": "conf",
    "is_enabled": "conf",
    "knowledge": "conf",
    "knowledge_settings": "conf",
    "register_domain_settings_provider": "conf",
    "delete_entity_chunks": "indexer",
    "delete_source_chunks": "indexer",
    "get_knowledge_status": "indexer",
    "index_entity": "indexer",
    "index_specs": "indexer",
    "rebuild_knowledge_index": "indexer",
    "BaseKnowledgeChunk": "models",
    "BaseKnowledgeChunkCore": "models",
    "KnowledgeChunkCoreModel": "models",
    "KnowledgeChunkModel": "models",
    "functional_fts_tsvector_sql": "models",
    "find_semantic_crosslink_candidates": "retriever",
    "search_knowledge": "retriever",
    "connect_knowledge_signals": "signals",
    "suspend_knowledge_signals": "signals",
}


def __getattr__(name: str):
    mod_name = _LAZY_SUBMODULE_EXPORTS.get(name)
    if mod_name is not None:
        from importlib import import_module

        mod = import_module(f"{__name__}.{mod_name}")
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = sorted(_LAZY_SUBMODULE_EXPORTS.keys())
