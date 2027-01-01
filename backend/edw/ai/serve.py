"""Zero-PyTorch, Zero-Transformers HTTP ONNX System-One daemon (`python -m edw.ai.serve`).

Serves `Laya-EDW-S1` (`EagerBeager/laya-edw-s1`, FP32 or INT8 quantized ONNX) using ONLY
`onnxruntime`, `tokenizers`, `numpy`, and the Python standard library — sharing a single
resident ONNX session (~870 MiB RAM for INT8) across all Django/Gunicorn workers or multiple
sites on the same Docker network (`LAYA_URL=http://s1-infolabs-ope:8916`,
`AI_CHAIN=laya_http,pull_worker,stub`).

Wire-compatible with `edw.ai.backends.LayaHttpBackend`:
- `GET  /health`         -> `{"ok": true, "status": "ready", "model": "...", "generation": 1}`
- `GET  /v1/models`      -> `{"object": "list", "data": [{"id": "..."}]}`
- `POST /v1/systemone`   -> `{"model": "...", "infer_ms": ..., "answers": {...}, "usage": {...}}`
- `POST /v1/reload`      -> atomic Double-Buffered Hot-Swap of `ckpt` / `onnx_path`.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol

logger = logging.getLogger("edw.ai.serve")

QTYPES = {"choice": 0, "score": 1, "noul": 2}
QTYPE_NAMES = {0: "choice", 1: "score", 2: "noul"}
TEMP_MIN = 0.5
TEMP_MAX = 5.0
_DEFAULT_NOUL_LABELS = {"false": "false", "true": "true"}


def _clamp_temperature(t: Any, lo: float = TEMP_MIN, hi: float = TEMP_MAX) -> float:
    try:
        val = float(t)
    except (TypeError, ValueError):
        return 1.0
    if math.isnan(val) or math.isinf(val):
        return 1.0
    return min(hi, max(lo, val))


def _temp_bucket(qtype: int, k: int) -> str:
    size = "2" if k <= 2 else "3-5" if k <= 5 else "6-10" if k <= 10 else "11+"
    return f"{QTYPE_NAMES[int(qtype)]}:{size}"


def _confidence_from_probs(p: Any, k: int) -> float:
    import numpy as np

    if k < 2:
        return 1.0
    p_slice = p[:k]
    ent = float(-(p_slice * np.log(np.clip(p_slice, 1e-12, 1.0))).sum())
    return float(np.clip(1.0 - ent / math.log(k), 0.0, 1.0))


def _serialize_state(state: Any) -> str:
    if isinstance(state, str):
        return state
    return json.dumps(state, ensure_ascii=False)


def _render_criterion(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "), default=str)


def _resolve_noul_labels(labels: Any = None) -> tuple[str, str]:
    if labels is None:
        labels = _DEFAULT_NOUL_LABELS
    if not isinstance(labels, dict) or set(labels) != {"false", "true"}:
        raise ValueError("noul labels must map exactly 'false' and 'true' to distinct non-empty strings")
    f_lbl = str(labels["false"]).strip()
    t_lbl = str(labels["true"]).strip()
    if not f_lbl or not t_lbl or f_lbl == t_lbl:
        raise ValueError("noul labels must map 'false' and 'true' to distinct non-empty strings")
    return f_lbl, t_lbl


def _to_internal_question(qid: str, qdef: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(qdef, dict):
        raise TypeError(f"questions.{qid}: object required")
    t = qdef.get("type")
    if t not in QTYPES:
        raise ValueError(f"questions.{qid}: unknown type {t!r} (expected choice, score, or noul)")
    ins = qdef.get("instructions")
    if ins is None or (isinstance(ins, str) and not ins.strip()):
        raise ValueError(f"questions.{qid}: non-empty instructions required")
    if not isinstance(ins, str):
        ins = json.dumps(ins, ensure_ascii=False)

    crit = qdef.get("criteria")
    if t == "choice":
        if isinstance(crit, list):
            crit = {str(c): None for c in crit}
        if not isinstance(crit, dict) or len(crit) < 1:
            raise ValueError(f"questions.{qid}: choice requires non-empty criteria dict/list")
    elif t == "score":
        if not isinstance(crit, list) or len(crit) < 2:
            raise ValueError(f"questions.{qid}: score requires criteria list with >= 2 levels")
    elif t == "noul" and isinstance(crit, dict):
        crit = {str(k).lower(): v for k, v in crit.items()}

    out: dict[str, Any] = {"t": t, "ins": ins, "crit": crit}
    if "labels" in qdef and qdef["labels"] is not None:
        out["labels"] = qdef["labels"]
    return out


def _render_options(q: dict[str, Any]) -> list[str]:
    t, crit = q["t"], q.get("crit")
    if t != "noul" and "labels" in q:
        raise ValueError("labels is only supported for noul questions")
    if t == "choice":
        return [
            k if (v is None or v == "") else f"{k}: {_render_criterion(v)}"
            for k, v in (crit or {}).items()
        ]
    if t == "score":
        return [f"level {i}: {_render_criterion(c)}" for i, c in enumerate(crit or ())]
    crit = crit or {}
    false_label, true_label = _resolve_noul_labels(q.get("labels"))
    false_crit, true_crit = crit.get("false"), crit.get("true")
    return [
        false_label
        + ": "
        + (_render_criterion(false_crit) if false_crit not in (None, "") else "no, the statement does not hold"),
        true_label
        + ": "
        + (_render_criterion(true_crit) if true_crit not in (None, "") else "yes, the statement holds"),
    ]


class FastLayaTokenizer:
    """Lightweight `tokenizers.Tokenizer` wrapper matching `AutoTokenizer` special tokens 1:1."""

    def __init__(self, tok_dir: Path):
        from tokenizers import Tokenizer

        tok_json = tok_dir / "tokenizer.json"
        if not tok_json.is_file():
            raise FileNotFoundError(f"tokenizer.json not found in {tok_dir}")
        raw_tok = Tokenizer.from_file(str(tok_json))
        if hasattr(raw_tok, "no_truncation"):
            raw_tok.no_truncation()
        elif hasattr(raw_tok, "truncation"):
            raw_tok.truncation = None
        if hasattr(raw_tok, "no_padding"):
            raw_tok.no_padding()
        elif hasattr(raw_tok, "padding"):
            raw_tok.padding = None
        self._tok = (
            raw_tok.compile()
            if hasattr(raw_tok, "compile") and not hasattr(raw_tok, "encode")
            else raw_tok
        )

        cfg_file = tok_dir / "tokenizer_config.json"
        tcfg = json.loads(cfg_file.read_text(encoding="utf-8")) if cfg_file.is_file() else {}

        def _tok_str(key: str, fallback: str) -> str:
            raw = tcfg.get(key, fallback)
            if isinstance(raw, dict):
                return str(raw.get("content") or fallback)
            return str(raw or fallback)

        self.cls_token = _tok_str("cls_token", "<bos>")
        self.sep_token = _tok_str("sep_token", "<eos>")
        self.mask_token = _tok_str("mask_token", "<mask>")
        self.pad_token = _tok_str("pad_token", "<pad>")

        self.cls_token_id = self._require_id(self.cls_token)
        self.sep_token_id = self._require_id(self.sep_token)
        self.mask_token_id = self._require_id(self.mask_token)
        self.pad_token_id = self._require_id(self.pad_token)

    def _require_id(self, token: str) -> int:
        tid = self._tok.token_to_id(token)
        if tid is None:
            raise ValueError(f"Special token {token!r} missing in tokenizer vocabulary")
        return int(tid)

    def encode_ids(self, text: str, max_tokens: int | None = None) -> list[int]:
        ids = list(self._tok.encode(text, add_special_tokens=False).ids)
        return ids[:max_tokens] if max_tokens is not None else ids


class PureOnnxS1Daemon:
    """Thread-safe pure ONNX Runtime System-One engine with Double-Buffered Hot-Swap."""

    def __init__(
        self,
        *,
        ckpt_dir: str,
        onnx_path: str,
        version_tag: str = "s1-onnx",
        threads: int = 6,
        max_batch: int = 8,
    ):
        self._lock = threading.RLock()
        self.threads = max(1, int(threads))
        self.max_batch = max(1, min(int(max_batch), 64))
        self.ckpt_dir = ckpt_dir
        self.onnx_path = onnx_path
        self.version_tag = version_tag
        self.generation = 0
        self._bundle: dict[str, Any] | None = None
        self.reload(ckpt_dir=ckpt_dir, onnx_path=onnx_path, version_tag=version_tag)

    def _load_bundle(self, ckpt_dir: str, onnx_path: str) -> dict[str, Any]:
        import onnxruntime as ort

        cdir = Path(ckpt_dir)
        cfg_path = cdir / "rl_agent_config.json"
        if not cfg_path.is_file():
            raise FileNotFoundError(f"rl_agent_config.json not found in {cdir}")
        if not os.path.isfile(onnx_path):
            raise FileNotFoundError(f"ONNX file not found: {onnx_path}")

        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        tok = FastLayaTokenizer(cdir / "tokenizer")

        so = ort.SessionOptions()
        so.intra_op_num_threads = self.threads
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        avail = ort.get_available_providers()
        providers = (
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if "CUDAExecutionProvider" in avail
            else ["CPUExecutionProvider"]
        )
        try:
            sess = ort.InferenceSession(onnx_path, so, providers=providers)
        except Exception:  # noqa: BLE001
            sess = ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])

        temp_raw = cfg.get("temperature", [1.0, 1.0, 1.0])
        temp_by_opt_raw = cfg.get("temperature_by_options", {})
        return {
            "cfg": cfg,
            "tok": tok,
            "session": sess,
            "temperature": [_clamp_temperature(t) for t in temp_raw],
            "temperature_by_options": {k: _clamp_temperature(v) for k, v in temp_by_opt_raw.items()},
        }

    def reload(
        self,
        *,
        ckpt_dir: str | None = None,
        onnx_path: str | None = None,
        version_tag: str | None = None,
    ) -> dict[str, Any]:
        eff_ckpt = ckpt_dir or self.ckpt_dir
        eff_onnx = onnx_path or self.onnx_path
        eff_ver = version_tag or self.version_tag
        t0 = time.perf_counter()
        new_bundle = self._load_bundle(eff_ckpt, eff_onnx)
        # Warmup pass in staging buffer before atomic swap
        self._infer_with_bundle(
            new_bundle,
            {"title": "Warmup", "text": "Warmup"},
            {"w": {"type": "noul", "instructions": "Warmup?"}},
        )
        warmup_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        with self._lock:
            self._bundle = new_bundle
            self.ckpt_dir = eff_ckpt
            self.onnx_path = eff_onnx
            self.version_tag = eff_ver
            self.generation += 1
            gen = self.generation
        return {"ok": True, "model": eff_ver, "generation": gen, "warmup_ms": warmup_ms}

    def _build_sequence(
        self,
        tok: FastLayaTokenizer,
        state_ids: list[int],
        q: dict[str, Any],
        max_len: int,
        head_max_len: int,
        truncate_left: bool,
    ) -> tuple[list[int], list[int], list[str]]:
        opts = _render_options(q)
        ins = str(q["ins"]).replace(tok.mask_token, " ")
        head_ids = tok.encode_ids(f"{q['t']} question: {ins}")
        opt_ids: list[list[int]] = []
        for opt_str in opts:
            o_toks = tok.encode_ids(" " + opt_str.replace(tok.mask_token, " "), max_tokens=48)
            opt_ids.append([tok.mask_token_id] + o_toks)

        opt_budget = head_max_len - sum(len(o) for o in opt_ids)
        if opt_budget < 16:
            per = max(4, (head_max_len - 16) // max(1, len(opt_ids)))
            opt_ids = [o[:per] for o in opt_ids]
            opt_budget = head_max_len - sum(len(o) for o in opt_ids)
        head_ids = head_ids[: max(8, opt_budget)]

        ids = [tok.cls_token_id] + head_ids + [tok.sep_token_id]
        markers: list[int] = []
        for o in opt_ids:
            markers.append(len(ids))
            ids.extend(o)
        ids.append(tok.sep_token_id)

        room = max(0, max_len - len(ids) - 1)
        st = state_ids[max(0, len(state_ids) - room) :] if truncate_left else state_ids[:room]
        ids = ids + st + [tok.sep_token_id]
        return ids[:max_len], [m for m in markers if m < max_len], opts

    def _infer_with_bundle(
        self,
        bundle: dict[str, Any],
        state: Any,
        questions: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        import numpy as np

        qids = list(questions.keys())
        if not qids:
            return {
                "model": self.version_tag,
                "infer_ms": 0.0,
                "answers": {},
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }

        t0 = time.perf_counter()
        cfg = bundle["cfg"]
        tok: FastLayaTokenizer = bundle["tok"]
        max_len = int(cfg.get("max_len", 512))
        head_max_len = int(cfg.get("head_max_len", 192))
        truncate_left = isinstance(state, list)

        # Tokenize shared state ONCE across all questions in the batch
        shared_state_ids = tok.encode_ids(_serialize_state(state).replace(tok.mask_token, " "))

        items: list[dict[str, Any]] = []
        internal_qs: list[dict[str, Any]] = []
        for qid in qids:
            iq = _to_internal_question(qid, questions[qid])
            seq, markers, opts = self._build_sequence(
                tok,
                shared_state_ids,
                iq,
                max_len=max_len,
                head_max_len=head_max_len,
                truncate_left=truncate_left,
            )
            if len(markers) != len(opts):
                raise ValueError(f"question {qid!r} options exceed head_max_len={head_max_len}")
            items.append({"ids": seq, "markers": markers, "qtype": QTYPES[iq["t"]]})
            internal_qs.append(iq)

        n = len(items)
        chunk_sz = max(1, int(getattr(self, "max_batch", 8)))
        n_tokens = 0
        row_outputs: list[tuple[Any, Any]] = []

        for start in range(0, n, chunk_sz):
            chunk = items[start : start + chunk_sz]
            cn = len(chunk)
            seq_l = max(len(it["ids"]) for it in chunk)
            kmax = max(len(it["markers"]) for it in chunk)

            input_ids = np.full((cn, seq_l), tok.pad_token_id, dtype=np.int64)
            attention_mask = np.zeros((cn, seq_l), dtype=np.int64)
            marker_pos = np.zeros((cn, kmax), dtype=np.int64)
            marker_mask = np.zeros((cn, kmax), dtype=bool)
            qtype_arr = np.array([it["qtype"] for it in chunk], dtype=np.int64)

            for i, it in enumerate(chunk):
                l_i = len(it["ids"])
                input_ids[i, :l_i] = it["ids"]
                attention_mask[i, :l_i] = 1
                k_i = len(it["markers"])
                marker_pos[i, :k_i] = it["markers"]
                marker_mask[i, :k_i] = True

            c_logits, c_act_logits = bundle["session"].run(
                ["logits", "act_logits"],
                {
                    "input_ids": input_ids,
                    "attention_mask": attention_mask,
                    "marker_pos": marker_pos,
                    "marker_mask": marker_mask,
                    "qtype": qtype_arr,
                },
            )
            n_tokens += int(attention_mask.sum())
            for i, it in enumerate(chunk):
                k_i = len(it["markers"])
                row_outputs.append((c_logits[i, :k_i], c_act_logits[i]))

        temp_by_opt = bundle["temperature_by_options"]
        temps = bundle["temperature"]
        answers: dict[str, Any] = {}

        for r, qid in enumerate(qids):
            iq = internal_qs[r]
            k = len(items[r]["markers"])
            qt = QTYPES[iq["t"]]
            t_scale = temp_by_opt.get(_temp_bucket(qt, k), temps[qt])
            r_logits, r_act_logits = row_outputs[r]
            act_exp = np.exp(r_act_logits - np.max(r_act_logits))
            act_p = act_exp / np.sum(act_exp)
            z = r_logits / t_scale
            p = np.exp(z - np.max(z))
            p = p / np.sum(p)

            conf_score = round(_confidence_from_probs(p, k), 4)
            ext = {"act_probability": round(float(act_p[0]), 4)}

            if iq["t"] == "choice":
                keys = list(iq["crit"].keys())
                answers[qid] = {
                    "type": "choice",
                    "choice": keys[int(np.argmax(p))],
                    "probabilities": {kk: round(float(v), 4) for kk, v in zip(keys, p)},
                    "confidence": conf_score,
                    "action": ext,
                }
            elif iq["t"] == "score":
                exp_score = float((np.arange(k) * p).sum())
                answers[qid] = {
                    "type": "score",
                    "score": round(exp_score, 4),
                    "legend": {str(i): c for i, c in enumerate(iq["crit"])},
                    "probabilities": {str(i): round(float(v), 4) for i, v in enumerate(p)},
                    "confidence": conf_score,
                    "action": ext,
                }
            else:
                p_true = float(p[1])
                answers[qid] = {
                    "type": "noul",
                    "noul": round(p_true, 4),
                    "confidence": round(max(p_true, 1.0 - p_true), 4),
                    "action": ext,
                }

        infer_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "model": self.version_tag,
            "infer_ms": infer_ms,
            "answers": answers,
            "usage": {"input_tokens": n_tokens, "output_tokens": 0},
        }

    def infer(self, state: Any, questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            bundle = self._bundle
        if bundle is None:
            raise RuntimeError("ONNX bundle not initialized")
        return self._infer_with_bundle(bundle, state, questions)


class S1DaemonProtocol(Protocol):
    version_tag: str
    generation: int
    onnx_path: str

    def infer(self, state: Any, questions: dict[str, dict[str, Any]]) -> dict[str, Any]: ...
    def reload(
        self,
        *,
        ckpt_dir: str | None = None,
        onnx_path: str | None = None,
        version_tag: str | None = None,
    ) -> dict[str, Any]: ...


def build_http_handler(daemon: S1DaemonProtocol):
    class S1RequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            p = self.path.split("?", 1)[0].rstrip("/")
            if p in ("", "/health"):
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "status": "ready",
                        "model": daemon.version_tag,
                        "generation": daemon.generation,
                        "onnx_path": daemon.onnx_path,
                    },
                )
                return
            if p == "/v1/models":
                self._send_json(200, {"object": "list", "data": [{"id": daemon.version_tag, "object": "model"}]})
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:
            p = self.path.split("?", 1)[0].rstrip("/")
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(min(length, 8 * 1024 * 1024))
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, OSError) as exc:
                self._send_json(400, {"ok": False, "error": f"bad_json: {exc}"})
                return

            if p in ("/v1/systemone", "/v1/classifier"):
                try:
                    state = body.get("state")
                    questions = body.get("questions")
                    if state is None or not isinstance(questions, dict) or not (1 <= len(questions) <= 128):
                        self._send_json(422, {"ok": False, "error": "valid 'state' and 1..128 'questions' required"})
                        return
                    out = daemon.infer(state, questions)
                    self._send_json(200, out)
                except (ValueError, TypeError) as exc:
                    self._send_json(422, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    logger.exception("S1 inference failed")
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if p == "/v1/reload":
                try:
                    res = daemon.reload(
                        ckpt_dir=body.get("ckpt") or None,
                        onnx_path=body.get("onnx_path") or None,
                        version_tag=body.get("version") or None,
                    )
                    self._send_json(200, res)
                except Exception as exc:
                    logger.exception("S1 reload failed")
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    return S1RequestHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Single-process HTTP ONNX System-One daemon (Laya-EDW-S1)")
    parser.add_argument("--host", default=os.environ.get("S1_SERVE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("S1_SERVE_PORT", "8916")))
    parser.add_argument("--ckpt", required=True, help="Directory with rl_agent_config.json and tokenizer/")
    parser.add_argument("--onnx", required=True, help="Path to laya_s1_quant.onnx or laya_s1_fp32.onnx")
    parser.add_argument("--version", default=os.environ.get("S1_MODEL_VERSION", "s1-v0.6.0"))
    parser.add_argument("--threads", type=int, default=int(os.environ.get("S1_THREADS", "6")))
    parser.add_argument("--max-batch", type=int, default=int(os.environ.get("S1_MAX_BATCH", "8")))
    ns = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    daemon = PureOnnxS1Daemon(
        ckpt_dir=ns.ckpt,
        onnx_path=ns.onnx,
        version_tag=ns.version,
        threads=ns.threads,
        max_batch=ns.max_batch,
    )
    server = ThreadingHTTPServer((ns.host, ns.port), build_http_handler(daemon))
    logger.info(
        "Laya-EDW-S1 ONNX daemon listening on %s:%d (model=%s, onnx=%s, threads=%d)",
        ns.host,
        ns.port,
        ns.version,
        ns.onnx,
        ns.threads,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
