"""
E7: BitField and RecursiveField are provided by the installed real packages,
and the synthetic application materializes exactly one root Entity.
"""

import pytest

from edw.deferred import ForeignKeyBuilder
from edw.models.data_mart import DataMartModel
from edw.models.entity import BaseEntity, EntityModel
from edw.models.term import TermModel
from edw.rest.serializers.data_mart import DataMartTreeSerializer
from edw.rest.serializers.term import TermTreeSerializer
from edw.tests.contract.app.models import ContractEntity


def test_bitfield_is_the_real_package():
    import bitfield

    assert bitfield.__file__.replace('\\', '/').endswith('/bitfield/__init__.py')
    assert '/stubs/' not in bitfield.__file__.replace('\\', '/')
    field = TermModel.attributes
    assert field.__class__.__module__.split('.')[0] == 'bitfield'
    flag = TermModel.attributes.is_characteristic
    assert int(flag) == 1


def test_multiselect_field_django52_flatchoices():
    from edw.models.fields.notification import MaxValueMultiFieldValidator, MultiSelectField

    choices = [('email', 'Email'), ('sms', 'SMS'), ('push', 'Push')]
    field = MultiSelectField(max_length=64, choices=choices)
    assert isinstance(field.validators[0], MaxValueMultiFieldValidator)
    assert bool(field.flatchoices) is False
    assert list(field.flatchoices) == choices
    assert field.get_choices_selected(field.get_choices_default()) == ['email', 'sms', 'push']
    parsed = field.to_python('email,push')
    assert list(parsed) == ['email', 'push']
    assert str(parsed) == 'Email, Push'
    assert field.get_prep_value(['email', 'push']) == 'email,push'

    unbounded = MultiSelectField(choices=choices)
    assert unbounded.validators == []
    assert list(unbounded.flatchoices) == choices


@pytest.mark.django_db
def test_recursive_field_is_the_real_package(api_client):
    import pathlib
    import sys

    from edw.models.defaults.term import Term
    from edw.rest.serializers.recursive import RecursiveField

    assert RecursiveField.__module__ == 'edw.rest.serializers.recursive'
    rec_path = pathlib.Path(sys.modules['edw.rest.serializers.recursive'].__file__).resolve()
    assert 'site-packages' in rec_path.parts
    assert '/stubs/' not in rec_path.as_posix()

    field = TermTreeSerializer().fields['children'].child
    assert isinstance(field, RecursiveField)
    data_mart_field = DataMartTreeSerializer().fields['children'].child
    assert isinstance(data_mart_field, RecursiveField)

    root = Term.objects.create(
        name='Root', slug='rec-root', active=True,
        specification_mode=Term.EXPANDED_SPECIFICATION,
    )
    child = Term.objects.create(
        name='Child', slug='rec-child', parent=root, active=True,
        specification_mode=Term.EXPANDED_SPECIFICATION,
    )
    Term.objects.create(name='Leaf', slug='rec-leaf', parent=child, active=True)
    response = api_client.get('/edw/api/terms/tree/')
    assert response.status_code == 200
    roots = [item for item in response.json() if item['slug'] == 'rec-root']
    assert len(roots) == 1
    assert roots[0]['children'][0]['slug'] == 'rec-child'
    assert roots[0]['children'][0]['children'][0]['slug'] == 'rec-leaf'


def test_single_root_entity():
    assert BaseEntity._meta.abstract is True
    assert ContractEntity._meta.abstract is False
    assert EntityModel.materialized is ContractEntity
    assert BaseEntity._materialized_model is ContractEntity
    roots = [
        name for abstract, name in ForeignKeyBuilder._materialized_models.items()
        if abstract == 'BaseEntity'
    ]
    assert roots == ['ContractEntity']
    assert DataMartModel.materialized._meta.app_label == 'edw_contracts'
    assert not ForeignKeyBuilder._pending_mappings
