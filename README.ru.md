# Django EDW (`0.2.0`)

🌐 **[English (README.md)](README.md)** | **Русский**

**Django EDW** — это **семантическое операционно-аналитическое ядро (Operational Semantic MDM & Faceted DataMart Engine) со штатным MCP-контуром для ИИ-агентов («Graft для EDW»)** на стеке **Django 6.1** (совместимо с `Django>=5.2,<6.2`), **Django REST Framework 3.18** и **PostgreSQL**.

В отличие от классических разрозненных архитектур, где транзакционное приложение, поисковый движок и аналитический BI-слой разделены хрупкими ETL-пайплайнами, `django-edw` объединяет их поверх одной базы PostgreSQL в режиме **Zero-ETL**:

1. **Полиморфные мастер-сущности (`Entity`)** — типизированные доменные модели (`django-polymorphic`) с жизненным циклом `django-fsm-2`, связями (`EntityRelation`), динамическими характеристиками/метками и пакетной предзагрузкой атрибутов в REST API без проблемы `N+1`.
2. **Булево дерево классификации (`Term`)** — иерархия MPTT, в которой каждый узел одновременно выступает понятием контролируемого словаря, динамическим UI-фасетом, правилом композиции группы (`OR`, `XOR`, `AND`), аргументом булева отрицания первого класса (`NOT`) или узлом точного сопоставления онтологии (`system_flags.exact_match`).
3. **Декларативные витрины данных (`DataMart`)** — собираемые без SQL проекции из положительных терминов `terms` и исключений `exclude_terms`, которые **одновременно** работают как фасетный веб-интерфейс пользователя, аналитический REST/pivot-эндпоинт и граница безопасности песочницы ИИ-агента (`data_mart_principal_scope`).
4. **Штатный аналитический, управляемый CRUD, нейро-символьный S1 и гибридный RAG MCP-контур (`edw.ai` + `edw.knowledge` + `mcp/edw_mcp/`)** — встроенный движок онтологической классификации и активного дообучения **System-One** ([EagerBeager/laya-edw-s1](https://huggingface.co/EagerBeager/laya-edw-s1) `v0.5.0`, `322M` параметров, `ONNX FP32/INT8`, CPU `p95 ~79 мс` при `0 МБ` GPU VRAM; базовый датасет взят из открытых источников СМИ), онтологический движок **гибридного RAG-поиска знаний (`edw.knowledge`)** (`PostgreSQL 16 FTS` + L2-нормированные `ONNX float16` векторы + `Anchored RRF`) и автономный MCP-сервер со встроенным виджетом **MCP App** (`ui://edw-mcp/analytics.html`) и **16 универсальными инструментами** (7 аналитических read-only + 4 управляемых write-инструмента + 3 нейро-символьных S1-инструмента `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset` + 2 инструмента гибридного RAG-поиска `edw_knowledge_search`, `edw_knowledge_status`), позволяющие исследовать структуру витрин, выполнять булевы выборки, искать фрагменты знаний в рамках онтологий и контуров видимости, считать 2D-кросс-табуляции, мэпить тексты в плоские и многотысячные иерархические онтологии (`flat` / `cascade` / `hybrid_rerank` с парной полярностью `present`/`absent`), маршрутизировать случаи к экспертам (`edw_find_similar`) и дообучать доменные ONNX-модели без сырого SQL и риска утечки ПДн (**экономия ~98.7% токенов контекста**).

---

## Архитектурная схема

```mermaid
flowchart LR
    subgraph PG["PostgreSQL 16 (Единое операционное и аналитическое ядро · Zero-ETL)"]
        E["Полиморфные сущности Entity\n(FSM · Связи · Характеристики)"]
        T["Булево дерево Term (MPTT)\nOR · XOR · AND · NOT · exact_match"]
        DM["Витрины данных DataMart\nterms + exclude_terms"]
        E <--> T
        T --> DM
    end

    subgraph API["Django 6.1 + DRF 3.18 + edw.ai + edw.knowledge (Ядро и политика EDW_REST)"]
        REST["Фасетные списки, управляемый CRUD и Bulk API · /data-marts/ · /terms/ · /entities/"]
        PIVOT["Серверная аналитика и близость · /pivot/ · /facet-counts/ · /similar/"]
        S1["Нейро-символьный ИИ edw.ai · Laya-EDW-S1 ONNX · flat · cascade · hybrid_rerank"]
        RAG["Гибридный RAG знаний edw.knowledge · PG16 FTS + ONNX float16 + Anchored RRF"]
        SCOPE["Zero-Trust хуки, Zero-PII скрабберы и write_backend"]
    end

    subgraph Consumers["Потребители (Люди и ИИ-агенты)"]
        UI["Веб-портал, Modern Admin (S1) и React 18/19 UI"]
        MCP["edw-mcp («Graft для EDW») · 16 базовых тулов (Read + CRUD + S1 + RAG) + MCP App UI"]
        EXT["Доменные расширения Уровня 2 · edw-publisher · GoGen MDM"]
    end

    DM --> SCOPE --> REST & PIVOT & RAG
    E & T --> S1 & RAG --> REST & MCP
    REST & PIVOT --> UI
    REST & PIVOT --> MCP
    MCP <--> EXT
```

---

## Ключевые возможности версии `0.2.0` (`mission/edw-modernize`)

| Подсистема | Реализованные механизмы |
|---|---|
| **Полная булева алгебра на дереве** | Правила папок `OR_RULE`, `XOR_RULE`, `AND_RULE` + булев оператор исключения **`NOT`** первого класса (`SemanticNode('not')` → единый анти-джойн `NOT EXISTS` по закону де Моргана). Поддерживаются `DataMart.exclude_terms`, `?exclude_terms=`, знаковые `?terms=51,-52` и защита от комбинаторного взрыва КНФ `EDW_SEMANTIC_FILTER['cnf_limit']` (`16`). |
| **Точное сопоставление для DAG-онтологий (`exact_match`)** | Системный флаг `BaseTerm.SYSTEM_FLAGS.exact_match` отключает авторасширение поддерева на специальных ветках — это позволяет сочетать восходящее замыкание положительных признаков с нисходящим замыканием подтверждённых отрицаний в глубоких DAG-графах (например, HPO). |
| **Серверная аналитика без SQL** | Эндпоинты `GET /edw/api/entities/pivot/` и `/edw/api/data-marts/<pk>/entities/pivot/` строят 1D- и 2D-кросс-табуляции (`rows × cols`) с автоматической разметкой семантики осей (`mutually_exclusive` для `XOR` vs `overlapping` для `OR`), подсчётом `unassigned`, краевых уникальных итогов и `total_distinct_entities`. `GET .../entities/facet-counts/` возвращает иерархическую карту фасетов со счётчиками. Оба маршрута прозрачно поддерживают группировку `?group_by=<mode>&alike=<id>`. |
| **Декларативная группировка сущностей и drill-down (`group_by` / `alike`)** | Реализованные на чистом Django 5.2 / 6.1 ORM методы `EntityQuerySet.group_by(*fields)` и `alike(pk, *fields)` с защитой пустых ключей от склейки (`__singleton__:<pk>`), детерминированным выбором представителя по приоритету (`_group_rep_priority`), декларативным словарём `RESTMeta.group_by_modes` (`?group_by=<mode>&alike=<id>&ordering=-group_size`), хуком `prepare_group_by_queryset` и полями `group_size` / `alike` / `get_group_extra()` в сериализаторе. |
| **Гибридное семантическое сходство и маршрутизация (`semantic_similar` / `/similar/`)** | Объединяет жёсткие булевы границы витрин (`AND`/`OR`/`XOR`/`NOT`) с нечёткой метрикой информационного веса терминов `IC(t)` по MPTT-дереву и DAG-онтологиям (асимметричный Tversky-IC + жадное 1-к-1 выравнивание по Лину через MICA + виртуальные таксономические слоты связей `EntityRelation` через `similarity_relation_terms` + поосевое ограничение избыточных признаков `axis_scoped_excess` + мультипликативное покрытие независимых `AND`-осей + штрафы за конфликты `XOR` / полярности). Поддерживает режимы `mode="similarity"` ($\theta=0.75$, Phenomizer / поиск похожих случаев), `mode="routing"` ($\theta=1.0$, сценарий Джинн — подбор наиболее подходящего исполнителя/эксперта без штрафа за широту портфеля компетенций; исторический `get_similar` делегирует сюда с `DeprecationWarning`) и `mode="symmetric"` ($\theta=0.50$) с развёрнутой карточкой эталона `source_entity` и полной расшифровкой совпадений (`exact_matches`, `generalized_matches`, `missing_terms`, `xor_conflicts`). |
| **Оптимизация под PostgreSQL 16 и опциональный Rust/PyO3-ускоритель (`edw_accel 0.3.0`)** | Проверено бенчмарками на **1 000 000 сущностей / 7,64–7,7 млн связей** в PostgreSQL 16 и на живом клиническом стенде (**21 262 пациента / 4 648 терминов HPO и нозологий**): расчёт активных фасетов за один `SELECT DISTINCT` (`2.7 с → ~0.15–0.20 с`), сложный профиль `OR поверх AND` (`4.8 с → ~0.43 с`), однопроходная битовая агрегация `4×62-bit BIGINT BIT_OR` в `/entities/facet-counts/` (`875 мс / 7,4 МБ disk spill → 293 мс / 0 кБ disk spill`), поуровневый BFS в `/terms/tree/` (`1 266 мс → 77,3 мс`, **`16,4×`**), плоские узлы `_AttrTermNode` и процессный кэш `BaseTerm.cached_decompress` без распаковки `BitHandler`/`gettext_lazy` из Redis (**`7×`** снижение нагрузки Python CPU на списках сущностей) и предзагрузка дерева S1 до `16 384` узлов. Базовый пакет `django-edw` остаётся 100 % pure-Python (`py3-none-any`), а при установке опционального бинарного колеса **`edw-accel` (`rust/edw-core-rs/`, `PyO3 abi3-py312` + `rayon`)** автоматически включаются GIL-free ядра: DAG-индекс `TermICIndex` (`>400×` ускорение Phase-2, **`20,7×`** end-to-end `/entities/similar/` `3 067 мс → 147,9 мс`, матрица когорты `score_cohort_topk_matrix` со скоростью `1 167 объектов/с`), резидентный `float16` SIMD-индекс `Float16VectorIndex` для `edw.knowledge` (**`257×`** на `20 000×1024d` векторах за `3,1 мс`, `0 МБ` трафика TOAST `BYTEA` из БД на запрос и `10 000`-объектный `top_crosslink_pairs`) и однопроходный Aho-Corasick автоперелинковщик HTML `SurfaceAutolinker` (**`2 123×`** по каталогу из `10 000+` заголовков) с прозрачным Python-фолбэком. |
| **Zero-Trust политика `EDW_REST`, управляемый CRUD и безопасность Bulk API** | Централизованная настройка `EDW_REST` (`read_only`, `resource_read_only`, `resource_permission_classes`, `write_backend`, `enable_auth_urls`, `enable_rebuild_urls`, `allowed_entity_models`, `entity_queryset_filter`, `term_queryset_filter`, `data_mart_queryset_filter`, `data_mart_principal_scope`, хуки `similarity_*`), `EdwBulkSafeMetadata` для HTML-форм записи DRF Browsable API, запись `exclude_terms` / `relations_spec` в витринах, поддержка `UNAUTHENTICATED_USER = None`, работа под least-privilege ролями БД и защита массовых операций `R1–R5` (**204** обязательных runtime-теста безопасности). |
| **Двухрежимное прикрепление файлов и изображений к `Entity`** | Хранение `BaseEntityFile` и `BaseEntityImage` на файловой системе / внешнем томе через `django-filer` (без BLOB-раздувания БД) под управлением `EDW_REST["attachments_access_mode"]`: `'public'` (прямые ссылки статики/CDN), `'protected'` (`is_public=False`, закрытое хранилище вне `/media/`, скрытие путей, потоковая отдача `/download/?inline=1` или `X-Accel-Redirect` строго через `entity_queryset_filter` с заголовками `nosniff`, `private, no-store`, `CSP`) и `'hybrid'` (`entity.get_attachment_is_public()`), а также проверка magic-сигнатур, контейнеров Word/ODT (`.docx` / `.odt`), безопасный текстовый `/preview/`, ограниченное по времени удаление ошибочно загруженного файла (`attachments_delete_grace_seconds`) и физическая очистка осиротевших файлов (`attachments_cleanup_orphan_files_on_delete`). |
| **Модернизированный фасетный рубрикатор React 18/19, Zero-FOUC `edw.min.css` и доступность WCAG 2.2 AA** | Единое 5-состояний булево дерево фасетов для `OR` и `XOR`: явный выбор (`[✓]` залитый квадрат `--edw-accent` для `OR`, `(•)` залитый круг `--edw-accent` для `XOR` / «Все»), активный предок по стволу (`[v]`), единый спокойный маркер участия в отборе (`[▪]` / `(•)` `#9fb0bc` у всех неисключённых терминов группы до сужения положительным выбором и у потомков выбранного узла при наличии реальных совпадений `rils`, с автоматическим снятием на узлах с `0` записей `.is-dimmed` и отсечённых соседях) и оператор исключения `NOT` первого класса (кнопка `[−]` и `Alt+клик` как на `OR`-, так и на `XOR`-фасетах со сбросом положительного выбора в `XOR`-группе при поддержке множественных исключений и чипами полярности `.dm-active-bar`). Включает автоскрытие строки «Поиск по рубрикам…» при числе выбираемых видимых терминов `<= 10` (`FACET_SEARCH_MIN_TERMS = 10`, управление через `data-facet-search="always" \| "off"`), нелинейный хронологический фильтр дат `DateRangeFilter` (`data-date-filter="auto" \| "sidebar" \| "toolbar" \| "off"`, чипы годов, гистограмма плотности, `date_from`/`date_to` в URL-хэше), предсобранную таблицу стилей `edw/css/edw.min.css` (`data-edw-stylesheet`) с CSS-переменными `--edw-*` и поддержкой контрастных схем ГОСТ Р 52872 (`wb`), полную семантику WAI-ARIA 1.2 (`role="checkbox"` / `role="radio"`, `aria-checked="mixed"`, клавиатурные списки `role="listbox"`), сенсорные зоны `24×24px`, `prefers-reduced-motion: reduce` и поддержку светлой/тёмной темы Django 5/6 Admin. |
| **Нейро-символьный движок `edw.ai` (`System-One` / `Laya ONNX`)** | Доменно-агностичное ядро мэппинга свободных текстов и карточек `Entity` на булевы деревья `Term` ([EagerBeager/laya-edw-s1](https://huggingface.co/EagerBeager/laya-edw-s1)): три стратегии компиляции онтологий — **`flat`** (`XOR -> choice`, `OR -> noul`/`choice_multi`), **`cascade`** (нисходящий MPTT beam-обход $O(\text{depth} \times \text{beam\_width})$ для деревьев из $10^2$–$10^4$ узлов) и **`hybrid_rerank`** (двуязычный FTS/лексический отбор кандидатов `recall_provider` + 4-классовая верификация полярности `present` / `absent -> negation_root` / `family_or_history` / `not_applicable` + `normalize_mptt_specificity`). Включает сменные Zero-PII скрабберы (`BaseScrubber`), цепочку бэкендов (`pull_worker`, `laya_onnx`, `laya_http`, `jev`, `stub`) с эскалацией неуверенности (`uncertainty_threshold`), доменную политику пропуска выводимых ветвей (`root_skip_resolver`: S1 не угадывает то, что проект выводит детерминированно, например клинические разделы из словарного диагноза), раздельные поля `neural_p` / `lexical_prior` рядом с итоговым `confidence` каждой подсказки, TTL-очистку обезличенных полезных нагрузок очереди (`job_retention_hours`, `manage.py edw_ai_purge_jobs`), автономный пулл-воркер без входящих портов (`edw-ai-worker --hf-repo EagerBeager/laya-edw-s1 --token-file … --ca-cert …`), изолированный тренер дистилляции (`edw-distill-trainer`), реестр моделей `BaseAIModelArtifact` с профилями шлюза регрессии (`GateProfile`: `taxonomy_core`, `clinical_mdm`, кастомные профили) и атомарным `Double-Buffer Hot-Swap < 1 с`, 1-клик кнопку `✨ Авторазметка ИИ (S1)` и пакетный экшен в `ModernEntityAdmin`, CLI `manage.py edw_autotag_s1` и эндпоинты `/edw/api/ai/*`. |
| **Онтологический гибридный RAG-поиск знаний (`edw.knowledge`)** | Переиспользуемый Zero-ETL движок гибридного поиска поверх PostgreSQL 16 (`tsvector` FTS + опциональный `pg_trgm` + L2-нормированные плотные `float16` векторы в `bytea` с векторизованным скалярным произведением NumPy SIMD или автоопределением `pgvector` HNSW + **Anchored Reciprocal Rank Fusion** с адаптивной отсечкой шумового хвоста `>= 55 %`). Поставляет две абстрактные базовые модели — `BaseKnowledgeChunk` (`SearchVectorField` + `GinIndex`) и `BaseKnowledgeChunkCore` (строго скалярные колонки кучи + функциональный `pg_catalog` GIN `tsvector`-хелпер `functional_fts_tsvector_sql` для контуров без сторонних расширений `pg_extension`) — сменные построители чанков `ChunkBuilder` и скрабберы `Zero-PII`, предфильтрацию по `DataMart`, `Term`, булеву исключению `NOT` (`exclude_terms`), контурам видимости `visibility_scope` и клинической полярности (`exclude_negated`), экстрактивную выжимку `answer_capsule`, 4-уровневую цепочку эмбеддеров `embedding_chain` (`http` через `python -m edw.knowledge.serve`, `local_onnx`, исходящий `pull_worker` через `edw-ai-worker --embed-model-dir …` с автовыбором `FP16` на ARM64 и `INT8` на x86_64 для `Qwen3-Embedding-0.6B-ONNX` `1024d` / `multilingual-e5-small` `384d`, а также лексический `noop`), команду `manage.py rebuild_knowledge_index` и эндпоинты `/edw/api/knowledge/{search,status}/`. |
| **ИИ-контур «Graft для EDW» (`edw_mcp`)** | Пакет `mcp/edw_mcp/` предоставляет **16 базовых инструментов**: 7 аналитических read-инструментов (`edw_list_datamarts`, `edw_datamart_map`, `edw_search_terms`, `edw_query_entities`, `edw_find_similar`, `edw_pivot`, `edw_analytics_workspace`) + 4 управляемых CRUD-инструмента (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities`, переключатель `EDW_MCP_ALLOW_WRITES`) + 3 инструмента нейро-символьного сопроцессора S1 (`edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset`) + 2 инструмента гибридного RAG-поиска (`edw_knowledge_search`, `edw_knowledge_status`), интерактивный UI-ресурс `ui://edw-mcp/analytics.html`, headless-режим (`EDW_HEADLESS=1`), ролевые профили `EDW_MCP_PROFILE`, телеметрию экономии токенов и доменные плагины Уровня 2 (`EDW_MCP_EXTENSIONS`). |

---

## Применимость и позиционирование среди open-source систем

`django-edw` — это **не** колоночное аналитическое хранилище больших данных (`ClickHouse`, `Greenplum`) и **не** простая библиотека плоских тегов (`django-taggit`). Система закрывает нишу на стыке **операционного MDM/НСИ**, **онтологических конструкторов когорт** и **семантических прослоек для ИИ-агентов**:

| Класс систем и примеры | В чём выигрывает `django-edw` | Когда альтернатива подходит лучше |
|---|---|---|
| **Клинические когортные хранилища** (`i2b2`, `OHDSI OMOP + ATLAS`, `CSIRO Pathling`) | **Единство транзакционного и аналитического контуров (Zero-ETL)**: живой приём данных, FSM-процессы, рабочее место специалиста и аналитические витрины работают на одном компактном узле PostgreSQL (~600 МБ RAM, без JVM, Spark и многогигабайтных словарей Athena). Алгебра `OR/XOR/AND/NOT` + `exact_match` сворачивает DAG из 37 тыс. рёбер (HPO) за миллисекунды. | Темпоральные последовательности событий (*«событие А произошло минимум за 180 дней до события Б»*) на федеративных выборках `10⁷–10⁸` ЭМК-записей (`OMOP ATLAS`, `Pathling` поверх Spark). |
| **Научные реестры и платформы биобанков** (`MOLGENIS EMX2`) | Гибкая доменная логика на Python/Django ORM, конечные автоматы `django-fsm-2`, булево дерево фасетов с динамическим расчётом достижимых подмножеств и готовый Zero-PII MCP-сервер (`edw_mcp`). | Быстрая автогенерация табличных реестров и форм ввода по CSV/EMX2-схемам без разработки Python-моделей. |
| **Headless BI и MCP-семантические слои** (`Wren AI`, `Cube Core`) | Нативная работа с глубокими иерархиями/DAG, различение `XOR` и `OR` осей, готовые веб-витрины для людей одновременно с MCP и изоляция витрин для сервисных принципалов (`data_mart_principal_scope`). | Классическая плоская BI-аналитика (выручка, заказы, регионы) и предрасчитанные кубы поверх облачных DWH. |
| **Корпоративные PIM / MDM** (`Pimcore`, `OpenDXP`) | Экосистема Python 3.12 / Django 6.1, открытая лицензия BSD-3-Clause, встроенный аналитический `/pivot/` API и нативная готовность к ИИ-агентам. | Коробочные e-commerce CMS/DAM-комбайны на стеке PHP/MySQL. |

### Целевой масштаб и честные архитектурные границы
- **Оптимальный масштаб**: **`10³ – 10⁶` сущностей** (до `~10⁷` связей `entity_terms`) на PostgreSQL 15/16 — корпоративные системы MDM/НСИ, клинико-генетические и научные реестры, биобанки, сложные инженерные и B2B-каталоги, мультиролевые аналитические порталы.
- **Измеренная эффективность для ИИ**: на серии из 9 эталонных аналитических задач по реальному клинико-генетическому реестру (736 пациентов, DAG онтологии HPO на 37 тыс. рёбер) двухуровневый контур `edw_mcp` + доменное расширение сжал **416 эквивалентных REST-запросов (`341 944` токена)** в **9 вызовов MCP (`4 280` токенов)** — **экономия 98.7% контекстного окна** при **0 раскрытых записей ПДн**.
- **Где НЕ следует применять базовый `django-edw` в одиночку**:
  - потоковая логовая телеметрия и колоночные OLAP-сканы на `10⁸+` строк (используйте `ClickHouse` или `DuckDB`);
  - сложная интервально-временна́я логика последовательностей событий в базовом фильтре (реализуется целевыми эндпоинтами расширения Уровня 2).

---

## Краткие примеры использования

### 1. Булевы выборки (`OR` / `XOR` / `AND` + `NOT`) в REST API

```http
# Включить объекты ветки 51 (вместе с активными потомками),
# исключив поддеревья 221 и 223 одним анти-джойном NOT EXISTS:
GET /edw/api/data-marts/cohort-registry/entities/?terms=51,-221,-223

# Эквивалентная явная запись параметра исключений:
GET /edw/api/data-marts/cohort-registry/entities/?terms=51&exclude_terms=221,223

# Схлопнуть повторные визиты или семейные трио по декларативному режиму group_by,
# а затем раскрыть всех участников группы представителя 42 через alike:
GET /edw/api/data-marts/cohort-registry/entities/?group_by=family&ordering=-group_size
GET /edw/api/data-marts/cohort-registry/entities/?group_by=family&alike=42
```

### 2. Серверная 2D-кросс-табуляция (`pivot`) без SQL

```http
GET /edw/api/data-marts/cohort-registry/entities/pivot/?rows=clinical-sections&cols=inheritance&exclude_terms=1042&top_n=20
```

Возвращает матрицу уникальных пересечений, `row_totals`, `col_totals`, `unassigned`, `total_distinct_entities` и явную метку `bucket_semantics` по каждой оси (`"overlapping"` для `OR`-групп, защищающую клиента и LLM от ошибочного суммирования пересекающихся долей до 100%, против `"mutually_exclusive"` для `XOR`-групп).

### 2б. Гибридный поиск похожих объектов и маршрутизация к эксперту (`similar`)

```http
# Топ-10 фенотипически / семантически похожих объектов к записи 142 (Tversky-IC θ=0.75 + Lin MICA)
# с жёстким отсечением противоречий по XOR-осям и исключённым признакам:
GET /edw/api/data-marts/cohort-registry/entities/similar/?similar_to=142&mode=similarity&strict_xor=true&limit=10

# Маршрутизация сложного случая (или явного набора признаков) к наиболее подходящему исполнителю/специалисту (θ=1.0):
GET /edw/api/data-marts/expert-profiles/entities/similar/?similar_to=142&mode=routing&limit=5
```

### 3. Zero-Trust настройка `EDW_REST` и песочница ИИ-агента

```python
# settings.py
EDW_REST = {
    "read_only": False,
    "resource_read_only": {"data_mart": False, "term": False, "entity": False},
    # Необязательный управляемый бэкенд записи (например, SECURITY DEFINER RPC в PostgreSQL):
    "write_backend": "myapp.edw_crud.ManagedEdwWriteBackend",
    "enable_auth_urls": False,
    "enable_rebuild_urls": False,
    "allowed_entity_models": ("patient", "clinicalcase"),
    "entity_queryset_filter": "myapp.edw_policy.filter_entities",
    "term_queryset_filter": "myapp.edw_policy.filter_terms",
    "data_mart_queryset_filter": "myapp.edw_policy.filter_datamarts",
    # Ограничивает сервисного ИИ-принципала явным allow-списком витрин,
    # не скрывая эти витрины от обычных пользователей:
    "data_mart_principal_scope": "myapp.edw_policy.scope_agent_datamarts",
    # Необязательно: включить семантические связи EntityRelation (например, диагнозы)
    # в расчёт IC как виртуальные таксономические слоты в /entities/similar/:
    "similarity_relation_terms": ("diagnosed-disease",),
    # Двухрежимные вложения EntityFile / EntityImage ('public' | 'protected' | 'hybrid'):
    "attachments_access_mode": "protected",
    "attachments_use_folders": False,
    "attachments_max_upload_bytes": 20 * 1024 * 1024,
    "attachments_allowed_extensions": (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".docx", ".odt"),
    "attachments_delete_grace_seconds": 900,
    "attachments_cleanup_orphan_files_on_delete": True,
}
```

### 4. Запуск аналитического MCP-сервера (`edw-mcp`)

```bash
EDW_BASE_URL=https://mdm.example.internal \
EDW_USER=mcp_analyst \
EDW_KEYCHAIN_SERVICE=edw-mcp \
python -m edw_mcp.server --extensions mydomain_mcp
```

Во всех инструментах `edw_mcp` (`edw_datamart_map`, `edw_query_entities`, `edw_pivot`) любой `slug`, `path` или `id` термина можно инвертировать префиксом `!` или `-` (например: `terms=["neurodevelopmental", "!hp-0001250"]` или `exclude_terms=["kin-proband"]`), а также агрегировать и раскрывать группы объектов через `group_by` / `alike` (и `expand_group_by` в `edw_tag_entities` для пакетной разметки всей семьи или серии приёмов по ID одного представителя).

---

## Навигация по документации

| Раздел | Русский | English |
|---|---|---|
| **Архитектура, бенчмарки PostgreSQL и сравнение с open-source аналогами** | [docs/ru/architecture-and-applicability.md](docs/ru/architecture-and-applicability.md) | [docs/en/architecture-and-applicability.md](docs/en/architecture-and-applicability.md) |
| **Булева семантическая алгебра (`OR/XOR/AND/NOT`, `exact_match`) и витрины `DataMart`** | [docs/ru/semantic-algebra-and-datamarts.md](docs/ru/semantic-algebra-and-datamarts.md) | [docs/en/semantic-algebra-and-datamarts.md](docs/en/semantic-algebra-and-datamarts.md) |
| **Аналитический REST API (`pivot`, `facet-counts`), политика `EDW_REST` и Bulk-безопасность** | [docs/ru/rest-analytics-and-security.md](docs/ru/rest-analytics-and-security.md) | [docs/en/rest-analytics-and-security.md](docs/en/rest-analytics-and-security.md) |
| **ИИ / MCP-контур «Graft для EDW» (`edw_mcp` и `EDW_MCP_EXTENSIONS`)** | [docs/ru/mcp-graft-for-edw.md](docs/ru/mcp-graft-for-edw.md) · [mcp/README.ru.md](mcp/README.ru.md) | [docs/en/mcp-graft-for-edw.md](docs/en/mcp-graft-for-edw.md) · [mcp/README.md](mcp/README.md) |
| **Прикладные паттерны и кейсы (MDM/каталоги, биоинформатика/HPO, Zero-PII ИИ)** | [docs/ru/use-cases.md](docs/ru/use-cases.md) · [docs/edw_bioinformatics_overview.md](docs/edw_bioinformatics_overview.md) | [docs/en/use-cases.md](docs/en/use-cases.md) |
| **Опциональный нативный Rust / PyO3 ускоритель (`edw_accel 0.3.0`)** | [rust/edw-core-rs/README.md](rust/edw-core-rs/README.md) | [rust/edw-core-rs/README.md](rust/edw-core-rs/README.md) |
| **Sphinx-оглавление и сборка фронтенда** | [docs/index.rst](docs/index.rst) · [frontend/docs/readme.txt](frontend/docs/readme.txt) | [docs/index.rst](docs/index.rst) · [frontend/docs/readme.txt](frontend/docs/readme.txt) |

---

## Проверенная матрица окружения, изолированная установка и provenance

- **Зафиксированная матрица runtime-проверки**: **CPython 3.12.3 · Django 6.1.4 (объявленный диапазон `Django>=5.2,<6.2`) · Django REST Framework 3.18.3**, пакет массовых операций [InfLabs `djangorestframework-bulk` `0.3.0a2`](https://github.com/infolabs/django-rest-framework-bulk/tree/1c38f85f80d857cc5c8ce311e4bbe718acb46955) (точный коммит `1c38f85f80d857cc5c8ce311e4bbe718acb46955`, не публичный PyPI `0.2.1`).
- **Канонический путь воспроизводимой сборки и изолированной проверки**: **[INSTALL.md](INSTALL.md)** (`scripts/check_safety.sh` + `scripts/check_clean_source.py`). Сборка выполняется офлайн из проверенного wheelhouse и закреплённого React 18 frontend-бандла (`scripts/safety-inputs.json`), дважды пересобирает wheel для сверки SHA-256 и `RECORD`, проверяет отсутствие миграционного дрейфа и прогоняет **204 обязательных runtime-теста безопасности** (`runtime_tests/` + `runtime_tests_safety_alias/` + `runtime_tests_attachments/`).
- **Статический анализ и инструментарий разработки (Astral `uv` + `Ruff` + `ty`)**:
  - В `pyproject.toml` объявлена группа разработки PEP 735 `[dependency-groups]` `dev` (`ruff`, `ty`, `django-stubs`, `djangorestframework-stubs`, `pytest`, `pytest-django`), не попадающая в runtime-зависимости собираемого `wheel` и дополняющая (но не заменяющая) офлайн-шлюз приёмки [INSTALL.md](INSTALL.md).
  - `ruff.toml` проверяет высокосигнальные классы дефектов (`E9`, `F6`, `F7`, `F811/F821/F822/F823`, `flake8-bugbear` `B006/B007/B012/B020/B023/B025/B026`, явный `Optional` по PEP 484 `RUF013`).
  - `ty.toml` задаёт зональную статическую проверку типов на базе Astral `ty`: строгий контроль контрактов ИИ/RAG/MCP-слоя `mcp/edw_mcp/`, `backend/edw/ai/` и чистых примитивов `backend/edw/knowledge/` (Зона A), проверку REST/views/admin/signals/search (Зона B) и `if TYPE_CHECKING:` типизацию отложенной материализации ORM в `backend/edw/models/` и `edw/deferred.py` (Зона C).
  ```bash
  uv sync --group dev
  uvx ruff check --no-cache .
  uv run ty check
  ```
- **Границы библиотечного контура**:
  - `django-edw` является встраиваемым библиотечным ядром (только пакет `edw`), а не готовым коробочным приложением Service Desk.
  - Опциональные extras в `pyproject.toml` (`admin`, `task`, `geo`) не входят в обязательный runtime-gate и требуют отдельной приёмки при подключении в конечном проекте.
  - Устаревшие демо-приложения, заброшенные прослойки (`six`, `djangorestframework-filters`, `djangorestframework-recursive`, `django-salmonella`, `pytils`, `simplejson`, `haystack`), контур Webpack 4 и неподдерживаемые пакеты аутентификации (`email_auth`, `social_extra`) удалены из рабочего дерева ([docs/legacy-cleanup/README.md](docs/legacy-cleanup/README.md)). Исторические пакеты свидетельств [docs/neural-analysis/README.md](docs/neural-analysis/README.md), `docs/legacy-cleanup/`, `docs/_build/` и корневые `edw-*-report.json` сохранены без изменений как архив provenance.

---

## Лицензия

Распространяется на условиях [BSD-3-Clause](LICENSE.txt).
