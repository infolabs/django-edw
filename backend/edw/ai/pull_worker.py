"""Standalone System-One AI pull-worker for remote CPU/GPU inference nodes (zero Django dependency).

Polls `GET /edw/api/ai/worker/jobs/next/` over HTTPS / private network with a Bearer token,
runs low-latency System-One inference against either an in-process ONNX runner
(`--hf-repo EagerBeager/laya-edw-s1` or `--onnx-ckpt` + `--onnx-path`) or a loopback HTTP
sidecar (`--laya-url`), with zero-downtime Double-Buffered Hot-Swap, SHA-256 verification,
Self-Healing Auto-Rollback, and isolated GPU background distillation (`kind='distill_train'`).
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import sysconfig
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from .protocol import canonicalize_s1_payload

DEFAULT_HF_REPO = "EagerBeager/laya-edw-s1"

_SSL_CONTEXT: ssl.SSLContext | None = None
_HOST_HEADER: str = ""


def configure_http_transport(
    *,
    ca_cert: str = "",
    insecure_tls: bool = False,
    host_header: str = "",
) -> None:
    """Configure optional custom CA bundle / self-signed TLS and explicit Host header for local stand proxies."""
    global _SSL_CONTEXT, _HOST_HEADER
    _HOST_HEADER = (host_header or "").strip()
    if insecure_tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        _SSL_CONTEXT = ctx
    elif ca_cert:
        _SSL_CONTEXT = ssl.create_default_context(cafile=ca_cert)
    else:
        _SSL_CONTEXT = None


def resolve_ai_api_base(site_url: str) -> str:
    """Normalize a portal base URL (`https://site.org`) or explicit AI endpoint prefix."""
    clean = (site_url or "").strip().rstrip("/")
    if clean.endswith("/edw/api/ai") or clean.endswith("/api/ai") or clean.endswith("/api/publisher/ai"):
        return clean
    return f"{clean}/edw/api/ai"


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 35.0,
) -> dict[str, Any]:
    hdrs = {"Accept": "application/json", "User-Agent": "django-edw-laya-worker/0.3"}
    if _HOST_HEADER:
        hdrs["Host"] = _HOST_HEADER
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    open_kwargs: dict[str, Any] = {"timeout": timeout}
    if _SSL_CONTEXT is not None and url.lower().startswith("https://"):
        open_kwargs["context"] = _SSL_CONTEXT
    with urllib.request.urlopen(req, **open_kwargs) as resp:
        return json.loads(resp.read().decode("utf-8"))


def compute_file_sha256(file_path: str) -> str:
    """Compute SHA-256 of a single model artifact file (`model.safetensors`, `.onnx`, etc.)."""
    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(f"Artifact file not found: {file_path}")
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def verify_safetensors_sha256(ckpt_dir: str, expected_sha256: str = "") -> str:
    """Verify `<ckpt_dir>/model.safetensors` exists and matches `expected_sha256` or `onnx/manifest.json`."""
    root = Path(ckpt_dir)
    st_file = root / "model.safetensors"
    if not st_file.is_file():
        raise FileNotFoundError(f"model.safetensors not found in checkpoint directory: {ckpt_dir!r}")
    exp = (expected_sha256 or "").strip()
    if not exp:
        manifest_file = root / "onnx" / "manifest.json"
        if manifest_file.is_file():
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            exp = str((((manifest.get("artifacts") or {}).get("safetensors") or {}).get("sha256") or "")).strip()
    actual = compute_file_sha256(str(st_file))
    if exp and actual.lower() != exp.lower():
        raise ValueError(
            f"safetensors SHA-256 verification failed for {ckpt_dir}: "
            f"expected {exp[:16]}..., got {actual[:16]}..."
        )
    return actual


def prepare_torch_cuda_environment(device: str = "cuda") -> Any:
    """Harden PyTorch 2.12+ CUDA startup on minimal servers and Unified Memory GPUs (e.g. NVIDIA GB10):
    1. Disable experimental Triton eager overrides on CUDA when `Python.h` is absent so ATen/cuBLAS
       precompiled kernels run without invoking `gcc` at runtime.
    2. Pre-retain the primary CUDA context before reading `model.safetensors` into host pages so UMA
       allocators do not hit `cuDevicePrimaryCtxRetain -> CUDA_ERROR_OUT_OF_MEMORY`.
    """
    import torch  # type: ignore

    inc_dir = sysconfig.get_path("include") or ""
    if not inc_dir or not os.path.isfile(os.path.join(inc_dir, "Python.h")):
        native_mod = getattr(torch, "_native", None)
        reg_mod = getattr(native_mod, "registry", None) if native_mod is not None else None
        dereg = getattr(reg_mod, "deregister_op_overrides", None) if reg_mod is not None else None
        if callable(dereg):
            try:
                dereg(disable_dispatch_keys="CUDA")
            except TypeError:
                pass

    if device.startswith("cuda") and torch.cuda.is_available():
        _ = torch.empty(1, device=device)
    return torch


def compute_onnx_sha256(onnx_path: str) -> str:
    """Compute combined SHA-256 across `<model>.onnx` and optional external `<model>.onnx.data`."""
    h = hashlib.sha256()
    p = Path(onnx_path)
    if not p.is_file():
        raise FileNotFoundError(f"ONNX file not found: {onnx_path}")
    for candidate in (p, Path(str(p) + ".data")):
        if candidate.is_file():
            with open(candidate, "rb") as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
    return h.hexdigest()


def resolve_hf_onnx_bundle(
    repo_id: str = DEFAULT_HF_REPO,
    *,
    variant: str = "fp32",
    revision: str = "main",
    cache_dir: str = "",
    include_safetensors: bool = False,
    snapshot_fn: Callable[..., str] | None = None,
) -> tuple[str, str, str]:
    """Download & SHA-256-verify an ONNX (and optional `model.safetensors`) System-One checkpoint from HF Hub."""
    clean_repo = (repo_id or DEFAULT_HF_REPO).strip()
    norm_variant = (variant or "fp32").strip().lower()
    if norm_variant not in ("fp32", "int8"):
        raise ValueError(f"Unsupported --hf-onnx-variant {variant!r}; expected 'fp32' or 'int8'.")

    onnx_rel = "onnx/laya_s1_quant.onnx" if norm_variant == "int8" else "onnx/laya_s1_fp32.onnx"
    onnx_glob = onnx_rel if norm_variant == "int8" else f"{onnx_rel}*"
    allow_patterns = [
        "rl_agent_config.json",
        "encoder/*",
        "tokenizer/*",
        "onnx/manifest.json",
        onnx_glob,
    ]
    if include_safetensors:
        allow_patterns.append("model.safetensors")

    if snapshot_fn is None:
        try:
            from huggingface_hub import snapshot_download  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "huggingface_hub is required for --hf-repo; install with: pip install 'django-edw[onnx]'"
            ) from exc
        snapshot_fn = snapshot_download

    dl_kwargs: dict[str, Any] = {
        "repo_id": clean_repo,
        "revision": (revision or "main").strip(),
        "allow_patterns": allow_patterns,
    }
    if cache_dir:
        dl_kwargs["cache_dir"] = cache_dir

    snap_dir = Path(snapshot_fn(**dl_kwargs))
    onnx_file = snap_dir / onnx_rel
    if not onnx_file.is_file():
        raise FileNotFoundError(f"ONNX file {onnx_rel!r} not found in snapshot {snap_dir}")

    # `onnxruntime >= 1.30` rejects external `<model>.onnx.data` when `huggingface_hub` symlinks
    # `.onnx` and `.onnx.data` into sibling `blobs/<xx>` directories. Materialize dereferenced files.
    ext_data = Path(str(onnx_file) + ".data")
    if ext_data.is_file() and onnx_file.resolve().parent != ext_data.resolve().parent:
        deref_dir = snap_dir.parent / f"{snap_dir.name}-deref"
        deref_onnx = deref_dir / onnx_rel
        if not deref_onnx.is_file():
            shutil.copytree(snap_dir, deref_dir, symlinks=False, dirs_exist_ok=True)
        snap_dir = deref_dir
        onnx_file = deref_onnx

    version_str = (revision or "main").strip()
    manifest_file = snap_dir / "onnx" / "manifest.json"
    if manifest_file.is_file():
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        version_str = str(manifest.get("version") or version_str)
        art_key = "onnx_int8" if norm_variant == "int8" else "onnx_fp32"
        expected_sha = str(
            (((manifest.get("artifacts") or {}).get(art_key) or {}).get("combined_bundle_sha256") or "")
        ).strip()
        if expected_sha:
            actual_sha = compute_onnx_sha256(str(onnx_file))
            if actual_sha.lower() != expected_sha.lower():
                raise ValueError(
                    f"SHA-256 verification failed for {clean_repo} ({art_key}): "
                    f"expected {expected_sha[:16]}..., got {actual_sha[:16]}..."
                )
        if include_safetensors and (snap_dir / "model.safetensors").is_file():
            verify_safetensors_sha256(str(snap_dir))

    version_tag = f"{clean_repo}@{version_str}-{norm_variant}"
    return str(snap_dir), str(onnx_file), version_tag


class SidecarRunner:
    def __init__(self, laya_url: str, model: str = DEFAULT_HF_REPO, timeout: float = 30.0):
        self.laya_url = laya_url.rstrip("/")
        self.model = model
        self.active_version_tag = model
        self.timeout = timeout

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        c_state, c_questions = canonicalize_s1_payload(state, questions)
        t0 = time.perf_counter()
        out = _http_json(
            f"{self.laya_url}/v1/systemone",
            method="POST",
            payload={
                "model": self.model,
                "state": c_state,
                "questions": c_questions,
                "deadline_ms": int(self.timeout * 1000),
            },
            timeout=self.timeout + 5.0,
        )
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "backend": "laya_worker",
            "model": out.get("model", self.model),
            "latency_ms": float(out.get("infer_ms") or ms),
            "answers": out.get("answers") or {},
        }


class InProcessOnnxRunner:
    """In-process ONNX System-One runner with atomic Double-Buffered Hot-Swap."""

    def __init__(
        self,
        ckpt: str,
        onnx_path: str,
        model: str = DEFAULT_HF_REPO,
        threads: int = 8,
        max_len: int | None = None,
        head_max_len: int | None = None,
        *,
        version_tag: str = "",
        prefer_quant: bool = False,
        quant_onnx_path: str = "",
        agent_builder: Callable[[str, str, int], Any] | None = None,
    ):
        self._lock = threading.RLock()
        self.ckpt = ckpt
        self.fp32_onnx_path = onnx_path
        self.prefer_quant = bool(prefer_quant)
        eff_onnx = (
            quant_onnx_path
            if (self.prefer_quant and quant_onnx_path and os.path.isfile(quant_onnx_path))
            else onnx_path
        )
        self.onnx_path = eff_onnx
        self.threads = max(1, int(threads))
        self.max_len = max_len
        self.head_max_len = head_max_len
        self._agent_builder = agent_builder
        self.model = version_tag or model
        self.active_version_tag = version_tag or model
        self.generation = 1
        self.agent, _ = self._build_and_warmup_agent(ckpt, eff_onnx)

    def _build_and_warmup_agent(self, ckpt: str, onnx_path: str) -> tuple[Any, float]:
        t0 = time.perf_counter()
        if self._agent_builder is not None:
            new_agent = self._agent_builder(ckpt, onnx_path, self.threads)
        else:
            import onnxruntime as ort  # type: ignore
            from laya.onnx_agent import ONNXAgent  # type: ignore

            new_agent = ONNXAgent(ckpt, onnx_path=onnx_path)
            so = ort.SessionOptions()
            so.intra_op_num_threads = self.threads
            new_agent.session = ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])

        new_agent.system_one(
            {"title": "Warmup", "subtitle": "", "lead": "", "text": "Warmup"},
            {"w": {"type": "noul", "instructions": "Warmup?"}},
            max_len=self.max_len,
            head_max_len=self.head_max_len,
        )
        warmup_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return new_agent, warmup_ms

    def hot_swap(
        self,
        *,
        version_tag: str,
        ckpt_path: str,
        onnx_path: str,
        expected_sha256: str = "",
        quant_onnx_path: str = "",
    ) -> dict[str, Any]:
        """Stage, verify SHA-256, warm up in second buffer, and atomically swap active ONNX session."""
        clean_tag = (version_tag or "").strip()
        if not clean_tag:
            raise ValueError("Empty version_tag for hot_swap")
        eff_fp32 = (onnx_path or self.fp32_onnx_path or self.onnx_path).strip()
        eff_ckpt = (ckpt_path or self.ckpt).strip()
        if not eff_fp32 or not os.path.isfile(eff_fp32):
            raise FileNotFoundError(f"ONNX artifact missing on worker: {eff_fp32!r}")
        if eff_ckpt and not os.path.exists(eff_ckpt):
            raise FileNotFoundError(f"Checkpoint directory missing on worker: {eff_ckpt!r}")

        if expected_sha256:
            actual_sha = compute_onnx_sha256(eff_fp32)
            if actual_sha.lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"ONNX SHA-256 mismatch for {clean_tag}: "
                    f"expected {expected_sha256[:16]}..., got {actual_sha[:16]}..."
                )

        clean_quant = (quant_onnx_path or "").strip()
        eff_onnx = (
            clean_quant
            if (self.prefer_quant and clean_quant and os.path.isfile(clean_quant))
            else eff_fp32
        )

        if (
            os.path.abspath(eff_onnx) == os.path.abspath(self.onnx_path)
            and os.path.abspath(eff_ckpt) == os.path.abspath(self.ckpt)
        ):
            with self._lock:
                self.fp32_onnx_path = eff_fp32
                self.active_version_tag = clean_tag
                self.model = clean_tag
            return {"swapped": True, "adopted_existing": True, "version_tag": clean_tag, "warmup_ms": 0.0}

        staged_agent, warmup_ms = self._build_and_warmup_agent(eff_ckpt, eff_onnx)
        with self._lock:
            self.agent = staged_agent
            self.ckpt = eff_ckpt
            self.fp32_onnx_path = eff_fp32
            self.onnx_path = eff_onnx
            self.active_version_tag = clean_tag
            self.model = clean_tag
            self.generation += 1
        return {
            "swapped": True,
            "adopted_existing": False,
            "version_tag": clean_tag,
            "warmup_ms": warmup_ms,
            "generation": self.generation,
        }

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        c_state, c_questions = canonicalize_s1_payload(state, questions)
        with self._lock:
            agent = self.agent
            active_model = self.active_version_tag
        t0 = time.perf_counter()
        res = agent.system_one(
            c_state,
            c_questions,
            max_len=self.max_len,
            head_max_len=self.head_max_len,
        )
        ms = round((time.perf_counter() - t0) * 1000, 1)
        answers = res.get("answers", res) if isinstance(res, dict) else {}
        return {
            "backend": "laya_worker_onnx",
            "model": active_model,
            "latency_ms": ms,
            "answers": answers,
        }


def _apply_agent_dtype_override(agent: Any, torch_mod: Any, dtype_spec: str) -> None:
    """Optionally override `laya.agent.Agent` autocast precision (`auto` | `bf16` | `fp16` | `fp32`)."""
    norm = (dtype_spec or "auto").strip().lower()
    if norm in ("", "auto"):
        return
    if norm == "fp32":
        agent.amp_enabled = False
        agent.dtype = torch_mod.float32
    elif norm in ("bf16", "bfloat16"):
        agent.amp_enabled = True
        agent.dtype = torch_mod.bfloat16
    elif norm in ("fp16", "float16"):
        agent.amp_enabled = True
        agent.dtype = torch_mod.float16
    else:
        raise ValueError(f"Unsupported --dtype {dtype_spec!r}; expected auto, bf16, fp16, or fp32.")


class InProcessTorchRunner:
    """In-process PyTorch (`laya.agent.Agent`) GPU/CPU System-One runner with Double-Buffered Hot-Swap."""

    def __init__(
        self,
        ckpt: str,
        onnx_path: str = "",
        model: str = DEFAULT_HF_REPO,
        *,
        device: str = "cuda",
        dtype: str = "auto",
        strict_device: bool = True,
        max_len: int | None = None,
        head_max_len: int | None = None,
        version_tag: str = "",
        agent_builder: Callable[[str, str, str], Any] | None = None,
    ):
        self._lock = threading.RLock()
        self.ckpt = ckpt
        self.onnx_path = onnx_path
        self.device = (device or "cuda").strip().lower()
        self.dtype = (dtype or "auto").strip().lower()
        self.strict_device = bool(strict_device)
        self.max_len = max_len
        self.head_max_len = head_max_len
        self._agent_builder = agent_builder
        self.model = version_tag or model
        self.active_version_tag = version_tag or model
        self.generation = 1
        self.agent, self.warmup_ms = self._build_and_warmup_agent(ckpt)

    def _actual_device_type(self, agent: Any) -> str:
        dev = getattr(agent, "device", None)
        dev_type = getattr(dev, "type", None)
        if isinstance(dev_type, str) and dev_type:
            return dev_type.lower()
        if isinstance(dev, str) and dev:
            return dev.split(":", 1)[0].lower()
        return self.device.split(":", 1)[0]

    def _build_and_warmup_agent(self, ckpt: str) -> tuple[Any, float]:
        t0 = time.perf_counter()
        torch_mod: Any = None
        if self._agent_builder is not None:
            new_agent = self._agent_builder(ckpt, self.device, self.dtype)
        else:
            verify_safetensors_sha256(ckpt)
            torch_mod = prepare_torch_cuda_environment(self.device)
            from laya.agent import Agent  # type: ignore

            new_agent = Agent(ckpt, device=self.device)
            _apply_agent_dtype_override(new_agent, torch_mod, self.dtype)

        wanted_base = self.device.split(":", 1)[0]
        actual_base = self._actual_device_type(new_agent)
        if self.strict_device and wanted_base in ("cuda", "mps") and actual_base != wanted_base:
            raise RuntimeError(
                f"Requested device {self.device!r}, but Laya Agent fell back to {actual_base!r} (likely GPU OOM)."
            )

        new_agent.system_one(
            {"title": "Warmup", "subtitle": "", "lead": "", "text": "Warmup"},
            {"w": {"type": "noul", "instructions": "Warmup?"}},
            max_len=self.max_len,
            head_max_len=self.head_max_len,
        )
        if torch_mod is not None and actual_base == "cuda" and torch_mod.cuda.is_available():
            torch_mod.cuda.synchronize()
        warmup_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return new_agent, warmup_ms

    def hot_swap(
        self,
        *,
        version_tag: str,
        ckpt_path: str,
        onnx_path: str = "",
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        """Verify checkpoint/SHA-256, warm up replacement PyTorch Agent, and atomically swap active reference."""
        clean_tag = (version_tag or "").strip()
        if not clean_tag:
            raise ValueError("Empty version_tag for hot_swap")
        eff_ckpt = (ckpt_path or self.ckpt).strip()
        raw_onnx = (onnx_path or "").strip()
        same_ckpt = bool(eff_ckpt and self.ckpt and os.path.abspath(eff_ckpt) == os.path.abspath(self.ckpt))
        eff_onnx = raw_onnx or (self.onnx_path if same_ckpt else "")
        if not eff_ckpt or not os.path.exists(eff_ckpt):
            raise FileNotFoundError(f"Checkpoint directory missing on worker: {eff_ckpt!r}")
        if self._agent_builder is None:
            if expected_sha256 and eff_onnx and os.path.isfile(eff_onnx):
                actual_onnx_sha = compute_onnx_sha256(eff_onnx)
                if actual_onnx_sha.lower() != expected_sha256.strip().lower():
                    raise ValueError(
                        f"ONNX SHA-256 mismatch for {clean_tag}: "
                        f"expected {expected_sha256[:16]}..., got {actual_onnx_sha[:16]}..."
                    )
            verify_safetensors_sha256(
                eff_ckpt,
                expected_sha256=(expected_sha256 if not eff_onnx else ""),
            )
        elif expected_sha256 and eff_onnx and os.path.isfile(eff_onnx):
            actual_onnx_sha = compute_onnx_sha256(eff_onnx)
            if actual_onnx_sha.lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"ONNX SHA-256 mismatch for {clean_tag}: "
                    f"expected {expected_sha256[:16]}..., got {actual_onnx_sha[:16]}..."
                )

        if same_ckpt and (
            not raw_onnx or not self.onnx_path or os.path.abspath(raw_onnx) == os.path.abspath(self.onnx_path)
        ):
            with self._lock:
                self.active_version_tag = clean_tag
                self.model = clean_tag
            return {"swapped": True, "adopted_existing": True, "version_tag": clean_tag, "warmup_ms": 0.0}

        staged_agent, warmup_ms = self._build_and_warmup_agent(eff_ckpt)
        with self._lock:
            old_agent = self.agent
            self.agent = staged_agent
            self.ckpt = eff_ckpt
            self.onnx_path = eff_onnx
            self.active_version_tag = clean_tag
            self.model = clean_tag
            self.generation += 1
        del old_agent
        gc.collect()
        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        return {
            "swapped": True,
            "adopted_existing": False,
            "version_tag": clean_tag,
            "warmup_ms": warmup_ms,
            "generation": self.generation,
        }

    def infer(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        c_state, c_questions = canonicalize_s1_payload(state, questions)
        with self._lock:
            agent = self.agent
            active_model = self.active_version_tag
        dev_type = self._actual_device_type(agent)
        t0 = time.perf_counter()
        res = agent.system_one(
            c_state,
            c_questions,
            max_len=self.max_len,
            head_max_len=self.head_max_len,
        )
        ms = round((time.perf_counter() - t0) * 1000, 1)
        answers = res.get("answers", res) if isinstance(res, dict) else {}
        backend_name = f"laya_worker_{dev_type}" if dev_type in ("cuda", "mps") else "laya_worker_torch"
        return {
            "backend": backend_name,
            "model": active_model,
            "latency_ms": ms,
            "answers": answers,
        }


def _torch_cuda_ready() -> tuple[bool, str]:
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return True, str(torch.cuda.get_device_name(0) or "cuda:0")
    except Exception:
        pass
    return False, ""


def build_inprocess_runner(
    ckpt: str,
    onnx_path: str = "",
    *,
    model: str = DEFAULT_HF_REPO,
    version_tag: str = "",
    device: str = "auto",
    dtype: str = "auto",
    strict_device: bool = False,
    threads: int = 8,
    prefer_quant: bool = False,
    quant_onnx_path: str = "",
    max_len: int | None = None,
    head_max_len: int | None = None,
) -> Any:
    """Construct the best available in-process runner (`InProcessTorchRunner` on CUDA, else `InProcessOnnxRunner`)."""
    norm_dev = (device or "auto").strip().lower()
    has_safetensors = bool(ckpt) and os.path.isfile(os.path.join(ckpt, "model.safetensors"))
    has_onnx = bool(onnx_path) and os.path.isfile(onnx_path)

    if norm_dev == "onnx":
        if not has_onnx:
            raise FileNotFoundError(f"--device=onnx requires a valid --onnx-path (got {onnx_path!r})")
        return InProcessOnnxRunner(
            ckpt,
            onnx_path,
            model=model,
            threads=threads,
            max_len=max_len,
            head_max_len=head_max_len,
            version_tag=version_tag,
            prefer_quant=prefer_quant,
            quant_onnx_path=quant_onnx_path,
        )

    if norm_dev == "auto":
        cuda_ok, gpu_name = _torch_cuda_ready()
        if cuda_ok and has_safetensors:
            try:
                runner = InProcessTorchRunner(
                    ckpt,
                    onnx_path=onnx_path,
                    model=model,
                    device="cuda",
                    dtype=dtype,
                    strict_device=True,
                    max_len=max_len,
                    head_max_len=head_max_len,
                    version_tag=version_tag,
                )
                print(
                    f"[edw-ai-worker] Activated PyTorch CUDA runner on {gpu_name} "
                    f"(dtype={getattr(runner.agent, 'dtype', dtype)}, warmup={runner.warmup_ms} ms)",
                    flush=True,
                )
                return runner
            except Exception as exc:
                if not has_onnx:
                    raise
                print(
                    f"[edw-ai-worker] CUDA initialization failed ({type(exc).__name__}: {exc}); "
                    f"falling back to ONNX CPU runner.",
                    flush=True,
                )
        if has_onnx:
            return InProcessOnnxRunner(
                ckpt,
                onnx_path,
                model=model,
                threads=threads,
                max_len=max_len,
                head_max_len=head_max_len,
                version_tag=version_tag,
            )
        if has_safetensors:
            return InProcessTorchRunner(
                ckpt,
                onnx_path=onnx_path,
                model=model,
                device="cpu",
                dtype=dtype,
                strict_device=False,
                max_len=max_len,
                head_max_len=head_max_len,
                version_tag=version_tag,
            )
        raise FileNotFoundError(
            f"Neither model.safetensors nor valid ONNX file found for ckpt={ckpt!r}, onnx_path={onnx_path!r}"
        )

    # Explicit `--device cuda|mps|cpu`
    try:
        runner = InProcessTorchRunner(
            ckpt,
            onnx_path=onnx_path,
            model=model,
            device=norm_dev,
            dtype=dtype,
            strict_device=True,
            max_len=max_len,
            head_max_len=head_max_len,
            version_tag=version_tag,
        )
        print(
            f"[edw-ai-worker] Activated PyTorch runner (device={norm_dev}, "
            f"dtype={getattr(runner.agent, 'dtype', dtype)}, warmup={runner.warmup_ms} ms)",
            flush=True,
        )
        return runner
    except Exception as exc:
        if strict_device or not has_onnx:
            raise
        print(
            f"[edw-ai-worker] PyTorch {norm_dev} initialization failed ({type(exc).__name__}: {exc}); "
            f"falling back to ONNX CPU runner.",
            flush=True,
        )
        return InProcessOnnxRunner(
            ckpt,
            onnx_path,
            model=model,
            threads=threads,
            max_len=max_len,
            head_max_len=head_max_len,
            version_tag=version_tag,
        )


class DistillationSubprocessManager:
    """Non-blocking background trainer launcher so live CPU ONNX inference never stalls during GPU training."""

    def __init__(self, trainer_script: str = "", extra_args: list[str] | None = None):
        default_script = str(Path(__file__).resolve().with_name("distill_trainer.py"))
        self.trainer_script = trainer_script or os.environ.get("S1_DISTILL_TRAINER_SCRIPT", default_script)
        self.extra_args = list(extra_args or ())
        self._proc: subprocess.Popen | None = None
        self._active_job_id: int | None = None

    def is_busy(self) -> bool:
        if self._proc is None:
            return False
        if self._proc.poll() is None:
            return True
        self._proc = None
        self._active_job_id = None
        return False

    def launch(self, *, site_url: str, token: str, worker_id: str, job_id: int, job_payload: dict[str, Any]) -> None:
        if not os.path.isfile(self.trainer_script):
            raise FileNotFoundError(f"Distillation trainer script not found: {self.trainer_script}")
        env = dict(os.environ)
        env["AI_WORKER_TOKEN"] = token
        pkg_root = str(Path(__file__).resolve().parents[2])
        cur_pp = env.get("PYTHONPATH", "")
        if pkg_root not in cur_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{cur_pp}" if cur_pp else pkg_root
        cmd = [
            sys.executable,
            self.trainer_script,
            "--site-url",
            site_url,
            "--worker-id",
            worker_id,
            "--job-id",
            str(job_id),
            "--job-json",
            json.dumps(job_payload or {}, ensure_ascii=False),
            *self.extra_args,
        ]
        self._proc = subprocess.Popen(cmd, env=env)
        self._active_job_id = job_id


def _sync_desired_model(
    ai_base: str,
    auth_headers: dict[str, str],
    runner: Any,
    desired: Any,
    failed_versions: set[str] | None = None,
) -> None:
    if not isinstance(desired, dict) or not hasattr(runner, "hot_swap"):
        return
    d_tag = str(desired.get("version_tag") or "").strip()
    d_onnx = str(desired.get("onnx_path") or "").strip()
    d_ckpt = str(desired.get("ckpt_path") or "").strip()
    is_torch_runner = isinstance(runner, InProcessTorchRunner)
    if not d_tag or (not d_onnx and not (is_torch_runner and d_ckpt)):
        return
    if d_tag == getattr(runner, "active_version_tag", ""):
        return
    if failed_versions is not None and d_tag in failed_versions:
        return

    d_sha = str(desired.get("sha256") or "").strip()
    d_quant = str(desired.get("quant_onnx_path") or "").strip()
    health_path = "/models/report-health/" if ai_base.endswith("/api/publisher/ai") else "/worker/models/report-health/"
    try:
        swap_kwargs: dict[str, Any] = {
            "version_tag": d_tag,
            "ckpt_path": d_ckpt,
            "onnx_path": d_onnx,
            "expected_sha256": d_sha,
        }
        if isinstance(runner, InProcessOnnxRunner) and d_quant:
            swap_kwargs["quant_onnx_path"] = d_quant
        swap_res = runner.hot_swap(**swap_kwargs)
        print(f"[edw-ai-worker] Hot-Swap OK -> {d_tag} (warmup={swap_res.get('warmup_ms')} ms)", flush=True)
        _http_json(
            f"{ai_base}{health_path}",
            method="POST",
            headers={**auth_headers, "X-Worker-Model": runner.active_version_tag},
            payload={"version_tag": d_tag, "ok": True, "warmup_ms": swap_res.get("warmup_ms", 0.0)},
            timeout=15.0,
        )
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        print(f"[edw-ai-worker] Hot-Swap FAILED for {d_tag} (keeping {runner.active_version_tag}): {err_msg}", flush=True)
        if failed_versions is not None:
            failed_versions.add(d_tag)
        try:
            _http_json(
                f"{ai_base}{health_path}",
                method="POST",
                headers=auth_headers,
                payload={"version_tag": d_tag, "ok": False, "error": err_msg},
                timeout=15.0,
            )
        except Exception as rep_exc:
            print(f"[edw-ai-worker] report-health warning: {rep_exc}", flush=True)


def run_once(
    site_url: str,
    token: str,
    runner: Any,
    *,
    worker_id: str = "",
    trainer_mgr: DistillationSubprocessManager | None = None,
    failed_versions: set[str] | None = None,
    allow_hot_swap: bool = True,
    embedder: Any = None,
) -> tuple[bool, int | None]:
    """Synchronize desired active ONNX version and claim/process at most one queued `AIJob`."""
    ai_base = resolve_ai_api_base(site_url)
    is_legacy_pub = ai_base.endswith("/api/publisher/ai")
    next_path = "/jobs/next/" if is_legacy_pub else "/worker/jobs/next/"
    result_prefix = "/jobs" if is_legacy_pub else "/worker/jobs"

    eff_worker = worker_id or socket.gethostname()[:64]
    training_busy = trainer_mgr.is_busy() if trainer_mgr is not None else False
    active_model = getattr(runner, "active_version_tag", getattr(runner, "model", "")) or ""

    auth_headers = {
        "Authorization": f"Bearer {token}",
        "X-Worker": eff_worker,
        "X-Worker-Model": str(active_model)[:80],
        "X-Worker-Training": "1" if training_busy else "0",
    }
    if embedder is not None and getattr(embedder, "dim", 0) > 0:
        auth_headers["X-Worker-Embed-Model"] = str(getattr(embedder, "model_name", ""))[:80]
        auth_headers["X-Worker-Embed-Dim"] = str(int(embedder.dim))
    polled = _http_json(f"{ai_base}{next_path}", headers=auth_headers, timeout=15.0)

    if allow_hot_swap:
        _sync_desired_model(ai_base, auth_headers, runner, polled.get("desired_model"), failed_versions=failed_versions)
        auth_headers["X-Worker-Model"] = str(getattr(runner, "active_version_tag", active_model))[:80]

    job = polled.get("job")
    if not job:
        return False, None

    job_id = int(job["id"])
    job_kind = str(job.get("kind") or "analyze")

    if job_kind == "distill_train":
        if trainer_mgr is None:
            trainer_mgr = DistillationSubprocessManager()
        try:
            trainer_mgr.launch(
                site_url=site_url,
                token=token,
                worker_id=eff_worker,
                job_id=job_id,
                job_payload=job.get("payload") or {},
            )
            print(
                f"[edw-ai-worker] launched background distillation job #{job_id} "
                f"({(job.get('payload') or {}).get('version_tag', '')})",
                flush=True,
            )
        except Exception as exc:
            _http_json(
                f"{ai_base}{result_prefix}/{job_id}/result/",
                method="POST",
                headers=auth_headers,
                payload={"error": f"{type(exc).__name__}: {exc}"},
                timeout=15.0,
            )
        return True, job_id

    if job_kind in ("embed_query", "embed_chunks"):
        if embedder is None:
            _http_json(
                f"{ai_base}{result_prefix}/{job_id}/result/",
                method="POST",
                headers=auth_headers,
                payload={"error": "RuntimeError: Knowledge ONNX embedder is not configured on this pull-worker"},
                timeout=15.0,
            )
            return True, job_id
        try:
            import base64

            jp = job.get("payload") or {}
            texts = [str(x or "") for x in (jp.get("texts") or [])]
            is_q = bool(jp.get("is_query", job_kind == "embed_query"))
            t_emb0 = time.perf_counter()
            vecs = embedder.embed_f16(texts, is_query=is_q)
            if vecs is None:
                raise RuntimeError(getattr(embedder, "_init_error", "embed_f16 returned None"))
            emb_payload = {
                "backend": "pull_worker_onnx",
                "model": str(embedder.model_name),
                "dim": int(embedder.dim),
                "latency_ms": round((time.perf_counter() - t_emb0) * 1000.0, 2),
                "vectors_b64_f16": [base64.b64encode(v).decode("ascii") for v in vecs],
            }
        except Exception as exc:
            _http_json(
                f"{ai_base}{result_prefix}/{job_id}/result/",
                method="POST",
                headers=auth_headers,
                payload={"error": f"{type(exc).__name__}: {exc}"},
                timeout=15.0,
            )
            return True, job_id

        _http_json(
            f"{ai_base}{result_prefix}/{job_id}/result/",
            method="POST",
            headers=auth_headers,
            payload=emb_payload,
            timeout=25.0,
        )
        return True, job_id

    try:
        result_payload = runner.infer(job["state"], job["questions"])
    except Exception as exc:
        _http_json(
            f"{ai_base}{result_prefix}/{job_id}/result/",
            method="POST",
            headers=auth_headers,
            payload={"error": f"{type(exc).__name__}: {exc}"},
            timeout=15.0,
        )
        return True, job_id

    _http_json(
        f"{ai_base}{result_prefix}/{job_id}/result/",
        method="POST",
        headers=auth_headers,
        payload=result_payload,
        timeout=15.0,
    )
    return True, job_id


def parse_site_targets(
    primary_url: str,
    primary_token: str,
    *,
    extra_sites: list[str] | None = None,
    sites_file: str = "",
) -> list[tuple[str, str, bool]]:
    """Build ordered `[(site_url, token, allow_hot_swap), ...]` targets for multi-portal sharing."""
    targets: list[tuple[str, str, bool]] = []
    if primary_url and primary_token:
        targets.append((primary_url.rstrip("/"), primary_token.strip(), True))

    for spec in extra_sites or []:
        raw = (spec or "").strip()
        if not raw:
            continue
        sep = "::" if "::" in raw else ("|" if "|" in raw else "")
        if not sep:
            raise ValueError(f"Invalid --extra-site spec (expected URL::TOKEN): {raw[:32]!r}")
        s_url, s_tok = raw.split(sep, 1)
        if s_url.strip() and s_tok.strip():
            targets.append((s_url.strip().rstrip("/"), s_tok.strip(), False))

    if sites_file:
        entries = json.loads(Path(sites_file).read_text(encoding="utf-8"))
        for idx, item in enumerate(entries):
            s_url = str(item.get("site_url") or "").strip().rstrip("/")
            s_tok = str(item.get("token") or "").strip()
            if not s_tok and item.get("token_file"):
                s_tok = Path(str(item["token_file"])).read_text(encoding="utf-8").strip()
            if s_url and s_tok:
                allow_swap = bool(item.get("allow_hot_swap", len(targets) == 0 and idx == 0))
                targets.append((s_url, s_tok, allow_swap))

    return targets


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="System-One AI pull-worker for django-edw (single or multi-site)")
    p.add_argument(
        "--site-url",
        default=os.environ.get("EDW_AI_SITE_URL") or os.environ.get("EDW_PUBLISHER_SITE_URL", "http://127.0.0.1:8000"),
    )
    p.add_argument("--token", default=os.environ.get("AI_WORKER_TOKEN", ""))
    p.add_argument("--token-file", default=os.environ.get("AI_WORKER_TOKEN_FILE", ""))
    p.add_argument("--ca-cert", default=os.environ.get("EDW_AI_CA_CERT", ""))
    p.add_argument(
        "--insecure-tls",
        action="store_true",
        default=str(os.environ.get("EDW_AI_INSECURE_TLS", "")).lower() in ("1", "true", "yes"),
    )
    p.add_argument("--host-header", default=os.environ.get("EDW_AI_HOST_HEADER", ""))
    p.add_argument("--extra-site", action="append", default=[])
    p.add_argument(
        "--sites-file",
        default=os.environ.get("EDW_AI_SITES_FILE") or os.environ.get("EDW_PUBLISHER_SITES_FILE", ""),
    )
    p.add_argument("--laya-url", default=os.environ.get("LAYA_URL", "http://127.0.0.1:8911"))
    p.add_argument("--ckpt", default=os.environ.get("LAYA_CKPT", ""))
    p.add_argument("--onnx-ckpt", default="")
    p.add_argument("--onnx-path", default="")
    p.add_argument(
        "--device",
        choices=("auto", "cuda", "mps", "cpu", "onnx"),
        default=os.environ.get("LAYA_DEVICE", "auto"),
    )
    p.add_argument(
        "--dtype",
        choices=("auto", "bf16", "fp16", "fp32"),
        default=os.environ.get("LAYA_DTYPE", "auto"),
    )
    p.add_argument(
        "--strict-device",
        action="store_true",
        default=str(os.environ.get("LAYA_STRICT_DEVICE", "")).lower() in ("1", "true", "yes"),
    )
    p.add_argument("--threads", type=int, default=int(os.environ.get("LAYA_THREADS", "8") or "8"))
    p.add_argument(
        "--prefer-quant-onnx",
        action="store_true",
        default=str(os.environ.get("LAYA_PREFER_QUANT_ONNX", "")).lower() in ("1", "true", "yes"),
    )
    p.add_argument("--hf-repo", default=os.environ.get("LAYA_HF_REPO", ""))
    p.add_argument(
        "--hf-onnx-variant",
        choices=("fp32", "int8"),
        default=os.environ.get("LAYA_HF_ONNX_VARIANT", "fp32"),
    )
    p.add_argument("--hf-revision", default=os.environ.get("LAYA_HF_REVISION", "main"))
    p.add_argument("--hf-cache-dir", default=os.environ.get("LAYA_HF_CACHE_DIR", ""))
    p.add_argument("--model", default=DEFAULT_HF_REPO)
    p.add_argument("--trainer-script", default=os.environ.get("S1_DISTILL_TRAINER_SCRIPT", ""))
    p.add_argument("--worker-id", default=os.environ.get("AI_WORKER_ID", f"s1-worker-{socket.gethostname()}"))
    p.add_argument("--embed-model-dir", default=os.environ.get("KNOWLEDGE_MODEL_DIR", ""))
    p.add_argument(
        "--embed-preset",
        choices=("pro", "light"),
        default=os.environ.get("KNOWLEDGE_EMBED_PRESET", "pro"),
    )
    p.add_argument("--embed-model-name", default=os.environ.get("KNOWLEDGE_MODEL_NAME", ""))
    p.add_argument("--embed-dim", type=int, default=int(os.environ.get("KNOWLEDGE_EMBED_DIM", "0") or "0"))
    p.add_argument(
        "--knowledge-serve-port",
        type=int,
        default=int(os.environ.get("KNOWLEDGE_SERVE_PORT", "0") or "0"),
    )
    p.add_argument("--knowledge-serve-host", default=os.environ.get("KNOWLEDGE_SERVE_HOST", "127.0.0.1"))
    p.add_argument("--poll-seconds", type=float, default=1.5)
    p.add_argument("--once", action="store_true")
    p.add_argument("--max-jobs", type=int, default=0)
    args = p.parse_args(argv)

    primary_tok = args.token
    if not primary_tok and args.token_file:
        primary_tok = Path(args.token_file).read_text(encoding="utf-8").strip()

    configure_http_transport(
        ca_cert=args.ca_cert,
        insecure_tls=bool(args.insecure_tls),
        host_header=args.host_header,
    )

    raw_extras = os.environ.get("EDW_AI_EXTRA_SITES") or os.environ.get("EDW_PUBLISHER_EXTRA_SITES", "")
    env_extras = [s for s in raw_extras.split(",") if s.strip()]
    targets = parse_site_targets(
        args.site_url,
        primary_tok,
        extra_sites=[*(args.extra_site or []), *env_extras],
        sites_file=args.sites_file,
    )
    if not targets:
        raise SystemExit("error: --token / AI_WORKER_TOKEN or --sites-file is required")

    eff_ckpt = (args.ckpt or args.onnx_ckpt or "").strip()
    inferred_quant = ""
    if args.onnx_path and args.prefer_quant_onnx:
        cand_q = Path(args.onnx_path).with_name("laya_s1_quant.onnx")
        if cand_q.is_file():
            inferred_quant = str(cand_q)
    if eff_ckpt and (args.onnx_path or args.device != "onnx"):
        runner: Any = build_inprocess_runner(
            eff_ckpt,
            args.onnx_path,
            model=args.model,
            device=args.device,
            dtype=args.dtype,
            strict_device=bool(args.strict_device),
            threads=args.threads,
            prefer_quant=bool(args.prefer_quant_onnx),
            quant_onnx_path=inferred_quant,
        )
    elif args.hf_repo:
        want_st = args.device in ("cuda", "mps", "cpu") or (args.device == "auto" and _torch_cuda_ready()[0])
        ckpt_dir, onnx_file, ver_tag = resolve_hf_onnx_bundle(
            args.hf_repo,
            variant=args.hf_onnx_variant,
            revision=args.hf_revision,
            cache_dir=args.hf_cache_dir,
            include_safetensors=want_st,
        )
        if want_st and args.device in ("auto", "cuda") and ver_tag.endswith(f"-{args.hf_onnx_variant}"):
            ver_tag = ver_tag[: -len(f"-{args.hf_onnx_variant}")] + "-cuda"
        print(f"[edw-ai-worker] Resolved HF bundle -> {ver_tag}", flush=True)
        runner = build_inprocess_runner(
            ckpt_dir,
            onnx_file,
            model=args.model,
            version_tag=ver_tag,
            device=args.device,
            dtype=args.dtype,
            strict_device=bool(args.strict_device),
            threads=args.threads,
        )
    else:
        runner = SidecarRunner(args.laya_url, model=args.model)

    trainer_extra: list[str] = []
    if args.ca_cert:
        trainer_extra.extend(["--ca-cert", args.ca_cert])
    if args.insecure_tls:
        trainer_extra.append("--insecure-tls")
    if args.host_header:
        trainer_extra.extend(["--host-header", args.host_header])
    if isinstance(runner, InProcessTorchRunner):
        trainer_extra.append("--skip-onnx-export")
        if getattr(runner, "ckpt", ""):
            trainer_extra.extend(["--default-base-ckpt", str(runner.ckpt)])
    trainer_mgr = DistillationSubprocessManager(
        trainer_script=args.trainer_script,
        extra_args=trainer_extra,
    )
    failed_versions: set[str] = set()

    embedder: Any = None
    if args.embed_model_dir:
        from edw.knowledge.embedders import OnnxEmbedder

        cand_emb = OnnxEmbedder(
            args.embed_model_dir,
            preset=args.embed_preset,
            model_name=args.embed_model_name,
            dim=args.embed_dim,
            threads=max(2, min(args.threads, 6)),
        )
        if cand_emb.is_available():
            embedder = cand_emb
            print(
                f"[edw-ai-worker] Loaded Knowledge ONNX embedder: model={embedder.model_name} dim={embedder.dim}",
                flush=True,
            )
            if args.knowledge_serve_port > 0:
                from edw.knowledge.serve import start_background_server

                start_background_server(
                    embedder,
                    host=args.knowledge_serve_host,
                    port=args.knowledge_serve_port,
                )
        else:
            print(
                f"[edw-ai-worker] WARNING: Knowledge ONNX embedder unavailable ({getattr(cand_emb, '_init_error', '')})",
                flush=True,
            )

    processed_total = 0
    while True:
        any_work_in_cycle = False
        for t_url, t_tok, t_allow_swap in targets:
            try:
                did_work, job_id = run_once(
                    t_url,
                    t_tok,
                    runner,
                    worker_id=args.worker_id,
                    trainer_mgr=trainer_mgr if t_allow_swap else None,
                    failed_versions=failed_versions if t_allow_swap else None,
                    allow_hot_swap=t_allow_swap,
                    embedder=embedder,
                )
                if did_work:
                    any_work_in_cycle = True
                    processed_total += 1
                    print(f"[edw-ai-worker] [{t_url}] job #{job_id} processed (total={processed_total})", flush=True)
                    if args.once or (args.max_jobs and processed_total >= args.max_jobs):
                        return 0
            except urllib.error.URLError as exc:
                if args.once and len(targets) == 1:
                    raise SystemExit(f"[edw-ai-worker] connection error ({t_url}): {exc}") from exc
                print(f"[edw-ai-worker] transient poll error ({t_url}): {exc}", flush=True)
        if any_work_in_cycle:
            continue
        if args.once:
            print("[edw-ai-worker] queue empty", flush=True)
            return 0
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
