"""Unit tests for `edw_mcp` protocol, telemetry, size bounds, and Stage-1/Stage-0 pivot."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

MCP_ROOT = Path(__file__).resolve().parents[1]
if str(MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(MCP_ROOT))

from edw_mcp.client import EdwApiError, EdwClient
from edw_mcp.protocol import ANALYTICS_RESOURCE_URI, MAX_MODEL_TEXT_BYTES, MCP_APP_MIME_TYPE
from edw_mcp.server import create_server


class FakeEdwClient(EdwClient):
    def __init__(self, stage0_only: bool = False):
        super().__init__(base_url="http://127.0.0.1:8000", username="mcp_analyst", password="secret", verify_tls=False)
        self.stage0_only = stage0_only

    def get_json(self, path: str, params: dict[str, Any] | None = None, **kwargs: Any) -> tuple[Any, int]:
        params = params or {}
        if path == "/edw/api/data-marts/":
            data = {
                "results": [
                    {"id": 7, "slug": "cases-biobank-registry", "path": "cases-biobank-registry", "name": "Реестр клинических случаев"},
                ]
            }
            return data, len(json.dumps(data).encode())

        if path.endswith("/entities/pivot/"):
            if self.stage0_only:
                raise EdwApiError(404, "Not found")
            data = {
                "data_mart": {"id": 7, "slug": "cases-biobank-registry", "name": "Реестр клинических случаев", "entity_model": "clinicalcase"},
                "rows_axis": {"id": 100, "slug": "orphan-diseases", "path": "orphan-diseases", "name": "Орфанные группы", "semantic_rule": "OR", "bucket_semantics": "overlapping"},
                "cols_axis": {"id": 200, "slug": "added-year", "path": "added-year", "name": "Год", "semantic_rule": "XOR", "bucket_semantics": "exclusive"},
                "bucket_semantics": "overlapping",
                "rows": [{"id": 101, "slug": "neuro", "path": "orphan-diseases/neuro", "name": "Нервно-мышечные"}],
                "cols": [{"id": 201, "slug": "2025", "path": "added-year/2025", "name": "2025"}, {"id": 202, "slug": "2026", "path": "added-year/2026", "name": "2026"}],
                "matrix": [[14, 29]],
                "row_totals": [43],
                "col_totals": [14, 29],
                "total_distinct_entities": 634,
                "unassigned_count": {"rows": 120, "cols": 0},
                "small_cells_suppressed": False,
                "telemetry": {
                    "entities_aggregated": 634,
                    "input_concepts_count": 2,
                    "expanded_terms_count": 27,
                    "equivalent_rest_calls": 178,
                    "raw_records_exposed": 0,
                },
            }
            return data, len(json.dumps(data).encode())

        if path == "/edw/api/terms/":
            terms = [
                {"id": 100, "slug": "orphan-diseases", "path": "orphan-diseases", "name": "Орфанные группы", "semantic_rule": 10, "parent_id": None},
                {"id": 101, "slug": "neuro", "path": "orphan-diseases/neuro", "name": "Нервно-мышечные", "semantic_rule": 10, "parent_id": 100},
                {"id": 200, "slug": "added-year", "path": "added-year", "name": "Год", "semantic_rule": 20, "parent_id": None},
                {"id": 201, "slug": "2025", "path": "added-year/2025", "name": "2025", "semantic_rule": 10, "parent_id": 200},
            ]
            if params.get("path"):
                terms = [t for t in terms if t["path"] == params["path"]]
            elif params.get("slug"):
                terms = [t for t in terms if t["slug"] == params["slug"]]
            data = {"results": terms, "next": None}
            return data, 150600

        if path.endswith("/entities/"):
            self.last_entities_params = dict(params)
            data = {"count": 43, "results": {"meta": {"real_terms_ids": [100, 101, 200, 201], "aggregation": {"cases": 43}}, "objects": [{"id": 1, "entity_name": "Case BIO-001", "case_id": "BIO-001"}]}}
            return data, 86000

        raise EdwApiError(404, f"Unhandled fake path {path}")


class EdwMcpTests(unittest.TestCase):
    def test_initialize_tools_resources_and_pivot_telemetry(self):
        srv = create_server(client=FakeEdwClient())

        init = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("resources", init["result"]["capabilities"])

        tlist = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        names = {t["name"] for t in tlist}
        self.assertEqual(
            names,
            {"edw_list_datamarts", "edw_datamart_map", "edw_search_terms", "edw_query_entities", "edw_pivot", "edw_analytics_workspace"},
        )

        res_read = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": ANALYTICS_RESOURCE_URI}})
        item = res_read["result"]["contents"][0]
        self.assertEqual(item["mimeType"], MCP_APP_MIME_TYPE)
        self.assertIn("EDW Аналитика", item["text"])
        self.assertLess(len(item["text"].encode("utf-8")), 10 * 1024 * 1024)

        piv = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "edw_pivot",
                "arguments": {"data_mart": "cases-biobank-registry", "rows": "orphan-diseases", "cols": "added-year"},
            },
        })["result"]
        self.assertFalse(piv["isError"])
        txt = piv["content"][0]["text"]
        self.assertLessEqual(len(txt.encode("utf-8")), MAX_MODEL_TEXT_BYTES)
        self.assertIn("[edw-graft] tokens saved ≈", txt)
        self.assertIn("пересекающиеся корзины", txt)
        sc = piv["structuredContent"]
        self.assertEqual(sc["view_kind"], "pivot")
        self.assertGreater(sc["telemetry"]["tokens_saved"], 50000)

        # Workspace entrypoint with empty {} arguments must succeed
        ws = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "edw_analytics_workspace", "arguments": {}},
        })["result"]
        self.assertFalse(ws["isError"])
        self.assertEqual(ws["structuredContent"]["view_kind"], "workspace")

    def test_stage0_client_fallback_pivot(self):
        srv = create_server(client=FakeEdwClient(stage0_only=True))
        piv = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "edw_pivot",
                "arguments": {"data_mart": "cases-biobank-registry", "rows": "orphan-diseases", "cols": "added-year"},
            },
        })["result"]
        self.assertFalse(piv["isError"])
        self.assertEqual(piv["structuredContent"]["execution_mode"], "client_fallback_stage0")
        self.assertEqual(piv["structuredContent"]["matrix"], [[43]])

    def test_not_operator_bang_dash_and_exclude_terms_in_edw_mcp(self):
        fake = FakeEdwClient()
        srv = create_server(client=fake)
        res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "edw_query_entities",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "terms": ["orphan-diseases", "!orphan-diseases/neuro"],
                    "exclude_terms": ["added-year/2025"],
                },
            },
        })["result"]
        self.assertFalse(res["isError"])
        self.assertEqual(fake.last_entities_params["terms"], "100,-101,-201")
        sc = res["structuredContent"]
        self.assertEqual(
            [(t["id"], t["negated"]) for t in sc["applied_terms"]],
            [(100, False), (101, True), (201, True)],
        )
        self.assertIn("− `orphan-diseases/neuro`", res["content"][0]["text"])
        self.assertIn("− `added-year/2025`", res["content"][0]["text"])

    def test_resolve_term_ref_when_summary_omits_path_and_uses_search_filter(self):
        class SummaryOnlyTermListClient(FakeEdwClient):
            def get_json(self, path: str, params: dict[str, Any] | None = None, **kwargs: Any) -> tuple[Any, int]:
                params = params or {}
                if path == "/edw/api/terms/":
                    # Mirror real TermViewSet: TermFilter ignores `path`/`slug`, SearchFilter filters by `search`,
                    # and TermSummarySerializer omits `path`.
                    catalog = [
                        {"id": i, "slug": f"filler-{i}", "name": f"Filler {i}", "parent_id": None}
                        for i in range(1, 20)
                    ] + [
                        {"id": 220, "slug": "kin-proband", "name": "Пробанд", "parent_id": 219},
                    ]
                    q = str(params.get("search") or "").lower()
                    if q:
                        catalog = [t for t in catalog if q in t["slug"].lower() or q in t["name"].lower()]
                    limit = int(params.get("limit") or 10)
                    return {"results": catalog[:limit], "next": None}, 4096
                if path == "/edw/api/terms/220/":
                    return {
                        "id": 220,
                        "slug": "kin-proband",
                        "path": "stand-themes/kinship-role/kin-proband",
                        "name": "Пробанд",
                        "parent_id": 219,
                    }, 512
                return super().get_json(path, params, **kwargs)

        client = SummaryOnlyTermListClient()
        by_full_path = client.resolve_term_ref("!stand-themes/kinship-role/kin-proband")
        self.assertEqual(by_full_path["id"], 220)
        self.assertTrue(by_full_path["_negated"])
        self.assertEqual(by_full_path["path"], "stand-themes/kinship-role/kin-proband")

        by_short_slug = client.resolve_term_ref("!kin-proband")
        self.assertEqual(by_short_slug["id"], 220)
        self.assertTrue(by_short_slug["_negated"])
        self.assertEqual(by_short_slug["path"], "kin-proband")

        # Verify edw_query_entities and edw_pivot surface full-text search filter in output summary
        fake_client = FakeEdwClient()
        srv = create_server(client=fake_client)
        ent_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 91,
            "method": "tools/call",
            "params": {"name": "edw_query_entities", "arguments": {"data_mart": "cases-biobank-registry", "search": "кардиомиопатия"}},
        })["result"]
        self.assertFalse(ent_res["isError"])
        self.assertEqual(fake_client.last_entities_params.get("search"), "кардиомиопатия")
        self.assertIn("Полнотекстовый фильтр: «кардиомиопатия»", ent_res["content"][0]["text"])
        piv_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 92,
            "method": "tools/call",
            "params": {"name": "edw_pivot", "arguments": {"data_mart": "cases-biobank-registry", "rows": "orphan-diseases", "search": "миопатия"}},
        })["result"]
        self.assertFalse(piv_res["isError"])
        self.assertIn("Полнотекстовый фильтр: «миопатия»", piv_res["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
