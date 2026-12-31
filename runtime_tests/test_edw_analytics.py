"""
Runtime contract tests for server-side analytical actions (``pivot``,
``facet-counts``), ``exact_match`` term flag, and ``data_mart_principal_scope``.
"""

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


def test_semantic_similarity_phenomizer_ic_tversky_and_dag_hooks(api_client, entity_types):
    hpo = Term.objects.create(name='HPO', slug='sim-hpo', semantic_rule=Term.OR_RULE, active=True)
    neuro = Term.objects.create(name='Neuro', slug='sim-neuro', parent=hpo, semantic_rule=Term.OR_RULE, active=True)
    seiz = Term.objects.create(name='Seizures', slug='sim-seiz', parent=neuro, semantic_rule=Term.OR_RULE, active=True)
    focal = Term.objects.create(name='Focal seizures', slug='sim-focal', parent=seiz, semantic_rule=Term.OR_RULE, active=True)
    focal_motor = Term.objects.create(
        name='Focal motor seizures', slug='sim-focal-motor', parent=focal, semantic_rule=Term.OR_RULE, active=True,
    )
    focal_sensory = Term.objects.create(
        name='Focal sensory seizures', slug='sim-focal-sensory', parent=focal, semantic_rule=Term.OR_RULE, active=True,
    )
    rare_ataxia = Term.objects.create(
        name='Rare episodic ataxia', slug='sim-rare-ataxia', parent=neuro, semantic_rule=Term.OR_RULE, active=True,
    )
    common_cough = Term.objects.create(
        name='Common cough', slug='sim-common-cough', parent=hpo, semantic_rule=Term.OR_RULE, active=True,
    )
    cardio = Term.objects.create(name='Cardio', slug='sim-cardio', parent=hpo, semantic_rule=Term.OR_RULE, active=True)
    arrhythmia = Term.objects.create(
        name='Arrhythmia', slug='sim-arrhythmia', parent=cardio, semantic_rule=Term.OR_RULE, active=True,
    )
    # Multi-parent DAG node: channeled seizure is placed under cardio in MPTT, but also has focal as secondary DAG parent
    channeled = Term.objects.create(
        name='Cardio-neuro channelopathy seizure',
        slug='sim-channeled',
        parent=cardio,
        semantic_rule=Term.OR_RULE,
        active=True,
    )

    # Operational noise + technical added-year + excluded HPO polarity branch
    years = Term.objects.create(name='Added year', slug='added-year', semantic_rule=Term.XOR_RULE, active=True)
    y2025 = Term.objects.create(name='2025', slug='sim-y2025', parent=years, active=True)
    y2026 = Term.objects.create(name='2026', slug='sim-y2026', parent=years, active=True)

    op_status = Term.objects.create(name='Case status', slug='sim-op-status', semantic_rule=Term.XOR_RULE, active=True)
    st_ready = Term.objects.create(name='Ready', slug='sim-st-ready', parent=op_status, active=True)
    st_done = Term.objects.create(name='Done', slug='sim-st-done', parent=op_status, active=True)

    excl_root = Term.objects.create(name='HPO Excluded', slug='sim-hpo-excl', semantic_rule=Term.OR_RULE, active=True)
    excl_ataxia = Term.objects.create(
        name='Ataxia excluded',
        slug='sim-excl-ataxia',
        parent=excl_root,
        system_flags=Term.system_flags.exact_match,
        active=True,
    )

    # Populate background entities so common_cough has high df (low IC) while rare_ataxia has low df (high IC)
    for idx in range(6):
        bg = ContractEntity.objects.create(name='BG {}'.format(idx), active=True)
        bg.terms.add(common_cough, y2025)

    # Query patient: focal_motor + rare_ataxia + common_cough (in 2025, status=ready)
    q_pat = ContractEntity.objects.create(name='Query patient', active=True)
    q_pat.terms.add(focal_motor, rare_ataxia, common_cough, y2025, st_ready)

    # Exact clinical twin (even though imported in 2026 and status=done -> score MUST be 1.0!)
    p_twin = ContractEntity.objects.create(name='Exact twin', active=True)
    p_twin.terms.add(focal_motor, rare_ataxia, common_cough, y2026, st_done)

    # Noisy superset (has all 3 + extra arrhythmia -> < 1.0 under Tversky theta=0.75)
    p_noisy = ContractEntity.objects.create(name='Noisy twin', active=True)
    p_noisy.terms.add(focal_motor, rare_ataxia, common_cough, arrhythmia, y2026, st_done)

    # Sideways cousin + rare match (focal_sensory instead of focal_motor + rare_ataxia)
    p_cousin = ContractEntity.objects.create(name='Sideways cousin', active=True)
    p_cousin.terms.add(focal_sensory, rare_ataxia, y2026)

    # Common-only match (only common_cough -> must score much lower than rare_ataxia-only match!)
    p_rare_only = ContractEntity.objects.create(name='Rare only', active=True)
    p_rare_only.terms.add(rare_ataxia)

    p_common_only = ContractEntity.objects.create(name='Common only', active=True)
    p_common_only.terms.add(common_cough)

    # Polarity conflict patient: focal_motor + common_cough, but explicitly EXCLUDED rare_ataxia!
    p_conflict = ContractEntity.objects.create(name='Polarity conflict', active=True)
    p_conflict.terms.add(focal_motor, common_cough, excl_ataxia)

    # Secondary DAG lineage match: only tagged with `channeled` (secondary parent = focal)
    p_dag = ContractEntity.objects.create(name='DAG multi-parent', active=True)
    p_dag.terms.add(channeled)

    mart = DataMart.objects.create(name='Patients Sim Mart', slug='patients-sim-mart', active=True)
    mart.terms.add(entity_types['root'], hpo, excl_root)

    def profile_filter(qs, request=None, view=None):
        return qs.exclude(path__startswith='sim-op-status').exclude(path__startswith='sim-hpo-excl')

    def dag_closure(term_ids, db_alias='default'):
        return {channeled.pk: {focal.pk, seiz.pk, neuro.pk, hpo.pk}}

    def polarity_conflicts(raw_source_ids, slot_ids, request=None, view=None):
        items = []
        if rare_ataxia.pk in slot_ids:
            items.append({
                'group_key': 'polarity:ataxia',
                'conflicting_term_ids': {excl_ataxia.pk},
                'reference_term_id': rare_ataxia.pk,
                'label': 'Polarity conflict: Rare episodic ataxia excluded',
            })
        return items

    rest_cfg = {
        'similarity_profile_term_filter': profile_filter,
        'similarity_ancestor_closure': dag_closure,
        'similarity_conflict_terms': polarity_conflicts,
    }
    with override_settings(EDW_REST=rest_cfg):
        resp = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'similar_to': str(q_pat.pk), 'limit': '15', 'min_score': '0.05'},
        )
        assert resp.status_code == 200, resp.content[:500]
        body = resp.json()

        assert body['mode'] == 'similarity'
        assert body['asymmetry_theta'] == 0.75
        assert body['source_entity']['id'] == q_pat.pk
        assert body['source_entity']['entity_url'].endswith('/edw/api/entities/{}/'.format(q_pat.pk))
        assert isinstance(body['source_entity']['short_characteristics'], list)
        assert body['query_profile']['slots_count'] == 3

        by_id = {row['entity']['id']: row['similarity'] for row in body['results']}
        assert q_pat.pk not in by_id  # exclude_self=True by default

        # 1) Twin has score 1.0 despite different added-year and operational status
        assert by_id[p_twin.pk]['score'] == 1.0
        assert by_id[p_twin.pk]['matched_slots'] == 3

        # 2) Noisy superset scores strictly below clean twin, above partial matches
        assert 0.75 < by_id[p_noisy.pk]['score'] < 1.0

        # 3) Sideways cousin reports generalized_matches with direction='sideways' and MICA='Focal seizures'
        cousin_sim = by_id[p_cousin.pk]
        assert any(
            gm['direction'] == 'sideways' and gm['mica_term'] == 'Focal seizures'
            for gm in cousin_sim['generalized_matches']
        )

        # 4) Rare symptom outweighs common symptom at higher corpus frequency
        assert by_id[p_rare_only.pk]['score'] > by_id[p_common_only.pk]['score'] * 2.0

        # 5) Polarity conflict recorded and penalized; strict_xor=true excludes p_conflict completely
        assert by_id[p_conflict.pk]['xor_conflicts'] == ['Polarity conflict: Rare episodic ataxia excluded']
        resp_strict = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'similar_to': str(q_pat.pk), 'strict_xor': 'true', 'limit': '15'},
        ).json()
        assert p_conflict.pk not in {r['entity']['id'] for r in resp_strict['results']}

        # 6) Multi-parent DAG hook finds p_dag via secondary parent `Focal seizures`!
        dag_resp = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'like_terms': 'sim-focal-motor', 'min_score': '0.1'},
        ).json()
        dag_by_id = {r['entity']['id']: r['similarity'] for r in dag_resp['results']}
        assert p_dag.pk in dag_by_id
        assert dag_by_id[p_dag.pk]['generalized_matches'][0]['mica_term'] == 'Focal seizures'

        # 7) Programmatic ORM semantic_similar + deprecated get_similar delegating to new engine
        orm_hits = ContractEntity.objects.active().semantic_similar(
            like_terms=[focal_motor.pk, rare_ataxia.pk],
            mode='symmetric',
            limit=5,
        )
        assert orm_hits[0]['entity'].pk in (q_pat.pk, p_twin.pk)
        with pytest.warns(DeprecationWarning, match='semantic_similar'):
            legacy_hit = ContractEntity.objects.active().get_similar([focal_motor.pk, rare_ataxia.pk])
        assert legacy_hit is not None
        assert legacy_hit.pk in (q_pat.pk, p_twin.pk)
        with pytest.warns(DeprecationWarning, match='semantic_similar'):
            legacy_many = ContractEntity.objects.active().get_similar([rare_ataxia.pk], many=True)
        assert isinstance(legacy_many, list) and len(legacy_many) >= 2
        assert legacy_many[0].pk in (q_pat.pk, p_twin.pk)
        with pytest.warns(DeprecationWarning, match='semantic_similar'):
            assert ContractEntity.objects.active().get_similar([]) is None
        with pytest.warns(DeprecationWarning, match='semantic_similar'):
            assert ContractEntity.objects.active().get_similar([99999999], many=True) == []


def test_semantic_routing_jinn_multi_axis_xor_and_boolean_bounds(api_client, regular_user, entity_types):
    facets = Term.objects.create(name='Dispatch Facets', slug='jinn-facets', semantic_rule=Term.AND_RULE, active=True)
    territory = Term.objects.create(
        name='Territory', slug='jinn-territory', parent=facets, semantic_rule=Term.XOR_RULE, active=True,
    )
    central = Term.objects.create(
        name='Central District', slug='jinn-central', parent=territory, semantic_rule=Term.OR_RULE, active=True,
    )
    lenina = Term.objects.create(name='Lenina St', slug='jinn-lenina', parent=central, active=True)
    north = Term.objects.create(
        name='North District', slug='jinn-north', parent=territory, semantic_rule=Term.OR_RULE, active=True,
    )

    topic = Term.objects.create(
        name='Topic', slug='jinn-topic', parent=facets, semantic_rule=Term.OR_RULE, active=True,
    )
    housing = Term.objects.create(
        name='Housing', slug='jinn-housing', parent=topic, semantic_rule=Term.OR_RULE, active=True,
    )
    elevator = Term.objects.create(name='Elevators', slug='jinn-elevator', parent=housing, active=True)
    roof = Term.objects.create(name='Roofs', slug='jinn-roof', parent=housing, active=True)
    roads = Term.objects.create(name='Roads', slug='jinn-roads', parent=topic, active=True)

    shift = Term.objects.create(name='Shift', slug='jinn-shift', semantic_rule=Term.XOR_RULE, active=True)
    on_duty = Term.objects.create(name='On duty', slug='jinn-on-duty', parent=shift, active=True)
    on_vacation = Term.objects.create(name='On vacation', slug='jinn-vacation', parent=shift, active=True)

    # Complaint (in another mart / entity pool): Lenina St + Elevators + Roofs (2 independent AND axes!)
    complaint = ContractEntity.objects.create(name='Complaint #101', active=True)
    complaint.terms.add(lenina, elevator, roof)

    # Executor A: Wrong district (North -> XOR conflict!) + exact Elevators & Roofs (covers only 1/2 axes)
    exec_wrong_district = ContractEntity.objects.create(name='Exec North Narrow', active=True)
    exec_wrong_district.terms.add(north, elevator, roof, on_duty)

    # Executor B: Central District (broader territory fallback!) + broad Housing + extra Roads competence (no breadth penalty in routing!)
    exec_central_generalist = ContractEntity.objects.create(name='Exec Central Housing+Roads', active=True)
    exec_central_generalist.terms.add(central, housing, roads, on_duty)

    # Executor C: Exact Lenina St + Elevators & Roofs, BUT on vacation (excluded via boolean NOT!)
    exec_vacation = ContractEntity.objects.create(name='Exec Exact Vacation', active=True)
    exec_vacation.terms.add(lenina, elevator, roof, on_vacation)

    exec_mart = DataMart.objects.create(name='Executors Mart', slug='executors-mart', active=True)
    exec_mart.terms.add(entity_types['root'], facets, shift)

    # Route complaint -> best active on-duty executor (exclude_terms=jinn-vacation)
    resp = api_client.get(
        '/edw/api/data-marts/{}/entities/similar/'.format(exec_mart.pk),
        {
            'similar_to': str(complaint.pk),
            'mode': 'routing',
            'exclude_terms': 'jinn-vacation',
        },
    )
    assert resp.status_code == 200, resp.content[:500]
    body = resp.json()

    assert body['mode'] == 'routing'
    assert body['asymmetry_theta'] == 1.0
    assert body['query_profile']['axes_count'] == 2

    ranked_ids = [r['entity']['id'] for r in body['results']]
    assert exec_vacation.pk not in ranked_ids
    # Central District generalist covers 2/2 axes with 0 XOR conflicts and beats wrong-district specialist!
    assert ranked_ids[0] == exec_central_generalist.pk
    top_sim = body['results'][0]['similarity']
    assert top_sim['covered_axes'] == 2
    assert top_sim['total_axes'] == 2
    assert top_sim['xor_conflicts'] == []
    assert all(gm['direction'] == 'broader' for gm in top_sim['generalized_matches'])

    wrong_sim = next(r['similarity'] for r in body['results'] if r['entity']['id'] == exec_wrong_district.pk)
    assert wrong_sim['covered_axes'] == 1
    assert len(wrong_sim['xor_conflicts']) == 1

    # Validation & fail-closed authorization checks
    assert api_client.get('/edw/api/data-marts/{}/entities/similar/'.format(exec_mart.pk)).status_code == 400
    assert api_client.get(
        '/edw/api/data-marts/{}/entities/similar/'.format(exec_mart.pk),
        {'similar_to': '99999999'},
    ).status_code == 404

    def hide_complaint(qs, request=None, view=None):
        return qs.exclude(pk=complaint.pk)

    with override_settings(EDW_REST={'similarity_source_queryset_filter': hide_complaint}):
        denied_src = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(exec_mart.pk),
            {'similar_to': str(complaint.pk), 'mode': 'routing'},
        )
        assert denied_src.status_code == 404

    # Opt-in `routing_breadth_damping` prefers a focused specialist over an equally matching mega-generalist
    extra_topics = [
        Term.objects.create(name=f'Extra Topic {i}', slug=f'jinn-extra-{i}', parent=topic, active=True)
        for i in range(8)
    ]
    exec_focused = ContractEntity.objects.create(name='Exec Focused Specialist', active=True)
    exec_focused.terms.add(lenina, elevator, roof, on_duty)
    exec_hairball = ContractEntity.objects.create(name='Exec Hairball Generalist', active=True)
    exec_hairball.terms.add(lenina, elevator, roof, roads, on_duty, *extra_topics)

    with override_settings(EDW_SEMANTIC_SIMILARITY={'routing_breadth_damping': 0.2}):
        damped_resp = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(exec_mart.pk),
            {'similar_to': str(complaint.pk), 'mode': 'routing', 'exclude_terms': 'jinn-vacation'},
        )
        assert damped_resp.status_code == 200
        damped_body = damped_resp.json()
        assert damped_body['asymmetry_theta'] == 1.0
        damped_by_id = {r['entity']['id']: r['similarity']['score'] for r in damped_body['results']}
        assert damped_by_id[exec_focused.pk] > damped_by_id[exec_hairball.pk]


def test_semantic_similarity_entity_relations_and_axis_scoped_excess(api_client, entity_types):
    from edw.models.related import EntityRelationModel

    RelModel = EntityRelationModel.materialized
    orphan_root = Term.objects.create(
        name='Orphan diseases', slug='rel-orphan-root', semantic_rule=Term.OR_RULE, active=True,
    )
    grp_epi = Term.objects.create(
        name='Epilepsy group', slug='rel-grp-epi', parent=orphan_root, semantic_rule=Term.OR_RULE, active=True,
    )
    grp_movement = Term.objects.create(
        name='Neurodegenerative movement disorders',
        slug='rel-grp-move',
        parent=orphan_root,
        semantic_rule=Term.OR_RULE,
        active=True,
    )
    rel_dx = Term.objects.create(
        name='Established diagnosis',
        slug='rel-diagnosed-disease',
        attributes=Term.attributes.is_relation,
        active=True,
    )
    hpo_axis = Term.objects.create(
        name='HPO phenotypes', slug='rel-hpo-axis', semantic_rule=Term.OR_RULE, active=True,
    )
    hp_dystonia = Term.objects.create(name='Dystonia (HP:0001332)', slug='rel-hp-dystonia', parent=hpo_axis, active=True)
    hp_seizure = Term.objects.create(name='Focal seizure (HP:0007359)', slug='rel-hp-seiz', parent=hpo_axis, active=True)
    hp_eeg = Term.objects.create(name='EEG spike-wave (HP:0011195)', slug='rel-hp-eeg', parent=hpo_axis, active=True)

    # Specific Disease entities belonging to the coarse DiseaseGroup terms
    d_epi = ContractEntity.objects.create(name='BIO-EPI-ENC', active=True)
    d_epi.terms.add(grp_epi)
    d_dystonia = ContractEntity.objects.create(name='BIO-DYSTONIA', active=True)
    d_dystonia.terms.add(grp_movement)
    d_ataxia = ContractEntity.objects.create(name='BIO-ATAXIA', active=True)
    d_ataxia.terms.add(grp_movement)

    # Background patients so group terms have non-trivial corpus frequencies
    for idx in range(5):
        bg = ContractEntity.objects.create(name='Rel BG {}'.format(idx), active=True)
        bg.terms.add(grp_epi, hp_seizure)

    # 1) Unreviewed query patient: BIO-EPI-ENC + BIO-DYSTONIA, 0 HPO terms yet
    q_unreviewed = ContractEntity.objects.create(name='Patient C00548603', active=True)
    q_unreviewed.terms.add(grp_epi, grp_movement)
    RelModel.objects.create(term=rel_dx, from_entity=q_unreviewed, to_entity=d_epi)
    RelModel.objects.create(term=rel_dx, from_entity=q_unreviewed, to_entity=d_dystonia)

    # 2) Unreviewed patient with DIFFERENT second diagnosis (BIO-ATAXIA in the same grp_movement!)
    p_ataxia = ContractEntity.objects.create(name='Patient C00534235', active=True)
    p_ataxia.terms.add(grp_epi, grp_movement)
    RelModel.objects.create(term=rel_dx, from_entity=p_ataxia, to_entity=d_epi)
    RelModel.objects.create(term=rel_dx, from_entity=p_ataxia, to_entity=d_ataxia)

    # 3) Doctor-verified patient with EXACT SAME 2 diagnoses (BIO-EPI-ENC + BIO-DYSTONIA) + 3 HPO terms
    p_verified_twin = ContractEntity.objects.create(name='Patient C00526834', active=True)
    p_verified_twin.terms.add(grp_epi, grp_movement, hp_dystonia, hp_seizure, hp_eeg)
    RelModel.objects.create(term=rel_dx, from_entity=p_verified_twin, to_entity=d_epi)
    RelModel.objects.create(term=rel_dx, from_entity=p_verified_twin, to_entity=d_dystonia)

    mart = DataMart.objects.create(name='Rel Sim Mart', slug='rel-sim-mart', active=True)
    mart.terms.add(entity_types['root'], orphan_root, hpo_axis)

    def dx_labels(target_ids, db_alias='default'):
        return {
            d_epi.pk: 'Диагноз: BIO-EPI-ENC',
            d_dystonia.pk: 'Диагноз: BIO-DYSTONIA',
            d_ataxia.pk: 'Диагноз: BIO-ATAXIA',
        }

    rest_cfg = {
        'similarity_relation_terms': ('rel-diagnosed-disease',),
        'similarity_relation_target_labels': dx_labels,
    }
    with override_settings(EDW_REST=rest_cfg):
        resp = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'similar_to': str(q_unreviewed.pk), 'mode': 'similarity', 'limit': '10'},
        )
        assert resp.status_code == 200, resp.content[:500]
        body = resp.json()

        # Specific Disease relations replaced redundant coarse DiseaseGroup parents in query_profile
        slot_names = {s['name'] for s in body['query_profile']['slots']}
        assert 'Диагноз: BIO-EPI-ENC' in slot_names
        assert 'Диагноз: BIO-DYSTONIA' in slot_names
        assert 'Neurodegenerative movement disorders' not in slot_names

        by_id = {r['entity']['id']: r['similarity'] for r in body['results']}
        assert body['results'][0]['entity']['id'] == p_verified_twin.pk
        assert by_id[p_verified_twin.pk]['score'] == 1.0
        assert by_id[p_ataxia.pk]['score'] < 0.95
        assert any(
            gm['direction'] == 'sideways'
            and gm['matched_term'] == 'Диагноз: BIO-ATAXIA'
            and gm['mica_term'] == 'Neurodegenerative movement disorders'
            for gm in by_id[p_ataxia.pk]['generalized_matches']
        )

        # In strict symmetric mode (theta=0.5), unshared HPO axis reduces score < 1.0
        sym_resp = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'similar_to': str(q_unreviewed.pk), 'mode': 'symmetric', 'limit': '10'},
        )
        assert sym_resp.status_code == 200
        sym_by_id = {r['entity']['id']: r['similarity'] for r in sym_resp.json()['results']}
        assert sym_by_id[p_verified_twin.pk]['score'] < 1.0


@pytest.mark.django_db
def test_semantic_similarity_cross_tree_relation_comorbidity_penalty_and_source_extra_terms(api_client, entity_types):
    from edw.models.related import EntityRelationModel

    RelModel = EntityRelationModel.materialized
    orphan_root = Term.objects.create(
        name='Orphan diseases', slug='cx-orphan-root', semantic_rule=Term.OR_RULE, active=True,
    )
    clin_sec_root = Term.objects.create(
        name='Clinical sections', slug='cx-clin-sec-root', semantic_rule=Term.OR_RULE, active=True,
    )
    grp_myo = Term.objects.create(name='Myopathy group', slug='cx-grp-myo', parent=orphan_root, active=True)
    sec_neuro = Term.objects.create(name='Neurology section', slug='cx-sec-neuro', parent=clin_sec_root, active=True)
    grp_cardio = Term.objects.create(name='Cardio group', slug='cx-grp-cardio', parent=orphan_root, active=True)
    sec_cardio = Term.objects.create(name='Cardiology section', slug='cx-sec-cardio', parent=clin_sec_root, active=True)

    # Give sec_neuro higher df (lower IC) than grp_myo so BIO-MYOPATHY's primary_p is under orphan_root,
    # while sec_cardio has lower df (higher IC) than grp_cardio so BIO-CARDIO's primary_p is under clin_sec_root!
    for idx in range(4):
        bg_n = ContractEntity.objects.create(name='CX Neuro BG {}'.format(idx), active=True)
        bg_n.terms.add(sec_neuro)
        bg_c = ContractEntity.objects.create(name='CX Cardio BG {}'.format(idx), active=True)
        bg_c.terms.add(grp_cardio)

    rel_dx = Term.objects.create(
        name='Established diagnosis',
        slug='cx-diagnosed-disease',
        attributes=Term.attributes.is_relation,
        active=True,
    )
    hpo_axis = Term.objects.create(
        name='HPO phenotypes', slug='cx-hpo-axis', semantic_rule=Term.OR_RULE, active=True,
    )
    hp_weakness = Term.objects.create(name='Muscle weakness', slug='cx-hp-weakness', parent=hpo_axis, active=True)
    hp_hypotonia = Term.objects.create(name='Hypotonia', slug='cx-hp-hypotonia', parent=hpo_axis, active=True)

    d_myo = ContractEntity.objects.create(name='BIO-MYOPATHY', active=True)
    d_myo.terms.add(grp_myo, sec_neuro)
    d_cardio = ContractEntity.objects.create(name='BIO-CARDIO', active=True)
    d_cardio.terms.add(grp_cardio, sec_cardio)

    q_myo = ContractEntity.objects.create(name='Query Myopathy Only', active=True)
    q_myo.terms.add(grp_myo, sec_neuro)
    RelModel.objects.create(term=rel_dx, from_entity=q_myo, to_entity=d_myo)

    cand_pure = ContractEntity.objects.create(name='Candidate Pure Myopathy', active=True)
    cand_pure.terms.add(grp_myo, sec_neuro, hp_weakness)
    RelModel.objects.create(term=rel_dx, from_entity=cand_pure, to_entity=d_myo)

    cand_comorbid = ContractEntity.objects.create(name='Candidate Myopathy + Cardio', active=True)
    cand_comorbid.terms.add(grp_myo, sec_neuro, grp_cardio, sec_cardio, hp_weakness, hp_hypotonia)
    RelModel.objects.create(term=rel_dx, from_entity=cand_comorbid, to_entity=d_myo)
    RelModel.objects.create(term=rel_dx, from_entity=cand_comorbid, to_entity=d_cardio)

    mart = DataMart.objects.create(name='CX Sim Mart', slug='cx-sim-mart', active=True)
    mart.terms.add(entity_types['root'], orphan_root, clin_sec_root, hpo_axis)

    # 1) Without extra source terms: cand_comorbid MUST be penalized (< 1.0) by BIO-CARDIO despite cross-tree parents!
    with override_settings(EDW_REST={'similarity_relation_terms': ('cx-diagnosed-disease',)}):
        resp = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'similar_to': str(q_myo.pk), 'mode': 'similarity', 'limit': '10'},
        )
        assert resp.status_code == 200
        by_id = {r['entity']['id']: r['similarity'] for r in resp.json()['results']}
        assert by_id[cand_pure.pk]['score'] == 1.0
        assert by_id[cand_comorbid.pk]['score'] < 0.85
        assert by_id[cand_pure.pk]['score'] > by_id[cand_comorbid.pk]['score']

    # 2) With similarity_source_extra_terms hook supplying AI-extracted HPO slots without mutating q_myo.terms:
    def extra_ai_terms(source_ent, raw_ids, request=None, view=None):
        if int(source_ent.pk) == int(q_myo.pk):
            return [hp_weakness.pk, hp_hypotonia.pk]
        return []

    with override_settings(EDW_REST={
        'similarity_relation_terms': ('cx-diagnosed-disease',),
        'similarity_source_extra_terms': extra_ai_terms,
    }):
        resp2 = api_client.get(
            '/edw/api/data-marts/{}/entities/similar/'.format(mart.pk),
            {'similar_to': str(q_myo.pk), 'mode': 'similarity', 'limit': '10'},
        )
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert body2['query_profile']['slots_count'] == 3
        assert q_myo.terms.filter(pk__in=[hp_weakness.pk, hp_hypotonia.pk]).count() == 0


def test_relation_axis_pivot_facet_counts_and_rel_targets_filter(api_client, entity_types):
    """
    Verify:
    1) 1D & 2D `pivot` along `is_relation` axes (`rows='rel-dx'`, `cols='rel-doc'`, and `rel-dx x term_axis`),
    2) `facet-counts` top-level `is_relation` entity count and `parent='rel-doc'` target bucket expansion,
    3) `rel_targets` (`rel-doc:<id>,rel-dx:<id>` AND intersection + `!rel-dx:<id>` NOT exclusion) and `subj=<id>` filtering.
    """
    from edw.models.related import EntityRelationModel

    RelModel = EntityRelationModel.materialized
    rel_doc = Term.objects.create(
        name='Responsible doctor',
        slug='rel-doc',
        attributes=Term.attributes.is_relation,
        active=True,
    )
    rel_dx = Term.objects.create(
        name='Diagnosed disease',
        slug='rel-dx',
        attributes=Term.attributes.is_relation,
        active=True,
    )
    grp_root = Term.objects.create(
        name='Disease groups',
        slug='rel-piv-groups',
        semantic_rule=Term.OR_RULE,
        active=True,
    )
    grp_nm = Term.objects.create(name='Neuromuscular', slug='rel-piv-nm', parent=grp_root, active=True)
    grp_ep = Term.objects.create(name='Epilepsy', slug='rel-piv-ep', parent=grp_root, active=True)

    case_scope = Term.objects.create(
        name='Case scope',
        slug='rel-case-scope',
        semantic_rule=Term.XOR_RULE,
        active=True,
    )
    case_tag = Term.objects.create(name='Case item', slug='rel-case-item', parent=case_scope, active=True)

    doc_sub = ContractEntity.objects.create(name='Dr. Subbotin', active=True)
    doc_bor = ContractEntity.objects.create(name='Dr. Borovikov', active=True)
    dx_cmt = ContractEntity.objects.create(name='BIO-CMT', active=True)
    dx_dmd = ContractEntity.objects.create(name='BIO-DMD', active=True)
    dx_epi = ContractEntity.objects.create(name='BIO-EPI', active=True)

    c1 = ContractEntity.objects.create(name='Case 1', active=True)
    c1.terms.add(case_tag, grp_nm)
    RelModel.objects.create(term=rel_doc, from_entity=c1, to_entity=doc_sub)
    RelModel.objects.create(term=rel_dx, from_entity=c1, to_entity=dx_cmt)

    c2 = ContractEntity.objects.create(name='Case 2', active=True)
    c2.terms.add(case_tag, grp_nm)
    RelModel.objects.create(term=rel_doc, from_entity=c2, to_entity=doc_sub)
    RelModel.objects.create(term=rel_dx, from_entity=c2, to_entity=dx_cmt)
    RelModel.objects.create(term=rel_dx, from_entity=c2, to_entity=dx_dmd)

    c3 = ContractEntity.objects.create(name='Case 3', active=True)
    c3.terms.add(case_tag, grp_ep)
    RelModel.objects.create(term=rel_doc, from_entity=c3, to_entity=doc_bor)
    RelModel.objects.create(term=rel_dx, from_entity=c3, to_entity=dx_epi)

    mart = DataMart.objects.create(name='Rel Pivot Mart', slug='rel-pivot-mart', active=True)
    mart.terms.add(entity_types['root'], case_tag)

    # 1) 1D pivot on `rel-dx` filtered by `rel_targets=rel-doc:<doc_sub.pk>` -> CMT=2, DMD=1, EPI=0
    p1 = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'rel-dx', 'rel_targets': 'rel-doc:{}'.format(doc_sub.pk)},
    )
    assert p1.status_code == 200
    b1 = p1.json()
    assert b1['total_distinct_entities'] == 2
    assert b1['rows_axis']['is_relation_axis'] is True
    row_map = {r['name']: b1['row_totals'][idx] for idx, r in enumerate(b1['rows'])}
    assert row_map == {'BIO-CMT': 2, 'BIO-DMD': 1}

    # 2) 2D relation x relation pivot (`rows='rel-dx'`, `cols='rel-doc'`)
    p2 = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'rel-dx', 'cols': 'rel-doc'},
    )
    assert p2.status_code == 200
    b2 = p2.json()
    assert b2['total_distinct_entities'] == 3
    c_idx = {c['name']: i for i, c in enumerate(b2['cols'])}
    r_idx = {r['name']: i for i, r in enumerate(b2['rows'])}
    assert b2['matrix'][r_idx['BIO-CMT']][c_idx['Dr. Subbotin']] == 2
    assert b2['matrix'][r_idx['BIO-CMT']][c_idx['Dr. Borovikov']] == 0
    assert b2['matrix'][r_idx['BIO-EPI']][c_idx['Dr. Borovikov']] == 1

    # 3) 2D term x relation pivot (`rows='rel-piv-groups'`, `cols='rel-doc'`)
    p3 = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {'rows': 'rel-piv-groups', 'cols': 'rel-doc'},
    )
    assert p3.status_code == 200
    b3 = p3.json()
    c3_idx = {c['name']: i for i, c in enumerate(b3['cols'])}
    r3_idx = {r['name']: i for i, r in enumerate(b3['rows'])}
    assert b3['matrix'][r3_idx['Neuromuscular']][c3_idx['Dr. Subbotin']] == 2
    assert b3['matrix'][r3_idx['Epilepsy']][c3_idx['Dr. Borovikov']] == 1

    # 4) AND + NOT across `rel_targets`: `rel-doc:<doc_sub>,!rel-dx:<dx_dmd>` -> only Case 1 (1 distinct)
    p4 = api_client.get(
        '/edw/api/data-marts/{}/entities/pivot/'.format(mart.pk),
        {
            'rows': 'rel-dx',
            'rel_targets': 'rel-doc:{},!rel-dx:{}'.format(doc_sub.pk, dx_dmd.pk),
        },
    )
    assert p4.status_code == 200
    assert p4.json()['total_distinct_entities'] == 1

    # 5) `facet-counts` with `parent='rel-doc'` returns relation target buckets with `is_relation_target=True`
    fc = api_client.get(
        '/edw/api/data-marts/{}/entities/facet-counts/'.format(mart.pk),
        {'parent': 'rel-doc'},
    )
    assert fc.status_code == 200
    fc_map = {f['name']: f for f in fc.json()['facets']}
    assert fc_map['Dr. Subbotin']['entity_count'] == 2
    assert fc_map['Dr. Subbotin']['is_relation_target'] is True
    assert fc_map['Dr. Borovikov']['entity_count'] == 1

    # 6) Personal `DataMartRelation` mart (`subjects=[doc_sub]`) intersected with `?subj=` & `?rel=`
    from edw.models.related import DataMartRelationModel

    DmRel = DataMartRelationModel.materialized
    sub_mart = DataMart.objects.create(name='Subbotin Mart', slug='subbotin-mart', active=True)
    sub_mart.terms.add(entity_types['root'], case_tag)
    dm_rel = DmRel.objects.create(data_mart=sub_mart, term=rel_doc, direction='f')
    dm_rel.subjects.add(doc_sub)

    own_res = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(sub_mart.pk),
        {'subj': str(doc_sub.pk), 'rel': '{}f'.format(rel_doc.pk)},
    )
    assert own_res.status_code == 200
    assert own_res.json()['count'] == 2

    disjoint_res = api_client.get(
        '/edw/api/data-marts/{}/entities/'.format(sub_mart.pk),
        {'subj': str(doc_bor.pk), 'rel': '{}f'.format(rel_doc.pk)},
    )
    assert disjoint_res.status_code == 200
    assert disjoint_res.json()['count'] == 0


@pytest.mark.django_db
def test_semantic_similarity_rust_python_kernel_parity(api_client, entity_types):
    """
    Verify optional ``edw_accel`` Rust/PyO3 kernel parity with the pure-Python
    Phase-2 similarity/routing fallback (and transparent fallback when disabled).
    """
    from edw.models.related import EntityRelationModel
    from edw.rest import similarity as sim_mod

    RelModel = EntityRelationModel.materialized
    hpo_root = Term.objects.create(name='Parity HPO', slug='parity-hpo', semantic_rule=Term.AND_RULE, active=True)
    neuro = Term.objects.create(name='Neuro', slug='p-neuro', parent=hpo_root, semantic_rule=Term.OR_RULE, active=True)
    polyneuro = Term.objects.create(name='Polyneuropathy', slug='p-poly', parent=neuro, semantic_rule=Term.OR_RULE, active=True)
    sord_leaf = Term.objects.create(name='SORD Axonal', slug='p-sord', parent=polyneuro, semantic_rule=Term.OR_RULE, active=True)
    epilepsy = Term.objects.create(name='Epilepsy', slug='p-epi', parent=neuro, semantic_rule=Term.OR_RULE, active=True)

    sex_root = Term.objects.create(name='Parity Sex', slug='parity-sex', semantic_rule=Term.XOR_RULE, active=True)
    male = Term.objects.create(name='Male', slug='p-male', parent=sex_root, semantic_rule=Term.OR_RULE, active=True)
    female = Term.objects.create(name='Female', slug='p-female', parent=sex_root, semantic_rule=Term.OR_RULE, active=True)

    rel_dx = Term.objects.create(
        name='Parity Dx',
        slug='parity-dx',
        semantic_rule=Term.OR_RULE,
        attributes=Term.attributes.is_relation,
        active=True,
    )
    dx_sord = ContractEntity.objects.create(name='DX SORD', active=True)
    dx_sord.terms.add(entity_types['root'], polyneuro)

    q_ent = ContractEntity.objects.create(name='Query SORD', active=True)
    q_ent.terms.add(entity_types['root'], sord_leaf, male)
    RelModel.objects.create(term=rel_dx, from_entity=q_ent, to_entity=dx_sord)

    c_exact = ContractEntity.objects.create(name='Cand Exact', active=True)
    c_exact.terms.add(entity_types['root'], sord_leaf, male)
    RelModel.objects.create(term=rel_dx, from_entity=c_exact, to_entity=dx_sord)

    c_broader = ContractEntity.objects.create(name='Cand Broader', active=True)
    c_broader.terms.add(entity_types['root'], polyneuro, male)

    c_xor_conflict = ContractEntity.objects.create(name='Cand XOR Conflict', active=True)
    c_xor_conflict.terms.add(entity_types['root'], sord_leaf, female)

    c_sideways = ContractEntity.objects.create(name='Cand Sideways', active=True)
    c_sideways.terms.add(entity_types['root'], epilepsy, male)

    sim_mod.clear_term_ic_cache()
    with override_settings(EDW_REST={'similarity_relation_terms': ('parity-dx',)}):
        qs = ContractEntity.objects.active().exclude(pk=dx_sord.pk)
        for mode in ('similarity', 'routing', 'symmetric'):
            for strict_xor in (False, True):
                py_out = sim_mod._execute_similarity_pipeline(
                    qs,
                    similar_to=q_ent.pk,
                    mode=mode,
                    strict_xor=strict_xor,
                    min_score=0.01,
                    limit=20,
                    use_rust_accel=False,
                )
                assert py_out['accel_engine'] == 'python'
                auto_out = sim_mod._execute_similarity_pipeline(
                    qs,
                    similar_to=q_ent.pk,
                    mode=mode,
                    strict_xor=strict_xor,
                    min_score=0.01,
                    limit=20,
                    use_rust_accel=True,
                )
                expected_engine = 'rust' if sim_mod.has_rust_accelerator() else 'python'
                assert auto_out['accel_engine'] == expected_engine
                assert [(r['entity'].pk, r['similarity']) for r in auto_out['ranked']] == [
                    (r['entity'].pk, r['similarity']) for r in py_out['ranked']
                ]







