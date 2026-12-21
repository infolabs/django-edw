"""Entity -> Zero-PII System-One `state` & taxonomy root builders."""
from __future__ import annotations

from typing import Any

from . import conf
from .scrubbers import scrub_state


def _real_entity(entity: Any) -> Any:
    if entity is not None and hasattr(entity, "get_real_instance"):
        real = entity.get_real_instance()
        if real is not None:
            return real
    return entity


def default_entity_state(entity: Any, *, context: dict[str, Any] | None = None) -> dict[str, str]:
    """Generic fallback state builder for any `BaseEntity` subclass."""
    real = _real_entity(entity)
    title = ""
    for attr in ("title", "name", "entity_name"):
        val = getattr(real, attr, None)
        if callable(val):
            try:
                val = val()
            except TypeError:
                val = None
        if val:
            title = str(val)
            break
    if not title and real is not None and getattr(real, "pk", None):
        title = str(real)

    subtitle = ""
    for attr in ("subtitle", "position_title", "menu_title", "short_name", "code"):
        val = getattr(real, attr, None)
        if val and not callable(val):
            subtitle = str(val)
            break

    lead = ""
    for attr in ("lead", "headline", "short_description", "geo_summary", "summary"):
        val = getattr(real, attr, None)
        if val and not callable(val):
            lead = str(val)
            break

    body_parts: list[str] = []
    for attr in ("text", "description", "content", "body", "bio", "notes"):
        val = getattr(real, attr, None)
        if val and not callable(val):
            txt = str(val).strip()
            if txt and txt not in (title, lead):
                body_parts.append(txt)

    if not body_parts and lead:
        body_parts.append(lead)

    return {
        "title": title[:300],
        "subtitle": subtitle[:240],
        "lead": lead[:600],
        "text": "\n\n".join(body_parts)[:3600],
    }


def build_entity_s1_state(
    entity: Any,
    *,
    context: dict[str, Any] | None = None,
    scrub: bool = True,
) -> dict[str, Any]:
    """Build and Zero-PII-scrub the System-One `state` dict for `entity`."""
    real = _real_entity(entity)
    custom_builder = conf.resolve_callable(conf.ai("state_builder"))
    if custom_builder is not None:
        raw_state = custom_builder(real, context=context)
    elif hasattr(real, "get_s1_state") and callable(real.get_s1_state):
        raw_state = real.get_s1_state(context=context)
    else:
        raw_state = default_entity_state(real, context=context)

    if not isinstance(raw_state, dict):
        raw_state = {"title": "", "subtitle": "", "lead": "", "text": str(raw_state or "")}

    normalized = {
        "title": str(raw_state.get("title") or "")[:300],
        "subtitle": str(raw_state.get("subtitle") or "")[:240],
        "lead": str(raw_state.get("lead") or "")[:600],
        "text": str(raw_state.get("text") or raw_state.get("lead") or raw_state.get("title") or "")[:3600],
    }
    for extra_k, extra_v in raw_state.items():
        if extra_k not in normalized:
            normalized[extra_k] = extra_v

    if scrub:
        ctx = dict(context or {})
        ctx.setdefault("entity_id", getattr(real, "pk", None))
        ctx.setdefault("entity_model", real._meta.label_lower if hasattr(real, "_meta") else "")
        return scrub_state(normalized, context=ctx)
    return normalized


def resolve_entity_tag_root_refs(entity: Any = None, explicit_roots: list[str] | None = None) -> list[str] | None:
    """Resolve taxonomy root slugs/paths for `entity`."""
    if explicit_roots is not None:
        return list(explicit_roots)
    real = _real_entity(entity)
    if real is not None and hasattr(real, "get_s1_tag_roots") and callable(real.get_s1_tag_roots):
        ent_roots = real.get_s1_tag_roots()
        if ent_roots is not None:
            return list(ent_roots)
    configured = conf.ai("tag_roots")
    if configured:
        return list(configured)
    return None


def infer_entity_trace_kind(entity: Any, explicit_kind: str = "") -> str:
    if explicit_kind:
        return str(explicit_kind)
    real = _real_entity(entity)
    if real is not None and hasattr(real, "get_s1_trace_kind") and callable(real.get_s1_trace_kind):
        val = real.get_s1_trace_kind()
        if val:
            return str(val)
    if real is not None and hasattr(real, "_meta"):
        return str(real._meta.model_name)
    return "entity"
