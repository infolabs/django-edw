---
title: "Ontological S1 compiler breadcrumbs, term attributes, exact_match, and safe metadata state"
author: Eagerbeager
date: 2026-12-22
branch: mission/edw-modernize
id: l-293d650a
scope: repo
status: active
src: agent
touches:
  - backend/edw/ai/compiler.py
  - backend/edw/ai/coprocessor.py
  - backend/edw/ai/service.py
  - backend/edw/ai/state.py
  - backend/edw/static/edw/admin/modern/entity_term_tree.js
  - runtime_tests_ai/test_edw_ai.py
---

## Decided
- `edw.ai.compiler` passes full MPTT ancestor chains (`Корень › Раздел › Подраздел`, stripping technical top-level `Тематическая модель`) across `flat`, `cascade`, and `hybrid_rerank` (`build_ancestor_breadcrumbs`), traverses up to `max_depth=6` in `flat`, defers nested `AND_RULE` (and nested `XOR_RULE` inside `OR_RULE`) subfolders instead of collapsing them into a single choice slot, skips pure `is_relation` terms and valueless scalar `is_characteristic` leaf keys, and preserves accepted ancestors with `system_flags.exact_match` (`64`) in `normalize_mptt_specificity`.
- `edw.ai.state.collect_entity_edw_metadata_lines` enriches S1 `state` (saved entities and live Admin drafts) with `AdditionalEntityCharacteristicOrMark`, read-only systemic (`external_tagging_restriction`) characteristic/mark facets, and `EntityRelation` edges scoped through `EDW_REST["entity_queryset_filter"]`, passing everything through `scrub_state`.

## Tried and ruled out
- Putting ancestor breadcrumbs inside the first `«...»` span of `noul` / `polarity_choice` prompts or appending shared top-folder ancestors to `choice_multi` `slot.descriptions[tid]`: ruled out because `StubBackend._extract_quoted_target` reads the first `«([^»]+)»` span, and shared ancestor stems in `slot.descriptions` inflate sibling lexical overlap equally in `decode()`.
- Skipping any leaf term with `is_characteristic`: ruled out because enumerated characteristic folders (e.g. `Клинические разделы` in GoGen MDM) propagate `is_characteristic` onto child value terms; only leaf terms with `is_characteristic` (and without `is_mark`) whose parent lacks `is_characteristic` are valueless scalar keys.

## Watch out
- Never include editable working terms in `collect_entity_edw_metadata_lines` (that leaks target labels into S1 `state`), and always resolve `EntityRelation` targets via `_scoped_entity_queryset` so restricted polymorphic tables (like `PhenotypeObservation` under `mdm_web`) are never queried.
