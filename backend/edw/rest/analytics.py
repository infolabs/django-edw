"""
Server-side analytical actions for ``EntityViewSet``:
- ``GET /edw/api/entities/pivot/`` & ``/edw/api/data-marts/<pk>/entities/pivot/``
- ``GET /edw/api/entities/facet-counts/`` & ``/edw/api/data-marts/<pk>/entities/facet-counts/``

Operates strictly over ``view.filter_queryset(view.get_queryset())`` and
``term_queryset_filter`` so all ``EDW_REST`` policy hooks, ``DataMart`` bounds,
and ``exact_match`` term flags are enforced identically to ``list``.
"""

from collections import defaultdict

from django.core.exceptions import EmptyResultSet
from django.db import connections
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError

from edw import settings as edw_settings
from edw.models.term import TermModel


RULE_NAMES = {
    TermModel.OR_RULE: 'OR',
    TermModel.XOR_RULE: 'XOR',
    TermModel.AND_RULE: 'AND',
}


def _parse_bool(raw, default=False, param_name='flag'):
    if raw in (None, ''):
        return default
    val = str(raw).strip().lower()
    if val in ('1', 'true', 'yes', 'y', 'on'):
        return True
    if val in ('0', 'false', 'no', 'n', 'off'):
        return False
    raise ValidationError({param_name: _('Must be a boolean.')})


def _parse_int(raw, default, min_value, max_value, param_name):
    if raw in (None, ''):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise ValidationError({param_name: _('Must be an integer.')})
    if val < min_value or val > max_value:
        raise ValidationError({
            param_name: _('Must be between %(min)s and %(max)s.') % {
                'min': min_value,
                'max': max_value,
            }
        })
    return val


def authorized_active_terms(request=None, view=None):
    return edw_settings.filter_rest_queryset(
        'term_queryset_filter',
        TermModel.objects.active(),
        request=request,
        view=view,
    )


def resolve_authorized_term(raw_ref, auth_terms_qs, param_name):
    if raw_ref in (None, ''):
        raise ValidationError({param_name: _('This query parameter is required.')})
    token = str(raw_ref).strip()
    if not token:
        raise ValidationError({param_name: _('This query parameter is required.')})

    if token.isascii() and token.isdigit():
        term = auth_terms_qs.filter(pk=int(token)).first()
        if term is not None:
            return term
        raise ValidationError({
            param_name: _("Unknown or unauthorized term id '%(ref)s'.") % {'ref': token}
        })

    norm_path = token.strip('/')
    by_path = auth_terms_qs.filter(path=norm_path).first()
    if by_path is not None:
        return by_path

    slug_matches = list(auth_terms_qs.filter(slug=norm_path).order_by('level', 'lft')[:10])
    if len(slug_matches) == 1:
        return slug_matches[0]
    if len(slug_matches) > 1:
        top_matches = [t for t in slug_matches if t.parent_id is None]
        if len(top_matches) == 1:
            return top_matches[0]
        candidates = ', '.join(t.path for t in slug_matches[:5])
        raise ValidationError({
            param_name: _(
                "Ambiguous term slug '%(ref)s'; pass full path instead (candidates: %(paths)s)."
            ) % {'ref': token, 'paths': candidates}
        })

    raise ValidationError({
        param_name: _("Unknown or unauthorized term reference '%(ref)s'.") % {'ref': token}
    })


def _is_exact_match(term):
    return bool(term.system_flags and term.system_flags.exact_match)


def _is_relation_term(term):
    return bool(term is not None and term.attributes and term.attributes.is_relation)


def _exact_match_bit():
    return int(TermModel.system_flags.exact_match)


def _bucket_semantics(semantic_rule):
    return 'exclusive' if semantic_rule == TermModel.XOR_RULE else 'overlapping'


class _RelationTargetBucket:
    __slots__ = ('pk', 'slug', 'path', 'name', 'target_entity_id')

    def __init__(self, rel_term, target_entity_id, name):
        self.pk = int(target_entity_id)
        self.target_entity_id = int(target_entity_id)
        self.slug = '{}:{}'.format(rel_term.slug, self.pk)
        self.path = '{}/{}'.format(rel_term.path, self.pk)
        self.name = str(name)


def _serialize_term_brief(term):
    if isinstance(term, _RelationTargetBucket):
        return {
            'id': term.pk,
            'slug': term.slug,
            'path': term.path,
            'name': term.name,
            'exact_match': True,
            'is_relation_target': True,
            'target_entity_id': term.target_entity_id,
        }
    return {
        'id': term.pk,
        'slug': term.slug,
        'path': term.path,
        'name': term.name,
        'exact_match': _is_exact_match(term),
    }


def _compile_entity_pk_subquery(entities_qs):
    db_alias = entities_qs.db
    sub_qs = entities_qs.order_by().values('pk')
    try:
        compiler = sub_qs.query.get_compiler(using=db_alias)
        sql, params = compiler.as_sql()
    except EmptyResultSet:
        return db_alias, None, ()
    return db_alias, sql, params


def _count_distinct_entities(entities_qs):
    """
    Fast entity PK cardinality check: skips redundant ``SELECT DISTINCT pk``
    sorting when the outer query has no multi-valued (1-to-many / M2M) joins.
    """
    q = entities_qs.query
    has_multivalued_join = bool(q.combinator or q.distinct)
    if not has_multivalued_join:
        for alias, refcnt in q.alias_refcount.items():
            if refcnt <= 0 or alias == q.base_table:
                continue
            join = q.alias_map.get(alias)
            jf = getattr(join, 'join_field', None)
            if jf is None or getattr(jf, 'one_to_many', False) or getattr(jf, 'many_to_many', False):
                has_multivalued_join = True
                break
    if has_multivalued_join:
        return int(entities_qs.order_by().values('pk').distinct().count())
    return int(entities_qs.order_by().count())


def _axis_expanded_count(parent_term, children, auth_terms_qs):
    if not children:
        return 0
    exact_children = [c for c in children if _is_exact_match(c)]
    subtree_children = [c for c in children if not _is_exact_match(c)]
    count = len(exact_children)
    if subtree_children:
        opts = TermModel._mptt_meta
        min_lft = min(getattr(c, opts.left_attr) for c in subtree_children)
        max_rght = max(getattr(c, opts.right_attr) for c in subtree_children)
        tree_id = getattr(parent_term, opts.tree_id_attr)
        desc_rows = list(
            auth_terms_qs.filter(**{
                opts.tree_id_attr: tree_id,
                '{}__gte'.format(opts.left_attr): min_lft,
                '{}__lte'.format(opts.right_attr): max_rght,
            }).values_list('pk', opts.left_attr)
        )
        intervals = [(getattr(c, opts.left_attr), getattr(c, opts.right_attr)) for c in subtree_children]
        for _pk, row_lft in desc_rows:
            if any(lo <= row_lft <= hi for lo, hi in intervals):
                count += 1
    return count


def _query_1d_bucket_counts(entities_qs, entity_sql, entity_params, db_alias, bucket_ids):
    if not bucket_ids or entity_sql is None:
        return {}, 0
    conn = connections[db_alias]
    qn = conn.ops.quote_name
    through, entity_fk, term_fk = entities_qs._terms_through()
    through_table = qn(through._meta.db_table)
    entity_col = qn(through._meta.get_field(entity_fk).column)
    term_col = qn(through._meta.get_field(term_fk).column)

    term_table = qn(TermModel._meta.db_table)
    opts = TermModel._mptt_meta
    tree_col = qn(TermModel._meta.get_field(opts.tree_id_attr).column)
    lft_col = qn(TermModel._meta.get_field(opts.left_attr).column)
    rght_col = qn(TermModel._meta.get_field(opts.right_attr).column)
    flags_col = qn(TermModel._meta.get_field('system_flags').column)
    active_col = qn(TermModel._meta.get_field('active').column)

    ph = ', '.join(['%s'] * len(bucket_ids))
    exact_bit = _exact_match_bit()

    cte_sql = (
        "WITH term_map(bucket_id, term_id) AS ("
        "SELECT b.id, b.id FROM {term_table} b "
        "WHERE b.id IN ({ph}) AND b.{active_col} = %s "
        "AND ((COALESCE(b.{flags_col}, 0) & %s) <> 0 OR b.{rght_col} <= b.{lft_col} + 1) "
        "UNION ALL "
        "SELECT b.id, td.id FROM {term_table} b "
        "INNER JOIN {term_table} td ON td.{active_col} = %s "
        "AND td.{tree_col} = b.{tree_col} "
        "AND td.{lft_col} BETWEEN b.{lft_col} AND b.{rght_col} "
        "WHERE b.id IN ({ph}) "
        "AND (COALESCE(b.{flags_col}, 0) & %s) = 0 "
        "AND b.{rght_col} > b.{lft_col} + 1"
        ") "
    ).format(
        term_table=term_table,
        ph=ph,
        active_col=active_col,
        flags_col=flags_col,
        tree_col=tree_col,
        lft_col=lft_col,
        rght_col=rght_col,
    )
    join_clause = (
        "FROM {through_table} et "
        "INNER JOIN term_map tm ON tm.term_id = et.{term_col} "
        "WHERE et.{entity_col} IN ({entity_sql})"
    ).format(
        through_table=through_table,
        term_col=term_col,
        entity_col=entity_col,
        entity_sql=entity_sql,
    )
    params = (
        list(bucket_ids) + [True, exact_bit, True]
        + list(bucket_ids) + [exact_bit]
        + list(entity_params)
    )

    counts = {}
    with conn.cursor() as cursor:
        cursor.execute(
            "{cte}SELECT tm.bucket_id, COUNT(DISTINCT et.{ecol}) {join} GROUP BY tm.bucket_id".format(
                cte=cte_sql, ecol=entity_col, join=join_clause
            ),
            params,
        )
        for bid, cnt in cursor.fetchall():
            counts[int(bid)] = int(cnt)
        if counts:
            cursor.execute(
                "{cte}SELECT COUNT(DISTINCT et.{ecol}) {join}".format(
                    cte=cte_sql, ecol=entity_col, join=join_clause
                ),
                params,
            )
            row = cursor.fetchone()
            assigned_distinct = int(row[0] or 0) if row else 0
        else:
            assigned_distinct = 0
    return counts, assigned_distinct


def _query_2d_matrix_counts(entities_qs, entity_sql, entity_params, db_alias, row_ids, col_ids):
    if not row_ids or not col_ids or entity_sql is None:
        return {}
    conn = connections[db_alias]
    qn = conn.ops.quote_name
    through, entity_fk, term_fk = entities_qs._terms_through()
    through_table = qn(through._meta.db_table)
    entity_col = qn(through._meta.get_field(entity_fk).column)
    term_col = qn(through._meta.get_field(term_fk).column)

    term_table = qn(TermModel._meta.db_table)
    opts = TermModel._mptt_meta
    tree_col = qn(TermModel._meta.get_field(opts.tree_id_attr).column)
    lft_col = qn(TermModel._meta.get_field(opts.left_attr).column)
    rght_col = qn(TermModel._meta.get_field(opts.right_attr).column)
    flags_col = qn(TermModel._meta.get_field('system_flags').column)
    active_col = qn(TermModel._meta.get_field('active').column)

    row_ph = ', '.join(['%s'] * len(row_ids))
    col_ph = ', '.join(['%s'] * len(col_ids))
    exact_bit = _exact_match_bit()

    sql = (
        "SELECT br.id, bc.id, COUNT(DISTINCT et_r.{entity_col}) "
        "FROM {through_table} et_r "
        "INNER JOIN {term_table} tdr ON tdr.id = et_r.{term_col} AND tdr.{active_col} = %s "
        "INNER JOIN {term_table} br ON br.id IN ({row_ph}) "
        "AND tdr.{tree_col} = br.{tree_col} "
        "AND (CASE WHEN (COALESCE(br.{flags_col}, 0) & %s) <> 0 "
        "THEN tdr.id = br.id "
        "ELSE tdr.{lft_col} BETWEEN br.{lft_col} AND br.{rght_col} END) "
        "INNER JOIN {through_table} et_c ON et_c.{entity_col} = et_r.{entity_col} "
        "INNER JOIN {term_table} tdc ON tdc.id = et_c.{term_col} AND tdc.{active_col} = %s "
        "INNER JOIN {term_table} bc ON bc.id IN ({col_ph}) "
        "AND tdc.{tree_col} = bc.{tree_col} "
        "AND (CASE WHEN (COALESCE(bc.{flags_col}, 0) & %s) <> 0 "
        "THEN tdc.id = bc.id "
        "ELSE tdc.{lft_col} BETWEEN bc.{lft_col} AND bc.{rght_col} END) "
        "WHERE et_r.{entity_col} IN ({entity_sql}) "
        "GROUP BY br.id, bc.id"
    ).format(
        through_table=through_table,
        term_table=term_table,
        term_col=term_col,
        active_col=active_col,
        row_ph=row_ph,
        col_ph=col_ph,
        tree_col=tree_col,
        flags_col=flags_col,
        lft_col=lft_col,
        rght_col=rght_col,
        entity_col=entity_col,
        entity_sql=entity_sql,
    )
    params = (
        [True] + list(row_ids) + [exact_bit]
        + [True] + list(col_ids) + [exact_bit]
        + list(entity_params)
    )
    cells = {}
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        for rid, cid, cnt in cursor.fetchall():
            cells[(int(rid), int(cid))] = int(cnt)
    return cells


def _select_buckets(parent_term, children, counts, top_n, include_empty, order_mode):
    if include_empty:
        pool = list(children)
    else:
        pool = [c for c in children if counts.get(c.pk, 0) > 0]

    is_rel = bool(children and isinstance(children[0], _RelationTargetBucket))
    use_tree_order = (
        order_mode == 'tree'
        or (not is_rel and order_mode == 'auto' and parent_term.semantic_rule == TermModel.XOR_RULE)
    )
    if is_rel:
        if use_tree_order:
            pool.sort(key=lambda c: (c.name.lower(), c.pk))
        else:
            pool.sort(key=lambda c: (-counts.get(c.pk, 0), c.name.lower(), c.pk))
    elif not use_tree_order:
        opts = TermModel._mptt_meta
        pool.sort(key=lambda c: (-counts.get(c.pk, 0), getattr(c, opts.left_attr)))

    selected = pool[:top_n]
    truncated = max(0, len(pool) - len(selected))
    return selected, truncated


def _get_relation_table_meta(db_alias):
    try:
        from edw.models.related import EntityRelationModel

        rel_cls = EntityRelationModel.materialized
    except Exception:
        return None
    if rel_cls is None:
        return None
    conn = connections[db_alias]
    qn = conn.ops.quote_name
    return (
        qn(rel_cls._meta.db_table),
        qn(rel_cls._meta.get_field('term').column),
        qn(rel_cls._meta.get_field('from_entity').column),
        qn(rel_cls._meta.get_field('to_entity').column),
    )


def _authorized_target_entity_subquery(db_alias, request=None, view=None):
    from edw.models.entity import EntityModel

    target_qs = edw_settings.filter_rest_queryset(
        'entity_queryset_filter',
        EntityModel.objects.using(db_alias).active(),
        request=request,
        view=view,
    )
    _alias, t_sql, t_params = _compile_entity_pk_subquery(target_qs)
    return t_sql, t_params


def _resolve_relation_target_names(target_eids, db_alias):
    from edw.models.entity import EntityModel

    eids = sorted({int(x) for x in (target_eids or ()) if x is not None})
    if not eids:
        return {}

    labels = {}
    label_hook = edw_settings.resolve_rest_callable('similarity_relation_target_labels')
    if label_hook is not None:
        try:
            hook_out = label_hook(eids, db_alias=db_alias) or {}
        except TypeError:
            hook_out = label_hook(eids) or {}
        for k_eid, lbl_val in hook_out.items():
            if lbl_val:
                labels[int(k_eid)] = str(lbl_val)

    missing = [eid for eid in eids if eid not in labels]
    if missing:
        for ent_obj in EntityModel.objects.using(db_alias).filter(pk__in=missing):
            real_ent = ent_obj.get_real_instance() if hasattr(ent_obj, 'get_real_instance') else ent_obj
            labels[int(ent_obj.pk)] = str(getattr(real_ent, 'entity_name', ent_obj.pk))
    return labels


def _query_1d_relation_axis(rel_term, entity_sql, entity_params, target_sql, target_params, db_alias, include_empty):
    rel_meta = _get_relation_table_meta(db_alias)
    if rel_meta is None or target_sql is None:
        return [], {}, 0
    rel_table, rel_term_col, rel_from_col, rel_to_col = rel_meta
    conn = connections[db_alias]

    counts = {}
    assigned_distinct = 0
    with conn.cursor() as cursor:
        if entity_sql is not None:
            where_sql = (
                "FROM {rel_table} er "
                "WHERE er.{rel_term_col} = %s "
                "AND er.{rel_from_col} IN ({entity_sql}) "
                "AND er.{rel_to_col} IN ({target_sql})"
            ).format(
                rel_table=rel_table,
                rel_term_col=rel_term_col,
                rel_from_col=rel_from_col,
                rel_to_col=rel_to_col,
                entity_sql=entity_sql,
                target_sql=target_sql,
            )
            q_params = [rel_term.pk] + list(entity_params) + list(target_params)
            cursor.execute(
                "SELECT er.{rel_to_col}, COUNT(DISTINCT er.{rel_from_col}) {where_sql} "
                "GROUP BY er.{rel_to_col}".format(
                    rel_to_col=rel_to_col,
                    rel_from_col=rel_from_col,
                    where_sql=where_sql,
                ),
                q_params,
            )
            for to_eid, cnt in cursor.fetchall():
                if to_eid is not None:
                    counts[int(to_eid)] = int(cnt)
            if counts:
                cursor.execute(
                    "SELECT COUNT(DISTINCT er.{rel_from_col}) {where_sql}".format(
                        rel_from_col=rel_from_col,
                        where_sql=where_sql,
                    ),
                    q_params,
                )
                row = cursor.fetchone()
                assigned_distinct = int(row[0] or 0) if row else 0

        if include_empty:
            cursor.execute(
                "SELECT DISTINCT er.{rel_to_col} FROM {rel_table} er "
                "WHERE er.{rel_term_col} = %s AND er.{rel_to_col} IN ({target_sql})".format(
                    rel_to_col=rel_to_col,
                    rel_table=rel_table,
                    rel_term_col=rel_term_col,
                    target_sql=target_sql,
                ),
                [rel_term.pk] + list(target_params),
            )
            for (to_eid,) in cursor.fetchall():
                if to_eid is not None:
                    counts.setdefault(int(to_eid), 0)

    if not counts:
        return [], {}, 0

    all_eids = sorted(counts.keys())
    labels = _resolve_relation_target_names(all_eids, db_alias)
    buckets = [
        _RelationTargetBucket(rel_term, eid, labels.get(eid, '#{}'.format(eid)))
        for eid in all_eids
    ]
    buckets.sort(key=lambda b: (b.name.lower(), b.pk))
    return buckets, counts, assigned_distinct


def _query_2d_general_matrix_counts(
    entities_qs,
    entity_sql,
    entity_params,
    db_alias,
    rows_parent,
    row_ids,
    rows_is_rel,
    cols_parent,
    col_ids,
    cols_is_rel,
):
    if not row_ids or not col_ids or entity_sql is None:
        return {}
    if not rows_is_rel and not cols_is_rel:
        return _query_2d_matrix_counts(entities_qs, entity_sql, entity_params, db_alias, row_ids, col_ids)

    rel_meta = _get_relation_table_meta(db_alias)
    if rel_meta is None:
        return {}
    rel_table, rel_term_col, rel_from_col, rel_to_col = rel_meta
    conn = connections[db_alias]
    qn = conn.ops.quote_name

    row_ph = ', '.join(['%s'] * len(row_ids))
    col_ph = ', '.join(['%s'] * len(col_ids))
    cells = {}

    if rows_is_rel and cols_is_rel:
        sql = (
            "SELECT er_r.{rel_to_col}, er_c.{rel_to_col}, COUNT(DISTINCT er_r.{rel_from_col}) "
            "FROM {rel_table} er_r "
            "INNER JOIN {rel_table} er_c ON er_c.{rel_from_col} = er_r.{rel_from_col} "
            "WHERE er_r.{rel_term_col} = %s AND er_r.{rel_to_col} IN ({row_ph}) "
            "AND er_c.{rel_term_col} = %s AND er_c.{rel_to_col} IN ({col_ph}) "
            "AND er_r.{rel_from_col} IN ({entity_sql}) "
            "GROUP BY er_r.{rel_to_col}, er_c.{rel_to_col}"
        ).format(
            rel_table=rel_table,
            rel_term_col=rel_term_col,
            rel_from_col=rel_from_col,
            rel_to_col=rel_to_col,
            row_ph=row_ph,
            col_ph=col_ph,
            entity_sql=entity_sql,
        )
        params = [rows_parent.pk] + list(row_ids) + [cols_parent.pk] + list(col_ids) + list(entity_params)
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            for rid, cid, cnt in cursor.fetchall():
                cells[(int(rid), int(cid))] = int(cnt)
        return cells

    through, entity_fk, term_fk = entities_qs._terms_through()
    through_table = qn(through._meta.db_table)
    entity_col = qn(through._meta.get_field(entity_fk).column)
    term_col = qn(through._meta.get_field(term_fk).column)
    term_table = qn(TermModel._meta.db_table)
    opts = TermModel._mptt_meta
    tree_col = qn(TermModel._meta.get_field(opts.tree_id_attr).column)
    lft_col = qn(TermModel._meta.get_field(opts.left_attr).column)
    rght_col = qn(TermModel._meta.get_field(opts.right_attr).column)
    flags_col = qn(TermModel._meta.get_field('system_flags').column)
    active_col = qn(TermModel._meta.get_field('active').column)
    exact_bit = _exact_match_bit()

    if rows_is_rel:
        sql = (
            "SELECT er_r.{rel_to_col}, bc.id, COUNT(DISTINCT er_r.{rel_from_col}) "
            "FROM {rel_table} er_r "
            "INNER JOIN {through_table} et_c ON et_c.{entity_col} = er_r.{rel_from_col} "
            "INNER JOIN {term_table} tdc ON tdc.id = et_c.{term_col} AND tdc.{active_col} = %s "
            "INNER JOIN {term_table} bc ON bc.id IN ({col_ph}) "
            "AND tdc.{tree_col} = bc.{tree_col} "
            "AND (CASE WHEN (COALESCE(bc.{flags_col}, 0) & %s) <> 0 "
            "THEN tdc.id = bc.id "
            "ELSE tdc.{lft_col} BETWEEN bc.{lft_col} AND bc.{rght_col} END) "
            "WHERE er_r.{rel_term_col} = %s AND er_r.{rel_to_col} IN ({row_ph}) "
            "AND er_r.{rel_from_col} IN ({entity_sql}) "
            "GROUP BY er_r.{rel_to_col}, bc.id"
        ).format(
            rel_table=rel_table,
            rel_term_col=rel_term_col,
            rel_from_col=rel_from_col,
            rel_to_col=rel_to_col,
            through_table=through_table,
            entity_col=entity_col,
            term_col=term_col,
            term_table=term_table,
            active_col=active_col,
            col_ph=col_ph,
            tree_col=tree_col,
            flags_col=flags_col,
            lft_col=lft_col,
            rght_col=rght_col,
            row_ph=row_ph,
            entity_sql=entity_sql,
        )
        params = [True] + list(col_ids) + [exact_bit, rows_parent.pk] + list(row_ids) + list(entity_params)
    else:
        sql = (
            "SELECT br.id, er_c.{rel_to_col}, COUNT(DISTINCT et_r.{entity_col}) "
            "FROM {through_table} et_r "
            "INNER JOIN {term_table} tdr ON tdr.id = et_r.{term_col} AND tdr.{active_col} = %s "
            "INNER JOIN {term_table} br ON br.id IN ({row_ph}) "
            "AND tdr.{tree_col} = br.{tree_col} "
            "AND (CASE WHEN (COALESCE(br.{flags_col}, 0) & %s) <> 0 "
            "THEN tdr.id = br.id "
            "ELSE tdr.{lft_col} BETWEEN br.{lft_col} AND br.{rght_col} END) "
            "INNER JOIN {rel_table} er_c ON er_c.{rel_from_col} = et_r.{entity_col} "
            "WHERE er_c.{rel_term_col} = %s AND er_c.{rel_to_col} IN ({col_ph}) "
            "AND et_r.{entity_col} IN ({entity_sql}) "
            "GROUP BY br.id, er_c.{rel_to_col}"
        ).format(
            through_table=through_table,
            entity_col=entity_col,
            term_col=term_col,
            term_table=term_table,
            active_col=active_col,
            row_ph=row_ph,
            tree_col=tree_col,
            flags_col=flags_col,
            lft_col=lft_col,
            rght_col=rght_col,
            rel_table=rel_table,
            rel_term_col=rel_term_col,
            rel_from_col=rel_from_col,
            rel_to_col=rel_to_col,
            col_ph=col_ph,
            entity_sql=entity_sql,
        )
        params = [True] + list(row_ids) + [exact_bit, cols_parent.pk] + list(col_ids) + list(entity_params)

    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        for rid, cid, cnt in cursor.fetchall():
            cells[(int(rid), int(cid))] = int(cnt)
    return cells


def compute_entity_pivot(view, request):
    query = request.query_params
    top_n = _parse_int(query.get('top_n'), default=30, min_value=1, max_value=200, param_name='top_n')
    include_empty = _parse_bool(query.get('include_empty'), default=False, param_name='include_empty')
    order_mode = str(query.get('order') or 'auto').strip().lower()
    if order_mode not in ('auto', 'count', 'tree'):
        raise ValidationError({'order': _("Must be one of: 'auto', 'count', 'tree'.")})

    auth_terms = authorized_active_terms(request=request, view=view)
    rows_parent = resolve_authorized_term(query.get('rows'), auth_terms, 'rows')
    cols_raw = query.get('cols')
    cols_parent = (
        resolve_authorized_term(cols_raw, auth_terms, 'cols')
        if cols_raw not in (None, '')
        else None
    )

    entities_qs = view.filter_queryset(view.get_queryset())
    db_alias, entity_sql, entity_params = _compile_entity_pk_subquery(entities_qs)
    if entity_sql is None:
        total_distinct = 0
    else:
        total_distinct = _count_distinct_entities(entities_qs)

    opts = TermModel._mptt_meta
    row_children = list(auth_terms.filter(parent_id=rows_parent.pk).order_by(opts.left_attr))
    rows_is_rel = (not row_children) and _is_relation_term(rows_parent)
    target_subquery_cache = None

    def get_target_subquery():
        nonlocal target_subquery_cache
        if target_subquery_cache is None:
            target_subquery_cache = _authorized_target_entity_subquery(db_alias, request=request, view=view)
        return target_subquery_cache

    if rows_is_rel:
        t_sql, t_params = get_target_subquery()
        row_children, row_counts_all, row_assigned = _query_1d_relation_axis(
            rows_parent, entity_sql, entity_params, t_sql, t_params, db_alias, include_empty
        )
        rows_expanded = len(row_children)
        rows_sem = 'overlapping'
    else:
        row_counts_all, row_assigned = _query_1d_bucket_counts(
            entities_qs, entity_sql, entity_params, db_alias, [c.pk for c in row_children]
        )
        rows_expanded = _axis_expanded_count(rows_parent, row_children, auth_terms)
        rows_sem = _bucket_semantics(rows_parent.semantic_rule)

    selected_rows, row_truncated = _select_buckets(
        rows_parent, row_children, row_counts_all, top_n, include_empty, order_mode
    )
    row_totals = [row_counts_all.get(c.pk, 0) for c in selected_rows]
    unassigned_rows = max(0, total_distinct - row_assigned)

    rows_axis = {
        'id': rows_parent.pk,
        'slug': rows_parent.slug,
        'path': rows_parent.path,
        'name': rows_parent.name,
        'semantic_rule': 'OR' if rows_is_rel else RULE_NAMES.get(rows_parent.semantic_rule, 'OR'),
        'bucket_semantics': rows_sem,
        'is_relation_axis': rows_is_rel,
        'total_children_count': len(row_children),
        'truncated_children_count': row_truncated,
        'expanded_terms_count': rows_expanded,
    }

    if cols_parent is not None:
        col_children = list(auth_terms.filter(parent_id=cols_parent.pk).order_by(opts.left_attr))
        cols_is_rel = (not col_children) and _is_relation_term(cols_parent)
        if cols_is_rel:
            t_sql, t_params = get_target_subquery()
            col_children, col_counts_all, col_assigned = _query_1d_relation_axis(
                cols_parent, entity_sql, entity_params, t_sql, t_params, db_alias, include_empty
            )
            cols_expanded = len(col_children)
            cols_sem = 'overlapping'
        else:
            col_counts_all, col_assigned = _query_1d_bucket_counts(
                entities_qs, entity_sql, entity_params, db_alias, [c.pk for c in col_children]
            )
            cols_expanded = _axis_expanded_count(cols_parent, col_children, auth_terms)
            cols_sem = _bucket_semantics(cols_parent.semantic_rule)

        selected_cols, col_truncated = _select_buckets(
            cols_parent, col_children, col_counts_all, top_n, include_empty, order_mode
        )
        col_totals = [col_counts_all.get(c.pk, 0) for c in selected_cols]
        unassigned_cols = max(0, total_distinct - col_assigned)
        cells = _query_2d_general_matrix_counts(
            entities_qs,
            entity_sql,
            entity_params,
            db_alias,
            rows_parent,
            [c.pk for c in selected_rows],
            rows_is_rel,
            cols_parent,
            [c.pk for c in selected_cols],
            cols_is_rel,
        )
        matrix = [
            [cells.get((r.pk, c.pk), 0) for c in selected_cols]
            for r in selected_rows
        ]
        cols_axis = {
            'id': cols_parent.pk,
            'slug': cols_parent.slug,
            'path': cols_parent.path,
            'name': cols_parent.name,
            'semantic_rule': 'OR' if cols_is_rel else RULE_NAMES.get(cols_parent.semantic_rule, 'OR'),
            'bucket_semantics': cols_sem,
            'is_relation_axis': cols_is_rel,
            'total_children_count': len(col_children),
            'truncated_children_count': col_truncated,
            'expanded_terms_count': cols_expanded,
        }
        overall_sem = 'exclusive' if (rows_sem == 'exclusive' and cols_sem == 'exclusive') else 'overlapping'
    else:
        selected_cols = []
        col_totals = []
        unassigned_cols = None
        cols_expanded = 0
        matrix = [[cnt] for cnt in row_totals]
        cols_axis = None
        overall_sem = rows_sem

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

    aggregation = (getattr(view, 'serializer_context', None) or {}).get('aggregation_meta') or {}
    equiv_slices = max(1, len(row_children)) * (max(1, len(col_children)) if cols_parent is not None else 1)

    return {
        'data_mart': dm_payload,
        'rows_axis': rows_axis,
        'cols_axis': cols_axis,
        'bucket_semantics': overall_sem,
        'rows': [_serialize_term_brief(t) for t in selected_rows],
        'cols': [_serialize_term_brief(t) for t in selected_cols],
        'matrix': matrix,
        'row_totals': row_totals,
        'col_totals': col_totals,
        'total_distinct_entities': total_distinct,
        'group_by_mode': request.GET.get('_group_by_mode'),
        'group_by': list(request.GET.get('_group_by') or []),
        'total_entities_before_group': request.GET.get('_total_entities_count'),
        'unassigned_count': {
            'rows': unassigned_rows,
            'cols': unassigned_cols,
        },
        'small_cells_suppressed': False,
        'aggregation': aggregation,
        'telemetry': {
            'entities_aggregated': total_distinct,
            'input_concepts_count': 1 + (1 if cols_parent is not None else 0),
            'expanded_terms_count': rows_expanded + cols_expanded,
            'equivalent_rest_calls': equiv_slices + 2,
            'raw_records_exposed': 0,
        },
    }


def compute_entity_facet_counts(view, request):
    query = request.query_params
    max_depth = _parse_int(query.get('max_depth'), default=2, min_value=1, max_value=4, param_name='max_depth')
    branch_limit = _parse_int(query.get('branch_limit'), default=25, min_value=1, max_value=100, param_name='branch_limit')
    include_empty = _parse_bool(query.get('include_empty'), default=False, param_name='include_empty')
    scope = str(query.get('scope') or 'authorized').strip().lower()
    if scope not in ('authorized', 'datamart'):
        raise ValidationError({'scope': _("Must be 'authorized' or 'datamart'.")})

    auth_terms = authorized_active_terms(request=request, view=view)
    parent_raw = query.get('parent')
    parent_term = (
        resolve_authorized_term(parent_raw, auth_terms, 'parent')
        if parent_raw not in (None, '')
        else None
    )

    entities_qs = view.filter_queryset(view.get_queryset())
    db_alias, entity_sql, entity_params = _compile_entity_pk_subquery(entities_qs)
    if entity_sql is None:
        total_distinct = 0
    else:
        total_distinct = _count_distinct_entities(entities_qs)

    data_mart = request.GET.get('_data_mart')
    dm_term_ids = set(data_mart.active_terms_ids) if data_mart is not None else set()

    opts = TermModel._mptt_meta
    level_attr = opts.level_attr
    left_attr = opts.left_attr
    right_attr = opts.right_attr
    tree_attr = opts.tree_id_attr

    if parent_term is not None:
        base_level = getattr(parent_term, level_attr)
        candidates = list(
            auth_terms.filter(**{
                tree_attr: getattr(parent_term, tree_attr),
                '{}__gt'.format(left_attr): getattr(parent_term, left_attr),
                '{}__lt'.format(right_attr): getattr(parent_term, right_attr),
                '{}__lte'.format(level_attr): base_level + max_depth,
            }).order_by(tree_attr, left_attr)
        )
        root_parent_id = parent_term.pk
    else:
        candidates = list(
            auth_terms.filter(**{
                '{}__lte'.format(level_attr): max_depth,
            }).order_by(tree_attr, left_attr)
        )
        if scope == 'datamart' and dm_term_ids:
            dm_roots = [t for t in candidates if t.pk in dm_term_ids]
            if dm_roots:
                allowed_ranges = [
                    (getattr(r, tree_attr), getattr(r, left_attr), getattr(r, right_attr))
                    for r in dm_roots
                ]
                anc_ranges = [
                    (getattr(r, tree_attr), getattr(r, left_attr))
                    for r in dm_roots
                ]
                filtered = []
                for t in candidates:
                    tid = getattr(t, tree_attr)
                    tlft = getattr(t, left_attr)
                    trght = getattr(t, right_attr)
                    if any(rt == tid and rl <= tlft and trght <= rr for rt, rl, rr in allowed_ranges) or any(
                        rt == tid and tlft <= rl <= trght for rt, rl in anc_ranges
                    ):
                        filtered.append(t)
                candidates = filtered
        root_parent_id = None

    counts = {}
    if parent_term is not None and not candidates and _is_relation_term(parent_term):
        t_sql, t_params = _authorized_target_entity_subquery(db_alias, request=request, view=view)
        rel_buckets, rel_counts, _rel_meta = _query_1d_relation_axis(
            parent_term, entity_sql, entity_params, t_sql, t_params, db_alias, include_empty
        )
        shown_rel, rel_trunc = _select_buckets(
            parent_term, rel_buckets, rel_counts, branch_limit, include_empty, 'count'
        )
        facets = [
            {
                'id': b.pk,
                'slug': b.slug,
                'path': b.path,
                'name': b.name,
                'semantic_rule': 'OR',
                'bucket_semantics': 'overlapping',
                'exact_match': True,
                'is_relation_target': True,
                'target_entity_id': b.target_entity_id,
                'in_datamart_terms': parent_term.pk in dm_term_ids if dm_term_ids else True,
                'entity_count': rel_counts.get(b.pk, 0),
                'has_more_levels': False,
                'truncated_children_count': 0,
                'children': [],
            }
            for b in shown_rel
        ]
        dm_payload = None
        if data_mart is not None:
            dm_payload = {
                'id': data_mart.pk,
                'slug': data_mart.slug,
                'path': data_mart.path,
                'name': data_mart.name,
                'entity_model': data_mart.entities_model._meta.model_name,
            }
        return {
            'data_mart': dm_payload,
            'parent': _serialize_term_brief(parent_term),
            'scope': scope,
            'max_depth': max_depth,
            'branch_limit': branch_limit,
            'total_distinct_entities': total_distinct,
            'group_by_mode': request.GET.get('_group_by_mode'),
            'group_by': list(request.GET.get('_group_by') or []),
            'total_entities_before_group': request.GET.get('_total_entities_count'),
            'truncated_roots_count': rel_trunc,
            'facets': facets,
            'telemetry': {
                'entities_aggregated': total_distinct,
                'input_concepts_count': 1,
                'expanded_terms_count': len(rel_buckets),
                'equivalent_rest_calls': max(3, len(facets) + 2),
                'raw_records_exposed': 0,
            },
        }

    if candidates and entity_sql is not None and total_distinct > 0:
        conn = connections[db_alias]
        qn = conn.ops.quote_name
        through, entity_fk, term_fk = entities_qs._terms_through()
        through_table = qn(through._meta.db_table)
        entity_col = qn(through._meta.get_field(entity_fk).column)
        term_col = qn(through._meta.get_field(term_fk).column)
        term_table = qn(TermModel._meta.db_table)
        tree_col = qn(TermModel._meta.get_field(tree_attr).column)
        lft_col = qn(TermModel._meta.get_field(left_attr).column)
        rght_col = qn(TermModel._meta.get_field(right_attr).column)
        flags_col = qn(TermModel._meta.get_field('system_flags').column)
        active_col = qn(TermModel._meta.get_field('active').column)
        exact_bit = _exact_match_bit()

        # Direct-ID fast path: both explicit exact_match terms and MPTT leaf terms
        # match only ``et.term_id = anc.id``. Because ``(entity_id, term_id)`` is
        # unique on the M2M through table and ``IN ({entity_sql})`` is a semi-join,
        # direct pairs need neither an MPTT range join nor a DISTINCT disk sort.
        direct_ids = [
            t.pk
            for t in candidates
            if (int(getattr(t, 'system_flags', 0) or 0) & exact_bit) != 0 or t.is_leaf_node()
        ]
        folder_range_terms = [
            t
            for t in candidates
            if (int(getattr(t, 'system_flags', 0) or 0) & exact_bit) == 0 and not t.is_leaf_node()
        ]
        # Chunk candidate ids to stay well below SQLite's 999 host-parameter limit
        chunk_size = 400
        with conn.cursor() as cursor:
            for idx in range(0, len(direct_ids), chunk_size):
                chunk = direct_ids[idx:idx + chunk_size]
                ph = ', '.join(['%s'] * len(chunk))
                sql = (
                    "SELECT et.{term_col} AS anc_id, COUNT(*) "
                    "FROM {through_table} et "
                    "INNER JOIN {term_table} td ON td.id = et.{term_col} AND td.{active_col} = %s "
                    "WHERE et.{term_col} IN ({ph}) "
                    "AND et.{entity_col} IN ({entity_sql}) "
                    "GROUP BY et.{term_col}"
                ).format(
                    term_col=term_col,
                    entity_col=entity_col,
                    through_table=through_table,
                    term_table=term_table,
                    active_col=active_col,
                    ph=ph,
                    entity_sql=entity_sql,
                )
                params = [True] + chunk + list(entity_params)
                cursor.execute(sql, params)
                for aid, cnt in cursor.fetchall():
                    counts[int(aid)] = int(cnt)

            if conn.vendor == 'postgresql' and folder_range_terms:
                # 4 x 62-bit (248 folders/pass) in-memory BIT_OR aggregation per entity_id:
                # eliminates external merge disk sorts on hundreds of thousands of M2M pairs.
                bit_chunk_size = 248
                for idx in range(0, len(folder_range_terms), bit_chunk_size):
                    f_chunk = folder_range_terms[idx:idx + bit_chunk_size]
                    val_ph = ', '.join(
                        ['(%s::bigint, %s::bigint, %s::bigint, %s::bigint, %s::int, %s::int, %s::int)']
                        * len(f_chunk)
                    )
                    val_params = []
                    for b_i, f_term in enumerate(f_chunk):
                        w_idx, bit_pos = divmod(b_i, 62)
                        words = [0, 0, 0, 0]
                        words[w_idx] = 1 << bit_pos
                        val_params.extend([
                            words[0],
                            words[1],
                            words[2],
                            words[3],
                            int(getattr(f_term, tree_attr)),
                            int(getattr(f_term, left_attr)),
                            int(getattr(f_term, right_attr)),
                        ])
                    sql = (
                        "WITH folder_bits(m0, m1, m2, m3, tree_id, lft, rght) AS ("
                        "VALUES {val_ph}"
                        "), "
                        "term_masks(term_id, m0, m1, m2, m3) AS ("
                        "SELECT td.id, BIT_OR(fb.m0), BIT_OR(fb.m1), BIT_OR(fb.m2), BIT_OR(fb.m3) "
                        "FROM {term_table} td "
                        "INNER JOIN folder_bits fb ON td.{tree_col} = fb.tree_id "
                        "AND td.{lft_col} BETWEEN fb.lft AND fb.rght "
                        "WHERE td.{active_col} = %s "
                        "GROUP BY td.id"
                        "), "
                        "entity_masks(m0, m1, m2, m3) AS ("
                        "SELECT BIT_OR(tm.m0), BIT_OR(tm.m1), BIT_OR(tm.m2), BIT_OR(tm.m3) "
                        "FROM {through_table} et "
                        "INNER JOIN term_masks tm ON tm.term_id = et.{term_col} "
                        "WHERE et.{entity_col} IN ({entity_sql}) "
                        "GROUP BY et.{entity_col}"
                        ") "
                        "SELECT m0, m1, m2, m3, COUNT(*) "
                        "FROM entity_masks "
                        "GROUP BY m0, m1, m2, m3"
                    ).format(
                        val_ph=val_ph,
                        term_table=term_table,
                        tree_col=tree_col,
                        lft_col=lft_col,
                        rght_col=rght_col,
                        active_col=active_col,
                        through_table=through_table,
                        term_col=term_col,
                        entity_col=entity_col,
                        entity_sql=entity_sql,
                    )
                    params = val_params + [True] + list(entity_params)
                    cursor.execute(sql, params)
                    acc = [0] * len(f_chunk)
                    for m0, m1, m2, m3, cnt in cursor.fetchall():
                        c_int = int(cnt)
                        for w_idx, w_val in enumerate((int(m0), int(m1), int(m2), int(m3))):
                            if not w_val:
                                continue
                            base = w_idx * 62
                            v = w_val
                            while v:
                                lsb = v & -v
                                pos = base + (lsb.bit_length() - 1)
                                if pos < len(f_chunk):
                                    acc[pos] += c_int
                                v ^= lsb
                    for b_i, f_term in enumerate(f_chunk):
                        if acc[b_i] > 0:
                            counts[int(f_term.pk)] = acc[b_i]
            else:
                folder_range_ids = [t.pk for t in folder_range_terms]
                for idx in range(0, len(folder_range_ids), chunk_size):
                    chunk = folder_range_ids[idx:idx + chunk_size]
                    ph = ', '.join(['%s'] * len(chunk))
                    sql = (
                        "WITH term_map(anc_id, term_id) AS ("
                        "SELECT anc.id, td.id "
                        "FROM {term_table} anc "
                        "INNER JOIN {term_table} td ON td.{active_col} = %s "
                        "AND td.{tree_col} = anc.{tree_col} "
                        "AND td.{lft_col} BETWEEN anc.{lft_col} AND anc.{rght_col} "
                        "WHERE anc.id IN ({ph})"
                        ") "
                        "SELECT tm.anc_id, COUNT(DISTINCT et.{entity_col}) "
                        "FROM {through_table} et "
                        "INNER JOIN term_map tm ON tm.term_id = et.{term_col} "
                        "WHERE et.{entity_col} IN ({entity_sql}) "
                        "GROUP BY tm.anc_id"
                    ).format(
                        through_table=through_table,
                        term_table=term_table,
                        term_col=term_col,
                        active_col=active_col,
                        ph=ph,
                        tree_col=tree_col,
                        lft_col=lft_col,
                        rght_col=rght_col,
                        entity_col=entity_col,
                        entity_sql=entity_sql,
                    )
                    params = [True] + chunk + list(entity_params)
                    cursor.execute(sql, params)
                    for aid, cnt in cursor.fetchall():
                        counts[int(aid)] = int(cnt)

        rel_candidates = [t for t in candidates if _is_relation_term(t) and t.is_leaf_node()]
        if rel_candidates:
            rel_meta = _get_relation_table_meta(db_alias)
            t_sql, t_params = _authorized_target_entity_subquery(db_alias, request=request, view=view)
            if rel_meta is not None and t_sql is not None:
                rel_table, rel_term_col, rel_from_col, rel_to_col = rel_meta
                r_ids = [t.pk for t in rel_candidates]
                r_ph = ', '.join(['%s'] * len(r_ids))
                with conn.cursor() as cursor:
                    cursor.execute(
                        "SELECT er.{rel_term_col}, COUNT(DISTINCT er.{rel_from_col}) "
                        "FROM {rel_table} er "
                        "WHERE er.{rel_term_col} IN ({r_ph}) "
                        "AND er.{rel_from_col} IN ({entity_sql}) "
                        "AND er.{rel_to_col} IN ({target_sql}) "
                        "GROUP BY er.{rel_term_col}".format(
                            rel_term_col=rel_term_col,
                            rel_from_col=rel_from_col,
                            rel_table=rel_table,
                            r_ph=r_ph,
                            entity_sql=entity_sql,
                            rel_to_col=rel_to_col,
                            target_sql=t_sql,
                        ),
                        r_ids + list(entity_params) + list(t_params),
                    )
                    for r_tid, r_cnt in cursor.fetchall():
                        if r_tid is not None:
                            counts[int(r_tid)] = max(counts.get(int(r_tid), 0), int(r_cnt))

    children_by_parent = defaultdict(list)
    for t in candidates:
        children_by_parent[t.parent_id].append(t)

    def build_nodes(pid):
        siblings = children_by_parent.get(pid, [])
        if not include_empty:
            siblings = [t for t in siblings if counts.get(t.pk, 0) > 0]
        parent_obj = None
        if pid is not None:
            for c in candidates:
                if c.pk == pid:
                    parent_obj = c
                    break
            if parent_obj is None and parent_term is not None and parent_term.pk == pid:
                parent_obj = parent_term
        is_xor = parent_obj is not None and parent_obj.semantic_rule == TermModel.XOR_RULE
        if not is_xor:
            siblings = sorted(siblings, key=lambda t: (-counts.get(t.pk, 0), getattr(t, left_attr)))
        shown = siblings[:branch_limit]
        truncated = max(0, len(siblings) - len(shown))
        nodes = []
        for t in shown:
            sub_nodes, sub_trunc = build_nodes(t.pk)
            nodes.append({
                'id': t.pk,
                'slug': t.slug,
                'path': t.path,
                'name': t.name,
                'semantic_rule': RULE_NAMES.get(t.semantic_rule, 'OR'),
                'bucket_semantics': _bucket_semantics(t.semantic_rule),
                'exact_match': _is_exact_match(t),
                'in_datamart_terms': t.pk in dm_term_ids if dm_term_ids else True,
                'entity_count': counts.get(t.pk, 0),
                'is_relation_axis': _is_relation_term(t) and t.is_leaf_node(),
                'has_more_levels': (not t.is_leaf_node() and not sub_nodes) or (
                    _is_relation_term(t) and t.is_leaf_node() and counts.get(t.pk, 0) > 0
                ),
                'truncated_children_count': sub_trunc,
                'children': sub_nodes,
            })
        return nodes, truncated

    facets, root_truncated = build_nodes(root_parent_id)
    dm_payload = None
    if data_mart is not None:
        dm_payload = {
            'id': data_mart.pk,
            'slug': data_mart.slug,
            'path': data_mart.path,
            'name': data_mart.name,
            'entity_model': data_mart.entities_model._meta.model_name,
        }

    total_auth_terms = int(auth_terms.count())
    return {
        'data_mart': dm_payload,
        'parent': _serialize_term_brief(parent_term) if parent_term is not None else None,
        'scope': scope,
        'max_depth': max_depth,
        'branch_limit': branch_limit,
        'total_distinct_entities': total_distinct,
        'group_by_mode': request.GET.get('_group_by_mode'),
        'group_by': list(request.GET.get('_group_by') or []),
        'total_entities_before_group': request.GET.get('_total_entities_count'),
        'truncated_roots_count': root_truncated,
        'facets': facets,
        'telemetry': {
            'entities_aggregated': total_distinct,
            'input_concepts_count': 1 if parent_term is not None else 0,
            'expanded_terms_count': total_auth_terms if parent_term is None else len(candidates),
            'equivalent_rest_calls': max(3, len(facets) + 2),
            'raw_records_exposed': 0,
        },
    }
