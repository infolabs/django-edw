---
title: Opt-in routing_breadth_damping and headless term-scope memoization in semantic_similar
author: Eagerbeager
date: 2026-12-23
branch: mission/edw-modernize
id: l-23a75997
scope: repo
status: active
src: agent
touches:
  - backend/edw/rest/similarity.py
  - backend/edw/settings.py
  - runtime_tests/test_edw_analytics.py
---

## Decided
- Added `routing_breadth_damping` (default `0.0` in `SEMANTIC_SIMILARITY_DEFAULTS`, opt-in via `EDW_SEMANTIC_SIMILARITY`) to `backend/edw/rest/similarity.py`: adds `routing_breadth_damping * s_query * math.log1p((s_cand - s_matched) / max(s_query, 1.0))` to the `mode='routing'` denominator while preserving `asymmetry_theta == 1.0` so focused specialists outrank overly broad generalists on equal slot coverage.
- Memoized `(auth_term_ids, profile_term_ids)` onto `ic_table._headless_term_scope` when `request is None and view is None` (keyed by `(term_queryset_filter, similarity_profile_term_filter)`), eliminating two full-table `Term` queries per programmatic `semantic_similar` call.

## Tried and ruled out
- Changing `MODE_THETA['routing']` away from `1.0` globally: ruled out because `asymmetry_theta == 1.0` is part of the `mode='routing'` REST contract and civic-dispatch (`jinn`) routing expects zero default breadth penalty unless `routing_breadth_damping > 0` is configured.
- Skipping `auth_terms_qs = authorized_active_terms(...)` construction on headless cache hits: ruled out because `resolve_authorized_term(..., auth_terms_qs, 'like_terms')` still needs the lazy `QuerySet` object when `like_terms` are passed.

## Watch out
- Always keep `auth_terms_qs` instantiated lazily above `_headless_term_scope` lookup so integer/string `like_terms` resolution works on warm cache hits.
