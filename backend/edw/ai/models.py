"""Optional deferred models for System-One queues, distillation traces, and ONNX registry.

Host projects that enable asynchronous pull-workers or continuous distillation materialize
concrete subclasses of `BaseAIJob`, `BaseAIDecisionTrace`, and `BaseAIModelArtifact` in
their application `models.py` (just like `EntityFile` or `EntityImage`). Projects that do
not materialize them incur zero extra database tables.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models

from edw import deferred


class BaseAIJob(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Queue item for System-One inference & background GPU distillation (pull-worker friendly)."""

    STATE_CHOICES = (
        ("queued", "В очереди"),
        ("taken", "В работе"),
        ("done", "Готово"),
        ("failed", "Ошибка"),
    )

    entity = deferred.ForeignKey(
        "BaseEntity",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="ai_jobs",
    )
    kind = models.CharField(max_length=30, default="analyze")
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default="queued", db_index=True)
    payload = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    backend = models.CharField(max_length=30, blank=True)
    error = models.TextField(blank=True)
    taken_by = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ("created_at",)
        verbose_name = "ИИ-задача"
        verbose_name_plural = "ИИ-задачи"

    def __str__(self) -> str:
        return f"AIJob #{self.pk or 'new'} [{self.kind}:{self.state}]"


class BaseAIDecisionTrace(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Zero-PII teacher · shadow student · human gold record for domain distillation."""

    entity = deferred.ForeignKey(
        "BaseEntity",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="ai_traces",
    )
    trace_kind = models.CharField("Тип трассы", max_length=32, default="entity", db_index=True)
    term_tree_version = models.CharField(max_length=64)
    anonymized_state = models.JSONField("Обезличенный контекст (Zero-PII)", default=dict, blank=True)
    questions = models.JSONField(default=dict)
    teacher_backend = models.CharField(max_length=30, blank=True)
    teacher_answers = models.JSONField(default=dict, blank=True)
    student_backend = models.CharField(max_length=30, blank=True)
    student_answers = models.JSONField(default=dict, blank=True)
    gold_terms = models.JSONField(default=list, blank=True)
    gold_answers = models.JSONField("Эталонные ответы эксперта (Gold)", default=dict, blank=True)
    gold_routing_target = models.CharField("Целевой маршрут / профиль (Gold)", max_length=64, blank=True)
    gold_meta = models.JSONField("Доменная метаинформация эталона", default=dict, blank=True)
    agreement = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    gold_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True
        ordering = ("-created_at",)
        verbose_name = "ИИ-трасса решения"
        verbose_name_plural = "ИИ-трассы решений"

    def __init__(self, *args, **kwargs):
        if "gold_layout" in kwargs and "gold_routing_target" not in kwargs:
            kwargs["gold_routing_target"] = kwargs.pop("gold_layout") or ""
        else:
            kwargs.pop("gold_layout", None)
        super().__init__(*args, **kwargs)

    @property
    def gold_layout(self) -> str:
        return self.gold_routing_target

    @gold_layout.setter
    def gold_layout(self, value: str) -> None:
        self.gold_routing_target = value or ""

    def __str__(self) -> str:
        return f"AIDecisionTrace #{self.pk or 'new'} [{self.trace_kind}]"


class BaseAIModelArtifact(models.Model, metaclass=deferred.ForeignKeyBuilder):
    """Versioned ONNX System-One (`Laya`) model registry record with `RegressionGate` audit & Hot-Swap pointer."""

    STATUS_CHOICES = (
        ("queued", "В очереди на обучение"),
        ("training", "Идёт обучение (GPU)"),
        ("candidate", "Кандидат (шлюз пройден)"),
        ("active", "Активна в бою"),
        ("archived", "В архиве"),
        ("rejected", "Отклонена шлюзом регрессии"),
        ("rolled_back", "Откачена"),
        ("failed", "Ошибка обучения"),
    )

    version_tag = models.CharField("Тег версии", max_length=80, unique=True)
    parent_version = models.CharField("Базовая версия", max_length=80, blank=True)
    status = models.CharField("Статус", max_length=20, choices=STATUS_CHOICES, default="queued", db_index=True)
    is_desired_active = models.BooleanField("Целевая активная модель воркера", default=False, db_index=True)
    auto_promote = models.BooleanField("Автопереключение при прохождении шлюза", default=True)

    ckpt_path = models.CharField("Путь к чекпоинту на воркере", max_length=400, blank=True)
    onnx_path = models.CharField("Путь к FP32 ONNX на воркере", max_length=400, blank=True)
    quant_onnx_path = models.CharField("Путь к Quant ONNX на воркере", max_length=400, blank=True)
    onnx_sha256 = models.CharField("SHA-256 ONNX-артефакта", max_length=64, blank=True)
    onnx_size_mb = models.FloatField("Размер ONNX (МБ)", default=0.0)

    max_gold_trace_id = models.PositiveIntegerField("Курсор последнего Gold AIDecisionTrace", default=0)
    gold_traces_count = models.PositiveIntegerField("Усвоено Gold-эталонов портала", default=0)
    training_summary = models.JSONField("Сводка обучения и датасета", default=dict, blank=True)
    metrics = models.JSONField("Метрики на контрольной выборке", default=dict, blank=True)
    baseline_deltas = models.JSONField("Дельта к активному чемпиону", default=dict, blank=True)
    gate_passed = models.BooleanField("Шлюз регрессии пройден", null=True, blank=True)
    gate_report = models.JSONField("Отчёт контрольного шлюза", default=dict, blank=True)

    job_id_ref = models.PositiveIntegerField("ID задачи AIJob", null=True, blank=True)
    worker_id = models.CharField("Воркер", max_length=64, blank=True)
    worker_active_confirmed_at = models.DateTimeField("Подтверждена воркером (Hot-Swap)", null=True, blank=True)
    last_error = models.TextField("Последняя ошибка / причина отказа", blank=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Инициатор",
    )
    trigger_reason = models.CharField("Причина запуска", max_length=64, default="manual", blank=True)
    created_at = models.DateTimeField("Создана", auto_now_add=True, db_index=True)
    activated_at = models.DateTimeField("Активирована", null=True, blank=True)
    updated_at = models.DateTimeField("Обновлена", auto_now=True)

    class Meta:
        abstract = True
        ordering = ("-created_at", "-id")
        verbose_name = "S1-модель (ONNX)"
        verbose_name_plural = "Реестр S1-моделей (ONNX)"

    def __str__(self) -> str:
        return f"{self.version_tag} [{self.get_status_display()}]"


AIJobModel = deferred.MaterializedModel(BaseAIJob)
AIDecisionTraceModel = deferred.MaterializedModel(BaseAIDecisionTrace)
AIModelArtifactModel = deferred.MaterializedModel(BaseAIModelArtifact)
