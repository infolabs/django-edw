"""Neuro-Symbolic System-One AI (`Laya-EDW-S1`) integration for `django-edw`.

Provides domain-agnostic Zero-PII ontology compilation (`flat`, `cascade`, and
`hybrid_rerank` with paired negation polarity), multi-backend inference
(`pull_worker -> laya_onnx -> laya_http -> jev -> stub`), continuous distillation
dataset export, `RegressionGate` model registry with sub-second ONNX Hot-Swap,
and MCP `System-Two` co-processor endpoints.
"""
from __future__ import annotations

from .protocol import Answer, DecisionBackend, DecisionResult, Question, canonicalize_s1_payload

_SCRUBBER_EXPORTS = {
    "BaseScrubber",
    "CompositeScrubber",
    "DefaultContactScrubber",
    "get_scrubber",
    "scrub_state",
}


def __getattr__(name: str):
    if name in _SCRUBBER_EXPORTS:
        from . import scrubbers

        return getattr(scrubbers, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "Answer",
    "BaseScrubber",
    "CompositeScrubber",
    "DecisionBackend",
    "DecisionResult",
    "DefaultContactScrubber",
    "Question",
    "canonicalize_s1_payload",
    "get_scrubber",
    "scrub_state",
]
