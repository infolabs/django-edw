"""Core domain-agnostic django-edw MCP tools (`edw_*`) and UI resource registration."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .client import EdwClient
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
    extra = obj.get("extra") if isinstance(obj.get("extra"), dict) else {}
    for key in ("patient_ref", "case_id", "gender", "birth_year", "status", "review_status", "concept_code", "code"):
        val = obj.get(key) if obj.get(key) not in (None, "") else extra.get(key)
        if val not in (None, ""):
            bits.append(f"{key}=`{val}`")
    short_chars = obj.get("short_characteristics") or []
    if isinstance(short_chars, list):
        for ch in short_chars[:5]:
            if isinstance(ch, dict) and ch.get("name") and ch.get("value"):
                bits.append(f"{ch['name']}: {ch['value']}")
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
            lines.append(
                f"- `{m.get('slug')}` (`id={m.get('id')}`, path=`{m.get('path')}`) — **{m.get('name')}**"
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
        terms_csv, resolved_filter = client.resolve_term_ids_csv(
            args.get("terms"),
            args.get("exclude_terms"),
        )
        payload = client.facet_counts(
            dm_ref,
            parent=parent,
            max_depth=max_depth,
            branch_limit=branch_limit,
            scope=scope,
            terms_csv=terms_csv,
            search=args.get("search"),
        )
        dm_info = payload.get("data_mart") or {}
        lines = [
            f"Карта фасетов витрины `{dm_info.get('slug')}` (**{dm_info.get('name')}**, модель `{dm_info.get('entity_model', 'entity')}`):",
            f"Всего уникальных объектов в выборке: **{payload.get('total_distinct_entities', 0)}** (режим `{payload.get('execution_mode')}`)",
        ]
        if resolved_filter:
            lines.append(
                "Активный фильтр: "
                + ", ".join(
                    f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                    for t in resolved_filter
                )
            )

        def render_tree(nodes: list[dict[str, Any]], indent: int = 0) -> None:
            prefix = "  " * indent
            for n in nodes:
                cnt = n.get("entity_count")
                cnt_str = f" [{cnt}]" if cnt is not None else ""
                rule = n.get("semantic_rule", "OR")
                exact = " · exact_match" if n.get("exact_match") else ""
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
                    "parent": {"type": "string", "description": "Необязательный путь (`path` или `slug`) ветки для детального раскрытия (например `stand-themes` или `hpo`)."},
                    "max_depth": {"type": "integer", "description": "Глубина раскрытия дерева (1..4, по умолчанию 2)."},
                    "branch_limit": {"type": "integer", "description": "Максимум дочерних узлов на уровень (по умолчанию 25)."},
                    "scope": {"type": "string", "enum": ["authorized", "datamart"], "description": "'authorized' показывает все разрешённые классификаторы стенда (включая оси вне DataMart.terms)."},
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный предфильтр выборки (`path` или `slug` терминов; для отрицания NOT допустим префикс `!` или `-`).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный список исключаемых терминов (оператор NOT: исключает сам термин и его активных потомков, либо точный узел для `exact_match`).",
                    },
                    "search": {"type": "string", "description": "Необязательный текстовый фильтр по разрешённым кодам сущностей."},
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
        terms_csv, resolved_terms = client.resolve_term_ids_csv(
            args.get("terms"),
            args.get("exclude_terms"),
        )
        limit = min(50, max(1, int(args.get("limit") or 15)))
        offset = max(0, int(args.get("offset") or 0))
        data, raw_bytes = client.get_json(
            f"/edw/api/data-marts/{dm['id']}/entities/",
            {
                "terms": terms_csv,
                "search": args.get("search"),
                "ordering": args.get("ordering"),
                "limit": limit,
                "offset": offset,
                "facets": "false",
            },
        )
        total = int(data.get("count") or 0)
        res_block = data.get("results") or {}
        objects = res_block.get("objects") if isinstance(res_block, dict) else (data.get("results") or [])
        meta = res_block.get("meta") if isinstance(res_block, dict) else {}
        agg = (meta or {}).get("aggregation") or {}

        lines = [
            f"Выборка из витрины `{dm.get('slug')}` (**{dm.get('name')}**): найдено **{total}** объектов (показаны {offset + 1}..{min(total, offset + len(objects))})."
        ]
        if resolved_terms:
            applied = ", ".join(
                f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                for t in resolved_terms
            )
            lines.append(f"Семантический фильтр: {applied}")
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
                        "description": "Список включаемых `path` или `slug` терминов (поддерживается и префикс исключения `!` / `-`, например `['orphan-diseases/neuro', '!orphan-diseases/sma']`).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Список исключаемых `path` или `slug` терминов (оператор NOT: исключает объекты с этим термином или любым его активным потомком).",
                    },
                    "search": {"type": "string", "description": "Полнотекстовый фильтр по обезличенным публичным полям, кодам, диагнозам и характеристикам объектов (RU/EN морфология, многословный AND, унификация ё/е)."},
                    "ordering": {"type": "string", "description": "Поле сортировки (например `-created_at`)."},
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
        terms_csv, resolved_terms = client.resolve_term_ids_csv(
            args.get("terms"),
            args.get("exclude_terms"),
        )

        payload = client.pivot(
            data_mart=dm_ref,
            rows=rows_ref,
            cols=cols_ref,
            terms_csv=terms_csv,
            search=args.get("search"),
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
        if resolved_terms:
            lines.append(
                "- Предфильтр: "
                + ", ".join(
                    f"{'− ' if t.get('_negated') else ''}`{t.get('path')}` ({t.get('name')})"
                    for t in resolved_terms
                )
            )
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
        structured: dict[str, Any] = {
            "view_kind": "pivot",
            "title": auto_title,
            "subtitle": f"Витрина: {dm_info.get('name', dm_info.get('slug', 'EDW'))} · Уникальных объектов: {total_distinct} · {sem_note}",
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
                "Строит одномерный или двумерный кросс-срез `COUNT(DISTINCT entity_id)` по любым классификаторам EDW "
                "(например группы заболеваний × годы, годы × месяцы, степень родства × тип наследования) и автоматически "
                "рендерит интерактивный график/тепловую карту/таблицу в чате. Принимает `slug` или `path` веток."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "data_mart": {"type": "string", "description": "Slug или id витрины данных (рекомендуется всегда указывать)."},
                    "rows": {"type": "string", "description": "Путь `path` или `slug` родительской ветки для строк/серий (например `orphan-diseases` или `added-year`)."},
                    "cols": {"type": "string", "description": "Необязательный путь `path` или `slug` родительской ветки для столбцов/оси X (например `added-year` или `added-month`)."},
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный предфильтр выборки (`path` или `slug` терминов; для отрицания NOT допустим префикс `!` или `-`).",
                    },
                    "exclude_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Необязательный список исключаемых терминов (оператор NOT: исключает ветку и её активных потомков из когорты перед построением среза).",
                    },
                    "search": {"type": "string", "description": "Необязательный полнотекстовый предфильтр когорты по кодам/диагнозам/характеристикам (RU/EN морфология, многословный AND)."},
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
