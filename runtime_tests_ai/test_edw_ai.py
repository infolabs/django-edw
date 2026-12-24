"""Runtime test suite for `edw.ai` (Neuro-Symbolic System-One `Laya S1` engine)."""
from __future__ import annotations

from io import StringIO
from pathlib import Path
import pytest

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, override_settings

from edw.ai import backends, compiler, dataset, pull_worker, registry, scrubbers, service
from edw.ai.protocol import Answer, DecisionResult
from edw_ai_app.models import AIDecisionTrace, AIEntity, AIJob, AIModelArtifact, Term


class _PrefixMarkerScrubber(scrubbers.BaseScrubber):
    def scrub_text(self, text: str, *, field: str = "", context=None) -> str:
        return text.replace("Иванов Иван Иванович", "[PATIENT_FIO]")


@pytest.mark.django_db
def test_zero_pii_contact_and_custom_domain_scrubber_chain():
    raw_state = {
        "title": "Пациент Иванов Иван Иванович · HP:0001250",
        "subtitle": "Дата осмотра 12.05.2026",
        "lead": "Связаться: doctor@mgnc.ru, тел. +7 (926) 555-44-33, https://portal.example.org/private?id=99",
        "text": "Токен Bearer secret_token_1234567890abcdef, IP 192.168.31.102, код HP:0000098.",
    }
    with override_settings(EDW_AI={"enabled": True, "scrubber": _PrefixMarkerScrubber()}):
        cleaned = scrubbers.scrub_state(raw_state)

    assert "[PATIENT_FIO]" in cleaned["title"]
    assert "Иванов" not in cleaned["title"]
    # Ontology codes and clinical dates must never be eaten by phone/IP scrubbers
    assert "HP:0001250" in cleaned["title"]
    assert "12.05.2026" in cleaned["subtitle"]
    assert "HP:0000098" in cleaned["text"]
    # Contacts, URLs, IPs, and tokens must be scrubbed
    assert "doctor@mgnc.ru" not in cleaned["lead"]
    assert "[EMAIL]" in cleaned["lead"]
    assert "555-44-33" not in cleaned["lead"]
    assert "[PHONE]" in cleaned["lead"]
    assert "[URL:portal.example.org]" in cleaned["lead"]
    assert "secret_token" not in cleaned["text"]
    assert "192.168.31.102" not in cleaned["text"]


@pytest.mark.django_db
def test_flat_xor_and_or_compile_apply_and_gold_dataset_export():
    inh_root = Term.objects.create(name="Тип наследования", slug="inheritance", semantic_rule=Term.XOR_RULE, active=True)
    inh_ad = Term.objects.create(
        name="Аутосомно-доминантный",
        slug="inh-ad",
        description="Аутосомно-доминантное наследование в поколениях",
        parent=inh_root,
        active=True,
    )
    inh_ar = Term.objects.create(
        name="Аутосомно-рецессивный",
        slug="inh-ar",
        description="Аутосомно-рецессивный тип",
        parent=inh_root,
        active=True,
    )

    sec_root = Term.objects.create(name="Разделы", slug="sections", semantic_rule=Term.OR_RULE, active=True)
    sec_neuro = Term.objects.create(
        name="Неврология",
        slug="sec-neuro",
        description="Неврологические и нейродегенеративные синдромы",
        parent=sec_root,
        active=True,
    )
    sec_cardio = Term.objects.create(
        name="Кардиология",
        slug="sec-cardio",
        description="Наследственные кардиомиопатии и аритмии",
        parent=sec_root,
        active=True,
    )

    ent = AIEntity.objects.create(
        title="Наследственный случай doctor@clinic.ru",
        lead="Аутосомно-доминантное наследование",
        text="Неврологические и нейродегенеративные синдромы, аутосомно-доминантный тип.",
        active=True,
    )
    # Pre-seed contradicting XOR sibling to verify automatic XOR displacement on apply_analysis
    ent.terms.add(inh_ar)

    with override_settings(
        EDW_AI={
            "enabled": True,
            "trace_model": "edw_ai_test.AIDecisionTrace",
            "decision_chain": ["stub"],
            "tag_roots": ["inheritance", "sections"],
            "min_confidence": 0.50,
        }
    ):
        report = service.analyze_entity(ent)
        applied = service.apply_analysis(ent, report)
        current_ids = set(ent.terms.values_list("id", flat=True))
        assert inh_ad.pk in current_ids
        assert inh_ar.pk not in current_ids
        assert sec_neuro.pk in current_ids
        assert sec_cardio.pk not in current_ids
        assert inh_ar.pk in applied["removed_term_ids"]

        gold_id = service.record_gold(ent, gold_routing_target="dr_neuro")
        assert gold_id is not None
        tr = AIDecisionTrace.objects.get(pk=gold_id)
        assert tr.gold_layout == "dr_neuro"
        assert "doctor@clinic.ru" not in str(tr.anonymized_state)

        exported = dataset.export_training_dataset(limit=50, only_gold=True)
        assert exported["summary"]["gold_traces"] == 1
        assert len(exported["records"]) == 1
        rec = exported["records"][0]
        assert "doctor@clinic.ru" not in exported["jsonl"]
        assert rec["target_routing"] == "dr_neuro"


@pytest.mark.django_db
def test_cascade_deep_mptt_beam_traversal_and_specificity_normalization():
    hpo_root = Term.objects.create(name="Фенотипы HPO", slug="hpo-cas", semantic_rule=Term.AND_RULE, active=True)
    sys_neuro = Term.objects.create(
        name="Аномалии нервной системы",
        slug="sys-neuro",
        description="Неврологические нарушения, атаксия, мозжечок",
        parent=hpo_root,
        semantic_rule=Term.OR_RULE,
        active=True,
    )
    sys_skin = Term.objects.create(
        name="Аномалии кожи",
        slug="sys-skin",
        description="Дерматологические пятна и гиперкератоз",
        parent=hpo_root,
        semantic_rule=Term.OR_RULE,
        active=True,
    )
    mid_ataxia = Term.objects.create(
        name="Мозжечковая атаксия",
        slug="hp-ataxia",
        description="Нарушение координации и атаксия",
        parent=sys_neuro,
        semantic_rule=Term.OR_RULE,
        active=True,
    )
    leaf_gait_ataxia = Term.objects.create(
        name="Атаксия походки",
        slug="hp-gait-ataxia",
        description="Мозжечковая атаксия походки и неустойчивость при ходьбе",
        parent=mid_ataxia,
        semantic_rule=Term.OR_RULE,
        active=True,
    )
    leaf_skin = Term.objects.create(
        name="Гиперкератоз ладоней",
        slug="hp-hyperkeratosis",
        description="Дерматологический гиперкератоз",
        parent=sys_skin,
        semantic_rule=Term.OR_RULE,
        active=True,
    )

    state = {
        "title": "Неврологический осмотр",
        "text": "Неврологические нарушения: выраженная мозжечковая атаксия походки и неустойчивость при ходьбе.",
    }
    pol = {
        "mode": "cascade",
        "branch_threshold": 0.40,
        "beam_width": 1,
        "max_depth": 4,
    }
    rep = compiler.run_cascade_classification(state, hpo_root, policy=pol, min_confidence=0.45)
    assert rep["waves"] >= 2
    accepted_ids = {t["term_id"] for t in rep["terms"] if t["accepted"]}
    # Leaf term wins, while ancestor mid_ataxia and sys_neuro are superseded by MPTT specificity normalization
    assert leaf_gait_ataxia.pk in accepted_ids
    assert mid_ataxia.pk not in accepted_ids
    assert sys_neuro.pk not in accepted_ids
    assert leaf_skin.pk not in accepted_ids


@pytest.mark.django_db
def test_hybrid_rerank_with_paired_negation_polarity_and_family_filter():
    pos_root = Term.objects.create(name="HPO", slug="hpo-hyb", semantic_rule=Term.AND_RULE, active=True)
    neg_root = Term.objects.create(name="HPO Excluded", slug="hpo-hyb-excluded", semantic_rule=Term.OR_RULE, active=True)

    hp_arach = Term.objects.create(
        name="Арахнодактилия (HP:0001166)",
        slug="hp-0001166",
        description="Удлинённые тонкие пальцы кистей, арахнодактилия",
        parent=pos_root,
        active=True,
    )
    hp_seiz = Term.objects.create(
        name="Судороги (HP:0001250)",
        slug="hp-0001250",
        description="Эпилептические судороги и приступы",
        parent=pos_root,
        active=True,
    )
    hp_myop = Term.objects.create(
        name="Миопатия (HP:0003198)",
        slug="hp-0003198",
        description="Мышечная слабость и миопатия",
        parent=pos_root,
        active=True,
    )

    excl_arach = Term.objects.create(name="Исключено: Арахнодактилия (HP:0001166)", slug="excl-hp-0001166", parent=neg_root, active=True)
    excl_seiz = Term.objects.create(name="Исключено: Судороги (HP:0001250)", slug="excl-hp-0001250", parent=neg_root, active=True)
    excl_myop = Term.objects.create(name="Исключено: Миопатия (HP:0003198)", slug="excl-hp-0003198", parent=neg_root, active=True)

    state = {
        "title": "Клинический осмотр пробанда",
        "text": (
            "Выявлена выраженная арахнодактилия удлинённые пальцы кистей. "
            "Эпилептические судороги отрицает. "
            "У матери отмечается мышечная миопатия."
        ),
    }
    with override_settings(
        EDW_AI={
            "enabled": True,
            "decision_chain": ["stub"],
            "root_policies": {
                "hpo-hyb": {
                    "mode": "hybrid_rerank",
                    "negation_root": "hpo-hyb-excluded",
                    "polarity_mode": "clinical_assertion",
                }
            },
        }
    ):
        rep = service.analyze_state(state, root_refs=["hpo-hyb"], min_confidence=0.50, record_decision_trace=False)

    accepted_ids = {t["term_id"] for t in rep["terms"] if t["accepted"]}
    # Present -> positive HPO tree
    assert hp_arach.pk in accepted_ids
    assert excl_arach.pk not in accepted_ids
    # Absent -> paired excluded HPO tree (never positive)
    assert excl_seiz.pk in accepted_ids
    assert hp_seiz.pk not in accepted_ids
    # Family history -> recorded in family_terms, NOT polluting proband positive or excluded terms
    assert hp_myop.pk not in accepted_ids
    assert excl_myop.pk not in accepted_ids
    assert any(ft["positive_term_id"] == hp_myop.pk for ft in rep["family_terms"])


@pytest.mark.django_db
def test_pull_worker_roundtrip_double_buffer_hot_swap_and_regression_gate_rollback(tmp_path: Path):
    f1 = tmp_path / "m1.onnx"
    f2 = tmp_path / "m2.onnx"
    f1.write_bytes(b"onnx-v1-weights")
    f2.write_bytes(b"onnx-v2-weights")
    ckpt_dir = tmp_path / "ckpt"
    ckpt_dir.mkdir()
    sha2 = pull_worker.compute_onnx_sha256(str(f2))

    class _FakeOnnxAgent:
        def __init__(self, tag: str):
            self.tag = tag

        def system_one(self, state, questions, max_len=384, head_max_len=192):
            out = {}
            for k, q in questions.items():
                if q["type"] == "noul":
                    out[k] = {"type": "noul", "noul": 0.88}
                elif q["type"] == "choice":
                    first_opt = next(iter(q["criteria"].keys()))
                    out[k] = {"type": "choice", "choice": first_opt, "confidence": 0.91, "probabilities": {first_opt: 0.91}}
            return {"answers": out}

    runner = pull_worker.InProcessOnnxRunner(
        str(ckpt_dir),
        str(f1),
        version_tag="s1-v1",
        agent_builder=lambda ck, ox, th: _FakeOnnxAgent(Path(ox).stem),
    )
    assert runner.active_version_tag == "s1-v1"

    # Bad SHA-256 must fail without corrupting active runner
    with pytest.raises(ValueError):
        runner.hot_swap(version_tag="s1-v2", ckpt_path=str(ckpt_dir), onnx_path=str(f2), expected_sha256="deadbeef")
    assert runner.active_version_tag == "s1-v1"

    swap = runner.hot_swap(version_tag="s1-v2", ckpt_path=str(ckpt_dir), onnx_path=str(f2), expected_sha256=sha2)
    assert swap["swapped"] is True
    assert runner.active_version_tag == "s1-v2"
    assert runner.generation == 2

    # Test RegressionGate & Auto-Rollback in registry
    registry.ensure_baseline_artifact(worker_id="gx102", worker_model="s1-v1", ckpt_path=str(ckpt_dir), onnx_path=str(f1))

    good_reg = registry.register_trained_artifact(
        {
            "version_tag": "s1-v2",
            "ckpt_path": str(ckpt_dir),
            "onnx_path": str(f2),
            "onnx_sha256": sha2,
            "onnx_size_mb": 322.0,
            "auto_promote": True,
            "metrics": {
                "overall": {"choice_accuracy": 0.955, "ece": 0.024, "noul_f1": 0.86},
                "onnx_artifacts": {"max_logit_diff": 0.00002},
                "cpu_benchmark": {"p95_ms": 64.0},
            },
        },
        worker_id="gx102",
    )
    assert good_reg["gate_passed"] is True
    assert good_reg["promoted"] is True
    assert registry.get_desired_artifact().version_tag == "s1-v2"

    # Rejected candidate must NOT displace active champion
    bad_reg = registry.register_trained_artifact(
        {
            "version_tag": "s1-v3-bad",
            "ckpt_path": str(ckpt_dir),
            "onnx_path": str(f2),
            "auto_promote": True,
            "metrics": {
                "overall": {"choice_accuracy": 0.71, "ece": 0.14, "noul_f1": 0.55},
            },
        },
        worker_id="gx102",
    )
    assert bad_reg["gate_passed"] is False
    assert bad_reg["status"] == "rejected"
    assert registry.get_desired_artifact().version_tag == "s1-v2"

    # Worker health failure triggers self-healing Auto-Rollback to s1-v1
    health = registry.record_worker_health(version_tag="s1-v2", ok=False, worker_id="gx102", error="Corrupt ONNX")
    assert health["auto_rolled_back"] is True
    assert registry.get_desired_artifact().version_tag == "s1-v1"
    assert AIModelArtifact.objects.get(version_tag="s1-v2").status == "rolled_back"


@pytest.mark.django_db
def test_rest_api_endpoints_and_edw_autotag_s1_command():
    User = get_user_model()
    admin_user = User.objects.create_superuser("s1admin", "admin@example.org", "pass12345")

    cat_root = Term.objects.create(name="Категории", slug="cmd-cats", semantic_rule=Term.OR_RULE, active=True)
    cat_gen = Term.objects.create(
        name="Генетика",
        slug="cmd-genetics",
        description="Молекулярная генетика и секвенирование экзома",
        parent=cat_root,
        active=True,
    )
    ent = AIEntity.objects.create(
        title="Молекулярная генетика",
        text="Молекулярная генетика и секвенирование экзома пациента.",
        active=True,
    )

    client = Client()
    client.force_login(admin_user)

    with override_settings(
        EDW_AI={
            "enabled": True,
            "job_model": "edw_ai_test.AIJob",
            "trace_model": "edw_ai_test.AIDecisionTrace",
            "artifact_model": "edw_ai_test.AIModelArtifact",
            "decision_chain": ["stub"],
            "tag_roots": ["cmd-cats"],
            "worker_token": "secret-tok-99",
            "min_confidence": 0.45,
        }
    ):
        # 1. Batch classify endpoint (`/edw/api/ai/classify/`)
        c_resp = client.post(
            "/edw/api/ai/classify/",
            data={
                "items": [{"entity_id": ent.pk}, {"id": "raw-1", "text": "Секвенирование экзома и молекулярная генетика"}],
                "custom_questions": {"urgent": {"type": "noul", "instructions": "Срочное секвенирование экзома?"}},
            },
            content_type="application/json",
        )
        assert c_resp.status_code == 200
        cdata = c_resp.json()
        assert cdata["count"] == 2
        assert any(t["term_id"] == cat_gen.pk for t in cdata["results"][0]["missing_terms"])
        assert "urgent" in cdata["results"][1]["custom_answers"]

        # 2. Management command `edw_autotag_s1`
        out = StringIO()
        call_command("edw_autotag_s1", ids=str(ent.pk), record_gold=True, stdout=out)
        assert cat_gen.pk in set(ent.terms.values_list("id", flat=True))

        # 3. Worker bearer auth check + poll & complete job
        unauth = client.get("/edw/api/ai/worker/jobs/next/")
        assert unauth.status_code == 401

        enq = client.post(f"/edw/api/ai/enqueue/{ent.pk}/", data={}, content_type="application/json")
        assert enq.status_code == 201
        job_id = enq.json()["job_id"]

        polled = client.get(
            "/edw/api/ai/worker/jobs/next/",
            HTTP_AUTHORIZATION="Bearer secret-tok-99",
            HTTP_X_WORKER="worker-test-1",
            HTTP_X_WORKER_MODEL="s1-edw-base",
        )
        assert polled.status_code == 200
        p_job = polled.json()["job"]
        assert p_job["id"] == job_id

        done_resp = client.post(
            f"/edw/api/ai/worker/jobs/{job_id}/result/",
            data={"backend": "laya_worker_onnx", "model": "s1-edw-base", "latency_ms": 42.0, "answers": {}},
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer secret-tok-99",
        )
        assert done_resp.status_code == 200
        assert AIJob.objects.get(pk=job_id).state == "done"

        # 4. Models registry & dataset endpoints
        m_resp = client.get("/edw/api/ai/models/")
        assert m_resp.status_code == 200
        assert m_resp.json()["worker"]["online"] is True

        d_resp = client.get("/edw/api/ai/dataset/?only_gold=1")
        assert d_resp.status_code == 200
        assert d_resp.json()["summary"]["gold_traces"] >= 1


@pytest.mark.django_db
def test_full_ancestor_breadcrumbs_attributes_marks_relations_deep_flat_and_exact_match():
    from edw.ai.state import build_entity_s1_state
    from edw_ai_app.models import AdditionalEntityCharacteristicOrMark, EntityRelation

    wrapper = Term.objects.create(name="Тематическая модель", slug="topic-wrapper", semantic_rule=Term.AND_RULE, active=True)

    # 1. Deep 4-level OR tree + nested AND_RULE inside XOR_RULE + full ancestor breadcrumb chain
    infra_root = Term.objects.create(name="Городское хозяйство", slug="urban-root", parent=wrapper, semantic_rule=Term.OR_RULE, active=True)
    l2_roads = Term.objects.create(name="Дорожная сеть", slug="roads-net", parent=infra_root, semantic_rule=Term.OR_RULE, active=True)
    l3_bridges = Term.objects.create(name="Мосты и путепроводы", slug="bridges", parent=l2_roads, semantic_rule=Term.OR_RULE, active=True)
    l4_lighting = Term.objects.create(
        name="Освещение",
        slug="bridge-lighting",
        description="Неисправность фонарей и опор освещения на мосту",
        parent=l3_bridges,
        semantic_rule=Term.OR_RULE,
        active=True,
    )

    xor_parent = Term.objects.create(name="Канал обращения", slug="intake-chan", parent=wrapper, semantic_rule=Term.XOR_RULE, active=True)
    ch_portal = Term.objects.create(name="Портал", slug="chan-portal", parent=xor_parent, active=True)
    ch_phone = Term.objects.create(name="Телефон", slug="chan-phone", parent=xor_parent, active=True)
    nested_and = Term.objects.create(name="Доп. оси канала", slug="chan-extra-and", parent=xor_parent, semantic_rule=Term.AND_RULE, active=True)
    nested_sla = Term.objects.create(
        name="Контроль SLA",
        slug="chan-sla",
        parent=nested_and,
        attributes=Term.attributes.is_mark,
        active=True,
    )

    # 2. Term.attributes:
    #    - Enumerated `is_characteristic` branch (`Материал конструкции` -> `Железобетон`, `Сталь`)
    #    - Valueless scalar `is_characteristic` leaf (`Площадь объекта, м²` under an ordinary container) -> skipped!
    #    - Boolean `is_mark` leaf (`Требует выезда бригады`) -> compiled with mark prompt!
    #    - `is_relation` leaf (`Ответственный подрядчик`) -> excluded from Entity.terms tagging!
    char_enum = Term.objects.create(
        name="Материал конструкции",
        slug="struct-material",
        parent=infra_root,
        semantic_rule=Term.XOR_RULE,
        attributes=Term.attributes.is_characteristic,
        active=True,
    )
    mat_concrete = Term.objects.create(
        name="Железобетон",
        slug="mat-concrete",
        parent=char_enum,
        attributes=Term.attributes.is_characteristic,
        active=True,
    )
    mat_steel = Term.objects.create(
        name="Сталь",
        slug="mat-steel",
        parent=char_enum,
        attributes=Term.attributes.is_characteristic,
        active=True,
    )
    scalar_key = Term.objects.create(
        name="Площадь объекта, м²",
        slug="area-sqm-key",
        parent=infra_root,
        attributes=Term.attributes.is_characteristic,
        active=True,
    )
    mark_urgent = Term.objects.create(
        name="Требует выезда бригады",
        slug="urgent-crew-mark",
        parent=infra_root,
        attributes=Term.attributes.is_mark,
        active=True,
    )
    rel_contractor = Term.objects.create(
        name="Ответственный подрядчик",
        slug="rel-contractor",
        parent=infra_root,
        attributes=Term.attributes.is_relation,
        active=True,
    )

    flat_qs, flat_slots = compiler.compile_questions([infra_root, xor_parent], with_quality=False)

    # Depth-4 leaf MUST be compiled (no depth < 2 truncation) and carry full ancestor breadcrumb (without 'Тематическая модель')
    q_light = flat_qs[f"t{l4_lighting.pk}"]
    assert "Городское хозяйство › Дорожная сеть › Мосты и путепроводы" in q_light.instructions
    assert "Тематическая модель ›" not in q_light.instructions

    # Nested AND_RULE inside XOR_RULE must NOT be collapsed into the XOR choice options; compiled as its own mark question
    xor_q = flat_qs[f"t{xor_parent.pk}"]
    assert set(xor_q.criteria.keys()) == {"chan-portal", "chan-phone"}
    assert f"t{nested_sla.pk}" in flat_qs
    assert "метка (особенность)" in flat_qs[f"t{nested_sla.pk}"].instructions

    # Enumerated characteristic compiled with characteristic prompt, mark compiled with mark prompt,
    # while scalar characteristic key and relation term are excluded from Entity.terms slots!
    assert "значение характеристики «Материал конструкции»" in flat_qs[f"t{char_enum.pk}"].instructions
    assert {mat_concrete.pk, mat_steel.pk} == set(flat_slots[f"t{char_enum.pk}"].term_ids.values())
    assert "метка (особенность)" in flat_qs[f"t{mark_urgent.pk}"].instructions

    all_compiled_tids = {tid for sl in flat_slots.values() for tid in sl.term_ids.values()}
    assert scalar_key.pk not in all_compiled_tids
    assert rel_contractor.pk not in all_compiled_tids

    # 3. Cascade & Hybrid Rerank full ancestor breadcrumbs
    captured_cascade_ins: list[str] = []

    def _spy_cascade_decide(st, qs):
        for q in qs.values():
            captured_cascade_ins.append(q.instructions)
        return compiler.backends.StubBackend().decide(st, qs)

    cas_state = {"title": "Освещение на путепроводе", "text": "Дорожная сеть, мосты и путепроводы: неисправность фонарей и освещения."}
    compiler.run_cascade_classification(
        cas_state,
        infra_root,
        decide_fn=_spy_cascade_decide,
        policy={"mode": "cascade", "branch_threshold": 0.35, "beam_width": 4, "max_depth": 5},
        min_confidence=0.40,
    )
    assert any("Городское хозяйство › Дорожная сеть › Мосты и путепроводы" in ins for ins in captured_cascade_ins)

    captured_hyb_ins: list[str] = []

    def _spy_hyb_decide(st, qs):
        for q in qs.values():
            captured_hyb_ins.append(q.instructions)
        return compiler.backends.StubBackend().decide(st, qs)

    compiler.run_hybrid_rerank_classification(
        cas_state,
        infra_root,
        decide_fn=_spy_hyb_decide,
        policy={"mode": "hybrid_rerank", "hybrid_max_candidates": 10},
        min_confidence=0.40,
    )
    assert any("Городское хозяйство › Дорожная сеть › Мосты и путепроводы" in ins for ins in captured_hyb_ins)

    # 4. State enrichment with AdditionalEntityCharacteristicOrMark & EntityRelation (Zero-PII scrubbed, zero editable target leakage)
    contractor_ent = AIEntity.objects.create(title="ГорМостСтрой железобетон", text="Подрядная организация", active=True)
    bridge_ent = AIEntity.objects.create(
        title="Заявка Иванов Иван Иванович по путепроводу",
        text="Требуется осмотр опоры.",
        active=True,
    )
    # Attach an editable term (`mat_steel`) to verify it is NOT leaked into input state, plus a saved mark & relation
    bridge_ent.terms.add(mat_steel)
    AdditionalEntityCharacteristicOrMark.objects.create(
        entity=bridge_ent,
        term=scalar_key,
        value="450 м², железобетон, контакт +7 (916) 123-45-67",
    )
    EntityRelation.objects.create(
        term=rel_contractor,
        from_entity=bridge_ent,
        to_entity=contractor_ent,
    )

    built_st = build_entity_s1_state(bridge_ent, scrub=True)
    assert "Площадь объекта, м²: 450 м², железобетон" in built_st["text"]
    assert "Ответственный подрядчик → ГорМостСтрой железобетон" in built_st["text"]
    # Contact phone inside AdditionalEntityCharacteristicOrMark value is scrubbed by Zero-PII scrubber!
    assert "123-45-67" not in built_st["text"]
    # Editable working term `Сталь` must NOT leak into state
    assert "Сталь" not in built_st["text"]

    # Live draft marks override DB marks in `analyze_draft_payload` allowing S1 classification directly from attributes!
    with override_settings(EDW_AI={"enabled": True, "decision_chain": ["stub"], "tag_roots": ["urban-root"]}):
        draft_rep = service.analyze_draft_payload({
            "title": "Паспорт сооружения",
            "text": "",
            "marks": [{"term_id": scalar_key.pk, "value": "Неисправность фонарей освещения на мосту, сталь"}],
        })
    draft_accepted = {t["term_id"] for t in draft_rep["terms"] if t["accepted"]}
    assert l4_lighting.pk in draft_accepted
    assert mat_steel.pk in draft_accepted

    # 5. `exact_match` parent is NOT superseded when both parent and child are accepted
    exact_parent = Term.objects.create(
        name="Реестровый объект",
        slug="exact-parent",
        parent=wrapper,
        system_flags=Term.system_flags.exact_match,
        active=True,
    )
    exact_child = Term.objects.create(name="Уточнённый подобъект", slug="exact-child", parent=exact_parent, active=True)
    norm = compiler.normalize_mptt_specificity([
        {"term_id": exact_parent.pk, "slug": exact_parent.slug, "name": exact_parent.name, "confidence": 0.88, "accepted": True, "polarity": "present"},
        {"term_id": exact_child.pk, "slug": exact_child.slug, "name": exact_child.name, "confidence": 0.91, "accepted": True, "polarity": "present"},
    ])
    norm_accepted = {s["term_id"] for s in norm if s["accepted"]}
    assert exact_parent.pk in norm_accepted
    assert exact_child.pk in norm_accepted


@pytest.mark.django_db
def test_wave1_and_wave3_ty_ruff_fixes_and_mptt_batch_preload():
    import importlib
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from rest_framework.exceptions import ValidationError
    from rest_framework.request import Request
    from rest_framework.test import APIRequestFactory
    from edw.ai import compiler, registry
    from edw.rest.analytics import compute_entity_facet_counts
    from edw_ai_app.models import AIEntity, AIModelArtifact, EntityRelation, Term

    # 1. Modernized Django 6.1 module imports succeed without legacy ImportError
    for mod_name in (
        "edw.signals.handlers",
        "edw.admin.mptt.fields",
        "edw.admin.mptt.utils",
    ):
        assert importlib.import_module(mod_name) is not None

    # 2. Invalid `scope` in `compute_entity_facet_counts` raises HTTP 400 ValidationError (not UnboundLocalError)
    req = Request(APIRequestFactory().get("/edw/api/entities/facet-counts/?scope=invalid_scope"))
    with pytest.raises(ValidationError) as exc_info:
        compute_entity_facet_counts(view=None, request=req)
    assert "scope" in exc_info.value.detail

    # 3. `record_worker_health`, `mark_artifact_training`, and `serialize_artifact` contract
    art = AIModelArtifact.objects.create(version_tag="laya-test-v1", status="active", is_desired_active=True)
    health_res = registry.record_worker_health(version_tag="laya-test-v1", ok=True, worker_name="gpu-dsh-01")
    assert health_res["ok"] is True
    assert AIModelArtifact.objects.get(version_tag="laya-test-v1").worker_id == "gpu-dsh-01"
    ser = registry.serialize_artifact(art)
    assert ser is not None and ser["version_tag"] == "laya-test-v1"
    tr_art = registry.mark_artifact_training("laya-test-v2-cand", worker_name="gpu-dsh-01", job_id=77)
    assert tr_art is not None and tr_art.status == "training" and tr_art.job_id_ref == 77

    # 4. Generator `Iterable[int]` passed to `set_forward_relations` is materialized safely
    rel_term = Term.objects.create(name="Связь", slug="gen-rel", attributes=Term.attributes.is_relation, active=True)
    e1 = AIEntity.objects.create(title="A", active=True)
    e2 = AIEntity.objects.create(title="B", active=True)
    e1.set_forward_relations(rel_term.pk, (x for x in [e2.pk]))
    assert EntityRelation.objects.filter(term=rel_term, from_entity=e1, to_entity=e2).count() == 1

    # 5. Batch MPTT `_preload_children_map` compiles a multi-level tree in bounded O(1) SQL queries
    root = Term.objects.create(name="Каталог", slug="batch-cat", semantic_rule=Term.AND_RULE, active=True)
    for i in range(6):
        br = Term.objects.create(name=f"Ветка {i}", slug=f"br-{i}", parent=root, semantic_rule=Term.OR_RULE, active=True)
        for j in range(4):
            Term.objects.create(name=f"Лист {i}-{j}", slug=f"lf-{i}-{j}", parent=br, active=True)

    with CaptureQueriesContext(connection) as ctx:
        qs, slots = compiler.compile_questions([root], with_quality=False)
    assert len(slots) == 24
    assert len(ctx.captured_queries) <= 5


@pytest.mark.django_db
def test_stub_subclause_polarity_generic_medical_stems_and_worker_token_file(tmp_path):
    from django.test import RequestFactory, override_settings
    from edw.ai import backends, pull_worker
    from edw.ai.views import _verify_worker_bearer

    stub = backends.StubBackend()
    mixed_sentence = (
        "Подросток 14 лет, жалобы на мышечную слабость и нарушение походки, "
        "аутосомно-рецессивный тип наследования, тугоухость отрицается, у матери умеренный сколиоз."
    )
    assert stub._polarity_for_target(mixed_sentence, "Мышечная слабость").choice == "present"
    assert stub._polarity_for_target(mixed_sentence, "Нарушение походки").choice == "present"
    assert stub._polarity_for_target(mixed_sentence, "Нейросенсорная тугоухость").choice == "absent"
    assert stub._polarity_for_target(mixed_sentence, "Сколиоз позвоночника").choice == "family_or_history"

    coord_neg = "В неврологическом статусе нет ни эпилептических приступов, ни мозжечковой атаксии."
    assert stub._polarity_for_target(coord_neg, "Эпилептические приступы").choice == "absent"
    assert stub._polarity_for_target(coord_neg, "Мозжечковая атаксия").choice == "absent"

    # Generic rubric words ("Редкие наследственные болезни / заболевания") must not falsely match
    unrelated_stems = stub._words("Редкие наследственные болезни обмена веществ: наследственные патологии")
    assert "наслед" not in unrelated_stems
    assert "болезн" not in unrelated_stems
    assert "обмена" in unrelated_stems

    # Secret file support for air-gapped Docker Compose (`worker_token_file`) in BOTH views and PullWorkerBackend
    import time
    from django.core.cache import cache
    from edw.ai import compiler

    secret_file = tmp_path / "s1_worker_token"
    secret_file.write_text("top-secret-stand-token-99\n", encoding="utf-8")
    rf = RequestFactory()
    cache.set(backends.WORKER_HEARTBEAT_KEY, {"worker": "test-w1", "ts": time.time()}, timeout=60)
    with override_settings(EDW_AI={"enabled": True, "worker_token": "", "worker_token_file": str(secret_file)}):
        ok_req = rf.get("/edw/api/ai/worker/jobs/next/", HTTP_AUTHORIZATION="Bearer top-secret-stand-token-99")
        bad_req = rf.get("/edw/api/ai/worker/jobs/next/", HTTP_AUTHORIZATION="Bearer wrong-token")
        assert _verify_worker_bearer(ok_req) == (True, "")
        assert _verify_worker_bearer(bad_req)[0] is False
        assert backends.PullWorkerBackend().available() is True

    # Sibling-IDF boilerplate stem stripping removes ubiquitous rubric prefixes across >=5 siblings
    disc = compiler.compute_discriminative_slot_stems({
        1: "Редкие наследственные заболевания нервной системы и миопатии",
        2: "Редкие наследственные заболевания костной системы и остеохондродисплазии",
        3: "Редкие наследственные заболевания кожи и генодерматозы",
        4: "Редкие наследственные заболевания сердца и кардиомиопатии",
        5: "Редкие наследственные заболевания почек и нефропатии",
        6: "Редкие наследственные заболевания печени и холестаз",
    })
    assert "наслед" not in disc[1]
    assert "заболе" not in disc[1]
    assert any(w.startswith("миопа") for w in disc[1])


def _skip_dictionary_derived_root(entity, root):
    return "derived_from_dictionary" if getattr(root, "slug", "") == "skip-derived" else None


@pytest.mark.django_db
def test_root_skip_policy_neural_vs_lexical_fields_and_job_retention_purge():
    from datetime import timedelta
    from django.utils import timezone

    derived = Term.objects.create(name="Клинические разделы", slug="skip-derived", semantic_rule=Term.OR_RULE, active=True)
    for idx, nm in enumerate(("Неврология", "Кардиология", "Нефрология")):
        Term.objects.create(name=nm, slug=f"skip-derived-{idx}", parent=derived, active=True)
    kept = Term.objects.create(name="Инфраструктура", slug="keep-infra", semantic_rule=Term.XOR_RULE, active=True)
    Term.objects.create(name="Мосты и путепроводы", slug="keep-bridges", parent=kept, active=True)
    Term.objects.create(name="Дороги и тротуары", slug="keep-roads", parent=kept, active=True)
    ent = AIEntity.objects.create(title="Обращение", text="Мосты и путепроводы: трещины опор.", active=True)
    state = {"title": "Обращение", "text": "Мосты и путепроводы: трещины опор."}

    ai_cfg = {
        "enabled": True,
        "job_model": "edw_ai_test.AIJob",
        "trace_model": "edw_ai_test.AIDecisionTrace",
        "artifact_model": "edw_ai_test.AIModelArtifact",
        "decision_chain": ["stub"],
        "min_confidence": 0.45,
        "root_skip_resolver": "test_edw_ai._skip_dictionary_derived_root",
        "job_retention_hours": 24,
    }
    with override_settings(EDW_AI=ai_cfg):
        rep = service.analyze_state(state, root_refs=["skip-derived", "keep-infra"], entity=ent, record_decision_trace=False)
        assert [s["reason"] for s in rep["skipped_roots"]] == ["derived_from_dictionary"]
        assert rep["terms"], "the kept root must still be evaluated"
        assert all(t["slug"].startswith("keep-") for t in rep["terms"])
        assert all("neural_p" in t and "lexical_prior" in t for t in rep["terms"])

        only_derived = service.analyze_state(state, root_refs=["skip-derived"], entity=ent, record_decision_trace=False)
        assert only_derived["backend"] == "skipped"
        assert only_derived["terms"] == [] and only_derived["questions_asked"] == 0

        # Benchmarks must be able to bypass the policy explicitly
        bench = service.analyze_state(
            state, root_refs=["skip-derived"], entity=ent, record_decision_trace=False, respect_root_skip=False,
        )
        assert bench["skipped_roots"] == [] and bench["backend"] == "stub"

        # Retention: finished + abandoned `sync_decide` rows past TTL are purged, training jobs are kept
        old_done = AIJob.objects.create(kind="sync_decide", state="done", payload={"state": {"text": "scrubbed"}})
        old_taken = AIJob.objects.create(kind="sync_decide", state="taken")
        old_train = AIJob.objects.create(kind="distill_train", state="done")
        fresh_done = AIJob.objects.create(kind="analyze", state="done")
        past = timezone.now() - timedelta(hours=48)
        AIJob.objects.filter(pk__in=[old_done.pk, old_taken.pk, old_train.pk]).update(updated_at=past)
        assert service.purge_expired_jobs() == 2
        remaining = set(AIJob.objects.values_list("pk", flat=True))
        assert {old_train.pk, fresh_done.pk} <= remaining
        assert not ({old_done.pk, old_taken.pk} & remaining)
        assert service.purge_expired_jobs(retention_hours=0) == 0

    # TLS transport configuration reset
    pull_worker.configure_http_transport(insecure_tls=True, host_header="mdm-stand.test:18181")
    assert pull_worker._SSL_CONTEXT is not None
    assert pull_worker._HOST_HEADER == "mdm-stand.test:18181"
    pull_worker.configure_http_transport()
    assert pull_worker._SSL_CONTEXT is None
    assert pull_worker._HOST_HEADER == ""


def test_torch_cuda_runner_safetensors_verification_hot_swap_and_onnx_fallback(tmp_path: Path, monkeypatch):
    import json

    ckpt_v1 = tmp_path / "ckpt_v1"
    ckpt_v2 = tmp_path / "ckpt_v2"
    for ck, payload in ((ckpt_v1, b"safetensors-v1"), (ckpt_v2, b"safetensors-v2")):
        (ck / "onnx").mkdir(parents=True)
        st = ck / "model.safetensors"
        st.write_bytes(payload)
        st_sha = pull_worker.compute_file_sha256(str(st))
        (ck / "onnx" / "manifest.json").write_text(
            json.dumps({"version": "0.4.1", "artifacts": {"safetensors": {"sha256": st_sha}}}),
            encoding="utf-8",
        )

    assert pull_worker.verify_safetensors_sha256(str(ckpt_v1)) == pull_worker.compute_file_sha256(
        str(ckpt_v1 / "model.safetensors")
    )
    with pytest.raises(ValueError):
        pull_worker.verify_safetensors_sha256(str(ckpt_v1), expected_sha256="0" * 64)

    class _FakeTorchAgent:
        def __init__(self, dev_type: str):
            self.device = dev_type
            self.dtype = "bfloat16"

        def system_one(self, state, questions, max_len=None, head_max_len=None):
            out = {}
            for k, q in questions.items():
                if q["type"] == "noul":
                    out[k] = {"type": "noul", "noul": 0.92}
                elif q["type"] == "choice":
                    opt = next(iter(q["criteria"].keys()))
                    out[k] = {"type": "choice", "choice": opt, "confidence": 0.94, "probabilities": {opt: 0.94}}
            return {"answers": out}

    runner = pull_worker.InProcessTorchRunner(
        str(ckpt_v1),
        device="cuda",
        dtype="bf16",
        version_tag="s1-cuda-v1",
        agent_builder=lambda ck, dv, dt: _FakeTorchAgent("cuda"),
    )
    res = runner.infer(
        {"title": "T", "text": "X"},
        {"q": {"type": "choice", "instructions": "Q?", "criteria": {"a": "A", "b": "B"}}},
    )
    assert res["backend"] == "laya_worker_cuda"
    assert res["model"] == "s1-cuda-v1"
    assert res["answers"]["q"]["choice"] == "a"

    # Silent device downgrade from `cuda` to `cpu` when `strict_device=True` raises cleanly
    with pytest.raises(RuntimeError):
        pull_worker.InProcessTorchRunner(
            str(ckpt_v1),
            device="cuda",
            strict_device=True,
            agent_builder=lambda ck, dv, dt: _FakeTorchAgent("cpu"),
        )

    # Double-buffered hot_swap to ckpt_v2
    swap = runner.hot_swap(version_tag="s1-cuda-v2", ckpt_path=str(ckpt_v2))
    assert swap["swapped"] is True and swap["adopted_existing"] is False
    assert runner.active_version_tag == "s1-cuda-v2"
    assert runner.generation == 2

    # `build_inprocess_runner(device="auto")` falls back cleanly to `InProcessOnnxRunner` if CUDA init fails
    onnx_f = ckpt_v1 / "onnx" / "laya_s1_fp32.onnx"
    onnx_f.write_bytes(b"onnx-fallback-weights")
    monkeypatch.setattr(pull_worker, "_torch_cuda_ready", lambda: (True, "NVIDIA GB10"))

    def _boom_torch(*args, **kwargs):
        raise RuntimeError("Simulated CUDA OOM")

    class _StubOnnxRunner:
        def __init__(self, ckpt, onnx_path, **kwargs):
            self.ckpt = ckpt
            self.onnx_path = onnx_path
            self.backend = "laya_worker_onnx"

    monkeypatch.setattr(pull_worker, "InProcessTorchRunner", _boom_torch)
    monkeypatch.setattr(pull_worker, "InProcessOnnxRunner", _StubOnnxRunner)
    fb = pull_worker.build_inprocess_runner(str(ckpt_v1), str(onnx_f), device="auto")
    assert isinstance(fb, _StubOnnxRunner)

    # `LayaTorchBackend` in-process backend contract
    monkeypatch.setattr(backends.LayaTorchBackend, "_agent_factory", lambda ck, device="cuda": _FakeTorchAgent(device))
    with override_settings(EDW_AI={"enabled": True, "laya_ckpt": str(ckpt_v1), "laya_device": "cpu", "laya_model": "s1-local"}):
        tb = backends.build("laya_torch")
        from edw.ai.protocol import Question

        d_res = tb.decide({"title": "T", "text": "X"}, {"q": Question(type="noul", instructions="Ok?")})
        assert d_res.backend == "laya_torch"
        assert d_res.answers["q"].noul == 0.92


@pytest.mark.django_db
def test_gold_answers_merged_on_entity_traces_entity_disjoint_split_and_safetensors_hot_swap(tmp_path: Path):
    from edw.ai import dataset, distill_trainer

    cat_root = Term.objects.create(name="Раздел", slug="ga-sec", semantic_rule=Term.XOR_RULE, active=True)
    cat_neuro = Term.objects.create(name="Неврология", slug="ga-neuro", parent=cat_root, active=True)
    ent = AIEntity.objects.create(title="Осмотр", text="Мышечная слабость, атаксия отрицается.", active=True)

    pol_q = {
        "type": "choice",
        "instructions": "Полярность «Мышечная слабость»?",
        "criteria": {
            "present": "Есть у пациента",
            "absent": "Отрицается",
            "family_or_history": "В семье",
            "not_applicable": "Не применимо",
        },
        "option_order": ["present", "absent", "family_or_history", "not_applicable"],
    }
    ped_q = {
        "type": "noul",
        "instructions": "Применима ли к рассматриваемому объекту метка (особенность) «Кровнородственный брак»?",
    }

    with override_settings(
        EDW_AI={
            "enabled": True,
            "job_model": "edw_ai_test.AIJob",
            "trace_model": "edw_ai_test.AIDecisionTrace",
            "artifact_model": "edw_ai_test.AIModelArtifact",
            "tag_roots": ["ga-sec"],
        }
    ):
        AIDecisionTrace.objects.create(
            entity_id=ent.pk,
            trace_kind="clinical_review",
            term_tree_version="v1",
            anonymized_state={"title": "Осмотр", "text": "Мышечная слабость."},
            questions={"hyb_pol_t1": pol_q},
            gold_terms=[cat_neuro.pk],
            gold_answers={
                "hyb_pol_t1": {
                    "type": "choice",
                    "choice": "present",
                    "confidence": 1.0,
                    "probabilities": {"present": 1.0, "absent": 0.0, "family_or_history": 0.0, "not_applicable": 0.0},
                }
            },
        )
        AIDecisionTrace.objects.create(
            entity_id=ent.pk,
            trace_kind="pedigree_facts",
            term_tree_version="v1",
            anonymized_state={"title": "Родословная", "text": "Кровнородственный брак."},
            questions={"ped_consanguinity": ped_q},
            gold_terms=[cat_neuro.pk],
            gold_answers={"ped_consanguinity": {"type": "noul", "noul": 1.0, "confidence": 1.0}},
        )

        bundle = dataset.export_training_dataset(limit=50, only_gold=True)
        assert len(bundle["records"]) == 2
        by_kind = {r["trace_kind"]: r for r in bundle["records"]}
        assert "hyb_pol_t1" in by_kind["clinical_review"]["question_targets"]
        assert by_kind["clinical_review"]["question_targets"]["hyb_pol_t1"]["options"] == [
            "present",
            "absent",
            "family_or_history",
            "not_applicable",
        ]
        assert "ped_consanguinity" in by_kind["pedigree_facts"]["question_targets"]

    # Globally entity-disjoint stratified split keeps all records of the same entity_id on one side EVEN across multiple tracks
    synth_recs = []
    for eid in range(1, 25):
        synth_recs.append({"track": "clinical_review", "entity_id": eid, "trace_id": eid * 10 + 1})
        if eid % 2 == 0:
            pol_lbl = 1 if eid <= 8 else 0
            synth_recs.append({
                "track": "hpo_span_polarity",
                "entity_id": eid,
                "trace_id": eid * 10 + 2,
                "question_targets": {
                    "hyb_pol_t1": {
                        "options": ["present", "absent", "family_or_history", "not_applicable"],
                        "label": pol_lbl,
                    }
                },
            })
    tr_split, te_split = distill_trainer.stratified_split(synth_recs, test_modulo=5)
    tr_eids = {r["entity_id"] for r in tr_split}
    te_eids = {r["entity_id"] for r in te_split}
    assert te_eids and tr_eids
    assert not (tr_eids & te_eids), "Cross-track entity leakage between train and held-out test split!"
    # Minority `absent` entities (eid in {2, 4, 6, 8}) must have at least 1 representative in held-out test
    assert te_eids & {2, 4, 6, 8}

    # Torch runner initialized with an old ONNX fallback path must hot-swap cleanly to a pure safetensors checkpoint
    ck1 = tmp_path / "base_ck"
    ck2 = tmp_path / "distilled_ck"
    ck1.mkdir()
    ck2.mkdir()
    old_onnx = ck1 / "old.onnx"
    old_onnx.write_bytes(b"old-onnx-bytes")
    (ck1 / "model.safetensors").write_bytes(b"base-st")
    new_st = ck2 / "model.safetensors"
    new_st.write_bytes(b"distilled-st-v2")
    new_st_sha = pull_worker.compute_file_sha256(str(new_st))

    class _StubAgent:
        device = "cuda"
        dtype = "bfloat16"

        def system_one(self, *args, **kwargs):
            return {"answers": {}}

    tr_runner = pull_worker.InProcessTorchRunner(
        str(ck1),
        onnx_path=str(old_onnx),
        device="cuda",
        version_tag="base-v1",
        agent_builder=lambda ck, dv, dt: _StubAgent(),
    )
    # Must verify `new_st_sha` against `ck2/model.safetensors`, NOT against `old_onnx`!
    tr_runner._agent_builder = None
    monkeypatch_build = lambda ck: (_StubAgent(), 12.5)
    tr_runner._build_and_warmup_agent = monkeypatch_build  # type: ignore[method-assign]
    sw = tr_runner.hot_swap(
        version_tag="laya-edw-clinical-s1.1",
        ckpt_path=str(ck2),
        onnx_path="",
        expected_sha256=new_st_sha,
    )
    assert sw["swapped"] is True
    assert tr_runner.active_version_tag == "laya-edw-clinical-s1.1"
    assert tr_runner.onnx_path == ""

    # `benchmark_torch_gpu` must pass public Question payload keys (`type`, `instructions`, `criteria`) without `option_order`
    seen_q_maps: list[dict] = []

    class _BenchStubAgent:
        def system_one(self, state, qmap, **kwargs):
            seen_q_maps.append(qmap)
            return {"answers": {}}

    gb = distill_trainer.benchmark_torch_gpu(
        _BenchStubAgent(),
        [{"anchor": {"title": "T", "text": "X"}, "questions": {"hyb_pol_t1": pol_q}}],
    )
    assert gb["sample_docs"] == 1
    assert seen_q_maps[0]["hyb_pol_t1"]["type"] == "choice"
    assert "option_order" not in seen_q_maps[0]["hyb_pol_t1"]

    # `balance_clinical_polarity_train_items` caps redundant per-entity majority items and oversamples rare negations/family
    raw_clin_items = [
        *[{"clinical_polarity": True, "label": 0, "entity_id": 101, "track": "clin", "weight": 1.9, "id": i} for i in range(12)],
        *[{"clinical_polarity": True, "label": 3, "entity_id": 101, "track": "clin", "weight": 1.9, "id": 100 + i} for i in range(8)],
        {"clinical_polarity": True, "label": 1, "entity_id": 102, "track": "clin", "weight": 2.755, "id": 201},
        {"clinical_polarity": True, "label": 2, "entity_id": 103, "track": "clin", "weight": 2.755, "id": 301},
        {"clinical_polarity": False, "label": 0, "entity_id": 101, "track": "ped", "weight": 1.6, "id": 401},
    ]
    bal_items = distill_trainer.balance_clinical_polarity_train_items(
        raw_clin_items,
        max_majority_per_entity_track=3,
        max_minority_oversample=6,
    )
    clin_only = [x for x in bal_items if x["clinical_polarity"]]
    assert sum(1 for x in clin_only if x["label"] == 0) == 3
    assert sum(1 for x in clin_only if x["label"] == 3) == 3
    assert sum(1 for x in clin_only if x["label"] == 1) >= 1
    assert sum(1 for x in clin_only if x["label"] == 2) >= 1
    assert sum(1 for x in bal_items if not x["clinical_polarity"]) == 1

    # Collapsed minority metrics (e.g. s1.1 un-balanced run) MUST still be strictly rejected by `clinical_mdm` gate
    from edw.ai import registry as _reg

    gate_fn = _reg.get_gate_profile("clinical_mdm").check_fn
    bad_reasons, _ = gate_fn(
        {
            "overall": {"choice_accuracy": 0.758, "ece": 0.030},
            "clinical_polarity": {
                "polarity_accuracy": 0.758,
                "polarity_macro_f1": 0.355,
                "negation_flip_rate": 0.0054,
                "false_positive_present_on_absent": 1.0,
                "per_class": {
                    "present": {"support": 555},
                    "absent": {"support": 3},
                    "family_or_history": {"support": 7},
                    "not_applicable": {"support": 274},
                },
            },
        },
        {"replay_docs": 0, "portal_gold_records": 1639},
        None,
    )
    assert len(bad_reasons) >= 3

    # `prepare_distillation_splits(..., train_only_replay=True)` keeps synthetic replay 100% out of
    # `held_out_test` while preventing any `portal_records` entity leakage into `held_out_test`
    portal_pool = [
        {"track": "clinical_review_gold", "entity_id": 8000 + i, "trace_id": i}
        for i in range(1, 21)
    ]
    synth_replay_pool = [
        {"track": "gx101_normality_cue", "entity_id": 900000 + i, "trace_id": 1000 + i}
        for i in range(1, 31)
    ]
    p_tr, r_tr, ho_te, pure_ho = distill_trainer.prepare_distillation_splits(
        portal_pool,
        synth_replay_pool,
        train_only_replay=True,
        replay_limit=15,
    )
    assert pure_ho is True
    assert len(r_tr) == 15
    assert all(r["track"] == "gx101_normality_cue" for r in r_tr)
    assert ho_te and all(r["track"] == "clinical_review_gold" for r in ho_te)
    assert not ({r["entity_id"] for r in p_tr} & {r["entity_id"] for r in ho_te})

    # `clinical_mdm` gate with `held_out_is_pure_portal_gold=True` accepts balanced 4-class clinician
    # performance (`Macro-F1 >= 0.75`, every class `F1 >= 0.55`, `negation_flip <= 0.025`) while
    # rejecting single-class collapse even if overall Macro-F1 were borderline
    ok_reasons, _ = gate_fn(
        {
            "overall": {"choice_accuracy": 0.872, "ece": 0.031},
            "portal_gold": {"question_items": 600, "agreement": 0.872},
            "clinical_polarity": {
                "polarity_accuracy": 0.872,
                "polarity_macro_f1": 0.805,
                "negation_flip_rate": 0.012,
                "false_positive_present_on_absent": 0.025,
                "per_class": {
                    "present": {"support": 420, "f1": 0.92},
                    "absent": {"support": 38, "f1": 0.83},
                    "family_or_history": {"support": 16, "f1": 0.76},
                    "not_applicable": {"support": 126, "f1": 0.71},
                },
            },
        },
        {"replay_docs": 1200, "portal_gold_records": 3200, "held_out_is_pure_portal_gold": True},
        None,
    )
    assert ok_reasons == []

    collapsed_cls_reasons, _ = gate_fn(
        {
            "overall": {"choice_accuracy": 0.865, "ece": 0.031},
            "clinical_polarity": {
                "polarity_accuracy": 0.865,
                "polarity_macro_f1": 0.760,
                "negation_flip_rate": 0.012,
                "false_positive_present_on_absent": 0.025,
                "per_class": {
                    "present": {"support": 420, "f1": 0.94},
                    "absent": {"support": 38, "f1": 0.88},
                    "family_or_history": {"support": 16, "f1": 0.42},
                    "not_applicable": {"support": 126, "f1": 0.80},
                },
            },
        },
        {"replay_docs": 1200, "portal_gold_records": 3200, "held_out_is_pure_portal_gold": True},
        None,
    )
    collapsed_na_reasons, _ = gate_fn(
        {
            "overall": {"choice_accuracy": 0.865, "ece": 0.031},
            "clinical_polarity": {
                "polarity_accuracy": 0.865,
                "polarity_macro_f1": 0.760,
                "negation_flip_rate": 0.012,
                "false_positive_present_on_absent": 0.025,
                "per_class": {
                    "present": {"support": 420, "f1": 0.94},
                    "absent": {"support": 38, "f1": 0.88},
                    "family_or_history": {"support": 16, "f1": 0.82},
                    "not_applicable": {"support": 126, "f1": 0.21},
                },
            },
        },
        {"replay_docs": 1200, "portal_gold_records": 3200, "held_out_is_pure_portal_gold": True},
        None,
    )
    assert any("not_applicable" in r for r in collapsed_na_reasons)

    # PostgreSQL JSONB key-length sorting (`absent` < `present` < `not_applicable` < `family_or_history`)
    # MUST be restored via `canonicalize_s1_payload` inside `benchmark_torch_gpu` / `build_items` so
    # marker indices never swap `present` (0) and `absent` (1)!
    jsonb_scrambled_q = {
        "type": "choice",
        "instructions": "Полярность?",
        "criteria": {
            "absent": "Отрицается",
            "present": "Присутствует",
            "not_applicable": "Не применимо",
            "family_or_history": "В семье",
        },
        "option_order": ["present", "absent", "family_or_history", "not_applicable"],
    }
    seen_order: list[list[str]] = []

    class _OrderSpyAgent:
        def system_one(self, state, qmap, **kwargs):
            seen_order.append(list(qmap["q1"]["criteria"].keys()))
            assert list(state.keys()) == ["title", "subtitle", "lead", "text"]
            return {"answers": {}}

    distill_trainer.benchmark_torch_gpu(
        _OrderSpyAgent(),
        [{
            "anchor": {"lead": "L", "text": "T", "title": "Ti", "subtitle": "Su"},
            "questions": {"q1": jsonb_scrambled_q},
        }],
    )
    assert seen_order == [["present", "absent", "family_or_history", "not_applicable"]]

    # When `train_only_replay=False` and `portal_records >= 10`, `prepare_distillation_splits`
    # holds out ~10% of portal entities from `portal_train` so `portal_gold` has zero entity leakage
    pub_portal_pool = [
        {"track": "editorial_full", "entity_id": 5000 + i, "trace_id": i}
        for i in range(1, 21)
    ]
    pub_replay_pool = [
        {"track": "editorial_full", "entity_id": 20000 + i}
        for i in range(1, 31)
    ]
    p_tr2, r_tr2, ho_te2, pure_ho2 = distill_trainer.prepare_distillation_splits(
        pub_portal_pool,
        pub_replay_pool,
        train_only_replay=False,
        replay_limit=12,
    )
    assert pure_ho2 is False
    assert len(p_tr2) == 18
    assert len(r_tr2) == 12
    assert all(r["entity_id"] >= 20001 for r in ho_te2)
    held_out_portal_eids = {r["entity_id"] for r in pub_portal_pool} - {r["entity_id"] for r in p_tr2}
    assert len(held_out_portal_eids) == 2

    # `InProcessOnnxRunner(prefer_quant=True)` verifies `fp32_onnx` SHA-256 while executing `quant_onnx_path`
    fp32_a = tmp_path / "v04_fp32.onnx"
    quant_a = tmp_path / "v04_quant.onnx"
    fp32_b = tmp_path / "v05_fp32.onnx"
    quant_b = tmp_path / "v05_quant.onnx"
    fp32_a.write_bytes(b"fp32-v04-weights")
    quant_a.write_bytes(b"int8-v04-weights")
    fp32_b.write_bytes(b"fp32-v05-weights")
    quant_b.write_bytes(b"int8-v05-weights")
    sha_b = pull_worker.compute_onnx_sha256(str(fp32_b))

    loaded_onnx_paths: list[str] = []

    def _quant_spy_builder(c_dir: str, o_path: str, n_thr: int):
        loaded_onnx_paths.append(o_path)
        return type("_DummyWarmAgent", (), {"system_one": lambda self, *a, **k: {"answers": {}}})()

    q_runner = pull_worker.InProcessOnnxRunner(
        str(tmp_path),
        str(fp32_a),
        version_tag="s1-v0.4.1",
        prefer_quant=True,
        quant_onnx_path=str(quant_a),
        agent_builder=_quant_spy_builder,
    )
    assert q_runner.onnx_path == str(quant_a)
    assert q_runner.fp32_onnx_path == str(fp32_a)

    with pytest.raises(ValueError, match="ONNX SHA-256 mismatch"):
        q_runner.hot_swap(
            version_tag="s1-v0.5.0",
            ckpt_path=str(tmp_path),
            onnx_path=str(fp32_b),
            quant_onnx_path=str(quant_b),
            expected_sha256="0" * 64,
        )
    assert q_runner.active_version_tag == "s1-v0.4.1"

    swap_ok = q_runner.hot_swap(
        version_tag="s1-v0.5.0",
        ckpt_path=str(tmp_path),
        onnx_path=str(fp32_b),
        quant_onnx_path=str(quant_b),
        expected_sha256=sha_b,
    )
    assert swap_ok["swapped"] is True
    assert q_runner.active_version_tag == "s1-v0.5.0"
    assert q_runner.onnx_path == str(quant_b)
    assert loaded_onnx_paths == [str(quant_a), str(quant_b)]
