"""Neuro-Symbolic EDW Ontology Compiler v2 (`flat`, `cascade`, and `hybrid_rerank`).

Supports three ontology compilation & evaluation strategies over `edw.Term` MPTT trees:
1. `flat` — 1-pass compilation for compact taxonomy branches (`<= 64` nodes):
   `XOR_RULE -> choice`, `OR_RULE -> noul` (or `choice_multi`), plus open-world routing;
2. `cascade` — top-down MPTT beam traversal (`O(depth * beam_width)`) for large deep
   trees (`10^2..10^4` nodes, e.g. 23 HPO organ systems -> leaf phenotypes or B2B catalogs);
3. `hybrid_rerank` — fast lexical/FTS candidate recall (`recall_provider` or built-in
   `default_term_lexical_recall`) followed by System-One semantic verification &
   4-class clinical assertion polarity (`present -> hpo/*`, `absent -> hpo-excluded/*`,
   `family_or_history`, `not_applicable`).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any, Callable

from . import backends, conf
from .protocol import DecisionResult, Question
from .state import resolve_entity_tag_root_refs

QUALITY_KEY = "quality"
QUALITY_LEVELS = [
    "Нет проверяемых фактов, общие слова",
    "Есть отдельные факты без точных показателей",
    "Есть конкретные проверяемые факты, показатели и детали",
]

_GENERIC_STOP_STEMS = frozenset({
    "систем", "проект", "информ", "платфо", "управл", "работ",
    "област", "портал", "раздел", "ключев", "структ", "элемен",
    "описан", "пользо", "объект", "данны", "характ", "призна",
})
_SHORT_DOMAIN_TOKENS = frozenset({
    "тз", "иб", "ии", "qa", "ui", "ux", "ci", "cd", "pm", "b2g",
    "c++", "оск", "сми", "бд", "rag", "llm", "mcp", "etl", "sql", "api", "css",
    "афк", "сбо", "рас", "адк", "цнс", "мрт", "ээг", "экг", "узи", "днк", "рнк", "ннст", "дст",
})
_ONTOLOGY_CODE_RE = re.compile(r"\b(?:HP:\d{7}|ORPHA:\d+|[A-Z]\d{2}(?:\.\d{1,2})?)\b", re.I)


def domain_stems(text: str) -> set[str]:
    out: set[str] = set()
    for code in _ONTOLOGY_CODE_RE.findall(text or ""):
        out.add(code.lower())
    for w in re.findall(r"[a-zа-яё0-9+/.-]{2,}", (text or "").lower()):
        clean = w.strip(".-+/")
        if clean in _SHORT_DOMAIN_TOKENS:
            out.add(clean)
        elif len(clean) >= 4 and clean[:6] not in _GENERIC_STOP_STEMS:
            out.add(clean[:6])
    return out


def compact_criterion(term: Any, max_len: int = 84) -> str:
    desc = (getattr(term, "description", "") or "").strip()
    if not desc:
        return str(term.name)
    short = desc.split(".")[0].strip()
    if len(short) > max_len:
        short = short[: max_len - 3].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{term.name}: {short}" if short else str(term.name)


def describe_term(term: Any, *, breadcrumb: str = "") -> str:
    desc = (getattr(term, "description", "") or "").strip()
    base = f"{term.name}. {desc}" if desc else str(term.name)
    if breadcrumb:
        return f"{base} [{breadcrumb}]"
    return base


@dataclass
class TermSlot:
    key: str
    kind: str  # "choice" | "choice_multi" | "noul" | "polarity_choice"
    term_ids: dict[str, int]
    names: dict[int, str]
    slugs: dict[int, str] | None = None
    descriptions: dict[int, str] | None = None
    allow_empty: bool = False
    negated_term_ids: dict[str, int] | None = None
    root_slug: str = ""


def _term_model():
    from edw.models.term import TermModel

    return TermModel


def _children(term: Any, *, include_restricted: bool = False) -> list[Any]:
    TermModel = _term_model()
    qs = TermModel.objects.filter(parent_id=term.pk, active=True)
    if not include_restricted:
        qs = qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
    return list(qs.order_by("lft"))


def tree_version(root_ids: list[int]) -> str:
    TermModel = _term_model()
    rows = TermModel.objects.filter(active=True).order_by("id").values_list("id", "parent_id", "semantic_rule")
    digest = hashlib.sha1(repr((sorted(root_ids), list(rows))).encode()).hexdigest()
    return digest[:16]


def resolve_term_ref(ref: str | int) -> Any | None:
    TermModel = _term_model()
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        return TermModel.objects.filter(pk=int(ref), active=True).first()
    clean = str(ref or "").strip().strip("/")
    if not clean:
        return None
    return (
        TermModel.objects.filter(path=clean, active=True).first()
        or TermModel.objects.filter(slug=clean, active=True).first()
    )


def resolve_roots(
    root_refs: list[str] | None = None,
    *,
    entity: Any = None,
    include_all_editable_if_unset: bool = False,
) -> list[Any]:
    TermModel = _term_model()
    refs = resolve_entity_tag_root_refs(entity=entity, explicit_roots=root_refs)
    if refs:
        roots = []
        seen: set[int] = set()
        for ref in refs:
            t = resolve_term_ref(ref)
            if t is not None and t.pk not in seen:
                seen.add(t.pk)
                roots.append(t)
        return roots
    if include_all_editable_if_unset:
        return list(
            TermModel.objects.filter(parent_id__isnull=True, active=True)
            .exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
            .order_by("lft")
        )
    return []


def get_root_policy(root: Any, *, mode_override: str | None = None) -> dict[str, Any]:
    """Merge `EDW_AI['root_policies'][root.path | root.slug]` with global defaults."""
    policies = conf.ai("root_policies") or {}
    raw_pol = {}
    if isinstance(policies, dict) and root is not None:
        r_path = str(getattr(root, "path", "") or "").strip("/")
        r_slug = str(getattr(root, "slug", "") or "")
        raw_pol = dict(policies.get(r_path) or policies.get(r_slug) or {})

    default_mode = str(mode_override or raw_pol.get("mode") or conf.ai("default_compile_mode") or "flat").strip().lower()
    if default_mode == "auto" and root is not None:
        span_est = max(0, (int(getattr(root, "rght", 2)) - int(getattr(root, "lft", 1)) - 1) // 2)
        default_mode = "cascade" if span_est > 64 else "flat"

    return {
        "mode": default_mode if default_mode in ("flat", "cascade", "hybrid_rerank") else "flat",
        "open_world": bool(raw_pol.get("open_world", False)),
        "multi_choice_or": bool(raw_pol.get("multi_choice_or", False)),
        "allow_empty": bool(raw_pol.get("allow_empty", False)),
        "include_restricted": bool(raw_pol.get("include_restricted", False)),
        "negation_root": raw_pol.get("negation_root"),
        "negation_pair_resolver": raw_pol.get("negation_pair_resolver"),
        "polarity_mode": str(raw_pol.get("polarity_mode") or "positive_only"),
        "branch_threshold": float(raw_pol.get("branch_threshold") or conf.ai("cascade_branch_threshold") or 0.42),
        "beam_width": int(raw_pol.get("beam_width") or conf.ai("cascade_beam_width") or 4),
        "max_depth": int(raw_pol.get("max_depth") or conf.ai("cascade_max_depth") or 5),
        "hybrid_max_candidates": int(raw_pol.get("hybrid_max_candidates") or conf.ai("hybrid_max_candidates") or 28),
        "recall_provider": raw_pol.get("recall_provider") or conf.ai("recall_provider"),
        "prompt_subject": str(raw_pol.get("prompt_subject") or "объект"),
    }


def _resolve_paired_negation_terms(
    pos_terms: list[Any],
    negation_root_ref: str | None,
    *,
    pair_resolver_ref: Any = None,
) -> dict[int, Any]:
    """Map positive `Term.pk -> paired negated Term` under `negation_root` in 1 batch SQL query."""
    if not pos_terms or not negation_root_ref:
        return {}
    custom_resolver = conf.resolve_callable(pair_resolver_ref)
    if custom_resolver is not None:
        resolved = custom_resolver(pos_terms, negation_root_ref)
        if isinstance(resolved, dict):
            return resolved

    neg_root = resolve_term_ref(negation_root_ref)
    if neg_root is None:
        return {}
    TermModel = _term_model()
    neg_candidates = list(
        TermModel.objects.filter(
            tree_id=neg_root.tree_id,
            lft__gt=neg_root.lft,
            rght__lt=neg_root.rght,
            active=True,
        )
    )
    by_slug: dict[str, Any] = {}
    by_code: dict[str, Any] = {}
    for nt in neg_candidates:
        ns = (nt.slug or "").lower()
        if ns:
            by_slug[ns] = nt
        for code in _ONTOLOGY_CODE_RE.findall(f"{nt.name or ''} {nt.slug or ''}"):
            by_code[code.upper()] = nt

    paired: dict[int, Any] = {}
    for pt in pos_terms:
        ps = (pt.slug or "").lower()
        match = None
        for cand_slug in (f"excl-{ps}", f"not-{ps}", f"{ps}-excl", f"{ps}-excluded", ps):
            if cand_slug and cand_slug in by_slug:
                match = by_slug[cand_slug]
                break
        if match is None:
            for code in _ONTOLOGY_CODE_RE.findall(f"{pt.name or ''} {pt.slug or ''}"):
                if code.upper() in by_code:
                    match = by_code[code.upper()]
                    break
        if match is not None:
            paired[int(pt.pk)] = match
    return paired


def compile_open_world_noul(
    roots: list[Any],
    *,
    allow_catchall: bool = False,
    max_questions: int = 32,
    include_restricted: bool = False,
) -> tuple[dict[str, Question], dict[str, TermSlot]]:
    """Compile taxonomy leaves under `roots` into open-world `noul` questions (0..K matches allowed)."""
    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}
    catchall = ("прочее", "другое", "общие", "other", "general", "misc")

    def _walk(folder: Any, depth: int) -> None:
        if len(questions) >= max_questions:
            return
        kids = _children(folder, include_restricted=include_restricted)
        for ch in kids:
            if len(questions) >= max_questions:
                break
            sub = _children(ch, include_restricted=include_restricted) if depth < 2 else []
            if sub:
                _walk(ch, depth + 1)
                continue
            nm_low = (ch.name or "").strip().lower()
            sl_low = (ch.slug or "").strip().lower()
            if not allow_catchall and any(nm_low.startswith(p) or sl_low == p for p in catchall):
                continue
            qkey = f"ow_t{ch.pk}"
            questions[qkey] = Question(
                type="noul",
                instructions=f"Относится ли рассматриваемый объект или описание к категории «{describe_term(ch)}» (раздел «{folder.name}»)?",
            )
            slots[qkey] = TermSlot(
                key=qkey,
                kind="noul",
                term_ids={"yes": ch.pk},
                names={ch.pk: ch.name},
                slugs={ch.pk: ch.slug},
                descriptions={ch.pk: describe_term(ch)},
                root_slug=str(getattr(folder, "slug", "") or ""),
            )

    for rt in roots or []:
        _walk(rt, 0)
    return questions, slots


def compile_polarity_questions(
    candidates: list[Any],
    *,
    negation_map: dict[int, Any] | None = None,
    breadcrumbs: dict[int, str] | None = None,
    root_slug: str = "",
    key_prefix: str = "pol",
) -> tuple[dict[str, Question], dict[str, TermSlot]]:
    """Compile 4-class clinical/MDM assertion polarity questions for candidate terms."""
    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}
    neg_map = negation_map or {}
    bcrumbs = breadcrumbs or {}

    for term in candidates:
        tid = int(term.pk)
        qkey = f"{key_prefix}_t{tid}"
        desc = describe_term(term, breadcrumb=bcrumbs.get(tid, ""))
        neg_term = neg_map.get(tid)
        names_map = {tid: term.name}
        slugs_map = {tid: term.slug}
        neg_ids_map: dict[str, int] | None = None
        if neg_term is not None:
            nid = int(neg_term.pk)
            neg_ids_map = {"absent": nid}
            names_map[nid] = neg_term.name
            slugs_map[nid] = neg_term.slug

        questions[qkey] = Question(
            type="choice",
            instructions=f"Каков статус признака «{desc}» в представленном описании?",
            criteria={
                "present": f"Признак подтверждён (присутствует) у рассматриваемого объекта/пациента: {term.name}",
                "absent": f"Признак явно отрицается или исключён («нет», «отрицает», «не выявлено», «исключён»): {term.name}",
                "family_or_history": "Признак упоминается только у родственников (семейный анамнез), а не у самого пробанда/объекта",
                "not_applicable": "Признак не упоминается в тексте или совпадение случайно",
            },
        )
        slots[qkey] = TermSlot(
            key=qkey,
            kind="polarity_choice",
            term_ids={"present": tid},
            names=names_map,
            slugs=slugs_map,
            descriptions={tid: desc},
            negated_term_ids=neg_ids_map,
            root_slug=root_slug,
        )
    return questions, slots


def compile_questions(
    roots: list[Any],
    with_quality: bool = True,
    budget: int | None = None,
    *,
    open_world: bool = False,
    folder_compiler_hook: Callable[..., bool] | None = None,
    context: dict[str, Any] | None = None,
) -> tuple[dict[str, Question], dict[str, TermSlot]]:
    """Compile `flat` EDW taxonomy branches into System-One `Question` and `TermSlot` maps."""
    TermModel = _term_model()
    budget = int(budget or conf.ai("max_questions") or 256)
    hook = folder_compiler_hook or conf.resolve_callable(conf.ai("folder_compiler_hook"))

    if open_world:
        qs, sl = compile_open_world_noul(roots, allow_catchall=True, max_questions=budget)
        if with_quality and len(qs) < budget:
            qs[QUALITY_KEY] = Question("score", "Насколько описание содержит конкретные проверяемые факты?", QUALITY_LEVELS)
        return qs, sl

    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}

    def _leaf_children(folder: Any, depth_left: int = 2, include_restricted: bool = False) -> list[Any]:
        leaves = []
        for ch in _children(folder, include_restricted=include_restricted):
            sub = _children(ch, include_restricted=include_restricted) if depth_left > 0 else []
            if sub:
                leaves.extend(_leaf_children(ch, depth_left - 1, include_restricted=include_restricted))
            else:
                leaves.append(ch)
        return leaves

    def add_folder(term: Any, depth: int, root_pol: dict[str, Any], root_slug: str) -> None:
        if len(questions) >= budget:
            return
        if hook is not None:
            handled = hook(
                term=term,
                depth=depth,
                questions=questions,
                slots=slots,
                budget=budget,
                context=context or {},
            )
            if handled:
                return

        inc_rest = bool(root_pol.get("include_restricted", False))
        children = _children(term, include_restricted=inc_rest)
        if not children:
            return

        if term.semantic_rule == TermModel.XOR_RULE:
            leaves = _leaf_children(term, 2, include_restricted=inc_rest) or children
            if len(leaves) >= 2:
                key = f"t{term.pk}"
                criteria = {c.slug or f"t{c.pk}": describe_term(c) for c in leaves}
                questions[key] = Question("choice", f"Выбери наиболее подходящий вариант для раздела «{term.name}»", criteria)
                slots[key] = TermSlot(
                    key=key,
                    kind="choice",
                    term_ids={(c.slug or f"t{c.pk}"): c.pk for c in leaves},
                    names={c.pk: c.name for c in leaves},
                    slugs={c.pk: c.slug for c in leaves},
                    descriptions={c.pk: describe_term(c) for c in leaves},
                    root_slug=root_slug,
                )
                return

        if root_pol.get("multi_choice_or") and term.semantic_rule == TermModel.OR_RULE:
            leaves = _leaf_children(term, 2, include_restricted=inc_rest) or children
            if len(leaves) >= 3:
                key = f"tm{term.pk}"
                criteria = {c.slug or f"t{c.pk}": compact_criterion(c) for c in leaves}
                questions[key] = Question(
                    "choice",
                    f"Какие категории раздела «{term.name}» лучше всего соответствуют рассматриваемому описанию?",
                    criteria,
                )
                slots[key] = TermSlot(
                    key=key,
                    kind="choice_multi",
                    term_ids={(c.slug or f"t{c.pk}"): c.pk for c in leaves},
                    names={c.pk: c.name for c in leaves},
                    slugs={c.pk: c.slug for c in leaves},
                    descriptions={c.pk: describe_term(c) for c in leaves},
                    allow_empty=bool(root_pol.get("allow_empty", False)),
                    root_slug=root_slug,
                )
                return

        if root_pol.get("polarity_mode") == "clinical_assertion":
            leaves = _leaf_children(term, 2, include_restricted=inc_rest) or children
            neg_map = _resolve_paired_negation_terms(
                leaves,
                root_pol.get("negation_root"),
                pair_resolver_ref=root_pol.get("negation_pair_resolver"),
            )
            p_qs, p_sl = compile_polarity_questions(
                leaves[: max(1, budget - len(questions))],
                negation_map=neg_map,
                breadcrumbs={c.pk: term.name for c in leaves},
                root_slug=root_slug,
            )
            questions.update(p_qs)
            slots.update(p_sl)
            return

        for child in children:
            if len(questions) >= budget:
                break
            grand = _children(child, include_restricted=inc_rest) if depth < 2 else []
            if grand:
                add_folder(child, depth + 1, root_pol, root_slug)
                continue
            key = f"t{child.pk}"
            questions[key] = Question(
                "noul",
                f"Относится ли объект к категории «{describe_term(child)}» (раздел «{term.name}»)?",
            )
            slots[key] = TermSlot(
                key=key,
                kind="noul",
                term_ids={"yes": child.pk},
                names={child.pk: child.name},
                slugs={child.pk: child.slug},
                descriptions={child.pk: describe_term(child)},
                root_slug=root_slug,
            )

    for root in roots or []:
        pol = get_root_policy(root)
        add_folder(root, 1, pol, str(getattr(root, "slug", "") or ""))

    if with_quality and len(questions) < budget:
        questions[QUALITY_KEY] = Question(
            "score",
            "Насколько текст содержит конкретные проверяемые факты и измеримые данные?",
            QUALITY_LEVELS,
        )
    return questions, slots


def decode(
    result: DecisionResult,
    slots: dict[str, TermSlot],
    min_confidence: float | None = None,
    noul_threshold: float = 0.5,
    *,
    state: Any = None,
) -> dict[str, Any]:
    """Decode System-One `DecisionResult` into calibrated EDW `Term` suggestions."""
    min_conf = float(conf.ai("min_confidence") if min_confidence is None else min_confidence)
    state_txt = ""
    if isinstance(state, dict):
        state_txt = " ".join(str(state.get(k) or "") for k in ("title", "subtitle", "lead", "text"))
    elif state is not None:
        state_txt = str(state)
    doc_stems = domain_stems(state_txt) if state_txt else set()

    suggestions: list[dict[str, Any]] = []
    excluded_terms: list[dict[str, Any]] = []
    family_terms: list[dict[str, Any]] = []

    for key, slot in slots.items():
        ans = result.answers.get(key)
        if not ans:
            continue

        if slot.kind == "polarity_choice":
            probs = ans.probabilities or {}
            chosen = ans.choice or (max(probs, key=probs.get) if probs else "not_applicable")
            p_present = float(probs.get("present", ans.confidence if chosen == "present" else 0.0))
            p_absent = float(probs.get("absent", ans.confidence if chosen == "absent" else 0.0))
            p_family = float(probs.get("family_or_history", ans.confidence if chosen == "family_or_history" else 0.0))
            pos_tid = slot.term_ids["present"]
            pos_slug = (slot.slugs or {}).get(pos_tid, "")
            pos_name = slot.names.get(pos_tid, pos_slug)

            if chosen == "present" and p_present >= min_conf:
                suggestions.append({
                    "term_id": pos_tid,
                    "slug": pos_slug,
                    "name": pos_name,
                    "confidence": round(p_present, 3),
                    "accepted": True,
                    "polarity": "present",
                    "question": key,
                })
            elif chosen == "absent" and p_absent >= min_conf:
                neg_tid = (slot.negated_term_ids or {}).get("absent")
                neg_entry = {
                    "term_id": neg_tid,
                    "paired_positive_term_id": pos_tid,
                    "slug": (slot.slugs or {}).get(neg_tid, f"excl-{pos_slug}") if neg_tid else f"excl-{pos_slug}",
                    "name": slot.names.get(neg_tid, f"Исключено: {pos_name}") if neg_tid else f"Исключено: {pos_name}",
                    "confidence": round(p_absent, 3),
                    "accepted": neg_tid is not None,
                    "polarity": "absent",
                    "question": key,
                }
                excluded_terms.append(neg_entry)
                if neg_tid is not None:
                    suggestions.append(dict(neg_entry))
            elif chosen == "family_or_history" and p_family >= min_conf:
                family_terms.append({
                    "positive_term_id": pos_tid,
                    "slug": pos_slug,
                    "name": pos_name,
                    "confidence": round(p_family, 3),
                    "polarity": "family_or_history",
                    "question": key,
                })
            continue

        if slot.kind == "choice" and ans.choice in slot.term_ids:
            prob = float((ans.probabilities or {}).get(ans.choice, ans.confidence or 0.0))
            tid = slot.term_ids[ans.choice]
            tslug = (slot.slugs or {}).get(tid, ans.choice)
            n_choice = max(1, len(slot.term_ids))
            eff_choice_min = min(min_conf, max(0.30, 1.75 / n_choice)) if n_choice >= 4 else min_conf
            suggestions.append({
                "term_id": tid,
                "slug": tslug,
                "name": slot.names[tid],
                "confidence": round(prob, 3),
                "accepted": prob >= eff_choice_min,
                "polarity": "present",
                "question": key,
            })
        elif slot.kind == "choice_multi":
            probs = ans.probabilities or {}
            if not probs and ans.choice in slot.term_ids:
                probs = {ans.choice: float(ans.confidence or 0.75)}
            p_max = max((float(v) for v in probs.values()), default=0.0)
            n_opts = max(1, len(slot.term_ids))
            uniform_p = 1.0 / n_opts
            overlap_by_tid: dict[int, tuple[int, float]] = {}
            for _opt_key, tid in slot.term_ids.items():
                desc_full = (slot.descriptions or {}).get(tid, slot.names.get(tid, ""))
                c_stems = domain_stems(desc_full)
                ov = len(doc_stems & c_stems) if (doc_stems and c_stems) else 0
                cv = ov / max(3, min(5, len(c_stems))) if c_stems else 0.0
                overlap_by_tid[tid] = (ov, cv)
            max_slot_overlap = max((ov for ov, _ in overlap_by_tid.values()), default=0)

            for opt_key, tid in slot.term_ids.items():
                p_raw = float(probs.get(opt_key, 0.0))
                tslug = (slot.slugs or {}).get(tid, opt_key)
                overlap, cov = overlap_by_tid[tid]
                neural_rel = (p_raw / p_max) if p_max > 0 else 0.0

                if slot.allow_empty:
                    score = 0.24 * (neural_rel ** 0.5) + 0.44 * min(1.0, cov)
                    if p_raw == p_max and p_raw >= max(0.46, uniform_p * 2.2) and overlap >= 1:
                        score = max(score, min(0.95, 0.66 + 0.28 * p_raw))
                    elif p_raw >= uniform_p * 1.5 and overlap >= 2:
                        score = max(score, min(0.92, 0.56 + 0.32 * neural_rel))
                    elif overlap >= 2:
                        score = max(score, min(0.90, 0.50 + 0.12 * overlap + 0.15 * (neural_rel ** 0.5)))
                else:
                    score = 0.34 * (neural_rel ** 0.5) + 0.64 * min(1.0, cov)
                    if p_raw == p_max and p_raw >= uniform_p * 1.8 and (overlap >= 1 or max_slot_overlap == 0 or p_raw >= 0.58):
                        score = max(score, min(0.97, 0.70 + 0.27 * p_raw))
                    elif p_raw >= uniform_p * 1.6 and overlap >= 1:
                        score = max(score, min(0.92, 0.54 + 0.35 * neural_rel))
                    elif overlap >= 2:
                        score = max(score, min(0.91, 0.46 + 0.14 * overlap + 0.18 * (neural_rel ** 0.5)))
                    elif overlap >= 1 and neural_rel >= 0.55:
                        score = max(score, min(0.86, 0.52 + 0.24 * neural_rel))

                score_clamped = round(min(0.98, max(0.01, score)), 3)
                suggestions.append({
                    "term_id": tid,
                    "slug": tslug,
                    "name": slot.names[tid],
                    "confidence": score_clamped,
                    "accepted": score_clamped >= noul_threshold,
                    "polarity": "present",
                    "question": key,
                })
        elif slot.kind == "noul" and ans.noul is not None:
            tid = slot.term_ids["yes"]
            tslug = (slot.slugs or {}).get(tid, "")
            raw_noul = float(ans.noul)
            suggestions.append({
                "term_id": tid,
                "slug": tslug,
                "name": slot.names[tid],
                "confidence": round(raw_noul, 3),
                "accepted": raw_noul >= noul_threshold,
                "polarity": "present",
                "question": key,
            })

    quality = result.answers.get(QUALITY_KEY)
    return {
        "backend": result.backend,
        "model": result.model,
        "latency_ms": round(result.latency_ms, 1),
        "terms": sorted(suggestions, key=lambda s: -s["confidence"]),
        "excluded_terms": sorted(excluded_terms, key=lambda s: -s["confidence"]),
        "family_terms": sorted(family_terms, key=lambda s: -s["confidence"]),
        "quality": quality.score if quality else None,
    }


def normalize_mptt_specificity(suggestions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the most specific accepted MPTT descendants & prevent ancestor exclusion when a child is positive."""
    accepted_ids = [int(s["term_id"]) for s in suggestions if s.get("accepted") and s.get("term_id")]
    paired_pos_ids = [
        int(s["paired_positive_term_id"])
        for s in suggestions
        if s.get("accepted") and s.get("paired_positive_term_id")
    ]
    lookup_ids = sorted(set(accepted_ids + paired_pos_ids))
    if len(lookup_ids) < 2:
        return suggestions

    TermModel = _term_model()
    bounds: dict[int, tuple[int, int, int]] = {
        int(tid): (int(tree_id), int(lft), int(rght))
        for tid, tree_id, lft, rght in TermModel.objects.filter(pk__in=lookup_ids).values_list("id", "tree_id", "lft", "rght")
    }
    pos_accepted = [
        int(s["term_id"])
        for s in suggestions
        if s.get("accepted") and s.get("polarity", "present") == "present" and int(s["term_id"]) in bounds
    ]

    out: list[dict[str, Any]] = []
    for item in suggestions:
        s = dict(item)
        tid = s.get("term_id")
        if not s.get("accepted") or not tid:
            out.append(s)
            continue
        pol = s.get("polarity", "present")
        if pol == "present" and int(tid) in bounds:
            t_tree, t_lft, t_rght = bounds[int(tid)]
            # Supersede an ancestor when a strictly deeper descendant in the same tree is also accepted
            deeper = next(
                (
                    other_id
                    for other_id in pos_accepted
                    if other_id != int(tid)
                    and bounds[other_id][0] == t_tree
                    and t_lft < bounds[other_id][1]
                    and bounds[other_id][2] < t_rght
                ),
                None,
            )
            if deeper is not None:
                s["accepted"] = False
                s["superseded_by"] = deeper
        elif pol == "absent" and s.get("paired_positive_term_id") in bounds:
            # Positive child/self blocks excluding an ancestor (whereas positive parent allows excluding a specific child)
            p_id = int(s["paired_positive_term_id"])
            p_tree, p_lft, p_rght = bounds[p_id]
            blocked_by = next(
                (
                    other_id
                    for other_id in pos_accepted
                    if bounds[other_id][0] == p_tree
                    and p_lft <= bounds[other_id][1]
                    and bounds[other_id][2] <= p_rght
                ),
                None,
            )
            if blocked_by is not None:
                s["accepted"] = False
                s["blocked_by_positive"] = blocked_by
        out.append(s)
    return out


def run_cascade_classification(
    state: Any,
    root: Any,
    *,
    decide_fn: Callable[[Any, dict[str, Question]], DecisionResult] | None = None,
    policy: dict[str, Any] | None = None,
    min_confidence: float | None = None,
) -> dict[str, Any]:
    """Top-down MPTT beam cascade (`O(depth * beam_width)`) for large ontologies (`10^2..10^4` terms)."""
    TermModel = _term_model()
    pol = policy or get_root_policy(root, mode_override="cascade")
    decide_call = decide_fn or backends.decide_with_chain
    inc_rest = bool(pol.get("include_restricted", False))
    branch_thr = float(pol.get("branch_threshold") or 0.42)
    min_conf = float(min_confidence if min_confidence is not None else (conf.ai("min_confidence") or 0.52))
    beam_width = max(1, int(pol.get("beam_width") or 4))
    max_depth = max(1, int(pol.get("max_depth") or 5))
    root_slug = str(getattr(root, "slug", "") or "")

    frontier = _children(root, include_restricted=inc_rest)
    if not frontier:
        return {
            "backend": "",
            "model": "",
            "latency_ms": 0.0,
            "waves": 0,
            "questions_asked": 0,
            "terms": [],
            "excluded_terms": [],
            "family_terms": [],
        }

    total_ms = 0.0
    total_questions = 0
    waves_run = 0
    last_backend = ""
    last_model = ""
    candidate_winners: dict[int, tuple[Any, float, str]] = {}
    parent_names: dict[int, str] = {c.pk: root.name for c in frontier}

    for depth in range(1, max_depth + 1):
        if not frontier:
            break
        waves_run += 1
        wave_qs: dict[str, Question] = {}
        node_by_qkey: dict[str, Any] = {}
        for node in frontier[:48]:
            qkey = f"cas_d{depth}_t{node.pk}"
            p_name = parent_names.get(node.pk, root.name)
            wave_qs[qkey] = Question(
                type="noul",
                instructions=(
                    f"Затрагивает ли описание раздел или признак «{describe_term(node)}» "
                    f"(ветвь «{p_name}»)? Учитывай как наличие, так и явное отрицание признака."
                ),
            )
            node_by_qkey[qkey] = node

        total_questions += len(wave_qs)
        res = decide_call(state, wave_qs)
        last_backend = res.backend or last_backend
        last_model = res.model or last_model
        total_ms += float(res.latency_ms or 0.0)

        scored_branches: list[tuple[float, Any]] = []
        eff_thr = branch_thr if depth == 1 else min(branch_thr, min_conf)
        for qkey, node in node_by_qkey.items():
            ans = res.answers.get(qkey)
            prob = float(ans.noul) if (ans and ans.noul is not None) else 0.0
            if prob >= eff_thr:
                scored_branches.append((prob, node))
        scored_branches.sort(key=lambda pair: -pair[0])
        active_nodes = scored_branches[: (beam_width if depth == 1 else beam_width * 2)]
        if not active_nodes:
            break

        active_ids = [n.pk for _, n in active_nodes]
        children_qs = TermModel.objects.filter(parent_id__in=active_ids, active=True)
        if not inc_rest:
            children_qs = children_qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
        kids_by_parent: dict[int, list[Any]] = {}
        for ch in children_qs.order_by("lft"):
            kids_by_parent.setdefault(int(ch.parent_id), []).append(ch)
            parent_names[int(ch.pk)] = next((n.name for _, n in active_nodes if n.pk == ch.parent_id), root.name)

        next_frontier: list[Any] = []
        for prob, node in active_nodes:
            kids = kids_by_parent.get(int(node.pk), [])
            if not kids or depth == max_depth:
                candidate_winners[int(node.pk)] = (node, prob, parent_names.get(node.pk, root.name))
            else:
                # Retain intermediate node as fallback in case all children stay below leaf threshold
                if prob >= min_conf:
                    candidate_winners[int(node.pk)] = (node, prob, parent_names.get(node.pk, root.name))
                next_frontier.extend(kids)
        frontier = next_frontier

    if not candidate_winners:
        return {
            "backend": last_backend,
            "model": last_model,
            "latency_ms": round(total_ms, 1),
            "waves": waves_run,
            "questions_asked": total_questions,
            "terms": [],
            "excluded_terms": [],
            "family_terms": [],
        }

    # Optional final polarity verification wave (`present -> hpo/*`, `absent -> hpo-excluded/*`)
    if pol.get("polarity_mode") == "clinical_assertion":
        cand_terms = [tup[0] for tup in candidate_winners.values()]
        bcrumbs = {tid: tup[2] for tid, tup in candidate_winners.items()}
        neg_map = _resolve_paired_negation_terms(
            cand_terms,
            pol.get("negation_root"),
            pair_resolver_ref=pol.get("negation_pair_resolver"),
        )
        p_qs, p_slots = compile_polarity_questions(
            cand_terms,
            negation_map=neg_map,
            breadcrumbs=bcrumbs,
            root_slug=root_slug,
            key_prefix="cas_pol",
        )
        waves_run += 1
        total_questions += len(p_qs)
        p_res = decide_call(state, p_qs)
        total_ms += float(p_res.latency_ms or 0.0)
        decoded = decode(p_res, p_slots, min_confidence=min_conf, noul_threshold=min_conf, state=state)
        norm_terms = normalize_mptt_specificity(decoded["terms"])
        return {
            "backend": p_res.backend or last_backend,
            "model": p_res.model or last_model,
            "latency_ms": round(total_ms, 1),
            "waves": waves_run,
            "questions_asked": total_questions,
            "terms": norm_terms,
            "excluded_terms": [t for t in norm_terms if t.get("polarity") == "absent" and t.get("accepted")],
            "family_terms": decoded.get("family_terms") or [],
            "_questions": p_qs,
            "_result": p_res,
        }

    raw_suggestions = [
        {
            "term_id": tid,
            "slug": term.slug,
            "name": term.name,
            "confidence": round(prob, 3),
            "accepted": prob >= min_conf,
            "polarity": "present",
            "question": f"cascade_t{tid}",
        }
        for tid, (term, prob, _bcrumb) in candidate_winners.items()
    ]
    norm_terms = normalize_mptt_specificity(sorted(raw_suggestions, key=lambda s: -s["confidence"]))
    return {
        "backend": last_backend,
        "model": last_model,
        "latency_ms": round(total_ms, 1),
        "waves": waves_run,
        "questions_asked": total_questions,
        "terms": norm_terms,
        "excluded_terms": [],
        "family_terms": [],
    }


def default_term_lexical_recall(
    state: Any,
    root: Any,
    *,
    limit: int = 28,
    include_restricted: bool = False,
) -> list[Any]:
    """Built-in zero-dependency lexical candidate recall over `Term` nodes under `root`."""
    if isinstance(state, dict):
        text = " ".join(str(state.get(k) or "") for k in ("title", "subtitle", "lead", "text") if state.get(k))
    else:
        text = str(state or "")
    q_stems = domain_stems(text)
    if not q_stems or root is None:
        return []

    TermModel = _term_model()
    qs = TermModel.objects.filter(
        tree_id=root.tree_id,
        lft__gt=root.lft,
        rght__lt=root.rght,
        active=True,
    )
    if not include_restricted:
        qs = qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)

    scored: list[tuple[float, Any]] = []
    for term in qs.iterator(chunk_size=1000):
        t_stems = domain_stems(f"{term.name or ''} {term.slug or ''} {term.description or ''}")
        if not t_stems:
            continue
        ov = len(q_stems & t_stems)
        if ov <= 0:
            continue
        is_leaf = (int(term.rght) - int(term.lft)) == 1
        cov = ov / max(1, min(5, len(t_stems)))
        score = ov + 0.65 * cov + (0.25 if is_leaf else 0.0)
        scored.append((score, term))

    scored.sort(key=lambda pair: (-pair[0], int(pair[1].lft)))
    return [t for _, t in scored[: max(1, int(limit))]]


def _coerce_recalled_candidates(
    raw_candidates: list[Any],
    *,
    root: Any,
    limit: int,
) -> tuple[list[Any], dict[int, str]]:
    TermModel = _term_model()
    terms_out: list[Any] = []
    breadcrumbs: dict[int, str] = {}
    ids_to_load: list[int] = []
    hint_breadcrumbs: dict[int, str] = {}

    for item in raw_candidates or []:
        if hasattr(item, "pk") and hasattr(item, "slug"):
            terms_out.append(item)
        elif isinstance(item, int):
            ids_to_load.append(item)
        elif isinstance(item, dict) and item.get("term_id"):
            tid = int(item["term_id"])
            ids_to_load.append(tid)
            if item.get("breadcrumb"):
                hint_breadcrumbs[tid] = str(item["breadcrumb"])

    if ids_to_load:
        loaded = {
            int(t.pk): t
            for t in TermModel.objects.filter(
                pk__in=ids_to_load,
                tree_id=root.tree_id,
                lft__gt=root.lft,
                rght__lt=root.rght,
                active=True,
            )
        }
        for tid in ids_to_load:
            if tid in loaded:
                terms_out.append(loaded[tid])
                if tid in hint_breadcrumbs:
                    breadcrumbs[tid] = hint_breadcrumbs[tid]

    deduped: list[Any] = []
    seen: set[int] = set()
    for t in terms_out:
        if int(t.pk) not in seen:
            seen.add(int(t.pk))
            deduped.append(t)
        if len(deduped) >= limit:
            break

    missing_parent_ids = {int(t.parent_id) for t in deduped if t.parent_id and int(t.pk) not in breadcrumbs}
    if missing_parent_ids:
        p_names = dict(TermModel.objects.filter(pk__in=missing_parent_ids).values_list("id", "name"))
        for t in deduped:
            if int(t.pk) not in breadcrumbs and t.parent_id in p_names:
                breadcrumbs[int(t.pk)] = str(p_names[t.parent_id])

    return deduped, breadcrumbs


def run_hybrid_rerank_classification(
    state: Any,
    root: Any,
    *,
    decide_fn: Callable[[Any, dict[str, Question]], DecisionResult] | None = None,
    policy: dict[str, Any] | None = None,
    min_confidence: float | None = None,
) -> dict[str, Any]:
    """Recall Top-N candidates via FTS/dictionary hook, then verify & assign polarity with System-One."""
    pol = policy or get_root_policy(root, mode_override="hybrid_rerank")
    decide_call = decide_fn or backends.decide_with_chain
    limit = max(1, min(int(pol.get("hybrid_max_candidates") or 28), 48))
    min_conf = float(min_confidence if min_confidence is not None else (conf.ai("min_confidence") or 0.52))
    inc_rest = bool(pol.get("include_restricted", False))
    root_slug = str(getattr(root, "slug", "") or "")

    recall_fn = conf.resolve_callable(pol.get("recall_provider"))
    if recall_fn is not None:
        raw_recalled = recall_fn(state, root, limit=limit)
    else:
        raw_recalled = default_term_lexical_recall(state, root, limit=limit, include_restricted=inc_rest)

    candidates, breadcrumbs = _coerce_recalled_candidates(raw_recalled, root=root, limit=limit)
    if not candidates:
        return {
            "backend": "",
            "model": "",
            "latency_ms": 0.0,
            "waves": 0,
            "recalled_candidates": 0,
            "questions_asked": 0,
            "terms": [],
            "excluded_terms": [],
            "family_terms": [],
        }

    if pol.get("polarity_mode") == "clinical_assertion":
        neg_map = _resolve_paired_negation_terms(
            candidates,
            pol.get("negation_root"),
            pair_resolver_ref=pol.get("negation_pair_resolver"),
        )
        qs, slots = compile_polarity_questions(
            candidates,
            negation_map=neg_map,
            breadcrumbs=breadcrumbs,
            root_slug=root_slug,
            key_prefix="hyb_pol",
        )
    else:
        qs = {}
        slots = {}
        for t in candidates:
            qkey = f"hyb_t{t.pk}"
            bcrumb = breadcrumbs.get(int(t.pk), root.name)
            desc = describe_term(t, breadcrumb=bcrumb)
            qs[qkey] = Question(
                type="noul",
                instructions=f"Подтверждается ли категория или признак «{desc}» в представленном описании?",
            )
            slots[qkey] = TermSlot(
                key=qkey,
                kind="noul",
                term_ids={"yes": int(t.pk)},
                names={int(t.pk): t.name},
                slugs={int(t.pk): t.slug},
                descriptions={int(t.pk): desc},
                root_slug=root_slug,
            )

    res = decide_call(state, qs)
    decoded = decode(res, slots, min_confidence=min_conf, noul_threshold=min_conf, state=state)
    norm_terms = normalize_mptt_specificity(decoded["terms"])
    return {
        "backend": res.backend,
        "model": res.model,
        "latency_ms": round(float(res.latency_ms or 0.0), 1),
        "waves": 1,
        "recalled_candidates": len(candidates),
        "questions_asked": len(qs),
        "terms": norm_terms,
        "excluded_terms": [t for t in norm_terms if t.get("polarity") == "absent" and t.get("accepted")]
        or decoded.get("excluded_terms")
        or [],
        "family_terms": decoded.get("family_terms") or [],
        "_questions": qs,
        "_result": res,
    }


def evaluate_taxonomy(
    state: Any,
    roots: list[Any] | None = None,
    *,
    entity: Any = None,
    decide_fn: Callable[[Any, dict[str, Question]], DecisionResult] | None = None,
    mode_override: str | None = None,
    with_quality: bool = True,
    min_confidence: float | None = None,
    open_world: bool = False,
    folder_compiler_hook: Callable[..., bool] | None = None,
    extra_questions: dict[str, Question] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified multi-strategy evaluator supporting mixed `flat`, `cascade`, and `hybrid_rerank` roots."""
    decide_call = decide_fn or backends.decide_with_chain
    eff_roots = roots if roots is not None else resolve_roots(entity=entity, include_all_editable_if_unset=True)
    min_conf = float(min_confidence if min_confidence is not None else (conf.ai("min_confidence") or 0.52))

    flat_roots: list[Any] = []
    cascade_roots: list[ tuple[Any, dict[str, Any]] ] = []
    hybrid_roots: list[ tuple[Any, dict[str, Any]] ] = []

    for rt in eff_roots:
        pol = get_root_policy(rt, mode_override=mode_override)
        if pol["mode"] == "cascade":
            cascade_roots.append((rt, pol))
        elif pol["mode"] == "hybrid_rerank":
            hybrid_roots.append((rt, pol))
        else:
            flat_roots.append(rt)

    all_terms: list[dict[str, Any]] = []
    all_excluded: list[dict[str, Any]] = []
    all_family: list[dict[str, Any]] = []
    extra_answers: dict[str, dict[str, Any]] = {}
    quality_val = None
    total_ms = 0.0
    total_questions = 0
    total_waves = 0
    backend_used = ""
    model_used = ""
    raw_flat_questions: dict[str, Question] = {}
    raw_flat_slots: dict[str, TermSlot] = {}
    raw_flat_result: DecisionResult | None = None

    if flat_roots or extra_questions or (with_quality and not cascade_roots and not hybrid_roots):
        f_qs, f_slots = compile_questions(
            flat_roots,
            with_quality=with_quality,
            open_world=open_world,
            folder_compiler_hook=folder_compiler_hook,
            context=context,
        )
        if extra_questions:
            f_qs.update(extra_questions)
        if f_qs:
            raw_flat_questions = f_qs
            raw_flat_slots = f_slots
            total_waves += 1
            total_questions += len(f_qs)
            f_res = decide_call(state, f_qs)
            raw_flat_result = f_res
            backend_used = f_res.backend or backend_used
            model_used = f_res.model or model_used
            total_ms += float(f_res.latency_ms or 0.0)
            decoded_flat = decode(f_res, f_slots, min_confidence=min_conf, noul_threshold=min_conf, state=state)
            all_terms.extend(decoded_flat["terms"])
            all_excluded.extend(decoded_flat.get("excluded_terms") or [])
            all_family.extend(decoded_flat.get("family_terms") or [])
            quality_val = decoded_flat.get("quality")
            if extra_questions:
                for ek in extra_questions:
                    eans = f_res.answers.get(ek)
                    if eans is not None:
                        extra_answers[ek] = eans.as_dict()

    for rt, pol in cascade_roots:
        c_rep = run_cascade_classification(state, rt, decide_fn=decide_call, policy=pol, min_confidence=min_conf)
        backend_used = c_rep["backend"] or backend_used
        model_used = c_rep["model"] or model_used
        total_ms += float(c_rep["latency_ms"] or 0.0)
        total_waves += int(c_rep["waves"] or 0)
        total_questions += int(c_rep["questions_asked"] or 0)
        all_terms.extend(c_rep["terms"])
        all_excluded.extend(c_rep["excluded_terms"])
        all_family.extend(c_rep["family_terms"])
        if c_rep.get("_questions") and c_rep.get("_result") is not None:
            raw_flat_questions.update(c_rep["_questions"])
            c_res = c_rep["_result"]
            if raw_flat_result is None:
                raw_flat_result = DecisionResult(
                    backend=c_res.backend,
                    model=c_res.model,
                    latency_ms=c_res.latency_ms,
                    answers=dict(c_res.answers),
                    raw=dict(c_res.raw),
                )
            else:
                raw_flat_result.answers.update(c_res.answers)

    for rt, pol in hybrid_roots:
        h_rep = run_hybrid_rerank_classification(state, rt, decide_fn=decide_call, policy=pol, min_confidence=min_conf)
        backend_used = h_rep["backend"] or backend_used
        model_used = h_rep["model"] or model_used
        total_ms += float(h_rep["latency_ms"] or 0.0)
        total_waves += int(h_rep["waves"] or 0)
        total_questions += int(h_rep["questions_asked"] or 0)
        all_terms.extend(h_rep["terms"])
        all_excluded.extend(h_rep["excluded_terms"])
        all_family.extend(h_rep["family_terms"])
        if h_rep.get("_questions") and h_rep.get("_result") is not None:
            raw_flat_questions.update(h_rep["_questions"])
            h_res = h_rep["_result"]
            if raw_flat_result is None:
                raw_flat_result = DecisionResult(
                    backend=h_res.backend,
                    model=h_res.model,
                    latency_ms=h_res.latency_ms,
                    answers=dict(h_res.answers),
                    raw=dict(h_res.raw),
                )
            else:
                raw_flat_result.answers.update(h_res.answers)

    dedup_by_tid: dict[tuple[int | None, str], dict[str, Any]] = {}
    for item in sorted(all_terms, key=lambda s: -float(s.get("confidence") or 0.0)):
        dkey = (item.get("term_id"), str(item.get("polarity") or "present"))
        if dkey not in dedup_by_tid:
            dedup_by_tid[dkey] = item

    final_terms = normalize_mptt_specificity(list(dedup_by_tid.values()))
    return {
        "backend": backend_used,
        "model": model_used,
        "latency_ms": round(total_ms, 1),
        "waves": total_waves,
        "questions_asked": total_questions,
        "terms": final_terms,
        "excluded_terms": all_excluded,
        "family_terms": all_family,
        "quality": quality_val,
        "extra_answers": extra_answers,
        "_flat_questions": raw_flat_questions,
        "_flat_slots": raw_flat_slots,
        "_flat_result": raw_flat_result,
    }
