# Architecture, PostgreSQL Benchmarks & Open-Source Positioning

🌐 **English** | **[Русский](../ru/architecture-and-applicability.md)** · [Back to README](../../README.md)

---

## 1. Architectural Profile: Operational Semantic Core (Zero-ETL)

Most data-intensive systems split operational work and cohort/faceted analytics across separate engines:
- an OLTP database for workflows and data entry;
- a search cluster (Elasticsearch / OpenSearch) for faceted filtering;
- an analytical warehouse or semantic layer (`i2b2`, `OMOP`, `Cube`, `Wren AI`) fed by scheduled ETL jobs;
- ad-hoc glue scripts or SQL agents for AI assistants.

**`django-edw` eliminates that split** for domains up to `~10⁶` master entities by combining three tightly coupled primitives directly on **PostgreSQL**:

1. **Polymorphic Master Entities (`BaseEntity`)**:
   - Concrete domain models inherit from a materialized `Entity` root (`django-polymorphic`), sharing a unified `entity_terms` link table, typed graph edges (`EntityRelation`), `django-fsm-2` lifecycle transitions, and dynamic characteristics/marks.
2. **Boolean Classification Tree (`BaseTerm`, MPTT)**:
   - Every node is simultaneously a dictionary concept, a UI facet, and an operator in a formal boolean expression (`OR_RULE`, `XOR_RULE`, `AND_RULE`, first-class negation `NOT`, and `system_flags.exact_match`).
3. **Declarative Data Marts (`BaseDataMart`)**:
   - Named views defined without SQL via `terms` and `exclude_terms`, custom ordering, view components, and permission hooks. The exact same `DataMart` definition governs:
     - the interactive web portal / clinician or operator workspace;
     - the REST list, `/pivot/`, and `/facet-counts/` endpoints;
     - the sandboxed visibility boundary of AI agents via `EDW_REST['data_mart_principal_scope']` and `edw_mcp`.

As soon as a transaction commits (for example, an incoming ERP/1C record, a bot submission, or a specialist's review), the entity immediately reflects across all faceted DataMarts, 2D cross-tabulations, and MCP agent queries (**Zero-ETL**).

---

## 2. Comparative Analysis Against Open-Source Alternatives

No single mainstream open-source project replicates the full `Entity + Boolean Term Tree + DataMart + Native MCP` triad. Instead, its responsibilities are typically fragmented across four distinct software categories:

| Platform (License, Stack) | Operational Intake & FSM Workflows | Deep Ontologies & Asymmetric DAGs | Zero-SQL Boolean Facets & Pivot | Native AI / MCP & Zero-PII Sandboxing | Single-Node Offline Footprint | Summary vs `django-edw` |
|---|---|---|---|---|---|---|
| **`django-edw` + `edw_mcp`** (BSD-3-Clause, Python 3.12, Django 5.2, PG 16) | **High** (ORM models, `django-fsm-2`, bulk API, custom UIs) | **High** (MPTT + `OR/XOR/AND/NOT` + `exact_match`) | **High** (`DataMart`, `/pivot/`, `/facet-counts/`) | **High** (`edw_mcp`, MCP App UI, `data_mart_principal_scope`) | **High** (~600 MB RAM, deterministic wheelhouse) | **Unified operational + analytical semantic core** |
| **`i2b2` (+ `SHRINE`)** (MPL 2.0 / Apache 2.0, Java/WildFly, PG/Oracle) | Low (post-ETL analytical sink only) | **High** (`concept_dimension` path trees, `AND/OR/NOT` panels) | **High** (visual cohort builder without SQL) | Medium (no native MCP server) | Medium (Java/WildFly, legacy XML CRC services) | Closest conceptual cousin for boolean ontology trees, but lacks operational MDM and DataMart portals |
| **`OHDSI OMOP CDM + ATLAS`** (Apache 2.0, Java + R/HADES, PG) | Low (strictly secondary post-ETL warehouse) | Medium–High (`CONCEPT_ANCESTOR` closure table) | **High** (temporal sequence cohort logic in ATLAS) | Medium (community MCP wrappers) | Low–Medium (Java + R + multi-GB Athena vocabularies) | Gold standard for multi-site longitudinal pharmacoepidemiology; heavy overkill as an operational MDM core |
| **`MOLGENIS EMX2`** (LGPLv3, Java, PostgreSQL, Vue, GraphQL) | Medium–High (schema-driven forms & CSV/XLSX imports) | Medium (ontology tables, no boolean MPTT rule algebra) | Medium–High (biobank & rare-disease directory templates) | Low–Medium (GraphQL API, no built-in Zero-PII MCP layer) | **High** (Java + PostgreSQL) | Strongest turnkey domain peer for biobank catalogs, less flexible for custom FSM workflows & boolean facet algebra |
| **`CSIRO Pathling`** (Apache 2.0, Scala / Apache Spark, FHIR) | None (analytical engine over FHIR bundles) | **High** (FHIR Terminology `subsumes` / `subsumed_by`) | **High** (`aggregate` operation is a FHIR terminology pivot) | Medium (clean aggregation API, requires MCP wrapper) | Low (JVM + Apache Spark + Ontoserver) | Excellent architectural reference for terminology-aware `/pivot/`, heavy runtime footprint |
| **`Wren AI` / `Cube Core`** (Apache 2.0, Rust/Node/Python) | None (read-only BI semantic layer) | Low (designed for flat star-schema dimensions, not 37k-edge DAGs with negative closure) | Medium (YAML/MDL metrics compiled to SQL; no operational portal) | **High** (Wren Engine ships an MCP server + RLS) | Medium (auxiliary sidecar services) | Strong for flat SQL BI metrics; weak on hierarchical/DAG ontologies and operational workflows |
| **`Pimcore` / `OpenDXP`** (POCL / GPLv3, PHP/Symfony, MySQL) | Medium–High (product PIM admin & workflows) | Low (e-commerce category trees without DAG closure semantics) | Medium–High (`Classification Store`, channel views) | Low (content/catalog focus) | Medium (PHP + MySQL + Redis/OpenSearch) | Similar object-attribute-classification roots, different ecosystem and licensing trajectory |

---

## 3. PostgreSQL 16 Tuning & 1M-Entity Benchmark Results

In `mission/edw-modernize`, `django-edw` dropped legacy MySQL workarounds (`force_index`, keyset chunk loops) and tuned its SQL generation specifically for **PostgreSQL**:

1. **Single-Query Facet Boundary Resolution (`get_related_terms_ids`)**:
   - Replaced multi-chunk Python loops with a single bounded `SELECT DISTINCT term_id ... WHERE entity_id IN (<selection>) AND term_id IN (<boundary>)`.
   - Benchmarked on **1,000,000 entities and 7.7M entity-term links**: facet evaluation dropped from **`2.7 s` to `~0.15–0.20 s`**.
2. **Covering Index for Index-Only Scans (`entity_terms_term_index`)**:
   - Auto-created Django M2M tables index `(entity_id, term_id)` by default, which is suboptimal when probing by `term_id`. `edw.models.migration_operations.entity_terms_term_index` creates the reverse `(term_id, entity_id)` index, enabling PostgreSQL **Index-Only Scans** (~2× faster facet projection).
3. **Bounded CNF Compilation (`EDW_SEMANTIC_FILTER['cnf_limit'] = 16`)**:
   - Up to 16 Conjunctive Normal Form clauses, `semantic_filter` emits flat chains of `EXISTS` subqueries that PostgreSQL turns into fast `Hash Semi Joins` (and `Hash Anti Join` for `NOT`).
   - Above 16 clauses (e.g., `OR` over multiple `AND` branches, which expands exponentially in naive CNF), `semantic_filter` compiles the grouped boolean tree directly without CNF explosion — reducing a 3×3 `OR`-over-`AND` query on 1M entities from **27 `EXISTS` (`4.8 s`) to 10 `EXISTS` (`~0.43 s`)**.
4. **SQL-Fingerprinted Facet Cache (`_get_query_fingerprint`)**:
   - Facet cache keys append `sha1(db | sql | params)` of the underlying filtered queryset, preventing cross-role or cross-filter facet leakage when `entity_queryset_filter` scopes rows per user.
5. **Zero-`N+1` Page Serialization (`prefetch_entities_attributes` & `prefetch_summary_extra`)**:
   - Characteristics, marks, and model-specific summary annotations are batch-loaded once per page (`O(1)` SQL queries independent of `page_size`).

---

## 4. Honest Architectural Boundaries

To choose `django-edw` responsibly, evaluate your workload against its structural trade-offs:

- **Sweet spot (`10³ – 10⁶` entities, `10⁴ – 10⁷` term links)**:
  - Clinical, genetic, and scientific registries; enterprise MDM / reference-data hubs; complex engineering, real-estate, or B2B catalogs; multi-role analytical portals with AI-agent access.
- **Boundary 1 — Ultra-large analytical fact tables (`10⁷–10⁹+` rows)**:
  - MPTT (`lft`/`rght`) updates on frequent taxonomy restructurings and relational M2M semi-joins are not meant to replace columnar engines (`ClickHouse`, `DuckDB`, `Apache Spark`) on hundreds of millions of immutable log/event rows.
- **Boundary 2 — Temporal sequence cohort builders**:
  - Base `semantic_filter` evaluates set membership over an entity's active terms, not longitudinal inter-event intervals (*"Symptom A at least 180 days prior to Diagnosis B"*). When temporal bucketing is needed (e.g., first-diagnosis incidence timelines), expose dedicated Tier-2 endpoints alongside `django-edw` DataMarts.
- **Boundary 3 — Library core vs optional extras**:
  - The mandatory `0.2.0` safety gate verifies the core `edw` package on `Python 3.12.3 / Django 5.2.18 / DRF 3.18.3` ([INSTALL.md](../../INSTALL.md)). Optional extras (`auth`, `admin`, `search`, `task`, `geo`) require dedicated validation before production use.
