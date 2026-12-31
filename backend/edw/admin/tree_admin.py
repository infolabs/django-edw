"""GoGen MDM zero-jQuery Tree + Grid + Detail Admin suite for Term and DataMart
(upstreamed into base ``django-edw``).

Replaces legacy ``DjangoMpttAdmin`` / ``jqTree`` with:
- ``ModernTermAdmin``: stepped Jinn/GoGen tree & flat grid views, drag-and-drop MPTT
  ``move/`` respecting ``system_flags``, ``rebuild/``, entity class taxonomy health check,
  bottom SVG legend, and searchable lazy-tree ``parent-lookup/`` picker on add/change forms.
- ``ModernDataMartAdmin``: stepped tree & rich grid views with live entity counts and API
  shortcuts, drag-and-drop MPTT ``move/``, ``rebuild/``, ``DataMartTermTreeWidget``
  (positive + NOT exclusions), interactive ``DataMartRelation`` multi-subject AJAX picker,
  optional ``DataMartPermission`` user lookup matrix, and paginated entity preview.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from django import forms
from django.apps import apps
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import NoReverseMatch, path, reverse
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from mptt.exceptions import InvalidMove

from .modern import (
    DataMartSignedTermsField,
    _describe_entity,
    _edw_models,
    _relation_terms_choices,
    apply_semantic_term_filter,
    invalidate_edw_caches,
    parse_positive_int,
)

SAFE_VIEW_CLASS_RE = re.compile(r"^[A-Za-z0-9_-]+( [A-Za-z0-9_-]+){0,15}\Z")

TERM_FLAG_LABELS = (
    ("active", "Активность"),
    ("characteristic", "Характеристика"),
    ("mark", "Метка"),
    ("relation", "Отношение"),
    ("system", "Системные флаги"),
)

TERM_SYSTEM_FLAG_CHOICES = (
    (1, "Запрет удаления"),
    (2, "Запрет смены родителя"),
    (4, "Запрет смены синонима"),
    (8, "Запрет смены семантического правила"),
    (16, "Запрет дочерних терминов"),
    (32, "Запрет внешнего тегирования"),
    (64, "Точное совпадение (без поддерева потомков)"),
)

DATAMART_SYSTEM_FLAG_CHOICES = (
    (1, "Запрет удаления"),
    (2, "Запрет смены родителя"),
    (4, "Запрет смены синонима"),
    (8, "Запрет дочерних витрин"),
    (16, "Запрет смены терминов"),
)
DATAMART_SYSTEM_FLAG_MAP = dict(DATAMART_SYSTEM_FLAG_CHOICES)

DIRECTION_CHOICES = (
    ("b", "Двунаправленная (↔)"),
    ("f", "Прямая (→)"),
    ("r", "Обратная (←)"),
)
DIRECTION_MAP = {
    "b": "↔ двунаправленная",
    "f": "→ прямая",
    "r": "← обратная",
}

RUS_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _auto_slug(text: str, max_len: int = 50) -> str:
    lower = (text or "").strip().lower()
    translit = "".join(RUS_TRANSLIT.get(ch, ch) for ch in lower)
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", translit)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    return (cleaned or slugify(text) or "node")[:max_len]


def _optional_permission_model():
    try:
        from edw.models.related import DataMartPermissionModel

        model = DataMartPermissionModel.materialized
        # Verify customer relation is resolvable
        _ = model._meta.get_field("customer").remote_field.model
        return model
    except (ImproperlyConfigured, ImportError, LookupError, RuntimeError, AttributeError):
        return None


def _datamart_relation_model():
    from edw.models.related import DataMartRelationModel

    return DataMartRelationModel.materialized


def _entity_related_datamart_model():
    from edw.models.related import EntityRelatedDataMartModel

    return EntityRelatedDataMartModel.materialized


def _term_kind_meta(Term, rule: int, mode: int) -> dict:
    rules = {
        Term.OR_RULE: ("OR", "ИЛИ"),
        Term.XOR_RULE: ("XOR", "Исключающее ИЛИ"),
        Term.AND_RULE: ("AND", "И"),
    }
    modes = {
        Term.STANDARD_SPECIFICATION: "Стандартный",
        Term.EXPANDED_SPECIFICATION: "Расширенный",
        Term.REDUCED_SPECIFICATION: "Сокращённый",
    }
    code, label = rules.get(rule, ("?", "Неизвестное правило"))
    return {
        "code": code,
        "label": label,
        "icon": f"edw/img/admin/semantic_rules/{rule}.png" if rule in rules else "",
        "mode": modes.get(mode, "Стандартный"),
        "mode_id": mode,
        "overlay": (
            f"edw/img/admin/specification_modes/{mode}.png"
            if mode in (Term.EXPANDED_SPECIFICATION, Term.REDUCED_SPECIFICATION)
            else ""
        ),
    }


def _term_presentation(Term, term) -> dict:
    attrs = int(term.attributes or 0)
    states = (
        bool(term.active),
        bool(attrs & 1),
        bool(attrs & 2),
        bool(attrs & 4),
        bool(int(term.system_flags or 0)),
    )
    return {
        "kind": _term_kind_meta(Term, term.semantic_rule, term.specification_mode),
        "tags": (term.view_class or "").split(),
        "flags": [
            (key, label, state)
            for (key, label), state in zip(TERM_FLAG_LABELS, states, strict=True)
        ],
    }


def _inspect_entity_class_terms() -> tuple[dict[str, type], list[tuple[str, str]]]:
    """Map ``entity/...`` system term paths to concrete ``Entity`` subclasses & report missing ones.

    Supports both flat class terms (``entity/publication``) and EDW wrapper branches
    (``entity/publication_wrapper/publication`` or custom ``WRAPPER_SLUG`` / descendant slugs),
    matching ``EntityModel.get_entities_types()`` and ``EntityModel.validate_term_model()``.
    """
    from edw.models.entity import get_polymorphic_ancestors_models

    Term, _DataMart, Entity, *_ = _edw_models()
    family = [
        m
        for m in apps.get_models()
        if issubclass(m, Entity) and not m._meta.proxy and not m._meta.abstract and not m._meta.swapped
    ]
    family_set = set(family)
    root_slug = Entity.__name__.lower()
    entity_terms = list(
        Term.objects.filter(Q(path=root_slug) | Q(path__startswith=f"{root_slug}/"))
        .only("id", "slug", "path", "level")
        .order_by("level", "id")
    )
    existing_paths = {t.path for t in entity_terms if t.path}

    def _has_ordered_segments(term_path: str, required: list[str]) -> bool:
        parts = term_path.split("/")
        pos = 0
        for seg in required:
            try:
                pos = parts.index(seg, pos) + 1
            except ValueError:
                return False
        return bool(parts) and parts[-1] == required[-1]

    path_to_model: dict[str, type] = {}
    problems: list[tuple[str, str]] = []
    for model in family:
        chain = [m for m in get_polymorphic_ancestors_models(model) if m in family_set]
        if not chain:
            chain = [Entity, model] if model is not Entity else [Entity]
        segments: list[str] = []
        class_slugs: list[str] = []
        for cls in chain:
            w_slug = cls.__dict__.get("WRAPPER_SLUG")
            if not w_slug:
                for base in cls.__mro__[1:]:
                    if base in family_set:
                        break
                    if "WRAPPER_SLUG" in base.__dict__ and base.__dict__["WRAPPER_SLUG"]:
                        w_slug = base.__dict__["WRAPPER_SLUG"]
                        break
            if w_slug:
                segments.append(str(w_slug))
            cls_slug = cls.__name__.lower()
            segments.append(cls_slug)
            class_slugs.append(cls_slug)

        canonical_path = "/".join(segments)
        resolved_path: str | None = None
        if canonical_path in existing_paths:
            resolved_path = canonical_path
        elif model is not Entity:
            wrapper_path = "/".join([*segments[:-1], f"{segments[-1]}_wrapper", segments[-1]])
            if wrapper_path in existing_paths:
                resolved_path = wrapper_path
            else:
                target_slug = segments[-1]
                for t in entity_terms:
                    if t.slug == target_slug and t.path and _has_ordered_segments(t.path, class_slugs):
                        resolved_path = t.path
                        break

        if resolved_path is not None:
            path_to_model[resolved_path] = model
        else:
            path_to_model[canonical_path] = model
            problems.append((model._meta.label, f"Отсутствует системный термин «{canonical_path}»"))

    problems.sort(key=lambda item: item[0])
    return path_to_model, problems


def _recompute_subtree_paths(model_cls, root_obj) -> dict[str, str]:
    """Ensure ``path`` is up-to-date on ``root_obj`` and all descendants after MPTT move."""
    root_obj.refresh_from_db()
    family = list(
        model_cls.objects.filter(
            tree_id=root_obj.tree_id,
            lft__gte=root_obj.lft,
            rght__lte=root_obj.rght,
        ).order_by("lft")
    )
    by_id: dict[int, object] = {}
    if root_obj.parent_id:
        ancs = list(root_obj.get_ancestors())
        for a in ancs:
            by_id[a.pk] = a
    updated_paths: dict[str, str] = {}
    for item in family:
        by_id[item.pk] = item
        parent = by_id.get(item.parent_id)
        if parent is None and item.parent_id:
            parent = model_cls.objects.filter(pk=item.parent_id).only("id", "path").first()
        new_path = f"{parent.path}/{item.slug}" if parent else item.slug
        if item.path != new_path:
            model_cls.objects.filter(pk=item.pk).update(path=new_path)
            item.path = new_path
        updated_paths[str(item.pk)] = item.path
    return updated_paths


# =============================================================================
# 1. ModernTermAdmin ("Тематическая модель")
# =============================================================================

class TermEditorForm(forms.Form):
    parent_id = forms.IntegerField(
        label="Родительский термин",
        required=False,
        min_value=1,
        max_value=2**31 - 1,
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "pattern": "[0-9]*",
                "class": "vForeignKeyRawIdAdminField theme-parent-raw",
                "autocomplete": "off",
                "placeholder": "Корень",
            }
        ),
        help_text="ID родительского термина, выбор через «🔍 Найти / Дерево» или пусто для верхнего уровня.",
    )
    name = forms.CharField(
        label="Название",
        max_length=255,
        strip=True,
        widget=forms.TextInput(attrs={"class": "vTextField", "style": "width:min(100%, 34rem);"}),
    )
    slug = forms.RegexField(
        regex=r"^[a-z0-9_-]+\Z",
        label="Синоним (slug)",
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={"class": "vTextField", "style": "width:min(100%, 22rem);"}),
        help_text="Часть URL/пути: строчные латинские буквы, цифры, дефис и подчёркивание. При создании генерируется автоматически.",
    )
    active = forms.BooleanField(
        label="Активен (термин участвует в фасетах, фильтрах и витринах EDW)",
        required=False,
        initial=True,
    )
    attributes = forms.TypedMultipleChoiceField(
        label="Атрибуты термина",
        required=False,
        coerce=int,
        choices=((1, "Характеристика"), (2, "Метка"), (4, "Отношение")),
        widget=forms.CheckboxSelectMultiple,
    )
    semantic_rule = forms.TypedChoiceField(
        label="Семантическое правило",
        coerce=int,
        choices=((10, "«ИЛИ» (OR)"), (20, "Исключающее «ИЛИ» (XOR)"), (30, "«И» (AND)")),
        initial=10,
    )
    specification_mode = forms.TypedChoiceField(
        label="Режим конкретизации",
        coerce=int,
        choices=((10, "Стандартный"), (20, "Расширенный"), (30, "Сокращённый")),
        initial=10,
    )
    view_class = forms.CharField(
        label="Классы представления (View Classes)",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "vTextField", "style": "width:min(100%, 34rem);"}),
        help_text="Классы оформления через пробел (например: edw-ok edw-info hide-in-ribbon hide-in-tags).",
    )
    description = forms.CharField(
        label="Краткое описание / подсказка (i)",
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "style": "width:min(100%, 40rem);"}),
        help_text="Пояснение для значка (i) в рубрикаторе витрин данных. Оставьте пустым, чтобы скрыть (i).",
    )
    system_flags = forms.TypedMultipleChoiceField(
        label="Системные ограничения",
        required=False,
        coerce=int,
        choices=TERM_SYSTEM_FLAG_CHOICES,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, term_instance=None, **kwargs):
        self.term_instance = term_instance
        super().__init__(*args, **kwargs)

    def clean_view_class(self) -> str:
        raw = " ".join((self.cleaned_data.get("view_class") or "").strip().split())
        if raw and not SAFE_VIEW_CLASS_RE.fullmatch(raw):
            raise ValidationError("Допустимы только латинские буквы, цифры, дефис и подчёркивание через пробел.")
        return raw

    def clean(self):
        Term, *_ = _edw_models()
        cleaned = super().clean()
        parent_id = cleaned.get("parent_id")
        name = (cleaned.get("name") or "").strip()
        slug = (cleaned.get("slug") or "").strip()
        if not slug and name:
            slug = _auto_slug(name, max_len=50)
            cleaned["slug"] = slug
        if not slug:
            self.add_error("slug", "Укажите синоним (slug) или название термина.")
            return cleaned

        parent = None
        if parent_id is not None:
            parent = Term.objects.filter(pk=parent_id).first()
            if parent is None:
                self.add_error("parent_id", f"Родительский термин № {parent_id} не найден.")
                return cleaned
            if self.term_instance is not None and self.term_instance.pk:
                if parent.pk == self.term_instance.pk or (
                    parent.tree_id == self.term_instance.tree_id
                    and self.term_instance.lft <= parent.lft <= self.term_instance.rght
                ):
                    self.add_error("parent_id", "Нельзя сделать термин потомком самого себя.")
                    return cleaned
            if (
                (self.term_instance is None or self.term_instance.parent_id != parent.pk)
                and (int(parent.system_flags or 0) & 16)
            ):
                self.add_error(
                    "parent_id",
                    f"Термин «{parent.name}» запрещает добавление дочерних узлов («Запрет дочерних терминов»).",
                )
                return cleaned
        cleaned["parent_obj"] = parent

        if self.term_instance is not None and self.term_instance.pk:
            orig_flags = int(self.term_instance.system_flags or 0)
            new_flags = sum(int(b) for b in (cleaned.get("system_flags") or ()))
            effective_guard = orig_flags & new_flags
            if (effective_guard & 2) and self.term_instance.parent_id != parent_id:
                self.add_error("parent_id", "Смена родителя запрещена системным флагом («Запрет смены родителя»).")
            if (effective_guard & 4) and self.term_instance.slug != slug:
                self.add_error("slug", "Смена синонима запрещена системным флагом («Запрет смены синонима»).")
            if (effective_guard & 8) and int(self.term_instance.semantic_rule) != int(cleaned["semantic_rule"]):
                self.add_error(
                    "semantic_rule",
                    "Смена семантического правила запрещена системным флагом («Запрет смены семантического правила»).",
                )

        candidate_path = f"{parent.path}/{slug}" if parent is not None else slug
        conflict_qs = Term.objects.filter(path=candidate_path)
        if self.term_instance is not None and self.term_instance.pk:
            conflict_qs = conflict_qs.exclude(pk=self.term_instance.pk)
        if conflict_qs.exists():
            self.add_error("slug", f"Термин с путём «{candidate_path}» уже существует.")
        return cleaned


class ModernTermAdmin(admin.ModelAdmin):
    """GoGen MDM Tree + Grid + Parent-Picker TermAdmin for base ``django-edw``."""

    show_facets = admin.ShowFacets.NEVER
    search_fields = ("=id", "name", "slug", "path", "view_class")

    def get_urls(self):
        wrap = self.admin_site.admin_view
        both = require_http_methods(["GET", "POST"])
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        custom = [
            path("", wrap(require_GET(self.tree_view)), name=f"{info}_changelist"),
            path("add/", wrap(both(self.term_add_view)), name=f"{info}_add"),
            path("rebuild/", wrap(both(self.term_rebuild_view)), name=f"{info}_rebuild"),
            path("parent-lookup/", wrap(require_GET(self.parent_lookup_view)), name=f"{info}_parent_lookup"),
            path("<int:object_id>/move/", wrap(require_POST(self.term_move_view)), name=f"{info}_move"),
            path("<int:object_id>/change/", wrap(both(self.term_edit_view)), name=f"{info}_change"),
            path("<int:object_id>/delete/", wrap(both(self.term_delete_view)), name=f"{info}_delete"),
        ]
        # Keep autocomplete/history endpoints from super().get_urls() after custom ones
        return custom + super().get_urls()

    def _url_names(self) -> dict[str, str]:
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        return {
            "changelist": f"admin:{info}_changelist",
            "add": f"admin:{info}_add",
            "rebuild": f"admin:{info}_rebuild",
            "parent_lookup": f"admin:{info}_parent_lookup",
            "move": f"admin:{info}_move",
            "change": f"admin:{info}_change",
            "delete": f"admin:{info}_delete",
        }

    def _render_admin(self, request, template_name: str, context: dict, status: int = 200):
        ctx = {
            **self.admin_site.each_context(request),
            "opts": self.opts,
            "app_label": self.opts.app_label,
            **context,
        }
        return TemplateResponse(request, template_name, ctx, status=status)

    def tree_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        Term, _DataMart, Entity, *_ = _edw_models()
        mode = request.GET.get("view", "tree")
        if mode not in ("tree", "grid"):
            mode = "tree"
        query = (request.GET.get("q") or "").strip()[:100]
        focus = (request.GET.get("focus") or "").strip()

        urls = self._url_names()
        changelist_url = reverse(urls["changelist"])
        add_url = reverse(urls["add"])
        rebuild_url = reverse(urls["rebuild"])
        move_pattern = reverse(urls["move"], args=[987654321])
        entity_app = Entity._meta.app_label
        entity_list_url = reverse(f"admin:{entity_app}_entity_changelist")

        path_to_model, class_problems = _inspect_entity_class_terms()
        terms = list(
            Term.objects.only(
                "id", "parent_id", "name", "path", "slug",
                "attributes", "semantic_rule", "specification_mode",
                "view_class", "description", "active", "system_flags",
                "level", "tree_id", "lft",
            ).order_by("tree_id", "lft", "id")
        )

        can_change = self.has_change_permission(request)
        can_add = self.has_add_permission(request)
        nodes: dict[int, dict] = {}
        for t in terms:
            flags_val = int(t.system_flags or 0)
            cls_model = path_to_model.get(t.path)
            instances_url = ""
            if cls_model is not None and cls_model is not Entity:
                try:
                    instances_url = reverse(
                        f"admin:{cls_model._meta.app_label}_{cls_model._meta.model_name}_changelist"
                    )
                except NoReverseMatch:
                    instances_url = f"{entity_list_url}?terms={t.pk}"
            elif cls_model is Entity:
                instances_url = entity_list_url

            nodes[t.pk] = {
                "term": t,
                "title": t.name,
                "model_label": cls_model._meta.label if cls_model is not None else "",
                "children": [],
                "writable": can_change,
                "movable": can_change,
                "lock_parent": bool(flags_val & 2),
                "appendable": can_add and not bool(flags_val & 16),
                "change_url": reverse(urls["change"], args=[t.pk]),
                "add_child_url": f"{add_url}?parent={t.pk}",
                "filter_url": f"{entity_list_url}?terms={t.pk}",
                "instances_url": instances_url,
                **_term_presentation(Term, t),
            }

        raw_roots: list[dict] = []
        for row in nodes.values():
            parent = nodes.get(row["term"].parent_id)
            if parent is None:
                raw_roots.append(row)
            else:
                parent["children"].append(row)

        date_order = {"added-weekday": 0, "added-year": 1, "added-month": 2, "added-day": 3}

        def _root_order(row: dict):
            slug = row["term"].slug or ""
            if slug == "entity":
                return (0, 0, row["term"].tree_id, row["term"].pk)
            if slug in date_order:
                return (2, date_order[slug], row["term"].tree_id, row["term"].pk)
            return (1, 0, row["term"].tree_id, row["term"].pk)

        raw_roots.sort(key=_root_order)
        q_cf = query.casefold()

        def prune(rows: list[dict], depth: int) -> list[dict]:
            kept: list[dict] = []
            for row in rows:
                t = row["term"]
                row["depth"] = depth
                row["children"] = prune(row["children"], depth + 1)
                row["focused"] = (str(t.pk) == focus) or any(c["focused"] for c in row["children"])
                hay = " ".join(
                    (row["title"], row["model_label"], t.slug or "", t.path or "", t.view_class or "")
                ).casefold()
                if not q_cf or row["children"] or q_cf in hay:
                    kept.append(row)
            return kept

        roots = prune(raw_roots, 0)

        def flatten(rows: list[dict]):
            for r in rows:
                yield r
                yield from flatten(r["children"])

        grid_rows = list(flatten(roots))
        if mode == "grid" and q_cf:
            grid_rows = [
                r
                for r in grid_rows
                if q_cf
                in " ".join(
                    (r["title"], r["model_label"], r["term"].slug or "", r["term"].path or "", r["term"].view_class or "")
                ).casefold()
            ]

        return self._render_admin(
            request,
            "edw/admin/modern/term/theme_tree.html",
            {
                "title": "Тематическая модель",
                "mode": mode,
                "query": query,
                "roots": roots,
                "grid": grid_rows,
                "changelist_url": changelist_url,
                "add_url": add_url,
                "rebuild_url": rebuild_url,
                "move_pattern": move_pattern,
                "class_total": len(path_to_model),
                "class_valid": len(path_to_model) - len(class_problems),
                "class_problems": class_problems,
                "rule_legend": [
                    _term_kind_meta(Term, r_code, Term.STANDARD_SPECIFICATION)
                    for r_code in (Term.OR_RULE, Term.XOR_RULE, Term.AND_RULE)
                ],
                "flag_legend": TERM_FLAG_LABELS,
            },
        )

    def parent_lookup_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        Term, *_ = _edw_models()
        raw_id = request.GET.get("id")
        raw_node = request.GET.get("node")
        raw_excl = request.GET.get("exclude")
        q = (request.GET.get("q") or "").strip()
        if len(q) > 100:
            return HttpResponseBadRequest("Query too long")

        try:
            lookup_id = parse_positive_int(raw_id) if raw_id else None
            node_id = parse_positive_int(raw_node) if raw_node else None
            exclude_id = parse_positive_int(raw_excl) if raw_excl else None
        except ValueError:
            return HttpResponseBadRequest("Invalid id")

        base_qs = Term.objects.all()
        if exclude_id is not None:
            excl = Term.objects.only("id", "tree_id", "lft", "rght").filter(pk=exclude_id).first()
            if excl is not None and 0 < excl.lft <= excl.rght:
                base_qs = base_qs.exclude(
                    Q(pk=excl.pk) | Q(tree_id=excl.tree_id, lft__gte=excl.lft, rght__lte=excl.rght)
                )
            else:
                base_qs = base_qs.exclude(pk=exclude_id)

        cols = ("id", "parent_id", "name", "slug", "path", "level", "semantic_rule", "specification_mode")
        qs = base_qs.annotate(has_children=Exists(base_qs.filter(parent_id=OuterRef("pk"))))

        def serialize(row: dict) -> dict:
            return {
                "id": row["id"],
                "parent_id": row["parent_id"],
                "name": row["name"],
                "slug": row["slug"],
                "path": row["path"],
                "level": row["level"],
                "rule": row["semantic_rule"],
                "mode": row["specification_mode"],
                "has_children": bool(row["has_children"]),
            }

        if lookup_id is not None:
            row = qs.filter(pk=lookup_id).values(*cols, "has_children").first()
            return JsonResponse({"status": "ok", "item": serialize(row) if row else None})

        if q:
            flt = Q(name__icontains=q) | Q(path__icontains=q) | Q(slug__icontains=q)
            if q.isascii() and q.isdigit() and len(q) <= 10 and 1 <= int(q) <= 2**31 - 1:
                flt |= Q(pk=int(q))
            rows = list(qs.filter(flt).order_by("level", "tree_id", "lft", "id").values(*cols, "has_children")[:30])
            return JsonResponse({"status": "ok", "results": [serialize(r) for r in rows]})

        if node_id is not None:
            child_qs = qs.filter(parent_id=node_id).order_by("tree_id", "lft", "id")
            rows = list(child_qs.values(*cols, "has_children")[:100])
            has_more = len(rows) == 100 and child_qs.values("id")[100:101].exists()
            return JsonResponse({"status": "ok", "children": [serialize(r) for r in rows], "has_more": has_more})

        root_qs = qs.filter(parent_id__isnull=True).order_by("tree_id", "lft", "id")
        rows = list(root_qs.values(*cols, "has_children")[:100])
        has_more = len(rows) == 100 and root_qs.values("id")[100:101].exists()
        return JsonResponse({"status": "ok", "roots": [serialize(r) for r in rows], "has_more": has_more})

    def term_move_view(self, request, object_id: int):
        if not self.has_change_permission(request):
            return JsonResponse({"status": "error", "message": "Недостаточно прав для изменения дерева."}, status=403)
        Term, *_ = _edw_models()
        raw_target = (request.POST.get("target_id") or "").strip()
        pos = (request.POST.get("position") or "").strip()
        try:
            target_id = parse_positive_int(raw_target)
        except ValueError:
            target_id = None
        if target_id is None or pos not in ("inside", "before", "after"):
            return JsonResponse({"status": "error", "message": "Некорректные параметры переноса."}, status=400)

        mptt_pos = {"inside": "last-child", "before": "left", "after": "right"}[pos]
        with transaction.atomic():
            node = Term.objects.select_for_update().filter(pk=object_id).first()
            target = Term.objects.select_for_update().filter(pk=target_id).first()
            if node is None or target is None:
                return JsonResponse({"status": "error", "message": "Термин не найден."}, status=404)
            try:
                node.move_to(target, mptt_pos)
                paths = _recompute_subtree_paths(Term, node)
            except (InvalidMove, ValidationError, IntegrityError) as exc:
                msg = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
                return JsonResponse({"status": "error", "message": msg or "Перенос невозможен."}, status=400)

        invalidate_edw_caches(root_term=node)
        return JsonResponse({"status": "ok", "version": 1, "paths": paths})

    def term_rebuild_view(self, request):
        if not self.has_change_permission(request):
            raise PermissionDenied
        Term, *_ = _edw_models()
        urls = self._url_names()
        changelist_url = reverse(urls["changelist"])
        error = ""
        if request.method == "POST":
            if request.POST.get("confirm") == "yes":
                with transaction.atomic():
                    Term.objects.rebuild()
                    for root in Term.objects.filter(parent__isnull=True):
                        _recompute_subtree_paths(Term, root)
                invalidate_edw_caches()
                self.message_user(request, "Дерево тематической модели перестроено, кэш EDW обновлён.", messages.SUCCESS)
                return redirect(changelist_url)
            error = "Подтвердите операцию перестроения дерева."
        return self._render_admin(
            request,
            "edw/admin/modern/term/theme_tree.html",
            {
                "title": "Перестроить дерево терминов",
                "rebuild_confirm": True,
                "error": error,
                "changelist_url": changelist_url,
            },
        )

    def term_add_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        return self._term_form_view(request, None)

    def term_edit_view(self, request, object_id: int):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        return self._term_form_view(request, object_id)

    def _term_form_view(self, request, object_id: int | None):
        Term, _DataMart, Entity, *_ = _edw_models()
        urls = self._url_names()
        changelist_url = reverse(urls["changelist"])
        add_url = reverse(urls["add"])
        parent_lookup_url = reverse(urls["parent_lookup"])
        change_pattern = reverse(urls["change"], args=[987654321])
        entity_app = Entity._meta.app_label
        entity_list_url = reverse(f"admin:{entity_app}_entity_changelist")

        node = None
        parent = None
        initial: dict = {
            "active": True,
            "semantic_rule": Term.OR_RULE,
            "specification_mode": Term.STANDARD_SPECIFICATION,
            "attributes": [],
            "system_flags": [],
        }
        matched_entities_count = 0

        if object_id is not None:
            node = Term.objects.select_related("parent").filter(pk=object_id).first()
            if node is None:
                raise Http404
            parent = node.parent
            attrs_val = int(node.attributes or 0)
            flags_val = int(node.system_flags or 0)
            initial = {
                "parent_id": node.parent_id,
                "name": node.name,
                "slug": node.slug,
                "active": bool(node.active),
                "attributes": [bit for bit in (1, 2, 4) if attrs_val & bit],
                "semantic_rule": int(node.semantic_rule or Term.OR_RULE),
                "specification_mode": int(node.specification_mode or Term.STANDARD_SPECIFICATION),
                "view_class": node.view_class or "",
                "description": node.description or "",
                "system_flags": [bit for bit, _ in TERM_SYSTEM_FLAG_CHOICES if flags_val & bit],
            }
            matched_entities_count = (
                Entity.objects.non_polymorphic()
                .filter(
                    terms__tree_id=node.tree_id,
                    terms__lft__gte=node.lft,
                    terms__rght__lte=node.rght,
                )
                .distinct()
                .count()
            )
        else:
            raw_parent = (request.GET.get("parent") or "").strip()
            if raw_parent:
                try:
                    pid = parse_positive_int(raw_parent)
                except ValueError:
                    pid = None
                if pid:
                    parent = Term.objects.filter(pk=pid).first()
                    if parent is not None:
                        initial["parent_id"] = parent.pk

        status = 200
        if request.method == "POST":
            if (node is None and not self.has_add_permission(request)) or (
                node is not None and not self.has_change_permission(request, node)
            ):
                raise PermissionDenied
            form = TermEditorForm(request.POST, initial=initial, term_instance=node)
            if form.is_valid():
                cd = form.cleaned_data
                parent = cd.get("parent_obj")
                attrs_mask = sum(int(b) for b in (cd.get("attributes") or ()))
                flags_mask = sum(int(b) for b in (cd.get("system_flags") or ()))
                try:
                    with transaction.atomic():
                        target_obj = node if node is not None else Term()
                        parent_changed = node is not None and node.parent_id != (parent.pk if parent else None)
                        slug_changed = node is not None and node.slug != cd["slug"]
                        target_obj.parent = parent
                        target_obj.name = cd["name"]
                        target_obj.slug = cd["slug"]
                        target_obj.active = bool(cd["active"])
                        target_obj.attributes = attrs_mask
                        target_obj.semantic_rule = int(cd["semantic_rule"])
                        target_obj.specification_mode = int(cd["specification_mode"])
                        target_obj.view_class = cd["view_class"] or None
                        target_obj.description = (cd.get("description") or "").strip() or None
                        target_obj.system_flags = flags_mask
                        target_obj.save()
                        if parent_changed or slug_changed:
                            _recompute_subtree_paths(Term, target_obj)
                    invalidate_edw_caches(root_term=target_obj)
                except (ValidationError, IntegrityError, DatabaseError, InvalidMove) as exc:
                    msg = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
                    form.add_error(None, msg or "Не удалось сохранить термин.")
                    status = 400
                else:
                    self.message_user(request, f"Термин «{target_obj.name}» сохранён.", messages.SUCCESS)
                    after = request.POST.get("after", "tree")
                    if after == "add":
                        nxt = f"{add_url}?parent={parent.pk}" if parent is not None else add_url
                        return redirect(nxt)
                    if after == "edit":
                        return redirect(reverse(urls["change"], args=[target_obj.pk]))
                    return redirect(f"{changelist_url}?focus={target_obj.pk}#term-{target_obj.pk}")
            else:
                status = 400
                raw_pid = (request.POST.get("parent_id") or "").strip()
                if raw_pid.isdigit():
                    parent = Term.objects.filter(pk=int(raw_pid)).first()
                else:
                    parent = None
        else:
            form = TermEditorForm(initial=initial, term_instance=node)

        flags_now = int(node.system_flags or 0) if node is not None else 0
        can_delete = (
            node is not None
            and self.has_delete_permission(request, node)
            and not bool(flags_now & 1)
        )
        appendable = node is not None and self.has_add_permission(request) and not bool(flags_now & 16)

        return self._render_admin(
            request,
            "edw/admin/modern/term/theme_form.html",
            {
                "title": node.name if node is not None else "Добавить термин",
                "node": node,
                "parent": parent,
                "form": form,
                "meta": _term_presentation(Term, node) if node is not None else None,
                "changelist_url": changelist_url,
                "add_url": add_url,
                "parent_lookup_url": parent_lookup_url,
                "change_pattern": change_pattern,
                "parent_change_url": reverse(urls["change"], args=[parent.pk]) if parent is not None else "",
                "node_change_url": reverse(urls["change"], args=[node.pk]) if node is not None else "",
                "delete_url": reverse(urls["delete"], args=[node.pk]) if node is not None else "",
                "add_child_url": f"{add_url}?parent={node.pk}" if node is not None else "",
                "entity_filter_url": f"{entity_list_url}?terms={node.pk}" if node is not None else "",
                "matched_entities_count": matched_entities_count,
                "can_delete": can_delete,
                "appendable": appendable,
            },
            status=status,
        )

    def term_delete_view(self, request, object_id: int):
        Term, *_ = _edw_models()
        node = Term.objects.filter(pk=object_id).first()
        if node is None:
            raise Http404
        if not self.has_delete_permission(request, node):
            raise PermissionDenied

        urls = self._url_names()
        changelist_url = reverse(urls["changelist"])
        node_change_url = reverse(urls["change"], args=[node.pk])
        error = ""
        status = 200

        if request.method == "POST" and request.POST.get("confirm") == "yes":
            if int(node.system_flags or 0) & 1:
                error = "Удаление запрещено системным флагом («Запрет удаления»)."
                status = 400
            elif Term.objects.filter(parent_id=node.pk).exists():
                error = "Удаление невозможно: сначала перенесите или удалите дочерние термины."
                status = 400
            else:
                title = node.name
                node.delete()
                invalidate_edw_caches()
                self.message_user(request, f"Термин «{title}» удалён.", messages.SUCCESS)
                return redirect(changelist_url)

        return self._render_admin(
            request,
            "edw/admin/modern/term/theme_form.html",
            {
                "title": f"Удалить термин «{node.name}»",
                "node": node,
                "delete_confirm": True,
                "error": error,
                "changelist_url": changelist_url,
                "node_change_url": node_change_url,
            },
            status=status,
        )


# =============================================================================
# 2. ModernDataMartAdmin ("Витрины данных")
# =============================================================================

def evaluate_datamart_entities(mart):
    """Return ``(queryset, signed_term_ids, relations_list)`` for a DataMart instance."""
    _Term, _DataMart, Entity, EntityRelation, *_ = _edw_models()
    DataMartRelation = _datamart_relation_model()
    EntityRelatedDataMart = _entity_related_datamart_model()

    pos_ids = [t.pk for t in mart.terms.all() if t.active]
    neg_ids = [t.pk for t in mart.exclude_terms.all() if t.active]
    signed_ids = tuple([*pos_ids, *(-pk for pk in neg_ids if pk not in set(pos_ids))])

    relations = list(
        DataMartRelation.objects.filter(data_mart_id=mart.pk, term__active=True)
        .select_related("term")
        .prefetch_related("subjects")
        .order_by("id")
    )

    qs = Entity.objects.filter(active=True)
    if EntityRelatedDataMart.objects.filter(data_mart_id=mart.pk).exists() and not relations:
        qs = qs.filter(
            Exists(EntityRelatedDataMart.objects.filter(data_mart_id=mart.pk, entity_id=OuterRef("pk")))
        )
    if signed_ids:
        qs = apply_semantic_term_filter(qs, signed_ids)

    for rel in relations:
        subj_ids = [s.pk for s in rel.subjects.all()]
        rel_qs = EntityRelation.objects.filter(term_id=rel.term_id)
        if subj_ids:
            fwd = Exists(rel_qs.filter(from_entity_id=OuterRef("pk"), to_entity_id__in=subj_ids))
            rev = Exists(rel_qs.filter(to_entity_id=OuterRef("pk"), from_entity_id__in=subj_ids))
        else:
            fwd = Exists(rel_qs.filter(from_entity_id=OuterRef("pk")))
            rev = Exists(rel_qs.filter(to_entity_id=OuterRef("pk")))
        if rel.direction == "f":
            qs = qs.filter(fwd)
        elif rel.direction == "r":
            qs = qs.filter(rev)
        else:
            qs = qs.filter(fwd | rev)

    return qs.order_by("-id"), signed_ids, relations


def _build_datamart_entity_filter_url(signed_ids: tuple[int, ...], relations: list) -> str:
    _Term, _DataMart, Entity, *_ = _edw_models()
    base = reverse(f"admin:{Entity._meta.app_label}_entity_changelist")
    params: dict[str, str] = {"active__exact": "1"}
    if signed_ids:
        params["terms"] = ",".join(str(x) for x in signed_ids)
    if len(relations) == 1:
        subjs = [s.pk for s in relations[0].subjects.all()]
        if len(subjs) == 1:
            params["rel_term"] = str(relations[0].term_id)
            params["rel_subj"] = str(subjs[0])
    return f"{base}?{urlencode(params)}" if params else base


class DataMartEditorForm(forms.Form):
    VIEW_COMPONENT_CHOICES = (
        ("tile", "Плитка / карточки (tile)"),
        ("list", "Список (list)"),
        ("table", "Таблица (table)"),
    )
    ORDERING_CHOICES = (
        ("-created_at", "Сначала новые (-created_at)"),
        ("created_at", "Сначала старые (created_at)"),
        ("-updated_at", "По дате обновления (-updated_at)"),
        ("id", "По возрастанию ID (id)"),
        ("-id", "По убыванию ID (-id)"),
    )

    parent_id = forms.TypedChoiceField(
        label="Родительская витрина",
        required=False,
        coerce=lambda v: int(v) if v not in (None, "") else None,
        empty_value=None,
        help_text="Выберите родительский узел дерева витрин или оставьте верхний уровень.",
    )
    name = forms.CharField(
        label="Название витрины",
        max_length=255,
        strip=True,
        widget=forms.TextInput(attrs={"class": "vTextField", "style": "width:min(100%, 34rem);"}),
    )
    slug = forms.RegexField(
        regex=r"^[a-z0-9_-]+\Z",
        label="Синоним (slug)",
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={"class": "vTextField", "style": "width:min(100%, 22rem);"}),
        help_text="Уникальный идентификатор URL/API. Генерируется автоматически из названия, если оставить пустым.",
    )
    view_component = forms.ChoiceField(
        label="Компонент отображения по умолчанию",
        choices=VIEW_COMPONENT_CHOICES,
        initial="list",
    )
    ordering = forms.ChoiceField(
        label="Сортировка объектов по умолчанию",
        choices=ORDERING_CHOICES,
        initial="-created_at",
    )
    limit = forms.IntegerField(
        label="Лимит объектов на страницу",
        required=False,
        min_value=1,
        max_value=1000,
        help_text="Пусто — использовать стандартный лимит пагинации EDW.",
    )
    view_class = forms.CharField(
        label="Классы представления (View Classes)",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "vTextField"}),
        help_text="CSS-классы оформления через пробел.",
    )
    active = forms.BooleanField(
        label="Активна (витрина доступна в публичном API и шаблонах)",
        required=False,
        initial=True,
    )
    system_flags = forms.TypedMultipleChoiceField(
        label="Системные флаги",
        required=False,
        coerce=int,
        choices=DATAMART_SYSTEM_FLAG_CHOICES,
        widget=forms.CheckboxSelectMultiple,
    )
    signed_terms = DataMartSignedTermsField()
    description = forms.CharField(
        label="Описание витрины",
        required=False,
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3, "style": "width:100%;"}),
    )
    relations_json = forms.CharField(required=False, widget=forms.HiddenInput)
    permissions_json = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, exclude_mart=None, **kwargs):
        self.exclude_mart = exclude_mart
        super().__init__(*args, **kwargs)
        _Term, DataMart, *_ = _edw_models()
        qs = DataMart.objects.non_polymorphic().order_by("tree_id", "lft", "id")
        if exclude_mart is not None and exclude_mart.pk:
            qs = qs.exclude(
                Q(pk=exclude_mart.pk)
                | Q(
                    tree_id=exclude_mart.tree_id,
                    lft__gte=exclude_mart.lft,
                    rght__lte=exclude_mart.rght,
                )
            )
        parent_choices = [("", "— Верхний уровень (без родителя) —")]
        for dm in qs.only("id", "name", "path", "level"):
            indent = "— " * min(int(dm.level or 0), 6)
            parent_choices.append((str(dm.pk), f"{indent}{dm.name} ({dm.path})"))
        self.fields["parent_id"].choices = parent_choices

        # Preserve custom view_component / ordering values from legacy marts if not in default choices
        cur_vc = self.initial.get("view_component")
        if cur_vc and cur_vc not in dict(self.fields["view_component"].choices):
            self.fields["view_component"].choices = [*self.fields["view_component"].choices, (cur_vc, cur_vc)]
        cur_ord = self.initial.get("ordering")
        if cur_ord and cur_ord not in dict(self.fields["ordering"].choices):
            self.fields["ordering"].choices = [*self.fields["ordering"].choices, (cur_ord, cur_ord)]

    def clean_view_class(self) -> str:
        raw = " ".join((self.cleaned_data.get("view_class") or "").strip().split())
        if raw and not SAFE_VIEW_CLASS_RE.fullmatch(raw):
            raise ValidationError("Допустимы только латинские буквы, цифры, дефис и подчёркивание через пробел.")
        return raw

    def clean(self):
        Term, DataMart, Entity, *_ = _edw_models()
        cleaned = super().clean()
        name = (cleaned.get("name") or "").strip()
        slug = (cleaned.get("slug") or "").strip()
        if not slug and name:
            slug = _auto_slug(name, max_len=50)
            cleaned["slug"] = slug
        if not slug:
            self.add_error("slug", "Укажите синоним (slug) или название витрины.")
            return cleaned

        parent_id = cleaned.get("parent_id")
        parent = DataMart.objects.filter(pk=parent_id).first() if parent_id else None
        if parent_id and parent is None:
            self.add_error("parent_id", "Выбранная родительская витрина не найдена.")
            return cleaned
        if (
            parent is not None
            and (self.exclude_mart is None or self.exclude_mart.parent_id != parent.pk)
            and (int(parent.system_flags or 0) & 8)
        ):
            self.add_error("parent_id", f"Витрина «{parent.name}» запрещает создание дочерних витрин.")
            return cleaned
        cleaned["parent_obj"] = parent

        if self.exclude_mart is not None and self.exclude_mart.pk:
            orig_flags = int(self.exclude_mart.system_flags or 0)
            new_flags = sum(int(b) for b in (cleaned.get("system_flags") or ()))
            guard = orig_flags & new_flags
            if (guard & 2) and self.exclude_mart.parent_id != parent_id:
                self.add_error("parent_id", "Смена родителя запрещена системным флагом.")
            if (guard & 4) and self.exclude_mart.slug != slug:
                self.add_error("slug", "Смена синонима запрещена системным флагом.")

        candidate_path = f"{parent.path}/{slug}" if parent is not None else slug
        conflict = DataMart.objects.non_polymorphic().filter(path=candidate_path)
        if self.exclude_mart is not None and self.exclude_mart.pk:
            conflict = conflict.exclude(pk=self.exclude_mart.pk)
        if conflict.exists():
            self.add_error("slug", f"Витрина с путём «{candidate_path}» уже существует.")

        # Parse DataMartRelation JSON rows
        raw_rels_str = (cleaned.get("relations_json") or "[]").strip()
        try:
            raw_rels = json.loads(raw_rels_str) if raw_rels_str else []
        except ValueError:
            self.add_error(None, "Некорректный JSON отношений витрины.")
            return cleaned
        if not isinstance(raw_rels, list) or len(raw_rels) > 64:
            self.add_error(None, "Некорректный список отношений витрины.")
            return cleaned

        valid_rel_tids = {tid for tid, _ in _relation_terms_choices()}
        parsed_rels: list[dict] = []
        seen_rel_tids: set[int] = set()
        for row in raw_rels:
            if not isinstance(row, dict):
                continue
            tid = row.get("term_id")
            if not tid:
                continue
            try:
                tid_int = int(tid)
            except (TypeError, ValueError):
                self.add_error(None, "Некорректный термин отношения.")
                return cleaned
            if tid_int not in valid_rel_tids:
                self.add_error(None, f"Термин № {tid_int} не является активным отношением.")
                return cleaned
            if tid_int in seen_rel_tids:
                self.add_error(None, "Каждое отношение можно добавить в витрину не более одного раза.")
                return cleaned
            seen_rel_tids.add(tid_int)
            direction = str(row.get("direction") or "b")
            if direction not in ("b", "f", "r"):
                direction = "b"
            subj_ids = []
            for sid in (row.get("subject_ids") or ()):
                try:
                    sid_int = int(sid)
                except (TypeError, ValueError):
                    continue
                if 1 <= sid_int <= 2**31 - 1 and sid_int not in subj_ids:
                    subj_ids.append(sid_int)
            if subj_ids:
                found = Entity.objects.non_polymorphic().filter(pk__in=subj_ids).count()
                if found != len(subj_ids):
                    self.add_error(None, "Один из выбранных субъектов отношения витрины не найден.")
                    return cleaned
            parsed_rels.append({"term_id": tid_int, "direction": direction, "subject_ids": subj_ids})
        cleaned["parsed_relations"] = parsed_rels

        # Parse optional DataMartPermission JSON rows
        parsed_perms: list[dict] = []
        raw_perms_str = (cleaned.get("permissions_json") or "[]").strip()
        if raw_perms_str:
            try:
                raw_perms = json.loads(raw_perms_str)
            except ValueError:
                self.add_error(None, "Некорректный JSON разрешений витрины.")
                return cleaned
            if isinstance(raw_perms, list):
                seen_uids: set[int] = set()
                for row in raw_perms[:100]:
                    if not isinstance(row, dict) or not row.get("user_id"):
                        continue
                    uid = int(row["user_id"])
                    if uid in seen_uids:
                        continue
                    seen_uids.add(uid)
                    parsed_perms.append(
                        {
                            "user_id": uid,
                            "can_add": bool(row.get("can_add", True)),
                            "can_change": bool(row.get("can_change", True)),
                            "can_delete": bool(row.get("can_delete", True)),
                        }
                    )
        cleaned["parsed_permissions"] = parsed_perms
        return cleaned


class ModernDataMartAdmin(admin.ModelAdmin):
    """GoGen MDM Tree + Grid + Unified TermTree & Relations DataMartAdmin for base ``django-edw``."""

    show_facets = admin.ShowFacets.NEVER
    search_fields = ("=id", "name", "slug", "path", "view_class")

    def get_urls(self):
        wrap = self.admin_site.admin_view
        both = require_http_methods(["GET", "POST"])
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        custom = [
            path("", wrap(require_GET(self.mart_list_view)), name=f"{info}_changelist"),
            path("add/", wrap(both(self.mart_add_view)), name=f"{info}_add"),
            path("rebuild/", wrap(both(self.mart_rebuild_view)), name=f"{info}_rebuild"),
            path("user-lookup/", wrap(require_GET(self.user_lookup_view)), name=f"{info}_user_lookup"),
            path("<int:object_id>/move/", wrap(require_POST(self.mart_move_view)), name=f"{info}_move"),
            path("<int:object_id>/change/", wrap(both(self.mart_detail_view)), name=f"{info}_change"),
        ]
        return custom + super().get_urls()

    def _url_names(self) -> dict[str, str]:
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        return {
            "changelist": f"admin:{info}_changelist",
            "add": f"admin:{info}_add",
            "rebuild": f"admin:{info}_rebuild",
            "user_lookup": f"admin:{info}_user_lookup",
            "move": f"admin:{info}_move",
            "change": f"admin:{info}_change",
        }

    def _render_admin(self, request, template_name: str, context: dict, status: int = 200):
        ctx = {
            **self.admin_site.each_context(request),
            "opts": self.opts,
            "app_label": self.opts.app_label,
            **context,
        }
        return TemplateResponse(request, template_name, ctx, status=status)

    def user_lookup_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        User = get_user_model()
        q = (request.GET.get("q") or "").strip()[:100]
        raw_id = (request.GET.get("id") or "").strip()

        def fmt(u) -> dict:
            full = u.get_full_name().strip() if hasattr(u, "get_full_name") else ""
            uname = u.get_username()
            return {
                "id": u.pk,
                "username": uname,
                "role_label": "Суперпользователь" if u.is_superuser else ("Редакция" if u.is_staff else "Пользователь"),
                "label": f"{full} ({uname})" if full else uname,
            }

        if raw_id:
            try:
                uid = parse_positive_int(raw_id)
            except ValueError:
                return HttpResponseBadRequest("Invalid id")
            u = User.objects.filter(pk=uid).first()
            return JsonResponse({"status": "ok", "item": fmt(u) if u else None})

        qs = User.objects.all().order_by("-is_active", "username", "id")
        if q:
            flt = Q(username__icontains=q) | Q(email__icontains=q)
            if hasattr(User, "first_name"):
                flt |= Q(first_name__icontains=q) | Q(last_name__icontains=q)
            if q.isascii() and q.isdigit():
                flt |= Q(pk=int(q))
            qs = qs.filter(flt)
        return JsonResponse({"status": "ok", "results": [fmt(u) for u in qs[:30]]})

    def mart_move_view(self, request, object_id: int):
        if not self.has_change_permission(request):
            return JsonResponse({"status": "error", "message": "Недостаточно прав для изменения дерева."}, status=403)
        _Term, DataMart, *_ = _edw_models()
        raw_target = (request.POST.get("target_id") or "").strip()
        pos = (request.POST.get("position") or "").strip()
        try:
            target_id = parse_positive_int(raw_target)
        except ValueError:
            target_id = None
        if target_id is None or pos not in ("inside", "before", "after"):
            return JsonResponse({"status": "error", "message": "Некорректные параметры переноса."}, status=400)

        mptt_pos = {"inside": "last-child", "before": "left", "after": "right"}[pos]
        with transaction.atomic():
            node = DataMart.objects.select_for_update().filter(pk=object_id).first()
            target = DataMart.objects.select_for_update().filter(pk=target_id).first()
            if node is None or target is None:
                return JsonResponse({"status": "error", "message": "Витрина данных не найдена."}, status=404)
            try:
                node.move_to(target, mptt_pos)
                paths = _recompute_subtree_paths(DataMart, node)
            except (InvalidMove, ValidationError, IntegrityError) as exc:
                msg = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
                return JsonResponse({"status": "error", "message": msg or "Не удалось переместить витрину."}, status=400)

        invalidate_edw_caches()
        return JsonResponse({"status": "ok", "version": 1, "paths": paths})

    def mart_rebuild_view(self, request):
        if not self.has_change_permission(request):
            raise PermissionDenied
        _Term, DataMart, *_ = _edw_models()
        urls = self._url_names()
        changelist_url = reverse(urls["changelist"])
        error = ""
        if request.method == "POST":
            if request.POST.get("confirm") == "yes":
                with transaction.atomic():
                    DataMart.objects.rebuild()
                    for root in DataMart.objects.filter(parent__isnull=True):
                        _recompute_subtree_paths(DataMart, root)
                invalidate_edw_caches()
                self.message_user(request, "Дерево витрин данных перестроено, кэш EDW обновлён.", messages.SUCCESS)
                return redirect(changelist_url)
            error = "Подтвердите операцию перестроения дерева."
        return self._render_admin(
            request,
            "edw/admin/modern/datamart/datamart_list.html",
            {
                "title": "Перестроить дерево витрин",
                "rebuild_confirm": True,
                "error": error,
                "changelist_url": changelist_url,
            },
        )

    def mart_list_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        _Term, DataMart, Entity, *_ = _edw_models()
        PermModel = _optional_permission_model()
        urls = self._url_names()
        changelist_url = reverse(urls["changelist"])
        add_url = reverse(urls["add"])
        rebuild_url = reverse(urls["rebuild"])
        move_pattern = reverse(urls["move"], args=[987654321])

        mode = request.GET.get("view", "tree")
        if mode not in ("tree", "grid"):
            mode = "tree"
        q = (request.GET.get("q") or "").strip()[:100]
        focus = (request.GET.get("focus") or "").strip()

        marts = list(
            DataMart.objects.prefetch_related("terms", "exclude_terms", "relations__term", "relations__subjects")
            .order_by("tree_id", "lft", "id")[:250]
        )
        all_subj_ids = {s.pk for m in marts for rel in m.relations.all() for s in rel.subjects.all()}
        subj_cache: dict[int, str] = {}
        if all_subj_ids:
            for ent in Entity.objects.filter(pk__in=all_subj_ids):
                info = _describe_entity(ent)
                subj_cache[ent.pk] = f"{info['label']} (#{ent.pk})"

        perms_by_mart: dict[int, list[str]] = {}
        if PermModel is not None and marts:
            for p in PermModel.objects.filter(data_mart_id__in=[m.pk for m in marts]).select_related("customer"):
                uname = p.customer.get_username() if hasattr(p.customer, "get_username") else str(p.customer_id)
                flags = "".join(
                    ["+" if p.can_add else "·", "✎" if p.can_change else "·", "×" if p.can_delete else "·"]
                )
                perms_by_mart.setdefault(p.data_mart_id, []).append(f"{uname} ({flags})")

        vc_labels = dict(DataMartEditorForm.VIEW_COMPONENT_CHOICES)
        ord_labels = dict(DataMartEditorForm.ORDERING_CHOICES)
        can_change = self.has_change_permission(request)
        can_add = self.has_add_permission(request)

        rows: list[dict] = []
        for m in marts:
            eqs, signed_ids, relations = evaluate_datamart_entities(m)
            rel_summaries = []
            for rel in relations:
                s_labels = [subj_cache.get(s.pk, f"#{s.pk}") for s in rel.subjects.all()]
                dir_lbl = DIRECTION_MAP.get(rel.direction, rel.direction)
                target_txt = ", ".join(s_labels) if s_labels else "любой связанный субъект"
                rel_summaries.append(f"{rel.term.name} [{dir_lbl}] → {target_txt}")

            flags_mask = int(m.system_flags or 0)
            flag_badges = [lbl for bit, lbl in DATAMART_SYSTEM_FLAG_CHOICES if flags_mask & bit]
            lvl = int(m.level or 0)
            rows.append(
                {
                    "id": m.pk,
                    "parent_id": m.parent_id,
                    "name": m.name,
                    "slug": m.slug,
                    "path": m.path,
                    "level": lvl,
                    "indent_px": min(lvl, 6) * 18,
                    "description": m.description or "",
                    "active": bool(m.active),
                    "is_system": bool(flags_mask & 1),
                    "movable": can_change,
                    "lock_parent": bool(flags_mask & 2),
                    "appendable": can_add and not bool(flags_mask & 8),
                    "flag_badges": flag_badges,
                    "tree_flags": [
                        ("active", "Активность", bool(m.active)),
                        ("system", "Системные флаги", bool(flags_mask)),
                    ],
                    "view_component": vc_labels.get(m.view_component, m.view_component),
                    "ordering": ord_labels.get(m.ordering, m.ordering),
                    "limit": m.limit,
                    "view_classes": (m.view_class or "").split(),
                    "terms": [t.name for t in m.terms.all()] + [f"− {t.name}" for t in m.exclude_terms.all()],
                    "relations": rel_summaries,
                    "permissions": perms_by_mart.get(m.pk, []),
                    "entity_count": eqs.count(),
                    "filter_url": _build_datamart_entity_filter_url(signed_ids, relations),
                    "detail_url": reverse(urls["change"], args=[m.pk]),
                    "add_child_url": f"{add_url}?parent={m.pk}" if (can_add and not (flags_mask & 8)) else "",
                    "children": [],
                    "focused": False,
                }
            )

        nodes_by_id = {r["id"]: r for r in rows}
        forest_roots: list[dict] = []
        for r in rows:
            p_row = nodes_by_id.get(r["parent_id"])
            if p_row is None:
                forest_roots.append(r)
            else:
                p_row["children"].append(r)

        q_cf = q.casefold()

        def prune_tree(node_list: list[dict], depth: int) -> list[dict]:
            kept = []
            for item in node_list:
                item["level"] = depth
                item["indent_px"] = min(depth, 6) * 18
                item["children"] = prune_tree(item["children"], depth + 1)
                item["focused"] = (str(item["id"]) == focus) or any(c["focused"] for c in item["children"])
                hay = " ".join((item["name"], item["slug"], item["path"], " ".join(item["view_classes"]))).casefold()
                if not q_cf or item["children"] or q_cf in hay:
                    kept.append(item)
            return kept

        roots = prune_tree(forest_roots, 0)

        def flatten_tree(node_list: list[dict]) -> list[dict]:
            flat = []
            for item in node_list:
                flat.append(item)
                flat.extend(flatten_tree(item["children"]))
            return flat

        visible_rows = flatten_tree(roots)
        if mode == "grid" and q_cf:
            visible_rows = [
                r
                for r in visible_rows
                if q_cf in " ".join((r["name"], r["slug"], r["path"], " ".join(r["view_classes"]))).casefold()
            ]

        return self._render_admin(
            request,
            "edw/admin/modern/datamart/datamart_list.html",
            {
                "title": "Витрины данных",
                "mode": mode,
                "q": q,
                "roots": roots,
                "rows": visible_rows,
                "changelist_url": changelist_url,
                "add_url": add_url,
                "rebuild_url": rebuild_url,
                "move_pattern": move_pattern,
                "has_permission_model": PermModel is not None,
            },
        )

    def mart_add_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        return self._mart_edit_view(request, None)

    def mart_detail_view(self, request, object_id: int):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        return self._mart_edit_view(request, object_id)

    def _hydrate_relations_ui(self, raw_json: str | None) -> list[dict]:
        _Term, _DataMart, Entity, *_ = _edw_models()
        if not raw_json:
            return []
        try:
            rows = json.loads(raw_json)
        except ValueError:
            return []
        if not isinstance(rows, list):
            return []
        all_ids = {
            int(sid)
            for r in rows
            if isinstance(r, dict)
            for sid in (r.get("subject_ids") or ())
            if str(sid).isdigit()
        }
        ent_map = {ent.pk: _describe_entity(ent) for ent in Entity.objects.filter(pk__in=all_ids)} if all_ids else {}
        out: list[dict] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            out.append(
                {
                    "term_id": r.get("term_id") or "",
                    "direction": r.get("direction") or "b",
                    "subjects": [
                        ent_map.get(
                            int(sid),
                            {"id": int(sid), "type": "entity", "type_label": "Объект", "label": f"Объект #{sid}"},
                        )
                        for sid in (r.get("subject_ids") or ())
                        if str(sid).isdigit()
                    ],
                }
            )
        return out

    def _mart_edit_view(self, request, object_id: int | None):
        _Term, DataMart, Entity, *_ = _edw_models()
        DataMartRelation = _datamart_relation_model()
        PermModel = _optional_permission_model()
        urls = self._url_names()
        list_url = reverse(urls["changelist"])
        add_url = reverse(urls["add"])
        user_lookup_url = reverse(urls["user_lookup"])
        entity_app = Entity._meta.app_label
        entity_lookup_url = reverse(f"admin:{entity_app}_entity_relation_lookup")

        mart = None
        initial: dict = {
            "active": True,
            "view_component": "list",
            "ordering": "-created_at",
            "system_flags": [],
            "signed_terms": [],
        }
        preview_page = None
        filter_url = ""
        term_badges: list[str] = []
        rel_badges: list[str] = []
        perm_badges: list[str] = []
        initial_relations_ui: list[dict] = []
        initial_permissions_ui: list[dict] = []

        if object_id is not None:
            mart = (
                DataMart.objects.prefetch_related("terms", "exclude_terms", "relations__term", "relations__subjects")
                .filter(pk=object_id)
                .first()
            )
            if mart is None:
                raise Http404
            flags_mask = int(mart.system_flags or 0)
            eqs, signed_ids, relations = evaluate_datamart_entities(mart)
            filter_url = _build_datamart_entity_filter_url(signed_ids, relations)
            term_badges = [f"{t.name} ({t.path})" for t in mart.terms.all()] + [
                f"− {t.name} ({t.path})" for t in mart.exclude_terms.all()
            ]

            all_subjs = {s.pk for rel in relations for s in rel.subjects.all()}
            s_info_map = {ent.pk: _describe_entity(ent) for ent in Entity.objects.filter(pk__in=all_subjs)} if all_subjs else {}
            for rel in relations:
                subjs = [s.pk for s in rel.subjects.all()]
                rel_badges.append(
                    f"{rel.term.name} ({DIRECTION_MAP.get(rel.direction, rel.direction)}) → "
                    + (
                        ", ".join(
                            f"{s_info_map[pk]['label']} (#{pk})" if pk in s_info_map else f"#{pk}" for pk in subjs
                        )
                        or "все"
                    )
                )
                initial_relations_ui.append(
                    {
                        "term_id": rel.term_id,
                        "direction": rel.direction,
                        "subjects": [
                            s_info_map.get(
                                pk,
                                {"id": pk, "type": "entity", "type_label": "Объект", "label": f"Объект #{pk}"},
                            )
                            for pk in subjs
                        ],
                    }
                )

            if PermModel is not None:
                for p in PermModel.objects.filter(data_mart_id=mart.pk).select_related("customer").order_by("id"):
                    uname = p.customer.get_username() if hasattr(p.customer, "get_username") else str(p.customer_id)
                    perm_badges.append(uname)
                    initial_permissions_ui.append(
                        {
                            "user": {
                                "id": p.customer_id,
                                "username": uname,
                                "role_label": "Пользователь",
                                "label": uname,
                            },
                            "can_add": bool(p.can_add),
                            "can_change": bool(p.can_change),
                            "can_delete": bool(p.can_delete),
                        }
                    )

            pos_tids = list(mart.terms.order_by("tree_id", "lft", "id").values_list("id", flat=True))
            neg_tids = list(mart.exclude_terms.order_by("tree_id", "lft", "id").values_list("id", flat=True))
            seen_tids: set[int] = set()
            all_signed: list[int] = []
            for pk in pos_tids:
                seen_tids.add(pk)
                all_signed.append(int(pk))
            for pk in neg_tids:
                if pk not in seen_tids:
                    seen_tids.add(pk)
                    all_signed.append(-int(pk))

            initial.update(
                parent_id=str(mart.parent_id) if mart.parent_id else "",
                name=mart.name,
                slug=mart.slug,
                view_component=mart.view_component or "list",
                ordering=mart.ordering or "-created_at",
                limit=mart.limit,
                view_class=mart.view_class or "",
                description=mart.description or "",
                active=bool(mart.active),
                system_flags=[bit for bit, _ in DATAMART_SYSTEM_FLAG_CHOICES if flags_mask & bit],
                signed_terms=all_signed,
            )

            page_size = min(max(int(mart.limit), 1), 50) if mart.limit else 25
            raw_page = Paginator(eqs, page_size).get_page(request.GET.get("p"))
            preview_items = []
            for ent in raw_page.object_list:
                desc = _describe_entity(ent)
                try:
                    card_url = reverse(f"admin:{entity_app}_{desc['type']}_change", args=[ent.pk])
                except NoReverseMatch:
                    card_url = reverse(f"admin:{entity_app}_entity_change", args=[ent.pk])
                preview_items.append({**desc, "active": bool(ent.active), "card_url": card_url})
            raw_page.object_list = preview_items
            preview_page = raw_page
        else:
            raw_parent = (request.GET.get("parent") or "").strip()
            if raw_parent:
                try:
                    pid = parse_positive_int(raw_parent)
                except ValueError:
                    pid = None
                if pid and DataMart.objects.non_polymorphic().filter(pk=pid).exists():
                    initial["parent_id"] = str(pid)

        status = 200
        if request.method == "POST":
            action = request.POST.get("_action", "save_continue")
            if action == "delete" and mart is not None:
                if not self.has_delete_permission(request, mart):
                    raise PermissionDenied
                if int(mart.system_flags or 0) & 1:
                    form = DataMartEditorForm(initial=initial, exclude_mart=mart)
                    form.add_error(None, "Удаление витрины запрещено системным флагом («Запрет удаления»).")
                    status = 400
                else:
                    title = mart.name
                    mart.delete()
                    invalidate_edw_caches()
                    self.message_user(request, f"Витрина данных «{title}» удалена.", messages.SUCCESS)
                    return redirect(list_url)
            else:
                if (mart is None and not self.has_add_permission(request)) or (
                    mart is not None and not self.has_change_permission(request, mart)
                ):
                    raise PermissionDenied
                form = DataMartEditorForm(request.POST, initial=initial, exclude_mart=mart)
                hydrated_rels = self._hydrate_relations_ui(request.POST.get("relations_json"))
                if hydrated_rels:
                    initial_relations_ui = hydrated_rels
                if form.is_valid():
                    cd = form.cleaned_data
                    parent = cd.get("parent_obj")
                    flags_mask = sum(int(b) for b in (cd.get("system_flags") or ()))
                    signed_list = [int(x) for x in (cd.get("signed_terms") or ())]
                    pos_ids = [x for x in signed_list if x > 0]
                    neg_ids = [-x for x in signed_list if x < 0]
                    try:
                        with transaction.atomic():
                            target = mart if mart is not None else DataMart()
                            parent_changed = mart is not None and mart.parent_id != (parent.pk if parent else None)
                            slug_changed = mart is not None and mart.slug != cd["slug"]
                            target.parent = parent
                            target.name = cd["name"]
                            target.slug = cd["slug"]
                            target.view_component = cd["view_component"]
                            target.ordering = cd["ordering"]
                            target.limit = cd.get("limit")
                            target.view_class = cd["view_class"] or None
                            target.description = (cd.get("description") or "").strip() or None
                            target.active = bool(cd["active"])
                            target.system_flags = flags_mask
                            target.save()
                            if parent_changed or slug_changed:
                                _recompute_subtree_paths(DataMart, target)

                            target.terms.set(pos_ids)
                            target.exclude_terms.set(neg_ids)

                            # Sync DataMartRelation rows atomically
                            DataMartRelation.objects.filter(data_mart_id=target.pk).delete()
                            for r_spec in cd["parsed_relations"]:
                                rel_obj = DataMartRelation.objects.create(
                                    data_mart=target,
                                    term_id=r_spec["term_id"],
                                    direction=r_spec["direction"],
                                )
                                if r_spec["subject_ids"]:
                                    rel_obj.subjects.set(r_spec["subject_ids"])

                            # Sync optional DataMartPermission rows if materialized
                            if PermModel is not None:
                                PermModel.objects.filter(data_mart_id=target.pk).delete()
                                cust_model = PermModel._meta.get_field("customer").remote_field.model
                                User = get_user_model()
                                for p_spec in cd["parsed_permissions"]:
                                    uid = p_spec["user_id"]
                                    if cust_model is User:
                                        if User.objects.filter(pk=uid).exists():
                                            PermModel.objects.create(
                                                data_mart=target,
                                                customer_id=uid,
                                                can_add=p_spec["can_add"],
                                                can_change=p_spec["can_change"],
                                                can_delete=p_spec["can_delete"],
                                            )
                                    elif User.objects.filter(pk=uid).exists():
                                        cust_obj, _ = cust_model.objects.get_or_create(
                                            pk=uid,
                                            defaults={
                                                "recognized": getattr(cust_model, "REGISTERED", 2),
                                                "salutation": "na",
                                            },
                                        )
                                        PermModel.objects.create(
                                            data_mart=target,
                                            customer=cust_obj,
                                            can_add=p_spec["can_add"],
                                            can_change=p_spec["can_change"],
                                            can_delete=p_spec["can_delete"],
                                        )

                        invalidate_edw_caches()
                    except (ValidationError, IntegrityError, DatabaseError) as exc:
                        msg = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
                        form.add_error(None, msg or "Не удалось сохранить витрину данных.")
                        status = 400
                    else:
                        self.message_user(request, f"Витрина данных «{target.name}» сохранена.", messages.SUCCESS)
                        if action == "save_add":
                            nxt = f"{add_url}?parent={parent.pk}" if parent is not None else add_url
                            return redirect(nxt)
                        if action == "save":
                            return redirect(f"{list_url}?focus={target.pk}#datamart-{target.pk}")
                        return redirect(reverse(urls["change"], args=[target.pk]))
                else:
                    status = 400
        else:
            form = DataMartEditorForm(initial=initial, exclude_mart=mart)

        can_delete = (
            mart is not None
            and self.has_delete_permission(request, mart)
            and not bool(int(mart.system_flags or 0) & 1)
        )
        rel_terms_ui = [{"id": tid, "name": tname} for tid, tname in _relation_terms_choices()]
        directions_ui = [{"value": val, "label": lbl} for val, lbl in DIRECTION_CHOICES]

        return self._render_admin(
            request,
            "edw/admin/modern/datamart/datamart_detail.html",
            {
                "title": mart.name if mart is not None else "Добавить витрину данных",
                "mart": mart,
                "form": form,
                "list_url": list_url,
                "filter_url": filter_url,
                "user_lookup_url": user_lookup_url,
                "entity_lookup_url": entity_lookup_url,
                "term_badges": term_badges,
                "rel_badges": rel_badges,
                "perm_badges": perm_badges,
                "relation_terms_json": json.dumps(rel_terms_ui, ensure_ascii=False),
                "directions_json": json.dumps(directions_ui, ensure_ascii=False),
                "initial_relations_json": json.dumps(initial_relations_ui, ensure_ascii=False),
                "initial_permissions_json": json.dumps(initial_permissions_ui, ensure_ascii=False),
                "has_permission_model": PermModel is not None,
                "can_delete": can_delete,
                "preview_page": preview_page,
            },
            status=status,
        )
