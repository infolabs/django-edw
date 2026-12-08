---
title: "Configurable EDW_REST policy hooks, multi-table related terms join, and strict DRF filter validation"
author: Eagerbeager
date: 2026-12-08
branch: mission/edw-modernize
id: l-ac41e97e
scope: repo
status: active
src: agent
touches:
  - backend/edw/models/entity.py
  - backend/edw/models/rest.py
  - backend/edw/rest/filters/decorators.py
  - backend/edw/rest/filters/entity.py
  - backend/edw/rest/filters/term.py
  - backend/edw/rest/routers.py
  - backend/edw/rest/serializers/data_mart.py
  - backend/edw/rest/serializers/entity.py
  - backend/edw/rest/serializers/term.py
  - backend/edw/rest/viewsets.py
---

## Decided
- Added `EDW_REST` configuration (`backend/edw/settings.py`) and `EdwConfigurableViewSetMixin` / `EdwAPIRootView` (`backend/edw/rest/viewsets.py`, `backend/edw/rest/routers.py`, `backend/edw/urls/__init__.py`) so host projects can enforce `read_only`, toggle `auth/` and `rebuild` URLs, set `authentication_classes`, `default_permission_classes`, `renderer_classes`, `cache_control`, `allowed_entity_models`, and scope querysets via `data_mart_queryset_filter`, `term_queryset_filter`, and `entity_queryset_filter`.
- Added `EDW_ENTITY_ATTRIBUTES['use_additional_characteristics_or_marks']` (`True` by default) to skip `AdditionalEntityCharacteristicOrMarkModel` queries on least-privilege DB roles.
- Fixed `BaseEntityQuerySet.get_related_terms_ids()` (`backend/edw/models/entity.py`) for Django 5.2 + PostgreSQL 16 + multi-table inheritance by resolving the actual FK column on `self.model.terms.through` and annotating `__edw_entity_pk=models.F('pk')` instead of assuming `id` / `entity_id`.
- Fixed `EntityCharacteristicOrMarkGetter._get_attributes()` so `_get_no_attribute_ancestor(term)` only replaces `term` when the ancestor lies strictly inside `attr0`'s MPTT subtree (`lft > attr0.lft and rght < attr0.rght`), preserving leaf characteristic terms (e.g. sex/age-cohort leaves).
- Updated `get_from_underscore_or_data` (`backend/edw/rest/filters/decorators.py`) to re-raise `ValidationError({var_name: exc.detail})` on DRF `Request` objects instead of silently falling back to the unfiltered default, while keeping non-DRF callers (Django Admin) tolerant.
- Extended `RESTOptions` (`ordering_fields`), `EntityOrderingFilter` (strips `RESTMeta.exclude` and honors `ordering_fields`), `EntityCommonSerializer` (`get_entity_name(context)` hook), and `TermTreeSerializer` / `DataMartTreeSerializer` (bypass shared global ring-buffer cache when queryset filters are active; `?depth=` alias).

## Tried and ruled out
- Caching `TermQuerySet` / `DataMartQuerySet` in global ring-buffer cache when `term_queryset_filter` / `data_mart_queryset_filter` is active: `.filter(pk__in=...)` resets `_cache_key`, causing `.active()` to collide on `"term:actv"` across tree levels and trigger `RecursionError` in `TermTreeSerializer`.
- Returning `405` in `EdwConfigurableViewSetMixin.dispatch` before running auth/view permissions or after full `APIView.initial`: before auth hides `401`/`403`, while after `initial` triggers `EntityViewSet.check_permissions` reading `request.data` (`415` on empty `PUT`). Authenticating and checking view-level `get_permissions()` directly before `405` satisfies both.

## Watch out
- Any new test in `runtime_tests/` must be registered in `scripts/safety-test-inventory.json` (`check_safety_env.py junit` enforces an exact test inventory), and reproducible wheel builds must use `SOURCE_DATE_EPOCH=1792847103` with the pinned `backend/edw/static/edw/js/bundle.js`.
