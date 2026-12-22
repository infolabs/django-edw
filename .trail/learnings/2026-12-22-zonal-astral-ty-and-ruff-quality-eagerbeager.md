---
title: Zonal Astral ty and ruff quality gate plus batch MPTT preloading and spill-free facet counts
author: Eagerbeager
date: 2026-12-22
branch: mission/edw-modernize
id: l-97cb06b7
scope: repo
status: active
src: agent
touches:
  - backend/edw/admin/customer/__init__.py
  - backend/edw/admin/customer/forms.py
  - backend/edw/admin/entity/__init__.py
  - backend/edw/admin/entity/widgets/dynamic_raw_id.py
  - backend/edw/admin/mptt/fields.py
  - backend/edw/admin/mptt/utils.py
  - backend/edw/admin/term/actions/update_terms_parent.py
  - backend/edw/ai/admin.py
  - backend/edw/ai/backends.py
  - backend/edw/ai/compiler.py
---

## Decided
- Added standalone root `ty.toml` and `ruff.toml` (outside `MANIFEST.in` and `[project].dependencies` so `django-edw` wheel hashes and locked stands are unaffected): strict 0-error checking on Zone A (`mcp/edw_mcp`, `backend/edw/ai`) and crash/import/signature bug checking across Zones B/C (`backend/edw/**`).
- `_preload_children_map(roots)` in `edw.ai.compiler` always fetches fresh `(pk, tree_id, lft, rght)` from DB for `roots` before issuing 1 batch MPTT subtree range query, cutting `compile_questions` from O(N) per-node SQL queries down to `<= 5` queries without breaking un-refreshed in-memory MPTT `Term` instances.
- `compute_entity_facet_counts` (`backend/edw/rest/analytics.py`) splits `exact_match` vs MPTT-range candidates in Python and uses `SELECT anc_id, COUNT(*) FROM (SELECT DISTINCT anc_id, entity_id ...)` without `CASE WHEN`, eliminating PostgreSQL 16's 12.5x row overestimate and `external merge Disk` temp-file sort spills.

## Tried and ruled out
- Trusting in-memory `(root.lft, root.rght)` in `_preload_children_map`: ruled out because `Term.objects.create(parent=root)` updates `root.rght` in SQL while leaving the caller's in-memory `root` instance with stale `rght = lft + 1`.

## Watch out
- Never bind `_` as a local unpack dummy variable inside modules that import `gettext_lazy as _` (caused `UnboundLocalError` in `compute_entity_facet_counts`).
