# -*- coding: utf-8 -*-
"""
RUS: Системные проверки EDW (`manage.py check`).
"""
from __future__ import unicode_literals

from django.conf import settings
from django.core.checks import Tags, Warning, register

LOCAL_CACHE_BACKENDS = (
    'django.core.cache.backends.locmem.LocMemCache',
    'django.core.cache.backends.dummy.DummyCache',
)


@register(Tags.caches)
def check_shared_cache(app_configs=None, **kwargs):
    """
    RUS: EDW хранит в кэше `default` деревья терминов, фасеты и кольцевые буферы
    инвалидации. Кэш в памяти процесса не общий для воркеров: сигнал об изменении
    термина очищает кэш только у того процесса, который его обработал, а остальные
    отдают устаревшие фасеты до истечения `EDW_CACHE_DURATIONS`.
    """
    if settings.DEBUG:
        return []
    backend = (getattr(settings, 'CACHES', {}) or {}).get('default', {}).get(
        'BACKEND', 'django.core.cache.backends.locmem.LocMemCache')
    if backend in LOCAL_CACHE_BACKENDS:
        return [Warning(
            'EDW keeps term trees, term facets and their invalidation buffers in the "default" cache, '
            'but it is process-local ({}).'.format(backend.rsplit('.', 1)[-1]),
            hint='With several workers use a shared cache, e.g. django.core.cache.backends.redis.RedisCache '
                 'or Memcached; otherwise invalidation reaches only one worker.',
            id='edw.W001',
        )]
    return []
