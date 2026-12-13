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
  - Чистый Django 5.2 ORM (`Subquery` + `OuterRef`) без устаревшего `extra()` и без конфликтов `GROUP BY` с полиморфными/связанными аннотациями дочерних таблиц.
  - **Защита пустых ключей от склейки**: записи с `NULL` или `""` в ключе группировки получают индивидуальный токен `__singleton__:<pk>` и остаются одиночными карточками.
  - **Приоритетный выбор представителя**: в каждой группе выбирается детерминированный представитель по `(_group_rep_priority ASC, created_at DESC, pk DESC)` (например, Пробанд в семейном трио) и аннотируется точный размер группы `group_size = Count('pk', distinct=True)`.
- **REST-контракт (`/entities/`, `/pivot/`, `/facet-counts/`)**:
  - `?group_by=<mode>` схлопывает выборку до карточек-представителей, открывает сортировку `?ordering=-group_size` (`group_size`), добавляет в `results.meta` поля `group_by_mode`, `group_by`, `group_by_options`, `total_entities_count`, а в каждый объект — `group_size`, токен `alike` и дополнительные доменные поля из `get_group_extra(context)`.
  - `?group_by=<mode>&alike=<id>` раскрывает состав конкретной группы (все записи с тем же непустым ключом группировки, что и у представителя `<id>`).

---

## 2. Zero-Trust конфигурация (`EDW_REST`)

Конечный проект управляет политикой доступа всего REST-контура через словарь `settings.EDW_REST` (`backend/edw/settings.py`) без необходимости переопределять базовые ViewSet'ы:

| Ключ | По умолчанию | Назначение |
|---|---|---|
| `read_only` | `False` | Глобальный флаг режима только чтения (`GET`, `HEAD`, `OPTIONS`) для всех ViewSet'ов EDW; предварительно выполняет аутентификацию и проверку прав представления, чтобы неавторизованные запросы корректно получали `401`/`403` до `405`. |
| `resource_read_only` | `{}` | Поресурсное переопределение режима чтения (`{"data_mart": False, "term": False, "entity": False}`), имеющее приоритет над глобальным `read_only` по `view.rest_resource_name`. |
| `resource_permission_classes` | `{}` | Поресурсные списки классов разрешений DRF (`{"data_mart": [...], "term": [...], "entity": [...]}`). |
| `write_backend` | `None` | Точечный путь к классу или объекту с методом `handle_write(view, action, request, *args, **kwargs) -> Response \| None`. Перехватывает `create`, `update`, `partial_update`, `destroy`, `bulk_update`, `partial_bulk_update`, `bulk_destroy` после проверки DRF-прав (например, делегируя запись в PostgreSQL `SECURITY DEFINER` RPC при полном отсутствии прямых `INSERT`/`UPDATE`/`DELETE` у веб-роли БД). |
| `enable_auth_urls` | `True` | Включает/отключает маршруты `/edw/api/auth/`. Устанавливайте `False`, если аутентификацией управляет внешний портал. |
| `enable_rebuild_urls` | `True` | Включает/отключает сервисные URL перестроения MPTT-деревьев. Рекомендуется `False` в защищённых контурах. |
| `authentication_classes` | `None` | Список классов аутентификации DRF (или строковых путей импорта) специально для маршрутов EDW. |
| `default_permission_classes` | `None` | Список классов разрешений DRF по умолчанию для всех представлений EDW. |
| `renderer_classes` | `None` | Кастомные рендереры (например, только `JSONRenderer` без Browsable API в production). |
| `cache_control` | `None` | Заголовок `Cache-Control` ответов API (например, `"private, no-store"` для чувствительных данных). |
| `allowed_entity_models` | `None` | Перечень допустимых имён полиморфных моделей для фильтра `?entity_model=`. |
| `data_mart_queryset_filter` | `None` | Функция `(queryset, request=None, view=None) -> queryset`, ограничивающая видимость витрин `DataMart`. |
| `data_mart_principal_scope` | `None` | Дополнительный хук песочницы принципалов, вызываемый поверх `data_mart_queryset_filter`: позволяет ограничить сервисного ИИ-агента строгим allow-списком витрин, **не скрывая** эти витрины от людей через `DataMartPermission`. |
| `term_queryset_filter` | `None` | Функция изоляции доступных узлов `Term` (применяется в `/terms/`, `/terms/tree/`, `pivot`, `facet-counts`, положительных `terms` и исключениях `exclude_terms`). |
| `entity_queryset_filter` | `None` | Функция построчной изоляции объектов `Entity` (RLS) во всех списках, карточках и аналитических агрегатах. |
| `term_facets` | `True` | Управляет расчётом `potential_terms_ids` / `real_terms_ids` в списках (`?facets=false` отключает расчёт для одиночного запроса). |

### 2.1. Управляемый REST CRUD, DRF Browsable API и запись спецификаций `DataMart`
- **`EdwBulkSafeMetadata` для DRF Browsable API**: Стандартный `SimpleMetadata` в DRF вызывает `view.get_object()`, если метод `PUT` разрешён на представлении, что приводило к ошибке на коллекциях `BulkModelViewSet` (`/edw/api/data-marts/`, `/edw/api/terms/`, `/edw/api/entities/`), где `PUT` отвечает за `bulk_update` без `pk` в URL. `BaseModelViewSet` использует `EdwBulkSafeMetadata`, обеспечивая корректную работу `OPTIONS` и HTML-форм `POST / PUT / PATCH / DELETE` в DRF Browsable API как на коллекциях, так и на карточках ресурсов.
- **Записываемые поля `DataMartDetailSerializer`**: Полный REST CRUD на `/edw/api/data-marts/` принимает `active`, `limit` (`DataMartLimitField`), положительные фасеты `terms` / `terms_paths`, исключения булева оператора `NOT` `exclude_terms` / `exclude_terms_paths`, реляционные условия `relations_spec` (`[{"term_id": ..., "direction": "f"|"b"|"r", "subject_ids": [...]}]`) и возвращает развёрнутое описание `relations_detail`.

### Дополнительные механизмы защиты
- **Поддержка `REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None`**: Все представления, классы разрешений (`IsOwnerOrReadOnly` и др.), сериализаторы и методы витрин корректно обрабатывают `request.user is None` (исключая ложное срабатывание `obj.owner == request.user` при `None == None`).
- **Least-privilege роли БД (`EDW_ENTITY_ATTRIBUTES`)**: Настройка `EDW_ENTITY_ATTRIBUTES = {'use_additional_characteristics_or_marks': False}` отключает обращения к таблицам дополнительных характеристик, если прикладной проект использует минимальные SQL-привилегии.
- **Защита сортировки от утечек (`RESTMeta.exclude`)**: Поля модели, скрытые в `RESTMeta.exclude`, автоматически вырезаются из допустимых полей сортировки `EntityOrderingFilter`.

---

## 3. Инварианты безопасности массовых операций (`R1–R5`)

В проектах, где включены запись (`read_only=False`) и пакетные операции ([InfLabs `djangorestframework-bulk` `0.3.0a1`](https://github.com/infolabs/django-rest-framework-bulk/tree/e39983cb549ddc5245e726ab26261e318964258a)), ядро `django-edw` обеспечивает fail-closed барьеры, покрытые **193 обязательными runtime-тестами**:

1. **`R1` — Запрет массового `DELETE` по умолчанию (Default-Deny)**: Пакетное удаление коллекции без явно разрешённого фильтра области видимости и прав на удаление блокируется.
2. **`R2` — Привязка к родительскому scope вложенного URL**: Во вложенных маршрутах (`/terms/<parent_pk>/children/`, `/data-marts/<mart_pk>/entities/`) тело запроса и query-параметры не могут подменить родителя или витрину из URL.
3. **`R3` — Контролируемый допуск идентификаторов при Bulk `POST` (Admission)**: Upsert по существующему `id` допускается только внутри разрешённого пользователю `QuerySet`; неизвестные или чужие `id` отклоняются до запуска валидаторов и хуков с полным откатом батча.
4. **`R4` — Защита от скрытого каскадного удаления поддеревьев**: Удаление узла `Term` или `DataMart` блокирует неявный каскадный снос дочернего MPTT-поддерева и защищённых внешних связей.
5. **`R5` — Защита read-replica и единого write-alias**: При маршрутизации на реплику чтения любые мутирующие bulk-операции аварийно блокируются до начала записи (`runtime_tests_safety_alias/`).
