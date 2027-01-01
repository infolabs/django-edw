"""Contract tests for zero-PyTorch HTTP ONNX System-One daemon (`edw.ai.serve`)."""
from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from edw.ai import serve


class DummyDaemon:
    version_tag = "s1-v0.6.0"
    generation = 1
    onnx_path = "/tmp/laya_s1_quant.onnx"

    def infer(self, state, questions):
        answers = {}
        for qid, q in questions.items():
            iq = serve._to_internal_question(qid, q)
            if iq["t"] == "choice":
                first_key = next(iter(iq["crit"].keys()))
                answers[qid] = {
                    "type": "choice",
                    "choice": first_key,
                    "probabilities": {k: (1.0 if k == first_key else 0.0) for k in iq["crit"]},
                    "confidence": 1.0,
                    "action": {"act_probability": 0.99},
                }
            else:
                answers[qid] = {"type": "noul", "noul": 0.05, "confidence": 0.95, "action": {"act_probability": 0.99}}
        return {
            "model": self.version_tag,
            "infer_ms": 12.4,
            "answers": answers,
            "usage": {"input_tokens": 42, "output_tokens": 0},
        }

    def reload(
        self,
        *,
        ckpt_dir: str | None = None,
        onnx_path: str | None = None,
        version_tag: str | None = None,
    ) -> dict[str, object]:
        return {"ok": True, "model": version_tag or self.version_tag, "generation": self.generation + 1}


class EdwAiServeContractTests(unittest.TestCase):
    def test_render_options_and_temperature_clamping(self):
        iq = serve._to_internal_question(
            "cat",
            {
                "type": "choice",
                "instructions": "Категория?",
                "criteria": {"kultura": "Культура и театр", "chp": "ЧП и ДТП"},
            },
        )
        opts = serve._render_options(iq)
        self.assertEqual(opts, ["kultura: Культура и театр", "chp: ЧП и ДТП"])
        self.assertEqual(serve._clamp_temperature(0.1), serve.TEMP_MIN)
        self.assertEqual(serve._clamp_temperature(9.9), serve.TEMP_MAX)
        self.assertEqual(serve._clamp_temperature("bad"), 1.0)

    def test_http_health_and_v1_systemone_wire_contract(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), serve.build_http_handler(DummyDaemon()))
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as r:
                health = json.loads(r.read().decode("utf-8"))
            self.assertTrue(health["ok"])
            self.assertEqual(health["model"], "s1-v0.6.0")

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/systemone",
                data=json.dumps({
                    "model": "s1-v0.6.0",
                    "state": {"title": "Выставка"},
                    "questions": {
                        "cat": {"type": "choice", "instructions": "Рубрика?", "criteria": {"kultura": "Культура"}},
                        "ad": {"type": "noul", "instructions": "Реклама?"},
                    },
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as r2:
                out = json.loads(r2.read().decode("utf-8"))
            self.assertEqual(out["model"], "s1-v0.6.0")
            self.assertEqual(out["answers"]["cat"]["choice"], "kultura")
            self.assertAlmostEqual(out["answers"]["ad"]["noul"], 0.05)
        finally:
            httpd.shutdown()
            httpd.server_close()
