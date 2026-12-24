---
title: Keep portal_gold entity-disjoint in replay distillation and benchmark QInt8 ONNX without nice starvation
author: Eagerbeager
date: 2026-12-24
branch: mission/edw-modernize
id: l-1da82a90
scope: repo
status: active
src: agent
touches:
  - README.md
  - README.ru.md
  - backend/edw/ai/distill_trainer.py
  - backend/edw/ai/pull_worker.py
  - backend/edw/ai/registry.py
  - runtime_tests_ai/test_edw_ai.py
---

## Decided
- `prepare_distillation_splits` (`backend/edw/ai/distill_trainer.py`) holds out ~10% of `portal_records` via `stratified_split` even when `train_only_replay=False` (`len(portal_records) >= 10`) so `eval_gold_records` (`portal_gold`) is strictly disjoint by `entity_id` from `portal_train`.
- `_taxonomy_core_gate` (`backend/edw/ai/registry.py`) prefers paired `metrics["held_out_before"]["overall"]` deltas over stale `baseline_artifact.metrics["overall"]` when the replay corpus expands, while keeping all absolute floor thresholds unconditional.
- `benchmark_onnx_cpu` measures standard `128/64` single-question `QInt8 ONNX` probe latency (`p95_ms <= 95.0 ms`) at normal worker priority (`NI=0`), and `InProcessOnnxRunner(prefer_quant=True)` (`backend/edw/ai/pull_worker.py`) verifies `FP32 ONNX` SHA-256 while running `laya_s1_quant.onnx`.

## Tried and ruled out
- Calling `os.nice(15)` at the top of `run_distillation`: once raised, a non-root Linux process cannot lower `nice` back to `0` after GPU training finishes, causing OpenMP barrier preemption across `onnxruntime` threads during `benchmark_onnx_cpu` (`p95_ms` artificially inflated from `79 ms` to `253 ms`).

## Watch out
- Alphabetical `mysqldump --insert-ignore` Alder exports from open-source online media archives (`open_media_corpus.tar.gz`) emit `contentitem_*` blocks prior to `fluent_contents_contentitem` and store historical `status='published'` archives with `alder_entity.active=0`; buffer block payloads by `contentitem_id` before joining.
