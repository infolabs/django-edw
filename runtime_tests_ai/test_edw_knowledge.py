"""Contract & runtime safety tests for `edw.knowledge` (Hybrid RAG, Zero-PII scrubber, pull-worker vectors)."""
from __future__ import annotations

import base64
import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from edw.knowledge import (
    ChunkSpec,
    get_knowledge_status,
    index_entity,
    index_specs,
    search_knowledge,
)
from edw.knowledge.embedders import BaseEmbedder, batch_cosine_scores, pack_vector_f16
from edw.models.defaults.term import Term
from edw_ai_app.models import AIEntity, AIJob, DataMart, KnowledgeChunk


class _DeterministicFakeEmbedder(BaseEmbedder):
    backend_key = "fake_onnx"
    model_name = "fake-embed-8d"
    dim = 8

    def is_available(self) -> bool:
        return True

    def embed_f16(self, texts: list[str], *, is_query: bool = False) -> list[bytes]:
        out: list[bytes] = []
        for t in texts:
            low = (t or "").lower()
            vec = [0.05] * 8
            if any(k in low for k in ("цыпочк", "носках", "toe walking", "hp:0040083")):
                vec[0] = 1.0
            if any(k in low for k in ("судорог", "эпилепс", "seizure", "hp:0001250")):
                vec[1] = 1.0
            if any(k in low for k in ("миопат", "слабость мышц", "дюшенн")):
                vec[2] = 1.0
            if "кетогенн" in low:
                vec[3] = 1.0
            out.append(pack_vector_f16(vec))
        return out


class EdwKnowledgeContractTests(TestCase):
    def setUp(self):
        self.fake_emb = _DeterministicFakeEmbedder()
        self.root_sec = Term.objects.create(
            name="Клинические разделы",
            slug="clinical-sections",
            semantic_rule=Term.OR_RULE,
            active=True,
        )
        self.term_epi = Term.objects.create(
            name="Эпилепсия",
            slug="sec-epilepsy",
            parent=self.root_sec,
            semantic_rule=Term.OR_RULE,
            active=True,
        )
        self.term_nmz = Term.objects.create(
            name="Нервно-мышечные",
            slug="sec-nmz",
            parent=self.root_sec,
            semantic_rule=Term.OR_RULE,
            active=True,
        )

    def test_pack_vector_f16_and_pure_stdlib_cosine_match(self):
        v1 = pack_vector_f16([1.0, 0.0, 0.0, 0.0])
        v2 = pack_vector_f16([0.6, 0.8, 0.0, 0.0])
        v3 = pack_vector_f16([0.0, 1.0, 0.0, 0.0])
        self.assertEqual(len(v1), 8)
        scores_auto = batch_cosine_scores(v1, [v1, v2, v3], 4)
        with patch("edw.knowledge.embedders.np", None):
            scores_stdlib = batch_cosine_scores(v1, [v1, v2, v3], 4)
        for a, b in zip(scores_auto, scores_stdlib):
            self.assertAlmostEqual(a, b, places=3)
        self.assertAlmostEqual(scores_stdlib[0], 1.0, places=3)
        self.assertAlmostEqual(scores_stdlib[1], 0.6, places=2)
        self.assertAlmostEqual(scores_stdlib[2], 0.0, places=3)

    def test_scrubber_strips_contacts_before_chunk_storage_and_hybrid_rrf_finds_non_entity_hpo(self):
        # 1. Index an Entity containing contact PII (email + phone) -> DefaultContactScrubber removes PII
        ent1 = AIEntity.objects.create(
            title="Клиническое наблюдение: кетогенная диета",
            lead="Контакт: test.patient@example.org, тел. +7 (999) 123-45-67",
            text="Выраженный положительный ответ на кетогенную диету при рефрактерных приступах.",
            active=True,
        )
        ent1.terms.add(self.term_epi)

        ent2 = AIEntity.objects.create(
            title="Миодистрофия с мышечной слабостью",
            text="Прогрессирующая слабость мышц плечевого пояса.",
            active=True,
        )
        ent2.terms.add(self.term_nmz)

        with patch("edw.knowledge.indexer.get_embedder", return_value=self.fake_emb), patch(
            "edw.knowledge.retriever.get_embedder", return_value=self.fake_emb
        ):
            r1 = index_entity(ent1, embed=True)
            self.assertTrue(r1["ok"])
            stored_text = " ".join(KnowledgeChunk.objects.filter(entity_id=ent1.pk).values_list("content", flat=True))
            self.assertNotIn("test.patient@example.org", stored_text)
            self.assertNotIn("123-45-67", stored_text)

            index_entity(ent2, embed=True)

            # 2. Index a non-Entity ontology concept (`entity_id=None`, `source_key="hpo:HP:0040083"`)
            index_specs(
                [
                    ChunkSpec(
                        entity_id=None,
                        source_key="hpo:HP:0040083",
                        visibility_scope="public_ref",
                        entity_kind="hpo",
                        title="HP:0040083 Ходьба на носках (Toe walking)",
                        heading_path="Аномалия нервной системы → Нарушение походки",
                        url="/search/#hpo=HP:0040083",
                        key_facts=["Код HPO: HP:0040083", "EN: Toe walking"],
                        content="HP:0040083 Ходьба на носках (Toe walking). Преимущественная опора на передний отдел стопы.",
                        metadata={"code": "HP:0040083", "polarity": "present"},
                    )
                ],
                delete_filter={"source_key": "hpo:HP:0040083"},
                embed=True,
            )

            # Semantic conversational query ("ребенок ходит на цыпочках") has zero exact stem match with "Ходьба на носках",
            # yet Dense vector pass + RRF retrieves HP:0040083!
            sem_rep = search_knowledge("ребенок ходит на цыпочках", entity_kinds=["hpo"])
            self.assertTrue(sem_rep["ok"])
            self.assertEqual(sem_rep["mode_used"], "hybrid")
            self.assertEqual(len(sem_rep["documents"]), 1)
            self.assertEqual(sem_rep["documents"][0]["source_key"], "hpo:HP:0040083")
            self.assertIsNotNone(sem_rep["answer_capsule"])

            # 3. DataMart + boolean NOT (`exclude_terms=["!sec-epilepsy"]`) excludes ent1
            dm = DataMart.objects.create(name="Все случаи", slug="all-cases", active=True)
            dm.terms.add(self.root_sec)
            filtered_rep = search_knowledge(
                "кетогенная диета или слабость мышц",
                data_mart="all-cases",
                exclude_term_ids=["!sec-epilepsy"],
            )
            eids = [d["entity_id"] for d in filtered_rep["documents"]]
            self.assertNotIn(ent1.pk, eids)
            self.assertIn(ent2.pk, eids)

            # 4. Negated polarity filtering (`exclude_negated=True`)
            index_specs(
                [
                    ChunkSpec(
                        entity_id=None,
                        source_key="case:200:neg",
                        visibility_scope="clinician_domain",
                        entity_kind="clinical_case",
                        title="Осмотр #200",
                        content="Судороги и эпилептические приступы категорически отрицает.",
                        metadata={"polarity": "absent"},
                    ),
                    ChunkSpec(
                        entity_id=None,
                        source_key="case:201:pos",
                        visibility_scope="clinician_domain",
                        entity_kind="clinical_case",
                        title="Осмотр #201",
                        content="Судороги фебрильные и афебрильные с 2 лет.",
                        metadata={"polarity": "present"},
                    ),
                ],
                delete_filter={"source_key__in": ["case:200:neg", "case:201:pos"]},
                embed=True,
            )
            pos_only = search_knowledge(
                "судороги",
                entity_kinds=["clinical_case"],
                exclude_negated=True,
            )
            keys = [d["source_key"] for d in pos_only["documents"]]
            self.assertIn("case:201:pos", keys)
            self.assertNotIn("case:200:neg", keys)

            # 5. Scope isolation (`visibility_scopes=['public_ref']` never returns `clinician_domain`)
            ref_only = search_knowledge("судороги или носках", visibility_scopes=["public_ref"])
            for doc in ref_only["documents"]:
                self.assertEqual(doc["visibility_scope"], "public_ref")

    def test_pull_worker_embed_chunks_and_rest_endpoints(self):
        chunk = KnowledgeChunk.objects.create(
            entity_id=None,
            source_key="hpo:HP:0001250",
            visibility_scope="public_ref",
            entity_kind="hpo",
            title="HP:0001250 Судороги (Seizure)",
            content="HP:0001250 Судороги, эпилептические приступы.",
            content_hash="hash-hp-0001250",
        )
        # Simulate pull-worker heartbeat with embedder headers + completing an embed_chunks job
        job = AIJob.objects.create(
            entity_id=None,
            kind="embed_chunks",
            state="queued",
            payload={
                "chunk_ids": [chunk.pk],
                "content_hashes": ["hash-hp-0001250"],
                "texts": [chunk.content],
                "is_query": False,
                "dim": 8,
            },
        )
        auth = {"HTTP_AUTHORIZATION": "Bearer test-worker-secret-token"}
        claim_resp = self.client.get(
            "/edw/api/ai/worker/jobs/next/",
            HTTP_X_WORKER="gx102-test-worker",
            HTTP_X_WORKER_MODEL="EagerBeager/laya-edw-s1@0.4.1",
            HTTP_X_WORKER_EMBED_MODEL="fake-embed-8d",
            HTTP_X_WORKER_EMBED_DIM="8",
            **auth,
        )
        self.assertEqual(claim_resp.status_code, 200)
        claimed = claim_resp.json()["job"]
        self.assertEqual(claimed["id"], job.pk)
        self.assertEqual(claimed["kind"], "embed_chunks")

        vec_bytes = self.fake_emb.embed_f16([chunk.content])[0]
        comp_resp = self.client.post(
            f"/edw/api/ai/worker/jobs/{job.pk}/result/",
            data=json.dumps({
                "backend": "pull_worker_onnx",
                "model": "fake-embed-8d",
                "dim": 8,
                "latency_ms": 4.2,
                "vectors_b64_f16": [base64.b64encode(vec_bytes).decode("ascii")],
            }),
            content_type="application/json",
            **auth,
        )
        self.assertEqual(comp_resp.status_code, 200)
        chunk.refresh_from_db()
        self.assertEqual(chunk.embedding_model, "fake-embed-8d")
        self.assertEqual(chunk.embedding_dim, 8)
        self.assertEqual(bytes(chunk.embedding_f16), vec_bytes)

        # REST endpoints `/edw/api/knowledge/status/` and `/edw/api/knowledge/search/`
        st = self.client.get("/edw/api/knowledge/status/?fresh=1")
        self.assertEqual(st.status_code, 200)
        st_data = st.json()
        self.assertTrue(st_data["enabled"])
        self.assertEqual(st_data["vector_chunks"], 1)

        with override_settings(EDW_KNOWLEDGE={"enabled": True, "chunk_model": "edw_ai_test.KnowledgeChunk", "mode": "lexical"}):
            sr = self.client.post(
                "/edw/api/knowledge/search/",
                data=json.dumps({"query": "HP:0001250 Судороги", "kinds": ["hpo"]}),
                content_type="application/json",
            )
            self.assertEqual(sr.status_code, 200)
            sr_data = sr.json()
            self.assertTrue(sr_data["ok"])
            self.assertEqual(sr_data["documents"][0]["source_key"], "hpo:HP:0001250")

    def test_rust_float16_vector_index_and_crosslink_parity(self):
        from edw.knowledge.retriever import (
            clear_local_vector_index_cache,
            find_semantic_crosslink_candidates,
        )

        e1 = AIEntity.objects.create(
            title="Кетогенная диета при эпилепсии",
            text="Эффективность кетогенной диеты при судорогах.",
            active=True,
        )
        e2 = AIEntity.objects.create(
            title="Рефрактерные судороги и кетогенная терапия",
            text="Опыт ведения эпилепсии и кетогенной диеты.",
            active=True,
        )
        e3 = AIEntity.objects.create(
            title="Миопатия Дюшенна и слабость мышц",
            text="Наследственная мышечная слабость.",
            active=True,
        )

        with patch("edw.knowledge.indexer.get_embedder", return_value=self.fake_emb), patch(
            "edw.knowledge.retriever.get_embedder", return_value=self.fake_emb
        ):
            for ent in (e1, e2, e3):
                index_entity(ent, embed=True)
            clear_local_vector_index_cache()

            with override_settings(
                EDW_KNOWLEDGE={"enabled": True, "chunk_model": "edw_ai_test.KnowledgeChunk", "use_rust_accel": False}
            ):
                py_search = search_knowledge("судороги и кетогенная диета")
                py_cross = find_semantic_crosslink_candidates(min_similarity=0.70, limit=10)

            with override_settings(
                EDW_KNOWLEDGE={"enabled": True, "chunk_model": "edw_ai_test.KnowledgeChunk", "use_rust_accel": True}
            ):
                rs_search = search_knowledge("судороги и кетогенная диета")
                rs_cross = find_semantic_crosslink_candidates(min_similarity=0.70, limit=10)

            self.assertEqual(
                [(d["entity_id"], d["score"], d["semantic_score"]) for d in py_search["documents"]],
                [(d["entity_id"], d["score"], d["semantic_score"]) for d in rs_search["documents"]],
            )
            self.assertEqual(py_cross, rs_cross)
