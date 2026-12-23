"""Domain-agnostic Zero-PII contrastive distillation dataset exporter & Shadow Agreement analytics."""
from __future__ import annotations

import json
import math
from typing import Any

from django.db.models import Count, Max, Q

from . import compiler, conf
from .scrubbers import scrub_state
from .state import build_entity_s1_state, infer_entity_trace_kind


def _safe_kl_bernoulli(p: float, q: float) -> float:
    eps = 1e-4
    p = min(1.0 - eps, max(eps, float(p)))
    q = min(1.0 - eps, max(eps, float(q)))
    return p * math.log(p / q) + (1.0 - p) * math.log((1.0 - p) / (1.0 - q))


def _safe_kl_categorical(p_map: dict[str, float], q_map: dict[str, float]) -> float:
    eps = 1e-4
    keys = sorted(set(p_map) | set(q_map))
    if not keys:
        return 0.0
    p_vals = [max(eps, float(p_map.get(k, 0.0))) for k in keys]
    q_vals = [max(eps, float(q_map.get(k, 0.0))) for k in keys]
    ps = sum(p_vals)
    qs = sum(q_vals)
    return sum((pv / ps) * math.log((pv / ps) / (qv / qs)) for pv, qv in zip(p_vals, q_vals))


def compute_question_agreement(teacher: dict[str, dict], student: dict[str, dict]) -> float | None:
    """Compare two `Answer.as_dict()` maps (`choice`, `noul`, `score`) on `[0.0 .. 1.0]`."""
    shared = set(teacher) & set(student)
    if not shared:
        return None
    hits = 0.0
    for k in shared:
        t, s = teacher[k], student[k]
        qtype = t.get("type")
        if qtype == "choice":
            hits += 1.0 if t.get("choice") == s.get("choice") else 0.0
        elif qtype == "noul":
            tp = float(t.get("noul") or 0.0) >= 0.5
            sp = float(s.get("noul") or 0.0) >= 0.5
            hits += 1.0 if tp == sp else 0.0
        elif qtype == "score":
            diff = abs(float(t.get("score") or 0.0) - float(s.get("score") or 0.0))
            hits += max(0.0, 1.0 - diff / 2.0)
    return round(hits / len(shared), 3)


def gold_trace_cursor_stats(last_trained_trace_id: int = 0) -> dict[str, Any]:
    """Return total & incremental Gold trace counts across all active `trace_kind` contours."""
    Trace = conf.get_ai_model("trace")
    expected_kinds = [str(k) for k in (conf.ai("expected_trace_kinds") or []) if k]
    base_by_kind = {k: 0 for k in expected_kinds}

    empty = {
        "last_trained_trace_id": int(last_trained_trace_id or 0),
        "max_gold_trace_id": 0,
        "total_gold_traces": 0,
        "new_gold_traces": 0,
        "by_kind": dict(base_by_kind),
        "new_by_kind": dict(base_by_kind),
    }
    if Trace is None:
        return empty

    gold_q = Q(gold_at__isnull=False) | ~Q(gold_terms=[]) | ~Q(gold_answers={})
    qs = Trace.objects.filter(gold_q)
    agg = qs.aggregate(total=Count("id"), max_id=Max("id"))
    total_gold = int(agg.get("total") or 0)
    max_id = int(agg.get("max_id") or 0)

    by_kind = dict(base_by_kind)
    for row in qs.values("trace_kind").annotate(cnt=Count("id")):
        tk = str(row.get("trace_kind") or "entity")
        by_kind[tk] = by_kind.get(tk, 0) + int(row.get("cnt") or 0)

    cursor = int(last_trained_trace_id or 0)
    new_qs = qs.filter(id__gt=cursor)
    new_by_kind = dict(base_by_kind)
    new_total = 0
    for row in new_qs.values("trace_kind").annotate(cnt=Count("id")):
        tk = str(row.get("trace_kind") or "entity")
        c = int(row.get("cnt") or 0)
        new_by_kind[tk] = new_by_kind.get(tk, 0) + c
        new_total += c

    return {
        "last_trained_trace_id": cursor,
        "max_gold_trace_id": max_id,
        "total_gold_traces": total_gold,
        "new_gold_traces": new_total,
        "by_kind": by_kind,
        "new_by_kind": new_by_kind,
    }


def _accepted_terms_from_answers(
    answers: dict[str, dict],
    slots: dict[str, compiler.TermSlot],
    min_conf: float,
    noul_threshold: float = 0.5,
) -> set[int]:
    out: set[int] = set()
    for qkey, slot in slots.items():
        ans = answers.get(qkey)
        if not ans:
            continue
        if slot.kind == "polarity_choice":
            probs = ans.get("probabilities") or {}
            ch = ans.get("choice")
            if ch == "present" and float(probs.get("present", ans.get("confidence") or 0.0)) >= min_conf:
                out.add(slot.term_ids["present"])
            elif ch == "absent" and slot.negated_term_ids and "absent" in slot.negated_term_ids:
                if float(probs.get("absent", ans.get("confidence") or 0.0)) >= min_conf:
                    out.add(slot.negated_term_ids["absent"])
        elif slot.kind == "choice":
            ch = ans.get("choice")
            if ch in slot.term_ids:
                probs = ans.get("probabilities") or {}
                prob = float(probs.get(ch, ans.get("confidence") or 0.0))
                if prob >= min_conf:
                    out.add(slot.term_ids[ch])
        elif slot.kind == "choice_multi":
            probs = ans.get("probabilities") or {}
            n_opts = max(1, len(slot.term_ids))
            thr = max(0.32, (1.0 / n_opts) * 1.6)
            for opt_key, tid in slot.term_ids.items():
                if float(probs.get(opt_key, 0.0)) >= thr:
                    out.add(tid)
        elif slot.kind == "noul" and ans.get("noul") is not None:
            if float(ans["noul"]) >= noul_threshold:
                out.add(slot.term_ids["yes"])
    return out


def shadow_summary() -> dict[str, Any]:
    """Compute live Shadow Agreement Rate, term micro-F1, and routing target match rate."""
    Trace = conf.get_ai_model("trace")
    if Trace is None:
        return {"traces_total": 0, "paired_traces": 0, "gold_traces": 0}

    traces = list(Trace.objects.all().order_by("-created_at")[:500])
    total = len(traces)
    if not total:
        return {
            "traces_total": 0,
            "paired_traces": 0,
            "gold_traces": 0,
            "mean_question_agreement": None,
            "term_f1": None,
            "routing_top1_agreement": None,
            "layout_top1_agreement": None,
        }

    roots = compiler.resolve_roots(include_all_editable_if_unset=True)
    _questions, slots = compiler.compile_questions(roots, with_quality=False)
    slot_term_universe = {tid for slot in slots.values() for tid in slot.term_ids.values()}
    min_conf = float(conf.ai("min_confidence") or 0.52)
    routing_fn = conf.resolve_callable(conf.ai("routing_resolver"))

    paired = 0
    gold_count = 0
    q_agreements: list[float] = []
    tp = fp = fn = 0
    routing_hits = 0
    routing_compared = 0

    for tr in traces:
        if tr.gold_at or tr.gold_terms or getattr(tr, "gold_answers", None):
            gold_count += 1
        if not (tr.teacher_answers and tr.student_answers):
            continue
        paired += 1
        ag = tr.agreement if tr.agreement is not None else compute_question_agreement(tr.teacher_answers, tr.student_answers)
        if ag is not None:
            q_agreements.append(float(ag))

        if not slots or not tr.entity_id:
            continue

        student_terms = _accepted_terms_from_answers(tr.student_answers, slots, min_conf)
        if tr.gold_terms:
            ref_terms = {int(i) for i in tr.gold_terms} & slot_term_universe
        else:
            ref_terms = _accepted_terms_from_answers(tr.teacher_answers, slots, min_conf)

        tp += len(student_terms & ref_terms)
        fp += len(student_terms - ref_terms)
        fn += len(ref_terms - student_terms)

        gold_target = getattr(tr, "gold_routing_target", "") or getattr(tr, "gold_layout", "")
        if routing_fn is not None:
            try:
                stu_rt = (routing_fn(None, sorted(student_terms), entity_id=tr.entity_id) or {}).get("primary_target", "")
                ref_rt = gold_target or (routing_fn(None, sorted(ref_terms), entity_id=tr.entity_id) or {}).get("primary_target", "")
                if stu_rt and ref_rt:
                    routing_compared += 1
                    if stu_rt == ref_rt:
                        routing_hits += 1
            except Exception:
                pass

    denom = 2 * tp + fp + fn
    term_f1 = round((2 * tp) / denom, 3) if denom > 0 else (1.0 if paired > 0 else None)
    mean_q = round(sum(q_agreements) / len(q_agreements), 3) if q_agreements else None
    rt_acc = round(routing_hits / routing_compared, 3) if routing_compared > 0 else None

    return {
        "traces_total": total,
        "paired_traces": paired,
        "gold_traces": gold_count,
        "mean_question_agreement": mean_q,
        "term_f1": term_f1,
        "routing_top1_agreement": rt_acc,
        "layout_top1_agreement": rt_acc,
        "micro_counts": {"tp": tp, "fp": fp, "fn": fn},
    }


def _extract_explicit_gold_answer_targets(
    gold_ans: dict[str, Any],
    q_map: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Convert explicit `tr.gold_answers` (`choice`, `noul`, `score`) into trainer `question_targets`."""
    q_targets: dict[str, dict[str, Any]] = {}
    positives: list[dict[str, Any]] = []

    for qkey, ga in (gold_ans or {}).items():
        qdef = (q_map or {}).get(qkey) or {}
        if not isinstance(ga, dict) or not isinstance(qdef, dict):
            continue
        gtype = ga.get("type") or qdef.get("type")
        if gtype == "choice" and isinstance(qdef.get("criteria"), dict):
            opt_order = qdef.get("option_order")
            if isinstance(opt_order, list) and opt_order:
                opts = [k for k in opt_order if k in qdef["criteria"]]
                for k in qdef["criteria"]:
                    if k not in opts:
                        opts.append(k)
            else:
                opts = list(qdef["criteria"].keys())
            ch = ga.get("choice")
            probs_map = ga.get("probabilities") if isinstance(ga.get("probabilities"), dict) else None
            pos_opts = (
                [ok for ok in opts if float(probs_map.get(ok) or 0.0) > 1e-4]
                if probs_map
                else ([ch] if ch in opts else [])
            )
            if len(pos_opts) > 1 and probs_map:
                raw_d = [max(1e-4, float(probs_map.get(ok) or 0.0)) for ok in opts]
                ns = sum(raw_d) or 1.0
                dist = [round(v / ns, 5) for v in raw_d]
                gold_indices = [opts.index(ok) for ok in pos_opts]
                q_targets[qkey] = {
                    "type": "choice",
                    "multi_hot": True,
                    "gold_labels": gold_indices,
                    "options": opts,
                    "target": dist,
                    "label": int(max(gold_indices, key=lambda idx: dist[idx])),
                    "weight": float(ga.get("weight") or 1.7),
                }
                for ok in pos_opts:
                    positives.append({"question": qkey, "kind": "choice", "option": ok, "slug": ok})
            elif ch in opts:
                w_idx = opts.index(ch)
                rem = 0.03 / max(1, len(opts) - 1)
                q_targets[qkey] = {
                    "type": "choice",
                    "options": opts,
                    "target": [round(0.97 if i == w_idx else rem, 5) for i in range(len(opts))],
                    "label": w_idx,
                    "weight": float(ga.get("weight") or 1.8),
                }
                positives.append({"question": qkey, "kind": "choice", "option": ch, "slug": ch})
        elif gtype == "noul" and ga.get("noul") is not None:
            p_yes = min(0.99, max(0.01, float(ga["noul"])))
            is_pos = p_yes >= 0.5
            q_targets[qkey] = {
                "type": "noul",
                "target": [round(1.0 - p_yes, 4), round(p_yes, 4)],
                "label": 1 if is_pos else 0,
                "weight": float(ga.get("weight") or 1.6),
            }
            if is_pos:
                positives.append({"question": qkey, "kind": "noul", "slug": qkey})
        elif gtype == "score" and isinstance(qdef.get("criteria"), list):
            k_lv = len(qdef["criteria"])
            probs_map = ga.get("probabilities") or {}
            if k_lv >= 2 and probs_map:
                raw_d = [max(1e-4, float(probs_map.get(str(i), 0.0))) for i in range(k_lv)]
                ns = sum(raw_d) or 1.0
                dist_s = [round(v / ns, 4) for v in raw_d]
                q_targets[qkey] = {
                    "type": "score",
                    "target": dist_s,
                    "label": int(max(range(len(dist_s)), key=dist_s.__getitem__)),
                    "weight": 1.3,
                }
    return q_targets, positives


def _export_gold_answers_trace(tr: Any) -> dict[str, Any] | None:
    """Export standalone `gold_answers` trace (e.g. clinical assertion review or Zero-PII form triage)."""
    gold_ans = getattr(tr, "gold_answers", None) or {}
    q_map = dict(tr.questions or {})
    if not gold_ans or not q_map:
        return None

    anon_st = scrub_state(dict(getattr(tr, "anonymized_state", None) or {}))
    q_targets, positives = _extract_explicit_gold_answer_targets(gold_ans, q_map)

    if not q_targets:
        return None

    tk = str(getattr(tr, "trace_kind", "") or "gold_answers")
    track_name = str((getattr(tr, "gold_meta", None) or {}).get("track") or f"{tk}_gold")
    return {
        "trace_id": tr.pk,
        "trace_kind": tk,
        "entity_id": tr.entity_id or (9_500_000 + int(tr.pk)),
        "track": track_name,
        "status": f"gold_{tk}",
        "term_tree_version": tr.term_tree_version,
        "label_source": f"gold:{tk}",
        "teacher_backend": tr.teacher_backend or "human_expert",
        "student_backend": tr.student_backend,
        "agreement": tr.agreement,
        "mean_kl": None,
        "anchor": anon_st,
        "questions": {k: q_map[k] for k in q_targets if k in q_map},
        "question_targets": q_targets,
        "positives": positives,
        "hard_negatives": [],
        "target_routing": getattr(tr, "gold_routing_target", "") or "",
        "target_layout": getattr(tr, "gold_routing_target", "") or "",
    }


def export_training_dataset(
    *,
    limit: int = 500,
    only_paired_or_gold: bool = False,
    only_gold: bool = False,
    since_trace_id: int = 0,
) -> dict[str, Any]:
    """Export Zero-PII contrastive distillation records across all entity & gold-answer traces."""
    extra_exporter = conf.resolve_callable(conf.ai("extra_trace_exporter"))
    if extra_exporter is not None:
        return extra_exporter(
            limit=limit,
            only_paired_or_gold=only_paired_or_gold,
            only_gold=only_gold,
            since_trace_id=since_trace_id,
        )

    from edw.models.entity import EntityModel

    Trace = conf.get_ai_model("trace")
    if Trace is None:
        return {"summary": shadow_summary(), "records": [], "jsonl": ""}

    qs = Trace.objects.all().order_by("-created_at", "-id")
    if since_trace_id > 0:
        qs = qs.filter(id__gt=int(since_trace_id))

    seen_entity_kinds: set[tuple[int, str]] = set()
    entity_traces: list[Any] = []
    answer_only_traces: list[Any] = []

    for tr in qs:
        has_gold_ans = bool(getattr(tr, "gold_answers", None))
        if has_gold_ans and (tr.entity_id is None or not tr.gold_terms):
            if len(answer_only_traces) < limit:
                answer_only_traces.append(tr)
            continue
        ent_kind_key = (int(tr.entity_id), str(getattr(tr, "trace_kind", "") or "")) if tr.entity_id is not None else None
        if ent_kind_key is None or ent_kind_key in seen_entity_kinds:
            continue
        has_gold_tr = bool(tr.gold_at or tr.gold_terms or has_gold_ans)
        if only_gold and not has_gold_tr:
            continue
        if only_paired_or_gold and not (has_gold_tr or (tr.teacher_answers and tr.student_answers)):
            continue
        seen_entity_kinds.add(ent_kind_key)
        entity_traces.append(tr)
        if len(entity_traces) >= limit:
            break

    ent_ids = [t.entity_id for t in entity_traces if t.entity_id]
    entities_by_id: dict[int, Any] = {}
    for ent in EntityModel.objects.filter(pk__in=ent_ids):
        entities_by_id[ent.pk] = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent

    compiled_cache: dict[tuple[str, ...], tuple[dict[str, dict], dict[str, compiler.TermSlot]]] = {}
    records: list[dict[str, Any]] = []
    exported_by_kind: dict[str, int] = {}
    max_gold_id = 0

    for tr in entity_traces:
        real_ent = entities_by_id.get(tr.entity_id)
        if real_ent is None and not tr.anonymized_state:
            continue
        tk = infer_entity_trace_kind(real_ent, getattr(tr, "trace_kind", "") or "")
        roots = compiler.resolve_roots(entity=real_ent, include_all_editable_if_unset=True)
        cache_key = (tk, *[str(r.pk) for r in roots])
        if cache_key not in compiled_cache:
            qs_obj, sl_obj = compiler.compile_questions(roots, with_quality=True)
            compiled_cache[cache_key] = ({k: q.as_payload() for k, q in qs_obj.items()}, sl_obj)
        fresh_q_map, slots = compiled_cache[cache_key]

        if tr.anonymized_state:
            state = scrub_state(dict(tr.anonymized_state))
        else:
            state = build_entity_s1_state(real_ent, scrub=True)

        has_gold = bool(tr.gold_at or tr.gold_terms or getattr(tr, "gold_answers", None))
        if has_gold and int(tr.pk) > max_gold_id:
            max_gold_id = int(tr.pk)
        gold_set = {int(i) for i in (tr.gold_terms or [])}

        questions_out: dict[str, dict] = dict(tr.questions or {})
        positives: list[dict[str, Any]] = []
        hard_negatives: list[dict[str, Any]] = []
        question_targets: dict[str, dict[str, Any]] = {}
        kl_values: list[float] = []

        for qkey, slot in slots.items():
            if qkey not in questions_out and qkey in fresh_q_map:
                questions_out[qkey] = fresh_q_map[qkey]
            q_def = questions_out.get(qkey) or fresh_q_map.get(qkey) or {}
            t_ans = (tr.teacher_answers or {}).get(qkey) or {}
            s_ans = (tr.student_answers or {}).get(qkey) or {}

            if slot.kind == "noul":
                tid = slot.term_ids["yes"]
                tslug = (slot.slugs or {}).get(tid, "")
                raw_t_noul = t_ans.get("noul")
                raw_s_noul = s_ans.get("noul")
                t_prob = float(raw_t_noul) if raw_t_noul is not None else None
                s_prob = float(raw_s_noul) if raw_s_noul is not None else None
                if not has_gold and t_prob is None:
                    continue
                is_pos = (tid in gold_set) if has_gold else bool(t_prob is not None and t_prob >= 0.5)
                if has_gold and t_prob is not None:
                    soft_true = 0.85 * (1.0 if is_pos else 0.0) + 0.15 * t_prob
                elif has_gold:
                    soft_true = 1.0 if is_pos else 0.0
                else:
                    soft_true = t_prob if t_prob is not None else 0.0
                soft_true = min(0.995, max(0.005, float(soft_true)))
                kl = _safe_kl_bernoulli(soft_true, s_prob) if s_prob is not None else 0.0
                if s_prob is not None:
                    kl_values.append(kl)

                sample_weight = 1.35 if has_gold else 1.0
                if is_pos:
                    positives.append({
                        "question": qkey,
                        "kind": "noul",
                        "term_id": tid,
                        "slug": tslug,
                        "soft_prob": round(soft_true, 4),
                    })
                    if s_prob is not None and s_prob < 0.5:
                        sample_weight = round(1.5 + min(2.0, max(0.25, kl)), 4)
                elif s_prob is not None and s_prob >= 0.5:
                    div_w = round(max(0.1, kl), 4)
                    sample_weight = round(1.3 + min(2.0, div_w), 4)
                    hard_negatives.append({
                        "question": qkey,
                        "kind": "noul_false_positive",
                        "term_id": tid,
                        "slug": tslug,
                        "student_prob": round(s_prob, 4),
                        "teacher_prob": round(t_prob, 4) if t_prob is not None else 0.0,
                        "divergence_weight": div_w,
                    })
                question_targets[qkey] = {
                    "type": "noul",
                    "target": [round(1.0 - soft_true, 5), round(soft_true, 5)],
                    "label": 1 if is_pos else 0,
                    "weight": sample_weight,
                }
            elif slot.kind == "choice":
                t_probs = t_ans.get("probabilities") or {}
                s_probs = s_ans.get("probabilities") or {}
                kl = _safe_kl_categorical(t_probs, s_probs) if (t_probs and s_probs) else 0.0
                if t_probs and s_probs:
                    kl_values.append(kl)

                chosen_opt = None
                if has_gold:
                    for opt_key, tid in slot.term_ids.items():
                        if tid in gold_set:
                            chosen_opt = opt_key
                            break
                if chosen_opt is None and t_ans.get("choice") in slot.term_ids:
                    chosen_opt = t_ans["choice"]

                opt_keys = list((q_def.get("criteria") or slot.term_ids).keys())
                sample_weight = 1.4 if has_gold else 1.0
                if chosen_opt and chosen_opt in slot.term_ids:
                    pos_tid = slot.term_ids[chosen_opt]
                    positives.append({
                        "question": qkey,
                        "kind": "choice",
                        "option": chosen_opt,
                        "term_id": pos_tid,
                        "slug": (slot.slugs or {}).get(pos_tid, chosen_opt),
                        "soft_prob": round(float(t_probs.get(chosen_opt, t_ans.get("confidence") or 1.0)), 4),
                    })
                    stu_choice = s_ans.get("choice")
                    if stu_choice and stu_choice != chosen_opt and stu_choice in slot.term_ids:
                        neg_tid = slot.term_ids[stu_choice]
                        div_w = round(max(0.25, kl), 4)
                        sample_weight = round(1.5 + min(2.0, div_w), 4)
                        hard_negatives.append({
                            "question": qkey,
                            "kind": "xor_sibling_confusion",
                            "wrong_option": stu_choice,
                            "correct_option": chosen_opt,
                            "term_id": neg_tid,
                            "slug": (slot.slugs or {}).get(neg_tid, stu_choice),
                            "student_prob": round(float(s_probs.get(stu_choice, s_ans.get("confidence") or 0.5)), 4),
                            "divergence_weight": div_w,
                        })

                if opt_keys and (chosen_opt in opt_keys or t_probs):
                    raw_dist = []
                    has_gold_in_branch = has_gold and any(slot.term_ids.get(ok) in gold_set for ok in opt_keys)
                    for ok in opt_keys:
                        tp_val = float(t_probs.get(ok, 0.0)) if t_probs else (1.0 if ok == chosen_opt else 0.0)
                        val = (0.80 + 0.20 * tp_val) if (has_gold_in_branch and chosen_opt == ok) else (0.20 * tp_val if has_gold_in_branch else tp_val)
                        raw_dist.append(max(1e-4, val))
                    norm_s = sum(raw_dist) or 1.0
                    dist = [round(v / norm_s, 5) for v in raw_dist]
                    question_targets[qkey] = {
                        "type": "choice",
                        "options": opt_keys,
                        "target": dist,
                        "label": int(max(range(len(dist)), key=dist.__getitem__)),
                        "weight": sample_weight,
                    }
            elif slot.kind == "choice_multi":
                t_probs = t_ans.get("probabilities") or {}
                opt_keys = list((q_def.get("criteria") or slot.term_ids).keys())
                n_opts = len(opt_keys)
                if n_opts < 2:
                    continue
                gold_opts = [ok for ok in opt_keys if slot.term_ids.get(ok) in gold_set] if has_gold else []
                gold_indices = [idx for idx, ok in enumerate(opt_keys) if ok in gold_opts]
                if has_gold and gold_opts:
                    k_sel = len(gold_opts)
                    pos_mass = (1.0 / n_opts) if k_sel >= n_opts else (0.94 / k_sel)
                    neg_mass = 0.0 if k_sel >= n_opts else (0.06 / max(1, n_opts - k_sel))
                    raw_dist = []
                    for ok in opt_keys:
                        base_v = pos_mass if ok in gold_opts else neg_mass
                        if t_probs:
                            base_v = 0.85 * base_v + 0.15 * float(t_probs.get(ok, 0.0))
                        raw_dist.append(max(1e-4, base_v))
                    norm_s = sum(raw_dist) or 1.0
                    dist = [round(v / norm_s, 5) for v in raw_dist]
                    question_targets[qkey] = {
                        "type": "choice",
                        "multi_hot": True,
                        "gold_labels": gold_indices,
                        "allow_empty": bool(slot.allow_empty),
                        "options": opt_keys,
                        "target": dist,
                        "label": int(max(gold_indices, key=lambda idx: dist[idx])),
                        "weight": 1.6,
                    }
                elif has_gold and slot.allow_empty:
                    question_targets[qkey] = {
                        "type": "choice",
                        "multi_hot": True,
                        "gold_labels": [],
                        "allow_empty": True,
                        "options": opt_keys,
                        "target": [round(1.0 / n_opts, 5) for _ in range(n_opts)],
                        "label": 0,
                        "weight": 0.65,
                    }

        # Merge any explicit `tr.gold_answers` (e.g. 4-class HPO polarity `hyb_pol_*` or `ped_*` `noul`
        # questions attached alongside `gold_terms`) so task-specific questions are never dropped.
        explicit_ga = getattr(tr, "gold_answers", None) or {}
        if explicit_ga and tr.questions:
            extra_qt, extra_pos = _extract_explicit_gold_answer_targets(explicit_ga, dict(tr.questions))
            for qk, qt_val in extra_qt.items():
                if qk not in question_targets and qk in tr.questions:
                    questions_out[qk] = tr.questions[qk]
                    question_targets[qk] = qt_val
            if extra_pos:
                existing_pos_q = {p.get("question") for p in positives}
                for ep in extra_pos:
                    if ep.get("question") not in existing_pos_q:
                        positives.append(ep)

        if not question_targets:
            continue

        exported_by_kind[tk] = exported_by_kind.get(tk, 0) + 1
        target_rt = getattr(tr, "gold_routing_target", "") or ""
        records.append({
            "trace_id": tr.pk,
            "trace_kind": tk,
            "track": str((getattr(tr, "gold_meta", None) or {}).get("track") or f"{tk}_taxonomy"),
            "entity_id": tr.entity_id,
            "status": "active" if getattr(real_ent, "active", True) else "inactive",
            "term_tree_version": tr.term_tree_version,
            "label_source": f"gold:{tk}" if has_gold else f"silver:{tr.teacher_backend or 'unknown'}",
            "teacher_backend": tr.teacher_backend,
            "student_backend": tr.student_backend,
            "agreement": tr.agreement,
            "mean_kl": round(sum(kl_values) / len(kl_values), 4) if kl_values else None,
            "anchor": state,
            "questions": {k: questions_out[k] for k in question_targets if k in questions_out},
            "question_targets": question_targets,
            "positives": positives,
            "hard_negatives": hard_negatives,
            "target_routing": target_rt,
            "target_layout": target_rt,
        })

    for tr in answer_only_traces:
        rec = _export_gold_answers_trace(tr)
        if rec is not None:
            if int(tr.pk) > max_gold_id:
                max_gold_id = int(tr.pk)
            tk = rec["trace_kind"]
            exported_by_kind[tk] = exported_by_kind.get(tk, 0) + 1
            records.append(rec)

    jsonl = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    summary = shadow_summary()
    summary["exported_records"] = len(records)
    summary["exported_by_kind"] = exported_by_kind
    summary["max_gold_trace_id"] = max_gold_id
    summary["total_hard_negatives"] = sum(len(r["hard_negatives"]) for r in records)
    return {
        "summary": summary,
        "records": records,
        "jsonl": jsonl,
    }
