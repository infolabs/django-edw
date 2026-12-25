"""Domain-agnostic ontology-grounded chunker with Zero-PII scrubber pipeline (`edw.knowledge`)."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import html
import re
from typing import Any

from . import conf

_BLOCK_BREAK_RE = re.compile(r"</(?:p|li|tr|blockquote|div|section|article|figcaption|h[1-6])>|<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")

DEFAULT_SYSTEM_TERM_PREFIXES = (
    "entity",
    "added-year",
    "added-month",
    "added-day",
    "publication_wrapper",
    "system-flags",
)


@dataclass
class ChunkSpec:
    entity_id: int | None
    entity_kind: str
    block_id: int | None = None
    block_type: str = "header"
    chunk_index: int = 0
    title: str = ""
    heading_path: str = ""
    url: str = ""
    published_year: int | None = None
    term_ids: list[int] = field(default_factory=list)
    key_facts: list[str] = field(default_factory=list)
    content: str = ""
    content_hash: str = ""
    source_key: str = ""
    visibility_scope: str = "public"
    metadata: dict[str, Any] = field(default_factory=dict)


def strip_html_clean(raw: str) -> str:
    if not raw:
        return ""
    s = _BLOCK_BREAK_RE.sub("\n", str(raw))
    s = _TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = _WS_RE.sub(" ", s)
    lines = [ln.strip() for ln in s.splitlines()]
    s = "\n".join(ln for ln in lines if ln)
    return _MULTI_NL_RE.sub("\n\n", s).strip()


def normalize_key_facts(raw_facts: Any) -> list[str]:
    out: list[str] = []
    if not raw_facts:
        return out
    if isinstance(raw_facts, (list, tuple)):
        for item in list(raw_facts)[:16]:
            if isinstance(item, str) and item.strip():
                out.append(item.strip()[:300])
            elif isinstance(item, dict):
                lbl = str(item.get("label") or item.get("name") or item.get("key") or "").strip()
                val = str(item.get("value") or item.get("text") or "").strip()
                if lbl and val:
                    out.append(f"{lbl}: {val}"[:300])
                elif val or lbl:
                    out.append((val or lbl)[:300])
    return out


def compute_chunk_hash(
    title: str,
    heading_path: str,
    content: str,
    *,
    source_key: str = "",
    visibility_scope: str = "public",
) -> str:
    h = hashlib.sha256()
    h.update(f"{source_key}\x1f{visibility_scope}\x1f{title}\x1f{heading_path}\x1f{content}".encode("utf-8"))
    return h.hexdigest()


def split_long_text(text: str, *, max_chars: int = 1100, overlap_chars: int = 120) -> list[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    max_c = max(240, int(max_chars or 1100))
    ov_c = max(0, min(int(overlap_chars or 120), max_c // 3))
    if len(clean) <= max_c:
        return [clean]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    pieces: list[str] = []
    buf = ""

    def _flush_big_paragraph(par: str) -> None:
        start = 0
        L = len(par)
        while start < L:
            end = min(L, start + max_c)
            if end < L:
                cut = max(par.rfind(". ", start, end), par.rfind("\n", start, end), par.rfind(" ", start, end))
                if cut > start + max_c // 2:
                    end = cut + 1
            seg = par[start:end].strip()
            if seg:
                pieces.append(seg)
            if end >= L:
                break
            start = max(start + 1, end - ov_c)

    for par in paragraphs:
        if not buf:
            if len(par) <= max_c:
                buf = par
            else:
                _flush_big_paragraph(par)
        elif len(buf) + 2 + len(par) <= max_c:
            buf = f"{buf}\n\n{par}"
        else:
            pieces.append(buf)
            tail = buf[-ov_c:].strip() if ov_c > 0 else ""
            if tail and len(tail) + 2 + len(par) <= max_c:
                buf = f"{tail}\n\n{par}"
            elif len(par) <= max_c:
                buf = par
            else:
                buf = ""
                _flush_big_paragraph(par)

    if buf:
        pieces.append(buf)
    return pieces


def _resolve_knowledge_scrubber(cfg: dict[str, Any] | None = None):
    raw_cfg = cfg if cfg is not None else conf.knowledge_settings()
    scrubber_ref = raw_cfg.get("scrubber")
    if not scrubber_ref:
        return None
    from edw.ai.scrubbers import BaseScrubber

    if isinstance(scrubber_ref, BaseScrubber):
        return scrubber_ref
    target = conf.resolve_callable(scrubber_ref)
    if target is None:
        return None
    if isinstance(target, type) and issubclass(target, BaseScrubber):
        return target()
    if isinstance(target, BaseScrubber):
        return target
    return target


def scrub_text(text: str, *, cfg: dict[str, Any] | None = None) -> str:
    """Apply configured Zero-PII scrubber (`BaseScrubber` or callable) before chunk hashing/embedding."""
    if not text:
        return ""
    scrubber = _resolve_knowledge_scrubber(cfg=cfg)
    if scrubber is None:
        return text
    if hasattr(scrubber, "scrub_text"):
        return str(scrubber.scrub_text(text))
    if callable(scrubber):
        return str(scrubber(text))
    return text


def sanitize_chunk_specs(specs: list[ChunkSpec], *, cfg: dict[str, Any] | None = None) -> list[ChunkSpec]:
    """Ensure every `ChunkSpec` passes Zero-PII scrubbing and carries a deterministic `content_hash`."""
    raw_cfg = cfg if cfg is not None else conf.knowledge_settings()
    has_scrubber = bool(raw_cfg.get("scrubber"))
    out: list[ChunkSpec] = []
    for idx, sp in enumerate(specs):
        title = scrub_text(sp.title, cfg=raw_cfg)[:300] if has_scrubber else (sp.title or "")[:300]
        heading = scrub_text(sp.heading_path, cfg=raw_cfg)[:500] if has_scrubber else (sp.heading_path or "")[:500]
        content = scrub_text(sp.content, cfg=raw_cfg).strip() if has_scrubber else (sp.content or "").strip()
        if not content:
            continue
        facts = [
            (scrub_text(f, cfg=raw_cfg)[:300] if has_scrubber else str(f)[:300])
            for f in (sp.key_facts or [])
            if str(f).strip()
        ]
        eff_source_key = sp.source_key or (f"entity:{sp.entity_id}" if sp.entity_id else "")
        eff_scope = (sp.visibility_scope or "public").strip()[:32]
        c_hash = compute_chunk_hash(
            title,
            heading,
            content,
            source_key=eff_source_key,
            visibility_scope=eff_scope,
        )
        out.append(
            ChunkSpec(
                entity_id=int(sp.entity_id) if sp.entity_id is not None else None,
                entity_kind=(sp.entity_kind or "entity")[:32],
                block_id=int(sp.block_id) if sp.block_id is not None else None,
                block_type=(sp.block_type or "header")[:40],
                chunk_index=int(sp.chunk_index if sp.chunk_index is not None else idx),
                title=title,
                heading_path=heading,
                url=(sp.url or "")[:500],
                published_year=int(sp.published_year) if sp.published_year else None,
                term_ids=[int(t) for t in (sp.term_ids or []) if int(t) > 0],
                key_facts=facts[:10],
                content=content,
                content_hash=c_hash,
                source_key=eff_source_key[:160],
                visibility_scope=eff_scope,
                metadata=dict(sp.metadata or {}),
            )
        )
    return out


def extract_entity_terms(
    entity: Any,
    *,
    skip_prefixes: tuple[str, ...] = DEFAULT_SYSTEM_TERM_PREFIXES,
) -> tuple[list[int], list[str]]:
    term_ids: list[int] = []
    term_names: list[str] = []
    try:
        for t in entity.terms.filter(active=True).only("id", "name", "path", "slug"):
            tid = int(t.pk)
            term_ids.append(tid)
            tpath = str(getattr(t, "path", "") or getattr(t, "slug", "") or "")
            if not any(tpath == p or tpath.startswith(f"{p}/") for p in skip_prefixes):
                nm = str(getattr(t, "name", "") or "").strip()
                if nm and nm not in term_names:
                    term_names.append(nm)
    except Exception:
        pass
    return term_ids, term_names


def default_build_entity_chunks(
    entity: Any,
    *,
    max_chunk_chars: int = 1100,
    overlap_chars: int = 120,
) -> list[ChunkSpec]:
    """Generic `BaseEntity` chunker when no custom `EDW_KNOWLEDGE['chunk_builder']` is provided."""
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    if not getattr(real, "pk", None):
        return []
    kind = real._meta.model_name.lower()
    title = strip_html_clean(
        str(
            getattr(real, "entity_name", "")
            or getattr(real, "title", "")
            or getattr(real, "name", "")
            or f"{kind} #{real.pk}"
        )
    )[:300]
    url = ""
    if hasattr(real, "get_detail_url"):
        try:
            url = str(real.get_detail_url() or "")
        except Exception:
            url = ""
    elif hasattr(real, "get_absolute_url"):
        try:
            url = str(real.get_absolute_url() or "")
        except Exception:
            url = ""

    created_at = getattr(real, "created_at", None)
    raw_year = getattr(created_at, "year", None)
    pub_year = int(raw_year) if raw_year else None
    term_ids, term_names = extract_entity_terms(real)
    facts = normalize_key_facts(getattr(real, "key_facts", None))

    try:
        for ch in getattr(real, "short_characteristics", []) or []:
            nm = getattr(ch, "name", "") if not isinstance(ch, dict) else ch.get("name", "")
            vl = getattr(ch, "value", "") if not isinstance(ch, dict) else ch.get("value", "")
            if nm and vl:
                facts.append(f"{nm}: {vl}"[:300])
    except Exception:
        pass

    parts: list[str] = [title]
    for fld in ("subtitle", "lead", "short_description", "description", "text", "bio", "geo_summary"):
        raw_val = getattr(real, fld, None)
        if isinstance(raw_val, str) and raw_val.strip():
            clean_val = strip_html_clean(raw_val)
            if clean_val and clean_val not in parts:
                parts.append(clean_val)
    if term_names:
        parts.append("Термины и фасеты: " + ", ".join(term_names[:24]))
    if facts:
        parts.append("Ключевые характеристики:\n" + "\n".join(f"- {f}" for f in facts[:10]))

    full_text = "\n\n".join(p for p in parts if p).strip()
    specs: list[ChunkSpec] = []
    for idx, piece in enumerate(split_long_text(full_text, max_chars=max_chunk_chars, overlap_chars=overlap_chars)):
        specs.append(
            ChunkSpec(
                entity_id=int(real.pk),
                source_key=f"entity:{int(real.pk)}",
                visibility_scope="public",
                entity_kind=kind,
                block_id=None,
                block_type="header" if idx == 0 else "body",
                chunk_index=idx,
                title=title,
                heading_path=title,
                url=url[:500],
                published_year=pub_year,
                term_ids=term_ids,
                key_facts=facts[:8],
                content=piece,
            )
        )
    return specs


def build_entity_chunks(
    entity: Any,
    *,
    cfg: dict[str, Any] | None = None,
    **kwargs: Any,
) -> list[ChunkSpec]:
    """Build and Zero-PII-scrub `ChunkSpec` items for `entity` using domain `chunk_builder` or default."""
    raw_cfg = cfg if cfg is not None else conf.knowledge_settings()
    max_c = int(kwargs.pop("max_chunk_chars", None) or raw_cfg.get("max_chunk_chars") or 1100)
    ov_c = int(kwargs.pop("overlap_chars", None) or raw_cfg.get("chunk_overlap_chars") or 120)
    builder = conf.resolve_callable(raw_cfg.get("chunk_builder"))
    if builder is not None:
        raw_specs = builder(entity, max_chunk_chars=max_c, overlap_chars=ov_c, **kwargs) or []
    else:
        raw_specs = default_build_entity_chunks(entity, max_chunk_chars=max_c, overlap_chars=ov_c)
    return sanitize_chunk_specs(list(raw_specs), cfg=raw_cfg)
