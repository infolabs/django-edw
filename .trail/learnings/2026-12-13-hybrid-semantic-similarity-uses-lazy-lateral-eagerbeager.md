---
title: Hybrid semantic similarity uses lazy LATERAL top-N and non-empty entities_types cache check
author: Eagerbeager
date: 2026-12-13
branch: mission/edw-modernize
id: l-38dfcb33
scope: repo
status: active
src: agent
touches:
  - README.md
  - README.ru.md
  - backend/edw/models/entity.py
  - backend/edw/settings.py
  - backend/edw/signals/handlers/entity.py
  - backend/edw/views/entity.py
  - docs/en/mcp-graft-for-edw.md
  - docs/en/rest-analytics-and-security.md
  - docs/ru/mcp-graft-for-edw.md
  - docs/ru/rest-analytics-and-security.md
---

## Decided
- `BaseEntityQuerySet.semantic_similar` (`backend/edw/rest/similarity.py`) uses an adaptive two-regime PostgreSQL 16 Phase-1 planner: bounded scope probe (`LIMIT 2049`) runs direct `UNIQUE(entity_id, term_id)` scans for small DataMarts (e.g. 25-expert routing in ~3.2 ms), while large corpora (`> 2048` entities) materialize descending `ranked_agg` over `Index Only Scan` + WAND posting budget (`phase1_max_postings=25000`) and filter lazily via `CROSS JOIN LATERAL (... LIMIT 1) ... LIMIT pool_size` (~24.4 ms p50 on 1M entities / 7.64M edges).
- `BaseEntity.get_entities_types()` checks `if not entities_types or not from_cache:` so resetting `EntityModel._entities_types_cache = {}` never leaves `DataMart.entities_model` stuck on base `Entity`.
- `compute_entity_similar` resolves `source_entity.entity_name` through `get_entity_name(context)` to preserve Zero-PII serializer context rules.

## Tried and ruled out
- Filtering `WHERE agg.entity_id IN ({entity_sql})` before `ORDER BY ... LIMIT 100` forced PostgreSQL 16 to probe `entity_pkey` (and `NOT EXISTS` subqueries) across all ~43,000 matched postings (~128–220 ms) instead of stopping after ~100 top-ranked candidates.
- Stripping terms by `external_tagging_restriction` in Tier-1 `TermICTable` was ruled out because MDM ontologies (`hpo`, `orphan-diseases`) set `external_tagging_restriction` on clinical trees; operational status stripping belongs in `EDW_REST['similarity_profile_term_filter']`.

## Watch out
- `EntityViewSet.filter_queryset` mutates `query_params` with `setdefault('limit', str(data_mart.limit))`, turning `data_mart.limit = None` into `'None'`; capture explicit `request.query_params.get('limit')` before calling `view.filter_queryset(...)`.
