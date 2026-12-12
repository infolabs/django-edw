# -*- coding: utf-8 -*-
"""
Pluggable full-text and typo-tolerant search backends for ``django-edw``.

Replaces the legacy ``django-haystack`` / ``drf-haystack`` integration with:
- ``PostgresSearchBackend``: native PostgreSQL 16 ``pg_catalog`` bilingual FTS
  (``'russian'`` + ``'english'`` weighted ``tsvector``, ``websearch_to_tsquery``,
  prefix ``to_tsquery(':*')``, ``ts_rank``, ``ё -> е`` folding) plus bounded 3-gram
  typo recovery — requiring zero external ``pg_extension`` or JVM services;
- ``SqliteFallbackSearchBackend``: consistent multi-token ``ё/е`` + lightweight
  RU/EN morphological stem + 3-gram Sørensen–Dice fallback for SQLite dev/tests;
- ``BaseSearchBackend``: extension point via ``EDW_SEARCH['backend']`` for custom
  OpenSearch / Elasticsearch / vector adapters in large-scale deployments.
"""
from __future__ import unicode_literals

from django.db import connections
from django.db.models import Case, F, FloatField, Func, IntegerField, Q, TextField, Value, When
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError

from edw import settings as edw_settings
from edw.search.normalize import (
    build_prefix_tsquery,
    extract_interior_trigrams,
    fold_search_text,
    light_stem,
    tokenize_search_query,
    trigram_word_similarity,
)


def _validate_and_fold_query(raw_query, param_name='search'):
    if raw_query is None:
        return ''
    text = str(raw_query).strip()
    if not text:
        return ''
    max_len = int(edw_settings.get_search_setting('max_query_length', 200))
    if '\x00' in text or len(text) > max_len:
        raise ValidationError({
            param_name: _('Search query is too long or contains invalid characters (max %(max)s).') % {
                'max': max_len,
            }
        })
    return fold_search_text(text)


def _preserve_ranked_pks(queryset, ranked_pks):
    if not ranked_pks:
        return queryset.none()
    order_cases = [When(pk=pk, then=Value(idx)) for idx, pk in enumerate(ranked_pks)]
    return (
        queryset.filter(pk__in=ranked_pks)
        .annotate(_edw_search_pos=Case(*order_cases, default=Value(len(ranked_pks)), output_field=IntegerField()))
        .order_by('_edw_search_pos', 'pk')
    )


def _score_term_row(folded_query, tokens, stems, name, slug, path, fuzzy_threshold):
    """Score a ``(name, slug, path)`` tuple for relevance and typo recovery."""
    n_fold = fold_search_text(name)
    s_fold = fold_search_text(slug)
    p_fold = fold_search_text(path)
    haystack = '{} {} {}'.format(s_fold, n_fold, p_fold).strip()
    haystack_words = tokenize_search_query('{} {}'.format(s_fold.replace('-', ' '), n_fold), max_tokens=64)
    haystack_stems = [light_stem(w) for w in haystack_words]

    if s_fold == folded_query or n_fold == folded_query:
        return 100.0
    if s_fold.startswith(folded_query) or n_fold.startswith(folded_query):
        return 85.0
    if folded_query in n_fold or folded_query in s_fold:
        return 75.0

    # Multi-token exact/prefix/stem AND match (any word order)
    if tokens:
        all_matched = True
        token_bonus = 0.0
        for tok, st in zip(tokens, stems):
            if tok in haystack:
                token_bonus += 10.0
            elif len(st) >= 4 and any(hw.startswith(st) or hs.startswith(st) or st.startswith(hs)
                                      for hw, hs in zip(haystack_words, haystack_stems) if len(hs) >= 4):
                token_bonus += 7.0
            else:
                all_matched = False
                break
        if all_matched:
            return 50.0 + min(20.0, token_bonus)

    # Fuzzy 3-gram similarity fallback
    sim_name = trigram_word_similarity(folded_query, n_fold)
    sim_slug = trigram_word_similarity(folded_query, s_fold.replace('-', ' '))
    sim = max(sim_name, sim_slug)
    if sim >= fuzzy_threshold:
        return 10.0 + sim * 30.0
    return 0.0


class BaseSearchBackend(object):
    """Abstract contract for ``django-edw`` full-text search adapters."""

    supports_ranking = True

    def search_terms(self, queryset, query, request=None, view=None, apply_ranking=True):
        raise NotImplementedError

    def search_entities(self, queryset, query, request=None, view=None, search_fields=None):
        raise NotImplementedError


class PostgresSearchBackend(BaseSearchBackend):
    """
    PostgreSQL 16 native full-text search backend using built-in ``pg_catalog``
    ``tsvector`` / ``tsquery`` (``'russian'`` + ``'english'`` + ``'simple'``)
    and bounded 3-gram typo recovery.
    """

    def search_terms(self, queryset, query, request=None, view=None, apply_ranking=True):
        folded = _validate_and_fold_query(query)
        if not folded:
            return queryset

        from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector

        tokens = tokenize_search_query(folded)
        prefix_raw = build_prefix_tsquery(folded, operator='&')

        name_fold_expr = Func(
            F('name'), Value('Ёё'), Value('ее'),
            function='translate', output_field=TextField(),
        )
        qs = queryset.annotate(_edw_name_fold=name_fold_expr)

        vector = (
            SearchVector('slug', weight='A', config='simple')
            + SearchVector('_edw_name_fold', weight='B', config='russian')
            + SearchVector('name', weight='B', config='english')
            + SearchVector('path', weight='C', config='simple')
        )

        ts_query = (
            SearchQuery(folded, config='russian', search_type='websearch')
            | SearchQuery(folded, config='english', search_type='websearch')
        )
        if prefix_raw:
            ts_query = (
                ts_query
                | SearchQuery(prefix_raw, config='russian', search_type='raw')
                | SearchQuery(prefix_raw, config='english', search_type='raw')
            )

        token_q = Q()
        for tok in tokens:
            token_q &= (
                Q(_edw_name_fold__icontains=tok)
                | Q(slug__icontains=tok)
                | Q(path__icontains=tok)
            )

        match_q = Q(_edw_fts_vec=ts_query)
        if tokens:
            match_q = match_q | token_q

        primary_qs = qs.annotate(_edw_fts_vec=vector).filter(match_q)
        if apply_ranking:
            primary_qs = primary_qs.annotate(
                _edw_exact_boost=Case(
                    When(Q(slug__iexact=folded) | Q(_edw_name_fold__iexact=folded), then=Value(3)),
                    When(Q(slug__istartswith=folded) | Q(_edw_name_fold__istartswith=folded), then=Value(2)),
                    When(Q(_edw_name_fold__icontains=folded) | Q(slug__icontains=folded), then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
                _edw_fts_rank=SearchRank(vector, ts_query, cover_density=True),
            ).order_by('-_edw_exact_boost', '-_edw_fts_rank', 'level', 'lft', 'pk')

        fuzzy_enabled = bool(edw_settings.get_search_setting('fuzzy_enabled', True))
        min_hits = int(edw_settings.get_search_setting('fuzzy_min_primary_hits', 3))
        if not fuzzy_enabled or len(folded) < 4:
            return primary_qs

        primary_pks = list(primary_qs.values_list('pk', flat=True)[:max(min_hits, 25)])
        if len(primary_pks) >= min_hits:
            return primary_qs

        # Bounded 3-gram typo fallback over interior character trigrams
        trigrams = extract_interior_trigrams(folded, max_trigrams=8)
        if not trigrams:
            return primary_qs
        tri_q = Q()
        for tri in trigrams:
            tri_q |= Q(_edw_name_fold__icontains=tri) | Q(slug__icontains=tri)

        max_cands = int(edw_settings.get_search_setting('fuzzy_max_candidates', 400))
        threshold = float(edw_settings.get_search_setting('fuzzy_threshold', 0.38))
        stems = [light_stem(t) for t in tokens]
        cand_rows = list(
            qs.filter(tri_q)
            .exclude(pk__in=primary_pks)
            .order_by('level', 'lft', 'pk')
            .values_list('pk', 'name', 'slug', 'path', 'level')[:max_cands]
        )
        scored_fuzzy = []
        for pk, name, slug, path, level in cand_rows:
            score = _score_term_row(folded, tokens, stems, name, slug, path, threshold)
            if score > 0.0:
                scored_fuzzy.append((round(score, 4), level or 0, len(name or ''), pk))
        if not scored_fuzzy:
            return primary_qs

        scored_fuzzy.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
        merged_pks = primary_pks + [pk for _, _, _, pk in scored_fuzzy]
        if not apply_ranking:
            return queryset.filter(pk__in=merged_pks)
        return _preserve_ranked_pks(queryset, merged_pks)

    def search_entities(self, queryset, query, request=None, view=None, search_fields=None):
        folded = _validate_and_fold_query(query)
        if not folded:
            return queryset
        tokens = tokenize_search_query(folded)
        fields = tuple(search_fields or ())
        if not fields:
            return _generic_entity_token_filter(queryset, folded, tokens, is_postgres=True)
        return _multi_field_entity_fts(queryset, folded, tokens, fields, is_postgres=True)


class SqliteFallbackSearchBackend(BaseSearchBackend):
    """
    SQLite / non-PostgreSQL search backend providing ``ё -> е`` normalization,
    multi-token ``AND`` matching, lightweight RU/EN stem matching, and 3-gram
    typo tolerance so dev and unit-test environments match PostgreSQL behavior.
    """

    def search_terms(self, queryset, query, request=None, view=None, apply_ranking=True):
        folded = _validate_and_fold_query(query)
        if not folded:
            return queryset

        tokens = tokenize_search_query(folded)
        stems = [light_stem(t) for t in tokens]
        fuzzy_enabled = bool(edw_settings.get_search_setting('fuzzy_enabled', True))
        threshold = float(edw_settings.get_search_setting('fuzzy_threshold', 0.38)) if fuzzy_enabled else 2.0
        max_cands = int(edw_settings.get_search_setting('fuzzy_max_candidates', 400))

        # Note: SQLite's C ``LIKE`` is case-insensitive only for ASCII characters, not Cyrillic,
        # so evaluating over bounded candidate rows in Python guarantees accurate Unicode + ``ё/е`` matching.
        rows = list(queryset.values_list('pk', 'name', 'slug', 'path', 'level', 'lft')[:max_cands * 4])
        scored = []
        for pk, name, slug, path, level, lft in rows:
            score = _score_term_row(folded, tokens, stems, name, slug, path, threshold)
            if score > 0.0:
                scored.append((score, level or 0, lft or 0, pk))

        if not scored:
            return queryset.none()
        if not apply_ranking:
            return queryset.filter(pk__in=[item[3] for item in scored])

        scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
        return _preserve_ranked_pks(queryset, [item[3] for item in scored])

    def search_entities(self, queryset, query, request=None, view=None, search_fields=None):
        folded = _validate_and_fold_query(query)
        if not folded:
            return queryset
        tokens = tokenize_search_query(folded)
        fields = tuple(search_fields or ())
        if not fields:
            return _generic_entity_token_filter(queryset, folded, tokens, is_postgres=False)
        return _multi_field_entity_fts(queryset, folded, tokens, fields, is_postgres=False)


class DefaultSearchBackend(BaseSearchBackend):
    """Auto-dispatches to ``PostgresSearchBackend`` on PostgreSQL and ``SqliteFallbackSearchBackend`` otherwise."""

    def __init__(self):
        self._pg = PostgresSearchBackend()
        self._fallback = SqliteFallbackSearchBackend()

    def _for_queryset(self, queryset):
        vendor = connections[queryset.db].vendor
        return self._pg if vendor == 'postgresql' else self._fallback

    def search_terms(self, queryset, query, request=None, view=None, apply_ranking=True):
        return self._for_queryset(queryset).search_terms(
            queryset, query, request=request, view=view, apply_ranking=apply_ranking,
        )

    def search_entities(self, queryset, query, request=None, view=None, search_fields=None):
        return self._for_queryset(queryset).search_entities(
            queryset, query, request=request, view=view, search_fields=search_fields,
        )


def _yo_variants(tok):
    out = [tok]
    e_positions = [idx for idx, ch in enumerate(tok) if ch == 'е']
    for idx in e_positions[:5]:
        cand = tok[:idx] + 'ё' + tok[idx + 1:]
        if cand not in out:
            out.append(cand)
    return out


def _sqlite_case_variants(tok):
    out = list(_yo_variants(tok))
    for item in list(out):
        for cand in (item.capitalize(), item.upper()):
            if cand not in out:
                out.append(cand)
    return out


def _generic_entity_token_filter(queryset, folded, tokens, is_postgres):
    """Fallback entity search over related active term names/slugs and numeric PK when no fields are declared."""
    qs = queryset
    for tok in (tokens or [folded]):
        variants = _yo_variants(tok) if is_postgres else _sqlite_case_variants(tok)
        st = light_stem(tok)
        if len(st) >= 4 and st != tok:
            variants.extend(_yo_variants(st) if is_postgres else _sqlite_case_variants(st))
        tok_q = Q(terms__slug__icontains=tok)
        for v in dict.fromkeys(variants):
            tok_q |= Q(terms__name__icontains=v)
        if tok.isdigit():
            tok_q |= Q(pk=int(tok))
        # Separate .filter() per token so multi-token queries match across distinct M2M terms on the same entity.
        qs = qs.filter(tok_q)
    return qs.distinct()


def _multi_field_entity_fts(queryset, folded, tokens, fields, is_postgres):
    """Multi-token ``AND`` across declared ``search_fields`` (plus PostgreSQL ``SearchVector`` when available)."""
    token_and = Q()
    for tok in (tokens or [folded]):
        per_tok = Q()
        for field_name in fields:
            per_tok |= Q(**{'{}__icontains'.format(field_name): tok})
            if 'е' in tok:
                per_tok |= Q(**{'{}__icontains'.format(field_name): tok.replace('е', 'ё')})
        if tok.isdigit():
            per_tok |= Q(pk=int(tok))
        token_and &= per_tok

    if not is_postgres:
        return queryset.filter(token_and).distinct()

    from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector

    vec = None
    for field_name in fields:
        part = (
            SearchVector(field_name, config='russian')
            + SearchVector(field_name, config='english')
        )
        vec = part if vec is None else (vec + part)
    prefix_raw = build_prefix_tsquery(folded, operator='&')
    ts_q = (
        SearchQuery(folded, config='russian', search_type='websearch')
        | SearchQuery(folded, config='english', search_type='websearch')
    )
    if prefix_raw:
        ts_q = (
            ts_q
            | SearchQuery(prefix_raw, config='russian', search_type='raw')
            | SearchQuery(prefix_raw, config='english', search_type='raw')
        )
    return (
        queryset.annotate(_edw_ent_sv=vec)
        .filter(token_and | Q(_edw_ent_sv=ts_q))
        .annotate(_edw_ent_rank=SearchRank(vec, ts_q, cover_density=True))
        .distinct()
    )


def get_search_backend():
    """Instantiate the configured ``EDW_SEARCH['backend']`` class."""
    backend_path = edw_settings.get_search_setting(
        'backend', 'edw.search.backends.DefaultSearchBackend',
    )
    if isinstance(backend_path, str):
        cls = import_string(backend_path)
        return cls()
    if callable(backend_path):
        return backend_path()
    return backend_path
