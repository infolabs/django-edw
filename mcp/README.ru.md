# `edw-mcp` — Универсальный MCP-сервер и интерактивный аналитический виджет для `django-edw`

🌐 **[English](README.md)** | **Русский** · [Архитектурное руководство](../docs/ru/mcp-graft-for-edw.md) · [Корневой README](../README.ru.md)

`edw-mcp` (`0.2.0`) — это автономный Python-сервер (`>=3.10`, только стандартная библиотека, **0 внешних зависимостей**) протокола **Model Context Protocol (MCP)** со встроенным интерактивным виджетом **MCP App** (`ui://edw-mcp/analytics.html`) для любых проектов на `django-edw`.

---

## Ключевые возможности

- **Отсутствие сторонних Python-зависимостей**: запускается любым системным интерпретатором CPython `>=3.10`.
- **7 базовых read-only инструментов аналитики**:
  1. `edw_list_datamarts` — список витрин данных, разрешённых принципалу агента (`EDW_REST['data_mart_principal_scope']`).
  2. `edw_datamart_map` — компактная иерархическая карта фасетов со счётчиками объектов или уникальных групп (`group_by`, `alike`) и правилами `OR`/`XOR`/`AND`.
  3. `edw_search_terms` — поиск терминов классификатора по названию, `slug`, `path` или `id`.
  4. `edw_query_entities` — булевы выборки и группировка сущностей (`group_by`, `alike`, `-group_size`) с поддержкой отрицаний `!slug` / `-id` и `exclude_terms`.
  5. `edw_find_similar` — гибридный нечёткий поиск похожих объектов и семантическая маршрутизация (Tversky-IC + Lin MICA по `similar_to` или `like_terms`, режимы `mode="similarity"|"routing"|"symmetric"`, жёсткие булевы фильтры `terms`/`exclude_terms`, `strict_xor`, `group_by`) с расшифровкой точных и иерархических совпадений.
  6. `edw_pivot` — серверная 1D/2D-кросс-табуляция (`rows × cols`, с поддержкой дедупликации `group_by` / `alike`) и контролем семантики осей (`overlapping` vs `mutually_exclusive`).
  7. `edw_analytics_workspace` — вызов интерактивной панели графиков, тепловых карт и ранжирования близости (`ui://edw-mcp/analytics.html`); автоматически скрывается при `EDW_HEADLESS=1`.
- **4 универсальных инструмента управляемого CRUD и семантической разметки** *(активны при `EDW_MCP_ALLOW_WRITES=1`, права контролируются на сервере политикой `EDW_REST` / `write_backend`)*:
  8. `edw_save_datamart` — создание и обновление декларативных витрин `DataMart` (наследование `source_mart`, исключения `NOT` `exclude_terms`, `relations_spec`, обратимое снятие с активности `action="update", active=false`) с мгновенным `preview_count`.
  9. `edw_delete_datamart` — удаление пользовательских/агентских витрин (`confirm=true`).
  10. `edw_manage_term` — создание, обновление и удаление прикладных осей и тегов `Term` (`OR`/`XOR`/`AND`, `characteristic`/`mark`/`relation`).
  11. `edw_tag_entities` — пакетная привязка/снятие тегов (`add_terms`, `remove_terms`, опция `expand_group_by` для разметки всех участников группы), запись `characteristics`/`marks`/`relations` и CRUD базовых `Entity` внутри разрешённой витрины.
- **3 канонических инструмента нейро-символьного сопроцессора System-One (`edw.ai` / `Laya ONNX`)**:
  12. `edw_s1_classify` — универсальная и пакетная (до 25 объектов или сырых текстов) Zero-PII классификация по онтологии `Term` в режимах `flat`, `cascade` или `hybrid_rerank` (включая 4-классовую полярность `present` / `absent` / `family_or_history` / `not_applicable`, произвольные вопросы `choice` / `noul` / `score`, маршрутизацию и подсказки пустых `Term.description`).
  13. `edw_manage_s1_models` — инспекция реестра ONNX-моделей `AIModelArtifact`, курсора эталонов `Gold`, результатов шлюза `RegressionGate` (`GateProfile`), запуск фоновой дистилляции (`trigger_train`), атомарный `Hot-Swap` (`activate`) и мгновенный откат (`rollback`).
  14. `edw_export_s1_dataset` — выгрузка строго обезличенного (`Zero-PII`) контрастивного датасета дистилляции (`AIDecisionTrace`, `only_gold`, `since_trace_id`, `hard_negatives`).
- **2 канонических инструмента онтологического гибридного RAG-поиска (`edw.knowledge`)**:
  15. `edw_knowledge_search` — гибридный полнотекстовый и векторный поиск (`PostgreSQL 16 FTS` + L2-нормированные `ONNX float16` эмбеддинги + `Anchored RRF`) по индексу знаний `edw.knowledge` с предфильтрацией по `data_mart`, `terms`, булеву исключению `NOT` (`exclude_terms`), `kinds`, `scopes`, `year`, отсечению отрицаемой полярности (`exclude_negated`), паджинацией и экстрактивной капсулой фактов `answer_capsule`.
  16. `edw_knowledge_status` — диагностика числа проиндексированных фрагментов и объектов (`by_kind`, `by_scope`), доли покрытия `float16` векторами, активной ONNX-модели эмбеддингов и доступности HTTP-сайдкар-сервиса или `pull_worker`.
- **Безопасная цепочка загрузки учётных данных** (`edw_mcp.client.resolve_credentials`):
  1. переменная окружения `EDW_PASSWORD`;
  2. связка ключей macOS Keychain (`security find-generic-password -s $EDW_KEYCHAIN_SERVICE -a $EDW_USER`);
  3. защищённый файл с правами `0600` (`$EDW_CREDENTIALS_FILE` или `$EDW_DATA_DIR/credentials`).
- **Плагинный механизм доменных расширений (`EDW_MCP_EXTENSIONS`)**: динамическая подгрузка пакетов Уровня 2 (`<pkg>.extension:register_extension(server, client)` или `register_tools(server, client)`).
- **Ролевые профили и расширенные примитивы MCP для агентных харнесов**:
  - `EDW_MCP_PROFILE` (`full` | `webmaster` | `journalist` | `analyst`) и `EDW_MCP_TOOLS_ALLOWLIST` фильтруют `tools/list` и жёстко контролируют границы вызовов на `tools/call` (`-32602`).
  - Нативная поддержка интерактивных виджетов SEP-1865 **MCP Apps** (`io.modelcontextprotocol/ui`, `text/html;profile=mcp-app`), мультимодальных изображений **`ImageContent`** (`ToolResult.images`), шаблонов **`MCP Prompts`** (`PromptSpec`, `prompts/list`, `prompts/get`) и серверного регламента **`initialize.instructions`** (`set_instructions` / `append_instructions`), автоматически встраиваемого в системный промпт агентных харнесов (DeepSeek Harness, Claude Code, Antigravity).
- **Stage-0 Fallback**: автоматический переход на клиентские запросы `/entities/?limit=1` + `/terms/tree/`, если целевой стенд работает на старой версии `django-edw` без `/pivot/` и `/facet-counts/`.

---

## Переменные окружения и CLI

```bash
edw-mcp [--data-dir /path/to/plugin_data] [--extensions pkg1,pkg2] [--profile full|webmaster|journalist|analyst]
# либо без установки консольного скрипта:
PYTHONPATH=/path/to/django-edw/mcp python3 -m edw_mcp.server
```

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `EDW_BASE_URL` | `http://127.0.0.1:8000` | Базовый URL сервера `django-edw`. |
| `EDW_USER` | `mcp_analyst` | Логин сервисной учётной записи (Basic Auth). |
| `EDW_PASSWORD` | *(пусто)* | Пароль (рекомендуется хранить в Keychain или файле `0600`). |
| `EDW_KEYCHAIN_SERVICE` | `edw-mcp` | Имя сервиса в macOS Keychain. |
| `EDW_DATA_DIR` | *(не задано)* | Каталог с файлом `credentials` (`0600`) и корневыми сертификатами. |
| `EDW_CREDENTIALS_FILE` | `$EDW_DATA_DIR/credentials` | Явный путь к файлу секретов (`user:pass` или `KEY=VALUE`). |
| `EDW_CA_FILE` | *(системное хранилище)* | Путь к PEM-сертификату внутреннего CA стенда. |
| `EDW_TLS_VERIFY` | `true` | Проверка TLS-сертификата (`false` — только для локальной отладки). |
| `EDW_TIMEOUT` | `10.0` | Таймаут HTTP-запросов в секундах. |
| `EDW_HEADLESS` | `0` | Значение `1` скрывает IDE-виджет `edw_analytics_workspace` и UI-метаданные (режим Telegram/чат-ботов). |
| `EDW_MCP_ALLOW_WRITES` | `1` | Значение `0` исключает 4 мутирующих CRUD-тула (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities`) из `tools/list` для строго read-only сессий. |
| `EDW_MCP_PROFILE` | `full` | Ролевая проекция инструментов (`full`, `webmaster`, `journalist`, `analyst`), контролируемая на `tools/list` и `tools/call`. |
| `EDW_MCP_TOOLS_ALLOWLIST` | *(пусто)* | Необязательный явный белый список имён инструментов через запятую. |
| `EDW_MCP_EXTENSIONS` | *(пусто)* | Список доменных Python-пакетов Уровня 2 через запятую (`register_extension` / `register_tools`). |
| `EDW_MCP_CLIENT_NAME` | *(имя хоста)* | Необязательный тег узла для `User-Agent: edw-mcp/0.2.0 (node=<name>)` в серверных журналах аудита. |

---

## Пример конфигурации MCP-клиента (`mcp_config.json`)

```json
{
  "mcpServers": {
    "edw-analytics": {
      "command": "python3",
      "args": ["-m", "edw_mcp.server"],
      "env": {
        "PYTHONPATH": "/opt/django-edw/mcp",
        "EDW_BASE_URL": "https://mdm.example.internal",
        "EDW_USER": "mcp_analyst",
        "EDW_DATA_DIR": "/etc/edw-mcp"
      }
    }
  }
}
```

---

## Запуск тестов

```bash
python3 -m unittest discover -s mcp/tests -p "test_*.py" -v
```
