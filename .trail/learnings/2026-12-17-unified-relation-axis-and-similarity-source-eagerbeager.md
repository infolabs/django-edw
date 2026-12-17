---
title: Unified relation axis and similarity_source_extra_terms hook in semantic_similar
author: Eagerbeager
date: 2026-12-17
branch: mission/edw-modernize
id: l-3e6ec0c4
scope: repo
status: active
src: agent
touches:
  - backend/edw/rest/similarity.py
  - backend/edw/settings.py
  - runtime_tests/test_edw_analytics.py
  - scripts/safety-inputs.json
  - scripts/safety-test-inventory.json
---

## Decided
- Assigned `self.axis_id[v_id] = rel_tid` on all virtual `EntityRelation` leaf nodes (`backend/edw/rest/similarity.py`) and added relation parent axes to `query_axes_set` so comorbid candidate targets under multi-tree classifications always contribute excess penalty in `axis_scoped_excess`.
- Added `EDW_REST['similarity_source_extra_terms']` hook (`backend/edw/settings.py`, `backend/edw/rest/similarity.py`) to supply dynamic query terms (such as unreviewed AI preannotations) for `similar_to` without mutating `Entity.terms`.

## Tried and ruled out
- Setting `self.axis_id[v_id] = self.axis_id[primary_p]` from `parent_tids[0]`: when multi-parent target entities (e.g. Orphanet diseases tagged under both `orphan-diseases` and `clinical-sections`) tied or shifted top-IC parents across trees, comorbid second diagnoses landed on a different `axis_id` and escaped `axis_scoped_excess` (`s_cand == s_matched -> 100%`).

## Watch out
- Always register new `runtime_tests/test_*.py` test functions in `scripts/safety-test-inventory.json`.
