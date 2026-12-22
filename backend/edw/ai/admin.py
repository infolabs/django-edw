"""Django Admin components for `edw.ai`: `S1BulkAutoTagMixin` and `BaseAI*Admin` classes."""
from __future__ import annotations

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from . import conf, registry, service


class BulkS1AutoTagForm(forms.Form):
    mode = forms.ChoiceField(
        label="Режим обновления терминов",
        choices=(
            ("add", "Дополнить существующие термины новыми уверенными признаками S1"),
            ("replace", "Перезаписать управляемые ветки таксономии по решению S1"),
        ),
        initial="add",
    )
    compile_mode = forms.ChoiceField(
        label="Стратегия обхода онтологии",
        required=False,
        choices=(
            ("", "По политике корня (EDW_AI['root_policies'])"),
            ("flat", "Flat (1 проход по компактным веткам)"),
            ("cascade", "Cascade (иерархический MPTT-каскад)"),
            ("hybrid_rerank", "Hybrid Rerank (лексический отбор + S1 верификация)"),
        ),
        initial="",
    )
    min_confidence = forms.FloatField(
        label="Минимальный порог уверенности S1 (0.30 – 0.99)",
        required=False,
        min_value=0.30,
        max_value=0.99,
        help_text="Оставьте пустым для порога модели по умолчанию (EDW_AI['min_confidence']).",
    )
    record_gold_for_live = forms.BooleanField(
        label="Зафиксировать результат как эталон обучения S1 (Gold Trace)",
        required=False,
        initial=False,
        help_text="Включайте только для проверенной экспертом выборки.",
    )


class S1BulkAutoTagMixin:
    """Equips any `ModernEntityParentAdmin` / `ModernEntityChildAdmin` with bulk System-One autotagging."""

    @admin.action(description="ИИ-авторазметка терминов EDW (Laya / S1)")
    def bulk_ai_autotag_entities(self, request, queryset):
        if not conf.can_user_use_ai(request.user):
            raise PermissionDenied("Недостаточно прав для запуска пакетной ИИ-авторазметки.")

        render_bulk = getattr(self, "_render_or_apply_bulk_action")
        return render_bulk(
            request,
            queryset,
            action_name="bulk_ai_autotag_entities",
            title="Массовая ИИ-авторазметка терминов EDW (Laya / System-One)",
            subtitle=(
                "Пакетный нейро-символьный анализ выбранных объектов моделью Laya (System-One ONNX) "
                "с соблюдением Zero-PII скраббинга, правил XOR-исключительности и иерархии MPTT."
            ),
            form_class=BulkS1AutoTagForm,
            apply_fn=lambda pks, cd: service.bulk_autotag_entities(
                pks,
                replace_branches=(cd.get("mode") == "replace"),
                min_confidence=cd.get("min_confidence"),
                mode_override=cd.get("compile_mode") or None,
                record_gold_for_live=bool(cd.get("record_gold_for_live", False)),
            ),
            format_success_message=lambda rep, _cd: (
                f"ИИ-авторазметка Laya ({', '.join(rep['backends']) or 'S1'}) завершена: "
                f"обработано {rep['processed']} объектов, обновлено {rep['updated_entities']} "
                f"(добавлено терминов: +{rep['added_terms_total']}"
                f"{', ошибок: ' + str(rep['errors']) if rep['errors'] else ''})."
            ),
        )


class BaseAIJobAdmin(admin.ModelAdmin):
    list_display = ("id", "entity", "kind", "state", "backend", "taken_by", "created_at")
    list_filter = ("state", "kind", "backend")
    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request):
        return False


class BaseAIDecisionTraceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "trace_kind",
        "entity",
        "teacher_backend",
        "student_backend",
        "agreement",
        "gold_badge_col",
        "gold_routing_target",
        "created_at",
    )
    list_filter = ("trace_kind", "teacher_backend", "student_backend")
    readonly_fields = (
        "entity",
        "trace_kind",
        "term_tree_version",
        "anonymized_state",
        "questions",
        "teacher_backend",
        "teacher_answers",
        "student_backend",
        "student_answers",
        "gold_terms",
        "gold_answers",
        "gold_routing_target",
        "gold_meta",
        "agreement",
        "created_at",
        "gold_at",
    )

    @admin.display(description="Эталон Gold")
    def gold_badge_col(self, obj):
        if obj.gold_at or obj.gold_terms or getattr(obj, "gold_answers", None):
            cnt = len(obj.gold_terms or ()) or len(getattr(obj, "gold_answers", None) or ())
            return format_html('<span style="color:#22c55e;font-weight:700;">✓ Gold ({})</span>', cnt)
        return format_html('<span style="opacity:0.45;">{}</span>', "—")

    def has_add_permission(self, request):
        return False


class BaseAIModelArtifactAdmin(admin.ModelAdmin):
    """Django Admin Registry for S1 (`Laya`) ONNX versions, `RegressionGate` reports & 1-click Hot-Swap."""

    change_list_template = "edw/admin/ai/aimodelartifact_change_list.html"
    list_display = (
        "version_col",
        "status_badge_col",
        "metrics_col",
        "gold_col",
        "gate_action_col",
    )
    list_display_links = ("version_col",)
    list_filter = ("status", "gate_passed", "auto_promote")
    search_fields = ("version_tag", "parent_version", "worker_id", "onnx_sha256", "last_error")
    ordering = ("-created_at", "-id")
    readonly_fields = (
        "version_tag",
        "parent_version",
        "status",
        "is_desired_active",
        "auto_promote",
        "ckpt_path",
        "onnx_path",
        "quant_onnx_path",
        "onnx_sha256",
        "onnx_size_mb",
        "max_gold_trace_id",
        "gold_traces_count",
        "training_summary",
        "metrics",
        "baseline_deltas",
        "gate_passed",
        "gate_report",
        "job_id_ref",
        "worker_id",
        "worker_active_confirmed_at",
        "last_error",
        "triggered_by",
        "trigger_reason",
        "created_at",
        "activated_at",
        "updated_at",
    )
    actions = ("activate_selected_version",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_desired_active:
            return False
        return bool(request.user.is_superuser)

    def _can_manage(self, request) -> bool:
        return conf.can_user_manage_models(request.user)

    def get_admin_settings_url(self, request) -> str:
        return ""

    def get_urls(self):
        opts = self.model._meta
        custom = [
            path(
                "trigger-distill/",
                self.admin_site.admin_view(self.trigger_distill_view),
                name=f"{opts.app_label}_{opts.model_name}_trigger_distill",
            ),
            path(
                "rollback/",
                self.admin_site.admin_view(self.rollback_view),
                name=f"{opts.app_label}_{opts.model_name}_rollback",
            ),
            path(
                "<int:pk>/activate/",
                self.admin_site.admin_view(self.activate_single_view),
                name=f"{opts.app_label}_{opts.model_name}_activate",
            ),
        ]
        return custom + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        registry.ensure_baseline_artifact()
        snap = registry.registry_status_snapshot(limit=5)
        self._live_worker_model = str((snap.get("worker") or {}).get("active_model") or "")
        self._request_can_manage = self._can_manage(request)

        opts = self.model._meta
        by_kind = (snap.get("gold_cursor") or {}).get("by_kind") or {}
        by_kind_summary = ", ".join(f"{k}: {v}" for k, v in sorted(by_kind.items()))
        extra = dict(extra_context or {})
        extra["s1_registry_bar"] = {
            **snap,
            "by_kind_summary": by_kind_summary,
            "can_manage": self._request_can_manage,
            "settings_url": self.get_admin_settings_url(request),
            "trigger_url": reverse(f"admin:{opts.app_label}_{opts.model_name}_trigger_distill"),
            "rollback_url": reverse(f"admin:{opts.app_label}_{opts.model_name}_rollback"),
        }
        return super().changelist_view(request, extra_context=extra)

    def trigger_distill_view(self, request):
        opts = self.model._meta
        back_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist")
        if request.method != "POST":
            return HttpResponseRedirect(back_url)
        if not self._can_manage(request):
            self.message_user(request, "Запуск дообучения S1 недоступен для вашей учётной записи.", level=messages.ERROR)
            return HttpResponseRedirect(back_url)

        res = registry.schedule_distillation_run(triggered_by=request.user, reason="admin_manual")
        if res.get("ok"):
            self.message_user(
                request,
                f"Поставлена задача дообучения {res['version_tag']} (AIJob #{res['job_id']}). "
                f"Воркер выполнит обучение в фоне и проверит шлюз RegressionGate.",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, str(res.get("error") or "Не удалось поставить задачу."), level=messages.WARNING)
        return HttpResponseRedirect(back_url)

    def rollback_view(self, request):
        opts = self.model._meta
        back_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist")
        if request.method != "POST":
            return HttpResponseRedirect(back_url)
        if not self._can_manage(request):
            self.message_user(request, "Откат активной модели S1 недоступен для вашей учётной записи.", level=messages.ERROR)
            return HttpResponseRedirect(back_url)

        res = registry.rollback_to_previous(
            actor=request.user,
            reason=f"Ручной откат в админке ({request.user.username})",
        )
        if res.get("ok"):
            self.message_user(
                request,
                f"Активная модель откачена: {res.get('rolled_back_from') or '—'} → {res['active_version']}. "
                f"Воркер переключит сессию ONNX в течение < 1 с.",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, str(res.get("error") or "Нет версии для отката."), level=messages.WARNING)
        return HttpResponseRedirect(back_url)

    def activate_single_view(self, request, pk: int):
        opts = self.model._meta
        back_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist")
        if request.method != "POST":
            return HttpResponseRedirect(back_url)
        if not self._can_manage(request):
            self.message_user(request, "Hot-Swap версии S1 недоступен для вашей учётной записи.", level=messages.ERROR)
            return HttpResponseRedirect(back_url)

        res = registry.activate_artifact(pk, actor=request.user)
        if res.get("ok"):
            self.message_user(
                request,
                f"Целевая модель переключена на {res['version_tag']} (Hot-Swap < 1 с на живом пулл-воркере).",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, str(res.get("error") or "Ошибка активации."), level=messages.ERROR)
        return HttpResponseRedirect(back_url)

    @admin.action(description="⚡ Переключить воркер на выбранную версию (Hot-Swap)")
    def activate_selected_version(self, request, queryset):
        if not self._can_manage(request):
            self.message_user(request, "Hot-Swap недоступен для вашей учётной записи.", level=messages.ERROR)
            return
        if queryset.count() != 1:
            self.message_user(request, "Выберите ровно одну версию модели для активации.", level=messages.WARNING)
            return
        target = queryset.first()
        res = registry.activate_artifact(target.pk, actor=request.user)
        if res.get("ok"):
            self.message_user(request, f"Активирована модель {res['version_tag']} (Hot-Swap).", level=messages.SUCCESS)
        else:
            self.message_user(request, str(res.get("error") or "Ошибка активации."), level=messages.ERROR)

    @admin.display(description="Версия", ordering="created_at")
    def version_col(self, obj):
        local_dt = timezone.localtime(obj.created_at) if timezone.is_aware(obj.created_at) else obj.created_at
        return format_html(
            '<div style="line-height:1.35;white-space:nowrap;">'
            '<strong>{}</strong><br>'
            '<span style="font-size:11px;color:var(--body-quiet-color, #64748b);">{}</span></div>',
            obj.version_tag,
            local_dt.strftime("%d.%m.%Y %H:%M"),
        )

    @admin.display(description="Статус", ordering="status")
    def status_badge_col(self, obj):
        palette = {
            "active": ("#dcfce7", "#166534"),
            "candidate": ("#dbeafe", "#1e40af"),
            "training": ("#fef9c3", "#854d0e"),
            "queued": ("#e2e8f0", "#334155"),
            "archived": ("#e2e8f0", "#475569"),
            "rejected": ("#fee2e2", "#991b1b"),
            "rolled_back": ("#ffedd5", "#9a3412"),
            "failed": ("#fee2e2", "#991b1b"),
        }
        bg, fg = palette.get(obj.status, ("#e2e8f0", "#334155"))
        live_tag = getattr(self, "_live_worker_model", "")
        label = obj.get_status_display()
        if obj.is_desired_active:
            label = "● Активна" if (live_tag == obj.version_tag or obj.worker_active_confirmed_at) else "● Hot-Swap…"
        return format_html(
            '<span style="display:inline-block;padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:700;background:{};color:{};white-space:nowrap;">{}</span>',
            bg,
            fg,
            label,
        )

    @admin.display(description="Качество и калибровка")
    def metrics_col(self, obj):
        ov = (obj.metrics or {}).get("overall") or {}
        sp = (obj.metrics or {}).get("form_antispam_binary") or {}
        clin = (obj.metrics or {}).get("clinical_polarity") or {}
        ca = ov.get("choice_accuracy")
        ece = ov.get("ece")
        nf1 = ov.get("noul_f1")
        sf1 = sp.get("spam_f1")
        fpr = sp.get("false_positive_rate_on_legit")
        pol_acc = clin.get("polarity_accuracy")
        if ca is None and ece is None:
            return format_html('<span style="opacity:0.45;">{}</span>', "—")
        d_ca = (obj.baseline_deltas or {}).get("choice_accuracy")
        delta_txt = ""
        if d_ca is not None and abs(float(d_ca)) >= 0.0001:
            sign = "+" if float(d_ca) >= 0 else ""
            delta_txt = f" ({sign}{float(d_ca) * 100:.2f} п.п.)"
        ca_str = f"{float(ca) * 100:.2f}%{delta_txt}" if ca is not None else "—"
        ece_str = f"{float(ece):.4f}" if ece is not None else "—"
        nf1_str = f"{float(nf1):.3f}" if nf1 is not None else "—"
        extra_part = ""
        if sf1 is not None:
            extra_part += f" · Spam F1: {float(sf1):.2f} (FPR {float(fpr or 0.0) * 100:.1f}%)"
        if pol_acc is not None:
            extra_part += f" · Polarity: {float(pol_acc) * 100:.1f}%"
        return format_html(
            '<div style="font-size:12px;line-height:1.35;">'
            '<strong>Acc: {}</strong><br>'
            '<span style="color:var(--body-quiet-color, #64748b);">ECE: {} · F1: {}{}</span></div>',
            ca_str,
            ece_str,
            nf1_str,
            extra_part,
        )

    @admin.display(description="Эталоны", ordering="gold_traces_count")
    def gold_col(self, obj):
        pg = (obj.metrics or {}).get("portal_gold") or {}
        pg_agr = pg.get("agreement")
        if pg_agr is not None:
            sub = f"согл. {float(pg_agr) * 100:.1f}%"
        else:
            parent_short = (obj.parent_version or "—").split("/")[-1][:16]
            sub = f"база: {parent_short}"
        return format_html(
            '<div style="font-size:12px;line-height:1.35;white-space:nowrap;"><strong>{} Gold</strong><br>'
            '<span style="color:var(--body-quiet-color, #64748b);">{}</span></div>',
            obj.gold_traces_count,
            sub,
        )

    @admin.display(description="Шлюз / Hot-Swap", ordering="gate_passed")
    def gate_action_col(self, obj):
        sz = f"{obj.onnx_size_mb:.0f} МБ" if obj.onnx_size_mb else ""
        can_swap = (
            not obj.is_desired_active
            and getattr(self, "_request_can_manage", False)
            and obj.status in ("candidate", "archived", "rolled_back")
            and bool(obj.onnx_path)
            and obj.gate_passed is not False
        )
        if obj.gate_passed is True:
            gate_badge = format_html(
                '<span style="color:#16a34a;font-weight:700;white-space:nowrap;">✓ Пройден</span>{}',
                format_html(' <span style="font-size:11px;color:var(--body-quiet-color, #64748b);">({})</span>', sz)
                if sz
                else "",
            )
        elif obj.gate_passed is False:
            reasons = (obj.gate_report or {}).get("reasons") or []
            hint = (reasons[0] if reasons else obj.last_error or "Отклонена")[:38]
            return format_html(
                '<div style="color:#dc2626;font-size:11.5px;line-height:1.3;"><strong>✗ Блок</strong><br>{}</div>',
                hint,
            )
        else:
            gate_badge = format_html('<span style="opacity:0.5;">{}</span>', "Ожидание")

        if can_swap:
            opts = self.model._meta
            act_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_activate", args=[obj.pk])
            return format_html(
                '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;">'
                '<div>{}</div>'
                '<button type="submit" formaction="{}" formmethod="post" '
                'class="button" style="padding:3px 9px;font-size:11.5px;cursor:pointer;white-space:nowrap;">'
                '⚡ Hot-Swap</button></div>',
                gate_badge,
                act_url,
            )
        return format_html('<div style="font-size:12px;line-height:1.35;">{}</div>', gate_badge)
