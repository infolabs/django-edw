# "Graft for EDW" — Native MCP Analytics Server (`edw_mcp`) & Domain Extensions

🌐 **English** | **[Русский](../ru/mcp-graft-for-edw.md)** · [Back to README](../../README.md) · [Package README](../../mcp/README.md)

---

## 1. Why a Dedicated Semantic MCP Layer?

Connecting an LLM agent to an enterprise or clinical data store via raw SQL or standard paginated REST endpoints breaks down on nontrivial tasks:
1. **Context bloat & multi-step polling**: Answering a single 2D cohort breakdown over paginated `/entities/` takes dozens of round-trips and tens of thousands of JSON tokens, crowding out domain reasoning.
2. **Ontology & multi-label arithmetic errors**: LLMs routinely hallucinate counts when asked to manually traverse a 37,000-edge DAG in context or sum overlapping `OR` facets as if they were disjoint percentages.
3. **Security & PII exposure**: Giving an agent direct SQL access or full entity dumps risks leaking personal identifiers, raw clinical notes, or unauthorized DataMarts.

Inspired by code-graph tools such as **Graft / Trail**, **`edw_mcp`** (`mcp/edw_mcp/`) turns `django-edw` DataMarts into a **token-budgeted, Zero-SQL semantic analytics & managed CRUD interface** for AI agents.

---

## 2. Reusable Two-Tier Architecture

`edw_mcp` cleanly separates universal `django-edw` mechanics from project-specific domain intelligence:

| Tier | Package | Responsibility | Tools / Endpoints |
|---|---|---|---|
| **Tier 1 — Universal EDW Core** | `edw-mcp` (`mcp/edw_mcp/`, shipped in this repository) | Reusable across **any** `django-edw` project (e-commerce, MDM, biobanks, registries). Zero third-party Python dependencies (pure stdlib JSON-RPC stdio server + bundled interactive HTML/JS MCP App). | **Read (7)**: `edw_list_datamarts`, `edw_datamart_map`, `edw_search_terms`, `edw_query_entities`, `edw_find_similar`, `edw_pivot`, `edw_analytics_workspace` · **Managed Write (4)**: `edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities` · **System-One AI (3)**: `edw_s1_classify`, `edw_manage_s1_models`, `edw_export_s1_dataset` · **Hybrid RAG (2)**: `edw_knowledge_search`, `edw_knowledge_status` + `ui://edw-mcp/analytics.html` |
| **Tier 2 — Domain Plugin** | Host project plugin loaded via `EDW_MCP_EXTENSIONS=mydomain_mcp` | Adds domain-specific statistical or interoperability tools while reusing `EdwClient`, auth/TLS handling, Graft telemetry, and `ui://edw-mcp/analytics.html`. | Example (`gogen_mcp`): `gogen_resolve_clinical_concepts`, `gogen_diagnosis_timeline`, `gogen_phenotype_profile` (Fisher exact + BH-FDR), `gogen_export_phenopackets`, `gogen_beacon_query` |

---

## 3. Core `edw_*` Tool Catalog

| Tool | Purpose & Key Arguments |
|---|---|
| `edw_list_datamarts` | Entrypoint discovery: lists DataMarts visible to the agent principal (`slug`, `id`, `path`, `name`), filtered by `EDW_REST['data_mart_principal_scope']`. |
| `edw_datamart_map` | Token-budgeted hierarchical facet map of a DataMart (`data_mart`, `parent`, `max_depth`, `branch_limit`, `scope="authorized"|"datamart"`, `terms`, `exclude_terms`, `search`, `group_by`, `alike`) with exact entity or deduplicated group counts and `XOR`/`OR` rule annotations. |
| `edw_search_terms` | Fast lexical lookup of classification nodes by name, slug, or path so the agent resolves exact slugs/IDs instead of guessing. |
| `edw_query_entities` | Boolean cohort filtering & grouping (`terms` supporting `!slug` / `-id` negation, `exclude_terms`, `search`, `group_by`, `alike`, `ordering`, `limit`) returning compact entity/group summaries (`group_size`, `group_member_roles`, `group_pending_count`, `total_entities_count`) and DataMart aggregations (`edw_aggregations`). |
| `edw_find_similar` | Hybrid semantic similarity & expert routing (`data_mart`, `similar_to` and/or `like_terms`, `mode="similarity"\|"routing"\|"symmetric"`, hard boolean `terms`/`exclude_terms`, `search`, `group_by`, `strict_xor`, `min_score`, `limit`). Combines boolean constraints with Tversky-IC + Lin MICA weighting and renders stacked Exact vs Generalized/MICA score bars in `ui://edw-mcp/analytics.html`. |
| `edw_pivot` | Server-side 1D or 2D cross-tabulation (`data_mart`, `rows`, `cols`, `terms`, `exclude_terms`, `search`, `group_by`, `alike`, `top_n`, `include_empty`, `order`) with compact Markdown table output for the LLM and full structured matrix payload for the interactive UI widget. |
| `edw_analytics_workspace` | Opens the interactive side-panel **MCP App** (`ui://edw-mcp/analytics.html` — bar/stacked charts, 2D heatmaps, cohort comparison views) in MCP App-capable IDEs. Automatically hidden when `EDW_HEADLESS=1` (e.g., Telegram/chat bots). |
| `edw_save_datamart` | *(Managed write)* Creates or updates a declarative `DataMart` (`action="create"\|"update"`, `name`, `slug`, optional `source_mart` inheritance, `terms`, boolean `NOT` `exclude_terms`, `relations_spec`, `ordering`, `view_component`, `active`) and returns an immediate `preview_count`. |
| `edw_delete_datamart` | *(Managed write)* Deletes an agent-owned or operator-authorized custom `DataMart` (`data_mart`, requires `confirm=true`). System-protected DataMarts (`delete_restriction`) are rejected by the backend. |
| `edw_manage_term` | *(Managed write)* Creates, updates, or deletes custom working `Term` nodes (`action="create"\|"update"\|"delete"`, `parent`, `name`, `slug`, `semantic_rule="OR"\|"XOR"\|"AND"`, `attributes=["characteristic","mark","relation"]`). Under an `AND` container root (such as `stand-themes`), create an `OR`/`XOR` axis folder first and place leaf tags inside that folder. |
| `edw_tag_entities` | *(Managed write)* Batch semantic annotation and base `Entity` CRUD scoped to a `DataMart` (`data_mart`, `action="tag"\|"untag"\|"set_attributes"\|"create_entity"\|"delete_entity"`, `entity_ids` up to 100 per call, `expand_group_by` to automatically expand representative IDs to all members of their group via `alike`, `add_terms`, `remove_terms`, `characteristics`, `marks`, `relations`, `fields`). |
| `edw_s1_classify` | *(System-One AI)* Universal & batch (`<= 25` items) Zero-PII ontology classification across `Term` branches in `flat`, `cascade`, or `hybrid_rerank` mode (`present` / `absent` / `family_or_history` / `not_applicable` polarity, ad-hoc `choice` / `noul` / `score` questions, routing, optional `apply=true`). |
| `edw_manage_s1_models` | *(System-One AI)* Inspects the `AIModelArtifact` ONNX model registry, unconsumed `Gold` trace cursor, and `GateProfile` reports (`action="status"\|"list"`), triggers background distillation (`trigger_train`), or executes `< 1 s` Double-Buffered `Hot-Swap` (`activate`) and `rollback`. |
| `edw_export_s1_dataset` | *(System-One AI)* Exports strictly de-identified (`Zero-PII`) contrastive distillation datasets (`AIDecisionTrace`, `only_gold`, `since_trace_id`, `hard_negatives`). |
| `edw_knowledge_search` | *(Hybrid RAG)* Ontology-grounded lexical + dense vector search (`PostgreSQL 16 FTS` + `ONNX float16` + `Anchored RRF`) over `edw.knowledge` chunks (`query`, `data_mart`, `kinds`, `scopes`, `terms`, boolean `NOT` `exclude_terms`, `year`, `mode`, `exclude_negated`, `top_k`, `page`) returning entity-grouped hits and an extractive `answer_capsule`. |
| `edw_knowledge_status` | *(Hybrid RAG)* Reports indexed chunk/entity counts (`by_kind`, `by_scope`), `float16` vector coverage `%`, active ONNX embedding model/dimension, and HTTP / `pull_worker` embedder availability (`fresh`). |

> **Write Tool Gate (`EDW_MCP_ALLOW_WRITES`)**: When `EDW_MCP_ALLOW_WRITES=1` (default), all **16** core tools are registered; when `EDW_MCP_ALLOW_WRITES=0`, the 4 mutating CRUD tools (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities`) are omitted completely from `tools/list`. Authoritative write authorization is always enforced server-side by `EDW_REST` permissions / `write_backend` (e.g., per-agent `AgentWritePolicy` capabilities in GoGen MDM).

> **Stage-0 Backward Compatibility**: If `edw_mcp` connects to an older `django-edw` instance that lacks `/entities/pivot/` or `/entities/facet-counts/` (`HTTP 404`), `EdwClient` automatically falls back to concurrent bounded `/entities/?limit=1` and `/terms/tree/` probes without breaking agent workflows.

---

## 4. Graft Token-Savings Telemetry

Every tool call computes a conservative token-savings estimate (`edw_mcp.telemetry.compute_graft_telemetry`) so teams can measure real context efficiency:

$$\text{tokens\_saved} = \max\!\left(0,\; \min(T_{\text{raw\_dump}},\; T_{\text{slice\_polling}}) + T_{\text{term\_discovery}} - T_{\text{output}}\right)$$

- $T_{\text{raw\_dump}}$ — token cost of paginating raw entity JSON summaries through `/edw/api/entities/`;
- $T_{\text{slice\_polling}}$ — token cost of polling individual matrix cells via `?terms=...&limit=1` (taking `min(...)` avoids inflating savings on large cohorts);
- $T_{\text{term\_discovery}}$ — baseline cost of traversing `/edw/api/terms/tree/`;
- $T_{\text{output}}$ — actual compact Markdown text returned into the model's context window (heavy chart data is offloaded to `structuredContent` for the iframe UI).

---

## 5. Writing a Tier-2 Domain Extension (`EDW_MCP_EXTENSIONS`)

Any Python package on `PYTHONPATH` can extend `edw-mcp` by exposing `register_extension(server, client)` in `<package>/extension.py` (or `<module>`):

```python
# mydomain_mcp/extension.py
from edw_mcp.protocol import McpServer, ToolResult, ToolSpec, clamp_model_text
from edw_mcp.client import EdwClient
from edw_mcp.telemetry import compute_graft_telemetry, format_telemetry_footer

def register_extension(server: McpServer, client: EdwClient) -> None:
    def handle_timeline(args: dict) -> ToolResult:
        payload, raw_bytes = client.get_json(
            "/api/mydomain/agent/v1/timeline/",
            {"data_mart": args["data_mart"], "granularity": args.get("granularity", "month")},
        )
        body = f"Aggregated {payload['total']} entities across {len(payload['buckets'])} buckets."
        metrics = compute_graft_telemetry(
            output_text=body,
            entities_aggregated=payload["total"],
            equivalent_rest_calls=len(payload["buckets"]),
        )
        return ToolResult(
            text=clamp_model_text(body, footer=format_telemetry_footer(metrics)),
            structured_content={"widget": "timeline", "data": payload, "telemetry": metrics},
        )

    server.register_tool(
        ToolSpec(
            name="mydomain_timeline",
            title="Domain Incidence Timeline",
            description="Computes deduplicated incidence over time for a scoped EDW DataMart.",
            input_schema={
                "type": "object",
                "required": ["data_mart"],
                "properties": {
                    "data_mart": {"type": "string"},
                    "granularity": {"type": "string", "enum": ["year", "month"]},
                },
            },
            handler=handle_timeline,
        )
    )
```

Launch with:
```bash
EDW_BASE_URL=https://mdm.example.internal \
EDW_MCP_EXTENSIONS=mydomain_mcp \
edw-mcp
```
