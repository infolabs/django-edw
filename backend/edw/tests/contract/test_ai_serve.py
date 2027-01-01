"""Contract tests for zero-PyTorch HTTP ONNX System-One daemon (`edw.ai.serve`)."""
from __future__ import annotations

import importlib.util
import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from edw.ai import serve

_HAS_NUMPY = importlib.util.find_spec("numpy") is not None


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

    @unittest.skipUnless(_HAS_NUMPY, "numpy is optional in base non-ML test environments")
    def test_micro_batch_chunking_preserves_question_order(self):
        class FakeEncoding:
            def __init__(self, ids: list[int]):
                self.ids = ids

        class FakeTok:
            cls_token = "<bos>"
            sep_token = "<eos>"
            mask_token = "<mask>"
            pad_token = "<pad>"
            cls_token_id = 1
            sep_token_id = 2
            mask_token_id = 3
            pad_token_id = 0

            def encode_ids(self, text: str, max_tokens: int | None = None) -> list[int]:
                ids = [10 + (ord(ch) % 20) for ch in text]
                return ids[:max_tokens] if max_tokens is not None else ids

        batch_sizes_seen: list[int] = []

        class FakeSession:
            def run(self, _outputs, feeds):
                import numpy as np

                bsz = int(feeds["input_ids"].shape[0])
                kmax = int(feeds["marker_pos"].shape[1])
                batch_sizes_seen.append(bsz)
                logits = np.zeros((bsz, kmax), dtype=np.float32)
                for row_idx in range(bsz):
                    last_valid = int(feeds["marker_mask"][row_idx].sum()) - 1
                    logits[row_idx, last_valid] = 3.0
                act_logits = np.tile(np.array([[2.0, -1.0]], dtype=np.float32), (bsz, 1))
                return [logits, act_logits]

        daemon = serve.PureOnnxS1Daemon.__new__(serve.PureOnnxS1Daemon)
        daemon._lock = threading.RLock()
        daemon.max_batch = 4
        daemon.version_tag = "s1-v0.6.0"
        daemon.generation = 1
        daemon.onnx_path = "/tmp/fake.onnx"
        daemon._bundle = {
            "cfg": {"max_len": 128, "head_max_len": 64},
            "tok": FakeTok(),
            "session": FakeSession(),
            "temperature": [1.0, 1.0, 1.0],
            "temperature_by_options": {},
        }

        questions = {
            f"q{i:02d}": (
                {"type": "noul", "instructions": f"Вопрос {i}?"}
                if i % 2 == 0
                else {"type": "choice", "instructions": f"Рубрика {i}?", "criteria": {"a": "А", "b": "Б", "c": "В"}}
            )
            for i in range(11)
        }
        res = daemon.infer({"title": "Тест батчинга", "text": "Проверка чанкинга"}, questions)
        self.assertEqual(batch_sizes_seen, [4, 4, 3])
        self.assertEqual(list(res["answers"].keys()), [f"q{i:02d}" for i in range(11)])
        self.assertEqual(res["answers"]["q01"]["choice"], "c")
        self.assertGreater(res["answers"]["q00"]["noul"], 0.9)
