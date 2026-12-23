---
title: PyTorch CUDA runner in pull_worker pre-retains UMA CUDA context and disables Triton JIT without Python.h
author: Eagerbeager
date: 2026-12-23
branch: mission/edw-modernize
id: l-1ff3c7dd
scope: repo
status: active
src: agent
touches:
  - backend/edw/ai/backends.py
  - backend/edw/ai/pull_worker.py
  - backend/edw/ai/service.py
  - runtime_tests_ai/test_edw_ai.py
---

## Decided
- Added `InProcessTorchRunner`, `build_inprocess_runner` (`--device auto|cuda|mps|cpu|onnx`, `--dtype auto|bf16|fp16|fp32`), `verify_safetensors_sha256`, and `LayaTorchBackend` in `backend/edw/ai/pull_worker.py` and `backend/edw/ai/backends.py`, with automatic fallback to `InProcessOnnxRunner` when CUDA is unavailable or fails.
- Added `prepare_torch_cuda_environment`: pre-retains the primary CUDA context (`torch.empty(1, device="cuda")`) before reading `model.safetensors` into host RAM on Unified Memory GPUs (e.g. NVIDIA GB10), and disables PyTorch 2.12+ CUDA Triton eager overrides (`torch._native.registry.deregister_op_overrides(disable_dispatch_keys="CUDA")`) when `Python.h` is missing in `sysconfig.get_path("include")`.

## Tried and ruled out
- Relying on `onnxruntime` for GPU acceleration on ARM64 Blackwell (`NVIDIA GB10` `aarch64` + CUDA 13.0): PyPI `onnxruntime` on `aarch64` ships only `CPUExecutionProvider` (consuming ~9.5 GiB RSS across arena threads and taking ~4.1 s per 99 pairs), whereas `laya.agent.Agent` on PyTorch `cu130` (`bf16`) runs the same 99 pairs in ~162–191 ms (~21–25x faster) in ~1.9 GiB VRAM with 20/20 argmax parity.
- Instantiating `laya.agent.Agent(ckpt, device="cuda")` directly on a memory-loaded NVIDIA GB10 UMA host without pre-retaining the CUDA primary context: loading 1.3 GB `model.safetensors` into CPU pages first can push free unified pages below the threshold needed by `cuDevicePrimaryCtxRetain`, causing `CUDA_ERROR_OUT_OF_MEMORY` and a silent fallback to CPU.

## Watch out
- Keep `strict_device=True` inside `build_inprocess_runner` when probing `cuda` so silent `laya.agent.Agent` CPU downgrades on OOM trigger the explicit `InProcessOnnxRunner` fallback (or loud error under `--strict-device`) rather than masquerading as `laya_worker_cuda`.
