"""
E3: регрессии SQL-слоя EDW.

* CustomJoin и JOIN из «сырого» подзапроса (контракт Django 4.2/5.2);
* custom GROUP BY (patches/sql/compiler.py);
* направление и ключ кэша выборок subj / rel / subj_and_rel.
"""

import pytest

from django.db.models import Case, F, IntegerField, TextField, Value, When
from django.db.models.functions import Upper

from edw.models.defaults.term import Term
from edw.tests.contract.app.models import ContractEntity, ContractEntityChild, EntityRelation

pytestmark = pytest.mark.django_db


def _entities():
    return [
        ContractEntity.objects.create(name=name)
        for name in ('Alpha', 'Beta', 'Gamma')
    ]


def _relation_term(slug='related', name='Related'):
    return Term.objects.create(name=name, slug=slug,
                               attributes=Term.attributes.is_relation)


def _names(queryset):
    return sorted(queryset.values_list('name', flat=True))


# ==============================================================================
# CustomJoin / JOIN из подзапроса
# ==============================================================================

def test_group_by_produces_group_by_sql(entity_types):
    _entities()

    queryset = ContractEntity.objects.all().group_by('name')
    sql = str(queryset.query)

    assert 'GROUP BY' in sql.upper()
    assert ' GROUP_SIZE' not in sql  # extra-поле не попадает в GROUP BY
    assert sorted(queryset.values_list('name', flat=True)) == ['Alpha', 'Beta', 'Gamma']
    assert queryset.count() == 3


def test_group_by_aggregates_same_values(entity_types):
    alpha, beta, gamma = _entities()
    ContractEntity.objects.filter(pk__in=[alpha.pk, beta.pk]).update(name='Same')

    queryset = ContractEntity.objects.all().group_by('name')
    rows = list(queryset.values_list('name', 'group_size').order_by('name'))
    assert rows == [('Gamma', 1), ('Same', 2)]


def test_group_by_and_alike_polymorphic_null_singleton_safety(entity_types):
    base_a = ContractEntity.objects.create(name='BaseA')
    base_b = ContractEntity.objects.create(name='BaseB')
    empty_child = ContractEntityChild.objects.create(name='EmptyCode', code='')
    c1 = ContractEntityChild.objects.create(name='Visit1', code='PAT-42')
    c2 = ContractEntityChild.objects.create(name='Visit2', code='PAT-42')

    grouped = ContractEntity.objects.all().group_by('contractentitychild__code')
    by_pk = dict(grouped.values_list('pk', 'group_size'))

    # NULL (BaseEntity without child) and '' must never merge with each other
    assert by_pk == {
        base_a.pk: 1,
        base_b.pk: 1,
        empty_child.pk: 1,
        c2.pk: 2,
    }

    # alike on grouped key returns both visits; alike on NULL/empty returns only the singleton itself
    assert set(ContractEntity.objects.all().alike(c2.pk, 'contractentitychild__code').values_list('pk', flat=True)) == {
        c1.pk, c2.pk,
    }
    assert list(ContractEntity.objects.all().alike(base_a.pk, 'contractentitychild__code').values_list('pk', flat=True)) == [
        base_a.pk,
    ]
    assert list(ContractEntity.objects.all().alike(empty_child.pk, 'contractentitychild__code').values_list('pk', flat=True)) == [
        empty_child.pk,
    ]


def test_group_by_priority_representative_and_distinct_join_safety(entity_types):
    proband = ContractEntityChild.objects.create(name='Proband', code='FAM-1')
    mother = ContractEntityChild.objects.create(name='Mother', code='FAM-1')
    father = ContractEntityChild.objects.create(name='Father', code='FAM-1')
    solo = ContractEntity.objects.create(name='Solo')

    t1 = Term.objects.create(name='Tag1', slug='tag-1')
    t2 = Term.objects.create(name='Tag2', slug='tag-2')
    proband.terms.add(t1, t2)
    mother.terms.add(t1, t2)
    father.terms.add(t1)
    solo.terms.add(t2)

    qs = (
        ContractEntity.objects.filter(terms__in=[t1, t2])
        .distinct()
        .annotate(
            _family_group_key=Case(
                When(pk__in=[proband.pk, mother.pk, father.pk], then=Value('fam:1')),
                default=Value(None),
                output_field=TextField(),
            ),
            _group_rep_priority=Case(
                When(pk=proband.pk, then=Value(1)),
                default=Value(0),
                output_field=IntegerField(),
            ),
        )
    )
    grouped = qs.group_by('_family_group_key')
    rows = dict(grouped.values_list('pk', 'group_size'))
    # Proband (lowest pk) is selected over father (highest pk), and M2M joins do not inflate group_size
    assert rows == {proband.pk: 3, solo.pk: 1}
    # Single-column values('pk') compiles cleanly for pivot / facet_counts IN (...) subqueries
    sql, _ = grouped.order_by().values('pk').query.get_compiler(using=grouped.db).as_sql()
    assert 'group_size' not in sql.lower().split('from', 1)[0]


def test_group_by_preserves_joined_child_table_annotations_on_outer_query(entity_types):
    c1 = ContractEntityChild.objects.create(name='SameName', code='abc-1')
    c2 = ContractEntityChild.objects.create(name='SameName', code='abc-2')
    base = ContractEntity.objects.create(name='BaseOnly')

    # Pre-annotating an expression referencing a polymorphic child table JOIN (like get_summary_annotation)
    # must re-establish the JOIN cleanly on the outer grouped QuerySet without missing FROM-clause errors.
    qs = ContractEntity.objects.all().annotate(
        _child_upper=Case(
            When(contractentitychild__code__isnull=False, then=Upper(F('contractentitychild__code'))),
            default=Value(None),
            output_field=TextField(),
        )
    )
    grouped = list(qs.group_by('name').order_by('-group_size', '-pk'))
    assert [obj.pk for obj in grouped] == [c2.pk, base.pk]
    assert [obj.group_size for obj in grouped] == [2, 1]
    assert grouped[0]._child_upper == 'ABC-2'
    assert grouped[1]._child_upper is None


def test_inner_join_with_raw_subquery(entity_types):
    alpha, beta, gamma = _entities()
    inner_qs = ContractEntity.objects.raw(str(
        ContractEntity.objects.filter(pk__in=[alpha.pk, gamma.pk]).values('id').query
    ))
    joined = ContractEntity.objects.inner_join(inner_qs, 'id', 'id', 'joined_entities')
    assert _names(joined) == ['Alpha', 'Gamma']


def test_left_join_with_raw_subquery(entity_types):
    alpha, beta, gamma = _entities()
    inner_qs = ContractEntity.objects.raw(
        'SELECT id FROM {} WHERE name = %s'.format(ContractEntity._meta.db_table),
        ['Alpha'],
    )
    joined = ContractEntity.objects.left_join(inner_qs, 'id', 'id', 'joined_entities')
    compiler = joined.query.get_compiler(using=joined.db)
    custom_joins = [
        clause for clause in joined.query.alias_map.values()
        if clause.__class__.__name__ == 'CustomJoin'
    ]
    assert len(custom_joins) == 1
    join_sql, join_params = custom_joins[0].as_sql(compiler, compiler.connection)
    assert isinstance(join_params, tuple)
    assert join_params == ('Alpha',)
    assert 'LEFT OUTER JOIN' in join_sql
    assert _names(joined) == ['Alpha', 'Beta', 'Gamma']


# ==============================================================================
# subj / rel / subj_and_rel: направление связей
# ==============================================================================

def test_subj_and_rel_empty_subject_list_keeps_direction(entity_types):
    alpha, beta, _ = _entities()
    relation_term = _relation_term()
    EntityRelation.objects.create(from_entity=alpha, to_entity=beta, term=relation_term)

    # нет субъектов, прямая связь: сущности на стороне from_entity (как в rel())
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: []}, [relation_term.pk], [])) == ['Alpha']
    # нет субъектов, обратная связь: сущности на стороне to_entity (как в rel())
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: []}, [], [relation_term.pk])) == ['Beta']
    # обе стороны
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: []}, [relation_term.pk], [relation_term.pk])) == ['Alpha', 'Beta']
    # эквивалентность rel() по тому же терму без субъектов
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: []}, [relation_term.pk], [])) == _names(
        ContractEntity.objects.rel([relation_term.pk], []))


def test_subj_and_rel_non_empty_subject_list_keeps_direction(entity_types):
    alpha, beta, _ = _entities()
    relation_term = _relation_term()
    EntityRelation.objects.create(from_entity=alpha, to_entity=beta, term=relation_term)

    # прямая связь с субъектом: сущности, связанные с субъектом beta
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: [beta.pk]}, [relation_term.pk], [])) == ['Alpha']
    # обратная связь с субъектом: сущности, с которыми связан субъект alpha
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: [alpha.pk]}, [], [relation_term.pk])) == ['Beta']
    # чужой субъект не даёт совпадений
    assert _names(ContractEntity.objects.subj_and_rel(
        {relation_term.pk: [alpha.pk]}, [relation_term.pk], [])) == []


# ==============================================================================
# subj / rel / subj_and_rel: ключ кэша
# ==============================================================================

def test_subj_and_rel_cache_key_is_plain_string(entity_types):
    alpha, beta, _ = _entities()
    relation_term = _relation_term()
    EntityRelation.objects.create(from_entity=alpha, to_entity=beta, term=relation_term)

    subj_ids = [beta.pk]
    rel_f_ids = [relation_term.pk]
    queryset = ContractEntity.objects.subj_and_rel(subj_ids, rel_f_ids, [])
    base = ContractEntity.objects.all()

    # висячая запятая в _get_subj_and_rel_cache_key превращала ключ в кортеж
    cache_key = base._get_subj_and_rel_cache_key(subj_ids, rel_f_ids, [])
    assert isinstance(cache_key, str)
    assert cache_key == '{}:{}'.format(
        base._get_subj_cache_key(subj_ids), base._get_rel_cache_key(rel_f_ids, []))
    assert not cache_key.startswith('(')
    assert isinstance(queryset._cache_key, str)
    assert '(' not in queryset._cache_key

    mapping_queryset = ContractEntity.objects.subj_and_rel({relation_term.pk: subj_ids}, rel_f_ids, [])
    mapping_key = base._get_subj_and_rel_cache_key({relation_term.pk: subj_ids}, rel_f_ids, [])
    assert isinstance(mapping_key, str)
    assert not mapping_key.startswith('(')
    assert ':rel:' in mapping_key
    assert isinstance(mapping_queryset._cache_key, str)


def test_subj_and_rel_cache_keys_differ_by_mode_and_direction(entity_types):
    alpha, beta, _ = _entities()
    relation_term = _relation_term()
    EntityRelation.objects.create(from_entity=alpha, to_entity=beta, term=relation_term)

    list_key = ContractEntity.objects.subj_and_rel([beta.pk], [relation_term.pk], [])._cache_key
    mapping_key = ContractEntity.objects.subj_and_rel(
        {relation_term.pk: [beta.pk]}, [relation_term.pk], [])._cache_key
    reverse_key = ContractEntity.objects.subj_and_rel(
        {relation_term.pk: [beta.pk]}, [], [relation_term.pk])._cache_key

    # разные выборки не должны переиспользовать чужой ключ кэша
    assert len({list_key, mapping_key, reverse_key}) == 3
    # ключи стабильны между вызовами
    assert list_key == ContractEntity.objects.subj_and_rel([beta.pk], [relation_term.pk], [])._cache_key
