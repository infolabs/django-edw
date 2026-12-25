"""Single-process multi-threaded HTTP ONNX embedding daemon (`python -m edw.knowledge.serve`).

Keeps quantized ONNX weights (e.g. `Qwen3-Embedding-0.6B-ONNX` INT8 ~580 MB or
`multilingual-e5-small` INT8 ~130 MB) in ONE process shared by all Gunicorn workers.
"""
from __future__ import annotations

import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import sys
import threading
import time
from typing import Any

from .embedders import OnnxEmbedder

logger = logging.getLogger("edw.knowledge.serve")


def build_handler(embedder: OnnxEmbedder):
    class EmbedRequestHandler(BaseHTTPRequestHandler):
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

        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") in ("", "/health"):
                ok = embedder.is_available()
                self._send_json(
                    200 if ok else 503,
                    {
                        "ok": ok,
                        "model": embedder.model_name,
                        "preset": embedder.preset,
                        "dim": embedder.dim,
                        "error": getattr(embedder, "_init_error", ""),
                    },
                )
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.rstrip("/") != "/embed":
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(min(length, 8 * 1024 * 1024))
                body = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"bad_json: {exc}"})
                return

            texts = body.get("texts")
            if not isinstance(texts, list) or len(texts) > 128:
                self._send_json(400, {"ok": False, "error": "texts must be a list of <= 128 strings"})
                return
            is_query = bool(body.get("is_query", False))
            t0 = time.perf_counter()
            vecs_f16 = embedder.embed_f16([str(x or "") for x in texts], is_query=is_query)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if vecs_f16 is None:
                self._send_json(503, {"ok": False, "error": getattr(embedder, "_init_error", "embedder_unavailable")})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "model": embedder.model_name,
                    "dim": embedder.dim,
                    "count": len(vecs_f16),
                    "elapsed_ms": elapsed_ms,
                    "vectors_b64_f16": [base64.b64encode(v).decode("ascii") for v in vecs_f16],
                },
            )

    return EmbedRequestHandler


def start_background_server(embedder: OnnxEmbedder, *, host: str = "127.0.0.1", port: int = 8915) -> ThreadingHTTPServer:
    """Start `EmbedRequestHandler` in a daemon thread (used by `edw-ai-worker --knowledge-serve-port`)."""
    embedder.embed_f16(["Проверка прогрева индекса знаний"], is_query=True)
    server = ThreadingHTTPServer((host, int(port)), build_handler(embedder))
    th = threading.Thread(target=server.serve_forever, name="edw-knowledge-serve", daemon=True)
    th.start()
    logger.info(
        "Knowledge ONNX background daemon listening on http://%s:%d (model=%s, dim=%d)",
        host,
        port,
        embedder.model_name,
        embedder.dim,
    )
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="django-edw Local ONNX Embedding Daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8915)
    parser.add_argument("--preset", choices=("pro", "light"), default="pro")
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--model-name", default="")
    parser.add_argument("--dim", type=int, default=0)
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(name)s: %(message)s")
    embedder = OnnxEmbedder(
        args.model_dir,
        preset=args.preset,
        model_name=args.model_name,
        dim=args.dim,
        max_length=args.max_length,
        threads=args.threads,
    )
    if not embedder.is_available():
        logger.error("Failed to initialize ONNX embedder from %s", args.model_dir)
        return 1

    embedder.embed_f16(["Проверка прогрева индекса знаний"], is_query=True)
    server = ThreadingHTTPServer((args.host, args.port), build_handler(embedder))
    logger.info(
        "Knowledge ONNX daemon listening on http://%s:%d (model=%s, preset=%s, dim=%d, threads=%d)",
        args.host,
        args.port,
        embedder.model_name,
        embedder.preset,
        embedder.dim,
        args.threads,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
