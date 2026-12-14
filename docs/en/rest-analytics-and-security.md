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
  - Pure Django 5.2 / 6.1 ORM `Subquery` + `OuterRef` (no raw `extra()` SQL and no `GROUP BY` conflicts with polymorphic/joined annotations).
  - **Null/empty singleton safety**: rows with `NULL` or `""` in any grouping field receive a synthetic `__singleton__:<pk>` key so unrelated unlinked records never collapse into one bucket.
  - **Priority representative selection**: chooses one deterministic representative per group ordered by `(_group_rep_priority ASC, created_at DESC, pk DESC)` (e.g., selecting the Proband as the family card representative) and annotates `group_size = Count('pk', distinct=True)`.
- **REST Contract (`/entities/`, `/pivot/`, `/facet-counts/`)**:
  - `?group_by=<mode>` collapses matching entities into representative rows, enables `?ordering=-group_size` (or `group_size`), and emits `results.meta.group_by_mode`, `results.meta.group_by`, `results.meta.group_by_options`, and `results.meta.total_entities_count` alongside each item's `group_size`, `alike` token, and optional `get_group_extra(context)` fields.
  - `?group_by=<mode>&alike=<id>` drills down into all members sharing the same non-empty group key as entity `<id>`.

### 1.4. Hybrid Semantic Similarity & Routing (`similar` & `semantic_similar`)

Pure boolean filtering (`AND`/`OR`/`XOR`/`NOT`) returns binary membership (`0` or `1`). Real-world MDM, dispatch/Service Desk routing (originally explored in *Jinn*), and rare-disease clinical phenotyping (*Phenomizer* / *GoGen-2*) frequently require **ranked fuzzy matching over the term graph** while still enforcing hard boolean eligibility constraints.

- **ORM & REST Entrypoints**:
  - `queryset.semantic_similar(similar_to=None, like_terms=None, mode="similarity", strict_xor=False, min_score=None, limit=10, exclude_self=True)` (legacy `queryset.get_similar(value, ..., many=False)` now delegates internally to `semantic_similar(..., mode="routing")` while emitting `DeprecationWarning`);
  - `GET /edw/api/entities/similar/`
  - `GET /edw/api/data-marts/<pk_or_slug>/entities/similar/`
- **Mathematical Model**:
  1. **Corpus + Structural Information Content (`IC`) with Root-Zero Property (`simGIC`)**: Bottom-up ancestor frequency propagation (`df_prop`) ensures universal roots have `IC = 0` (`sim(a, b) = 0` when the only common ancestor is a root), while rare deep leaves carry higher weight:
     $$\text{IC}(t) = (1 - \beta)\,\ln\!\left(\frac{N_{\text{corpus}} + 1}{\text{df}_{\text{prop}}(t) + 1}\right) + \beta\,\ln(1 + \text{depth}(t)), \quad \beta = 0.35$$
  2. **1-to-1 Lin MICA Alignment, Multi-Parent DAGs & Virtual `EntityRelation` Slots**: Each reduced query slot aligns via Most Informative Common Ancestor (`MICA`) across MPTT trees, multi-parent DAG ontologies (`EDW_REST['similarity_ancestor_closure']`), and optional virtual leaf slots created from `EntityRelation` targets (`EDW_REST['similarity_relation_terms']`, attached under their target entities' `OR_RULE` taxonomic parent terms with `relation_sideways_decay = 0.55` between distinct sibling targets), distinguishing `same`, `broader`, `narrower`, and `sideways` matches (and assigning `0` across `XOR_RULE` sibling splits). When `?similar_to=<id>` is used, `source_entity` embeds the full `EntitySummarySerializer` card payload (`entity_url`, `short_characteristics`, `extra`) for reference-card inspection.
  3. **Asymmetric Tversky-IC + Independent `AND`-Axis Coverage + `XOR` / Polarity Penalties**:
     $$\text{Score}(Q, E) = \left(\frac{\text{covered\_axes}}{\text{total\_axes}}\right)^{\gamma} \cdot \frac{S_{\text{matched}}}{\theta\,S_{\text{query}} + (1 - \theta)\,\max(S_{\text{cand}}, S_{\text{matched}}) + \lambda_{\text{xor}}\,S_{\text{xor}}}$$
     - `mode="similarity"` ($\theta = 0.75$): index-case retrieval (Phenomizer / similar cases; excess candidate weight $S_{\text{cand}}$ is axis-scoped to the query's populated axes via `EDW_SEMANTIC_SIMILARITY['axis_scoped_excess'] = True`, so unannotated axes on a partial query never penalize richer verified records);
     - `mode="routing"` ($\theta = 1.0$): best-matching executor/expert dispatch (Jinn scenario — never penalizes a multidisciplinary specialist for holding extra competences outside the case);
     - `mode="symmetric"` ($\theta = 0.50$): symmetric 1-to-1 record deduplication across all profile axes.
- **PostgreSQL 16 Benchmark (`1,000,000` entities / `7,638,843` Zipfian `entity_terms` edges / `1,500` terms)**:

| Query Profile | `semantic_similar` (`p50` / `p95`) | Legacy `get_similar` (`p50`) | Speedup & Execution Path |
|---|---|---|---|
| **3 terms** (1M corpus) | `20.8 ms` / `27.1 ms` | `39.3 ms` | **1.9×** (`Index Only Scan` + `HashAggregate`) |
| **8 terms** (1M corpus) | **`24.4 ms` / `27.0 ms`** | `73.3 ms` | **3.0×** (4.8× fewer shared buffer hits; 1 core vs 3 workers) |
| **15 terms** (1M corpus) | **`29.3 ms` / `31.1 ms`** | `103.0 ms` | **3.5×** (WAND posting budget `25,000` + lazy `CROSS JOIN LATERAL` top-N) |
| **8 terms (`mode="routing"` + boolean `NOT`)** | **`24.4 ms` / `25.6 ms`** | — | Lazy top-N `NOT EXISTS` evaluation (~100 probes vs 43k) |
| **8 terms (`25`-expert routing mart in 1M DB)** | **`3.2 ms` / `3.5 ms`** | — | Small-scope `UNIQUE(entity_id, term_id)` direct probe |

---

## 2. Zero-Trust Configuration (`EDW_REST`)

Host projects harden and scope the entire REST surface via `settings.EDW_REST` (`backend/edw/settings.py`) without subclassing EDW viewsets:

| Key | Default | Purpose |
|---|---|---|
| `read_only` | `False` | Global default read-only toggle (`GET`, `HEAD`, `OPTIONS`) across EDW viewsets; runs authentication and view permissions first so unauthenticated/forbidden callers still receive proper `401`/`403` before `405`. |
| `resource_read_only` | `{}` | Optional per-resource override map (`{"data_mart": False, "term": False, "entity": False}`) taking precedence over `read_only` via `view.rest_resource_name`. |
| `resource_permission_classes` | `{}` | Optional per-resource DRF permission class overrides (`{"data_mart": [...], "term": [...], "entity": [...]}`). |
| `write_backend` | `None` | Optional dotted class/instance implementing `handle_write(view, action, request, *args, **kwargs) -> Response \| None`. Intercepts `create`, `update`, `partial_update`, `destroy`, `bulk_update`, `partial_bulk_update`, and `bulk_destroy` after permission checks (e.g., routing writes through PostgreSQL `SECURITY DEFINER` RPCs while the web DB role retains zero table-level `INSERT`/`UPDATE`/`DELETE` grants). |
| `enable_auth_urls` | `False` | Retained backward-compatible no-op setting (legacy storefront auth routes were retired in `0.2.0`; authentication is managed by the host Django portal). |
| `enable_rebuild_urls` | `True` | Toggles administrative MPTT tree rebuild endpoints. Set `False` in hardened production/read-only profiles. |
| `authentication_classes` | `None` | Custom list of DRF authentication classes (or dotted import paths) overriding `REST_FRAMEWORK` defaults for EDW routes. |
| `default_permission_classes` | `None` | Custom list of DRF permission classes applied across EDW viewsets. |
| `renderer_classes` | `None` | Custom DRF renderers (e.g., `JSONRenderer` only, disabling Browsable API in production). |
| `cache_control` | `None` | HTTP `Cache-Control` header policy (e.g., `"private, no-store"` for sensitive clinical/enterprise data). |
| `allowed_entity_models` | `None` | Iterable of lowercase model names allowed in polymorphic `?entity_model=` queries. |
| `data_mart_queryset_filter` | `None` | Callable `(queryset, request=None, view=None) -> queryset` scoping visible `DataMart` rows for human and API users. |
| `data_mart_principal_scope` | `None` | Secondary callable `(queryset, request=None, view=None) -> queryset` chained after `data_mart_queryset_filter` to restrict AI/service principals to an explicit DataMart allow-list **without** altering `DataMartPermission` visibility for human users. |
| `term_queryset_filter` | `None` | Callable scoping visible `Term` nodes (enforced across `/terms/`, `/terms/tree/`, `pivot`, `facet-counts`, positive `terms`, and negative `exclude_terms`). |
| `entity_queryset_filter` | `None` | Callable enforcing row-level security (RLS) on `Entity` querysets across list, detail, `pivot`, `facet-counts`, and `similar`. |
| `similarity_source_queryset_filter` | `None` | Callable `(queryset, request=None, view=None) -> queryset` scoping which source entities can be referenced via `?similar_to=<id>` (e.g., allowing cross-mart routing from a `Patient` into an expert `Doctor` DataMart while enforcing `AgentDataMartScope` boundaries). |
| `similarity_profile_term_filter` | `None` | Callable `(terms_qs, request=None, view=None, mode='similarity') -> terms_qs` stripping operational/workflow status tags (or demographic sex/age axes in `mode="routing"`) from similarity profiles. |
| `similarity_ancestor_closure` | `None` | Optional callable `(term_ids) -> dict[int, set[int]]` supplying secondary multi-parent DAG ancestors (e.g., 3,600+ multi-parent HPO nodes) beyond primary MPTT `lft`/`rght`. |
| `similarity_conflict_terms` | `None` | Optional callable `(raw_source_term_ids, slot_term_ids, request=None, view=None) -> list[dict]` injecting domain-specific bidirectional polarity conflicts (e.g., confirmed `present` vs `absent` findings) into `xor_conflicts` and `strict_xor=true`. |
| `similarity_relation_terms` | `None` | Optional sequence of relation `Term` slugs/PKs (or callable `(db_alias='default') -> sequence`) promoting semantic `EntityRelation` links (e.g., `diagnosed-disease -> Disease`) into IC-weighted virtual leaf slots under their target entities' `OR_RULE` taxonomic parent terms. |
| `similarity_relation_target_labels` | `None` | Optional callable `(target_entity_ids, db_alias='default') -> dict[int, str]` providing localized labels for `EntityRelation` targets in `query_profile`, `exact_matches`, and `generalized_matches`. |
| `term_facets` | `True` | Controls whether list endpoints compute `potential_terms_ids` / `real_terms_ids` (`?facets=false` skips computation per request). |
| `attachments_access_mode` | `'public'` | Storage & streaming policy for `EntityFile` / `EntityImage` attachments: `'public'` (direct static URLs + `/download/`), `'protected'` (`is_public=False`, private storage, storage path redaction, authorized `/download/` only), or `'hybrid'` (delegates per entity to `entity.get_attachment_is_public(attachment_kind, request)`). |
| `attachments_use_folders` | `True` | Whether uploaded attachments auto-create per-user `filer.Folder` trees (`False` stores folderless blobs for minimal DB footprint and strict least-privilege SQL schemas). |
| `attachments_max_upload_bytes` | `20 * 1024 * 1024` | Maximum allowed per-file upload size in bytes (default `20 MiB`). |
| `attachments_allowed_extensions` | `None` | Optional explicit tuple of lowercase extensions (e.g. `('.pdf', '.jpg', '.png', '.webp', '.docx', '.odt')`); dangerous web/script extensions (`.html`, `.svg`, `.js`, etc.) are blocked unless `attachments_allow_unsafe_web_types=True`. |
| `attachments_allow_unsafe_web_types` | `False` | Fail-closed XSS guard blocking executable/active web formats (`.html`, `.xhtml`, `.svg`, `.xml`, `.js`, `.swf`) and disguised `<script>`/`<svg>` payloads. |
| `attachments_inline_mime_types` | `('application/pdf', 'image/jpeg', 'image/png', 'image/webp', 'image/gif')` | Allow-list of MIME types permitted to stream with `Content-Disposition: inline` on `/download/?inline=1`; all other types (including `.docx` / `.odt`) are forced to `Content-Disposition: attachment`. |
| `protected_files_accel_prefix` | `None` | Optional internal Nginx prefix (e.g. `'/_internal_attachments'`) enabling zero-copy `X-Accel-Redirect` handoff after DRF authentication & RLS checks in `'protected'` / `'hybrid'` mode. |
| `attachments_delete_grace_seconds` | `None` | Optional integer grace window (in seconds, e.g. `900` for 15 minutes) during which the uploading owner may `DELETE` an erroneously attached file via `IsFilerFileOwnerOrReadOnly` (`None` = unlimited owner delete; active superusers remain unrestricted). |
| `attachments_cleanup_orphan_files_on_delete` | `True` | Automatically deletes unreferenced `filer.File` / `filer.Image` rows, thumbnails, and physical storage bytes when an `EntityFile` / `EntityImage` / `DataMartImage` is deleted via REST. |

### 2.1. Managed REST CRUD, DRF Browsable API & Writable `DataMart` Specs
- **`EdwBulkSafeMetadata` for DRF Browsable API**: DRF's default `SimpleMetadata` calls `view.get_object()` whenever `PUT` is among `allowed_methods`, which crashes on `BulkModelViewSet` collection routes (`/edw/api/data-marts/`, `/edw/api/terms/`, `/edw/api/entities/`) where `PUT` represents `bulk_update` without a URL `pk`. `BaseModelViewSet` uses `EdwBulkSafeMetadata` so collection `OPTIONS` and DRF Browsable API HTML forms render cleanly across both list and detail endpoints.
- **Writable `DataMartDetailSerializer` fields**: Full REST CRUD on `/edw/api/data-marts/` supports writable `active`, `limit` (`DataMartLimitField`), positive `terms` / `terms_paths`, negative boolean `NOT` exclusions `exclude_terms` / `exclude_terms_paths`, relational filters `relations_spec` (`[{"term_id": ..., "direction": "f"|"b"|"r", "subject_ids": [...]}]`), and read-only introspection `relations_detail`.

### 2.2. Dual-Mode Entity File & Image Attachments (`EntityFile` & `EntityImage`)
- **Zero-BLOB Storage Architecture**: Concrete host models inheriting `BaseEntityFile` and `BaseEntityImage` (including cross-app deferred foreign keys to `BaseEntity`) store binary payloads on filesystem/volume storage via `django-filer` (`FILER_STORAGES['public']` and `FILER_STORAGES['private']`), keeping PostgreSQL tables lightweight.
- **Public, Protected & Hybrid Access Modes**:
  - `'public'`: standard catalog/CMS attachments (`is_public=True`).
  - `'protected'`: medical/PII/restricted documents (`is_public=False`), redacting internal storage paths (`file_serial = ""`) and serving bytes exclusively through `/edw/api/entities-files/<pk>/download/` (and nested `/edw/api/entities/<entity_pk>/files/<pk>/download/` with `R2` scope enforcement) after evaluating `entity_queryset_filter`. Responses include `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`, `Content-Security-Policy`, and `X-Frame-Options: SAMEORIGIN` for same-origin Split-View `<iframe src=".../download/?inline=1">` rendering.
  - `'hybrid'`: coexists in one project by calling `entity.get_attachment_is_public(attachment_kind, request)`.
- **Magic-Byte Validation & Safe Open Word (`.docx` / `.odt`) Preview**: Uploads verify magic headers (`%PDF-`, PNG/JPEG/WEBP/GIF via Pillow) and inspect ZIP/XML containers for `.docx` (OpenXML) and `.odt` (ODF Text) with zip-bomb and DTD/XXE guards. `GET .../preview/` extracts macro-free plain-text paragraphs for side-by-side Split-View inspection while `/download/` enforces `Content-Disposition: attachment` on office documents.
- **Time-Bounded Owner Retraction & Physical Disk Cleanup**: Setting `attachments_delete_grace_seconds` (e.g. `900`) lets an owner retract an accidentally uploaded file within the grace window while preserving superuser administrative cleanup; `cleanup_orphan_filer_object` unlinks storage bytes as soon as the final reference is removed.

### Additional Hardening Settings
- **`REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None`**: Fully supported across all `edw` views, permissions, serializers, and DataMart checks (no assumption that `request.user` is an `AnonymousUser` object, and `None == None` owner comparisons are explicitly guarded).
- **`EDW_ENTITY_ATTRIBUTES = {'use_additional_characteristics_or_marks': False}`**: Skips queries against optional `AdditionalEntityCharacteristicOrMark` tables when running under least-privilege PostgreSQL roles that do not grant access to unused auxiliary tables.
- **`RESTMeta.exclude` & `ordering_fields`**: Fields excluded in a model's `RESTMeta` are automatically stripped from `EntityOrderingFilter`, preventing side-channel sorting by hidden/PII columns.

---

## 3. Bulk Mutation Safety Guarantees (`R1–R5`)

When `read_only=False` and bulk operations ([InfLabs `djangorestframework-bulk` `0.3.0a2`](https://github.com/infolabs/django-rest-framework-bulk/tree/1c38f85f80d857cc5c8ce311e4bbe718acb46955)) are enabled, `django-edw` enforces strict fail-closed safety invariants verified by **204 mandatory runtime safety tests**:

1. **`R1` — Default-Deny Collection `DELETE`**: Unfiltered or undeclared-scope bulk `DELETE` requests on collections are denied by default; bulk deletion requires an explicitly allowed scope and view/object permissions.
2. **`R2` — Nested URL Scope Binding**: On nested routes (e.g., `/terms/<parent_pk>/children/` or `/data-marts/<mart_pk>/entities/`), payload `parent` / query parameters cannot escape or override the URL parent scope.
3. **`R3` — Scoped Upsert & Identity Admission**: Bulk `POST` with explicit IDs only upserts within the caller's admitted queryset scope; unknown or out-of-scope IDs are rejected before validators or hooks execute, and dynamic validators cannot retarget admitted instances.
4. **`R4` — Non-Cascading Subtree & Protected-Row Deletion**: Deleting a `Term` or `DataMart` node refuses implicit MPTT subtree cascades and protected foreign-key cascades, keeping batch callbacks atomic.
5. **`R5` — Single Write-Alias & Read-Replica Fail-Closed Guard**: Multi-DB routers directing writes or routing to a read replica fail closed before validation or mutation (`runtime_tests_safety_alias/`).
