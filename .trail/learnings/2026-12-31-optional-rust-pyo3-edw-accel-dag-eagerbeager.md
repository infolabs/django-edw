---
title: Optional Rust PyO3 edw_accel DAG kernel and BitField Redis unpickle avoidance
author: Eagerbeager
date: 2026-12-31
branch: mission/edw-modernize
id: l-e1e9f4e9
scope: repo
status: active
src: agent
touches:
  - backend/edw/ai/compiler.py
  - backend/edw/models/entity.py
  - backend/edw/models/term.py
  - backend/edw/rest/analytics.py
  - backend/edw/rest/serializers/term.py
  - backend/edw/rest/similarity.py
  - backend/edw/settings.py
  - runtime_tests/test_edw_analytics.py
  - scripts/safety-test-inventory.json
---

## Decided
- Keep `django-edw` 100% pure-Python (`py3-none-any.whl`) and ship the native ontology similarity/routing kernel as an optional PyO3 `abi3-py312` + `rayon` crate in `rust/edw-core-rs` (`edw_accel`), auto-detected in `backend/edw/rest/similarity.py` (`try: import edw_accel`) with transparent Python fallback and `EDW_SEMANTIC_SIMILARITY['use_rust_accel']`.
- In `edw_accel::TermICIndex`, pre-sort each term's flattened ancestor slice in descending `(round(IC, 12), level, term_id)` MICA rank order alongside dense `[u64; W]` ancestor bitmasks so the first matching bit test in `q_anc_auth_bits` yields the exact multi-parent DAG MICA without scanning or intersecting full bitsets.
- Replace per-term Redis `Term` ORM unpickling in `EntityCharacteristicOrMarkGetter` (`backend/edw/models/entity.py`) and `BaseTerm.cached_decompress` (`backend/edw/models/term.py`) with lightweight plain-Python `_AttrTermNode` / `TermTreeInfo.deepcopy()` snapshots guarded by cross-worker cache generation tokens (`edw:term_attr_anc:gen:v1`, `edw:term_decompress:gen:v1`), and batch-preload `/terms/tree/` level-by-level in `_TermTreeRootSerializer`.

## Tried and ruled out
- Pickling `Term` ORM instances per ancestor lookup in Redis: every `django-bitfield` `BitHandler` carries `gettext_lazy` label proxies, causing thousands of `_lazy_proxy_unpickle` -> `django.utils.functional.lazy` calls (~900 ms CPU per similarity response).
- Passing `EntitySummarySerializer(model=ent_cls)` or `many=True` directly in `compute_entity_similar`: `EntitySummarySerializer` does not inherit `EntityDynamicMetaMixin`, and `many=True` wraps in `EntityBulkListSerializer` where `child.is_root` becomes `False`; reuse one `EntitySummarySerializer(ent, context=context)` per concrete `ent.__class__` with a shared `attributes_ancestors_local_cache` instead.

## Watch out
- Any new test in `runtime_tests/` must be added to `scripts/safety-test-inventory.json`.
- When `edw-accel` is pinned in `gogen-mdm-stand`, keep it in `locks/disease-runtime.lock` (`BASE_LOCK`) and `releasekit/kit.py` `WHEELS`, never in `standruntime/overlay.lock` (which `fetch_overlay.py` validates exclusively against public `pypi.org`).
