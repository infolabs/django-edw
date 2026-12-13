# Analytical REST API (`pivot`, `facet-counts`), `EDW_REST` Security & Bulk Safety

🌐 **English** | **[Русский](../ru/rest-analytics-and-security.md)** · [Back to README](../../README.md)

---

## 1. Server-Side Analytical Endpoints

`django-edw 0.2.0` adds first-class server-side aggregation actions on `EntityViewSet`, executing directly inside PostgreSQL over the scoped queryset (respecting `DataMart.terms`, `DataMart.exclude_terms`, `?terms=`, `?exclude_terms=`, `?search=`, and all `EDW_REST` row/term policies).

### 1.1. 1D & 2D Cross-Tabulation (`pivot`)

- **Routes**:
  - `GET /edw/api/entities/pivot/`
  - `GET /edw/api/data-marts/<pk_or_slug>/entities/pivot/`
- **Query Parameters**:
  - `rows` *(required)* — parent `Term` ID, slug, or path whose direct children form the row buckets;
  - `cols` *(optional)* — parent `Term` ID, slug, or path whose direct children form the column buckets (omit for a 1D breakdown);
  - `terms` / `exclude_terms` / `search` / `group_by` / `alike` — optional pre-filters and deduplication modes narrowing or collapsing the entity cohort before aggregation;
  - `top_n` *(int, default `30`, range `1..200`)* — max buckets returned per axis;
  - `include_empty` *(bool, default `false`)* — include zero-count buckets;
  - `order` *(`"auto"` | `"count"` | `"tree"`, default `"auto"`)* — `"auto"` preserves natural MPTT tree order for `XOR` axes (e.g., ordered age brackets) and sorts `OR` axes by descending count.

- **Key Response Fields**:
  ```json
  {
    "total_distinct_entities": 474,
    "rows_axis": {
      "id": 50,
      "slug": "clinical-sections",
      "path": "clinical-sections",
      "name": "Clinical Sections",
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
      "name": "Inheritance Mode",
      "semantic_rule": "XOR",
      "bucket_semantics": "mutually_exclusive"
    },
    "rows": [{"id": 51, "slug": "epilepsy", "name": "Epilepsy"}],
    "cols": [{"id": 81, "slug": "ad", "name": "Autosomal Dominant"}],
    "matrix": [[7]],
    "row_totals": [74],
    "col_totals": [112],
    "unassigned": {"rows": 18, "cols": 295}
  }
  ```
- **Why `bucket_semantics` matters**: On an `OR_RULE` axis (`"overlapping"`), a single entity may legitimately belong to multiple row buckets simultaneously. `row_totals` and `total_distinct_entities` count distinct entities via `COUNT(DISTINCT entity_id)`, preventing dashboards and LLM agents from misinterpreting overlapping multi-label counts as percentages summing to 100%.

### 1.2. Bounded Facet Count Tree (`facet-counts`)

- **Routes**:
  - `GET /edw/api/entities/facet-counts/`
  - `GET /edw/api/data-marts/<pk_or_slug>/entities/facet-counts/`
- **Query Parameters**:
  - `parent` *(optional)* — subtree root `Term` ID, slug, or path;
  - `max_depth` *(int, default `2`, range `1..4`)* — depth window relative to `parent` (or tree root);
  - `branch_limit` *(int, default `25`, range `1..100`)* — max children returned per node (excess reported in `truncated_children_count`);
  - `include_empty` *(bool, default `false`)* — include zero-count nodes;
  - `scope` *(`"authorized"` | `"datamart"`, default `"authorized"`)* — `"datamart"` restricts top-level roots to `DataMart.terms`, while `"authorized"` exposes all terms permitted by `term_queryset_filter` (allowing exploration of auxiliary dictionaries over the DataMart's entity cohort);
  - `group_by` / `alike` *(optional)* — collapse counts to unique group representatives (e.g., unique patients or families) before computing facet totals.

### 1.3. Declarative Entity Grouping & Drill-Down (`group_by` & `alike`)

Entity models declare named grouping modes in `RESTMeta.group_by_modes` (and optionally override `prepare_group_by_queryset(queryset, mode, request=None)` for dynamic computed keys and `_group_rep_priority` representative ranking):

```python
class Patient(Entity):
    class RESTMeta:
        group_by_modes = {
            "none": {"label": "All patients", "fields": ()},
            "family": {"label": "By family (trio)", "fields": ("_family_group_key",)},
        }
        default_group_by_mode = "none"
```

- **ORM Guarantees (`EntityQuerySet.group_by` & `alike`)**:
  - Pure Django 5.2 ORM `Subquery` + `OuterRef` (no raw `extra()` SQL and no `GROUP BY` conflicts with polymorphic/joined annotations).
  - **Null/empty singleton safety**: rows with `NULL` or `""` in any grouping field receive a synthetic `__singleton__:<pk>` key so unrelated unlinked records never collapse into one bucket.
  - **Priority representative selection**: chooses one deterministic representative per group ordered by `(_group_rep_priority ASC, created_at DESC, pk DESC)` (e.g., selecting the Proband as the family card representative) and annotates `group_size = Count('pk', distinct=True)`.
- **REST Contract (`/entities/`, `/pivot/`, `/facet-counts/`)**:
  - `?group_by=<mode>` collapses matching entities into representative rows, enables `?ordering=-group_size` (or `group_size`), and emits `results.meta.group_by_mode`, `results.meta.group_by`, `results.meta.group_by_options`, and `results.meta.total_entities_count` alongside each item's `group_size`, `alike` token, and optional `get_group_extra(context)` fields.
  - `?group_by=<mode>&alike=<id>` drills down into all members sharing the same non-empty group key as entity `<id>`.

---

## 2. Zero-Trust Configuration (`EDW_REST`)

Host projects harden and scope the entire REST surface via `settings.EDW_REST` (`backend/edw/settings.py`) without subclassing EDW viewsets:

| Key | Default | Purpose |
|---|---|---|
| `read_only` | `False` | Global default read-only toggle (`GET`, `HEAD`, `OPTIONS`) across EDW viewsets; runs authentication and view permissions first so unauthenticated/forbidden callers still receive proper `401`/`403` before `405`. |
| `resource_read_only` | `{}` | Optional per-resource override map (`{"data_mart": False, "term": False, "entity": False}`) taking precedence over `read_only` via `view.rest_resource_name`. |
| `resource_permission_classes` | `{}` | Optional per-resource DRF permission class overrides (`{"data_mart": [...], "term": [...], "entity": [...]}`). |
| `write_backend` | `None` | Optional dotted class/instance implementing `handle_write(view, action, request, *args, **kwargs) -> Response \| None`. Intercepts `create`, `update`, `partial_update`, `destroy`, `bulk_update`, `partial_bulk_update`, and `bulk_destroy` after permission checks (e.g., routing writes through PostgreSQL `SECURITY DEFINER` RPCs while the web DB role retains zero table-level `INSERT`/`UPDATE`/`DELETE` grants). |
| `enable_auth_urls` | `True` | Toggles `/edw/api/auth/` session/login endpoints. Set `False` when authentication is managed by the host portal. |
| `enable_rebuild_urls` | `True` | Toggles administrative MPTT tree rebuild endpoints. Set `False` in hardened production/read-only profiles. |
| `authentication_classes` | `None` | Custom list of DRF authentication classes (or dotted import paths) overriding `REST_FRAMEWORK` defaults for EDW routes. |
| `default_permission_classes` | `None` | Custom list of DRF permission classes applied across EDW viewsets. |
| `renderer_classes` | `None` | Custom DRF renderers (e.g., `JSONRenderer` only, disabling Browsable API in production). |
| `cache_control` | `None` | HTTP `Cache-Control` header policy (e.g., `"private, no-store"` for sensitive clinical/enterprise data). |
| `allowed_entity_models` | `None` | Iterable of lowercase model names allowed in polymorphic `?entity_model=` queries. |
| `data_mart_queryset_filter` | `None` | Callable `(queryset, request=None, view=None) -> queryset` scoping visible `DataMart` rows for human and API users. |
| `data_mart_principal_scope` | `None` | Secondary callable `(queryset, request=None, view=None) -> queryset` chained after `data_mart_queryset_filter` to restrict AI/service principals to an explicit DataMart allow-list **without** altering `DataMartPermission` visibility for human users. |
| `term_queryset_filter` | `None` | Callable scoping visible `Term` nodes (enforced across `/terms/`, `/terms/tree/`, `pivot`, `facet-counts`, positive `terms`, and negative `exclude_terms`). |
| `entity_queryset_filter` | `None` | Callable enforcing row-level security (RLS) on `Entity` querysets across list, detail, `pivot`, and `facet-counts`. |
| `term_facets` | `True` | Controls whether list endpoints compute `potential_terms_ids` / `real_terms_ids` (`?facets=false` skips computation per request). |

### 2.1. Managed REST CRUD, DRF Browsable API & Writable `DataMart` Specs
- **`EdwBulkSafeMetadata` for DRF Browsable API**: DRF's default `SimpleMetadata` calls `view.get_object()` whenever `PUT` is among `allowed_methods`, which crashes on `BulkModelViewSet` collection routes (`/edw/api/data-marts/`, `/edw/api/terms/`, `/edw/api/entities/`) where `PUT` represents `bulk_update` without a URL `pk`. `BaseModelViewSet` uses `EdwBulkSafeMetadata` so collection `OPTIONS` and DRF Browsable API HTML forms render cleanly across both list and detail endpoints.
- **Writable `DataMartDetailSerializer` fields**: Full REST CRUD on `/edw/api/data-marts/` supports writable `active`, `limit` (`DataMartLimitField`), positive `terms` / `terms_paths`, negative boolean `NOT` exclusions `exclude_terms` / `exclude_terms_paths`, relational filters `relations_spec` (`[{"term_id": ..., "direction": "f"|"b"|"r", "subject_ids": [...]}]`), and read-only introspection `relations_detail`.

### Additional Hardening Settings
- **`REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None`**: Fully supported across all `edw` views, permissions, serializers, and DataMart checks (no assumption that `request.user` is an `AnonymousUser` object, and `None == None` owner comparisons are explicitly guarded).
- **`EDW_ENTITY_ATTRIBUTES = {'use_additional_characteristics_or_marks': False}`**: Skips queries against optional `AdditionalEntityCharacteristicOrMark` tables when running under least-privilege PostgreSQL roles that do not grant access to unused auxiliary tables.
- **`RESTMeta.exclude` & `ordering_fields`**: Fields excluded in a model's `RESTMeta` are automatically stripped from `EntityOrderingFilter`, preventing side-channel sorting by hidden/PII columns.

---

## 3. Bulk Mutation Safety Guarantees (`R1–R5`)

When `read_only=False` and bulk operations ([InfLabs `djangorestframework-bulk` `0.3.0a1`](https://github.com/infolabs/django-rest-framework-bulk/tree/e39983cb549ddc5245e726ab26261e318964258a)) are enabled, `django-edw` enforces strict fail-closed safety invariants verified by **193 mandatory runtime safety tests**:

1. **`R1` — Default-Deny Collection `DELETE`**: Unfiltered or undeclared-scope bulk `DELETE` requests on collections are denied by default; bulk deletion requires an explicitly allowed scope and view/object permissions.
2. **`R2` — Nested URL Scope Binding**: On nested routes (e.g., `/terms/<parent_pk>/children/` or `/data-marts/<mart_pk>/entities/`), payload `parent` / query parameters cannot escape or override the URL parent scope.
3. **`R3` — Scoped Upsert & Identity Admission**: Bulk `POST` with explicit IDs only upserts within the caller's admitted queryset scope; unknown or out-of-scope IDs are rejected before validators or hooks execute, and dynamic validators cannot retarget admitted instances.
4. **`R4` — Non-Cascading Subtree & Protected-Row Deletion**: Deleting a `Term` or `DataMart` node refuses implicit MPTT subtree cascades and protected foreign-key cascades, keeping batch callbacks atomic.
5. **`R5` — Single Write-Alias & Read-Replica Fail-Closed Guard**: Multi-DB routers directing writes or routing to a read replica fail closed before validation or mutation (`runtime_tests_safety_alias/`).
