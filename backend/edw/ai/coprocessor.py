"""Domain-agnostic System-One (`Laya S1`) Co-Processor for MCP `System-Two` Agents.

Powers `edw_s1_classify` across any `django-edw` installation:
* Evaluates `1..25` existing EDW entities or raw text items in a single batch;
* Supports `flat`, `cascade` (MPTT beam search), and `hybrid_rerank` (FTS/lexical recall + S1 polarity);
* Computes missing EDW `Term` facets against current `Entity.terms` without N+1 queries;
* Evaluates arbitrary agent-defined `custom_questions` (`choice`, `noul`, `score`);
* Audits ontology branches for empty `Term.description` zero-shot prompt opportunities.
"""
from __future__ import annotations

from typing import Any, Callable

from . import backends, compiler, conf
from .protocol import Question
from .scrubbers import scrub_state
from .state import build_entity_s1_state, infer_entity_trace_kind

FACTUAL_QUALITY_KEY = "_s1_factual_quality"
FACTUAL_QUALITY_QUESTION = Question(
    type="score",
    instructions="Насколько текст содержит проверяемые измеримые факты и конкретные показатели?",
    criteria=list(compiler.QUALITY_LEVELS),
)


def collect_ontology_description_hints(roots: list[Any], *, include_restricted: bool = False) -> list[dict[str, Any]]:
    """List active leaf terms under `roots` with empty `description` (zero-shot S1 calibration opportunity)."""
    hints: list[dict[str, Any]] = []
    seen: set[int] = set()
    roots_list = list(roots or [])
    preloaded_map = compiler._preload_children_map(roots_list)

    def _walk(node: Any, depth: int = 0, inherited_attrs: int = 0, pol: dict[str, Any] | None = None) -> None:
        if compiler._is_pure_relation_term(node):
            return
        eff_pol = pol or {}
        inc_rel = bool(eff_pol.get("include_relations", False))
        inc_scal = bool(eff_pol.get("include_scalar_characteristics", False))
        max_d = max(2, int(eff_pol.get("max_depth") or 6))
        kids = compiler._children(
            node,
            include_restricted=include_restricted,
            include_relations=inc_rel,
            preloaded_map=preloaded_map,
        )
        if not kids:
            if depth > 0 and node.pk not in seen:
                if compiler._is_scalar_characteristic_key(
                    node,
                    has_children=False,
                    inherited_attrs=inherited_attrs,
                    include_scalar=inc_scal,
                ):
                    return
                seen.add(node.pk)
                if not (getattr(node, "description", "") or "").strip():
                    hints.append({
                        "term_id": node.pk,
                        "slug": node.slug,
                        "name": node.name,
                        "path": getattr(node, "path", node.slug),
                    })
            return
        if depth >= max_d:
            return
        cur_attrs = inherited_attrs | compiler._term_attrs(node)
        for ch in kids:
            _walk(ch, depth + 1, cur_attrs, eff_pol)

    for rt in roots or []:
        pol = compiler.get_root_policy(rt)
        _walk(rt, 0, 0, pol)
    return hints[:20]


def parse_custom_questions(raw_custom: Any, max_custom: int = 16) -> dict[str, Question]:
    if not raw_custom:
        return {}
    if not isinstance(raw_custom, dict):
        raise ValueError("'custom_questions' должен быть объектом {ключ: {type, instructions, criteria}}.")
    out: dict[str, Question] = {}
    for idx, (qkey, spec) in enumerate(raw_custom.items()):
        if idx >= max_custom:
            break
        if not isinstance(spec, dict):
            raise ValueError(f"custom_questions['{qkey}']: ожидается объект.")
        qtype = str(spec.get("type") or "noul").strip()
        if qtype not in ("choice", "noul", "score"):
            raise ValueError(f"custom_questions['{qkey}']: неизвестный type='{qtype}' (допустимы choice, noul, score).")
        ins = str(spec.get("instructions") or "").strip()
        if not ins:
            raise ValueError(f"custom_questions['{qkey}']: обязательно поле 'instructions'.")
        crit = spec.get("criteria")
        if qtype == "choice":
            if not isinstance(crit, dict) or len(crit) < 2:
                raise ValueError(f"custom_questions['{qkey}']: для type='choice' нужен словарь 'criteria' (>= 2 вариантов).")
        elif qtype == "score":
            if not isinstance(crit, list) or len(crit) < 2:
                raise ValueError(f"custom_questions['{qkey}']: для type='score' нужен список уровней 'criteria' (>= 2).")
        out[str(qkey)] = Question(type=qtype, instructions=ins, criteria=crit)  # type: ignore[arg-type]
    return out


def default_resolve_entity_target(item: dict[str, Any]) -> tuple[str, Any]:
    """Resolve an `Entity` by `entity_id` (or `id` when integer) for `classify_batch`."""
    from edw.models.entity import EntityModel

    raw_eid = item.get("entity_id")
    if raw_eid in (None, "") and isinstance(item.get("id"), int):
        raw_eid = item["id"]
    if raw_eid in (None, ""):
        raise ValueError("Укажите 'entity_id' существующего объекта EDW либо текст ('text' / 'title').")
    ent = EntityModel.objects.filter(pk=int(raw_eid)).first()
    if ent is None:
        raise ValueError(f"Объект Entity #{raw_eid} не найден.")
    real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
    return infer_entity_trace_kind(real), real


def classify_batch(
    body: dict[str, Any],
    *,
    resolve_target_fn: Callable[[dict[str, Any]], tuple[str, Any]] | None = None,
    extra_builtin_questions: dict[str, Question] | None = None,
    request: Any = None,
) -> dict[str, Any]:
    """Run universal/batch Zero-PII System-One classification across `1..25` entities or raw texts."""
    from django.core.exceptions import PermissionDenied

    cfg_resolver = conf.resolve_callable(conf.ai("classify_target_resolver"))
    target_resolver = resolve_target_fn or cfg_resolver or default_resolve_entity_target
    can_analyze_hook = conf.resolve_callable(conf.ai("can_analyze_entity"))
    extra_q_hook = conf.resolve_callable(conf.ai("classify_extra_questions_hook"))
    postprocess_hook = conf.resolve_callable(conf.ai("classify_postprocess_hook"))
    raw_items = body.get("items")
    if not raw_items:
        if body.get("entity_ids") and isinstance(body["entity_ids"], list):
            raw_items = [{"entity_id": int(eid)} for eid in body["entity_ids"]]
        else:
            has_single_target = any(
                body.get(k) not in (None, "")
                for k in ("entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
            )
            has_single_text = any(body.get(k) not in (None, "") for k in ("title", "lead", "text"))
            if has_single_target or has_single_text:
                raw_items = [body]
            else:
                raise ValueError("Передайте список 'items' (до 25 объектов/текстов), 'entity_ids' или одиночный 'entity_id' / 'text'.")

    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("'items' должен быть непустым списком.")
    if len(raw_items) > 25:
        raise ValueError("За один пакетный вызов можно классифицировать не более 25 элементов ('items' <= 25).")

    include_taxonomy = bool(body.get("include_taxonomy", True))
    open_world = bool(body.get("open_world", False))
    include_quality = bool(body.get("include_quality", False))
    min_conf = float(body.get("min_confidence") or 0.55)
    mode_override = str(body.get("mode") or "").strip().lower() or None
    if mode_override and mode_override not in ("flat", "cascade", "hybrid_rerank", "auto"):
        raise ValueError(f"Неизвестный режим mode='{mode_override}' (допустимы flat, cascade, hybrid_rerank, auto).")

    root_refs = body.get("term_roots")
    if isinstance(root_refs, str):
        root_refs = [r.strip() for r in root_refs.split(",") if r.strip()]

    custom_qs = parse_custom_questions(body.get("custom_questions"))
    extra_qs: dict[str, Question] = dict(extra_builtin_questions or {})
    if extra_q_hook is not None:
        hook_qs = extra_q_hook(body)
        if isinstance(hook_qs, dict):
            extra_qs.update(hook_qs)
    if include_quality:
        extra_qs[FACTUAL_QUALITY_KEY] = FACTUAL_QUALITY_QUESTION
    extra_qs.update(custom_qs)

    prepared: list[dict[str, Any]] = []
    db_entity_ids: list[int] = []
    for idx, item in enumerate(raw_items):
        if isinstance(item, int):
            item = {"entity_id": item}
        elif isinstance(item, str):
            item = {"id": f"item-{idx + 1}", "text": item}
        if not isinstance(item, dict):
            raise ValueError(f"items[{idx}]: ожидается объект, строка или integer entity_id.")

        has_ent_ref = any(
            item.get(k) not in (None, "")
            for k in ("entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
        )
        if has_ent_ref and not item.get("text"):
            kind, ent = target_resolver(item)
            if request is not None and can_analyze_hook is not None and not can_analyze_hook(request, ent):
                raise PermissionDenied("Объект вне разрешённой области доступа S1-классификации.")
            db_entity_ids.append(int(ent.pk))
            prepared.append({
                "idx": idx,
                "item_id": str(item.get("id") or f"{kind}:{ent.pk}"),
                "kind": kind,
                "entity": ent,
                "raw": item,
            })
        else:
            st = scrub_state({
                "title": str(item.get("title") or "")[:300],
                "subtitle": str(item.get("subtitle") or "")[:240],
                "lead": str(item.get("lead") or "")[:600],
                "text": str(item.get("text") or item.get("lead") or item.get("title") or "")[:3600],
            })
            prepared.append({
                "idx": idx,
                "item_id": str(item.get("id") or f"text-{idx + 1}"),
                "kind": "raw_text",
                "entity": None,
                "state": st,
                "raw": item,
            })

    existing_terms_by_eid: dict[int, set[int]] = {eid: set() for eid in db_entity_ids}
    if db_entity_ids:
        from edw.models.entity import EntityModel

        through = EntityModel.terms.through
        ent_fk_col = EntityModel.terms.field.m2m_column_name()
        for eid, tid in through.objects.filter(**{f"{ent_fk_col}__in": db_entity_ids}).values_list(ent_fk_col, "term_id"):
            existing_terms_by_eid.setdefault(int(eid), set()).add(int(tid))

    global_roots = compiler.resolve_roots(root_refs, include_all_editable_if_unset=True) if include_taxonomy else []
    if not global_roots and not extra_qs and not any(e["entity"] is not None for e in prepared):
        raise ValueError("Не найдено активных веток таксономии 'term_roots' и не переданы 'custom_questions'.")

    results_out: list[dict[str, Any]] = []
    total_infer_ms = 0.0
    active_backend = ""
    active_model = ""
    union_roots: dict[int, Any] = {r.pk: r for r in global_roots}

    for entry in prepared:
        ent = entry["entity"]
        kind = entry["kind"]
        state = build_entity_s1_state(ent, scrub=True) if ent is not None else entry["state"]
        item_roots = (
            compiler.resolve_roots(root_refs, entity=ent, include_all_editable_if_unset=True)
            if include_taxonomy
            else []
        )
        for r in item_roots:
            union_roots[r.pk] = r

        if not item_roots and not extra_qs:
            raise ValueError(f"Для элемента '{entry['item_id']}' не найдено веток таксономии и не заданы 'custom_questions'.")

        with backends.entity_context(None):
            ev = compiler.evaluate_taxonomy(
                state,
                item_roots,
                entity=ent,
                mode_override=mode_override,
                with_quality=False,
                min_confidence=min_conf,
                open_world=open_world,
                extra_questions=extra_qs,
            )

        active_backend = ev["backend"] or active_backend
        active_model = ev["model"] or active_model
        total_infer_ms += float(ev["latency_ms"] or 0.0)

        accepted_terms = [
            {
                "term_id": t["term_id"],
                "slug": t["slug"],
                "name": t["name"],
                "confidence": t["confidence"],
                "polarity": t.get("polarity", "present"),
            }
            for t in (ev.get("terms") or [])
            if t.get("accepted") and t.get("term_id")
        ]

        missing_terms: list[dict[str, Any]] = []
        if ent is not None:
            cur_tids = existing_terms_by_eid.get(int(ent.pk), set())
            missing_terms = [t for t in accepted_terms if int(t["term_id"]) not in cur_tids]

        extra_ans = ev.get("extra_answers") or {}
        qual_score = None
        if include_quality and FACTUAL_QUALITY_KEY in extra_ans:
            sc = extra_ans[FACTUAL_QUALITY_KEY].get("score")
            if sc is not None:
                qual_score = round(float(sc), 2)

        custom_out = {ck: extra_ans[ck] for ck in custom_qs if ck in extra_ans}
        builtin_out = {
            bk: extra_ans[bk]
            for bk in (extra_builtin_questions or {})
            if bk in extra_ans
        }

        row_payload: dict[str, Any] = {
            "id": entry["item_id"],
            "entity_kind": kind,
            "entity_id": ent.pk if ent is not None else None,
            "title": state.get("title") or "",
            "accepted_terms": accepted_terms,
            "excluded_terms": ev.get("excluded_terms") or [],
            "family_terms": ev.get("family_terms") or [],
            "missing_terms": missing_terms,
            "factual_quality_score": qual_score,
            "custom_answers": custom_out,
            "extra_answers": builtin_out,
            "waves": ev.get("waves", 1),
            "questions_asked": ev.get("questions_asked", 0),
            "latency_ms": round(float(ev.get("latency_ms") or 0.0), 1),
        }
        if postprocess_hook is not None:
            postprocess_hook(row_payload, entry=entry, extra_answers=extra_ans, backend=ev["backend"], body=body)
        results_out.append(row_payload)

    ontology_hints = collect_ontology_description_hints(list(union_roots.values())) if union_roots else []
    return {
        "count": len(results_out),
        "backend": active_backend,
        "model": active_model,
        "mode": mode_override or "policy_default",
        "open_world": open_world,
        "min_confidence": min_conf,
        "total_latency_ms": round(total_infer_ms, 1),
        "results": results_out,
        "ontology_empty_description_terms": ontology_hints,
    }


def audit_missing_s1_facets(
    entities: list[Any],
    *,
    term_roots: list[str] | None = None,
    min_confidence: float = 0.85,
    limit: int = 12,
    mode_override: str | None = None,
) -> dict[str, Any]:
    """Scan up to `limit` entities with S1 to discover high-confidence missing EDW `Term` facets."""
    slice_entities = list(entities or [])[: max(1, min(int(limit or 12), 30))]
    if not slice_entities:
        return {
            "enabled": True,
            "scanned_entities": 0,
            "total_missing_terms": 0,
            "missing_facet_opportunities": [],
            "ontology_empty_description_terms": [],
        }

    batch_res = classify_batch({
        "items": [{"entity_id": int(e.pk)} for e in slice_entities],
        "term_roots": term_roots,
        "min_confidence": min_confidence,
        "mode": mode_override,
        "open_world": True,
    })

    opportunities = [
        {
            "entity_kind": r["entity_kind"],
            "entity_id": r["entity_id"],
            "entity_title": r["title"] or f"#{r['entity_id']}",
            "missing_terms_count": len(r["missing_terms"]),
            "missing_terms": r["missing_terms"],
        }
        for r in batch_res["results"]
        if r.get("missing_terms")
    ]
    return {
        "enabled": True,
        "backend": batch_res["backend"],
        "model": batch_res["model"],
        "min_confidence": min_confidence,
        "scanned_entities": len(slice_entities),
        "total_missing_terms": sum((int(o["missing_terms_count"]) for o in opportunities), 0),
        "missing_facet_opportunities": opportunities,
        "ontology_empty_description_terms": batch_res.get("ontology_empty_description_terms") or [],
    }
