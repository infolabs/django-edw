# Real-World Patterns, Usage Examples & Benchmarks

🌐 **English** | **[Русский](../ru/use-cases.md)** · [Back to README](../../README.md)

---

## Pattern 1: Enterprise MDM & Complex B2B / Engineering Catalogs

### Problem
Industrial equipment, electronics, and enterprise reference-data (MDM) catalogs combine:
- **mutually exclusive specifications** (`XOR_RULE`: voltage class, enclosure rating, lifecycle state);
- **multi-label capabilities** (`OR_RULE`: supported protocols, certified industries, compatible modules);
- **mandatory compliance gates** (`AND_RULE`: region + safety certification);
- **channel-specific exclusions** (`DataMart.exclude_terms`: discontinued lines, embargoed SKUs, internal prototypes).

### Zero-SQL Solution in `django-edw`
1. **Declarative Channel DataMarts**: Create a partner DataMart with `terms=[active_catalog]` and `exclude_terms=[internal_prototype, discontinued]` — zero custom ViewSet code required.
2. **Faceted Discovery + `NOT` Subtraction**:
   ```http
   # All industrial controllers supporting Modbus OR EtherCAT,
   # excluding legacy 24V-only and IP20 indoor-only enclosures:
   GET /edw/api/data-marts/b2b-controllers/entities/?terms=104,108,-310,-415
   ```
3. **Instant Product-Matrix Analytics (`pivot`)**:
   ```http
   GET /edw/api/data-marts/b2b-controllers/entities/pivot/?rows=certified-industries&cols=enclosure-rating
   ```
   Produces a live 2D availability matrix (`OR × XOR`) with accurate distinct SKU totals per row and column.

---

## Pattern 2: Clinical Genetics, Biobanks & Rare-Disease Ontologies

### Problem
A specialized medical genetics center manages live consultations from EHR (1C) and clinician Telegram bots, GPU-assisted NER pre-annotation, physician verification workspaces, and a hereditary biobank:
- **Deep DAG Ontology**: Human Phenotype Ontology (**HPO**, `~37,000` ancestor-descendant edges) where confirmed symptoms (`present`) propagate **upward** to ancestors while confirmed negations (`absent`) propagate **downward** to descendants.
- **Family Pedigrees**: Probands and relatives (`Mother`, `Father`, `Sibling`, `Child`) share family consultations, including healthy carrier parents in the biobank (`XOR_RULE` on `kinship-role` and `biobank-status`).

### Solution Architecture on `django-edw`

1. **Asymmetric Dual-Branch HPO Projection**:
   - Branch `hpo` (`OR_RULE`): normal subtree expansion for confirmed symptoms (`HP:0001250` *Seizure* automatically matches all 84 seizure subtypes).
   - Mirror branch `hpo-excluded` (`OR_RULE`, `system_flags.exact_match = True`): downward DAG closure materialized on sync; `exact_match=True` prevents queries on broad excluded classes from falsely matching narrow subtype exclusions.
2. **Inverting `XOR` Groups in 1 Call via `NOT` (`!kin-proband`)**:
   - In an `XOR` folder (`kinship-role`), positively selecting `Mother + Father + Sibling + Child` manually requires 4 separate exports if combined with overlapping `OR` clinical sections.
   - With `NOT`, excluding `!kin-proband` extracts all **51 clinically phenotyped relatives** across every family role and clinical section in **1 PostgreSQL `Hash Anti Join`** (saving `57 → 1` REST calls and `99.1%` tokens).
3. **Cohort Purification (`!hp-0001250` + `!multifactorial`)**:
   - Subtracting the entire 85-node *Seizure* subtree (`!hp-0001250`) and polygenic cases (`!multifactorial`) in `edw_pivot` isolates the **325-patient Mendelian non-seizure core** in a single query (`Epilepsy` collapses `74 → 1`, while structural Mendelian cohorts retain `89–96%` of patients).
4. **Tier-2 Genomics Standards Interoperability (`GA4GH`)**:
   - Because `django-edw` keeps clinical state, HPO `present`/`absent` bindings, and kinship clean, thin Tier-2 modules expose **GA4GH Phenopackets v2.0** (ISO 4454 JSON ready for `Exomiser` / `LIRICAL`, with forward-compatible VCF `files[]` hooks) and **GA4GH Beacon v2.0** federated discovery with watertight k-anonymity small-cell suppression (`count < 5`) — without migrating the operational core to heavy Java/OMOP/Spark stacks.

---

## Pattern 3: Sandboxed Zero-PII Analytics for AI Agents ("Graft for EDW")

### Security & Sandboxing Setup
- Service account `mcp_analyst` is bound via `EDW_REST['data_mart_principal_scope']` to 4 de-identified cohort DataMarts; operational clinician queues return `HTTP 404`.
- Tier-1 (`edw_mcp`) and Tier-2 (`gogen_mcp`) tools operate exclusively on aggregated counts, Fisher exact / Benjamini–Hochberg FDR statistics, and ontology codes — raw clinical notes, names, and chart numbers are never loaded into Python memory (`.defer(...)`) or sent to the LLM.

### Measured Benchmark Across 9 Real Analytical Queries (736 Patients / 673 Cases)

| Analytical Case & Tool | Equivalent REST Calls | MCP Calls | Ontology Nodes Traversed | Baseline REST Tokens | MCP Output Tokens | Context Tokens Saved | PII Records Exposed |
|---|---:|---:|---:|---:|---:|---:|---:|
| **1a** · Annual orphan incidence (`year`, 2016–2026) | 70 | 1 | 9 | 52,292 | 489 | **51,803 (99.1%)** | 0 |
| **1b** · Monthly orphan incidence (`month`, 2025–2026) | 148 | 1 | 9 | 99,102 | 515 | **98,587 (99.5%)** | 0 |
| **2a** · Differential HPO profile (*Epilepsy vs Neuromuscular*, Fisher + FDR) | 14 | 1 | 8,528 | 18,650 | 555 | **18,095 (97.0%)** | 0 |
| **2b** · Differential HPO profile (*Epilepsy vs Neurodevelopmental*, 30 comorbid auto-excluded) | 15 | 1 | 9,610 | 19,250 | 551 | **18,699 (97.1%)** | 0 |
| **3a** · `edw_pivot` (*Kinship Role × Biobank Status*, `XOR × XOR` WES/WGS trio readiness) | 20 | 1 | 9 | 22,250 | 286 | **21,964 (98.7%)** | 0 |
| **3b** · `edw_pivot` (*Clinical Sections × Inheritance Mode*, `OR × XOR`) | 38 | 1 | 13 | 33,050 | 426 | **32,624 (98.7%)** | 0 |
| **4a** · `edw_pivot` + `NOT` (*Phenotyped Relatives `!kin-proband`*) | 57 | 1 | 15 | 44,450 | 422 | **44,028 (99.1%)** | 0 |
| **4b** · `edw_pivot` + `NOT` (*Mendelian Non-Seizure Core `!hp-0001250`*) | 40 | 1 | 98 | 34,250 | 451 | **33,799 (98.7%)** | 0 |
| **4c** · Differential HPO + `NOT` (*Pure NDD vs Pure Neuromuscular without `!hp-0001250`*) | 14 | 1 | 9,521 | 18,650 | 585 | **18,065 (96.9%)** | 0 |
| **Total (9 Queries)** | **416** | **9** | **27,812** | **341,944** | **4,280** | **337,664 (98.7%)** | **0** |
