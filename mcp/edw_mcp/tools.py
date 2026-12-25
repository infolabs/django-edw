"""Core domain-agnostic django-edw MCP tools (`edw_*`) and UI resource registration."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .client import EdwClient, slugify_identifier
from .protocol import (
    ANALYTICS_RESOURCE_URI,
    INLINE_UI_META,
    MCP_APP_MIME_TYPE,
    McpServer,
    ResourceSpec,
    ToolResult,
    ToolSpec,
    WORKSPACE_PANE_UI_META,
    clamp_model_text,
)
from .telemetry import compute_graft_telemetry, format_telemetry_footer


def _read_analytics_html() -> str:
    override = os.environ.get("EDW_MCP_APP_HTML")
    if override and Path(override).is_file():
        return Path(override).read_text(encoding="utf-8")
    bundled = Path(__file__).resolve().parent / "ui" / "analytics.html"
    return bundled.read_text(encoding="utf-8")


def _summarize_entity_obj(obj: dict[str, Any]) -> str:
    title = obj.get("entity_name") or obj.get("name") or obj.get("case_id") or f"#{obj.get('id')}"
    bits = [f"- **{title}** (`id={obj.get('id')}`)"]
    raw_extra = obj.get("extra")
    extra: dict[str, Any] = raw_extra if isinstance(raw_extra, dict) else {}
    g_size = int(extra.get("group_size") or 0)
    if g_size > 1:
        g_btn = extra.get("group_button_label") or f"Похожие ({g_size})"
        bits.append(f"группа=**{g_btn}** (`alike={obj.get('id')}`)")
        roles_raw = extra.get("group_member_roles")
        if isinstance(roles_raw, list) and roles_raw:
            bits.append(f"состав=`{', '.join(str(r) for r in roles_raw)}`")
        pending_cnt = int(extra.get("group_pending_count") or 0)
        if pending_cnt > 0:
            bits.append(f"ожид_проверки=`{pending_cnt}`")
    for key in ("patient_ref", "case_id", "gender", "sex", "birth_year", "status", "review_status", "concept_code", "code"):
        obj_val = obj.get(key)
        val = obj_val if obj_val not in (None, "") else extra.get(key)
        if val not in (None, ""):
            bits.append(f"{key}=`{val}`")
    short_chars = obj.get("short_characteristics") or []
    if isinstance(short_chars, list):
        for ch in short_chars[:5]:
            if isinstance(ch, dict) and ch.get("name"):
                val_txt = ch.get("value") or ", ".join(str(v) for v in (ch.get("values") or []) if v)
                if val_txt:
                    bits.append(f"{ch['name']}: {val_txt}")
    return " · ".join(bits)


def register_core_edw_tools(server: McpServer, client: EdwClient) -> None:
    """Register the UI resource and all 6 reusable `edw_*` tools on `server`."""

    server.register_resource(
        ResourceSpec(
            uri=ANALYTICS_RESOURCE_URI,
            name="EDW Analytics App",
            description="Interactive chart, heatmap, pivot table, and cohort comparison widget for EDW MCP",
            mime_type=MCP_APP_MIME_TYPE,
            reader=_read_analytics_html,
            meta={"ui": {"prefersBorder": True}},
        )
    )

    # 1. edw_list_datamarts
    def handle_list_datamarts(args: dict[str, Any]) -> ToolResult:
        search = args.get("search")
        marts, raw_bytes = client.list_datamarts(search=search)
        lines = [f"Доступные витрины данных EDW ({len(marts)}):"]
        for m in marts:
            inactive_badge = " *(неактивна)*" if m.get("active") is False else ""
            lines.append(
                f"- `{m.get('slug')}` (`id={m.get('id')}`, path=`{m.get('path')}`) — **{m.get('name')}**{inactive_badge}"
            )
        body = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=body,
            equivalent_rest_calls=max(2, len(marts)),
            explicit_baseline_bytes=max(raw_bytes, len(marts) * 2800),
        )
        footer = format_telemetry_footer(metrics)
        return ToolResult(
            text=clamp_model_text(body, footer=footer),
            structured_content={"datamarts": marts, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_list_datamarts",
            title="Список витрин данных EDW",
            description=(
                "Возвращает список доступных текущему агенту витрин данных (DataMarts) с их `slug`, `path` и названием. "
                "Всегда начинайте исследование незнакомого стенда с этого вызова; в последующих вызовах ссылайтесь на витрины по `slug`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "search": {"type": "string", "description": "Необязательный фильтр по названию или slug витрины."},
                },
            },
            handler=handle_list_datamarts,
        )
    )

    # 2. edw_datamart_map
    def handle_datamart_map(args: dict[str, Any]) -> ToolResult:
        dm_ref = args.get("data_mart")
        if not dm_ref:
            raise ValueError("Параметр 'data_mart' (slug витрины) обязателен.")
        parent = args.get("parent")
        max_depth = int(args.get("max_depth") or 2)
        branch_limit = int(args.get("branch_limit") or 25)
        scope = str(args.get("scope") or "authorized")
        terms_csv, rel_targets_csv, resolved_filter = client.resolve_filter_clauses(
            args.get("terms"),
            args.get("exclude_terms"),
            args.get("rel_targets"),
        )
        subj_csv = client.normalize_subj_csv(args.get("subj"))
        payload = client.facet_counts(
            dm_ref,
            parent=parent,
            max_depth=max_depth,
            branch_limit=branch_limit,
            scope=scope,
            terms_csv=terms_csv,
            subj_csv=subj_csv,
            rel_targets_csv=rel_targets_csv,
            date_from=str(args.get("date_from") or "").strip() or None,
            date_to=str(args.get("date_to") or "").strip() or None,
            search=args.get("search"),
            group_by=args.get("group_by"),
            alike=int(args["alike"]) if args.get("alike") not in (None, "") else None,
        )
        dm_info = payload.get("data_mart") or {}
        grp_mode = payload.get("group_by_mode")
        before_grp = payload.get("total_entities_before_group")
        grp_suffix = (
            f" · группировка `{grp_mode}` (всего до схлопывания: **{before_grp}**)"
            if grp_mode and grp_mode != "none" and before_grp is not None
            else ""
        )
        lines = [
            f"Карта фасетов витрины `{dm_info.get('slug')}` (**{dm_info.get('name')}**, модель `{dm_info.get('entity_model', 'entity')}`):",
            f"Всего уникальных объектов в выборке: **{payload.get('total_distinct_entities', 0)}** (режим `{payload.get('execution_mode')}`){grp_suffix}",
        ]
        if resolved_filter:
            lines.append(
                "Активный фильтр: "
                + ", ".join(
                    f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                    for t in resolved_filter
                )
            )
        if subj_csv:
            lines.append(f"Фильтр субъектов связей (`subj`): `{subj_csv}`")

        def render_tree(nodes: list[dict[str, Any]], indent: int = 0) -> None:
            prefix = "  " * indent
            for n in nodes:
                cnt = n.get("entity_count")
                cnt_str = f" [{cnt}]" if cnt is not None else ""
                rule = n.get("semantic_rule", "OR")
                exact = " · relation_target" if n.get("is_relation_target") else (
                    " · relation_axis" if n.get("is_relation_axis") else (" · exact_match" if n.get("exact_match") else "")
                )
                trunc = n.get("truncated_children_count") or 0
                trunc_str = f" (+ещё {trunc} ветвей)" if trunc else ""
                lines.append(
                    f"{prefix}- `{n.get('path')}` — {n.get('name')}{cnt_str} ({rule}{exact}){trunc_str}"
                )
                if n.get("children"):
                    render_tree(n["children"], indent + 1)

        render_tree(payload.get("facets") or [])
        body = "\n".join(lines)
        srv_tel = payload.get("telemetry") or {}
        metrics = compute_graft_telemetry(
            output_text=body,
            entities_aggregated=int(srv_tel.get("entities_aggregated") or payload.get("total_distinct_entities") or 0),
            equivalent_rest_calls=int(srv_tel.get("equivalent_rest_calls") or 6),
            input_concepts_count=len(resolved_filter) + (1 if parent else 0),
            expanded_terms_count=int(srv_tel.get("expanded_terms_count") or 0),
            term_discovery_bytes=150_600,
        )
        footer = format_telemetry_footer(metrics)
        payload["telemetry"] = metrics
        return ToolResult(text=clamp_model_text(body, footer=footer), structured_content=payload)

    server.register_tool(
        ToolSpec(
            name="edw_datamart_map",
            title="Семантическая карта фасетов витрины",
            description=(
                "Возвращает дерево доступных семантических осей и фасетов витрины с количеством объектов (`entity_count`), "
                "семантическим правилом (`OR` — пересекающиеся корзины, `XOR` — взаимоисключающие, `AND`) и путями `path` "
                "для последующей фильтрации или построения срезов `edw_pivot`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Slug или id витрины данных."},
                    "parent": {"type": "string", "description": "Необязательный путь (`path` или `slug`) ветки или связи EntityRelation для детального раскрытия (например `stand-themes`, `hpo`, `responsible-doctor`, `diagnosed-disease`)."},
                    "max_depth": {"type": "integer", "description": "Глубина раскрытия дерева (1..4, по умолчанию 2)."},
                    "branch_limit": {"type": "integer", "description": "Максимум дочерних узлов на уровень (по умолчанию 25)."},
                    "scope": {"type": "string", "enum": ["authorized", "datamart"], "description": "'authorized' показывает все разрешённые классификаторы стенда (включая оси вне DataMart.terms)."},
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный предфильтр выборки (`path` или `slug` терминов, либо виртуальный путь связи `<relation_slug>/<entity_id>`, например `responsible-doctor/25870`; для отрицания NOT префикс `!` или `-`).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный список исключаемых терминов или пар связей (оператор NOT).",
                    },
                    "subj": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Необязательный фильтр по ID связанных объектов EntityRelation (например ID ответственного врача `[25870]` или ID заболевания `[6627]`).",
                    },
                    "rel_targets": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный фильтр по точным парам связей `<relation_slug>:<entity_id>` (например `['responsible-doctor:25870', 'diagnosed-disease:6627']`; разные связи пересекаются по AND, префикс `!` исключает по NOT).",
                    },
                    "date_from": {"type": "string", "description": "Необязательная нижняя граница даты `YYYY-MM-DD`."},
                    "date_to": {"type": "string", "description": "Необязательная верхняя граница даты `YYYY-MM-DD`."},
                    "search": {"type": "string", "description": "Необязательный текстовый фильтр по разрешённым кодам сущностей."},
                    "group_by": {"type": "string", "description": "Необязательный режим группировки объектов витрины (например `patient`, `case`, `family`)."},
                    "alike": {"type": "integer", "description": "Необязательный `id` эталонного объекта для расчёта карты фасетов внутри одной раскрытой группы."},
                },
                "required": ["data_mart"],
            },
            handler=handle_datamart_map,
        )
    )

    # 3. edw_search_terms
    def handle_search_terms(args: dict[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("Параметр 'query' обязателен.")
        parent_prefix = str(args.get("parent") or "").strip().strip("/")
        limit = min(100, max(1, int(args.get("limit") or 25)))
        data, _ = client.get_json("/edw/api/terms/", {"search": query, "limit": limit * 2})
        items = data.get("results", data) if isinstance(data, dict) else data
        items = list(items or [])
        if parent_prefix:
            items = [
                t for t in items
                if str(t.get("path") or "") == parent_prefix
                or str(t.get("path") or "").startswith(f"{parent_prefix}/")
            ]
        items = items[:limit]
        lines = [f"Найдено терминов EDW по запросу «{query}»: **{len(items)}**"]
        for t in items:
            rule = {10: "OR", 20: "XOR", 30: "AND"}.get(t.get("semantic_rule"), str(t.get("semantic_rule") or "OR"))
            lines.append(f"- `{t.get('path')}` (slug=`{t.get('slug')}`, id=`{t.get('id')}`, {rule}) — **{t.get('name')}**")
        body = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=body,
            equivalent_rest_calls=4,
            input_concepts_count=1,
            expanded_terms_count=len(items),
            explicit_baseline_bytes=150_600,
        )
        footer = format_telemetry_footer(metrics)
        return ToolResult(
            text=clamp_model_text(body, footer=footer),
            structured_content={"query": query, "terms": items, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_search_terms",
            title="Полнотекстовый и нечёткий поиск терминов в классификаторах EDW",
            description=(
                "Выполняет полнотекстовый (RU/EN морфология, любой порядок слов, унификация ё/е) и нечёткий "
                "(устойчивый к опечаткам 3-граммный) поиск терминов семантического дерева EDW по названию, коду или slug "
                "и возвращает ранжированные `path` для `edw_query_entities` и `edw_pivot`. Никогда не угадывайте числовые `id`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковая строка (название термина, код или slug)."},
                    "parent": {"type": "string", "description": "Необязательный префикс ветки `path` (например `hpo`, `orphan-diseases`, `stand-themes/kinship-role`)."},
                    "limit": {"type": "integer", "description": "Максимум результатов (1..100, по умолчанию 25)."},
                },
                "required": ["query"],
            },
            handler=handle_search_terms,
        )
    )

    # 4. edw_query_entities
    def handle_query_entities(args: dict[str, Any]) -> ToolResult:
        dm_ref = args.get("data_mart")
        if not dm_ref:
            raise ValueError("Параметр 'data_mart' (slug витрины) обязателен.")
        dm = client.resolve_datamart(dm_ref)
        terms_csv, rel_targets_csv, resolved_terms = client.resolve_filter_clauses(
            args.get("terms"),
            args.get("exclude_terms"),
            args.get("rel_targets"),
        )
        subj_csv = client.normalize_subj_csv(args.get("subj"))
        limit = min(50, max(1, int(args.get("limit") or 15)))
        offset = max(0, int(args.get("offset") or 0))
        req_group_by = str(args.get("group_by") or "").strip() or None
        req_alike = int(args["alike"]) if args.get("alike") not in (None, "") else None
        req_ordering = args.get("ordering")
        if req_group_by and req_group_by != "none" and not req_alike and not req_ordering:
            req_ordering = "-group_size,-created_at"
        data, raw_bytes = client.get_json(
            f"/edw/api/data-marts/{dm['id']}/entities/",
            {
                "terms": terms_csv,
                "subj": subj_csv,
                "rel_targets": rel_targets_csv,
                "date_from": str(args.get("date_from") or "").strip() or None,
                "date_to": str(args.get("date_to") or "").strip() or None,
                "search": args.get("search"),
                "ordering": req_ordering,
                "group_by": req_group_by,
                "alike": req_alike,
                "limit": limit,
                "offset": offset,
                "facets": "false",
            },
        )
        total = int(data.get("count") or 0)
        res_block = data.get("results")
        raw_objects = res_block.get("objects") if isinstance(res_block, dict) else res_block
        objects: list[Any] = raw_objects if isinstance(raw_objects, list) else []
        raw_meta = res_block.get("meta") if isinstance(res_block, dict) else None
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        agg = (meta or {}).get("aggregation") or {}
        active_gb_mode = (meta or {}).get("group_by_mode")
        gb_options = (meta or {}).get("group_by_options") or []
        total_entities_cnt = (meta or {}).get("total_entities_count")
        alike_meta = (meta or {}).get("alike")

        is_grouped = bool(active_gb_mode and active_gb_mode != "none" and not alike_meta and (meta or {}).get("group_by"))
        if alike_meta and isinstance(alike_meta, dict):
            g_lbl = alike_meta.get("group_chip_label") or alike_meta.get("group_name") or f"id={alike_meta.get('id')}"
            lines = [
                f"Раскрытие группы в витрине `{dm.get('slug')}` (**{g_lbl}**, режим `{active_gb_mode or req_group_by or 'group'}`): найдено **{total}** объектов (показаны {min(total, offset + 1)}..{min(total, offset + len(objects))})."
            ]
        elif is_grouped:
            tot_note = f" (всего объектов до схлопывания: **{total_entities_cnt}**)" if total_entities_cnt is not None else ""
            lines = [
                f"Сгруппированная выборка из витрины `{dm.get('slug')}` (**{dm.get('name')}**, режим `group_by={active_gb_mode}`): найдено **{total}** групп{tot_note} (показаны {min(total, offset + 1)}..{min(total, offset + len(objects))})."
            ]
        else:
            lines = [
                f"Выборка из витрины `{dm.get('slug')}` (**{dm.get('name')}**): найдено **{total}** объектов (показаны {min(total, offset + 1)}..{min(total, offset + len(objects))})."
            ]
            avail_modes = [f"`{o.get('key')}` ({o.get('label')})" for o in gb_options if isinstance(o, dict) and o.get("key") and o.get("key") != "none"]
            if avail_modes:
                lines.append("Доступные режимы группировки (`group_by`): " + ", ".join(avail_modes))
        if resolved_terms:
            applied = ", ".join(
                f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                for t in resolved_terms
            )
            lines.append(f"Семантический фильтр: {applied}")
        if subj_csv:
            lines.append(f"Фильтр субъектов связей (`subj`): `{subj_csv}`")
        search_txt = str(args.get("search") or "").strip()
        if search_txt:
            lines.append(f"Полнотекстовый фильтр: «{search_txt}»")
        if agg:
            agg_pairs = [f"{k}=`{v}`" for k, v in list(agg.items())[:10]]
            if agg_pairs:
                lines.append("Сводные показатели выборки: " + ", ".join(agg_pairs))
        for obj in (objects or [])[:limit]:
            if isinstance(obj, dict):
                lines.append(_summarize_entity_obj(obj))

        body = "\n".join(lines)
        pages_needed = max(1, (max(total, 1) + 24) // 25)
        metrics = compute_graft_telemetry(
            output_text=body,
            entities_aggregated=total,
            equivalent_rest_calls=pages_needed + len(resolved_terms) + 1,
            input_concepts_count=len(resolved_terms),
            expanded_terms_count=max(len(resolved_terms), 1) if resolved_terms else 0,
            raw_records_exposed=0,
            explicit_baseline_bytes=max(raw_bytes, total * 3000 + (41_000 if resolved_terms else 0)),
        )
        footer = format_telemetry_footer(metrics)
        return ToolResult(
            text=clamp_model_text(body, footer=footer),
            structured_content={
                "data_mart": {"id": dm["id"], "slug": dm.get("slug"), "name": dm.get("name")},
                "count": total,
                "total_entities_count": total_entities_cnt if total_entities_cnt is not None else total,
                "group_by_mode": active_gb_mode,
                "group_by_options": gb_options,
                "alike": alike_meta,
                "limit": limit,
                "offset": offset,
                "applied_terms": [{"id": t["id"], "path": t.get("path"), "name": t.get("name"), "negated": bool(t.get("_negated"))} for t in resolved_terms],
                "aggregation": agg,
                "telemetry": metrics,
            },
        )

    server.register_tool(
        ToolSpec(
            name="edw_query_entities",
            title="Семантическая выборка объектов из витрины EDW",
            description=(
                "Выполняет семантическую фильтрацию объектов витрины EDW без SQL по массиву терминов (`path` или `slug`), "
                "включая булево исключение NOT (`exclude_terms` или префикс `!`/`-` в `terms` — исключает ветку с потомками), "
                "возвращает общее число совпадений, сводные агрегаты выборки и компактный список карточек без ПДн."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Slug или id витрины данных."},
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Список включаемых `path`/`slug` терминов или виртуальных путей связей `<relation_slug>/<entity_id>` (например `['responsible-doctor/25870', 'orphan-diseases/neuro', '!orphan-diseases/sma']`).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Список исключаемых `path`/`slug` терминов или пар связей (оператор NOT).",
                    },
                    "subj": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Необязательный фильтр по ID связанных объектов EntityRelation (например ID ответственного врача `[25870]` или ID заболевания `[6627]`).",
                    },
                    "rel_targets": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный фильтр по точным парам связей `<relation_slug>:<entity_id>` (например `['responsible-doctor:25870']`; разные связи объединяются по AND).",
                    },
                    "date_from": {"type": "string", "description": "Нижняя граница даты записи `YYYY-MM-DD`."},
                    "date_to": {"type": "string", "description": "Верхняя граница даты записи `YYYY-MM-DD`."},
                    "search": {"type": "string", "description": "Полнотекстовый фильтр по обезличенным публичным полям, кодам, диагнозам и характеристикам объектов (RU/EN морфология, многословный AND, унификация ё/е)."},
                    "group_by": {"type": "string", "description": "Режим группировки похожих объектов: например `patient` (повторные приёмы одного пациента), `case` (версии случая) или `family` (участники одной семьи / семейного трио). По умолчанию сортирует группы по `-group_size,-created_at`."},
                    "alike": {"type": "integer", "description": "ID объекта-представителя группы для раскрытия всех объектов внутри этой группы (например, всех осмотров пациента или всех участников семейного трио; передаётся вместе с соответствующим `group_by`)."},
                    "ordering": {"type": "string", "description": "Поле сортировки (например `-created_at` или `-group_size,-created_at` при включённом `group_by`)."},
                    "limit": {"type": "integer", "description": "Размер страницы превью (1..50, по умолчанию 15)."},
                    "offset": {"type": "integer", "description": "Смещение пагинации (по умолчанию 0)."},
                },
                "required": ["data_mart"],
            },
            handler=handle_query_entities,
        )
    )

    # 5. edw_pivot (Inline MCP App chart + pivot matrix)
    def handle_pivot(args: dict[str, Any]) -> ToolResult:
        dm_ref = args.get("data_mart")
        rows_ref = args.get("rows")
        if not rows_ref:
            # Graceful default when invoked with {}
            return handle_workspace(args)
        cols_ref = args.get("cols")
        top_n = min(200, max(1, int(args.get("top_n") or 30)))
        include_empty = bool(args.get("include_empty", False))
        chart_type = str(args.get("chart_type") or "auto").strip().lower()
        terms_csv, rel_targets_csv, resolved_terms = client.resolve_filter_clauses(
            args.get("terms"),
            args.get("exclude_terms"),
            args.get("rel_targets"),
        )
        subj_csv = client.normalize_subj_csv(args.get("subj"))

        payload = client.pivot(
            data_mart=dm_ref,
            rows=rows_ref,
            cols=cols_ref,
            terms_csv=terms_csv,
            subj_csv=subj_csv,
            rel_targets_csv=rel_targets_csv,
            date_from=str(args.get("date_from") or "").strip() or None,
            date_to=str(args.get("date_to") or "").strip() or None,
            search=args.get("search"),
            group_by=str(args.get("group_by") or "").strip() or None,
            alike=int(args["alike"]) if args.get("alike") not in (None, "") else None,
            top_n=top_n,
            include_empty=include_empty,
        )

        dm_info = payload.get("data_mart") or {}
        r_axis = payload.get("rows_axis") or {}
        c_axis = payload.get("cols_axis")
        rows_list = payload.get("rows") or []
        cols_list = payload.get("cols") or []
        matrix = payload.get("matrix") or []
        row_totals = payload.get("row_totals") or []
        col_totals = payload.get("col_totals") or []
        total_distinct = int(payload.get("total_distinct_entities") or 0)
        b_sem = payload.get("bucket_semantics", "overlapping")
        unassigned = payload.get("unassigned_count") or {}

        auto_title = args.get("title") or (
            f"{r_axis.get('name', rows_ref)} × {c_axis.get('name')}"
            if c_axis
            else f"Распределение по оси «{r_axis.get('name', rows_ref)}»"
        )
        sem_note = (
            "взаимоисключающие корзины (XOR)"
            if b_sem == "exclusive"
            else "пересекающиеся корзины (OR: один объект может входить в несколько групп, сумма строк ≠ итогу)"
        )

        lines = [
            f"### {auto_title}",
            f"- Витрина: `{dm_info.get('slug', 'all')}` (**{dm_info.get('name', 'Все сущности')}**, модель `{dm_info.get('entity_model', 'entity')}`)",
            f"- Уникальных объектов в выборке: **{total_distinct}** · Семантика корзин: **{sem_note}**",
            f"- Без тега по оси строк: **{unassigned.get('rows', 0)}**"
            + (f" · по оси столбцов: **{unassigned.get('cols', 0)}**" if c_axis and unassigned.get("cols") is not None else ""),
        ]
        piv_gb_mode = payload.get("group_by_mode")
        piv_before_gb = payload.get("total_entities_before_group")
        if piv_gb_mode and piv_gb_mode != "none" and payload.get("group_by"):
            lines.append(
                f"- Режим группировки: `{piv_gb_mode}` (**{total_distinct}** уникальных групп из **{piv_before_gb if piv_before_gb is not None else total_distinct}** объектов)"
            )
        if resolved_terms:
            lines.append(
                "- Предфильтр: "
                + ", ".join(
                    f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                    for t in resolved_terms
                )
            )
        if subj_csv:
            lines.append(f"- Фильтр субъектов связей (`subj`): `{subj_csv}`")
        pivot_search_txt = str(args.get("search") or "").strip()
        if pivot_search_txt:
            lines.append(f"- Полнотекстовый фильтр: «{pivot_search_txt}»")

        if c_axis and cols_list:
            shown_cols = cols_list[:12]
            header = "| " + str(r_axis.get("name") or "Строка") + " | " + " | ".join(str(c.get("name")) for c in shown_cols) + " | Всего (уник.) |"
            sep = "|---|" + "|".join(["---:"] * len(shown_cols)) + "|---:|"
            lines.extend(["", header, sep])
            for idx, r in enumerate(rows_list[:20]):
                vals = matrix[idx][: len(shown_cols)] if idx < len(matrix) else [0] * len(shown_cols)
                lines.append(
                    f"| {r.get('name')} | " + " | ".join(str(v) for v in vals) + f" | **{row_totals[idx]}** |"
                )
            lines.append(
                "| **Итого по столбцу (уник.)** | "
                + " | ".join(f"**{c}**" for c in col_totals[: len(shown_cols)])
                + f" | **{total_distinct}** |"
            )
        else:
            lines.extend(["", f"| {r_axis.get('name') or 'Корзина'} | Path | Объектов |", "|---|---|---:|"])
            for idx, r in enumerate(rows_list[:25]):
                lines.append(f"| {r.get('name')} | `{r.get('path')}` | **{row_totals[idx]}** |")

        body = "\n".join(lines)
        srv_tel = payload.get("telemetry") or {}
        piv_gb_sub = (
            f" · Группировка: {piv_gb_mode} ({total_distinct} групп)"
            if piv_gb_mode and piv_gb_mode != "none" and payload.get("group_by")
            else ""
        )
        structured: dict[str, Any] = {
            "view_kind": "pivot",
            "title": auto_title,
            "subtitle": f"Витрина: {dm_info.get('name', dm_info.get('slug', 'EDW'))} · Уникальных объектов: {total_distinct}{piv_gb_sub} · {sem_note}",
            "chart_type": chart_type,
            **payload,
        }
        sc_bytes = len(json.dumps(structured, ensure_ascii=False).encode("utf-8"))
        metrics = compute_graft_telemetry(
            output_text=body,
            structured_bytes=sc_bytes,
            entities_aggregated=total_distinct,
            equivalent_rest_calls=int(srv_tel.get("equivalent_rest_calls") or 10) + len(resolved_terms),
            input_concepts_count=int(srv_tel.get("input_concepts_count") or 1) + len(resolved_terms),
            expanded_terms_count=int(srv_tel.get("expanded_terms_count") or 0),
        )
        structured["telemetry"] = metrics
        footer = format_telemetry_footer(metrics)
        return ToolResult(
            text=clamp_model_text(body, footer=footer),
            structured_content=structured,
            meta=INLINE_UI_META,
        )

    server.register_tool(
        ToolSpec(
            name="edw_pivot",
            title="Аналитический срез и график EDW (1D / 2D Pivot)",
            description=(
                "Строит одномерный или двумерный кросс-срез `COUNT(DISTINCT entity_id)` по любым классификаторам и осям связей EntityRelation в EDW "
                "(включая конкретные диагнозы `rows='diagnosed-disease'`, ответственных врачей `rows='responsible-doctor'`, группы заболеваний `orphan-diseases`, "
                "клинические разделы `stand-themes/clinical-sections`, годы/месяцы, степень родства × тип наследования) с фильтрацией по врачу/диагнозу (`subj` / `rel_targets` / `terms`) "
                "и автоматически рендерит график/тепловую карту/таблицу."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Slug или id витрины данных (рекомендуется всегда указывать)."},
                    "rows": {"type": "string", "description": "Путь `path` или `slug` родительской ветки или оси связи EntityRelation для строк (например `diagnosed-disease` — конкретные заболевания, `responsible-doctor` — врачи, `orphan-diseases` — группы заболеваний, `stand-themes/clinical-sections`, `added-year`)."},
                    "cols": {"type": "string", "description": "Необязательный путь `path` или `slug` ветки или оси связи EntityRelation для столбцов (например `responsible-doctor`, `added-year`, `entity/clinicalcase_wrapper/case-status`)."},
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный предфильтр выборки (`path`/`slug` терминов или путь связи `<relation_slug>/<entity_id>`, например `['responsible-doctor/25870']`; префикс `!` или `-` для NOT).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный список исключаемых терминов или пар связей (оператор NOT).",
                    },
                    "subj": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Необязательный фильтр по ID связанных объектов EntityRelation (например `[25870]` — выборка только по врачу `id=25870`).",
                    },
                    "rel_targets": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный фильтр по точным парам связей `<relation_slug>:<entity_id>` (например `['responsible-doctor:25870']`; разные связи пересекаются по AND).",
                    },
                    "date_from": {"type": "string", "description": "Нижняя граница даты записи `YYYY-MM-DD`."},
                    "date_to": {"type": "string", "description": "Верхняя граница даты записи `YYYY-MM-DD`."},
                    "search": {"type": "string", "description": "Необязательный полнотекстовый предфильтр когорты по кодам/диагнозам/характеристикам (RU/EN морфология, многословный AND)."},
                    "group_by": {"type": "string", "description": "Необязательный режим группировки перед подсчётом корзин: например `patient` (считать уникальных пациентов вместо повторных осмотров в витринах случаев) или `family` (считать уникальные семьи / трио в витринах пациентов)."},
                    "alike": {"type": "integer", "description": "Необязательный `id` представителя группы для построения среза только внутри этой раскрытой группы."},
                    "top_n": {"type": "integer", "description": "Максимум корзин по каждой оси (1..200, по умолчанию 30)."},
                    "include_empty": {"type": "boolean", "description": "Включать ли пустые корзины (рекомендуется `true` для календарных осей `added-year` и `added-month`)."},
                    "chart_type": {
                        "type": "string",
                        "enum": ["auto", "line", "bar", "stacked", "heatmap", "table"],
                        "description": "Предпочтительный тип визуализации в интерактивном виджете.",
                    },
                    "title": {"type": "string", "description": "Заголовок графика."},
                },
            },
            handler=handle_pivot,
            meta=INLINE_UI_META,
        )
    )

    # 6. edw_find_similar (Hybrid Semantic Similarity & Routing Engine)
    def handle_find_similar(args: dict[str, Any]) -> ToolResult:
        dm_ref = str(args.get("data_mart") or "").strip()
        if not dm_ref:
            raise ValueError("Параметр 'data_mart' (slug или id целевой витрины) обязателен.")
        sim_to = int(args["similar_to_entity"]) if args.get("similar_to_entity") not in (None, "") else None
        raw_like = args.get("like_terms")
        like_list = [str(x).strip() for x in (raw_like or []) if str(x).strip()] if isinstance(raw_like, list) else (
            [str(raw_like).strip()] if raw_like not in (None, "") else []
        )
        if sim_to is None and not like_list:
            raise ValueError("Укажите 'similar_to_entity' (ID объекта-эталона) и/или массив 'like_terms'.")

        mode = str(args.get("mode") or "similarity").strip().lower()
        if mode not in ("similarity", "routing", "symmetric"):
            raise ValueError("Параметр 'mode' должен быть 'similarity', 'routing' или 'symmetric'.")

        terms_csv, resolved_terms = client.resolve_term_ids_csv(
            args.get("terms"),
            args.get("exclude_terms"),
        )
        limit = min(30, max(1, int(args.get("limit") or 10)))
        raw_min_score = args.get("min_score")
        min_score = max(0.0, min(1.0, float(raw_min_score) if raw_min_score is not None else 0.05))
        strict_xor = bool(args.get("strict_xor", False))
        req_group_by = str(args.get("group_by") or "").strip() or None
        search_txt = str(args.get("search") or "").strip() or None

        payload, raw_bytes = client.find_similar(
            data_mart=dm_ref,
            similar_to_entity=sim_to,
            like_terms=like_list or None,
            mode=mode,
            terms_csv=terms_csv,
            search=search_txt,
            group_by=req_group_by,
            strict_xor=strict_xor,
            min_score=min_score,
            limit=limit,
        )

        dm_info = payload.get("data_mart") or {"slug": dm_ref, "name": dm_ref}
        src_ent = payload.get("source_entity")
        q_prof = payload.get("query_profile") or {}
        slots = q_prof.get("slots") or []
        results = payload.get("results") or []
        total_scoped = int(payload.get("total_distinct_entities") or 0)
        theta = payload.get("asymmetry_theta")

        mode_labels = {
            "similarity": "Нечёткое сходство профилей (Phenomizer / Case-Based)",
            "routing": "Семантическая маршрутизация (подбор профильного исполнителя / врача)",
            "symmetric": "Симметричная близость (1-в-1 дедупликация)",
        }
        default_title = (
            args.get("title")
            or (
                f"Подбор профильного специалиста / исполнителя: {dm_info.get('name') or dm_ref}"
                if mode == "routing"
                else f"Семантически похожие объекты: {dm_info.get('name') or dm_ref}"
            )
        )
        src_label = (
            f"Эталон: **{src_ent.get('entity_name') or ('#' + str(src_ent.get('id')))}** (`id={src_ent.get('id')}`)"
            if isinstance(src_ent, dict) and src_ent.get("id") is not None
            else "Целевой профиль терминов (`like_terms`)"
        )

        lines = [
            f"### {default_title}",
            f"- Витрина кандидатов: `{dm_info.get('slug') or dm_ref}` (**{dm_info.get('name') or dm_ref}**, пул допуска: **{total_scoped}** объектов)",
            f"- Режим: `{mode}` ({mode_labels.get(mode, mode)}, θ={theta})" + (" · `strict_xor=true`" if strict_xor else ""),
            f"- {src_label} · значимых слотов: **{q_prof.get('slots_count', len(slots))}** (независимых осей: **{q_prof.get('axes_count', 1)}**)",
        ]
        if slots:
            slot_preview = ", ".join(
                f"{s.get('name')} (`{s.get('slug') or s.get('path')}`, IC={s.get('ic')})"
                for s in slots[:10]
            )
            if len(slots) > 10:
                slot_preview += f" … (+{len(slots) - 10})"
            lines.append(f"- Веса слотов запроса: {slot_preview}")
        if resolved_terms:
            applied = ", ".join(
                f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                for t in resolved_terms
            )
            lines.append(f"- Жёсткие булевы границы: {applied}")
        if search_txt:
            lines.append(f"- Полнотекстовый фильтр: «{search_txt}»")

        if not results:
            lines.append("\nКандидатов с ненулевым семантическим сходством (`score >= min_score`) в выбранной витрине не найдено.")
        else:
            lines.append(f"\nНайдено Топ-**{len(results)}** кандидатов:")
            dir_icons = {"broader": "↑ обобщ.", "narrower": "↓ подтип", "sideways": "↔ MICA"}
            for idx, item in enumerate(results, 1):
                ent = item.get("entity") or {}
                sim = item.get("similarity") or {}
                pct = sim.get("score_pct", round(float(sim.get("score") or 0) * 100.0, 1))
                ename = ent.get("entity_name") or f"#{ent.get('id')}"
                lines.append(
                    f"{idx}. **{pct}%** (`score={sim.get('score')}`) — **{ename}** (`id={ent.get('id')}`, "
                    f"слотов: {sim.get('matched_slots')}/{sim.get('total_slots')}, "
                    f"осей: {sim.get('covered_axes')}/{sim.get('total_axes')})"
                )
                exact_m = sim.get("exact_matches") or []
                if exact_m:
                    ex_str = ", ".join(f"{m.get('name')} (IC={m.get('ic')})" for m in exact_m[:6])
                    if len(exact_m) > 6:
                        ex_str += f" (+{len(exact_m) - 6})"
                    lines.append(f"   - Точно: {ex_str}")
                gen_m = sim.get("generalized_matches") or []
                if gen_m:
                    gm_bits = []
                    for gm in gen_m[:5]:
                        d_lbl = dir_icons.get(str(gm.get("direction") or ""), "≈")
                        mica_note = f", MICA: {gm.get('mica_term')}" if gm.get("mica_term") and gm.get("direction") == "sideways" else ""
                        gm_bits.append(
                            f"{gm.get('query_term')} → {gm.get('matched_term')} [{d_lbl}{mica_note}, {gm.get('similarity')}]"
                        )
                    if len(gen_m) > 5:
                        gm_bits.append(f"(+{len(gen_m) - 5})")
                    lines.append("   - Близко по дереву: " + "; ".join(gm_bits))
                miss = sim.get("missing_terms") or []
                if miss:
                    miss_str = ", ".join(str(x) for x in miss[:5])
                    if len(miss) > 5:
                        miss_str += f" (+{len(miss) - 5})"
                    lines.append(f"   - Не совпало: {miss_str}")
                confs = sim.get("xor_conflicts") or []
                if confs:
                    lines.append("   - Конфликты XOR / полярности: " + "; ".join(str(x) for x in confs[:4]))
                ent_summary = _summarize_entity_obj(ent)
                if " — " in ent_summary:
                    lines.append("   - Сводка: " + ent_summary.split(" — ", 1)[1])

        body = "\n".join(lines)
        srv_tel = payload.get("telemetry") or {}
        structured = {
            "view_kind": "similar",
            "title": default_title,
            "subtitle": f"{mode_labels.get(mode, mode)} · пул: {total_scoped}",
            "data_mart": dm_info,
            "mode": mode,
            "asymmetry_theta": theta,
            "source_entity": src_ent,
            "query_profile": q_prof,
            "total_distinct_entities": total_scoped,
            "count": len(results),
            "results": results,
            "applied_terms": [
                {"id": t["id"], "path": t.get("path"), "name": t.get("name"), "negated": bool(t.get("_negated"))}
                for t in resolved_terms
            ],
            "execution_mode": payload.get("execution_mode", "server_similar"),
        }
        sc_bytes = len(json.dumps(structured, ensure_ascii=False).encode("utf-8"))
        metrics = compute_graft_telemetry(
            output_text=body,
            structured_bytes=sc_bytes,
            entities_aggregated=max(total_scoped, int(srv_tel.get("entities_aggregated") or 0)),
            equivalent_rest_calls=max(int(srv_tel.get("equivalent_rest_calls") or 6), len(slots) * 3 + 2),
            input_concepts_count=int(srv_tel.get("input_concepts_count") or len(slots)),
            expanded_terms_count=int(srv_tel.get("expanded_terms_count") or len(slots)),
            raw_records_exposed=0,
            explicit_baseline_bytes=max(raw_bytes, max(total_scoped, 25) * 3200 + 45_000),
        )
        structured["telemetry"] = metrics
        footer = format_telemetry_footer(metrics)
        return ToolResult(
            text=clamp_model_text(body, footer=footer),
            structured_content=structured,
            meta=INLINE_UI_META,
        )

    server.register_tool(
        ToolSpec(
            name="edw_find_similar",
            title="Нечёткий семантический поиск и маршрутизация по дереву EDW",
            description=(
                "Находит Топ-K семантически близких объектов или наиболее подходящих ответственных исполнителей/специалистов "
                "на основе взвешенного информационного содержания терминов IC(t), общего предка (Lin MICA / Tversky-IC), "
                "покрытия независимых AND-осей и штрафов за XOR/полярные конфликты поверх жёстких булевых фильтров витрины и NOT. "
                "Поддерживает кросс-витринный поиск: например `similar_to_entity` (ID пациента или обращения) против витрины врачей/исполнителей в режиме `mode='routing'`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {
                        "type": "string",
                        "description": "Slug или id целевой витрины кандидатов (например `patients-phenotyped-biobank`, `cohort-patients-all` или `doctors-clinical-profiles`).",
                    },
                    "similar_to_entity": {
                        "type": "integer",
                        "description": "Необязательный ID объекта-эталона `Entity` (может относиться и к другой витрине/типу, например пациент или случай при поиске профильного врача).",
                    },
                    "like_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный список целевых терминов/признаков (`path`, `slug` или `id`; в `gogen_mcp` также принимает коды `HP:XXXXXXX`). Можно комбинировать с `similar_to_entity`.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["similarity", "routing", "symmetric"],
                        "description": "Режим скоринга: `similarity` (по умолчанию, θ=0.75 — поиск похожих объектов/пациентов), `routing` (θ=1.0 — подбор исполнителя/врача без штрафа за широту компетенций с акцентом на покрытие всех осей), `symmetric` (θ=0.50 — дедупликация 1-в-1).",
                    },
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательные жёсткие булевы ограничения на выборку кандидатов (`path` или `slug`; поддерживается префикс `!`/`-` для NOT).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный список жёстко исключаемых веток терминов (оператор NOT).",
                    },
                    "search": {
                        "type": "string",
                        "description": "Необязательный полнотекстовый предфильтр кандидатов.",
                    },
                    "group_by": {
                        "type": "string",
                        "description": "Необязательный режим схлопывания групп кандидатов (например `patient` или `family`).",
                    },
                    "strict_xor": {
                        "type": "boolean",
                        "description": "Если `true`, полностью исключает кандидатов с конфликтами в `XOR`-группах или полярных отрицаниях вместо штрафа (по умолчанию `false`).",
                    },
                    "min_score": {
                        "type": "number",
                        "description": "Минимальный порог сходства 0..1 (по умолчанию 0.05).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Число возвращаемых Топ-K кандидатов (1..30, по умолчанию 10).",
                    },
                    "title": {
                        "type": "string",
                        "description": "Необязательный заголовок интерактивной диаграммы сходства.",
                    },
                },
                "required": ["data_mart"],
            },
            handler=handle_find_similar,
            meta=INLINE_UI_META,
        )
    )

    # 6. edw_analytics_workspace (Aux pane & Global entrypoint — safe on `{}`)
    def handle_workspace(args: dict[str, Any]) -> ToolResult:
        marts, raw_bytes = client.list_datamarts()
        selected_slug = args.get("data_mart") or (marts[0].get("slug") if marts else None)
        axes: list[dict[str, Any]] = []
        if selected_slug:
            try:
                fc = client.facet_counts(selected_slug, max_depth=2, branch_limit=30)
                for f in fc.get("facets") or []:
                    axes.append({"path": f.get("path"), "name": f.get("name"), "entity_count": f.get("entity_count")})
                    for ch in f.get("children") or []:
                        if ch.get("children") or f.get("slug") == "stand-themes":
                            axes.append({
                                "path": ch.get("path"),
                                "name": f"{f.get('name')} → {ch.get('name')}",
                                "entity_count": ch.get("entity_count"),
                            })
            except Exception:
                pass
        body = f"Открыта интерактивная панель EDW Аналитики (доступно витрин: **{len(marts)}**, активная: `{selected_slug}`)."
        structured = {
            "view_kind": "workspace",
            "title": "EDW Аналитика — конструктор срезов",
            "datamarts": marts,
            "selected_data_mart": selected_slug,
            "suggested_axes": axes,
        }
        sc_bytes = len(json.dumps(structured, ensure_ascii=False).encode("utf-8"))
        metrics = compute_graft_telemetry(
            output_text=body,
            structured_bytes=sc_bytes,
            equivalent_rest_calls=3,
            explicit_baseline_bytes=max(raw_bytes, 41_000),
        )
        structured["telemetry"] = metrics
        footer = format_telemetry_footer(metrics)
        return ToolResult(
            text=clamp_model_text(body, footer=footer),
            structured_content=structured,
            meta=WORKSPACE_PANE_UI_META,
        )

    server.register_tool(
        ToolSpec(
            name="edw_analytics_workspace",
            title="EDW Аналитика",
            description="Открывает интерактивный конструктор срезов и графиков по витринам данных EDW.",
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Необязательный slug стартовой витрины."},
                },
            },
            handler=handle_workspace,
            meta=WORKSPACE_PANE_UI_META,
        )
    )

    writes_flag = (os.environ.get("EDW_MCP_ALLOW_WRITES") or "1").strip().lower()
    if writes_flag in ("0", "false", "no", "off"):
        return

    # 7. edw_save_datamart
    def handle_save_datamart(args: dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "create").strip().lower()
        if action not in ("create", "update"):
            raise ValueError("Параметр 'action' должен быть 'create' или 'update'.")

        name = str(args.get("name") or "").strip()
        slug_raw = str(args.get("slug") or "").strip()
        if action == "create" and not name:
            raise ValueError("Для создания витрины параметр 'name' обязателен.")

        target_mart: dict[str, Any] | None = None
        if action == "update":
            ref = args.get("data_mart") or slug_raw
            if not ref:
                raise ValueError("Для 'update' укажите 'data_mart' (или 'slug') обновляемой витрины.")
            target_mart = client.resolve_datamart(ref)

        source_detail: dict[str, Any] | None = None
        source_ref = args.get("source_mart")
        if source_ref:
            src_summary = client.resolve_datamart(source_ref)
            source_detail, _ = client.get_json(f"/edw/api/data-marts/{src_summary['id']}/")

        pos_ids: list[int] = []
        excl_ids: list[int] = []
        if source_detail and args.get("inherit_source_terms", True):
            for tid in source_detail.get("terms") or []:
                if int(tid) not in pos_ids:
                    pos_ids.append(int(tid))
            for tid in source_detail.get("exclude_terms") or []:
                if int(tid) not in excl_ids:
                    excl_ids.append(int(tid))

        has_term_args = ("terms" in args) or ("exclude_terms" in args) or bool(source_detail)
        for item in args.get("terms") or []:
            t = client.resolve_term_ref(item)
            tid = int(t["id"])
            if t.get("_negated"):
                if tid not in excl_ids:
                    excl_ids.append(tid)
            else:
                if tid not in pos_ids:
                    pos_ids.append(tid)
        for item in args.get("exclude_terms") or []:
            t = client.resolve_term_ref(item, force_negated=True)
            tid = int(t["id"])
            if tid not in excl_ids:
                excl_ids.append(tid)

        payload: dict[str, Any] = {}
        if name:
            payload["name"] = name
        if action == "create":
            payload["slug"] = slugify_identifier(slug_raw or name, prefix="cohort")
        elif slug_raw and target_mart and slug_raw != target_mart.get("slug"):
            payload["slug"] = slugify_identifier(slug_raw, prefix="cohort")

        if "parent" in args:
            parent_ref = args.get("parent")
            if parent_ref in (None, ""):
                payload["parent_id"] = None
            else:
                parent_mart = client.resolve_datamart(parent_ref)
                payload["parent_id"] = int(parent_mart["id"])

        entity_model = args.get("entity_model")
        if entity_model:
            payload["entity_model"] = str(entity_model).strip().lower()
        elif action == "create" and source_detail and source_detail.get("entities_model"):
            payload[" entities_model"] = source_detail.get("entities_model")
        payload.pop(" entities_model", None)
        if action == "create" and not entity_model and source_detail:
            # Inherit polymorphic / entity_model hint if backend supports it, or via cloned terms
            em_hint = source_detail.get("entity_model")
            if em_hint:
                payload["entity_model"] = str(em_hint).strip().lower()

        if has_term_args:
            payload["terms"] = pos_ids
            payload["exclude_terms"] = excl_ids

        if "relations" in args and args.get("relations") is not None:
            rels_spec = []
            for r in args.get("relations") or []:
                t_obj = client.resolve_term_ref(r["term"])
                rels_spec.append({
                    "term": str(t_obj["id"]),
                    "direction": str(r.get("direction") or "f").lower(),
                    "subjects": [int(x) for x in (r.get("subjects") or [])],
                })
            payload["relations_spec"] = rels_spec
        elif action == "create" and source_detail and source_detail.get("relations_detail"):
            payload["relations_spec"] = [
                {
                    "term": str(r["term_id"]),
                    "direction": r.get("direction") or "b",
                    "subjects": [int(x) for x in (r.get("subjects") or [])],
                }
                for r in source_detail["relations_detail"]
            ]

        for opt_key in ("description", "view_component", "ordering", "view_class", "limit", "active"):
            if opt_key in args and args[opt_key] is not None:
                payload[opt_key] = args[opt_key]

        if action == "create":
            saved, raw_bytes = client.request_json("POST", "/edw/api/data-marts/", body=payload)
        else:
            assert target_mart is not None
            saved, raw_bytes = client.request_json("PATCH", f"/edw/api/data-marts/{target_mart['id']}/", body=payload)

        saved_dict = saved if isinstance(saved, dict) else {}
        dm_id = saved_dict.get("id")
        dm_slug = saved_dict.get("slug") or payload.get("slug")
        preview_count: int | None = None
        if dm_id is not None:
            try:
                ent_probe, probe_bytes = client.get_json(
                    f"/edw/api/data-marts/{dm_id}/entities/",
                    {"limit": 1, "facets": "false"},
                )
                raw_bytes += probe_bytes
                if isinstance(ent_probe, dict) and "count" in ent_probe:
                    preview_count = int(ent_probe["count"] or 0)
            except Exception:
                preview_count = None

        verb_ru = "Создана" if action == "create" else "Обновлена"
        active_flag = saved_dict.get("active", payload.get("active", True))
        active_txt = "активна (`active=true`)" if active_flag is not False else "неактивна (`active=false`)"
        lines = [
            f"{verb_ru} витрина данных **{saved_dict.get('name') or name}** (`slug={dm_slug}`, `id={dm_id}`):",
            f"- Путь: `{saved_dict.get('path') or dm_slug}` · Статус: **{active_txt}**",
            f"- Включено терминов: `{len(saved_dict.get('terms') or pos_ids)}` · Исключено (NOT): `{len(saved_dict.get('exclude_terms') or excl_ids)}`",
        ]
        if preview_count is not None:
            lines.append(f"- Совпадающих объектов в витрине сейчас: **{preview_count}**")
        if saved_dict.get("data_mart_url"):
            lines.append(f"- API URL: {saved_dict['data_mart_url']}")
        body = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=body,
            equivalent_rest_calls=5,
            explicit_baseline_bytes=max(raw_bytes, 14_000),
        )
        structured = {
            "action": action,
            "data_mart": saved_dict,
            "preview_count": preview_count,
            "telemetry": metrics,
        }
        return ToolResult(
            text=clamp_model_text(body, footer=format_telemetry_footer(metrics)),
            structured_content=structured,
        )

    server.register_tool(
        ToolSpec(
            name="edw_save_datamart",
            title="Сохранить или обновить витрину данных EDW",
            description=(
                "Создаёт новую аналитическую витрину данных (например сохраняет найденную когорту пациентов/объектов) "
                "или обновляет существующую пользовательскую витрину. Поддерживает клонирование условий `source_mart`, "
                "положительные термины `terms`, исключения оператора NOT `exclude_terms` и связи `relations`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "update"], "description": "Действие: `create` (по умолчанию) или `update`."},
                    "data_mart": {"type": "string", "description": "Для `update`: `slug` или `id` изменяемой витрины."},
                    "name": {"type": "string", "description": "Человекочитаемое название витрины (обязательно для `create`)."},
                    "slug": {"type": "string", "description": "Необязательный ASCII-slug (при отсутствии генерируется из `name`)."},
                    "parent": {"type": "string", "description": "Необязательный `slug` или `id` родительской витрины-папки."},
                    "source_mart": {"type": "string", "description": "Необязательный `slug` исходной витрины для наследования её базовых терминов/связей/модели."},
                    "inherit_source_terms": {"type": "boolean", "description": "Наследовать ли термины `source_mart` (по умолчанию `true`)."},
                    "entity_model": {"type": "string", "description": "Необязательное имя модели объектов витрины (например `patient`, `clinicalcase`, `entity`)."},
                    "terms": {"type": "array", "items": {"type": "string"}, "description": "Список включаемых терминов (`id`, `slug` или `path`; префикс `!`/`-` переносит термин в исключения NOT)."},
                    "exclude_terms": {"type": "array", "items": {"type": "string"}, "description": "Список исключаемых терминов (оператор NOT)."},
                    "relations": {
                        "type": "array",
                        "description": "Необязательные фильтры по связям витрины.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "term": {"type": "string"},
                                "direction": {"type": "string", "enum": ["f", "r", "b"]},
                                "subjects": {"type": "array", "items": {"type": "integer"}},
                            },
                            "required": ["term"],
                        },
                    },
                    "view_component": {"type": "string", "description": "Вид отображения (`tile`, `table`, `list`)."},
                    "ordering": {"type": "string", "description": "Сортировка по умолчанию (например `-created_at`)."},
                    "limit": {"type": "integer", "description": "Размер страницы витрины."},
                    "description": {"type": "string", "description": "Описание критериев витрины / когорты."},
                    "active": {"type": "boolean", "description": "Признак активности витрины (по умолчанию `true`)."},
                },
            },
            handler=handle_save_datamart,
            annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        )
    )

    # 8. edw_delete_datamart
    def handle_delete_datamart(args: dict[str, Any]) -> ToolResult:
        ref = args.get("data_mart")
        if not ref:
            raise ValueError("Параметр 'data_mart' (slug или id удаляемой витрины) обязателен.")
        dm = client.resolve_datamart(ref)
        client.request_json("DELETE", f"/edw/api/data-marts/{dm['id']}/")
        body = f"Удалена пользовательская витрина данных **{dm.get('name')}** (`slug={dm.get('slug')}`, `id={dm['id']}`)."
        metrics = compute_graft_telemetry(output_text=body, equivalent_rest_calls=2, explicit_baseline_bytes=4096)
        return ToolResult(
            text=clamp_model_text(body, footer=format_telemetry_footer(metrics)),
            structured_content={"deleted": True, "id": dm["id"], "slug": dm.get("slug"), "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_delete_datamart",
            title="Удалить пользовательскую витрину данных EDW",
            description="Удаляет листовую несистемную витрину данных по `slug` или `id`. Системные и родительские витрины защищены от удаления.",
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Slug или id удаляемой листовой витрины."},
                },
                "required": ["data_mart"],
            },
            handler=handle_delete_datamart,
            annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
        )
    )

    # 9. edw_manage_term
    def handle_manage_term(args: dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "create").strip().lower()
        if action not in ("create", "update", "delete"):
            raise ValueError("Параметр 'action' должен быть 'create', 'update' или 'delete'.")

        if action == "delete":
            ref = args.get("term")
            if not ref:
                raise ValueError("Для 'delete' укажите параметр 'term' (id, slug или path).")
            t_obj = client.resolve_term_ref(ref)
            client.request_json("DELETE", f"/edw/api/terms/{t_obj['id']}/")
            body = f"Удалён пользовательский термин **{t_obj.get('name')}** (`path={t_obj.get('path')}`, `id={t_obj['id']}`)."
            metrics = compute_graft_telemetry(output_text=body, equivalent_rest_calls=2, explicit_baseline_bytes=4096)
            return ToolResult(
                text=clamp_model_text(body, footer=format_telemetry_footer(metrics)),
                structured_content={"action": "delete", "deleted_id": t_obj["id"], "path": t_obj.get("path"), "telemetry": metrics},
            )

        rule_map = {"OR": 10, "10": 10, "XOR": 20, "20": 20, "AND": 30, "30": 30}
        attr_bits = {"characteristic": 1, "is_characteristic": 1, "mark": 2, "is_mark": 2, "relation": 4, "is_relation": 4}

        payload: dict[str, Any] = {}
        name = str(args.get("name") or "").strip()
        if action == "create" and not name:
            raise ValueError("Для создания термина параметр 'name' обязателен.")
        if name:
            payload["name"] = name

        slug_raw = str(args.get("slug") or "").strip()
        if action == "create":
            payload["slug"] = slugify_identifier(slug_raw or name, prefix="term")
        elif slug_raw:
            payload["slug"] = slugify_identifier(slug_raw, prefix="term")

        if "parent" in args:
            p_ref = args.get("parent")
            if p_ref in (None, ""):
                payload["parent_id"] = None
            else:
                p_obj = client.resolve_term_ref(p_ref)
                payload["parent_id"] = int(p_obj["id"])

        if "semantic_rule" in args and args["semantic_rule"] is not None:
            r_key = str(args["semantic_rule"]).strip().upper()
            if r_key not in rule_map:
                raise ValueError("Допустимые значения 'semantic_rule': 'OR', 'XOR', 'AND'.")
            payload["semantic_rule"] = rule_map[r_key]

        if "attributes" in args and args["attributes"] is not None:
            raw_attrs = args["attributes"]
            if isinstance(raw_attrs, int):
                payload["attributes"] = raw_attrs
            elif isinstance(raw_attrs, list):
                mask = 0
                for a in raw_attrs:
                    key = str(a).strip().lower()
                    if key not in attr_bits:
                        raise ValueError(f"Неизвестный флаг атрибута '{a}' (допустимы: characteristic, mark, relation).")
                    mask |= attr_bits[key]
                payload["attributes"] = mask

        for opt in ("view_class", "description", "active"):
            if opt in args and args[opt] is not None and args[opt] != "":
                payload[opt] = args[opt]

        if action == "create":
            saved, raw_bytes = client.request_json("POST", "/edw/api/terms/", body=payload)
        else:
            ref = args.get("term")
            if not ref:
                raise ValueError("Для 'update' укажите параметр 'term' (id, slug или path).")
            t_obj = client.resolve_term_ref(ref)
            saved, raw_bytes = client.request_json("PATCH", f"/edw/api/terms/{t_obj['id']}/", body=payload)

        s_dict = saved if isinstance(saved, dict) else {}
        verb_ru = "Создан" if action == "create" else "Обновлён"
        body = (
            f"{verb_ru} термин **{s_dict.get('name') or name}** "
            f"(`id={s_dict.get('id')}`, `path={s_dict.get('path') or s_dict.get('slug')}`)."
        )
        metrics = compute_graft_telemetry(output_text=body, equivalent_rest_calls=3, explicit_baseline_bytes=max(raw_bytes, 6144))
        return ToolResult(
            text=clamp_model_text(body, footer=format_telemetry_footer(metrics)),
            structured_content={"action": action, "term": s_dict, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_manage_term",
            title="Управление деревом пользовательских терминов EDW",
            description=(
                "Создаёт, обновляет или удаляет прикладные узлы семантического дерева терминов "
                "(классификаторы, теги, характеристики, метки, типы связей). Системные онтологии защищены от изменений."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "update", "delete"], "description": "Операция: `create`, `update` или `delete`."},
                    "term": {"type": "string", "description": "Для `update` / `delete`: `id`, `slug` или `path` целевого термина."},
                    "parent": {"type": "string", "description": "Необязательный `id`, `slug` или `path` родительского термина (пустая строка — корневой узел)."},
                    "name": {"type": "string", "description": "Название термина (обязательно для `create`)."},
                    "slug": {"type": "string", "description": "Необязательный ASCII-slug."},
                    "semantic_rule": {"type": "string", "enum": ["OR", "XOR", "AND"], "description": "Логическое правило ветки (`OR`, `XOR`, `AND`)."},
                    "attributes": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["characteristic", "mark", "relation"]},
                        "description": "Специальные флаги термина (`characteristic`, `mark`, `relation`).",
                    },
                    "view_class": {"type": "string", "description": "CSS/иконочные классы представления через пробел."},
                    "description": {"type": "string", "description": "Описание термина."},
                    "active": {"type": "boolean", "description": "Признак активности термина."},
                },
                "required": ["action"],
            },
            handler=handle_manage_term,
            annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        )
    )

    # 10. edw_tag_entities
    def handle_tag_entities(args: dict[str, Any]) -> ToolResult:
        dm_ref = args.get("data_mart")
        if not dm_ref:
            raise ValueError("Параметр 'data_mart' (slug или id витрины) обязателен для проверки прав записи.")
        dm = client.resolve_datamart(dm_ref)
        dm_pk = int(dm["id"])

        action = str(args.get("action") or "tag").strip().lower()
        if action not in ("tag", "untag", "set_attributes", "create_entity", "delete_entity"):
            raise ValueError("Допустимые значения 'action': 'tag', 'untag', 'set_attributes', 'create_entity', 'delete_entity'.")

        add_term_ids = [int(client.resolve_term_ref(r)["id"]) for r in (args.get("add_terms") or [])]
        rem_term_ids = [int(client.resolve_term_ref(r)["id"]) for r in (args.get("remove_terms") or [])]

        if action == "create_entity":
            body_payload = dict(args.get("fields") or {})
            if add_term_ids:
                body_payload["terms_ids"] = add_term_ids
            for k in ("characteristics", "marks", "relations"):
                if args.get(k) is not None:
                    body_payload[k] = args[k]
            created, raw_bytes = client.request_json(
                "POST",
                f"/edw/api/data-marts/{dm_pk}/entities/",
                body=body_payload,
            )
            c_dict = created if isinstance(created, dict) else {}
            txt = f"Создан объект EDW `id={c_dict.get('id')}` (**{c_dict.get('entity_name') or c_dict.get('name') or 'Entity'}**) в витрине `{dm.get('slug')}`."
            metrics = compute_graft_telemetry(output_text=txt, equivalent_rest_calls=3, explicit_baseline_bytes=max(raw_bytes, 6144))
            return ToolResult(
                text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
                structured_content={"action": action, "entity": c_dict, "telemetry": metrics},
            )

        entity_ids = [int(x) for x in (args.get("entity_ids") or [])]
        if not entity_ids:
            raise ValueError("Укажите непустой список 'entity_ids' (до 100 идентификаторов за вызов).")
        expand_gb = str(args.get("expand_group_by") or "").strip()
        if expand_gb and expand_gb != "none" and action in ("tag", "untag", "set_attributes"):
            expanded_ordered: list[int] = []
            seen_eids: set[int] = set()
            for seed_eid in entity_ids:
                alike_resp, _ = client.get_json(
                    f"/edw/api/data-marts/{dm_pk}/entities/",
                    {"group_by": expand_gb, "alike": seed_eid, "limit": 100, "facets": "false"},
                )
                alike_res = alike_resp.get("results") or {}
                alike_objs = alike_res.get("objects") if isinstance(alike_res, dict) else []
                resolved_ids = [int(o["id"]) for o in (alike_objs or []) if isinstance(o, dict) and o.get("id")]
                for rid in (resolved_ids or [seed_eid]):
                    if rid not in seen_eids:
                        seen_eids.add(rid)
                        expanded_ordered.append(rid)
            entity_ids = expanded_ordered
        if len(entity_ids) > 100:
            raise ValueError("За один вызов допускается не более 100 объектов в 'entity_ids' (с учётом раскрытия группы).")

        if action == "delete_entity":
            for eid in entity_ids:
                client.request_json("DELETE", f"/edw/api/data-marts/{dm_pk}/entities/{eid}/")
            txt = f"Удалено объектов из витрины `{dm.get('slug')}`: **{len(entity_ids)}** (`ids={entity_ids[:15]}`)."
            metrics = compute_graft_telemetry(output_text=txt, equivalent_rest_calls=len(entity_ids) + 1, explicit_baseline_bytes=len(entity_ids) * 2048)
            return ToolResult(
                text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
                structured_content={"action": action, "deleted_ids": entity_ids, "telemetry": metrics},
            )

        updated_ids: list[int] = []
        total_bytes = 0
        for eid in entity_ids:
            patch_body = dict(args.get("fields") or {})
            if action == "untag" and add_term_ids and not rem_term_ids:
                eff_remove = set(add_term_ids)
                eff_add: list[int] = []
            else:
                eff_add = list(add_term_ids)
                eff_remove = set(rem_term_ids)

            if eff_add or eff_remove:
                cur_detail, b_get = client.get_json(f"/edw/api/data-marts/{dm_pk}/entities/{eid}/")
                total_bytes += b_get
                raw_cur_terms = (
                    cur_detail.get("terms_ids")
                    if isinstance(cur_detail, dict) and "terms_ids" in cur_detail
                    else (cur_detail.get("active_terms_ids") if isinstance(cur_detail, dict) else None)
                )
                cur_tids = [int(x) for x in (raw_cur_terms or [])]
                next_tids = [t for t in cur_tids if t not in eff_remove]
                for t in eff_add:
                    if t not in next_tids:
                        next_tids.append(t)
                patch_body["terms_ids"] = next_tids

            for k in ("characteristics", "marks", "relations"):
                if args.get(k) is not None:
                    patch_body[k] = args[k]

            _, b_patch = client.request_json(
                "PATCH",
                f"/edw/api/data-marts/{dm_pk}/entities/{eid}/",
                body=patch_body,
            )
            total_bytes += b_patch
            updated_ids.append(eid)

        txt = (
            f"Обновлена семантическая разметка EDW для **{len(updated_ids)}** объект(ов) "
            f"в витрине `{dm.get('slug')}` (`ids={updated_ids[:15]}`)."
        )
        metrics = compute_graft_telemetry(
            output_text=txt,
            equivalent_rest_calls=len(updated_ids) * 2 + 1,
            explicit_baseline_bytes=max(total_bytes, len(updated_ids) * 4096),
        )
        return ToolResult(
            text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
            structured_content={"action": action, "data_mart": dm.get("slug"), "updated_ids": updated_ids, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_tag_entities",
            title="Семантическая разметка и CRUD объектов EDW в витрине",
            description=(
                "Добавляет или снимает прикладные термины (`add_terms`, `remove_terms`), характеристики (`characteristics`), "
                "метки (`marks`) и пользовательские связи (`relations`) на объектах внутри указанной витрины данных, "
                "а также создаёт/удаляет базовые объекты `Entity` при наличии соответствующих прав витрины."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Slug или id витрины данных, задающей контекст прав."},
                    "action": {
                        "type": "string",
                        "enum": ["tag", "untag", "set_attributes", "create_entity", "delete_entity"],
                        "description": "Операция (`tag` по умолчанию).",
                    },
                    "entity_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Список идентификаторов объектов (до 100 за вызов).",
                    },
                    "expand_group_by": {
                        "type": "string",
                        "description": "Необязательный режим группировки (`family`, `patient`, `case`): автоматически раскрывает каждый переданный `id` представителя до всех объектов его группы (`alike`) перед разметкой (`tag` / `untag` / `set_attributes`).",
                    },
                    "add_terms": {"type": "array", "items": {"type": "string"}, "description": "Прикладные термины (`id`, `slug`, `path`) для привязки."},
                    "remove_terms": {"type": "array", "items": {"type": "string"}, "description": "Прикладные термины (`id`, `slug`, `path`) для снятия."},
                    "characteristics": {
                        "type": "array",
                        "description": "Характеристики вида `[{'path': '...', 'values': ['...']}]`.",
                        "items": {"type": "object"},
                    },
                    "marks": {
                        "type": "array",
                        "description": "Метки вида `[{'path': '...', 'values': ['...']}]`.",
                        "items": {"type": "object"},
                    },
                    "relations": {
                        "type": "array",
                        "description": "Связи вида `[{'rel': '<term_id>f', 'subj': [<entity_id>]}]`.",
                        "items": {"type": "object"},
                    },
                    "fields": {"type": "object", "description": "Поля объекта (для `create_entity` или разрешённых скалярных атрибутов)."},
                },
                "required": ["data_mart"],
            },
            handler=handle_tag_entities,
            annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        )
    )

    # ==========================================================================
    # Neuro-Symbolic System-One AI (`edw.ai` / `Laya S1`) Canonical Tools
    # ==========================================================================

    def handle_s1_classify(args: dict[str, Any]) -> ToolResult:
        req_body = dict(args or {})
        if req_body.get("texts") and not req_body.get("items"):
            req_body["items"] = [
                {"id": f"text-{idx + 1}", "text": str(txt)}
                for idx, txt in enumerate(req_body.pop("texts"))
            ]
        payload, raw_bytes = client.s1_classify(req_body)
        rows = payload.get("results") or []
        lines = [
            f"System-One сопроцессор EDW (`элементов={payload.get('count', 0)}`, `mode={payload.get('mode')}`, "
            f"`backend={payload.get('backend')}`, `model={payload.get('model') or '—'}`, "
            f"`суммарно={payload.get('total_latency_ms')} мс`):"
        ]
        for r in rows:
            t_str = (
                ", ".join(
                    f"`{t['slug']}` ({int(round(float(t['confidence']) * 100))}%{', excl' if t.get('polarity') == 'absent' else ''})"
                    for t in (r.get("accepted_terms") or [])
                )
                or "—"
            )
            miss_str = ""
            if r.get("missing_terms"):
                m_list = ", ".join(f"`{t['slug']}`" for t in r["missing_terms"])
                miss_str = f" · не проставлены в БД: {m_list}"
            fam_str = ""
            if r.get("family_terms"):
                f_list = ", ".join(f"`{t['slug']}`" for t in r["family_terms"])
                fam_str = f" · семейный анамнез: {f_list}"
            ad_str = ""
            if r.get("ad_promo_probability") is not None:
                ad_str = f" · промо=`{int(round(float(r['ad_promo_probability']) * 100))}%`"
            q_str = f" · фактология=`{r['factual_quality_score']}/2.0`" if r.get("factual_quality_score") is not None else ""
            cust_str = ""
            if r.get("custom_answers"):
                c_parts = []
                for ck, ca in r["custom_answers"].items():
                    val = (
                        ca.get("choice")
                        if ca.get("choice") is not None
                        else (ca.get("noul") if ca.get("noul") is not None else ca.get("score"))
                    )
                    c_parts.append(f"`{ck}={val}`")
                cust_str = " · custom: " + ", ".join(c_parts)
            lines.append(
                f"- `{r['id']}` (**{r.get('title') or r['entity_kind']}**): термины={t_str}{miss_str}{fam_str}{ad_str}{q_str}{cust_str}"
            )
            if r.get("erid_compliance_warning"):
                lines.append(f"  · [WARN ОРД] {r['erid_compliance_warning']}")
        empty_terms = payload.get("ontology_empty_description_terms") or []
        if empty_terms:
            hint_names = ", ".join(f"`{t['slug']}` ({t['name']})" for t in empty_terms[:6])
            lines.append(f"- Подсказка онтологии: пустое поле `description` у терминов {hint_names}.")

        txt = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=txt,
            equivalent_rest_calls=max(4, len(rows) * 3),
            explicit_baseline_bytes=max(raw_bytes, max(1, len(rows)) * 6144),
        )
        return ToolResult(
            text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
            structured_content={**payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_s1_classify",
            title="Универсальный и пакетный System-One (Laya S1) сопроцессор классификации EDW (Zero-PII)",
            description=(
                "Быстрый локальный нейро-символьный сопроцессор System-One (`Laya S1`): за один вызов классифицирует до 25 "
                "объектов `Entity` (`entity_id`, `entity_ids`, либо доменных ключей `path` / `publication_id` / `person_slug`) "
                "или сырых обезличенных текстов (`items`, `texts`, `text`) по таксономии `Term`. Поддерживает режимы `flat` "
                "(компактные ветки `XOR/OR`), `cascade` (иерархический MPTT-каскад для больших онтологий) и `hybrid_rerank` "
                "(лексический/FTS отбор кандидатов + верификация и полярность отрицаний `present / absent / family_or_history`), "
                "а также произвольные вопросы агента `custom_questions` (`choice` / `noul` / `score`)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "entity_id": {"type": "integer", "description": "ID одиночного объекта Entity для классификации."},
                    "entity_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Пакетный список ID объектов Entity (до 25 за вызов).",
                    },
                    "page_id": {"type": "integer", "description": "Опциональный ID страницы (при подключённом доменном резолвере)."},
                    "path": {"type": "string", "description": "Опциональный URL-путь страницы (при подключённом доменном резолвере)."},
                    "publication_id": {"type": "integer", "description": "Опциональный ID публикации."},
                    "person_id": {"type": "integer", "description": "Опциональный ID персоны."},
                    "person_slug": {"type": "string", "description": "Опциональный slug персоны."},
                    "slug": {"type": "string", "description": "Опциональный slug объекта."},
                    "title": {"type": "string", "description": "Заголовок сырого текста (при классификации без записи в БД)."},
                    "subtitle": {"type": "string", "description": "Подзаголовок сырого текста."},
                    "lead": {"type": "string", "description": "Краткое резюме / лид сырого текста."},
                    "text": {"type": "string", "description": "Основной текст для классификации."},
                    "texts": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Пакет сырых текстовых строк (до 25 элементов).",
                    },
                    "items": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Пакет до 25 объектов вида {id, title, lead, text} или {entity_id}.",
                    },
                    "term_roots": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Список корневых slug/path веток Term (по умолчанию политики EDW_AI['tag_roots']).",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["flat", "cascade", "hybrid_rerank", "auto"],
                        "description": "Стратегия обхода дерева онтологии (по умолчанию из EDW_AI['root_policies']).",
                    },
                    "include_taxonomy": {"type": "boolean", "description": "Классифицировать по дереву Term (по умолчанию true)."},
                    "open_world": {"type": "boolean", "description": "Независимые вопросы noul с правом воздержания 0..K терминов."},
                    "include_ad_promo": {"type": "boolean", "description": "Доп. проверка рекламной/ОРД маркировки (в издательском контуре)."},
                    "include_quality": {"type": "boolean", "description": "Оценить фактологическую плотность текста 0..2."},
                    "min_confidence": {"type": "number", "description": "Минимальный порог уверенности 0..1 (по умолчанию 0.55)."},
                    "custom_questions": {
                        "type": "object",
                        "description": "Произвольная S1-анкета агента: {ключ: {type: 'choice'|'noul'|'score', instructions: '...', criteria: ...}} (до 16 вопросов).",
                    },
                },
            },
            handler=handle_s1_classify,
            annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        )
    )

    def handle_manage_s1_models(args: dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "status").strip().lower()
        active_profile = str(getattr(server, "profile", getattr(server, "active_profile", "full")) or "full").lower()
        if active_profile == "analyst" and action not in ("status", "list"):
            return ToolResult(
                text="Профиль EDW_MCP_PROFILE='analyst' работает в режиме чтения: доступны только action='status' / 'list'.",
                structured_content={"ok": False, "error": "analyst_read_only"},
                is_error=True,
            )
        payload, raw_bytes = client.manage_s1_models({**args, "action": action})
        snap = payload.get("snapshot") or payload
        wk = snap.get("worker") or {}
        gc = snap.get("gold_cursor") or {}
        pol = snap.get("policy") or {}
        act_ver = snap.get("desired_active_version") or (snap.get("active_model") or {}).get("version_tag") or "—"
        lines = [
            f"Реестр S1-моделей EDW (`action={action}`, целевая версия=`{act_ver}`, шлюз=`{pol.get('gate_profile', 'taxonomy_core')}`):",
            f"- Воркер: `{'онлайн' if wk.get('online') else 'офлайн'}` (`{wk.get('name') or '—'}`), "
            f"ONNX в памяти=`{wk.get('active_model') or '—'}`, обучение=`{snap.get('inflight_training') or 'нет'}`",
            f"- Эталоны Gold: `+{gc.get('new_gold_traces', 0)}` новых (порог автозапуска `{pol.get('auto_distill_threshold', 40)}`, "
            f"всего Gold=`{gc.get('total_gold_traces', 0)}`), авто-Hot-Swap=`{pol.get('auto_promote_on_gate', True)}`",
        ]
        for m in (snap.get("versions") or snap.get("models") or [])[:12]:
            star = "★ " if m.get("is_desired_active") else "  "
            extra_m = ""
            if m.get("spam_f1") is not None:
                extra_m += f" spam_f1=`{m.get('spam_f1')}`"
            if m.get("polarity_accuracy") is not None:
                extra_m += f" polarity=`{m.get('polarity_accuracy')}`"
            lines.append(
                f"  {star}`{m.get('version_tag')}` [{m.get('status')}] "
                f"gate=`{m.get('gate_passed')}` choice_acc=`{m.get('choice_accuracy')}` ECE=`{m.get('ece')}`{extra_m} "
                f"gold=`{m.get('gold_traces_count', 0)}`"
            )
        txt = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=txt,
            equivalent_rest_calls=4,
            explicit_baseline_bytes=max(raw_bytes, 4096),
        )
        return ToolResult(
            text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
            structured_content={**payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_manage_s1_models",
            title="Реестр ONNX-моделей System-One (Laya S1), дистилляция и Hot-Swap",
            description=(
                "Управляет реестром версий ONNX-модели System-One (`Laya S1`) и непрерывной доменной дистилляцией по эталонам Gold: "
                "`status` / `list` — активная модель на воркере, счётчик новых Gold-трасс и метрики шлюза `RegressionGate`; "
                "`trigger_train` / `trigger_distill` — запустить фоновое дообучение на GPU-воркере; "
                "`activate` — горячее переключение (`Hot-Swap < 1 с`) на выбранный `version_tag` или `artifact_id`; "
                "`rollback` — мгновенный откат на предыдущего проверенного чемпиона."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "list", "trigger_train", "trigger_distill", "activate", "rollback"],
                        "description": "Операция реестра (по умолчанию 'status').",
                    },
                    "version_tag": {"type": "string", "description": "Тег версии ONNX-артефакта (для action='activate')."},
                    "artifact_id": {"type": "integer", "description": "ID записи AIModelArtifact (для action='activate')."},
                    "auto_promote": {"type": "boolean", "description": "Автоматически активировать модель при прохождении RegressionGate."},
                    "epochs": {"type": "integer", "description": "Число эпох дообучения (1..6, по умолчанию 2)."},
                    "replay_limit": {"type": "integer", "description": "Размер буфера Experience Replay (120..3000, по умолчанию 720)."},
                    "reason": {"type": "string", "description": "Причина запуска дообучения или отката."},
                    "limit": {"type": "integer", "description": "Максимум возвращаемых версий в списке (по умолчанию 20)."},
                },
            },
            handler=handle_manage_s1_models,
            annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        )
    )

    def handle_export_s1_dataset(args: dict[str, Any]) -> ToolResult:
        payload, raw_bytes = client.export_s1_dataset(
            limit=int(args.get("limit") or 200),
            only_paired_or_gold=bool(args.get("only_paired_or_gold", False)),
            only_gold=bool(args.get("only_gold", False)),
            include_records=bool(args.get("include_records", False)),
            since_trace_id=int(args.get("since_trace_id") or 0),
        )
        sm = payload.get("summary") or {}
        by_kind = sm.get("exported_by_kind") or {}
        lines = [
            "Сводка Zero-PII датасета дистилляции S1 и Shadow Agreement Rate:",
            f"- Всего трасс в окне: **{sm.get('traces_total', 0)}** (парных teacher/student: `{sm.get('paired_traces', 0)}`, эталонов Gold: `{sm.get('gold_traces', 0)}`)",
            f"- Среднее согласие по вопросам: `{sm.get('mean_question_agreement')}` · Term micro-F1: `{sm.get('term_f1')}` · Routing top-1: `{sm.get('routing_top1_agreement')}`",
            f"- Экспортировано обучающих записей: **{sm.get('exported_records', payload.get('records_count', 0))}** "
            f"(по контурам: `{by_kind}`, hard-negatives: `{sm.get('total_hard_negatives', 0)}`)",
        ]
        txt = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=txt,
            equivalent_rest_calls=max(5, int(sm.get("traces_total") or 5)),
            explicit_baseline_bytes=max(raw_bytes, 8192),
        )
        return ToolResult(
            text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
            structured_content={**payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_export_s1_dataset",
            title="Экспорт Zero-PII датасета дистилляции System-One (S1) и метрики Shadow Agreement",
            description=(
                "Возвращает аналитику согласия `Shadow Agreement Rate` / `Term micro-F1` между учителем, локальной моделью "
                "`Laya S1` и подтверждёнными экспертом эталонами `Gold`, а также экспортирует строго обезличенные (Zero-PII) "
                "контрастивные записи `AIDecisionTrace` для доменного дообучения `edw-distill-trainer`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Максимум трасс для выборки (1..2000, по умолчанию 200)."},
                    "only_paired_or_gold": {"type": "boolean", "description": "Экспортировать только парные трассы или подтверждённые Gold-эталоны."},
                    "only_gold": {"type": "boolean", "description": "Экспортировать исключительно подтверждённые человеком Gold-эталоны."},
                    "include_records": {"type": "boolean", "description": "Включить массив обезличенных обучающих записей в ответ (по умолчанию false — только сводка)."},
                    "since_trace_id": {"type": "integer", "description": "Курсор ID трассы для инкрементальной выгрузки новых эталонов."},
                },
            },
            handler=handle_export_s1_dataset,
            annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        )
    )

    # ------------------------------------------------------------------
    # Ontology-Grounded Hybrid RAG (`edw.knowledge`)
    # ------------------------------------------------------------------

    _POLARITY_BADGES_RU = {
        "present": "[Есть]",
        "absent": "[Отрицается]",
        "excluded": "[Отрицается]",
        "negated": "[Отрицается]",
        "family": "[Семейный анамнез]",
        "family_or_history": "[Семейный анамнез]",
    }

    def handle_knowledge_search(args: dict[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("Параметр 'query' обязателен для поиска по базе знаний.")
        req_body: dict[str, Any] = {
            "query": query,
            "mode": str(args.get("mode") or "auto"),
            "top_k": max(1, min(int(args.get("top_k") or 8), 25)),
            "page": max(1, int(args.get("page") or 1)),
            "exclude_negated": bool(args.get("exclude_negated", False)),
        }
        if args.get("data_mart"):
            req_body["data_mart"] = str(args["data_mart"]).strip()
        for list_key in ("kinds", "scopes", "terms", "exclude_terms"):
            val = args.get(list_key)
            if val not in (None, "", []):
                req_body[list_key] = val
        if args.get("year") not in (None, ""):
            req_body["year"] = int(args["year"])

        payload, raw_bytes = client.knowledge_search(req_body)
        if not payload.get("ok", True):
            err_msg = str(payload.get("error") or "База знаний недоступна.")
            return ToolResult(text=err_msg, structured_content=payload, is_error=True)

        docs = payload.get("documents") or []
        total_cand = int(payload.get("total_candidates") or len(docs))
        mode_used = payload.get("mode_used") or "lexical"
        lines = [
            f"Гибридный поиск знаний EDW по запросу «{payload.get('query', query)}» "
            f"(режим=`{mode_used}`, найдено документов=**{total_cand}**, `{payload.get('elapsed_ms', 0)} мс`):"
        ]
        capsule = payload.get("answer_capsule")
        if isinstance(capsule, dict):
            lead = str(capsule.get("lead") or "").strip()
            src = capsule.get("lead_source") or {}
            if lead:
                lines.append(f"\n**Краткая выжимка** (*{src.get('title', 'источник')}*): {lead}")
            facts = capsule.get("facts") or []
            if facts:
                lines.append("**Ключевые факты:**")
                for f_it in facts[:4]:
                    lines.append(f"- {f_it.get('fact')} (*{f_it.get('title', '')}*)")

        if docs:
            lines.append("\n**Документы и фрагменты:**")
            for idx, doc in enumerate(docs, start=1):
                pol = _POLARITY_BADGES_RU.get(str(doc.get("polarity") or ""), "")
                pol_str = f" {pol}" if pol else ""
                ref_bits = []
                if doc.get("entity_id") is not None:
                    ref_bits.append(f"entity_id={doc['entity_id']}")
                if doc.get("source_key"):
                    ref_bits.append(f"key={doc['source_key']}")
                if doc.get("semantic_score") is not None:
                    ref_bits.append(f"cos={doc['semantic_score']}")
                ref_info = f" (`{' · '.join(ref_bits)}`)" if ref_bits else ""
                sec_info = f" → *{doc['primary_section']}*" if doc.get("primary_section") else ""
                lines.append(
                    f"{idx}. [{doc.get('entity_kind_label') or doc.get('entity_kind')}] "
                    f"**{doc.get('title')}**{sec_info}{pol_str}{ref_info}\n"
                    f"   {doc.get('snippet', '')}"
                )
                for sub in (doc.get("matched_sections") or [])[:2]:
                    sub_pol = _POLARITY_BADGES_RU.get(str(sub.get("polarity") or ""), "")
                    sub_pol_s = f" {sub_pol}" if sub_pol else ""
                    lines.append(f"   ↳ *{sub.get('section_title', 'Секция')}*{sub_pol_s}: {sub.get('snippet', '')}")
        else:
            lines.append("Совпадений не найдено.")

        txt = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=txt,
            equivalent_rest_calls=max(6, total_cand + 4),
            explicit_baseline_bytes=max(raw_bytes, max(8, total_cand) * 4096),
            entities_aggregated=max(total_cand, len(docs)),
        )
        return ToolResult(
            text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
            structured_content={**payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_knowledge_search",
            title="Гибридный RAG-поиск знаний и справочников EDW (FTS + ONNX Embeddings + RRF, Zero-PII)",
            description=(
                "Выполняет быстрый гибридный семантический и полнотекстовый поиск (`PostgreSQL 16 FTS + ONNX float16 + Anchored RRF`) "
                "по индексу знаний `edw.knowledge` (справочники, онтологии HPO/заболеваний, компетенции специалистов, страницы и документы). "
                "Поддерживает предфильтрацию по витрине `data_mart`, рубрикам `terms`, булеву исключению `exclude_terms` (`!slug`), "
                "типам объектов `kinds` и отсечению отрицаемых признаков (`exclude_negated=true`), возвращая компактную выжимку `answer_capsule`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос на естественном языке (RU/EN), термин или клиническое описание."},
                    "data_mart": {"type": "string", "description": "Необязательный slug или ID витрины DataMart для сужения области поиска."},
                    "kinds": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Фильтр типов записей (например ['hpo', 'disease', 'doctor'] или ['page', 'publication', 'person']).",
                    },
                    "scopes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный фильтр контуров видимости (например ['public_ref']).",
                    },
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Список ID, slug или path терминов EDW для включения (с учётом поддеревьев).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Список ID, slug или path терминов EDW для булева исключения NOT.",
                    },
                    "year": {"type": "integer", "description": "Необязательный фильтр года публикации."},
                    "mode": {
                        "type": "string",
                        "enum": ["auto", "hybrid", "lexical"],
                        "description": "Режим поиска: 'auto' (гибридный при активном ONNX-эмбеддере, иначе лексический), 'hybrid' или 'lexical'.",
                    },
                    "exclude_negated": {
                        "type": "boolean",
                        "description": "Исключать фрагменты с отрицательной клинической полярностью (absent / отрицается).",
                    },
                    "top_k": {"type": "integer", "description": "Максимум документов на страницу (1..25, по умолчанию 8)."},
                    "page": {"type": "integer", "description": "Номер страницы результатов (по умолчанию 1)."},
                },
                "required": ["query"],
            },
            handler=handle_knowledge_search,
            annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        )
    )

    def handle_knowledge_status(args: dict[str, Any]) -> ToolResult:
        payload, raw_bytes = client.knowledge_status(fresh=bool(args.get("fresh", False)))
        lines = [
            f"Статус гибридного индекса знаний EDW (`enabled={payload.get('enabled')}`, режим=`{payload.get('mode')}`):",
            f"- Движок векторов: `{payload.get('vector_engine', 'float16_simd')}` · бэкенд=`{payload.get('embedding_backend', 'none')}` "
            f"(`{'онлайн' if payload.get('embedder_online') else 'лексический fallback'}`), модель=`{payload.get('embedding_model') or '—'}` (`dim={payload.get('embedding_dim', 0)}`)",
            f"- Покрытие: фрагментов=**{payload.get('total_chunks', 0)}**, с векторами=**{payload.get('vector_chunks', 0)}** "
            f"(`{payload.get('vector_coverage_pct', 0)}%`), объектов=`{payload.get('total_entities', 0)}`",
            f"- По типам (`by_kind`): `{payload.get('by_kind') or {}}` · по контурам (`by_scope`): `{payload.get('by_scope') or {}}`",
        ]
        txt = "\n".join(lines)
        metrics = compute_graft_telemetry(
            output_text=txt,
            equivalent_rest_calls=3,
            explicit_baseline_bytes=max(raw_bytes, 2048),
        )
        return ToolResult(
            text=clamp_model_text(txt, footer=format_telemetry_footer(metrics)),
            structured_content={**payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="edw_knowledge_status",
            title="Диагностика индекса знаний и ONNX-эмбеддера EDW",
            description=(
                "Возвращает состояние индекса `edw.knowledge`: число фрагментов по типам и контурам видимости, "
                "долю покрытия `float16` векторами, активную ONNX-модель эмбеддингов и доступность воркера."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "fresh": {"type": "boolean", "description": "Обновить диагностику в обход 30-секундного кеша."},
                },
            },
            handler=handle_knowledge_status,
            annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        )
    )

    # Stage 3: Role-scoped profile projections for core django-edw tools
    if hasattr(server, "register_profile_tools"):
        server.register_profile_tools("journalist", ("edw_search_terms", "edw_s1_classify", "edw_knowledge_search"))
        server.register_profile_tools(
            "webmaster",
            (
                "edw_list_datamarts",
                "edw_datamart_map",
                "edw_search_terms",
                "edw_query_entities",
                "edw_s1_classify",
                "edw_manage_s1_models",
                "edw_export_s1_dataset",
                "edw_knowledge_search",
                "edw_knowledge_status",
            ),
        )
        server.register_profile_tools(
            "analyst",
            (
                "edw_list_datamarts",
                "edw_datamart_map",
                "edw_search_terms",
                "edw_query_entities",
                "edw_pivot",
                "edw_find_similar",
                "edw_analytics_workspace",
                "edw_s1_classify",
                "edw_manage_s1_models",
                "edw_export_s1_dataset",
                "edw_knowledge_search",
                "edw_knowledge_status",
            ),
        )
