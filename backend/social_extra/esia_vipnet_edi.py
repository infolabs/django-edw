# -*- coding: utf-8 -*-
"""
ЕСИА через шлюз ViPNet ЭДО Шлюз безопасности 3.

Наследник прямого бэкенда `EsiaOAuth2` с тем же `name = 'esia'`: пайплайн social-auth,
`DETAILS_MAP`, `get_user_details` и данные в БД не меняются, заменяется только транспорт
до ЕСИА (три операции: `auth_url`, `auth_complete`, `user_data`). Прямой бэкенд
(`social_extra.backends`) этим модулем не затрагивается.

Настройки — `SOCIAL_AUTH_ESIA_VIPNET_EDI_*`, мнемоника ИС — общая `SOCIAL_AUTH_ESIA_KEY`.
"""
import logging
from urllib.parse import parse_qs, urlparse

from django.http import HttpResponseRedirect

from social_extra.backends import ERROR_CODES, URL_ERROR_PATTERN, EsiaOAuth2
from social_extra.esia_vipnet_edi_client import VipnetEdiClient, VipnetEdiError, decode_jwt_payload

esia_logger = logging.getLogger('esia')


class EsiaVipnetEdiOAuth2(EsiaOAuth2):
    name = 'esia'

    # state приходит от шлюза после getAuthUrl, поэтому в redirect_uri его не вкладываем;
    # STATE_PARAMETER остаётся True (наследуется), иначе validate_state() ничего не проверяет.
    REDIRECT_STATE = False
    CODE_VERIFIER_SESSION_KEY = 'esia_vipnet_edi_code_verifier'
    # В перечне скоупов шлюза (Справочник, приложение A) нет устаревшего contacts, есть addresses.
    DEFAULT_SCOPE_MAP = {'contacts': 'addresses'}

    def client(self):
        fake_mode = self.setting('VIPNET_EDI_FAKE', False)
        params = dict(
            base_url=self.setting('VIPNET_EDI_URL'),
            login=self.setting('VIPNET_EDI_LOGIN'),
            password=self.setting('VIPNET_EDI_PASSWORD'),
            timeout=self.setting('VIPNET_EDI_TIMEOUT', (5, 30)),
            role=self.setting('VIPNET_EDI_ROLE'),
            verify_ssl=self.setting('VIPNET_EDI_VERIFY_SSL', True),
            token_cache_key=self.setting('VIPNET_EDI_TOKEN_CACHE_KEY', 'esia_vipnet_edi:jwt'),
            ttl_gap=self.setting('VIPNET_EDI_TTL_GAP', 60),
        )
        if fake_mode:
            from social_extra import esia_vipnet_edi_fake as fake
            params['login'], params['password'] = fake.fake_credentials()
            params['token_cache_key'] = 'esia_vipnet_edi:fake:jwt'
            if fake_mode != fake.FAKE_HTTP:
                params.update(base_url=fake.FAKE_BASE_URL, session=fake.fake_gateway_session())
        return VipnetEdiClient(**params)

    def get_redirect_uri(self, state=None):
        # Шлюз может требовать свой callback (…/g2g/esia_callback) вместо /oauth/complete/esia/.
        return self.setting('VIPNET_EDI_REDIRECT_URI') or super().get_redirect_uri(state)

    def gateway_scopes(self):
        """Скоупы без дублей, порядок сохранён; одинаковы в getAuthUrl и auth. openid обязателен.

        Устаревшие имена скоупов переводятся в новые по `VIPNET_EDI_SCOPE_MAP` только для шлюза:
        `SOCIAL_AUTH_ESIA_SCOPE` и пайплайн по-прежнему видят `contacts`.
        """
        scope_map = self.setting('VIPNET_EDI_SCOPE_MAP', self.DEFAULT_SCOPE_MAP) or {}
        scopes = list(dict.fromkeys(scope_map.get(scope, scope) for scope in self.get_scope()))
        if 'openid' not in scopes:
            scopes.insert(0, 'openid')
        return scopes

    @staticmethod
    def error_redirect():
        return HttpResponseRedirect(URL_ERROR_PATTERN.format(ERROR_CODES.ESIA_AUTH))

    # --- старт входа ------------------------------------------------------------------------------
    def auth_url(self):
        error_url = URL_ERROR_PATTERN.format(ERROR_CODES.ESIA_AUTH)
        try:
            data = self.client().get_auth_url(
                scopes=self.gateway_scopes(),
                auth_redirect_uri=self.get_redirect_uri(),
                access_type='offline',
                client_id=self.setting('KEY'),
            )
        except VipnetEdiError:
            return error_url
        url = data['url']
        state = parse_qs(urlparse(url).query).get('state', [''])[0]
        if not state:
            esia_logger.error('vipnet_edi getAuthUrl: URL without state')
            return error_url
        # Ключ, который читает штатный validate_state()
        self.strategy.session_set(self.name + '_state', state)
        self.strategy.session_set(self.CODE_VERIFIER_SESSION_KEY, data['code_verifier'])
        return url

    # --- завершение входа (ошибки ЕСИА и state обрабатывает EsiaOAuth2.auth_complete) -----------
    def esia_auth_complete(self, *args, **kwargs):
        self.process_error(self.data)
        self.validate_state()
        code_verifier = self.strategy.session_get(self.CODE_VERIFIER_SESSION_KEY)
        if not code_verifier:
            esia_logger.error('vipnet_edi auth_complete: no code_verifier in session')
            return self.error_redirect()
        try:
            response = self.client().auth(
                code=self.data.get('code'),
                code_verifier=code_verifier,
                client_id=self.setting('KEY'),
                auth_redirect_uri=self.get_redirect_uri(),
                scopes=self.gateway_scopes(),
            )
            self.strategy.session_pop(self.CODE_VERIFIER_SESSION_KEY)
            if not response.get('id_token'):
                # Без id_token нет oid и is_tru: код ошибки 1 вычислить нельзя.
                esia_logger.error('vipnet_edi auth: response without id_token (scope openid)')
                return self.error_redirect()
            return self.do_auth(response['access_token'], response=response, *args, **kwargs)
        except VipnetEdiError:
            return self.error_redirect()

    # --- данные пользователя ----------------------------------------------------------------------
    @staticmethod
    def _elements(collection):
        if isinstance(collection, dict):
            return list(collection.get('elements') or [])
        if isinstance(collection, list):
            return list(collection)
        return []

    @staticmethod
    def _oid_and_trusted(id_token):
        try:
            payload = decode_jwt_payload(id_token)
        except ValueError:
            raise VipnetEdiError(message='malformed id_token', category='protocol')
        subject = payload.get('urn:esia:sbj') or {}
        oid = subject.get('urn:esia:sbj:oid') or payload.get('sub')
        if not oid:
            raise VipnetEdiError(message='id_token without oid', category='protocol')
        return oid, bool(subject.get('urn:esia:sbj:is_tru'))

    def user_data(self, access_token, *args, **kwargs):
        id_token = (kwargs.get('response') or {}).get('id_token')
        if not id_token:
            raise VipnetEdiError(message='response without id_token', category='protocol')
        oid, is_trusted = self._oid_and_trusted(id_token)
        ret = {'id': oid, 'is_trusted': is_trusted}

        client = self.client()
        scope = self.get_scope()
        person = client.get_person(access_token) or {}

        # Контакты и адреса приходят либо встроенными в getPerson, либо коллекциями ctts / addrs (A-01).
        if 'contacts' in person:
            elements = self._elements(person['contacts'])
        else:
            elements = self._elements(client.get_person(access_token, collection='ctts'))
        if 'contacts' in scope or 'addresses' in scope:
            if 'addresses' in person:
                elements.extend(self._elements(person['addresses']))
            else:
                elements.extend(self._elements(client.get_person(access_token, collection='addrs')))
        if 'usr_org' in scope:
            organisations = self._elements(client.get_person(access_token, collection='orgs'))
            if organisations:
                ret['organisations'] = organisations

        for key, field in self.DETAILS_MAP['info'].items():
            ret[key] = person.get(field, '')
        for key, element_type in self.DETAILS_MAP['contacts'].items():
            ret.setdefault(key, {})
            for element in elements:
                if element.get('type') == element_type:
                    ret[key] = element
        return ret
