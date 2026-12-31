from django.conf import settings
from django.utils.module_loading import import_string
from rest_framework.settings import api_settings

APP_LABEL = settings.EDW_APP_LABEL  # mandatory setting without default


GUEST_IS_ACTIVE_USER = getattr(settings, 'EDW_GUEST_IS_ACTIVE_USER', False)
"""
If ``EDW_GUEST_IS_ACTIVE_USER`` is True, Customers which declared themselves as guests, may request
a password reset, so that they can log into their account at a later time. The default is False.
"""

ENTITY_ATTRIBUTES = {
    'short_characteristics_max_count': 3,
    'short_marks_max_count': 5,
    'use_additional_characteristics_or_marks': True,
}
ENTITY_ATTRIBUTES.update(getattr(settings, 'EDW_ENTITY_ATTRIBUTES', {}))


def use_additional_characteristics_or_marks():
    overrides = getattr(settings, 'EDW_ENTITY_ATTRIBUTES', None) or {}
    if 'use_additional_characteristics_or_marks' in overrides:
        return bool(overrides['use_additional_characteristics_or_marks'])
    return bool(ENTITY_ATTRIBUTES.get('use_additional_characteristics_or_marks', True))


REST_DEFAULTS = {
    'read_only': False,
    'resource_read_only': None,
    # Retained as a backward-compatible no-op; legacy storefront auth routes were retired in 0.2.0.
    'enable_auth_urls': False,
    'enable_rebuild_urls': True,
    'authentication_classes': None,
    'default_permission_classes': None,
    'resource_permission_classes': None,
    'write_backend': None,
    'renderer_classes': None,
    'cache_control': None,
    'allowed_entity_models': None,
    'data_mart_queryset_filter': None,
    'data_mart_principal_scope': None,
    'term_queryset_filter': None,
    'entity_queryset_filter': None,
    'similarity_source_queryset_filter': None,
    'similarity_source_extra_terms': None,
    'similarity_profile_term_filter': None,
    'similarity_ancestor_closure': None,
    'similarity_conflict_terms': None,
    'similarity_relation_terms': None,
    'similarity_relation_target_labels': None,
    # Считать фасеты списка (`potential_terms_ids`, `real_terms_ids`); `?facets=false` — для одного запроса.
    'term_facets': True,
    # Политика хранения и потоковой отдачи файлов/изображений Entity:
    # 'public' (прямая статика + /download/), 'protected' (только авторизованный /download/, is_public=False),
    # 'hybrid' (выбор через entity.get_attachment_is_public(...)).
    'attachments_access_mode': 'public',
    'attachments_use_folders': True,
    'attachments_max_upload_bytes': 20 * 1024 * 1024,
    'attachments_allowed_extensions': None,
    'attachments_allow_unsafe_web_types': False,
    'attachments_inline_mime_types': (
        'application/pdf',
        'image/jpeg',
        'image/png',
        'image/webp',
        'image/gif',
    ),
    'protected_files_accel_prefix': None,
    # Окно удаления прикреплённого файла владельцем (в секундах; None = без ограничения по времени;
    # <=0 = запрет удаления владельцем без прав суперпользователя / кастомного permission_classes).
    'attachments_delete_grace_seconds': None,
    # Удалять осиротевший filer.File / filer.Image и физический файл из storage при DELETE вложения.
    'attachments_cleanup_orphan_files_on_delete': True,
}
REST = REST_DEFAULTS.copy()
REST.update(getattr(settings, 'EDW_REST', {}))


def get_rest_settings():
    merged = REST_DEFAULTS.copy()
    merged.update(REST)
    overrides = getattr(settings, 'EDW_REST', None)
    if overrides:
        merged.update(overrides)
    return merged


def get_rest_setting(key, default=None):
    merged = get_rest_settings()
    return merged.get(key, default)


def resolve_rest_callable(key):
    target = get_rest_setting(key)
    if target is None:
        return None
    if isinstance(target, str):
        return import_string(target)
    return target


def resolve_rest_classes(key):
    raw = get_rest_setting(key)
    if raw is None:
        return None
    return [import_string(item) if isinstance(item, str) else item for item in raw]


def resolve_resource_permission_classes(resource_name=None):
    mapping = get_rest_setting('resource_permission_classes')
    if resource_name and isinstance(mapping, dict) and mapping.get(resource_name) is not None:
        raw = mapping[resource_name]
        return [import_string(item) if isinstance(item, str) else item for item in raw]
    return resolve_rest_classes('default_permission_classes')


def resolve_write_backend(resource_name=None):
    target = get_rest_setting('write_backend')
    if isinstance(target, dict):
        target = target.get(resource_name)
    if target is None:
        return None
    if isinstance(target, str):
        target = import_string(target)
    if isinstance(target, type):
        return target()
    return target


def filter_rest_queryset(key, queryset, request=None, view=None):
    hook = resolve_rest_callable(key)
    if hook is not None:
        queryset = hook(queryset, request=request, view=view)
    if key == 'data_mart_queryset_filter':
        scope_hook = resolve_rest_callable('data_mart_principal_scope')
        if scope_hook is not None:
            queryset = scope_hook(queryset, request=request, view=view)
    return queryset


CACHE_DURATIONS = {
    'data_mart_children': 3600,
    'data_mart_all_active_terms': 3600,
    'data_mart_html_snippet': 86400,
    'data_mart_validate_term_model': 60,

    'term_decompress': 3600,
    'term_children': 3600,
    'term_ancestors': 3600,
    'term_all_attribute_descendants_ids': 3600,
    'term_attribute_ancestors': 3600,
    'term_all_active_root_ids': 3600,
    'term_ids_by_slug': 3600,

    'entity_html_snippet': 86400,
    'entity_terms_ids': 3600,
    'entity_data_mart': 3600,
    'entity_validate_term_model': 60,
    'entity_validate_data_mart_model': 60,

    'boundary_polygons': 86400
}
CACHE_DURATIONS.update(getattr(settings, 'EDW_CACHE_DURATIONS', {}))


CACHE_BUFFERS_SIZES = {
    'term_decompress': 500,
    'term_children': 500,
    'term_attribute_ancestors': 2000,

    'data_mart_children': 500,

    'entity_terms_ids': 500,
    'entity_data_mart': 500,
}
CACHE_BUFFERS_SIZES.update(getattr(settings, 'EDW_CACHE_BUFFERS_SIZES', {}))


REST_PAGINATION = {
    'data_mart_default_limit': api_settings.PAGE_SIZE,
    'data_mart_max_limit': 500,

    'term_default_limit': api_settings.PAGE_SIZE,
    'term_max_limit': 500,

    'entity_default_limit': api_settings.PAGE_SIZE,
    'entity_max_limit': 500,
}
REST_PAGINATION.update(getattr(settings, 'EDW_REST_PAGINATION', {}))


SEMANTIC_FILTER_DEFAULTS = {
    # Пока число конъюнктов КНФ не превышает лимит, фильтр строится как цепочка EXISTS
    # (PostgreSQL сводит их в semi join). Больше лимита (ИЛИ над И раскрывается
    # экспоненциально) — логическое выражение без раскрытия: на 1 млн объектов
    # профиль из 3 правил «И» по 3 части выполняется за ~0,4 с вместо ~4,8 с.
    'cnf_limit': 16,
}


def get_semantic_filter_setting(key):
    """RUS: Настройка семантического фильтра (читается при каждом обращении, учитывает override_settings)."""
    value = dict(SEMANTIC_FILTER_DEFAULTS)
    value.update(getattr(settings, 'EDW_SEMANTIC_FILTER', {}) or {})
    return value[key]


SEARCH_DEFAULTS = {
    'backend': 'edw.search.backends.DefaultSearchBackend',
    'max_query_length': 200,
    'fuzzy_enabled': True,
    'fuzzy_threshold': 0.38,
    'fuzzy_min_primary_hits': 3,
    'fuzzy_max_candidates': 400,
}


def get_search_settings():
    """Pluggable full-text & fuzzy search settings (re-read per call for override_settings)."""
    merged = dict(SEARCH_DEFAULTS)
    merged.update(getattr(settings, 'EDW_SEARCH', {}) or {})
    return merged


def get_search_setting(key, default=None):
    return get_search_settings().get(key, default)


SEMANTIC_SIMILARITY_DEFAULTS = {
    'default_limit': 10,
    'max_limit': 50,
    'candidate_pool_factor': 5,
    'min_pool_size': 100,
    'max_pool_size': 250,
    'max_sql_expanded_terms': 200,
    'phase1_max_postings': 25000,
    'small_scope_threshold': 2048,
    'structural_depth_beta': 0.35,
    'routing_ancestor_decay': 0.85,
    'relation_sideways_decay': 0.55,
    'min_match_ratio': 0.15,
    'default_min_score': 0.05,
    'max_descendant_expansion': 64,
    'max_sibling_expansion': 16,
    'xor_conflict_weight': 0.6,
    'routing_axis_exponent': 0.5,
    'routing_breadth_damping': 0.0,
    'similarity_axis_exponent': 0.25,
    'symmetric_axis_exponent': 0.25,
    'axis_scoped_excess': True,
    'use_rust_accel': True,
    'ic_cache_timeout': 300,
}


def get_semantic_similarity_settings():
    """Hybrid semantic similarity & routing settings (re-read per call for override_settings)."""
    merged = dict(SEMANTIC_SIMILARITY_DEFAULTS)
    merged.update(getattr(settings, 'EDW_SEMANTIC_SIMILARITY', {}) or {})
    return merged


def get_semantic_similarity_setting(key, default=None):
    return get_semantic_similarity_settings().get(key, default)


AI_DEFAULTS = {
    'enabled': False,
    'job_model': None,
    'trace_model': None,
    'artifact_model': None,
    'decision_chain': ['pull_worker', 'laya_onnx', 'laya_http', 'jev', 'stub'],
    'shadow_backends': [],
    'uncertainty_threshold': 0.0,
    'uncertainty_fallback_backend': 'jev',
    'default_hf_repo': 'EagerBeager/laya-edw-s1',
    'laya_url': 'http://127.0.0.1:8911',
    'laya_model': 'EagerBeager/laya-edw-s1',
    'laya_timeout': 15.0,
    'laya_onnx_path': '',
    'laya_onnx_ckpt': '',
    'jev_enabled': False,
    'jev_api_key_env': 'TYPESAFE_API_KEY',
    'jev_model': '',
    'jev_timeout': 25.0,
    'min_confidence': 0.52,
    'max_questions': 256,
    'max_choice_options': 6,
    'tag_roots': [],
    'default_compile_mode': 'flat',
    'cascade_branch_threshold': 0.42,
    'cascade_beam_width': 4,
    'cascade_max_depth': 5,
    'hybrid_max_candidates': 28,
    'recall_provider': None,
    'root_policies': {},
    'scrubber': 'edw.ai.scrubbers.DefaultContactScrubber',
    'gate_profile': 'taxonomy_core',
    'state_builder': None,
    'routing_resolver': None,
    'folder_compiler_hook': None,
    'extra_trace_exporter': None,
    'expected_trace_kinds': [],
    'worker_token': '',
    'worker_token_file': '',
    'root_skip_resolver': None,
    'job_retention_hours': 24,
    'pull_worker_delete_transient_jobs': True,
    'pull_worker_wait_timeout': 4.5,
    'pull_worker_heartbeat_ttl': 20.0,
    'auto_distill_enabled': False,
    'auto_distill_gold_threshold': 40,
    'auto_distill_cooldown_hours': 12,
    'auto_promote_on_gate': True,
    'policy_overrides_provider': None,
    'can_manage_models': None,
    'can_use_ai': None,
    'default_replay_tracks': [],
}


def get_ai_settings():
    """Neuro-Symbolic System-One AI (`edw.ai`) settings (re-read per call for override_settings)."""
    merged = dict(AI_DEFAULTS)
    merged.update(getattr(settings, 'EDW_AI', {}) or {})
    return merged


def get_ai_setting(key, default=None):
    return get_ai_settings().get(key, default)


KNOWLEDGE_DEFAULTS = {
    'enabled': False,
    'chunk_model': None,
    'mode': 'auto',
    'public_ui': True,
    'auto_index_on_save': True,
    'async_pull_embed': False,
    'embedding_chain': ['http', 'local_onnx', 'pull_worker', 'noop'],
    'embedding_backend': '',
    'embedding_preset': 'pro',
    'embedding_url': 'http://127.0.0.1:8915',
    'embedding_model_dir': '',
    'embedding_model_name': 'qwen3-embedding-0.6b-int8',
    'embedding_dim': 1024,
    'embedding_timeout': 1.8,
    'pull_embed_wait_timeout': 3.5,
    'query_cache_seconds': 300,
    'max_chunk_chars': 1100,
    'chunk_overlap_chars': 120,
    'max_chunks_per_entity': 2,
    'per_page': 10,
    'rrf_k': 60.0,
    'lexical_weight': 1.0,
    'vector_weight': 1.15,
    'min_vector_similarity': 0.38,
    'vector_only_min_similarity': 0.56,
    'vector_only_max_drop': 0.08,
    'relative_score_cutoff': 0.55,
    'use_rust_accel': True,
    'scrubber': None,
    'chunk_builder': None,
    'extra_sources_builder': None,
    'chunk_writer': None,
    'vector_writer': None,
    'visibility_filter': None,
    'reranker': None,
    'can_search': None,
    'can_manage_index': None,
    'indexed_entity_models': None,
    'kind_labels': None,
    'section_meta': None,
}


def get_knowledge_settings():
    """Ontology-grounded Hybrid RAG (`edw.knowledge`) settings (re-read per call for override_settings)."""
    merged = dict(KNOWLEDGE_DEFAULTS)
    merged.update(getattr(settings, 'EDW_KNOWLEDGE', {}) or {})
    return merged


def get_knowledge_setting(key, default=None):
    return get_knowledge_settings().get(key, default)


CLASSIFY = {
    # баланс между точностью и полнотой
    # принимает значения в диапазоне 0<β<1 если вы хотите отдать приоритет точности,
    # а при β>1 приоритет отдается полноте.
    'precision_recall_balance': 0.2,
    # баланс между 'выбросом' и 'разбросом'
    'emission_dispersion_balance': 1.0,
    # относительная погрешность
    'relative_error': 10 / 100,
    # разница между доминантом и остальной группой
    'dominant_difference': 0.333
}
CLASSIFY.update(getattr(settings, 'EDW_CLASSIFY', {}))


EXCLUDE_EMAIL_NOTIFICATION = []

SENDER_EXTRA_FORMAT = getattr(settings, 'EDW_SENDER_EXTRA_FORMAT', True)
NAME_MAX_LENGTH = getattr(settings, 'EDW_NAME_MAX_LENGTH', 30)
UNAUTHORIZED_REDIRECT = getattr(settings, 'EDW_UNAUTHORIZED_REDIRECT', True)
UNAUTHORIZED_LOGIN_URL = getattr(
    settings,
    'EDW_UNAUTHORIZED_LOGIN_URL',
    getattr(settings, 'LOGIN_URL', '/accounts/login/'),
)
