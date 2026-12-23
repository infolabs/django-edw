"""Configuration and pluggable hook resolution for `edw.ai` (`settings.EDW_AI`)."""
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


def ai_settings() -> dict[str, Any]:
    """Return merged `EDW_AI` configuration dictionary (re-read dynamically for `override_settings`)."""
    from django.conf import settings as dj_settings

    merged = dict(edw_settings.AI_DEFAULTS)
    explicit_overlays: list[dict[str, Any]] = []
    for prov in _DOMAIN_SETTINGS_PROVIDERS:
        p_defaults, p_explicit = prov()
        if p_defaults:
            merged.update(p_defaults)
        if p_explicit:
            explicit_overlays.append(p_explicit)

    user_edw_ai = getattr(dj_settings, "EDW_AI", None)
    if isinstance(user_edw_ai, dict):
        merged.update(user_edw_ai)

    for ov in explicit_overlays:
        merged.update(ov)
    return merged


def ai(key: str, default: Any = None) -> Any:
    """Return a single `EDW_AI` setting value."""
    cfg = ai_settings()
    if key in cfg:
        val = cfg[key]
        return default if val is None and default is not None else val
    return default


def is_enabled() -> bool:
    return bool(ai("enabled", False))


def resolve_callable(ref: Callable[..., Any] | str | None) -> Callable[..., Any] | None:
    """Import a dotted callable string or return a callable directly."""
    if ref is None or ref == "":
        return None
    if callable(ref):
        return ref
    if isinstance(ref, str):
        return import_string(ref)
    raise ImproperlyConfigured(f"Expected callable or dotted path in EDW_AI, got {type(ref).__name__}")


def get_ai_model(kind: str):
    """Resolve optional materialized AI model (`'job'`, `'trace'`, or `'artifact'`)."""
    setting_key = f"{kind}_model"
    explicit = ai(setting_key)
    if explicit:
        try:
            return apps.get_model(str(explicit))
        except (LookupError, ValueError):
            return None

    from . import models as ai_models

    deferred_map = {
        "job": ai_models.AIJobModel,
        "trace": ai_models.AIDecisionTraceModel,
        "artifact": ai_models.AIModelArtifactModel,
    }
    proxy = deferred_map.get(kind)
    if proxy is None:
        return None
    try:
        return getattr(proxy, "materialized", proxy)
    except (ImproperlyConfigured, AttributeError, RuntimeError):
        return None


def can_user_use_ai(user: Any) -> bool:
    """Check whether `user` is permitted to trigger S1 analysis / autotagging."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    hook = resolve_callable(ai("can_use_ai"))
    if hook is not None:
        return bool(hook(user))
    return bool(getattr(user, "is_staff", False) or getattr(user, "is_superuser", False))


def can_user_manage_models(user: Any) -> bool:
    """Check whether `user` is permitted to activate/rollback/train S1 ONNX artifacts."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    hook = resolve_callable(ai("can_manage_models"))
    if hook is not None:
        return bool(hook(user))
    return False


def resolve_worker_token() -> str:
    """Resolve `EDW_AI['worker_token']` (string/callable) or `EDW_AI['worker_token_file']`."""
    raw = ai("worker_token")
    if callable(raw):
        return str(raw() or "").strip()
    expected = str(raw or "").strip()
    if expected:
        return expected
    tok_file = str(ai("worker_token_file") or "").strip()
    if tok_file:
        try:
            with open(tok_file, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return ""
