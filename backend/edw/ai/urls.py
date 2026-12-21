"""URL routes for `edw.ai` mounted under `/edw/api/ai/`."""
from __future__ import annotations

from django.urls import path

from . import views

urlpatterns = [
    # Interactive & REST / MCP endpoints
    path("analyze/<int:pk>/", views.EntityAnalyzeView.as_view(), name="edw-ai-analyze"),
    path("analyze-draft/", views.DraftAnalyzeView.as_view(), name="edw-ai-analyze-draft"),
    path("apply/<int:pk>/", views.EntityApplyView.as_view(), name="edw-ai-apply"),
    path("enqueue/<int:pk>/", views.EntityEnqueueView.as_view(), name="edw-ai-enqueue"),
    path("jobs/<int:pk>/", views.JobStatusView.as_view(), name="edw-ai-job-status"),
    path("classify/", views.BatchClassifyView.as_view(), name="edw-ai-classify"),
    path("models/", views.ModelRegistryView.as_view(), name="edw-ai-models"),
    path("dataset/", views.DatasetExportView.as_view(), name="edw-ai-dataset"),
    path("reload/", views.ReloadModelView.as_view(), name="edw-ai-reload"),
    # Outbound Pull-Worker & GPU Distillation Trainer endpoints (Bearer HMAC)
    path("worker/jobs/next/", views.worker_next_job_view, name="edw-ai-worker-next-job"),
    path("worker/jobs/<int:pk>/result/", views.worker_job_result_view, name="edw-ai-worker-job-result"),
    path("worker/distill/bundle/", views.worker_distill_bundle_view, name="edw-ai-worker-distill-bundle"),
    path("worker/models/register/", views.worker_register_model_view, name="edw-ai-worker-register-model"),
    path("worker/models/report-health/", views.worker_report_health_view, name="edw-ai-worker-report-health"),
]
