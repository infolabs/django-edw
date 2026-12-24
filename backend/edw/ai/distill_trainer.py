"""Isolated GPU Continuous Distillation Trainer for `django-edw` (`edw.ai`).

Launched in the background by `edw-ai-worker` when an `AIJob(kind='distill_train')`
is claimed. Supports declarative domain `replay_tracks` (`[{'track': '...', 'share': 0.28}]`)
so editorial, medical/HPO, citizen-appeal, and B2B catalog portals prevent catastrophic
forgetting while fine-tuning `Laya S1` (`EagerBeager/laya-edw-s1`), exporting verified FP32
& QInt8 ONNX artifacts, and registering with `RegressionGate`.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import shutil
import socket
import time
from typing import Any

if __package__:
    from .protocol import canonicalize_s1_payload
    from .pull_worker import (
        _http_json,
        compute_file_sha256,
        compute_onnx_sha256,
        configure_http_transport,
        prepare_torch_cuda_environment,
        resolve_ai_api_base,
    )
else:
    import sys as _sys

    _pkg_root = str(Path(__file__).resolve().parents[2])
    if _pkg_root not in _sys.path:
        _sys.path.insert(0, _pkg_root)
    from edw.ai.protocol import canonicalize_s1_payload
    from edw.ai.pull_worker import (
        _http_json,
        compute_file_sha256,
        compute_onnx_sha256,
        configure_http_transport,
        prepare_torch_cuda_environment,
        resolve_ai_api_base,
    )

INPUTS = ["input_ids", "attention_mask", "marker_pos", "marker_mask", "qtype"]
CLINICAL_POLARITY_OPTIONS = ("present", "absent", "family_or_history", "not_applicable")


def load_records(jsonl_path: str) -> list[dict[str, Any]]:
    recs = []
    with open(jsonl_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                recs.append(json.loads(line))
    return recs


def _record_minority_stratum(rec: dict[str, Any]) -> str:
    tmap = rec.get("question_targets")
    if isinstance(tmap, dict):
        has_abs = False
        has_fam = False
        has_na = False
        for qt in tmap.values():
            if not isinstance(qt, dict):
                continue
            opts = qt.get("options")
            if isinstance(opts, list) and tuple(str(o) for o in opts) == CLINICAL_POLARITY_OPTIONS:
                lbl = int(qt.get("label", -1))
                if lbl == 1:
                    has_abs = True
                elif lbl == 2:
                    has_fam = True
                elif lbl == 3:
                    has_na = True
        if has_abs:
            return "0_clin_absent"
        if has_fam:
            return "1_clin_family"
        if has_na:
            return "2_clin_not_applicable"
    return f"9_{str(rec.get('track') or 'default')}"


def stratified_split(records: list[dict[str, Any]], *, test_modulo: int = 10) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministic globally entity-disjoint stratified split into train and frozen held-out test set."""
    import hashlib

    entity_strata: dict[int, str] = {}
    no_entity_by_stratum: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        stratum = _record_minority_stratum(r)
        eid = int(r.get("entity_id") or 0)
        if eid > 0:
            prev = entity_strata.get(eid)
            if prev is None or stratum < prev:
                entity_strata[eid] = stratum
        else:
            no_entity_by_stratum[stratum].append(r)

    eids_by_stratum: dict[str, list[int]] = defaultdict(list)
    for eid, stratum in entity_strata.items():
        eids_by_stratum[stratum].append(eid)

    global_test_eids: set[int] = set()
    for _st, eids in sorted(eids_by_stratum.items()):
        ordered = sorted(
            eids,
            key=lambda x: hashlib.sha256(f"edw-split:{x}".encode("utf-8")).hexdigest(),
        )
        if len(ordered) >= test_modulo:
            for idx, eid in enumerate(ordered):
                if idx % test_modulo == (test_modulo - 1):
                    global_test_eids.add(eid)
        elif len(ordered) >= 3:
            global_test_eids.add(ordered[-1])

    train_out: list[dict[str, Any]] = []
    test_out: list[dict[str, Any]] = []
    for r in records:
        eid = int(r.get("entity_id") or 0)
        if eid > 0:
            if eid in global_test_eids:
                test_out.append(r)
            else:
                train_out.append(r)

    for _st, bucket in sorted(no_entity_by_stratum.items()):
        for idx, rec in enumerate(bucket):
            if idx % test_modulo == (test_modulo - 1):
                test_out.append(rec)
            else:
                train_out.append(rec)

    return train_out, test_out


def sample_experience_replay(
    train_pool: list[dict[str, Any]],
    *,
    limit: int = 720,
    seed: int = 42,
    replay_tracks: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Sample experience-replay mix honoring declarative `replay_tracks` shares."""
    import random

    if len(train_pool) <= limit:
        return list(train_pool)

    rng = random.Random(seed)
    by_track: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in train_pool:
        by_track[str(r.get("track") or "default")].append(r)

    sampled: list[dict[str, Any]] = []
    pinned_tracks: set[str] = set()
    for spec in replay_tracks or []:
        if not isinstance(spec, dict):
            continue
        t_name = str(spec.get("track") or "").strip()
        share = float(spec.get("share") or 0.0)
        if not t_name or share <= 0.0 or t_name not in by_track:
            continue
        pinned_tracks.add(t_name)
        pool = by_track[t_name]
        quota = min(len(pool), max(1, int(round(limit * min(0.85, share)))))
        idxs = sorted(rng.sample(range(len(pool)), quota))
        sampled.extend(pool[int(i)] for i in idxs)

    other_pool = [r for r in train_pool if str(r.get("track") or "default") not in pinned_tracks]
    rem = max(0, limit - len(sampled))
    if rem > 0 and other_pool:
        take = min(len(other_pool), rem)
        idxs = sorted(rng.sample(range(len(other_pool)), take))
        sampled.extend(other_pool[int(i)] for i in idxs)
    return sampled


def prepare_distillation_splits(
    portal_records: list[dict[str, Any]],
    replay_records: list[dict[str, Any]],
    *,
    train_only_replay: bool = False,
    replay_limit: int = 720,
    replay_tracks: list[dict[str, Any]] | None = None,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Prepare `(portal_train, replay_sample, held_out_test, held_out_is_pure_portal_gold)`.

    When `train_only_replay=True` and `portal_records` is non-empty, `held_out_test` is carved
    exclusively from real `portal_records` via entity-disjoint `stratified_split`, while synthetic
    or external `replay_records` stay 100% in training so `RegressionGate` can never be gamed on
    template patterns and `portal_gold` evaluation has zero train-to-test leakage.
    """
    if replay_records and not (train_only_replay and portal_records):
        replay_train, held_out_test = stratified_split(replay_records)
        replay_sample = sample_experience_replay(
            replay_train,
            limit=replay_limit,
            seed=seed,
            replay_tracks=replay_tracks,
        )
        portal_train = list(portal_records)
        if len(portal_records) >= 10:
            p_tr, p_ho = stratified_split(portal_records)
            if p_tr and p_ho:
                portal_train = p_tr
        return portal_train, replay_sample, held_out_test, False

    if portal_records:
        portal_train, held_out_test = stratified_split(portal_records)
    else:
        portal_train, held_out_test = [], []

    replay_sample = (
        sample_experience_replay(
            replay_records,
            limit=replay_limit,
            seed=seed,
            replay_tracks=replay_tracks,
        )
        if replay_records
        else []
    )
    return portal_train, replay_sample, held_out_test, bool(portal_records)


def build_items(
    tok,
    records: list[dict[str, Any]],
    *,
    max_len: int = 1024,
    head_max_len: int = 256,
    weight_multiplier: float = 1.0,
) -> list[dict[str, Any]]:
    from laya.common import QTYPES, build_sequence, render_options
    from laya.onnx_agent import ONNXAgent

    items = []
    for rec in records:
        state, qmap = canonicalize_s1_payload(rec["anchor"], rec["questions"])
        tmap = rec["question_targets"]
        track = str(rec.get("track") or "taxonomy_core")
        for qkey, qt in tmap.items():
            qdef = qmap.get(qkey)
            if not qdef:
                continue
            q_cp = dict(qdef)
            q_int = ONNXAgent._to_internal(q_cp)
            seq, markers = build_sequence(tok, state, q_int, max_len=max_len, head_max_len=head_max_len)
            raw_target = [float(x) for x in qt["target"]]
            lbl = int(qt["label"])
            gold_labels = [int(x) for x in qt["gold_labels"]] if isinstance(qt.get("gold_labels"), list) else None
            q_opts = qt.get("options") if isinstance(qt.get("options"), list) else None

            # Guarantee 1:1 alignment between marker index (`q_cp["criteria"]`) and target index (`qt["options"]`)
            if (
                q_int["t"] == "choice"
                and isinstance(q_cp.get("criteria"), dict)
                and q_opts is not None
                and len(q_opts) == len(raw_target)
            ):
                canon_opts = list(q_cp["criteria"].keys())
                if [str(o) for o in q_opts] != [str(o) for o in canon_opts] and set(map(str, q_opts)) == set(map(str, canon_opts)):
                    src_idx = {str(o): i for i, o in enumerate(q_opts)}
                    raw_target = [raw_target[src_idx[str(co)]] for co in canon_opts]
                    lbl_key = str(q_opts[lbl]) if 0 <= lbl < len(q_opts) else str(canon_opts[0])
                    lbl = [str(co) for co in canon_opts].index(lbl_key)
                    if gold_labels is not None:
                        gold_keys = {str(q_opts[g]) for g in gold_labels if 0 <= g < len(q_opts)}
                        gold_labels = [i for i, co in enumerate(canon_opts) if str(co) in gold_keys]
                    q_opts = canon_opts

            if len(markers) != len(render_options(q_int)) or len(raw_target) != len(markers):
                continue
            base_w = float(qt.get("weight", 1.0))
            is_multi_hot = bool(qt.get("multi_hot"))

            if q_int["t"] == "noul":
                if lbl == 1:
                    target = [0.02, 0.98]
                    weight = 2.6 * max(1.0, min(2.0, base_w))
                else:
                    target = [0.98, 0.02]
                    weight = min(1.5, base_w)
            elif q_int["t"] == "choice":
                k_opts = len(raw_target)
                if is_multi_hot:
                    s_norm = sum(raw_target) or 1.0
                    target = [v / s_norm for v in raw_target]
                    weight = 1.7 * max(0.6, min(2.2, base_w))
                else:
                    smooth_eps = 0.09
                    sharp = [
                        (1.0 - smooth_eps) * (0.92 * (1.0 if idx == lbl else 0.0) + 0.08 * float(raw_target[idx]))
                        + (smooth_eps / max(1, k_opts))
                        for idx in range(k_opts)
                    ]
                    s_norm = sum(sharp) or 1.0
                    target = [v / s_norm for v in sharp]
                    weight = 1.9 * max(1.0, min(2.0, base_w))
            else:
                s_norm = sum(raw_target) or 1.0
                target = [v / s_norm for v in raw_target]
                weight = 1.0

            q_opts = q_opts if isinstance(q_opts, list) else (qt.get("options") if isinstance(qt.get("options"), list) else None)
            is_clin_pol = bool(
                q_int["t"] == "choice"
                and q_opts is not None
                and tuple(str(o) for o in q_opts) == CLINICAL_POLARITY_OPTIONS
                and not is_multi_hot
            )
            if is_clin_pol and lbl in (1, 2):
                # Mild class-balance boost for minority clinical negation (`absent`) & `family_or_history`
                weight = round(weight * 1.45, 4)

            items.append({
                "ids": seq,
                "markers": markers,
                "qtype": QTYPES[q_int["t"]],
                "qtype_str": q_int["t"],
                "target": target,
                "label": lbl,
                "multi_hot": is_multi_hot,
                "gold_labels": gold_labels,
                "clinical_polarity": is_clin_pol,
                "weight": round(weight * weight_multiplier, 4),
                "entity_id": rec.get("entity_id", 0),
                "track": track,
                "qkey": qkey,
            })
    return items


def balance_clinical_polarity_train_items(
    items: list[dict[str, Any]],
    *,
    max_majority_per_entity_track: int = 2,
    max_doc_present_per_entity: int | None = None,
    max_not_applicable_per_entity: int | None = None,
    max_minority_oversample: int = 12,
    minority_target_ratio: float = 0.75,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Balance 4-class clinical HPO polarity items in the training split only.

    Caps redundant majority (`present` / `not_applicable`) items per `(entity_id, label)` across
    all tracks so verbose epicrises do not drown minority classes, and deterministically oversamples
    rare clinician-verified `absent` and `family_or_history` items to near-parity so every gradient
    accumulation step sees all 4 classes. Held-out evaluation items MUST NOT be passed here.
    """
    import random

    clin_items = [it for it in items if it.get("clinical_polarity")]
    if not clin_items:
        return items
    other_items = [it for it in items if not it.get("clinical_polarity")]

    rng = random.Random(seed)
    maj_buckets: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    min_by_cls: dict[int, list[dict[str, Any]]] = {1: [], 2: []}

    for it in clin_items:
        lbl = int(it["label"])
        if lbl in (1, 2):
            min_by_cls[lbl].append(it)
        else:
            key = (int(it.get("entity_id") or 0), lbl)
            maj_buckets[key].append(it)

    na_cap = max_majority_per_entity_track if max_not_applicable_per_entity is None else max(1, int(max_not_applicable_per_entity))
    kept_by_cls: dict[int, list[dict[str, Any]]] = {0: [], 1: list(min_by_cls[1]), 2: list(min_by_cls[2]), 3: []}
    for (_eid, lbl), bucket in sorted(maj_buckets.items()):
        if lbl == 0 and max_doc_present_per_entity is not None:
            win_sub = [x for x in bucket if "span_polarity" in str(x.get("track") or "")]
            doc_sub = [x for x in bucket if "span_polarity" not in str(x.get("track") or "")]
            if len(win_sub) <= max_majority_per_entity_track:
                kept_by_cls[0].extend(win_sub)
            else:
                idxs_w = sorted(rng.sample(range(len(win_sub)), max_majority_per_entity_track))
                kept_by_cls[0].extend(win_sub[i] for i in idxs_w)
            doc_cap = max(1, int(max_doc_present_per_entity))
            if len(doc_sub) <= doc_cap:
                kept_by_cls[0].extend(doc_sub)
            else:
                idxs_d = sorted(rng.sample(range(len(doc_sub)), doc_cap))
                kept_by_cls[0].extend(doc_sub[i] for i in idxs_d)
            continue
        cls_cap = na_cap if lbl == 3 else max_majority_per_entity_track
        if len(bucket) <= cls_cap:
            kept_by_cls[lbl].extend(bucket)
        else:
            # Prefer keeping at least one window item and one document item when both exist on the entity
            win_sub = [x for x in bucket if "span_polarity" in str(x.get("track") or "")]
            doc_sub = [x for x in bucket if "span_polarity" not in str(x.get("track") or "")]
            if win_sub and doc_sub and cls_cap >= 2:
                picked = [rng.choice(win_sub), rng.choice(doc_sub)]
                rem_pool = [x for x in bucket if x is not picked[0] and x is not picked[1]]
                need_more = cls_cap - 2
                if need_more > 0 and rem_pool:
                    picked.extend(rng.sample(rem_pool, min(need_more, len(rem_pool))))
                kept_by_cls[lbl].extend(picked)
            else:
                idxs = sorted(rng.sample(range(len(bucket)), cls_cap))
                kept_by_cls[lbl].extend(bucket[i] for i in idxs)

    maj_ref = max(len(kept_by_cls[0]), len(kept_by_cls[3]), 1)
    eff_ratio = max(0.05, min(float(minority_target_ratio), 1.25))
    target_min = max(1, int(round(eff_ratio * maj_ref)))

    balanced_clin: list[dict[str, Any]] = list(kept_by_cls[0]) + list(kept_by_cls[3])
    for c_lbl in (1, 2):
        pool = kept_by_cls[c_lbl]
        if not pool:
            continue
        desired = min(target_min, len(pool) * max_minority_oversample)
        if desired <= len(pool):
            balanced_clin.extend(pool)
        else:
            full_reps, rem = divmod(desired, len(pool))
            chosen = list(pool) * full_reps
            if rem > 0:
                extra_idxs = sorted(rng.sample(range(len(pool)), rem))
                chosen.extend(pool[i] for i in extra_idxs)
            norm_factor = (1.10 / 1.45) if full_reps >= 2 else 1.0
            for orig in chosen:
                cp = dict(orig)
                cp["weight"] = round(float(orig["weight"]) * norm_factor, 4)
                balanced_clin.append(cp)

    return other_items + balanced_clin


def evaluate_items_gpu(model, pad_id: int, items: list[dict[str, Any]], batch_size: int = 24) -> dict[str, Any]:
    import numpy as np
    import torch
    from laya.common import collate_items, ece_score

    if not items:
        return {}
    model.eval()
    buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "total": 0,
            "hits": 0,
            "choice_total": 0,
            "choice_hits": 0,
            "noul_tp": 0,
            "noul_fp": 0,
            "noul_fn": 0,
            "confs": [],
            "corrects": [],
        }
    )
    spam_tp = spam_fp = spam_fn = spam_tn = 0
    intent_hits = intent_total = 0
    pol_cm = [[0, 0, 0, 0] for _ in range(4)]
    pol_total = 0

    with torch.no_grad():
        for start in range(0, len(items), batch_size):
            batch_list = items[start : start + batch_size]
            collated = collate_items([batch_list], pad_id)
            input_ids = collated["input_ids"].cuda()
            attention_mask = collated["attention_mask"].cuda()
            marker_pos = collated["marker_pos"].cuda()
            marker_mask = collated["marker_mask"].cuda()
            qtype = collated["qtype"].cuda()

            with torch.autocast(device_type="cuda", dtype=torch.bfloat16):
                logits, _ = model(input_ids, attention_mask, marker_pos, marker_mask, qtype)
            probs = torch.softmax(logits.float(), dim=-1).cpu().numpy()
            masks = marker_mask.cpu().numpy()

            for row_idx, it in enumerate(batch_list):
                k_len = int(masks[row_idx].sum())
                p_vec = probs[row_idx, :k_len]
                lbl = int(it["label"])
                qt_str = it["qtype_str"]
                tr_name = str(it["track"])

                if qt_str == "noul":
                    p_true = float(p_vec[1]) if k_len >= 2 else 0.0
                    pred = 1 if p_true >= 0.5 else 0
                    hit = int(pred == lbl)
                    conf_v = max(p_true, 1.0 - p_true)
                elif qt_str == "choice":
                    pred = int(np.argmax(p_vec))
                    g_lbls = it.get("gold_labels")
                    if isinstance(g_lbls, list):
                        if len(g_lbls) > 0:
                            hit = int(pred in g_lbls)
                            conf_v = float(min(0.99, sum(float(p_vec[g]) for g in g_lbls if g < k_len)))
                        else:
                            max_p = float(np.max(p_vec)) if k_len > 0 else 0.0
                            thr = max(0.46, (1.0 / max(1, k_len)) * 2.2)
                            hit = int(max_p < thr)
                            conf_v = float(1.0 - max_p)
                    else:
                        hit = int(pred == lbl)
                        conf_v = float(p_vec[pred])
                else:
                    exp_score = float(sum(i * float(p_vec[i]) for i in range(k_len)))
                    ref_score = float(sum(i * float(it["target"][i]) for i in range(k_len)))
                    hit = int(abs(exp_score - ref_score) < 0.55)
                    conf_v = float(np.max(p_vec))
                    pred = int(round(exp_score))

                for bname in ("overall", tr_name):
                    b = buckets[bname]
                    b["total"] += 1
                    b["hits"] += hit
                    b["confs"].append(conf_v)
                    b["corrects"].append(float(hit))
                    if qt_str == "choice":
                        b["choice_total"] += 1
                        b["choice_hits"] += hit
                    elif qt_str == "noul":
                        if pred == 1 and lbl == 1:
                            b["noul_tp"] += 1
                        elif pred == 1 and lbl == 0:
                            b["noul_fp"] += 1
                        elif pred == 0 and lbl == 1:
                            b["noul_fn"] += 1

                if it.get("clinical_polarity") and 0 <= lbl < 4 and 0 <= int(pred) < 4:
                    pol_cm[lbl][int(pred)] += 1
                    pol_total += 1

                if tr_name == "form_triage_contrastive":
                    if it["qkey"] == "spam_class":
                        p_spam = 1.0 - float(p_vec[0])
                        is_spam_ref = lbl != 0
                        is_spam_pred = p_spam >= 0.50
                        if is_spam_pred and is_spam_ref:
                            spam_tp += 1
                        elif is_spam_pred and not is_spam_ref:
                            spam_fp += 1
                        elif not is_spam_pred and is_spam_ref:
                            spam_fn += 1
                        else:
                            spam_tn += 1
                    elif it["qkey"] == "intent":
                        intent_total += 1
                        intent_hits += hit

    out_metrics: dict[str, Any] = {}
    for bname, b in buckets.items():
        if b["total"] == 0:
            continue
        nd = 2 * b["noul_tp"] + b["noul_fp"] + b["noul_fn"]
        ece_v = ece_score(np.array(b["confs"], dtype=np.float64), np.array(b["corrects"], dtype=np.float64))
        out_metrics[bname] = {
            "question_items": b["total"],
            "agreement": round(b["hits"] / b["total"], 4),
            "choice_accuracy": round(b["choice_hits"] / max(1, b["choice_total"]), 4) if b["choice_total"] else None,
            "noul_f1": round((2 * b["noul_tp"]) / nd, 4) if nd else None,
            "ece": round(float(ece_v), 4) if not math.isnan(ece_v) else None,
        }

    sp_denom = 2 * spam_tp + spam_fp + spam_fn
    if (spam_tp + spam_fp + spam_fn + spam_tn) > 0:
        out_metrics["form_antispam_binary"] = {
            "spam_f1": round((2 * spam_tp) / sp_denom, 4) if sp_denom else 1.0,
            "false_positive_rate_on_legit": round(spam_fp / max(1, spam_fp + spam_tn), 4),
            "spam_recall": round(spam_tp / max(1, spam_tp + spam_fn), 4),
            "counts": {"tp": spam_tp, "fp": spam_fp, "fn": spam_fn, "tn": spam_tn},
            "intent_accuracy": round(intent_hits / max(1, intent_total), 4) if intent_total else None,
        }
    if pol_total > 0:
        pol_correct = sum(pol_cm[c][c] for c in range(4))
        class_f1s: list[float] = []
        per_class: dict[str, dict[str, Any]] = {}
        for c_idx, c_name in enumerate(CLINICAL_POLARITY_OPTIONS):
            sup = sum(pol_cm[c_idx])
            pred_cnt = sum(pol_cm[r][c_idx] for r in range(4))
            tp_c = pol_cm[c_idx][c_idx]
            prec_c = (tp_c / pred_cnt) if pred_cnt > 0 else 0.0
            rec_c = (tp_c / sup) if sup > 0 else 0.0
            f1_c = (2 * prec_c * rec_c / (prec_c + rec_c)) if (prec_c + rec_c) > 0 else 0.0
            if sup > 0:
                class_f1s.append(f1_c)
            per_class[c_name] = {
                "support": sup,
                "tp": tp_c,
                "precision": round(prec_c, 4),
                "recall": round(rec_c, 4),
                "f1": round(f1_c, 4),
            }
        sup_pres = sum(pol_cm[0])
        sup_abs = sum(pol_cm[1])
        pres_to_abs = pol_cm[0][1]
        abs_to_pres = pol_cm[1][0]
        flip_denom = sup_pres + sup_abs
        out_metrics["clinical_polarity"] = {
            "total_items": pol_total,
            "polarity_accuracy": round(pol_correct / pol_total, 4),
            "polarity_macro_f1": round(sum(class_f1s) / max(1, len(class_f1s)), 4),
            "negation_flip_rate": round((pres_to_abs + abs_to_pres) / max(1, flip_denom), 4),
            "false_positive_present_on_absent": round(abs_to_pres / max(1, sup_abs), 4) if sup_abs > 0 else 0.0,
            "per_class": per_class,
        }
    return out_metrics


def save_finetuned_checkpoint(agent, base_ckpt: str, out_ckpt: str, train_meta: dict[str, Any]) -> None:
    from safetensors.torch import save_file as save_safetensors

    out = Path(out_ckpt)
    out.mkdir(parents=True, exist_ok=True)
    base = Path(base_ckpt).resolve()
    for sub in ("tokenizer", "encoder"):
        src = base / sub
        dst = out / sub
        if dst.exists() or dst.is_symlink():
            if dst.is_symlink() or dst.is_file():
                dst.unlink()
            else:
                shutil.rmtree(dst)
        shutil.copytree(src, dst)

    cfg = dict(agent.cfg)
    tr_cfg = dict(cfg.get("training") or {})
    tr_cfg.update({"fine_tuned_from_checkpoint": True, "domain": "django_edw_continuous_distill", **train_meta})
    cfg["training"] = tr_cfg
    (out / "rl_agent_config.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    sd = {k: v.detach().cpu().contiguous() for k, v in agent.model.state_dict().items()}
    save_safetensors(sd, str(out / "model.safetensors"))


def export_and_quantize_onnx(ckpt_dir: str, out_dir: Path) -> dict[str, Any]:
    import numpy as np
    import onnx
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic
    import torch
    from laya.agent import Agent
    from laya.common import QTYPES, build_sequence, collate_items

    out_dir.mkdir(parents=True, exist_ok=True)
    fp32_path = out_dir / "laya_s1_fp32.onnx"
    quant_path = out_dir / "laya_s1_quant.onnx"
    for p in (fp32_path, Path(str(fp32_path) + ".data"), quant_path, Path(str(quant_path) + ".data")):
        if p.exists():
            p.unlink()

    agent = Agent(ckpt_dir, compile=False, device="cpu")
    model = agent.model.float().eval()
    tok = agent.tok
    q_probe = {
        "t": "choice",
        "ins": "Выбери категорию для объекта EDW",
        "crit": {"cat_a": "Категория А", "cat_b": "Категория Б", "cat_c": "Категория В"},
    }

    def batch_for(texts):
        items = []
        for s in texts:
            seq, mk = build_sequence(tok, s, q_probe, 384, 144)
            items.append({"ids": seq, "markers": mk, "qtype": QTYPES[q_probe["t"]]})
        b = collate_items([items], tok.pad_token_id)
        return tuple(b[k] for k in ("input_ids", "attention_mask", "marker_pos", "marker_mask", "qtype"))

    example = batch_for([
        {"title": "Семантическое хранилище EDW", "text": "Нейро-символьная классификация терминов"},
        {"title": "Клинический осмотр и маршрутизация " * 14, "text": "Оценка признаков и категорий онтологии"},
    ])
    B = torch.export.Dim("batch", max=64)
    L = torch.export.Dim("seq", min=8, max=8192)
    K = torch.export.Dim("markers", max=255)
    t0 = time.time()
    with torch.no_grad():
        prog = torch.onnx.export(
            model,
            example,
            dynamo=True,
            opset_version=18,
            input_names=INPUTS,
            output_names=["logits", "act_logits"],
            dynamic_shapes=({0: B, 1: L}, {0: B, 1: L}, {0: B, 1: K}, {0: B, 1: K}, {0: B}),
        )
    prog.optimize()
    prog.save(str(fp32_path), external_data=True)
    export_sec = round(time.time() - t0, 2)

    sess_fp32 = ort.InferenceSession(str(fp32_path), providers=["CPUExecutionProvider"])
    ins = batch_for([{"title": "Проверка экспорта ONNX", "text": "Контроль расхождения логитов"}])
    with torch.no_grad():
        ref = model(*ins)[0].numpy()
    got = sess_fp32.run(["logits"], {n: t.numpy() for n, t in zip(INPUTS, ins)})[0]
    max_diff = float(np.abs(ref - got)[ins[3].numpy()].max())
    del sess_fp32, model, agent

    proto = onnx.load(str(fp32_path), load_external_data=False)
    del proto.graph.value_info[:]
    onnx.save(proto, str(fp32_path))

    t1 = time.time()
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(quant_path),
        op_types_to_quantize=["MatMul", "Gemm"],
        weight_type=QuantType.QInt8,
        per_channel=False,
        extra_options={"DefaultTensorType": 1},
    )
    quant_sec = round(time.time() - t1, 2)

    def _sz(p: Path) -> float:
        tot = p.stat().st_size if p.exists() else 0
        dp = Path(str(p) + ".data")
        if dp.exists():
            tot += dp.stat().st_size
        return round(tot / (1024 * 1024), 2)

    fp32_sha = compute_onnx_sha256(str(fp32_path))
    return {
        "fp32_onnx": str(fp32_path),
        "quant_onnx": str(quant_path),
        "fp32_sha256": fp32_sha,
        "fp32_mb": _sz(fp32_path),
        "quant_mb": _sz(quant_path),
        "export_sec": export_sec,
        "quantize_sec": quant_sec,
        "max_logit_diff": round(max_diff, 6),
    }


def benchmark_onnx_cpu(
    ckpt_dir: str,
    onnx_path: str,
    test_recs: list[dict[str, Any]],
    threads: int = 4,
    *,
    quant_onnx_path: str = "",
) -> dict[str, Any]:
    import numpy as np
    import onnxruntime as ort
    from laya.onnx_agent import ONNXAgent

    eff_onnx = quant_onnx_path if (quant_onnx_path and os.path.isfile(quant_onnx_path)) else onnx_path
    eff_threads = max(1, min(int(threads or 8), min(12, os.cpu_count() or 4)))
    agent = ONNXAgent(ckpt_dir, onnx_path=eff_onnx)
    so = ort.SessionOptions()
    so.intra_op_num_threads = eff_threads
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    agent.session = ort.InferenceSession(eff_onnx, so, providers=["CPUExecutionProvider"])

    def _short_probe(rec: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any]] | None:
        c_state, c_qmap = canonicalize_s1_payload(rec["anchor"], rec.get("questions") or {})
        if not c_qmap:
            return None
        short_state = {
            "title": str(c_state.get("title") or "")[:80],
            "subtitle": "",
            "lead": "",
            "text": str(c_state.get("lead") or c_state.get("text") or "")[:140],
        }
        chosen_qk = next((k for k, v in c_qmap.items() if v.get("type") == "noul"), next(iter(c_qmap)))
        q_raw = dict(c_qmap[chosen_qk])
        if isinstance(q_raw.get("criteria"), dict):
            q_raw["criteria"] = {str(ck): str(cv)[:36] for ck, cv in list(q_raw["criteria"].items())[:4]}
        return short_state, {chosen_qk: q_raw}

    sample_recs = test_recs[:30]
    for warm_rec in sample_recs[:4]:
        probe = _short_probe(warm_rec)
        if probe is not None:
            agent.system_one(probe[0], probe[1], max_len=128, head_max_len=64)

    q_lats: list[float] = []
    long_q_lats: list[float] = []
    doc_lats: list[float] = []
    for rec in sample_recs:
        probe = _short_probe(rec)
        if probe is None:
            continue
        t0 = time.perf_counter()
        agent.system_one(probe[0], probe[1], max_len=128, head_max_len=64)
        q_lats.append((time.perf_counter() - t0) * 1000.0)
    for rec in sample_recs[:10]:
        c_state, c_qmap = canonicalize_s1_payload(rec["anchor"], rec.get("questions") or {})
        if not c_qmap:
            continue
        first_qk = next(iter(c_qmap))
        t_lq = time.perf_counter()
        agent.system_one(c_state, {first_qk: c_qmap[first_qk]}, max_len=384, head_max_len=144)
        long_q_lats.append((time.perf_counter() - t_lq) * 1000.0)
    for rec in sample_recs[:6]:
        c_state, c_qmap = canonicalize_s1_payload(rec["anchor"], rec.get("questions") or {})
        if not c_qmap:
            continue
        t1 = time.perf_counter()
        agent.system_one(c_state, c_qmap, max_len=384, head_max_len=144)
        doc_lats.append((time.perf_counter() - t1) * 1000.0)

    arr = np.array(q_lats) if q_lats else np.array([0.0])
    long_arr = np.array(long_q_lats) if long_q_lats else np.array([0.0])
    doc_arr = np.array(doc_lats) if doc_lats else np.array([0.0])
    return {
        "sample_docs": len(q_lats),
        "onnx_variant": "int8_quant" if (quant_onnx_path and eff_onnx == quant_onnx_path) else "fp32",
        "threads": eff_threads,
        "p50_ms": round(float(np.percentile(arr, 50)), 1),
        "p95_ms": round(float(np.percentile(arr, 95)), 1),
        "long_q_p50_ms": round(float(np.percentile(long_arr, 50)), 1),
        "long_q_p95_ms": round(float(np.percentile(long_arr, 95)), 1),
        "doc_p50_ms": round(float(np.percentile(doc_arr, 50)), 1),
        "doc_p95_ms": round(float(np.percentile(doc_arr, 95)), 1),
    }


def benchmark_torch_gpu(
    agent: Any,
    test_recs: list[dict[str, Any]],
    *,
    max_len: int = 1024,
    head_max_len: int = 256,
) -> dict[str, Any]:
    sample_recs = test_recs[:30]
    lats: list[float] = []
    for rec in sample_recs:
        c_state, q_pub_map = canonicalize_s1_payload(rec["anchor"], rec.get("questions") or {})
        if not q_pub_map:
            continue
        t0 = time.perf_counter()
        agent.system_one(c_state, q_pub_map, max_len=max_len, head_max_len=head_max_len)
        lats.append((time.perf_counter() - t0) * 1000.0)
    ordered = sorted(lats) if lats else [0.0]

    def _pct(p: float) -> float:
        pos = (len(ordered) - 1) * (p / 100.0)
        lo = int(math.floor(pos))
        hi = min(len(ordered) - 1, lo + 1)
        frac = pos - lo
        return ordered[lo] + frac * (ordered[hi] - ordered[lo])

    return {
        "sample_docs": len(lats),
        "p50_ms": round(_pct(50.0), 1),
        "p95_ms": round(_pct(95.0), 1),
    }


def run_distillation(args: argparse.Namespace) -> int:
    configure_http_transport(
        ca_cert=getattr(args, "ca_cert", ""),
        insecure_tls=bool(getattr(args, "insecure_tls", False)),
        host_header=getattr(args, "host_header", ""),
    )

    job_payload = json.loads(args.job_json or "{}")
    version_tag = str(args.version_tag or job_payload.get("version_tag") or "").strip()
    if not version_tag:
        raise ValueError("version_tag is required for distillation")

    ai_base = resolve_ai_api_base(args.site_url)
    is_legacy_pub = ai_base.endswith("/api/publisher/ai")
    bundle_path = "/distill/bundle/" if is_legacy_pub else "/worker/distill/bundle/"
    register_path = "/models/register/" if is_legacy_pub else "/worker/models/register/"

    auth_headers = {
        "Authorization": f"Bearer {args.token}",
        "X-Worker": args.worker_id,
    }

    def _report_failure(message: str, summary: dict[str, Any] | None = None) -> int:
        print(f"[edw-distill-trainer] ERROR ({version_tag}): {message}", flush=True)
        try:
            _http_json(
                f"{ai_base}{register_path}",
                method="POST",
                headers=auth_headers,
                payload={
                    "version_tag": version_tag,
                    "job_id": args.job_id or None,
                    "worker_id": args.worker_id,
                    "error": message,
                    "training_summary": summary or {},
                },
                timeout=30.0,
            )
        except Exception as exc:
            print(f"[edw-distill-trainer] register failure callback error: {exc}", flush=True)
        return 1

    try:
        import numpy as np
        import torch
        import torch.nn.functional as F
        from laya.agent import Agent
        from laya.common import collate_items, proper_reward

        t_start = time.time()
        prepare_torch_cuda_environment("cuda")
        if not torch.cuda.is_available():
            return _report_failure("CUDA GPU недоступен на вычислительном узле.")

        free_b, total_b = torch.cuda.mem_get_info()
        free_gb = free_b / (1024 ** 3)
        total_gb = total_b / (1024 ** 3)
        if free_gb < args.min_free_vram_gb:
            return _report_failure(
                f"Недостаточно свободной VRAM: свободно {free_gb:.2f} ГБ < {args.min_free_vram_gb:.2f} ГБ (всего {total_gb:.1f} ГБ)."
            )

        bundle_limit = max(500, int(job_payload.get("bundle_limit") or getattr(args, "bundle_limit", 10000) or 10000))
        bundle = _http_json(
            f"{ai_base}{bundle_path}?limit={bundle_limit}",
            headers=auth_headers,
            timeout=90.0,
        )
        portal_records = list(bundle.get("records") or [])
        gold_records = list(bundle.get("gold_records") or [])
        bundle_summary = bundle.get("summary") or {}
        active_meta = bundle.get("active_model") or {}

        base_ckpt = str(job_payload.get("base_ckpt") or active_meta.get("ckpt_path") or args.default_base_ckpt).strip()
        if not base_ckpt or not Path(base_ckpt).is_dir():
            base_ckpt = args.default_base_ckpt
        if not Path(base_ckpt).is_dir():
            return _report_failure(f"Базовый чекпоинт не найден на воркере: {base_ckpt}")

        replay_path_str = str(job_payload.get("replay_dataset") or args.replay_dataset or "").strip()
        train_only_replay = bool(getattr(args, "train_only_replay", False) or job_payload.get("train_only_replay"))
        replay_limit = int(job_payload.get("replay_limit") or args.replay_limit)
        replay_tracks = job_payload.get("replay_tracks") if isinstance(job_payload.get("replay_tracks"), list) else None
        all_replay = load_records(replay_path_str) if (replay_path_str and Path(replay_path_str).is_file()) else []
        portal_records, replay_sample, held_out_test, held_out_is_pure_portal_gold = prepare_distillation_splits(
            portal_records,
            all_replay,
            train_only_replay=train_only_replay,
            replay_limit=replay_limit,
            replay_tracks=replay_tracks,
            seed=42,
        )

        epochs = max(1, min(int(job_payload.get("epochs") or args.epochs), 6))
        eff_max_len = int(job_payload.get("max_len") or getattr(args, "max_len", 1024) or 1024)
        eff_head_max_len = int(job_payload.get("head_max_len") or getattr(args, "head_max_len", 256) or 256)
        eff_batch_size = int(job_payload.get("batch_size") or args.batch_size)
        eff_grad_accum = int(job_payload.get("grad_accum") or args.grad_accum)
        if free_gb < 12.0 and eff_batch_size > 4 and "batch_size" not in job_payload:
            # Unified Memory budget guard (e.g. NVIDIA GB10 sharing memory with sglang):
            # keep effective batch = 16 (`4 * 4`) so ~1,800 balanced items receive ~110 optimizer updates/epoch.
            eff_grad_accum = min(max(4, eff_grad_accum), 6)
            eff_batch_size = 4

        agent = Agent(base_ckpt, compile=False, device="cuda")
        tok = agent.tok
        pad_id = tok.pad_token_id
        model = agent.model

        replay_weight = float(job_payload.get("replay_weight_multiplier") or 1.0)
        replay_items = build_items(
            tok,
            replay_sample,
            max_len=eff_max_len,
            head_max_len=eff_head_max_len,
            weight_multiplier=replay_weight,
        )
        default_portal_w = 1.8 if (replay_items and train_only_replay) else (3.2 if replay_items else 1.0)
        portal_weight = float(job_payload.get("portal_weight_multiplier") or default_portal_w)
        portal_train_items = build_items(
            tok,
            portal_records,
            max_len=eff_max_len,
            head_max_len=eff_head_max_len,
            weight_multiplier=portal_weight,
        )
        raw_na_cap = job_payload.get("max_not_applicable_per_entity")
        raw_doc_pres_cap = job_payload.get("max_doc_present_per_entity")
        portal_train_items = balance_clinical_polarity_train_items(
            portal_train_items,
            max_majority_per_entity_track=int(job_payload.get("max_majority_per_entity_track") or 2),
            max_doc_present_per_entity=(int(raw_doc_pres_cap) if raw_doc_pres_cap is not None else (5 if train_only_replay else None)),
            max_not_applicable_per_entity=(int(raw_na_cap) if raw_na_cap is not None else (3 if train_only_replay else None)),
            max_minority_oversample=int(
                job_payload.get("max_minority_oversample") or (4 if train_only_replay else 12)
            ),
            minority_target_ratio=float(
                job_payload.get("minority_target_ratio") or (0.38 if train_only_replay else 0.75)
            ),
        )
        if held_out_is_pure_portal_gold:
            eval_gold_records = held_out_test
        elif gold_records and portal_records:
            train_eids = {int(r.get("entity_id") or 0) for r in portal_records if int(r.get("entity_id") or 0) > 0}
            disjoint_gold = [g for g in gold_records if int(g.get("entity_id") or 0) not in train_eids]
            eval_gold_records = disjoint_gold if disjoint_gold else gold_records
        else:
            eval_gold_records = gold_records
        portal_gold_items = build_items(tok, eval_gold_records, max_len=eff_max_len, head_max_len=eff_head_max_len, weight_multiplier=1.0)
        held_out_items = (
            portal_gold_items
            if (held_out_is_pure_portal_gold and portal_gold_items)
            else (build_items(tok, held_out_test, max_len=eff_max_len, head_max_len=eff_head_max_len, weight_multiplier=1.0) or portal_gold_items)
        )

        train_items = replay_items + portal_train_items
        if not train_items:
            return _report_failure("Пустой набор обучающих вопросов после сборки бандла.")

        eval_bs = min(16, max(4, eff_batch_size * 2))
        held_out_before = evaluate_items_gpu(model, pad_id, held_out_items, batch_size=eval_bs) if held_out_items else {}
        gold_before = (
            held_out_before.get("overall")
            if (portal_gold_items is held_out_items or eval_gold_records is held_out_test)
            else (evaluate_items_gpu(model, pad_id, portal_gold_items, batch_size=eval_bs).get("overall") if portal_gold_items else None)
        )

        for p in model.encoder.parameters():
            p.requires_grad = False
        enc_layers = None
        if hasattr(model.encoder, "encoder") and hasattr(model.encoder.encoder, "layer"):
            enc_layers = model.encoder.encoder.layer
        elif hasattr(model.encoder, "layers"):
            enc_layers = model.encoder.layers
        unfrozen_enc = []
        default_unfreeze = 2 if not replay_items else 14
        n_unfreeze = max(1, min(int(job_payload.get("unfreeze_layers") or default_unfreeze), 22))
        if enc_layers is not None:
            for layer in list(enc_layers)[-n_unfreeze:]:
                for p in layer.parameters():
                    p.requires_grad = True
                    unfrozen_enc.append(p)
        if hasattr(model.encoder, "encoder") and hasattr(model.encoder.encoder, "LayerNorm"):
            for p in model.encoder.encoder.LayerNorm.parameters():
                p.requires_grad = True
                unfrozen_enc.append(p)
        head_params = [p for n, p in model.named_parameters() if not n.startswith("encoder.") and p.requires_grad]

        default_lr_head = max(args.lr_head, 1.1e-4) if (not replay_items or train_only_replay) else args.lr_head
        default_lr_enc = max(args.lr_enc, 2.4e-5) if (not replay_items or train_only_replay) else args.lr_enc
        eff_lr_head = float(job_payload.get("lr_head") or default_lr_head)
        eff_lr_enc = float(job_payload.get("lr_enc") or default_lr_enc)
        optimizer = torch.optim.AdamW(
            [{"params": head_params, "lr": eff_lr_head}, {"params": unfrozen_enc, "lr": eff_lr_enc}],
            weight_decay=0.01,
        )
        rng = np.random.default_rng(42)
        micro_steps = math.ceil(len(train_items) / eff_batch_size)
        opt_steps = math.ceil(micro_steps / eff_grad_accum)
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizer, T_max=max(1, epochs * opt_steps), eta_min=eff_lr_enc * 0.15
        )

        low_unified_mem = free_gb < 16.0
        history = []
        peak_vram_mb = 0.0
        for ep in range(1, epochs + 1):
            model.train()
            order = rng.permutation(len(train_items))
            ep_loss = 0.0
            ep_steps = 0
            t_ep = time.time()
            optimizer.zero_grad(set_to_none=True)

            for m_idx, start in enumerate(range(0, len(order), eff_batch_size), start=1):
                b_idx = order[start : start + eff_batch_size]
                batch_list = [train_items[int(i)] for i in b_idx]
                collated = collate_items([batch_list], pad_id)
                weights = torch.tensor([it["weight"] for it in batch_list], dtype=torch.float32, device="cuda")

                input_ids = collated["input_ids"].cuda()
                attention_mask = collated["attention_mask"].cuda()
                marker_pos = collated["marker_pos"].cuda()
                marker_mask = collated["marker_mask"].cuda()
                qtype = collated["qtype"].cuda()
                target = collated["target"].cuda()
                labels = collated["label"].cuda()

                with torch.autocast(device_type="cuda", dtype=torch.bfloat16):
                    logits, act_logits = model(input_ids, attention_mask, marker_pos, marker_mask, qtype)

                logits_f = logits.float()
                q_probs = torch.softmax(logits_f, dim=-1)
                rew = proper_reward(q_probs, target, qtype, marker_mask)
                log_probs = torch.log_softmax(logits_f, dim=-1).masked_fill(~marker_mask, 0.0)
                ce = -(target * log_probs).sum(dim=-1)
                with torch.no_grad():
                    is_wrong = (logits_f.argmax(dim=-1) != labels).long()
                act_loss = F.cross_entropy(act_logits.float(), is_wrong, reduction="none")

                raw_loss = ((-rew + 0.35 * ce + 0.15 * act_loss) * weights).mean()
                (raw_loss / eff_grad_accum).backward()

                ep_loss += float(raw_loss.item())
                ep_steps += 1
                del logits, act_logits, logits_f, q_probs, rew, log_probs, ce, act_loss, raw_loss
                if m_idx % eff_grad_accum == 0 or (start + eff_batch_size >= len(order)):
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    optimizer.step()
                    scheduler.step()
                    optimizer.zero_grad(set_to_none=True)
                    if low_unified_mem and (m_idx % (eff_grad_accum * 10) == 0):
                        torch.cuda.empty_cache()

            peak_vram_mb = max(peak_vram_mb, round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1))
            if low_unified_mem:
                torch.cuda.empty_cache()
            ep_rec = {
                "epoch": ep,
                "loss": round(ep_loss / max(1, ep_steps), 4),
                "sec": round(time.time() - t_ep, 1),
                "peak_vram_mb": peak_vram_mb,
            }
            history.append(ep_rec)
            print(f"[edw-distill-trainer] ({version_tag}) epoch {ep}/{epochs}: {json.dumps(ep_rec)}", flush=True)

        torch.cuda.empty_cache()
        held_out_metrics = evaluate_items_gpu(model, pad_id, held_out_items, batch_size=eval_bs)
        gold_after = (
            held_out_metrics.get("overall")
            if (portal_gold_items is held_out_items or eval_gold_records is held_out_test)
            else (evaluate_items_gpu(model, pad_id, portal_gold_items, batch_size=eval_bs).get("overall") if portal_gold_items else None)
        )

        ver_root = Path(args.registry_dir) / version_tag
        out_ckpt = ver_root / "ckpt"
        out_onnx_dir = ver_root / "onnx"
        save_finetuned_checkpoint(
            agent,
            base_ckpt,
            str(out_ckpt),
            {
                "version_tag": version_tag,
                "parent_version": job_payload.get("parent_version") or active_meta.get("version_tag") or "",
                "epochs": epochs,
                "max_len": eff_max_len,
                "head_max_len": eff_head_max_len,
                "portal_records": len(portal_records),
                "gold_records": len(gold_records),
                "replay_docs": len(replay_sample),
            },
        )
        skip_onnx = bool(getattr(args, "skip_onnx_export", False) or job_payload.get("skip_onnx_export"))
        gpu_bench: dict[str, Any] = {}
        if skip_onnx:
            gpu_bench = benchmark_torch_gpu(
                agent,
                held_out_test or gold_records,
                max_len=eff_max_len,
                head_max_len=eff_head_max_len,
            )

        del model, agent, optimizer
        torch.cuda.empty_cache()

        if skip_onnx:
            st_file = out_ckpt / "model.safetensors"
            st_sha = compute_file_sha256(str(st_file))
            st_mb = round(st_file.stat().st_size / (1024 * 1024), 2)
            onnx_info = {
                "format": "safetensors_cuda_bf16",
                "fp32_onnx": "",
                "quant_onnx": "",
                "fp32_sha256": st_sha,
                "safetensors_sha256": st_sha,
                "fp32_mb": st_mb,
                "quant_mb": 0.0,
                "export_sec": 0.0,
                "quantize_sec": 0.0,
                "max_logit_diff": None,
            }
            cpu_bench = {}
        else:
            onnx_info = export_and_quantize_onnx(str(out_ckpt), out_onnx_dir)
            cpu_bench = benchmark_onnx_cpu(
                str(out_ckpt),
                onnx_info["fp32_onnx"],
                held_out_test or gold_records,
                threads=args.threads,
                quant_onnx_path=str(onnx_info.get("quant_onnx") or ""),
            )

        total_sec = round(time.time() - t_start, 1)
        combined_metrics = {
            **held_out_metrics,
            "held_out_before": held_out_before,
            "portal_gold": gold_after or {},
            "portal_gold_before": gold_before or {},
            "onnx_artifacts": onnx_info,
            "cpu_benchmark": cpu_bench,
            "gpu_benchmark": gpu_bench,
        }
        training_summary = {
            "portal_records": len(portal_records),
            "portal_gold_records": len(gold_records),
            "exported_by_kind": bundle_summary.get("exported_by_kind") or {},
            "replay_docs": len(replay_sample),
            "train_only_replay": train_only_replay,
            "held_out_is_pure_portal_gold": held_out_is_pure_portal_gold,
            "held_out_test_docs": len(held_out_test),
            "train_question_items": len(train_items),
            "held_out_question_items": len(held_out_items),
            "epochs": epochs,
            "history": history,
            "peak_vram_mb": peak_vram_mb,
            "elapsed_sec": total_sec,
        }
        manifest = {
            "version_tag": version_tag,
            "parent_version": job_payload.get("parent_version") or active_meta.get("version_tag") or "",
            "gate_profile": job_payload.get("gate_profile") or None,
            "job_id": args.job_id or None,
            "worker_id": args.worker_id,
            "ckpt_path": str(out_ckpt),
            "onnx_path": onnx_info["fp32_onnx"],
            "quant_onnx_path": onnx_info["quant_onnx"],
            "onnx_sha256": onnx_info["fp32_sha256"],
            "onnx_size_mb": onnx_info["fp32_mb"],
            "max_gold_trace_id": int(bundle_summary.get("max_gold_trace_id") or 0),
            "gold_traces_count": len(gold_records),
            "training_summary": training_summary,
            "metrics": combined_metrics,
        }
        (ver_root / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

        reg_resp = _http_json(
            f"{ai_base}{register_path}",
            method="POST",
            headers=auth_headers,
            payload=manifest,
            timeout=30.0,
        )
        print("[edw-distill-trainer] Registered:", json.dumps(reg_resp, ensure_ascii=False), flush=True)
        return 0
    except Exception as exc:
        return _report_failure(f"{type(exc).__name__}: {exc}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Isolated GPU Continuous Distillation Trainer for django-edw")
    p.add_argument(
        "--site-url",
        default=os.environ.get("EDW_AI_SITE_URL") or os.environ.get("EDW_PUBLISHER_SITE_URL", "http://127.0.0.1:8000"),
    )
    p.add_argument("--token", default=os.environ.get("AI_WORKER_TOKEN", ""))
    p.add_argument("--token-file", default=os.environ.get("AI_WORKER_TOKEN_FILE", ""))
    p.add_argument("--ca-cert", default=os.environ.get("EDW_AI_CA_CERT", ""))
    p.add_argument("--insecure-tls", action="store_true", default=False)
    p.add_argument("--host-header", default=os.environ.get("EDW_AI_HOST_HEADER", ""))
    p.add_argument("--worker-id", default=os.environ.get("AI_WORKER_ID", f"s1-worker-{socket.gethostname()}"))
    p.add_argument("--job-id", type=int, default=0)
    p.add_argument("--version-tag", default="")
    p.add_argument("--job-json", default="{}")
    p.add_argument(
        "--default-base-ckpt",
        default=os.environ.get("S1_BASE_CKPT", "/home/agent/.local/share/dsh-laya/ckpt-stage-c-s1"),
    )
    p.add_argument(
        "--replay-dataset",
        default=os.environ.get("S1_REPLAY_DATASET", "/home/agent/.local/share/dsh-laya/ft_stage_c/dataset_c2.jsonl"),
    )
    p.add_argument(
        "--registry-dir",
        default=os.environ.get("S1_REGISTRY_DIR", "/home/agent/.local/share/dsh-laya/registry"),
    )
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--replay-limit", type=int, default=720)
    p.add_argument(
        "--bundle-limit",
        type=int,
        default=int(os.environ.get("S1_BUNDLE_LIMIT", "10000") or "10000"),
    )
    p.add_argument(
        "--train-only-replay",
        action="store_true",
        default=str(os.environ.get("S1_TRAIN_ONLY_REPLAY", "")).lower() in ("1", "true", "yes"),
    )
    p.add_argument("--batch-size", type=int, default=12)
    p.add_argument("--grad-accum", type=int, default=4)
    p.add_argument("--lr-head", type=float, default=5e-5)
    p.add_argument("--lr-enc", type=float, default=1.2e-5)
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--max-len", type=int, default=int(os.environ.get("LAYA_MAX_LEN", "1024") or "1024"))
    p.add_argument("--head-max-len", type=int, default=int(os.environ.get("LAYA_HEAD_MAX_LEN", "256") or "256"))
    p.add_argument(
        "--skip-onnx-export",
        action="store_true",
        default=str(os.environ.get("S1_SKIP_ONNX_EXPORT", "")).lower() in ("1", "true", "yes"),
    )
    p.add_argument("--min-free-vram-gb", type=float, default=2.8)
    args = p.parse_args(argv)
    if not args.token and args.token_file:
        args.token = Path(args.token_file).read_text(encoding="utf-8").strip()
    if not args.token:
        raise SystemExit("error: AI_WORKER_TOKEN, --token, or --token-file is required")
    return run_distillation(args)


if __name__ == "__main__":
    raise SystemExit(main())
