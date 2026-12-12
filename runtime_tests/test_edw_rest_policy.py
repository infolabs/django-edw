# -*- coding: utf-8 -*-
"""
Regression tests for configurable EDW REST policy hooks, multi-table
Entity.get_related_terms_ids() and excluded-field ordering protection.
"""
from __future__ import unicode_literals

import pytest
from django.test import override_settings
from rest_framework import permissions

from edw.models.defaults.term import Term
from edw.tests.contract.app.models import (
    AdditionalEntityCharacteristicOrMark,
    ContractEntity,
    ContractEntityChild,
    DataMart,
)

pytestmark = pytest.mark.django_db


class _AuthenticatedOnlyPermission(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)


def test_multitable_entity_list_and_related_terms_ids(api_client, entity_types):
    root_term = Term.objects.create(name='Child axis', slug='child-axis', active=True)
    leaf_term = Term.objects.create(
        name='Child leaf', slug='child-leaf', parent=root_term, active=True,
    )
    base_obj = ContractEntity.objects.create(name='Base item', active=True)
    child_obj = ContractEntityChild.objects.create(name='Child item', code='C-01', active=True)
    child_obj.terms.add(leaf_term)

    assert set(ContractEntityChild.objects.active().get_related_terms_ids()) >= {leaf_term.pk}

    mart = DataMart.objects.create(name='Child mart', slug='child-mart', active=True)
    mart.terms.add(entity_types['child'], root_term)

    mart_resp = api_client.get('/edw/api/data-marts/{}/entities/'.format(mart.pk))
    assert mart_resp.status_code == 200, mart_resp.content[:500]
    mart_body = mart_resp.json()
    assert mart_body['count'] == 1
    assert [item['id'] for item in mart_body['results']['objects']] == [child_obj.pk]
    assert leaf_term.pk in mart_body['results']['meta']['real_terms_ids']

    resp = api_client.get('/edw/api/entities/', {'entity_model': 'contractentitychild'})
    assert resp.status_code == 200, resp.content[:500]
    body = resp.json()
    assert body['count'] == 1
    assert [item['id'] for item in body['results']['objects']] == [child_obj.pk]
    assert base_obj.pk not in [item['id'] for item in body['results']['objects']]

    for bad_query in (
        {'entity_model': 'auth.user'},
        {'terms': 'abc'},
        {'subj': 'abc'},
        {'rel': 'abc'},
    ):
        bad = api_client.get('/edw/api/entities/', bad_query)
        assert bad.status_code == 400, (bad_query, bad.status_code, bad.content[:300])


def test_edw_rest_read_only_permissions_and_cache_control(api_client, regular_user, superuser, entity_types):
    term = Term.objects.create(name='Guarded term', slug='guarded-term', active=True)
    mart = DataMart.objects.create(name='Guarded mart', slug='guarded-mart', active=True)
    entity = ContractEntity.objects.create(name='Guarded entity', active=True)

    policy = {
        'read_only': True,
        'default_permission_classes': (_AuthenticatedOnlyPermission,),
        'cache_control': 'no-store',
    }
    with override_settings(EDW_REST=policy):
        for url in ('/edw/api/', '/edw/api/data-marts/', '/edw/api/terms/', '/edw/api/entities/'):
            assert api_client.get(url).status_code == 403

        # Hardened DRF configuration with UNAUTHENTICATED_USER=None must reject cleanly
        # with 403/401 instead of crashing with AttributeError in EntityViewSet.initial
        # or equating obj.owner=None with request.user=None.
        from django.conf import settings as dj_settings
        from types import SimpleNamespace
        from edw.rest.permissions import IsOwnerOrReadOnly, IsOwnerOrStaffOrSuperuser, IsSuperuserOrReadOnly
        rf_none_user = dict(getattr(dj_settings, 'REST_FRAMEWORK', {}), UNAUTHENTICATED_USER=None)
        with override_settings(REST_FRAMEWORK=rf_none_user):
            for url in (
                '/edw/api/',
                '/edw/api/data-marts/',
                '/edw/api/data-marts/{}/'.format(mart.pk),
                '/edw/api/terms/',
                '/edw/api/terms/tree/',
                '/edw/api/entities/',
                '/edw/api/entities/{}/'.format(entity.pk),
            ):
                assert api_client.get(url).status_code == 403

        anon_write_req = SimpleNamespace(method='DELETE', user=None, GET={})
        ownerless_obj = SimpleNamespace(owner=None)
        assert IsOwnerOrReadOnly().has_object_permission(anon_write_req, None, ownerless_obj) is False
        assert IsOwnerOrStaffOrSuperuser().has_permission(anon_write_req, None) is False
        assert IsOwnerOrStaffOrSuperuser().has_object_permission(anon_write_req, None, ownerless_obj) is False
        assert IsSuperuserOrReadOnly().has_permission(anon_write_req, None) is False
        assert IsSuperuserOrReadOnly().has_object_permission(anon_write_req, None, ownerless_obj) is False

        api_client.force_authenticate(user=regular_user)
        for url in ('/edw/api/', '/edw/api/data-marts/', '/edw/api/terms/', '/edw/api/entities/'):
            ok = api_client.get(url)
            assert ok.status_code == 200
            assert ok['Cache-Control'] == 'no-store'

        api_client.force_authenticate(user=superuser)
        assert api_client.post('/edw/api/terms/', {'name': 'X', 'slug': 'x'}, format='json').status_code == 405
        assert api_client.delete('/edw/api/terms/{}/'.format(term.pk)).status_code == 405
        assert api_client.patch('/edw/api/data-marts/{}/'.format(mart.pk), {'name': 'Y'}, format='json').status_code == 405
        assert api_client.delete('/edw/api/entities/{}/'.format(entity.pk)).status_code == 405


def test_edw_rest_queryset_scoping_tree_depth_and_disabled_additional_attrs(api_client, entity_types):
    visible_root = Term.objects.create(
        name='Visible axis',
        slug='visible-axis',
        active=True,
        attributes=Term.attributes.is_characteristic,
    )
    visible_leaf = Term.objects.create(
        name='Visible leaf', slug='visible-leaf', parent=visible_root, active=True,
    )
    hidden_root = Term.objects.create(name='Hidden root', slug='hidden-root', active=True)
    entity = ContractEntity.objects.create(name='Scoped entity', active=True)
    hidden_entity = ContractEntity.objects.create(name='Hidden entity', active=True)
    entity.terms.add(visible_leaf, hidden_root)
    AdditionalEntityCharacteristicOrMark.objects.create(
        term=visible_root, entity=entity, value='extra-free-text',
    )

    policy = {
        'term_queryset_filter': lambda qs, request=None, view=None: qs.exclude(pk=hidden_root.pk),
        'entity_queryset_filter': lambda qs, request=None, view=None: qs.exclude(pk=hidden_entity.pk),
        'allowed_entity_models': ('contractentity',),
    }
    with override_settings(
        EDW_REST=policy,
        EDW_ENTITY_ATTRIBUTES={'use_additional_characteristics_or_marks': False},
    ):
        terms_resp = api_client.get('/edw/api/terms/', {'attribute': 'characteristic'}).json()
        assert [t['id'] for t in terms_resp['results']] == [visible_root.pk]
        assert api_client.get('/edw/api/terms/{}/'.format(hidden_root.pk)).status_code == 404

        shallow_tree = api_client.get('/edw/api/terms/tree/', {'depth': '1'}).json()
        shallow_ids = [n['id'] for n in shallow_tree]
        assert visible_root.pk in shallow_ids
        assert hidden_root.pk not in shallow_ids
        assert all(n['children'] == [] for n in shallow_tree)

        hidden_filter = api_client.get('/edw/api/entities/', {'terms': str(hidden_root.pk)}).json()
        assert hidden_filter['count'] == 0

        disallowed_model = api_client.get('/edw/api/entities/', {'entity_model': 'contractentitychild'})
        assert disallowed_model.status_code == 400

        detail = api_client.get('/edw/api/entities/{}/'.format(entity.pk)).json()
        values = [row['values'] for row in detail['characteristics']]
        assert values == [['Visible leaf']]


def test_excluded_fields_are_stripped_from_entity_ordering(api_client, entity_types):
    ContractEntityChild.objects.create(name='Beta', code='20', description='first-desc', active=True)
    ContractEntityChild.objects.create(name='Alpha', code='10', description='second-desc', active=True)

    # 'code' is in ContractEntityChild.RESTMeta.exclude, so ?ordering=code must not sort by code.
    by_excluded = api_client.get(
        '/edw/api/entities/',
        {'entity_model': 'contractentitychild', 'ordering': '-code'},
    ).json()
    assert by_excluded['results']['meta']['ordering'] is None

    by_allowed = api_client.get(
        '/edw/api/entities/',
        {'entity_model': 'contractentitychild', 'ordering': '-description'},
    ).json()
    assert by_allowed['results']['meta']['ordering'] == '-description'
    assert [o['entity_name'] for o in by_allowed['results']['objects']] == ['Alpha', 'Beta']


def test_granular_resource_read_only_write_backend_and_datamart_write_specs(api_client, superuser, entity_types):
    from rest_framework.response import Response

    pos_term = Term.objects.create(name='Pos branch', slug='pos-branch', active=True)
    neg_term = Term.objects.create(name='Neg branch', slug='neg-branch', active=True)
    rel_term = Term.objects.create(
        name='Assigned lead',
        slug='assigned-lead',
        active=True,
        attributes=Term.attributes.is_relation,
    )
    subj_obj = ContractEntity.objects.create(name='Lead subject', active=True)

    api_client.force_authenticate(user=superuser)

    # 1. Global read_only=True with resource_read_only={'data_mart': False} opens DataMart CRUD only
    policy = {
        'read_only': True,
        'resource_read_only': {'data_mart': False},
    }
    with override_settings(EDW_REST=policy):
        assert api_client.post('/edw/api/terms/', {'name': 'Blocked', 'slug': 'blocked'}, format='json').status_code == 405
        create_resp = api_client.post(
            '/edw/api/data-marts/',
            {
                'name': 'Saved Cohort Mart',
                'slug': 'saved-cohort-mart',
                'terms_paths': ['pos-branch'],
                'exclude_terms_paths': ['neg-branch'],
                'relations_spec': [{'term': 'assigned-lead', 'direction': 'f', 'subjects': [subj_obj.pk]}],
                'limit': 17,
                'active': True,
            },
            format='json',
        )
        assert create_resp.status_code == 201, create_resp.content[:500]
        created_data = create_resp.json()
        assert created_data['limit'] == 17
        assert created_data['terms'] == [pos_term.pk]
        assert created_data['exclude_terms'] == [neg_term.pk]
        assert created_data['rel'] == ['{}f'.format(rel_term.pk)]
        assert created_data['relations_detail'][0]['subjects'] == [subj_obj.pk]

    # 2. Pluggable write_backend intercepts mutations cleanly
    recorded = []

    class _ProbeWriteBackend(object):
        def handle_write(self, view, action, request, *args, **kwargs):
            recorded.append((view.rest_resource_name, action, dict(request.data)))
            return Response({'intercepted': True, 'action': action}, status=200)

    with override_settings(EDW_REST={'write_backend': _ProbeWriteBackend}):
        mart_id = created_data['id']
        patch_resp = api_client.patch(
            '/edw/api/data-marts/{}/'.format(mart_id),
            {'name': 'Via Custom Backend'},
            format='json',
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json() == {'intercepted': True, 'action': 'partial_update'}
        assert recorded == [('data_mart', 'partial_update', {'name': 'Via Custom Backend'})]
