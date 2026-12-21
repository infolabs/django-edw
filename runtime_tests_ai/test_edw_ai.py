"""Runtime test suite for `edw.ai` (Neuro-Symbolic System-One `Laya S1` engine)."""
from __future__ import annotations

from io import StringIO
from pathlib import Path
import pytest

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, override_settings

from edw.ai import compiler, dataset, pull_worker, registry, scrubbers, service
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
