"""Entity -> Zero-PII System-One `state` & taxonomy root builders."""
from __future__ import annotations

import logging
from typing import Any

from django.db import DatabaseError
from django.utils.module_loading import import_string

from edw import settings as edw_settings
from . import conf
from .scrubbers import scrub_state

log = logging.getLogger(__name__)

_ATTR_CHAR_OR_MARK = 3  # is_characteristic (1) | is_mark (2)
_EXTERNAL_TAGGING_FLAG = 32  # external_tagging_restriction (1 << 5)
_TECHNICAL_SYSTEM_PATH_PREFIXES = (
    "entity/",
    "added-year/",
    "added-month/",
    "added-day/",
    "added-weekday/",
)


def _real_entity(entity: Any) -> Any:
    if entity is not None and hasattr(entity, "get_real_instance"):
        real = entity.get_real_instance()
        if real is not None:
            return real
    return entity


def _short_entity_title(ent: Any) -> str:
    real = _real_entity(ent)
    for attr in ("title", "name", "display_label", "display_name", "label", "entity_name", "code"):
        val = getattr(real, attr, None)
        if callable(val):
            try:
                val = val()
            except Exception:
                val = None
        if val:
            return str(val).strip()[:120]
    pk = getattr(real, "pk", None)
    return f"#{pk}" if pk else ""


def _scoped_entity_queryset(base_qs: Any) -> Any:
    filter_ref = edw_settings.get_rest_setting("entity_queryset_filter")
    if not filter_ref:
        return base_qs
    try:
        fn = import_string(filter_ref) if isinstance(filter_ref, str) else filter_ref
        if callable(fn):
            return fn(base_qs, request=None, view=None)
    except Exception:
        pass
    return base_qs


def collect_entity_edw_metadata_lines(
    entity: Any = None,
    *,
    draft_marks: list[dict[str, Any]] | None = None,
    draft_relations: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Collect structured EDW characteristics, marks, and outgoing relations without leaking editable target terms."""
    from edw.models.entity import EntityModel
    from edw.models.related import AdditionalEntityCharacteristicOrMarkModel, EntityRelationModel
    from edw.models.term import TermModel

    real = _real_entity(entity) if entity is not None else None
    ent_pk = getattr(real, "pk", None) if real is not None else None

    mark_pairs: list[str] = []
    rel_pairs: list[str] = []

    try:
        # 1. Explicit key-value characteristics & marks (live draft override or saved AdditionalEntityCharacteristicOrMark)
        if isinstance(draft_marks, list):
            clean_dm = [
                m
                for m in draft_marks[:32]
                if isinstance(m, dict) and str(m.get("value") or "").strip() and str(m.get("term_id") or "").isdigit()
            ]
            if clean_dm:
                t_names = dict(
                    TermModel.objects.filter(pk__in=[int(m["term_id"]) for m in clean_dm]).values_list("id", "name")
                )
                for m in clean_dm:
                    tname = t_names.get(int(m["term_id"]))
                    val = str(m["value"]).strip()[:140]
                    if tname and val:
                        mark_pairs.append(f"{tname}: {val}")
        elif ent_pk and edw_settings.use_additional_characteristics_or_marks():
            MarkModel = AdditionalEntityCharacteristicOrMarkModel.materialized
            if MarkModel is not None:
                for row in (
                    MarkModel.objects.filter(entity_id=ent_pk)
                    .select_related("term")
                    .order_by("term_id", "id")[:24]
                ):
                    t_obj = getattr(row, "term", None)
                    val = str(getattr(row, "value", "") or "").strip()[:140]
                    if t_obj is not None and getattr(t_obj, "active", True) and val:
                        mark_pairs.append(f"{t_obj.name}: {val}")

        # 2. Read-only systemic characteristic/mark facets on the entity (strictly non-editable terms -> zero target leakage)
        if ent_pk:
            through = EntityModel.terms.through
            ent_fk_col = EntityModel.terms.field.m2m_column_name()
            attached_tids = list(
                through.objects.filter(**{ent_fk_col: ent_pk}).values_list("term_id", flat=True)[:120]
            )
            if attached_tids:
                sys_terms = [
                    t
                    for t in TermModel.objects.filter(pk__in=attached_tids, active=True)
                    .select_related("parent")
                    .order_by("tree_id", "lft")
                    if (int(t.system_flags or 0) & _EXTERNAL_TAGGING_FLAG) != 0
                    and not any(str(t.path or "").startswith(pfx) for pfx in _TECHNICAL_SYSTEM_PATH_PREFIXES)
                ]
                for st in sys_terms[:16]:
                    own_a = int(st.attributes or 0)
                    par = getattr(st, "parent", None)
                    par_a = int(par.attributes or 0) if par is not None else 0
                    if (own_a | par_a) & _ATTR_CHAR_OR_MARK:
                        if par is not None and par.name and par.name != "Тематическая модель":
                            pair = f"{par.name}: {st.name}"
                        else:
                            pair = str(st.name)
                        if pair not in mark_pairs:
                            mark_pairs.append(pair)

        # 3. Outgoing EntityRelation edges (live draft override or saved relations to authorized public entities)
        raw_rel_rows: list[tuple[int, int]] = []
        if isinstance(draft_relations, list):
            for r in draft_relations[:24]:
                if (
                    isinstance(r, dict)
                    and str(r.get("term_id") or "").isdigit()
                    and str(r.get("to_entity_id") or "").isdigit()
                ):
                    tid_i, tgt_i = int(r["term_id"]), int(r["to_entity_id"])
                    if tid_i > 0 and tgt_i > 0:
                        raw_rel_rows.append((tid_i, tgt_i))
        elif ent_pk:
            RelModel = EntityRelationModel.materialized
            if RelModel is not None:
                raw_rel_rows = [
                    (int(tid_i), int(tgt_i))
                    for tid_i, tgt_i in RelModel.objects.filter(from_entity_id=ent_pk)
                    .order_by("term_id", "to_entity_id")
                    .values_list("term_id", "to_entity_id")[:20]
                ]

        if raw_rel_rows:
            rel_tids = sorted({tid_i for tid_i, _ in raw_rel_rows})
            tgt_eids = sorted({tgt_i for _, tgt_i in raw_rel_rows})
            rel_term_names = dict(
                TermModel.objects.filter(pk__in=rel_tids, active=True).values_list("id", "name")
            )
            scoped_qs = _scoped_entity_queryset(EntityModel.objects.filter(pk__in=tgt_eids, active=True))
            tgt_titles: dict[int, str] = {}
            for tgt_obj in scoped_qs[:20]:
                lbl = _short_entity_title(tgt_obj)
                if lbl:
                    tgt_titles[int(tgt_obj.pk)] = lbl
            for tid_i, tgt_i in raw_rel_rows:
                rname = rel_term_names.get(tid_i)
                tlabel = tgt_titles.get(tgt_i)
                if rname and tlabel:
                    entry = f"{rname} → {tlabel}"
                    if entry not in rel_pairs:
                        rel_pairs.append(entry)
    except DatabaseError as exc:
        log.debug("EDW metadata enrichment skipped due to DB privilege boundary: %s", exc)
    except Exception as exc:
        log.debug("EDW metadata enrichment skipped: %s", exc)

    lines: list[str] = []
    if mark_pairs:
        lines.append("Характеристики и метки: " + "; ".join(mark_pairs[:20]) + ".")
    if rel_pairs:
        lines.append("Связи объекта: " + "; ".join(rel_pairs[:12]) + ".")
    return lines


def merge_edw_metadata_into_state(
    raw_state: dict[str, Any],
    meta_lines: list[str],
) -> dict[str, Any]:
    """Attach collected EDW characteristic/mark/relation lines into `state` prior to Zero-PII scrubbing."""
    out = dict(raw_state)
    if not meta_lines:
        return out
    meta_block = "\n".join(meta_lines)[:900]
    out.setdefault("attributes", meta_block)
    cur_text = str(out.get("text") or "").strip()
    if meta_block not in cur_text:
        if cur_text:
            budget = max(0, 3600 - len(meta_block) - 2)
            out["text"] = f"{cur_text[:budget]}\n\n{meta_block}"
        else:
            out["text"] = meta_block
    return out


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
    draft_marks: list[dict[str, Any]] | None = None,
    draft_relations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build and Zero-PII-scrub the System-One `state` dict for `entity` (enriched with EDW marks & relations)."""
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

    normalized: dict[str, Any] = {
        "title": str(raw_state.get("title") or "")[:300],
        "subtitle": str(raw_state.get("subtitle") or "")[:240],
        "lead": str(raw_state.get("lead") or "")[:600],
        "text": str(raw_state.get("text") or raw_state.get("lead") or raw_state.get("title") or "")[:3600],
    }
    for extra_k, extra_v in raw_state.items():
        if extra_k not in normalized:
            normalized[extra_k] = extra_v

    if conf.ai("include_entity_attributes") is not False:
        meta_lines = collect_entity_edw_metadata_lines(
            real,
            draft_marks=draft_marks,
            draft_relations=draft_relations,
        )
        normalized = merge_edw_metadata_into_state(normalized, meta_lines)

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
