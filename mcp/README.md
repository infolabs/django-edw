# `edw-mcp` — Universal MCP Server & Interactive Analytics App for `django-edw`

🌐 **English** | **[Русский](README.ru.md)** · [Architecture Guide](../docs/en/mcp-graft-for-edw.md) · [Root README](../README.md)

`edw-mcp` (`0.2.0`) is a zero-dependency Python (`>=3.10`, pure standard library) **Model Context Protocol (MCP)** stdio server and bundled **MCP App** (`ui://edw-mcp/analytics.html`) for any `django-edw` deployment.

---

## Features

- **Zero external Python dependencies**: runs out of the box with system or virtualenv CPython `>=3.10`.
- **7 universal read-only analytical tools**:
  1. `edw_list_datamarts` — discover DataMarts scoped to the agent principal (`EDW_REST['data_mart_principal_scope']`).
  2. `edw_datamart_map` — token-budgeted hierarchical facet map with entity/group counts (`group_by`, `alike`) and `OR`/`XOR`/`AND` rule labels.
  3. `edw_search_terms` — lexical term resolver (`slug`, `path`, `id`, `semantic_rule`).
  4. `edw_query_entities` — boolean cohort search & entity grouping (`group_by`, `alike`, `-group_size`) supporting `!slug` / `-id` negation and `exclude_terms`.
  5. `edw_find_similar` — hybrid Information-Content (Tversky-IC + Lin MICA) semantic similarity & expert routing (`similar_to` or `like_terms`, `mode="similarity"|"routing"|"symmetric"`, hard boolean `terms`/`exclude_terms`, `strict_xor`, `group_by`) with Exact vs Generalized/MICA breakdown.
  6. `edw_pivot` — server-side 1D/2D cross-tabulation (`rows × cols`, optional `group_by` / `alike` deduplication) with `overlapping` vs `mutually_exclusive` axis metadata.
  7. `edw_analytics_workspace` — launches the interactive chart/heatmap/similarity side-panel (`ui://edw-mcp/analytics.html`); automatically suppressed when `EDW_HEADLESS=1`.
- **4 universal managed CRUD & semantic write tools** *(enabled when `EDW_MCP_ALLOW_WRITES=1`, enforced by server-side `EDW_REST` permissions / `write_backend`)*:
  8. `edw_save_datamart` — create or update declarative `DataMart` projections (including `source_mart` inheritance, boolean `NOT` `exclude_terms`, `relations_spec`, and reversible deactivation via `action="update", active=false`) with instant `preview_count`.
  9. `edw_delete_datamart` — delete custom/agent-owned `DataMart` views (`confirm=true`).
  10. `edw_manage_term` — create, update, or delete custom `Term` classifier axes and tags (`OR`/`XOR`/`AND`, `characteristic`/`mark`/`relation`).
  11. `edw_tag_entities` — batch tag/untag entities (`add_terms`, `remove_terms`, optional `expand_group_by` group expansion), set `characteristics`/`marks`/`relations`, and create/delete base `Entity` records within an authorized `DataMart`.
- **3 canonical Neuro-Symbolic System-One AI tools (`edw.ai` / `Laya ONNX`)**:
  12. `edw_s1_classify` — universal & batch (up to 25 entities or raw texts) Zero-PII ontology classification across `Term` branches in `flat`, `cascade`, or `hybrid_rerank` mode (including 4-way `present` / `absent` / `family_or_history` / `not_applicable` polarity, ad-hoc `choice` / `noul` / `score` questions, routing, and empty-`Term.description` hints).
  13. `edw_manage_s1_models` — inspect the `AIModelArtifact` ONNX model registry, `Gold` trace cursor, and `RegressionGate` (`GateProfile`) reports; trigger background distillation (`trigger_train`), zero-downtime `Hot-Swap` (`activate`), or instant `rollback`.
  14. `edw_export_s1_dataset` — export strictly de-identified (`Zero-PII`) contrastive distillation datasets (`AIDecisionTrace`, `only_gold`, `since_trace_id`, `hard_negatives`).
- **2 canonical Ontology-Grounded Hybrid RAG tools (`edw.knowledge`)**:
  15. `edw_knowledge_search` — hybrid lexical + dense vector retrieval (`PostgreSQL 16 FTS` + L2-normalized `ONNX float16` embeddings + `Anchored RRF`) across `edw.knowledge` chunks with `data_mart`, `terms`, boolean `NOT` `exclude_terms`, `kinds`, `scopes`, `year`, `exclude_negated` polarity filtering, pagination, and extractive `answer_capsule`.
  16. `edw_knowledge_status` — diagnostics of indexed chunk/entity counts (`by_kind`, `by_scope`), `float16` vector coverage `%`, active ONNX embedding model/dimension, and HTTP / `pull_worker` embedder health.
- **Secure credential chain** (`edw_mcp.client.resolve_credentials`):
  1. `EDW_PASSWORD` environment variable;
  2. macOS Keychain (`security find-generic-password -s $EDW_KEYCHAIN_SERVICE -a $EDW_USER`);
  3. `0600` credentials file (`$EDW_CREDENTIALS_FILE` or `$EDW_DATA_DIR/credentials`).
- **Domain Extension Plugin Hook (`EDW_MCP_EXTENSIONS`)**: dynamically loads Tier-2 domain packages (`<pkg>.extension:register_extension(server, client)` or `register_tools(server, client)`).
- **Role-Scoped Tool Profiles & Harness Primitives**:
  - `EDW_MCP_PROFILE` (`full` | `webmaster` | `journalist` | `analyst`) and `EDW_MCP_TOOLS_ALLOWLIST` filter `tools/list` and enforce capability boundaries on `tools/call` (`-32602`).
  - First-class support for SEP-1865 **MCP Apps** (`io.modelcontextprotocol/ui`, `text/html;profile=mcp-app`), multimodal **`ImageContent`** (`ToolResult.images`), native **`MCP Prompts`** (`PromptSpec`, `prompts/list`, `prompts/get`), and server **`initialize.instructions`** (`set_instructions` / `append_instructions`) injected automatically into agent harness system prompts (DeepSeek Harness, Claude Code, Antigravity).
- **Stage-0 Fallback**: transparently degrades to bounded `/entities/?limit=1` + `/terms/tree/` probes if connected to an older `django-edw` backend without `/pivot/` or `/facet-counts/`.

---

## Environment Variables & CLI

```bash
edw-mcp [--data-dir /path/to/plugin_data] [--extensions pkg1,pkg2] [--profile full|webmaster|journalist|analyst]
# or without installing console script:
PYTHONPATH=/path/to/django-edw/mcp python3 -m edw_mcp.server
```

| Variable | Default | Description |
|---|---|---|
| `EDW_BASE_URL` | `http://127.0.0.1:8000` | Base URL of the target `django-edw` server. |
| `EDW_USER` | `mcp_analyst` | Service account username for Basic Auth. |
| `EDW_PASSWORD` | *(empty)* | Optional password override (prefer Keychain or `0600` file). |
| `EDW_KEYCHAIN_SERVICE` | `edw-mcp` | macOS Keychain service name lookup. |
| `EDW_DATA_DIR` | *(unset)* | Directory containing `credentials` (`0600`) and optional CA files. |
| `EDW_CREDENTIALS_FILE` | `$EDW_DATA_DIR/credentials` | Explicit path to credentials file (`user:pass` or `KEY=VALUE`). |
| `EDW_CA_FILE` | *(system trust store)* | Custom PEM CA bundle path for internal HTTPS deployments. |
| `EDW_TLS_VERIFY` | `true` | TLS certificate verification (`false` only for local dev probes). |
| `EDW_TIMEOUT` | `10.0` | HTTP request timeout in seconds. |
| `EDW_HEADLESS` | `0` | Set to `1` in chat/Telegram bots to hide IDE-only `edw_analytics_workspace` and inline UI metadata. |
| `EDW_MCP_ALLOW_WRITES` | `1` | Set to `0` to omit the 4 mutating CRUD tools (`edw_save_datamart`, `edw_delete_datamart`, `edw_manage_term`, `edw_tag_entities`) from `tools/list` in strictly read-only client sessions. |
| `EDW_MCP_PROFILE` | `full` | Role-scoped tool projection (`full`, `webmaster`, `journalist`, `analyst`), enforced at both `tools/list` and `tools/call`. |
| `EDW_MCP_TOOLS_ALLOWLIST` | *(empty)* | Optional explicit comma-separated tool allowlist overriding profile defaults. |
| `EDW_MCP_EXTENSIONS` | *(empty)* | Comma-separated Tier-2 Python packages exposing `register_extension(server, client)` or `register_tools(server, client)`. |
| `EDW_MCP_CLIENT_NAME` | *(local hostname)* | Optional node identifier sent in `User-Agent: edw-mcp/0.2.0 (node=<name>)` for server-side audit attribution. |

---

## Example MCP Client Configuration (`mcp_config.json`)

```json
{
  "mcpServers": {
    "edw-analytics": {
      "command": "python3",
      "args": ["-m", "edw_mcp.server"],
      "env": {
        "PYTHONPATH": "/opt/django-edw/mcp",
        "EDW_BASE_URL": "https://mdm.example.internal",
        "EDW_USER": "mcp_analyst",
        "EDW_DATA_DIR": "/etc/edw-mcp"
      }
    }
  }
}
```

---

## Running Unit Tests

```bash
python3 -m unittest discover -s mcp/tests -p "test_*.py" -v
```
