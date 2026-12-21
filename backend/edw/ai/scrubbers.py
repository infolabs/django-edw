"""Pluggable Zero-PII scrubbers for System-One `state` payloads and distillation traces.

Guarantees that contact coordinates, secret tokens, and domain-specific PII are stripped
before leaving Django memory (`AIJob` queue, HTTP sidecar, `AIDecisionTrace`, or JSONL exports).
"""
from __future__ import annotations

import re
from typing import Any

from . import conf

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")
_URL_RE = re.compile(r"https?://([A-Za-z0-9.\-]+)(?:/[^\s\"'<>)\]]*)?", re.I)
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_\-]{16,}|Bearer\s+[A-Za-z0-9._\-]{16,})\b"
)
# Match phone numbers with >= 10 digits while never matching ontology codes (HP:0001250), dates (12.05.2026), or ranges
_PHONE_CANDIDATE_RE = re.compile(r"(?<![A-Za-zА-Яа-яЁё0-9:])(?:\+?\d[\d\s().\-]{8,20}\d)(?![A-Za-zА-Яа-яЁё0-9])")
_DATE_LIKE_RE = re.compile(r"^\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4}$")


def _replace_phone_if_valid(match: re.Match[str]) -> str:
    raw = match.group(0)
    stripped = raw.strip()
    if _DATE_LIKE_RE.match(stripped):
        return raw
    digits = re.sub(r"\D", "", stripped)
    if 10 <= len(digits) <= 15:
        return "[PHONE]"
    return raw


class BaseScrubber:
    """Base interface for Zero-PII text and state scrubbers."""

    TEXT_STATE_KEYS = ("title", "subtitle", "lead", "text")

    def scrub_text(self, text: str, *, field: str = "", context: dict[str, Any] | None = None) -> str:
        return text

    def scrub_state(self, state: Any, *, context: dict[str, Any] | None = None) -> Any:
        if isinstance(state, str):
            return self.scrub_text(state, field="text", context=context)
        if not isinstance(state, dict):
            return state
        out: dict[str, Any] = {}
        for key, val in state.items():
            if isinstance(val, str):
                out[key] = self.scrub_text(val, field=str(key), context=context)
            elif isinstance(val, list):
                out[key] = [
                    self.scrub_text(item, field=str(key), context=context) if isinstance(item, str) else item
                    for item in val
                ]
            elif isinstance(val, dict):
                out[key] = self.scrub_state(val, context=context)
            else:
                out[key] = val
        return out


class DefaultContactScrubber(BaseScrubber):
    """Built-in baseline scrubber stripping e-mails, URLs, phones, IPv4s, and API tokens."""

    def scrub_text(self, text: str, *, field: str = "", context: dict[str, Any] | None = None) -> str:
        if not text:
            return ""
        s = _SECRET_TOKEN_RE.sub("[TOKEN]", str(text))
        s = _EMAIL_RE.sub("[EMAIL]", s)
        s = _URL_RE.sub(lambda m: f"[URL:{m.group(1).lower()}]", s)
        s = _IPV4_RE.sub("[IP]", s)
        s = _PHONE_CANDIDATE_RE.sub(_replace_phone_if_valid, s)
        # Normalize runs of horizontal whitespace while preserving paragraph breaks
        lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in s.splitlines()]
        return "\n".join(lines).strip()


class CompositeScrubber(BaseScrubber):
    """Chain multiple scrubbers sequentially (`DefaultContactScrubber` + domain scrubber)."""

    def __init__(self, scrubbers: list[BaseScrubber]):
        self.scrubbers = list(scrubbers)

    def scrub_text(self, text: str, *, field: str = "", context: dict[str, Any] | None = None) -> str:
        cur = text
        for sc in self.scrubbers:
            cur = sc.scrub_text(cur, field=field, context=context)
        return cur

    def scrub_state(self, state: Any, *, context: dict[str, Any] | None = None) -> Any:
        cur = state
        for sc in self.scrubbers:
            cur = sc.scrub_state(cur, context=context)
        return cur


def _instantiate_scrubber(spec: Any) -> BaseScrubber:
    if isinstance(spec, BaseScrubber):
        return spec
    resolved = conf.resolve_callable(spec)
    if resolved is None:
        return DefaultContactScrubber()
    inst = resolved() if isinstance(resolved, type) else resolved
    if isinstance(inst, BaseScrubber):
        return inst
    # Wrap plain `fn(text) -> str` callables cleanly
    if callable(inst):
        class _CallableScrubber(BaseScrubber):
            def scrub_text(self, text: str, *, field: str = "", context: dict[str, Any] | None = None) -> str:
                return str(inst(text))

        return _CallableScrubber()
    return DefaultContactScrubber()


def get_scrubber() -> BaseScrubber:
    """Resolve the active composite scrubber from `EDW_AI['scrubber']`."""
    raw = conf.ai("scrubber", "edw.ai.scrubbers.DefaultContactScrubber")
    if isinstance(raw, (list, tuple)):
        chain = [_instantiate_scrubber(item) for item in raw if item]
        if not any(isinstance(s, DefaultContactScrubber) for s in chain):
            chain.insert(0, DefaultContactScrubber())
        return CompositeScrubber(chain)
    primary = _instantiate_scrubber(raw)
    if isinstance(primary, DefaultContactScrubber):
        return primary
    return CompositeScrubber([DefaultContactScrubber(), primary])


def scrub_state(state: Any, *, context: dict[str, Any] | None = None) -> Any:
    """Scrub a System-One `state` object through the configured Zero-PII scrubber chain."""
    return get_scrubber().scrub_state(state, context=context)


def scrub_text(text: str, *, field: str = "", context: dict[str, Any] | None = None) -> str:
    """Scrub a single text string through the configured Zero-PII scrubber chain."""
    return get_scrubber().scrub_text(text, field=field, context=context)
