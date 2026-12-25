"""S1 (`Laya`) Model Registry, pluggable `GateProfile` Regression Gate, Hot-Swap & Auto-Rollback."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
import time
from typing import Any, Callable

from django.db import transaction
from django.utils import timezone

from . import backends, conf
from .dataset import gold_trace_cursor_stats

log = logging.getLogger(__name__)

BASELINE_VERSION_TAG = "s1-edw-base"

BASE_GATE_THRESHOLDS: dict[str, float] = {
    "min_overall_choice_acc": 0.900,
    "max_overall_ece": 0.060,
    "min_overall_noul_f1": 0.720,
    "min_portal_gold_agreement": 0.750,
    "max_portal_gold_drop": 0.025,
    "max_onnx_logit_diff": 1e-3,
    "max_cpu_p95_ms": 95.0,
    "max_choice_acc_drop": 0.008,
    "max_ece_increase": 0.015,
}


@dataclass
class GateProfile:
    """Domain-specific RegressionGate check registered on top of `taxonomy_core`."""

    name: str
    description: str
    check_fn: Callable[[dict[str, Any], dict[str, Any], Any], tuple[list[str], dict[str, Any]]]


_GATE_PROFILES: dict[str, GateProfile] = {}


def register_gate_profile(
    name: str,
    check_fn: Callable[[dict[str, Any], dict[str, Any], Any], tuple[list[str], dict[str, Any]]],
    *,
    description: str = "",
) -> None:
    """Register or update a domain `GateProfile` (e.g. `publisher_full`, `clinical_mdm`)."""
    _GATE_PROFILES[str(name).strip()] = GateProfile(
        name=str(name).strip(),
        description=description,
        check_fn=check_fn,
    )


def get_gate_profile(name: str | None = None) -> GateProfile | None:
    eff = str(name or conf.ai("gate_profile") or "taxonomy_core").strip()
    return _GATE_PROFILES.get(eff)


def list_gate_profiles() -> list[str]:
    return sorted(_GATE_PROFILES.keys())


def _is_pure_portal_gold_eval(training_summary: dict[str, Any]) -> bool:
    if bool(training_summary.get("held_out_is_pure_portal_gold")):
        return True
    return (
        int(training_summary.get("replay_docs") or 0) == 0
        and int(training_summary.get("portal_gold_records") or 0) > 0
    )


def _taxonomy_core_gate(
    metrics: dict[str, Any],
    training_summary: dict[str, Any],
    baseline_artifact: Any = None,
) -> tuple[list[str], dict[str, Any]]:
    reasons: list[str] = []
    deltas: dict[str, Any] = {}

    overall = metrics.get("overall") or {}
    onnx_art = metrics.get("onnx_artifacts") or {}
    cpu_bench = metrics.get("cpu_benchmark") or {}
    portal_gold = metrics.get("portal_gold") or {}
    portal_gold_before = metrics.get("portal_gold_before") or {}

    if onnx_art.get("max_logit_diff") is not None:
        diff = float(onnx_art["max_logit_diff"])
        if diff > BASE_GATE_THRESHOLDS["max_onnx_logit_diff"]:
            reasons.append(
                f"Расхождение ONNX FP32 логитов {diff:.6f} превышает допуск {BASE_GATE_THRESHOLDS['max_onnx_logit_diff']}"
            )

    pure_portal_gold = _is_pure_portal_gold_eval(training_summary)
    min_choice_acc = 0.850 if pure_portal_gold else BASE_GATE_THRESHOLDS["min_overall_choice_acc"]
    choice_acc = overall.get("choice_accuracy")
    if choice_acc is None:
        reasons.append("Отсутствует метрика overall.choice_accuracy")
    elif float(choice_acc) < min_choice_acc:
        reasons.append(
            f"Точность Choice ({float(choice_acc):.4f}) ниже порога {min_choice_acc:.3f}"
        )

    ece_val = overall.get("ece")
    if ece_val is None:
        reasons.append("Отсутствует метрика калибровки overall.ece")
    elif float(ece_val) > BASE_GATE_THRESHOLDS["max_overall_ece"]:
        reasons.append(
            f"Ошибка калибровки ECE ({float(ece_val):.4f}) выше предела {BASE_GATE_THRESHOLDS['max_overall_ece']:.3f}"
        )

    noul_f1 = overall.get("noul_f1")
    if noul_f1 is not None and float(noul_f1) < BASE_GATE_THRESHOLDS["min_overall_noul_f1"]:
        reasons.append(
            f"Noul F1 ({float(noul_f1):.4f}) ниже порога {BASE_GATE_THRESHOLDS['min_overall_noul_f1']:.3f}"
        )

    gold_items = int(portal_gold.get("question_items") or 0)
    if gold_items >= 6 and portal_gold.get("agreement") is not None:
        pg_after = float(portal_gold["agreement"])
        if pg_after < BASE_GATE_THRESHOLDS["min_portal_gold_agreement"]:
            reasons.append(
                f"Согласие на эталонах Gold ({pg_after:.4f}, n={gold_items}) ниже порога "
                f"{BASE_GATE_THRESHOLDS['min_portal_gold_agreement']:.2f}"
            )
        if portal_gold_before.get("agreement") is not None:
            pg_before = float(portal_gold_before["agreement"])
            pg_delta = round(pg_after - pg_before, 4)
            deltas["portal_gold_agreement"] = pg_delta
            if pg_delta < -BASE_GATE_THRESHOLDS["max_portal_gold_drop"]:
                reasons.append(
                    f"Деградация на эталонах Gold ({pg_delta:+.4f}, было {pg_before:.4f}) "
                    f"превышает допуск -{BASE_GATE_THRESHOLDS['max_portal_gold_drop']:.3f}"
                )

    p95_ms = cpu_bench.get("p95_ms")
    if p95_ms is not None and float(p95_ms) > BASE_GATE_THRESHOLDS["max_cpu_p95_ms"]:
        reasons.append(
            f"Латентность CPU ONNX p95 ({float(p95_ms):.1f} мс) выше бюджета {BASE_GATE_THRESHOLDS['max_cpu_p95_ms']:.0f} мс"
        )

    paired_before = ((metrics.get("held_out_before") or {}).get("overall")) if isinstance(metrics.get("held_out_before"), dict) else None
    base_metrics = getattr(baseline_artifact, "metrics", None) if baseline_artifact is not None else None
    b_ov = (
        paired_before
        if (isinstance(paired_before, dict) and paired_before.get("choice_accuracy") is not None)
        else (base_metrics.get("overall") if isinstance(base_metrics, dict) else None)
    )
    if isinstance(b_ov, dict):
        if choice_acc is not None and b_ov.get("choice_accuracy") is not None:
            d_acc = round(float(choice_acc) - float(b_ov["choice_accuracy"]), 4)
            deltas["choice_accuracy"] = d_acc
            if d_acc < -BASE_GATE_THRESHOLDS["max_choice_acc_drop"]:
                reasons.append(
                    f"Просадка точности Choice к активному чемпиону ({d_acc:+.4f}) больше допуска -{BASE_GATE_THRESHOLDS['max_choice_acc_drop']:.3f}"
                )
        if ece_val is not None and b_ov.get("ece") is not None:
            d_ece = round(float(ece_val) - float(b_ov["ece"]), 4)
            deltas["ece"] = d_ece
            if d_ece > BASE_GATE_THRESHOLDS["max_ece_increase"]:
                reasons.append(
                    f"Рост ошибки калибровки ECE к чемпиону ({d_ece:+.4f}) больше допуска +{BASE_GATE_THRESHOLDS['max_ece_increase']:.3f}"
                )
        if noul_f1 is not None and b_ov.get("noul_f1") is not None:
            deltas["noul_f1"] = round(float(noul_f1) - float(b_ov["noul_f1"]), 4)

    return reasons, deltas


def _clinical_mdm_gate(
    metrics: dict[str, Any],
    training_summary: dict[str, Any],
    baseline_artifact: Any = None,
) -> tuple[list[str], dict[str, Any]]:
    reasons, deltas = _taxonomy_core_gate(metrics, training_summary, baseline_artifact)
    clin = metrics.get("clinical_polarity") or {}
    if clin:
        raw_per_cls = clin.get("per_class")
        per_cls: dict[str, Any] = raw_per_cls if isinstance(raw_per_cls, dict) else {}
        non_empty_supports = [
            int(v.get("support", 0))
            for v in per_cls.values()
            if isinstance(v, dict) and int(v.get("support", 0)) > 0
        ]
        min_cls_sup = min(non_empty_supports) if non_empty_supports else 0
        abs_sup = int((per_cls.get("absent") or {}).get("support", 0)) if per_cls else 0

        pure_portal_gold = _is_pure_portal_gold_eval(training_summary)
        min_pol_acc = 0.850 if pure_portal_gold else 0.900
        pol_acc = clin.get("polarity_accuracy")
        if pol_acc is not None and float(pol_acc) < min_pol_acc:
            reasons.append(f"Точность клинической полярности HPO ({float(pol_acc):.4f}) ниже порога {min_pol_acc:.3f}")
        pol_f1 = clin.get("polarity_macro_f1")
        if pure_portal_gold:
            min_pol_f1 = 0.75 if (not per_cls or min_cls_sup >= 10) else 0.72
        else:
            min_pol_f1 = 0.88 if (not per_cls or min_cls_sup >= 10) else 0.72
        if pol_f1 is not None and float(pol_f1) < min_pol_f1:
            reasons.append(
                f"Macro-F1 клинической полярности HPO ({float(pol_f1):.4f}) ниже порога {min_pol_f1:.3f}"
            )
        for cls_name, cls_stats in per_cls.items():
            if not isinstance(cls_stats, dict):
                continue
            sup = int(cls_stats.get("support", 0))
            cls_f1 = cls_stats.get("f1")
            min_cls_f1 = 0.30 if (pure_portal_gold and cls_name == "not_applicable") else 0.55
            if sup >= 10 and cls_f1 is not None and float(cls_f1) < min_cls_f1:
                reasons.append(
                    f"Коллапс класса полярности «{cls_name}» (F1={float(cls_f1):.4f} < {min_cls_f1:.3f} при n={sup})"
                )
        flip_rate = clin.get("negation_flip_rate")
        if flip_rate is not None and float(flip_rate) > 0.025 + 1e-6:
            reasons.append(f"Частота инверсии отрицаний фенотипов ({float(flip_rate):.4f}) выше предела 0.025")
        fp_neg = clin.get("false_positive_present_on_absent")
        max_fp_neg = 0.05 if (abs_sup == 0 or abs_sup >= 20) else max(0.05, 1.0 / abs_sup)
        if fp_neg is not None and float(fp_neg) > max_fp_neg + 1e-6:
            reasons.append(
                f"Доля ложноположительных признаков на отрицаниях ({float(fp_neg):.4f}) выше предела {max_fp_neg:.3f}"
            )
    return reasons, deltas


register_gate_profile(
    "taxonomy_core",
    _taxonomy_core_gate,
    description="Базовый шлюз калибровки таксономии EDW (Choice, Noul F1, ECE, Portal Gold, ONNX FP32, CPU p95).",
)
register_gate_profile(
    "clinical_mdm",
    _clinical_mdm_gate,
    description="Медицинский шлюз MDM/HPO: базовый контроль таксономии + защита от инверсии отрицаний фенотипов.",
)


def policy_snapshot() -> dict[str, Any]:
    """Resolve effective continuous-distillation policy (`EDW_AI` + optional runtime DB settings hook)."""
    enabled = bool(conf.ai("auto_distill_enabled", False))
    threshold = int(conf.ai("auto_distill_gold_threshold", 40) or 40)
    cooldown_h = int(conf.ai("auto_distill_cooldown_hours", 12) or 12)
    auto_promote = bool(conf.ai("auto_promote_on_gate", True))

    overrides_fn = conf.resolve_callable(conf.ai("policy_overrides_provider"))
    if overrides_fn is not None:
        try:
            ov = overrides_fn() or {}
            if "auto_distill_enabled" in ov and ov["auto_distill_enabled"] is not None:
                enabled = bool(ov["auto_distill_enabled"])
            if "auto_distill_threshold" in ov and ov["auto_distill_threshold"]:
                threshold = int(ov["auto_distill_threshold"])
            if "auto_promote_on_gate" in ov and ov["auto_promote_on_gate"] is not None:
                auto_promote = bool(ov["auto_promote_on_gate"])
        except Exception as exc:
            log.debug("policy_overrides_provider skipped: %s", exc)

    return {
        "auto_distill_enabled": enabled,
        "auto_distill_threshold": max(1, threshold),
        "auto_distill_cooldown_hours": max(0, cooldown_h),
        "auto_promote_on_gate": auto_promote,
        "gate_profile": str(conf.ai("gate_profile") or "taxonomy_core"),
    }


def ensure_baseline_artifact(
    *,
    worker_id: str = "",
    worker_model: str = "",
    ckpt_path: str = "",
    onnx_path: str = "",
) -> Any | None:
    """Seed the initial champion artifact row on first boot if the registry table is empty."""
    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return None
    existing_active = Artifact.objects.filter(is_desired_active=True).order_by("-activated_at", "-id").first()
    if existing_active is not None:
        return existing_active
    existing = Artifact.objects.order_by("-activated_at", "-id").first()
    if existing is not None:
        if existing.status in ("active", "archived", "candidate") and existing.gate_passed is not False:
            existing.status = "active"
            existing.is_desired_active = True
            existing.activated_at = existing.activated_at or timezone.now()
            existing.save(update_fields=["status", "is_desired_active", "activated_at", "updated_at"])
        return existing

    cfg_tag = str(conf.ai("baseline_version_tag") or "").strip()
    tag = cfg_tag or (worker_model or "").strip() or str(conf.ai("laya_model") or BASELINE_VERSION_TAG)
    if tag in ("convaiinnovations/laya-multilingual", ""):
        tag = BASELINE_VERSION_TAG

    base_metrics = conf.ai("default_baseline_metrics")
    eff_ckpt = ckpt_path or str(conf.ai("worker_baseline_ckpt") or conf.ai("laya_onnx_ckpt") or "")
    eff_onnx = onnx_path or str(conf.ai("worker_baseline_onnx") or conf.ai("laya_onnx_path") or "")

    art, _ = Artifact.objects.get_or_create(
        version_tag=tag[:80],
        defaults={
            "parent_version": str(conf.ai("default_hf_repo") or "EagerBeager/laya-edw-s1")[:80],
            "status": "active",
            "is_desired_active": True,
            "auto_promote": True,
            "ckpt_path": eff_ckpt,
            "onnx_path": eff_onnx,
            "worker_id": worker_id[:64],
            "trigger_reason": "initial_baseline",
            "metrics": dict(base_metrics) if isinstance(base_metrics, dict) else {},
            "gate_passed": True,
            "activated_at": timezone.now(),
        },
    )
    return art


def invalidate_desired_model_cache() -> None:
    """No-op hook retained for callers resetting any cached desired-model state."""
    return None


def get_desired_artifact() -> Any | None:
    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return None
    return Artifact.objects.filter(is_desired_active=True).order_by("-activated_at", "-id").first()


def get_active_artifact() -> Any | None:
    art = get_desired_artifact()
    if art is None:
        art = ensure_baseline_artifact()
    return art


def serialize_artifact(art: Any) -> dict[str, Any] | None:
    """Serialize an `AIModelArtifact` row into a JSON-safe descriptor for distillation workers."""
    if art is None:
        return None
    return {
        "id": art.pk,
        "version_tag": art.version_tag,
        "parent_version": getattr(art, "parent_version", ""),
        "status": getattr(art, "status", ""),
        "is_desired_active": bool(getattr(art, "is_desired_active", False)),
        "gate_passed": getattr(art, "gate_passed", None),
        "ckpt_path": art.ckpt_path,
        "onnx_path": art.onnx_path,
        "quant_onnx_path": art.quant_onnx_path,
        "sha256": art.onnx_sha256,
        "onnx_sha256": art.onnx_sha256,
        "onnx_size_mb": getattr(art, "onnx_size_mb", 0.0),
        "max_gold_trace_id": getattr(art, "max_gold_trace_id", 0),
        "gold_traces_count": getattr(art, "gold_traces_count", 0),
        "metrics": getattr(art, "metrics", None) or {},
        "activated_at": art.activated_at.isoformat() if getattr(art, "activated_at", None) else None,
    }


def mark_artifact_training(
    version_tag: str,
    *,
    worker_id: str = "",
    worker_name: str = "",
    job_id: int | None = None,
) -> Any | None:
    """Transition a scheduled `AIModelArtifact` row into `training` state when claimed by a worker."""
    clean_tag = str(version_tag or "").strip()[:80]
    if not clean_tag:
        return None
    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return None
    eff_worker = (worker_id or worker_name or "").strip()[:64]
    art = Artifact.objects.filter(version_tag=clean_tag).first()
    if art is None:
        art = Artifact.objects.create(
            version_tag=clean_tag,
            status="training",
            is_desired_active=False,
            worker_id=eff_worker,
            job_id_ref=job_id,
        )
        return art
    update_fields = ["updated_at"]
    if art.status in ("queued", "scheduled", "candidate", "training") and not art.is_desired_active:
        art.status = "training"
        update_fields.append("status")
    if eff_worker:
        art.worker_id = eff_worker
        update_fields.append("worker_id")
    if job_id is not None:
        art.job_id_ref = int(job_id)
        update_fields.append("job_id_ref")
    art.save(update_fields=update_fields)
    return art


def desired_model_payload() -> dict[str, Any] | None:
    """Compact descriptor returned in `GET /edw/api/ai/worker/jobs/next/` for pull-worker Hot-Swap."""
    art = get_desired_artifact()
    if art is None:
        return None
    return {
        "id": art.pk,
        "version_tag": art.version_tag,
        "ckpt_path": art.ckpt_path,
        "onnx_path": art.onnx_path,
        "quant_onnx_path": art.quant_onnx_path,
        "sha256": art.onnx_sha256,
        "activated_at": art.activated_at.isoformat() if art.activated_at else None,
    }


def evaluate_regression_gate(
    metrics: dict[str, Any],
    training_summary: dict[str, Any],
    baseline_artifact: Any = None,
    *,
    profile_name: str | None = None,
) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Evaluate a newly distilled ONNX artifact through the configured `GateProfile`."""
    eff_profile_name = str(profile_name or conf.ai("gate_profile") or "taxonomy_core").strip()
    profile = get_gate_profile(eff_profile_name) or get_gate_profile("taxonomy_core")
    if profile is None:
        reasons, deltas = _taxonomy_core_gate(metrics, training_summary, baseline_artifact)
    else:
        reasons, deltas = profile.check_fn(metrics, training_summary, baseline_artifact)

    passed = len(reasons) == 0
    report = {
        "passed": passed,
        "gate_profile": profile.name if profile else "taxonomy_core",
        "checked_at": timezone.now().isoformat(),
        "thresholds": BASE_GATE_THRESHOLDS,
        "reasons": reasons,
        "baseline_version": getattr(baseline_artifact, "version_tag", "") if baseline_artifact else "",
    }
    return passed, report, deltas


def inflight_distillation_job() -> Any | None:
    Job = conf.get_ai_model("job")
    if Job is None:
        return None
    cutoff = timezone.now() - timedelta(hours=3)
    return (
        Job.objects.filter(kind="distill_train", state__in=("queued", "taken"), created_at__gte=cutoff)
        .order_by("-created_at")
        .first()
    )


def next_version_tag() -> str:
    Artifact = conf.get_ai_model("artifact")
    prefix = str(conf.ai("version_tag_prefix") or "").strip()
    if prefix:
        import re as _re

        next_patch = 1
        if Artifact is not None:
            rx = _re.compile(r"^" + _re.escape(prefix) + r"\.(\d+)$")
            for tag in Artifact.objects.values_list("version_tag", flat=True):
                m = rx.match(str(tag or ""))
                if m:
                    next_patch = max(next_patch, int(m.group(1)) + 1)
            while Artifact.objects.filter(version_tag=f"{prefix}.{next_patch}").exists():
                next_patch += 1
        return f"{prefix}.{next_patch}"

    ts_slug = timezone.now().strftime("%Y%m%d-%H%M%S")
    seq = (Artifact.objects.count() + 1) if Artifact is not None else 1
    return f"s1-edw-v{seq:03d}-{ts_slug}"


def schedule_distillation_run(
    *,
    triggered_by=None,
    reason: str = "manual",
    auto_promote: bool | None = None,
    force: bool = False,
    epochs: int = 2,
    replay_limit: int = 720,
    replay_tracks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create a versioned `AIModelArtifact(status='queued')` and enqueue `AIJob(kind='distill_train')`."""
    Artifact = conf.get_ai_model("artifact")
    Job = conf.get_ai_model("job")
    if Artifact is None or Job is None:
        return {"ok": False, "error": "Модели AIModelArtifact / AIJob не подключены в EDW_AI."}

    inflight = inflight_distillation_job()
    if inflight is not None and not force:
        return {
            "ok": False,
            "already_running": True,
            "job_id": inflight.pk,
            "state": inflight.state,
            "version_tag": (inflight.payload or {}).get("version_tag", ""),
            "error": f"Цикл дообучения уже выполняется (AIJob #{inflight.pk}, состояние={inflight.state}).",
        }

    entity_fk = Job._meta.get_field("entity")
    if getattr(entity_fk, "null", True):
        anchor_id = None
    else:
        from edw.models.entity import EntityModel

        anchor_id = EntityModel.objects.order_by("id").values_list("pk", flat=True).first()
        if not anchor_id:
            return {"ok": False, "error": "В БД нет ни одной сущности Entity для привязки задачи AIJob."}

    ensure_baseline_artifact()
    champion = get_desired_artifact()
    from django.db.models import Max as _Max

    agg = Artifact.objects.filter(status__in=("active", "candidate", "archived")).aggregate(m=_Max("max_gold_trace_id"))
    last_cursor = int(agg.get("m") or getattr(champion, "max_gold_trace_id", 0) or 0)
    cursor_stats = gold_trace_cursor_stats(last_cursor)
    if bool(conf.ai("require_gold_for_distill", False)) and int(cursor_stats["total_gold_traces"]) <= 0 and not force:
        return {"ok": False, "error": "Нет накопленных эталонов Gold AIDecisionTrace для запуска дообучения."}

    pol = policy_snapshot()
    eff_promote = pol["auto_promote_on_gate"] if auto_promote is None else bool(auto_promote)
    eff_tracks = replay_tracks if replay_tracks is not None else list(conf.ai("default_replay_tracks") or [])
    version_tag = next_version_tag()

    user_obj = triggered_by if (triggered_by is not None and getattr(triggered_by, "is_authenticated", False)) else None
    parent_ver = getattr(champion, "version_tag", "") or BASELINE_VERSION_TAG
    base_ckpt = getattr(champion, "ckpt_path", "") or str(conf.ai("laya_onnx_ckpt") or "")

    with transaction.atomic():
        art = Artifact.objects.create(
            version_tag=version_tag,
            parent_version=parent_ver,
            status="queued",
            is_desired_active=False,
            auto_promote=eff_promote,
            max_gold_trace_id=int(cursor_stats["max_gold_trace_id"]),
            gold_traces_count=int(cursor_stats["total_gold_traces"]),
            triggered_by=user_obj,
            trigger_reason=reason[:64],
            training_summary={"cursor_at_enqueue": cursor_stats},
        )
        job = Job.objects.create(
            entity_id=int(anchor_id) if anchor_id is not None else None,
            kind="distill_train",
            state="queued",
            payload={
                "artifact_id": art.pk,
                "version_tag": version_tag,
                "parent_version": parent_ver,
                "base_ckpt": base_ckpt,
                "auto_promote": eff_promote,
                "gate_profile": pol["gate_profile"],
                "epochs": max(1, min(int(epochs), 6)),
                "replay_limit": max(120, min(int(replay_limit), 3000)),
                "replay_tracks": eff_tracks,
                "since_trace_id": last_cursor,
                "cursor_stats": cursor_stats,
            },
        )
        art.job_id_ref = job.pk
        art.save(update_fields=["job_id_ref", "updated_at"])

    return {
        "ok": True,
        "artifact_id": art.pk,
        "job_id": job.pk,
        "version_tag": version_tag,
        "parent_version": parent_ver,
        "auto_promote": eff_promote,
        "cursor_stats": cursor_stats,
    }


def maybe_schedule_auto_distillation(*, reason: str = "auto_gold_threshold") -> dict[str, Any]:
    """Check Gold trace accumulation & cooldown; automatically enqueue distillation when ready."""
    pol = policy_snapshot()
    if not pol["auto_distill_enabled"]:
        return {"scheduled": False, "reason": "auto_distill_disabled"}

    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return {"scheduled": False, "reason": "no_artifact_model"}

    if inflight_distillation_job() is not None:
        return {"scheduled": False, "reason": "already_inflight"}

    cooldown_h = float(conf.ai("auto_distill_cooldown_hours", 12) or 0)
    if cooldown_h > 0:
        cooldown_cutoff = timezone.now() - timedelta(hours=cooldown_h)
        recent = (
            Artifact.objects.exclude(trigger_reason="initial_baseline")
            .filter(created_at__gte=cooldown_cutoff)
            .order_by("-created_at")
            .first()
        )
        if recent is not None:
            return {"scheduled": False, "reason": "cooldown_active", "recent_version": recent.version_tag}

    from django.db.models import Max as _Max

    agg = Artifact.objects.filter(status__in=("active", "candidate", "archived")).aggregate(m=_Max("max_gold_trace_id"))
    champion = get_desired_artifact()
    last_cursor = int(agg.get("m") or getattr(champion, "max_gold_trace_id", 0) or 0)
    stats = gold_trace_cursor_stats(last_cursor)
    if int(stats["new_gold_traces"]) < int(pol["auto_distill_threshold"]):
        return {
            "scheduled": False,
            "reason": "below_threshold",
            "new_gold_traces": stats["new_gold_traces"],
            "threshold": pol["auto_distill_threshold"],
        }

    res = schedule_distillation_run(
        reason=reason,
        auto_promote=pol["auto_promote_on_gate"],
    )
    return {"scheduled": bool(res.get("ok")), **res}


def register_trained_artifact(
    payload: dict[str, Any],
    *,
    worker_id: str = "",
    worker_name: str = "",
) -> dict[str, Any]:
    """Callback from `edw-distill-trainer`: evaluate `RegressionGate` and optionally promote."""
    Artifact = conf.get_ai_model("artifact")
    Job = conf.get_ai_model("job")
    if Artifact is None:
        raise RuntimeError("EDW_AI['artifact_model'] не настроен")

    vtag = str(payload.get("version_tag") or "").strip()
    if not vtag:
        raise ValueError("version_tag обязателен при регистрации обученной модели")

    job_id = payload.get("job_id")
    err_text = str(payload.get("error") or "").strip()
    eff_worker = (worker_id or worker_name or str(payload.get("worker_id") or ""))[:64]

    if err_text:
        art, _ = Artifact.objects.update_or_create(
            version_tag=vtag,
            defaults={
                "status": "failed",
                "is_desired_active": False,
                "gate_passed": False,
                "last_error": err_text[:4000],
                "worker_id": eff_worker,
                "training_summary": payload.get("training_summary") or {},
            },
        )
        if Job is not None and job_id:
            Job.objects.filter(pk=int(job_id)).update(state="failed", error=err_text[:4000], taken_by=eff_worker)
        return {"ok": False, "version_tag": art.version_tag, "status": "failed", "error": err_text}

    champion = get_desired_artifact()
    metrics = dict(payload.get("metrics") or {})
    t_summary = dict(payload.get("training_summary") or {})
    passed, gate_report, deltas = evaluate_regression_gate(
        metrics,
        t_summary,
        baseline_artifact=champion,
        profile_name=payload.get("gate_profile"),
    )

    existing = Artifact.objects.filter(version_tag=vtag).first()
    want_auto_promote = (
        bool(existing.auto_promote)
        if existing is not None
        else bool(payload.get("auto_promote", policy_snapshot()["auto_promote_on_gate"]))
    )
    promote_now = bool(passed and want_auto_promote)
    new_status = "active" if promote_now else ("candidate" if passed else "rejected")

    with transaction.atomic():
        if promote_now:
            Artifact.objects.filter(is_desired_active=True).exclude(version_tag=vtag).update(
                is_desired_active=False,
                status="archived",
            )
        art, _ = Artifact.objects.update_or_create(
            version_tag=vtag,
            defaults={
                "parent_version": str(payload.get("parent_version") or getattr(champion, "version_tag", ""))[:80],
                "status": new_status,
                "is_desired_active": promote_now,
                "auto_promote": want_auto_promote,
                "ckpt_path": str(payload.get("ckpt_path") or "")[:400],
                "onnx_path": str(payload.get("onnx_path") or "")[:400],
                "quant_onnx_path": str(payload.get("quant_onnx_path") or "")[:400],
                "onnx_sha256": str(payload.get("onnx_sha256") or "")[:64],
                "onnx_size_mb": float(payload.get("onnx_size_mb") or 0.0),
                "max_gold_trace_id": int(payload.get("max_gold_trace_id") or getattr(existing, "max_gold_trace_id", 0) or 0),
                "gold_traces_count": int(payload.get("gold_traces_count") or getattr(existing, "gold_traces_count", 0) or 0),
                "training_summary": t_summary,
                "metrics": metrics,
                "baseline_deltas": deltas,
                "gate_passed": passed,
                "gate_report": gate_report,
                "worker_id": eff_worker,
                "last_error": "" if passed else "; ".join(gate_report["reasons"])[:4000],
                "activated_at": timezone.now() if promote_now else getattr(existing, "activated_at", None),
            },
        )
        if Job is not None and job_id:
            Job.objects.filter(pk=int(job_id)).update(
                state="done",
                backend="distill_trainer",
                taken_by=eff_worker,
                error="",
                result={
                    "version_tag": vtag,
                    "status": new_status,
                    "gate_passed": passed,
                    "promoted": promote_now,
                    "gate_report": gate_report,
                },
            )

    return {
        "ok": True,
        "artifact_id": art.pk,
        "version_tag": art.version_tag,
        "status": new_status,
        "gate_passed": passed,
        "promoted": promote_now,
        "gate_report": gate_report,
        "baseline_deltas": deltas,
        "desired_model": desired_model_payload(),
    }


def activate_artifact(version_or_id: str | int, *, actor=None, force: bool = False) -> dict[str, Any]:
    """Atomically switch `is_desired_active` so the live pull-worker Hot-Swaps on its next poll (< 1 s)."""
    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return {"ok": False, "error": "Модель AIModelArtifact не подключена."}

    if isinstance(version_or_id, int) or str(version_or_id).isdigit():
        target = Artifact.objects.filter(pk=int(version_or_id)).first()
    else:
        target = Artifact.objects.filter(version_tag=str(version_or_id).strip()).first()
    if target is None:
        return {"ok": False, "error": f"Версия модели {version_or_id!r} не найдена в реестре."}
    if target.status in ("queued", "training", "failed"):
        return {"ok": False, "error": f"Нельзя активировать модель в статусе «{target.get_status_display()}»."}
    if target.gate_passed is False and not force:
        return {
            "ok": False,
            "error": "Модель не прошла контрольный шлюз RegressionGate (для принудительной активации нужен force=True).",
        }

    prev = get_desired_artifact()
    with transaction.atomic():
        Artifact.objects.filter(is_desired_active=True).exclude(pk=target.pk).update(
            is_desired_active=False,
            status="archived",
        )
        target.is_desired_active = True
        target.status = "active"
        target.activated_at = timezone.now()
        if actor is not None and getattr(actor, "is_authenticated", False):
            target.triggered_by = actor
        target.save(update_fields=["is_desired_active", "status", "activated_at", "triggered_by", "updated_at"])

    return {
        "ok": True,
        "version_tag": target.version_tag,
        "previous_version": getattr(prev, "version_tag", "") if prev and prev.pk != target.pk else "",
        "onnx_path": target.onnx_path,
    }


def rollback_to_previous(*, actor=None, reason: str = "manual_rollback") -> dict[str, Any]:
    """Revert `is_desired_active` from the current active model to the most recent healthy predecessor."""
    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return {"ok": False, "error": "Модель AIModelArtifact не подключена."}

    current = get_desired_artifact()
    prev_qs = Artifact.objects.filter(status__in=("archived", "candidate"), gate_passed=True)
    if current is not None:
        prev_qs = prev_qs.exclude(pk=current.pk)
    target = prev_qs.order_by("-activated_at", "-created_at", "-id").first()
    if target is None:
        return {"ok": False, "error": "В реестре нет предыдущей проверенной версии для отката."}

    with transaction.atomic():
        if current is not None:
            current.is_desired_active = False
            current.status = "rolled_back"
            current.last_error = reason[:1000]
            current.save(update_fields=["is_desired_active", "status", "last_error", "updated_at"])
        target.is_desired_active = True
        target.status = "active"
        target.activated_at = timezone.now()
        if actor is not None and getattr(actor, "is_authenticated", False):
            target.triggered_by = actor
        target.save(update_fields=["is_desired_active", "status", "activated_at", "triggered_by", "updated_at"])

    return {
        "ok": True,
        "rolled_back_from": getattr(current, "version_tag", "") if current else "",
        "active_version": target.version_tag,
        "reason": reason,
    }


def record_worker_health(
    *,
    version_tag: str,
    ok: bool,
    worker_id: str = "",
    worker_name: str = "",
    error: str = "",
    warmup_ms: float | None = 0.0,
) -> dict[str, Any]:
    """Handle Hot-Swap confirmation or automatic self-healing rollback if an ONNX file fails to load."""
    eff_worker = (worker_id or worker_name or "").strip()
    Artifact = conf.get_ai_model("artifact")
    if Artifact is None:
        return {"ok": False}

    art = Artifact.objects.filter(version_tag=version_tag).first()
    if art is None:
        return {"ok": False, "error": f"Unknown version_tag={version_tag}"}

    if ok:
        art.worker_id = (eff_worker or art.worker_id)[:64]
        art.worker_active_confirmed_at = timezone.now()
        art.last_error = ""
        art.save(update_fields=["worker_id", "worker_active_confirmed_at", "last_error", "updated_at"])
        return {
            "ok": True,
            "version_tag": art.version_tag,
            "confirmed": True,
            "warmup_ms": warmup_ms,
        }

    err_clean = f"Auto-Rollback ({eff_worker or 'worker'}): {error}"[:2000]
    if art.is_desired_active:
        rb = rollback_to_previous(reason=err_clean)
        if not rb.get("ok"):
            art.is_desired_active = False
            art.status = "failed"
            art.last_error = err_clean
            art.save(update_fields=["is_desired_active", "status", "last_error", "updated_at"])
        return {"ok": True, "auto_rolled_back": True, "error_recorded": err_clean, **rb}

    art.status = "failed"
    art.last_error = err_clean
    art.save(update_fields=["status", "last_error", "updated_at"])
    return {"ok": True, "auto_rolled_back": False, "error_recorded": err_clean}


def registry_status_snapshot(limit: int = 20) -> dict[str, Any]:
    """Full status view for `edw_manage_s1_models` MCP tool and Django Admin."""
    Artifact = conf.get_ai_model("artifact")
    hb = backends.PullWorkerBackend.get_heartbeat()
    ttl = float(conf.ai("pull_worker_heartbeat_ttl") or 20.0)
    worker_online = isinstance(hb, dict) and (time.time() - float(hb.get("ts") or 0.0)) <= ttl

    champion = get_desired_artifact()
    last_cursor = int(getattr(champion, "max_gold_trace_id", 0) or 0)
    cursor_stats = gold_trace_cursor_stats(last_cursor)
    inflight = inflight_distillation_job()
    pol = policy_snapshot()

    versions_out: list[dict[str, Any]] = []
    if Artifact is not None:
        for a in Artifact.objects.all().order_by("-created_at", "-id")[: max(1, min(int(limit), 50))]:
            ov = (a.metrics or {}).get("overall") or {}
            sp = (a.metrics or {}).get("form_antispam_binary") or {}
            clin = (a.metrics or {}).get("clinical_polarity") or {}
            cpu = (a.metrics or {}).get("cpu_benchmark") or {}
            pg = (a.metrics or {}).get("portal_gold") or {}
            versions_out.append({
                "id": a.pk,
                "version_tag": a.version_tag,
                "parent_version": a.parent_version,
                "status": a.status,
                "status_label": a.get_status_display(),
                "is_desired_active": a.is_desired_active,
                "gate_passed": a.gate_passed,
                "choice_accuracy": ov.get("choice_accuracy"),
                "noul_f1": ov.get("noul_f1"),
                "ece": ov.get("ece"),
                "portal_gold_agreement": pg.get("agreement"),
                "spam_f1": sp.get("spam_f1"),
                "legit_fpr": sp.get("false_positive_rate_on_legit"),
                "polarity_accuracy": clin.get("polarity_accuracy"),
                "cpu_p95_ms": cpu.get("p95_ms"),
                "onnx_size_mb": a.onnx_size_mb,
                "gold_traces_count": a.gold_traces_count,
                "max_gold_trace_id": a.max_gold_trace_id,
                "baseline_deltas": a.baseline_deltas or {},
                "gate_reasons": (a.gate_report or {}).get("reasons") or [],
                "worker_confirmed_at": a.worker_active_confirmed_at.isoformat() if a.worker_active_confirmed_at else None,
                "activated_at": a.activated_at.isoformat() if a.activated_at else None,
                "created_at": a.created_at.isoformat() if a.created_at else None,
                "trigger_reason": a.trigger_reason,
                "last_error": a.last_error,
            })

    active_summary = next((v for v in versions_out if v.get("is_desired_active")), None)
    return {
        "worker": {
            "online": worker_online,
            "name": hb.get("worker", "") if isinstance(hb, dict) else "",
            "active_model": hb.get("active_model", "") if isinstance(hb, dict) else "",
            "training_busy": bool(hb.get("training_busy")) if isinstance(hb, dict) else False,
            "last_poll_age_sec": round(time.time() - float(hb["ts"]), 1) if isinstance(hb, dict) and hb.get("ts") else None,
        },
        "desired_active_version": getattr(champion, "version_tag", "") if champion else "",
        "active_model": active_summary or ({"version_tag": champion.version_tag, "id": champion.pk} if champion else {}),
        "inflight_training": {
            "job_id": inflight.pk,
            "state": inflight.state,
            "version_tag": (inflight.payload or {}).get("version_tag", ""),
            "created_at": inflight.created_at.isoformat(),
        } if inflight is not None else None,
        "gold_cursor": cursor_stats,
        "policy": pol,
        "versions": versions_out,
        "models": versions_out,
    }
