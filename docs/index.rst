.. Django EDW documentation master file

====================================================
Django EDW Documentation / Документация Django EDW
====================================================

.. important::

   **Canonical Isolated Build & Verification / Каноническая установка и проверка:**
   Единственный актуальный путь изолированной сборки wheel и запуска 204 обязательных
   проверок safety gate на матрице Python 3.12 / Django 5.2–6.1 описан в корневом ``INSTALL.md``.
   The canonical offline wheel build and 204-case safety gate procedure for the Python 3.12 /
   Django 5.2–6.1 matrix is documented in the root ``INSTALL.md``. Pre-built files under ``docs/_build/``
   are preserved strictly as historical snapshots.

Overview / Обзор
================

**Django EDW (0.2.0)** — это семантическое операционно-аналитическое ядро
(**Operational Semantic MDM, Faceted DataMart Engine & Native MCP Layer**) для
**Django 5.2–6.1**, **DRF 3.18** и **PostgreSQL 16**:

- **Entity** — полиморфные мастер-сущности с состояниями ``django-fsm-2``, графом связей
  ``EntityRelation``, вложениями ``EntityFile`` / ``EntityImage`` и пакетной предзагрузкой характеристик без ``N+1``.
- **Term** — булево дерево классификации MPTT с правилами групп ``OR`` / ``XOR`` / ``AND``,
  оператором исключения первого класса ``NOT`` (``SemanticNode('not')`` → ``NOT EXISTS``)
  и системным флагом ``exact_match`` для асимметричных DAG-онтологий.
- **DataMart** — декларативные витрины данных (``terms`` + ``exclude_terms``), работающие
  одновременно как веб-интерфейс (React 18/19 рубрикатор с 5-состояний булевой семантикой ``OR/XOR/NOT``,
  автоскрытием поиска при ``<= 10`` терминах, хронологическим слайдером ``DateRangeFilter``, Zero-FOUC
  таблицей стилей ``edw/css/edw.min.css`` и доступностью WCAG 2.2 AA), аналитический REST API
  (``/pivot/``, ``/facet-counts/``, ``/similar/``) и граница песочницы ИИ-агента
  (``EDW_REST['data_mart_principal_scope']``).
- **edw.ai ("System-One")** — штатный нейро-символический сопроцессор онтологической классификации,
  маршрутизации и дистилляции ``Laya ONNX`` с гарантией ``Zero-PII``.
- **edw.knowledge ("Hybrid RAG")** — переиспользуемый движок онтологического гибридного поиска
  (``PostgreSQL 16 FTS`` + ``ONNX float16`` эмбеддинги + ``Anchored RRF``) с булевой предфильтрацией по витринам и терминам.
- **edw-mcp ("Graft for EDW")** — штатный аналитический, CRUD-, S1- и RAG-сервер MCP (``mcp/edw_mcp/``, 16 базовых инструментов)
  с интерактивным виджетом ``ui://edw-mcp/analytics.html``, телеметрией экономии токенов
  и плагинным механизмом доменных расширений ``EDW_MCP_EXTENSIONS``.
- **Astral Static Quality Gate (uv + Ruff + ty)** — декларативная статическая верификация кода и типов
  (``ruff.toml``, ``ty.toml`` и PEP 735 ``[dependency-groups]`` в ``pyproject.toml``: ``uvx ruff check --no-cache .`` и ``uv run ty check``)
  в дополнение к офлайн-шлюзу ``INSTALL.md``.

Guides (English)
================

- ``README.md`` — Root architectural overview, quick-start API examples, and matrix boundaries.
- ``docs/en/architecture-and-applicability.md`` — Zero-ETL architecture, 1M-entity PostgreSQL benchmarks, and open-source comparison (``i2b2``, ``OMOP``, ``MOLGENIS``, ``Pathling``, ``Wren/Cube``, ``Pimcore``).
- ``docs/en/semantic-algebra-and-datamarts.md`` — Boolean tree algebra (``OR/XOR/AND/NOT``), ``exact_match`` DAG projection pattern, and ``DataMart`` modeling.
- ``docs/en/rest-analytics-and-security.md`` — ``/pivot/`` and ``/facet-counts/`` reference, ``EDW_REST`` zero-trust configuration, and ``R1–R5`` bulk safety guarantees.
- ``docs/en/mcp-graft-for-edw.md`` & ``mcp/README.md`` — Native MCP server, interactive UI resource, token-savings telemetry, and Tier-2 extensions.
- ``docs/en/use-cases.md`` — Enterprise MDM/B2B catalogs, clinical genetics & HPO biobanks, and Zero-PII AI benchmarks (98.7% token reduction).

Руководства (Русский)
=====================

- ``README.ru.md`` — Корневой обзор архитектуры, быстрые примеры API и границы применимости.
- ``docs/ru/architecture-and-applicability.md`` — Архитектура Zero-ETL, бенчмарки PostgreSQL на 1 млн сущностей и сравнение с open-source аналогами.
- ``docs/ru/semantic-algebra-and-datamarts.md`` — Булева алгебра дерева терминов (``OR/XOR/AND/NOT``), флаг ``exact_match`` для DAG-онтологий и проектирование витрин ``DataMart``.
- ``docs/ru/rest-analytics-and-security.md`` — Справочник ``/pivot/`` и ``/facet-counts/``, Zero-Trust настройки ``EDW_REST`` и гарантии безопасности массовых операций ``R1–R5``.
- ``docs/ru/mcp-graft-for-edw.md`` и ``mcp/README.ru.md`` — Аналитический MCP-контур «Graft для EDW», виджет MCP App, телеметрия и расширения ``EDW_MCP_EXTENSIONS``.
- ``docs/ru/use-cases.md`` и ``docs/edw_bioinformatics_overview.md`` — Практические кейсы (MDM/каталоги, клиническая генетика и биобанки HPO, Zero-PII ИИ-аналитика).
