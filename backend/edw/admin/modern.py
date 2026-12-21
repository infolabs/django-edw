"""Modern zero-dependency Django 5/6 EDW admin suite (upstreamed from GoGen MDM).

Provides:
- ``EdwWorkingTermsWidget`` / ``EdwWorkingTermsField`` / ``EntityWorkingTermsFormMixin``:
  hierarchical working term-tree selector with instant search, Expand/Collapse All,
  XOR (``semantic_rule == 20``) enforcement, and read-only system/projected terms panel
  preserving ``external_tagging_restriction`` terms on save.
- ``DataMartTermTreeWidget`` / ``DataMartSignedTermsField`` / ``DataMartTreeAdminForm``:
  unified lazy-loading term-tree selector supporting positive inclusion and negative
  ``NOT`` exclusion (``DataMart.terms`` + ``DataMart.exclude_terms``) with polarity chips.
- ``EntityTermsTreeFilter``, ``EntityActiveListFilter``, ``EntityRelationListFilter``:
  right-sidebar collapsible semantic term-tree filter (OR/XOR/AND + NOT subtree closure),
  Jinn-style Active filter, and AJAX Relation filter.
- ``ModernTermAdmin``, ``ModernDataMartAdmin``, ``ModernEntityParentAdmin``,
  ``ModernEntityChildAdmin``, ``edw_entity_inlines``, and ``configure_edw_admin_grouping``
  (without Celery, jQuery jqTree, or ``django-dynamic-raw-id`` dependencies).
"""
from __future__ import annotations

from functools import reduce
import json
import operator
import re

from django import forms
from django.conf import settings
from django.contrib import admin, messages
try:
    from django.contrib.admin.options import ActionLocation as _AdminActionLocation

    _DEFAULT_ACTION_LOCATION = _AdminActionLocation.CHANGE_LIST
except ImportError:  # Django < 6.1
    _AdminActionLocation = None
    _DEFAULT_ACTION_LOCATION = None
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponseBadRequest, JsonResponse
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import NoReverseMatch, path, reverse
from django.views.decorators.http import require_GET
from polymorphic.admin import (
    PolymorphicChildModelAdmin,
    PolymorphicChildModelFilter,
    PolymorphicParentModelAdmin,
)

from edw import settings as edw_settings

EXTERNAL_TAGGING_FLAG = 32  # TermModel.system_flags.external_tagging_restriction (1 << 5)
ATTR_CHAR_OR_MARK = 3       # is_characteristic (1) | is_mark (2)
ATTR_RELATION = 4           # is_relation (4)
SAFE_VIEW_CLASS_RE = re.compile(r"^[A-Za-z0-9_-]+( [A-Za-z0-9_-]+){0,15}\Z")
_ASSET_VERSION = "v=10"


def _static_v(rel_path: str) -> str:
    base = (getattr(settings, "STATIC_URL", None) or "/static/").rstrip("/")
    return f"{base}/{rel_path.lstrip('/')}?{_ASSET_VERSION}"
_TERMS_CSV_RE = re.compile(r"^-?[1-9][0-9]{0,9}(?:,-?[1-9][0-9]{0,9}){0,127}\Z")

RULE_LABELS = {
    10: "ИЛИ",
    20: "Искл. ИЛИ",
    30: "И",
}
RULE_NAMES = {
    10: ("OR", "ИЛИ"),
    20: ("XOR", "Исключающее ИЛИ"),
    30: ("AND", "И"),
}


def _edw_models():
    from edw.models.data_mart import DataMartModel
    from edw.models.entity import EntityModel
    from edw.models.related import EntityRelationModel
    from edw.models.term import TermModel

    return (
        TermModel.materialized,
        DataMartModel.materialized,
        EntityModel.materialized,
        EntityRelationModel.materialized,
        TermModel,
        DataMartModel,
        EntityModel,
    )


def invalidate_edw_caches(root_term=None, entity_ids=()) -> None:
    """Flush in-process buffers and shared Redis/Django EDW cache keys."""
    Term, _DataMart, _Entity, _Rel, TermModel, DataMartModel, EntityModel = _edw_models()
    for fn_name in ("clear_children_buffer", "clear_decompress_buffer", "clear_attribute_ancestors_buffer"):
        fn = getattr(TermModel, fn_name, None)
        if callable(fn):
            fn()
    clear_ent = getattr(EntityModel, "clear_terms_cache_buffer", None)
    if callable(clear_ent):
        clear_ent()

    keys = [
        getattr(TermModel, "ALL_ACTIVE_ROOT_IDS_CACHE_KEY", None),
        getattr(TermModel, "ALL_ACTIVE_CHARACTERISTICS_DESCENDANTS_IDS_CACHE_KEY", None),
        getattr(TermModel, "ALL_ACTIVE_MARKS_DESCENDANTS_IDS_CACHE_KEY", None),
        getattr(DataMartModel, "ALL_ACTIVE_TERMS_COUNT_CACHE_KEY", None),
        getattr(DataMartModel, "ALL_ACTIVE_TERMS_IDS_CACHE_KEY", None),
        f"{Term._meta.object_name.lower()}:toplvl",
        f"{Term._meta.object_name.lower()}:toplvl:actv",
    ]
    cache.delete_many([k for k in keys if k])


def _safe_json(value) -> str:
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def parse_terms_param(raw: str) -> tuple[int, ...]:
    """Parse comma-separated signed non-zero 31-bit Term IDs (>0 include, <0 exclude NOT)."""
    value = (raw or "").strip()
    if not value:
        return ()
    if not _TERMS_CSV_RE.fullmatch(value):
        raise ValueError("invalid_terms_param")
    seen: set[int] = set()
    ordered: list[int] = []
    for part in value.split(","):
        num = int(part)
        if num == 0 or not -(2**31 - 1) <= num <= 2**31 - 1:
            raise ValueError("term_id_out_of_range")
        if num not in seen:
            seen.add(num)
            ordered.append(num)
    return tuple(ordered)


def parse_positive_int(raw) -> int | None:
    if isinstance(raw, (list, tuple)):
        if not raw:
            return None
        if len(raw) != 1:
            raise ValueError("invalid_int_param")
        raw = raw[0]
    if raw is None or raw == "":
        return None
    val = str(raw).strip()
    if not (val.isascii() and val.isdigit() and 1 <= len(val) <= 10):
        raise ValueError("invalid_int_param")
    num = int(val)
    if not 1 <= num <= 2**31 - 1:
        raise ValueError("int_out_of_range")
    return num


# =============================================================================
# 1. Entity Working Term Tree Widget & Form Field
# =============================================================================

def build_working_terms_context(selected_editable_ids: set[int], system_tids: list[int]) -> dict:
    Term, *_ = _edw_models()
    taggable_terms = [
        t
        for t in Term.objects.filter(active=True)
        .only(
            "id", "parent_id", "name", "path", "slug",
            "semantic_rule", "attributes", "system_flags", "tree_id", "lft", "level",
        )
        .order_by("tree_id", "lft", "id")
        if (int(t.system_flags or 0) & EXTERNAL_TAGGING_FLAG) == 0
    ]
    tree_nodes_by_id = {t.pk: t for t in taggable_terms}
    missing_anc = {t.parent_id for t in taggable_terms if t.parent_id and t.parent_id not in tree_nodes_by_id}
    while missing_anc:
        anc_rows = list(
            Term.objects.filter(pk__in=missing_anc).only(
                "id", "parent_id", "name", "path", "slug",
                "semantic_rule", "attributes", "system_flags", "tree_id", "lft", "level",
            )
        )
        if not anc_rows:
            break
        for a in anc_rows:
            tree_nodes_by_id[a.pk] = a
        missing_anc = {a.parent_id for a in anc_rows if a.parent_id and a.parent_id not in tree_nodes_by_id}

    ordered_tree_terms = sorted(tree_nodes_by_id.values(), key=lambda t: (t.tree_id, t.lft, t.pk))
    node_dicts: dict[int, dict] = {}
    working_roots: list[dict] = []
    for t in ordered_tree_terms:
        flags = int(t.system_flags or 0)
        attrs = int(t.attributes or 0)
        parent_obj = tree_nodes_by_id.get(t.parent_id) if t.parent_id else None
        parent_attrs = int(parent_obj.attributes or 0) if parent_obj is not None else 0
        own_badge_attrs = attrs & ~parent_attrs
        selectable = bool(t.active and (flags & EXTERNAL_TAGGING_FLAG) == 0)
        attr_badges = []
        if own_badge_attrs & 1:
            attr_badges.append("Характеристика")
        if own_badge_attrs & 2:
            attr_badges.append("Метка")
        if own_badge_attrs & 4:
            attr_badges.append("Отношение")
        nd = {
            "id": t.pk,
            "parent_id": t.parent_id,
            "name": t.name,
            "slug": t.slug,
            "path": t.path,
            "rule": int(t.semantic_rule or 10),
            "rule_label": RULE_LABELS.get(int(t.semantic_rule or 10), ""),
            "attr_badges": attr_badges,
            "selectable": selectable,
            "checked": t.pk in selected_editable_ids,
            "children": [],
        }
        node_dicts[t.pk] = nd
        if t.parent_id and t.parent_id in node_dicts:
            node_dicts[t.parent_id]["children"].append(nd)
        else:
            working_roots.append(nd)

    system_groups: list[dict] = []
    if system_tids:
        sys_terms = list(
            Term.objects.filter(pk__in=system_tids)
            .only("id", "name", "path", "tree_id", "lft", "active")
            .order_by("tree_id", "lft", "id")
        )
        tree_ids = {t.tree_id for t in sys_terms}
        roots_map = {
            r.tree_id: r.name
            for r in Term.objects.filter(tree_id__in=tree_ids, parent__isnull=True).only("tree_id", "name")
        }
        grouped: dict[int, dict] = {}
        for t in sys_terms:
            g = grouped.get(t.tree_id)
            if g is None:
                g = {"root_name": roots_map.get(t.tree_id, "Системные термины"), "items": []}
                grouped[t.tree_id] = g
                system_groups.append(g)
            g["items"].append({"id": t.pk, "name": t.name, "path": t.path, "active": t.active})

    return {
        "working_roots": working_roots,
        "system_groups": system_groups,
        "system_count": len(system_tids),
    }


class EdwWorkingTermsWidget(forms.Widget):
    """Hierarchical working term-tree widget + read-only system terms box."""

    @property
    def media(self):
        return forms.Media(
            css={"all": (_static_v("edw/admin/modern/entity_term_tree.css"),)},
            js=(_static_v("edw/admin/modern/entity_term_tree.js"),),
        )

    def __init__(self, attrs=None):
        super().__init__(attrs=attrs)
        self.system_term_ids: list[int] = []
        self.allow_xor_multiselect: bool = False
        self.entity_instance = None

    def value_from_datadict(self, data, files, name):
        if hasattr(data, "getlist"):
            return data.getlist(name)
        val = data.get(name)
        if val is None:
            return []
        return val if isinstance(val, (list, tuple)) else [val]

    def render(self, name, value, attrs=None, renderer=None):
        raw_vals = value or []
        if not isinstance(raw_vals, (list, tuple, set)):
            raw_vals = [raw_vals]
        selected_ids: list[int] = []
        seen: set[int] = set()
        for item in raw_vals:
            pk = getattr(item, "pk", item)
            try:
                num = int(pk)
            except (TypeError, ValueError):
                continue
            if 1 <= num <= 2**31 - 1 and num not in seen:
                seen.add(num)
                selected_ids.append(num)
        selected_ids.sort()

        tree_ctx = build_working_terms_context(set(selected_ids), self.system_term_ids)
        s1_enabled = bool(edw_settings.get_ai_setting("enabled", False))
        s1_analyze_url = ""
        if s1_enabled:
            try:
                s1_analyze_url = reverse("edw:edw-ai-analyze-draft")
            except Exception:
                s1_analyze_url = "/edw/api/ai/analyze-draft/"
        ent_pk = getattr(self.entity_instance, "pk", None) if self.entity_instance is not None else None
        return render_to_string(
            "edw/admin/modern/widgets/working_terms_widget.html",
            {
                "field_name": name,
                "selected_ids": selected_ids,
                "selected_json": json.dumps(selected_ids),
                "allow_xor_multiselect": bool(self.allow_xor_multiselect),
                "s1_enabled": s1_enabled,
                "s1_analyze_url": s1_analyze_url,
                "entity_id": ent_pk or "",
                "system_term_groups": tree_ctx["system_groups"],
                "system_term_count": tree_ctx["system_count"],
                "config_json": _safe_json({"working_term_tree": tree_ctx["working_roots"]}),
            },
        )


class EdwWorkingTermsField(forms.Field):
    widget = EdwWorkingTermsWidget

    def __init__(self, *args, allow_xor_multiselect: bool = False, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("label", "Термины хранилища данных (EDW)")
        self.allow_xor_multiselect = bool(allow_xor_multiselect)
        super().__init__(*args, **kwargs)

    def clean(self, value) -> list[int]:
        Term, *_ = _edw_models()
        raw_list = value or []
        parsed_tids: list[int] = []
        for item in raw_list:
            try:
                tid = int(item)
            except (TypeError, ValueError):
                raise ValidationError("Идентификатор термина должен быть положительным числом.")
            if not (1 <= tid <= 2**31 - 1):
                raise ValidationError("Идентификатор термина вне допустимого диапазона.")
            parsed_tids.append(tid)
        parsed_tids = sorted(set(parsed_tids))
        if not parsed_tids:
            return []

        term_rows = list(
            Term.objects.filter(pk__in=parsed_tids).only("id", "parent_id", "name", "active", "system_flags")
        )
        if len(term_rows) != len(parsed_tids):
            raise ValidationError("Один из выбранных терминов не найден.")
        for t in term_rows:
            if not t.active or (int(t.system_flags or 0) & EXTERNAL_TAGGING_FLAG) != 0:
                raise ValidationError(f"Термин «{t.name}» управляется системой и не может изменяться вручную.")

        parent_ids = {t.parent_id for t in term_rows if t.parent_id}
        if parent_ids and not self.allow_xor_multiselect:
            xor_parents = {
                p.pk: p.name
                for p in Term.objects.filter(pk__in=parent_ids, semantic_rule=20).only("id", "name")
            }
            if xor_parents:
                counts: dict[int, int] = {}
                for t in term_rows:
                    if t.parent_id in xor_parents:
                        counts[t.parent_id] = counts.get(t.parent_id, 0) + 1
                        if counts[t.parent_id] > 1:
                            raise ValidationError(
                                f"В ветке «{xor_parents[t.parent_id]}» (правило «Исключающее ИЛИ») "
                                "можно выбрать не более одного термина."
                            )
        return parsed_tids


def split_entity_term_ids(entity) -> tuple[list[int], list[int]]:
    """Return ``(editable_term_ids, system_term_ids)`` for an Entity instance."""
    if entity is None or not getattr(entity, "pk", None):
        return [], []
    Term, _DataMart, Entity, *_ = _edw_models()
    through = Entity.terms.through
    all_tids = list(
        through.objects.filter(entity_id=entity.pk).order_by("term_id").values_list("term_id", flat=True)
    )
    if not all_tids:
        return [], []
    editable = {
        t.pk
        for t in Term.objects.filter(pk__in=all_tids, active=True).only("id", "system_flags")
        if (int(t.system_flags or 0) & EXTERNAL_TAGGING_FLAG) == 0
    }
    edit_list = sorted(editable)
    sys_list = [tid for tid in all_tids if tid not in editable]
    return edit_list, sys_list


def save_entity_working_terms(entity, desired_editable_ids: list[int]) -> None:
    """Atomically sync editable working terms on ``entity`` while preserving all system terms."""
    if entity is None or not getattr(entity, "pk", None):
        return
    _Term, _DataMart, Entity, *_ = _edw_models()
    through = Entity.terms.through
    current_editable, _sys = split_entity_term_ids(entity)
    cur_set = set(current_editable)
    want_set = {int(x) for x in (desired_editable_ids or ())}

    to_remove = cur_set - want_set
    to_add = sorted(want_set - cur_set)
    if to_remove:
        through.objects.filter(entity_id=entity.pk, term_id__in=to_remove).delete()
    if to_add:
        through.objects.bulk_create(
            [through(entity_id=entity.pk, term_id=tid) for tid in to_add],
            ignore_conflicts=True,
        )
    if to_remove or to_add:
        invalidate_edw_caches(entity_ids=(entity.pk,))


def _build_full_term_paths(terms_list: list) -> dict[int, str]:
    Term, *_ = _edw_models()
    by_id = {t.pk: t for t in terms_list}
    missing = {t.parent_id for t in terms_list if t.parent_id and t.parent_id not in by_id}
    while missing:
        parents = list(Term.objects.filter(pk__in=missing).only("id", "parent_id", "name"))
        if not parents:
            break
        for p in parents:
            by_id[p.pk] = p
        missing = {p.parent_id for p in parents if p.parent_id and p.parent_id not in by_id}

    out: dict[int, str] = {}
    for t in terms_list:
        parts = [t.name]
        cur_pid = t.parent_id
        guard = 0
        while cur_pid and cur_pid in by_id and guard < 32:
            parent_obj = by_id[cur_pid]
            parts.append(parent_obj.name)
            cur_pid = parent_obj.parent_id
            guard += 1
        parts.reverse()
        if len(parts) > 1 and parts[0] == "Тематическая модель":
            parts = parts[1:]
        out[t.pk] = " / ".join(parts)
    return out


class EdwEntityAttributesWidget(forms.Widget):
    """GoGen MDM interactive Marks/Characteristics, Outgoing/Incoming Relations & Related DataMarts widget."""

    @property
    def media(self):
        return forms.Media(
            css={"all": (_static_v("edw/admin/modern/entity_term_tree.css"),)},
            js=(_static_v("edw/admin/modern/entity_card_relations.js"),),
        )

    def __init__(self, attrs=None):
        super().__init__(attrs=attrs)
        self.entity_instance = None

    def render(self, name, value, attrs=None, renderer=None):
        from edw.models.related import (
            AdditionalEntityCharacteristicOrMarkModel,
            EntityRelatedDataMartModel,
        )

        Term, DataMart, Entity, EntityRelation, *_ = _edw_models()
        MarkModel = AdditionalEntityCharacteristicOrMarkModel.materialized
        RelDMModel = EntityRelatedDataMartModel.materialized
        app_label = Entity._meta.app_label
        ent_pk = getattr(self.entity_instance, "pk", None)

        payload = {"marks": [], "relations": [], "datamarts": []}
        if isinstance(value, str) and value.strip():
            try:
                parsed = json.loads(value)
                if isinstance(parsed, dict):
                    payload = {
                        "marks": parsed.get("marks") if isinstance(parsed.get("marks"), list) else [],
                        "relations": parsed.get("relations") if isinstance(parsed.get("relations"), list) else [],
                        "datamarts": parsed.get("datamarts") if isinstance(parsed.get("datamarts"), list) else [],
                    }
            except ValueError:
                pass
        elif isinstance(value, dict):
            payload = value
        elif ent_pk:
            payload = load_entity_edw_attributes(self.entity_instance)

        existing_mark_tids = {
            int(m["term_id"])
            for m in payload.get("marks", ())
            if isinstance(m, dict) and str(m.get("term_id", "")).isdigit()
        }
        q_marks = Q(active=True) | (Q(pk__in=existing_mark_tids) if existing_mark_tids else Q())
        candidate_marks = [
            t
            for t in Term.objects.filter(q_marks)
            .only("id", "parent_id", "name", "attributes", "system_flags", "active", "tree_id", "lft")
            .order_by("tree_id", "lft", "id")
            if (int(t.attributes or 0) & ATTR_CHAR_OR_MARK) != 0
            and ((t.active and (int(t.system_flags or 0) & EXTERNAL_TAGGING_FLAG) == 0) or t.pk in existing_mark_tids)
        ]
        mark_paths = _build_full_term_paths(candidate_marks)
        mark_choices = []
        for t in candidate_marks:
            a_bits = int(t.attributes or 0)
            kind = "Характеристика и метка" if (a_bits & 3) == 3 else ("Характеристика" if (a_bits & 1) else "Метка")
            mark_choices.append({"id": t.pk, "label": f"{mark_paths.get(t.pk, t.name)} [{kind}]"})

        rel_terms = [
            t
            for t in Term.objects.filter(active=True)
            .only("id", "parent_id", "name", "slug", "attributes", "tree_id", "lft")
            .order_by("tree_id", "lft", "id")
            if (int(t.attributes or 0) & ATTR_RELATION) != 0
        ]
        rel_paths = _build_full_term_paths(rel_terms)
        relation_choices = [{"id": t.pk, "label": rel_paths.get(t.pk, t.name)} for t in rel_terms]

        target_ids = {
            int(r["to_entity_id"])
            for r in payload.get("relations", ())
            if isinstance(r, dict) and str(r.get("to_entity_id", "")).isdigit() and int(r["to_entity_id"]) > 0
        }
        ent_meta_map: dict[int, dict] = {}
        if target_ids:
            for e_obj in Entity.objects.filter(pk__in=target_ids):
                desc = _describe_entity(e_obj)
                try:
                    a_url = reverse(f"admin:{app_label}_{desc['type']}_change", args=[e_obj.pk])
                except NoReverseMatch:
                    a_url = reverse(f"admin:{app_label}_entity_change", args=[e_obj.pk])
                ent_meta_map[e_obj.pk] = {**desc, "admin_url": a_url}

        backward_initial = (
            query_entity_backward_relations(ent_pk, page=1, page_size=15)
            if ent_pk
            else {
                "total_all": 0,
                "filtered_total": 0,
                "page": 1,
                "num_pages": 1,
                "page_size": 15,
                "start_index": 0,
                "end_index": 0,
                "term_facets": [],
                "rows": [],
            }
        )
        warehouse_rel_url = (
            f"{reverse(f'admin:{app_label}_entity_changelist')}?rel_subj={ent_pk}"
            if ent_pk
            else ""
        )

        dm_app = DataMart._meta.app_label
        dm_model = DataMart._meta.model_name
        datamart_choices = []
        for dm in DataMart.objects.order_by("tree_id", "lft", "id").only("id", "name", "slug", "active", "level"):
            indent = "— " * min(int(dm.level or 0), 5)
            suffix = "" if dm.active else " [неактивна]"
            try:
                dm_url = reverse(f"admin:{dm_app}_{dm_model}_change", args=[dm.pk])
            except NoReverseMatch:
                dm_url = ""
            datamart_choices.append(
                {"id": dm.pk, "label": f"{indent}{dm.name} ({dm.slug}){suffix}", "admin_url": dm_url}
            )

        config = {
            "app_label": app_label,
            "entity_id": ent_pk or 0,
            "lookup_url": reverse(f"admin:{app_label}_entity_relation_lookup"),
            "backward_url": reverse(f"admin:{app_label}_entity_backward_relations"),
            "warehouse_rel_url": warehouse_rel_url,
            "backward_initial": backward_initial,
            "mark_choices": mark_choices,
            "relation_choices": relation_choices,
            "initial_relations_meta": list(ent_meta_map.values()),
            "datamart_choices": datamart_choices,
        }
        return render_to_string(
            "edw/admin/modern/widgets/entity_attributes_widget.html",
            {
                "field_name": name,
                "payload_json": json.dumps(payload, ensure_ascii=False),
                "backward_total": backward_initial["total_all"],
                "warehouse_rel_url": warehouse_rel_url,
                "config_json": _safe_json(config),
            },
        )


def load_entity_edw_attributes(entity) -> dict:
    from edw.models.related import (
        AdditionalEntityCharacteristicOrMarkModel,
        EntityRelatedDataMartModel,
    )

    if entity is None or not getattr(entity, "pk", None):
        return {"marks": [], "relations": [], "datamarts": []}
    _Term, _DataMart, _Entity, EntityRelation, *_ = _edw_models()
    MarkModel = AdditionalEntityCharacteristicOrMarkModel.materialized
    RelDMModel = EntityRelatedDataMartModel.materialized

    marks = [
        {"term_id": r["term_id"], "value": r["value"], "view_class": r["view_class"] or ""}
        for r in MarkModel.objects.filter(entity_id=entity.pk)
        .order_by("term_id", "id")
        .values("term_id", "value", "view_class")
    ]
    relations = [
        {"term_id": r["term_id"], "to_entity_id": r["to_entity_id"]}
        for r in EntityRelation.objects.filter(from_entity_id=entity.pk)
        .order_by("term_id", "to_entity_id")
        .values("term_id", "to_entity_id")
    ]
    datamarts = list(
        RelDMModel.objects.filter(entity_id=entity.pk)
        .order_by("data_mart_id")
        .values_list("data_mart_id", flat=True)
    )
    return {"marks": marks, "relations": relations, "datamarts": datamarts}


class EdwEntityAttributesField(forms.Field):
    widget = EdwEntityAttributesWidget

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("label", "")
        super().__init__(*args, **kwargs)

    def clean(self, value) -> dict:
        Term, DataMart, Entity, *_ = _edw_models()
        if not value:
            return {"marks": [], "relations": [], "datamarts": []}
        if isinstance(value, str):
            try:
                raw = json.loads(value)
            except ValueError:
                raise ValidationError("Некорректный JSON атрибутов и связей EDW.")
        elif isinstance(value, dict):
            raw = value
        else:
            raise ValidationError("Некорректный формат атрибутов и связей EDW.")

        # 1. Marks
        clean_marks: list[dict] = []
        for row in (raw.get("marks") or ())[:200]:
            if not isinstance(row, dict):
                continue
            tid = int(row.get("term_id") or 0)
            val = str(row.get("value") or "").strip()
            vcls = " ".join(str(row.get("view_class") or "").strip().split())
            if not tid and not val and not vcls:
                continue
            if tid <= 0:
                raise ValidationError("Выберите термин для дополнительной характеристики или метки.")
            if not val:
                raise ValidationError("Введите значение дополнительной характеристики или метки.")
            if vcls and not SAFE_VIEW_CLASS_RE.fullmatch(vcls):
                raise ValidationError("Классы представления характеристики содержат недопустимые символы.")
            t_obj = Term.objects.filter(pk=tid).only("id", "attributes").first()
            if t_obj is None or (int(t_obj.attributes or 0) & ATTR_CHAR_OR_MARK) == 0:
                raise ValidationError(f"Термин № {tid} не имеет атрибута «Характеристика» или «Метка».")
            clean_marks.append({"term_id": tid, "value": val[:255], "view_class": vcls})

        # 2. Relations
        clean_rels: list[dict] = []
        seen_rels: set[tuple[int, int]] = set()
        for row in (raw.get("relations") or ())[:300]:
            if not isinstance(row, dict):
                continue
            tid = int(row.get("term_id") or 0)
            tgt = int(row.get("to_entity_id") or 0)
            if not tid and not tgt:
                continue
            if tid <= 0 or tgt <= 0:
                raise ValidationError("В строке отношения необходимо выбрать и тип отношения, и целевой объект.")
            if (tid, tgt) in seen_rels:
                continue
            t_obj = Term.objects.filter(pk=tid, active=True).only("id", "attributes").first()
            if t_obj is None or (int(t_obj.attributes or 0) & ATTR_RELATION) == 0:
                raise ValidationError(f"Термин № {tid} не является активным отношением.")
            if not Entity.objects.non_polymorphic().filter(pk=tgt).exists():
                raise ValidationError(f"Целевой объект отношения № {tgt} не найден в хранилище.")
            seen_rels.add((tid, tgt))
            clean_rels.append({"term_id": tid, "to_entity_id": tgt})

        # 3. Related DataMarts
        clean_dms: list[int] = []
        for raw_dm in (raw.get("datamarts") or ())[:100]:
            try:
                dmid = int(raw_dm)
            except (TypeError, ValueError):
                continue
            if dmid > 0 and dmid not in clean_dms:
                clean_dms.append(dmid)
        if clean_dms:
            if DataMart.objects.non_polymorphic().filter(pk__in=clean_dms).count() != len(clean_dms):
                raise ValidationError("Одна из выбранных связанных витрин данных не найдена.")

        return {"marks": clean_marks, "relations": clean_rels, "datamarts": clean_dms}


def save_entity_edw_attributes(entity, attrs_payload: dict) -> None:
    """Atomically persist Marks, Outgoing Relations, and Related DataMarts on ``entity``."""
    from edw.models.related import (
        AdditionalEntityCharacteristicOrMarkModel,
        EntityRelatedDataMartModel,
    )

    if entity is None or not getattr(entity, "pk", None) or not isinstance(attrs_payload, dict):
        return
    _Term, _DataMart, _Entity, EntityRelation, *_ = _edw_models()
    MarkModel = AdditionalEntityCharacteristicOrMarkModel.materialized
    RelDMModel = EntityRelatedDataMartModel.materialized

    with transaction.atomic():
        MarkModel.objects.filter(entity_id=entity.pk).delete()
        marks = attrs_payload.get("marks") or []
        if marks:
            MarkModel.objects.bulk_create(
                [
                    MarkModel(
                        entity_id=entity.pk,
                        term_id=m["term_id"],
                        value=m["value"],
                        view_class=m["view_class"] or None,
                    )
                    for m in marks
                ]
            )

        EntityRelation.objects.filter(from_entity_id=entity.pk).delete()
        rels = [r for r in (attrs_payload.get("relations") or ()) if int(r["to_entity_id"]) != entity.pk]
        if rels:
            EntityRelation.objects.bulk_create(
                [
                    EntityRelation(
                        from_entity_id=entity.pk,
                        term_id=r["term_id"],
                        to_entity_id=r["to_entity_id"],
                    )
                    for r in rels
                ],
                ignore_conflicts=True,
            )

        RelDMModel.objects.filter(entity_id=entity.pk).delete()
        dms = attrs_payload.get("datamarts") or []
        if dms:
            RelDMModel.objects.bulk_create(
                [RelDMModel(entity_id=entity.pk, data_mart_id=dmid) for dmid in dms],
                ignore_conflicts=True,
            )

    invalidate_edw_caches(entity_ids=(entity.pk,))


class EntityWorkingTermsFormMixin(forms.ModelForm):
    """ModelForm mixin equipping Entity forms with GoGen's Working Term Tree and EDW Attributes widgets."""

    allow_xor_working_terms: bool = False
    working_terms = EdwWorkingTermsField()
    edw_attributes = EdwEntityAttributesField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        editable_ids, system_ids = split_entity_term_ids(self.instance)
        field = self.fields["working_terms"]
        field.initial = editable_ids
        field.allow_xor_multiselect = bool(self.allow_xor_working_terms)
        field.widget.system_term_ids = system_ids
        field.widget.allow_xor_multiselect = bool(self.allow_xor_working_terms)
        field.widget.entity_instance = self.instance

        attrs_field = self.fields["edw_attributes"]
        attrs_data = load_entity_edw_attributes(self.instance)
        attrs_field.initial = attrs_data
        attrs_field.widget.entity_instance = self.instance
        if not self.is_bound:
            self.initial["working_terms"] = editable_ids
            self.initial["edw_attributes"] = attrs_data


# =============================================================================
# 2. DataMart Term Tree Widget & Form (positive inclusion + negative exclusion)
# =============================================================================

class DataMartTermTreeWidget(forms.Widget):
    """Autonomous TermTreeWidget for DataMartAdmin (inclusion + NOT exclusion)."""

    @property
    def media(self):
        return forms.Media(
            css={"all": (_static_v("edw/admin/modern/datamart_terms.css"),)},
            js=(_static_v("edw/admin/modern/datamart_terms.js"),),
        )

    def value_from_datadict(self, data, files, name):
        if hasattr(data, "getlist"):
            return data.getlist(name)
        val = data.get(name)
        if val is None:
            return []
        return val if isinstance(val, (list, tuple)) else [val]

    def render(self, name, value, attrs=None, renderer=None):
        Term, _DataMart, Entity, *_ = _edw_models()
        raw_vals = value or []
        if not isinstance(raw_vals, (list, tuple, set)):
            raw_vals = [raw_vals]
        signed_ids: list[int] = []
        seen_abs: set[int] = set()
        for item in raw_vals:
            try:
                signed_pk = int(item)
            except (TypeError, ValueError):
                continue
            apk = abs(signed_pk)
            if signed_pk != 0 and 1 <= apk <= 2**31 - 1 and apk not in seen_abs:
                seen_abs.add(apk)
                signed_ids.append(signed_pk)

        selected_items = []
        if signed_ids:
            rows_by_pk = {
                t.pk: t
                for t in Term.objects.filter(pk__in=[abs(x) for x in signed_ids]).only("id", "name", "path")
            }
            for signed_pk in signed_ids:
                pk = abs(signed_pk)
                t = rows_by_pk.get(pk)
                if t is None:
                    continue
                selected_items.append(
                    {
                        "id": pk,
                        "signed_id": signed_pk,
                        "excluded": signed_pk < 0,
                        "label": t.name,
                        "path": t.path,
                    }
                )

        app_label = Entity._meta.app_label
        tree_url = reverse(f"admin:{app_label}_entity_terms_tree")
        return render_to_string(
            "edw/admin/modern/widgets/datamart_term_tree_widget.html",
            {
                "field_name": name,
                "selected_items": selected_items,
                "selected_items_json": json.dumps(selected_items, ensure_ascii=False),
                "selected_csv": ",".join(str(x["signed_id"]) for x in selected_items),
                "tree_url": tree_url,
                "indicators_url": static("edw/admin/modern/theme-indicators.svg"),
            },
        )


class DataMartSignedTermsField(forms.Field):
    widget = DataMartTermTreeWidget

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("label", "Термины и исключения витрины (дерево EDW)")
        kwargs.setdefault(
            "help_text",
            "Отметьте термины галочкой для отбора объектов. Для исключения ветви (NOT) нажмите «−» справа "
            "от термина, Alt + клик по строке или инвертируйте плашку выбранного термина (✓ ⇄ −).",
        )
        super().__init__(*args, **kwargs)

    def clean(self, value) -> list[int]:
        Term, *_ = _edw_models()
        raw_list = value or []
        signed_ids: list[int] = []
        seen_abs: set[int] = set()
        for item in raw_list:
            try:
                num = int(item)
            except (TypeError, ValueError):
                raise ValidationError("Некорректный идентификатор термина витрины.")
            apk = abs(num)
            if num == 0 or not (1 <= apk <= 2**31 - 1):
                raise ValidationError("Идентификатор термина витрины вне диапазона.")
            if apk not in seen_abs:
                seen_abs.add(apk)
                signed_ids.append(num)
        if seen_abs:
            found_count = Term.objects.filter(pk__in=seen_abs).count()
            if found_count != len(seen_abs):
                raise ValidationError("Один из выбранных терминов витрины не найден.")
        return signed_ids


class DataMartTreeAdminForm(forms.ModelForm):
    signed_terms = DataMartSignedTermsField()

    class Meta:
        exclude = ("terms", "exclude_terms")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        initial_signed: list[int] = []
        if self.instance and self.instance.pk:
            pos = list(self.instance.terms.order_by("tree_id", "lft", "id").values_list("id", flat=True))
            neg = list(self.instance.exclude_terms.order_by("tree_id", "lft", "id").values_list("id", flat=True))
            seen: set[int] = set()
            for pk in pos:
                seen.add(pk)
                initial_signed.append(int(pk))
            for pk in neg:
                if pk not in seen:
                    seen.add(pk)
                    initial_signed.append(-int(pk))
        self.fields["signed_terms"].initial = initial_signed
        if not self.is_bound:
            self.initial["signed_terms"] = initial_signed


def save_datamart_signed_terms(datamart, signed_ids: list[int]) -> None:
    if datamart is None or not getattr(datamart, "pk", None):
        return
    pos_ids = [int(x) for x in (signed_ids or ()) if int(x) > 0]
    neg_ids = [-int(x) for x in (signed_ids or ()) if int(x) < 0]
    datamart.terms.set(pos_ids)
    datamart.exclude_terms.set(neg_ids)
    invalidate_edw_caches()


# =============================================================================
# 3. Right-Sidebar Semantic Term Tree, Active & Relation Changelist Filters
# =============================================================================

def apply_semantic_term_filter(queryset, selected_ids: tuple[int, ...], exclude_ids: tuple[int, ...] = ()):
    """Filter Entity queryset using EDW hierarchical semantic rules (OR / XOR / AND + NOT exclusions)."""
    if not selected_ids and not exclude_ids:
        return queryset

    Term, _DataMart, Entity, *_ = _edw_models()
    pos_ids: list[int] = []
    neg_ids: list[int] = []
    for raw in selected_ids:
        ix = int(raw)
        if ix == 0:
            return queryset.none()
        if ix > 0:
            pos_ids.append(ix)
        else:
            neg_ids.append(-ix)
    for raw in exclude_ids:
        ix = abs(int(raw))
        if ix == 0:
            return queryset.none()
        neg_ids.append(ix)

    pos_set = set(pos_ids)
    neg_set = set(neg_ids)
    candidate_pks = pos_set | neg_set
    if not candidate_pks:
        return queryset

    auth_qs = Term.objects.filter(active=True)
    cols = ("id", "parent_id", "tree_id", "lft", "rght", "level", "semantic_rule", "system_flags")
    authorized_rows = {r["id"]: r for r in auth_qs.filter(pk__in=candidate_pks).values(*cols)}
    if len(authorized_rows) != len(candidate_pks):
        return queryset.none()

    through = Entity.terms.through
    exact_bit = int(getattr(Term.system_flags, "exact_match", 64))

    if pos_set:
        selected_rows = [authorized_rows[pk] for pk in pos_set]
        anc_q = Q()
        for r in selected_rows:
            anc_q |= Q(tree_id=r["tree_id"], lft__lte=r["lft"], rght__gte=r["rght"])
        family_rows = list(auth_qs.filter(anc_q).order_by("tree_id", "lft").values(*cols))
        nodes = {r["id"]: r for r in family_rows}

        children_map: dict[int | None, list[int]] = {None: []}
        for pk in nodes:
            children_map[pk] = []
        for pk, row in nodes.items():
            parent_pk = row["parent_id"]
            attach_to = parent_pk if parent_pk in nodes else None
            children_map[attach_to].append(pk)

        def subtree_exists(row) -> Q:
            sub = through.objects.filter(
                entity_id=OuterRef("pk"),
                term__tree_id=row["tree_id"],
                term__lft__gte=row["lft"],
                term__rght__lte=row["rght"],
                term__active=True,
            )
            return Q(Exists(sub))

        def direct_exists(pk: int) -> Q:
            return Q(Exists(through.objects.filter(entity_id=OuterRef("pk"), term_id=pk)))

        def build_predicate(pk: int | None) -> Q:
            kids = children_map.get(pk, ())
            if pk is None:
                return reduce(operator.and_, (build_predicate(k) for k in kids))
            row = nodes[pk]
            if not kids:
                if int(row.get("system_flags") or 0) & exact_bit:
                    return direct_exists(pk)
                return subtree_exists(row)
            rule = row["semantic_rule"]
            op = operator.and_ if rule == Term.AND_RULE else operator.or_
            combined = reduce(op, (build_predicate(k) for k in kids))
            if pk in pos_set:
                return direct_exists(pk) | combined
            return combined

        queryset = queryset.filter(build_predicate(None))

    if neg_set:
        neg_clauses = []
        for pk in sorted(neg_set):
            row = authorized_rows[pk]
            if int(row.get("system_flags") or 0) & exact_bit:
                neg_clauses.append(Q(term_id=pk))
            else:
                neg_clauses.append(
                    Q(
                        term__tree_id=row["tree_id"],
                        term__lft__gte=row["lft"],
                        term__rght__lte=row["rght"],
                        term__active=True,
                    )
                )
        excl_sub = through.objects.filter(entity_id=OuterRef("pk")).filter(reduce(operator.or_, neg_clauses))
        queryset = queryset.filter(~Exists(excl_sub))

    return queryset


class EntityTermsTreeFilter(admin.SimpleListFilter):
    """Right-sidebar collapsible semantic term-tree filter."""

    title = "Термины"
    parameter_name = "terms"
    template = "edw/admin/modern/filters/entity_terms_filter.html"

    def lookups(self, request, model_admin):
        return (("tree", "Дерево терминов"),)

    def queryset(self, request, queryset):
        raw = self.value()
        if not raw:
            return queryset
        try:
            ids = parse_terms_param(raw)
        except ValueError:
            return queryset.none()
        return apply_semantic_term_filter(queryset, ids)

    def choices(self, cl):
        _Term, _DataMart, Entity, *_ = _edw_models()
        raw = self.value() or ""
        try:
            selected = parse_terms_param(raw) if raw else ()
        except ValueError:
            selected = ()
        app_label = Entity._meta.app_label
        yield {
            "selected_csv": ",".join(str(x) for x in selected),
            "selected_count": len(selected),
            "has_selection": bool(selected),
            "clear_url": cl.get_query_string(remove=[self.parameter_name]),
            "tree_url": reverse(f"admin:{app_label}_entity_terms_tree"),
        }


class EntityActiveListFilter(admin.SimpleListFilter):
    """Jinn/GoGen-style 'Активен' (Все / да / нет) filter."""

    title = "Активен"
    parameter_name = "active__exact"
    template = "edw/admin/modern/filters/entity_active_filter.html"

    def lookups(self, request, model_admin):
        return (("1", "да"), ("0", "нет"))

    def choices(self, cl):
        yield {
            "selected": self.value() is None,
            "query_string": cl.get_query_string(remove=[self.parameter_name]),
            "display": "Все",
        }
        for lookup, title in self.lookup_choices:
            yield {
                "selected": self.value() == str(lookup),
                "query_string": cl.get_query_string({self.parameter_name: lookup}),
                "display": title,
            }

    def queryset(self, request, queryset):
        if self.value() == "1":
            return queryset.filter(active=True)
        if self.value() == "0":
            return queryset.filter(active=False)
        return queryset


def _describe_entity(ent) -> dict:
    real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
    label = (
        getattr(real, "entity_name", None)
        or getattr(real, "title", None)
        or getattr(real, "name", None)
        or str(real)
    )
    return {
        "id": ent.pk,
        "type": real._meta.model_name,
        "type_label": str(real._meta.verbose_name),
        "label": str(label),
    }


def _relation_terms_choices() -> list[tuple[int, str]]:
    Term, *_ = _edw_models()
    is_rel = int(getattr(Term.attributes, "is_relation", 4))
    rows = [
        (t.pk, t.name)
        for t in Term.objects.filter(active=True).only("id", "name", "attributes").order_by("tree_id", "lft", "id")
        if int(t.attributes or 0) & is_rel
    ]
    return sorted(rows, key=lambda x: (x[1], x[0]))


class EntityRelationListFilter(admin.ListFilter):
    """Jinn/GoGen-style 'Отношение' right-sidebar filter with live AJAX entity lookup."""

    title = "Отношение"
    template = "edw/admin/modern/filters/entity_relation_filter.html"

    def __init__(self, request, params, model, model_admin):
        super().__init__(request, params, model, model_admin)
        for p in ("rel_subj", "rel_term"):
            if p in params:
                val = params.pop(p)
                if isinstance(val, (list, tuple)):
                    val = val[0] if val else ""
                if val:
                    self.used_parameters[p] = str(val)

    def has_output(self):
        return True

    def expected_parameters(self):
        return ["rel_subj", "rel_term"]

    def queryset(self, request, queryset):
        _Term, _DataMart, _Entity, EntityRelation, *_ = _edw_models()
        raw_subj = self.used_parameters.get("rel_subj")
        raw_term = self.used_parameters.get("rel_term")
        if not raw_subj:
            return queryset
        try:
            subj_id = parse_positive_int(raw_subj)
            term_id = parse_positive_int(raw_term) if raw_term else None
        except ValueError:
            return queryset.none()
        if subj_id is None:
            return queryset
        rel_base = EntityRelation.objects.all()
        if term_id is not None:
            rel_base = rel_base.filter(term_id=term_id, term__active=True)
        edge_q = Exists(rel_base.filter(from_entity_id=OuterRef("pk"), to_entity_id=subj_id)) | Exists(
            rel_base.filter(to_entity_id=OuterRef("pk"), from_entity_id=subj_id)
        )
        return queryset.filter(edge_q)

    def choices(self, cl):
        _Term, _DataMart, Entity, *_ = _edw_models()
        raw_subj = self.used_parameters.get("rel_subj", "")
        raw_term = self.used_parameters.get("rel_term", "")
        subj_label = ""
        if raw_subj:
            try:
                sid = parse_positive_int(raw_subj)
            except ValueError:
                sid = None
            if sid is not None:
                found = Entity.objects.filter(pk=sid).first()
                if found is not None:
                    info = _describe_entity(found)
                    subj_label = f"{info['label']} (#{info['id']})"
        app_label = Entity._meta.app_label
        yield {
            "selected_subj": raw_subj,
            "selected_term": raw_term,
            "subject_label": subj_label,
            "has_selection": bool(raw_subj),
            "relation_terms": _relation_terms_choices(),
            "clear_url": cl.get_query_string(remove=["rel_subj", "rel_term"]),
            "lookup_url": reverse(f"admin:{app_label}_entity_relation_lookup"),
        }


# =============================================================================
# 4. Lazy JSON Endpoints (terms-tree/ & relation-lookup/)
# =============================================================================

def terms_tree_json_view(request):
    """Lazy on-demand JSON feed for EntityTermsTreeFilter & DataMartTermTreeWidget."""
    allowed = {"node", "selected", "q", "open_selected"}
    if not set(request.GET).issubset(allowed):
        return HttpResponseBadRequest("Invalid parameters")

    raw_node = request.GET.get("node")
    raw_selected = request.GET.get("selected", "")
    q = request.GET.get("q", "").strip()
    open_selected = request.GET.get("open_selected", "")
    if len(q) > 100 or (raw_node is not None and q) or open_selected not in ("", "0", "1"):
        return HttpResponseBadRequest("Invalid parameters")

    node_id = None
    if raw_node is not None and raw_node != "":
        try:
            node_id = parse_positive_int(raw_node)
        except ValueError:
            return HttpResponseBadRequest("Invalid node")

    try:
        selected_ids = set(parse_terms_param(raw_selected)) if raw_selected.strip() else set()
    except ValueError:
        return HttpResponseBadRequest("Invalid selected")

    Term, *_ = _edw_models()
    base_qs = Term.objects.all() if open_selected == "1" else Term.objects.filter(active=True)
    cols = (
        "id", "parent_id", "name", "slug", "path",
        "tree_id", "lft", "rght", "level", "semantic_rule", "specification_mode",
        "active", "attributes",
    )
    annotated_qs = base_qs.annotate(has_children=Exists(base_qs.filter(parent_id=OuterRef("pk"))))

    def serialize(row, *, children=None, expanded=False):
        rule = row["semantic_rule"]
        mode = row.get("specification_mode", Term.STANDARD_SPECIFICATION)
        code, rule_label = RULE_NAMES.get(rule, ("OR", "ИЛИ"))
        icon_url = static(f"edw/img/admin/semantic_rules/{rule}.png") if rule in RULE_NAMES else ""
        overlay_url = (
            static(f"edw/img/admin/specification_modes/{mode}.png")
            if mode in (Term.EXPANDED_SPECIFICATION, Term.REDUCED_SPECIFICATION)
            else ""
        )
        payload = {
            "id": row["id"],
            "parent_id": row["parent_id"],
            "name": row["name"],
            "path": row["path"],
            "rule_code": code,
            "rule_label": rule_label,
            "icon": icon_url,
            "overlay": overlay_url,
            "active": bool(row["active"]),
            "attributes": int(row["attributes"] or 0),
            "has_children": bool(row["has_children"]),
            "expanded": bool(expanded),
        }
        if children is not None:
            payload["children"] = children
        return payload

    if q:
        flt = Q(name__icontains=q) | Q(path__icontains=q) | Q(slug__icontains=q)
        if q.isascii() and q.isdigit() and len(q) <= 10 and 1 <= int(q) <= 2**31 - 1:
            flt |= Q(pk=int(q))
        rows = list(
            annotated_qs.filter(flt).order_by("level", "tree_id", "lft", "id").values(*cols, "has_children")[:50]
        )
        return JsonResponse({"status": "ok", "mode": "search", "results": [serialize(r) for r in rows]})

    if node_id is not None:
        child_qs = annotated_qs.filter(parent_id=node_id).order_by("tree_id", "lft", "id")
        rows = list(child_qs.values(*cols, "has_children")[:150])
        has_more = len(rows) == 150 and child_qs.values("id")[150:151].exists()
        return JsonResponse({"status": "ok", "children": [serialize(r) for r in rows], "has_more": has_more})

    top_rows = list(
        annotated_qs.filter(parent_id__isnull=True).order_by("tree_id", "lft", "id").values(*cols, "has_children")[:100]
    )
    date_order = {"added-weekday": 0, "added-year": 1, "added-month": 2, "added-day": 3}

    def _root_sort_key(row):
        slug = row.get("slug") or ""
        if slug == "entity":
            return (0, 0, row["tree_id"], row["id"])
        if slug in date_order:
            return (2, date_order[slug], row["tree_id"], row["id"])
        return (1, 0, row["tree_id"], row["id"])

    top_rows.sort(key=_root_sort_key)

    expand_ids: set[int] = set()
    if selected_ids:
        abs_selected = {abs(x) for x in selected_ids if x != 0}
        sel_coords = list(base_qs.filter(pk__in=abs_selected).values("id", "tree_id", "lft", "rght"))
        if sel_coords:
            anc_q = Q()
            for s in sel_coords:
                if open_selected == "1":
                    anc_q |= Q(tree_id=s["tree_id"], lft__lte=s["lft"], rght__gte=s["rght"])
                else:
                    anc_q |= Q(tree_id=s["tree_id"], lft__lt=s["lft"], rght__gt=s["rght"])
            if anc_q:
                expand_ids = set(base_qs.filter(anc_q).values_list("id", flat=True))

    preloaded_children: dict[int, list[dict]] = {}
    if expand_ids:
        child_rows = list(
            annotated_qs.filter(parent_id__in=expand_ids)
            .order_by("tree_id", "lft", "id")
            .values(*cols, "has_children")[:500]
        )
        for r in child_rows:
            preloaded_children.setdefault(r["parent_id"], []).append(r)

    def build_node(row) -> dict:
        pk = row["id"]
        if pk in expand_ids and pk in preloaded_children:
            kids = [build_node(c) for c in preloaded_children[pk]]
            return serialize(row, children=kids, expanded=True)
        return serialize(row, expanded=False)

    return JsonResponse({"status": "ok", "mode": "tree", "nodes": [build_node(r) for r in top_rows]})


def entity_relation_lookup_view(request):
    """JSON autocomplete endpoint for EntityRelationListFilter & DataMart relations."""
    _Term, _DataMart, Entity, *_ = _edw_models()
    q = (request.GET.get("q") or "").strip()
    raw_id = (request.GET.get("id") or "").strip()
    if len(q) > 100:
        return HttpResponseBadRequest("Query too long")

    if raw_id:
        try:
            pk = parse_positive_int(raw_id)
        except ValueError:
            return HttpResponseBadRequest("Invalid id")
        ent = Entity.objects.filter(pk=pk).first()
        return JsonResponse({"status": "ok", "item": _describe_entity(ent) if ent else None})

    qs = Entity.objects.all().order_by("-id")
    if not q:
        items = [_describe_entity(e) for e in qs[:25]]
        return JsonResponse({"status": "ok", "results": items})

    q_fold = q.casefold()
    results = []
    if q.isascii() and q.isdigit():
        exact = Entity.objects.filter(pk=int(q)).first()
        if exact is not None:
            results.append(_describe_entity(exact))

    for ent in qs[:300]:
        if any(r["id"] == ent.pk for r in results):
            continue
        desc = _describe_entity(ent)
        if q_fold in desc["label"].casefold() or q_fold in desc["type_label"].casefold():
            results.append(desc)
            if len(results) >= 30:
                break
    return JsonResponse({"status": "ok", "results": results})


def query_entity_backward_relations(
    ent_pk: int,
    *,
    page: int = 1,
    page_size: int = 15,
    term_id: int | None = None,
    q: str = "",
) -> dict:
    """Server-side paginated query for incoming backward ``EntityRelation`` edges."""
    from django.core.paginator import Paginator

    _Term, _DataMart, Entity, EntityRelation, *_ = _edw_models()
    app_label = Entity._meta.app_label
    page_size = max(5, min(int(page_size or 15), 100))

    all_qs = EntityRelation.objects.filter(to_entity_id=ent_pk)
    total_all = all_qs.count()
    if total_all == 0:
        return {
            "total_all": 0,
            "filtered_total": 0,
            "page": 1,
            "num_pages": 1,
            "page_size": page_size,
            "start_index": 0,
            "end_index": 0,
            "term_facets": [],
            "rows": [],
        }

    term_facets = [
        {"id": r["term_id"], "name": r["term__name"], "count": r["cnt"]}
        for r in all_qs.values("term_id", "term__name")
        .annotate(cnt=Count("id"))
        .order_by("-cnt", "term__name")
    ]

    qs = all_qs.select_related("term").order_by("term_id", "-from_entity_id")
    if term_id is not None:
        qs = qs.filter(term_id=term_id)

    q_clean = (q or "").strip()[:100]
    if q_clean:
        q_filter = Q(term__name__icontains=q_clean)
        num_str = q_clean.lstrip("#")
        if num_str.isascii() and num_str.isdigit() and len(num_str) <= 10 and 1 <= int(num_str) <= 2**31 - 1:
            q_filter |= Q(from_entity_id=int(num_str))

        child_models = [
            m
            for m in Entity.get_all_subclasses()
            if not m._meta.proxy and not m._meta.abstract
        ]
        matched_pks: set[int] = set()
        for child_cls in child_models:
            field_names = {
                f.name
                for f in child_cls._meta.get_fields()
                if getattr(f, "concrete", False) and not getattr(f, "is_relation", False)
            }
            c_q = Q()
            for cand in _POLYMORPHIC_SEARCH_CANDIDATE_FIELDS:
                if cand in field_names:
                    c_q |= Q(**{f"{cand}__icontains": q_clean})
            if c_q:
                matched_pks.update(child_cls.objects.filter(c_q).values_list("pk", flat=True)[:500])
        if matched_pks:
            q_filter |= Q(from_entity_id__in=matched_pks)
        qs = qs.filter(q_filter)

    paginator = Paginator(qs, page_size)
    page_obj = paginator.get_page(page)
    slice_rows = list(page_obj.object_list)

    from_ids = {b.from_entity_id for b in slice_rows}
    ent_meta_map: dict[int, dict] = {}
    if from_ids:
        for e_obj in Entity.objects.filter(pk__in=from_ids):
            desc = _describe_entity(e_obj)
            try:
                a_url = reverse(f"admin:{app_label}_{desc['type']}_change", args=[e_obj.pk])
            except NoReverseMatch:
                a_url = reverse(f"admin:{app_label}_entity_change", args=[e_obj.pk])
            ent_meta_map[e_obj.pk] = {**desc, "admin_url": a_url}

    rows_ui = []
    for b in slice_rows:
        meta = ent_meta_map.get(
            b.from_entity_id,
            {
                "id": b.from_entity_id,
                "type_label": "Объект",
                "label": f"Объект № {b.from_entity_id}",
                "admin_url": reverse(f"admin:{app_label}_entity_change", args=[b.from_entity_id]),
            },
        )
        rows_ui.append(
            {
                "term_id": b.term_id,
                "term_name": b.term.name,
                "entity_id": b.from_entity_id,
                "type_label": meta["type_label"],
                "label": meta["label"],
                "admin_url": meta["admin_url"],
            }
        )

    return {
        "total_all": total_all,
        "filtered_total": paginator.count,
        "page": page_obj.number,
        "num_pages": paginator.num_pages,
        "page_size": page_size,
        "start_index": page_obj.start_index() if paginator.count else 0,
        "end_index": page_obj.end_index() if paginator.count else 0,
        "term_facets": term_facets,
        "rows": rows_ui,
    }


def entity_backward_relations_view(request):
    """AJAX JSON endpoint returning paginated incoming backward relations for an Entity card."""
    raw_eid = (request.GET.get("entity_id") or "").strip()
    raw_page = (request.GET.get("page") or "1").strip()
    raw_size = (request.GET.get("page_size") or "15").strip()
    raw_tid = (request.GET.get("term_id") or "").strip()
    q = (request.GET.get("q") or "").strip()
    if len(q) > 100:
        return HttpResponseBadRequest("Query too long")
    try:
        ent_pk = parse_positive_int(raw_eid)
        page = parse_positive_int(raw_page) or 1
        page_size = parse_positive_int(raw_size) or 15
        term_id = parse_positive_int(raw_tid) if raw_tid else None
    except ValueError:
        return HttpResponseBadRequest("Invalid parameters")
    if ent_pk is None:
        return HttpResponseBadRequest("Missing entity_id")

    data = query_entity_backward_relations(
        ent_pk,
        page=page,
        page_size=page_size,
        term_id=term_id,
        q=q,
    )
    return JsonResponse({"status": "ok", **data})


# =============================================================================
# 5. Base Modern ModelAdmin Classes for Term, DataMart, and Polymorphic Entity
# =============================================================================

def edw_entity_inlines() -> list[type[admin.TabularInline]]:
    """Standard EDW Entity attachment inlines (Images & Files via Filer).

    Note: Characteristics/Marks, Relations (outgoing + incoming), and Related DataMarts
    are rendered via GoGen MDM's interactive ``EdwEntityAttributesWidget`` on the form itself.
    """
    inlines: list[type[admin.TabularInline]] = []
    try:
        from edw.models.related.entity_image import EntityImageModel

        EntityImageModel()
    except (ImproperlyConfigured, ImportError, RuntimeError):
        pass
    else:
        class EntityImageInline(admin.TabularInline):
            model = EntityImageModel
            fk_name = "entity"
            extra = 0
            classes = ("collapse",)

        inlines.append(EntityImageInline)

    try:
        from edw.models.related.entity_file import EntityFileModel

        EntityFileModel()
    except (ImproperlyConfigured, ImportError, RuntimeError):
        pass
    else:
        class EntityFileInline(admin.TabularInline):
            model = EntityFileModel
            fk_name = "entity"
            extra = 0
            classes = ("collapse",)

        inlines.append(EntityFileInline)

    return inlines


from .bulk_actions import EntityBulkActionsMixin  # noqa: E402
from .tree_admin import ModernDataMartAdmin, ModernTermAdmin  # noqa: E402

_POLYMORPHIC_SEARCH_CANDIDATE_FIELDS = (
    "title",
    "subtitle",
    "name",
    "full_name",
    "display_name",
    "menu_title",
    "slug",
    "path",
    "key",
    "case_id",
    "code",
    "label",
)


from edw.ai.admin import S1BulkAutoTagMixin


class ModernEntityParentAdmin(S1BulkAutoTagMixin, EntityBulkActionsMixin, PolymorphicParentModelAdmin):
    """Modern EntityAdmin mounting terms-tree/ & relation-lookup/ endpoints, GoGen sidebar filters,
    polymorphic child search, System-One (`Laya S1`) bulk autotagging, and all 7 GoGen MDM bulk operations.
    """

    show_facets = admin.ShowFacets.NEVER
    list_display = ("id", "get_entity_name", "get_entity_type", "active", "created_at", "updated_at")
    list_display_links = ("id", "get_entity_name")
    list_filter = (
        EntityTermsTreeFilter,
        PolymorphicChildModelFilter,
        EntityActiveListFilter,
        EntityRelationListFilter,
    )
    search_fields = ("=id",)
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_ai_autotag_entities")
    list_per_page = 100

    def get_actions(self, request, action_location=_DEFAULT_ACTION_LOCATION):
        if _AdminActionLocation is not None:
            actions = super().get_actions(request, action_location=action_location)
        else:
            actions = super().get_actions(request)
        if not edw_settings.get_ai_setting("enabled", False):
            actions.pop("bulk_ai_autotag_entities", None)
        return actions

    @property
    def media(self):
        return super().media + forms.Media(
            css={
                "all": (
                    _static_v("edw/admin/modern/entity_filter.css"),
                    _static_v("edw/admin/modern/edw_select2.css"),
                )
            },
            js=(
                _static_v("edw/admin/modern/entity_filter.js"),
                _static_v("edw/admin/modern/edw_select2.js"),
            ),
        )

    def get_urls(self):
        wrap = self.admin_site.admin_view
        app_label = self.opts.app_label
        custom = [
            path("terms-tree/", wrap(require_GET(terms_tree_json_view)), name=f"{app_label}_entity_terms_tree"),
            path(
                "relation-lookup/",
                wrap(require_GET(entity_relation_lookup_view)),
                name=f"{app_label}_entity_relation_lookup",
            ),
            path(
                "backward-relations/",
                wrap(require_GET(entity_backward_relations_view)),
                name=f"{app_label}_entity_backward_relations",
            ),
        ]
        return custom + super().get_urls()

    def get_search_results(self, request, queryset, search_term):
        qs, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        term = (search_term or "").strip()
        if not term:
            return qs, may_have_duplicates

        extra_q = Q()
        num_str = term.lstrip("#")
        if num_str.isascii() and num_str.isdigit() and len(num_str) <= 10 and 1 <= int(num_str) <= 2**31 - 1:
            extra_q |= Q(pk=int(num_str))

        fold = term.casefold()
        child_models = [
            m
            for m in self.model.get_all_subclasses()
            if not m._meta.proxy and not m._meta.abstract
        ]
        matched_model_names: list[str] = []
        matched_child_pks: set[int] = set()
        for child_cls in child_models:
            v_name = str(child_cls._meta.verbose_name).casefold()
            v_plural = str(child_cls._meta.verbose_name_plural).casefold()
            m_name = child_cls._meta.model_name
            if fold in v_name or fold in v_plural or fold in m_name:
                matched_model_names.append(m_name)

            field_names = {
                f.name
                for f in child_cls._meta.get_fields()
                if getattr(f, "concrete", False) and not getattr(f, "is_relation", False)
            }
            c_q = Q()
            for cand in _POLYMORPHIC_SEARCH_CANDIDATE_FIELDS:
                if cand in field_names:
                    c_q |= Q(**{f"{cand}__icontains": term})
            if c_q:
                matched_child_pks.update(child_cls.objects.filter(c_q).values_list("pk", flat=True)[:500])

        if matched_model_names:
            extra_q |= Q(polymorphic_ctype__model__in=matched_model_names)
        if matched_child_pks:
            extra_q |= Q(pk__in=matched_child_pks)
        if extra_q:
            qs = queryset.filter(Q(pk__in=qs.values("pk")) | extra_q)
        return qs, may_have_duplicates

    @admin.display(description="Наименование")
    def get_entity_name(self, obj):
        real = obj.get_real_instance()
        return getattr(real, "entity_name", str(real))

    @admin.display(description="Тип объекта")
    def get_entity_type(self, obj):
        real = obj.get_real_instance()
        return real._meta.verbose_name


class ModernEntityChildAdmin(S1BulkAutoTagMixin, EntityBulkActionsMixin, PolymorphicChildModelAdmin):
    """Base PolymorphicChildModelAdmin equipping every Entity child with GoGen's Working Term Tree,
    interactive Marks/Relations/DataMarts card widgets, semantic sidebar filters, S1 autotagging, and 7 EDW bulk actions.
    """

    show_in_index = True
    show_facets = admin.ShowFacets.NEVER
    allow_xor_working_terms: bool = False
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_ai_autotag_entities")

    def get_actions(self, request, action_location=_DEFAULT_ACTION_LOCATION):
        if _AdminActionLocation is not None:
            actions = super().get_actions(request, action_location=action_location)
        else:
            actions = super().get_actions(request)
        if not edw_settings.get_ai_setting("enabled", False):
            actions.pop("bulk_ai_autotag_entities", None)
        return actions

    @property
    def media(self):
        return super().media + forms.Media(
            css={
                "all": (
                    _static_v("edw/admin/modern/entity_filter.css"),
                    _static_v("edw/admin/modern/edw_select2.css"),
                )
            },
            js=(
                _static_v("edw/admin/modern/entity_filter.js"),
                _static_v("edw/admin/modern/edw_select2.js"),
            ),
        )

    def get_fieldsets(self, request, obj=None):
        fieldsets = list(super().get_fieldsets(request, obj=obj))
        flat_fields = {
            fname
            for _title, opts in fieldsets
            for fname in (opts.get("fields") or ())
            for fname in (fname if isinstance(fname, (list, tuple)) else (fname,))
        }
        if "edw_attributes" not in flat_fields:
            fieldsets.append(
                (
                    "EDW — Характеристики, отношения и связанные витрины",
                    {"fields": ("edw_attributes",), "classes": ("collapse",)},
                )
            )
        return tuple(fieldsets)

    def get_form(self, request, obj=None, change=False, **kwargs):
        base_form = kwargs.get("form") or self.form
        if not issubclass(base_form, EntityWorkingTermsFormMixin):
            meta_cls = getattr(base_form, "Meta", None)
            base_exclude = tuple(getattr(meta_cls, "exclude", None) or ())
            new_exclude = tuple(dict.fromkeys([*base_exclude, "terms"]))

            class _CombinedMeta(meta_cls if meta_cls is not None else object):
                model = self.model
                exclude = new_exclude

            kwargs["form"] = type(
                f"{self.model.__name__}WorkingTermsAdminForm",
                (EntityWorkingTermsFormMixin, base_form),
                {
                    "Meta": _CombinedMeta,
                    "allow_xor_working_terms": bool(self.allow_xor_working_terms),
                },
            )
        return super().get_form(request, obj=obj, change=change, **kwargs)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if "working_terms" in form.cleaned_data:
            save_entity_working_terms(form.instance, form.cleaned_data["working_terms"])
        if "edw_attributes" in form.cleaned_data:
            save_entity_edw_attributes(form.instance, form.cleaned_data["edw_attributes"])


# =============================================================================
# 6. Admin Index / Sidebar Section Grouping: "Хранилище данных (EDW)" at top
# =============================================================================

EDW_WAREHOUSE_OBJECT_NAMES = ("Term", "DataMart", "Entity")
EDW_WAREHOUSE_ORDER = {"Term": 1, "DataMart": 2, "Entity": 3}


def configure_edw_admin_grouping(admin_site: admin.AdminSite | None = None, *, app_label: str | None = None) -> None:
    """Split EDW core models (Term, DataMart, Entity) into a top-level 'Хранилище данных (EDW)' section."""
    site = admin_site or admin.site
    if getattr(site, "_edw_grouping_configured", False):
        return

    if app_label is None:
        _Term, _DataMart, Entity, *_ = _edw_models()
        app_label = Entity._meta.app_label

    orig_get_app_list = site.get_app_list

    def get_app_list(request, app_label_arg=None):
        apps_list = orig_get_app_list(request, app_label_arg)
        if app_label_arg is not None:
            return apps_list

        edw_models = []
        rewritten = []
        for app_dict in apps_list:
            if app_dict.get("app_label") == app_label:
                rem = []
                for m in app_dict.get("models", ()):
                    if m.get("object_name") in EDW_WAREHOUSE_OBJECT_NAMES:
                        edw_models.append(m)
                    else:
                        rem.append(m)
                if rem:
                    new_app = dict(app_dict)
                    new_app["models"] = rem
                    rewritten.append(new_app)
            else:
                rewritten.append(app_dict)

        if edw_models:
            edw_models.sort(key=lambda m: EDW_WAREHOUSE_ORDER.get(m.get("object_name", ""), 99))
            edw_section = {
                "name": "Хранилище данных (EDW)",
                "app_label": "edw",
                "app_url": edw_models[0].get("admin_url", "/admin/"),
                "has_module_perms": True,
                "models": edw_models,
            }
            return [edw_section, *rewritten]
        return rewritten

    site.get_app_list = get_app_list
    site._edw_grouping_configured = True
