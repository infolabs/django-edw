"""Hybrid RAG retriever (`edw.knowledge.retriever`):
PostgreSQL 16 FTS + word-boundary token/CURIE/acronym + ONNX float16 vectors + Anchored RRF,
integrated with EDW DataMarts, boolean `NOT` (`exclude_terms`), Zero-PII visibility scopes,
and optional clinical polarity filtering.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import html
import math
import re
import threading
import time
from typing import Any

from django.db import connection
from django.db.models import Count, F, FloatField, Max, Q, Subquery
from django.db.models.expressions import RawSQL

from edw import settings as edw_settings
from . import conf
from .embedders import (
    NoopEmbedder,
    _edw_accel,
    batch_cosine_scores,
    get_embedder,
    get_vector_index_generation,
)
from .models import functional_fts_tsvector_sql

_RUST_VEC_CACHE_LOCK = threading.Lock()
_RUST_VEC_INDEX_CACHE: dict[tuple[str, str, int], tuple[tuple[int, int, int], Any]] = {}


def clear_local_vector_index_cache() -> None:
    with _RUST_VEC_CACHE_LOCK:
        _RUST_VEC_INDEX_CACHE.clear()


def _get_or_build_rust_vector_index(
    ChunkModel: Any,
    *,
    dim: int,
    model_name: str = "",
    required_cids: list[int] | None = None,
) -> Any | None:
    """Return a coherent process-local `edw_accel.Float16VectorIndex` without per-query TOAST BYTEA loads."""
    if _edw_accel is None or not hasattr(_edw_accel, "Float16VectorIndex") or dim <= 0:
        return None

    vec_filter: dict[str, Any] = {
        "embedding_f16__isnull": False,
        "embedding_dim": int(dim),
    }
    eff_model = str(model_name or "").strip()
    if eff_model and eff_model != "none":
        vec_filter["embedding_model"] = eff_model

    agg = ChunkModel.objects.filter(**vec_filter).aggregate(_cnt=Count("id"), _max=Max("id"))
    total_cnt = int(agg.get("_cnt") or 0)
    max_id = int(agg.get("_max") or 0)
    gen_tok = get_vector_index_generation()
    slot_key = (str(ChunkModel._meta.db_table), eff_model, int(dim))
    stamp = (gen_tok, total_cnt, max_id)

    with _RUST_VEC_CACHE_LOCK:
        cached = _RUST_VEC_INDEX_CACHE.get(slot_key)
        if cached is not None and cached[0] == stamp:
            idx_obj = cached[1]
            if not required_cids or idx_obj.contains_all(required_cids):
                return idx_obj

    raw_rows = [
        (int(cid), int(eid or 0), bytes(buf))
        for cid, eid, buf in ChunkModel.objects.filter(**vec_filter)
        .order_by("id")
        .values_list("id", "entity_id", "embedding_f16")
        if buf is not None
    ]
    idx_obj = _edw_accel.Float16VectorIndex(int(dim), raw_rows)
    with _RUST_VEC_CACHE_LOCK:
        if len(_RUST_VEC_INDEX_CACHE) >= 6 and slot_key not in _RUST_VEC_INDEX_CACHE:
            _RUST_VEC_INDEX_CACHE.clear()
        _RUST_VEC_INDEX_CACHE[slot_key] = (stamp, idx_obj)
    return idx_obj

# Preserves clinical/catalog CURIE codes (HP:0001250, ORPHA:155, G60.0) and hyphenated terms
_WORD_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё:.\-_]{1,48}")
_WB_LEFT = r"(?<![0-9A-Za-zА-Яа-яЁё])"
_WB_RIGHT = r"(?![0-9A-Za-zА-Яа-яЁё])"

_RU_STOPWORDS = {
    "по", "на", "из", "за", "от", "до", "со", "во", "об", "ко", "не", "ни", "но",
    "да", "то", "та", "те", "ту", "он", "им", "ей", "ею", "уж", "ну", "ли", "же", "бы",
    "для", "или", "как", "что", "это", "при", "над", "под", "без", "про", "все", "всё",
    "они", "она", "оно", "мы", "вы", "его", "ее", "её", "их", "кто", "где", "куда",
    "когда", "какие", "какой", "какая", "каких", "есть", "был", "была", "были", "быть",
    "также", "через", "между", "после", "перед", "около", "более", "менее",
}

DEFAULT_KIND_LABELS_RU = {
    "entity": "Объект хранилища",
    "page": "Раздел / продукт",
    "publication": "Публикация / кейс",
    "person": "Команда и CV",
    "hpo": "Фенотип HPO",
    "disease": "Нозология справочника",
    "doctor": "Профиль врача-генетика",
    "clinical_case": "Клинический осмотр",
    "guideline": "Клиническая справка",
}

DEFAULT_SECTION_META: tuple[tuple[str, str, str], ...] = (
    ("page", "Решения и страницы портала", "fa-cubes"),
    ("person", "Команда, компетенции и свидетельства (CV)", "fa-id-card-o"),
    ("publication", "Публикации и кейсы", "fa-newspaper-o"),
    ("hpo", "Фенотипы HPO", "fa-dna"),
    ("disease", "Заболевания и синдромы", "fa-stethoscope"),
    ("doctor", "Профильные специалисты", "fa-user-md"),
    ("guideline", "Клинические справочники", "fa-book"),
    ("clinical_case", "Фрагменты клинических осмотров", "fa-file-text-o"),
    ("entity", "Объекты хранилища", "fa-database"),
)

DEFAULT_BLOCK_TYPE_LABELS_RU = {
    "header": "Обзор",
    "body": "Описание",
    "rich_text": "Описание",
    "markdown": "Описание",
    "faq": "Вопросы и ответы (FAQ)",
    "metrics_kpi": "Ключевые показатели",
    "comparison_table": "Сравнительная таблица",
    "feature_cards": "Возможности",
    "step_timeline": "Этапы",
    "doc_links": "Документы и ссылки",
    "cv_experience": "Опыт и проекты",
    "cv_credentials": "Свидетельства и патенты",
    "cv_education": "Образование и публикации",
    "video": "Видеодемонстрация",
    "callout": "Примечание",
    "official_comment": "Комментарий",
    "expert_quote": "Цитата эксперта",
    "complaints": "Жалобы",
    "anamnesis": "Анамнез заболевания и жизни",
    "family_history": "Семейный анамнез и родословная",
    "status": "Объективный и неврологический статус",
    "diagnostics": "Инструментальные и молекулярно-генетические данные",
    "attachment_doc": "Вложенный документ осмотра",
}


@dataclass(frozen=True)
class QueryTerm:
    raw: str
    low: str
    stem: str
    case_sensitive: bool
    regex: re.Pattern[str]
    html_regex: re.Pattern[str]


def _build_query_term(raw_tok: str) -> QueryTerm | None:
    cleaned = raw_tok.strip(":.-_")
    if len(cleaned) < 2:
        return None
    low = cleaned.lower()
    has_alpha = any(ch.isalpha() for ch in cleaned)
    is_upper_acronym = has_alpha and len(cleaned) <= 5 and cleaned == cleaned.upper() and ":" not in cleaned

    if low in _RU_STOPWORDS:
        if not is_upper_acronym:
            return None
        pat = re.compile(_WB_LEFT + re.escape(cleaned) + _WB_RIGHT)
        esc_pat = re.compile(_WB_LEFT + re.escape(html.escape(cleaned)) + _WB_RIGHT)
        return QueryTerm(
            raw=cleaned,
            low=low,
            stem=cleaned,
            case_sensitive=True,
            regex=pat,
            html_regex=esc_pat,
        )

    if len(low) >= 5 and re.match(r"^[а-яё]+$", low):
        stem = low[: max(4, len(low) - 2)]
        pat = re.compile(_WB_LEFT + re.escape(stem) + r"[А-Яа-яЁё]{0,6}" + _WB_RIGHT, re.I)
        esc_pat = re.compile(_WB_LEFT + re.escape(html.escape(stem)) + r"[А-Яа-яЁё]{0,6}" + _WB_RIGHT, re.I)
        return QueryTerm(
            raw=cleaned,
            low=low,
            stem=stem,
            case_sensitive=False,
            regex=pat,
            html_regex=esc_pat,
        )

    pat = re.compile(_WB_LEFT + re.escape(low) + _WB_RIGHT, re.I)
    esc_pat = re.compile(_WB_LEFT + re.escape(html.escape(low)) + _WB_RIGHT, re.I)
    return QueryTerm(
        raw=cleaned,
        low=low,
        stem=low,
        case_sensitive=False,
        regex=pat,
        html_regex=esc_pat,
    )


def _parse_query_terms(query: str) -> list[QueryTerm]:
    out: list[QueryTerm] = []
    seen_keys: set[tuple[str, bool]] = set()
    for raw in _WORD_RE.findall(query or ""):
        qt = _build_query_term(raw)
        if qt is None:
            continue
        key = (qt.raw if qt.case_sensitive else qt.low, qt.case_sensitive)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(qt)
        if len(out) >= 12:
            break
    return out


def _expand_term_ids(term_ids: list[int], *, respect_exact_match: bool = False) -> list[int]:
    clean = [int(t) for t in term_ids if int(t) > 0]
    if not clean:
        return []
    try:
        from edw.models.term import TermModel

        if respect_exact_match:
            exact_flag = getattr(TermModel.system_flags, "exact_match", None)
            out: set[int] = set()
            for row in TermModel.objects.filter(pk__in=clean, active=True):
                if exact_flag is not None and bool(getattr(row.system_flags, "exact_match", False)):
                    out.add(int(row.pk))
                else:
                    sub_ids = TermModel.objects.filter(
                        tree_id=row.tree_id,
                        lft__gte=row.lft,
                        rght__lte=row.rght,
                        active=True,
                    ).values_list("id", flat=True)
                    out.update(int(x) for x in sub_ids)
            return sorted(out) or clean

        expanded = list(TermModel.decompress(clean, fix_it=False).keys())
        return [int(x) for x in expanded] or clean
    except Exception:
        return clean


def _resolve_term_refs(raw_refs: list[int | str] | None) -> tuple[list[int], list[int]]:
    """Resolve mixed integer IDs, slugs, paths, or negative/`!slug` tokens into `(pos_ids, neg_ids)`."""
    if not raw_refs:
        return [], []
    pos_ids: list[int] = []
    neg_ids: list[int] = []
    slug_or_paths: list[tuple[bool, str]] = []

    for item in raw_refs:
        if item is None:
            continue
        if isinstance(item, int):
            if item > 0:
                pos_ids.append(item)
            elif item < 0:
                neg_ids.append(-item)
            continue
        s = str(item).strip()
        if not s:
            continue
        is_neg = False
        if s.startswith(("!", "-")):
            is_neg = True
            s = s[1:].strip()
        if not s:
            continue
        if s.isdigit():
            val = int(s)
            if val > 0:
                (neg_ids if is_neg else pos_ids).append(val)
        else:
            slug_or_paths.append((is_neg, s))

    if slug_or_paths:
        try:
            from edw.models.term import TermModel

            for is_neg, token in slug_or_paths:
                qs = TermModel.objects.filter(active=True).filter(Q(path=token) | Q(slug=token)).order_by("level", "id")
                tid = qs.values_list("id", flat=True).first()
                if tid:
                    (neg_ids if is_neg else pos_ids).append(int(tid))
        except Exception:
            pass

    return pos_ids, neg_ids


def _apply_visibility_filter(
    base_qs: Any,
    *,
    cfg: dict[str, Any],
    request: Any = None,
    user: Any = None,
    include_drafts: bool = False,
) -> Any:
    hook = conf.resolve_callable(cfg.get("visibility_filter"))
    if hook is not None:
        filtered = hook(base_qs, request=request, user=user, include_drafts=include_drafts)
        return filtered

    # Default domain-agnostic visibility: active Entity rows filtered through EDW_REST['entity_queryset_filter']
    try:
        from edw.models.entity import EntityModel

        ent_qs = EntityModel.materialized.objects.filter(active=True)
        ent_qs = edw_settings.filter_rest_queryset("entity_queryset_filter", ent_qs, request=request)
        return base_qs.filter(Q(entity_id__isnull=True) | Q(entity_id__in=Subquery(ent_qs.values("pk"))))
    except Exception:
        return base_qs


def _apply_datamart_and_term_algebra(
    base_qs: Any,
    *,
    data_mart: str | int | None = None,
    term_ids: list[int | str] | None = None,
    exclude_term_ids: list[int | str] | None = None,
    request: Any = None,
) -> Any:
    pos_from_terms, neg_from_terms = _resolve_term_refs(list(term_ids or []))
    pos_from_excl, neg_from_excl = _resolve_term_refs(list(exclude_term_ids or []))
    pos_ids = list(dict.fromkeys(pos_from_terms))
    neg_ids = list(dict.fromkeys([*neg_from_terms, *pos_from_excl, *neg_from_excl]))

    if data_mart is not None and str(data_mart).strip() != "":
        try:
            from edw.models.data_mart import DataMartModel
            from edw.models.entity import EntityModel

            dm_qs = DataMartModel.materialized.objects.filter(active=True)
            dm_qs = edw_settings.filter_rest_queryset("data_mart_queryset_filter", dm_qs, request=request)
            dm_ref = str(data_mart).strip()
            if dm_ref.isdigit():
                dm_obj = dm_qs.filter(pk=int(dm_ref)).first()
            else:
                dm_obj = dm_qs.filter(Q(slug=dm_ref) | Q(path=dm_ref)).first()
            if dm_obj is None:
                return base_qs.none()

            dm_pos = list(dm_obj.terms.filter(active=True).values_list("id", flat=True))
            dm_neg = (
                list(dm_obj.exclude_terms.filter(active=True).values_list("id", flat=True))
                if hasattr(dm_obj, "exclude_terms")
                else []
            )
            eff_pos = list(dict.fromkeys([*dm_pos, *pos_ids]))
            eff_neg = list(dict.fromkeys([*dm_neg, *neg_ids]))

            ent_qs = EntityModel.materialized.objects.filter(active=True)
            ent_qs = edw_settings.filter_rest_queryset("entity_queryset_filter", ent_qs, request=request)
            if hasattr(ent_qs, "semantic_filter") and (eff_pos or eff_neg):
                try:
                    ent_qs = ent_qs.semantic_filter(eff_pos, exclude_terms=eff_neg, fix_it=False)
                except TypeError:
                    if eff_pos:
                        ent_qs = ent_qs.semantic_filter(eff_pos, fix_it=False)
                    if eff_neg:
                        exp_neg = _expand_term_ids(eff_neg, respect_exact_match=True)
                        ent_qs = ent_qs.exclude(terms__id__in=exp_neg)
            return base_qs.filter(entity_id__in=Subquery(ent_qs.values("pk")))
        except Exception:
            return base_qs.none()

    if pos_ids or neg_ids:
        try:
            from edw.models.entity import EntityModel

            ent_qs = EntityModel.materialized.objects.filter(active=True)
            if hasattr(ent_qs, "semantic_filter"):
                try:
                    ent_qs = ent_qs.semantic_filter(pos_ids, exclude_terms=neg_ids, fix_it=False)
                    non_ent_q = Q(entity_id__isnull=True)
                    if pos_ids:
                        exp_pos = set(_expand_term_ids(pos_ids))
                        # Non-entity chunks carry `term_ids` JSON list; filter Entity rows via exact semantic_filter
                        non_ent_ids = [
                            int(cid)
                            for cid, tids in base_qs.filter(entity_id__isnull=True).values_list("id", "term_ids")
                            if set(int(x) for x in (tids or [])) & exp_pos
                        ]
                        non_ent_q = Q(pk__in=non_ent_ids) if non_ent_ids else Q(pk__in=[])
                    if neg_ids:
                        exp_neg = set(_expand_term_ids(neg_ids, respect_exact_match=True))
                        bad_non_ent = [
                            int(cid)
                            for cid, tids in base_qs.filter(entity_id__isnull=True).values_list("id", "term_ids")
                            if set(int(x) for x in (tids or [])) & exp_neg
                        ]
                        if bad_non_ent:
                            non_ent_q &= ~Q(pk__in=bad_non_ent)
                    return base_qs.filter(Q(entity_id__in=Subquery(ent_qs.values("pk"))) | non_ent_q)
                except TypeError:
                    pass
        except Exception:
            pass

        if pos_ids:
            exp_terms = _expand_term_ids(pos_ids)
            if exp_terms:
                base_qs = base_qs.filter(entity__terms__id__in=exp_terms).distinct()
        if neg_ids:
            exp_neg = _expand_term_ids(neg_ids, respect_exact_match=True)
            if exp_neg:
                base_qs = base_qs.exclude(entity__terms__id__in=exp_neg)

    return base_qs


def _build_snippet(content: str, qterms: list[QueryTerm], max_len: int = 240) -> tuple[str, str]:
    text = " ".join((content or "").split())
    if not text:
        return "", ""

    best_pos = 0
    for qt in qterms:
        m = qt.regex.search(text)
        if m is not None:
            best_pos = m.start()
            break

    if len(text) <= max_len:
        window = text
    else:
        start = max(0, best_pos - max_len // 3)
        if start > 0:
            sp = text.find(" ", start)
            if 0 < sp < start + 24:
                start = sp + 1
        end = min(len(text), start + max_len)
        if end < len(text):
            sp_end = text.rfind(" ", start, end)
            if sp_end > start + max_len // 2:
                end = sp_end
        prefix = "… " if start > 0 else ""
        suffix = " …" if end < len(text) else ""
        window = f"{prefix}{text[start:end].strip()}{suffix}"

    escaped = html.escape(window)
    if qterms:
        marks: list[str] = []

        def _stash(m: re.Match[str]) -> str:
            idx = len(marks)
            marks.append(m.group(0))
            return f"\x00M{idx}\x01"

        for qt in sorted(qterms, key=lambda x: len(x.stem), reverse=True)[:8]:
            escaped = qt.html_regex.sub(_stash, escaped)

        for idx, val in enumerate(marks):
            escaped = escaped.replace(f"\x00M{idx}\x01", f"<mark>{val}</mark>")

    return window, escaped


def _section_label_from_hit(hit: dict[str, Any]) -> str:
    title = (hit.get("title") or "").strip()
    hpath = (hit.get("heading_path") or "").strip()
    if hpath and title and hpath.startswith(title + " → "):
        sub = hpath[len(title) + 3 :].strip()
        if sub:
            return sub
    if hpath and hpath != title:
        return hpath
    btype = str(hit.get("block_type") or "header")
    return DEFAULT_BLOCK_TYPE_LABELS_RU.get(btype, "Фрагмент документа")


def _doc_group_key(hit: dict[str, Any]) -> str:
    eid = hit.get("entity_id")
    if eid is not None:
        return f"e:{int(eid)}"
    skey = str(hit.get("source_key") or "").strip()
    if skey:
        return f"s:{skey}"
    return f"c:{int(hit['chunk_id'])}"


def _resolve_section_meta(cfg: dict[str, Any], active_kinds: set[str]) -> list[tuple[str, str, str]]:
    custom = cfg.get("section_meta")
    base = list(custom) if isinstance(custom, (list, tuple)) and custom else list(DEFAULT_SECTION_META)
    known = {k for k, _, _ in base}
    kind_labels = {**DEFAULT_KIND_LABELS_RU, **(cfg.get("kind_labels") or {})}
    for k in sorted(active_kinds):
        if k not in known:
            base.append((k, str(kind_labels.get(k, k)), "fa-file-text-o"))
    return base


def _group_chunks_into_documents(
    chunk_hits: list[dict[str, Any]],
    *,
    cfg: dict[str, Any],
    max_docs: int,
    max_subhits_per_doc: int = 2,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    docs_by_key: dict[str, dict[str, Any]] = {}
    doc_order: list[str] = []

    for hit in chunk_hits:
        gkey = _doc_group_key(hit)
        sec_lbl = _section_label_from_hit(hit)
        raw_url = str(hit.get("url") or "")
        base_url = raw_url.split("#", 1)[0] or raw_url

        if gkey not in docs_by_key:
            if len(doc_order) >= max_docs:
                continue
            doc_order.append(gkey)
            primary_sub = (
                sec_lbl
                if (hit.get("heading_path") and hit.get("heading_path") != hit.get("title"))
                else ""
            )
            docs_by_key[gkey] = {
                "entity_id": hit.get("entity_id"),
                "source_key": hit.get("source_key", ""),
                "visibility_scope": hit.get("visibility_scope", "public"),
                "entity_kind": hit["entity_kind"],
                "entity_kind_label": hit["entity_kind_label"],
                "title": hit["title"],
                "primary_section": primary_sub,
                "heading_path": hit["heading_path"],
                "url": raw_url,
                "base_url": base_url,
                "published_year": hit.get("published_year"),
                "snippet": hit["snippet"],
                "snippet_html": hit["snippet_html"],
                "key_facts": list(hit.get("key_facts") or [])[:4],
                "term_ids": list(hit.get("term_ids") or []),
                "metadata": dict(hit.get("metadata") or {}),
                "polarity": (hit.get("metadata") or {}).get("polarity"),
                "score": hit["score"],
                "lexical_rank": hit.get("lexical_rank"),
                "semantic_score": hit.get("semantic_score"),
                "matched_sections": [],
                "matched_chunks_count": 1,
            }
        else:
            doc = docs_by_key[gkey]
            doc["matched_chunks_count"] += 1
            existing_facts = set(doc["key_facts"])
            for kf in (hit.get("key_facts") or []):
                if kf not in existing_facts and len(doc["key_facts"]) < 4:
                    doc["key_facts"].append(kf)
                    existing_facts.add(kf)

            if len(doc["matched_sections"]) >= max_subhits_per_doc:
                continue
            norm_primary = re.sub(r"\W+", "", (doc["snippet"] or "").lower())[:120]
            norm_cand = re.sub(r"\W+", "", (hit["snippet"] or "").lower())[:120]
            if norm_cand and norm_cand == norm_primary:
                continue
            doc["matched_sections"].append(
                {
                    "chunk_id": hit["chunk_id"],
                    "block_id": hit.get("block_id"),
                    "block_type": hit.get("block_type"),
                    "section_title": sec_lbl,
                    "url": raw_url,
                    "snippet": hit["snippet"],
                    "snippet_html": hit["snippet_html"],
                    "polarity": (hit.get("metadata") or {}).get("polarity"),
                }
            )

    documents = [docs_by_key[k] for k in doc_order]
    sec_meta = _resolve_section_meta(cfg, {d["entity_kind"] for d in documents})
    sections: list[dict[str, Any]] = []
    for kind_key, sec_title, sec_icon in sec_meta:
        kind_docs = [d for d in documents if d["entity_kind"] == kind_key]
        if kind_docs:
            sections.append(
                {
                    "kind": kind_key,
                    "title": sec_title,
                    "icon": sec_icon,
                    "count": len(kind_docs),
                    "documents": kind_docs,
                }
            )
    return documents, sections


def _build_answer_capsule(documents: list[dict[str, Any]], qterms: list[QueryTerm]) -> dict[str, Any] | None:
    if not documents:
        return None
    scored_facts: list[tuple[int, dict[str, Any]]] = []
    seen_norm: set[str] = set()

    for idx, doc in enumerate(documents[:5], start=1):
        for fact in (doc.get("key_facts") or []):
            f_str = str(fact or "").strip()
            if not f_str:
                continue
            norm = re.sub(r"\W+", " ", f_str.lower()).strip()
            if not norm or norm in seen_norm:
                continue
            seen_norm.add(norm)
            overlap = sum(1 for qt in qterms if qt.regex.search(f_str) is not None)
            priority = overlap * 10 + max(0, 6 - idx)
            scored_facts.append(
                (
                    priority,
                    {
                        "fact": f_str,
                        "source_index": idx,
                        "title": doc["title"],
                        "url": doc["url"],
                    },
                )
            )

    scored_facts.sort(key=lambda pair: -pair[0])
    selected = [item for _, item in scored_facts[:4]]
    top_doc = documents[0]
    lead_summary = top_doc["snippet"]
    if not selected and not lead_summary:
        return None

    return {
        "lead": lead_summary,
        "lead_source": {
            "source_index": 1,
            "title": top_doc["title"],
            "heading_path": top_doc["heading_path"],
            "url": top_doc["url"],
        },
        "facts": selected,
    }


def _build_pagination(total_items: int, page: int, per_page: int) -> dict[str, Any]:
    per_page = max(1, int(per_page or 10))
    total_pages = max(1, math.ceil(total_items / per_page)) if total_items > 0 else 1
    cur = max(1, min(int(page or 1), total_pages))
    start_idx = (cur - 1) * per_page + 1 if total_items > 0 else 0
    end_idx = min(cur * per_page, total_items) if total_items > 0 else 0

    page_numbers: list[int | None] = []
    if total_pages <= 7:
        page_numbers = list(range(1, total_pages + 1))
    else:
        for p in range(1, total_pages + 1):
            if p == 1 or p == total_pages or abs(p - cur) <= 1:
                page_numbers.append(p)
            elif page_numbers and page_numbers[-1] is not None:
                page_numbers.append(None)

    return {
        "page": cur,
        "per_page": per_page,
        "total_items": total_items,
        "total_pages": total_pages,
        "has_prev": cur > 1,
        "has_next": cur < total_pages,
        "prev_page": cur - 1 if cur > 1 else None,
        "next_page": cur + 1 if cur < total_pages else None,
        "start_index": start_idx,
        "end_index": end_idx,
        "page_numbers": page_numbers,
    }


def search_knowledge(
    query: str,
    *,
    mode: str = "auto",
    data_mart: str | int | None = None,
    entity_kinds: Sequence[str] | None = None,
    visibility_scopes: Sequence[str] | None = None,
    term_ids: Sequence[int | str] | None = None,
    exclude_term_ids: Sequence[int | str] | None = None,
    year: int | None = None,
    exclude_negated: bool = False,
    top_k: int = 10,
    page: int = 1,
    include_drafts: bool = False,
    max_per_entity: int | None = None,
    request: Any = None,
    user: Any = None,
) -> dict[str, Any]:
    """Execute hybrid (`FTS + ONNX Dense + Anchored RRF`) or lexical search with DataMart/NOT & polarity guards."""
    t0 = time.perf_counter()
    cfg = conf.knowledge_settings()
    ChunkModel = conf.get_chunk_model(cfg=cfg)
    q_clean = " ".join((query or "").strip().split())[:400]
    per_page = max(1, min(int(top_k or cfg.get("per_page") or 10), 30))

    if ChunkModel is None or not cfg.get("enabled"):
        return {
            "ok": False,
            "error": "Контур базы знаний (edw.knowledge) отключён.",
            "mode_used": "off",
            "query": q_clean,
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": _build_pagination(0, 1, per_page),
        }

    if not q_clean:
        return {
            "ok": True,
            "mode_used": str(cfg.get("mode") or "auto"),
            "query": "",
            "total_candidates": 0,
            "elapsed_ms": 0.0,
            "answer_capsule": None,
            "facets": {"by_kind": {}, "total_all_kinds": 0},
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": _build_pagination(0, 1, per_page),
        }

    req_mode = (mode or str(cfg.get("mode") or "auto")).strip().lower()
    if cfg.get("mode") == "lexical":
        req_mode = "lexical"

    eff_user = user if user is not None else getattr(request, "user", None)
    base_qs = _apply_visibility_filter(
        ChunkModel.objects.all(),
        cfg=cfg,
        request=request,
        user=eff_user,
        include_drafts=include_drafts,
    )

    model_fields = {f.name for f in ChunkModel._meta.get_fields() if hasattr(f, "attname")}
    if visibility_scopes and "visibility_scope" in model_fields:
        clean_scopes = [str(s).strip() for s in visibility_scopes if str(s).strip()]
        if clean_scopes:
            base_qs = base_qs.filter(visibility_scope__in=clean_scopes)

    if exclude_negated and "metadata" in model_fields:
        base_qs = base_qs.exclude(metadata__polarity__in=["absent", "excluded", "negated"])

    clean_kinds: set[str] = set()
    if entity_kinds:
        clean_kinds = {str(k).strip().lower() for k in entity_kinds if str(k).strip()}
    if year:
        base_qs = base_qs.filter(published_year=int(year))
    if data_mart is not None or term_ids or exclude_term_ids:
        base_qs = _apply_datamart_and_term_algebra(
            base_qs,
            data_mart=data_mart,
            term_ids=term_ids,
            exclude_term_ids=exclude_term_ids,
            request=request,
        )

    qterms = _parse_query_terms(q_clean)
    cand_limit = max(per_page * 16, 160)

    # --- 1. Lexical Pass (PostgreSQL 16 FTS + strict word-boundary token/CURIE/acronym) ---
    lexical_scores: dict[int, float] = {}
    fts_and_ids: set[int] = set()
    lexical_term_hits: dict[int, int] = {}

    if connection.vendor == "postgresql":
        fts_query_text = " ".join(qt.raw for qt in qterms) or q_clean
        if "search_vector" in model_fields:
            from django.contrib.postgres.search import SearchQuery, SearchRank

            sq_ru = SearchQuery(fts_query_text, search_type="websearch", config="russian")
            sq_simple = SearchQuery(fts_query_text, search_type="websearch", config="simple")
            fts_qs = (
                base_qs.filter(Q(search_vector=sq_ru) | Q(search_vector=sq_simple))
                .annotate(
                    fts_rank=SearchRank(F("search_vector"), sq_ru)
                    + SearchRank(F("search_vector"), sq_simple) * 0.55
                )
                .order_by("-fts_rank", "chunk_index", "id")
                .values_list("id", "fts_rank")[:cand_limit]
            )
        else:
            q_folded_yo = fts_query_text.translate(str.maketrans({"Ё": "е", "ё": "е"}))
            quoted_tbl = connection.ops.quote_name(ChunkModel._meta.db_table)
            tsv_sql = functional_fts_tsvector_sql(quoted_tbl)
            where_sql = (
                f"({tsv_sql} @@ websearch_to_tsquery('russian'::regconfig, %s) "
                f"OR {tsv_sql} @@ websearch_to_tsquery('simple'::regconfig, %s))"
            )
            rank_sql = (
                f"(ts_rank({tsv_sql}, websearch_to_tsquery('russian'::regconfig, %s)) + "
                f"0.55 * ts_rank({tsv_sql}, websearch_to_tsquery('simple'::regconfig, %s)))"
            )
            fts_qs = (
                base_qs.extra(where=[where_sql], params=[q_folded_yo, fts_query_text])
                .annotate(
                    fts_rank=RawSQL(
                        rank_sql,
                        [q_folded_yo, fts_query_text],
                        output_field=FloatField(),
                    )
                )
                .order_by("-fts_rank", "chunk_index", "id")
                .values_list("id", "fts_rank")[:cand_limit]
            )
        for cid, r_val in fts_qs:
            cid_int = int(cid)
            lexical_scores[cid_int] = float(r_val or 0.0)
            fts_and_ids.add(cid_int)

    if qterms:
        tok_q = Q()
        for qt in qterms[:8]:
            if qt.case_sensitive:
                tok_q |= (
                    Q(title__contains=qt.raw)
                    | Q(heading_path__contains=qt.raw)
                    | Q(content__contains=qt.raw)
                )
            else:
                probe = qt.stem
                tok_q |= (
                    Q(title__icontains=probe)
                    | Q(heading_path__icontains=probe)
                    | Q(content__icontains=probe)
                )
        for row in base_qs.filter(tok_q).values("id", "title", "heading_path", "content")[: cand_limit * 2]:
            cid = int(row["id"])
            t_txt = row["title"] or ""
            h_txt = row["heading_path"] or ""
            c_txt = row["content"] or ""
            bonus = 0.0
            matched_terms = 0
            for qt in qterms:
                if qt.regex.search(t_txt):
                    bonus += 0.50
                    matched_terms += 1
                elif qt.regex.search(h_txt):
                    bonus += 0.32
                    matched_terms += 1
                elif qt.regex.search(c_txt):
                    bonus += 0.16
                    matched_terms += 1
            if matched_terms > 0:
                lexical_term_hits[cid] = matched_terms
                coverage_ratio = matched_terms / max(1, len(qterms))
                lexical_scores[cid] = lexical_scores.get(cid, 0.0) + bonus * (0.7 + 0.6 * coverage_ratio)

    min_anchor_terms = min(2, max(1, len(qterms)))
    anchored_lexical_ids = {
        cid
        for cid in lexical_scores
        if cid in fts_and_ids or lexical_term_hits.get(cid, 0) >= min_anchor_terms
    }

    lexical_ranked_ids = [
        cid for cid, _ in sorted(lexical_scores.items(), key=lambda kv: -kv[1])[:cand_limit]
    ]
    lexical_rank_pos = {cid: pos for pos, cid in enumerate(lexical_ranked_ids, start=1)}

    # --- 2. Dense Vector Pass (HttpEmbedder / OnnxEmbedder / PullWorkerEmbedder) ---
    vector_scores: dict[int, float] = {}
    vector_rank_pos: dict[int, int] = {}
    mode_used = "lexical"

    if req_mode in ("auto", "hybrid"):
        embedder = get_embedder(cfg)
        if not isinstance(embedder, NoopEmbedder):
            q_vecs = embedder.embed_f16([q_clean], is_query=True)
            if q_vecs and len(q_vecs) == 1:
                q_f16 = q_vecs[0]
                vec_filter: dict[str, Any] = {
                    "embedding_f16__isnull": False,
                    "embedding_dim": embedder.dim,
                }
                if embedder.model_name and embedder.model_name != "none":
                    vec_filter["embedding_model"] = embedder.model_name

                use_rust_vec = bool(
                    cfg.get("use_rust_accel", True)
                    and _edw_accel is not None
                    and hasattr(_edw_accel, "Float16VectorIndex")
                )
                base_min_sim = float(cfg.get("min_vector_similarity") or 0.38)
                vec_only_min = float(cfg.get("vector_only_min_similarity") or 0.56)
                vec_max_drop = float(cfg.get("vector_only_max_drop") or 0.08)
                has_lexical = bool(lexical_rank_pos)

                if use_rust_vec:
                    allowed_cids = [
                        int(cid)
                        for cid in base_qs.filter(**vec_filter).values_list("id", flat=True)[:100000]
                    ]
                    if allowed_cids:
                        rust_idx = _get_or_build_rust_vector_index(
                            ChunkModel,
                            dim=int(embedder.dim),
                            model_name=embedder.model_name or "",
                            required_cids=allowed_cids,
                        )
                        if rust_idx is not None:
                            mode_used = "hybrid"
                            top_hits = rust_idx.search_top_k(
                                bytes(q_f16),
                                allowed_cids,
                                [int(x) for x in anchored_lexical_ids],
                                has_lexical,
                                base_min_sim,
                                vec_only_min,
                                vec_max_drop,
                                int(cand_limit),
                            )
                            for pos, (cid, sim) in enumerate(top_hits, start=1):
                                cid_int = int(cid)
                                vector_scores[cid_int] = float(sim)
                                vector_rank_pos[cid_int] = pos
                else:
                    vec_rows = list(base_qs.filter(**vec_filter).values_list("id", "embedding_f16")[:20000])
                    if vec_rows:
                        mode_used = "hybrid"
                        cids = [int(r[0]) for r in vec_rows]
                        bufs = [bytes(r[1]) for r in vec_rows]
                        sims = batch_cosine_scores(
                            q_f16,
                            bufs,
                            embedder.dim,
                            use_rust_accel=False,
                        )
                        max_sim = max(sims) if sims else 0.0

                        paired: list[tuple[int, float]] = []
                        for cid, sim in zip(cids, sims):
                            if cid in anchored_lexical_ids:
                                if sim >= base_min_sim:
                                    paired.append((cid, sim))
                            else:
                                eff_floor = (
                                    max(vec_only_min, max_sim - vec_max_drop)
                                    if has_lexical
                                    else max(base_min_sim, max_sim - vec_max_drop)
                                )
                                if sim >= eff_floor:
                                    paired.append((cid, sim))

                        paired.sort(key=lambda kv: -kv[1])
                        for pos, (cid, sim) in enumerate(paired[:cand_limit], start=1):
                            vector_scores[cid] = float(sim)
                            vector_rank_pos[cid] = pos

    # --- 3. Reciprocal Rank Fusion (RRF), Optional Domain Reranker & Pagination ---
    all_candidate_ids = set(lexical_rank_pos) | set(vector_rank_pos)
    if not all_candidate_ids:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "mode_used": mode_used,
            "query": q_clean,
            "total_candidates": 0,
            "elapsed_ms": elapsed_ms,
            "answer_capsule": None,
            "facets": {"by_kind": {}, "total_all_kinds": 0},
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": _build_pagination(0, 1, per_page),
        }

    rrf_k = float(cfg.get("rrf_k") or 60.0)
    w_lex = float(cfg.get("lexical_weight") or 1.0)
    w_vec = float(cfg.get("vector_weight") or 1.15)
    chunk_objs = {int(c.pk): c for c in ChunkModel.objects.filter(pk__in=all_candidate_ids)}

    fused: list[tuple[float, int]] = []
    q_low = q_clean.lower()
    for cid in all_candidate_ids:
        c_obj = chunk_objs.get(cid)
        if c_obj is None:
            continue
        score = 0.0
        r_lex = lexical_rank_pos.get(cid)
        r_vec = vector_rank_pos.get(cid)
        if r_lex is not None:
            if cid in anchored_lexical_ids:
                lex_cov_factor = 1.0
            else:
                lex_cov_factor = max(0.25, lexical_term_hits.get(cid, 1) / max(1, len(qterms)))
            score += (w_lex * lex_cov_factor) / (rrf_k + r_lex)
        if r_vec is not None:
            score += w_vec / (rrf_k + r_vec)
            score += vector_scores[cid] * 0.008
        if cid in anchored_lexical_ids and r_vec is not None:
            score += 0.007
        if q_low in (c_obj.title or "").lower():
            score += 0.009
        elif qterms and sum(1 for qt in qterms if qt.regex.search(c_obj.title or "")) >= max(1, len(qterms) - 1):
            score += 0.006
        elif c_obj.block_type in ("header", "faq", "metrics_kpi", "cv_credentials"):
            score += 0.0018

        c_meta = getattr(c_obj, "metadata", None) or {}
        if exclude_negated and c_meta.get("polarity") in ("absent", "excluded", "negated"):
            continue
        fused.append((score, cid))

    fused.sort(key=lambda pair: -pair[0])

    reranker = conf.resolve_callable(cfg.get("reranker"))
    if reranker is not None and fused:
        fused = reranker(q_clean, fused, chunk_objs, request=request) or fused

    rel_cutoff_ratio = float(cfg.get("relative_score_cutoff") or 0.55)
    if fused and rel_cutoff_ratio > 0:
        min_rrf_score = fused[0][0] * rel_cutoff_ratio
        fused = [(sc, cid) for sc, cid in fused if sc >= min_rrf_score]

    cap_per_entity = int(max_per_entity if max_per_entity is not None else max(3, int(cfg.get("max_chunks_per_entity") or 2)))
    cap_per_entity = max(1, cap_per_entity)

    kind_labels = {**DEFAULT_KIND_LABELS_RU, **(cfg.get("kind_labels") or {})}
    max_relevant_docs = 200
    per_doc_used: dict[str, int] = {}
    distinct_doc_keys: set[str] = set()
    all_relevant_hits: list[dict[str, Any]] = []

    for rrf_score, cid in fused:
        c_obj = chunk_objs[cid]
        s_key = str(getattr(c_obj, "source_key", "") or "")
        vis_scope = str(getattr(c_obj, "visibility_scope", "public") or "public")
        c_meta = dict(getattr(c_obj, "metadata", None) or {})
        doc_key = f"e:{int(c_obj.entity_id)}" if c_obj.entity_id is not None else (f"s:{s_key}" if s_key else f"c:{cid}")
        if doc_key not in distinct_doc_keys and len(distinct_doc_keys) >= max_relevant_docs:
            continue
        if per_doc_used.get(doc_key, 0) >= cap_per_entity:
            continue
        distinct_doc_keys.add(doc_key)
        per_doc_used[doc_key] = per_doc_used.get(doc_key, 0) + 1
        plain_snip, html_snip = _build_snippet(c_obj.content, qterms)
        all_relevant_hits.append(
            {
                "chunk_id": cid,
                "entity_id": int(c_obj.entity_id) if c_obj.entity_id is not None else None,
                "source_key": s_key,
                "visibility_scope": vis_scope,
                "entity_kind": c_obj.entity_kind,
                "entity_kind_label": str(kind_labels.get(c_obj.entity_kind, c_obj.entity_kind)),
                "block_id": c_obj.block_id,
                "block_type": c_obj.block_type,
                "title": c_obj.title,
                "heading_path": c_obj.heading_path,
                "url": c_obj.url,
                "published_year": c_obj.published_year,
                "snippet": plain_snip,
                "snippet_html": html_snip,
                "key_facts": list(c_obj.key_facts or [])[:5],
                "term_ids": list(c_obj.term_ids or [])[:20],
                "metadata": c_meta,
                "score": round(rrf_score, 5),
                "lexical_rank": lexical_rank_pos.get(cid),
                "semantic_score": round(vector_scores[cid], 4) if cid in vector_scores else None,
            }
        )

    unfiltered_documents, _ = _group_chunks_into_documents(
        all_relevant_hits,
        cfg=cfg,
        max_docs=max_relevant_docs,
        max_subhits_per_doc=2,
    )

    by_kind_counts: dict[str, int] = {}
    for doc in unfiltered_documents:
        k = doc["entity_kind"]
        by_kind_counts[k] = by_kind_counts.get(k, 0) + 1
    total_all_kinds = len(unfiltered_documents)

    all_documents = (
        [d for d in unfiltered_documents if d["entity_kind"] in clean_kinds]
        if clean_kinds
        else unfiltered_documents
    )

    total_docs = len(all_documents)
    pagination = _build_pagination(total_docs, page=page, per_page=per_page)
    cur_page = pagination["page"]
    offset = (cur_page - 1) * per_page
    page_documents = all_documents[offset : offset + per_page]

    sec_meta = _resolve_section_meta(cfg, {d["entity_kind"] for d in page_documents})
    sections: list[dict[str, Any]] = []
    for kind_key, sec_title, sec_icon in sec_meta:
        kind_docs = [d for d in page_documents if d["entity_kind"] == kind_key]
        if kind_docs:
            sections.append(
                {
                    "kind": kind_key,
                    "title": sec_title,
                    "icon": sec_icon,
                    "count": len(kind_docs),
                    "total_in_kind": by_kind_counts.get(kind_key, len(kind_docs)),
                    "documents": kind_docs,
                }
            )

    page_doc_keys = {
        (f"e:{d['entity_id']}" if d.get("entity_id") is not None else f"s:{d.get('source_key')}")
        for d in page_documents
    }
    flat_results = [
        h
        for h in all_relevant_hits
        if (f"e:{h['entity_id']}" if h.get("entity_id") is not None else f"s:{h.get('source_key')}") in page_doc_keys
    ]
    capsule = _build_answer_capsule(all_documents[:5], qterms) if cur_page == 1 else None
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "ok": True,
        "mode_used": mode_used,
        "query": q_clean,
        "total_candidates": total_docs,
        "elapsed_ms": elapsed_ms,
        "answer_capsule": capsule,
        "facets": {"by_kind": by_kind_counts, "total_all_kinds": total_all_kinds},
        "results": flat_results,
        "documents": page_documents,
        "sections": sections,
        "pagination": pagination,
    }


def find_semantic_crosslink_candidates(
    *,
    entity_id: int | None = None,
    min_similarity: float = 0.72,
    limit: int = 12,
    request: Any = None,
) -> list[dict[str, Any]]:
    """Find semantically close live entity pairs via dense float16 vectors."""
    cfg = conf.knowledge_settings()
    ChunkModel = conf.get_chunk_model(cfg=cfg)
    if ChunkModel is None or not cfg.get("enabled"):
        return []

    base_qs = _apply_visibility_filter(ChunkModel.objects.all(), cfg=cfg, request=request, include_drafts=False)
    qs = base_qs.filter(
        entity_id__isnull=False,
        block_type="header",
        embedding_f16__isnull=False,
        embedding_dim__gt=0,
    ).order_by("entity_id", "chunk_index", "id")

    use_rust_vec = bool(
        cfg.get("use_rust_accel", True)
        and _edw_accel is not None
        and hasattr(_edw_accel, "Float16VectorIndex")
    )
    if use_rust_vec:
        header_meta = list(qs.values_list("id", "embedding_dim", "embedding_model")[:10000])
        if len(header_meta) < 2:
            return []
        dim = int(header_meta[0][1])
        primary_model = str(header_meta[0][2] or "")
        ordered_cids = [
            int(cid)
            for cid, c_dim, c_mod in header_meta
            if int(c_dim) == dim and (not primary_model or str(c_mod or "") == primary_model)
        ]
        if len(ordered_cids) < 2:
            return []
        rust_idx = _get_or_build_rust_vector_index(
            ChunkModel,
            dim=dim,
            model_name=primary_model,
            required_cids=ordered_cids,
        )
        if rust_idx is not None:
            raw_pairs = rust_idx.top_crosslink_pairs(
                ordered_cids,
                int(entity_id) if entity_id else None,
                float(min_similarity),
                int(limit),
            )
            if not raw_pairs:
                return []
            needed_cids = {int(src_cid) for _, src_cid, _, _, _ in raw_pairs} | {
                int(dst_cid) for _, _, _, dst_cid, _ in raw_pairs
            }
            meta_by_cid = {
                int(r["id"]): r
                for r in ChunkModel.objects.filter(pk__in=needed_cids).values(
                    "id", "entity_id", "entity_kind", "title", "url"
                )
            }
            out_rust: list[dict[str, Any]] = []
            for sim, src_cid, _src_eid, dst_cid, _dst_eid in raw_pairs:
                a = meta_by_cid.get(int(src_cid))
                b = meta_by_cid.get(int(dst_cid))
                if a is None or b is None:
                    continue
                out_rust.append(
                    {
                        "similarity": round(float(sim), 4),
                        "source_entity_id": int(a["entity_id"]),
                        "source_kind": a["entity_kind"],
                        "source_title": a["title"],
                        "source_url": a["url"],
                        "target_entity_id": int(b["entity_id"]),
                        "target_kind": b["entity_kind"],
                        "target_title": b["title"],
                        "target_url": b["url"],
                    }
                )
            return out_rust

    rows = list(qs.values("entity_id", "entity_kind", "title", "url", "embedding_f16", "embedding_dim")[:500])
    if len(rows) < 2:
        return []

    dim = int(rows[0]["embedding_dim"])
    expected_bytes = dim * 2
    dedup: list[dict[str, Any]] = []
    seen_eids: set[int] = set()
    for r in rows:
        eid = int(r["entity_id"])
        raw = bytes(r["embedding_f16"])
        if eid in seen_eids or len(raw) != expected_bytes:
            continue
        seen_eids.add(eid)
        dedup.append({**r, "raw": raw})

    if len(dedup) < 2:
        return []

    raw_rows = [d["raw"] for d in dedup]
    pairs: list[tuple[float, int, int]] = []
    n = len(dedup)
    for i in range(n):
        if entity_id and int(dedup[i]["entity_id"]) != int(entity_id):
            continue
        sims = batch_cosine_scores(raw_rows[i], raw_rows, dim, use_rust_accel=False)
        j_start = 0 if entity_id else i + 1
        for j in range(j_start, n):
            if i == j:
                continue
            sim = float(sims[j])
            if sim >= min_similarity:
                pairs.append((sim, i, j))

    pairs.sort(key=lambda t: -t[0])
    out: list[dict[str, Any]] = []
    for sim, i, j in pairs[:limit]:
        a, b = dedup[i], dedup[j]
        out.append(
            {
                "similarity": round(sim, 4),
                "source_entity_id": int(a["entity_id"]),
                "source_kind": a["entity_kind"],
                "source_title": a["title"],
                "source_url": a["url"],
                "target_entity_id": int(b["entity_id"]),
                "target_kind": b["entity_kind"],
                "target_title": b["title"],
                "target_url": b["url"],
            }
        )
    return out
