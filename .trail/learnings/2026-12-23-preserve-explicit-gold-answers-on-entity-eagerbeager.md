---
title: Preserve explicit gold_answers on entity traces and support UMA safetensors GPU distillation hot-swap
author: Eagerbeager
date: 2026-12-23
branch: mission/edw-modernize
id: l-a98f92af
scope: repo
status: active
src: agent
touches:
  - backend/edw/ai/dataset.py
  - backend/edw/ai/distill_trainer.py
  - backend/edw/ai/pull_worker.py
  - runtime_tests_ai/test_edw_ai.py
---

## Decided
- `export_training_dataset` (`backend/edw/ai/dataset.py`) merges explicit `tr.gold_answers` (`hyb_pol_t*` 4-class clinical HPO polarity, `ped_*` `noul`, multi-hot `choice`) into `question_targets` on entity traces that also carry `gold_terms`, and deduplicates entity traces by `(entity_id, trace_kind)` instead of bare `entity_id`.
- `distill_trainer.py` calls `prepare_torch_cuda_environment("cuda")`, configures TLS `--ca-cert`, splits train/test strictly entity-disjointly (`stratified_split`), trains at `1024/256` context window with an automatic UMA batch-size cap (`batch_size=4` when `<12 GiB` free), computes 4-class `clinical_polarity` metrics (`polarity_accuracy`, `polarity_macro_f1`, `negation_flip_rate`, `false_positive_present_on_absent`) for `_clinical_mdm_gate`, and supports `--skip-onnx-export` for pure `safetensors` GPU checkpoints.
- `InProcessTorchRunner.hot_swap` (`backend/edw/ai/pull_worker.py`) clears inherited `onnx_path` when swapping to a new checkpoint with `onnx_path=""` so `expected_sha256` validates `model.safetensors` rather than a stale ONNX fallback file.

## Tried and ruled out
- Running CPU `torch.onnx.export` + `quantize_dynamic` during GPU distillation on Unified Memory (`NVIDIA GB10` sharing 119 GiB with `sglang`): allocates 10–14 GiB CPU RAM when only ~8–11 GiB is free, whereas `InProcessTorchRunner` executes `model.safetensors` natively in `bf16` on CUDA.

## Watch out
- Always keep train and held-out test splits disjoint by `entity_id` when multiple traces (`clinical_review`, `hpo_span_polarity`, `pedigree_facts`) reference the same patient entity.
