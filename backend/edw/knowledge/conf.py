"""Configuration and pluggable domain-hook resolution for `edw.knowledge` (`settings.EDW_KNOWLEDGE`)."""
from __future__ import annotations

from typing import Any, Callable

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from edw import settings as edw_settings

_DOMAIN_SETTINGS_PROVIDERS: list[Callable[[], tuple[dict[str, Any], dict[str, Any]]]] = []


def register_domain_settings_provider(
    provider_fn: Callable[[], tuple[dict[str, Any], dict[str, Any]]],
) -> None:
    """Register a domain package settings bridge returning `(defaults_dict, explicit_overrides_dict)`."""
    if provider_fn not in _DOMAIN_SETTINGS_PROVIDERS:
        _DOMAIN_SETTINGS_PROVIDERS.append(provider_fn)


def knowledge_settings() -> dict[str, Any]:
    """Return merged `EDW_KNOWLEDGE` configuration dictionary (re-read dynamically for `override_settings`)."""
    from django.conf import settings as dj_settings

    merged = dict(edw_settings.KNOWLEDGE_DEFAULTS)
    explicit_overlays: list[dict[str, Any]] = []
    for prov in _DOMAIN_SETTINGS_PROVIDERS:
        p_defaults, p_explicit = prov()
        if p_defaults:
            merged.update(p_defaults)
        if p_explicit:
            explicit_overlays.append(p_explicit)

    user_cfg = getattr(dj_settings, "EDW_KNOWLEDGE", None)
    if isinstance(user_cfg, dict):
        merged.update(user_cfg)

    for ov in explicit_overlays:
        merged.update(ov)

    mode = str(merged.get("mode") or "auto").strip().lower()
    pkg_enabled = bool(merged.get("enabled", False))
    chunk_model_ok = get_chunk_model(cfg=merged) is not None
    eff_enabled = pkg_enabled and mode != "off" and chunk_model_ok
    public_ui = bool(merged.get("public_ui", True))
    merged["package_enabled"] = pkg_enabled
    merged["enabled"] = eff_enabled
    merged["mode"] = mode if eff_enabled else "off"
    merged["public_ui_enabled"] = eff_enabled and public_ui
    return merged


def knowledge(key: str, default: Any = None) -> Any:
    """Return a single `EDW_KNOWLEDGE` setting value."""
    cfg = knowledge_settings()
    if key in cfg:
        val = cfg[key]
        return default if val is None and default is not None else val
    return default


def is_enabled() -> bool:
    return bool(knowledge("enabled", False))


def resolve_callable(ref: Callable[..., Any] | str | None) -> Callable[..., Any] | None:
    """Import a dotted callable string or return a callable directly."""
    if ref is None or ref == "":
        return None
    if callable(ref):
        return ref
    if isinstance(ref, str):
        return import_string(ref)
    raise ImproperlyConfigured(f"Expected callable or dotted path in EDW_KNOWLEDGE, got {type(ref).__name__}")


def get_chunk_model(*, cfg: dict[str, Any] | None = None):
    """Resolve optional materialized `KnowledgeChunk` model (`EDW_KNOWLEDGE['chunk_model']` or deferred)."""
    raw_cfg = cfg if cfg is not None else dict(edw_settings.get_knowledge_settings())
    explicit = raw_cfg.get("chunk_model")
    if explicit:
        try:
            return apps.get_model(str(explicit))
        except (LookupError, ValueError):
            return None

    from . import models as kb_models

    for proxy in (kb_models.KnowledgeChunkModel, kb_models.KnowledgeChunkCoreModel):
        try:
            mat = getattr(proxy, "materialized", None)
            if mat is not None:
                return mat
        except (ImproperlyConfigured, AttributeError, RuntimeError):
            continue
    return None


def can_user_search(request_or_user: Any) -> bool:
    """Check whether `request` or `user` is permitted to query `/edw/api/knowledge/search/`."""
    hook = resolve_callable(knowledge("can_search"))
    if hook is not None:
        return bool(hook(request_or_user))
    if bool(knowledge("public_ui", True)):
        return True
    user = getattr(request_or_user, "user", request_or_user)
    return bool(user is not None and getattr(user, "is_authenticated", False))


def can_user_manage_index(user: Any) -> bool:
    """Check whether `user` is permitted to trigger index rebuilds."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    hook = resolve_callable(knowledge("can_manage_index"))
    if hook is not None:
        return bool(hook(user))
    return bool(getattr(user, "is_staff", False) or getattr(user, "is_superuser", False))
