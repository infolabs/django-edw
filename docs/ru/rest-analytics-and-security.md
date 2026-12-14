# Аналитический REST API (`pivot`, `facet-counts`), политика `EDW_REST` и безопасность Bulk API

🌐 **[English](../en/rest-analytics-and-security.md)** | **Русский** · [К корневому README](../../README.ru.md)

---

## 1. Серверные аналитические эндпоинты

В `django-edw 0.2.0` в `EntityViewSet` встроены серверные аналитические действия, выполняющие агрегацию непосредственно в PostgreSQL поверх отфильтрованного `QuerySet` (с автоматическим учётом `DataMart.terms`, `DataMart.exclude_terms`, `?terms=`, `?exclude_terms=`, `?search=` и всех хуков безопасности `EDW_REST`).

### 1.1. Одномерная и двумерная кросс-табуляция (`pivot`)

- **Маршруты**:
  - `GET /edw/api/entities/pivot/`
  - `GET /edw/api/data-marts/<pk_или_slug>/entities/pivot/`
- **Параметры запроса**:
  - `rows` *(обязательный)* — ID, `slug` или `path` родительского термина, прямые потомки которого образуют строки матрицы;
  - `cols` *(необязательный)* — ID, `slug` или `path` родительского термина для столбцов (если не указан — возвращается одномерное распределение);
  - `terms` / `exclude_terms` / `search` / `group_by` / `alike` — предфильтры и режимы дедупликации выборки перед расчётом матрицы;
  - `top_n` *(int, по умолчанию `30`, диапазон `1..200`)* — лимит корзин по каждой оси;
  - `include_empty` *(bool, по умолчанию `false`)* — включать ли корзины с нулевым числом объектов;
  - `order` *(`"auto"` | `"count"` | `"tree"`, по умолчанию `"auto"`)* — в режиме `"auto"` для `XOR`-осей сохраняется естественный порядок дерева MPTT (например, возрастные интервалы), а `OR`-оси сортируются по убыванию частоты.

- **Структура ответа**:
  ```json
  {
    "total_distinct_entities": 474,
    "rows_axis": {
      "id": 50,
      "slug": "clinical-sections",
      "path": "clinical-sections",
      "name": "Клинические разделы",
      "semantic_rule": "OR",
      "bucket_semantics": "overlapping",
      "total_children_count": 12,
      "truncated_children_count": 0,
      "expanded_terms_count": 12
    },
    "cols_axis": {
      "id": 80,
      "slug": "inheritance",
      "path": "inheritance",
      "name": "Тип наследования",
      "semantic_rule": "XOR",
      "bucket_semantics": "mutually_exclusive"
    },
    "rows": [{"id": 51, "slug": "epilepsy", "name": "Эпилепсия"}],
    "cols": [{"id": 81, "slug": "ad", "name": "Аутосомно-доминантный"}],
    "matrix": [[7]],
    "row_totals": [74],
    "col_totals": [112],
    "unassigned": {"rows": 18, "cols": 295}
  }
  ```
- **Зачем нужна метка `bucket_semantics`**: На оси с правилом `OR_RULE` (`"overlapping"`) один объект может обоснованно входить сразу в несколько строк. Значения `row_totals` и `total_distinct_entities` считаются через `COUNT(DISTINCT entity_id)`, а явный флаг `"overlapping"` предупреждает дашборды и LLM-агентов, что доли строк пересекаются и их нельзя наивно складывать до `100%`.

### 1.2. Серверная карта фасетов со счётчиками (`facet-counts`)

- **Маршруты**:
  - `GET /edw/api/entities/facet-counts/`
  - `GET /edw/api/data-marts/<pk_или_slug>/entities/facet-counts/`
- **Параметры запроса**:
  - `parent` *(необязательный)* — корень интересующего поддерева (`id`, `slug` или `path`);
  - `max_depth` *(int, по умолчанию `2`, диапазон `1..4`)* — глубина обхода от корня/родителя;
  - `branch_limit` *(int, по умолчанию `25`, диапазон `1..100`)* — максимум дочерних узлов на ветку (остаток указывается в `truncated_children_count`);
  - `include_empty` *(bool, по умолчанию `false`)* — возвращать ли пустые узлы;
  - `scope` *(`"authorized"` | `"datamart"`, по умолчанию `"authorized"`)* — `"datamart"` ограничивает верхние ветки списком `DataMart.terms`, а `"authorized"` открывает все разрешённые `term_queryset_filter` справочники поверх популяции данной витрины;
  - `group_by` / `alike` *(необязательные)* — пересчитывают счётчики фасетов по уникальным представителям групп (например, уникальным пациентам или семьям).

### 1.3. Декларативная группировка сущностей и drill-down (`group_by` и `alike`)

Модели `Entity` объявляют поддерживаемые режимы группировки в `RESTMeta.group_by_modes` (а при необходимости динамических вычисляемых ключей и ранжирования представителя `_group_rep_priority` переопределяют хук `prepare_group_by_queryset(queryset, mode, request=None)`):

```python
class Patient(Entity):
    class RESTMeta:
        group_by_modes = {
            "none": {"label": "Все пациенты", "fields": ()},
            "family": {"label": "По семье (трио)", "fields": ("_family_group_key",)},
        }
        default_group_by_mode = "none"
```

- **Гарантии ORM (`EntityQuerySet.group_by` и `alike`)**:
  - Чистый Django 5.2 / 6.1 ORM (`Subquery` + `OuterRef`) без устаревшего `extra()` и без конфликтов `GROUP BY` с полиморфными/связанными аннотациями дочерних таблиц.
  - **Защита пустых ключей от склейки**: записи с `NULL` или `""` в ключе группировки получают индивидуальный токен `__singleton__:<pk>` и остаются одиночными карточками.
  - **Приоритетный выбор представителя**: в каждой группе выбирается детерминированный представитель по `(_group_rep_priority ASC, created_at DESC, pk DESC)` (например, Пробанд в семейном трио) и аннотируется точный размер группы `group_size = Count('pk', distinct=True)`.
- **REST-контракт (`/entities/`, `/pivot/`, `/facet-counts/`)**:
  - `?group_by=<mode>` схлопывает выборку до карточек-представителей, открывает сортировку `?ordering=-group_size` (`group_size`), добавляет в `results.meta` поля `group_by_mode`, `group_by`, `group_by_options`, `total_entities_count`, а в каждый объект — `group_size`, токен `alike` и дополнительные доменные поля из `get_group_extra(context)`.
  - `?group_by=<mode>&alike=<id>` раскрывает состав конкретной группы (все записи с тем же непустым ключом группировки, что и у представителя `<id>`).

### 1.4. Гибридный поиск семантической близости и маршрутизация (`similar` и `semantic_similar`)

Исключительно булева логика (`AND`/`OR`/`XOR`/`NOT`) даёт бинарный ответ («подходит / не подходит»). В задачах диспетчеризации обращений (исторически опробованных в проекте *Джинн*), MDM-дедупликации и клинического фенотипирования редких болезней (*Phenomizer* / *GoGen-2*) требуется **взвешенное нечёткое ранжирование по графу терминов** внутри жёстких булевых ограничений витрины.

- **Точки входа в ORM и REST API**:
  - `queryset.semantic_similar(similar_to=None, like_terms=None, mode="similarity", strict_xor=False, min_score=None, limit=10, exclude_self=True)` (устаревший метод `queryset.get_similar(value, ..., many=False)` переведён внутрь на `semantic_similar(..., mode="routing")` с сохранением сигнатуры возврата и генерацией `DeprecationWarning`);
  - `GET /edw/api/entities/similar/`
  - `GET /edw/api/data-marts/<pk_или_slug>/entities/similar/`
- **Математическая модель**:
  1. **Информационный вес терминов (`IC`) с нулевым весом корней (`simGIC`)**: восходящая пропагация корпусных частот (`df_prop`) гарантирует `IC = 0` на универсальных корнях (объекты, совпадающие только по корню дерева, получают `score = 0`), тогда как редкие глубокие термины получают высокий вес:
     $$\text{IC}(t) = (1 - \beta)\,\ln\!\left(\frac{N_{\text{corpus}} + 1}{\text{df}_{\text{prop}}(t) + 1}\right) + \beta\,\ln(1 + \text{depth}(t)), \quad \beta = 0.35$$
  2. **Жадное 1-к-1 выравнивание по Лину через MICA, мультиродительские DAG и виртуальные слоты `EntityRelation`**: каждый информативный слот запроса сопоставляется через наиболее информативного общего предка (`MICA`) с учётом MPTT-дерева, вторичных DAG-связей (`EDW_REST['similarity_ancestor_closure']`) и опциональных виртуальных листовых слотов семантических связей `EntityRelation` (`EDW_REST['similarity_relation_terms']`, наследующих таксономические `OR`-группы целевых объектов с затуханием бокового совпадения `relation_sideways_decay = 0.55` между разными целевыми сущностями одной группы), различая `same`, `broader`, `narrower` и `sideways` (с обнулением сходства через развилку `XOR_RULE`). При поиске по `?similar_to=<id>` поле `source_entity` возвращает полную сериализованную карточку эталона (`EntitySummarySerializer`: `entity_url`, `short_characteristics`, `extra`).
  3. **Асимметричный индекс Tversky-IC + покрытие независимых `AND`-осей + штрафы за конфликты `XOR` / полярности**:
     $$\text{Score}(Q, E) = \left(\frac{\text{covered\_axes}}{\text{total\_axes}}\right)^{\gamma} \cdot \frac{S_{\text{matched}}}{\theta\,S_{\text{query}} + (1 - \theta)\,\max(S_{\text{cand}}, S_{\text{matched}}) + \lambda_{\text{xor}}\,S_{\text{xor}}}$$
     - `mode="similarity"` ($\theta = 0.75$) — поиск похожих случаев/объектов (сценарий Phenomizer; вес избыточных признаков кандидата $S_{\text{cand}}$ ограничивается осями, заполненными у эталона, через `EDW_SEMANTIC_SIMILARITY['axis_scoped_excess'] = True`, чтобы пустые/неразмеченные оси запроса не штрафовали полностью верифицированные карточки);
     - `mode="routing"` ($\theta = 1.0$) — подбор наиболее подходящего ответственного исполнителя или врача-эксперта (сценарий Джинн: широкое портфолио компетенций специалиста не штрафуется за «лишние» навыки);
     - `mode="symmetric"` ($\theta = 0.50$) — симметричная дедупликация карточек 1-к-1 по всем осям профиля.
- **Бенчмарк на PostgreSQL 16 (`1 000 000` сущностей / `7 638 843` связей `entity_terms` / `1 500` терминов)**:

| Профиль запроса | `semantic_similar` (`p50` / `p95`) | Старый `get_similar` (`p50`) | Ускорение и план выполнения |
|---|---|---|---|
| **3 термина** (корпус 1 млн) | `20,8 мс` / `27,1 мс` | `39,3 мс` | **1,9×** (`Index Only Scan` + `HashAggregate`) |
| **8 терминов** (корпус 1 млн) | **`24,4 мс` / `27,0 мс`** | `73,3 мс` | **3,0×** (в 4,8× меньше обращений к буферам; 1 ядро против 3 воркеров) |
| **15 терминов** (корпус 1 млн) | **`29,3 мс` / `31,1 мс`** | `103,0 мс` | **3,5×** (WAND-бюджет `25 000` + ленивый top-N `CROSS JOIN LATERAL`) |
| **8 терминов (`mode="routing"` + булев `NOT`)** | **`24,4 мс` / `25,6 мс`** | — | Ленивая проверка `NOT EXISTS` только для топ-кандидатов (~100 вместо 43 тыс.) |
| **8 терминов (маршрутизация по 25 экспертам в БД 1 млн)** | **`3,2 мс` / `3,5 мс`** | — | Прямой индексный проход `UNIQUE(entity_id, term_id)` по малой витрине |

---

## 2. Zero-Trust конфигурация (`EDW_REST`)

Конечный проект управляет политикой доступа всего REST-контура через словарь `settings.EDW_REST` (`backend/edw/settings.py`) без необходимости переопределять базовые ViewSet'ы:

| Ключ | По умолчанию | Назначение |
|---|---|---|
| `read_only` | `False` | Глобальный флаг режима только чтения (`GET`, `HEAD`, `OPTIONS`) для всех ViewSet'ов EDW; предварительно выполняет аутентификацию и проверку прав представления, чтобы неавторизованные запросы корректно получали `401`/`403` до `405`. |
| `resource_read_only` | `{}` | Поресурсное переопределение режима чтения (`{"data_mart": False, "term": False, "entity": False}`), имеющее приоритет над глобальным `read_only` по `view.rest_resource_name`. |
| `resource_permission_classes` | `{}` | Поресурсные списки классов разрешений DRF (`{"data_mart": [...], "term": [...], "entity": [...]}`). |
| `write_backend` | `None` | Точечный путь к классу или объекту с методом `handle_write(view, action, request, *args, **kwargs) -> Response \| None`. Перехватывает `create`, `update`, `partial_update`, `destroy`, `bulk_update`, `partial_bulk_update`, `bulk_destroy` после проверки DRF-прав (например, делегируя запись в PostgreSQL `SECURITY DEFINER` RPC при полном отсутствии прямых `INSERT`/`UPDATE`/`DELETE` у веб-роли БД). |
| `enable_auth_urls` | `False` | Сохранённый для обратной совместимости `no-op` ключ (устаревшие маршруты витринной авторизации удалены в `0.2.0`; аутентификацией управляет основной Django-портал). |
| `enable_rebuild_urls` | `True` | Включает/отключает сервисные URL перестроения MPTT-деревьев. Рекомендуется `False` в защищённых контурах. |
| `authentication_classes` | `None` | Список классов аутентификации DRF (или строковых путей импорта) специально для маршрутов EDW. |
| `default_permission_classes` | `None` | Список классов разрешений DRF по умолчанию для всех представлений EDW. |
| `renderer_classes` | `None` | Кастомные рендереры (например, только `JSONRenderer` без Browsable API в production). |
| `cache_control` | `None` | Заголовок `Cache-Control` ответов API (например, `"private, no-store"` для чувствительных данных). |
| `allowed_entity_models` | `None` | Перечень допустимых имён полиморфных моделей для фильтра `?entity_model=`. |
| `data_mart_queryset_filter` | `None` | Функция `(queryset, request=None, view=None) -> queryset`, ограничивающая видимость витрин `DataMart`. |
| `data_mart_principal_scope` | `None` | Дополнительный хук песочницы принципалов, вызываемый поверх `data_mart_queryset_filter`: позволяет ограничить сервисного ИИ-агента строгим allow-списком витрин, **не скрывая** эти витрины от людей через `DataMartPermission`. |
| `term_queryset_filter` | `None` | Функция изоляции доступных узлов `Term` (применяется в `/terms/`, `/terms/tree/`, `pivot`, `facet-counts`, положительных `terms` и исключениях `exclude_terms`). |
| `entity_queryset_filter` | `None` | Функция построчной изоляции объектов `Entity` (RLS) во всех списках, карточках, аналитических агрегатах и `similar`. |
| `similarity_source_queryset_filter` | `None` | Функция `(queryset, request=None, view=None) -> queryset`, определяющая видимость эталонного объекта `?similar_to=<id>` (позволяет кросс-витринную маршрутизацию «Пациент → Витрина врачей» при соблюдении границ `AgentDataMartScope`). |
| `similarity_profile_term_filter` | `None` | Функция `(terms_qs, request=None, view=None, mode='similarity') -> terms_qs`, исключающая служебные workflow-статусы (а в режиме `mode="routing"` — демографические пол/возраст) из профиля сравнения. |
| `similarity_ancestor_closure` | `None` | Необязательный хук `(term_ids) -> dict[int, set[int]]`, возвращающий дополнительных предков мультиродительского DAG (например, 3 600+ узлов HPO с несколькими родителями) поверх MPTT `lft`/`rght`. |
| `similarity_conflict_terms` | `None` | Необязательный хук `(raw_source_term_ids, slot_term_ids, request=None, view=None) -> list[dict]` для двунаправленных доменных противоречий полярности (например, подтверждённое наличие против исключения признака) в `xor_conflicts` и `strict_xor=true`. |
| `similarity_relation_terms` | `None` | Необязательный кортеж slug/ID терминов связей (или функция `(db_alias='default') -> sequence`), включающий семантические связи `EntityRelation` (например, `diagnosed-disease -> Disease`) в расчёт `IC` как виртуальные листовые слоты под таксономическими `OR`-группами целевых объектов. |
| `similarity_relation_target_labels` | `None` | Необязательный хук `(target_entity_ids, db_alias='default') -> dict[int, str]` для человекочитаемых названий целевых сущностей `EntityRelation` в `query_profile`, `exact_matches` и `generalized_matches`. |
| `term_facets` | `True` | Управляет расчётом `potential_terms_ids` / `real_terms_ids` в списках (`?facets=false` отключает расчёт для одиночного запроса). |
| `attachments_access_mode` | `'public'` | Режим хранения и отдачи вложений `EntityFile` / `EntityImage`: `'public'` (прямые ссылки статики + `/download/`), `'protected'` (`is_public=False`, закрытое хранилище вне `/media/`, скрытие путей, отдача строго через авторизованный `/download/`) или `'hybrid'` (выбор на уровне экземпляра через `entity.get_attachment_is_public(attachment_kind, request)`). |
| `attachments_use_folders` | `True` | Создавать ли автоматические пользовательские папки `filer.Folder` при загрузке (`False` сохраняет файлы без папок для минимального SQL-контура и least-privilege ролей БД). |
| `attachments_max_upload_bytes` | `20 * 1024 * 1024` | Максимальный размер одного загружаемого файла в байтах (по умолчанию `20 МБ`). |
| `attachments_allowed_extensions` | `None` | Необязательный белый список расширений (например, `('.pdf', '.jpg', '.png', '.webp', '.docx', '.odt')`); опасные веб-форматы (`.html`, `.svg`, `.js` и др.) блокируются всегда при `attachments_allow_unsafe_web_types=False`. |
| `attachments_allow_unsafe_web_types` | `False` | Fail-closed защита от Stored XSS: блокирует загрузку активных веб-типов (`.html`, `.xhtml`, `.svg`, `.xml`, `.js`, `.swf`) и замаскированных HTML/SVG-скриптов. |
| `attachments_inline_mime_types` | `('application/pdf', 'image/jpeg', 'image/png', 'image/webp', 'image/gif')` | Список MIME-типов, разрешённых для встроенного отображения `Content-Disposition: inline` по `?inline=1`; остальные форматы (включая `.docx` и `.odt`) отдаются строго как `attachment`. |
| `protected_files_accel_prefix` | `None` | Необязательный внутренний префикс Nginx (например, `'/_internal_attachments'`) для отдачи защищённых файлов через `X-Accel-Redirect` после проверки прав и `entity_queryset_filter` в Django. |
| `attachments_delete_grace_seconds` | `None` | Окно удаления в секундах (например, `900` = 15 минут), в течение которого владелец файла может выполнить `DELETE` через `IsFilerFileOwnerOrReadOnly` (`None` — без ограничения по времени; активный `superuser` не ограничен окном). |
| `attachments_cleanup_orphan_files_on_delete` | `True` | Автоматически удалять осиротевшие записи `filer.File` / `filer.Image`, миниатюры и физический файл на диске при удалении `EntityFile` / `EntityImage` / `DataMartImage`. |

### 2.1. Управляемый REST CRUD, DRF Browsable API и запись спецификаций `DataMart`
- **`EdwBulkSafeMetadata` для DRF Browsable API**: Стандартный `SimpleMetadata` в DRF вызывает `view.get_object()`, если метод `PUT` разрешён на представлении, что приводило к ошибке на коллекциях `BulkModelViewSet` (`/edw/api/data-marts/`, `/edw/api/terms/`, `/edw/api/entities/`), где `PUT` отвечает за `bulk_update` без `pk` в URL. `BaseModelViewSet` использует `EdwBulkSafeMetadata`, обеспечивая корректную работу `OPTIONS` и HTML-форм `POST / PUT / PATCH / DELETE` в DRF Browsable API как на коллекциях, так и на карточках ресурсов.
- **Записываемые поля `DataMartDetailSerializer`**: Полный REST CRUD на `/edw/api/data-marts/` принимает `active`, `limit` (`DataMartLimitField`), положительные фасеты `terms` / `terms_paths`, исключения булева оператора `NOT` `exclude_terms` / `exclude_terms_paths`, реляционные условия `relations_spec` (`[{"term_id": ..., "direction": "f"|"b"|"r", "subject_ids": [...]}]`) и возвращает развёрнутое описание `relations_detail`.

### 2.2. Двухрежимные вложения `EntityFile` / `EntityImage`, безопасный предпросмотр и окно удаления
- **Хранение вне PostgreSQL**: прикладные модели на базе `BaseEntityFile` и `BaseEntityImage` (включая кросс-приложенческие отложенные внешние ключи к `BaseEntity`) хранят бинарные файлы на файловой системе или выделенном томе через `django-filer` (`FILER_STORAGES['public']` и `FILER_STORAGES['private']`), не раздувая базу данных BLOB-полями.
- **Три режима доступа (`public`, `protected`, `hybrid`)**:
  - `'public'` — открытые витрины и каталоги (`is_public=True`);
  - `'protected'` — медицинские документы, ПД и закрытые контуры (`is_public=False`): внутренние пути хранения скрываются (`file_serial = ""`), а потоковая отдача `/edw/api/entities-files/<pk>/download/` (и вложенного `/edw/api/entities/<entity_pk>/files/<pk>/download/` с защитой `R2`) выполняется только после проверки прав и построчного фильтра `entity_queryset_filter` с заголовками `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`, `Content-Security-Policy` и `X-Frame-Options: SAMEORIGIN` (для Split-View просмотра `<iframe src=".../download/?inline=1">`);
  - `'hybrid'` — совмещение открытых и защищённых сущностей в одном проекте через метод `entity.get_attachment_is_public(attachment_kind, request)`.
- **Валидация сигнатур и предпросмотр открытых форматов Word (`.docx` / `.odt`)**: проверяются magic-байты (`%PDF-`, изображения через Pillow) и структура ZIP/XML-контейнеров `.docx` (OpenXML) и `.odt` (ODF Text) с защитой от zip-бомб и внешних сущностей DTD/XXE. Эндпоинт `GET .../preview/` извлекает безопасный текст абзацев без запуска макросов для просмотра рядом с разметкой, а `/download/` принудительно отдаёт офисные файлы как `Content-Disposition: attachment`.
- **Окно удаления ошибочно прикреплённого файла и очистка диска**: параметр `attachments_delete_grace_seconds` ограничивает время на удаление файла загрузившим его пользователем (при сохранении безлимитного удаления у `superuser`), а `cleanup_orphan_filer_object` физически стирает файл из хранилища после удаления последней ссылки.

### Дополнительные механизмы защиты
- **Поддержка `REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None`**: Все представления, классы разрешений (`IsOwnerOrReadOnly` и др.), сериализаторы и методы витрин корректно обрабатывают `request.user is None` (исключая ложное срабатывание `obj.owner == request.user` при `None == None`).
- **Least-privilege роли БД (`EDW_ENTITY_ATTRIBUTES`)**: Настройка `EDW_ENTITY_ATTRIBUTES = {'use_additional_characteristics_or_marks': False}` отключает обращения к таблицам дополнительных характеристик, если прикладной проект использует минимальные SQL-привилегии.
- **Защита сортировки от утечек (`RESTMeta.exclude`)**: Поля модели, скрытые в `RESTMeta.exclude`, автоматически вырезаются из допустимых полей сортировки `EntityOrderingFilter`.

---

## 3. Инварианты безопасности массовых операций (`R1–R5`)

В проектах, где включены запись (`read_only=False`) и пакетные операции ([InfLabs `djangorestframework-bulk` `0.3.0a2`](https://github.com/infolabs/django-rest-framework-bulk/tree/1c38f85f80d857cc5c8ce311e4bbe718acb46955)), ядро `django-edw` обеспечивает fail-closed барьеры, покрытые **204 обязательными runtime-тестами**:

1. **`R1` — Запрет массового `DELETE` по умолчанию (Default-Deny)**: Пакетное удаление коллекции без явно разрешённого фильтра области видимости и прав на удаление блокируется.
2. **`R2` — Привязка к родительскому scope вложенного URL**: Во вложенных маршрутах (`/terms/<parent_pk>/children/`, `/data-marts/<mart_pk>/entities/`) тело запроса и query-параметры не могут подменить родителя или витрину из URL.
3. **`R3` — Контролируемый допуск идентификаторов при Bulk `POST` (Admission)**: Upsert по существующему `id` допускается только внутри разрешённого пользователю `QuerySet`; неизвестные или чужие `id` отклоняются до запуска валидаторов и хуков с полным откатом батча.
4. **`R4` — Защита от скрытого каскадного удаления поддеревьев**: Удаление узла `Term` или `DataMart` блокирует неявный каскадный снос дочернего MPTT-поддерева и защищённых внешних связей.
5. **`R5` — Защита read-replica и единого write-alias**: При маршрутизации на реплику чтения любые мутирующие bulk-операции аварийно блокируются до начала записи (`runtime_tests_safety_alias/`).
