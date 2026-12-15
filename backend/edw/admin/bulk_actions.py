"""Synchronous, Celery-free EDW bulk operations mixin for Django 5/6 Admin
(upstreamed from GoGen MDM ``EntityBulkActionsMixin``).

Provides 7 reusable bulk actions for ``ModernEntityParentAdmin`` and
``ModernEntityChildAdmin`` (checkboxes + ``select_across`` across filtered cohorts):
1. ``bulk_update_working_terms``     — Изменить рабочие термины (добавить / снять / заменить)
2. ``bulk_update_relations``         — Изменить отношения (связи EntityRelation)
3. ``bulk_update_additional_marks``  — Изменить доп. характеристики или метки
4. ``bulk_update_related_datamarts`` — Изменить связанные витрины данных
5. ``bulk_set_active_flag``          — Установить активность в EDW (активен / скрыт)
6. ``bulk_revalidate_terms``         — Пересчитать системные термины и проекции EDW
7. ``bulk_export_entities``          — Экспортировать выбранные объекты (CSV / JSONL)
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import io
import json
import re

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone

from .modern import (
    EXTERNAL_TAGGING_FLAG,
    EdwWorkingTermsWidget,
    _describe_entity,
    _edw_models,
    invalidate_edw_caches,
)

MAX_BULK_ENTITIES = 10000
ATTR_CHAR_OR_MARK = 3  # is_characteristic (1) | is_mark (2)
ATTR_RELATION = 4      # is_relation (4)
SAFE_VIEW_CLASS_RE = re.compile(r"^[A-Za-z0-9_-]+( [A-Za-z0-9_-]+)*$")
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(val: object) -> str:
    text = "" if val is None else str(val)
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return "'" + text
    return text


def _editable_relation_term_choices() -> list[tuple[int, str]]:
    Term, *_ = _edw_models()
    qs = (
        Term.objects.filter(active=True)
        .order_by("tree_id", "lft", "id")
        .only("id", "name", "slug", "attributes")
    )
    return [
        (t.pk, f"{t.name} ({t.slug})")
        for t in qs
        if (int(t.attributes or 0) & ATTR_RELATION) != 0
    ]


def _editable_mark_term_choices() -> list[tuple[int, str]]:
    Term, *_ = _edw_models()
    qs = (
        Term.objects.filter(active=True)
        .order_by("tree_id", "lft", "id")
        .only("id", "name", "path", "attributes", "system_flags")
    )
    out: list[tuple[int, str]] = []
    for t in qs:
        attrs = int(t.attributes or 0)
        flags = int(t.system_flags or 0)
        if (attrs & ATTR_CHAR_OR_MARK) == 0 or (flags & EXTERNAL_TAGGING_FLAG) != 0:
            continue
        kind = "Характеристика" if (attrs & 1) else "Метка"
        out.append((t.pk, f"{t.name} [{kind}] ({t.path})"))
    return out


def _editable_datamart_choices() -> list[tuple[int, str]]:
    _Term, DataMart, *_ = _edw_models()
    qs = DataMart.objects.order_by("tree_id", "lft", "id").only("id", "name", "slug", "level", "active")
    out: list[tuple[int, str]] = []
    for dm in qs:
        indent = "— " * max(0, int(dm.level or 0))
        state = "" if dm.active else " [скрыта]"
        out.append((dm.pk, f"{indent}{dm.name} ({dm.slug}){state}"))
    return out


# =============================================================================
# Bulk Action Configuration Forms
# =============================================================================

class _BulkRawWorkingTermsField(forms.Field):
    """Tree widget field parsing editable term IDs; XOR check runs in form.clean()."""

    widget = EdwWorkingTermsWidget

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("label", "Рабочие термины (иерархическое дерево EDW)")
        super().__init__(*args, **kwargs)

    def clean(self, value) -> list[int]:
        Term, *_ = _edw_models()
        parsed: list[int] = []
        for item in (value or ()):
            try:
                tid = int(item)
            except (TypeError, ValueError):
                raise ValidationError("Идентификатор термина должен быть положительным числом.")
            if not (1 <= tid <= 2**31 - 1):
                raise ValidationError("Идентификатор термина вне диапазона.")
            parsed.append(tid)
        parsed = sorted(set(parsed))
        if not parsed:
            return []
        rows = list(Term.objects.filter(pk__in=parsed).only("id", "name", "active", "system_flags"))
        if len(rows) != len(parsed):
            raise ValidationError("Один из выбранных терминов не найден.")
        for t in rows:
            if not t.active or (int(t.system_flags or 0) & EXTERNAL_TAGGING_FLAG) != 0:
                raise ValidationError(f"Термин «{t.name}» управляется системой и недоступен для ручного изменения.")
        return parsed


class BulkWorkingTermsForm(forms.Form):
    MODE_CHOICES = (
        ("add", "Добавить выбранные термины (сохраняя остальные рабочие теги)"),
        ("remove", "Снять выбранные термины у отмеченных объектов"),
        ("replace", "Заменить все рабочие термины отмеченных объектов выбранным набором"),
    )
    mode = forms.ChoiceField(
        label="Режим изменения рабочих терминов",
        choices=MODE_CHOICES,
        initial="add",
        widget=forms.RadioSelect,
    )
    term_ids = _BulkRawWorkingTermsField()

    def clean(self):
        Term, *_ = _edw_models()
        cleaned = super().clean()
        mode = cleaned.get("mode")
        tids = sorted(set(cleaned.get("term_ids") or ()))
        if mode in ("add", "remove") and not tids:
            raise ValidationError("Выберите хотя бы один рабочий термин для добавления или снятия.")
        if mode in ("add", "replace") and tids:
            xor_counts: dict[int, list[str]] = defaultdict(list)
            for t in Term.objects.filter(pk__in=tids).select_related("parent"):
                if t.parent_id and t.parent and t.parent.semantic_rule == Term.XOR_RULE:
                    xor_counts[t.parent_id].append(t.name)
            for p_id, names in xor_counts.items():
                if len(names) > 1:
                    p_name = Term.objects.filter(pk=p_id).values_list("name", flat=True).first() or str(p_id)
                    raise ValidationError(
                        f"Нарушено правило «Исключающее ИЛИ» в ветке «{p_name}»: "
                        f"нельзя одновременно выбрать {', '.join(names)}."
                    )
        cleaned["term_ids"] = tids
        return cleaned


class BulkRelationsForm(forms.Form):
    MODE_CHOICES = (
        ("add", "Добавить связи с указанными объектами"),
        ("replace_for_term", "Заменить все связи по выбранному отношению указанными объектами"),
        ("remove", "Удалить связи с указанными объектами"),
    )
    mode = forms.ChoiceField(
        label="Режим изменения отношений",
        choices=MODE_CHOICES,
        initial="add",
        widget=forms.RadioSelect,
    )
    term_id = forms.TypedChoiceField(label="Термин-отношение", coerce=int)
    target_ids_text = forms.CharField(
        label="ID целевых объектов (субъектов связи, через запятую)",
        required=False,
        max_length=2000,
        help_text="Найдите целевые объекты через строку поиска ниже или укажите их ID через запятую.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = _editable_relation_term_choices()
        self.fields["term_id"].choices = choices

    def clean(self):
        _Term, _DataMart, Entity, *_ = _edw_models()
        cleaned = super().clean()
        if not self.fields["term_id"].choices:
            raise ValidationError("В тематической модели нет активных терминов с атрибутом «Отношение».")
        mode = cleaned.get("mode")
        raw_text = (cleaned.get("target_ids_text") or "").strip()
        target_ids: list[int] = []
        if raw_text:
            for chunk in re.split(r"[\s,;]+", raw_text):
                tok = chunk.strip()
                if not tok:
                    continue
                if not tok.isascii() or not tok.isdigit() or not (1 <= int(tok) < 2**31):
                    raise ValidationError(f"Некорректный ID целевого объекта: «{tok}».")
                target_ids.append(int(tok))
        target_ids = sorted(set(target_ids))
        if len(target_ids) > 200:
            raise ValidationError("За одну операцию можно указать не более 200 целевых объектов.")
        if mode in ("add", "remove") and not target_ids:
            raise ValidationError("Укажите хотя бы один целевой объект (субъект отношения).")
        if target_ids:
            existing = set(Entity.objects.filter(pk__in=target_ids).values_list("pk", flat=True))
            missing = sorted(set(target_ids) - existing)
            if missing:
                raise ValidationError(f"Целевые объекты не найдены в хранилище: {', '.join(map(str, missing))}.")
        cleaned["target_ids"] = target_ids
        return cleaned


class BulkAdditionalMarksForm(forms.Form):
    MODE_CHOICES = (
        ("upsert", "Установить / обновить значение характеристики или метки"),
        ("remove", "Удалить выбранную характеристику или метку у объектов"),
    )
    mode = forms.ChoiceField(
        label="Режим изменения дополнительной характеристики / метки",
        choices=MODE_CHOICES,
        initial="upsert",
        widget=forms.RadioSelect,
    )
    term_id = forms.TypedChoiceField(label="Термин характеристики или метки", coerce=int)
    value = forms.CharField(label="Значение", required=False, max_length=255)
    view_class = forms.CharField(
        label="Классы представления (View Class, необязательно)",
        required=False,
        max_length=255,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["term_id"].choices = _editable_mark_term_choices()

    def clean(self):
        cleaned = super().clean()
        if not self.fields["term_id"].choices:
            raise ValidationError("В тематической модели нет активных терминов с атрибутом «Характеристика» или «Метка».")
        mode = cleaned.get("mode")
        val = (cleaned.get("value") or "").strip()
        vcls = " ".join((cleaned.get("view_class") or "").strip().split())
        if mode == "upsert":
            if not val:
                raise ValidationError("Введите непустое значение характеристики или метки.")
            if any(ord(ch) < 32 for ch in val):
                raise ValidationError("Значение содержит недопустимые управляющие символы.")
            if vcls and not SAFE_VIEW_CLASS_RE.fullmatch(vcls):
                raise ValidationError("Классы представления могут содержать только латиницу, цифры, дефис и подчёркивание.")
        else:
            val = ""
            vcls = ""
        cleaned["value"] = val
        cleaned["view_class"] = vcls
        return cleaned


class BulkDataMartsForm(forms.Form):
    MODE_CHOICES = (
        ("add", "Привязать выбранные объекты к отмеченным витринам данных"),
        ("remove", "Отвязать выбранные объекты от отмеченных витрин данных"),
        ("replace", "Заменить список связанных витрин данных выбранным набором"),
    )
    mode = forms.ChoiceField(
        label="Режим изменения связанных витрин данных",
        choices=MODE_CHOICES,
        initial="add",
        widget=forms.RadioSelect,
    )
    data_mart_ids = forms.TypedMultipleChoiceField(
        label="Витрины данных",
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["data_mart_ids"].choices = _editable_datamart_choices()

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get("mode")
        dm_ids = sorted(set(cleaned.get("data_mart_ids") or ()))
        if mode in ("add", "remove") and not dm_ids:
            raise ValidationError("Выберите хотя бы одну витрину данных.")
        cleaned["data_mart_ids"] = dm_ids
        return cleaned


class BulkActiveFlagForm(forms.Form):
    active = forms.TypedChoiceField(
        label="Новое состояние активности объектов в хранилище данных (EDW)",
        choices=(
            ("1", "Активен (включить в выборки, фасеты и витрины EDW)"),
            ("0", "Скрыт / неактивен (исключить из выборок и витрин EDW без удаления записи)"),
        ),
        coerce=lambda v: str(v) == "1",
        initial="1",
        widget=forms.RadioSelect,
    )


class BulkRevalidateForm(forms.Form):
    confirm = forms.BooleanField(
        label="Подтверждаю пересчёт системных терминов типа Entity, состояний и дат добавления",
        initial=True,
        required=True,
    )


class BulkExportForm(forms.Form):
    export_format = forms.ChoiceField(
        label="Формат выгрузки",
        choices=(
            ("csv", "CSV (UTF-8 с BOM, совместим с Excel)"),
            ("jsonl", "JSONL (построчный JSON для аналитических пайплайнов)"),
        ),
        initial="csv",
        widget=forms.RadioSelect,
    )
    include_terms = forms.BooleanField(
        label="Включить привязанные термины EDW (системные и рабочие)",
        initial=True,
        required=False,
    )
    include_relations = forms.BooleanField(
        label="Включить связи объекта (EntityRelation)",
        initial=True,
        required=False,
    )


# =============================================================================
# Preview, Transactional Execution & Export Helpers
# =============================================================================

def build_selection_preview(queryset) -> dict:
    _Term, _DataMart, Entity, *_ = _edw_models()
    total = queryset.count()
    pks = list(queryset.values_list("pk", flat=True)[:MAX_BULK_ENTITIES])
    capped = total > len(pks)

    type_counts: Counter[str] = Counter()
    samples: list[dict] = []
    app_label = Entity._meta.app_label

    sample_objs = list(Entity.objects.filter(pk__in=pks[:25]).order_by("-pk"))
    for ent in sample_objs:
        desc = _describe_entity(ent)
        samples.append(
            {
                **desc,
                "active": bool(ent.active),
                "change_url": reverse(f"admin:{app_label}_{desc['type']}_change", args=[ent.pk]),
            }
        )

    for (ctype_model,) in (
        Entity.objects.non_polymorphic()
        .filter(pk__in=pks)
        .values_list("polymorphic_ctype__model")
        .order_by()
    ):
        type_counts[ctype_model or "entity"] += 1

    model_titles = {}
    for subcls in [Entity, *Entity.get_all_subclasses()]:
        model_titles[subcls._meta.model_name] = str(subcls._meta.verbose_name)

    type_summary = [
        {"label": model_titles.get(m_slug, m_slug), "count": count}
        for m_slug, count in sorted(type_counts.items(), key=lambda x: (-x[1], x[0]))
    ]
    return {
        "total": total,
        "pks": pks,
        "capped": capped,
        "type_summary": type_summary,
        "samples": samples,
    }


def _apply_bulk_working_terms(pks: list[int], mode: str, term_ids: list[int]) -> dict:
    Term, _DataMart, Entity, *_ = _edw_models()
    through = Entity.terms.through

    editable_all_ids = {
        t.pk
        for t in Term.objects.filter(active=True).only("id", "system_flags")
        if (int(t.system_flags or 0) & EXTERNAL_TAGGING_FLAG) == 0
    }
    xor_siblings_to_clear: set[int] = set()
    if mode == "add" and term_ids:
        xor_parent_ids = [
            t.parent_id
            for t in Term.objects.filter(pk__in=term_ids).select_related("parent")
            if t.parent_id and t.parent and t.parent.semantic_rule == Term.XOR_RULE
        ]
        if xor_parent_ids:
            xor_siblings_to_clear = set(
                Term.objects.filter(parent_id__in=xor_parent_ids)
                .exclude(pk__in=term_ids)
                .values_list("pk", flat=True)
            ) & editable_all_ids

    existing_by_entity: dict[int, set[int]] = defaultdict(set)
    for eid, tid in through.objects.filter(entity_id__in=pks, term_id__in=editable_all_ids).values_list(
        "entity_id", "term_id"
    ):
        existing_by_entity[eid].add(tid)

    want_set = set(term_ids)
    updated = 0
    unchanged = 0
    to_delete_pairs: list[tuple[int, int]] = []
    to_create_objs = []

    with transaction.atomic():
        for eid in pks:
            cur = existing_by_entity.get(eid, set())
            if mode == "add":
                nxt = (cur - xor_siblings_to_clear) | want_set
            elif mode == "remove":
                nxt = cur - want_set
            else:  # replace
                nxt = set(want_set)

            if nxt == cur:
                unchanged += 1
                continue
            updated += 1
            for rem_tid in (cur - nxt):
                to_delete_pairs.append((eid, rem_tid))
            for add_tid in sorted(nxt - cur):
                to_create_objs.append(through(entity_id=eid, term_id=add_tid))

        if to_delete_pairs:
            by_tid: dict[int, list[int]] = defaultdict(list)
            for eid, tid in to_delete_pairs:
                by_tid[tid].append(eid)
            for tid, eids in by_tid.items():
                through.objects.filter(term_id=tid, entity_id__in=eids).delete()
        if to_create_objs:
            through.objects.bulk_create(to_create_objs, ignore_conflicts=True)

    if updated:
        invalidate_edw_caches(entity_ids=pks)
    return {"updated": updated, "unchanged": unchanged}


def _apply_bulk_relations(pks: list[int], mode: str, term_id: int, target_ids: list[int]) -> dict:
    _Term, _DataMart, _Entity, EntityRelation, *_ = _edw_models()
    existing_by_ent: dict[int, set[int]] = defaultdict(set)
    for from_id, to_id in EntityRelation.objects.filter(from_entity_id__in=pks, term_id=term_id).values_list(
        "from_entity_id", "to_entity_id"
    ):
        existing_by_ent[from_id].add(to_id)

    updated = 0
    unchanged = 0
    to_create = []
    with transaction.atomic():
        for eid in pks:
            cur = existing_by_ent.get(eid, set())
            valid_targets = {tid for tid in target_ids if tid != eid}
            if mode == "add":
                nxt = cur | valid_targets
            elif mode == "remove":
                nxt = cur - valid_targets
            else:  # replace_for_term
                nxt = valid_targets

            if nxt == cur:
                unchanged += 1
                continue
            updated += 1
            rem = cur - nxt
            if rem:
                EntityRelation.objects.filter(from_entity_id=eid, term_id=term_id, to_entity_id__in=rem).delete()
            for add_to in sorted(nxt - cur):
                to_create.append(EntityRelation(from_entity_id=eid, to_entity_id=add_to, term_id=term_id))
        if to_create:
            EntityRelation.objects.bulk_create(to_create, ignore_conflicts=True)

    if updated:
        invalidate_edw_caches(entity_ids=pks)
    return {"updated": updated, "unchanged": unchanged}


def _apply_bulk_additional_marks(pks: list[int], mode: str, term_id: int, value: str, view_class: str) -> dict:
    from edw.models.related import AdditionalEntityCharacteristicOrMarkModel

    MarkModel = AdditionalEntityCharacteristicOrMarkModel.materialized
    updated = 0
    unchanged = 0
    with transaction.atomic():
        if mode == "remove":
            existing_eids = set(
                MarkModel.objects.filter(entity_id__in=pks, term_id=term_id).values_list("entity_id", flat=True)
            )
            if existing_eids:
                MarkModel.objects.filter(entity_id__in=existing_eids, term_id=term_id).delete()
            updated = len(existing_eids)
            unchanged = len(pks) - updated
        else:
            existing = {
                row.entity_id: row
                for row in MarkModel.objects.filter(entity_id__in=pks, term_id=term_id)
            }
            to_create = []
            for eid in pks:
                cur_row = existing.get(eid)
                if cur_row is None:
                    to_create.append(
                        MarkModel(entity_id=eid, term_id=term_id, value=value, view_class=view_class or None)
                    )
                    updated += 1
                elif cur_row.value != value or (cur_row.view_class or "") != view_class:
                    cur_row.value = value
                    cur_row.view_class = view_class or None
                    cur_row.save(update_fields=["value", "view_class"])
                    updated += 1
                else:
                    unchanged += 1
            if to_create:
                MarkModel.objects.bulk_create(to_create)

    if updated:
        invalidate_edw_caches(entity_ids=pks)
    return {"updated": updated, "unchanged": unchanged}


def _apply_bulk_datamarts(pks: list[int], mode: str, data_mart_ids: list[int]) -> dict:
    from edw.models.related import EntityRelatedDataMartModel

    RelDM = EntityRelatedDataMartModel.materialized
    existing_by_ent: dict[int, set[int]] = defaultdict(set)
    for eid, dmid in RelDM.objects.filter(entity_id__in=pks).values_list("entity_id", "data_mart_id"):
        existing_by_ent[eid].add(dmid)

    want = set(data_mart_ids)
    updated = 0
    unchanged = 0
    to_create = []
    with transaction.atomic():
        for eid in pks:
            cur = existing_by_ent.get(eid, set())
            if mode == "add":
                nxt = cur | want
            elif mode == "remove":
                nxt = cur - want
            else:
                nxt = set(want)
            if nxt == cur:
                unchanged += 1
                continue
            updated += 1
            rem = cur - nxt
            if rem:
                RelDM.objects.filter(entity_id=eid, data_mart_id__in=rem).delete()
            for add_dm in sorted(nxt - cur):
                to_create.append(RelDM(entity_id=eid, data_mart_id=add_dm))
        if to_create:
            RelDM.objects.bulk_create(to_create, ignore_conflicts=True)

    if updated:
        invalidate_edw_caches(entity_ids=pks)
    return {"updated": updated, "unchanged": unchanged}


def _apply_bulk_active_flag(pks: list[int], active: bool) -> dict:
    _Term, _DataMart, Entity, *_ = _edw_models()
    with transaction.atomic():
        qs_diff = Entity.objects.non_polymorphic().filter(pk__in=pks).exclude(active=active)
        updated = qs_diff.update(active=active, updated_at=timezone.now())
    unchanged = max(0, len(pks) - updated)
    if updated:
        invalidate_edw_caches(entity_ids=pks)
    return {"updated": updated, "unchanged": unchanged}


def _apply_bulk_revalidate_terms(pks: list[int]) -> dict:
    _Term, _DataMart, Entity, *_ = _edw_models()
    through = Entity.terms.through
    updated = 0
    unchanged = 0
    with transaction.atomic():
        for ent in Entity.objects.filter(pk__in=pks):
            real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
            before = set(through.objects.filter(entity_id=real.pk).values_list("term_id", flat=True))
            if hasattr(real, "validate_terms"):
                real.validate_terms()
            after = set(through.objects.filter(entity_id=real.pk).values_list("term_id", flat=True))
            if before != after:
                updated += 1
            else:
                unchanged += 1
    invalidate_edw_caches(entity_ids=pks)
    return {"requested": len(pks), "updated": updated, "unchanged": unchanged}


def _export_selected_entities_response(
    pks: list[int],
    *,
    fmt: str,
    include_terms: bool,
    include_relations: bool,
) -> HttpResponse:
    _Term, _DataMart, Entity, EntityRelation, *_ = _edw_models()
    entities = list(Entity.objects.filter(pk__in=pks).order_by("pk"))

    terms_by_eid: dict[int, list[str]] = defaultdict(list)
    if include_terms and pks:
        through = Entity.terms.through
        for eid, tpath in (
            through.objects.filter(entity_id__in=pks)
            .select_related("term")
            .order_by("term__tree_id", "term__lft")
            .values_list("entity_id", "term__path")
        ):
            terms_by_eid[eid].append(tpath)

    rels_by_eid: dict[int, list[str]] = defaultdict(list)
    if include_relations and pks:
        for from_id, tslug, to_id in (
            EntityRelation.objects.filter(from_entity_id__in=pks)
            .select_related("term")
            .order_by("term__slug", "to_entity_id")
            .values_list("from_entity_id", "term__slug", "to_entity_id")
        ):
            rels_by_eid[from_id].append(f"{tslug}:#{to_id}")

    stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "jsonl":
        lines = []
        for ent in entities:
            desc = _describe_entity(ent)
            row = {
                "id": ent.pk,
                "type": desc["type"],
                "type_label": desc["type_label"],
                "name": desc["label"],
                "active": bool(ent.active),
                "created_at": ent.created_at.isoformat() if ent.created_at else None,
                "updated_at": ent.updated_at.isoformat() if ent.updated_at else None,
            }
            if include_terms:
                row["terms"] = terms_by_eid.get(ent.pk, [])
            if include_relations:
                row["relations"] = rels_by_eid.get(ent.pk, [])
            lines.append(json.dumps(row, ensure_ascii=False))
        resp = HttpResponse("\n".join(lines) + ("\n" if lines else ""), content_type="application/x-ndjson; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="edw_entities_{stamp}.jsonl"'
        return resp

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel
    writer = csv.writer(buf, delimiter=";")
    headers = ["ID", "Тип", "Наименование", "Активен", "Создан", "Обновлён"]
    if include_terms:
        headers.append("Термины EDW")
    if include_relations:
        headers.append("Отношения")
    writer.writerow(headers)

    for ent in entities:
        desc = _describe_entity(ent)
        row = [
            str(ent.pk),
            _sanitize_csv_cell(desc["type_label"]),
            _sanitize_csv_cell(desc["label"]),
            "1" if ent.active else "0",
            ent.created_at.isoformat() if ent.created_at else "",
            ent.updated_at.isoformat() if ent.updated_at else "",
        ]
        if include_terms:
            row.append(_sanitize_csv_cell(", ".join(terms_by_eid.get(ent.pk, ()))))
        if include_relations:
            row.append(_sanitize_csv_cell(", ".join(rels_by_eid.get(ent.pk, ()))))
        writer.writerow(row)

    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="edw_entities_{stamp}.csv"'
    return resp


# =============================================================================
# EntityBulkActionsMixin
# =============================================================================

class EntityBulkActionsMixin:
    """Equips Entity & Polymorphic child ModelAdmins with GoGen MDM's 7 EDW bulk actions."""

    bulk_action_template = "edw/admin/modern/entity_bulk_action.html"
    EDW_BULK_ACTIONS = (
        "bulk_update_working_terms",
        "bulk_update_relations",
        "bulk_update_additional_marks",
        "bulk_update_related_datamarts",
        "bulk_set_active_flag",
        "bulk_revalidate_terms",
        "bulk_export_entities",
    )

    def _render_or_apply_bulk_action(
        self,
        request,
        queryset,
        *,
        action_name: str,
        title: str,
        subtitle: str,
        form_class,
        apply_fn=None,
        format_success_message=None,
        handle_response_fn=None,
        extra_context: dict | None = None,
    ):
        _Term, _DataMart, Entity, *_ = _edw_models()
        preview = build_selection_preview(queryset)
        status_code = 200
        is_apply = request.POST.get("apply_bulk") == "1"
        form = form_class(request.POST if is_apply else None)

        if is_apply and form.is_valid():
            if handle_response_fn is not None:
                return handle_response_fn(preview["pks"], form.cleaned_data)
            try:
                report = apply_fn(preview["pks"], form.cleaned_data)
                msg = format_success_message(report, form.cleaned_data)
                self.message_user(request, msg, level=messages.SUCCESS)
                return None
            except ValidationError as exc:
                form.add_error(None, exc)
                status_code = 400
            except DatabaseError:
                form.add_error(None, "База данных отклонила пакетную операцию из-за ограничений целостности.")
                status_code = 400
        elif is_apply:
            status_code = 400

        selected_raw = request.POST.getlist(helpers.ACTION_CHECKBOX_NAME)
        select_across = "1" if str(request.POST.get("select_across", "0")) in ("1", "True", "true") else "0"
        if not selected_raw and preview["pks"]:
            selected_raw = [str(preview["pks"][0])]

        app_label = Entity._meta.app_label
        ctx = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": title,
            "model_plural_title": str(self.model._meta.verbose_name_plural),
            "action_name": action_name,
            "action_hint": subtitle,
            "form": form,
            "preview": preview,
            "selected_ids": selected_raw,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            "select_across": select_across,
            "cancel_url": request.get_full_path(),
            "lookup_url": reverse(f"admin:{app_label}_entity_relation_lookup"),
            **(extra_context or {}),
        }
        return TemplateResponse(request, self.bulk_action_template, ctx, status=status_code)

    @admin.action(description="Изменить рабочие термины для выбранных объектов")
    def bulk_update_working_terms(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_update_working_terms",
            title="Массовое изменение рабочих терминов EDW",
            subtitle=(
                "Добавление, снятие или замена рабочих терминов тематической модели. "
                "Системные термины (типы Entity, состояния, даты добавления) защищены от перезаписи."
            ),
            form_class=BulkWorkingTermsForm,
            apply_fn=lambda pks, cd: _apply_bulk_working_terms(pks, cd["mode"], cd["term_ids"]),
            format_success_message=lambda rep, _cd: (
                f"Рабочие термины обновлены у {rep['updated']} объектов (без изменений: {rep['unchanged']})."
            ),
        )

    @admin.action(description="Изменить отношения (связи) для выбранных объектов")
    def bulk_update_relations(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_update_relations",
            title="Массовое изменение отношений (связей) объектов EDW",
            subtitle="Пакетное добавление, замена или удаление связей EntityRelation (автор, связанные материалы и др.).",
            form_class=BulkRelationsForm,
            apply_fn=lambda pks, cd: _apply_bulk_relations(pks, cd["mode"], cd["term_id"], cd["target_ids"]),
            format_success_message=lambda rep, _cd: (
                f"Отношения обновлены у {rep['updated']} объектов (без изменений: {rep['unchanged']})."
            ),
            extra_context={"show_relation_picker": True},
        )

    @admin.action(description="Изменить доп. характеристики или метки для выбранных объектов")
    def bulk_update_additional_marks(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_update_additional_marks",
            title="Массовое изменение дополнительных характеристик и меток",
            subtitle="Пакетная установка, обновление или удаление характеристик и меток EDW у выбранных объектов.",
            form_class=BulkAdditionalMarksForm,
            apply_fn=lambda pks, cd: _apply_bulk_additional_marks(
                pks, cd["mode"], cd["term_id"], cd["value"], cd["view_class"]
            ),
            format_success_message=lambda rep, _cd: (
                f"Дополнительные характеристики/метки обновлены у {rep['updated']} объектов "
                f"(без изменений: {rep['unchanged']})."
            ),
        )

    @admin.action(description="Изменить связанные витрины данных для выбранных объектов")
    def bulk_update_related_datamarts(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_update_related_datamarts",
            title="Массовое изменение связанных витрин данных",
            subtitle="Пакетная привязка или отвязка выбранных объектов к витринам данных (EntityRelatedDataMart).",
            form_class=BulkDataMartsForm,
            apply_fn=lambda pks, cd: _apply_bulk_datamarts(pks, cd["mode"], cd["data_mart_ids"]),
            format_success_message=lambda rep, _cd: (
                f"Привязка к витринам данных обновлена у {rep['updated']} объектов (без изменений: {rep['unchanged']})."
            ),
            extra_context={"enable_choice_filter": True},
        )

    @admin.action(description="Установить активность в EDW (активен / скрыт)")
    def bulk_set_active_flag(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_set_active_flag",
            title="Массовое изменение активности объектов в хранилище (EDW)",
            subtitle="Включение или скрытие объектов из витрин и семантических выборок EDW без удаления записей.",
            form_class=BulkActiveFlagForm,
            apply_fn=lambda pks, cd: _apply_bulk_active_flag(pks, bool(cd["active"])),
            format_success_message=lambda rep, cd: (
                f"Статус «{'Активен' if cd['active'] else 'Скрыт'}» установлен для {rep['updated']} объектов "
                f"(уже имели этот статус: {rep['unchanged']})."
            ),
        )

    @admin.action(description="Пересчитать системные термины и проекции EDW")
    def bulk_revalidate_terms(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_revalidate_terms",
            title="Массовая перевалидация системных терминов EDW",
            subtitle="Сверка и восстановление системных терминов типа Entity, состояний выпуска и дат добавления.",
            form_class=BulkRevalidateForm,
            apply_fn=lambda pks, _cd: _apply_bulk_revalidate_terms(pks),
            format_success_message=lambda rep, _cd: (
                f"Системные термины проверены для {rep['requested']} объектов "
                f"(обновлено: {rep['updated']}, актуальны без изменений: {rep['unchanged']})."
            ),
        )

    @admin.action(description="Экспортировать выбранные объекты (CSV / JSONL)")
    def bulk_export_entities(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_export_entities",
            title="Экспорт выделенной выборки объектов хранилища",
            subtitle="Формирование реестра отфильтрованных объектов в формате CSV (Excel) или JSONL.",
            form_class=BulkExportForm,
            handle_response_fn=lambda pks, cd: _export_selected_entities_response(
                pks,
                fmt=cd["export_format"],
                include_terms=bool(cd.get("include_terms")),
                include_relations=bool(cd.get("include_relations")),
            ),
            extra_context={"submit_label": "Скачать файл выгрузки"},
        )
