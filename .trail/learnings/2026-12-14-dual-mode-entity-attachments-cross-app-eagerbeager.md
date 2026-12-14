---
title: "Dual-mode Entity attachments, cross-app deferred ForeignKeyBuilder, and grace-window retraction"
author: Eagerbeager
date: 2026-12-14
branch: mission/edw-modernize
id: l-552008df
scope: repo
status: active
src: agent
touches:
  - README.md
  - README.ru.md
  - backend/edw/deferred.py
  - backend/edw/rest/permissions.py
  - backend/edw/rest/serializers/filer_fields.py
  - backend/edw/rest/serializers/related/data_mart_image.py
  - backend/edw/rest/serializers/related/entity_file.py
  - backend/edw/rest/serializers/related/entity_image.py
  - backend/edw/settings.py
  - backend/edw/urls/rest_api.py
---

## Decided
- Implemented dual-mode (`public` | `protected` | `hybrid`) `EntityFile` & `EntityImage` attachments in `backend/edw/views/related/attachment_mixin.py`, `backend/edw/rest/serializers/filer_fields.py`, and `backend/edw/rest/serializers/attachment_validators.py` (magic-byte & OpenXML `.docx` / ODF `.odt` container validation, `/download/?inline=1` with `SAMEORIGIN`/`nosniff`/`private, no-store`/`CSP`, `/preview/` text extraction, `IsFilerFileOwnerOrReadOnly` `attachments_delete_grace_seconds`, and `cleanup_orphan_filer_object`).
- Extended `ForeignKeyBuilder` (`backend/edw/deferred.py`) with `_materialized_apps` and `_resolve_target_ref` so concrete attachment models in a secondary app (e.g. `standweb.EntityFile`) resolve deferred foreign keys to `BaseEntity` materialized in `EDW_APP_LABEL` (`gogen_mdm.Entity`).

## Tried and ruled out
- Unqualified `deferred.ForeignKey('BaseEntity')` target strings when the concrete `BaseEntityFile` subclass lives in a different Django `app_label` than `EDW_APP_LABEL`: Django resolved `'Entity'` inside the host subclass's `app_label` instead of `EDW_APP_LABEL`.
- Leaving `data_mart_image` router registration without an explicit `basename='data-mart-image'`: DRF nested/router lookup collided when multiple viewsets shared related model metadata.

## Watch out
- `README.md` is embedded into wheel `METADATA` by `pyproject.toml`, so always finalize `README.md` edits and commit before running the final reproducible `scripts/check_safety.sh` wheel build whose SHA-256 is pinned downstream.
