# «Graft для EDW» — Штатный аналитический MCP-сервер (`edw_mcp`) и доменные расширения

🌐 **[English](../en/mcp-graft-for-edw.md)** | **Русский** · [К корневому README](../../README.ru.md) · [README пакета mcp](../../mcp/README.ru.md)

---

## 1. Зачем нужен специализированный семантический MCP-слой?

Прямое подключение LLM-агента к хранилищу через сырой SQL или постраничный обход стандартного REST API неэффективно и небезопасно на нетривиальных задачах:
1. **Размывание контекста и десятки запросов**: построение одной двумерной таблицы распределения по постраничному `/entities/` требует десятков последовательных вызовов и десятков тысяч JSON-токенов, вытесняющих предметный фокус модели.
2. **Ошибки обхода онтологий и пересекающихся множеств**: языковые модели регулярно ошибаются при ручном сворачивании DAG-графов (десятки тысяч рёбер) в контексте или складывают доли пересекающихся `OR`-групп до `100%`.
3. **Риск утечки ПДн и нарушения прав**: выдача агенту прямого SQL-доступа или полных карточек объектов грозит попаданием ФИО, номеров карт и сырых текстов в контекст модели.

По аналогии с кодовыми графами **Graft / Trail**, пакет **`edw_mcp`** (`mcp/edw_mcp/`) превращает витрины `django-edw` в **компактный, безопасный (Zero-SQL, с гранулярным серверным контролем записи) семантический интерфейс аналитики и управляемого CRUD** для ИИ-агентов.

---

## 2. Переиспользуемая двухуровневая архитектура

Архитектура чётко разделяет базовые механизмы `django-edw` и прикладную специфику конкретного домена:

| Уровень | Пакет | Зона ответственности | Инструменты / Ресурсы |
|---|---|---|---|
| **Уровень 1 — Базовое ядро EDW** | `edw-mcp` (`mcp/edw_mcp/`, входит в этот репозиторий) | Переиспользуется **в любом проекте** на `django-edw` (MDM, e-commerce, биобанки, реестры). Не имеет внешних Python-зависимостей (чистый stdlib JSON-RPC сервер + встроенный интерактивный виджет MCP App). | **Чтение (7)**: `edw_list_datamarts`, `edw_datamart_map`, `edw_search_terms`, `edw_query_entities`, `edw_find_similar`, `edw_pivot`, `edw_analytics_workspace` · **Управляемый CRUD (4)**: `edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities` · **System-One ИИ (3)**: `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset` · **Гибридный RAG (2)**: `edw_knowledge_search`, `edw_knowledge_status` + `ui://edw-mcp/analytics.html` |
| **Уровень 2 — Доменный плагин** | Внешний пакет проекта, подключаемый через `EDW_MCP_EXTENSIONS=mydomain_mcp` | Добавляет узкоспециализированные статистические и интеграционные тулы, переиспользуя `EdwClient`, загрузку секретов/TLS, телеметрию Graft и UI-виджет `ui://edw-mcp/analytics.html`. | Пример (`gogen_mcp`): `gogen_resolve_clinical_concepts`, `gogen_diagnosis_timeline`, `gogen_phenotype_profile` (точный тест Фишера + BH-FDR), `gogen_export_phenopackets`, `gogen_beacon_query` |

---

## 3. Базовые инструменты `edw_*`

| Инструмент | Назначение и ключевые аргументы |
|---|---|
| `edw_list_datamarts` | Стартовая точка навигации: список доступных агенту витрин (`slug`, `id`, `path`, `name`) с учётом песочницы `EDW_REST['data_mart_principal_scope']`. |
| `edw_datamart_map` | Токен-бюджетированная карта фасетов витрины (`data_mart`, `parent`, `max_depth`, `branch_limit`, `scope="authorized"|"datamart"`, `terms`, `exclude_terms`, `search`, `group_by`, `alike`) с точными счётчиками сущностей или уникальных групп и правилами `XOR`/`OR`. |
| `edw_search_terms` | Быстрый поиск узлов классификатора по названию, `slug` или `path`, чтобы агент использовал точные идентификаторы вместо догадок. |
| `edw_query_entities` | Булева выборка и группировка объектов (`terms` с поддержкой отрицаний `!slug` / `-id`, `exclude_terms`, `search`, `group_by`, `alike`, `ordering`, `limit`) с компактной сводкой по сущностям/группам (`group_size`, `group_member_roles`, `group_pending_count`, `total_entities_count`) и агрегатами витрины (`edw_aggregations`). |
| `edw_find_similar` | Гибридный поиск похожих объектов и семантическая маршрутизация (`data_mart`, `similar_to` и/или `like_terms`, `mode="similarity"\|"routing"\|"symmetric"`, жёсткие булевы фильтры `terms`/`exclude_terms`, `search`, `group_by`, `strict_xor`, `min_score`, `limit`). Сочетает булевы ограничения витрины с метрикой Tversky-IC + Lin MICA и рисует составные горизонтальные шкалы точных и обобщённых совпадений в `ui://edw-mcp/analytics.html`. |
| `edw_pivot` | Серверная 1D/2D-кросс-табуляция (`data_mart`, `rows`, `cols`, `terms`, `exclude_terms`, `search`, `group_by`, `alike`, `top_n`, `include_empty`, `order`): в контекст LLM отдаётся компактная Markdown-таблица (с опциональной дедупликацией по группам), а полная матрица уходит в `structuredContent` для интерактивной отрисовки. |
| `edw_analytics_workspace` | Открывает боковую интерактивную панель **MCP App** (`ui://edw-mcp/analytics.html` — графики, 2D-тепловые карты, сравнение когорт) в совместимых IDE. Автоматически скрывается при `EDW_HEADLESS=1` (например, в Telegram-ботах). |
| `edw_save_datamart` | *(Управляемая запись)* Создаёт или обновляет декларативную витрину `DataMart` (`action="create"\|"update"`, `name`, `slug`, наследование от `source_mart`, `terms`, исключения `NOT` `exclude_terms`, `relations_spec`, `ordering`, `view_component`, `active`) и сразу возвращает `preview_count`. |
| `edw_delete_datamart` | *(Управляемая запись)* Удаляет пользовательскую/агентскую витрину данных (`data_mart`, требует `confirm=true`). Системные витрины (`delete_restriction`) защищены на сервере. |
| `edw_manage_term` | *(Управляемая запись)* Создаёт, переименовывает или удаляет прикладные узлы дерева `Term` (`action="create"\|"update"\|"delete"`, `parent`, `name`, `slug`, `semantic_rule="OR"\|"XOR"\|"AND"`, `attributes=["characteristic","mark","relation"]`). Под `AND`-корнем контейнера фасетов (например, `stand-themes`) сначала создаётся папка-ось (`OR`/`XOR`), а внутри неё — листовые теги. |
| `edw_tag_entities` | *(Управляемая запись)* Пакетная семантическая разметка и CRUD базовых `Entity` в контексте витрины (`data_mart`, `action="tag"\|"untag"\|"set_attributes"\|"create_entity"\|"delete_entity"`, `entity_ids` до 100 за вызов, `expand_group_by` для автоматического раскрытия ID представителей на всех участников группы через `alike`, `add_terms`, `remove_terms`, `characteristics`, `marks`, `relations`, `fields`). |
| `edw_s1_classify` | *(System-One ИИ)* Универсальная и пакетная (`<= 25` элементов) Zero-PII классификация по онтологии `Term` в режимах `flat`, `cascade` или `hybrid_rerank` (4-классовая полярность `present` / `absent` / `family_or_history` / `not_applicable`, вопросы `choice` / `noul` / `score`, маршрутизация, опция `apply=true`). |
| `edw_manage_s1_models` | *(System-One ИИ)* Инспекция реестра ONNX-моделей `AIModelArtifact`, курсора эталонов `Gold` и шлюзов `GateProfile` (`action="status"\|"list"`), запуск дистилляции (`trigger_train`), атомарный `Hot-Swap < 1 с` (`activate`) и откат (`rollback`). |
| `edw_export_s1_dataset` | *(System-One ИИ)* Выгрузка строго обезличенного (`Zero-PII`) контрастивного датасета дистилляции (`AIDecisionTrace`, `only_gold`, `since_trace_id`, `hard_negatives`). |
| `edw_knowledge_search` | *(Гибридный RAG)* Онтологический полнотекстовый и векторный поиск (`PostgreSQL 16 FTS` + `ONNX float16` + `Anchored RRF`) по индексу знаний `edw.knowledge` (`query`, `data_mart`, `kinds`, `scopes`, `terms`, булево исключение `NOT` `exclude_terms`, `year`, `mode`, `exclude_negated`, `top_k`, `page`) с группировкой по объектам и экстрактивной выжимкой `answer_capsule`. |
| `edw_knowledge_status` | *(Гибридный RAG)* Диагностика числа фрагментов и объектов (`by_kind`, `by_scope`), доли покрытия `float16` векторами, активной ONNX-модели эмбеддингов и доступности HTTP-сайдкар-сервиса или `pull_worker` (`fresh`). |

> **Управление регистрацией write-тулов (`EDW_MCP_ALLOW_WRITES`)**: При `EDW_MCP_ALLOW_WRITES=1` (по умолчанию) регистрируются все **16** базовых инструментов (`7` аналитических + `4` управляемых CRUD + `3` System-One S1 + `2` гибридного RAG); при `EDW_MCP_ALLOW_WRITES=0` 4 мутирующих CRUD-тула полностью исключаются из `tools/list` (например, для публичных/чат-сессий только на чтение). Авторитетная проверка прав записи всегда выполняется на сервере политикой `EDW_REST` / `write_backend` (например, флагами `AgentWritePolicy` в GoGen MDM).

> **Обратная совместимость (Stage-0 Fallback)**: Если `edw_mcp` подключён к более старому инстансу `django-edw`, где ещё нет серверных маршрутов `/entities/pivot/` или `/entities/facet-counts/` (`HTTP 404`), `EdwClient` автоматически переключается на параллельный клиентский обход через `/entities/?limit=1` и `/terms/tree/`.

---

## 4. Методика телеметрии экономии контекста

Каждый вызов инструмента рассчитывает консервативную оценку сэкономленных токенов (`edw_mcp.telemetry.compute_graft_telemetry`):

$$\text{tokens\_saved} = \max\!\left(0,\; \min(T_{\text{raw\_dump}},\; T_{\text{slice\_polling}}) + T_{\text{term\_discovery}} - T_{\text{output}}\right)$$

- $T_{\text{raw\_dump}}$ — объём постраничной JSON-выгрузки карточек через `/edw/api/entities/`;
- $T_{\text{slice\_polling}}$ — объём серии одиночных срезовых запросов `?terms=...&limit=1` по ячейкам матрицы (взятие минимума `min(...)` исключает искусственное завышение экономии на больших выборках);
- $T_{\text{term\_discovery}}$ — стоимость обхода дерева терминов `/edw/api/terms/tree/`;
- $T_{\text{output}}$ — фактический размер компактного ответа в контексте LLM (тяжёлые структуры графиков вынесены в `structuredContent`).

---

## 5. Разработка доменного расширения Уровня 2 (`EDW_MCP_EXTENSIONS`)

Любой Python-пакет в `PYTHONPATH` может расширить сервер `edw-mcp`, объявив функцию `register_extension(server, client)` в модуле `<package>/extension.py`:

```python
# mydomain_mcp/extension.py
from edw_mcp.protocol import McpServer, ToolResult, ToolSpec, clamp_model_text
from edw_mcp.client import EdwClient
from edw_mcp.telemetry import compute_graft_telemetry, format_telemetry_footer

def register_extension(server: McpServer, client: EdwClient) -> None:
    def handle_timeline(args: dict) -> ToolResult:
        payload, _ = client.get_json(
            "/api/mydomain/agent/v1/timeline/",
            {"data_mart": args["data_mart"], "granularity": args.get("granularity", "month")},
        )
        body = f"Агрегировано {payload['total']} объектов по {len(payload['buckets'])} периодам."
        metrics = compute_graft_telemetry(
            output_text=body,
            entities_aggregated=payload["total"],
            equivalent_rest_calls=len(payload["buckets"]),
        )
        return ToolResult(
            text=clamp_model_text(body, footer=format_telemetry_footer(metrics)),
            structured_content={"widget": "timeline", "data": payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="mydomain_timeline",
            title="Динамика выявления по периодам",
            description="Строит дедуплицированный временной ряд по витрине EDW.",
            input_schema={
                "type": "object",
                "required": ["data_mart"],
                "properties": {
                    "data_mart": {"type": "string"},
                    "granularity": {"type": "string", "enum": ["year", "month"]},
                },
            },
            handler=handle_timeline,
        )
    )
```

Запуск с подключением расширения:
```bash
EDW_BASE_URL=https://mdm.example.internal \
EDW_MCP_EXTENSIONS=mydomain_mcp \
edw-mcp
```
