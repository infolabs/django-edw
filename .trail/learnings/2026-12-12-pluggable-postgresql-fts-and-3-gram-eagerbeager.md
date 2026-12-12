---
title: Pluggable PostgreSQL FTS and 3-gram search backend replacing legacy Haystack
author: Eagerbeager
date: 2026-12-12
branch: mission/edw-modernize
id: l-be22cabb
scope: repo
status: active
src: agent
touches:
  - backend/edw/management/commands/update_index_max_window.py
  - backend/edw/models/migration_operations.py
  - backend/edw/search/__init__.py
  - backend/edw/search/classify.py
  - backend/edw/search/engines.py
  - backend/edw/search/filters.py
  - backend/edw/search/indexes.py
  - backend/edw/search/routers.py
  - backend/edw/search/serializers.py
  - backend/edw/search/views.py
---

## Decided
- Replaced unmaintained `django-haystack` / `drf-haystack` modules in `backend/edw/search/` with stdlib/Django-native `edw.search` (`PostgresSearchBackend` using built-in `pg_catalog` weighted RU/EN `tsvector`, `websearch_to_tsquery`, prefix `to_tsquery(':*')`, `ts_rank`, `translate(..., 'Ёё', 'ее')`, and bounded 3-gram typo recovery; plus `SqliteFallbackSearchBackend`), wired via `EDWTermSearchFilter` (`TermViewSet`), `EDWEntitySearchFilter` (`EntityViewSet`), and `term_fts_index` (`edw.models.migration_operations`).

## Tried and ruled out
- Single `word.replace('е', 'ё')` for Russian `ё` expansion: replaces all `'е'` vowels simultaneously (`'бехтерева' -> 'бёхтёрёва'`); use single-position `_yo_variants` instead.
- Combining multi-token M2M term predicates in one `.filter(tok1 & tok2)`: forces one joined `Term` row to match all tokens simultaneously instead of matching distinct terms attached to the same entity.

## Watch out
- `EDWTermSearchFilter` and `EDWEntitySearchFilter` must remain no-ops on write/destroy actions (`bulk_destroy`, etc.) so E9/R1 explicit collection-delete scope invariants stay intact, and any new `runtime_tests/` function must be listed in `scripts/safety-test-inventory.json`.
