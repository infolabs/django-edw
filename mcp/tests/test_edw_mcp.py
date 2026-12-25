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
                    {"id": 12, "slug": "doctors-clinical-profiles", "path": "doctors-clinical-profiles", "name": "Профили врачей-генетиков"},
                ]
            }
            return data, len(json.dumps(data).encode())

        if path.endswith("/entities/similar/"):
            self.last_similar_params = dict(params)
            if self.stage0_only:
                raise EdwApiError(404, "Not found")
            mode = params.get("mode") or "similarity"
            is_routing = mode == "routing"
            data = {
                "data_mart": {
                    "id": 12 if is_routing else 7,
                    "slug": "doctors-clinical-profiles" if is_routing else "cases-biobank-registry",
                    "name": "Профили врачей-генетиков" if is_routing else "Реестр клинических случаев",
                    "entity_model": "doctor" if is_routing else "clinicalcase",
                },
                "mode": mode,
                "asymmetry_theta": 1.0 if is_routing else 0.75,
                "source_entity": {"id": 27241, "entity_name": "Карта BIO-27241", "entity_model": "patient"},
                "query_profile": {
                    "slots_count": 3,
                    "axes_count": 2,
                    "slots": [
                        {"term_id": 101, "slug": "neuro", "path": "orphan-diseases/neuro", "name": "Нервно-мышечные", "ic": 3.42, "axis": "orphan-diseases"},
                    ],
                },
                "total_distinct_entities": 14 if is_routing else 634,
                "count": 2,
                "results": [
                    {
                        "entity": {
                            "id": 501 if is_routing else 27999,
                            "entity_name": "Боровиков А.О." if is_routing else "Карта BIO-27999",
                            "short_characteristics": [{"name": "Профиль", "values": ["Неврология / нейрогенетика"]}],
                        },
                        "similarity": {
                            "score": 0.912,
                            "score_pct": 91.2,
                            "matched_slots": 3,
                            "total_slots": 3,
                            "covered_axes": 2,
                            "total_axes": 2,
                            "exact_matches": [{"term_id": 101, "path": "orphan-diseases/neuro", "name": "Нервно-мышечные", "ic": 3.42}],
                            "generalized_matches": [
                                {
                                    "query_term": "Фокальные моторные приступы",
                                    "matched_term": "Фокальные приступы",
                                    "direction": "broader" if is_routing else "sideways",
                                    "mica_term": "Фокальные приступы",
                                    "similarity": 0.84,
                                }
                            ],
                            "missing_terms": [],
                            "xor_conflicts": [],
                        },
                    }
                ],
                "telemetry": {
                    "entities_aggregated": 14 if is_routing else 634,
                    "candidate_pool_evaluated": 14 if is_routing else 120,
                    "input_concepts_count": 3,
                    "expanded_terms_count": 19,
                    "equivalent_rest_calls": 11,
                    "raw_records_exposed": 1,
                },
            }
            return data, len(json.dumps(data).encode())

        if path.endswith("/entities/pivot/"):
            self.last_pivot_params = dict(params)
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
                {"id": 254, "slug": "responsible-doctor", "path": "responsible-doctor", "name": "Ответственный врач", "semantic_rule": 10, "parent_id": None, "attributes": ["relation"]},
                {"id": 255, "slug": "diagnosed-disease", "path": "diagnosed-disease", "name": "Установленный диагноз", "semantic_rule": 10, "parent_id": None, "attributes": ["relation"]},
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

        if path.endswith("/entities/facet-counts/"):
            self.last_facet_params = dict(params)
            data = {
                "data_mart": {"id": 7, "slug": "cases-biobank-registry", "name": "Реестр клинических случаев"},
                "total_distinct_entities": 38,
                "nodes": [
                    {
                        "id": 100,
                        "slug": "orphan-diseases",
                        "path": "orphan-diseases",
                        "name": "Орфанные группы",
                        "semantic_rule": "OR",
                        "count": 38,
                        "children": [],
                    }
                ],
            }
            return data, 512

        if path.endswith("/entities/"):
            self.last_entities_params = dict(params)
            if params.get("group_by") and params.get("alike"):
                data = {
                    "count": 2,
                    "results": {
                        "meta": {"group_by": ["patient_record_id"], "group_by_mode": params["group_by"], "total_entities_count": 2},
                        "objects": [
                            {"id": 1, "entity_name": "Case BIO-001"},
                            {"id": 2, "entity_name": "Case BIO-002"},
                        ],
                    },
                }
                return data, 1024
            if params.get("group_by"):
                data = {
                    "count": 38,
                    "results": {
                        "meta": {
                            "group_by": ["patient_record_id"],
                            "group_by_mode": params["group_by"],
                            "group_by_options": [
                                {"key": "none", "label": "Все случаи", "is_grouped": False},
                                {"key": "patient", "label": "По пациенту", "is_grouped": True},
                            ],
                            "total_entities_count": 43,
                        },
                        "objects": [
                            {"id": 1, "entity_name": "Case BIO-001", "case_id": "BIO-001", "group_size": 2, "alike": 1}
                        ],
                    },
                }
                return data, 2048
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

        if path in ("/edw/api/data-marts/7/entities/1/", "/edw/api/data-marts/7/entities/2/"):
            eid = int(path.rstrip("/").split("/")[-1])
            data = {"id": eid, "entity_name": f"Case BIO-00{eid}", "terms_ids": [100]}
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
                "edw_find_similar",
                "edw_analytics_workspace",
                "edw_save_datamart",
                "edw_delete_datamart",
                "edw_manage_term",
                "edw_tag_entities",
                "edw_s1_classify",
                "edw_manage_s1_models",
                "edw_export_s1_dataset",
                "edw_knowledge_search",
                "edw_knowledge_status",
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

    def test_group_by_alike_and_expand_group_by_in_edw_mcp(self):
        fake = FakeEdwClient()
        srv = create_server(client=fake)

        q_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 301,
            "method": "tools/call",
            "params": {
                "name": "edw_query_entities",
                "arguments": {"data_mart": "cases-biobank-registry", "group_by": "patient"},
            },
        })["result"]
        self.assertFalse(q_res["isError"])
        self.assertEqual(fake.last_entities_params["group_by"], "patient")
        self.assertEqual(fake.last_entities_params["ordering"], "-group_size,-created_at")
        self.assertEqual(q_res["structuredContent"]["group_by_mode"], "patient")
        self.assertEqual(q_res["structuredContent"]["total_entities_count"], 43)
        self.assertIn("Сгруппированная выборка", q_res["content"][0]["text"])

        p_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 302,
            "method": "tools/call",
            "params": {
                "name": "edw_pivot",
                "arguments": {"data_mart": "cases-biobank-registry", "rows": "orphan-diseases", "group_by": "patient"},
            },
        })["result"]
        self.assertFalse(p_res["isError"])
        self.assertEqual(fake.last_pivot_params["group_by"], "patient")

        m_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 303,
            "method": "tools/call",
            "params": {
                "name": "edw_datamart_map",
                "arguments": {"data_mart": "cases-biobank-registry", "group_by": "patient"},
            },
        })["result"]
        self.assertFalse(m_res["isError"])
        self.assertEqual(fake.last_facet_params["group_by"], "patient")

        tag_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 304,
            "method": "tools/call",
            "params": {
                "name": "edw_tag_entities",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "entity_ids": [1],
                    "expand_group_by": "patient",
                    "add_terms": ["orphan-diseases/neuro"],
                },
            },
        })["result"]
        self.assertFalse(tag_res["isError"])
        patched_paths = [p for m, p, _ in fake.write_calls if m == "PATCH"]
        self.assertEqual(patched_paths, ["/edw/api/data-marts/7/entities/1/", "/edw/api/data-marts/7/entities/2/"])
        self.assertEqual(tag_res["structuredContent"]["updated_ids"], [1, 2])

    def test_find_similar_routing_stage0_and_single_type_json_schemas(self):
        fake = FakeEdwClient()
        srv = create_server(client=fake)

        # 1. Verify every tool property & array items uses a single JSON Schema type string (DSH invariant)
        tools = srv.handle_message({"jsonrpc": "2.0", "id": 400, "method": "tools/list"})["result"]["tools"]
        for tool in tools:
            schema = tool["inputSchema"]
            self.assertEqual(schema.get("type"), "object", tool["name"])
            for prop_name, prop in (schema.get("properties") or {}).items():
                self.assertIsInstance(prop.get("type"), str, f"{tool['name']}.{prop_name} type must be str")
                if prop.get("type") == "array":
                    self.assertIsInstance(
                        (prop.get("items") or {}).get("type"),
                        str,
                        f"{tool['name']}.{prop_name}.items.type must be str",
                    )

        # 2. Cross-mart routing mode (Patient #27241 -> doctors-clinical-profiles) + NOT exclude_terms
        route_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 401,
            "method": "tools/call",
            "params": {
                "name": "edw_find_similar",
                "arguments": {
                    "data_mart": "doctors-clinical-profiles",
                    "similar_to_entity": 27241,
                    "mode": "routing",
                    "exclude_terms": ["added-year/2025"],
                    "limit": 5,
                },
            },
        })["result"]
        self.assertFalse(route_res["isError"])
        self.assertEqual(fake.last_similar_params["similar_to"], 27241)
        self.assertEqual(fake.last_similar_params["mode"], "routing")
        self.assertEqual(fake.last_similar_params["terms"], "-201")
        r_txt = route_res["content"][0]["text"]
        self.assertIn("91.2%", r_txt)
        self.assertIn("Боровиков А.О.", r_txt)
        self.assertIn("↑ обобщ.", r_txt)
        r_sc = route_res["structuredContent"]
        self.assertEqual(r_sc["view_kind"], "similar")
        self.assertEqual(r_sc["mode"], "routing")
        self.assertEqual(r_sc["execution_mode"], "server_similar")

        # 3. Stage-0 fallback when server lacks /entities/similar/
        s0_srv = create_server(client=FakeEdwClient(stage0_only=True))
        s0_res = s0_srv.handle_message({
            "jsonrpc": "2.0",
            "id": 402,
            "method": "tools/call",
            "params": {
                "name": "edw_find_similar",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "like_terms": ["orphan-diseases/neuro"],
                },
            },
        })["result"]
        self.assertFalse(s0_res["isError"])
        self.assertEqual(s0_res["structuredContent"]["execution_mode"], "client_fallback_stage0")
        self.assertEqual(s0_res["structuredContent"]["count"], 1)

    def test_relation_target_virtual_terms_and_subj_in_pivot_map_and_query(self):
        fake = FakeEdwClient()
        srv = create_server(client=fake)

        # 1. edw_pivot with virtual relation path in `terms` + explicit `subj` + `date_from`
        piv = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 450,
            "method": "tools/call",
            "params": {
                "name": "edw_pivot",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "rows": "diagnosed-disease",
                    "terms": ["responsible-doctor/25870", "orphan-diseases/neuro"],
                    "exclude_terms": ["diagnosed-disease:9999"],
                    "subj": [25870],
                    "date_from": "2025-01-01",
                },
            },
        })["result"]
        self.assertFalse(piv["isError"])
        self.assertEqual(fake.last_pivot_params["rows"], "diagnosed-disease")
        self.assertEqual(fake.last_pivot_params["terms"], "101")
        self.assertEqual(fake.last_pivot_params["rel_targets"], "254:25870,-255:9999")
        self.assertEqual(fake.last_pivot_params["subj"], "25870")
        self.assertEqual(fake.last_pivot_params["date_from"], "2025-01-01")

        # 2. edw_datamart_map & edw_query_entities forward `rel_targets` and `subj`
        mp = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 451,
            "method": "tools/call",
            "params": {
                "name": "edw_datamart_map",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "parent": "responsible-doctor",
                    "rel_targets": ["responsible-doctor:25870"],
                },
            },
        })["result"]
        self.assertFalse(mp["isError"])
        self.assertEqual(fake.last_facet_params["parent"], "responsible-doctor")
        self.assertEqual(fake.last_facet_params["rel_targets"], "254:25870")

        qr = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 452,
            "method": "tools/call",
            "params": {
                "name": "edw_query_entities",
                "arguments": {
                    "data_mart": "cases-biobank-registry",
                    "subj": [25870],
                },
            },
        })["result"]
        self.assertFalse(qr["isError"])
        self.assertEqual(fake.last_entities_params["subj"], "25870")

    def test_tool_result_supports_multimodal_image_content_blocks(self):
        from edw_mcp.protocol import ToolResult

        tr = ToolResult(
            text="Desktop & Mobile snapshots",
            images=[
                {"data": "UklGRg==", "mimeType": "image/webp"},
                {"data": "iVBORw==", "mimeType": "image/png"},
            ],
            structured_content={"ok": True},
        )
        d = tr.to_mcp_dict()
        self.assertEqual(len(d["content"]), 3)
        self.assertEqual(d["content"][0], {"type": "text", "text": "Desktop & Mobile snapshots"})
        self.assertEqual(d["content"][1], {"type": "image", "data": "UklGRg==", "mimeType": "image/webp"})
        self.assertEqual(d["content"][2], {"type": "image", "data": "iVBORw==", "mimeType": "image/png"})

    def test_mcp_prompts_list_and_get_protocol(self):
        from edw_mcp.protocol import McpServer, PromptSpec

        srv = McpServer(name="edw-mcp-test", version="0.2.0")
        srv.register_prompt(PromptSpec(
            name="publisher_surgical_page_edit",
            title="Точечная правка страницы",
            description="Рецепт безопасной правки страницы через publisher_patch_block.",
            arguments=[
                {"name": "target_path", "description": "Путь страницы", "required": True},
                {"name": "goal", "description": "Описание задачи", "required": False},
            ],
            renderer=lambda args: f"Правка {args['target_path']}: {args.get('goal') or 'обновление'}",
        ))

        init_res = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
        self.assertIn("prompts", init_res["capabilities"])

        plist = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "prompts/list", "params": {}})["result"]
        self.assertEqual(len(plist["prompts"]), 1)
        self.assertEqual(plist["prompts"][0]["name"], "publisher_surgical_page_edit")

        err_missing = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "prompts/get",
            "params": {"name": "publisher_surgical_page_edit", "arguments": {}},
        })
        self.assertEqual(err_missing["error"]["code"], -32602)

        pget = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "prompts/get",
            "params": {
                "name": "publisher_surgical_page_edit",
                "arguments": {"target_path": "/sozdaem/smi/", "goal": "добавить видео"},
            },
        })["result"]
        self.assertEqual(pget["messages"][0]["role"], "user")
        self.assertIn("/sozdaem/smi/", pget["messages"][0]["content"]["text"])

    def test_edw_mcp_role_scoped_profiles_filter_list_and_enforce_calls(self):
        fake = FakeEdwClient()
        srv_analyst = create_server(client=fake, profile="analyst")
        init_res = srv_analyst.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
        self.assertEqual(init_res["serverInfo"]["profile"], "analyst")

        tlist = srv_analyst.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})["result"]["tools"]
        names = {t["name"] for t in tlist}
        self.assertIn("edw_pivot", names)
        self.assertIn("edw_find_similar", names)
        self.assertNotIn("edw_tag_entities", names)
        self.assertNotIn("edw_delete_datamart", names)

        # Calling a write tool filtered out by analyst profile returns -32602 capability error
        blocked = srv_analyst.handle_message({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "edw_delete_datamart", "arguments": {"data_mart": "cases-biobank-registry"}},
        })
        self.assertEqual(blocked["error"]["code"], -32602)
        self.assertIn("EDW_MCP_PROFILE='analyst'", blocked["error"]["message"])

        srv_journalist = create_server(client=fake, profile="journalist")
        j_names = {t.name for t in srv_journalist.visible_tools()}
        self.assertEqual(j_names, {"edw_search_terms", "edw_s1_classify", "edw_knowledge_search"})

    def test_mcp_initialize_exposes_server_instructions_for_agent_harnesses(self):
        fake = FakeEdwClient()
        srv = create_server(client=fake, profile="webmaster")
        srv.append_instructions("Правило 1: используй хирургию блоков.")
        srv.append_instructions("Правило 2: проверяй public_reachability.")
        init_res = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
        self.assertIn("instructions", init_res)
        self.assertIn("Правило 1", init_res["instructions"])
        self.assertIn("Правило 2", init_res["instructions"])
        self.assertLess(len(init_res["instructions"].encode("utf-8")), 32768)

    def test_edw_s1_canonical_tools_and_dsh_strict_json_schemas(self):
        fake = FakeEdwClient()
        fake.s1_classify = lambda payload: (
            {
                "count": 1,
                "mode": payload.get("mode") or "hybrid_rerank",
                "backend": "laya_worker_onnx",
                "model": "EagerBeager/laya-edw-s1@0.4.0-fp32",
                "total_latency_ms": 62.4,
                "results": [
                    {
                        "id": "case:101",
                        "entity_kind": "clinicalcase",
                        "entity_id": 101,
                        "title": "Клинический случай #101",
                        "accepted_terms": [
                            {"term_id": 501, "slug": "hp-0001166", "name": "Арахнодактилия", "confidence": 0.93, "polarity": "present"},
                            {"term_id": 601, "slug": "excl-hp-0001250", "name": "Исключено: Судороги", "confidence": 0.89, "polarity": "absent"},
                        ],
                        "missing_terms": [{"term_id": 501, "slug": "hp-0001166", "name": "Арахнодактилия", "confidence": 0.93}],
                        "family_terms": [{"positive_term_id": 701, "slug": "hp-0003198", "name": "Миопатия", "confidence": 0.81}],
                        "custom_answers": {"route_urgent": {"type": "noul", "noul": 0.12}},
                    }
                ],
                "ontology_empty_description_terms": [],
            },
            2048,
        )
        fake.manage_s1_models = lambda payload: (
            {
                "desired_active_version": "s1-edw-v002",
                "worker": {"online": True, "name": "gx102-s1", "active_model": "s1-edw-v002"},
                "gold_cursor": {"new_gold_traces": 12, "total_gold_traces": 84},
                "policy": {"gate_profile": "clinical_mdm", "auto_distill_threshold": 40, "auto_promote_on_gate": True},
                "versions": [
                    {
                        "version_tag": "s1-edw-v002",
                        "status": "active",
                        "is_desired_active": True,
                        "gate_passed": True,
                        "choice_accuracy": 0.962,
                        "ece": 0.021,
                        "polarity_accuracy": 0.948,
                        "gold_traces_count": 72,
                    }
                ],
            },
            1536,
        )
        fake.export_s1_dataset = lambda **kwargs: (
            {
                "summary": {
                    "traces_total": 84,
                    "paired_traces": 60,
                    "gold_traces": 72,
                    "mean_question_agreement": 0.934,
                    "term_f1": 0.912,
                    "routing_top1_agreement": 0.95,
                    "exported_records": 72,
                    "exported_by_kind": {"clinicalcase": 72},
                    "total_hard_negatives": 9,
                },
                "records_count": 72,
            },
            1024,
        )

        srv = create_server(client=fake)
        tools = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertIn("edw_s1_classify", names)
        self.assertIn("edw_manage_s1_models", names)
        self.assertIn("edw_export_s1_dataset", names)

        # Verify strict DSH JSON Schema compatibility: no union types (`type: [...]`) and no untyped `items: {}`
        def _assert_strict_schema(node, path=""):
            if isinstance(node, dict):
                tval = node.get("type")
                self.assertFalse(isinstance(tval, list), f"Union type forbidden for DSH at {path}: {tval}")
                if tval == "array":
                    self.assertTrue(
                        isinstance(node.get("items"), dict) and bool(node["items"].get("type")),
                        f"Untyped array items forbidden for DSH at {path}: {node}",
                    )
                for k, v in node.items():
                    _assert_strict_schema(v, f"{path}.{k}")
            elif isinstance(node, list):
                for idx, v in enumerate(node):
                    _assert_strict_schema(v, f"{path}[{idx}]")

        for t in tools:
            _assert_strict_schema(t["inputSchema"], t["name"])

        c_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "edw_s1_classify", "arguments": {"entity_id": 101, "mode": "hybrid_rerank"}},
        })["result"]
        self.assertFalse(c_res["isError"])
        self.assertIn("hp-0001166", c_res["content"][0]["text"])
        self.assertIn("telemetry", c_res["structuredContent"])

        m_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "edw_manage_s1_models", "arguments": {"action": "status"}},
        })["result"]
        self.assertFalse(m_res["isError"])
        self.assertIn("s1-edw-v002", m_res["content"][0]["text"])

        # Analyst profile cannot trigger training on edw_manage_s1_models
        srv_analyst = create_server(client=fake, profile="analyst")
        blocked = srv_analyst.handle_message({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "edw_manage_s1_models", "arguments": {"action": "trigger_train"}},
        })["result"]
        self.assertTrue(blocked["isError"])

        d_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "edw_export_s1_dataset", "arguments": {"only_gold": True}},
        })["result"]
        self.assertFalse(d_res["isError"])
        self.assertEqual(d_res["structuredContent"]["summary"]["gold_traces"], 72)

    def test_edw_knowledge_search_and_status_tools(self):
        fake = FakeEdwClient()
        fake.knowledge_search = lambda payload: (
            {
                "ok": True,
                "mode_used": "hybrid",
                "query": payload.get("query", ""),
                "total_candidates": 2,
                "elapsed_ms": 12.4,
                "answer_capsule": {
                    "lead": "HP:0040083 — Ходьба на носках (Toe walking)",
                    "lead_source": {"source_index": 1, "title": "HP:0040083 Ходьба на носках", "url": "/search/"},
                    "facts": [{"fact": "Код HPO: HP:0040083", "title": "HP:0040083 Ходьба на носках", "url": "/search/"}],
                },
                "documents": [
                    {
                        "entity_id": None,
                        "source_key": "hpo:HP:0040083",
                        "entity_kind": "hpo",
                        "entity_kind_label": "Фенотип HPO",
                        "title": "HP:0040083 Ходьба на носках (Toe walking)",
                        "primary_section": "Аномалия нервной системы",
                        "snippet": "Ходьба на цыпочках / носках без опоры на пятку.",
                        "polarity": "present",
                        "semantic_score": 0.8712,
                        "matched_sections": [],
                    }
                ],
            },
            1800,
        )
        fake.knowledge_status = lambda fresh=False: (
            {
                "enabled": True,
                "mode": "auto",
                "vector_engine": "float16_simd",
                "embedding_backend": "pull_worker",
                "embedding_model": "qwen3-embedding-0.6b-int8",
                "embedding_dim": 1024,
                "embedder_online": True,
                "total_entities": 736,
                "total_chunks": 4200,
                "vector_chunks": 4200,
                "vector_coverage_pct": 100.0,
                "by_kind": {"hpo": 3829, "disease": 371},
                "by_scope": {"public_ref": 4200},
            },
            768,
        )
        srv = create_server(client=fake, profile="analyst")
        s_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "edw_knowledge_search",
                "arguments": {"query": "ходит на цыпочках", "kinds": ["hpo"], "exclude_negated": True},
            },
        })["result"]
        self.assertFalse(s_res["isError"])
        self.assertIn("HP:0040083", s_res["content"][0]["text"])
        self.assertIn("[Есть]", s_res["content"][0]["text"])
        self.assertGreater(s_res["structuredContent"]["telemetry"]["tokens_saved"], 0)

        st_res = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "edw_knowledge_status", "arguments": {"fresh": True}},
        })["result"]
        self.assertFalse(st_res["isError"])
        self.assertIn("qwen3-embedding-0.6b-int8", st_res["content"][0]["text"])
        self.assertEqual(st_res["structuredContent"]["vector_coverage_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()
