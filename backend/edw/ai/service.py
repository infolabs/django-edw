"""High-level System-One analysis, term application, Gold trace recording, and `AIJob` queue service."""
from __future__ import annotations

import logging
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import backends, compiler, conf, dataset, registry
from .protocol import Answer, DecisionResult
from .scrubbers import scrub_state
from .state import (
    build_entity_s1_state,
    collect_entity_edw_metadata_lines,
    infer_entity_trace_kind,
    merge_edw_metadata_into_state,
)

log = logging.getLogger(__name__)


def record_trace(
    *,
    entity: Any = None,
    state: dict[str, Any],
    questions: dict[str, Any],
    primary: DecisionResult | None,
    roots: list[Any] | None = None,
    trace_kind: str = "",
) -> int | None:
    """Persist a Zero-PII `AIDecisionTrace` (and optional shadow backend runs) when `trace_model` is configured."""
    Trace = conf.get_ai_model("trace")
    if Trace is None or primary is None or not questions:
        return None

    shadow_answers: dict[str, Any] = {}
    shadow_backend = ""
    for key in conf.ai("shadow_backends") or []:
        if key == primary.backend or key not in backends.BACKENDS:
            continue
        backend = backends.build(key)
        if not backend.available():
            continue
        try:
            res = backend.decide(state, questions)
            shadow_backend = res.backend
            shadow_answers = {k: v.as_dict() for k, v in res.answers.items()}
            break
        except Exception as exc:
            log.debug("Shadow backend %s skipped: %s", key, exc)

    primary_dict = {k: v.as_dict() for k, v in primary.answers.items()}
    is_teacher = primary.backend == "jev"
    teacher_b = primary.backend if is_teacher else shadow_backend
    teacher_a = primary_dict if is_teacher else shadow_answers
    student_b = shadow_backend if is_teacher else primary.backend
    student_a = shadow_answers if is_teacher else primary_dict
    agr = dataset.compute_question_agreement(teacher_a, student_a) if (teacher_a and student_a) else None

    eff_roots = roots if roots is not None else []
    q_payload = {k: (q.as_payload() if hasattr(q, "as_payload") else q) for k, q in questions.items()}
    ent_id = getattr(entity, "pk", None) if entity is not None else None
    tk = infer_entity_trace_kind(entity, trace_kind)

    trace = Trace.objects.create(
        entity_id=ent_id,
        trace_kind=tk[:32],
        term_tree_version=compiler.tree_version([r.pk for r in eff_roots]),
        anonymized_state=scrub_state(state),
        questions=q_payload,
        teacher_backend=teacher_b[:30],
        teacher_answers=teacher_a,
        student_backend=student_b[:30],
        student_answers=student_a,
        agreement=agr,
    )
    return int(trace.pk)


def analyze_state(
    state: dict[str, Any],
    *,
    roots: list[Any] | None = None,
    root_refs: list[str] | None = None,
    entity: Any = None,
    mode_override: str | None = None,
    min_confidence: float | None = None,
    with_quality: bool = True,
    open_world: bool = False,
    record_decision_trace: bool = True,
    trace_kind: str = "",
    respect_root_skip: bool = True,
) -> dict[str, Any]:
    """Run Zero-PII System-One evaluation (`flat` / `cascade` / `hybrid_rerank`) on a `state` payload."""
    clean_state = scrub_state(state)
    eff_roots = (
        roots
        if roots is not None
        else compiler.resolve_roots(root_refs, entity=entity, include_all_editable_if_unset=True)
    )
    ent_id = getattr(entity, "pk", None) if entity is not None else None

    eff_roots, skipped_roots = apply_root_skip_policy(entity, eff_roots) if respect_root_skip else (eff_roots, [])
    if skipped_roots and not eff_roots:
        return {
            "entity_id": ent_id,
            "backend": "skipped",
            "worker": "",
            "model": "",
            "latency_ms": 0.0,
            "waves": 0,
            "questions_asked": 0,
            "terms": [],
            "excluded_terms": [],
            "family_terms": [],
            "quality": None,
            "routing": {},
            "trace_id": None,
            "skipped_roots": skipped_roots,
        }

    with backends.entity_context(ent_id):
        ev = compiler.evaluate_taxonomy(
            clean_state,
            eff_roots,
            entity=entity,
            mode_override=mode_override,
            with_quality=with_quality,
            min_confidence=min_confidence,
            open_world=open_world,
        )

    trace_id = None
    if record_decision_trace and ev.get("_flat_result") is not None and ev.get("_flat_questions"):
        trace_id = record_trace(
            entity=entity,
            state=clean_state,
            questions=ev["_flat_questions"],
            primary=ev["_flat_result"],
            roots=eff_roots,
            trace_kind=trace_kind,
        )

    accepted_ids = [int(t["term_id"]) for t in ev["terms"] if t.get("accepted") and t.get("term_id")]
    routing_info: dict[str, Any] = {}
    routing_fn = conf.resolve_callable(conf.ai("routing_resolver"))
    if routing_fn is not None:
        try:
            routing_info = routing_fn(entity, accepted_ids, state=clean_state) or {}
        except Exception as exc:
            log.warning("EDW_AI routing_resolver error: %s", exc)

    worker_name = ""
    if str(ev["backend"]).startswith("laya_worker") or ev["backend"] == "pull_worker":
        hb = cache.get(backends.WORKER_HEARTBEAT_KEY)
        if isinstance(hb, dict) and hb.get("worker"):
            worker_name = str(hb["worker"])

    return {
        "entity_id": ent_id,
        "backend": ev["backend"],
        "worker": worker_name,
        "model": ev["model"],
        "latency_ms": ev["latency_ms"],
        "waves": ev["waves"],
        "questions_asked": ev["questions_asked"],
        "terms": ev["terms"],
        "excluded_terms": ev["excluded_terms"],
        "family_terms": ev["family_terms"],
        "quality": ev["quality"],
        "routing": routing_info,
        "trace_id": trace_id,
        "skipped_roots": skipped_roots,
    }


def apply_root_skip_policy(entity: Any, roots: list[Any]) -> tuple[list[Any], list[dict[str, str]]]:
    """Drop taxonomy roots that a domain derives deterministically (`EDW_AI['root_skip_resolver']`).

    The resolver receives `(entity, root)` and returns a falsy value to keep the root, or a truthy
    value (preferably a short reason string) to skip it, e.g. when clinical sections are already
    projected from a controlled diagnosis dictionary and must not be re-guessed by System-One.
    """
    if entity is None or not roots:
        return list(roots or []), []
    skip_fn = conf.resolve_callable(conf.ai("root_skip_resolver"))
    if skip_fn is None:
        return list(roots), []
    kept: list[Any] = []
    skipped: list[dict[str, str]] = []
    for rt in roots:
        try:
            reason = skip_fn(entity, rt)
        except Exception as exc:
            log.warning("EDW_AI root_skip_resolver error: %s", exc)
            reason = None
        if reason:
            skipped.append({
                "root": str(getattr(rt, "path", "") or getattr(rt, "slug", "") or rt),
                "reason": reason if isinstance(reason, str) else "derived",
            })
        else:
            kept.append(rt)
    return kept, skipped


def purge_expired_jobs(*, retention_hours: float | None = None, now: Any = None) -> int:
    """Delete finished or abandoned non-training `AIJob` rows older than `EDW_AI['job_retention_hours']`.

    Job payloads carry scrubbed clinical/editorial text, so they must not be retained indefinitely.
    `distill_train` jobs are kept because the model registry references them.
    """
    from datetime import timedelta

    Job = conf.get_ai_model("job")
    if Job is None:
        return 0
    hours = float(conf.ai("job_retention_hours", 24) if retention_hours is None else retention_hours)
    if hours <= 0:
        return 0
    cutoff = (now or timezone.now()) - timedelta(hours=hours)
    qs = Job.objects.filter(updated_at__lt=cutoff).exclude(kind="distill_train")
    finished = qs.filter(state__in=("done", "failed"))
    abandoned = qs.filter(kind="sync_decide", state__in=("queued", "taken"))
    deleted, _ = finished.delete()
    deleted_abandoned, _ = abandoned.delete()
    return int(deleted) + int(deleted_abandoned)


def maybe_purge_expired_jobs(throttle_seconds: int = 600) -> int:
    """Run `purge_expired_jobs` at most once per `throttle_seconds` (safe to call on every worker poll)."""
    if not cache.add("edw:ai:job_purge_lock", 1, timeout=max(30, int(throttle_seconds))):
        return 0
    try:
        return purge_expired_jobs()
    except Exception as exc:
        log.warning("EDW_AI job purge skipped: %s", exc)
        return 0


def analyze_entity(
    entity: Any,
    *,
    root_refs: list[str] | None = None,
    mode_override: str | None = None,
    min_confidence: float | None = None,
    record_decision_trace: bool = True,
    respect_root_skip: bool = True,
) -> dict[str, Any]:
    """Build Zero-PII `state` for `entity` and evaluate EDW taxonomy terms with System-One."""
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    state = build_entity_s1_state(real, scrub=True)
    return analyze_state(
        state,
        root_refs=root_refs,
        entity=real,
        mode_override=mode_override,
        min_confidence=min_confidence,
        record_decision_trace=record_decision_trace,
        respect_root_skip=respect_root_skip,
    )


def analyze_draft_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Analyze unsaved form fields from `ModernEntityAdmin` (`✨ Авторазметка ИИ (S1)`)."""
    from edw.models.entity import EntityModel

    ent = None
    raw_eid = payload.get("entity_id")
    if raw_eid not in (None, ""):
        try:
            found = EntityModel.objects.filter(pk=int(raw_eid)).first()
            if found is not None:
                ent = found.get_real_instance() if hasattr(found, "get_real_instance") else found
        except (TypeError, ValueError):
            ent = None

    draft_marks = payload.get("marks") if isinstance(payload.get("marks"), list) else None
    draft_relations = payload.get("relations") if isinstance(payload.get("relations"), list) else None
    has_draft_text = any(str(payload.get(k) or "").strip() for k in ("title", "subtitle", "lead", "text"))
    if ent is not None and not has_draft_text and draft_marks is None and draft_relations is None:
        state = build_entity_s1_state(ent, scrub=True)
    else:
        base_state = (
            build_entity_s1_state(
                ent,
                scrub=False,
                draft_marks=draft_marks,
                draft_relations=draft_relations,
            )
            if ent is not None
            else {}
        )
        merged: dict[str, Any] = {
            "title": str(payload.get("title") or base_state.get("title") or "")[:300],
            "subtitle": str(payload.get("subtitle") or base_state.get("subtitle") or "")[:240],
            "lead": str(payload.get("lead") or base_state.get("lead") or "")[:600],
            "text": str(payload.get("text") or payload.get("lead") or base_state.get("text") or "")[:3600],
        }
        if conf.ai("include_entity_attributes") is not False and (
            ent is None or has_draft_text or draft_marks is not None or draft_relations is not None
        ):
            meta_lines = collect_entity_edw_metadata_lines(
                ent,
                draft_marks=draft_marks,
                draft_relations=draft_relations,
            )
            merged = merge_edw_metadata_into_state(merged, meta_lines)
        state = scrub_state(merged)

    root_refs = payload.get("term_roots")
    if isinstance(root_refs, str):
        root_refs = [r.strip() for r in root_refs.split(",") if r.strip()]
    mode_ov = str(payload.get("mode") or "").strip() or None
    min_conf = float(payload["min_confidence"]) if payload.get("min_confidence") not in (None, "") else None

    return analyze_state(
        state,
        root_refs=root_refs,
        entity=ent,
        mode_override=mode_ov,
        min_confidence=min_conf,
        record_decision_trace=False,
    )


def apply_analysis(
    entity: Any,
    report: dict[str, Any],
    *,
    replace_branches: bool = False,
    managed_roots: list[Any] | None = None,
    allow_restricted_terms: bool = False,
) -> dict[str, Any]:
    """Apply accepted System-One `Term` suggestions onto `entity.terms` safely.

    * Enforces `XOR_RULE` sibling exclusivity on immediate parents;
    * Resolves paired positive/negated conflicts (`present` removes `paired_positive_term_id`'s negation and vice versa);
    * Preserves system terms (`external_tagging_restriction`) unless `allow_restricted_terms=True`.
    """
    from edw.models.entity import EntityModel
    from edw.models.term import TermModel

    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    accepted_items = [t for t in (report.get("terms") or []) if t.get("accepted") and t.get("term_id")]
    accepted_ids = [int(t["term_id"]) for t in accepted_items]

    roots = managed_roots if managed_roots is not None else compiler.resolve_roots(entity=real, include_all_editable_if_unset=False)
    through = EntityModel.terms.through

    to_remove: set[int] = set()
    if replace_branches and roots:
        for rt in roots:
            branch_qs = TermModel.objects.filter(tree_id=rt.tree_id, lft__gte=rt.lft, rght__lte=rt.rght)
            if not allow_restricted_terms:
                branch_qs = branch_qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
            to_remove.update(branch_qs.values_list("id", flat=True))

    accepted_terms_qs = TermModel.objects.filter(pk__in=accepted_ids, active=True)
    if not allow_restricted_terms:
        accepted_terms_qs = accepted_terms_qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
    admitted_terms = list(accepted_terms_qs.select_related("parent"))
    admitted_ids = [int(t.pk) for t in admitted_terms]

    # Enforce XOR_RULE on immediate parent folders: displace existing siblings not in admitted_ids
    xor_parent_ids = [
        int(t.parent_id)
        for t in admitted_terms
        if t.parent_id and getattr(t.parent, "semantic_rule", None) == TermModel.XOR_RULE
    ]
    if xor_parent_ids:
        xor_siblings = set(
            TermModel.objects.filter(parent_id__in=xor_parent_ids)
            .exclude(pk__in=admitted_ids)
            .values_list("id", flat=True)
        )
        to_remove.update(xor_siblings)

    # Remove contradicting paired negation / positive terms
    for item in accepted_items:
        tid = int(item["term_id"])
        if tid not in admitted_ids:
            continue
        if item.get("polarity") == "absent" and item.get("paired_positive_term_id"):
            to_remove.add(int(item["paired_positive_term_id"]))

    ent_fk_col = EntityModel.terms.field.m2m_column_name()
    existing_ids = set(through.objects.filter(**{ent_fk_col: real.pk}).values_list("term_id", flat=True))
    eff_remove = (to_remove - set(admitted_ids)) & existing_ids
    eff_add = [tid for tid in admitted_ids if tid not in existing_ids]

    with transaction.atomic():
        if eff_remove:
            real.terms.remove(*sorted(eff_remove))
        if eff_add:
            real.terms.add(*eff_add)

    if eff_remove or eff_add:
        EntityModel.clear_terms_cache_buffer()

    return {
        "entity_id": real.pk,
        "added_term_ids": eff_add,
        "removed_term_ids": sorted(eff_remove),
        "applied_term_ids": admitted_ids,
    }


def record_gold(
    entity: Any = None,
    *,
    gold_terms: list[int] | None = None,
    gold_answers: dict[str, Any] | None = None,
    gold_routing_target: str = "",
    gold_meta: dict[str, Any] | None = None,
    anonymized_state: dict[str, Any] | None = None,
    questions: dict[str, Any] | None = None,
    trace_kind: str = "",
    auto_distill: bool = True,
) -> int | None:
    """Record human-verified Gold labels onto `AIDecisionTrace` (strictly Zero-PII)."""
    Trace = conf.get_ai_model("trace")
    if Trace is None:
        return None

    real = entity.get_real_instance() if (entity is not None and hasattr(entity, "get_real_instance")) else entity
    ent_id = getattr(real, "pk", None) if real is not None else None
    tk = infer_entity_trace_kind(real, trace_kind)

    eff_terms = list(gold_terms) if gold_terms is not None else (
        list(real.terms.values_list("id", flat=True)) if real is not None else []
    )
    clean_state = scrub_state(
        anonymized_state if anonymized_state is not None else (build_entity_s1_state(real, scrub=True) if real is not None else {})
    )

    trace = None
    if ent_id is not None and not gold_answers:
        trace = Trace.objects.filter(entity_id=ent_id, trace_kind=tk).order_by("-created_at").first()

    if trace is None:
        roots = compiler.resolve_roots(entity=real, include_all_editable_if_unset=True) if real is not None else []
        if questions is not None:
            q_payload = {k: (q.as_payload() if hasattr(q, "as_payload") else q) for k, q in questions.items()}
        elif roots:
            c_qs, _ = compiler.compile_questions(roots, with_quality=True)
            q_payload = {k: q.as_payload() for k, q in c_qs.items()}
        else:
            q_payload = {}
        trace = Trace.objects.create(
            entity_id=ent_id,
            trace_kind=tk[:32],
            term_tree_version=compiler.tree_version([r.pk for r in roots]),
            anonymized_state=clean_state,
            questions=q_payload,
            gold_terms=eff_terms,
            gold_answers=gold_answers or {},
            gold_routing_target=str(gold_routing_target or "")[:64],
            gold_meta=gold_meta or {},
            gold_at=timezone.now(),
        )
    else:
        trace.anonymized_state = clean_state
        trace.gold_terms = eff_terms
        if gold_answers:
            trace.gold_answers = gold_answers
        if gold_routing_target:
            trace.gold_routing_target = str(gold_routing_target)[:64]
        if gold_meta:
            merged_meta = dict(trace.gold_meta or {})
            merged_meta.update(gold_meta)
            trace.gold_meta = merged_meta
        trace.gold_at = timezone.now()
        trace.save(
            update_fields=[
                "anonymized_state",
                "gold_terms",
                "gold_answers",
                "gold_routing_target",
                "gold_meta",
                "gold_at",
            ]
        )

    if auto_distill:
        registry.maybe_schedule_auto_distillation()
    return int(trace.pk)


def bulk_autotag_entities(
    entity_pks: list[int],
    *,
    replace_branches: bool = False,
    min_confidence: float | None = None,
    term_roots: list[str] | None = None,
    mode_override: str | None = None,
    record_gold_for_live: bool = False,
    allow_restricted_terms: bool = False,
) -> dict[str, Any]:
    """Batch System-One autotagging across `Entity` IDs (used by Admin bulk action & `edw_autotag_s1`)."""
    from edw.models.entity import EntityModel

    pks = [int(x) for x in entity_pks if int(x) > 0]
    processed = 0
    updated_entities = 0
    added_terms_total = 0
    errors = 0
    backends_seen: list[str] = []

    for ent in EntityModel.objects.filter(pk__in=pks).order_by("id"):
        real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
        try:
            rep = analyze_entity(
                real,
                root_refs=term_roots,
                mode_override=mode_override,
                min_confidence=min_confidence,
                record_decision_trace=True,
            )
            if rep.get("backend") and rep["backend"] not in backends_seen:
                backends_seen.append(rep["backend"])
            app_rep = apply_analysis(
                real,
                rep,
                replace_branches=replace_branches,
                allow_restricted_terms=allow_restricted_terms,
            )
            processed += 1
            if app_rep["added_term_ids"] or app_rep["removed_term_ids"]:
                updated_entities += 1
                added_terms_total += len(app_rep["added_term_ids"])
            if record_gold_for_live:
                record_gold(real)
        except Exception as exc:
            log.warning("bulk_autotag_entities failed on entity #%s: %s", ent.pk, exc)
            errors += 1

    return {
        "processed": processed,
        "updated_entities": updated_entities,
        "added_terms_total": added_terms_total,
        "skipped_service": 0,
        "errors": errors,
        "backends": backends_seen,
    }


def enqueue(entity: Any, *, kind: str = "analyze", extra_payload: dict[str, Any] | None = None) -> Any | None:
    """Enqueue an asynchronous `AIJob` for `edw-ai-worker`."""
    Job = conf.get_ai_model("job")
    if Job is None:
        return None
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    state = build_entity_s1_state(real, scrub=True)
    roots = compiler.resolve_roots(entity=real, include_all_editable_if_unset=True)
    qs, _ = compiler.compile_questions(roots, with_quality=True)
    payload = {
        "state": state,
        "questions": {k: q.as_payload() for k, q in qs.items()},
        **(extra_payload or {}),
    }
    return Job.objects.create(entity_id=real.pk, kind=kind, state="queued", payload=payload)


def claim_next_job(worker_id: str, *, training_busy: bool = False) -> dict[str, Any] | None:
    """Atomically claim the next queued `AIJob` for an outbound pull-worker (`SELECT FOR UPDATE SKIP LOCKED`)."""
    Job = conf.get_ai_model("job")
    if Job is None:
        return None

    with transaction.atomic():
        qs = Job.objects.select_for_update(skip_locked=True).filter(state="queued")
        if training_busy:
            qs = qs.exclude(kind="distill_train")
        # Prioritize synchronous interactive `sync_decide` & `embed_query` jobs ahead of background batches
        sync_job = qs.filter(kind__in=("sync_decide", "embed_query")).order_by("created_at", "id").first()
        job = sync_job or qs.order_by("created_at", "id").first()
        if job is None:
            return None
        job.state = "taken"
        job.taken_by = (worker_id or "worker")[:64]
        job.save(update_fields=["state", "taken_by", "updated_at"])

    p = job.payload or {}
    return {
        "id": job.pk,
        "entity_id": job.entity_id,
        "kind": job.kind,
        "state": p.get("state") or {},
        "questions": p.get("questions") or {},
        "payload": p,
    }


def complete_job(
    job_id: int,
    payload: dict[str, Any],
    *,
    worker_id: str = "",
) -> dict[str, Any]:
    """Store pull-worker inference result on `AIJob` (and apply/decode if `kind == 'analyze'`)."""
    Job = conf.get_ai_model("job")
    if Job is None:
        raise RuntimeError("EDW_AI['job_model'] не настроен")

    job = Job.objects.filter(pk=int(job_id)).first()
    if job is None:
        raise LookupError(f"AIJob #{job_id} не найдена")

    eff_worker = (worker_id or job.taken_by or "worker")[:64]
    err = str(payload.get("error") or "").strip()
    if err:
        job.state = "failed"
        job.error = err[:4000]
        job.taken_by = eff_worker
        job.save(update_fields=["state", "error", "taken_by", "updated_at"])
        return {"ok": False, "job_id": job.pk, "state": "failed", "error": err}

    if job.kind in ("embed_query", "embed_chunks"):
        vec_result = {
            "backend": str(payload.get("backend") or "onnx_embed_worker")[:30],
            "model": str(payload.get("model") or "")[:80],
            "dim": int(payload.get("dim") or 0),
            "latency_ms": float(payload.get("latency_ms") or 0.0),
            "vectors_b64_f16": list(payload.get("vectors_b64_f16") or []),
        }
        if job.kind == "embed_chunks":
            try:
                from edw.knowledge.indexer import apply_embedded_chunk_vectors

                vec_result["applied_chunks"] = apply_embedded_chunk_vectors(job.payload or {}, vec_result)
            except Exception as exc:
                log.warning("apply_embedded_chunk_vectors warning on job #%s: %s", job.pk, exc)
        job.state = "done"
        job.backend = vec_result["backend"]
        job.taken_by = eff_worker
        job.error = ""
        job.result = vec_result
        job.save(update_fields=["state", "backend", "taken_by", "error", "result", "updated_at"])
        return {"ok": True, "job_id": job.pk, "state": "done"}

    raw_decision = {
        "backend": str(payload.get("backend") or "laya_worker_onnx"),
        "model": str(payload.get("model") or ""),
        "latency_ms": float(payload.get("latency_ms") or 0.0),
        "answers": dict(payload.get("answers") or {}),
    }

    result_out: dict[str, Any] = {"raw_decision": raw_decision}
    if job.kind == "analyze" and job.entity_id:
        from edw.models.entity import EntityModel

        ent = EntityModel.objects.filter(pk=job.entity_id).first()
        if ent is not None:
            real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
            roots = compiler.resolve_roots(entity=real, include_all_editable_if_unset=True)
            _qs, slots = compiler.compile_questions(roots, with_quality=True)
            dec_obj = DecisionResult(
                backend=raw_decision["backend"],
                model=raw_decision["model"],
                latency_ms=raw_decision["latency_ms"],
                answers={k: Answer.from_payload(v) for k, v in raw_decision["answers"].items()},
            )
            decoded = compiler.decode(dec_obj, slots, state=(job.payload or {}).get("state"))
            result_out["decoded"] = decoded
            if (job.payload or {}).get("auto_apply"):
                result_out["applied"] = apply_analysis(real, decoded)

    job.state = "done"
    job.backend = raw_decision["backend"][:30]
    job.taken_by = eff_worker
    job.error = ""
    job.result = result_out
    job.save(update_fields=["state", "backend", "taken_by", "error", "result", "updated_at"])
    return {"ok": True, "job_id": job.pk, "state": "done"}
