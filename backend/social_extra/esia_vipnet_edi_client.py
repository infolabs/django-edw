# -*- coding: utf-8 -*-
"""
Клиент JSON-API ViPNet ЭДО Шлюз безопасности 3 (модуль взаимодействия с ЕСИА и ЦПГ).

Справочник разработчика ФРКЕ.00197-02 33 06, версия 3.6. Модуль не зависит от
криптографии (M2Crypto, pycades): подпись запросов к ЕСИА выполняет шлюз.

Ошибки шлюза и ЕСИА сводятся к `VipnetEdiError`. Логин, пароль, JWT шлюза и маркеры ЕСИА
в журнал `esia` не пишутся.
"""
import base64
import json
import logging
import time

import requests
from requests.exceptions import RequestException

from django.core.cache import cache

esia_logger = logging.getLogger('esia')

AUTH_NEW_PATH = '/auth/new'
AUTH_EXPAND_PATH = '/auth/expand'
AUTH_REVOKE_PATH = '/auth/revoke'
ESIA_PROTO_PATH = '/edi/g2g/service/esia/proto/Esia'

METHOD_GET_AUTH_URL = 'getAuthUrl'
METHOD_AUTH = 'auth'
METHOD_GET_PERSON = 'getPerson'
METHOD_GET_ORGANIZATION = 'getOrganization'
METHOD_EXTEND_TOKEN = 'extendToken'


class VipnetEdiError(Exception):
    """Ошибка шлюза ViPNet EDI или ЕСИА, полученная через шлюз."""

    def __init__(self, code=None, message='', http_status=None, category=None):
        super().__init__(code, message, http_status, category)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.category = category

    def __str__(self):
        return 'VipnetEdiError(code={!r}, http_status={!r}, category={!r}, message={!r})'.format(
            self.code, self.http_status, self.category, self.message)


def decode_jwt_payload(token):
    """
    Payload JWT без проверки подписи: JWT шлюза и маркеры ЕСИА подписаны HS256 или ГОСТ Р 34.10-2012,
    PyJWT проверить их не может, а токены получены по доверенному каналу. Ошибка разбора — ValueError.
    """
    try:
        part = token.split('.')[1]
        part += '=' * (-len(part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(part.encode('ascii')).decode('utf-8'))
    except Exception as exc:
        raise ValueError('malformed JWT') from exc
    if not isinstance(payload, dict):
        raise ValueError('malformed JWT payload')
    return payload


def _to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


class VipnetEdiClient:

    def __init__(self, base_url, login, password, timeout=(5, 30), role=None, verify_ssl=True,
                 token_cache_key='esia_vipnet_edi:jwt', ttl_gap=60, session=None):
        self.base_url = (base_url or '').rstrip('/')
        self.login = login
        self.password = password
        self.timeout = timeout
        self.role = role
        self.verify_ssl = verify_ssl
        self.token_cache_key = token_cache_key
        self.ttl_gap = ttl_gap
        self.session = session if session is not None else requests.Session()

    # --- транспорт ------------------------------------------------------------------------------
    def _post(self, url, label, **kwargs):
        started = time.time()
        try:
            response = self.session.post(url, timeout=self.timeout, verify=self.verify_ssl, **kwargs)
        except RequestException as exc:
            esia_logger.warning('vipnet_edi %s: network error %s', label, exc.__class__.__name__)
            raise VipnetEdiError(message='%s: %s' % (label, exc.__class__.__name__), category='network') from exc
        esia_logger.debug('vipnet_edi %s: HTTP %s, %.0f ms', label, response.status_code,
                          (time.time() - started) * 1000)
        return response

    def _http_error(self, response, label):
        headers = response.headers
        error = VipnetEdiError(
            code=_to_int(headers.get('X-G2G-Error-Code')),
            message=headers.get('X-G2G-Error-Message') or 'HTTP %s' % response.status_code,
            http_status=response.status_code,
            category=headers.get('X-G2G-Error-Category'),
        )
        esia_logger.warning('vipnet_edi %s: gateway error HTTP %s code=%s category=%s uri=%s message=%s',
                            label, error.http_status, error.code, error.category, headers.get('X-Uri'),
                            error.message)
        return error

    # --- сервисная аутентификация -----------------------------------------------------------------
    def _cache_get(self):
        try:
            return cache.get(self.token_cache_key)
        except Exception:
            esia_logger.warning('vipnet_edi: cache is unavailable, gateway JWT is not reused')
            return None

    def _cache_set(self, token, ttl):
        try:
            cache.set(self.token_cache_key, token, ttl)
        except Exception:
            esia_logger.warning('vipnet_edi: cache is unavailable, gateway JWT is not stored')

    def _token_ttl(self, token):
        """Срок хранения JWT в кэше: `exp` из payload (число или строка) минус запас; 0 — не хранить."""
        try:
            exp = int(decode_jwt_payload(token)['exp'])
        except (ValueError, KeyError, TypeError):
            return 0
        return max(int(exp - time.time()) - self.ttl_gap, 0)

    def _service_token(self, force=False):
        if not force:
            token = self._cache_get()
            if token:
                esia_logger.debug('vipnet_edi: gateway JWT from cache')
                return token
        url = self.base_url + AUTH_NEW_PATH
        if self.role:
            url += '?role=%s' % self.role
        response = self._post(url, 'auth/new', auth=(self.login, self.password))
        if response.status_code != 200:
            raise self._http_error(response, 'auth/new')
        # Тело ответа — голый JWT в text/plain, не JSON (Справочник, с. 16).
        token = (response.text or '').strip().strip('"')
        if token.count('.') != 2:
            esia_logger.warning('vipnet_edi auth/new: unexpected response body')
            raise VipnetEdiError(message='auth/new: unexpected response', http_status=response.status_code,
                                 category='protocol')
        ttl = self._token_ttl(token)
        if ttl > 0:
            self._cache_set(token, ttl)
        esia_logger.debug('vipnet_edi auth/new: gateway JWT issued, cached for %s s', ttl)
        return token

    # --- методы Esia --------------------------------------------------------------------------------
    def _call(self, method, payload):
        url = '{}{}?method={}&format=json'.format(self.base_url, ESIA_PROTO_PATH, method)
        response = None
        for attempt in (0, 1):
            token = self._service_token(force=bool(attempt))
            response = self._post(url, method, json=payload, headers={
                'Authorization': 'Bearer ' + token,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            })
            # Только HTTP 401 шлюза означает истёкший JWT шлюза. ErrorResponse с http_status 401 при HTTP 200 —
            # ошибка ЕСИА (например, invalidToken), JWT шлюза от неё не обновляется.
            if response.status_code == 401 and attempt == 0:
                esia_logger.info('vipnet_edi %s: gateway JWT rejected, refreshing once', method)
                continue
            break
        if response.status_code >= 400:
            raise self._http_error(response, method)
        return self._parse(response, method)

    def _parse(self, response, method):
        try:
            body = json.loads(response.text)
        except (TypeError, ValueError):
            body = None
        if not isinstance(body, dict) or not body:
            esia_logger.warning('vipnet_edi %s: unexpected response body, HTTP %s uri=%s', method,
                                response.status_code, response.headers.get('X-Uri'))
            raise VipnetEdiError(message='%s: unexpected response' % method, http_status=response.status_code,
                                 category='protocol')
        error = body.get('error')
        if error:
            if not isinstance(error, dict):
                error = {'message': str(error)}
            result = VipnetEdiError(code=_to_int(error.get('code')), message=error.get('message') or '',
                                    http_status=_to_int(error.get('http_status')), category='esia')
            esia_logger.warning('vipnet_edi %s: ESIA error code=%s http_status=%s uri=%s message=%s', method,
                                result.code, result.http_status, response.headers.get('X-Uri'), result.message)
            raise result
        # Справочник оборачивает результат в {"data": …}, стенд шлюза отдаёт его без обёртки.
        return body['data'] if 'data' in body else body

    def _require(self, data, method, *keys):
        if not isinstance(data, dict) or any(not data.get(key) for key in keys):
            esia_logger.warning('vipnet_edi %s: response has no %s', method, ', '.join(keys))
            raise VipnetEdiError(message='%s: incomplete response' % method, category='protocol')
        return data

    @staticmethod
    def _tokens(data):
        """expires_in в описании — int, в примерах приходит строкой."""
        data = dict(data)
        if 'expires_in' in data:
            data['expires_in'] = _to_int(data['expires_in'])
        return data

    @staticmethod
    def _collection(collection):
        if collection is None:
            return None
        if isinstance(collection, dict):
            return dict(collection)
        return {'collection_name': collection}

    # --- публичные методы ---------------------------------------------------------------------------
    def get_auth_url(self, scopes, auth_redirect_uri, access_type, client_id):
        data = self._call(METHOD_GET_AUTH_URL, {
            'scopes': list(scopes),
            'auth_redirect_uri': auth_redirect_uri,
            'access_type': access_type,
            'client_id': client_id,
        })
        return self._require(data, METHOD_GET_AUTH_URL, 'url', 'code_verifier')

    def auth(self, code, code_verifier, client_id, auth_redirect_uri, scopes):
        data = self._call(METHOD_AUTH, {
            'scopes': list(scopes),
            'auth_redirect_uri': auth_redirect_uri,
            'code': code,
            'code_verifier': code_verifier,
            'client_id': client_id,
        })
        return self._tokens(self._require(data, METHOD_AUTH, 'access_token'))

    def get_person(self, access_token, scopes=None, collection=None):
        payload = {'access_token': access_token}
        if scopes is not None:
            payload['scopes'] = list(scopes)
        if collection is not None:
            payload['collection'] = self._collection(collection)
        return self._call(METHOD_GET_PERSON, payload)

    def get_organization(self, access_token, organization_id, scopes=None, collection=None):
        payload = {'access_token': access_token, 'organization_id': str(organization_id)}
        if scopes is not None:
            payload['scopes'] = list(scopes)
        if collection is not None:
            payload['collection'] = self._collection(collection)
        return self._call(METHOD_GET_ORGANIZATION, payload)

    def extend_token(self, refresh_token, scopes, auth_redirect_uri, client_id, organization_id=None):
        """Заготовка: рабочий вход маркеры ЕСИА не продлевает."""
        payload = {
            'scopes': list(scopes),
            'auth_redirect_uri': auth_redirect_uri,
            'refresh_token': refresh_token,
            'client_id': client_id,
        }
        if organization_id is not None:
            payload['organization_id'] = str(organization_id)
        data = self._call(METHOD_EXTEND_TOKEN, payload)
        return self._tokens(self._require(data, METHOD_EXTEND_TOKEN, 'access_token'))
