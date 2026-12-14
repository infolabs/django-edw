"""
Regression guards for legacy APIs removed in Django 4.0–5.2.

Verifies that:
* ``edw.utils.dateutils`` uses ``datetime.timezone.utc`` instead of removed ``django.utils.timezone.utc``;
* ``edw.models.fields.notification.MultiSelectField`` works with Django 5.2 ``Field.flatchoices``
  without calling removed ``Field._get_flatchoices()``;
* the retired storefront auth contour (``edw.forms.auth`` / ``edw.views.auth`` / ``edw.urls.auth``)
  and removed Django 1.x–5.1 symbols do not appear anywhere in ``edw`` product modules.
"""

import datetime
import importlib.util
import os
import re

import edw
from edw.models.fields.notification import MSFList, MultiSelectField
from edw.utils import dateutils


EDW_PACKAGE_DIR = os.path.dirname(os.path.abspath(edw.__file__))

REMOVED_API_PATTERNS = (
    ('django.utils.timezone.utc', re.compile(r'(?<![A-Za-z0-9_.])timezone\s*\.\s*utc')),
    ('from django.utils.timezone import utc', re.compile(r'(?<![A-Za-z0-9_])timezone\s+import\s+utc')),
    ('UserManager.make_random_password', re.compile(r'make_random_password')),
    ('Field._get_flatchoices', re.compile(r'\._get_flatchoices\s*\(')),
    ('django.core.urlresolvers', re.compile(r'django\.core\.urlresolvers')),
    ('ugettext*', re.compile(r'\bugettext(?:_lazy|_noop)?\b')),
    ('force_text / smart_text', re.compile(r'\b(?:force_text|smart_text)\b')),
    ('Signal(providing_args=...)', re.compile(r'providing_args\s*=')),
    ('django.views.i18n.javascript_catalog', re.compile(r'\b(?:null_)?javascript_catalog\b')),
)


def product_python_files():
    for root, dirs, files in os.walk(EDW_PACKAGE_DIR):
        dirs[:] = sorted(name for name in dirs if name not in ('tests', '__pycache__'))
        for name in sorted(files):
            if name.endswith('.py'):
                yield os.path.join(root, name)


def read_module_source(module):
    with open(os.path.abspath(module.__file__), encoding='utf-8') as source:
        return source.read()


def assert_no_removed_api(source, where):
    found = [label for label, pattern in REMOVED_API_PATTERNS if pattern.search(source)]
    assert not found, f'{where}: остались удалённые API {found}'


def test_removed_api_is_absent_in_target_stack():
    from django.db import models
    from django.utils import timezone as django_timezone

    assert not hasattr(django_timezone, 'utc'), 'в Django вернулся timezone.utc'
    assert not hasattr(models.CharField, '_get_flatchoices'), 'в Django вернулся _get_flatchoices'


def test_datetime_to_local_converts_utc_moment():
    naive = datetime.datetime(2020, 3, 1, 12, 30, 15)
    converted = dateutils.datetime_to_local(naive)
    assert converted.tzinfo is not None
    assert converted.utcoffset() == dateutils.local_tz.utcoffset(converted)
    assert converted == naive.replace(tzinfo=datetime.timezone.utc)
    assert naive.tzinfo is None
    assert dateutils.datetime_to_local(naive) == converted


def test_datetime_to_local_keeps_aware_input_moment_offset():
    msk_offset = datetime.timezone(datetime.timedelta(hours=3))
    aware = datetime.datetime(2020, 3, 1, 12, 30, 15, tzinfo=msk_offset)
    converted = dateutils.datetime_to_local(aware)
    assert converted.replace(tzinfo=None) == aware.replace(tzinfo=None)
    assert converted != aware


def test_dateutils_uses_utc_from_datetime():
    source = read_module_source(dateutils)
    assert_no_removed_api(source, 'edw/utils/dateutils.py')
    assert 'datetime_timezone.utc' in source


def test_multiselect_field_flatchoices_and_to_python_on_django5():
    field = MultiSelectField(max_length=64, choices=[('email', 'E-mail'), ('sms', 'SMS')])
    flat = field.flatchoices
    assert bool(flat) is False
    assert list(flat) == [('email', 'E-mail'), ('sms', 'SMS')]
    parsed = field.to_python('email, sms')
    assert isinstance(parsed, MSFList)
    assert list(parsed) == ['email', 'sms']
    assert str(parsed) == 'E-mail, SMS'


def test_retired_storefront_auth_modules_are_absent():
    for mod_name in ('edw.forms.auth', 'edw.views.auth', 'edw.urls.auth', 'edw.rest.serializers.auth'):
        assert importlib.util.find_spec(mod_name) is None, f'{mod_name} should be removed'


def test_javascript_catalog_view_works_on_django6():
    from django.test import RequestFactory
    from django.views.i18n import JavaScriptCatalog

    request = RequestFactory().get('/admin/jsi18n/')
    response = JavaScriptCatalog.as_view(packages=['edw'])(request)
    assert response.status_code == 200
    assert 'javascript' in response['Content-Type']


def test_no_removed_api_in_product_code():
    offenders = []
    for path in product_python_files():
        with open(path, encoding='utf-8') as source_file:
            source = source_file.read()
        for label, pattern in REMOVED_API_PATTERNS:
            if pattern.search(source):
                offenders.append(f'{os.path.relpath(path, EDW_PACKAGE_DIR)}: {label}')
    assert not offenders, f'в продуктовом коде остались удалённые API: {offenders}'
