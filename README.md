# Django EDW (`0.2.0`)

🌐 **English** | **[Русский (README.ru.md)](README.ru.md)**

**Django EDW** is an **Operational Semantic Master Data Management (MDM), Faceted DataMart Engine, and Native AI-Agent Layer ("Graft for EDW")** built on **Django 6.1** (compatible with `Django>=5.2,<6.2`), **Django REST Framework 3.18**, and **PostgreSQL**.

Unlike traditional split architectures where transactional CRUD apps, faceted search engines, and BI semantic layers are separated by fragile ETL pipelines, `django-edw` unifies them on a single PostgreSQL database:

1. **Polymorphic Master Entities (`Entity`)** — typed domain models (`django-polymorphic`) with `django-fsm-2` lifecycles, typed relations (`EntityRelation`), dynamic characteristics/marks, and batch-prefetched REST serialization.
2. **Boolean Semantic Classification Tree (`Term`)** — an MPTT hierarchy where every node simultaneously acts as a controlled-vocabulary concept, a dynamic UI facet, a folder composition rule (`OR`, `XOR`, `AND`), an argument to first-class boolean negation (`NOT`), or an exact-match ontology anchor (`system_flags.exact_match`).
3. **Declarative Data Marts (`DataMart`)** — zero-SQL projections defined by positive `terms` and negative `exclude_terms` that serve **simultaneously** as a human faceted web view, a server-side analytical REST/pivot endpoint, and a sandboxed authorization boundary for AI agents (`data_mart_principal_scope`).
4. **Native MCP Analytics, Managed CRUD, Neuro-Symbolic System-One & Hybrid RAG Layer (`edw.ai` + `edw.knowledge` + `mcp/edw_mcp/`)** — an integrated domain-adaptive ontology classifier & active-learning distillation engine ([EagerBeager/laya-edw-s1](https://huggingface.co/EagerBeager/laya-edw-s1) `v0.5.0`, `322M` ONNX FP32/INT8, CPU `p95 ~79 ms` with `0 MB` GPU VRAM; base dataset compiled from open-source online media sources) and an ontology-grounded **Hybrid Knowledge RAG engine (`edw.knowledge`)** (`PostgreSQL 16 FTS` + L2-normalized `ONNX float16` dense embeddings + `Anchored RRF`) paired with a zero-dependency MCP server and interactive MCP App (`ui://edw-mcp/analytics.html`) exposing **16 universal tools** (7 analytical read tools + 4 managed CRUD/tagging tools + 3 System-One AI tools `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset` + 2 Hybrid RAG tools `edw_knowledge_search`, `edw_knowledge_status`) to explore schemas, run boolean cohort queries, retrieve ontology-scoped knowledge chunks, map free text onto flat and multi-thousand-node hierarchical ontologies (`flat` / `cascade` / `hybrid_rerank` with paired `present`/`absent` polarity), route cases to specialists (`edw_find_similar`), and distill domain ONNX checkpoints without raw SQL or PII exposure (**~98.7% context token reduction**).

---

## Architecture at a Glance

```mermaid
flowchart LR
    subgraph PG["PostgreSQL 16 (Zero-ETL Operational + Analytical Core)"]
        E["Polymorphic Entities\n(FSM · Relations · Attributes)"]
        T["Boolean Term Tree (MPTT)\nOR · XOR · AND · NOT · exact_match"]
        DM["Declarative DataMarts\nterms + exclude_terms"]
        E <--> T
        T --> DM
    end

    subgraph API["Django 6.1 + DRF 3.18 + edw.ai + edw.knowledge (Core & EDW_REST Policy)"]
        REST["Faceted List, Managed CRUD & Bulk API · /data-marts/ · /terms/ · /entities/"]
        PIVOT["Server-Side Analytics & Similarity · /pivot/ · /facet-counts/ · /similar/"]
        S1["Neuro-Symbolic AI edw.ai · Laya-EDW-S1 ONNX · flat · cascade · hybrid_rerank"]
        RAG["Hybrid Knowledge RAG edw.knowledge · PG16 FTS + ONNX float16 + Anchored RRF"]
        SCOPE["Zero-Trust Hooks, Zero-PII Scrubbers & write_backend"]
    end

    subgraph Consumers["Human & AI Consumers"]
        UI["Portal, Modern Admin (S1) & React 18/19 UI"]
        MCP["edw-mcp ('Graft for EDW') · 16 Core Tools (Read + CRUD + S1 + RAG) + MCP App UI"]
        EXT["Tier-2 Domain Extensions · edw-publisher · GoGen MDM"]
    end

    DM --> SCOPE --> REST & PIVOT & RAG
    E & T --> S1 & RAG --> REST & MCP
    REST & PIVOT --> UI
    REST & PIVOT --> MCP
    MCP <--> EXT
```

---

## Key Capabilities in `0.2.0` (`mission/edw-modernize`)

| Subsystem | Capabilities |
|---|---|
| **Full Boolean Tree Algebra** | Folder rules `OR_RULE`, `XOR_RULE`, `AND_RULE` plus first-class boolean negation **`NOT`** (`SemanticNode('not')` compiled to a single De Morgan `NOT EXISTS` anti-join). Supports `DataMart.exclude_terms`, `?exclude_terms=`, signed `?terms=51,-52`, and `EDW_SEMANTIC_FILTER['cnf_limit']` (`16`) to prevent CNF explosion on `OR`-over-`AND` trees. |
| **Ontology & DAG Exact-Match (`exact_match`)** | `BaseTerm.SYSTEM_FLAGS.exact_match` disables automatic subtree expansion on designated branches — enabling asymmetric DAG projections (e.g., upward ancestor closure for positive clinical findings alongside downward descendant closure for verified negative assertions). |
| **Server-Side Analytics Without SQL** | `GET /edw/api/entities/pivot/` and `/edw/api/data-marts/<pk>/entities/pivot/` compute 1D & 2D cross-tabulations (`rows × cols`) with automatic `bucket_semantics` (`mutually_exclusive` for `XOR` vs `overlapping` for `OR`), `unassigned` counts, marginal unique totals, and `total_distinct_entities`. `GET .../entities/facet-counts/` serves bounded multi-level facet count trees. Both endpoints compose natively with `?group_by=<mode>&alike=<id>`. |
| **Declarative Entity Grouping & Drill-Down (`group_by` / `alike`)** | Pure Django 5.2 / 6.1 ORM `EntityQuerySet.group_by(*fields)` and `alike(pk, *fields)` with null/empty singleton safety (`__singleton__:<pk>`), deterministic priority-representative selection (`_group_rep_priority`), `RESTMeta.group_by_modes` (`?group_by=<mode>&alike=<id>&ordering=-group_size`), `prepare_group_by_queryset` hook, and per-representative `group_size` / `alike` / `get_group_extra()` serialization. |
| **Hybrid Semantic Similarity & Routing (`semantic_similar` / `/similar/`)** | Combines hard boolean DataMart / `NOT` constraints with Information-Content (IC) weighted MPTT/DAG similarity (asymmetric Tversky-IC + 1-to-1 Lin MICA alignment + virtual taxonomic `EntityRelation` slots via `similarity_relation_terms` + axis-scoped candidate excess `axis_scoped_excess` + `AND`-axis coverage + `XOR`/polarity conflict penalties). Supports `mode="similarity"` ($\theta=0.75$, Phenomizer / case-based retrieval), `mode="routing"` ($\theta=1.0$, Jinn-style best-matching executor/expert dispatch without penalizing broad portfolios; legacy `get_similar` delegates here with `DeprecationWarning`), and `mode="symmetric"` ($\theta=0.50$), returning full `source_entity` summary cards and match explanations (`exact_matches`, `generalized_matches`, `missing_terms`, `xor_conflicts`). |
| **PostgreSQL-Tuned Performance & Optional Rust/PyO3 Kernel (`edw_accel 0.3.0`)** | Benchmarked on **1,000,000 entities / 7.64M–7.7M term links** on PostgreSQL 16 and **21,262 clinical entities / 4,648 HPO+disease terms**: single-query `SELECT DISTINCT` facet boundary resolution (`2.7s → ~0.15–0.20s`), `OR`-over-`AND` execution (`4.8s → ~0.43s`), single-pass `4×62-bit BIGINT BIT_OR` `/entities/facet-counts/` (`875 ms / 7.4 MB disk spill → 293 ms / 0 kB disk spill`), level-wise BFS `/terms/tree/` (`1,266 ms → 77.3 ms`, **`16.4×`**), flat `_AttrTermNode` + process-local `BaseTerm.cached_decompress` avoiding `BitHandler`/`gettext_lazy` Redis unpickling (**`7×`** lower Python CPU on entity lists), and `16,384`-node S1 cascade tree preloading. Keeping `django-edw` 100% pure-Python (`py3-none-any`), the optional **`edw-accel` (`rust/edw-core-rs/`, `PyO3 abi3-py312` + `rayon`)** wheel accelerates Phase-2 DAG `TermICIndex` similarity/routing (`>400×` kernel, **`20.7×`** end-to-end `/entities/similar/` `3,067 ms → 147.9 ms`, whole-cohort `score_cohort_topk_matrix` at `1,167 entities/s`), in-memory `float16` RAG retrieval (`Float16VectorIndex`, **`257×`** on `20,000×1024d` vectors at `3.1 ms` with `0 MB` per-query TOAST `BYTEA` reads and `10,000`-entity `top_crosslink_pairs`), and single-pass Aho-Corasick HTML auto-linking (`SurfaceAutolinker`, **`2,123×`** across `10,000+` titles) with automatic pure-Python fallback. |
| **Zero-Trust REST Policy, Managed CRUD & Bulk Safety** | Central `EDW_REST` configuration (`read_only`, `resource_read_only`, `resource_permission_classes`, `write_backend`, `enable_auth_urls`, `enable_rebuild_urls`, `allowed_entity_models`, `entity_queryset_filter`, `term_queryset_filter`, `data_mart_queryset_filter`, `data_mart_principal_scope`, `similarity_*` hooks), `EdwBulkSafeMetadata` for DRF Browsable API write forms on bulk collections, writable `DataMart` `exclude_terms` / `relations_spec`, `UNAUTHENTICATED_USER = None` hardening, least-privilege DB role compatibility, and R1–R5 bulk mutation guards (`204` mandatory runtime safety cases). |
| **Dual-Mode Entity File & Image Attachments** | Filesystem/volume-backed `BaseEntityFile` and `BaseEntityImage` on `django-filer` (`0` DB BLOB bloat) governed by `EDW_REST["attachments_access_mode"]`: `'public'` (direct static/CDN URLs), `'protected'` (`is_public=False`, private storage outside `/media/`, path redaction, Zero-Trust `entity_queryset_filter` `/download/?inline=1` streaming or Nginx `X-Accel-Redirect` with `nosniff`, `private, no-store`, and `CSP`), and `'hybrid'` (`entity.get_attachment_is_public()`), plus magic-byte & OpenXML/ODF (`.docx` / `.odt`) validation, plain-text `/preview/`, time-bounded owner retraction (`attachments_delete_grace_seconds`), and orphan storage cleanup (`attachments_cleanup_orphan_files_on_delete`). |
| **Modernized React 18/19 Faceted Rubricator, Zero-FOUC `edw.min.css` & WCAG 2.2 AA UI** | Unified 5-state boolean facet tree across `OR` and `XOR`: explicit selection (`[✓]` filled `--edw-accent` checkbox for `OR`, `(•)` filled `--edw-accent` radio for `XOR` / `All`), ancestor trunk (`[v]`), unified slice-participation indicator (`[▪]` / `(•)` `#9fb0bc` on all unnarrowed or descendant non-excluded real-match `rils` terms, automatically cleared on `0`-match `.is-dimmed` nodes and sibling-filtered branches), and first-class boolean `NOT` exclusion (`[−]` button + `Alt+click` on both `OR` and `XOR` facets, clearing positive `XOR` siblings while supporting multiple exclusions inside an `XOR` group, `.dm-active-bar` polarity chips). Auto-hides the rubricator quick search (`.dm-facet-search-wrap`) when selectable visible term count is `<= 10` (`FACET_SEARCH_MIN_TERMS = 10`, overrideable via `data-facet-search="always" \| "off"`), includes a non-linear chronological `DateRangeFilter` (`data-date-filter="auto" \| "sidebar" \| "toolbar" \| "off"`, year pills, density histogram, URL hash `date_from`/`date_to`), ships a deterministic precompiled stylesheet `edw/css/edw.min.css` (`data-edw-stylesheet`) themeable via `--edw-*` custom properties (including ГОСТ Р 52872 inverse `wb` high-contrast schemes), and implements full WAI-ARIA 1.2 roles (`role="checkbox"` / `role="radio"`, `aria-checked="mixed"`, `role="listbox"` keyboard dropdowns), `24×24px` touch targets, `prefers-reduced-motion: reduce`, and Django 5/6 Admin dual-theme parity. |
| **Neuro-Symbolic System-One Engine (`edw.ai` / `Laya ONNX`)** | Domain-agnostic engine mapping unstructured text and `Entity` records onto boolean `Term` hierarchies ([EagerBeager/laya-edw-s1](https://huggingface.co/EagerBeager/laya-edw-s1)): three ontology compilation modes — **`flat`** (`XOR -> choice`, `OR -> noul`/`choice_multi`), **`cascade`** (top-down MPTT beam traversal $O(\text{depth} \times \text{beam\_width})$ for $10^2$–$10^4$-node trees), and **`hybrid_rerank`** (bilingual FTS/lexical `recall_provider` + 4-way assertion polarity `present` / `absent -> negation_root` / `family_or_history` / `not_applicable` + `normalize_mptt_specificity`). Ships pluggable Zero-PII scrubbers (`BaseScrubber`), multi-backend decision chains (`pull_worker`, `laya_onnx`, `laya_http`, `jev`, `stub`) with uncertainty escalation, a domain `root_skip_resolver` that keeps S1 away from facets a host derives deterministically (e.g. clinical sections projected from a controlled diagnosis dictionary), separate `neural_p` / `lexical_prior` fields next to every suggested `confidence`, a TTL purge of scrubbed job payloads (`job_retention_hours`, `manage.py edw_ai_purge_jobs`), zero-inbound-port GPU/CPU pull-worker (`edw-ai-worker --hf-repo EagerBeager/laya-edw-s1 --token-file … --ca-cert …`), isolated trainer (`edw-distill-trainer`), `BaseAIModelArtifact` registry with pluggable `GateProfile` (`taxonomy_core`, `clinical_mdm`, custom profiles) and `< 1 s` Double-Buffer Hot-Swap, 1-click `✨ Авторазметка ИИ (S1)` & bulk action in `ModernEntityAdmin`, `manage.py edw_autotag_s1`, and `/edw/api/ai/*` endpoints. |
| **Ontology-Grounded Hybrid RAG (`edw.knowledge`)** | Reusable Zero-ETL hybrid retrieval subsystem over PostgreSQL 16 (`tsvector` FTS + optional `pg_trgm` + L2-normalized `float16` dense vectors in `bytea` with vectorized NumPy SIMD dot-product or auto-detected `pgvector` HNSW + **Anchored Reciprocal Rank Fusion** with `>= 55%` relative cutoff). Ships two abstract bases — `BaseKnowledgeChunk` (`SearchVectorField` + `GinIndex`) and `BaseKnowledgeChunkCore` (scalar-only heap columns + functional `pg_catalog` GIN `tsvector` helper `functional_fts_tsvector_sql` for zero-extension / strict-schema deployments) — pluggable `ChunkBuilder` & `Zero-PII` scrubbers, boolean `DataMart` / `Term` / `NOT` (`exclude_terms`), `visibility_scope`, and `exclude_negated` polarity pre-filtering, extractive GEO `answer_capsule`, 4-tier `embedding_chain` (`http` via `python -m edw.knowledge.serve`, `local_onnx`, zero-inbound-port `pull_worker` via `edw-ai-worker --embed-model-dir …` supporting ARM64 `FP16` and x86_64 `INT8` `Qwen3-Embedding-0.6B-ONNX` `1024d` / `multilingual-e5-small` `384d`, and lexical `noop`), `manage.py rebuild_knowledge_index`, and `/edw/api/knowledge/{search,status}/`. |
| **Tier-1 AI Layer ("Graft for EDW")** | `mcp/edw_mcp/` provides **16 core tools**: 7 analytical read tools (`edw_list_datamarts`, `edw_datamart_map`, `edw_search_terms`, `edw_query_entities`, `edw_find_similar`, `edw_pivot`, `edw_analytics_workspace`) + 4 managed CRUD tools (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities`, gated by `EDW_MCP_ALLOW_WRITES`) + 3 System-One AI tools (`edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset`) + 2 Hybrid RAG tools (`edw_knowledge_search`, `edw_knowledge_status`), interactive chart/heatmap/similarity UI resource `ui://edw-mcp/analytics.html`, headless bot mode (`EDW_HEADLESS=1`), role-scoped `EDW_MCP_PROFILE`, built-in Graft token-savings telemetry, and `EDW_MCP_EXTENSIONS` plugin loading. |

---

## Applicability & Open-Source Positioning

`django-edw` is **not** a columnar big-data warehouse (`ClickHouse`, `Greenplum`) and **not** a simple flat tagging library (`django-taggit`). It occupies the intersection of **operational MDM**, **ontological cohort engines**, and **AI semantic layers**:

| System Class / Examples | Where `django-edw` Wins | Where the Alternative Fits Better |
|---|---|---|
| **Clinical Cohort Warehouses** (`i2b2`, `OHDSI OMOP + ATLAS`, `CSIRO Pathling`) | **Zero-ETL unity**: live operational intake, FSM workflows, clinician/operator UI, and analytical DataMarts run on one compact PostgreSQL node (~600 MB RAM, no JVM/Spark/Athena multi-GB ETL). Native `OR/XOR/AND/NOT` + `exact_match` handles 37k-edge DAG ontologies (such as HPO) in milliseconds. | Temporal event-sequence cohort definitions (*"Event A occurred ≥180 days before Event B"*) across `10⁷–10⁸` multi-hospital EHR rows (`OMOP ATLAS`, `Pathling` on Spark). |
| **Scientific & Biobank Registries** (`MOLGENIS EMX2`) | Deep Django ORM customization, `django-fsm-2` state machines, boolean MPTT facet algebra with automatic active-facet calculation, and built-in Zero-PII MCP server (`edw_mcp`). | Turnkey tabular registry/form generation from CSV/EMX2 schemas without writing Python/Django models. |
| **Headless BI & MCP Semantic Layers** (`Wren AI`, `Cube Core`) | Native hierarchical/DAG subsumption, `XOR` vs `OR` bucket semantics, built-in human web DataMarts alongside MCP, and per-agent DataMart sandboxing (`data_mart_principal_scope`). | Flat relational SQL BI metrics (revenue, orders, dimensions) and pre-aggregations over external cloud data warehouses. |
| **Enterprise PIM / MDM** (`Pimcore`, `OpenDXP`) | Python 3.12 / Django 6.1 ecosystem, BSD-3-Clause open-source license, first-class analytical `/pivot/` API, and native AI-agent tooling. | Turnkey e-commerce DAM/CMS publishing suites on PHP/MySQL. |

### Sweet Spot vs Honest Architectural Boundaries
- **Optimal scale**: **`10³ – 10⁶` entities** (and up to `~10⁷` entity-term links) on PostgreSQL 15/16 — enterprise MDM/reference-data hubs, clinical & rare-disease registries, biobanks, engineering & B2B product catalogs, and multi-tenant analytical portals.
- **Measured AI efficiency**: across 9 benchmarked clinical genetics queries on a live 736-patient / 37k-edge HPO registry, the two-tier `edw_mcp` + domain extension stack compressed **416 equivalent REST calls (`341,944` tokens)** into **9 MCP calls (`4,280` tokens)** — saving **98.7% of context window tokens** with **0 PII records exposed**.
- **When NOT to use `django-edw` alone**:
  - High-volume append-only telemetry or `10⁸+`-row OLAP scans (pair with `ClickHouse` or `DuckDB`).
  - Native longitudinal interval algebra in the base filter (implement domain-specific timeline endpoints as Tier-2 extensions).

---

## Quick Usage Examples

### 1. Boolean Faceted Queries (`OR` / `XOR` / `AND` + `NOT`) via REST

```http
# Include entities in branch 51 (and its active descendants),
# while excluding subtrees 221 and 223 via a single NOT EXISTS anti-join:
GET /edw/api/data-marts/cohort-registry/entities/?terms=51,-221,-223

# Equivalent explicit exclusion parameter (accepts term IDs):
GET /edw/api/data-marts/cohort-registry/entities/?terms=51&exclude_terms=221,223

# Collapse longitudinal visits or family trios by a declarative group_by mode,
# then drill down into all members similar to representative entity 42:
GET /edw/api/data-marts/cohort-registry/entities/?group_by=family&ordering=-group_size
GET /edw/api/data-marts/cohort-registry/entities/?group_by=family&alike=42
```

### 2. Server-Side 2D Cross-Tabulation (`pivot`) Without SQL

```http
GET /edw/api/data-marts/cohort-registry/entities/pivot/?rows=clinical-sections&cols=inheritance&exclude_terms=1042&top_n=20
```

Returns exact distinct entity intersections, `row_totals`, `col_totals`, `unassigned`, `total_distinct_entities`, and explicit axis `bucket_semantics` (`"overlapping"` for `OR` axes so clients/LLMs never falsely sum overlapping percentages to 100%, vs `"mutually_exclusive"` for `XOR` axes).

### 2b. Hybrid Semantic Similarity & Expert Routing (`similar`)

```http
# Find top-10 semantically similar cases to entity 142 (Tversky-IC θ=0.75 + Lin MICA),
# while strictly filtering out XOR / polarity conflicts:
GET /edw/api/data-marts/cohort-registry/entities/similar/?similar_to=142&mode=similarity&strict_xor=true&limit=10

# Route a complex case (or explicit target profile) to the best-matching executor/specialist (θ=1.0):
GET /edw/api/data-marts/expert-profiles/entities/similar/?similar_to=142&mode=routing&limit=5
```

### 3. Zero-Trust `EDW_REST` Policy & AI-Agent DataMart Sandboxing

```python
# settings.py
EDW_REST = {
    "read_only": False,
    "resource_read_only": {"data_mart": False, "term": False, "entity": False},
    # Optional custom write backend (e.g. least-privilege PostgreSQL SECURITY DEFINER RPC):
    "write_backend": "myapp.edw_crud.ManagedEdwWriteBackend",
    "enable_auth_urls": False,
    "enable_rebuild_urls": False,
    "allowed_entity_models": ("patient", "clinicalcase"),
    "entity_queryset_filter": "myapp.edw_policy.filter_entities",
    "term_queryset_filter": "myapp.edw_policy.filter_terms",
    "data_mart_queryset_filter": "myapp.edw_policy.filter_datamarts",
    # Restricts AI service accounts to an explicit allow-list of DataMarts
    # without hiding those DataMarts from human clinicians/analysts:
    "data_mart_principal_scope": "myapp.edw_policy.scope_agent_datamarts",
    # Optional: promote semantic EntityRelation links (e.g. specific diagnoses)
    # into IC-weighted virtual taxonomic slots in /entities/similar/:
    "similarity_relation_terms": ("diagnosed-disease",),
    # Dual-mode EntityFile / EntityImage attachments ('public' | 'protected' | 'hybrid'):
    "attachments_access_mode": "protected",
    "attachments_use_folders": False,
    "attachments_max_upload_bytes": 20 * 1024 * 1024,
    "attachments_allowed_extensions": (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".docx", ".odt"),
    "attachments_delete_grace_seconds": 900,
    "attachments_cleanup_orphan_files_on_delete": True,
}
```

### 4. Launching the Native MCP Server (`edw-mcp`)

```bash
EDW_BASE_URL=https://mdm.example.internal \
EDW_USER=mcp_analyst \
EDW_KEYCHAIN_SERVICE=edw-mcp \
python -m edw_mcp.server --extensions mydomain_mcp
```

In MCP tools (`edw_datamart_map`, `edw_query_entities`, `edw_pivot`), any term slug, path, or ID can be negated with `!` or `-` (for example `terms=["neurodevelopmental", "!hp-0001250"]` or `exclude_terms=["kin-proband"]`), and cohorts can be deduplicated or drilled into via `group_by` / `alike` (plus `expand_group_by` in `edw_tag_entities` for batch tagging whole families or longitudinal series from one representative ID).

---

## Documentation Guides

| Topic | English | Русский |
|---|---|---|
| **Architecture, Benchmarks & Open-Source Comparison** | [docs/en/architecture-and-applicability.md](docs/en/architecture-and-applicability.md) | [docs/ru/architecture-and-applicability.md](docs/ru/architecture-and-applicability.md) |
| **Boolean Semantic Algebra (`OR/XOR/AND/NOT`, `exact_match`) & DataMarts** | [docs/en/semantic-algebra-and-datamarts.md](docs/en/semantic-algebra-and-datamarts.md) | [docs/ru/semantic-algebra-and-datamarts.md](docs/ru/semantic-algebra-and-datamarts.md) |
| **Analytical REST API (`pivot`, `facet-counts`), `EDW_REST` Security & Bulk Safety** | [docs/en/rest-analytics-and-security.md](docs/en/rest-analytics-and-security.md) | [docs/ru/rest-analytics-and-security.md](docs/ru/rest-analytics-and-security.md) |
| **AI / MCP Layer — "Graft for EDW" (`edw_mcp` & `EDW_MCP_EXTENSIONS`)** | [docs/en/mcp-graft-for-edw.md](docs/en/mcp-graft-for-edw.md) · [mcp/README.md](mcp/README.md) | [docs/ru/mcp-graft-for-edw.md](docs/ru/mcp-graft-for-edw.md) · [mcp/README.ru.md](mcp/README.ru.md) |
| **Real-World Patterns & Case Studies (MDM, Bioinformatics/HPO, Zero-PII AI)** | [docs/en/use-cases.md](docs/en/use-cases.md) | [docs/ru/use-cases.md](docs/ru/use-cases.md) · [docs/edw_bioinformatics_overview.md](docs/edw_bioinformatics_overview.md) |
| **Optional Native Rust / PyO3 Accelerator (`edw_accel 0.3.0`)** | [rust/edw-core-rs/README.md](rust/edw-core-rs/README.md) | [rust/edw-core-rs/README.md](rust/edw-core-rs/README.md) |
| **Sphinx Concept Index & Frontend Build Notes** | [docs/index.rst](docs/index.rst) · [frontend/docs/readme.txt](frontend/docs/readme.txt) | [docs/index.rst](docs/index.rst) · [frontend/docs/readme.txt](frontend/docs/readme.txt) |

---

## Verified Runtime Matrix, Isolated Installation & Provenance

- **Verified runtime matrix**: **CPython 3.12.3 · Django 6.1.4 (declared range `Django>=5.2,<6.2`) · Django REST Framework 3.18.3**, using [InfLabs `djangorestframework-bulk` `0.3.0a2`](https://github.com/infolabs/django-rest-framework-bulk/tree/1c38f85f80d857cc5c8ce311e4bbe718acb46955) (exact commit `1c38f85f80d857cc5c8ce311e4bbe718acb46955`, not upstream PyPI `0.2.1`).
- **Canonical reproducible build & offline safety gate**: **[INSTALL.md](INSTALL.md)** (`scripts/check_safety.sh` + `scripts/check_clean_source.py`). It requires an offline verified wheelhouse and the pinned React 18 frontend bundle (`scripts/safety-inputs.json`), builds the wheel deterministically twice, verifies SHA-256 and `RECORD` integrity, and runs the **204 mandatory runtime safety cases** (`runtime_tests/` + `runtime_tests_safety_alias/` + `runtime_tests_attachments/`) plus migration drift checks.
- **Static analysis & developer toolchain (Astral `uv` + `Ruff` + `ty`)**:
  - `pyproject.toml` declares a PEP 735 `[dependency-groups]` `dev` group (`ruff`, `ty`, `django-stubs`, `djangorestframework-stubs`, `pytest`, `pytest-django`) that does not alter runtime wheel `METADATA` or replace the air-gapped offline release gate in [INSTALL.md](INSTALL.md).
  - `ruff.toml` enforces high-signal runtime bug rules (`E9`, `F6`, `F7`, `F811/F821/F822/F823`, `flake8-bugbear` `B006/B007/B012/B020/B023/B025/B026`, PEP 484 explicit `Optional` `RUF013`).
  - `ty.toml` configures zonal static type checking with Astral `ty`: strict contract checking on `mcp/edw_mcp/`, `backend/edw/ai/`, and pure `backend/edw/knowledge/` primitives (Zone A), application/REST/admin verification across `backend/edw/` (Zone B), and `if TYPE_CHECKING:` deferred ORM base-model resolution in `backend/edw/models/` + `edw/deferred.py` (Zone C).
  ```bash
  uv sync --group dev
  uvx ruff check --no-cache .
  uv run ty check
  ```
- **Scope boundaries of the library gate**:
  - `django-edw` is a library core (`edw` package only), not a turnkey Service Desk product.
  - Optional extras declared in `pyproject.toml` (`admin`, `task`, `geo`) are outside the mandatory runtime gate and require separate validation if enabled by a host project.
  - Legacy Django 1.x/2.x demo apps, abandoned third-party shims (`six`, `djangorestframework-filters`, `djangorestframework-recursive`, `django-salmonella`, `pytils`, `simplejson`, `haystack`), Webpack 4 build files, and unmaintained auxiliary auth packages (`email_auth`, `social_extra`) were removed from the active tree ([docs/legacy-cleanup/README.md](docs/legacy-cleanup/README.md)). Historical E12 audit snapshots in [docs/neural-analysis/README.md](docs/neural-analysis/README.md), `docs/legacy-cleanup/`, `docs/_build/`, and root `edw-*-report.json` files are preserved unmodified as provenance artifacts.

---

## License

Released under the [BSD-3-Clause License](LICENSE.txt).
