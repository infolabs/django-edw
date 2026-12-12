---
title: "Managed REST CRUD write backend hooks, EdwBulkSafeMetadata, and edw_mcp write tools"
author: Eagerbeager
date: 2026-12-12
branch: mission/edw-modernize
id: l-157532dc
scope: repo
status: active
src: agent
touches:
  - README.md
  - README.ru.md
  - docs/en/mcp-graft-for-edw.md
  - docs/en/rest-analytics-and-security.md
  - docs/ru/mcp-graft-for-edw.md
  - docs/ru/rest-analytics-and-security.md
  - mcp/README.md
  - mcp/README.ru.md
  - backend/edw/settings.py
---

## Decided
- Added granular `EDW_REST` write configuration (`resource_read_only`, `resource_permission_classes`, `write_backend`) in `backend/edw/settings.py` and `backend/edw/rest/viewsets.py` (`rest_resource_name = 'data_mart' | 'term' | 'entity'`), allowing least-privilege PostgreSQL hosts to keep zero direct table-write grants on the web DB role while routing `create`, `update`, `partial_update`, `destroy`, `bulk_update`, `partial_bulk_update`, and `bulk_destroy` through a custom `write_backend.handle_write(...)`.
- Added `EdwBulkSafeMetadata(SimpleMetadata)` on `BaseModelViewSet` because DRF's default `SimpleMetadata.determine_actions` unconditionally calls `view.get_object()` whenever `PUT` is allowed, crashing on `BulkModelViewSet` collection routes (`/edw/api/data-marts/`, `/edw/api/terms/`, `/edw/api/entities/`) where `PUT` represents collection `bulk_update` without a URL `pk`.
- Extended `DataMartDetailSerializer` (`backend/edw/rest/serializers/data_mart.py`) with writable `active`, `limit`, `terms_paths`, `exclude_terms`, `exclude_terms_paths`, `relations_spec`, and read-only `relations_detail`.
- Added 4 universal MCP write tools in `mcp/edw_mcp/tools.py` (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities`), gated on registration by `EDW_MCP_ALLOW_WRITES` (`1` default, `0` hides mutating tools from `tools/list`).

## Tried and ruled out
- Using `"active_terms_ids"` as the `PATCH` wire field in `edw_tag_entities`: `EntityDetailSerializerBase` exposes `"active_terms_ids"` as read-only (`terms_ids` is the writable `PrimaryKeyRelatedField`), so `edw_tag_entities` reads `terms_ids` (falling back to `active_terms_ids`) and writes `"terms_ids"`.

## Watch out
- Remember `AndRuleFilterMixin` ignores direct leaf children of an `AND_RULE` container (`for x in term_info if not x.is_leaf`): when creating custom filterable tags via `edw_manage_term` under an `AND` root (such as `stand-themes`), always create an `OR`/`XOR` axis folder first and create leaf tags inside that folder.
