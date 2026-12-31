"""
Hybrid semantic similarity and routing engine for ``django-edw``:
- ``BaseEntityQuerySet.semantic_similar(...)``
- ``GET /edw/api/entities/similar/`` & ``/edw/api/data-marts/<pk>/entities/similar/``

Combines hard boolean DataMart / ``semantic_filter`` / ``NOT`` scoping with
Information-Content (IC) weighted MPTT/DAG similarity (Tversky-IC + Lin MICA +
independent ``AND``-axis coverage + ``XOR`` / polarity conflict penalties) over a
two-phase PostgreSQL ``Index Only Scan`` pipeline on ``(term_id, entity_id)``.
"""

from collections import defaultdict
import math
import time
import uuid

from django.core.cache import cache
from django.db import connections
from django.db.models import Exists, OuterRef
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import NotFound, ValidationError

from edw import settings as edw_settings
from edw.models.term import TermModel
from edw.rest.analytics import (
    _compile_entity_pk_subquery,
    _count_distinct_entities,
    _is_exact_match,
    _parse_bool,
    _parse_int,
    authorized_active_terms,
    resolve_authorized_term,
)

try:
    import edw_accel as _edw_accel
except ImportError:
    _edw_accel = None

_RUST_DIR_NAMES = {
    0: 'same',
    1: 'broader',
    2: 'narrower',
    3: 'sideways',
}


def has_rust_accelerator():
    """Return ``True`` when the optional native ``edw_accel`` Rust extension is available."""
    return _edw_accel is not None


TERM_IC_GEN_CACHE_KEY = 'edw:term_ic:gen:v1'
DEFAULT_DATE_ROOT_SLUGS = frozenset({
    'added-year',
    'added-month',
    'added-day',
    'added-weekday',
})
MODE_THETA = {
    'similarity': 0.75,
    'routing': 1.0,
    'symmetric': 0.50,
}

# Process-local memo keyed by (db_alias, redis_gen_token, hook_sig, beta_key)
# -> (expires_at_monotonic, TermICTable). Invalidated across all workers via
# TERM_IC_GEN_CACHE_KEY whenever terms or entity-term tags change.
_LOCAL_IC_TABLES = {}


def _parse_float(raw, default, min_value, max_value, param_name):
    if raw in (None, ''):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise ValidationError({param_name: _('Must be a number.')})
    if math.isnan(val) or math.isinf(val) or val < min_value or val > max_value:
        raise ValidationError({
            param_name: _('Must be between %(min)s and %(max)s.') % {
                'min': min_value,
                'max': max_value,
            }
        })
    return val


def _get_ic_gen_token(timeout=86400):
    token = cache.get(TERM_IC_GEN_CACHE_KEY)
    if not token:
        token = uuid.uuid4().hex
        cache.set(TERM_IC_GEN_CACHE_KEY, token, timeout)
    return str(token)


def clear_term_ic_cache():
    """Invalidate cached ``TermICTable`` snapshots across threads and workers."""
    _LOCAL_IC_TABLES.clear()
    try:
        cache.set(TERM_IC_GEN_CACHE_KEY, uuid.uuid4().hex, 86400)
    except Exception:
        cache.delete(TERM_IC_GEN_CACHE_KEY)


def _get_materialized_relation_model():
    try:
        from edw.models.related import EntityRelationModel

        return EntityRelationModel.materialized
    except Exception:
        return None


def _resolve_relation_term_refs(db_alias='default'):
    raw = edw_settings.get_rest_setting('similarity_relation_terms')
    if raw is None:
        raw = edw_settings.get_semantic_similarity_setting('relation_terms')
    if not raw:
        return ()
    if callable(raw):
        try:
            raw = raw(db_alias=db_alias)
        except TypeError:
            raw = raw()
    elif isinstance(raw, str):
        s_val = raw.strip()
        if not s_val:
            return ()
        if '.' in s_val and ',' not in s_val and '/' not in s_val:
            try:
                loaded = import_string(s_val)
            except Exception:
                loaded = None
            if callable(loaded):
                try:
                    raw = loaded(db_alias=db_alias)
                except TypeError:
                    raw = loaded()
            else:
                raw = [s_val]
        else:
            raw = [tok.strip() for tok in s_val.split(',') if tok.strip()]
    if not raw:
        return ()
    out = []
    for item in raw:
        if item is None or item == '':
            continue
        if hasattr(item, 'pk'):
            out.append(int(item.pk))
        elif isinstance(item, int):
            out.append(int(item))
        else:
            s_tok = str(item).strip()
            if s_tok.isdigit():
                out.append(int(s_tok))
            elif s_tok:
                out.append(s_tok)
    return tuple(out)


class TermICTable:
    """
    In-memory snapshot of active ``TermModel`` topology and propagated corpus
    Information Content ``IC(t)`` for one database alias.
    """

    def __init__(self, db_alias='default'):
        from edw.models.entity import EntityModel

        self.db_alias = db_alias
        beta = float(edw_settings.get_semantic_similarity_setting('structural_depth_beta', 0.35))
        self.beta = beta

        opts = TermModel._mptt_meta
        tree_attr = opts.tree_id_attr
        left_attr = opts.left_attr
        right_attr = opts.right_attr
        level_attr = opts.level_attr

        rows = list(
            TermModel.objects.using(db_alias)
            .filter(active=True)
            .order_by(tree_attr, left_attr)
            .values(
                'id',
                'parent_id',
                'slug',
                'path',
                'name',
                'semantic_rule',
                'system_flags',
                tree_attr,
                left_attr,
                right_attr,
                level_attr,
            )
        )

        exact_bit = int(TermModel.system_flags.exact_match)
        entity_root_slug = EntityModel.materialized.__name__.lower()
        technical_root_slugs = set(DEFAULT_DATE_ROOT_SLUGS)
        technical_root_slugs.add(entity_root_slug)
        technical_root_slugs.add('entity')

        self.parent_id = {}
        self.slug = {}
        self.path = {}
        self.name = {}
        self.semantic_rule = {}
        self.is_exact_match = {}
        self.tree_id = {}
        self.lft = {}
        self.rght = {}
        self.level = {}
        self.children = defaultdict(list)
        self.by_tree = defaultdict(list)

        for r in rows:
            tid = int(r['id'])
            pid = int(r['parent_id']) if r['parent_id'] is not None else None
            flags_val = int(r['system_flags'] or 0)
            t_tree = int(r[tree_attr])
            t_lft = int(r[left_attr])
            t_rght = int(r[right_attr])
            t_lvl = int(r[level_attr])

            self.parent_id[tid] = pid
            self.slug[tid] = r['slug']
            self.path[tid] = r['path']
            self.name[tid] = r['name']
            self.semantic_rule[tid] = int(r['semantic_rule'])
            self.is_exact_match[tid] = bool(flags_val & exact_bit)
            self.tree_id[tid] = t_tree
            self.lft[tid] = t_lft
            self.rght[tid] = t_rght
            self.level[tid] = t_lvl
            self.children[pid].append(tid)
            self.by_tree[t_tree].append(tid)

        all_tids = list(self.slug.keys())
        all_tid_set = set(all_tids)

        # Corpus size N and direct entity_terms frequencies raw_df(t)
        total_entities = int(EntityModel.objects.using(db_alias).filter(active=True).count())
        self.total_entities = total_entities

        terms_field = EntityModel._meta.get_field('terms')
        through = terms_field.remote_field.through
        entity_fk = terms_field.m2m_field_name()
        term_fk = terms_field.m2m_reverse_field_name()

        conn = connections[db_alias]
        qn = conn.ops.quote_name
        through_table = qn(through._meta.db_table)
        entity_col = qn(through._meta.get_field(entity_fk).column)
        term_col = qn(through._meta.get_field(term_fk).column)

        raw_df = defaultdict(int)
        if all_tid_set:
            with conn.cursor() as cursor:
                # Django M2M through tables enforce UNIQUE(entity_id, term_id), so COUNT(entity_col)
                # enables a direct PostgreSQL Index Only Scan on (term_id, entity_id) without sorting.
                cursor.execute(
                    "SELECT {term_col}, COUNT({entity_col}) "
                    "FROM {through_table} GROUP BY {term_col}".format(
                        term_col=term_col,
                        entity_col=entity_col,
                        through_table=through_table,
                    )
                )
                for tid_val, cnt_val in cursor.fetchall():
                    if tid_val is not None and int(tid_val) in all_tid_set:
                        raw_df[int(tid_val)] = int(cnt_val)
        self.raw_df = dict(raw_df)

        # Build MPTT root-to-node chain, axis_id, and default technical mask
        self.mptt_chain = {}
        self.root_id = {}
        self.axis_id = {}
        self.is_default_technical = {}

        # Rows are ordered by (tree_id, lft), so parents always precede children
        for tid in all_tids:
            pid = self.parent_id[tid]
            if pid is None or pid not in self.mptt_chain:
                chain = (tid,)
            else:
                chain = self.mptt_chain[pid] + (tid,)
            self.mptt_chain[tid] = chain
            root_tid = chain[0]
            self.root_id[tid] = root_tid
            self.is_default_technical[tid] = self.slug[root_tid] in technical_root_slugs

            # Walk down from root while container is AND_RULE to identify independent facet axis
            ax = root_tid
            for idx, anc_tid in enumerate(chain[:-1]):
                if self.semantic_rule[anc_tid] == TermModel.AND_RULE:
                    ax = chain[idx + 1]
                else:
                    break
            self.axis_id[tid] = ax

        # Optional multi-parent DAG ancestor closure hook (e.g. GoGen HPO 3,621 multi-parent nodes)
        extra_dag_ancestors = {}
        closure_hook = edw_settings.resolve_rest_callable('similarity_ancestor_closure')
        if closure_hook is not None and all_tids:
            hook_res = closure_hook(all_tids, db_alias=db_alias) or {}
            for k, vals in hook_res.items():
                kt = int(k)
                if kt in all_tid_set and vals:
                    extra_dag_ancestors[kt] = {int(v) for v in vals if int(v) in all_tid_set}

        # Semantic ancestor closure Anc+(t) and reverse secondary-DAG children index
        self.ancestors_inclusive = {}
        self.extra_dag_descendants = defaultdict(list)
        for tid in all_tids:
            if self.is_exact_match[tid]:
                mptt_anc = {tid}
                anc = {tid}
                if tid in extra_dag_ancestors:
                    anc |= extra_dag_ancestors[tid]
            else:
                mptt_anc = {
                    a for a in self.mptt_chain[tid]
                    if a == tid or not self.is_exact_match[a]
                }
                anc = set(mptt_anc)
                if tid in extra_dag_ancestors:
                    anc |= extra_dag_ancestors[tid]
            self.ancestors_inclusive[tid] = frozenset(anc)
            for extra_anc in (anc - mptt_anc):
                self.extra_dag_descendants[extra_anc].append(tid)

        # Propagate corpus frequencies bottom-up so unmaterialized MPTT folders
        # never receive inverted df(parent) < df(child), while materialized DAG
        # folders keep their exact distinct entity count without double counting.
        prop_df = {tid: raw_df.get(tid, 0) for tid in all_tids}
        n_cap = max(total_entities, max(prop_df.values()) if prop_df else 0)

        by_reverse_depth = sorted(all_tids, key=lambda t: (-self.level[t], -self.lft[t]))
        for tid in by_reverse_depth:
            if self.is_exact_match[tid]:
                continue
            ch_ids = [c for c in self.children.get(tid, ()) if not self.is_exact_match[c]]
            if not ch_ids:
                continue
            max_child = max(prop_df[c] for c in ch_ids)
            sum_children = sum(prop_df[c] for c in ch_ids)
            own_raw = raw_df.get(tid, 0)
            if self.semantic_rule[tid] == TermModel.XOR_RULE:
                est = max(own_raw, sum_children)
            elif own_raw >= max_child:
                est = own_raw
            else:
                est = own_raw + sum_children
            if n_cap > 0:
                est = min(n_cap, est)
            if est > prop_df[tid]:
                prop_df[tid] = est

        # Enforce DAG monotonicity across any multi-parent closure edges
        for tid in by_reverse_depth:
            t_df = prop_df[tid]
            if t_df <= 0:
                continue
            for anc_id in self.ancestors_inclusive[tid]:
                if anc_id != tid and not self.is_exact_match[anc_id] and prop_df[anc_id] < t_df:
                    prop_df[anc_id] = t_df

        self.propagated_df = prop_df
        self.is_unmaterialized_subtree = {
            tid: (not self.is_exact_match[tid]) and (
                raw_df.get(tid, 0) < prop_df[tid]
                or (n_cap == 0 and bool(self.children.get(tid)))
            )
            for tid in all_tids
        }
        self.subtree_size = {
            tid: max(0, (self.rght[tid] - self.lft[tid] - 1) // 2) + len(self.extra_dag_descendants.get(tid, ()))
            for tid in all_tids
        }

        # Compute hybrid IC(t):
        #   IC(t) = ln((N_eff + 1) / (df(t) + 1)) + beta * ln(1 + level(t))
        # Roots covering the whole corpus (level == 0 and df == N_eff) have IC == 0.0.
        n_eff = max(total_entities, max(prop_df.values()) if prop_df else 0)
        self.effective_corpus_size = n_eff
        self.ic = {}
        self.mica_rank = {}
        for tid in all_tids:
            lvl = self.level[tid]
            df_val = min(n_eff, prop_df[tid])
            corpus_ic = math.log((n_eff + 1.0) / (df_val + 1.0)) if n_eff > 0 else 0.0
            depth_ic = beta * math.log(1.0 + lvl) if lvl > 0 else 0.0
            ic_val = corpus_ic + depth_ic
            self.ic[tid] = ic_val
            self.mica_rank[tid] = (round(ic_val, 12), lvl, tid)

        # Optional semantic EntityRelation virtual leaf nodes (e.g. diagnosed-disease -> Disease)
        self.rel_term_ids = ()
        self.rel_pair_to_vid = {}
        self.vid_to_rel_pair = {}
        self.rel_parent_tids = {}
        self.rel_table_meta = None

        rel_refs = _resolve_relation_term_refs(db_alias=db_alias)
        if rel_refs and all_tid_set:
            int_refs = {x for x in rel_refs if isinstance(x, int)}
            str_refs = {x for x in rel_refs if isinstance(x, str)}
            matched_rel_tids = sorted([
                tid for tid in all_tids
                if tid in int_refs or self.slug[tid] in str_refs or self.path[tid] in str_refs
            ])
            rel_cls = _get_materialized_relation_model()
            if matched_rel_tids and rel_cls is not None:
                self.rel_term_ids = tuple(matched_rel_tids)
                rel_table = qn(rel_cls._meta.db_table)
                rel_term_col = qn(rel_cls._meta.get_field('term').column)
                rel_from_col = qn(rel_cls._meta.get_field('from_entity').column)
                rel_to_col = qn(rel_cls._meta.get_field('to_entity').column)
                self.rel_table_meta = (rel_table, rel_term_col, rel_from_col, rel_to_col)

                rel_ph = ', '.join(['%s'] * len(matched_rel_tids))
                raw_rel_rows = []
                with conn.cursor() as cursor:
                    cursor.execute(
                        "SELECT {rel_term_col}, {rel_to_col}, COUNT(DISTINCT {rel_from_col}) "
                        "FROM {rel_table} "
                        "WHERE {rel_term_col} IN ({rel_ph}) "
                        "GROUP BY {rel_term_col}, {rel_to_col} "
                        "ORDER BY {rel_term_col} ASC, {rel_to_col} ASC".format(
                            rel_term_col=rel_term_col,
                            rel_to_col=rel_to_col,
                            rel_from_col=rel_from_col,
                            rel_table=rel_table,
                            rel_ph=rel_ph,
                        ),
                        matched_rel_tids,
                    )
                    for r_tid, r_to_eid, r_cnt in cursor.fetchall():
                        if r_tid is not None and r_to_eid is not None:
                            raw_rel_rows.append((int(r_tid), int(r_to_eid), int(r_cnt)))

                if raw_rel_rows:
                    cand_target_eids = sorted({r[1] for r in raw_rel_rows})
                    active_targets = set(
                        EntityModel.objects.using(db_alias)
                        .filter(pk__in=cand_target_eids, active=True)
                        .values_list('pk', flat=True)
                    )
                    raw_rel_rows = [r for r in raw_rel_rows if r[1] in active_targets]

                if raw_rel_rows:
                    active_target_list = sorted({r[1] for r in raw_rel_rows})
                    t_ph = ', '.join(['%s'] * len(active_target_list))
                    target_terms_map = defaultdict(list)
                    with conn.cursor() as cursor:
                        cursor.execute(
                            "SELECT {entity_col}, {term_col} FROM {through_table} "
                            "WHERE {entity_col} IN ({t_ph})".format(
                                entity_col=entity_col,
                                term_col=term_col,
                                through_table=through_table,
                                t_ph=t_ph,
                            ),
                            active_target_list,
                        )
                        for teid_val, ttid_val in cursor.fetchall():
                            ttid_int = int(ttid_val)
                            if ttid_int in all_tid_set:
                                target_terms_map[int(teid_val)].append(ttid_int)

                    custom_labels = {}
                    label_hook = edw_settings.resolve_rest_callable('similarity_relation_target_labels')
                    if label_hook is not None:
                        try:
                            hook_out = label_hook(active_target_list, db_alias=db_alias) or {}
                        except TypeError:
                            hook_out = label_hook(active_target_list) or {}
                        for k_eid, lbl_val in hook_out.items():
                            if lbl_val:
                                custom_labels[int(k_eid)] = str(lbl_val)

                    missing_label_eids = [eid for eid in active_target_list if eid not in custom_labels]
                    fallback_names = {}
                    if missing_label_eids:
                        for ent_obj in EntityModel.objects.using(db_alias).filter(pk__in=missing_label_eids):
                            real_ent = ent_obj.get_real_instance() if hasattr(ent_obj, 'get_real_instance') else ent_obj
                            fallback_names[int(ent_obj.pk)] = str(getattr(real_ent, 'entity_name', ent_obj.pk))

                    for v_offset, (rel_tid, target_eid, rel_df) in enumerate(raw_rel_rows, 1):
                        v_id = -int(v_offset)
                        raw_parents = []
                        for p_tid in target_terms_map.get(target_eid, ()):
                            if self.is_default_technical.get(p_tid, False):
                                continue
                            if self.is_exact_match.get(p_tid, False):
                                continue
                            if any(
                                self.semantic_rule.get(anc) == TermModel.XOR_RULE
                                for anc in self.mptt_chain.get(p_tid, ())
                            ):
                                continue
                            raw_parents.append(p_tid)
                        parent_tids = reduce_most_specific_terms(raw_parents, self)

                        self.rel_pair_to_vid[(rel_tid, target_eid)] = v_id
                        self.vid_to_rel_pair[v_id] = (rel_tid, target_eid)
                        self.rel_parent_tids[v_id] = tuple(parent_tids)
                        self.slug[v_id] = '{}:{}'.format(self.slug[rel_tid], target_eid)
                        self.path[v_id] = '{}/{}'.format(self.path[rel_tid], target_eid)
                        if target_eid in custom_labels:
                            self.name[v_id] = custom_labels[target_eid]
                        else:
                            t_lbl = fallback_names.get(target_eid, '#{}'.format(target_eid))
                            self.name[v_id] = '{}: {}'.format(self.name[rel_tid], t_lbl)
                        self.semantic_rule[v_id] = TermModel.OR_RULE
                        self.is_exact_match[v_id] = False
                        self.is_default_technical[v_id] = False
                        self.is_unmaterialized_subtree[v_id] = False
                        self.subtree_size[v_id] = 0
                        self.raw_df[v_id] = rel_df
                        self.propagated_df[v_id] = rel_df

                        if parent_tids:
                            primary_p = parent_tids[0]
                            self.parent_id[v_id] = primary_p
                            self.mptt_chain[v_id] = self.mptt_chain[primary_p] + (v_id,)
                            self.root_id[v_id] = self.root_id[primary_p]
                            # All virtual targets of one relation term (e.g. diagnosed-disease)
                            # belong to the same semantic relation axis regardless of which
                            # multi-parent taxonomic folder happened to have the highest IC.
                            self.axis_id[v_id] = rel_tid
                            self.tree_id[v_id] = self.tree_id[primary_p]
                            self.lft[v_id] = self.lft[primary_p]
                            self.rght[v_id] = self.rght[primary_p]
                            self.level[v_id] = max(self.level[p] for p in parent_tids) + 1
                            anc_union = {v_id}
                            for p in parent_tids:
                                anc_union |= set(self.ancestors_inclusive[p])
                                self.extra_dag_descendants[p].append(v_id)
                                self.subtree_size[p] = self.subtree_size.get(p, 0) + 1
                            self.ancestors_inclusive[v_id] = frozenset(anc_union)
                        else:
                            self.parent_id[v_id] = None
                            self.mptt_chain[v_id] = (v_id,)
                            self.root_id[v_id] = rel_tid
                            self.axis_id[v_id] = rel_tid
                            self.tree_id[v_id] = self.tree_id.get(rel_tid, 0)
                            self.lft[v_id] = self.lft.get(rel_tid, 0)
                            self.rght[v_id] = self.rght.get(rel_tid, 0)
                            self.level[v_id] = self.level.get(rel_tid, 0) + 1
                            self.ancestors_inclusive[v_id] = frozenset({v_id})

                        df_val = min(n_eff, rel_df)
                        corpus_ic = math.log((n_eff + 1.0) / (df_val + 1.0)) if n_eff > 0 else 0.0
                        depth_ic = beta * math.log(1.0 + self.level[v_id])
                        v_ic = corpus_ic + depth_ic
                        if parent_tids:
                            max_parent_ic = max(self.ic.get(p, 0.0) for p in parent_tids)
                            if v_ic <= max_parent_ic:
                                v_ic = max_parent_ic + 0.15
                        self.ic[v_id] = v_ic
                        self.mica_rank[v_id] = (round(v_ic, 12), self.level[v_id], v_id)

    def active_descendants(self, tid, auth_term_ids=None, limit=None):
        """Return active MPTT + secondary-DAG descendants of ``tid`` (excluding ``tid`` itself)."""
        if tid not in self.tree_id or self.is_exact_match.get(tid, False):
            return []
        t_tree = self.tree_id[tid]
        lo = self.lft[tid]
        hi = self.rght[tid]
        out = []
        seen = set()
        if hi - lo > 1:
            for cand in self.by_tree.get(t_tree, ()):
                c_lft = self.lft[cand]
                if c_lft <= lo:
                    continue
                if c_lft >= hi:
                    break
                if auth_term_ids is not None and cand not in auth_term_ids:
                    continue
                out.append(cand)
                seen.add(cand)
                if limit is not None and len(out) >= limit:
                    return out
        for extra_cand in self.extra_dag_descendants.get(tid, ()):
            if extra_cand in seen:
                continue
            if auth_term_ids is not None and extra_cand not in auth_term_ids:
                continue
            out.append(extra_cand)
            seen.add(extra_cand)
            if limit is not None and len(out) >= limit:
                break
        return out

    def get_rust_index(self):
        """Lazily build and cache the immutable native ``edw_accel.TermICIndex`` for this snapshot."""
        if _edw_accel is None:
            return None
        idx = getattr(self, '_rust_index', None)
        if idx is not None:
            return idx
        tids = list(self.ic.keys())
        xor_rule = TermModel.XOR_RULE
        idx = _edw_accel.TermICIndex(
            tids,
            [float(self.ic[t]) for t in tids],
            [float(round(self.ic[t], 12)) for t in tids],
            [int(self.level.get(t, 0)) for t in tids],
            [int(self.tree_id.get(t, 0)) for t in tids],
            [int(self.lft.get(t, 0)) for t in tids],
            [int(self.axis_id.get(t, 0)) for t in tids],
            [bool(self.semantic_rule.get(t) == xor_rule) for t in tids],
            [list(self.ancestors_inclusive.get(t, ())) for t in tids],
        )
        self._rust_index = idx
        return idx


def get_term_ic_table(db_alias='default'):
    """Return cached ``TermICTable`` for ``db_alias``."""
    ttl = int(edw_settings.get_semantic_similarity_setting('ic_cache_timeout', 300))
    beta = round(float(edw_settings.get_semantic_similarity_setting('structural_depth_beta', 0.35)), 6)
    hook_raw = edw_settings.get_rest_setting('similarity_ancestor_closure')
    rel_raw = edw_settings.get_rest_setting('similarity_relation_terms')
    rel_lbl_raw = edw_settings.get_rest_setting('similarity_relation_target_labels')
    hook_sig = (
        repr(hook_raw) if hook_raw is not None else 'mptt',
        repr(rel_raw),
        repr(rel_lbl_raw),
    )
    gen_token = _get_ic_gen_token(timeout=max(ttl * 4, 3600))
    cache_key = (db_alias, gen_token, hook_sig, beta)

    now = time.monotonic()
    cached_entry = _LOCAL_IC_TABLES.get(cache_key)
    if cached_entry is not None and cached_entry[0] > now:
        return cached_entry[1]

    table = TermICTable(db_alias=db_alias)
    if ttl > 0:
        # Bound process-local dict size so transient override_settings keys cannot leak
        if len(_LOCAL_IC_TABLES) >= 16:
            _LOCAL_IC_TABLES.clear()
        _LOCAL_IC_TABLES[cache_key] = (now + ttl, table)
    return table


def reduce_most_specific_terms(term_ids, ic_table):
    """
    Deduplicate ancestor terms when a more specific descendant is present in
    ``term_ids``, returning deterministically ordered slot term IDs.
    """
    valid = [int(t) for t in term_ids if int(t) in ic_table.ic]
    if not valid:
        return []
    unique_ids = sorted(set(valid))
    if len(unique_ids) == 1:
        return unique_ids

    redundant = set()
    for tid in unique_ids:
        for anc in ic_table.ancestors_inclusive[tid]:
            if anc != tid:
                redundant.add(anc)

    reduced = [tid for tid in unique_ids if tid not in redundant]
    reduced.sort(
        key=lambda t: (
            -round(ic_table.ic[t], 12),
            ic_table.tree_id[t],
            ic_table.lft[t],
            t,
        )
    )
    return reduced


def _pair_similarity_and_mica(q_tid, c_tid, ic_table, mode, routing_decay, auth_term_ids=None, q_anc_pre=None, rel_decay=None):
    """
    Compute ``(similarity_ratio, direction, mica_tid)`` between query slot
    ``q_tid`` and candidate term ``c_tid``:
    - ``direction`` in ``('same', 'broader', 'narrower', 'sideways')``;
    - returns ``(0.0, None, None)`` when common ancestor has ``IC <= 0`` or splits
      across an ``XOR_RULE`` parent (mutually exclusive alternatives).
    """
    if q_tid == c_tid:
        return 1.0, 'same', q_tid

    q_anc_raw = ic_table.ancestors_inclusive.get(q_tid, frozenset())
    q_anc = q_anc_pre if q_anc_pre is not None else q_anc_raw
    c_anc = ic_table.ancestors_inclusive.get(c_tid, frozenset())
    common = q_anc & c_anc
    if q_anc_pre is None and auth_term_ids is not None and common:
        common = frozenset(a for a in common if a in auth_term_ids)
    if not common:
        return 0.0, None, None

    mica_rank_map = getattr(ic_table, 'mica_rank', None)
    if mica_rank_map is not None:
        mica_tid = max(common, key=mica_rank_map.__getitem__)
    else:
        mica_tid = max(
            common,
            key=lambda a: (round(ic_table.ic.get(a, 0.0), 12), ic_table.level.get(a, 0), a),
        )
    ic_mica = ic_table.ic.get(mica_tid, 0.0)
    ic_q = ic_table.ic.get(q_tid, 0.0)
    ic_c = ic_table.ic.get(c_tid, 0.0)
    if ic_mica <= 0.0 or (ic_q + ic_c) <= 0.0:
        return 0.0, None, None

    if c_tid in q_anc_raw:
        # Candidate term is a broader generalizing ancestor of query slot
        direction = 'broader'
        if mode == 'routing':
            delta_lvl = max(0, ic_table.level.get(q_tid, 0) - ic_table.level.get(c_tid, 0))
            ratio = (ic_c / ic_q if ic_q > 0 else 0.0) * (routing_decay ** delta_lvl)
        else:
            ratio = (2.0 * ic_c) / (ic_q + ic_c)
        return min(1.0, max(0.0, ratio)), direction, c_tid

    if q_tid in c_anc:
        # Candidate term is a narrower subtype of query slot
        direction = 'narrower'
        lin = (2.0 * ic_q) / (ic_q + ic_c)
        if mode == 'routing':
            ratio = max(lin, routing_decay)
        else:
            ratio = lin
        return min(1.0, max(0.0, ratio)), direction, q_tid

    # Sideways cousin / sibling via MICA: never assign positive similarity across an XOR split!
    if ic_table.semantic_rule.get(mica_tid) == TermModel.XOR_RULE:
        return 0.0, None, None

    lin = (2.0 * ic_mica) / (ic_q + ic_c)
    if q_tid < 0 and c_tid < 0:
        # Two distinct EntityRelation targets (e.g. different specific diagnoses in the same
        # broader DiseaseGroup) share only group-level affinity, not nosological identity.
        if rel_decay is None:
            rel_decay = float(edw_settings.get_semantic_similarity_setting('relation_sideways_decay', 0.55))
        lin *= rel_decay
    if mode == 'routing':
        ratio = routing_decay * lin
    else:
        ratio = lin
    return min(1.0, max(0.0, ratio)), 'sideways', mica_tid


def _build_conflict_groups(raw_source_term_ids, slot_term_ids, slot_weights, ic_table, auth_term_ids, request=None, view=None):
    """
    Build conflict groups from:
    1. ``XOR_RULE`` folders: any sibling branch under an ``XOR_RULE`` parent of a
       query slot conflicts with that slot's ``XOR`` choice.
    2. Optional ``EDW_REST['similarity_conflict_terms']`` hook (e.g. ``hpo`` vs
       ``hpo-excluded`` polarity conflicts in clinical profiles).
    """
    groups = {}

    for q_tid in slot_term_ids:
        w_q = slot_weights.get(q_tid, ic_table.ic.get(q_tid, 1.0))
        chain = ic_table.mptt_chain.get(q_tid, (q_tid,))
        for idx in range(1, len(chain)):
            parent_tid = chain[idx - 1]
            chosen_branch_tid = chain[idx]
            if ic_table.semantic_rule.get(parent_tid) != TermModel.XOR_RULE:
                continue
            g_key = 'xor:{}'.format(parent_tid)
            entry = groups.get(g_key)
            if entry is None:
                sibling_conflict_ids = set()
                for sib_tid in ic_table.children.get(parent_tid, ()):
                    if sib_tid == chosen_branch_tid:
                        continue
                    if auth_term_ids is not None and sib_tid not in auth_term_ids:
                        continue
                    sibling_conflict_ids.add(sib_tid)
                    sibling_conflict_ids.update(
                        ic_table.active_descendants(sib_tid, auth_term_ids=auth_term_ids)
                    )
                if not sibling_conflict_ids:
                    continue
                entry = {
                    'group_key': g_key,
                    'conflicting_term_ids': sibling_conflict_ids,
                    'weight': float(w_q),
                    'label': '{}: ≠ {}'.format(
                        ic_table.name.get(parent_tid, ic_table.slug.get(parent_tid, str(parent_tid))),
                        ic_table.name.get(chosen_branch_tid, ic_table.slug.get(chosen_branch_tid, '')),
                    ),
                }
                groups[g_key] = entry
            else:
                entry['weight'] = max(entry['weight'], float(w_q))

    conflict_hook = edw_settings.resolve_rest_callable('similarity_conflict_terms')
    if conflict_hook is not None:
        custom_items = conflict_hook(
            set(raw_source_term_ids),
            list(slot_term_ids),
            request=request,
            view=view,
        ) or ()
        for idx, item in enumerate(custom_items):
            c_ids = {
                int(t) for t in (item.get('conflicting_term_ids') or ())
                if int(t) in ic_table.ic and (auth_term_ids is None or int(t) in auth_term_ids)
            }
            if not c_ids:
                continue
            g_key = str(item.get('group_key') or 'custom:{}'.format(idx))
            raw_w = item.get('weight')
            if raw_w is None:
                ref_tid = item.get('reference_term_id')
                if ref_tid is not None and int(ref_tid) in ic_table.ic:
                    raw_w = ic_table.ic[int(ref_tid)]
                else:
                    raw_w = max((ic_table.ic.get(t, 1.0) for t in c_ids), default=1.0)
            groups[g_key] = {
                'group_key': g_key,
                'conflicting_term_ids': c_ids,
                'weight': max(0.1, float(raw_w)),
                'label': str(item.get('label') or g_key),
            }

    return [groups[k] for k in sorted(groups.keys())]


def _expand_sql_phase1_weights(slots, ic_table, auth_term_ids, mode, cfg):
    """
    Build ``[(term_id, slot_idx, axis_id, weighted_score), ...]`` for Phase 1 SQL
    CTE ``Index Only Scan`` on ``(term_id, entity_id)``.
    """
    min_ratio = float(cfg['min_match_ratio'])
    routing_decay = float(cfg['routing_ancestor_decay'])
    max_desc = int(cfg['max_descendant_expansion'])
    max_sib = int(cfg['max_sibling_expansion'])
    max_total = int(cfg['max_sql_expanded_terms'])

    per_term_slot = {}

    def record(tid, s_idx, ax_id, w_val):
        key = (int(tid), int(s_idx))
        prev = per_term_slot.get(key)
        if prev is None or w_val > prev[1]:
            per_term_slot[key] = (int(ax_id), float(w_val))

    for s_idx, q_tid, ax_id, w_i in slots:
        # 1. Exact slot term
        record(q_tid, s_idx, ax_id, w_i)

        # 2. Ancestors (handles both unmaterialized broader competence in Jinn AND
        #    materialized DAG common ancestors / LCA in GoGen HPO without cousin blowup)
        for anc_tid in ic_table.ancestors_inclusive.get(q_tid, ()):
            if anc_tid == q_tid:
                continue
            if auth_term_ids is not None and anc_tid not in auth_term_ids:
                continue
            ratio, _dir, _mica = _pair_similarity_and_mica(
                q_tid, anc_tid, ic_table, mode, routing_decay, auth_term_ids=auth_term_ids
            )
            if ratio >= min_ratio:
                record(anc_tid, s_idx, ax_id, w_i * ratio)

        # 3. Downward specialization for unmaterialized non-leaf query terms (and parent groups of virtual relations)
        has_virtual_kids = any(d < 0 for d in ic_table.extra_dag_descendants.get(q_tid, ()))
        if not ic_table.is_exact_match.get(q_tid, False) and (
            ic_table.is_unmaterialized_subtree.get(q_tid, False)
            or ic_table.raw_df.get(q_tid, 0) == 0
            or has_virtual_kids
        ):
            for desc_tid in ic_table.active_descendants(q_tid, auth_term_ids=auth_term_ids, limit=max_desc):
                ratio, _dir, _mica = _pair_similarity_and_mica(
                    q_tid, desc_tid, ic_table, mode, routing_decay, auth_term_ids=auth_term_ids
                )
                if ratio >= min_ratio:
                    record(desc_tid, s_idx, ax_id, w_i * ratio)

        # 4. Bounded sibling expansion ONLY under immediate unmaterialized non-XOR parents (or virtual relation groups)
        immediate_parents = set()
        mptt_pid = ic_table.parent_id.get(q_tid)
        if mptt_pid is not None:
            immediate_parents.add(mptt_pid)
        for anc_tid in ic_table.ancestors_inclusive.get(q_tid, ()):
            if anc_tid != q_tid and q_tid in ic_table.extra_dag_descendants.get(anc_tid, ()):
                immediate_parents.add(anc_tid)

        for anc_tid in immediate_parents:
            if auth_term_ids is not None and anc_tid not in auth_term_ids:
                continue
            if ic_table.semantic_rule.get(anc_tid) == TermModel.XOR_RULE:
                continue
            anc_has_virtual = q_tid < 0 and any(d < 0 for d in ic_table.extra_dag_descendants.get(anc_tid, ()))
            if not ic_table.is_unmaterialized_subtree.get(anc_tid, False) and not anc_has_virtual:
                continue
            if ic_table.ic.get(anc_tid, 0.0) <= 0.0:
                continue
            if ic_table.subtree_size.get(anc_tid, 0) > max_sib:
                continue
            for cousin_tid in ic_table.active_descendants(anc_tid, auth_term_ids=auth_term_ids, limit=max_sib):
                if (cousin_tid, s_idx) in per_term_slot:
                    continue
                ratio, _dir, _mica = _pair_similarity_and_mica(
                    q_tid, cousin_tid, ic_table, mode, routing_decay, auth_term_ids=auth_term_ids
                )
                if ratio >= min_ratio:
                    record(cousin_tid, s_idx, ax_id, w_i * ratio)

    rows = [
        (tid, s_idx, ax_id, w_val)
        for (tid, s_idx), (ax_id, w_val) in per_term_slot.items()
    ]

    # WAND / MaxScore index-posting budget on large corpora (>= 10,000 entities):
    # avoid scanning ultra-common posting lists in Phase 1 while Phase 2 still
    # evaluates 100% of query slots and ancestors accurately on the candidate pool.
    max_postings = int(cfg.get('phase1_max_postings', 45000))
    if ic_table.effective_corpus_size >= 10000 and max_postings > 0 and rows:
        by_tid = defaultdict(list)
        for r in rows:
            by_tid[r[0]].append(r)
        exact_slot_tids = {q_tid for _s_idx, q_tid, _ax, _w in slots}
        exact_sorted = sorted(
            [t for t in exact_slot_tids if t in by_tid],
            key=lambda t: (ic_table.raw_df.get(t, 0), t),
        )
        admitted_tids = set()
        used_postings = 0
        for must_tid in exact_sorted[:min(3, len(exact_sorted))]:
            admitted_tids.add(must_tid)
            used_postings += ic_table.raw_df.get(must_tid, 0)

        ranked_tids = sorted(
            [t for t in by_tid.keys() if t not in admitted_tids],
            key=lambda t: (
                0 if t in exact_slot_tids else 1,
                -round(max(x[3] for x in by_tid[t]) / math.log2(3.0 + ic_table.raw_df.get(t, 0)), 12),
                t,
            ),
        )
        for tid in ranked_tids:
            df_cost = ic_table.raw_df.get(tid, 0)
            if df_cost == 0 or (used_postings + df_cost) <= max_postings:
                admitted_tids.add(tid)
                used_postings += df_cost

        rows = [r for r in rows if r[0] in admitted_tids]

    rows.sort(key=lambda r: (-round(r[3], 12), r[0], r[1]))
    if len(rows) > max_total:
        # Ensure every query slot keeps at least its exact term before truncating tail ancestors
        must_keep = []
        must_keys = set()
        for s_idx, q_tid, _ax_id, _w_i in slots:
            key = (q_tid, s_idx)
            if key in per_term_slot:
                ax_id, w_val = per_term_slot[key]
                must_keep.append((q_tid, s_idx, ax_id, w_val))
                must_keys.add(key)
        rest = [r for r in rows if (r[0], r[1]) not in must_keys]
        rows = (must_keep + rest)[:max(max_total, len(must_keep))]
    return rows


def _build_phase1_query(
    conn,
    through_table,
    entity_col,
    term_col,
    phase1_rows,
    entity_sql,
    entity_params,
    is_sliced,
    pool_size,
    small_scope_ids=None,
    ic_table=None,
):
    """
    Build the Phase-1 SQL query & bound parameters:
    - Small scope on PostgreSQL (``small_scope_ids`` provided, e.g. ``doctors-clinical-profiles``
      or narrow boolean cohort): scans ``UNIQUE(entity_id, term_id)`` directly on ``<= K`` IDs.
    - Large / dense scope on PostgreSQL (``not is_sliced``): materializes descending ``ranked_agg``
      and filters lazily top-down via ``CROSS JOIN LATERAL (... LIMIT 1) ... LIMIT pool_size`` so
      only the top ~100 candidates probe ``entity_sql`` instead of all ~40,000 postings.
    - Portable SQLite / sliced fallback: standard ``WHERE agg.entity_id IN ({entity_sql})``.
    """
    term_rows = [r for r in phase1_rows if int(r[0]) > 0]
    rel_rows = []
    if ic_table is not None and ic_table.rel_table_meta is not None:
        for tid, s_idx, _ax_id, w_val in phase1_rows:
            t_int = int(tid)
            if t_int < 0 and t_int in ic_table.vid_to_rel_pair:
                r_tid, r_target_eid = ic_table.vid_to_rel_pair[t_int]
                rel_rows.append((int(r_tid), int(r_target_eid), int(s_idx), float(w_val)))

    if not rel_rows:
        values_placeholders = []
        values_params = []
        distinct_tids = []
        seen_tids = set()
        for idx, (tid, s_idx, _ax_id, w_val) in enumerate(term_rows):
            t_int = int(tid)
            if idx == 0:
                values_placeholders.append(
                    '(CAST(%s AS INTEGER), CAST(%s AS INTEGER), CAST(%s AS DOUBLE PRECISION))'
                )
            else:
                values_placeholders.append('(%s, %s, %s)')
            values_params.extend([t_int, int(s_idx), float(w_val)])
            if t_int not in seen_tids:
                seen_tids.add(t_int)
                distinct_tids.append(t_int)

        values_sql = ', '.join(values_placeholders)

        if conn.vendor == 'postgresql' and small_scope_ids is not None:
            sql = (
                "WITH weights(term_id, slot_id, w_score) AS ("
                "VALUES {values_sql}"
                "), "
                "per_slot AS ("
                "SELECT et.{entity_col} AS entity_id, "
                "w.slot_id AS slot_id, "
                "MAX(w.w_score) AS best_slot "
                "FROM {through_table} et "
                "INNER JOIN weights w ON w.term_id = et.{term_col} "
                "WHERE et.{entity_col} = ANY(%s) "
                "AND et.{term_col} = ANY(%s) "
                "GROUP BY et.{entity_col}, w.slot_id"
                ") "
                "SELECT ps.entity_id "
                "FROM per_slot ps "
                "GROUP BY ps.entity_id "
                "ORDER BY SUM(ps.best_slot) DESC, COUNT(*) DESC, ps.entity_id ASC "
                "LIMIT %s"
            ).format(
                values_sql=values_sql,
                entity_col=entity_col,
                through_table=through_table,
                term_col=term_col,
            )
            params = values_params + [list(small_scope_ids), distinct_tids, int(pool_size)]
            return sql, params

        if conn.vendor == 'postgresql' and not is_sliced:
            sql = (
                "WITH weights(term_id, slot_id, w_score) AS ("
                "VALUES {values_sql}"
                "), "
                "per_slot AS ("
                "SELECT et.{entity_col} AS entity_id, "
                "w.slot_id AS slot_id, "
                "MAX(w.w_score) AS best_slot "
                "FROM {through_table} et "
                "INNER JOIN weights w ON w.term_id = et.{term_col} "
                "WHERE et.{term_col} = ANY(%s) "
                "GROUP BY et.{entity_col}, w.slot_id"
                "), "
                "ranked_agg AS MATERIALIZED ("
                "SELECT ps.entity_id AS entity_id, "
                "SUM(ps.best_slot) AS matched_weight, "
                "COUNT(*) AS matched_slots "
                "FROM per_slot ps "
                "GROUP BY ps.entity_id "
                "ORDER BY matched_weight DESC, matched_slots DESC, ps.entity_id ASC"
                ") "
                "SELECT r.entity_id "
                "FROM ranked_agg r "
                "CROSS JOIN LATERAL ("
                "SELECT 1 FROM ({entity_sql}) AS s(scoped_id) "
                "WHERE s.scoped_id = r.entity_id "
                "LIMIT 1"
                ") ok "
                "LIMIT %s"
            ).format(
                values_sql=values_sql,
                entity_col=entity_col,
                through_table=through_table,
                term_col=term_col,
                entity_sql=entity_sql,
            )
            params = values_params + [distinct_tids] + list(entity_params) + [int(pool_size)]
            return sql, params

        tid_in_placeholders = ', '.join(['%s'] * len(distinct_tids))
        sql = (
            "WITH weights(term_id, slot_id, w_score) AS ("
            "VALUES {values_sql}"
            "), "
            "per_slot AS ("
            "SELECT et.{entity_col} AS entity_id, "
            "w.slot_id AS slot_id, "
            "MAX(w.w_score) AS best_slot "
            "FROM {through_table} et "
            "INNER JOIN weights w ON w.term_id = et.{term_col} "
            "WHERE et.{term_col} IN ({tid_in_sql}) "
            "GROUP BY et.{entity_col}, w.slot_id"
            "), "
            "agg AS ("
            "SELECT ps.entity_id AS entity_id, "
            "SUM(ps.best_slot) AS matched_weight, "
            "COUNT(*) AS matched_slots "
            "FROM per_slot ps "
            "GROUP BY ps.entity_id"
            ") "
            "SELECT agg.entity_id "
            "FROM agg "
            "WHERE agg.entity_id IN ({entity_sql}) "
            "ORDER BY agg.matched_weight DESC, agg.matched_slots DESC, agg.entity_id ASC "
            "LIMIT %s"
        ).format(
            values_sql=values_sql,
            entity_col=entity_col,
            through_table=through_table,
            term_col=term_col,
            tid_in_sql=tid_in_placeholders,
            entity_sql=entity_sql,
        )
        params = values_params + distinct_tids + list(entity_params) + [int(pool_size)]
        return sql, params

    # Combined entity_terms + EntityRelation Phase 1 SQL when virtual relation slots are active
    rel_table, rel_term_col, rel_from_col, rel_to_col = ic_table.rel_table_meta
    cte_defs = []
    cte_params = []
    union_branches = []
    branch_params = []
    is_pg = (conn.vendor == 'postgresql')

    if term_rows:
        t_ph_list = []
        distinct_tids = []
        seen_tids = set()
        for idx, (tid, s_idx, _ax_id, w_val) in enumerate(term_rows):
            t_int = int(tid)
            if idx == 0:
                t_ph_list.append(
                    '(CAST(%s AS INTEGER), CAST(%s AS INTEGER), CAST(%s AS DOUBLE PRECISION))'
                )
            else:
                t_ph_list.append('(%s, %s, %s)')
            cte_params.extend([t_int, int(s_idx), float(w_val)])
            if t_int not in seen_tids:
                seen_tids.add(t_int)
                distinct_tids.append(t_int)
        cte_defs.append("weights(term_id, slot_id, w_score) AS (VALUES {})".format(', '.join(t_ph_list)))
        if is_pg and small_scope_ids is not None:
            union_branches.append(
                "SELECT et.{entity_col} AS entity_id, w.slot_id AS slot_id, w.w_score AS w_score "
                "FROM {through_table} et "
                "INNER JOIN weights w ON w.term_id = et.{term_col} "
                "WHERE et.{entity_col} = ANY(%s) AND et.{term_col} = ANY(%s)".format(
                    entity_col=entity_col, through_table=through_table, term_col=term_col,
                )
            )
            branch_params.extend([list(small_scope_ids), distinct_tids])
        elif is_pg:
            union_branches.append(
                "SELECT et.{entity_col} AS entity_id, w.slot_id AS slot_id, w.w_score AS w_score "
                "FROM {through_table} et "
                "INNER JOIN weights w ON w.term_id = et.{term_col} "
                "WHERE et.{term_col} = ANY(%s)".format(
                    entity_col=entity_col, through_table=through_table, term_col=term_col,
                )
            )
            branch_params.append(distinct_tids)
        else:
            in_ph = ', '.join(['%s'] * len(distinct_tids))
            union_branches.append(
                "SELECT et.{entity_col} AS entity_id, w.slot_id AS slot_id, w.w_score AS w_score "
                "FROM {through_table} et "
                "INNER JOIN weights w ON w.term_id = et.{term_col} "
                "WHERE et.{term_col} IN ({in_ph})".format(
                    entity_col=entity_col, through_table=through_table, term_col=term_col, in_ph=in_ph,
                )
            )
            branch_params.extend(distinct_tids)

    r_ph_list = []
    distinct_rel_tids = sorted({r[0] for r in rel_rows})
    distinct_target_eids = sorted({r[1] for r in rel_rows})
    for idx, (r_tid, r_target_eid, s_idx, w_val) in enumerate(rel_rows):
        if idx == 0:
            r_ph_list.append(
                '(CAST(%s AS INTEGER), CAST(%s AS INTEGER), CAST(%s AS INTEGER), CAST(%s AS DOUBLE PRECISION))'
            )
        else:
            r_ph_list.append('(%s, %s, %s, %s)')
        cte_params.extend([int(r_tid), int(r_target_eid), int(s_idx), float(w_val)])
    cte_defs.append(
        "rel_weights(rel_term_id, target_id, slot_id, w_score) AS (VALUES {})".format(', '.join(r_ph_list))
    )
    if is_pg and small_scope_ids is not None:
        union_branches.append(
            "SELECT er.{rel_from_col} AS entity_id, rw.slot_id AS slot_id, rw.w_score AS w_score "
            "FROM {rel_table} er "
            "INNER JOIN rel_weights rw ON rw.rel_term_id = er.{rel_term_col} AND rw.target_id = er.{rel_to_col} "
            "WHERE er.{rel_from_col} = ANY(%s) AND er.{rel_term_col} = ANY(%s) AND er.{rel_to_col} = ANY(%s)".format(
                rel_from_col=rel_from_col,
                rel_table=rel_table,
                rel_term_col=rel_term_col,
                rel_to_col=rel_to_col,
            )
        )
        branch_params.extend([list(small_scope_ids), distinct_rel_tids, distinct_target_eids])
    elif is_pg:
        union_branches.append(
            "SELECT er.{rel_from_col} AS entity_id, rw.slot_id AS slot_id, rw.w_score AS w_score "
            "FROM {rel_table} er "
            "INNER JOIN rel_weights rw ON rw.rel_term_id = er.{rel_term_col} AND rw.target_id = er.{rel_to_col} "
            "WHERE er.{rel_term_col} = ANY(%s) AND er.{rel_to_col} = ANY(%s)".format(
                rel_from_col=rel_from_col,
                rel_table=rel_table,
                rel_term_col=rel_term_col,
                rel_to_col=rel_to_col,
            )
        )
        branch_params.extend([distinct_rel_tids, distinct_target_eids])
    else:
        rt_ph = ', '.join(['%s'] * len(distinct_rel_tids))
        te_ph = ', '.join(['%s'] * len(distinct_target_eids))
        union_branches.append(
            "SELECT er.{rel_from_col} AS entity_id, rw.slot_id AS slot_id, rw.w_score AS w_score "
            "FROM {rel_table} er "
            "INNER JOIN rel_weights rw ON rw.rel_term_id = er.{rel_term_col} AND rw.target_id = er.{rel_to_col} "
            "WHERE er.{rel_term_col} IN ({rt_ph}) AND er.{rel_to_col} IN ({te_ph})".format(
                rel_from_col=rel_from_col,
                rel_table=rel_table,
                rel_term_col=rel_term_col,
                rel_to_col=rel_to_col,
                rt_ph=rt_ph,
                te_ph=te_ph,
            )
        )
        branch_params.extend(distinct_rel_tids)
        branch_params.extend(distinct_target_eids)

    cte_prefix = ', '.join(cte_defs)
    union_sql = ' UNION ALL '.join(union_branches)
    base_params = cte_params + branch_params

    if is_pg and small_scope_ids is not None:
        sql = (
            "WITH {cte_prefix}, "
            "per_slot AS ("
            "SELECT raw_ps.entity_id, raw_ps.slot_id, MAX(raw_ps.w_score) AS best_slot "
            "FROM ({union_sql}) raw_ps "
            "GROUP BY raw_ps.entity_id, raw_ps.slot_id"
            ") "
            "SELECT ps.entity_id "
            "FROM per_slot ps "
            "GROUP BY ps.entity_id "
            "ORDER BY SUM(ps.best_slot) DESC, COUNT(*) DESC, ps.entity_id ASC "
            "LIMIT %s"
        ).format(cte_prefix=cte_prefix, union_sql=union_sql)
        return sql, base_params + [int(pool_size)]

    if is_pg and not is_sliced:
        sql = (
            "WITH {cte_prefix}, "
            "per_slot AS ("
            "SELECT raw_ps.entity_id, raw_ps.slot_id, MAX(raw_ps.w_score) AS best_slot "
            "FROM ({union_sql}) raw_ps "
            "GROUP BY raw_ps.entity_id, raw_ps.slot_id"
            "), "
            "ranked_agg AS MATERIALIZED ("
            "SELECT ps.entity_id AS entity_id, "
            "SUM(ps.best_slot) AS matched_weight, "
            "COUNT(*) AS matched_slots "
            "FROM per_slot ps "
            "GROUP BY ps.entity_id "
            "ORDER BY matched_weight DESC, matched_slots DESC, ps.entity_id ASC"
            ") "
            "SELECT r.entity_id "
            "FROM ranked_agg r "
            "CROSS JOIN LATERAL ("
            "SELECT 1 FROM ({entity_sql}) AS s(scoped_id) "
            "WHERE s.scoped_id = r.entity_id "
            "LIMIT 1"
            ") ok "
            "LIMIT %s"
        ).format(cte_prefix=cte_prefix, union_sql=union_sql, entity_sql=entity_sql)
        return sql, base_params + list(entity_params) + [int(pool_size)]

    sql = (
        "WITH {cte_prefix}, "
        "per_slot AS ("
        "SELECT raw_ps.entity_id, raw_ps.slot_id, MAX(raw_ps.w_score) AS best_slot "
        "FROM ({union_sql}) raw_ps "
        "GROUP BY raw_ps.entity_id, raw_ps.slot_id"
        "), "
        "agg AS ("
        "SELECT ps.entity_id AS entity_id, "
        "SUM(ps.best_slot) AS matched_weight, "
        "COUNT(*) AS matched_slots "
        "FROM per_slot ps "
        "GROUP BY ps.entity_id"
        ") "
        "SELECT agg.entity_id "
        "FROM agg "
        "WHERE agg.entity_id IN ({entity_sql}) "
        "ORDER BY agg.matched_weight DESC, agg.matched_slots DESC, agg.entity_id ASC "
        "LIMIT %s"
    ).format(cte_prefix=cte_prefix, union_sql=union_sql, entity_sql=entity_sql)
    return sql, base_params + list(entity_params) + [int(pool_size)]


def _run_phase1_candidate_pool(
    conn,
    through_table,
    entity_col,
    term_col,
    phase1_rows,
    entity_sql,
    entity_params,
    is_sliced,
    pool_size,
    cfg,
    ic_table=None,
):
    small_scope_ids = None
    if conn.vendor == 'postgresql' and not is_sliced:
        small_thresh = max(0, int(cfg.get('small_scope_threshold', 2048)))
        if small_thresh > 0:
            probe_sql = "SELECT s.scoped_id FROM ({entity_sql}) AS s(scoped_id) LIMIT %s".format(
                entity_sql=entity_sql
            )
            with conn.cursor() as cursor:
                cursor.execute(probe_sql, list(entity_params) + [small_thresh + 1])
                probed = [int(r[0]) for r in cursor.fetchall()]
            if not probed:
                return []
            if len(probed) <= small_thresh:
                small_scope_ids = probed

    phase1_sql, phase1_params = _build_phase1_query(
        conn=conn,
        through_table=through_table,
        entity_col=entity_col,
        term_col=term_col,
        phase1_rows=phase1_rows,
        entity_sql=entity_sql,
        entity_params=entity_params,
        is_sliced=is_sliced,
        pool_size=pool_size,
        small_scope_ids=small_scope_ids,
        ic_table=ic_table,
    )
    pool_ids = []
    with conn.cursor() as cursor:
        cursor.execute(phase1_sql, phase1_params)
        for row in cursor.fetchall():
            pool_ids.append(int(row[0]))
    return pool_ids


def _execute_similarity_pipeline(
    entities_qs,
    similar_to=None,
    like_terms=None,
    mode='similarity',
    strict_xor=False,
    min_score=None,
    limit=None,
    exclude_self=True,
    request=None,
    view=None,
    use_rust_accel=None,
):
    """Core two-phase semantic similarity & routing engine shared by ORM and REST."""
    from edw.models.entity import EntityModel

    cfg = edw_settings.get_semantic_similarity_settings()
    mode = str(mode or 'similarity').strip().lower()
    if mode not in MODE_THETA:
        raise ValidationError({
            'mode': _("Must be one of: 'similarity', 'routing', 'symmetric'.")
        })
    theta = MODE_THETA[mode]

    default_limit = int(cfg['default_limit'])
    max_limit = int(cfg['max_limit'])
    limit_val = _parse_int(limit, default=default_limit, min_value=1, max_value=max_limit, param_name='limit')
    min_score_val = _parse_float(
        min_score,
        default=float(cfg['default_min_score']),
        min_value=0.0,
        max_value=1.0,
        param_name='min_score',
    )
    strict_xor_val = _parse_bool(strict_xor, default=False, param_name='strict_xor')

    has_similar_to = similar_to not in (None, '')
    if isinstance(like_terms, str):
        like_tokens = [tok.strip() for tok in like_terms.split(',') if tok.strip()]
    elif like_terms is not None:
        like_tokens = [tok for tok in like_terms if tok not in (None, '')]
    else:
        like_tokens = []

    if not has_similar_to and not like_tokens:
        raise ValidationError({
            'similar_to': _("Provide 'similar_to' entity id and/or 'like_terms'.")
        })

    db_alias = entities_qs.db
    ic_table = get_term_ic_table(db_alias=db_alias)
    auth_terms_qs = authorized_active_terms(request=request, view=view).using(db_alias)

    term_filter_hook = edw_settings.get_rest_setting('term_queryset_filter')
    profile_filter_hook = edw_settings.get_rest_setting('similarity_profile_term_filter')
    can_memo_headless = request is None and view is None
    headless_sig = (term_filter_hook, profile_filter_hook)
    cached_headless = getattr(ic_table, '_headless_term_scope', None) if can_memo_headless else None

    if cached_headless is not None and cached_headless[2] == headless_sig:
        auth_term_ids = set(cached_headless[0])
        profile_term_ids = set(cached_headless[1])
    else:
        if term_filter_hook is not None:
            auth_term_ids = set(auth_terms_qs.values_list('pk', flat=True))
        else:
            auth_term_ids = {t for t in ic_table.ic.keys() if t > 0}

        # Relevant profile terms (excludes technical date mixins, polymorphic class wrappers,
        # and any project-specific operational status axes via similarity_profile_term_filter).
        non_tech_auth_ids = {tid for tid in auth_term_ids if not ic_table.is_default_technical.get(tid, False)}
        if profile_filter_hook is not None and non_tech_auth_ids:
            profile_qs = edw_settings.filter_rest_queryset(
                'similarity_profile_term_filter', auth_terms_qs, request=request, view=view
            )
            profile_term_ids = {
                tid for tid in profile_qs.values_list('pk', flat=True)
                if tid in non_tech_auth_ids
            }
        else:
            profile_term_ids = set(non_tech_auth_ids)

        if can_memo_headless:
            ic_table._headless_term_scope = (
                frozenset(auth_term_ids),
                frozenset(profile_term_ids),
                headless_sig,
            )

    active_rel_tids = ()
    if ic_table.rel_term_ids and ic_table.rel_table_meta is not None:
        active_rel_tids = tuple(rt for rt in ic_table.rel_term_ids if rt in auth_term_ids)
        if active_rel_tids:
            active_rel_set = set(active_rel_tids)
            for v_id, (r_tid, _t_eid) in ic_table.vid_to_rel_pair.items():
                if r_tid not in active_rel_set:
                    continue
                p_tids = ic_table.rel_parent_tids.get(v_id, ())
                if all(p in auth_term_ids for p in p_tids):
                    auth_term_ids.add(v_id)
                    if not p_tids or all(p in profile_term_ids for p in p_tids):
                        profile_term_ids.add(v_id)

    through, entity_fk, term_fk = entities_qs._terms_through()
    conn = connections[db_alias]
    qn = conn.ops.quote_name
    through_table = qn(through._meta.db_table)
    entity_col = qn(through._meta.get_field(entity_fk).column)
    term_col = qn(through._meta.get_field(term_fk).column)

    source_entity = None
    raw_source_term_ids = set()
    seed_term_ids = []

    if has_similar_to:
        if isinstance(similar_to, EntityModel) or hasattr(similar_to, 'pk'):
            source_pk = int(similar_to.pk)
        else:
            try:
                source_pk = int(str(similar_to).strip())
            except (TypeError, ValueError):
                raise ValidationError({'similar_to': _('Must be a positive integer.')})
            if source_pk <= 0:
                raise ValidationError({'similar_to': _('Must be a positive integer.')})

        source_qs = EntityModel.objects.using(db_alias).active()
        if edw_settings.get_rest_setting('similarity_source_queryset_filter') is not None:
            source_qs = edw_settings.filter_rest_queryset(
                'similarity_source_queryset_filter', source_qs, request=request, view=view
            )
        else:
            source_qs = edw_settings.filter_rest_queryset(
                'entity_queryset_filter', source_qs, request=request, view=view
            )
        source_entity = source_qs.filter(pk=source_pk).first()
        if source_entity is None:
            raise NotFound(_('Source entity not found or not accessible.'))

        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT {term_col} FROM {through_table} WHERE {entity_col} = %s".format(
                    term_col=term_col,
                    through_table=through_table,
                    entity_col=entity_col,
                ),
                [source_entity.pk],
            )
            for (tid_val,) in cursor.fetchall():
                tid_int = int(tid_val)
                if tid_int in auth_term_ids and tid_int in ic_table.ic:
                    raw_source_term_ids.add(tid_int)

            if active_rel_tids:
                rel_table, rel_term_col, rel_from_col, rel_to_col = ic_table.rel_table_meta
                rt_ph = ', '.join(['%s'] * len(active_rel_tids))
                cursor.execute(
                    "SELECT {rel_term_col}, {rel_to_col} FROM {rel_table} "
                    "WHERE {rel_from_col} = %s AND {rel_term_col} IN ({rt_ph})".format(
                        rel_term_col=rel_term_col,
                        rel_to_col=rel_to_col,
                        rel_table=rel_table,
                        rel_from_col=rel_from_col,
                        rt_ph=rt_ph,
                    ),
                    [source_entity.pk] + list(active_rel_tids),
                )
                for r_tid, r_to_eid in cursor.fetchall():
                    v_id = ic_table.rel_pair_to_vid.get((int(r_tid), int(r_to_eid)))
                    if v_id is not None and v_id in auth_term_ids:
                        raw_source_term_ids.add(v_id)

        extra_source_hook = edw_settings.resolve_rest_callable('similarity_source_extra_terms')
        if extra_source_hook is not None:
            extra_tids = extra_source_hook(
                source_entity,
                set(raw_source_term_ids),
                request=request,
                view=view,
            ) or ()
            for etid in extra_tids:
                etid_int = int(etid)
                if etid_int in auth_term_ids and etid_int in ic_table.ic:
                    raw_source_term_ids.add(etid_int)

        for tid in sorted(raw_source_term_ids):
            if tid in profile_term_ids and ic_table.ic.get(tid, 0.0) > 0.0:
                seed_term_ids.append(tid)

    explicit_term_ids = []
    for tok in like_tokens:
        if isinstance(tok, TermModel):
            if tok.pk not in auth_term_ids:
                raise ValidationError({'like_terms': _("Unknown or unauthorized term id '%(ref)s'.") % {'ref': tok.pk}})
            resolved = tok
        elif isinstance(tok, int):
            resolved = resolve_authorized_term(str(tok), auth_terms_qs, 'like_terms')
        else:
            s_tok = str(tok).strip()
            if s_tok.startswith(('-', '!')):
                raise ValidationError({
                    'like_terms': _("Negated terms are not allowed in 'like_terms'; use 'exclude_terms' instead.")
                })
            resolved = resolve_authorized_term(s_tok, auth_terms_qs, 'like_terms')
        explicit_term_ids.append(int(resolved.pk))
        raw_source_term_ids.add(int(resolved.pk))

    seed_term_ids.extend(explicit_term_ids)
    explicit_set = set(explicit_term_ids)

    slot_term_ids = reduce_most_specific_terms(seed_term_ids, ic_table)
    slots = []
    slot_weights = {}
    for s_idx, q_tid in enumerate(slot_term_ids):
        w_i = float(ic_table.ic.get(q_tid, 0.0))
        if w_i <= 0.0 and q_tid in explicit_set:
            w_i = 0.05
        if w_i <= 0.0:
            continue
        ax_id = ic_table.axis_id[q_tid]
        slots.append((len(slots), q_tid, ax_id, w_i))
        slot_weights[q_tid] = w_i

    slot_term_ids = [s[1] for s in slots]
    distinct_axes = sorted({s[2] for s in slots})
    total_slots = len(slots)
    total_axes = len(distinct_axes)

    query_slots_payload = []
    for _s_idx, q_tid, ax_id, w_i in slots:
        slot_entry = {
            'term_id': q_tid,
            'slug': ic_table.slug[q_tid],
            'path': ic_table.path[q_tid],
            'name': ic_table.name[q_tid],
            'ic': round(w_i, 3),
            'axis': ic_table.path.get(ax_id, ic_table.slug.get(ax_id, str(ax_id))),
        }
        if q_tid < 0 and q_tid in ic_table.vid_to_rel_pair:
            r_tid, r_teid = ic_table.vid_to_rel_pair[q_tid]
            slot_entry['relation_term_id'] = r_tid
            slot_entry['target_entity_id'] = r_teid
        query_slots_payload.append(slot_entry)

    if not slots:
        return {
            'mode': mode,
            'asymmetry_theta': theta,
            'source_entity': source_entity,
            'query_profile': {
                'slots_count': 0,
                'axes_count': 0,
                'slots': [],
            },
            'ranked': [],
            'candidate_pool_count': 0,
            'expanded_sql_terms_count': 0,
            'total_scoped_entities': 0,
        }

    conflict_groups = _build_conflict_groups(
        raw_source_term_ids,
        slot_term_ids,
        slot_weights,
        ic_table,
        auth_term_ids,
        request=request,
        view=view,
    )

    scoped_qs = entities_qs
    if exclude_self and source_entity is not None:
        scoped_qs = scoped_qs.exclude(pk=source_entity.pk)

    if strict_xor_val and conflict_groups:
        all_conflict_tids = sorted({
            tid for g in conflict_groups for tid in g['conflicting_term_ids'] if tid > 0
        })
        if all_conflict_tids:
            scoped_qs = scoped_qs.filter(
                ~Exists(
                    through.objects.using(db_alias).filter(**{
                        entity_fk: OuterRef('pk'),
                        '{}__in'.format(term_fk): all_conflict_tids,
                    })
                )
            )

    _db_alias, entity_sql, entity_params = _compile_entity_pk_subquery(scoped_qs)
    if entity_sql is None:
        return {
            'mode': mode,
            'asymmetry_theta': theta,
            'source_entity': source_entity,
            'query_profile': {
                'slots_count': total_slots,
                'axes_count': total_axes,
                'slots': query_slots_payload,
            },
            'ranked': [],
            'candidate_pool_count': 0,
            'expanded_sql_terms_count': 0,
            'total_scoped_entities': 0,
        }

    phase1_rows = _expand_sql_phase1_weights(slots, ic_table, auth_term_ids, mode, cfg)
    if not phase1_rows:
        return {
            'mode': mode,
            'asymmetry_theta': theta,
            'source_entity': source_entity,
            'query_profile': {
                'slots_count': total_slots,
                'axes_count': total_axes,
                'slots': query_slots_payload,
            },
            'ranked': [],
            'candidate_pool_count': 0,
            'expanded_sql_terms_count': 0,
            'total_scoped_entities': 0,
        }

    # Respect SQLite's 999 host-parameter ceiling when running unit tests on SQLite
    if conn.vendor == 'sqlite':
        max_rows_sqlite = max(1, (850 - len(entity_params)) // 4)
        if len(phase1_rows) > max_rows_sqlite:
            phase1_rows = phase1_rows[:max_rows_sqlite]

    pool_size = min(
        int(cfg['max_pool_size']),
        max(int(cfg['min_pool_size']), limit_val * int(cfg['candidate_pool_factor'])),
    )

    pool_ids = _run_phase1_candidate_pool(
        conn=conn,
        through_table=through_table,
        entity_col=entity_col,
        term_col=term_col,
        phase1_rows=phase1_rows,
        entity_sql=entity_sql,
        entity_params=entity_params,
        is_sliced=bool(scoped_qs.query.is_sliced),
        pool_size=pool_size,
        cfg=cfg,
        ic_table=ic_table,
    )

    if not pool_ids:
        return {
            'mode': mode,
            'asymmetry_theta': theta,
            'source_entity': source_entity,
            'query_profile': {
                'slots_count': total_slots,
                'axes_count': total_axes,
                'slots': query_slots_payload,
            },
            'ranked': [],
            'candidate_pool_count': 0,
            'expanded_sql_terms_count': len(phase1_rows),
            'total_scoped_entities': 0,
        }

    # Phase 2: Batch-fetch candidate terms for the <= 250 pool and compute exact
    # Tversky-IC + Lin MICA alignment + AND-axis coverage + XOR/polarity penalties.
    cand_raw_terms = defaultdict(set)
    ph = ', '.join(['%s'] * len(pool_ids))
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT {entity_col}, {term_col} FROM {through_table} "
            "WHERE {entity_col} IN ({ph})".format(
                entity_col=entity_col,
                term_col=term_col,
                through_table=through_table,
                ph=ph,
            ),
            pool_ids,
        )
        for eid_val, tid_val in cursor.fetchall():
            tid_int = int(tid_val)
            if tid_int in auth_term_ids and tid_int in ic_table.ic:
                cand_raw_terms[int(eid_val)].add(tid_int)

        if active_rel_tids:
            rel_table, rel_term_col, rel_from_col, rel_to_col = ic_table.rel_table_meta
            rt_ph = ', '.join(['%s'] * len(active_rel_tids))
            cursor.execute(
                "SELECT {rel_from_col}, {rel_term_col}, {rel_to_col} FROM {rel_table} "
                "WHERE {rel_from_col} IN ({ph}) AND {rel_term_col} IN ({rt_ph})".format(
                    rel_from_col=rel_from_col,
                    rel_term_col=rel_term_col,
                    rel_to_col=rel_to_col,
                    rel_table=rel_table,
                    ph=ph,
                    rt_ph=rt_ph,
                ),
                list(pool_ids) + list(active_rel_tids),
            )
            for feid_val, r_tid, r_to_eid in cursor.fetchall():
                v_id = ic_table.rel_pair_to_vid.get((int(r_tid), int(r_to_eid)))
                if v_id is not None and v_id in auth_term_ids:
                    cand_raw_terms[int(feid_val)].add(v_id)

    routing_decay = float(cfg['routing_ancestor_decay'])
    routing_breadth_damping = max(0.0, float(cfg.get('routing_breadth_damping', 0.0) or 0.0))
    rel_sideways_decay = float(cfg.get('relation_sideways_decay', 0.55))
    min_ratio = float(cfg['min_match_ratio'])
    xor_lambda = float(cfg['xor_conflict_weight'])
    if mode == 'routing':
        axis_exp = float(cfg['routing_axis_exponent'])
    elif mode == 'symmetric':
        axis_exp = float(cfg['symmetric_axis_exponent'])
    else:
        axis_exp = float(cfg['similarity_axis_exponent'])

    s_query = sum(w_i for _s_idx, _q_tid, _ax_id, w_i in sorted(slots, key=lambda x: x[0]))
    axis_scoped_excess = bool(cfg.get('axis_scoped_excess', True)) and mode != 'symmetric'
    query_axes_set = set(distinct_axes)
    for q_tid in slot_term_ids:
        if q_tid < 0:
            for p_tid in ic_table.rel_parent_tids.get(q_tid, ()):
                p_ax = ic_table.axis_id.get(p_tid)
                if p_ax is not None:
                    query_axes_set.add(p_ax)

    if use_rust_accel is None:
        use_rust_accel = bool(cfg.get('use_rust_accel', True))
    rust_index = ic_table.get_rust_index() if use_rust_accel else None

    if rust_index is not None:
        accel_engine = 'rust'
        candidates_payload = [
            (int(eid), list(cand_raw_terms[eid]))
            for eid in pool_ids
            if cand_raw_terms.get(eid)
        ]
        conflict_payload = [
            (list(g['conflicting_term_ids']), float(g['weight']))
            for g in conflict_groups
        ]
        rust_hits = rust_index.score_candidates_batch(
            slots,
            candidates_payload,
            list(auth_term_ids),
            list(profile_term_ids),
            conflict_payload,
            list(query_axes_set),
            int(total_axes),
            mode,
            bool(strict_xor_val),
            bool(axis_scoped_excess),
            float(theta),
            float(routing_decay),
            float(routing_breadth_damping),
            float(rel_sideways_decay),
            float(min_ratio),
            float(xor_lambda),
            float(axis_exp),
            float(min_score_val),
            int(limit_val),
        )
        top_entries = []
        for eid, score, covered_axes_cnt, matched_slots_cnt, matches_raw, conflict_idxs in rust_hits:
            slot_matches = {
                s_idx: (c_tid, ratio, _RUST_DIR_NAMES[dir_code], mica_tid)
                for s_idx, c_tid, ratio, dir_code, mica_tid in matches_raw
            }
            exact_matches = []
            generalized_matches = []
            missing_terms = []
            for s_idx, q_tid, _ax_id, w_i in slots:
                match = slot_matches.get(s_idx)
                if match is None:
                    missing_terms.append(ic_table.name[q_tid])
                    continue
                c_tid, ratio, direction, mica_tid = match
                if direction == 'same':
                    exact_matches.append({
                        'term_id': q_tid,
                        'slug': ic_table.slug[q_tid],
                        'path': ic_table.path[q_tid],
                        'name': ic_table.name[q_tid],
                        'ic': round(w_i, 3),
                    })
                else:
                    generalized_matches.append({
                        'query_term': ic_table.name[q_tid],
                        'query_path': ic_table.path[q_tid],
                        'matched_term': ic_table.name[c_tid],
                        'matched_path': ic_table.path[c_tid],
                        'direction': direction,
                        'mica_term': ic_table.name.get(mica_tid, ''),
                        'similarity': round(ratio, 3),
                    })
            hit_conflict_labels = [conflict_groups[g_i]['label'] for g_i in conflict_idxs]
            top_entries.append((
                -round(score, 8),
                -covered_axes_cnt,
                -matched_slots_cnt,
                eid,
                {
                    'score': round(score, 4),
                    'score_pct': round(score * 100.0, 1),
                    'matched_slots': matched_slots_cnt,
                    'total_slots': total_slots,
                    'covered_axes': covered_axes_cnt,
                    'total_axes': total_axes,
                    'exact_matches': exact_matches,
                    'generalized_matches': generalized_matches,
                    'missing_terms': missing_terms,
                    'xor_conflicts': hit_conflict_labels,
                },
            ))
        top_ids = [item[3] for item in top_entries]
    else:
        accel_engine = 'python'
        # Pre-filter each query slot's ancestor closure against auth_term_ids once
        # and memoize (q_tid, c_tid) pair similarity across the 250-candidate pool.
        q_anc_auth_by_slot = {
            q_tid: frozenset(
                a for a in ic_table.ancestors_inclusive.get(q_tid, frozenset())
                if a in auth_term_ids
            )
            for q_tid in slot_term_ids
        }
        pair_memo = {}

        ranked_entries = []
        for eid in pool_ids:
            raw_tids = cand_raw_terms.get(eid, set())
            if not raw_tids:
                continue

            # Evaluate XOR and custom polarity conflicts
            hit_conflict_labels = []
            hit_conflict_weights = []
            for g in conflict_groups:
                if raw_tids & g['conflicting_term_ids']:
                    hit_conflict_labels.append(g['label'])
                    hit_conflict_weights.append(g['weight'])
            if strict_xor_val and hit_conflict_labels:
                continue
            s_xor = xor_lambda * sum(hit_conflict_weights)

            cand_profile_seeds = [
                tid for tid in raw_tids
                if tid in profile_term_ids and ic_table.ic.get(tid, 0.0) > 0.0
            ]
            cand_leaves = reduce_most_specific_terms(cand_profile_seeds, ic_table)
            if not cand_leaves:
                continue

            # Sum IC over sorted term IDs so float results never depend on hash seed.
            # In asymmetric similarity search, only candidate terms inside axes actually
            # populated on the query contribute excess penalty (so unannotated axes on an
            # unreviewed query case never penalize verified candidates).
            if axis_scoped_excess:
                s_cand = sum(
                    ic_table.ic[t]
                    for t in sorted(cand_leaves)
                    if ic_table.axis_id.get(t) in query_axes_set
                )
            else:
                s_cand = sum(ic_table.ic[t] for t in sorted(cand_leaves))

            slot_matches = {}  # s_idx -> (c_tid, ratio, direction, mica_tid)
            used_cand_indices = set()

            if mode == 'routing':
                # In routing mode, an executor's exact or broader competence covers
                # every query slot within its subtree (MAX per slot), while narrower
                # and sideways matches align 1-to-1.
                for s_idx, q_tid, _ax_id, _w_i in slots:
                    q_anc_raw = ic_table.ancestors_inclusive.get(q_tid, ())
                    q_anc_pre = q_anc_auth_by_slot[q_tid]
                    best_broader = None
                    for c_idx, c_tid in enumerate(cand_leaves):
                        if c_tid not in q_anc_raw:
                            continue
                        pm_key = (q_tid, c_tid)
                        pm_val = pair_memo.get(pm_key)
                        if pm_val is None:
                            pm_val = _pair_similarity_and_mica(
                                q_tid, c_tid, ic_table, mode, routing_decay,
                                auth_term_ids=auth_term_ids,
                                q_anc_pre=q_anc_pre,
                                rel_decay=rel_sideways_decay,
                            )
                            pair_memo[pm_key] = pm_val
                        ratio, direction, mica_tid = pm_val
                        if ratio < min_ratio:
                            continue
                        key = (round(ratio, 12), ic_table.level.get(c_tid, 0), -c_idx)
                        if best_broader is None or key > best_broader[0]:
                            best_broader = (key, c_idx, c_tid, ratio, direction, mica_tid)
                    if best_broader is not None:
                        _k, _c_idx, c_tid, ratio, direction, mica_tid = best_broader
                        slot_matches[s_idx] = (c_tid, ratio, direction, mica_tid)

            # Greedy 1-to-1 alignment across remaining slots and candidate terms
            pair_candidates = []
            for s_idx, q_tid, _ax_id, w_i in slots:
                if s_idx in slot_matches:
                    continue
                q_anc_pre = q_anc_auth_by_slot[q_tid]
                for c_idx, c_tid in enumerate(cand_leaves):
                    pm_key = (q_tid, c_tid)
                    pm_val = pair_memo.get(pm_key)
                    if pm_val is None:
                        pm_val = _pair_similarity_and_mica(
                            q_tid, c_tid, ic_table, mode, routing_decay,
                            auth_term_ids=auth_term_ids,
                            q_anc_pre=q_anc_pre,
                            rel_decay=rel_sideways_decay,
                        )
                        pair_memo[pm_key] = pm_val
                    ratio, direction, mica_tid = pm_val
                    if ratio >= min_ratio and direction is not None:
                        pair_candidates.append((
                            -round(ratio, 12),
                            -round(w_i * ratio, 12),
                            s_idx,
                            c_idx,
                            c_tid,
                            ratio,
                            direction,
                            mica_tid,
                        ))
            pair_candidates.sort()
            for _neg_r, _neg_wr, s_idx, c_idx, c_tid, ratio, direction, mica_tid in pair_candidates:
                if s_idx in slot_matches or c_idx in used_cand_indices:
                    continue
                slot_matches[s_idx] = (c_tid, ratio, direction, mica_tid)
                used_cand_indices.add(c_idx)

            if not slot_matches:
                continue

            s_matched = 0.0
            covered_axes_set = set()
            exact_matches = []
            generalized_matches = []
            missing_terms = []

            for s_idx, q_tid, ax_id, w_i in slots:
                match = slot_matches.get(s_idx)
                if match is None:
                    missing_terms.append(ic_table.name[q_tid])
                    continue
                c_tid, ratio, direction, mica_tid = match
                s_matched += w_i * ratio
                covered_axes_set.add(ax_id)
                if direction == 'same':
                    exact_matches.append({
                        'term_id': q_tid,
                        'slug': ic_table.slug[q_tid],
                        'path': ic_table.path[q_tid],
                        'name': ic_table.name[q_tid],
                        'ic': round(w_i, 3),
                    })
                else:
                    generalized_matches.append({
                        'query_term': ic_table.name[q_tid],
                        'query_path': ic_table.path[q_tid],
                        'matched_term': ic_table.name[c_tid],
                        'matched_path': ic_table.path[c_tid],
                        'direction': direction,
                        'mica_term': ic_table.name.get(mica_tid, ''),
                        'similarity': round(ratio, 3),
                    })

            covered_axes_cnt = len(covered_axes_set)
            c_axes = ((float(covered_axes_cnt) / float(total_axes)) ** axis_exp) if total_axes > 1 else 1.0
            denom = theta * s_query + (1.0 - theta) * max(s_cand, s_matched) + s_xor
            if mode == 'routing' and routing_breadth_damping > 0.0 and s_cand > s_matched and s_query > 0.0:
                excess_ratio = (s_cand - s_matched) / max(s_query, 1.0)
                denom += routing_breadth_damping * s_query * math.log1p(excess_ratio)
            score = (c_axes * s_matched / denom) if denom > 0.0 else 0.0
            score = min(1.0, max(0.0, score))
            if score < min_score_val:
                continue

            matched_slots_cnt = len(slot_matches)
            ranked_entries.append((
                -round(score, 8),
                -covered_axes_cnt,
                -matched_slots_cnt,
                eid,
                {
                    'score': round(score, 4),
                    'score_pct': round(score * 100.0, 1),
                    'matched_slots': matched_slots_cnt,
                    'total_slots': total_slots,
                    'covered_axes': covered_axes_cnt,
                    'total_axes': total_axes,
                    'exact_matches': exact_matches,
                    'generalized_matches': generalized_matches,
                    'missing_terms': missing_terms,
                    'xor_conflicts': hit_conflict_labels,
                },
            ))

        ranked_entries.sort()
        top_entries = ranked_entries[:limit_val]
        top_ids = [item[3] for item in top_entries]

    by_pk = {}
    if top_ids:
        for obj in scoped_qs.order_by().filter(pk__in=top_ids):
            by_pk[obj.pk] = obj

    final_ranked = []
    for _neg_s, _neg_ax, _neg_sl, eid, sim_dict in top_entries:
        obj = by_pk.get(eid)
        if obj is None:
            continue
        obj._similarity = sim_dict
        final_ranked.append({
            'entity': obj,
            'similarity': sim_dict,
        })

    return {
        'mode': mode,
        'asymmetry_theta': theta,
        'source_entity': source_entity,
        'query_profile': {
            'slots_count': total_slots,
            'axes_count': total_axes,
            'slots': query_slots_payload,
        },
        'ranked': final_ranked,
        'candidate_pool_count': len(pool_ids),
        'expanded_sql_terms_count': len(phase1_rows),
        'accel_engine': accel_engine,
    }


def compute_entity_similar(view, request):
    """REST handler for ``GET /edw/api/entities/similar/`` & ``/data-marts/<pk>/entities/similar/``."""
    from edw.models.entity import prefetch_entities_attributes, prefetch_entities_summary
    from edw.rest.serializers.entity import EntitySummarySerializer

    # Capture explicit caller limit before view.filter_queryset injects DataMart.limit default
    raw_limit = request.query_params.get('limit')
    if raw_limit == 'None':
        raw_limit = None
    entities_qs = view.filter_queryset(view.get_queryset())
    query = request.query_params
    total_scoped = _count_distinct_entities(entities_qs)

    outcome = _execute_similarity_pipeline(
        entities_qs,
        similar_to=query.get('similar_to'),
        like_terms=query.get('like_terms'),
        mode=query.get('mode') or 'similarity',
        strict_xor=query.get('strict_xor'),
        min_score=query.get('min_score'),
        limit=raw_limit,
        exclude_self=_parse_bool(query.get('exclude_self'), default=True, param_name='exclude_self'),
        request=request,
        view=view,
    )

    ranked = outcome['ranked']
    entity_objs = [row['entity'] for row in ranked]
    src_obj = outcome['source_entity']
    real_src = (
        src_obj.get_real_instance()
        if (src_obj is not None and hasattr(src_obj, 'get_real_instance'))
        else src_obj
    )

    context = view.get_serializer_context()
    group_by = context.get('group_by') or []
    attr_targets = []
    if entity_objs:
        if group_by:
            attr_targets.extend(
                obj for obj in entity_objs
                if getattr(obj, EntitySummarySerializer.group_size_alias, 0) <= 1
            )
        else:
            attr_targets.extend(entity_objs)
    if real_src is not None:
        attr_targets.append(real_src)
    if attr_targets:
        prefetch_entities_attributes(attr_targets)
    if entity_objs:
        prefetch_entities_summary(entity_objs, context)

    # Reuse one EntitySummarySerializer instance per concrete entity class and
    # share attributes_ancestors_local_cache across all ranked entities.
    # Passing `ent` on first construction sets `_permissions_cache = None`, so
    # `ser.to_representation(ent)` enforces `check_object_permissions(ent)`.
    shared_attr_cache = {}
    serializers_by_cls = {}
    serialized_results = []
    for row in ranked:
        ent = row['entity']
        ent_cls = ent.__class__
        ser = serializers_by_cls.get(ent_cls)
        if ser is None:
            ser = EntitySummarySerializer(ent, context=context)
            ser.attributes_ancestors_local_cache = shared_attr_cache
            serializers_by_cls[ent_cls] = ser
        serialized_results.append({
            'entity': ser.to_representation(ent),
            'similarity': row['similarity'],
        })

    source_payload = None
    if real_src is not None:
        src_context = dict(context)
        src_context.pop('data_mart', None)
        src_context.pop('group_by', None)
        src_context.pop('group_by_mode', None)
        prefetch_entities_summary([real_src], src_context)
        src_ser = EntitySummarySerializer(real_src, context=src_context)
        src_ser.attributes_ancestors_local_cache = shared_attr_cache
        source_payload = dict(src_ser.to_representation(real_src))
        src_name = (
            real_src.get_entity_name(src_context)
            if hasattr(real_src, 'get_entity_name')
            else real_src.entity_name
        )
        source_payload.setdefault('id', real_src.pk)
        source_payload['entity_name'] = src_name
        source_payload.setdefault('entity_model', real_src.entity_model)

    data_mart = request.GET.get('_data_mart')
    dm_payload = None
    if data_mart is not None:
        dm_payload = {
            'id': data_mart.pk,
            'slug': data_mart.slug,
            'path': data_mart.path,
            'name': data_mart.name,
            'entity_model': data_mart.entities_model._meta.model_name,
        }

    slots_cnt = outcome['query_profile']['slots_count']
    expanded_cnt = outcome['expanded_sql_terms_count']
    return {
        'data_mart': dm_payload,
        'mode': outcome['mode'],
        'asymmetry_theta': outcome['asymmetry_theta'],
        'source_entity': source_payload,
        'query_profile': outcome['query_profile'],
        'total_distinct_entities': total_scoped,
        'group_by_mode': request.GET.get('_group_by_mode'),
        'group_by': list(request.GET.get('_group_by') or []),
        'count': len(serialized_results),
        'results': serialized_results,
        'telemetry': {
            'entities_aggregated': total_scoped,
            'candidate_pool_evaluated': outcome['candidate_pool_count'],
            'input_concepts_count': slots_cnt,
            'expanded_terms_count': expanded_cnt,
            'equivalent_rest_calls': max(4, slots_cnt * 3 + 2),
            'raw_records_exposed': len(serialized_results),
            'accel_engine': outcome.get('accel_engine', 'python'),
        },
    }
