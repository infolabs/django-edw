---
title: "Analytical pivot and facet-counts actions, exact-match branch flag, and principal data-mart scope"
author: Eagerbeager
date: 2026-12-10
branch: mission/edw-modernize
id: l-3a4fe47c
scope: repo
status: active
src: agent
touches:
  - backend/edw/models/entity.py
  - backend/edw/models/mixins/term/semantic_rule.py
  - backend/edw/models/term.py
  - backend/edw/rest/serializers/data_mart.py
  - backend/edw/settings.py
  - backend/edw/signals/handlers/entity.py
  - backend/edw/views/entity.py
  - scripts/safety-test-inventory.json
---

## Decided
- Added `EntityViewSet.pivot` (`/edw/api/entities/pivot/`, `/edw/api/data-marts/<pk>/entities/pivot/`), `EntityViewSet.facet_counts`, `EDW_REST['data_mart_principal_scope']`, and `BaseTerm.SYSTEM_FLAGS[6] = ('exact_match', ...)` alongside the reusable `mcp/edw_mcp/` MCP server + `ui://edw-mcp/analytics.html` bundle.
- Preserved explicitly assigned `exact_match` ancestor terms in `invalidate_after_terms_set_changed` (`backend/edw/signals/handlers/entity.py`) and excluded non-direct `exact_match` ancestors from `_get_terms_ids` (`real_terms_ids` / `potential_terms_ids`) so UI facet dimming matches exact-match query semantics.

## Tried and ruled out
- Leaving `invalidate_after_terms_set_changed` as `[x.term.id for x in tree.values() if x.is_leaf]`: for downward-closed negative branches (`exact_match`), tagging an entity with both parent and child stripped the parent term during `m2m_changed`.
- Restricting `pivot` axes to `DataMart.terms`: roots intentionally omitted from `DataMart.terms` (such as disease dictionaries that would narrow an `AND` root selection) must still be queryable when authorized by `term_queryset_filter`.

## Watch out
- `BaseTerm.SYSTEM_FLAGS` is serialized into `BitField(flags=...)` in consuming apps' migrations (`edw_contracts` and `gogen_mdm`); adding a flag requires a matching zero-DDL `AlterField` migration in materialized Term apps so `makemigrations --check` stays clean.
