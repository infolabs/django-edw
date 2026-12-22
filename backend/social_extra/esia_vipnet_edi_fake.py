# -*- coding: utf-8 -*-
"""
Виртуальный шлюз ViPNet ЭДО Шлюз безопасности 3 для разработки без стенда.

Повторяет то, чем пользуется портал: /auth/new, /auth/expand, /auth/revoke и методы getAuthUrl, auth,
getPerson, getOrganization, extendToken модуля ЕСИА — с теми же путями, заголовками X-G2G-* и HTTP 401
на просроченный JWT. Результат метода — объект без обёртки, как на стенде шлюза; при
SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE_WRAP_DATA — {"data": …}, как в справочнике. Ошибка ЕСИА — {"error": …}.
Подписи JWT ненастоящие, коды ошибок шлюза условные.

Как в EsiaOAuth2Test, шаг входа в ЕСИА пропускается: getAuthUrl сразу возвращает адрес возврата портала
с выданным code и state. Пользователь — профиль SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE_PROFILE из PROFILES
(по умолчанию trusted).

Включается SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE (в settings.py по умолчанию равна DEBUG) и работает только
при DEBUG. При True бэкенд обращается к шлюзу без сети, через fake_gateway_session(); при 'http' — по HTTP
на SOCIAL_AUTH_ESIA_VIPNET_EDI_URL, то есть на view /esia-vipnet-edi-fake/ этого же портала (под runserver;
сервер с одним синхронным воркером зависнет на запросе к самому себе). Состояние — в кэше Django.
"""
import base64
import json
import secrets
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404, HttpResponse
from django.urls import re_path
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from social_extra.esia_vipnet_edi_client import (
    AUTH_EXPAND_PATH, AUTH_NEW_PATH, AUTH_REVOKE_PATH, ESIA_PROTO_PATH, METHOD_AUTH, METHOD_EXTEND_TOKEN,
    METHOD_GET_AUTH_URL, METHOD_GET_ORGANIZATION, METHOD_GET_PERSON, decode_jwt_payload)

FAKE_BASE_URL = 'http://vipnet-edi.fake'
FAKE_LOGIN = 'fake'
FAKE_PASSWORD = 'fake'
FAKE_PROFILE = 'trusted'
FAKE_HTTP = 'http'
URL_NAMESPACE = 'esia_vipnet_edi_fake'

CACHE_PREFIX = 'esia_vipnet_edi_fake:'
SERVICE_JWT_LIFETIME = 1800
STATE_LIFETIME = 900
CODE_LIFETIME = 300
ACCESS_TOKEN_LIFETIME = 3600
REFRESH_TOKEN_LIFETIME = 86400

# Справочник шлюза, приложение А, таблица 42: скоупы, которые принимает getAuthUrl
ESIA_SCOPES = frozenset((
    'openid', 'fullname', 'birthdate', 'gender', 'citizenship', 'snils', 'inn', 'id_doc', 'birthplace',
    'medical_doc', 'military_doc', 'foreign_passport_doc', 'drivers_licence_doc', 'birth_cert_doc',
    'residence_doc', 'temporary_residence_doc', 'email', 'mobile', 'addresses', 'usr_org', 'usr_avt',
    'self_employed', 'usr_reg_cxt', 'read_bio_type', 'read_bio_type_exp',
))


def _contact(kind, value):
    return {'stateFacts': ['Identifiable'], 'type': kind, 'vrfStu': 'VERIFIED', 'value': value}


def _address(kind, flat):
    return {
        'stateFacts': ['Identifiable'], 'type': kind, 'addressStr': 'Белгородская область, г Белгород',
        'countryId': 'RUS', 'zipCode': '308000', 'region': 'Белгородская', 'city': 'Белгород',
        'street': 'Гражданский', 'house': '38', 'flat': flat, 'fiasCode': '31-0-000-001-000-000-0001-0000-000',
    }


_ADDRESSES = [_address('PRG', '1'), _address('PLV', '2')]

_ORGANISATION = {
    'stateFacts': ['Identifiable'], 'oid': 1000000101, 'prnOid': 1000000002, 'type': 'LEGAL',
    'fullName': 'Общество с ограниченной ответственностью «Тест»', 'shortName': 'ООО «Тест»',
    'ogrn': '1023100000001', 'chief': True, 'admin': True, 'active': True, 'hasRightOfSubstitution': True,
    'isLiquidated': False, 'email': 'org@example.ru', 'phone': '+7(4722)000001',
}

# Тестовые пользователи; fail — метод, на котором ЕСИА ответит ошибкой
PROFILES = (
    {'key': 'trusted', 'title': 'Подтверждённая учётная запись', 'oid': 1000000001, 'is_tru': True,
     'person': {'firstName': 'Иван', 'lastName': 'Тестов', 'middleName': 'Иванович',
                'birthDate': '01.10.1981', 'gender': 'M'},
     'contacts': [_contact('EML', 'ivan.testov@example.ru'), _contact('MBT', '+7(900)0000001')],
     'addresses': _ADDRESSES, 'orgs': []},
    {'key': 'organisation', 'title': 'Руководитель организации', 'oid': 1000000002, 'is_tru': True,
     'person': {'firstName': 'Пётр', 'lastName': 'Руководителев', 'middleName': 'Петрович',
                'birthDate': '15.03.1975', 'gender': 'M'},
     'contacts': [_contact('EML', 'petr.chief@example.ru'), _contact('MBT', '+7(900)0000002')],
     'addresses': _ADDRESSES, 'orgs': [_ORGANISATION]},
    {'key': 'simplified', 'title': 'Упрощённая учётная запись', 'oid': 1000000003, 'is_tru': False,
     'person': {'firstName': 'Анна', 'lastName': 'Упрощённая', 'middleName': 'Сергеевна',
                'birthDate': '20.07.1990', 'gender': 'F'},
     'contacts': [_contact('EML', 'anna.simple@example.ru')], 'addresses': [], 'orgs': []},
    {'key': 'no_email', 'title': 'Без адреса электронной почты', 'oid': 1000000004, 'is_tru': True,
     'person': {'firstName': 'Олег', 'lastName': 'Беспочтов', 'middleName': 'Олегович',
                'birthDate': '05.12.1985', 'gender': 'M'},
     'contacts': [_contact('MBT', '+7(900)0000004')], 'addresses': _ADDRESSES, 'orgs': []},
    {'key': 'person_error', 'title': 'Ошибка ЕСИА при запросе данных пользователя', 'oid': 1000000005,
     'is_tru': True, 'fail': METHOD_GET_PERSON,
     'person': {'firstName': 'Ошибка', 'lastName': 'Данных', 'middleName': '', 'birthDate': '01.01.1980',
                'gender': 'M'},
     'contacts': [], 'addresses': [], 'orgs': []},
)
PROFILES_BY_KEY = {profile['key']: profile for profile in PROFILES}


def is_enabled():
    return bool(settings.DEBUG and getattr(settings, 'SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE', False))


def _b64(data):
    if not isinstance(data, bytes):
        data = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _jwt(header, payload):
    return '.'.join((_b64(header), _b64(payload), _b64(b'fake-signature')))


def _collection(elements):
    return {'stateFacts': ['hasSize'], 'size': len(elements), 'eTag': uuid.uuid4().hex.upper(),
            'elements': [dict(element) for element in elements]}


def _key(kind, value):
    return '%s%s:%s' % (CACHE_PREFIX, kind, value)


def _jti(token):
    try:
        return decode_jwt_payload(token).get('jti')
    except Exception:
        return None


class Reply:
    def __init__(self, status, text, content_type='application/json; charset=utf-8', headers=None):
        self.status = status
        self.text = text
        self.content_type = content_type
        self.headers = dict(headers or {})


class FakeGateway:
    """Ответы шлюза: dispatch(path, query, authorization, body) -> Reply."""

    def dispatch(self, path, query, authorization, body):
        if path == AUTH_NEW_PATH:
            return self.auth_new(authorization)
        if path == AUTH_EXPAND_PATH:
            return self.auth_expand(authorization)
        if path == AUTH_REVOKE_PATH:
            return self.auth_revoke(authorization)
        if path == ESIA_PROTO_PATH:
            return self.esia(query.get('method'), authorization, body)
        return self.gateway_error(404, 1004, 'NOT_FOUND', 'Unknown path: %s' % path, path)

    # ответы

    @staticmethod
    def gateway_error(status, code, category, message, uri=''):
        headers = {'X-G2G-Error-Code': str(code), 'X-G2G-Error-Category': category,
                   'X-G2G-Error-Message': message, 'X-Uri': uri}
        return Reply(status, message, 'text/plain; charset=utf-8', headers)

    @staticmethod
    def data(value):
        if getattr(settings, 'SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE_WRAP_DATA', False):
            value = {'data': value}
        return Reply(200, json.dumps(value, ensure_ascii=False))

    @staticmethod
    def esia_error(code, message, http_status):
        body = {'error': {'code': code, 'message': message, 'http_status': http_status}}
        return Reply(200, json.dumps(body, ensure_ascii=False))

    def validation_error(self, message):
        return self.gateway_error(400, 10042, 'VALIDATION', message, ESIA_PROTO_PATH)

    # JWT шлюза

    def issue_service_jwt(self):
        now = int(time.time())
        jti = uuid.uuid4().hex
        payload = {'iss': 'FAKE', 'rol': 'INFORMATION_SYSTEM', 'acc': True, 'jti': jti, 'iat': now,
                   'exp': str(now + SERVICE_JWT_LIFETIME)}
        cache.set(_key('jwt', jti), True, SERVICE_JWT_LIFETIME)
        return Reply(200, _jwt({'typ': 'JWT', 'alg': 'GOST3410_2012_256'}, payload), 'text/plain; charset=utf-8')

    def service_jwt(self, authorization):
        if not authorization or not authorization.startswith('Bearer '):
            return None
        jti = _jti(authorization[len('Bearer '):].strip())
        return jti if jti and cache.get(_key('jwt', jti)) else None

    def unauthorized(self, uri):
        return self.gateway_error(401, 1002, 'AUTHENTICATION', 'Token is invalid or expired', uri)

    def auth_new(self, authorization):
        credentials = None
        if authorization and authorization.startswith('Basic '):
            try:
                login, _, password = base64.b64decode(authorization[len('Basic '):]).decode('utf-8').partition(':')
                credentials = (login, password)
            except Exception:
                credentials = None
        if credentials != fake_credentials():
            return self.gateway_error(401, 1001, 'AUTHENTICATION', 'Person not found or incorrect password',
                                      AUTH_NEW_PATH)
        return self.issue_service_jwt()

    def auth_expand(self, authorization):
        jti = self.service_jwt(authorization)
        if jti is None:
            return self.unauthorized(AUTH_EXPAND_PATH)
        cache.delete(_key('jwt', jti))
        return self.issue_service_jwt()

    def auth_revoke(self, authorization):
        jti = self.service_jwt(authorization)
        if jti is None:
            return self.unauthorized(AUTH_REVOKE_PATH)
        cache.delete(_key('jwt', jti))
        return Reply(200, '', 'text/plain; charset=utf-8')

    # модуль ЕСИА

    def esia(self, method, authorization, body):
        if self.service_jwt(authorization) is None:
            return self.unauthorized(ESIA_PROTO_PATH)
        handler = {
            METHOD_GET_AUTH_URL: self.get_auth_url,
            METHOD_AUTH: self.auth,
            METHOD_GET_PERSON: self.get_person,
            METHOD_GET_ORGANIZATION: self.get_organization,
            METHOD_EXTEND_TOKEN: self.extend_token,
        }.get(method)
        if handler is None:
            return self.gateway_error(404, 1004, 'NOT_FOUND', 'Method is not supported by fake gateway: %s' % method,
                                      ESIA_PROTO_PATH)
        try:
            payload = json.loads(body.decode('utf-8') if isinstance(body, bytes) else body or '')
        except ValueError:
            return self.validation_error('Request body is not JSON')
        if not isinstance(payload, dict):
            return self.validation_error('Request body is not JSON object')
        return handler(payload)

    def required(self, payload, *names):
        missing = [name for name in names if not payload.get(name)]
        return self.validation_error('Missing required fields: %s' % ', '.join(missing)) if missing else None

    def get_auth_url(self, payload):
        error = self.required(payload, 'scopes', 'auth_redirect_uri', 'access_type', 'client_id')
        if error:
            return error
        scopes = payload['scopes']
        if not isinstance(scopes, list):
            return self.validation_error('scopes must be a list')
        unknown = [scope for scope in scopes if scope not in ESIA_SCOPES]
        if unknown:
            return self.validation_error('Unknown scopes: %s' % ', '.join(unknown))
        profile = fake_profile()
        state = str(uuid.uuid4())
        verifier = secrets.token_urlsafe(32)
        code = secrets.token_urlsafe(24)
        cache.set(_key('state', state), {
            'code_verifier': verifier, 'redirect_uri': payload['auth_redirect_uri'],
            'client_id': payload['client_id'], 'scopes': scopes, 'access_type': payload['access_type'],
        }, STATE_LIFETIME)
        cache.set(_key('code', code), {'state': state, 'profile': profile['key']}, CODE_LIFETIME)
        url = _with_query(payload['auth_redirect_uri'], {'code': code, 'state': state})
        return self.data({'url': url, 'code_verifier': verifier})

    def invalid_grant(self):
        return self.esia_error(7004, 'esia error: code ESIA-007004, description: invalid_grant (fake gateway)', 400)

    def auth(self, payload):
        error = self.required(payload, 'code', 'code_verifier', 'client_id', 'auth_redirect_uri', 'scopes')
        if error:
            return error
        grant = cache.get(_key('code', payload['code']))
        if not grant:
            return self.invalid_grant()
        cache.delete(_key('code', payload['code']))
        request = cache.get(_key('state', grant['state']))
        if (not request or request['code_verifier'] != payload['code_verifier']
                or request['redirect_uri'] != payload['auth_redirect_uri']
                or request['client_id'] != payload['client_id']):
            return self.invalid_grant()
        cache.delete(_key('state', grant['state']))
        profile = PROFILES_BY_KEY[grant['profile']]
        return self.data(self.issue_tokens(profile, request['client_id'], request['scopes'],
                                           offline=request['access_type'] == 'offline'))

    def issue_tokens(self, profile, client_id, scopes, offline, id_token=True):
        now = int(time.time())
        jti = uuid.uuid4().hex
        cache.set(_key('access', jti), {'profile': profile['key'], 'client_id': client_id, 'scopes': scopes},
                  ACCESS_TOKEN_LIFETIME)
        access_token = _jwt(
            {'ver': 1, 'typ': 'JWT', 'sbt': 'access', 'alg': 'GOST3410_2012_256'},
            {'scope': ' '.join(scopes), 'urn:esia:sbj_id': profile['oid'], 'client_id': client_id, 'jti': jti,
             'iat': now, 'exp': now + ACCESS_TOKEN_LIFETIME, 'iss': 'http://esia.fake/'})
        tokens = {'access_token': access_token, 'expires_in': str(ACCESS_TOKEN_LIFETIME)}
        if id_token and 'openid' in scopes:
            tokens['id_token'] = _jwt(
                {'ver': 0, 'typ': 'JWT', 'sbt': 'id', 'alg': 'GOST3410_2012_256'},
                {'aud': client_id, 'sub': profile['oid'], 'iss': 'http://esia.fake/', 'iat': now,
                 'exp': now + ACCESS_TOKEN_LIFETIME, 'urn:esia:amd': 'PWD',
                 'urn:esia:sbj': {'urn:esia:sbj:typ': 'P', 'urn:esia:sbj:oid': profile['oid'],
                                  'urn:esia:sbj:nam': 'OID.%s' % profile['oid'],
                                  'urn:esia:sbj:is_tru': profile['is_tru']}})
        if offline:
            refresh_token = str(uuid.uuid4())
            cache.set(_key('refresh', refresh_token),
                      {'profile': profile['key'], 'client_id': client_id, 'scopes': scopes}, REFRESH_TOKEN_LIFETIME)
            tokens['refresh_token'] = refresh_token
        return tokens

    def access_profile(self, payload):
        jti = _jti(payload.get('access_token') or '')
        grant = cache.get(_key('access', jti)) if jti else None
        return PROFILES_BY_KEY[grant['profile']] if grant else None

    def invalid_token(self):
        return self.esia_error(5011, 'esia error: code invalidToken, description: Token is invalid (fake gateway)',
                               401)

    def get_person(self, payload):
        profile = self.access_profile(payload)
        if profile is None:
            return self.invalid_token()
        if profile.get('fail') == METHOD_GET_PERSON:
            return self.esia_error(1000, 'ЕСИА не передала код ошибки', 500)
        collection = payload.get('collection')
        if collection:
            name = collection.get('collection_name') if isinstance(collection, dict) else collection
            elements = {'ctts': profile['contacts'], 'addrs': profile['addresses'], 'orgs': profile['orgs']}.get(name)
            if elements is None:
                return self.validation_error('Unknown collection: %s' % name)
            return self.data(_collection(elements))
        person = {'stateFacts': ['EntityRoot'], 'eTag': uuid.uuid4().hex.upper(), 'status': 'REGISTERED',
                  'verifying': False, 'trusted': profile['is_tru'], 'updatedOn': int(time.time())}
        person.update(profile['person'])
        person['contacts'] = _collection(profile['contacts'])
        return self.data(person)

    def get_organization(self, payload):
        profile = self.access_profile(payload)
        if profile is None:
            return self.invalid_token()
        organisation_id = str(payload.get('organization_id') or '')
        for organisation in profile['orgs']:
            if str(organisation['oid']) == organisation_id:
                return self.data(dict(organisation))
        return self.esia_error(404, 'esia error: organization %s not found (fake gateway)' % organisation_id, 404)

    def extend_token(self, payload):
        error = self.required(payload, 'refresh_token', 'client_id')
        if error:
            return error
        grant = cache.get(_key('refresh', payload['refresh_token']))
        if not grant or grant['client_id'] != payload['client_id']:
            return self.invalid_grant()
        cache.delete(_key('refresh', payload['refresh_token']))
        return self.data(self.issue_tokens(PROFILES_BY_KEY[grant['profile']], grant['client_id'],
                                           payload.get('scopes') or grant['scopes'], offline=True, id_token=False))


def fake_credentials():
    return (getattr(settings, 'SOCIAL_AUTH_ESIA_VIPNET_EDI_LOGIN', '') or FAKE_LOGIN,
            getattr(settings, 'SOCIAL_AUTH_ESIA_VIPNET_EDI_PASSWORD', '') or FAKE_PASSWORD)


def fake_profile():
    key = getattr(settings, 'SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE_PROFILE', '') or FAKE_PROFILE
    if key not in PROFILES_BY_KEY:
        raise ImproperlyConfigured('SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE_PROFILE: unknown profile %r, expected one of %s'
                                   % (key, ', '.join(PROFILES_BY_KEY)))
    return PROFILES_BY_KEY[key]


def _with_query(url, params):
    return '%s%s%s' % (url, '&' if '?' in url else '?', urlencode(params))


class FakeGatewayAdapter(BaseAdapter):
    """Транспорт requests: запросы к FAKE_BASE_URL уходят в FakeGateway внутри процесса."""

    def __init__(self, gateway=None):
        super().__init__()
        self.gateway = gateway or FakeGateway()

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        parsed = urlparse(request.url)
        query = {name: values[0] for name, values in parse_qs(parsed.query).items()}
        body = request.body or b''
        if isinstance(body, str):
            body = body.encode('utf-8')
        reply = self.gateway.dispatch(parsed.path, query, request.headers.get('Authorization'), body)
        response = requests.Response()
        response.status_code = reply.status
        response.headers = CaseInsensitiveDict(dict(reply.headers, **{'Content-Type': reply.content_type}))
        response._content = reply.text.encode('utf-8')
        response.encoding = 'utf-8'
        response.url = request.url
        response.request = request
        return response

    def close(self):
        pass


def fake_gateway_session():
    if not is_enabled():
        raise ImproperlyConfigured('Fake ViPNet EDI gateway requires DEBUG = True and SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE')
    session = requests.Session()
    session.mount(FAKE_BASE_URL + '/', FakeGatewayAdapter())
    return session


@csrf_exempt
@require_POST
def gateway_view(request, path):
    if not is_enabled():
        raise Http404
    query = {name: request.GET.get(name) for name in request.GET}
    reply = FakeGateway().dispatch('/' + path, query, request.META.get('HTTP_AUTHORIZATION'), request.body)
    response = HttpResponse(reply.text, status=reply.status, content_type=reply.content_type)
    for name, value in reply.headers.items():
        response[name] = value
    return response


app_name = URL_NAMESPACE
urlpatterns = [
    re_path(r'^(?P<path>auth/(?:new|expand|revoke)|edi/g2g/service/esia/proto/Esia)$', gateway_view,
            name='gateway'),
]
