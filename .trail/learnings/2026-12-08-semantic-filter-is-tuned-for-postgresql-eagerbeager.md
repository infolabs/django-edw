---
title: Semantic filter is tuned for PostgreSQL by benchmark on a 1M-entity dataset
author: Eagerbeager
date: 2026-12-08
branch: mission/edw-modernize
id: l-dfe730e5
scope: repo
status: active
src: agent
touches:
  - backend/edw/apps.py
  - backend/edw/models/entity.py
  - backend/edw/models/mixins/term/semantic_rule.py
  - backend/edw/models/rest.py
  - backend/edw/models/sql/datastructures.py
  - backend/edw/models/term.py
  - backend/edw/rest/filters/decorators.py
  - backend/edw/rest/filters/entity.py
  - backend/edw/rest/filters/term.py
  - backend/edw/rest/pagination.py
---

## Decided
- EDW is PostgreSQL-only. `get_related_terms_ids` is one `SELECT DISTINCT term_id ... WHERE entity_id IN (<selection>) [AND term_id IN (<boundary>)]`; the MySQL keyset chunking, `force_index` (now a no-op) and the `_entities_count` paginator plumbing are gone (facets mart 2.7 s -> ~0.15-0.2 s on 1M entities / 7.7M links).
- `semantic_filter` builds a `SemanticNode` expression (`make_expression`); up to `EDW_SEMANTIC_FILTER['cnf_limit']` (16) CNF clauses it emits the same chain of EXISTS as before (PostgreSQL semi joins), above it compiles the expression as is (OR over AND profile: 27 EXISTS / 4.8 s -> 10 EXISTS / ~0.43 s).
- Non-leaf selected terms filter by `term_id IN (ids)`; the active descendant ids are preloaded once per tree in `BaseTerm.decompress` (`_preload_active_descendants_ids`) and cached with `cached_decompress`.
- A `(term_id, entity_id)` index on the `Entity.terms` through table is added by `edw.models.migration_operations.entity_terms_term_index` (auto-created M2M cannot declare `Meta.indexes`): Index Only Scan, facets ~2x faster.
- `EDW_REST['term_facets']` / `?facets=false` skip facet computation; `edw.W001` warns about a process-local cache when `DEBUG` is off.

## Tried and ruled out
- MPTT range (`term__tree_id/lft`) inside the EXISTS: forces a hash join over the whole link table (list 38 ms -> 212 ms, facets 140 -> 374 ms on 1M); reverted to preloaded IN lists.
- Facets as EXISTS per boundary term (semijoin) and OR branches as `pk IN (subquery)`: both slower than DISTINCT / plain EXISTS in the benchmark.
- Composite indexes on `entityrelation` (from/to, term): no measurable gain; not added.

## Watch out
- Benchmark kit (scratch, not in repo): dedicated `edw-bench-db` container, `bench.sh up|seed|run|explain`; always compare variants on the same DB state, plans flip after ANALYZE.
