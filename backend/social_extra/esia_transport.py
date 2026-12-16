# -*- coding: utf-8 -*-
"""
Транспорт ЕСИА: 'direct' — прямой доступ (EsiaOAuth2, в DEBUG — EsiaOAuth2Test), 'vipnet_edi' — шлюз
ViPNet ЭДО Шлюз безопасности 3. SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE (только в DEBUG): True — виртуальный шлюз
внутри процесса, 'http' — виртуальный шлюз по HTTP на SOCIAL_AUTH_ESIA_VIPNET_EDI_URL, False — настоящий.

Вызывается из settings.py портала при загрузке настроек, поэтому импортирует только django.core.exceptions.
Неверная конфигурация — ImproperlyConfigured при старте, без отката на direct.
"""
from django.core.exceptions import ImproperlyConfigured

DIRECT_BACKENDS = ('social_extra.backends.EsiaOAuth2', 'social_extra.backends.EsiaOAuth2Test')
VIPNET_EDI_BACKEND = 'social_extra.esia_vipnet_edi.EsiaVipnetEdiOAuth2'
VIPNET_EDI_REQUIRED = ('URL', 'LOGIN', 'PASSWORD')
VIPNET_EDI_FAKE_HTTP = 'http'
VIPNET_EDI_FAKE_REQUIRED = {False: VIPNET_EDI_REQUIRED, True: (), VIPNET_EDI_FAKE_HTTP: ('URL',)}


def select_esia_backend(transport, debug, options):
    """Путь класса ЕСИА-бэкенда по переключателю и настройкам options."""
    fake = options.get('SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE') or False
    if fake not in VIPNET_EDI_FAKE_REQUIRED:
        raise ImproperlyConfigured(
            "Unknown SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE %r, expected False, True or 'http'" % (fake,))
    if fake and not debug:
        raise ImproperlyConfigured('SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE is allowed only with DEBUG = True')
    if transport == 'direct':
        return DIRECT_BACKENDS[1] if debug else DIRECT_BACKENDS[0]
    if transport == 'vipnet_edi':
        missing = ['SOCIAL_AUTH_ESIA_VIPNET_EDI_' + name for name in VIPNET_EDI_FAKE_REQUIRED[fake]
                   if not options.get('SOCIAL_AUTH_ESIA_VIPNET_EDI_' + name)]
        if missing:
            raise ImproperlyConfigured(
                "SOCIAL_AUTH_ESIA_TRANSPORT = 'vipnet_edi' requires settings: %s" % ', '.join(missing))
        return VIPNET_EDI_BACKEND
    raise ImproperlyConfigured(
        "Unknown SOCIAL_AUTH_ESIA_TRANSPORT %r, expected 'direct' or 'vipnet_edi'" % (transport,))


def esia_transport_settings(options, debug):
    """
    Значения SOCIAL_AUTH_ESIA_TRANSPORT, SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE и AUTHENTICATION_BACKENDS
    по настройкам options (locals() settings.py). По умолчанию транспорт 'direct', виртуальный шлюз — при DEBUG;
    прямой бэкенд в AUTHENTICATION_BACKENDS заменяется выбранным.
    """
    transport = options.get('SOCIAL_AUTH_ESIA_TRANSPORT', 'direct')
    fake = options.get('SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE', debug)
    backend = select_esia_backend(transport, debug, dict(options, SOCIAL_AUTH_ESIA_VIPNET_EDI_FAKE=fake))
    backends = [backend if path in DIRECT_BACKENDS else path for path in options['AUTHENTICATION_BACKENDS']]
    return transport, fake, backends
