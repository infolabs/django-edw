"""System-One backends, atomic ONNX hot-reload, zero-dependency HTTP client, and Uncertainty Routing."""
from __future__ import annotations

from contextlib import contextmanager
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from django.core.cache import cache

from . import conf
from .protocol import Answer, DecisionBackend, DecisionResult, Question, Timer

log = logging.getLogger(__name__)
_DECIDE_CTX = threading.local()

WORKER_HEARTBEAT_KEY = "edw:ai:worker_heartbeat"
LEGACY_PUB_HEARTBEAT_KEY = "edwpub:ai:worker_heartbeat"


def set_current_entity_id(entity_id: int | None) -> None:
    _DECIDE_CTX.entity_id = entity_id


def get_current_entity_id() -> int | None:
    return getattr(_DECIDE_CTX, "entity_id", None)


@contextmanager
def entity_context(entity_id: int | None):
    prev = get_current_entity_id()
    set_current_entity_id(entity_id)
    try:
        yield
    finally:
        set_current_entity_id(prev)


def _urllib_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict[str, Any]]:
    headers = {"Accept": "application/json", "User-Agent": "django-edw-ai/0.3"}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        raw = resp.read().decode("utf-8")
        return int(status), (json.loads(raw) if raw else {})


class LayaHttpBackend(DecisionBackend):
    """Laya HTTP sidecar (`POST /v1/systemone`) over zero-dependency `urllib.request`."""

    key = "laya_http"

    def __init__(self, url: str | None = None, timeout: float | None = None):
        self.url = str(url or conf.ai("laya_url") or "http://127.0.0.1:8911").rstrip("/")
        self.timeout = float(timeout or conf.ai("laya_timeout") or 15.0)

    def available(self) -> bool:
        try:
            status, _ = _urllib_json(f"{self.url}/health", method="GET", timeout=2.0)
            return status == 200
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return False

    def reload_remote(self, *, onnx_path: str = "", ckpt: str = "") -> dict[str, Any]:
        payload = {k: v for k, v in (("onnx_path", onnx_path), ("ckpt", ckpt)) if v}
        _, data = _urllib_json(f"{self.url}/v1/reload", method="POST", payload=payload, timeout=self.timeout)
        return data

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        payload = {
            "model": conf.ai("laya_model"),
            "state": state,
            "questions": {k: q.as_payload() for k, q in questions.items()},
            "deadline_ms": int(self.timeout * 1000),
        }
        with Timer() as t:
            _, data = _urllib_json(f"{self.url}/v1/systemone", method="POST", payload=payload, timeout=self.timeout)
        return DecisionResult(
            backend=self.key,
            model=str(data.get("model") or ""),
            latency_ms=t.ms,
            raw={"infer_ms": data.get("infer_ms")},
            answers={k: Answer.from_payload(v) for k, v in (data.get("answers") or {}).items()},
        )


class LayaOnnxBackend(DecisionBackend):
    """In-process `laya.onnx_agent.ONNXAgent` with zero-downtime atomic hot-reload."""

    key = "laya_onnx"
    _lock = threading.RLock()
    _agent: Any = None
    _loaded_sig: tuple[str, str, float] | None = None
    _generation: int = 0
    _agent_factory: Callable[..., Any] | None = None

    @classmethod
    def _build_onnx_agent(cls, ckpt: str, onnx_path: str) -> Any:
        if cls._agent_factory is not None:
            return cls._agent_factory(ckpt, onnx_path=onnx_path)
        from laya.onnx_agent import ONNXAgent  # type: ignore

        return ONNXAgent(ckpt, onnx_path=onnx_path)

    @classmethod
    def reload_model(cls, *, ckpt: str | None = None, onnx_path: str | None = None) -> dict[str, Any]:
        """Atomically construct a new ONNXAgent in staging memory and swap the active reference."""
        eff_ckpt = ckpt if ckpt is not None else str(conf.ai("laya_onnx_ckpt") or "")
        eff_onnx = onnx_path if onnx_path is not None else str(conf.ai("laya_onnx_path") or "")
        if not eff_onnx or not os.path.exists(eff_onnx):
            raise FileNotFoundError(f"ONNX-файл модели не найден: {eff_onnx!r}")
        mtime = os.path.getmtime(eff_onnx)
        new_agent = cls._build_onnx_agent(eff_ckpt, eff_onnx)
        with cls._lock:
            cls._agent = new_agent
            cls._loaded_sig = (eff_ckpt, eff_onnx, mtime)
            cls._generation += 1
            gen = cls._generation
        return {"generation": gen, "ckpt": eff_ckpt, "onnx_path": eff_onnx, "mtime": mtime}

    def _get_agent(self):
        eff_ckpt = str(conf.ai("laya_onnx_ckpt") or "")
        eff_onnx = str(conf.ai("laya_onnx_path") or "")
        mtime = os.path.getmtime(eff_onnx) if (eff_onnx and os.path.exists(eff_onnx)) else 0.0
        sig = (eff_ckpt, eff_onnx, mtime)
        agent = LayaOnnxBackend._agent
        if agent is not None and LayaOnnxBackend._loaded_sig == sig:
            return agent
        with LayaOnnxBackend._lock:
            if LayaOnnxBackend._agent is not None and LayaOnnxBackend._loaded_sig == sig:
                return LayaOnnxBackend._agent
            LayaOnnxBackend.reload_model(ckpt=eff_ckpt, onnx_path=eff_onnx)
            return LayaOnnxBackend._agent

    def available(self) -> bool:
        path = conf.ai("laya_onnx_path")
        return bool(path) and os.path.exists(str(path))

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        agent = self._get_agent()
        with Timer() as t:
            data = agent.system_one(state, {k: q.as_payload() for k, q in questions.items()})
        answers = data.get("answers", data) if isinstance(data, dict) else {}
        return DecisionResult(
            backend=self.key,
            model=str(conf.ai("laya_model") or ""),
            latency_ms=t.ms,
            raw={"generation": LayaOnnxBackend._generation},
            answers={k: Answer.from_payload(v) for k, v in answers.items()},
        )


class LayaTorchBackend(DecisionBackend):
    """In-process PyTorch `laya.agent.Agent` (CUDA / MPS / CPU) with atomic hot-reload."""

    key = "laya_torch"
    _lock = threading.RLock()
    _agent: Any = None
    _loaded_sig: tuple[str, str, float] | None = None
    _generation: int = 0
    _agent_factory: Callable[..., Any] | None = None

    @classmethod
    def _build_torch_agent(cls, ckpt: str, device: str) -> Any:
        if cls._agent_factory is not None:
            return cls._agent_factory(ckpt, device=device)
        from .pull_worker import prepare_torch_cuda_environment

        prepare_torch_cuda_environment(device)
        from laya.agent import Agent  # type: ignore

        return Agent(ckpt, device=device)

    @classmethod
    def reload_model(cls, *, ckpt: str | None = None, device: str | None = None) -> dict[str, Any]:
        eff_ckpt = ckpt if ckpt is not None else str(conf.ai("laya_ckpt") or conf.ai("laya_onnx_ckpt") or "")
        eff_dev = device if device is not None else str(conf.ai("laya_device") or "cuda")
        st_path = os.path.join(eff_ckpt, "model.safetensors")
        if not eff_ckpt or not os.path.isfile(st_path):
            raise FileNotFoundError(f"model.safetensors не найден в чекпоинте: {eff_ckpt!r}")
        mtime = os.path.getmtime(st_path)
        new_agent = cls._build_torch_agent(eff_ckpt, eff_dev)
        with cls._lock:
            cls._agent = new_agent
            cls._loaded_sig = (eff_ckpt, eff_dev, mtime)
            cls._generation += 1
            gen = cls._generation
        return {"generation": gen, "ckpt": eff_ckpt, "device": eff_dev, "mtime": mtime}

    def _get_agent(self):
        eff_ckpt = str(conf.ai("laya_ckpt") or conf.ai("laya_onnx_ckpt") or "")
        eff_dev = str(conf.ai("laya_device") or "cuda")
        st_path = os.path.join(eff_ckpt, "model.safetensors")
        mtime = os.path.getmtime(st_path) if (eff_ckpt and os.path.isfile(st_path)) else 0.0
        sig = (eff_ckpt, eff_dev, mtime)
        agent = LayaTorchBackend._agent
        if agent is not None and LayaTorchBackend._loaded_sig == sig:
            return agent
        with LayaTorchBackend._lock:
            if LayaTorchBackend._agent is not None and LayaTorchBackend._loaded_sig == sig:
                return LayaTorchBackend._agent
            LayaTorchBackend.reload_model(ckpt=eff_ckpt, device=eff_dev)
            return LayaTorchBackend._agent

    def available(self) -> bool:
        eff_ckpt = str(conf.ai("laya_ckpt") or conf.ai("laya_onnx_ckpt") or "")
        if not eff_ckpt or not os.path.isfile(os.path.join(eff_ckpt, "model.safetensors")):
            return False
        try:
            import torch  # type: ignore  # noqa: F401
        except ImportError:
            return False
        return True

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        agent = self._get_agent()
        with Timer() as t:
            data = agent.system_one(state, {k: q.as_payload() for k, q in questions.items()})
        answers = data.get("answers", data) if isinstance(data, dict) else {}
        return DecisionResult(
            backend=self.key,
            model=str(conf.ai("laya_model") or ""),
            latency_ms=t.ms,
            raw={"generation": LayaTorchBackend._generation},
            answers={k: Answer.from_payload(v) for k, v in answers.items()},
        )


class JevBackend(DecisionBackend):
    """TypeSafe AI Jev teacher backend through optional `typesafe_sdk` (`django-edw[jev]`)."""

    key = "jev"

    def _api_key(self) -> str:
        return os.environ.get(str(conf.ai("jev_api_key_env") or "TYPESAFE_API_KEY"), "")

    def available(self) -> bool:
        if not conf.ai("jev_enabled") or not self._api_key():
            return False
        try:
            import typesafe_sdk  # noqa: F401
        except ImportError:
            return False
        return True

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        from typesafe_sdk import Choice, Noul, Score, TypeSafeClient

        builders = {"choice": Choice, "noul": Noul, "score": Score}
        sdk_questions = {}
        for key, q in questions.items():
            kwargs: dict[str, Any] = {"instructions": q.instructions}
            if q.criteria is not None:
                kwargs["criteria"] = q.criteria
            sdk_questions[key] = builders[q.type](**kwargs)
        client_kwargs: dict[str, Any] = {"api_key": self._api_key(), "timeout": conf.ai("jev_timeout")}
        if conf.ai("jev_model"):
            client_kwargs["model"] = conf.ai("jev_model")
        with Timer() as t:
            with TypeSafeClient(**client_kwargs) as client:
                resp = client.system_one(state=state, questions=sdk_questions)
        answers = {k: Answer.from_payload(a.model_dump()) for k, a in resp.answers.items()}
        return DecisionResult(
            backend=self.key,
            model=getattr(resp, "model", "") or "",
            latency_ms=t.ms,
            answers=answers,
        )


class StubBackend(DecisionBackend):
    """Deterministic offline lexical heuristic (including 4-way clinical polarity detection)."""

    key = "stub"

    _GENERIC_STOP_STEMS = frozenset({
        "област", "респуб", "район", "районн", "округ", "город", "городс",
        "систем", "портал", "проект", "работа", "докуме", "информ", "платфо",
        "регион", "призна", "пациен", "клинич", "статус", "описан", "осмотр",
        "раздел", "характ", "относи", "матери", "редкие", "редкий", "редкая",
        "наслед", "заболе", "болезн", "синдро", "патоло", "орфанн", "наруше",
        "пораже", "врожде", "врождё", "хронич", "первич", "вторич", "генети",
        "моноге", "формы", "форма",
    })
    _NEGATION_MARKERS = (
        "нет ", "не выявл", "отрица", "исключ", "отсутств", "без ", "не отм", "не наблюд", "no ", "denies ", "absent",
    )
    _FAMILY_MARKERS = (
        "у матер", "у отца", "у брат", "у сестр", "у бабушк", "у дедушк",
        "родствен", "семейн", "анамнез семь", "family history",
    )
    _POLARITY_OPTIONS = frozenset({"present", "absent", "family_or_history", "not_applicable"})

    @classmethod
    def _words(cls, text: str) -> set[str]:
        return {
            w[:6]
            for w in re.findall(r"[a-zа-яё0-9]{4,}", (text or "").lower())
            if w[:6] not in cls._GENERIC_STOP_STEMS
        }

    @classmethod
    def _extract_quoted_target(cls, instructions: str) -> str:
        m = re.search(r"«([^»]+)»", instructions or "")
        return m.group(1) if m else (instructions or "")

    @classmethod
    def _polarity_for_target(cls, full_text: str, target_desc: str) -> Answer:
        target_stems = cls._words(target_desc)
        if not target_stems:
            return Answer(
                type="choice",
                choice="not_applicable",
                confidence=0.85,
                probabilities={"present": 0.05, "absent": 0.05, "family_or_history": 0.05, "not_applicable": 0.85},
            )
        sentences = [s.strip().lower() for s in re.split(r"[.!?\n;]+", full_text or "") if s.strip()]
        best_polarity: str | None = None
        best_hits = 0
        for sentence in sentences:
            subclauses = [c.strip() for c in re.split(r"(?:,\s*|\s+[—–]\s+)", sentence) if c.strip()]
            prev_negated = False
            for sub in subclauses:
                padded = f" {sub} "
                has_own_neg = any(m in padded for m in cls._NEGATION_MARKERS)
                carried_neg = prev_negated and (sub.startswith("ни ") or sub.startswith("а также "))
                is_neg = has_own_neg or carried_neg
                is_fam = any(m in padded for m in cls._FAMILY_MARKERS)
                prev_negated = is_neg
                c_stems = cls._words(sub)
                hits = len(c_stems & target_stems)
                if hits <= 0:
                    continue
                if is_neg:
                    pol = "absent"
                elif is_fam:
                    pol = "family_or_history"
                else:
                    pol = "present"
                # Prefer higher stem overlap; if tied, explicit patient assertion beats family mention
                if hits > best_hits or (hits == best_hits and best_polarity == "family_or_history" and pol != "family_or_history"):
                    best_hits = hits
                    best_polarity = pol

        if best_polarity is None:
            probs = {"present": 0.06, "absent": 0.04, "family_or_history": 0.04, "not_applicable": 0.86}
            return Answer(type="choice", choice="not_applicable", confidence=0.86, probabilities=probs)

        win_p = min(0.92, 0.64 + 0.12 * best_hits)
        rem = round((1.0 - win_p) / 3.0, 4)
        probs = {k: (round(win_p, 4) if k == best_polarity else rem) for k in ("present", "absent", "family_or_history", "not_applicable")}
        return Answer(type="choice", choice=best_polarity, confidence=probs[best_polarity], probabilities=probs)

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        if isinstance(state, dict):
            text = "\n".join(str(state.get(k) or "") for k in ("title", "subtitle", "lead", "text") if state.get(k))
        else:
            text = str(state or "")
        words = self._words(text)
        answers: dict[str, Answer] = {}
        with Timer() as t:
            for key, q in questions.items():
                if q.type == "choice":
                    crit = q.criteria if isinstance(q.criteria, dict) else {}
                    if set(crit.keys()) == self._POLARITY_OPTIONS:
                        target_desc = self._extract_quoted_target(q.instructions)
                        answers[key] = self._polarity_for_target(text, target_desc)
                        continue
                    raw_hits = {
                        opt: len(words & self._words(f"{opt} {desc or ''}"))
                        for opt, desc in crit.items()
                    }
                    if not raw_hits or max(raw_hits.values()) == 0:
                        n_opts = max(1, len(raw_hits))
                        uniform = {opt: 1.0 / n_opts for opt in raw_hits}
                        answers[key] = Answer(
                            type="choice",
                            choice=None,
                            confidence=0.0,
                            probabilities=uniform,
                        )
                    else:
                        scores = {opt: h + 0.05 for opt, h in raw_hits.items()}
                        total = sum(scores.values()) or 1.0
                        probs = {k: v / total for k, v in scores.items()}
                        best = max(probs, key=lambda k: probs[k])
                        conf_val = min(probs[best], 0.45 if raw_hits[best] < 2 and len(raw_hits) == 1 else probs[best])
                        answers[key] = Answer(
                            type="choice",
                            choice=best,
                            confidence=conf_val,
                            probabilities=probs,
                        )
                elif q.type == "noul":
                    target = self._extract_quoted_target(q.instructions)
                    hit = len(words & self._words(target))
                    answers[key] = Answer(type="noul", noul=min(0.92, 0.20 + 0.26 * hit))
                else:
                    levels = len(q.criteria or []) or 2
                    answers[key] = Answer(type="score", score=(levels - 1) / 2, confidence=0.3)
        return DecisionResult(backend=self.key, model="keyword-stub", latency_ms=t.ms, answers=answers)


class PullWorkerBackend(DecisionBackend):
    """Zero-inbound-port bridge to an active outbound System-One pull-worker (`edw-ai-worker`)."""

    key = "pull_worker"
    HEARTBEAT_KEY = WORKER_HEARTBEAT_KEY

    @classmethod
    def get_heartbeat(cls) -> dict[str, Any] | None:
        hb = cache.get(cls.HEARTBEAT_KEY)
        if not isinstance(hb, dict):
            hb = cache.get(LEGACY_PUB_HEARTBEAT_KEY)
        return hb if isinstance(hb, dict) else None

    def available(self) -> bool:
        if not conf.resolve_worker_token() or conf.get_ai_model("job") is None:
            return False
        hb = self.get_heartbeat()
        if not isinstance(hb, dict):
            return False
        ttl = float(conf.ai("pull_worker_heartbeat_ttl") or 20.0)
        return (time.time() - float(hb.get("ts") or 0.0)) <= ttl

    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        Job = conf.get_ai_model("job")
        if Job is None:
            raise RuntimeError("EDW_AI['job_model'] не настроен")

        ctx_eid = get_current_entity_id()
        transient = ctx_eid is None
        entity_fk = Job._meta.get_field("entity")
        if ctx_eid is not None:
            anchor_id: int | None = int(ctx_eid)
        elif getattr(entity_fk, "null", True):
            anchor_id = None
        else:
            from edw.models.entity import EntityModel

            anchor_id = EntityModel.objects.order_by("id").values_list("pk", flat=True).first()
            if not anchor_id:
                raise RuntimeError("В БД нет ни одной сущности Entity для привязки AIJob")

        wait_timeout = float(conf.ai("pull_worker_wait_timeout") or 4.5)
        poll_sleep = max(0.01, float(conf.ai("pull_worker_poll_interval") or 0.025))
        job = Job.objects.create(
            entity_id=anchor_id,
            kind="sync_decide",
            state="queued",
            payload={
                "state": state,
                "questions": {k: q.as_payload() for k, q in questions.items()},
            },
        )
        deadline = time.monotonic() + max(0.3, wait_timeout)
        try:
            done_row: dict[str, Any] | None = None
            with Timer() as t:
                while time.monotonic() < deadline:
                    row = (
                        Job.objects.filter(pk=job.pk)
                        .values("state", "result", "backend", "error", "taken_by")
                        .first()
                    )
                    if row is None:
                        raise RuntimeError(f"AIJob #{job.pk} удалена до получения ответа")
                    st = row["state"]
                    if st == "done":
                        done_row = row
                        break
                    if st == "failed":
                        raise RuntimeError(f"pull-worker ошибка: {row.get('error') or 'unknown'}")
                    time.sleep(poll_sleep)
            if done_row is None:
                raise TimeoutError(f"pull-worker не ответил за {wait_timeout:.1f} с")
            rd = (done_row.get("result") or {}).get("raw_decision") or {}
            ans_map = {k: Answer.from_payload(v) for k, v in (rd.get("answers") or {}).items()}
            return DecisionResult(
                backend=str(rd.get("backend") or done_row.get("backend") or self.key),
                model=str(rd.get("model") or conf.ai("laya_model") or ""),
                latency_ms=t.ms,
                raw={
                    "worker": done_row.get("taken_by") or "",
                    "infer_ms": rd.get("latency_ms"),
                    "job_id": job.pk,
                },
                answers=ans_map,
            )
        finally:
            if transient:
                Job.objects.filter(pk=job.pk).delete()
            elif conf.ai("pull_worker_delete_transient_jobs", True):
                # `sync_decide` rows only transport a scrubbed state; never retain them after the answer.
                Job.objects.filter(pk=job.pk).exclude(state="taken").delete()
            else:
                Job.objects.filter(pk=job.pk, state="queued").delete()


BACKENDS: dict[str, type[DecisionBackend]] = {
    cls.key: cls
    for cls in (LayaHttpBackend, LayaTorchBackend, LayaOnnxBackend, PullWorkerBackend, JevBackend, StubBackend)
}


def build(key: str) -> DecisionBackend:
    return BACKENDS[key]()


def answer_confidence_value(ans: Answer) -> float:
    """Calibrated probability mass on the reported decision (`max(p)`)."""
    if ans.type == "choice":
        if ans.probabilities:
            return max((float(v) for v in ans.probabilities.values()), default=0.0)
        return float(ans.confidence or 0.0)
    if ans.type == "noul":
        p = float(ans.noul if ans.noul is not None else 0.5)
        return max(p, 1.0 - p)
    if ans.probabilities:
        return max((float(v) for v in ans.probabilities.values()), default=float(ans.confidence or 0.5))
    return float(ans.confidence if ans.confidence is not None else 0.5)


def uncertain_question_keys(
    result: DecisionResult,
    questions: dict[str, Question],
    threshold: float,
) -> tuple[list[str], float]:
    """Identify questions whose calibrated confidence falls below `threshold`."""
    confs: list[float] = []
    low_keys: list[str] = []
    for qkey in questions:
        ans = result.answers.get(qkey)
        c = answer_confidence_value(ans) if ans is not None else 0.0
        confs.append(c)
        if threshold > 0.0 and c < threshold:
            low_keys.append(qkey)
    min_conf = min(confs) if confs else 1.0
    return low_keys, min_conf


def _maybe_escalate_uncertain(
    state: Any,
    questions: dict[str, Question],
    primary: DecisionResult,
) -> DecisionResult:
    threshold = float(conf.ai("uncertainty_threshold") or 0.0)
    low_keys, min_conf = uncertain_question_keys(primary, questions, threshold)
    primary.raw = dict(primary.raw or {})
    primary.raw["min_confidence"] = round(min_conf, 4)

    if threshold <= 0.0 or not low_keys:
        primary.raw["uncertainty_escalated"] = False
        return primary

    fallback_key = str(conf.ai("uncertainty_fallback_backend") or "").strip()
    if not fallback_key or fallback_key == primary.backend or primary.backend == "stub":
        primary.raw["uncertainty_escalated"] = False
        return primary
    if fallback_key not in BACKENDS:
        primary.raw["uncertainty_escalated"] = False
        return primary

    fb = build(fallback_key)
    if not fb.available():
        primary.raw["uncertainty_escalated"] = False
        primary.raw["escalation_skipped"] = f"{fallback_key}:unavailable"
        return primary

    sub_questions = {k: questions[k] for k in low_keys}
    try:
        fb_res = fb.decide(state, sub_questions)
    except Exception as exc:
        log.warning("Uncertainty escalation to %s failed: %s", fallback_key, exc)
        primary.raw["uncertainty_escalated"] = False
        primary.raw["escalation_error"] = str(exc)
        return primary

    merged_answers = dict(primary.answers)
    merged_answers.update(fb_res.answers)
    orig_backend = primary.backend
    return DecisionResult(
        backend=f"{orig_backend}+{fb_res.backend}",
        model=f"{primary.model}+{fb_res.model}".strip("+"),
        latency_ms=round(primary.latency_ms + fb_res.latency_ms, 2),
        answers=merged_answers,
        raw={
            **primary.raw,
            "uncertainty_escalated": True,
            "escalated_from": orig_backend,
            "escalated_to": fb_res.backend,
            "escalated_questions": sorted(low_keys),
            "primary_min_confidence": round(min_conf, 4),
            "uncertainty_threshold": threshold,
            "fallback_latency_ms": fb_res.latency_ms,
        },
    )


def decide_with_chain(
    state: Any,
    questions: dict[str, Question],
    chain: list[str] | None = None,
) -> DecisionResult:
    errors = []
    for key in chain or conf.ai("decision_chain") or ["stub"]:
        backend = build(key)
        if not backend.available():
            errors.append(f"{key}: unavailable")
            continue
        try:
            res = backend.decide(state, questions)
            return _maybe_escalate_uncertain(state, questions, res)
        except Exception as exc:
            log.warning("System-One backend %s failed: %s", key, exc)
            errors.append(f"{key}: {exc}")
    raise RuntimeError("Нет доступного System-One бэкенда: " + "; ".join(errors))
