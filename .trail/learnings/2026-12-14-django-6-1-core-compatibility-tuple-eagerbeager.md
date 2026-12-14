---
title: Django 6.1 core compatibility tuple as_sql EdwConfig auto field and bulk 0.3.0a2
author: Eagerbeager
date: 2026-12-14
branch: mission/edw-modernize
id: l-985e0dd9
scope: repo
status: active
src: agent
touches:
  - INSTALL.md
  - README.md
  - README.ru.md
  - backend/edw/admin/mptt/tree.py
  - backend/edw/apps.py
  - backend/edw/models/expressions.py
  - backend/edw/models/sql/datastructures.py
  - backend/edw/patches/sql/compiler.py
  - backend/edw/templates/edw/admin/base_actions/_change_form.html
  - backend/edw/templates/edw/admin/terms/actions/update_terms_parent.html
---

## Decided
- Upgraded `django-edw` (`0.2.0`) to verified target runtime `Django 6.1.4` while declaring `"Django>=5.2,<6.2"` in `pyproject.toml` and updating InfLabs `djangorestframework-bulk` to `0.3.0a2` (`1c38f85f80d857cc5c8ce311e4bbe718acb46955`, `wheel_sha256: 5bf6247b7d95524c7f66fbfaae2a5cbe20411301c7db6e85f5c1847b0f870450`).
- Updated `CustomJoin.as_sql` (`backend/edw/models/sql/datastructures.py`) to return `tuple(params)` per the Django 6.0+ SQL compiler contract and prefer `compiler.quote_name` over deprecated `quote_name_unless_alias`.
- Pinned `EdwConfig.default_auto_field = 'django.db.models.AutoField'` in `backend/edw/apps.py`, replaced removed `javascript_catalog` with `JavaScriptCatalog.as_view(...)` in `backend/edw/admin/mptt/tree.py`, updated admin action templates to `<ol class="breadcrumbs">`, and removed the dead Django 1.11 `Subquery`/`OuterRef` fallback in `backend/edw/models/expressions.py`.

## Tried and ruled out
- Pinning an exact `Django==6.1.4` in `[project].dependencies` of `pyproject.toml`: ruled out because new downstream projects on `Django 6.1.x` must accept security patch releases (`6.1.5+`) without editing `django-edw` metadata, whereas exact SHA-256 locking belongs in `scripts/safety-inputs.json` and consumer runtime lockfiles.

## Watch out
- Django 6.0 changed the global default `DEFAULT_AUTO_FIELD` from `AutoField` to `BigAutoField`. Never remove `default_auto_field = 'django.db.models.AutoField'` from `EdwConfig`, or new Django 6.1 host projects will generate spurious `AlterField` migrations for `edw` tables (`Term`, `Notification`, `EntityNotification`).
