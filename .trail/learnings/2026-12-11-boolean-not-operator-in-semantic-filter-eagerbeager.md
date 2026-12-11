---
title: "Boolean NOT operator in semantic filter, DataMart.exclude_terms, and edw_mcp"
author: Eagerbeager
date: 2026-12-11
branch: mission/edw-modernize
id: l-8764e50c
scope: repo
status: active
src: agent
touches:
  - backend/edw/models/data_mart.py
  - backend/edw/models/entity.py
  - backend/edw/models/mixins/term/semantic_rule.py
  - backend/edw/models/term.py
  - backend/edw/rest/filters/entity.py
  - backend/edw/rest/serializers/term.py
  - backend/edw/signals/handlers/data_mart.py
  - backend/edw/tests/contract/test_datamart_contract.py
  - backend/edw/views/term.py
  - mcp/edw_mcp/client.py
---

## Decided
- Implemented boolean exclusion (`NOT`) as a first-class expression node `SemanticNode('not', q=...)` (`backend/edw/models/mixins/term/semantic_rule.py`) rather than a 4th `Term.semantic_rule` folder type, preserving `OR`/`XOR`/`AND` folder invariants.
- Multiple negated terms merge by De Morgan's law in `semantic_and()` and compile in `BaseEntityQuerySet._apply_semantic_expression()` (`backend/edw/models/entity.py`) into a single `~Exists(...)` (`Hash Anti Join`) subquery alongside positive CNF semi-joins.
- Added `BaseTerm.cached_expand_excluded_term_ids()` (`backend/edw/models/term.py`): excluding a normal branch excludes the term and all active descendants, whereas excluding a term with `system_flags.exact_match` (`exact_match == True`) excludes strictly `term_id == pk`.
- Added `BaseDataMart.exclude_terms` M2M + `active_exclude_terms_ids`, REST `exclude_terms` filter + signed `-term_id` in `terms` (both fail-closed against `term_queryset_filter`), and `!`/`-` prefix + `exclude_terms` support in `edw_mcp`.

## Tried and ruled out
- Setting `_has_semantic_filters = True` when a query has only negative exclusions (`pos_expression is None`): `BaseEntityQuerySet.get_related_terms_ids()` treats `_has_semantic_filters=True` with an empty positive `tree` as an empty facet boundary and returns `[]`. Keep `_has_semantic_filters = bool(pos_expression is not None)` so pure-exclusion queries filter via `~Exists(...)` while keeping facets accurate.
- Passing negative IDs directly into `_TermTreeRootSerializer.get_selected_terms()` without `abs(pk)`: `/terms/tree/?selected=51,-52` needs `[abs(pk) for pk in self.selected if pk != 0]` so ancestor branches auto-expand to excluded nodes too.

## Watch out
- Every excluded term ID or slug in `EntityFilter` (`backend/edw/rest/filters/entity.py`) must pass `term_queryset_filter` (`candidate_ids.issubset(scoped_ids)`) identically to positive terms; skipping authorization on exclusions would leak term existence via differential entity counts.
- `TermViewSet._delete_effect_is_allowed` (`backend/edw/views/term.py`) must include `DataMartModel.materialized.exclude_terms.through` alongside `terms.through` to satisfy the R4 delete-effect allowlist contract.
