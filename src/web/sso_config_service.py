"""Service helpers for managing persisted SSO configuration.

This module centralizes access to the SsoConfig table and provides
an "effective" settings dictionary that other parts of the app can use
without worrying about storage details or environment defaults.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect

from config.settings import settings
from models import SsoConfig, db


@dataclass
class EffectiveSsoSettings:
    """Normalized SSO settings consumed by the Flask app.

    All fields are plain Python types so they can be safely serialized
    to JSON if needed.
    """

    sso_enabled: bool
    enabled_providers: List[str]
    allow_local_login: bool
    allow_sso_signup: bool
    allowed_email_domains: List[str]

    google_client_id: str | None
    google_client_secret: str | None
    google_discovery_url: str | None

    microsoft_tenant_id: str | None
    microsoft_client_id: str | None
    microsoft_client_secret: str | None
    microsoft_discovery_url: str | None

    login_sso_caption: str | None


# Simple in-process cache; this is safe for a single-process dev server
# and can be revisited if/when the app is scaled out.
_cached_config: Optional[SsoConfig] = None


def _seed_from_env() -> SsoConfig:
    """Create an initial SsoConfig row using environment-backed defaults.

    This is called once when no config exists yet, so existing deployments
    pick up their current SSO configuration automatically.
    """

    config = SsoConfig()

    # Global toggles
    config.sso_enabled = bool(settings.SSO_ENABLED)
    config.allow_local_login = True
    config.allow_sso_signup = True

    # Enabled providers come from SSO_PROVIDERS env list
    providers = [p.strip().lower() for p in (settings.SSO_PROVIDERS or []) if p.strip()]
    config.set_enabled_providers(providers)

    # Google defaults
    config.google_client_id = settings.SSO_GOOGLE_CLIENT_ID or None
    config.google_client_secret = settings.SSO_GOOGLE_CLIENT_SECRET or None
    config.google_discovery_url = settings.SSO_GOOGLE_DISCOVERY_URL or None

    # Microsoft defaults
    config.microsoft_tenant_id = settings.SSO_MICROSOFT_TENANT_ID or None
    config.microsoft_client_id = settings.SSO_MICROSOFT_CLIENT_ID or None
    config.microsoft_client_secret = settings.SSO_MICROSOFT_CLIENT_SECRET or None
    config.microsoft_discovery_url = settings.SSO_MICROSOFT_DISCOVERY_URL or None

    db.session.add(config)
    db.session.commit()
    return config


def get_sso_config() -> SsoConfig:
    """Return the singleton SsoConfig row, creating it if necessary."""
    global _cached_config

    if _cached_config is not None:
        try:
            state = inspect(_cached_config)
            if not state.detached and _cached_config.id is not None:
                return _cached_config
        except Exception:
            pass
        _cached_config = None

    config = SsoConfig.query.first()
    if config is None:
        config = _seed_from_env()

    _cached_config = config
    return config


def _parse_allowed_email_domains(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    parts = [p.strip().lower() for p in raw.split(",")]
    return [p for p in parts if p]


def get_effective_sso_settings() -> EffectiveSsoSettings:
    """Return normalized SSO settings for use by app logic.

    This always returns a complete settings object; when SSO is disabled,
    the providers list will be empty and all credentials may be None.
    """

    cfg = get_sso_config()

    enabled_providers = cfg.get_enabled_providers() if cfg.sso_enabled else []
    allowed_domains = _parse_allowed_email_domains(cfg.allowed_email_domains)

    return EffectiveSsoSettings(
        sso_enabled=bool(cfg.sso_enabled),
        enabled_providers=enabled_providers,
        allow_local_login=bool(cfg.allow_local_login),
        allow_sso_signup=bool(cfg.allow_sso_signup),
        allowed_email_domains=allowed_domains,
        google_client_id=cfg.google_client_id or None,
        google_client_secret=cfg.google_client_secret or None,
        google_discovery_url=cfg.google_discovery_url or None,
        microsoft_tenant_id=cfg.microsoft_tenant_id or None,
        microsoft_client_id=cfg.microsoft_client_id or None,
        microsoft_client_secret=cfg.microsoft_client_secret or None,
        microsoft_discovery_url=cfg.microsoft_discovery_url or None,
        login_sso_caption=cfg.login_sso_caption or None,
    )


def update_sso_config_from_payload(payload: Dict[str, Any], *, updated_by_user_id: Optional[int]) -> SsoConfig:
    """Update SsoConfig from an admin JSON payload.

    This function performs simple type normalization; callers should
    perform higher-level validation (e.g., required fields per provider)
    before invoking it.
    """

    global _cached_config

    cfg = get_sso_config()

    def _get(name: str, default: Any = None) -> Any:
        return payload.get(name, default)

    if 'sso_enabled' in payload:
        cfg.sso_enabled = bool(_get('sso_enabled'))
    if 'allow_local_login' in payload:
        cfg.allow_local_login = bool(_get('allow_local_login'))
    if 'allow_sso_signup' in payload:
        cfg.allow_sso_signup = bool(_get('allow_sso_signup'))

    if 'enabled_providers' in payload:
        providers = _get('enabled_providers') or []
        if isinstance(providers, str):
            providers = [p.strip() for p in providers.split(',') if p.strip()]
        cfg.set_enabled_providers(providers)

    if 'allowed_email_domains' in payload:
        raw_domains = _get('allowed_email_domains') or ''
        cfg.allowed_email_domains = raw_domains or None

    # Google fields
    if 'google_client_id' in payload:
        value = (_get('google_client_id') or '').strip() or None
        cfg.google_client_id = value
    if 'google_client_secret' in payload:
        value = (_get('google_client_secret') or '').strip() or None
        cfg.google_client_secret = value
    if 'google_discovery_url' in payload:
        value = (_get('google_discovery_url') or '').strip() or None
        cfg.google_discovery_url = value

    # Microsoft fields
    if 'microsoft_tenant_id' in payload:
        value = (_get('microsoft_tenant_id') or '').strip() or None
        cfg.microsoft_tenant_id = value
    if 'microsoft_client_id' in payload:
        value = (_get('microsoft_client_id') or '').strip() or None
        cfg.microsoft_client_id = value
    if 'microsoft_client_secret' in payload:
        value = (_get('microsoft_client_secret') or '').strip() or None
        cfg.microsoft_client_secret = value
    if 'microsoft_discovery_url' in payload:
        value = (_get('microsoft_discovery_url') or '').strip() or None
        cfg.microsoft_discovery_url = value

    if 'login_sso_caption' in payload:
        caption = (_get('login_sso_caption') or '').strip() or None
        cfg.login_sso_caption = caption

    if updated_by_user_id is not None:
        cfg.updated_by_user_id = updated_by_user_id

    db.session.add(cfg)
    db.session.commit()

    # Invalidate cache so subsequent reads see the latest values
    _cached_config = cfg
    return cfg
