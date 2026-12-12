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

        if path == "/edw/api/data-marts/99/entities/":
            data = {"count": 14, "results": {"meta": {}, "objects": []}}
            return data, 512

        if path.endswith("/entities/"):
            self.last_entities_params = dict(params)
            data = {"count": 43, "results": {"meta": {"real_terms_ids": [100, 101, 200, 201], "aggregation": {"cases": 43}}, "objects": [{"id": 1, "entity_name": "Case BIO-001", "case_id": "BIO-001"}]}}
            return data, 86000

        if path == "/edw/api/data-marts/7/":
            data = {
                "id": 7,
                "slug": "cases-biobank-registry",
                "path": "cases-biobank-registry",
                "name": "Реестр клинических случаев",
                "terms": [100],
                "exclude_terms": [],
                "relations_detail": [],
            }
            return data, 1024

        if path == "/edw/api/data-marts/7/entities/1/":
            data = {"id": 1, "entity_name": "Case BIO-001", "terms_ids": [100]}
            return data, 512

        raise EdwApiError(404, f"Unhandled fake path {path}")

    def request_json(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> tuple[Any, int]:
        if not hasattr(self, "write_calls"):
            self.write_calls: list[tuple[str, str, Any]] = []
        self.write_calls.append((method, path, body))
        if method == "POST" and path == "/edw/api/data-marts/":
            out = {"id": 99, **dict(body or {}), "path": body.get("slug"), "data_mart_url": "/edw/api/data-marts/99/"}
            return out, 512
        if method == "DELETE" and path.startswith("/edw/api/data-marts/") and path.count("/") == 5:
            return None, 0
        if method in ("POST", "PATCH") and path.startswith("/edw/api/terms/"):
            out = {"id": 501, "name": (body or {}).get("name", "Tag"), "slug": (body or {}).get("slug", "tag"), "path": (body or {}).get("slug", "tag")}
            return out, 256
        if method == "DELETE" and path.startswith("/edw/api/terms/"):
            return None, 0
        if method in ("POST", "PATCH") and "/entities/" in path:
            out = {"id": 88, "entity_name": "Tagged Entity", **dict(body or {})}
            return out, 256
        if method == "DELETE" and "/entities/" in path:
            return None, 0
        raise EdwApiError(404, f"Unhandled write {method} {path}")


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
            {
                "edw_list_datamarts",
                "edw_datamart_map",
                "edw_search_terms",
                "edw_query_entities",
                "edw_pivot",
                "edw_analytics_workspace",
                "edw_save_datamart",
                "edw_delete_datamart",
                "edw_manage_term",
                "edw_tag_entities",
            },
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

    def test_write_tools_save_datamart_manage_term_tag_entities_and_env_toggle(self):
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"EDW_MCP_ALLOW_WRITES": "0"}):
            ro_srv = create_server(client=FakeEdwClient())
            ro_names = {t["name"] for t in ro_srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
            self.assertNotIn("edw_save_datamart", ro_names)
            self.assertNotIn("edw_tag_entities", ro_names)

        fake = FakeEdwClient()
        srv = create_server(client=fake)

        # 1. Save filtered cohort as DataMart with Cyrillic auto-slug and NOT exclusion
        dm_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 201,
            "method": "tools/call",
            "params": {
                "name": "edw_save_datamart",
                "arguments": {
                    "name": "Ранняя эпилепсия 2026",
                    "source_mart": "cases-biobank-registry",
                    "terms": ["orphan-diseases/neuro"],
                    "exclude_terms": ["added-year/2025"],
                },
            },
        })["result"]
        self.assertFalse(dm_res["isError"])
        self.assertEqual(dm_res["structuredContent"]["preview_count"], 14)
        post_method, post_path, post_body = fake.write_calls[0]
        self.assertEqual((post_method, post_path), ("POST", "/edw/api/data-marts/"))
        self.assertEqual(post_body["slug"], "rannyaya-epilepsiya-2026")
        self.assertEqual(post_body["terms"], [100, 101])
        self.assertEqual(post_body["exclude_terms"], [201])

        # 2. Create custom classifier term
        t_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 202,
            "method": "tools/call",
            "params": {
                "name": "edw_manage_term",
                "arguments": {
                    "action": "create",
                    "name": "Кандидат на WGS",
                    "semantic_rule": "OR",
                    "attributes": ["mark"],
                },
            },
        })["result"]
        self.assertFalse(t_res["isError"])
        self.assertEqual(fake.write_calls[1][2]["slug"], "kandidat-na-wgs")
        self.assertEqual(fake.write_calls[1][2]["attributes"], 2)

        # 3. Tag entity inside DataMart
        tag_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 203,
            "method": "tools/call",
            "params": {
                "name": "edw_tag_entities",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "entity_ids": [1],
                    "add_terms": ["orphan-diseases/neuro"],
                },
            },
        })["result"]
        self.assertFalse(tag_res["isError"])
        self.assertEqual(fake.write_calls[2][0], "PATCH")
        self.assertEqual(fake.write_calls[2][2]["terms_ids"], [100, 101])

        # 4. Delete custom DataMart
        del_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 204,
            "method": "tools/call",
            "params": {"name": "edw_delete_datamart", "arguments": {"data_mart": "cases-biobank-registry"}},
        })["result"]
        self.assertFalse(del_res["isError"])
        self.assertEqual(fake.write_calls[3], ("DELETE", "/edw/api/data-marts/7/", None))


if __name__ == "__main__":
    unittest.main()
