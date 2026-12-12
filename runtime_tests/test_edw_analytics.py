# -*- coding: utf-8 -*-
"""
Runtime contract tests for server-side analytical actions (``pivot``,
``facet-counts``), ``exact_match`` term flag, and ``data_mart_principal_scope``.
"""
from __future__ import unicode_literals

import pytest
from django.test import override_settings

from edw.models.defaults.term import Term
from edw.tests.contract.app.models import ContractEntity, DataMart

pytestmark = pytest.mark.django_db


def test_entity_pivot_overlapping_and_exclusive_axes_and_unassigned(api_client, entity_types):
    groups = Term.objects.create(
        name='Disease groups', slug='disease-groups', semantic_rule=Term.OR_RULE, active=True,
    )
    neuro = Term.objects.create(
        name='Neuromuscular', slug='neuromuscular', parent=groups, semantic_rule=Term.OR_RULE, active=True,
    )
    neuro_sub1 = Term.objects.create(
        name='CMT', slug='cmt', parent=neuro, semantic_rule=Term.OR_RULE, active=True,
    )
    neuro_sub2 = Term.objects.create(
        name='SMA', slug='sma', parent=neuro, semantic_rule=Term.OR_RULE, active=True,
    )
    cardio = Term.objects.create(
        name='Cardio', slug='cardio', parent=groups, semantic_rule=Term.OR_RULE, active=True,
    )

    years = Term.objects.create(
        name='Added year', slug='added-year', semantic_rule=Term.XOR_RULE, active=True,
    )
    y2025 = Term.objects.create(name='2025', slug='y-2025', parent=years, active=True)
    y2026 = Term.objects.create(name='2026', slug='y-2026', parent=years, active=True)
    y2027 = Term.objects.create(name='2027', slug='y-2027', parent=years, active=True)

    # e1 has BOTH grandchildren of neuro (must count ONCE in neuro!) AND cardio, in 2025
    e1 = ContractEntity.objects.create(name='Case 1', active=True)
    e1.terms.add(neuro_sub1, neuro_sub2, cardio, y2025)

    # e2 has neuro_sub1 in 2026
    e2 = ContractEntity.objects.create(name='Case 2', active=True)
    e2.terms.add(neuro_sub1, y2026)

    # e3 has no disease group, in 2026 -> unassigned on rows=disease-groups
    e3 = ContractEntity.objects.create(name='Case 3', active=True)
    e3.terms.add(y2026)

    mart = DataMart.objects.create(name='Cases mart', slug='cases-mart', active=True)
    mart.terms.add(entity_types['root'])

    resp = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'disease-groups', 'cols': 'added-year'},
    )
    assert resp.status_code == 200, resp.content[:500]
    body = resp.json()

    assert body['total_distinct_entities'] == 3
    assert body['small_cells_suppressed'] is False
    assert body['bucket_semantics'] == 'overlapping'
    assert body['rows_axis']['bucket_semantics'] == 'overlapping'
    assert body['cols_axis']['bucket_semantics'] == 'exclusive'
    assert body['unassigned_count'] == {'rows': 1, 'cols': 0}

    assert [r['slug'] for r in body['rows']] == ['neuromuscular', 'cardio']
    assert [c['slug'] for c in body['cols']] == ['y-2025', 'y-2026']
    assert body['row_totals'] == [2, 1]
    assert body['col_totals'] == [1, 2]
    assert body['matrix'] == [
        [1, 1],
        [1, 0],
    ]

    # include_empty=true brings y-2027 in natural tree order
    resp_empty = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'added-year', 'include_empty': 'true'},
    )
    assert resp_empty.status_code == 200
    b2 = resp_empty.json()
    assert b2['bucket_semantics'] == 'exclusive'
    assert [r['slug'] for r in b2['rows']] == ['y-2025', 'y-2026', 'y-2027']
    assert b2['row_totals'] == [1, 2, 0]


def test_entity_facet_counts_and_authorized_scope_outside_datamart_terms(api_client, entity_types):
    allowed_axis = Term.objects.create(name='Allowed axis', slug='allowed-axis', active=True)
    a1 = Term.objects.create(name='Bucket A', slug='bucket-a', parent=allowed_axis, active=True)
    a2 = Term.objects.create(name='Bucket B', slug='bucket-b', parent=allowed_axis, active=True)

    secret_axis = Term.objects.create(name='Secret axis', slug='secret-axis', active=True)
    s1 = Term.objects.create(name='Secret 1', slug='secret-1', parent=secret_axis, active=True)

    e1 = ContractEntity.objects.create(name='E1', active=True)
    e1.terms.add(a1, s1)
    e2 = ContractEntity.objects.create(name='E2', active=True)
    e2.terms.add(a1, a2)

    # Note: allowed_axis is intentionally NOT in mart.terms
    mart = DataMart.objects.create(name='Scoped mart', slug='scoped-mart', active=True)
    mart.terms.add(entity_types['root'])

    def only_public_terms(qs, request=None, view=None):
        return qs.exclude(pk__in=[secret_axis.pk, s1.pk])

    with override_settings(EDW_REST={'term_queryset_filter': only_public_terms}):
        ok = api_client.get(
            '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
            {'rows': 'allowed-axis'},
        )
        assert ok.status_code == 200, ok.content[:400]
        assert ok.json()['row_totals'] == [2, 1]

        denied = api_client.get(
            '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
            {'rows': 'secret-axis'},
        )
        assert denied.status_code == 400

        facets = api_client.get(
            '/edw/api/data-marts/{}/entities/facet-counts/'.format(mart.pk),
            {'parent': 'allowed-axis', 'branch_limit': 1},
        )
        assert facets.status_code == 200, facets.content[:400]
        fbody = facets.json()
        assert fbody['total_distinct_entities'] == 2
        assert fbody['truncated_roots_count'] == 1
        assert len(fbody['facets']) == 1
        assert fbody['facets'][0]['slug'] == 'bucket-a'
        assert fbody['facets'][0]['entity_count'] == 2


def test_exact_match_term_flag_in_semantic_filter_real_terms_and_pivot(api_client, entity_types):
    excl_root = Term.objects.create(
        name='Excluded HPO', slug='hpo-excluded', semantic_rule=Term.OR_RULE, active=True,
    )
    seizures_excl = Term.objects.create(
        name='Seizures (excluded)',
        slug='hp-seizures-excl',
        parent=excl_root,
        semantic_rule=Term.OR_RULE,
        system_flags=Term.system_flags.exact_match,
        active=True,
    )
    focal_excl = Term.objects.create(
        name='Focal seizures (excluded)',
        slug='hp-focal-excl',
        parent=seizures_excl,
        semantic_rule=Term.OR_RULE,
        system_flags=Term.system_flags.exact_match,
        active=True,
    )

    cohort_tag = Term.objects.create(name='Cohort', slug='cohort-tag', active=True)
    c_only_focal = Term.objects.create(name='Only focal', slug='only-focal', parent=cohort_tag, active=True)
    c_broad = Term.objects.create(name='Broad', slug='broad', parent=cohort_tag, active=True)

    # p1 only excluded focal seizures (NOT all seizures)
    p1 = ContractEntity.objects.create(name='Patient focal only', active=True)
    p1.terms.add(focal_excl, c_only_focal)

    # p2 excluded seizures -> downward closure materialized both seizures_excl and focal_excl
    p2 = ContractEntity.objects.create(name='Patient no seizures', active=True)
    p2.terms.add(seizures_excl, focal_excl, c_broad)

    mart = DataMart.objects.create(name='Excl mart', slug='excl-mart', active=True)
    mart.terms.add(entity_types['root'], excl_root, cohort_tag)

    # Selecting seizures_excl must match ONLY p2, never p1!
    res_seiz = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(mart.pk),
        {'terms': str(seizures_excl.pk)},
    )
    assert res_seiz.status_code == 200
    assert [o['id'] for o in res_seiz.json()['results']['objects']] == [p2.pk]

    # When narrowed to c_only_focal (only p1), real_terms_ids must contain focal_excl and excl_root,
    # and MUST NOT contain seizures_excl (so sidebar dims seizures_excl accurately).
    res_p1 = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(mart.pk),
        {'terms': str(c_only_focal.pk)},
    )
    assert res_p1.status_code == 200
    real_ids = set(res_p1.json()['results']['meta']['real_terms_ids'])
    assert focal_excl.pk in real_ids
    assert excl_root.pk in real_ids
    assert seizures_excl.pk not in real_ids

    # Pivot on seizures_excl shows child focal_excl=2, and pivot on excl_root shows seizures_excl=1 (not 2!)
    piv = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': excl_root.path},
    )
    assert piv.status_code == 200
    assert piv.json()['row_totals'] == [1]
    assert piv.json()['rows'][0]['exact_match'] is True


def test_data_mart_principal_scope_hook_restricts_agent_without_hiding_from_humans(
    api_client, regular_user, superuser, entity_types
):
    mart_a = DataMart.objects.create(name='Mart A', slug='mart-a', active=True)
    mart_b = DataMart.objects.create(name='Mart B', slug='mart-b', active=True)
    mart_a.terms.add(entity_types['root'])
    mart_b.terms.add(entity_types['root'])
    axis = Term.objects.create(name='Axis', slug='axis-scope', active=True)
    leaf = Term.objects.create(name='Leaf', slug='leaf-scope', parent=axis, active=True)
    ent = ContractEntity.objects.create(name='Scoped ent', active=True)
    ent.terms.add(leaf)

    def agent_scope(qs, request=None, view=None):
        user = getattr(request, 'user', None)
        if user and getattr(user, 'username', '') == regular_user.username:
            return qs.filter(pk=mart_a.pk)
        return qs

    with override_settings(EDW_REST={'data_mart_principal_scope': agent_scope}):
        api_client.force_authenticate(user=regular_user)
        dm_list = api_client.get('/edw/api/data-marts/').json()
        slugs = [d['slug'] for d in dm_list['results']]
        assert slugs == ['mart-a']

        assert api_client.get('/edw/api/data-marts/{}/entities/'.format(mart_a.pk)).status_code == 200
        assert api_client.get('/edw/api/data-marts/{}/entities/'.format(mart_b.pk)).status_code == 404
        assert api_client.get(
            '/edw/api/data-marts/{}/entities/pivot/'.format(mart_b.pk),
            {'rows': 'axis-scope'},
        ).status_code == 404

        # Human user without principal scope still sees both marts
        api_client.force_authenticate(user=superuser)
        dm_all = api_client.get('/edw/api/data-marts/').json()
        all_slugs = {d['slug'] for d in dm_all['results']}
        assert {'mart-a', 'mart-b'} <= all_slugs


def test_semantic_not_operator_signed_terms_exclude_terms_and_datamart_exclusions(api_client, entity_types):
    groups = Term.objects.create(
        name='Groups NOT', slug='groups-not', semantic_rule=Term.OR_RULE, active=True,
    )
    neuro = Term.objects.create(
        name='Neuro NOT', slug='neuro-not', parent=groups, semantic_rule=Term.OR_RULE, active=True,
    )
    cmt = Term.objects.create(name='CMT NOT', slug='cmt-not', parent=neuro, active=True)
    sma = Term.objects.create(name='SMA NOT', slug='sma-not', parent=neuro, active=True)
    epilepsy = Term.objects.create(name='Epilepsy NOT', slug='epilepsy-not', parent=groups, active=True)

    kinship = Term.objects.create(
        name='Kinship XOR', slug='kinship-xor', semantic_rule=Term.XOR_RULE, active=True,
    )
    proband = Term.objects.create(name='Proband', slug='proband-not', parent=kinship, active=True)
    mother = Term.objects.create(name='Mother', slug='mother-not', parent=kinship, active=True)
    sibling = Term.objects.create(name='Sibling', slug='sibling-not', parent=kinship, active=True)

    excl_hpo_root = Term.objects.create(
        name='Excluded HPO NOT', slug='excl-hpo-not', semantic_rule=Term.OR_RULE, active=True,
    )
    seiz_excl = Term.objects.create(
        name='Seizures excl',
        slug='seiz-excl-not',
        parent=excl_hpo_root,
        system_flags=Term.system_flags.exact_match,
        active=True,
    )
    focal_excl = Term.objects.create(
        name='Focal seizures excl',
        slug='focal-excl-not',
        parent=seiz_excl,
        system_flags=Term.system_flags.exact_match,
        active=True,
    )

    secret_term = Term.objects.create(name='Secret NOT', slug='secret-not', active=True)

    # e1: CMT + Proband + focal_excl
    e1 = ContractEntity.objects.create(name='E1 CMT proband', active=True)
    e1.terms.add(cmt, proband, focal_excl)

    # e2: SMA + Proband + seiz_excl + focal_excl
    e2 = ContractEntity.objects.create(name='E2 SMA proband', active=True)
    e2.terms.add(sma, proband, seiz_excl, focal_excl)

    # e3: CMT + Epilepsy + Mother + secret_term
    e3 = ContractEntity.objects.create(name='E3 CMT+Epilepsy mother', active=True)
    e3.terms.add(cmt, epilepsy, mother, secret_term)

    # e4: Epilepsy + Sibling
    e4 = ContractEntity.objects.create(name='E4 Epilepsy sibling', active=True)
    e4.terms.add(epilepsy, sibling)

    mart = DataMart.objects.create(name='NOT Mart', slug='not-mart', active=True)
    mart.terms.add(entity_types['root'], groups, kinship, excl_hpo_root)

    # 1) Parent [+] + Child [-]: neuro AND NOT sma -> matches e1 and e3 (excludes e2)
    r1 = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(mart.pk),
        {'terms': '{},-{}'.format(neuro.pk, sma.pk)},
    )
    assert r1.status_code == 200, r1.content[:400]
    b1 = r1.json()
    assert {o['id'] for o in b1['results']['objects']} == {e1.pk, e3.pk}
    assert b1['results']['meta']['terms_ids'] == [neuro.pk, -sma.pk]
    real_1 = set(b1['results']['meta']['real_terms_ids'])
    assert cmt.pk in real_1
    assert sma.pk not in real_1

    # 2) Subtree exclusion + multiple XOR exclusions: NOT neuro AND NOT sibling -> empty!
    #    NOT mother AND NOT sibling -> leaves e1 and e2 (both probands)
    r2 = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(mart.pk),
        {'terms': '-{},-{}'.format(mother.pk, sibling.pk)},
    )
    assert r2.status_code == 200
    assert {o['id'] for o in r2.json()['results']['objects']} == {e1.pk, e2.pk}

    # 3) exact_match=True exclusion: NOT seiz_excl must exclude ONLY e2, keeping e1 (which has child focal_excl)!
    r3 = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(mart.pk),
        {'terms': '{},-{}'.format(proband.pk, seiz_excl.pk)},
    )
    assert r3.status_code == 200
    assert [o['id'] for o in r3.json()['results']['objects']] == [e1.pk]

    # 4) Explicit exclude_terms (by slug/path) works identically across list, pivot, and facet-counts
    piv = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'kinship-xor', 'exclude_terms': 'epilepsy-not'},
    )
    assert piv.status_code == 200, piv.content[:400]
    pbody = piv.json()
    assert pbody['total_distinct_entities'] == 2
    assert [r['slug'] for r in pbody['rows']] == ['proband-not']
    assert pbody['row_totals'] == [2]

    facets = api_client.get(
        '/edw/api/data-marts/{}/entities/facet-counts/'.format(mart.pk),
        {'parent': 'groups-not', 'terms': '-{}'.format(epilepsy.pk)},
    )
    assert facets.status_code == 200
    f_slugs = {f['slug']: f['entity_count'] for f in facets.json()['facets']}
    assert f_slugs.get('neuro-not') == 2
    assert 'epilepsy-not' not in f_slugs

    # 5) DataMart.exclude_terms automatically scopes list, pivot, facet-counts, and detail serializer
    clean_mart = DataMart.objects.create(name='No Epilepsy Mart', slug='no-epilepsy-mart', active=True)
    clean_mart.terms.add(entity_types['root'], groups, kinship)
    clean_mart.exclude_terms.add(epilepsy)

    dm_detail = api_client.get('/edw/api/data-marts/{}/'.format(clean_mart.pk)).json()
    assert dm_detail['exclude_terms'] == [epilepsy.pk]

    dm_ents = api_client.get('/edw/api/data-marts/{}/entities/'.format(clean_mart.pk)).json()
    assert {o['id'] for o in dm_ents['results']['objects']} == {e1.pk, e2.pk}

    # 6) /terms/tree/?selected=-cmt.pk expands ancestor path down to cmt so UI shows deep excluded node
    tree_resp = api_client.get(
        '/edw/api/data-marts/{}/terms/tree/'.format(mart.pk),
        {'selected': '-{}'.format(cmt.pk)},
    )
    assert tree_resp.status_code == 200
    groups_node = next(n for n in tree_resp.json() if n['id'] == groups.pk)
    neuro_node = next(n for n in groups_node['children'] if n['id'] == neuro.pk)
    assert any(c['id'] == cmt.pk for c in neuro_node['children'])

    # 7) Fail-closed security: unauthorized negated term must NOT leak oracle difference (returns 0)
    def hide_secret(qs, request=None, view=None):
        return qs.exclude(pk=secret_term.pk)

    with override_settings(EDW_REST={'term_queryset_filter': hide_secret}):
        neg_secret = api_client.get(
            '/edw/api/data-marts/{}/entities/'.format(mart.pk),
            {'terms': '-{}'.format(secret_term.pk)},
        ).json()
        assert neg_secret['count'] == 0

        excl_secret_id = api_client.get(
            '/edw/api/data-marts/{}/entities/'.format(mart.pk),
            {'exclude_terms': str(secret_term.pk)},
        ).json()
        assert excl_secret_id['count'] == 0

        excl_secret_slug = api_client.get(
            '/edw/api/data-marts/{}/entities/'.format(mart.pk),
            {'exclude_terms': 'secret-not'},
        )
        assert excl_secret_slug.status_code == 400


def test_fulltext_and_fuzzy_term_and_entity_search(api_client, entity_types):
    from edw.search.normalize import build_prefix_tsquery, fold_search_text, trigram_word_similarity

    hpo_root = Term.objects.create(name='Фенотипы HPO', slug='fts-hpo-root', semantic_rule=Term.OR_RULE, active=True)
    t_seiz = Term.objects.create(
        name='Судороги', slug='hp-0001250', parent=hpo_root, semantic_rule=Term.OR_RULE, active=True,
    )
    t_hcm = Term.objects.create(
        name='Гипертрофическая кардиомиопатия', slug='hp-0001639', parent=hpo_root,
        semantic_rule=Term.OR_RULE, active=True,
    )
    t_micro = Term.objects.create(
        name='Врождённая микроцефалия', slug='hp-0000252', parent=hpo_root,
        semantic_rule=Term.OR_RULE, active=True,
    )
    t_cleft = Term.objects.create(
        name='Расщелина мягкого нёба', slug='hp-0000185', parent=hpo_root,
        semantic_rule=Term.OR_RULE, active=True,
    )

    assert fold_search_text('Расщелина НЁБА') == 'расщелина неба'
    assert build_prefix_tsquery('G40.9 & (эпилепсия | !тест):*') == 'g40:* & эпилепсия:* & тест:*'
    assert trigram_word_similarity('микроцефолия', 'Врождённая микроцефалия') >= 0.45

    # 1) Word-order permutation + inflectional endings
    resp_perm = api_client.get('/edw/api/terms/', {'search': 'кардиомиопатии гипертрофической'}).json()
    slugs_perm = [item['slug'] for item in resp_perm['results']]
    assert 'hp-0001639' in slugs_perm
    assert slugs_perm[0] == 'hp-0001639'

    # 2) Derivational / inflectional Russian root ('судорожный' -> 'Судороги')
    resp_stem = api_client.get('/edw/api/terms/', {'search': 'судорожный'}).json()
    assert any(item['slug'] == 'hp-0001250' for item in resp_stem['results'])

    # 3) ё / е folding ('расщелина неба' -> 'Расщелина мягкого нёба')
    resp_yo = api_client.get('/edw/api/terms/', {'search': 'расщелина неба'}).json()
    assert any(item['slug'] == 'hp-0000185' for item in resp_yo['results'])

    # 4) 3-gram typo tolerance ('микроцефолия' -> 'Врождённая микроцефалия')
    resp_typo = api_client.get('/edw/api/terms/', {'search': 'микроцефолия'}).json()
    assert any(item['slug'] == 'hp-0000252' for item in resp_typo['results'])

    # 5) Entity full-text search (?search= and ?q=) combined with DataMart, NOT, and pivot
    ent_a = ContractEntity.objects.create(name='FTS-A', active=True)
    ent_a.terms.add(t_hcm, t_seiz)
    ent_b = ContractEntity.objects.create(name='FTS-B', active=True)
    ent_b.terms.add(t_hcm, t_cleft)

    mart = DataMart.objects.create(name='FTS Mart', slug='fts-mart', active=True)
    mart.terms.add(entity_types['root'], hpo_root)

    # Search entities via generic term-backed entity search + ?q= alias
    ent_search = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(mart.pk),
        {'q': 'кардиомиопатия нёба'},
    ).json()
    assert [o['id'] for o in ent_search['results']['objects']] == [ent_b.pk]

    # Combine ?search= with boolean NOT (exclude_terms) and pivot
    piv_resp = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'fts-hpo-root', 'search': 'кардиомиопатия', 'exclude_terms': 'hp-0000185'},
    ).json()
    assert piv_resp['total_distinct_entities'] == 1

