---
title: Optional Rust Float16VectorIndex and SurfaceAutolinker in edw_accel 0.3.0
author: Eagerbeager
date: 2026-12-31
branch: mission/edw-modernize
id: l-9bf57a67
scope: repo
status: active
src: agent
touches:
  - backend/edw/knowledge/embedders.py
  - backend/edw/knowledge/indexer.py
  - backend/edw/knowledge/retriever.py
  - backend/edw/settings.py
  - runtime_tests_ai/test_edw_knowledge.py
  - rust/edw-core-rs/Cargo.lock
  - rust/edw-core-rs/Cargo.toml
  - rust/edw-core-rs/README.md
  - rust/edw-core-rs/pyproject.toml
  - rust/edw-core-rs/src/lib.rs
---

## Decided
- Extended `rust/edw-core-rs` (`edw_accel 0.3.0`, PyO3 `abi3-py312` + `rayon`) with two publisher/RAG kernels while keeping `django-edw` and `edw-publisher` pure-Python (`py3-none-any`):
  1. `Float16VectorIndex` and `batch_cosine_f16` (`rust/edw-core-rs/src/vector.rs`) wired into `backend/edw/knowledge/{embedders,indexer,retriever}.py` with cross-worker Redis generation key `edw:kb:vec_gen:v1` plus `(count, max_id)` guard, eliminating 10–40 MB PostgreSQL TOAST `BYTEA` transfers per Hybrid RAG query and raising `find_semantic_crosslink_candidates` capacity from `500` to `10,000` entities.
  2. `SurfaceAutolinker` (`rust/edw-core-rs/src/autolink.rs`) implementing a single-pass Aho-Corasick DFA + HTML forbidden-tag state machine for `edw_publisher.gardener`, raising `build_live_surface_catalog` publication capacity from `300` to `50,000` with lazy regex compilation (`_CatalogEntryDict`).
- Added `PublicationMixin.prefetch_summary_extra` (`edw_publisher/models/publication.py`) to batch-prefetch `terms`, `entityimage_set__image`, and `redirect-url` characteristics across summary card pages.

## Tried and ruled out
- Using `COPY django-edw/rust/edw-core-rs/dist/*.whl` directly in `Dockerfile.ope`: ruled out because `dist/` is gitignored and breaks clean clones without prebuilt wheels; instead `COPY django-edw/rust/edw-core-rs /tmp/edw-core-rs` always succeeds and conditionally runs `pip install --no-index --find-links=/tmp/edw-core-rs/dist edw-accel` when a matching wheel is present.

## Watch out
- Always bump `edw:kb:vec_gen:v1` via `bump_vector_index_generation()` whenever `KnowledgeChunk` vectors are updated in place (`apply_embedded_chunk_vectors`, `_persist_chunk_rows`, `delete_entity_chunks`, `delete_source_chunks`).
