---
title: Modernize EntityQuerySet group_by and alike on Django 5 ORM
author: Eagerbeager
date: 2026-12-13
branch: mission/edw-modernize
id: l-65e913fa
scope: repo
status: active
src: agent
touches:
  - README.md
  - README.ru.md
  - backend/edw/models/entity.py
  - backend/edw/models/rest.py
  - backend/edw/rest/analytics.py
  - backend/edw/rest/filters/entity.py
  - backend/edw/rest/serializers/entity.py
  - backend/edw/tests/contract/test_query_contract.py
  - backend/edw/views/entity.py
  - docs/en/mcp-graft-for-edw.md
---

## Decided
- Implemented `BaseEntityQuerySet.group_by(*fields)` and `alike(pk, *fields)` in `backend/edw/models/entity.py` using pure Django 5.2 ORM `Subquery` + `OuterRef` (`Count('pk', distinct=True)` for `group_size`, synthetic `__singleton__:<pk>` fallback for null/empty group keys, and `(_group_rep_priority ASC, created_at DESC, pk DESC)` representative ordering).
- Track original unresolved annotation kwargs/args in `BaseEntityQuerySet._unresolved_annotations` across `annotate()` and `_clone()`, and re-apply them onto `outer_qs` inside `group_by()` so joined child/related table annotations (such as `get_summary_annotation`) re-establish their `LEFT OUTER JOIN` clauses on the outer query.
- Exposed declarative `RESTMeta.group_by_modes` / `prepare_group_by_queryset` across `/entities/`, `/entities/pivot/`, `/entities/facet-counts/`, and `edw_mcp` (`group_by`, `alike`, and `expand_group_by` in `edw_tag_entities`).

## Tried and ruled out
- Legacy Django 1.9 `extra(where=...)` SQL injection and `query.where_class()` in `alike()`: `Query.where_class` was removed in Django 5 (`type(lookup_qs.query.where)()` must be used instead), and raw `extra()` breaks under polymorphic joins and modern query cloning.
- Copying already-resolved `self.query.annotations` (`Col("child_table", ...)`) directly onto a fresh `outer_qs` in `group_by()`: skips `Query.names_to_path` join creation and triggers `psycopg2.errors.UndefinedTable: missing FROM-clause entry for table` whenever summary/aggregation annotations reference related or polymorphic child tables.

## Watch out
- `pyproject.toml` embeds `README.md` into wheel `METADATA`, so always update and commit `README.md` before building a pinned `django_edw` wheel for downstream lockfiles.
