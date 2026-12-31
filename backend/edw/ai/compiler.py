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

# BaseTerm.ATTRIBUTES bitmask constants (`is_characteristic=1`, `is_mark=2`, `is_relation=4`)
ATTR_CHARACTERISTIC = 1
ATTR_MARK = 2
ATTR_RELATION = 4

# BaseTerm.SYSTEM_FLAGS bitmask constant (`exact_match = 1 << 6`)
SYSTEM_FLAG_EXACT_MATCH = 64

_TECHNICAL_WRAPPER_NAMES = frozenset({"тематическая модель", "topic model"})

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


def compact_criterion(term: Any, max_len: int = 84, *, prefix: str = "") -> str:
    desc = (getattr(term, "description", "") or "").strip()
    label = f"[{prefix}] {term.name}" if prefix else str(term.name)
    if not desc:
        return label
    short = desc.split(".")[0].strip()
    if len(short) > max_len:
        short = short[: max_len - 3].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{label}: {short}" if short else label


def describe_term(term: Any, *, breadcrumb: str = "", prefix: str = "") -> str:
    desc = (getattr(term, "description", "") or "").strip()
    label = f"[{prefix}] {term.name}" if prefix else str(term.name)
    base = f"{label}. {desc}" if desc else label
    if breadcrumb:
        return f"{base} [{breadcrumb}]"
    return base


def format_breadcrumb_parts(parts: list[str] | tuple[str, ...], *, max_chars: int = 160) -> str:
    """Format an ancestor breadcrumb chain, dropping redundant top-level technical wrappers."""
    cleaned = [str(p).strip() for p in parts if str(p or "").strip()]
    if len(cleaned) > 1 and cleaned[0].lower() in _TECHNICAL_WRAPPER_NAMES:
        cleaned = cleaned[1:]
    if not cleaned:
        return ""
    joined = " › ".join(cleaned)
    if len(joined) <= max_chars or len(cleaned) <= 2:
        return joined
    compact = f"{cleaned[0]} › … › {' › '.join(cleaned[-2:])}"
    return compact[:max_chars]


def build_ancestor_breadcrumbs(
    terms: list[Any],
    *,
    stop_at_root: Any = None,
) -> dict[int, str]:
    """Resolve full MPTT ancestor breadcrumb chains (`Root › Branch › Subbranch`) in 1 batch SQL query."""
    if not terms:
        return {}
    TermModel = _term_model()
    from django.db.models import Q

    stop_lft = int(getattr(stop_at_root, "lft", 0) or 0) if stop_at_root is not None else 0
    stop_tree = getattr(stop_at_root, "tree_id", None) if stop_at_root is not None else None

    mptt_pred = Q()
    has_mptt = False
    for t in terms:
        t_lft = getattr(t, "lft", None)
        t_rght = getattr(t, "rght", None)
        t_tree = getattr(t, "tree_id", None)
        if t_lft is not None and t_rght is not None and t_tree is not None and int(t_lft) > 1:
            q_item = Q(tree_id=t_tree, lft__lt=int(t_lft), rght__gt=int(t_rght))
            if stop_tree == t_tree and stop_lft > 0:
                q_item &= Q(lft__gte=stop_lft)
            mptt_pred |= q_item
            has_mptt = True

    if not has_mptt:
        return {}

    anc_by_tree: dict[int, list[tuple[int, int, str]]] = {}
    for tree_id, lft, rght, name in (
        TermModel.objects.filter(mptt_pred)
        .order_by("tree_id", "lft")
        .values_list("tree_id", "lft", "rght", "name")
    ):
        anc_by_tree.setdefault(int(tree_id), []).append((int(lft), int(rght), str(name)))

    out: dict[int, str] = {}
    for t in terms:
        tid = int(t.pk)
        t_tree = int(getattr(t, "tree_id", 0) or 0)
        t_lft = int(getattr(t, "lft", 0) or 0)
        t_rght = int(getattr(t, "rght", 0) or 0)
        chain = [
            nm
            for a_lft, a_rght, nm in anc_by_tree.get(t_tree, ())
            if a_lft < t_lft and a_rght > t_rght
        ]
        formatted = format_breadcrumb_parts(chain)
        if formatted:
            out[tid] = formatted
    return out


def _term_attrs(term: Any) -> int:
    return int(getattr(term, "attributes", 0) or 0)


def _is_pure_relation_term(term: Any) -> bool:
    attrs = _term_attrs(term)
    return (attrs & ATTR_RELATION) != 0 and (attrs & (ATTR_CHARACTERISTIC | ATTR_MARK)) == 0


def _is_scalar_characteristic_key(
    term: Any,
    *,
    has_children: bool,
    inherited_attrs: int,
    include_scalar: bool = False,
) -> bool:
    """Return True for valueless leaf `is_characteristic` keys meant for `AdditionalEntityCharacteristicOrMark`."""
    if has_children or include_scalar:
        return False
    attrs = _term_attrs(term)
    if (attrs & ATTR_CHARACTERISTIC) == 0 or (attrs & ATTR_MARK) != 0:
        return False
    # If an ancestor already opened an enumerated `is_characteristic` branch, this leaf is one of its values
    if (inherited_attrs & ATTR_CHARACTERISTIC) != 0:
        return False
    return True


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


def _preload_children_map(
    roots: list[Any],
    *,
    max_depth_offset: int | None = None,
) -> dict[int, list[Any]]:
    """Preload all active descendant `Term` rows under `roots` in bounded MPTT range queries."""
    if not roots:
        return {}
    TermModel = _term_model()
    from django.db.models import Q

    root_pks = [int(r.pk) for r in roots if getattr(r, "pk", None) is not None]
    if not root_pks:
        return {}

    # Always read fresh `(tree_id, lft, rght, level)` from DB in case caller created child terms
    # without calling `root.refresh_from_db()` on the in-memory MPTT instance.
    fresh_bounds = list(
        TermModel.objects.filter(pk__in=root_pks).values_list("pk", "tree_id", "lft", "rght", "level")
    )
    if not fresh_bounds:
        return {}

    pred = Q()
    by_parent: dict[int, list[Any]] = {}
    for r_pk, t_id, lft, rght, lvl in fresh_bounds:
        if t_id is None or lft is None or rght is None:
            return {}
        by_parent.setdefault(int(r_pk), [])
        branch_q = Q(tree_id=t_id, lft__gte=int(lft), rght__lte=int(rght))
        if max_depth_offset is not None and lvl is not None:
            branch_q &= Q(level__lte=int(lvl) + int(max_depth_offset) + 1)
        pred |= branch_q

    for node in TermModel.objects.filter(pred, active=True).order_by("tree_id", "lft"):
        n_pk = getattr(node, "pk", None)
        if n_pk is not None:
            by_parent.setdefault(int(n_pk), [])
        pid = getattr(node, "parent_id", None)
        if pid is not None:
            by_parent.setdefault(int(pid), []).append(node)
    return by_parent


def _children(
    term: Any,
    *,
    include_restricted: bool = False,
    include_relations: bool = False,
    preloaded_map: dict[int, list[Any]] | None = None,
) -> list[Any]:
    TermModel = _term_model()
    t_pk = getattr(term, "pk", None)
    if preloaded_map is not None and t_pk is not None and int(t_pk) in preloaded_map:
        ext_bit = int(getattr(TermModel.system_flags, "external_tagging_restriction", 1 << 5))
        rows = list(preloaded_map[int(t_pk)])
        if not include_restricted:
            rows = [r for r in rows if (int(getattr(r, "system_flags", 0) or 0) & ext_bit) == 0]
        if not include_relations:
            rows = [r for r in rows if not _is_pure_relation_term(r)]
        return rows

    qs = TermModel.objects.filter(parent_id=t_pk, active=True)
    if not include_restricted:
        qs = qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
    rows = list(qs.order_by("lft"))
    if not include_relations:
        rows = [r for r in rows if not _is_pure_relation_term(r)]
    return rows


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
        roots = list(
            TermModel.objects.filter(parent_id__isnull=True, active=True)
            .exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
            .order_by("lft")
        )
        return [r for r in roots if not _is_pure_relation_term(r)]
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
        "include_relations": bool(raw_pol.get("include_relations", False)),
        "include_scalar_characteristics": bool(raw_pol.get("include_scalar_characteristics", False)),
        "negation_root": raw_pol.get("negation_root"),
        "negation_pair_resolver": raw_pol.get("negation_pair_resolver"),
        "polarity_mode": str(raw_pol.get("polarity_mode") or "positive_only"),
        "branch_threshold": float(raw_pol.get("branch_threshold") or conf.ai("cascade_branch_threshold") or 0.42),
        "beam_width": int(raw_pol.get("beam_width") or conf.ai("cascade_beam_width") or 4),
        "max_depth": int(raw_pol.get("max_depth") or conf.ai("cascade_max_depth") or 6),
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
    max_depth: int = 6,
) -> tuple[dict[str, Question], dict[str, TermSlot]]:
    """Compile taxonomy leaves under `roots` into open-world `noul` questions (0..K matches allowed)."""
    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}
    catchall = ("прочее", "другое", "общие", "other", "general", "misc")
    roots_list = list(roots or [])
    preloaded_map = _preload_children_map(roots_list)

    def _walk(
        folder: Any,
        depth: int,
        anc_names: tuple[str, ...],
        inherited_attrs: int,
        root_slug: str,
        pol: dict[str, Any],
    ) -> None:
        if len(questions) >= max_questions or _is_pure_relation_term(folder):
            return
        cur_anc = anc_names + (str(folder.name),)
        cur_attrs = inherited_attrs | _term_attrs(folder)
        inc_rel = bool(pol.get("include_relations", False))
        inc_scal = bool(pol.get("include_scalar_characteristics", False))
        kids = _children(
            folder,
            include_restricted=include_restricted,
            include_relations=inc_rel,
            preloaded_map=preloaded_map,
        )
        for ch in kids:
            if len(questions) >= max_questions:
                break
            sub = (
                _children(
                    ch,
                    include_restricted=include_restricted,
                    include_relations=inc_rel,
                    preloaded_map=preloaded_map,
                )
                if depth < max_depth
                else []
            )
            if sub:
                _walk(ch, depth + 1, cur_anc, cur_attrs, root_slug, pol)
                continue
            if _is_scalar_characteristic_key(
                ch,
                has_children=False,
                inherited_attrs=cur_attrs,
                include_scalar=inc_scal,
            ):
                continue
            nm_low = (ch.name or "").strip().lower()
            sl_low = (ch.slug or "").strip().lower()
            if not allow_catchall and any(nm_low.startswith(p) or sl_low == p for p in catchall):
                continue
            qkey = f"ow_t{ch.pk}"
            bcrumb = format_breadcrumb_parts(cur_anc)
            path_ctx = f" (путь иерархии: «{bcrumb}»)" if bcrumb else f" (раздел «{folder.name}»)"
            eff_ch_attrs = cur_attrs | _term_attrs(ch)
            if (eff_ch_attrs & ATTR_MARK) != 0:
                prompt = f"Применима ли к рассматриваемому объекту метка (особенность) «{describe_term(ch)}»{path_ctx}?"
            elif (eff_ch_attrs & ATTR_CHARACTERISTIC) != 0:
                prompt = f"Соответствует ли рассматриваемому объекту значение характеристики «{describe_term(ch)}»{path_ctx}?"
            else:
                prompt = f"Относится ли рассматриваемый объект или описание к категории «{describe_term(ch)}»{path_ctx}?"
            questions[qkey] = Question(type="noul", instructions=prompt)
            slots[qkey] = TermSlot(
                key=qkey,
                kind="noul",
                term_ids={"yes": ch.pk},
                names={ch.pk: ch.name},
                slugs={ch.pk: ch.slug},
                descriptions={ch.pk: describe_term(ch, breadcrumb=bcrumb)},
                root_slug=root_slug,
            )

    pre_anc_map = build_ancestor_breadcrumbs(roots_list)
    for rt in roots_list:
        pol = get_root_policy(rt)
        r_slug = str(getattr(rt, "slug", "") or "")
        pre_parts = tuple(pre_anc_map[int(rt.pk)].split(" › ")) if int(rt.pk) in pre_anc_map else ()
        _walk(rt, 0, pre_parts, 0, r_slug, pol)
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
        bcrumb = bcrumbs.get(tid, "")
        target_text = describe_term(term)
        full_desc = describe_term(term, breadcrumb=bcrumb)
        path_ctx = f" (ветвь иерархии: «{bcrumb}»)" if bcrumb else ""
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
            instructions=f"Каков статус признака «{target_text}»{path_ctx} в представленном описании?",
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
            descriptions={tid: full_desc},
            negated_term_ids=neg_ids_map,
            root_slug=root_slug,
        )
    return questions, slots


def compute_discriminative_slot_stems(descriptions_by_tid: dict[int, str]) -> dict[int, set[str]]:
    """Compute per-option stems stripped of sibling-ubiquitous boilerplate (appearing in >25% of >=5 siblings)."""
    from collections import Counter

    raw_map = {int(tid): domain_stems(desc) for tid, desc in descriptions_by_tid.items()}
    n_opts = len(raw_map)
    if n_opts < 5:
        return raw_map
    df: Counter[str] = Counter()
    for stms in raw_map.values():
        for w in stms:
            df[w] += 1
    max_df = max(2, int(n_opts * 0.25))
    out: dict[int, set[str]] = {}
    for tid, stms in raw_map.items():
        filtered = {w for w in stms if df[w] <= max_df}
        out[tid] = filtered if filtered else stms
    return out


def compile_questions(
    roots: list[Any],
    with_quality: bool = True,
    budget: int | None = None,
    *,
    open_world: bool = False,
    folder_compiler_hook: Callable[..., bool] | None = None,
    context: dict[str, Any] | None = None,
    state: Any = None,
) -> tuple[dict[str, Question], dict[str, TermSlot]]:
    """Compile `flat` EDW taxonomy branches into System-One `Question` and `TermSlot` maps."""
    TermModel = _term_model()
    budget = int(budget or conf.ai("max_questions") or 256)
    hook = folder_compiler_hook or conf.resolve_callable(conf.ai("folder_compiler_hook"))
    state_txt = ""
    if isinstance(state, dict):
        state_txt = " ".join(str(state.get(k) or "") for k in ("title", "subtitle", "lead", "text"))
    elif state is not None:
        state_txt = str(state)
    state_doc_stems = domain_stems(state_txt) if state_txt else set()

    if open_world:
        qs, sl = compile_open_world_noul(roots, allow_catchall=True, max_questions=budget)
        if with_quality and len(qs) < budget:
            qs[QUALITY_KEY] = Question("score", "Насколько описание содержит конкретные проверяемые факты?", QUALITY_LEVELS)
        return qs, sl

    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}
    roots_list = list(roots or [])
    preloaded_map = _preload_children_map(roots_list)

    def _collect_choice_leaves(
        folder: Any,
        *,
        depth_left: int,
        include_restricted: bool,
        include_relations: bool,
        include_scalar: bool,
        inherited_attrs: int,
        parent_is_xor: bool,
        rel_parts: tuple[str, ...] = (),
    ) -> tuple[list[tuple[str, Any]], list[tuple[Any, tuple[str, ...], int]]]:
        """Collect `(relative_subpath, leaf_term)` options plus deferred independent (`AND_RULE` / nested `XOR_RULE`) folders."""
        leaves_out: list[tuple[str, Any]] = []
        deferred_folders: list[tuple[Any, tuple[str, ...], int]] = []
        cur_attrs = inherited_attrs | _term_attrs(folder)

        for ch in _children(
            folder,
            include_restricted=include_restricted,
            include_relations=include_relations,
            preloaded_map=preloaded_map,
        ):
            sub = (
                _children(
                    ch,
                    include_restricted=include_restricted,
                    include_relations=include_relations,
                    preloaded_map=preloaded_map,
                )
                if depth_left > 0
                else []
            )
            if sub:
                ch_rule = int(getattr(ch, "semantic_rule", TermModel.OR_RULE) or TermModel.OR_RULE)
                # Never collapse an AND_RULE composition folder (or a nested XOR_RULE inside an OR_RULE slot) into one choice
                if ch_rule == TermModel.AND_RULE or (not parent_is_xor and ch_rule == TermModel.XOR_RULE):
                    deferred_folders.append((ch, rel_parts, cur_attrs))
                    continue
                sub_leaves, sub_def = _collect_choice_leaves(
                    ch,
                    depth_left=depth_left - 1,
                    include_restricted=include_restricted,
                    include_relations=include_relations,
                    include_scalar=include_scalar,
                    inherited_attrs=cur_attrs,
                    parent_is_xor=parent_is_xor,
                    rel_parts=rel_parts + (str(ch.name),),
                )
                leaves_out.extend(sub_leaves)
                deferred_folders.extend(sub_def)
            else:
                if _is_scalar_characteristic_key(
                    ch,
                    has_children=False,
                    inherited_attrs=cur_attrs,
                    include_scalar=include_scalar,
                ):
                    continue
                leaves_out.append((" › ".join(rel_parts), ch))
        return leaves_out, deferred_folders

    def add_folder(
        term: Any,
        depth: int,
        root_pol: dict[str, Any],
        root_slug: str,
        anc_names: tuple[str, ...] = (),
        inherited_attrs: int = 0,
    ) -> None:
        if len(questions) >= budget or _is_pure_relation_term(term):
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
        inc_rel = bool(root_pol.get("include_relations", False))
        inc_scal = bool(root_pol.get("include_scalar_characteristics", False))
        max_flat_depth = max(2, int(root_pol.get("max_depth") or conf.ai("flat_max_depth") or 6))

        children = _children(
            term,
            include_restricted=inc_rest,
            include_relations=inc_rel,
            preloaded_map=preloaded_map,
        )
        if not children:
            return

        cur_anc = anc_names + (str(term.name),)
        cur_attrs = inherited_attrs | _term_attrs(term)
        folder_bcrumb = format_breadcrumb_parts(cur_anc)
        parent_only_bcrumb = format_breadcrumb_parts(anc_names)
        parent_ctx = f" (путь иерархии: «{parent_only_bcrumb}»)" if parent_only_bcrumb else ""
        is_char_folder = (cur_attrs & ATTR_CHARACTERISTIC) != 0

        if term.semantic_rule == TermModel.XOR_RULE:
            leaf_pairs, deferred = _collect_choice_leaves(
                term,
                depth_left=max(1, max_flat_depth - depth),
                include_restricted=inc_rest,
                include_relations=inc_rel,
                include_scalar=inc_scal,
                inherited_attrs=inherited_attrs,
                parent_is_xor=True,
            )
            if len(leaf_pairs) >= 2:
                max_opts = int(root_pol.get("max_choice_options") or conf.ai("max_choice_options") or 6)
                eff_pairs = leaf_pairs
                if state_doc_stems and len(leaf_pairs) > max_opts:
                    desc_map = {c.pk: describe_term(c, prefix=rp) for rp, c in leaf_pairs}
                    disc_map = compute_discriminative_slot_stems(desc_map)
                    if any(len(state_doc_stems & disc_map[c.pk]) > 0 for _rp, c in leaf_pairs):
                        eff_pairs = sorted(
                            leaf_pairs,
                            key=lambda pair: (-len(state_doc_stems & disc_map[pair[1].pk]), pair[1].pk),
                        )[:max_opts]
                key = f"t{term.pk}"
                criteria = {
                    (c.slug or f"t{c.pk}"): describe_term(c, prefix=rel_pfx)
                    for rel_pfx, c in eff_pairs
                }
                q_text = (
                    f"Выбери наиболее подходящее значение характеристики «{term.name}»{parent_ctx}"
                    if is_char_folder
                    else f"Выбери наиболее подходящий вариант для раздела «{term.name}»{parent_ctx}"
                )
                questions[key] = Question("choice", q_text, criteria)
                slots[key] = TermSlot(
                    key=key,
                    kind="choice",
                    term_ids={(c.slug or f"t{c.pk}"): c.pk for _rp, c in eff_pairs},
                    names={c.pk: c.name for _rp, c in eff_pairs},
                    slugs={c.pk: c.slug for _rp, c in eff_pairs},
                    descriptions={
                        c.pk: describe_term(c, prefix=rp)
                        for rp, c in eff_pairs
                    },
                    root_slug=root_slug,
                )
                for def_folder, def_rel, def_attrs in deferred:
                    add_folder(def_folder, depth + len(def_rel) + 1, root_pol, root_slug, cur_anc + def_rel, def_attrs)
                return

        if root_pol.get("multi_choice_or") and term.semantic_rule == TermModel.OR_RULE:
            leaf_pairs, deferred = _collect_choice_leaves(
                term,
                depth_left=max(1, max_flat_depth - depth),
                include_restricted=inc_rest,
                include_relations=inc_rel,
                include_scalar=inc_scal,
                inherited_attrs=inherited_attrs,
                parent_is_xor=False,
            )
            if len(leaf_pairs) >= 3:
                max_opts = int(root_pol.get("max_choice_options") or conf.ai("max_choice_options") or 6)
                eff_pairs = leaf_pairs
                if state_doc_stems and len(leaf_pairs) > max_opts:
                    desc_map = {c.pk: describe_term(c, prefix=rp) for rp, c in leaf_pairs}
                    disc_map = compute_discriminative_slot_stems(desc_map)
                    if any(len(state_doc_stems & disc_map[c.pk]) > 0 for _rp, c in leaf_pairs):
                        eff_pairs = sorted(
                            leaf_pairs,
                            key=lambda pair: (-len(state_doc_stems & disc_map[pair[1].pk]), pair[1].pk),
                        )[:max_opts]
                key = f"tm{term.pk}"
                criteria = {
                    (c.slug or f"t{c.pk}"): compact_criterion(c, prefix=rel_pfx)
                    for rel_pfx, c in eff_pairs
                }
                q_text = (
                    f"Какие значения характеристики «{term.name}»{parent_ctx} лучше всего соответствуют рассматриваемому описанию?"
                    if is_char_folder
                    else f"Какие категории раздела «{term.name}»{parent_ctx} лучше всего соответствуют рассматриваемому описанию?"
                )
                questions[key] = Question("choice", q_text, criteria)
                slots[key] = TermSlot(
                    key=key,
                    kind="choice_multi",
                    term_ids={(c.slug or f"t{c.pk}"): c.pk for _rp, c in eff_pairs},
                    names={c.pk: c.name for _rp, c in eff_pairs},
                    slugs={c.pk: c.slug for _rp, c in eff_pairs},
                    descriptions={
                        c.pk: describe_term(c, prefix=rp)
                        for rp, c in eff_pairs
                    },
                    allow_empty=bool(root_pol.get("allow_empty", False)),
                    root_slug=root_slug,
                )
                for def_folder, def_rel, def_attrs in deferred:
                    add_folder(def_folder, depth + len(def_rel) + 1, root_pol, root_slug, cur_anc + def_rel, def_attrs)
                return

        if root_pol.get("polarity_mode") == "clinical_assertion":
            leaf_pairs, deferred = _collect_choice_leaves(
                term,
                depth_left=max(1, max_flat_depth - depth),
                include_restricted=inc_rest,
                include_relations=inc_rel,
                include_scalar=inc_scal,
                inherited_attrs=inherited_attrs,
                parent_is_xor=False,
            )
            leaves = [c for _rp, c in leaf_pairs] or children
            bcrumbs_map = {
                c.pk: format_breadcrumb_parts(cur_anc + (tuple(rp.split(" › ")) if rp else ()))
                for rp, c in leaf_pairs
            }
            for ch in leaves:
                bcrumbs_map.setdefault(ch.pk, folder_bcrumb or str(term.name))
            neg_map = _resolve_paired_negation_terms(
                leaves,
                root_pol.get("negation_root"),
                pair_resolver_ref=root_pol.get("negation_pair_resolver"),
            )
            p_qs, p_sl = compile_polarity_questions(
                leaves[: max(1, budget - len(questions))],
                negation_map=neg_map,
                breadcrumbs=bcrumbs_map,
                root_slug=root_slug,
            )
            questions.update(p_qs)
            slots.update(p_sl)
            for def_folder, def_rel, def_attrs in deferred:
                add_folder(def_folder, depth + len(def_rel) + 1, root_pol, root_slug, cur_anc + def_rel, def_attrs)
            return

        for child in children:
            if len(questions) >= budget:
                break
            grand = (
                _children(
                    child,
                    include_restricted=inc_rest,
                    include_relations=inc_rel,
                    preloaded_map=preloaded_map,
                )
                if depth < max_flat_depth
                else []
            )
            if grand:
                add_folder(child, depth + 1, root_pol, root_slug, cur_anc, cur_attrs)
                continue
            if _is_scalar_characteristic_key(
                child,
                has_children=False,
                inherited_attrs=cur_attrs,
                include_scalar=inc_scal,
            ):
                continue
            key = f"t{child.pk}"
            path_ctx = f" (путь иерархии: «{folder_bcrumb}»)" if folder_bcrumb else f" (раздел «{term.name}»)"
            eff_child_attrs = cur_attrs | _term_attrs(child)
            if (eff_child_attrs & ATTR_MARK) != 0:
                prompt = f"Применима ли к объекту метка (особенность) «{describe_term(child)}»{path_ctx}?"
            elif (eff_child_attrs & ATTR_CHARACTERISTIC) != 0:
                prompt = f"Соответствует ли объекту значение характеристики «{describe_term(child)}»{path_ctx}?"
            else:
                prompt = f"Относится ли объект к категории «{describe_term(child)}»{path_ctx}?"
            questions[key] = Question("noul", prompt)
            slots[key] = TermSlot(
                key=key,
                kind="noul",
                term_ids={"yes": child.pk},
                names={child.pk: child.name},
                slugs={child.pk: child.slug},
                descriptions={child.pk: describe_term(child, breadcrumb=folder_bcrumb)},
                root_slug=root_slug,
            )

    pre_anc_by_root = build_ancestor_breadcrumbs(roots_list)
    root_parent_ids = {int(r.parent_id) for r in roots_list if getattr(r, "parent_id", None)}
    parent_attrs_map = (
        {
            int(pid): int(attrs or 0)
            for pid, attrs in _term_model().objects.filter(pk__in=root_parent_ids).values_list("pk", "attributes")
        }
        if root_parent_ids
        else {}
    )
    for root in roots_list:
        pol = get_root_policy(root)
        pre_parts = tuple(pre_anc_by_root[int(root.pk)].split(" › ")) if int(root.pk) in pre_anc_by_root else ()
        pre_attrs = parent_attrs_map.get(int(root.parent_id), 0) if getattr(root, "parent_id", None) else 0
        add_folder(root, 1, pol, str(getattr(root, "slug", "") or ""), pre_parts, pre_attrs)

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
            chosen = ans.choice or (max(probs, key=lambda k: probs[k]) if probs else "not_applicable")
            base_conf = float(ans.confidence or 0.0)
            p_present = float(probs["present"]) if probs.get("present") is not None else (base_conf if chosen == "present" else 0.0)
            p_absent = float(probs["absent"]) if probs.get("absent") is not None else (base_conf if chosen == "absent" else 0.0)
            p_family = float(probs["family_or_history"]) if probs.get("family_or_history") is not None else (base_conf if chosen == "family_or_history" else 0.0)
            pos_tid = slot.term_ids["present"]
            pos_slug = (slot.slugs or {}).get(pos_tid, "")
            pos_name = slot.names.get(pos_tid, pos_slug)

            if chosen == "present" and p_present >= min_conf:
                suggestions.append({
                    "term_id": pos_tid,
                    "slug": pos_slug,
                    "name": pos_name,
                    "confidence": round(p_present, 3),
                    "neural_p": round(p_present, 4),
                    "lexical_prior": 0.0,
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
                "neural_p": round(prob, 4),
                "lexical_prior": 0.0,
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
            is_stub = (result.backend or "") == "stub"
            slot_desc_map = {
                tid: (slot.descriptions or {}).get(tid, slot.names.get(tid, ""))
                for tid in slot.term_ids.values()
            }
            disc_stems_by_tid = compute_discriminative_slot_stems(slot_desc_map)
            overlap_by_tid: dict[int, tuple[int, float]] = {}
            for _opt_key, tid in slot.term_ids.items():
                c_stems = disc_stems_by_tid.get(tid, set())
                ov = len(doc_stems & c_stems) if (doc_stems and c_stems) else 0
                cv = ov / max(3, min(5, len(c_stems))) if c_stems else 0.0
                overlap_by_tid[tid] = (ov, cv)
            max_slot_overlap = max((ov for ov, _ in overlap_by_tid.values()), default=0)

            for opt_key, tid in slot.term_ids.items():
                p_raw = float(probs.get(opt_key, 0.0))
                tslug = (slot.slugs or {}).get(tid, opt_key)
                overlap, cov = overlap_by_tid[tid]
                neural_rel = (p_raw / p_max) if p_max > 0 else 0.0
                neural_ok = is_stub or p_raw >= uniform_p * 0.85 or neural_rel >= 0.22

                if slot.allow_empty:
                    score = 0.28 * (neural_rel ** 0.5) + (0.38 * min(1.0, cov) if neural_ok else 0.06 * min(1.0, cov))
                    if p_raw == p_max and p_raw >= max(0.46, uniform_p * 2.0) and (overlap >= 1 or p_raw >= 0.62):
                        score = max(score, min(0.95, 0.66 + 0.28 * p_raw))
                    elif p_raw >= uniform_p * 1.5 and overlap >= 2:
                        score = max(score, min(0.92, 0.56 + 0.32 * neural_rel))
                    elif neural_ok and overlap >= 2:
                        score = max(score, min(0.88, 0.48 + 0.10 * overlap + 0.16 * (neural_rel ** 0.5)))
                else:
                    score = 0.38 * (neural_rel ** 0.5) + (0.42 * min(1.0, cov) if neural_ok else 0.08 * min(1.0, cov))
                    if p_raw == p_max and p_raw >= uniform_p * 1.6 and (overlap >= 1 or max_slot_overlap == 0 or p_raw >= 0.45):
                        score = max(score, min(0.97, 0.68 + 0.28 * p_raw))
                    elif p_raw >= uniform_p * 1.5 and overlap >= 1:
                        score = max(score, min(0.92, 0.54 + 0.35 * neural_rel))
                    elif neural_ok and overlap >= 2:
                        score = max(score, min(0.89, 0.48 + 0.10 * overlap + 0.18 * (neural_rel ** 0.5)))
                    elif overlap >= 1 and neural_rel >= 0.55:
                        score = max(score, min(0.86, 0.52 + 0.24 * neural_rel))

                score_clamped = round(min(0.98, max(0.01, score)), 3)
                suggestions.append({
                    "term_id": tid,
                    "slug": tslug,
                    "name": slot.names[tid],
                    "confidence": score_clamped,
                    "neural_p": round(p_raw, 4),
                    "lexical_prior": round(min(1.0, cov), 3),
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
                "neural_p": round(raw_noul, 4),
                "lexical_prior": 0.0,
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
    """Keep the most specific accepted MPTT descendants (honouring `exact_match`) & prevent ancestor exclusion when a child is positive."""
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
    exact_flag = int(getattr(getattr(TermModel, "system_flags", None), "exact_match", SYSTEM_FLAG_EXACT_MATCH) or SYSTEM_FLAG_EXACT_MATCH)
    bounds: dict[int, tuple[int, int, int, int]] = {
        int(tid): (int(tree_id), int(lft), int(rght), int(sflags or 0))
        for tid, tree_id, lft, rght, sflags in TermModel.objects.filter(pk__in=lookup_ids).values_list(
            "id", "tree_id", "lft", "rght", "system_flags"
        )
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
            t_tree, t_lft, t_rght, t_sflags = bounds[int(tid)]
            # Never supersede an ancestor carrying `exact_match` (it matches strictly itself in DataMarts/filters)
            if (t_sflags & exact_flag) == 0:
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
            p_tree, p_lft, p_rght, _p_sflags = bounds[p_id]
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
    inc_rel = bool(pol.get("include_relations", False))
    inc_scal = bool(pol.get("include_scalar_characteristics", False))
    branch_thr = float(pol.get("branch_threshold") or 0.42)
    min_conf = float(min_confidence if min_confidence is not None else (conf.ai("min_confidence") or 0.52))
    beam_width = max(1, int(pol.get("beam_width") or 4))
    max_depth = max(1, int(pol.get("max_depth") or 5))
    root_slug = str(getattr(root, "slug", "") or "")

    span_est = max(0, (int(getattr(root, "rght", 2) or 2) - int(getattr(root, "lft", 1) or 1) - 1) // 2)
    cascade_preloaded = (
        _preload_children_map([root], max_depth_offset=max_depth)
        if span_est <= 16384
        else None
    )

    frontier = _children(
        root,
        include_restricted=inc_rest,
        include_relations=inc_rel,
        preloaded_map=cascade_preloaded,
    )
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

    root_anc_map = build_ancestor_breadcrumbs([root])
    base_parts = tuple(root_anc_map[int(root.pk)].split(" › ")) if int(root.pk) in root_anc_map else ()
    root_chain = base_parts + (str(root.name),)
    root_attrs = _term_attrs(root)

    total_ms = 0.0
    total_questions = 0
    waves_run = 0
    last_backend = ""
    last_model = ""
    candidate_winners: dict[int, tuple[Any, float, str]] = {}
    ancestor_parts_by_id: dict[int, tuple[str, ...]] = {int(c.pk): root_chain for c in frontier}
    inherited_attrs_by_id: dict[int, int] = {int(c.pk): root_attrs for c in frontier}

    for depth in range(1, max_depth + 1):
        if not frontier:
            break
        # Pre-check which frontier nodes have children (0 SQL queries if subtree was preloaded, 1 batch query otherwise)
        f_ids = [int(n.pk) for n in frontier[:48]]
        if cascade_preloaded is not None and all(fid in cascade_preloaded for fid in f_ids):
            has_kids_ids = {fid for fid in f_ids if cascade_preloaded.get(fid)}
        else:
            has_kids_ids = set(
                TermModel.objects.filter(parent_id__in=f_ids, active=True)
                .values_list("parent_id", flat=True)
                .distinct()
            )
        eval_frontier = [
            n
            for n in frontier[:48]
            if not _is_scalar_characteristic_key(
                n,
                has_children=(int(n.pk) in has_kids_ids),
                inherited_attrs=inherited_attrs_by_id.get(int(n.pk), root_attrs),
                include_scalar=inc_scal,
            )
        ]
        if not eval_frontier:
            break

        waves_run += 1
        wave_qs: dict[str, Question] = {}
        node_by_qkey: dict[str, Any] = {}
        for node in eval_frontier:
            nid = int(node.pk)
            qkey = f"cas_d{depth}_t{nid}"
            bcrumb = format_breadcrumb_parts(ancestor_parts_by_id.get(nid, root_chain)) or str(root.name)
            eff_attrs = inherited_attrs_by_id.get(nid, root_attrs) | _term_attrs(node)
            if (eff_attrs & ATTR_MARK) != 0 and nid not in has_kids_ids:
                ins = f"Применима ли к рассматриваемому объекту метка (особенность) «{describe_term(node)}» (ветвь иерархии: «{bcrumb}»)?"
            elif (eff_attrs & ATTR_CHARACTERISTIC) != 0 and nid not in has_kids_ids:
                ins = f"Соответствует ли рассматриваемому объекту значение характеристики «{describe_term(node)}» (ветвь иерархии: «{bcrumb}»)?"
            else:
                ins = (
                    f"Затрагивает ли описание раздел или признак «{describe_term(node)}» "
                    f"(ветвь иерархии: «{bcrumb}»)? Учитывай как наличие, так и явное отрицание признака."
                )
            wave_qs[qkey] = Question(type="noul", instructions=ins)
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

        active_by_id = {int(n.pk): n for _, n in active_nodes}
        kids_by_parent: dict[int, list[Any]] = {}
        if cascade_preloaded is not None and all(aid in cascade_preloaded for aid in active_by_id):
            for pid, par_node in active_by_id.items():
                for ch in _children(
                    par_node,
                    include_restricted=inc_rest,
                    include_relations=inc_rel,
                    preloaded_map=cascade_preloaded,
                ):
                    kids_by_parent.setdefault(pid, []).append(ch)
                    ancestor_parts_by_id[int(ch.pk)] = ancestor_parts_by_id.get(pid, root_chain) + (str(par_node.name),)
                    inherited_attrs_by_id[int(ch.pk)] = inherited_attrs_by_id.get(pid, root_attrs) | _term_attrs(par_node)
        else:
            children_qs = TermModel.objects.filter(parent_id__in=list(active_by_id), active=True)
            if not inc_rest:
                children_qs = children_qs.exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
            for ch in children_qs.order_by("lft"):
                if not inc_rel and _is_pure_relation_term(ch):
                    continue
                pid = int(ch.parent_id)
                kids_by_parent.setdefault(pid, []).append(ch)
                par_node = active_by_id[pid]
                ancestor_parts_by_id[int(ch.pk)] = ancestor_parts_by_id.get(pid, root_chain) + (str(par_node.name),)
                inherited_attrs_by_id[int(ch.pk)] = inherited_attrs_by_id.get(pid, root_attrs) | _term_attrs(par_node)

        next_frontier: list[Any] = []
        for prob, node in active_nodes:
            nid = int(node.pk)
            kids = kids_by_parent.get(nid, [])
            bcrumb = format_breadcrumb_parts(ancestor_parts_by_id.get(nid, root_chain)) or str(root.name)
            if not kids or depth == max_depth:
                candidate_winners[nid] = (node, prob, bcrumb)
            else:
                # Retain intermediate node as fallback in case all children stay below leaf threshold
                if prob >= min_conf:
                    candidate_winners[nid] = (node, prob, bcrumb)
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
    include_relations: bool = False,
    include_scalar_characteristics: bool = False,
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

    all_nodes = list(qs.order_by("lft"))
    attrs_by_id: dict[int, int] = {int(root.pk): _term_attrs(root)}
    for n in all_nodes:
        attrs_by_id[int(n.pk)] = _term_attrs(n)

    scored: list[tuple[float, Any]] = []
    for term in all_nodes:
        if not include_relations and _is_pure_relation_term(term):
            continue
        is_leaf = (int(term.rght) - int(term.lft)) == 1
        par_attrs = attrs_by_id.get(int(term.parent_id), 0) if term.parent_id else 0
        if _is_scalar_characteristic_key(
            term,
            has_children=not is_leaf,
            inherited_attrs=par_attrs,
            include_scalar=include_scalar_characteristics,
        ):
            continue
        t_stems = domain_stems(f"{term.name or ''} {term.slug or ''} {term.description or ''}")
        if not t_stems:
            continue
        ov = len(q_stems & t_stems)
        if ov <= 0:
            continue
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
    include_relations: bool = False,
    include_scalar_characteristics: bool = False,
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

    parent_ids = {int(t.parent_id) for t in terms_out if getattr(t, "parent_id", None)}
    parent_attrs_map = (
        {int(pid): int(a or 0) for pid, a in TermModel.objects.filter(pk__in=parent_ids).values_list("id", "attributes")}
        if parent_ids
        else {}
    )

    deduped: list[Any] = []
    seen: set[int] = set()
    for t in terms_out:
        tid = int(t.pk)
        if tid in seen:
            continue
        if not include_relations and _is_pure_relation_term(t):
            continue
        is_leaf = (int(getattr(t, "rght", 2)) - int(getattr(t, "lft", 1))) == 1
        par_attrs = parent_attrs_map.get(int(t.parent_id), 0) if getattr(t, "parent_id", None) else 0
        if _is_scalar_characteristic_key(
            t,
            has_children=not is_leaf,
            inherited_attrs=par_attrs,
            include_scalar=include_scalar_characteristics,
        ):
            continue
        seen.add(tid)
        deduped.append(t)
        if len(deduped) >= limit:
            break

    missing_bcrumb_terms = [t for t in deduped if int(t.pk) not in breadcrumbs]
    if missing_bcrumb_terms:
        resolved_bcrumbs = build_ancestor_breadcrumbs(missing_bcrumb_terms)
        for t in missing_bcrumb_terms:
            tid = int(t.pk)
            if tid in resolved_bcrumbs:
                breadcrumbs[tid] = resolved_bcrumbs[tid]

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
    inc_rel = bool(pol.get("include_relations", False))
    inc_scal = bool(pol.get("include_scalar_characteristics", False))
    root_slug = str(getattr(root, "slug", "") or "")

    recall_fn = conf.resolve_callable(pol.get("recall_provider"))
    if recall_fn is not None:
        raw_recalled = recall_fn(state, root, limit=limit)
    else:
        raw_recalled = default_term_lexical_recall(
            state,
            root,
            limit=limit,
            include_restricted=inc_rest,
            include_relations=inc_rel,
            include_scalar_characteristics=inc_scal,
        )

    candidates, breadcrumbs = _coerce_recalled_candidates(
        raw_recalled,
        root=root,
        limit=limit,
        include_relations=inc_rel,
        include_scalar_characteristics=inc_scal,
    )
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
            tid = int(t.pk)
            qkey = f"hyb_t{tid}"
            bcrumb = breadcrumbs.get(tid, str(root.name))
            target_txt = describe_term(t)
            full_desc = describe_term(t, breadcrumb=bcrumb)
            path_ctx = f" (ветвь иерархии: «{bcrumb}»)" if bcrumb else ""
            t_attrs = _term_attrs(t)
            if (t_attrs & ATTR_MARK) != 0:
                ins = f"Применима ли к рассматриваемому объекту метка (особенность) «{target_txt}»{path_ctx}?"
            elif (t_attrs & ATTR_CHARACTERISTIC) != 0:
                ins = f"Соответствует ли рассматриваемому объекту значение характеристики «{target_txt}»{path_ctx}?"
            else:
                ins = f"Подтверждается ли категория или признак «{target_txt}»{path_ctx} в представленном описании?"
            qs[qkey] = Question(type="noul", instructions=ins)
            slots[qkey] = TermSlot(
                key=qkey,
                kind="noul",
                term_ids={"yes": tid},
                names={tid: t.name},
                slugs={tid: t.slug},
                descriptions={tid: full_desc},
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
            state=state,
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
