---
title: "EntityRelation pivot axes, facet target buckets, and rel_targets filter"
author: Eagerbeager
date: 2026-12-17
branch: mission/edw-modernize
id: l-785b2354
scope: repo
status: active
src: agent
touches:
  - backend/edw/rest/analytics.py
  - backend/edw/rest/filters/entity.py
  - mcp/edw_mcp/client.py
  - mcp/edw_mcp/tools.py
  - mcp/tests/test_edw_mcp.py
  - runtime_tests/test_edw_analytics.py
  - scripts/safety-test-inventory.json
---

## Decided
- Extended `compute_entity_pivot` and `compute_entity_facet_counts` (`backend/edw/rest/analytics.py`) to treat childless `is_relation` terms (`Term.attributes.is_relation`, e.g. `responsible-doctor`, `diagnosed-disease`) as first-class analytical axes (`is_relation_axis: True`, `bucket_semantics: 'overlapping'`), supporting 1D relation pivots, all four 2D combinations (`Term × Term`, `Relation × Term`, `Term × Relation`, `Relation × Relation`), top-level `is_relation` entity counts, and `parent=<relation_slug>` target bucket expansion (`path: "<rel_path>/<entity_id>"`, `is_relation_target: True`, labeled via `similarity_relation_target_labels` hook with `entity_name` fallback).
- Added `rel_targets` (`<rel_term_id_or_slug>:<target_entity_id>`, with `!`/`-` NOT exclusion, OR within the same relation term, AND across distinct relation terms) in `EntityFilter.filter_rel_targets` (`backend/edw/rest/filters/entity.py`), and exposed `subj`, `rel_targets`, `date_from`, `date_to`, and virtual `<relation_slug>/<entity_id>` filter tokens across `edw_pivot`, `edw_datamart_map`, and `edw_query_entities` (`mcp/edw_mcp/client.py`, `mcp/edw_mcp/tools.py`) using strictly single-type JSON Schema fields.

## Tried and ruled out
- Materializing separate child `Term` rows for every dynamic `EntityRelation` target (hundreds of diseases or doctors): this duplicates relational FKs in the ontology tree and creates sync drift whenever entities are added or renamed.
- Union JSON Schema types (`"type": ["string", "integer"]`) for `subj` or `rel_targets`: `@deepseek-ai/dsh-tools` rejects union types at MCP startup.

## Watch out
- `filter_rel_targets` must validate both the relation `Term` against `authorized_active_terms` and target `to_entity_id` values against `entity_queryset_filter` so domain/tenant boundaries are enforced even on negative (`!rel:id`) clauses.
- Update `scripts/safety-test-inventory.json` whenever adding tests under `runtime_tests/`.
