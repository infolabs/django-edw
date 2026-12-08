# -*- coding: utf-8 -*-
"""
Regression tests for the semantic-filter performance and correctness fixes
(PostgreSQL-only EDW):

* the term-facet cache key reflects every filter of the queryset;
* ``get_related_terms_ids`` is a single DISTINCT query limited to the boundary;
* list serialization loads characteristics/marks of a page in a fixed number
  of queries (no N+1) with the same values as per-entity loading;
* active descendants of non-leaf selected terms are preloaded with the tree
  (no query per term while building the filter) with exactly the old result set;
* OR over AND selections compile to a linear expression, not an exponential CNF;
* facets can be switched off, the shared-cache system check, the facet index
  migration and the CustomJoin identity.
"""
from __future__ import unicode_literals

import pytest
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from edw.checks import check_shared_cache
from edw.models.defaults.term import Term
from edw.models.entity import EntityModel, prefetch_entities_attributes
from edw.models.mixins.term.semantic_rule import SemanticRuleFilterMixin
from edw.models.sql.datastructures import CustomJoin
from edw.tests.contract.app.models import (
    AdditionalEntityCharacteristicOrMark,
    ContractEntity,
)

pytestmark = pytest.mark.django_db


def _semantic(queryset, ids):
    return queryset.semantic_filter(ids, use_cached_decompress=False, fix_it=True)


def _terms_ids_key(queryset):
    return queryset.get_terms_ids(queryset.semantic_filter_meta)._cache_key


def _attrs(getter_values):
    return [(attr.name, list(attr.values)) for attr in getter_values]


def test_terms_ids_cache_key_reflects_every_filter(entity_types):
    term = Term.objects.create(name='Facet axis', slug='facet-axis', active=True)

    active = _semantic(ContractEntity.objects.active(), [term.pk])
    same = _semantic(ContractEntity.objects.active(), [term.pk])
    inactive = _semantic(ContractEntity.objects.unactive(), [term.pk])
    narrowed = _semantic(ContractEntity.objects.active().filter(name='only-this'), [term.pk])

    assert _terms_ids_key(active) == _terms_ids_key(same)
    # Before the fix `active()`/`unactive()`/extra `.filter()` shared one key.
    assert len({_terms_ids_key(active), _terms_ids_key(inactive), _terms_ids_key(narrowed)}) == 3


def test_related_terms_ids_is_one_distinct_query_within_the_boundary(entity_types):
    axis = Term.objects.create(name='Facet axis', slug='facet-axis-x', active=True)
    leaf = Term.objects.create(name='Facet leaf', slug='facet-leaf-x', parent=axis, active=True)
    other = Term.objects.create(name='Other facet', slug='other-facet-x', active=True)
    ContractEntity.objects.create(name='Axis', active=True).terms.add(axis, other)
    for i in range(2):
        ContractEntity.objects.create(name='Leaf {}'.format(i), active=True).terms.add(leaf)

    queryset = _semantic(ContractEntity.objects.active(), [leaf.pk])
    assert getattr(queryset.semantic_filter_meta, '_has_semantic_filters', False)
    queryset._count = 20000  # the old chunked path ran 4 queries for this count
    boundary = set(queryset.semantic_filter_meta.expand().keys())

    with CaptureQueriesContext(connection) as ctx:
        result = queryset.get_related_terms_ids(queryset.semantic_filter_meta)
    assert set(result) == boundary == {axis.pk, leaf.pk}
    assert len(ctx.captured_queries) == 1, [q['sql'] for q in ctx.captured_queries]

    # without a boundary: every term of the selected entities, still one query
    plain = ContractEntity.objects.active()
    expected = set(EntityModel.terms.through.objects.filter(
        **{EntityModel._meta.get_field('terms').m2m_field_name() + '__in': plain.values('pk')}
    ).values_list('term_id', flat=True))
    with CaptureQueriesContext(connection) as ctx:
        assert set(plain.get_related_terms_ids(None)) == expected
    assert len(ctx.captured_queries) == 1


@pytest.fixture
def attribute_terms(entity_types):
    color = Term.objects.create(name='Color', slug='color', active=True,
                                attributes=Term.attributes.is_characteristic)
    red = Term.objects.create(name='Red', slug='red', parent=color, active=True)
    blue = Term.objects.create(name='Blue', slug='blue', parent=color, active=True)
    status = Term.objects.create(name='Status', slug='status', active=True,
                                 attributes=Term.attributes.is_mark)
    fresh = Term.objects.create(name='Fresh', slug='fresh', parent=status, active=True)
    return {'color': color, 'red': red, 'blue': blue, 'status': status, 'fresh': fresh}


def _make_entities(count, terms):
    entities = []
    for i in range(count):
        entity = ContractEntity.objects.create(name='Attr {}'.format(i), active=True)
        entity.terms.add(terms['red'] if i % 2 else terms['blue'])
        if i % 3 == 0:
            entity.terms.add(terms['fresh'])
        entities.append(entity)
    AdditionalEntityCharacteristicOrMark.objects.create(
        entity=entities[0], term=terms['color'], value='extra-color')
    return entities


def test_prefetched_attributes_match_per_entity_loading(attribute_terms):
    entities = _make_entities(5, attribute_terms)
    ids = [e.pk for e in entities]

    expected = {}
    for pk in ids:
        entity = ContractEntity.objects.get(pk=pk)
        expected[pk] = (_attrs(entity.characteristics), _attrs(entity.marks))

    page = list(ContractEntity.objects.filter(pk__in=ids).order_by('pk'))
    with CaptureQueriesContext(connection) as ctx:
        prefetch_entities_attributes(page)
    # one query for the terms + two for the additional characteristics/marks
    assert len(ctx.captured_queries) <= 3, [q['sql'] for q in ctx.captured_queries]

    with CaptureQueriesContext(connection) as ctx:
        actual = {e.pk: (_attrs(e.characteristics), _attrs(e.marks)) for e in page}
    assert not [q for q in ctx.captured_queries if 'entity_terms' in q['sql']
                or 'additionalentitycharacteristicormark' in q['sql']]
    assert actual == expected
    assert any(values for chars, _ in actual.values() for _, values in chars)


def test_entity_list_query_count_does_not_grow_with_page_size(api_client, attribute_terms):
    _make_entities(7, attribute_terms)

    def warm_queries(limit):
        url = '/edw/api/entities/?limit={}'.format(limit)
        assert api_client.get(url).status_code == 200  # warm EDW caches
        with CaptureQueriesContext(connection) as ctx:
            response = api_client.get(url)
        assert response.status_code == 200
        assert len(response.json()['results']['objects']) == limit
        return [q['sql'] for q in ctx.captured_queries]

    small, large = warm_queries(2), warm_queries(7)
    assert len(small) == len(large), '\n'.join(large)


def test_list_calls_the_summary_batch_hook_once_per_model(api_client, attribute_terms, monkeypatch):
    _make_entities(4, attribute_terms)
    calls = []

    def hook(cls, entities, context=None):
        calls.append((cls, sorted(e.pk for e in entities), 'request' in (context or {})))

    monkeypatch.setattr(ContractEntity, 'prefetch_summary_extra', classmethod(hook))
    response = api_client.get('/edw/api/entities/?limit=3')
    assert response.status_code == 200
    page_ids = sorted(o['id'] for o in response.json()['results']['objects'])
    assert calls == [(ContractEntity, page_ids, True)]


def _old_make_leaf_filters(self, field_name):
    from django.db import models
    if self.active and self.pk is not None:
        ids = [self.pk] if self.is_leaf_node() else list(
            self.get_descendants(include_self=True).active().values_list('id', flat=True))
        return [models.Q(**{field_name + '__in': ids})] if len(ids) > 1 else [models.Q(**{field_name: ids[0]})]
    return []


def test_non_leaf_selection_reuses_preloaded_descendants_with_identical_results(entity_types, monkeypatch):
    area = Term.objects.create(name='Area', slug='area', active=True, semantic_rule=Term.OR_RULE)
    north = Term.objects.create(name='North', slug='north', parent=area, active=True)
    north_one = Term.objects.create(name='North-1', slug='north-1', parent=north, active=True)
    north_off = Term.objects.create(name='North-off', slug='north-off', parent=north, active=False)
    south = Term.objects.create(name='South', slug='south', parent=area, active=True)
    other = Term.objects.create(name='Other', slug='other-tree', active=True)

    for term in (area, north, north_one, north_off, south, other):
        ContractEntity.objects.create(name='Tagged {}'.format(term.slug), active=True).terms.add(term)

    def selected(ids):
        return set(_semantic(ContractEntity.objects.active(), ids).values_list('pk', flat=True))

    selections = ([north.pk], [area.pk], [north.pk, other.pk], [north_one.pk, south.pk])
    new_results = [selected(ids) for ids in selections]

    tree = Term.decompress([north.pk], fix_it=True)
    assert sorted(tree[north.pk].term._active_descendants_ids) == sorted([north.pk, north_one.pk])
    with CaptureQueriesContext(connection) as ctx:
        filters = tree.root.term.make_filters(term_info=tree.root, field_name='term')
        expression = tree.root.term.make_expression(term_info=tree.root, field_name='term')
    assert filters and expression is not None and len(ctx.captured_queries) == 0

    monkeypatch.setattr(SemanticRuleFilterMixin, 'make_leaf_filters', _old_make_leaf_filters)
    old_results = [selected(ids) for ids in selections]

    assert new_results == old_results
    north_only = ContractEntity.objects.get(name='Tagged north-off').pk
    assert north_only not in new_results[0]
    assert all(new_results)


@pytest.fixture
def profile_terms(entity_types):
    """OR axis over 3 AND terms, each with 3 OR parts of 2 leaves (CNF: 3 ** 3 = 27 clauses)."""
    profile = Term.objects.create(name='Profile', slug='profile', active=True, semantic_rule=Term.OR_RULE)
    leaves = {}
    for p in range(3):
        complex_term = Term.objects.create(name='Complex {}'.format(p), slug='complex-{}'.format(p),
                                           parent=profile, active=True, semantic_rule=Term.AND_RULE)
        for s in range(3):
            part = Term.objects.create(name='C{} part {}'.format(p, s), slug='c{}-s{}'.format(p, s),
                                       parent=complex_term, active=True, semantic_rule=Term.OR_RULE)
            for leaf in range(2):
                leaves[(p, s, leaf)] = Term.objects.create(
                    name='C{} S{} L{}'.format(p, s, leaf), slug='c{}-s{}-l{}'.format(p, s, leaf),
                    parent=part, active=True)
    return profile, leaves


def test_or_over_and_selection_is_compiled_without_cnf_explosion(profile_terms):
    profile, leaves = profile_terms
    combos = [
        (leaves[(0, 0, 0)], leaves[(0, 1, 1)], leaves[(0, 2, 0)]),   # satisfies complex 0
        (leaves[(1, 0, 1)], leaves[(1, 1, 0)], leaves[(1, 2, 1)]),   # satisfies complex 1
        (leaves[(2, 0, 0)], leaves[(2, 1, 0)]),                      # 2 of 3 parts of complex 2
        (leaves[(0, 0, 1)], leaves[(1, 1, 1)], leaves[(2, 2, 1)]),   # parts of different complexes
        (profile,),                                                  # the OR axis itself
    ]
    for i, terms in enumerate(combos):
        ContractEntity.objects.create(name='Profile {}'.format(i), active=True).terms.add(*terms)
    selection = [leaf.pk for leaf in leaves.values()]

    def run(cnf_limit):
        with override_settings(EDW_SEMANTIC_FILTER={'cnf_limit': cnf_limit}):
            queryset = _semantic(ContractEntity.objects.active(), selection)
            return set(queryset.values_list('name', flat=True)), str(queryset.query).upper().count('EXISTS')

    cnf_names, cnf_exists = run(10 ** 6)
    expr_names, expr_exists = run(16)
    assert expr_names == cnf_names == {'Profile 0', 'Profile 1', 'Profile 4'}
    assert cnf_exists == 27
    assert expr_exists == 1 + 3 * 3  # the OR axis term plus one EXISTS per part


def test_term_facets_can_be_switched_off(api_client, entity_types):
    term = Term.objects.create(name='Facet', slug='facet-off', active=True)
    ContractEntity.objects.create(name='Faceted', active=True).terms.add(term)

    meta = api_client.get('/edw/api/entities/').json()['results']['meta']
    assert isinstance(meta['potential_terms_ids'], list) and isinstance(meta['real_terms_ids'], list)

    meta = api_client.get('/edw/api/entities/', {'facets': 'false'}).json()['results']['meta']
    assert meta['potential_terms_ids'] is None and meta['real_terms_ids'] is None

    with override_settings(EDW_REST={'term_facets': False}):
        meta = api_client.get('/edw/api/entities/').json()['results']['meta']
    assert meta['potential_terms_ids'] is None

    assert api_client.get('/edw/api/entities/', {'facets': 'maybe'}).status_code == 400


def test_process_local_cache_is_reported_by_system_check():
    local = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    shared = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': 'redis://x'}}
    with override_settings(DEBUG=False, CACHES=local):
        assert [w.id for w in check_shared_cache()] == ['edw.W001']
    with override_settings(DEBUG=False, CACHES=shared):
        assert check_shared_cache() == []
    with override_settings(DEBUG=True, CACHES=local):
        assert check_shared_cache() == []


def test_entity_terms_term_entity_index_is_created_by_migration():
    terms_field = EntityModel._meta.get_field('terms')
    through = terms_field.remote_field.through
    columns = [through._meta.get_field(terms_field.m2m_reverse_field_name()).column,
               through._meta.get_field(terms_field.m2m_field_name()).column]
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, through._meta.db_table)
    assert any(info['index'] and info['columns'] == columns for info in constraints.values()), constraints


def test_custom_join_identity_includes_subquery_params():
    field = EntityModel._meta.get_field('terms')
    first = CustomJoin('SELECT 1 WHERE x = %s', [1], 'parent', 'J1', 'INNER JOIN', field, False, (('a', 'b'),))
    same = CustomJoin('SELECT 1 WHERE x = %s', [1], 'parent', 'J1', 'INNER JOIN', field, False, (('a', 'b'),))
    other = CustomJoin('SELECT 1 WHERE x = %s', [2], 'parent', 'J1', 'INNER JOIN', field, False, (('a', 'b'),))
    assert first == same
    assert first != other
