# Boolean Semantic Algebra (`OR` / `XOR` / `AND` / `NOT`, `exact_match`) & DataMarts

🌐 **English** | **[Русский](../ru/semantic-algebra-and-datamarts.md)** · [Back to README](../../README.md)

---

## 1. The Term Tree as an Executable Boolean Expression

In `django-edw`, the MPTT `Term` tree (`BaseTerm`) is not merely a passive hierarchy of labels. Every parent term defines a **`semantic_rule`** governing how selections among its children compose when filtering `Entity` querysets:

| Rule Constant | Code | Meaning on Entity Tagging & Filtering | Axis `bucket_semantics` in `pivot` |
|---|---:|---|---|
| **`OR_RULE`** | `10` | **Disjunction (`OR`)**: an entity may carry multiple sibling terms; selecting siblings `{A, B}` matches entities having `A OR B` (including their active descendants). | `"overlapping"` (percentages across buckets can exceed `100%`) |
| **`XOR_RULE`** | `20` | **Exclusive choice (`XOR`)**: children represent mutually exclusive states (e.g., biological sex, kinship role, QC status). When multiple siblings `{A, B}` are selected in a filter, entities matching `A OR B` are returned while facet counts preserve sibling alternatives. | `"mutually_exclusive"` (disjoint buckets) |
| **`AND_RULE`** | `30` | **Conjunction (`AND`)**: selecting children `{A, B}` requires the entity to match **both** subtree `A` **and** subtree `B` simultaneously (`A AND B`). The synthetic tree root is an implicit `AND_RULE`, so selections across independent top-level facets intersect (`Section AND Kinship AND Age`). | `"overlapping"` |

### Automatic Subtree Subsumption
By default, selecting a non-leaf term `T` automatically matches `T` **and all active descendants** in `T`'s MPTT interval (`tree_id = T.tree_id AND lft BETWEEN T.lft AND T.rght AND active = TRUE`), preloaded and cached via `BaseTerm.cached_decompress()`.

---

## 2. First-Class Boolean Negation (`NOT`)

Starting with `django-edw 0.2.0`, boolean exclusion (**`NOT`**) is implemented as a first-class expression node `SemanticNode('not', q=...)` rather than a 4th folder `semantic_rule`. Any term in any `OR`, `XOR`, or `AND` branch can be positively included or negatively excluded in the same query.

### SQL Compilation: De Morgan Anti-Join
When multiple terms or branches `{E₁, E₂, ..., Eₖ}` are excluded:
1. Each excluded term `Eᵢ` expands via `BaseTerm.cached_expand_excluded_term_ids()`:
   - for standard terms: `Eᵢ` plus all active descendants in its MPTT subtree;
   - for `exact_match` terms (see §3): strictly `{Eᵢ.pk}`.
2. By De Morgan's law (`¬A ∧ ¬B ≡ ¬(A ∨ B)`), `semantic_and()` merges all excluded term IDs into a **single** `~Exists(...)` subquery (`PostgreSQL Hash Anti Join`) alongside the positive CNF `Exists(...)` semi-joins.
3. Pure-exclusion queries (e.g., *"all entities in DataMart X except probands"*, with zero positive filter terms) preserve accurate facet boundaries (`_has_semantic_filters` remains bound to positive tree expressions so active facets are never collapsed to an empty boundary).

### Four Ways to Apply `NOT`

1. **Python / ORM API (`semantic_filter`)**:
   ```python
   qs = Entity.objects.semantic_filter(
       value=[epilepsy_term.id],
       exclude_value=[febrile_seizures_term.id, multifactorial_term.id],
   )
   ```
2. **Declarative DataMart Definition (`DataMart.exclude_terms`)**:
   - Every `DataMart` has both `terms` (positive scope) and `exclude_terms` (M2M baseline exclusions).
   - `DataMart.exclude_terms` are automatically enforced across `/entities/`, `/entities/pivot/`, and `/entities/facet-counts/`.
3. **REST API Query Parameters**:
   - Signed IDs in `terms`: `GET /edw/api/data-marts/<pk>/entities/?terms=51,-221,-223`
   - Explicit `exclude_terms`: `GET /edw/api/data-marts/<pk>/entities/?terms=51&exclude_terms=221,223`
   - Tree expansion with signed selections: `GET /edw/api/terms/tree/?selected=51,-221` (automatically expands ancestors to both included and excluded nodes).
4. **MCP Tools (`edw_mcp`)**:
   - Prefix `!` or `-` on any term slug, path, or ID, or pass `exclude_terms`:
     ```json
     {
       "data_mart": "patients-phenotyped-biobank",
       "terms": ["neurodevelopmental", "!hp-0001250"],
       "exclude_terms": ["kin-proband"]
     }
     ```

> **Security Invariant (Anti-Oracle Protection)**: Every excluded term ID or slug in `EntityFilter` is validated against `EDW_REST['term_queryset_filter']` identically to positive terms. Unauthorized excluded terms fail closed (`ValidationError`), preventing attackers from probing the existence or entity counts of restricted terms via differential subtraction.

---

## 3. Exact-Match Branches (`system_flags.exact_match`) & DAG Ontology Projection

Standard MPTT trees assume **upward subsumption** (a child implies its parent). However, real-world ontologies such as the **Human Phenotype Ontology (HPO)** are **Directed Acyclic Graphs (DAGs)** with multi-parenting (~37,000 ancestor-descendant edges) and **asymmetric negation polarity**:

- **Positive observation (`present`) — Upward Closure**:
  - If a clinician confirms *Focal motor seizure*, the patient also has *Focal seizure* and *Seizure*.
  - Querying *Seizure* should match all descendants. Standard MPTT subtree expansion (or materializing upward DAG ancestors onto `entity_terms`) handles this naturally.
- **Verified negative assertion (`absent` / excluded finding) — Downward Closure**:
  - If a clinician explicitly verifies *"No seizures"*, then *Focal seizure* and *Generalized tonic-clonic seizure* are also ruled out (**downward** to descendants).
  - Conversely, ruling out a narrow subtype (*"No focal motor seizures"*) does **not** rule out the parent class (*Seizure* in general)!
  - If a naive tree expanded queries on `excl-seizure` downward to `excl-focal-motor-seizure`, querying *"patients where Seizure as a whole was ruled out"* would falsely return patients who only had one narrow subtype excluded!

### How `BaseTerm.SYSTEM_FLAGS.exact_match` Solves This
Setting `system_flags.exact_match = True` on nodes of a mirror negative branch (e.g., `hpo-excluded`):
1. **In `semantic_filter` (both positive and `NOT`)**: disables automatic MPTT descendant expansion and matches strictly `term_id = T.pk` (relying on the domain sync layer having materialized downward DAG closure onto `entity_terms`).
2. **In `m2m_changed` signal normalization (`invalidate_after_terms_set_changed`)**: preserves explicitly assigned `exact_match` ancestor terms on an entity instead of stripping non-leaf ancestors.
3. **In `pivot`, `facet-counts`, and `real_terms_ids` / `potential_terms_ids`**: evaluates `CASE WHEN (system_flags & exact_match) <> 0 THEN td.id = anc.id ELSE td.lft BETWEEN anc.lft AND anc.rght END`, ensuring UI facet dimming and analytical cross-tabs match exact-match query semantics 1-to-1.

> **Important Distinction (`NOT(term)` vs `excluded-term`)**:
> - `NOT(hp-0001250)` (`?exclude_terms=hp-0001250`) performs **cohort set subtraction**: *"all patients who have no recorded positive finding in the Seizure subtree"* (including patients where seizures were simply unmentioned).
> - Selecting `excl-hp-0001250` (`exact_match=True`) queries **explicitly verified clinical negation**: *"only patients whose physician explicitly documented and confirmed the absence of seizures"*.
> Having both mechanisms in `django-edw` covers both cohort purification and evidence-based clinical phenotyping.

---

## 4. Designing Clean DataMarts

A `DataMart` acts as a saved semantic lens over an `Entity` model:

- **`terms`**: baseline positive slice (e.g., `status = confirmed` or `entity_type = patient`). Omit broad dictionary roots (such as full disease or HPO trees) from `DataMart.terms` if not every entity carries a tag from that dictionary — otherwise the root `AND_RULE` would narrow the mart to tagged entities only.
- **`exclude_terms`**: baseline negative slice (e.g., excluding synthetic test records, archived states, or asymptomatic controls from a clinical mart).
- **`facet-counts` with `scope="authorized"`**: allows analytical clients and `edw_mcp` to inspect and cross-tabulate authorized dictionary axes (such as ICD-10 or HPO roots) even when those roots are intentionally omitted from `DataMart.terms`.

---

## 5. Visual Boolean Semantics in the Faceted Rubricator UI

The React 18/19 DataMart rubricator (`TermsTree` / `TermsTreeItem`) renders a unified **5-state boolean visual grammar** across both `OR` and `XOR` facet groups:

1. **Explicitly selected (`is-checked`)**: filled `var(--edw-accent)` square with white vector checkmark `[✓]` for `OR` checkboxes, and filled `var(--edw-accent)` circle with white center dot `(•)` for `XOR` radios (including the `"All"` reset option when no positive or negative filter narrows the `XOR` group).
2. **Active ancestor trunk (`is-ancestor-path`)**: faint outline checkmark `[v]` on ancestor branches (`aria-checked="mixed"`) when a deeper child node is positively selected.
3. **Participating in active slice (`is-descendant-included`)**: calm steel-slate inner marker (`5.2×5.2px` `[▪]` `#9fb0bc` for `OR`, `r=2.6` `(•)` for `XOR`) on every non-excluded node that has real matches in the current result set (`!isDimmed && rils[id]`) and logically passes its facet group's filter — both before the group is narrowed by a positive `+` selection (e.g., under `"All"` or when only `[−]` negations are active) and on descendants of an explicitly selected parent node.
4. **Excluded via `NOT` (`is-excluded` / `is-inherited-excluded`)**: crimson `[−]` / `⊖` badge + strikethrough label triggered via the `[−]` button or `Alt + click` on both `OR` and `XOR` facets. Excluding an `XOR` option automatically clears any positive `XOR` sibling selection while allowing multiple simultaneous exclusions within the same `XOR` group.
5. **Outside slice or zero matches (empty `[ ]` / `○`)**: sibling branches excluded by a positive `+` choice in the same `OR`/`XOR` group render as clean empty controls, while terms with `0` matching entities in the current slice add `.is-dimmed` without a participation marker.

### Adaptive Search Box & Zero-FOUC Theming (`edw.min.css`)
- **Rubricator search auto-hide**: `.dm-facet-search-wrap` automatically hides when the DataMart exposes `<= 10` visible selectable non-calendar terms (`FACET_SEARCH_MIN_TERMS = 10`) and no active search query is entered (overrideable via `data-facet-search="always"` or `"off"` on the DataMart mount element).
- **Zero-FOUC CSS & tokens**: include `<link rel="stylesheet" href="{% static 'edw/css/edw.min.css' %}" data-edw-stylesheet>` in `<head>` (suppressing duplicate runtime `<style>` injection from `bundle.js`) and customize portal branding via `--edw-accent`, `--edw-accent-hover`, `--edw-accent-soft`, `--edw-sidebar-bg`, `--edw-sidebar-border`, `--edw-text`, `--edw-text-muted`, and `--edw-row-hover` (with built-in ГОСТ Р 52872 inverse `wb` high-contrast support).
