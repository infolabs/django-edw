"""System-One protocol: `Question` (`choice`, `noul`, `score`) and `Answer`.

Domain-agnostic implementation shared across `LayaOnnxBackend`, `LayaHttpBackend`,
`PullWorkerBackend`, `JevBackend`, `StubBackend`, and standalone workers.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import time
from typing import Any, Literal

QuestionType = Literal["choice", "noul", "score"]

_CANON_STATE_KEYS = ("title", "subtitle", "lead", "text")


@dataclass
class Question:
    type: QuestionType
    instructions: str
    # choice -> {option_key: description}; score -> [level_0_desc, level_1_desc, ...]; noul -> None
    criteria: dict[str, str] | list[str] | None = None

    def as_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "instructions": self.instructions}
        if self.criteria is not None:
            out["criteria"] = self.criteria
            if self.type == "choice" and isinstance(self.criteria, dict):
                # Preserve option insertion order across PostgreSQL JSONB key sorting
                out["option_order"] = list(self.criteria.keys())
        return out

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> "Question":
        qtype = str(data.get("type") or "noul")
        ins = str(data.get("instructions") or "")
        crit = data.get("criteria")
        opt_order = data.get("option_order")
        if qtype == "choice" and isinstance(crit, dict) and isinstance(opt_order, list) and opt_order:
            reordered = {k: crit[k] for k in opt_order if k in crit}
            for k, v in crit.items():
                if k not in reordered:
                    reordered[k] = v
            crit = reordered
        norm_type: QuestionType = "choice" if qtype == "choice" else ("score" if qtype == "score" else "noul")
        return cls(type=norm_type, instructions=ins, criteria=crit)


def canonicalize_s1_payload(state: Any, questions: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Restore canonical `state` and `choice` option order after JSONB round-trips."""
    if isinstance(state, dict):
        c_state: dict[str, Any] = {}
        for k in _CANON_STATE_KEYS:
            if k in state:
                c_state[k] = state[k]
        for k, v in state.items():
            if k not in c_state:
                c_state[k] = v
    else:
        c_state = state

    c_questions: dict[str, Any] = {}
    for qkey, raw_q in (questions or {}).items():
        if not isinstance(raw_q, dict):
            c_questions[qkey] = raw_q
            continue
        q = dict(raw_q)
        opt_order = q.pop("option_order", None)
        crit = q.get("criteria")
        if q.get("type") == "choice" and isinstance(crit, dict) and isinstance(opt_order, list) and opt_order:
            reordered = {k: crit[k] for k in opt_order if k in crit}
            for k, v in crit.items():
                if k not in reordered:
                    reordered[k] = v
            q["criteria"] = reordered
        c_questions[qkey] = q
    return c_state, c_questions


@dataclass
class Answer:
    type: QuestionType
    choice: str | None = None
    noul: float | None = None
    score: float | None = None
    confidence: float | None = None
    probabilities: dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> "Answer":
        return cls(
            type=data["type"],
            choice=data.get("choice"),
            noul=data.get("noul"),
            score=data.get("score"),
            confidence=data.get("confidence"),
            probabilities=dict(data.get("probabilities") or {}),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in (
                ("type", self.type),
                ("choice", self.choice),
                ("noul", self.noul),
                ("score", self.score),
                ("confidence", self.confidence),
                ("probabilities", self.probabilities or None),
            )
            if v is not None
        }


@dataclass
class DecisionResult:
    backend: str
    model: str
    latency_ms: float
    answers: dict[str, Answer]
    raw: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "answers": {k: v.as_dict() for k, v in (self.answers or {}).items()},
            "raw": dict(self.raw or {}),
        }


class DecisionBackend(ABC):
    key: str = "abstract"

    @abstractmethod
    def decide(self, state: Any, questions: dict[str, Question]) -> DecisionResult:
        raise NotImplementedError

    def available(self) -> bool:
        return True


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        self.ms = 0.0
        return self

    def __exit__(self, *_):
        self.ms = (time.perf_counter() - self.t0) * 1000.0
