# -*- coding: utf-8 -*-
"""
Server-side analytical actions for ``EntityViewSet``:
- ``GET /edw/api/entities/pivot/`` & ``/edw/api/data-marts/<pk>/entities/pivot/``
- ``GET /edw/api/entities/facet-counts/`` & ``/edw/api/data-marts/<pk>/entities/facet-counts/``

Operates strictly over ``view.filter_queryset(view.get_queryset())`` and
``term_queryset_filter`` so all ``EDW_REST`` policy hooks, ``DataMart`` bounds,
and ``exact_match`` term flags are enforced identically to ``list``.
"""
from __future__ import unicode_literals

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


def _exact_match_bit():
    return int(TermModel.system_flags.exact_match)


def _bucket_semantics(semantic_rule):
    return 'exclusive' if semantic_rule == TermModel.XOR_RULE else 'overlapping'


def _serialize_term_brief(term):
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

    join_clause = (
        "FROM {through_table} et "
        "INNER JOIN {term_table} td ON td.id = et.{term_col} AND td.{active_col} = %s "
        "INNER JOIN {term_table} b ON b.id IN ({ph}) "
        "AND td.{tree_col} = b.{tree_col} "
        "AND (CASE WHEN (COALESCE(b.{flags_col}, 0) & %s) <> 0 "
        "THEN td.id = b.id "
        "ELSE td.{lft_col} BETWEEN b.{lft_col} AND b.{rght_col} END) "
        "WHERE et.{entity_col} IN ({entity_sql})"
    ).format(
        through_table=through_table,
        term_table=term_table,
        term_col=term_col,
        active_col=active_col,
        ph=ph,
        tree_col=tree_col,
        flags_col=flags_col,
        lft_col=lft_col,
        rght_col=rght_col,
        entity_col=entity_col,
        entity_sql=entity_sql,
    )
    params = [True] + list(bucket_ids) + [exact_bit] + list(entity_params)

    counts = {}
    with conn.cursor() as cursor:
        cursor.execute("SELECT b.id, COUNT(DISTINCT et.{}) {} GROUP BY b.id".format(entity_col, join_clause), params)
        for bid, cnt in cursor.fetchall():
            counts[int(bid)] = int(cnt)
        if counts:
            cursor.execute("SELECT COUNT(DISTINCT et.{}) {}".format(entity_col, join_clause), params)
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

    use_tree_order = (
        order_mode == 'tree'
        or (order_mode == 'auto' and parent_term.semantic_rule == TermModel.XOR_RULE)
    )
    if not use_tree_order:
        opts = TermModel._mptt_meta
        pool.sort(key=lambda c: (-counts.get(c.pk, 0), getattr(c, opts.left_attr)))

    selected = pool[:top_n]
    truncated = max(0, len(pool) - len(selected))
    return selected, truncated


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
        total_distinct = int(entities_qs.order_by().values('pk').distinct().count())

    opts = TermModel._mptt_meta
    row_children = list(auth_terms.filter(parent_id=rows_parent.pk).order_by(opts.left_attr))
    row_counts_all, row_assigned = _query_1d_bucket_counts(
        entities_qs, entity_sql, entity_params, db_alias, [c.pk for c in row_children]
    )
    selected_rows, row_truncated = _select_buckets(
        rows_parent, row_children, row_counts_all, top_n, include_empty, order_mode
    )
    rows_expanded = _axis_expanded_count(rows_parent, row_children, auth_terms)
    row_totals = [row_counts_all.get(c.pk, 0) for c in selected_rows]
    unassigned_rows = max(0, total_distinct - row_assigned)

    rows_sem = _bucket_semantics(rows_parent.semantic_rule)
    rows_axis = {
        'id': rows_parent.pk,
        'slug': rows_parent.slug,
        'path': rows_parent.path,
        'name': rows_parent.name,
        'semantic_rule': RULE_NAMES.get(rows_parent.semantic_rule, 'OR'),
        'bucket_semantics': rows_sem,
        'total_children_count': len(row_children),
        'truncated_children_count': row_truncated,
        'expanded_terms_count': rows_expanded,
    }

    if cols_parent is not None:
        col_children = list(auth_terms.filter(parent_id=cols_parent.pk).order_by(opts.left_attr))
        col_counts_all, col_assigned = _query_1d_bucket_counts(
            entities_qs, entity_sql, entity_params, db_alias, [c.pk for c in col_children]
        )
        selected_cols, col_truncated = _select_buckets(
            cols_parent, col_children, col_counts_all, top_n, include_empty, order_mode
        )
        cols_expanded = _axis_expanded_count(cols_parent, col_children, auth_terms)
        col_totals = [col_counts_all.get(c.pk, 0) for c in selected_cols]
        unassigned_cols = max(0, total_distinct - col_assigned)
        cells = _query_2d_matrix_counts(
            entities_qs,
            entity_sql,
            entity_params,
            db_alias,
            [c.pk for c in selected_rows],
            [c.pk for c in selected_cols],
        )
        matrix = [
            [cells.get((r.pk, c.pk), 0) for c in selected_cols]
            for r in selected_rows
        ]
        cols_sem = _bucket_semantics(cols_parent.semantic_rule)
        cols_axis = {
            'id': cols_parent.pk,
            'slug': cols_parent.slug,
            'path': cols_parent.path,
            'name': cols_parent.name,
            'semantic_rule': RULE_NAMES.get(cols_parent.semantic_rule, 'OR'),
            'bucket_semantics': cols_sem,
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
        total_distinct = int(entities_qs.order_by().values('pk').distinct().count())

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

        cand_ids = [t.pk for t in candidates]
        # Chunk candidate ids to stay well below SQLite's 999 host-parameter limit
        chunk_size = 400
        with conn.cursor() as cursor:
            for idx in range(0, len(cand_ids), chunk_size):
                chunk = cand_ids[idx:idx + chunk_size]
                ph = ', '.join(['%s'] * len(chunk))
                sql = (
                    "SELECT anc.id, COUNT(DISTINCT et.{entity_col}) "
                    "FROM {through_table} et "
                    "INNER JOIN {term_table} td ON td.id = et.{term_col} AND td.{active_col} = %s "
                    "INNER JOIN {term_table} anc ON anc.id IN ({ph}) "
                    "AND td.{tree_col} = anc.{tree_col} "
                    "AND (CASE WHEN (COALESCE(anc.{flags_col}, 0) & %s) <> 0 "
                    "THEN td.id = anc.id "
                    "ELSE td.{lft_col} BETWEEN anc.{lft_col} AND anc.{rght_col} END) "
                    "WHERE et.{entity_col} IN ({entity_sql}) "
                    "GROUP BY anc.id"
                ).format(
                    through_table=through_table,
                    term_table=term_table,
                    term_col=term_col,
                    active_col=active_col,
                    ph=ph,
                    tree_col=tree_col,
                    flags_col=flags_col,
                    lft_col=lft_col,
                    rght_col=rght_col,
                    entity_col=entity_col,
                    entity_sql=entity_sql,
                )
                params = [True] + chunk + [exact_bit] + list(entity_params)
                cursor.execute(sql, params)
                for aid, cnt in cursor.fetchall():
                    counts[int(aid)] = int(cnt)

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
                'has_more_levels': not t.is_leaf_node() and not sub_nodes,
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
