"""REST API views for `edw.ai` (`/edw/api/ai/`): analysis, MCP co-processor, registry & pull-worker."""
from __future__ import annotations

import hmac
import json
import time
from typing import Any

from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.module_loading import import_string
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from edw import settings as edw_settings
from . import backends, conf, coprocessor, dataset, registry, service


class _IsAuthenticatedSafe(BasePermission):
    """Safe authentication guard even when `REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None`."""

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        return bool(user is not None and getattr(user, "is_authenticated", False))


class EdwAiBaseAPIView(APIView):
    """Base DRF APIView honouring `EDW_REST['authentication_classes']` across host applications."""

    permission_classes = (_IsAuthenticatedSafe,)

    def get_authenticators(self):
        configured = edw_settings.get_rest_setting("authentication_classes")
        if configured:
            classes = [import_string(c) if isinstance(c, str) else c for c in configured]
            return [cls() for cls in classes]
        return super().get_authenticators()


def _check_can_use_ai(user: Any) -> bool:
    return conf.can_user_use_ai(user)


def _check_can_manage_models(user: Any) -> bool:
    return conf.can_user_manage_models(user)


def _check_can_analyze_entity(request: Any, entity: Any) -> bool:
    hook = conf.resolve_callable(conf.ai("can_analyze_entity"))
    if hook is not None:
        return bool(hook(request, entity))
    return True


def _check_can_change_entity(user: Any, entity: Any) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    opts = entity._meta
    perm = f"{opts.app_label}.change_{opts.model_name}"
    from edw.models.entity import EntityModel

    e_opts = EntityModel._meta
    base_perm = f"{e_opts.app_label}.change_{e_opts.model_name}"
    return bool(user.has_perm(perm) or user.has_perm(base_perm))


def _get_entity_base_or_404(pk: int) -> Any:
    from edw.models.entity import EntityModel

    non_poly = getattr(EntityModel.objects, "non_polymorphic", None)
    base_qs = non_poly() if callable(non_poly) else EntityModel.objects.all()
    return get_object_or_404(base_qs, pk=pk)


class EntityAnalyzeView(EdwAiBaseAPIView):
    """`POST /edw/api/ai/analyze/<pk>/` — Zero-PII System-One analysis of an existing `Entity`."""

    def post(self, request, pk: int):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав для запуска S1-анализа."}, status=status.HTTP_403_FORBIDDEN)
        ent = _get_entity_base_or_404(pk)
        if not _check_can_analyze_entity(request, ent):
            return Response({"detail": "Объект вне разрешённой области доступа S1-анализа."}, status=status.HTTP_403_FORBIDDEN)
        body = request.data if isinstance(request.data, dict) else {}
        root_refs = body.get("term_roots")
        if isinstance(root_refs, str):
            root_refs = [r.strip() for r in root_refs.split(",") if r.strip()]
        mode_ov = str(body.get("mode") or "").strip() or None
        min_conf = float(body["min_confidence"]) if body.get("min_confidence") not in (None, "") else None
        rep = service.analyze_entity(ent, root_refs=root_refs, mode_override=mode_ov, min_confidence=min_conf)
        return Response(rep)


class DraftAnalyzeView(EdwAiBaseAPIView):
    """`POST /edw/api/ai/analyze-draft/` — live form draft analysis for `ModernEntityAdmin`."""

    def post(self, request):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав для запуска S1-анализа."}, status=status.HTTP_403_FORBIDDEN)
        body = request.data if isinstance(request.data, dict) else {}
        try:
            rep = service.analyze_draft_payload(body)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(rep)


class EntityApplyView(EdwAiBaseAPIView):
    """`POST /edw/api/ai/apply/<pk>/` — analyze (or accept provided report) and apply terms to `Entity`."""

    def post(self, request, pk: int):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав для запуска S1-разметки."}, status=status.HTTP_403_FORBIDDEN)
        ent = _get_entity_base_or_404(pk)
        if not _check_can_analyze_entity(request, ent):
            return Response({"detail": "Нет права редактирования объекта."}, status=status.HTTP_403_FORBIDDEN)
        real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
        if not _check_can_change_entity(request.user, real):
            return Response({"detail": "Нет права редактирования объекта."}, status=status.HTTP_403_FORBIDDEN)

        body = request.data if isinstance(request.data, dict) else {}
        report = body.get("report")
        if not isinstance(report, dict):
            root_refs = body.get("term_roots")
            if isinstance(root_refs, str):
                root_refs = [r.strip() for r in root_refs.split(",") if r.strip()]
            report = service.analyze_entity(
                real,
                root_refs=root_refs,
                mode_override=str(body.get("mode") or "").strip() or None,
                min_confidence=float(body["min_confidence"]) if body.get("min_confidence") not in (None, "") else None,
            )
        app_rep = service.apply_analysis(
            real,
            report,
            replace_branches=bool(body.get("replace_branches", False)),
        )
        if body.get("record_gold"):
            app_rep["gold_trace_id"] = service.record_gold(real)
        return Response({**report, "applied": app_rep})


class EntityEnqueueView(EdwAiBaseAPIView):
    """`POST /edw/api/ai/enqueue/<pk>/` — enqueue async `AIJob` for pull-worker."""

    def post(self, request, pk: int):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        ent = _get_entity_base_or_404(pk)
        if not _check_can_analyze_entity(request, ent):
            return Response({"detail": "Объект вне разрешённой области доступа S1-анализа."}, status=status.HTTP_403_FORBIDDEN)
        body = request.data if isinstance(request.data, dict) else {}
        job = service.enqueue(
            ent,
            kind=str(body.get("kind") or "analyze"),
            extra_payload={"auto_apply": bool(body.get("auto_apply", False))},
        )
        if job is None:
            return Response({"error": "EDW_AI['job_model'] не настроен."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"job_id": job.pk, "state": job.state}, status=status.HTTP_201_CREATED)


class JobStatusView(EdwAiBaseAPIView):
    """`GET /edw/api/ai/jobs/<pk>/` — inspect `AIJob` state & result."""

    def get(self, request, pk: int):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        Job = conf.get_ai_model("job")
        if Job is None:
            return Response({"error": "EDW_AI['job_model'] не настроен."}, status=status.HTTP_404_NOT_FOUND)
        job = get_object_or_404(Job, pk=pk)
        return Response({
            "id": job.pk,
            "entity_id": job.entity_id,
            "kind": job.kind,
            "state": job.state,
            "backend": job.backend,
            "taken_by": job.taken_by,
            "error": job.error,
            "result": job.result,
        })


class BatchClassifyView(EdwAiBaseAPIView):
    """`POST /edw/api/ai/classify/` — universal & batch System-One co-processor (`edw_s1_classify`)."""

    def post(self, request):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав для S1-классификации."}, status=status.HTTP_403_FORBIDDEN)
        body = request.data if isinstance(request.data, dict) else {}
        try:
            rep = coprocessor.classify_batch(body, request=request)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(rep)


class ModelRegistryView(EdwAiBaseAPIView):
    """`GET|POST /edw/api/ai/models/` — ONNX S1 model registry, distillation trigger, Hot-Swap & rollback."""

    def get(self, request):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        registry.ensure_baseline_artifact()
        limit = int(request.query_params.get("limit") or 20)
        return Response(registry.registry_status_snapshot(limit=limit))

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        action = str(body.get("action") or "status").strip().lower()
        if action in ("list", "status"):
            if not _check_can_use_ai(request.user):
                return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
            registry.ensure_baseline_artifact()
            return Response(registry.registry_status_snapshot(limit=int(body.get("limit") or 20)))

        if not _check_can_manage_models(request.user):
            return Response(
                {"detail": "Управление реестром моделей и Hot-Swap доступно только уполномоченному администратору."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if action in ("trigger_distill", "trigger_train"):
            res = registry.schedule_distillation_run(
                triggered_by=request.user,
                reason=str(body.get("reason") or "mcp_trigger")[:64],
                auto_promote=body.get("auto_promote"),
                epochs=int(body.get("epochs") or 2),
                replay_limit=int(body.get("replay_limit") or 720),
                replay_tracks=body.get("replay_tracks"),
            )
            snap = registry.registry_status_snapshot(limit=int(body.get("limit") or 10))
            return Response({**res, "snapshot": snap}, status=status.HTTP_200_OK if res.get("ok") else status.HTTP_409_CONFLICT)

        if action == "activate":
            ver = body.get("version_tag") or body.get("artifact_id")
            if not ver:
                return Response({"error": "Укажите 'version_tag' или 'artifact_id'."}, status=status.HTTP_400_BAD_REQUEST)
            res = registry.activate_artifact(ver, actor=request.user, force=bool(body.get("force", False)))
            snap = registry.registry_status_snapshot(limit=int(body.get("limit") or 10))
            return Response({**res, "snapshot": snap}, status=status.HTTP_200_OK if res.get("ok") else status.HTTP_400_BAD_REQUEST)

        if action == "rollback":
            res = registry.rollback_to_previous(
                actor=request.user,
                reason=str(body.get("reason") or "mcp_rollback")[:200],
            )
            snap = registry.registry_status_snapshot(limit=int(body.get("limit") or 10))
            return Response({**res, "snapshot": snap}, status=status.HTTP_200_OK if res.get("ok") else status.HTTP_400_BAD_REQUEST)

        return Response(
            {"error": f"Неизвестное действие action='{action}' (допустимы status, list, trigger_train, trigger_distill, activate, rollback)."},
            status=status.HTTP_400_BAD_REQUEST,
        )


class DatasetExportView(EdwAiBaseAPIView):
    """`GET /edw/api/ai/dataset/` — Zero-PII contrastive distillation dataset export (`edw_export_s1_dataset`)."""

    def get(self, request):
        if not _check_can_use_ai(request.user):
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        limit = max(1, min(int(request.query_params.get("limit") or 200), 2000))
        only_paired = str(request.query_params.get("only_paired_or_gold") or "").lower() in ("1", "true", "yes")
        only_gold = str(request.query_params.get("only_gold") or "").lower() in ("1", "true", "yes")
        include_records = str(request.query_params.get("include_records") or "1").lower() not in ("0", "false", "no")
        since_id = int(request.query_params.get("since_trace_id") or 0)

        exported = dataset.export_training_dataset(
            limit=limit,
            only_paired_or_gold=only_paired,
            only_gold=only_gold,
            since_trace_id=since_id,
        )
        if not include_records:
            return Response({"summary": exported["summary"], "records_count": len(exported["records"])})
        return Response({
            "summary": exported["summary"],
            "records": exported["records"],
            "jsonl_preview": "\n".join(exported["jsonl"].splitlines()[:5]),
        })


class ReloadModelView(EdwAiBaseAPIView):
    """`POST /edw/api/ai/reload/` — atomic local `LayaOnnxBackend` / `LayaHttpBackend` reload."""

    def post(self, request):
        if not _check_can_manage_models(request.user):
            return Response({"detail": "Недостаточно прав."}, status=status.HTTP_403_FORBIDDEN)
        body = request.data if isinstance(request.data, dict) else {}
        onnx_path = str(body.get("onnx_path") or "").strip() or None
        ckpt = str(body.get("ckpt") or "").strip() or None
        out: dict[str, Any] = {}
        if onnx_path or conf.ai("laya_onnx_path"):
            out["laya_onnx"] = backends.LayaOnnxBackend.reload_model(ckpt=ckpt, onnx_path=onnx_path)
        http_b = backends.LayaHttpBackend()
        if http_b.available():
            out["laya_http"] = http_b.reload_remote(onnx_path=onnx_path or "", ckpt=ckpt or "")
        return Response({"ok": True, "reloaded": out})


# ==============================================================================
# Outbound Pull-Worker Endpoints (Bearer HMAC token, zero inbound ports on GPU)
# ==============================================================================

def _resolve_expected_worker_token() -> str:
    return conf.resolve_worker_token()


def _verify_worker_bearer(request: HttpRequest) -> tuple[bool, str]:
    expected = _resolve_expected_worker_token()
    if not expected:
        return False, "worker_token_not_configured"
    auth = str(request.headers.get("Authorization") or "")
    if not auth.startswith("Bearer "):
        return False, "missing_bearer_header"
    supplied = auth[len("Bearer "):].strip()
    if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        return False, "invalid_bearer_token"
    return True, ""


def _record_heartbeat(request: HttpRequest) -> tuple[str, str, bool]:
    worker_id = str(request.headers.get("X-Worker") or "worker")[:64]
    active_model = str(request.headers.get("X-Worker-Model") or "")[:80]
    training_busy = str(request.headers.get("X-Worker-Training") or "0") == "1"
    now_ts = time.time()
    hb_payload = {
        "worker": worker_id,
        "active_model": active_model,
        "training_busy": training_busy,
        "ts": now_ts,
    }
    ttl = max(30, int(float(conf.ai("pull_worker_heartbeat_ttl") or 20.0) * 3))
    cache.set(backends.WORKER_HEARTBEAT_KEY, hb_payload, timeout=ttl)

    embed_model = str(request.headers.get("X-Worker-Embed-Model") or "").strip()[:80]
    raw_embed_dim = str(request.headers.get("X-Worker-Embed-Dim") or "").strip()
    embed_dim = int(raw_embed_dim) if raw_embed_dim.isdigit() else 0
    if embed_model and embed_dim > 0:
        from edw.knowledge.embedders import EMBED_WORKER_HEARTBEAT_KEY

        cache.set(
            EMBED_WORKER_HEARTBEAT_KEY,
            {
                "worker": worker_id,
                "embed_model": embed_model,
                "embed_dim": embed_dim,
                "ts": now_ts,
            },
            timeout=ttl,
        )
    return worker_id, active_model, training_busy


@csrf_exempt
@require_http_methods(["GET"])
def worker_next_job_view(request: HttpRequest) -> JsonResponse:
    ok, err = _verify_worker_bearer(request)
    if not ok:
        return JsonResponse({"error": err}, status=401)
    worker_id, active_model, training_busy = _record_heartbeat(request)
    registry.ensure_baseline_artifact(worker_id=worker_id, worker_model=active_model)
    desired = registry.desired_model_payload()
    service.maybe_purge_expired_jobs()
    job = service.claim_next_job(worker_id, training_busy=training_busy)
    return JsonResponse({"job": job, "desired_model": desired})


@csrf_exempt
@require_http_methods(["POST"])
def worker_job_result_view(request: HttpRequest, pk: int) -> JsonResponse:
    ok, err = _verify_worker_bearer(request)
    if not ok:
        return JsonResponse({"error": err}, status=401)
    worker_id, _active_model, _busy = _record_heartbeat(request)
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"error": "invalid_json"}, status=400)
    try:
        res = service.complete_job(pk, payload, worker_id=worker_id)
    except LookupError as exc:
        return JsonResponse({"error": str(exc)}, status=404)
    return JsonResponse(res)


@csrf_exempt
@require_http_methods(["GET"])
def worker_distill_bundle_view(request: HttpRequest) -> JsonResponse:
    ok, err = _verify_worker_bearer(request)
    if not ok:
        return JsonResponse({"error": err}, status=401)
    _record_heartbeat(request)
    limit = max(1, min(int(request.GET.get("limit") or 5000), 20000))
    all_bundle = dataset.export_training_dataset(limit=limit, only_paired_or_gold=True)
    gold_bundle = dataset.export_training_dataset(limit=limit, only_gold=True)
    return JsonResponse({
        "summary": all_bundle["summary"],
        "records": all_bundle["records"],
        "gold_records": gold_bundle["records"],
        "active_model": registry.desired_model_payload(),
    })


@csrf_exempt
@require_http_methods(["POST"])
def worker_register_model_view(request: HttpRequest) -> JsonResponse:
    ok, err = _verify_worker_bearer(request)
    if not ok:
        return JsonResponse({"error": err}, status=401)
    worker_id, _active_model, _busy = _record_heartbeat(request)
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"error": "invalid_json"}, status=400)
    try:
        res = registry.register_trained_artifact(payload, worker_id=worker_id)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(res)


@csrf_exempt
@require_http_methods(["POST"])
def worker_report_health_view(request: HttpRequest) -> JsonResponse:
    ok, err = _verify_worker_bearer(request)
    if not ok:
        return JsonResponse({"error": err}, status=401)
    worker_id, _active_model, _busy = _record_heartbeat(request)
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"error": "invalid_json"}, status=400)
    res = registry.record_worker_health(
        version_tag=str(payload.get("version_tag") or ""),
        ok=bool(payload.get("ok", False)),
        worker_id=worker_id,
        error=str(payload.get("error") or ""),
        warmup_ms=float(payload.get("warmup_ms") or 0.0),
    )
    return JsonResponse(res)
