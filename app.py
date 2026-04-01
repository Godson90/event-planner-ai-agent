"""
Flask web application for Event Planner Crew.
Provides a simple web interface to interact with the event planning AI agents.
"""
import os
import json
import uuid
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List
from functools import wraps
import time
import re
import secrets
import hmac
import hashlib
from urllib.parse import urlparse

from flask import Flask, render_template, request, jsonify, send_from_directory, session, redirect, url_for, Response, stream_with_context, abort, has_request_context
from flask_migrate import Migrate
from werkzeug.exceptions import BadRequest
from dotenv import load_dotenv
from email_validator import validate_email, EmailNotValidError
from authlib.integrations.flask_client import OAuth

# Load environment variables from .env file BEFORE importing settings
load_dotenv()

from config.settings import settings
from src.web.sso_config_service import (
    get_effective_sso_settings,
    get_sso_config,
    update_sso_config_from_payload,
)
from src.web.tenancy import ensure_default_tenant_for_user, get_default_membership

# Verify OpenAI API key is set
if not os.getenv('OPENAI_API_KEY'):
    print("\n" + "="*60)
    print("ERROR: OPENAI_API_KEY not found!")
    print("="*60)
    print("\nPlease follow these steps:")
    print("1. Copy .env.example to .env")
    print("2. Add your OpenAI API key to the .env file")
    print("3. Restart the application")
    print("\nExample:")
    print("  OPENAI_API_KEY=sk-your-actual-key-here")
    print("\n" + "="*60 + "\n")
    raise RuntimeError("OPENAI_API_KEY environment variable is required")

# Import database models
from models import (
    db,
    User,
    Event,
    UserIdentity,
    BlogPost,
    Tenant,
    Crew,
    CrewAgent,
    Workflow,
    WorkflowVersion,
    Run,
    RunStep,
    utcnow,
)

# Import from src modules
from src.crews.event_planner.crew import (
    initialize_crew,
    run_event_crew,
    validate_event_details,
    load_venue_details
)
from src.crews.event_planner.follow_up import (
    ConversationTurn,
    VariantAnswer,
    generate_multi_variant_follow_up_answers,
)
from src.tools.perplexity_mcp import PerplexityMCPVenueSearchTool
from src.tools.realtime_intelligence import collect_realtime_intelligence
from src.core.event_plan_v2 import (
    build_event_plan_v2,
    compute_grounding_score,
    evaluate_quality_gates,
    event_plan_to_dict,
    normalize_constraints,
    normalize_planning_preferences,
    quality_eval_to_dict,
    render_event_plan_markdown,
)
from src.utils.document_generator import generate_documents
from src.utils.logger import LOGGER, security_log
from src.utils.email_sender import send_email
from src.web.runtime_backends import (
    BackgroundQueue,
    DistributedRateLimiter,
    TaskStateStore,
    create_redis_client,
)

SECRET_KEY = os.getenv('SECRET_KEY')
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY environment variable is required")

FLASK_ENV = os.getenv('FLASK_ENV', 'development')
ENABLE_ADMIN_MASTER_PASSWORD = os.getenv('ENABLE_ADMIN_MASTER_PASSWORD', 'false').lower() in (
    '1', 'true', 'yes', 'on'
)

app = Flask(__name__, static_folder='static', static_url_path='/static')
app.secret_key = SECRET_KEY

# Database configuration
DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///crewai_events.db')
app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
}

# Initialize database and migrations
db.init_app(app)
migrate = Migrate(app, db)

# Initialize OAuth client for SSO (providers registered below)
oauth = OAuth(app)
ACTIVE_SSO_PROVIDERS: set[str] = set()

# Allow secure cookie behavior to be controlled via environment for dev vs prod.
# In production you should set SESSION_COOKIE_SECURE=true and
# SESSION_COOKIE_SAMESITE=Strict so that cookies are only sent over HTTPS
# and not attached to most cross-site requests.
default_cookie_secure = 'true' if FLASK_ENV == 'production' else 'false'
session_cookie_secure = os.getenv('SESSION_COOKIE_SECURE', default_cookie_secure).lower() == 'true'
# Use Lax by default so OAuth redirects (Google, etc.) preserve the session/state.
# In production you can override via SESSION_COOKIE_SAMESITE env var if needed.
session_cookie_samesite = os.getenv('SESSION_COOKIE_SAMESITE', 'Lax')

app.config.update(
    SESSION_COOKIE_SECURE=session_cookie_secure,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE=session_cookie_samesite,
    # Limit maximum request body size to reduce DoS risk (approx. 2 MB)
    MAX_CONTENT_LENGTH=int(os.getenv('MAX_CONTENT_LENGTH', 2 * 1024 * 1024)),
)

# Short, explicit session lifetime (30 minutes by default).
app.permanent_session_lifetime = timedelta(
    seconds=int(os.getenv('SESSION_LIFETIME_SECONDS', 30 * 60))
)


def _register_sso_providers() -> None:
    """Register configured SSO providers with the Authlib OAuth client.

    Uses the persisted SsoConfig settings (via get_effective_sso_settings)
    rather than reading directly from environment variables.
    """
    ACTIVE_SSO_PROVIDERS.clear()

    effective = get_effective_sso_settings()
    if not effective.sso_enabled:
        return

    # Google OIDC provider
    if (
        'google' in effective.enabled_providers
        and effective.google_client_id
        and effective.google_client_secret
        and effective.google_discovery_url
    ):
        oauth.register(
            name='google',
            client_id=effective.google_client_id,
            client_secret=effective.google_client_secret,
            server_metadata_url=effective.google_discovery_url,
            client_kwargs={'scope': 'openid email profile'},
        )
        ACTIVE_SSO_PROVIDERS.add('google')

    # Microsoft Entra ID (Azure AD) OIDC provider
    if (
        'microsoft' in effective.enabled_providers
        and effective.microsoft_client_id
        and effective.microsoft_client_secret
        and effective.microsoft_discovery_url
    ):
        oauth.register(
            name='microsoft',
            client_id=effective.microsoft_client_id,
            client_secret=effective.microsoft_client_secret,
            server_metadata_url=effective.microsoft_discovery_url,
            client_kwargs={'scope': 'openid email profile'},
        )
        ACTIVE_SSO_PROVIDERS.add('microsoft')


logger = LOGGER

if ENABLE_ADMIN_MASTER_PASSWORD:
    logger.warning(
        "ENABLE_ADMIN_MASTER_PASSWORD is ignored for security hardening. "
        "Use seeded admin users with normal password auth instead."
    )

# Simple background worker configuration for generic /api/v1 runs.
RUN_WORKER_POLL_SECONDS = int(os.getenv('RUN_WORKER_POLL_SECONDS', '5'))
_run_worker_started = False

# Distributed runtime backends
REDIS_URL = os.getenv('REDIS_URL')
RATE_LIMIT_STORAGE_URL = os.getenv('RATE_LIMIT_STORAGE_URL') or REDIS_URL
RQ_QUEUE_NAME = os.getenv('RQ_QUEUE_NAME', 'default')
STRICT_CSRF_ENFORCEMENT = os.getenv('STRICT_CSRF_ENFORCEMENT', 'true').lower() in (
    '1', 'true', 'yes', 'on'
)
REDIS_TASK_BACKEND_ENABLED = os.getenv('REDIS_TASK_BACKEND_ENABLED', 'true').lower() in (
    '1', 'true', 'yes', 'on'
)
STRUCTURED_SECURITY_LOGGING_ENABLED = os.getenv('STRUCTURED_SECURITY_LOGGING_ENABLED', 'true').lower() in (
    '1', 'true', 'yes', 'on'
)

redis_client = create_redis_client(REDIS_URL) if REDIS_TASK_BACKEND_ENABLED else None
rate_limit_client = create_redis_client(RATE_LIMIT_STORAGE_URL)
rate_limiter = DistributedRateLimiter(rate_limit_client)
task_store = TaskStateStore(redis_client)
background_queue = BackgroundQueue(redis_client=redis_client, queue_name=RQ_QUEUE_NAME)

# History storage directory
HISTORY_DIR = 'event_history'
os.makedirs(HISTORY_DIR, exist_ok=True)

# Simple validation for task IDs (UUID v4 format)
TASK_ID_RE = re.compile(r'^[a-f0-9-]{36}$')

LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 60

FORGOT_PASSWORD_MAX_ATTEMPTS = 5
FORGOT_PASSWORD_WINDOW_SECONDS = 300
PLAN_EVENT_MAX_ATTEMPTS = int(os.getenv('PLAN_EVENT_MAX_ATTEMPTS', '10'))
PLAN_EVENT_WINDOW_SECONDS = int(os.getenv('PLAN_EVENT_WINDOW_SECONDS', str(60 * 15)))
FOLLOW_UP_MAX_ATTEMPTS = int(os.getenv('FOLLOW_UP_MAX_ATTEMPTS', '30'))
FOLLOW_UP_WINDOW_SECONDS = int(os.getenv('FOLLOW_UP_WINDOW_SECONDS', str(60 * 15)))
RUN_CREATE_MAX_ATTEMPTS = int(os.getenv('RUN_CREATE_MAX_ATTEMPTS', '30'))
RUN_CREATE_WINDOW_SECONDS = int(os.getenv('RUN_CREATE_WINDOW_SECONDS', str(60 * 15)))

# EventPlanV2 staged execution controls
PLANNING_STAGE_TIMEOUT_SECONDS = int(os.getenv('PLANNING_STAGE_TIMEOUT_SECONDS', '300'))
PLANNING_MAX_REVISIONS = int(os.getenv('PLANNING_MAX_REVISIONS', '2'))
SOURCING_CACHE_TTL_SECONDS = int(os.getenv('SOURCING_CACHE_TTL_SECONDS', str(60 * 30)))
PLANNING_QUALITY_LOW_WATERMARK = float(os.getenv('PLANNING_QUALITY_LOW_WATERMARK', '75'))

# Local fallback cache for market sourcing artifacts when Redis is unavailable.
_local_sourcing_cache: Dict[str, Dict[str, Any]] = {}


def validate_task_id(task_id: str) -> bool:
    """Validate that the task_id looks like a UUIDv4 string."""
    return bool(TASK_ID_RE.match(task_id))

# Authentication decorator

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'logged_in' not in session:
            return jsonify({
                'success': False,
                'error': 'Authentication required',
            }), 401
        return f(*args, **kwargs)
    return decorated_function


def get_current_user() -> Optional[User]:
    """Return the currently authenticated user, if any."""
    user_id = session.get('user_id')
    if not user_id:
        return None
    return User.query.get(user_id)


def _set_active_tenant_for_session(user: User) -> None:
    """Ensure the user has a default tenant and persist it in the session.

    This provides a minimal, backward-compatible tenant selection model for
    the first multi-tenant iteration:

    - On first signup/login, a personal workspace Tenant is created for the
      user (with an "org_admin" role) when no membership exists yet.
    - On subsequent logins, the user's default TenantMembership determines
      the active tenant and role.

    The active tenant information is stored on the Flask session so that
    downstream handlers can use it for authorization and data scoping.
    """

    if not user or not user.id:
        return

    membership = get_default_membership(user)
    if membership is None or membership.tenant is None or not membership.tenant.is_active:
        # Bootstrap a default tenant/workspace for this user.
        tenant = ensure_default_tenant_for_user(user, make_admin=bool(user.is_admin))
        tenant_id = tenant.id
        role = "org_admin" if user.is_admin else "viewer"
    else:
        tenant = membership.tenant
        tenant_id = tenant.id
        role = membership.role or "viewer"
        try:
            membership.last_accessed_at = utcnow()
            db.session.add(membership)
            db.session.commit()
        except Exception:
            db.session.rollback()

    session['tenant_id'] = tenant_id
    session['tenant_role'] = role


def _get_active_tenant_id(user: Optional[User]) -> Optional[int]:
    """Return the active tenant_id for the current session/user.

    If the session does not yet have tenant context, this will attempt to
    bootstrap it using the user's default TenantMembership. Returns None if
    a tenant cannot be determined.
    """
    if not user or not user.id:
        return None

    tenant_id = session.get('tenant_id')
    if tenant_id is not None:
        return tenant_id

    try:
        _set_active_tenant_for_session(user)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Failed to initialize tenant context for user %s: %s",
            getattr(user, "username", user.id),
            exc,
            exc_info=True,
        )
        return None

    return session.get('tenant_id')


def admin_required(f):
    """Decorator for endpoints that require an admin user.

    This wraps login_required and then checks the User.is_admin flag.
    """

    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'logged_in' not in session:
            return jsonify({
                'success': False,
                'error': 'Authentication required',
            }), 401
        user = get_current_user()
        if not user or not user.is_admin:
            return jsonify({
                'success': False,
                'error': 'Admin privileges required',
            }), 403
        return f(*args, **kwargs)

    return wrapper

def _success_response(message: str, data: Optional[Dict[str, Any]] = None, status_code: int = 200):
    """Helper for standardized success responses from JSON APIs."""
    payload: Dict[str, Any] = {
        'success': True,
        'message': message,
    }
    if data is not None:
        payload['data'] = data
    return jsonify(payload), status_code


def _error_response(
    error: str,
    *,
    field_errors: Optional[Dict[str, str]] = None,
    status_code: int = 400,
):
    """Helper for standardized error responses from JSON APIs."""
    payload: Dict[str, Any] = {
        'success': False,
        'error': error,
    }
    if field_errors:
        payload['field_errors'] = field_errors
    return jsonify(payload), status_code


def _log_security_event(event: str, **fields: Any) -> None:
    """Emit structured security events when enabled."""
    if not STRUCTURED_SECURITY_LOGGING_ENABLED:
        return
    security_log(logger, event, **fields)


def _rate_limit_response(message: str, *, code: str, retry_after_seconds: int):
    return jsonify(
        {
            'success': False,
            'error': message,
            'code': code,
            'retry_after_seconds': retry_after_seconds,
        }
    ), 429


def _get_csrf_token() -> str:
    """Return a per-session CSRF token, creating one if necessary."""
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


def _is_safe_origin() -> bool:
    """Validate that the request Origin/Referer matches this server.

    This provides a lightweight CSRF defence for session-authenticated
    JSON endpoints without requiring explicit CSRF tokens.
    """
    # Only enforce for requests that carry a session cookie
    cookie_name = app.config.get('SESSION_COOKIE_NAME', 'session')
    if not request.cookies.get(cookie_name):
        return True

    origin = request.headers.get("Origin") or ""
    referrer = request.headers.get("Referer") or ""

    # If both headers are missing, be conservative and reject
    header_value = origin or referrer
    if not header_value:
        return False

    try:
        parsed = urlparse(header_value)
    except Exception:
        return False

    # Compare scheme and netloc to the server's expected host
    server_host = os.getenv("APP_EXTERNAL_HOST") or request.host
    server_scheme = os.getenv("APP_EXTERNAL_SCHEME", "https" if session_cookie_secure else "http")

    if not parsed.scheme or not parsed.netloc:
        return False

    def normalize_hostname(hostname: str | None) -> str:
        value = (hostname or '').strip().lower()
        if value in {'localhost', 'localhost.localdomain', '127.0.0.1'}:
            return '127.0.0.1'
        return value

    def normalized_host_port(url_scheme: str, netloc: str) -> tuple[str, int]:
        probe = urlparse(f'{url_scheme}://{netloc}')
        hostname = normalize_hostname(probe.hostname)
        default_port = 443 if url_scheme == 'https' else 80
        port = probe.port or default_port
        return hostname, port

    parsed_host, parsed_port = normalized_host_port(parsed.scheme, parsed.netloc)
    server_host_norm, server_port_norm = normalized_host_port(server_scheme, server_host)

    return (
        parsed.scheme == server_scheme
        and parsed_host == server_host_norm
        and parsed_port == server_port_norm
    )


def csrf_protect(f):
    """Decorator to block cross-site POST/DELETE requests.

    Uses Origin/Referer checks and, when provided, validates an explicit
    X-CSRF-Token header against a per-session token. If the header is not
    present, only the origin check is enforced to remain backward compatible.
    """
    @wraps(f)
    def wrapper(*args, **kwargs):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if not _is_safe_origin():
                _log_security_event(
                    'csrf_blocked_origin',
                    path=request.path,
                    method=request.method,
                    ip=request.remote_addr or 'unknown',
                    user_id=session.get('user_id'),
                )
                return jsonify({
                    "success": False,
                    "error": "Cross-site request blocked by CSRF protection",
                    "code": "csrf_origin_mismatch",
                }), 403

            header_token = request.headers.get("X-CSRF-Token")
            cookie_name = app.config.get('SESSION_COOKIE_NAME', 'session')
            has_session_cookie = bool(request.cookies.get(cookie_name))
            session_token = session.get("csrf_token")

            require_token = STRICT_CSRF_ENFORCEMENT and has_session_cookie
            if require_token and not header_token:
                _log_security_event(
                    'csrf_missing_token',
                    path=request.path,
                    method=request.method,
                    ip=request.remote_addr or 'unknown',
                    user_id=session.get('user_id'),
                )
                return jsonify({
                    "success": False,
                    "error": "Invalid CSRF token",
                    "code": "csrf_invalid",
                }), 403

            if header_token and (not session_token or not hmac.compare_digest(header_token, session_token)):
                _log_security_event(
                    'csrf_invalid_token',
                    path=request.path,
                    method=request.method,
                    ip=request.remote_addr or 'unknown',
                    user_id=session.get('user_id'),
                )
                return jsonify({
                    "success": False,
                    "error": "Invalid CSRF token",
                    "code": "csrf_invalid",
                }), 403
        return f(*args, **kwargs)
    return wrapper



def _build_external_url(endpoint: str, **values: Any) -> str:
    """Build an absolute URL honoring APP_EXTERNAL_HOST/SCHEME when set.

    This is used for SSO redirect/callback URLs so they work correctly
    behind proxies or when the external host differs from Flask's bind.
    """
    external_host = os.getenv('APP_EXTERNAL_HOST')
    external_scheme = os.getenv(
        'APP_EXTERNAL_SCHEME',
        'https' if session_cookie_secure else 'http',
    )

    if external_host:
        # Build relative path then join with the externally visible host.
        relative = url_for(endpoint, **values)
        return f"{external_scheme}://{external_host}{relative}"

    # Fallback to Flask's standard external URL generation
    return url_for(endpoint, _external=True, **values)


def _generate_unique_username(base: str) -> str:
    """Generate a unique username based on a base string.

    Normalizes the base (lowercase, alphanumeric/underscore) and appends a
    numeric suffix if needed to avoid collisions.
    """
    candidate = base or "user"
    candidate = re.sub(r'[^a-zA-Z0-9_]+', '_', candidate).strip('_').lower() or "user"
    suffix = 0
    while True:
        username = candidate if suffix == 0 else f"{candidate}{suffix}"
        if not User.query.filter_by(username=username).first():
            return username
        suffix += 1


def _link_sso_identity(
    provider: str,
    subject: str,
    email: str | None,
    email_verified: bool,
    claims: Dict[str, Any],
    *,
    allow_sso_signup: bool = True,
) -> User:
    """Find or create a User and UserIdentity for an SSO login.

    The algorithm is:
    - If a UserIdentity exists for (provider, subject), reuse its user.
    - Else if an existing user has the same email, link the identity there.
    - Else create a new SSO-only user and associated identity when
      ``allow_sso_signup`` is True; otherwise, fail.
    """
    now = utcnow()

    identity = UserIdentity.query.filter_by(provider=provider, subject=subject).first()
    if identity:
        user = identity.user
        identity.last_login = now
        if email and identity.email != email:
            identity.email = email
        if (
            email
            and email_verified
            and not user.primary_email_verified
            and (user.email or '').lower() == email.lower()
        ):
            user.primary_email_verified = True
        user.last_login = now
        db.session.commit()
        return user

    user: User | None = None
    normalized_email = email.lower() if email else None
    if normalized_email:
        user = User.query.filter_by(email=normalized_email).first()

    if user is None:
        if not allow_sso_signup:
            # Admin policy prohibits auto-provisioning new accounts from SSO.
            raise RuntimeError("SSO signup is disabled by configuration")

        # Derive a base username from preferred_username, email local-part, or provider.
        preferred = (claims.get('preferred_username') or '').strip()
        if not preferred and normalized_email:
            preferred = normalized_email.split('@', 1)[0]
        if not preferred:
            preferred = f"{provider}_user"
        username = _generate_unique_username(preferred)
        user = User(
            username=username,
            email=normalized_email or f"{provider}_{subject}@example.invalid",
        )
        # Assign a random, unusable password so the NOT NULL constraint on
        # users.password_hash is satisfied while keeping this account SSO-only.
        user.set_password(secrets.token_urlsafe(32))
        user.sso_only = True
        if normalized_email and email_verified:
            user.primary_email_verified = True
        db.session.add(user)
        db.session.flush()  # ensure user.id is available

    identity = UserIdentity(
        user_id=user.id,
        provider=provider,
        subject=subject,
        email=normalized_email,
        created_at=now,
        last_login=now,
    )
    db.session.add(identity)

    if (
        normalized_email
        and email_verified
        and not user.primary_email_verified
        and (user.email or '').lower() == normalized_email
    ):
        user.primary_email_verified = True

    user.last_login = now
    db.session.commit()
    return user


def save_to_history(
    task_id: str,
    event_details: Dict[str, Any],
    result: str,
    venue_data: Optional[Dict],
    user_id: int,
    tenant_id: Optional[int] = None,
    *,
    plan_json: Optional[Dict[str, Any]] = None,
    quality_gates: Optional[Dict[str, Any]] = None,
    quality_score: Optional[float] = None,
    revision_count: int = 0,
    last_stage: Optional[str] = None,
) -> None:
    """Save event to database, scoped to the active tenant.
    
    Args:
        task_id: Unique task identifier
        event_details: Event information dictionary
        result: Event planning result in markdown format
        venue_data: Venue data dictionary
        user_id: ID of the user who created the event
    """
    try:
        if not user_id:
            logger.error(f"Cannot save event {task_id}: No user_id provided")
            return

        # Prefer explicit tenant_id when provided (e.g., from background
        # workers or threads where the Flask request context is not
        # available). Fall back to session when we are in a request
        # context, otherwise leave tenant_id as None.
        if tenant_id is None:
            if has_request_context():
                tenant_id = session.get('tenant_id')
            else:
                tenant_id = None

        if tenant_id is None:
            # For legacy sessions that somehow lack tenant context, we log
            # and continue without setting tenant_id to avoid data loss.
            logger.warning(
                f"Saving event {task_id} without tenant_id; this should be rare",
            )
        
        # Parse primary (single) date if present
        tentative_date = None
        if event_details.get('tentative_date'):
            try:
                tentative_date = datetime.strptime(event_details['tentative_date'], '%Y-%m-%d').date()
            except ValueError:
                logger.warning(f"Invalid tentative_date format for task {task_id}")
        
        # Parse optional unified date range fields
        event_date_mode = event_details.get('event_date_mode')
        start_date = None
        end_date = None
        if event_date_mode == 'range':
            start_raw = event_details.get('event_start_date')
            end_raw = event_details.get('event_end_date')
            if start_raw and end_raw:
                try:
                    start_date = datetime.strptime(start_raw, '%Y-%m-%d').date()
                    end_date = datetime.strptime(end_raw, '%Y-%m-%d').date()
                except ValueError:
                    logger.warning(f"Invalid event_start_date/event_end_date for task {task_id}")
        
        # Create event record
        event = Event(
            task_id=task_id,
            user_id=user_id,
            tenant_id=tenant_id,
            event_topic=event_details.get('event_topic', ''),
            event_description=event_details.get('event_description'),
            event_city=event_details.get('event_city'),
            tentative_date=tentative_date,
            expected_participants=event_details.get('expected_participants'),
            budget=event_details.get('budget'),
            venue_type=event_details.get('venue_type'),
            event_date_mode=event_date_mode,
            event_start_date=start_date,
            event_end_date=end_date,
            result=result,
            plan_json=plan_json,
            quality_gates=quality_gates,
            quality_score=quality_score,
            revision_count=revision_count,
            last_stage=last_stage,
        )
        
        # Set venue data as JSON
        event.set_venue_data(venue_data)
        
        db.session.add(event)
        db.session.commit()
        
        logger.info(f"Event {task_id} saved to database for user {user_id}")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error saving event {task_id} to database: {e}", exc_info=True)


def cleanup_old_history() -> None:
    """Remove expired events from database."""
    try:
        now = utcnow()
        expired_events = Event.query.filter(Event.expires_at < now).all()
        
        for event in expired_events:
            db.session.delete(event)
            logger.info(f"Removed expired event: {event.task_id}")
        
        if expired_events:
            db.session.commit()
            logger.info(f"Cleaned up {len(expired_events)} expired events")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error cleaning up expired events: {e}", exc_info=True)


def get_history_list() -> List[Dict[str, Any]]:
    """Get list of events for current user from database.

    Returns a list of lightweight event dictionaries suitable for the
    history sidebar. The structure is intentionally aligned with
    ``Event.to_dict`` so additional fields (like event_date_display) are
    available to the frontend if needed.
    """
    try:
        # Get current user from session
        user_id = session.get('user_id')
        if not user_id:
            logger.warning("Cannot get history: No user_id in session")
            return []
        
        # Query events for this user and active tenant, ordered by created_at descending
        tenant_id = session.get('tenant_id')

        query = Event.query.filter_by(user_id=user_id)
        if tenant_id is not None:
            query = query.filter_by(tenant_id=tenant_id)

        events = query.order_by(Event.created_at.desc()).all()
        
        return [event.to_dict(include_result=False) for event in events]
    except Exception as e:
        logger.error(f"Error getting history list: {e}", exc_info=True)
        return []


def add_stream_message(task_id: str, content: str, message_type: str = 'status') -> None:
    """Add a streaming message to the task's message queue."""
    task_store.append_message(
        task_id,
        {
            'timestamp': datetime.now().isoformat(),
            'content': content,
            'type': message_type,
        },
    )


def _update_planning_stage(task_id: str, stage: str, message: str) -> None:
    """Persist and stream stage transitions for EventPlanV2 execution."""
    task_store.update_task(task_id, {'stage': stage, 'message': message})
    add_stream_message(task_id, f'🧭 [{stage}] {message}', 'status')


def _model_to_dict(model_obj: Any) -> Dict[str, Any]:
    """Return pydantic model data for v1/v2."""
    if hasattr(model_obj, 'model_dump'):
        return model_obj.model_dump()
    if hasattr(model_obj, 'dict'):
        return model_obj.dict()
    return {}


def _sourcing_cache_key(event_details: Dict[str, Any]) -> str:
    """Build a deterministic cache key for market sourcing artifacts."""
    date_window = (
        f"{event_details.get('event_start_date') or event_details.get('tentative_date')}::"
        f"{event_details.get('event_end_date') or event_details.get('tentative_date')}"
    )
    attendees = int(event_details.get('expected_participants') or 0)
    attendee_bucket = max((attendees // 25) * 25, 0)
    raw_key = "|".join(
        [
            str(event_details.get('event_city') or '').strip().lower(),
            str(event_details.get('venue_type') or '').strip().lower(),
            date_window.strip().lower(),
            str(attendee_bucket),
        ]
    )
    digest = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()
    return f'planning:sourcing:{digest}'


def _sourcing_cache_get(cache_key: str) -> Optional[Dict[str, Any]]:
    """Read market sourcing artifact from Redis or local fallback cache."""
    if redis_client is not None:
        try:
            raw = redis_client.get(cache_key)
            if not raw:
                return None
            value = json.loads(raw)
            if isinstance(value, dict):
                return value
            return None
        except Exception:
            return None

    now = time.time()
    record = _local_sourcing_cache.get(cache_key)
    if not record:
        return None
    if float(record.get('expires_at', 0.0)) < now:
        _local_sourcing_cache.pop(cache_key, None)
        return None
    payload = record.get('payload')
    return payload if isinstance(payload, dict) else None


def _sourcing_cache_set(cache_key: str, payload: Dict[str, Any]) -> None:
    """Persist market sourcing artifact in Redis or local fallback cache."""
    if redis_client is not None:
        try:
            redis_client.setex(cache_key, SOURCING_CACHE_TTL_SECONDS, json.dumps(payload))
            return
        except Exception:
            pass

    _local_sourcing_cache[cache_key] = {
        'expires_at': time.time() + float(SOURCING_CACHE_TTL_SECONDS),
        'payload': payload,
    }


def _run_crew_with_budgeted_timeout(crew, event_details: Dict[str, Any], timeout_seconds: int) -> str:
    """Run CrewAI and enforce an execution-time budget."""
    started = time.monotonic()
    markdown = run_event_crew(crew, event_details, output_format='markdown')
    elapsed = time.monotonic() - started
    if elapsed > timeout_seconds:
        raise TimeoutError(
            f"Market sourcing stage exceeded timeout budget ({elapsed:.1f}s > {timeout_seconds}s)"
        )
    return markdown


def execute_event_planning_task(
    task_id: str,
    event_details: Dict[str, Any],
    user_id: int,
    tenant_id: Optional[int] = None,
) -> None:
    """
    Run event planning for a task id.

    Args:
        task_id: Unique identifier for this task
        event_details: Event information dictionary
        user_id: ID of the user who initiated this task
    """
    try:
        task_store.update_task(
            task_id,
            {
                'status': 'running',
                'stage': 'stage_a_requirements',
                'revision_count': 0,
                'quality_score': 0.0,
                'quality_gates': {},
                'message': 'Initializing staged planning pipeline...',
            },
        )
        add_stream_message(task_id, '🚀 Starting staged event planning process...', 'status')
        logger.info("Task %s: Starting staged EventPlanV2 pipeline", task_id)

        # Normalize optional preference/constraint payloads with safe defaults.
        preferences = normalize_planning_preferences(event_details.get('planning_preferences'))
        constraints = normalize_constraints(event_details.get('constraints'))
        event_details['planning_preferences'] = _model_to_dict(preferences)
        event_details['constraints'] = _model_to_dict(constraints)

        quality_mode = (event_details['planning_preferences'].get('quality_mode') or 'high').lower()
        max_revisions = PLANNING_MAX_REVISIONS
        if quality_mode == 'fast':
            max_revisions = max(0, min(max_revisions, 1))
        elif quality_mode == 'balanced':
            max_revisions = max(1, max_revisions)

        model_key = (event_details.get('model_key') or 'basic') if isinstance(event_details, dict) else 'basic'
        cache_key = _sourcing_cache_key(event_details)

        revision_count = 0
        failing_gates: set[str] = set()
        markdown_result = ''
        venue_data: Dict[str, Any] = {}
        realtime_intelligence: Dict[str, Any] = {}
        plan_json: Dict[str, Any] = {}
        quality_gates: Dict[str, Any] = {}
        quality_score = 0.0
        status_value = 'completed'
        plan_v2_obj = None

        while True:
            _update_planning_stage(
                task_id,
                'stage_a_requirements',
                'Normalizing event brief, hard constraints, and planning preferences.',
            )

            # Stage B: Market sourcing with cache + timeout budget.
            should_rerun_market = (
                (revision_count == 0)
                or ('evidence_integrity' in failing_gates)
                or ('source_crosscheck_integrity' in failing_gates)
                or ('source_freshness_integrity' in failing_gates)
                or ('citation_source_integrity' in failing_gates)
            )
            if should_rerun_market:
                _update_planning_stage(
                    task_id,
                    'stage_b_market_sourcing',
                    f"Sourcing venues/vendors and real-time signals for {event_details.get('event_city', 'target city')}.",
                )

                cached = _sourcing_cache_get(cache_key) if revision_count == 0 else None
                if cached:
                    markdown_result = str(cached.get('markdown') or '')
                    venue_data = cached.get('venue_data') if isinstance(cached.get('venue_data'), dict) else {}
                    realtime_intelligence = (
                        cached.get('realtime_intelligence')
                        if isinstance(cached.get('realtime_intelligence'), dict)
                        else {}
                    )
                    add_stream_message(task_id, '⚡ Reused cached sourcing data for faster validation.', 'status')
                else:
                    add_stream_message(task_id, '🤖 Running sourcing agents against current market data...', 'status')
                    crew, agents, task_manager = initialize_crew(model_key)

                    # Log tools configured for each agent to aid traceability.
                    try:
                        for agent in getattr(crew, 'agents', []) or []:
                            tools = getattr(agent, 'tools', []) or []
                            tool_names = [getattr(t, 'name', t.__class__.__name__) for t in tools]
                            role = getattr(agent, 'role', 'unknown')
                            logger.info("Agent '%s' initialized with tools: %s", role, tool_names)
                    except Exception as log_exc:
                        logger.warning("Failed to log agent tools for task %s: %s", task_id, log_exc)

                    markdown_result = _run_crew_with_budgeted_timeout(
                        crew,
                        event_details,
                        timeout_seconds=PLANNING_STAGE_TIMEOUT_SECONDS,
                    ).strip()
                    venue_data = load_venue_details('venue_details.json') or {}
                    realtime_intelligence = collect_realtime_intelligence(event_details)
                    _sourcing_cache_set(
                        cache_key,
                        {
                            'markdown': markdown_result,
                            'venue_data': venue_data,
                            'realtime_intelligence': realtime_intelligence,
                        },
                    )

                # Always recompute real-time signals on retries to avoid stale data,
                # even when we reused cached markdown.
                if revision_count > 0:
                    realtime_intelligence = collect_realtime_intelligence(event_details)

                event_details['realtime_intelligence'] = realtime_intelligence
                critical = (
                    realtime_intelligence.get('critical_field_confidence')
                    if isinstance(realtime_intelligence, dict)
                    else {}
                )
                minimum_met = bool(
                    isinstance(realtime_intelligence, dict)
                    and realtime_intelligence.get('minimum_source_requirement_met')
                )
                add_stream_message(
                    task_id,
                    (
                        "🛰️ Real-time source cross-check "
                        + ("passed" if minimum_met else "needs more corroboration")
                        + f" for critical fields (price/availability/schedule)."
                    ),
                    'status',
                )
                task_store.update_task(
                    task_id,
                    {
                        'realtime_intelligence': realtime_intelligence,
                        'source_crosscheck_ok': minimum_met,
                        'source_crosscheck_fields': critical,
                    },
                )

            _update_planning_stage(
                task_id,
                'stage_c_feasibility_budget',
                'Applying feasibility and budget allocation checks.',
            )
            alternatives: List[Dict[str, Any]] = []
            if int(event_details.get('budget') or 0) < 5000:
                alternatives.append(
                    {
                        'summary': 'Lean budget variant with tighter scope and simplified services.',
                        'tradeoff': 'Lower contingency and fewer premium vendor options.',
                    }
                )

            plan_v2 = build_event_plan_v2(
                event_details=event_details,
                plan_markdown=markdown_result,
                venue_data=venue_data,
                alternatives=alternatives,
            )
            plan_v2_obj = plan_v2

            _update_planning_stage(
                task_id,
                'stage_d_risk_operations',
                'Generating timeline and risk controls for execution readiness.',
            )

            _update_planning_stage(
                task_id,
                'stage_e_quality_gate',
                'Running quality gates (budget, evidence, constraints, completeness).',
            )
            quality_eval = evaluate_quality_gates(plan_v2, event_details)
            quality_eval_data = quality_eval_to_dict(quality_eval)
            quality_score = float(quality_eval_data.get('quality_score') or 0.0)
            quality_gates = quality_eval_data.get('gates') if isinstance(quality_eval_data.get('gates'), dict) else {}
            failing_gates = set(quality_eval_data.get('failing_gates') or [])

            task_store.update_task(
                task_id,
                {
                    'quality_gates': quality_gates,
                    'quality_score': quality_score,
                    'revision_count': revision_count,
                    'realtime_intelligence': realtime_intelligence,
                },
            )

            gates_passed = bool(quality_eval_data.get('passed'))
            if gates_passed and quality_score >= PLANNING_QUALITY_LOW_WATERMARK:
                plan_v2.quality_score = quality_score
                plan_json = event_plan_to_dict(plan_v2)
                break

            if revision_count >= max_revisions:
                status_value = 'needs_revision'
                plan_v2.quality_score = quality_score
                plan_json = event_plan_to_dict(plan_v2)
                add_stream_message(
                    task_id,
                    '⚠️ Plan generated but still needs revision on one or more quality gates.',
                    'status',
                )
                break

            revision_count += 1
            add_stream_message(
                task_id,
                (
                    f"🔁 Quality gates failed ({', '.join(sorted(failing_gates)) or 'unspecified'}). "
                    f"Retrying impacted stages (attempt {revision_count}/{max_revisions})."
                ),
                'status',
            )

        _update_planning_stage(
            task_id,
            'stage_f_final_compose',
            'Composing client-ready markdown from structured EventPlanV2 output.',
        )
        if plan_v2_obj is None:
            plan_v2_obj = build_event_plan_v2(
                event_details=event_details,
                plan_markdown=markdown_result,
                venue_data=venue_data,
                alternatives=plan_json.get('alternatives') if isinstance(plan_json, dict) else None,
            )
        plan_v2_obj.quality_score = quality_score
        markdown_result = render_event_plan_markdown(plan_v2_obj)
        # Preserve evaluated quality score and gates on the final JSON artifact.
        if isinstance(plan_json, dict):
            plan_json['quality_score'] = quality_score

        from src.utils.markdown_to_html import markdown_to_html
        add_stream_message(task_id, markdown_to_html(markdown_result), 'content')

        add_stream_message(task_id, '📄 Generating downloadable document...', 'status')
        base_filename = f"event_plan_{task_id}"
        generated_files = generate_documents(
            content=markdown_result,
            base_filename=base_filename,
            formats=['docx'],
            venue_data=venue_data,
        )

        # Save to history (thread-safe via explicit tenant_id).
        with app.app_context():
            if tenant_id is None:
                task_info = task_store.get_task(task_id) or {}
                tenant_id = task_info.get('tenant_id')
            save_to_history(
                task_id,
                event_details,
                markdown_result,
                venue_data,
                user_id,
                tenant_id=tenant_id,
                plan_json=plan_json,
                quality_gates=quality_gates,
                quality_score=quality_score,
                revision_count=revision_count,
                last_stage='stage_f_final_compose',
            )

        done_message = (
            'Event planning completed successfully!'
            if status_value == 'completed'
            else 'Event plan produced with revision warnings.'
        )
        add_stream_message(task_id, f'🎉 {done_message}', 'status')
        task_store.update_task(
            task_id,
            {
                'status': status_value,
                'stage': 'stage_f_final_compose',
                'result': markdown_result,
                'venue_data': venue_data,
                'realtime_intelligence': realtime_intelligence,
                'plan_json': plan_json,
                'quality_gates': quality_gates,
                'quality_score': quality_score,
                'revision_count': revision_count,
                'generated_files': generated_files,
                'message': done_message,
            },
        )
        logger.info(
            "Task %s: finished with status=%s quality_score=%.1f revision_count=%s",
            task_id,
            status_value,
            quality_score,
            revision_count,
        )

    except Exception as e:
        error_msg = str(e)
        task_store.update_task(
            task_id,
            {
                'status': 'failed',
                'error': error_msg,
                'message': f'Error: {error_msg}',
            },
        )
        logger.error(f"Task {task_id}: Failed - {error_msg}", exc_info=True)


@app.route('/')
def index():
    """Serve marketing landing page for unauthenticated users, app for logged-in users."""
    if 'logged_in' in session:
        return send_from_directory('static', 'index.html')
    # Public pre-login landing page that links into existing /login and /signup
    return send_from_directory('static', 'landing.html')


@app.route('/login')
def login_page():
    """Serve login page."""
    if 'logged_in' in session:
        return redirect(url_for('index'))
    return send_from_directory('static', 'login.html')


@app.route('/profile')
@login_required
def profile_page():
    """Serve the dedicated Profile / Account page.

    The profile frontend (static/profile.html + profile.js) is responsible
    for calling /api/profile and rendering user + tenant details.
    """
    return send_from_directory('static', 'profile.html')


@app.route('/login/sso/<provider>')
def login_sso(provider: str):
    """Start SSO login flow for the given provider.

    When SSO is disabled or the provider is not configured, this falls
    back to the standard login page.
    """
    if not ACTIVE_SSO_PROVIDERS:
        _register_sso_providers()

    effective = get_effective_sso_settings()
    if not effective.sso_enabled:
        logger.info("login_sso: SSO disabled; redirecting to login_page")
        return redirect(url_for('login_page'))

    provider = (provider or '').lower()
    if provider not in ACTIVE_SSO_PROVIDERS:
        logger.info(
            "login_sso: provider %s not active; ACTIVE_SSO_PROVIDERS=%s",
            provider,
            ACTIVE_SSO_PROVIDERS,
        )
        return redirect(url_for('login_page'))

    client = oauth.create_client(provider)
    if client is None:
        logger.info("login_sso: oauth.create_client(%s) returned None", provider)
        return redirect(url_for('login_page'))

    # Persist an optional post-login redirect target; only allow
    # same-origin relative paths to avoid open redirect issues.
    next_url = request.args.get('next') or ''
    if next_url.startswith('/') and not next_url.startswith('//'):
        session['sso_next'] = next_url

    redirect_uri = _build_external_url('sso_callback', provider=provider)
    logger.info("login_sso: using redirect_uri=%s for provider=%s", redirect_uri, provider)
    return client.authorize_redirect(redirect_uri)

@app.route('/auth/callback/<provider>')

def sso_callback(provider: str):
    """Handle SSO callback, link identity, and create a session."""
    if not ACTIVE_SSO_PROVIDERS:
        _register_sso_providers()

    effective = get_effective_sso_settings()
    if not effective.sso_enabled:
        logger.info("sso_callback: SSO disabled; redirecting to login_page")
        return redirect(url_for('login_page'))

    provider = (provider or '').lower()
    if provider not in ACTIVE_SSO_PROVIDERS:
        logger.info(
            "sso_callback: provider %s not active; ACTIVE_SSO_PROVIDERS=%s",
            provider,
            ACTIVE_SSO_PROVIDERS,
        )
        return redirect(url_for('login_page'))

    client = oauth.create_client(provider)
    if client is None:
        logger.info("sso_callback: oauth.create_client(%s) returned None", provider)
        return redirect(url_for('login_page'))

    try:
        token = client.authorize_access_token()
        logger.info("sso_callback: authorize_access_token success for %s", provider)
    except Exception as exc:  # noqa: BLE001
        _log_security_event(
            'auth_sso_callback_failed',
            provider=provider,
            reason='authorize_access_token_failed',
            ip=request.remote_addr or 'unknown',
        )
        logger.error("SSO authorize_access_token failed for %s: %s", provider, exc, exc_info=True)
        return redirect(url_for('login_page'))

    claims: Dict[str, Any] = {}
    userinfo: Dict[str, Any] | None = None

    if isinstance(token, dict):
        # Some providers include userinfo directly in the token
        userinfo = token.get('userinfo')

    if not userinfo:
        try:
            # For OIDC providers with a userinfo endpoint
            userinfo = client.userinfo()  # type: ignore[assignment]
        except Exception as exc:  # noqa: BLE001
            logger.warning("SSO userinfo fetch failed for %s: %s", provider, exc, exc_info=True)

    if isinstance(userinfo, dict):
        claims = userinfo
    elif isinstance(token, dict):
        # Fall back to ID token claims if available
        id_token = token.get('id_token')
        if isinstance(id_token, dict):
            claims = id_token

    subject = str(claims.get('sub') or '').strip()
    email = (claims.get('email') or '').strip() or None
    email_verified_raw = claims.get('email_verified')
    email_verified = bool(email_verified_raw)

    if not subject:
        _log_security_event(
            'auth_sso_callback_failed',
            provider=provider,
            reason='missing_subject',
            ip=request.remote_addr or 'unknown',
        )
        logger.error("SSO callback missing subject for provider %s", provider)
        return redirect(url_for('login_page'))

    # Enforce optional domain restrictions when configured.
    if effective.allowed_email_domains:
        if not email or not email_verified:
            logger.warning(
                "SSO callback rejected for provider %s due to missing/unenverified email (domains restricted)",
                provider,
            )
            return redirect(url_for('login_page'))
        domain = email.split('@')[-1].lower()
        if domain not in effective.allowed_email_domains:
            logger.warning(
                "SSO callback rejected for provider %s due to disallowed domain %s",
                provider,
                domain,
            )
            return redirect(url_for('login_page'))

    try:
        user = _link_sso_identity(
            provider=provider,
            subject=subject,
            email=email,
            email_verified=email_verified,
            claims=claims,
            allow_sso_signup=effective.allow_sso_signup,
        )
    except Exception as exc:  # noqa: BLE001
        _log_security_event(
            'auth_sso_callback_failed',
            provider=provider,
            reason='identity_link_failed',
            ip=request.remote_addr or 'unknown',
        )
        logger.error("Failed to link SSO identity for provider %s: %s", provider, exc, exc_info=True)
        return redirect(url_for('login_page'))

    # Establish application session
    session['logged_in'] = True
    session['user_id'] = user.id
    session['username'] = user.username

    # Ensure tenant context is available for this session
    try:
        _set_active_tenant_for_session(user)
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to initialize tenant for SSO user %s: %s", user.username, exc, exc_info=True)

    # Compute redirect target
    next_url = session.pop('sso_next', None)
    if not next_url or not isinstance(next_url, str) or not next_url.startswith('/') or next_url.startswith('//'):
        next_url = url_for('index')

    logger.info("User %s (ID: %s) logged in via SSO provider %s", user.username, user.id, provider)
    _log_security_event(
        'auth_sso_login_success',
        provider=provider,
        user_id=user.id,
        ip=request.remote_addr or 'unknown',
    )
    return redirect(next_url)

@app.route('/signup')

def signup_page():
    """Serve signup page."""
    if 'logged_in' in session:
        return redirect(url_for('index'))
    return send_from_directory('static', 'signup.html')


@app.route('/settings')
@login_required
def settings_page():
    """Serve admin settings page shell (actual access enforced by API)."""
    return send_from_directory('static', 'settings.html')


@app.route('/billing')
@login_required
def billing_page():
    """Serve placeholder Billing & Plans page for upgrade CTA."""
    return send_from_directory('static', 'billing.html')


@app.route('/blog')
def blog_index():
    """Public blog index listing published posts."""
    posts = (
        BlogPost.query
        .filter_by(is_published=True)
        .order_by(BlogPost.published_at.desc())
        .limit(20)
        .all()
    )
    return render_template('blog_index.html', posts=posts, utcnow=utcnow)


@app.route('/blog/<slug>')
def blog_post(slug: str):
    """Public blog detail page for a single post."""
    post = BlogPost.query.filter_by(slug=slug, is_published=True).first()
    if not post:
        abort(404)

    from src.utils.markdown_to_html import markdown_to_html

    content_html = markdown_to_html(post.content_markdown or "")
    return render_template('blog_post.html', post=post, content_html=content_html, utcnow=utcnow)


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password_page():
    """Serve forgot-password page and handle form submissions for unauthenticated users."""
    if 'logged_in' in session:
        return redirect(url_for('index'))

    if request.method == 'GET':
        return send_from_directory('static', 'forgot_password.html')

    # POST: handle HTML form submissions (non-JS fallback) using the same
    # semantics as the JSON API: always return a generic success message,
    # do not reveal whether the email exists, and apply distributed rate-limiting.
    ip = request.remote_addr or 'unknown'
    limit_key = f"ratelimit:forgot_password_html:{ip}"
    decision = rate_limiter.check(
        limit_key,
        limit=FORGOT_PASSWORD_MAX_ATTEMPTS,
        window_seconds=FORGOT_PASSWORD_WINDOW_SECONDS,
    )
    if not decision.allowed:
        logger.warning("Forgot-password (HTML) rate limit exceeded for IP: %s", ip)
        _log_security_event(
            'forgot_password_rate_limited',
            ip=ip,
            channel='html',
            retry_after_seconds=decision.retry_after_seconds,
        )
        return _success_response(
            'If an account with that email exists, you will receive a password reset link shortly.',
        )

    email = (request.form.get('email') or '').strip()

    if not email:
        return _success_response(
            'If an account with that email exists, you will receive a password reset link shortly.',
        )

    user = User.query.filter_by(email=email).first()

    if user and user.is_active:
        try:
            raw_token = secrets.token_urlsafe(32)
            user.set_reset_token(raw_token)

            external_host = os.getenv('APP_EXTERNAL_HOST')
            external_scheme = os.getenv(
                'APP_EXTERNAL_SCHEME',
                'https' if session_cookie_secure else 'http',
            )
            if external_host:
                base_url = f"{external_scheme}://{external_host}"
            else:
                base_url = request.host_url.rstrip('/')

            reset_link = f"{base_url}/reset-password?token={raw_token}"

            subject = 'Reset your Planora AI password'
            text_body = (
                f"Hi {user.username},\n\n"
                "A password reset was requested for your Planora AI account. "
                f"If you made this request, click the link below to reset your password:\n\n{reset_link}\n\n"
                "If you did not request a password reset, you can safely ignore this email."
            )

            # Send email in background thread to avoid blocking the response
            email_thread = threading.Thread(
                target=send_email,
                args=(user.email, subject, text_body),
                daemon=True
            )
            email_thread.start()
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to process forgot-password (HTML) for %s: %s", email, exc, exc_info=True)

    return _success_response(
        'If an account with that email exists, you will receive a password reset link shortly.',
    )


@app.route('/reset-password')
def reset_password_page():
    """Serve reset-password page (token is passed via query parameter)."""
    if 'logged_in' in session:
        return redirect(url_for('index'))
    return send_from_directory('static', 'reset_password.html')

@app.route('/api/profile', methods=['GET'])
@login_required
def profile() -> Response:
    """Return profile + plan/usage info for the current user.

    This endpoint is used by the main app shell header and the dedicated
    profile page to render user, workspace, and basic usage details.
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    # Ensure tenant context is initialized for existing users that may
    # predate the multi-tenant rollout.
    _set_active_tenant_for_session(user)

    tenant_id = session.get('tenant_id')
    tenant_role = session.get('tenant_role')

    tenant = Tenant.query.get(tenant_id) if tenant_id is not None else None
    plan_name = (tenant.plan if tenant and tenant.plan else 'standard').lower()
    plan_label_map = {
        'free': 'Free',
        'standard': 'Standard',
        'pro': 'Pro',
        'enterprise': 'Enterprise',
    }
    plan_label = plan_label_map.get(plan_name, plan_name.title())

    # Simple static per-plan monthly event limits for display purposes.
    plan_limits = {
        'free': 5,
        'standard': 20,
        'pro': 100,
        'enterprise': None,  # treated as unlimited
    }
    monthly_event_limit = plan_limits.get(plan_name)

    # Simple usage metrics scoped to this user and active tenant.
    try:
        from_date = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        base_query = Event.query.filter_by(user_id=user.id)
        if tenant_id is not None:
            base_query = base_query.filter_by(tenant_id=tenant_id)

        events_total = base_query.count()
        events_this_month = base_query.filter(Event.created_at >= from_date).count()
    except Exception:
        # On any unexpected DB error, fall back to zeros so the profile
        # endpoint still succeeds.
        events_total = 0
        events_this_month = 0

    return _success_response(
        'Profile fetched successfully.',
        data={
            'user': {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'is_admin': bool(user.is_admin),
            },
            'tenant': {
                'id': tenant_id,
                'role': tenant_role,
'plan': {
                    'name': plan_name,
                    'label': plan_label,
                    'monthly_event_limit': monthly_event_limit,
                },
            },
            'usage': {
                'events_total': events_total,
                'events_this_month': events_this_month,
            },
        },
    )


# === API v1: Crews & Agents ===


@app.route('/api/v1/crews', methods=['GET'])
@login_required
def api_v1_list_crews() -> Response:
    """List crews for the active tenant (cursor-paginated).

    Query params (all optional):
      - search: filter by name/description substring
      - tag:    filter by tag substring
      - limit:  max number of items (default 20, max 100)
      - cursor: opaque cursor representing the last seen crew id
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    query = Crew.query.filter_by(tenant_id=tenant_id)

    search = (request.args.get('search') or '').strip()
    if search:
        like = f"%{search}%"
        query = query.filter((Crew.name.ilike(like)) | (Crew.description.ilike(like)))

    tag = (request.args.get('tag') or '').strip()
    if tag:
        tag_like = f"%{tag}%"
        query = query.filter(Crew.tags.ilike(tag_like))

    # Basic cursor pagination using the integer crew id as the cursor token.
    cursor_raw = request.args.get('cursor')
    if cursor_raw:
        try:
            last_id = int(cursor_raw)
            query = query.filter(Crew.id > last_id)
        except ValueError:
            # Ignore invalid cursor and treat as no cursor
            pass

    try:
        limit = int(request.args.get('limit', 20))
    except ValueError:
        limit = 20
    limit = max(1, min(limit, 100))

    crews = (
        query.order_by(Crew.id.asc())
        .limit(limit + 1)
        .all()
    )

    has_more = len(crews) > limit
    items = crews[:limit]
    next_cursor = str(items[-1].id) if has_more and items else None

    return _success_response(
        'Crews fetched successfully.',
        data={
            'items': [c.to_dict() for c in items],
            'next_cursor': next_cursor,
        },
    )


@app.route('/api/v1/crews', methods=['POST'])
@login_required
@csrf_protect
def api_v1_create_crew() -> Response:
    """Create a new crew under the active tenant."""
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    data = request.get_json(silent=True) or {}

    name = (data.get('name') or '').strip()
    description = (data.get('description') or '').strip() or None
    default_model = (data.get('default_model') or '').strip() or None
    visibility = (data.get('visibility') or 'private').strip().lower()

    field_errors: Dict[str, str] = {}

    if not name:
        field_errors['name'] = 'Name is required.'

    if visibility not in {'private', 'public', 'link_only'}:
        field_errors['visibility'] = 'Visibility must be one of private, public, or link_only.'

    tags_raw = data.get('tags') or []
    tags_list: List[str] = []
    if isinstance(tags_raw, list):
        tags_list = [str(t).strip() for t in tags_raw if str(t).strip()]
    elif isinstance(tags_raw, str):
        tags_list = [t.strip() for t in tags_raw.split(',') if t.strip()]

    if field_errors:
        return _error_response('Validation failed.', field_errors=field_errors, status_code=400)

    try:
        crew = Crew(
            tenant_id=tenant_id,
            name=name,
            description=description,
            default_model=default_model,
            visibility=visibility,
        )
        if tags_list:
            crew.set_tags_from_list(tags_list)

        db.session.add(crew)
        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.error('Failed to create crew: %s', exc, exc_info=True)
        return _error_response('Failed to create crew.', status_code=500)

    return _success_response(
        'Crew created successfully.',
        data=crew.to_dict(),
        status_code=201,
    )


@app.route('/api/v1/crews/<int:crew_id>/agents', methods=['PUT'])
@login_required
@csrf_protect
def api_v1_replace_crew_agents(crew_id: int) -> Response:
    """Replace the list of agents for a crew.

    The payload is of the form::

        {
            "agents": [
                {
                    "id": "agent_key",
                    "name": "Agent Name",
                    "role": "Role description",
                    "system_prompt": "...",
                    "model": "gpt-4.1-mini",
                    "temperature": 0.3,
                    "tools": ["web_search"],
                    "config": { ... }
                },
                ...
            ]
        }
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    crew = Crew.query.filter_by(id=crew_id, tenant_id=tenant_id).first()
    if not crew:
        return _error_response('Crew not found.', status_code=404)

    payload = request.get_json(silent=True) or {}
    agents_payload = payload.get('agents')

    if not isinstance(agents_payload, list):
        return _error_response('Field "agents" must be a list.', status_code=400)

    field_errors: Dict[str, str] = {}
    normalized_agents: List[Dict[str, Any]] = []

    for idx, raw in enumerate(agents_payload):
        if not isinstance(raw, dict):
            field_errors[f'agents[{idx}]'] = 'Each agent must be an object.'
            continue

        agent_id = (raw.get('id') or '').strip()
        name = (raw.get('name') or '').strip()
        role = (raw.get('role') or '').strip()
        system_prompt = (raw.get('system_prompt') or '').strip()
        model = (raw.get('model') or '').strip() or None
        temperature_raw = raw.get('temperature')
        tools_raw = raw.get('tools') or []
        config_raw = raw.get('config') or {}

        if not agent_id:
            field_errors[f'agents[{idx}].id'] = 'Agent id is required.'
        if not name:
            field_errors[f'agents[{idx}].name'] = 'Name is required.'
        if not role:
            field_errors[f'agents[{idx}].role'] = 'Role is required.'
        if not system_prompt:
            field_errors[f'agents[{idx}].system_prompt'] = 'System prompt is required.'

        temperature: Optional[float] = None
        if temperature_raw is not None:
            try:
                temperature = float(temperature_raw)
            except (TypeError, ValueError):
                field_errors[f'agents[{idx}].temperature'] = 'Temperature must be a number.'

        tools: List[str] = []
        if isinstance(tools_raw, list):
            tools = [str(t).strip() for t in tools_raw if str(t).strip()]

        config: Dict[str, Any] = {}
        if isinstance(config_raw, dict):
            config = config_raw

        normalized_agents.append(
            {
                'agent_key': agent_id,
                'name': name,
                'role': role,
                'system_prompt': system_prompt,
                'model': model,
                'temperature': temperature,
                'tools': tools,
                'config': config,
            }
        )

    if field_errors:
        return _error_response('Validation failed.', field_errors=field_errors, status_code=400)

    try:
        # Remove existing agents for this crew/tenant
        CrewAgent.query.filter_by(tenant_id=tenant_id, crew_id=crew.id).delete(synchronize_session=False)

        # Insert new set
        for agent_data in normalized_agents:
            agent = CrewAgent(
                tenant_id=tenant_id,
                crew_id=crew.id,
                agent_key=agent_data['agent_key'],
                name=agent_data['name'],
                role=agent_data['role'],
                system_prompt=agent_data['system_prompt'],
                model=agent_data['model'],
                temperature=agent_data['temperature'],
                tools=agent_data['tools'],
                config=agent_data['config'],
            )
            db.session.add(agent)

        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.error('Failed to replace crew agents for crew_id=%s: %s', crew_id, exc, exc_info=True)
        return _error_response('Failed to update crew agents.', status_code=500)

    return _success_response(
        'Crew agents updated successfully.',
        data={
            'crew_id': crew.id,
            'agents': [a.to_dict() for a in CrewAgent.query.filter_by(tenant_id=tenant_id, crew_id=crew.id).order_by(CrewAgent.id.asc()).all()],
        },
    )


# === API v1: Workflows & Runs ===


@app.route('/api/v1/crews/<int:crew_id>/workflows/<string:workflow_slug>', methods=['PUT'])
@login_required
@csrf_protect
def api_v1_upsert_workflow(crew_id: int, workflow_slug: str) -> Response:
    """Create or update a workflow draft for a crew.

    This follows the OpenAPI contract:

        {
          "name": "Market Research Pipeline",
          "description": "...",
          "version_label": "v1-draft",
          "nodes": [...],
          "edges": [...]
        }
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    crew = Crew.query.filter_by(id=crew_id, tenant_id=tenant_id).first()
    if not crew:
        return _error_response('Crew not found.', status_code=404)

    payload = request.get_json(silent=True) or {}

    name = (payload.get('name') or '').strip()
    description = (payload.get('description') or '').strip() or None
    version_label = (payload.get('version_label') or '').strip() or None
    nodes = payload.get('nodes')
    edges = payload.get('edges')

    field_errors: Dict[str, str] = {}
    if not name:
        field_errors['name'] = 'Name is required.'
    if not isinstance(nodes, list) or not nodes:
        field_errors['nodes'] = 'nodes must be a non-empty array.'
    if not isinstance(edges, list):
        field_errors['edges'] = 'edges must be an array.'

    if field_errors:
        return _error_response('Validation failed.', field_errors=field_errors, status_code=400)

    # Normalize slug: lowercased, strip spaces
    slug = (workflow_slug or '').strip().lower()
    if not slug:
        return _error_response('workflow_slug is required.', status_code=400)

    try:
        workflow = Workflow.query.filter_by(
            tenant_id=tenant_id,
            crew_id=crew.id,
            slug=slug,
        ).first()

        creating_new = workflow is None
        if creating_new:
            workflow = Workflow(
                tenant_id=tenant_id,
                crew_id=crew.id,
                name=name,
                slug=slug,
                description=description,
                status='draft',
                created_by=user.id,
            )
            db.session.add(workflow)
            db.session.flush()  # ensure workflow.id
        else:
            workflow.name = name
            workflow.description = description
            if workflow.status == 'archived':
                workflow.status = 'draft'

        # Determine next version number
        if workflow.current_version is None:
            next_version = 1
        else:
            next_version = workflow.current_version + 1

        wf_version = WorkflowVersion(
            tenant_id=tenant_id,
            workflow_id=workflow.id,
            version=next_version,
            version_label=version_label,
            nodes=nodes,
            edges=edges,
            status='draft',
            created_by=user.id,
        )
        db.session.add(wf_version)

        workflow.current_version = next_version
        workflow.status = 'draft'

        db.session.commit()

    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.error('Failed to upsert workflow for crew_id=%s slug=%s: %s', crew_id, slug, exc, exc_info=True)
        return _error_response('Failed to save workflow.', status_code=500)

    return _success_response(
        'Workflow saved successfully.',
        data=workflow.to_dict(include_graph=True),
    )


@app.route('/api/v1/workflows/<int:workflow_id>/publish', methods=['POST'])
@login_required
@csrf_protect
def api_v1_publish_workflow(workflow_id: int) -> Response:
    """Publish a workflow's current version.

    Payload (optional):
        {
          "version_label": "v1",
          "notes": "First production version"
        }
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    workflow = Workflow.query.filter_by(id=workflow_id, tenant_id=tenant_id).first()
    if not workflow:
        return _error_response('Workflow not found.', status_code=404)

    if workflow.current_version is None:
        return _error_response('Workflow has no versions to publish.', status_code=400)

    payload = request.get_json(silent=True) or {}
    version_label = (payload.get('version_label') or '').strip() or None

    try:
        wf_version = WorkflowVersion.query.filter_by(
            workflow_id=workflow.id,
            tenant_id=tenant_id,
            version=workflow.current_version,
        ).first()
        if not wf_version:
            return _error_response('Current workflow version not found.', status_code=404)

        if version_label:
            wf_version.version_label = version_label

        wf_version.status = 'published'
        workflow.status = 'published'

        db.session.commit()

    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.error('Failed to publish workflow id=%s: %s', workflow_id, exc, exc_info=True)
        return _error_response('Failed to publish workflow.', status_code=500)

    return _success_response(
        'Workflow published successfully.',
        data=workflow.to_dict(include_graph=True),
    )


@app.route('/api/v1/workflows/<int:workflow_id>/runs', methods=['POST'])
@login_required
@csrf_protect
def api_v1_create_run(workflow_id: int) -> Response:
    """Start a run for a workflow.

    Request body:
        {
          "input": { ... },
          "run_options": {
            "priority": "normal",
            "timeout_seconds": 900,
            "webhook_url": "https://...",
            "idempotency_key": "client-run-123"
          },
          "metadata": { ... }
        }
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)
    run_limit_key = f"ratelimit:create_run:{tenant_id}:{user.id}"
    run_limit = rate_limiter.check(
        run_limit_key,
        limit=RUN_CREATE_MAX_ATTEMPTS,
        window_seconds=RUN_CREATE_WINDOW_SECONDS,
    )
    if not run_limit.allowed:
        _log_security_event(
            'workflow_run_rate_limited',
            user_id=user.id,
            tenant_id=tenant_id,
            workflow_id=workflow_id,
            retry_after_seconds=run_limit.retry_after_seconds,
        )
        return _rate_limit_response(
            'Too many run creation requests. Please try again later.',
            code='run_create_rate_limited',
            retry_after_seconds=run_limit.retry_after_seconds,
        )

    workflow = Workflow.query.filter_by(id=workflow_id, tenant_id=tenant_id).first()
    if not workflow:
        return _error_response('Workflow not found.', status_code=404)

    if workflow.current_version is None:
        return _error_response('Workflow has no published versions.', status_code=400)

    payload = request.get_json(silent=True) or {}

    input_payload = payload.get('input')
    if not isinstance(input_payload, dict):
        return _error_response('Field "input" must be an object.', status_code=400)

    run_options = payload.get('run_options') or {}
    metadata = payload.get('metadata') or {}

    webhook_url = (run_options.get('webhook_url') or '').strip() or None
    idempotency_key = (run_options.get('idempotency_key') or '').strip() or None

    # Basic idempotency per tenant+workflow
    if idempotency_key:
        existing = Run.query.filter_by(
            tenant_id=tenant_id,
            workflow_id=workflow.id,
            idempotency_key=idempotency_key,
        ).first()
        if existing:
            # Return the existing run instead of creating a new one
            return _success_response(
                'Run already exists for this idempotency_key.',
                data=existing.to_dict(include_steps=True),
            )

    public_id = uuid.uuid4().hex

    try:
        run = Run(
            public_id=public_id,
            tenant_id=tenant_id,
            workflow_id=workflow.id,
            workflow_version=workflow.current_version,
            status='queued',
            input=input_payload,
            error=None,
            trigger_type='user',
            trigger_source='api_v1',
            meta=metadata or {},
            created_by=user.id,
            webhook_url=webhook_url,
            idempotency_key=idempotency_key,
        )
        db.session.add(run)
        db.session.commit()

    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.error('Failed to create run for workflow_id=%s: %s', workflow_id, exc, exc_info=True)
        return _error_response('Failed to create run.', status_code=500)

    queued = background_queue.enqueue(
        'app.execute_queued_run',
        run.public_id,
        job_timeout=3600,
    )
    if not queued:
        logger.warning("Background queue unavailable; run %s will be processed by local worker loop", run.public_id)

    return _success_response(
        'Run created successfully.',
        data=run.to_dict(include_steps=True),
        status_code=202,
    )


@app.route('/api/v1/runs/<string:run_id>', methods=['GET'])
@login_required
def api_v1_get_run(run_id: str) -> Response:
    """Get run status and summary by public run id."""
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    run = Run.query.filter_by(public_id=run_id, tenant_id=tenant_id).first()
    if not run:
        return _error_response('Run not found.', status_code=404)

    return _success_response(
        'Run fetched successfully.',
        data=run.to_dict(include_steps=True),
    )


@app.route('/api/v1/runs/<string:run_id>/render', methods=['GET'])
@login_required
def api_v1_render_run(run_id: str) -> Response:
    """Render an event-planner run's markdown plan as HTML for clients.

    Only runs whose output.kind == "event_planner" are supported. Others
    will receive a 400 error indicating that there is no renderable plan.
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    run = Run.query.filter_by(public_id=run_id, tenant_id=tenant_id).first()
    if not run:
        return _error_response('Run not found.', status_code=404)

    output = run.output or {}
    if output.get('kind') != 'event_planner':
        return _error_response('Run does not contain a renderable event plan.', status_code=400)

    plan_markdown = output.get('plan_markdown') or ''
    if not plan_markdown:
        return _error_response('Run output is missing plan_markdown.', status_code=500)

    try:
        from src.utils.markdown_to_html import markdown_to_html

        html = markdown_to_html(plan_markdown)
    except Exception as exc:  # noqa: BLE001
        logger.error('Failed to render run %s markdown to HTML: %s', run_id, exc, exc_info=True)
        return _error_response('Failed to render plan.', status_code=500)

    return _success_response(
        'Run rendered successfully.',
        data={
'run_id': run.public_id,
            'html': html,
            'event_details': output.get('event_details') or {},
            'venue_data': output.get('venue_data') or {},
        },
    )


@app.route('/api/v1/runs/<string:run_id>/cancel', methods=['POST'])
@login_required
@csrf_protect
def api_v1_cancel_run(run_id: str) -> Response:
    """Mark a run as cancelled.

    This does not yet signal any background worker; it simply updates the
    stored status if the run is currently queued or running.
    """
    user = get_current_user()
    if not user:
        return _error_response('Authentication required', status_code=401)

    tenant_id = _get_active_tenant_id(user)
    if tenant_id is None:
        return _error_response('Tenant context is not available for this user.', status_code=400)

    run = Run.query.filter_by(public_id=run_id, tenant_id=tenant_id).first()
    if not run:
        return _error_response('Run not found.', status_code=404)

    if run.status not in {'queued', 'running'}:
        return _error_response('Only queued or running runs can be cancelled.', status_code=409)

    try:
        run.status = 'cancelled'
        db.session.add(run)
        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.error('Failed to cancel run %s: %s', run_id, exc, exc_info=True)
        return _error_response('Failed to cancel run.', status_code=500)

    return _success_response(
        'Run cancelled successfully.',
        data=run.to_dict(include_steps=True),
    )


@app.route('/api/signup', methods=['POST'])

def signup():
    """Handle user registration with a standardized JSON contract."""
    try:
        data = request.get_json(silent=True) or {}

        username = (data.get('username') or '').strip()
        email = (data.get('email') or '').strip()
        password = data.get('password') or ''

        field_errors: Dict[str, str] = {}

        # Required fields
        if not username:
            field_errors['username'] = 'Username is required.'
        if not email:
            field_errors['email'] = 'Email is required.'
        if not password:
            field_errors['password'] = 'Password is required.'

        # Username validation
        if username and (len(username) < 3 or len(username) > 80):
            field_errors['username'] = 'Username must be between 3 and 80 characters.'

        # Email format validation
        if email:
            try:
                email_info = validate_email(email, check_deliverability=False)
                email = email_info.normalized
            except EmailNotValidError as exc:  # noqa: BLE001
                field_errors['email'] = f'Invalid email: {exc}'

        # Password strength
        if password and len(password) < 8:
            field_errors['password'] = 'Password must be at least 8 characters long.'

        if field_errors:
            return _error_response(
                'Validation failed.',
                field_errors=field_errors,
                status_code=400,
            )

        # Uniqueness checks
        conflict_errors: Dict[str, str] = {}
        if User.query.filter_by(username=username).first():
            conflict_errors['username'] = 'Username is already taken.'
        if User.query.filter_by(email=email).first():
            conflict_errors['email'] = 'Email is already registered.'

        if conflict_errors:
            return _error_response(
                'Account already exists with the provided information.',
                field_errors=conflict_errors,
                status_code=409,
            )

        # Create new user
        new_user = User(username=username, email=email)
        new_user.set_password(password)

        db.session.add(new_user)
        db.session.commit()

        # Bootstrap a default tenant/workspace for the new user so that
        # downstream requests always have a tenant context.
        try:
            _set_active_tenant_for_session(new_user)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to initialize tenant for new user %s: %s", username, exc, exc_info=True)

        logger.info("New user registered: %s (id=%s)", username, new_user.id)

        # Best-effort welcome email; failures are logged but do not block signup.
        try:
            welcome_subject = "Welcome to Planora AI"
            welcome_text = (
                f"Hi {username},\n\n"
                "Thank you for signing up for Planora AI. You can now log in "
                "and start planning events with the AI assistant.\n\n"
                "If you did not create this account, you can ignore this email.\n"
            )
            # Send welcome email in background thread
            email_thread = threading.Thread(
                target=send_email,
                args=(email, welcome_subject, welcome_text),
                daemon=True
            )
            email_thread.start()
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to send welcome email to %s: %s", email, exc, exc_info=True)

        return _success_response(
            'Account created successfully. Please login.',
            status_code=201,
        )

    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        logger.error("Signup error: %s", e, exc_info=True)
        return _error_response('An error occurred during registration.', status_code=500)

@app.route('/api/login', methods=['POST'])

def login():
    """Handle login with database authentication and rate limiting."""
    ip = request.remote_addr or 'unknown'
    limit_key = f"ratelimit:login:{ip}"
    decision = rate_limiter.check(
        limit_key,
        limit=LOGIN_MAX_ATTEMPTS,
        window_seconds=LOGIN_WINDOW_SECONDS,
    )
    if not decision.allowed:
        logger.warning("Rate limit exceeded for IP: %s", ip)
        _log_security_event(
            'auth_login_rate_limited',
            ip=ip,
            retry_after_seconds=decision.retry_after_seconds,
        )
        return _rate_limit_response(
            'Too many login attempts. Please try again later.',
            code='login_rate_limited',
            retry_after_seconds=decision.retry_after_seconds,
        )

    data = request.get_json() or {}
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''

    effective = get_effective_sso_settings()
    if effective.sso_enabled and not effective.allow_local_login:
        # When SSO is enforced, block local username/password logins.
        _log_security_event(
            'auth_login_blocked_sso_enforced',
            ip=ip,
            username=username,
        )
        logger.info("Local login blocked for username %s because SSO is enforced", username)
        return _error_response(
            'Local login is disabled. Please use single sign-on to access your account.',
            status_code=403,
        )

    if not username or not password:
        field_errors: Dict[str, str] = {}
        if not username:
            field_errors['username'] = 'Username is required.'
        if not password:
            field_errors['password'] = 'Password is required.'
        return _error_response(
            'Username and password are required.',
            field_errors=field_errors,
            status_code=400,
        )

    # Fallback: normal username/password authentication
    user = User.query.filter_by(username=username).first()

    if user and user.is_active and user.check_password(password):
        rate_limiter.reset(limit_key)

        # Update last login timestamp
        user.update_last_login()

        # Set session
        session['logged_in'] = True
        session['user_id'] = user.id
        session['username'] = user.username

        # Ensure tenant context is available for this session
        try:
            _set_active_tenant_for_session(user)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to initialize tenant for user %s: %s", username, exc, exc_info=True)

        _log_security_event(
            'auth_login_success',
            ip=ip,
            user_id=user.id,
            username=user.username,
        )
        logger.info("User %s (ID: %s) logged in from IP %s", username, user.id, ip)
        return _success_response('Login successful.')

    _log_security_event(
        'auth_login_failed',
        ip=ip,
        username=username,
    )
    logger.warning("Failed login attempt for username: %s from IP %s", username, ip)
    return _error_response('Invalid credentials.', status_code=401)


@app.route('/api/logout', methods=['POST'])
@csrf_protect
def logout():
    """Handle logout."""
    user_id = session.get('user_id')
    username = session.get('username', 'Unknown')
    session.clear()
    _log_security_event('auth_logout', user_id=user_id, username=username, ip=request.remote_addr or 'unknown')
    logger.info("User %s logged out", username)
    return _success_response('Logged out successfully.')

@app.route('/api/admin/sso-config', methods=['GET'])
@admin_required
def get_sso_config_admin() -> Response:
    """Return current SSO configuration for the admin settings UI.

    Secrets (client secrets) are not returned; instead, boolean flags indicate
    whether a secret is already configured.
    """
    cfg = get_sso_config()
    effective = get_effective_sso_settings()

    data = {
        'sso_enabled': effective.sso_enabled,
        'enabled_providers': effective.enabled_providers,
        'allow_local_login': effective.allow_local_login,
        'allow_sso_signup': effective.allow_sso_signup,
        'allowed_email_domains': cfg.allowed_email_domains or '',
        'google_client_id': cfg.google_client_id or '',
        'google_client_has_secret': bool(cfg.google_client_secret),
        'google_discovery_url': cfg.google_discovery_url or settings.SSO_GOOGLE_DISCOVERY_URL,
        'microsoft_tenant_id': cfg.microsoft_tenant_id or settings.SSO_MICROSOFT_TENANT_ID,
        'microsoft_client_id': cfg.microsoft_client_id or '',
        'microsoft_client_has_secret': bool(cfg.microsoft_client_secret),
        'microsoft_discovery_url': cfg.microsoft_discovery_url or settings.SSO_MICROSOFT_DISCOVERY_URL,
        'login_sso_caption': cfg.login_sso_caption or '',
        'redirect_uris': {
            'google': _build_external_url('sso_callback', provider='google'),
            'microsoft': _build_external_url('sso_callback', provider='microsoft'),
        },
    }

    user = get_current_user()
    _log_security_event(
        'admin_sso_config_read',
        user_id=user.id if user else None,
        ip=request.remote_addr or 'unknown',
    )
    return _success_response('SSO configuration fetched successfully.', data=data)


@app.route('/api/admin/sso-config', methods=['PUT'])
@admin_required
@csrf_protect
def update_sso_config_admin() -> Response:
    """Update SSO configuration from the admin UI.

    Performs basic validation and persists changes to the SsoConfig row.
    """
    payload = request.get_json(silent=True) or {}

    cfg = get_sso_config()
    field_errors: Dict[str, str] = {}

    # Normalize and validate enabled providers
    providers_raw = payload.get('enabled_providers', cfg.get_enabled_providers())
    if isinstance(providers_raw, str):
        providers = [p.strip().lower() for p in providers_raw.split(',') if p.strip()]
    else:
        providers = [str(p).strip().lower() for p in (providers_raw or []) if str(p).strip()]

    allowed_providers = {'google', 'microsoft'}
    invalid = [p for p in providers if p not in allowed_providers]
    if invalid:
        field_errors['enabled_providers'] = f"Unsupported providers: {', '.join(sorted(invalid))}"

    # Determine effective booleans after update
    sso_enabled = bool(payload.get('sso_enabled', cfg.sso_enabled))
    allow_local_login = bool(payload.get('allow_local_login', cfg.allow_local_login))
    allow_sso_signup = bool(payload.get('allow_sso_signup', cfg.allow_sso_signup))

    # Basic domain validation (syntax only)
    if 'allowed_email_domains' in payload:
        raw_domains = (payload.get('allowed_email_domains') or '').strip()
        if raw_domains:
            for d in [p.strip() for p in raw_domains.split(',') if p.strip()]:
                if ' ' in d or '.' not in d:
                    field_errors['allowed_email_domains'] = 'Domains must be comma-separated hostnames (e.g. example.com, corp.example.com).'
                    break

    # Validate required fields per provider when SSO is enabled
    if sso_enabled:
        # Compute post-update credential values
        google_client_id = (payload.get('google_client_id') or cfg.google_client_id or '').strip()
        google_client_secret = (payload.get('google_client_secret') or cfg.google_client_secret or '').strip()
        google_discovery_url = (payload.get('google_discovery_url') or cfg.google_discovery_url or settings.SSO_GOOGLE_DISCOVERY_URL).strip()

        microsoft_tenant_id = (payload.get('microsoft_tenant_id') or cfg.microsoft_tenant_id or settings.SSO_MICROSOFT_TENANT_ID).strip()
        microsoft_client_id = (payload.get('microsoft_client_id') or cfg.microsoft_client_id or '').strip()
        microsoft_client_secret = (payload.get('microsoft_client_secret') or cfg.microsoft_client_secret or '').strip()
        microsoft_discovery_url = (payload.get('microsoft_discovery_url') or cfg.microsoft_discovery_url or settings.SSO_MICROSOFT_DISCOVERY_URL).strip()

        if 'google' in providers:
            if not google_client_id or not google_client_secret or not google_discovery_url:
                field_errors['google'] = 'Google client ID, secret, and discovery URL are required when Google SSO is enabled.'

        if 'microsoft' in providers:
            if not microsoft_tenant_id or not microsoft_client_id or not microsoft_client_secret or not microsoft_discovery_url:
                field_errors['microsoft'] = 'Microsoft tenant ID, client ID, secret, and discovery URL are required when Microsoft SSO is enabled.'

    if field_errors:
        return _error_response('Validation failed for SSO configuration.', field_errors=field_errors, status_code=400)

    # Persist updates (only fields present in payload are applied)
    updated_cfg = update_sso_config_from_payload(
        {
            **payload,
            'enabled_providers': providers,
        },
        updated_by_user_id=get_current_user().id if get_current_user() else None,
    )

    # Re-register providers so new config is active immediately
    _register_sso_providers()

    # Return fresh effective settings
    effective = get_effective_sso_settings()
    user = get_current_user()
    _log_security_event(
        'admin_sso_config_updated',
        user_id=user.id if user else None,
        ip=request.remote_addr or 'unknown',
        enabled_providers=effective.enabled_providers,
        sso_enabled=effective.sso_enabled,
    )
    return _success_response(
        'SSO configuration updated successfully.',
        data={
            'sso_enabled': effective.sso_enabled,
            'enabled_providers': effective.enabled_providers,
            'allow_local_login': effective.allow_local_login,
            'allow_sso_signup': effective.allow_sso_signup,
            'allowed_email_domains': updated_cfg.allowed_email_domains or '',
        },
    )


@app.route('/api/auth/config', methods=['GET'])
def auth_config() -> Response:
    """Public (non-authenticated) auth configuration for the login page.

    Exposes only non-sensitive information used to show/hide SSO buttons.
    """
    effective = get_effective_sso_settings()
    return jsonify(
        {
            'success': True,
            'sso_enabled': effective.sso_enabled,
            'enabled_providers': effective.enabled_providers,
            'login_sso_caption': effective.login_sso_caption,
        }
    )


@app.route('/api/forgot-password', methods=['POST'])

def forgot_password():
    """Handle password reset requests.

    Always returns a generic success message to avoid leaking whether
    an email address exists in the system.
    """
    ip = request.remote_addr or 'unknown'

    logger.info("/api/forgot-password: Request received from IP %s", ip)

    limit_key = f"ratelimit:forgot_password_api:{ip}"
    decision = rate_limiter.check(
        limit_key,
        limit=FORGOT_PASSWORD_MAX_ATTEMPTS,
        window_seconds=FORGOT_PASSWORD_WINDOW_SECONDS,
    )
    logger.info("/api/forgot-password: Rate limit check for IP %s (allowed=%s count=%s)", ip, decision.allowed, decision.count)

    if not decision.allowed:
        logger.warning("/api/forgot-password: Rate limit exceeded for IP: %s", ip)
        _log_security_event(
            'forgot_password_rate_limited',
            ip=ip,
            channel='api',
            retry_after_seconds=decision.retry_after_seconds,
        )
        # Do not reveal that the rate limit was hit to the end user.
        return _success_response(
            'If an account with that email exists, you will receive a password reset link shortly.',
        )

    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip()

    if not email:
        return _success_response(
            'If an account with that email exists, you will receive a password reset link shortly.',
        )

    user = User.query.filter_by(email=email).first()

    if user and user.is_active:
        try:
            raw_token = secrets.token_urlsafe(32)
            # Persist the hashed token and timestamp
            user.set_reset_token(raw_token)

            # Build external URL for reset
            external_host = os.getenv('APP_EXTERNAL_HOST')
            external_scheme = os.getenv(
                'APP_EXTERNAL_SCHEME',
                'https' if session_cookie_secure else 'http',
            )
            if external_host:
                base_url = f"{external_scheme}://{external_host}"
            else:
                # request.host_url already includes scheme and host
                base_url = request.host_url.rstrip('/')

            reset_link = f"{base_url}/reset-password?token={raw_token}"

            subject = 'Reset your Planora AI password'
            text_body = (
                f"Hi {user.username},\n\n"
                "A password reset was requested for your Planora AI account. "
                f"If you made this request, click the link below to reset your password:\n\n{reset_link}\n\n"
                "If you did not request a password reset, you can safely ignore this email."
            )
            # Use format to safely inject the reset_link
            text_body = text_body.format(reset_link=reset_link)

            # Send email in background thread to avoid blocking the response
            email_thread = threading.Thread(
                target=send_email,
                args=(user.email, subject, text_body),
                daemon=True
            )
            email_thread.start()
            logger.info("/api/forgot-password: Email thread started for %s", email)
            _log_security_event(
                'password_reset_requested',
                ip=ip,
                user_id=user.id,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to process forgot-password for %s: %s", email, exc, exc_info=True)

    return _success_response(
        'If an account with that email exists, you will receive a password reset link shortly.',
    )


@app.route('/api/reset-password', methods=['POST'])
@csrf_protect
def reset_password():
    """Reset user password using a one-time token with a standardized JSON contract."""
    data = request.get_json(silent=True) or {}
    raw_token = (data.get('token') or '').strip()
    new_password = data.get('password') or ''
    confirm_password = data.get('confirm_password') or ''

    field_errors: Dict[str, str] = {}

    if not raw_token:
        field_errors['token'] = 'Reset token is required.'
    if not new_password:
        field_errors['password'] = 'Password is required.'
    if not confirm_password:
        field_errors['confirm_password'] = 'Password confirmation is required.'

    if field_errors:
        return _error_response('Validation failed.', field_errors=field_errors, status_code=400)

    if len(new_password) < 8:
        return _error_response(
            'Validation failed.',
            field_errors={'password': 'Password must be at least 8 characters long.'},
            status_code=400,
        )

    if new_password != confirm_password:
        return _error_response(
            'Validation failed.',
            field_errors={'confirm_password': 'Passwords do not match.'},
            status_code=400,
        )

    # Find user with a matching, non-expired reset token
    user = None
    try:
        # In practice there should be few users with active reset tokens
        candidates = User.query.filter(User.password_reset_token.isnot(None)).all()
        for candidate in candidates:
            if candidate.verify_reset_token(raw_token, max_age_seconds=3600):
                user = candidate
                break
    except Exception as exc:  # noqa: BLE001
        logger.error('Error verifying reset token: %s', exc, exc_info=True)
        return _error_response('Invalid or expired reset link.', status_code=400)

    if not user:
        return _error_response('Invalid or expired reset link.', status_code=400)

    try:
        user.set_password(new_password)
        user.clear_reset_token()
        _log_security_event(
            'password_reset_completed',
            user_id=user.id,
            ip=request.remote_addr or 'unknown',
        )
        logger.info('Password reset successful for user id=%s', user.id)
    except Exception as exc:  # noqa: BLE001
        logger.error('Failed to reset password for user id=%s: %s', user.id, exc, exc_info=True)
        return _error_response('Failed to reset password.', status_code=500)

    return _success_response(
        'Your password has been reset. You can now log in with your new password.',
    )


@app.route('/api/history', methods=['GET'])
@login_required
def get_history():
    """Get list of event history."""
    events = get_history_list()
    return jsonify({'success': True, 'events': events})


@app.route('/api/history/<task_id>', methods=['GET', 'DELETE'])
@login_required
@csrf_protect
def handle_history(task_id: str):
    """Get or delete event history by task ID from database."""
    if not validate_task_id(task_id):
        return jsonify({'success': False, 'error': 'Invalid task ID'}), 400

    # Get current user from session
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401

    # Query event from database - ensure it belongs to current user and tenant
    tenant_id = session.get('tenant_id')

    query = Event.query.filter_by(task_id=task_id, user_id=user_id)
    if tenant_id is not None:
        query = query.filter_by(tenant_id=tenant_id)

    event = query.first()

    if not event:
        return jsonify({'success': False, 'error': 'Event not found'}), 404

    if request.method == 'DELETE':
        try:
            db.session.delete(event)
            db.session.commit()
            logger.info(f"Deleted event {task_id} for user {user_id}")
            return jsonify({'success': True, 'message': 'History deleted successfully'})
        except Exception as e:
            db.session.rollback()
            logger.error(f"Failed to delete event {task_id}: {e}")
            return jsonify({'success': False, 'error': str(e)}), 500

    # GET request - return event details
    try:
        return jsonify({'success': True, 'data': event.to_dict(include_result=True)})
    except Exception as e:
        logger.error(f"Error reading event {task_id}: {e}")
        return jsonify({'success': False, 'error': 'Failed to load event'}), 500


@app.route('/api/event/<task_id>', methods=['GET'])
@login_required
def get_event(task_id: str):
    """Get event details for viewing history content from database."""
    if not validate_task_id(task_id):
        return jsonify({'success': False, 'error': 'Invalid task ID'}), 400

    # Get current user from session
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401

    # Query event from database - ensure it belongs to current user and tenant
    tenant_id = session.get('tenant_id')

    query = Event.query.filter_by(task_id=task_id, user_id=user_id)
    if tenant_id is not None:
        query = query.filter_by(tenant_id=tenant_id)

    event = query.first()

    if not event:
        return jsonify({'success': False, 'error': 'Event not found'}), 404

    try:
        result = event.result or ''

        # Remove triple backticks if present
        if result.startswith('```') and result.endswith('```'):
            result = result.strip('`').strip()

        # Convert markdown to HTML for display
        try:
            from src.utils.markdown_to_html import markdown_to_html
            html_result = markdown_to_html(result)
        except Exception as conv_error:
            logger.warning(f"Failed to convert markdown to HTML: {conv_error}. Using plain result.")
            html_result = result

        plan_json = event.plan_json if isinstance(event.plan_json, dict) else None
        if plan_json is None:
            synthesized_details = {
                'event_topic': event.event_topic,
                'event_description': event.event_description or '',
                'event_city': event.event_city or '',
                'tentative_date': event.tentative_date.isoformat() if event.tentative_date else '',
                'event_date_mode': event.event_date_mode or 'single',
                'event_start_date': event.event_start_date.isoformat() if event.event_start_date else None,
                'event_end_date': event.event_end_date.isoformat() if event.event_end_date else None,
                'event_date_display': event.event_date_display(),
                'expected_participants': event.expected_participants or 0,
                'budget': event.budget or 0,
                'venue_type': event.venue_type or '',
                'constraints': {},
                'planning_preferences': {'quality_mode': 'high', 'risk_tolerance': 'medium', 'style': 'detailed'},
            }
            fallback_plan = build_event_plan_v2(
                event_details=synthesized_details,
                plan_markdown=result,
                venue_data=event.get_venue_data() or {},
            )
            plan_json = event_plan_to_dict(fallback_plan)

        citations = plan_json.get('citations') if isinstance(plan_json.get('citations'), list) else []
        assumptions = plan_json.get('assumptions') if isinstance(plan_json.get('assumptions'), list) else []
        risk_register = plan_json.get('risk_register') if isinstance(plan_json.get('risk_register'), list) else []
        realtime_intelligence = plan_json.get('realtime_intelligence') if isinstance(plan_json.get('realtime_intelligence'), dict) else {}

        # Return the result and venue_data for display
        return jsonify({
            'success': True,
            'result': html_result,
            'venue_data': event.get_venue_data() or {},
            'task_id': task_id,
            'plan_json': plan_json,
            'citations': citations,
            'assumptions': assumptions,
            'risk_register': risk_register,
            'realtime_intelligence': realtime_intelligence,
            'quality_gates': event.quality_gates or {},
            'quality_score': event.quality_score,
            'revision_count': event.revision_count,
        })
    except Exception as e:
        logger.error(f"Error loading event {task_id}: {e}", exc_info=True)
        return jsonify({'success': False, 'error': f'Failed to load event: {str(e)}'}), 500


@app.route('/api/plan-event', methods=['POST'])
@login_required
@csrf_protect
def plan_event():
    """API endpoint to initiate event planning.

    Request JSON (backward compatible):
        {
            "event_topic": str,
            "event_description": str,
            "event_city": str,
            "tentative_date": str (YYYY-MM-DD)               # single date mode
            "expected_participants": int,
            "budget": int,
            "venue_type": str,
            # Optional unified date model fields:
            # "event_date_mode": "single" | "range",
            # "event_start_date": str (YYYY-MM-DD),
            # "event_end_date": str (YYYY-MM-DD)
            # Optional quality and constraint controls:
            # "planning_preferences": {"risk_tolerance": "...", "quality_mode": "...", "style": "..."},
            # "constraints": {"accessibility": "...", "must_include": [...], "must_exclude": [...]}
        }

    If ``event_date_mode`` and a valid start/end range are provided, the
    API will synthesize a ``tentative_date`` (using the start date) for
    compatibility with existing crew and task configs, and attach an
    ``event_date_display`` string used later in prompts.
    """
    try:
        # Get event details from request
        event_details = request.get_json() or {}
        if not isinstance(event_details, dict):
            raise BadRequest("Invalid JSON payload")

        # Optional model/crew configuration key from the client. We do not
        # strictly validate it here; unknown values fall back to "basic" in
        # the crew initializer.
        model_key = (event_details.get('model_key') or 'basic') if isinstance(event_details, dict) else 'basic'
        if isinstance(event_details, dict):
            event_details['model_key'] = model_key

        preferences = normalize_planning_preferences(event_details.get('planning_preferences'))
        constraints = normalize_constraints(event_details.get('constraints'))
        event_details['planning_preferences'] = _model_to_dict(preferences)
        event_details['constraints'] = _model_to_dict(constraints)

        if not event_details:
            raise BadRequest("No event details provided")

        # Enforce simple per-plan monthly quota before starting a new event.
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated'
            }), 401

        tenant_id = session.get('tenant_id')
        plan_limit_key = f"ratelimit:plan_event:{tenant_id}:{user_id}"
        plan_limit_decision = rate_limiter.check(
            plan_limit_key,
            limit=PLAN_EVENT_MAX_ATTEMPTS,
            window_seconds=PLAN_EVENT_WINDOW_SECONDS,
        )
        if not plan_limit_decision.allowed:
            _log_security_event(
                'plan_event_rate_limited',
                user_id=user_id,
                tenant_id=tenant_id,
                retry_after_seconds=plan_limit_decision.retry_after_seconds,
            )
            return _rate_limit_response(
                'Too many event planning requests. Please try again later.',
                code='plan_event_rate_limited',
                retry_after_seconds=plan_limit_decision.retry_after_seconds,
            )

        tenant = Tenant.query.get(tenant_id) if tenant_id is not None else None
        plan_name = (tenant.plan if tenant and tenant.plan else 'standard').lower()
        plan_limits = {
            'free': 5,
            'standard': 20,
            'pro': 100,
            'enterprise': None,  # treated as unlimited
        }
        monthly_event_limit = plan_limits.get(plan_name)

        if monthly_event_limit is not None:
            try:
                from_date = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                base_query = Event.query.filter_by(user_id=user_id)
                if tenant_id is not None:
                    base_query = base_query.filter_by(tenant_id=tenant_id)
                events_this_month = base_query.filter(Event.created_at >= from_date).count()
            except Exception:
                events_this_month = 0

            if events_this_month >= monthly_event_limit:
                # Hard-stop when user has reached their monthly plan quota.
                return jsonify({
                    'success': False,
                    'error': (
                        f"You have reached your monthly event limit for the {plan_name.title()} plan. "
                        "Please upgrade your plan or wait until next month to create more events."
                    ),
                    'plan': {
                        'name': plan_name,
                        'monthly_event_limit': monthly_event_limit,
                        'events_this_month': events_this_month,
                    },
                }), 403

        # Normalize and validate date fields (single date or range)
        _normalize_and_validate_event_dates(event_details)

        # Validate required non-date fields
        validate_event_details(event_details)

        # Get user_id from session before starting background thread
        # (already checked above during quota enforcement, but kept for
        # backward compatibility with any future refactors.)
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'User not authenticated'
            }), 401

        # Generate unique task ID
        task_id = str(uuid.uuid4())

        # Initialize task state in the distributed task store
        task_store.create_task(task_id, {
            'status': 'pending',
            'stage': 'queued',
            'quality_gates': {},
            'quality_score': 0.0,
            'revision_count': 0,
            'message': 'Task queued',
            'event_details': event_details,
            'created_at': datetime.now().isoformat(),
            'messages': [],
            # Capture tenant_id at request time so that the background
            # thread can persist history without needing the session
            # proxy (which is tied to request context).
            'tenant_id': session.get('tenant_id'),
            'user_id': user_id,
        })

        tenant_id = session.get('tenant_id')
        queued = background_queue.enqueue(
            'app.execute_event_planning_task',
            task_id,
            event_details,
            user_id,
            tenant_id,
            job_timeout=3600,
        )
        if not queued:
            # Local fallback for development environments without Redis/RQ.
            thread = threading.Thread(
                target=execute_event_planning_task,
                args=(task_id, event_details, user_id, tenant_id),
                daemon=True,
            )
            thread.start()
            logger.warning(
                "Background queue unavailable; using local thread fallback for task %s",
                task_id,
            )
        else:
            logger.info("Task %s: Enqueued for distributed execution", task_id)

        logger.info(f"Task {task_id}: Created for event '{event_details.get('event_topic')}'")

        return jsonify({
            'success': True,
            'task_id': task_id,
            'message': 'Event planning initiated'
        }), 202

    except ValueError as e:
        logger.warning(f"Validation error: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400
    except BadRequest as e:
        logger.warning(f"Bad request: {e}")
        return jsonify({
            'success': False,
            'error': str(e.description)
        }), 400
    except Exception as e:
        logger.error(f"Unexpected error in plan_event: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': 'An unexpected error occurred'
        }), 500


def _is_event_planner_input(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    required = {
        'event_topic',
        'event_description',
        'event_city',
        'tentative_date',
        'expected_participants',
        'budget',
        'venue_type',
    }
    return required.issubset(set(payload.keys()))


def execute_queued_run(run_public_id: str) -> None:
    """Execute one queued run; suitable for RQ worker execution."""
    with app.app_context():
        run = Run.query.filter_by(public_id=run_public_id).first()
        if not run:
            logger.warning("Worker: run %s not found", run_public_id)
            return
        if run.status not in {'queued', 'running'}:
            logger.info("Worker: run %s already in terminal state %s", run_public_id, run.status)
            return

        run.status = 'running'
        run.started_at = utcnow()
        db.session.add(run)
        db.session.commit()

        try:
            if _is_event_planner_input(run.input):
                event_details: Dict[str, Any] = dict(run.input or {})
                model_key = (event_details.get('model_key') or 'basic')
                crew, _agents, _task_defs = initialize_crew(model_key)
                markdown_plan = run_event_crew(
                    crew,
                    event_details,
                    output_format='markdown',
                )

                try:
                    venue_data = load_venue_details('venue_details.json') or {}
                except Exception as venue_exc:  # noqa: BLE001
                    logger.warning(
                        "Worker: failed to load venue details for run %s: %s",
                        run.public_id,
                        venue_exc,
                    )
                    venue_data = {}

                run.output = {
                    'kind': 'event_planner',
                    'plan_markdown': markdown_plan,
                    'event_details': event_details,
                    'venue_data': venue_data,
                }

                if run.created_by is not None:
                    existing_event = Event.query.filter_by(
                        task_id=run.public_id,
                        user_id=run.created_by,
                    ).first()
                    if existing_event is None:
                        tentative_date = None
                        if event_details.get('tentative_date'):
                            try:
                                tentative_date = datetime.strptime(
                                    event_details['tentative_date'], '%Y-%m-%d'
                                ).date()
                            except ValueError:
                                logger.warning(
                                    "Worker: invalid tentative_date %s for run %s",
                                    event_details.get('tentative_date'),
                                    run.public_id,
                                )

                        event_date_mode = event_details.get('event_date_mode')
                        start_date = None
                        end_date = None
                        if event_date_mode == 'range':
                            start_raw = event_details.get('event_start_date')
                            end_raw = event_details.get('event_end_date')
                            if start_raw and end_raw:
                                try:
                                    start_date = datetime.strptime(start_raw, '%Y-%m-%d').date()
                                    end_date = datetime.strptime(end_raw, '%Y-%m-%d').date()
                                except ValueError:
                                    logger.warning(
                                        "Worker: invalid event_start_date/event_end_date for run %s",
                                        run.public_id,
                                    )

                        event = Event(
                            task_id=run.public_id,
                            user_id=run.created_by,
                            tenant_id=run.tenant_id,
                            event_topic=event_details.get('event_topic', ''),
                            event_description=event_details.get('event_description'),
                            event_city=event_details.get('event_city'),
                            tentative_date=tentative_date,
                            expected_participants=event_details.get('expected_participants'),
                            budget=event_details.get('budget'),
                            venue_type=event_details.get('venue_type'),
                            event_date_mode=event_date_mode,
                            event_start_date=start_date,
                            event_end_date=end_date,
                            result=markdown_plan,
                        )
                        event.set_venue_data(venue_data or None)
                        db.session.add(event)

                run.status = 'completed'
                run.completed_at = utcnow()
                logger.info("Worker: completed Event Planner run %s", run.public_id)

            else:
                run.output = {
                    'echo_input': run.input or {},
                    'note': 'Run executed by placeholder engine (no domain-specific handler matched).',
                }
                run.status = 'completed'
                run.completed_at = utcnow()
                logger.info("Worker: completed generic run %s (echo mode)", run.public_id)

        except Exception as run_exc:  # noqa: BLE001
            logger.error("Worker: execution error for run %s: %s", run.public_id, run_exc, exc_info=True)
            run.status = 'failed'
            run.error = {
                'message': str(run_exc),
                'kind': 'execution_error',
            }
            run.completed_at = utcnow()
        finally:
            db.session.add(run)
            db.session.commit()


def _run_worker_loop() -> None:
    """Fallback local worker loop when distributed queue is unavailable."""
    with app.app_context():
        while True:
            try:
                pending_runs: List[Run] = (
                    Run.query
                    .filter_by(status='queued')
                    .order_by(Run.created_at.asc())
                    .limit(10)
                    .all()
                )

                if not pending_runs:
                    time.sleep(RUN_WORKER_POLL_SECONDS)
                    continue

                for run in pending_runs:
                    execute_queued_run(run.public_id)
            except Exception as exc:  # noqa: BLE001
                db.session.rollback()
                logger.error("Worker loop error: %s", exc, exc_info=True)
                time.sleep(RUN_WORKER_POLL_SECONDS)


def _start_run_worker_if_needed() -> None:
    """Start the background run worker thread once per process."""
    global _run_worker_started
    if _run_worker_started:
        return
    if background_queue.enabled:
        logger.info("Background run worker loop disabled; RQ queue is enabled")
        return
    _run_worker_started = True

    worker_thread = threading.Thread(target=_run_worker_loop, daemon=True)
    worker_thread.start()
    logger.info("Background run worker thread started")


def _normalize_and_validate_event_dates(event_details: Dict[str, Any]) -> None:
    """Normalize and validate event date fields for single or range modes.

    This function mutates ``event_details`` in-place to ensure that:
    - ``tentative_date`` is always present and valid for downstream
      consumers (crew tasks, storage), even when the caller provided a
      date range.
    - Optional unified fields (event_date_mode, event_start_date,
      event_end_date, event_date_display) are set consistently.

    Raises ``BadRequest`` on invalid or inconsistent date input.
    """
    mode = (event_details.get('event_date_mode') or 'single').strip().lower()
    if mode not in ('single', 'range'):
        mode = 'single'

    event_details['event_date_mode'] = mode

    if mode == 'range':
        start_raw = (event_details.get('event_start_date') or '').strip()
        end_raw = (event_details.get('event_end_date') or '').strip()
        if not start_raw or not end_raw:
            raise BadRequest("event_start_date and event_end_date are required when event_date_mode is 'range'")

        try:
            start_date = datetime.strptime(start_raw, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_raw, '%Y-%m-%d').date()
        except ValueError:
            raise BadRequest("Invalid date format for event_start_date or event_end_date. Use YYYY-MM-DD")

        if start_date > end_date:
            raise BadRequest("event_start_date must be on or before event_end_date")

        # For compatibility with existing configs, synthesize tentative_date
        # from the start of the window when not explicitly provided.
        if not event_details.get('tentative_date'):
            event_details['tentative_date'] = start_date.isoformat()

        event_details['event_start_date'] = start_date.isoformat()
        event_details['event_end_date'] = end_date.isoformat()
        event_details['event_date_display'] = f"between {start_date.isoformat()} and {end_date.isoformat()}"

    else:  # single-date mode
        tentative_raw = (event_details.get('tentative_date') or '').strip()
        if not tentative_raw:
            raise BadRequest("tentative_date is required when event_date_mode is 'single'")

        try:
            date_obj = datetime.strptime(tentative_raw, '%Y-%m-%d').date()
        except ValueError:
            raise BadRequest("Invalid date format for tentative_date. Use YYYY-MM-DD")

        event_details['tentative_date'] = date_obj.isoformat()
        event_details['event_start_date'] = None
        event_details['event_end_date'] = None
        event_details['event_date_display'] = date_obj.isoformat()


def _detect_mcp_search_scope(question: str) -> str | None:
    """Heuristically detect when a follow-up needs fresh venue/vendor facts.

    Returns a search_scope value suitable for PerplexityMCPVenueSearchTool
    ("venue", "catering", "equipment", or "all") or None if we should
    stay within the stored plan only.
    """
    q = question.lower()

    # Obvious venue discovery / change requests
    venue_keywords = [
        "venue",
        "location",
        "place",
        "space",
        "hall",
        "ballroom",
        "conference center",
        "hotel",
        "another venue",
        "different venue",
        "new venue",
    ]
    # Catering-specific
    catering_keywords = [
        "cater",
        "catering",
        "food",
        "menu",
        "buffet",
        "meal",
        "drinks",
        "bar service",
    ]
    # Equipment / AV
    equipment_keywords = [
        "equipment",
        "a/v",
        "av ",
        "audio",
        "sound system",
        "speakers",
        "lighting",
        "projector",
        "screen",
        "rental",
    ]

    generic_discovery = ["find", "search", "recommend", "suggest", "vendor", "provider"]

    def _contains_any(words: list[str]) -> bool:
        return any(w in q for w in words)

    # If the user is clearly asking for recommendations / discovery
    if _contains_any(generic_discovery):
        if _contains_any(venue_keywords) and not _contains_any(catering_keywords + equipment_keywords):
            return "venue"
        if _contains_any(catering_keywords) and not _contains_any(venue_keywords + equipment_keywords):
            return "catering"
        if _contains_any(equipment_keywords) and not _contains_any(venue_keywords + catering_keywords):
            return "equipment"
        # Mixed or generic vendor discovery
        return "all"

    # Direct domain mention without explicit "find/search" still counts
    if _contains_any(venue_keywords):
        return "venue"
    if _contains_any(catering_keywords):
        return "catering"
    if _contains_any(equipment_keywords):
        return "equipment"

    # Simple fact-checking around prices / realism in this domain
    fact_keywords = [
        "realistic",
        "current price",
        "market rate",
        "average cost",
        "too expensive",
        "too cheap",
    ]
    if _contains_any(fact_keywords) and (
        _contains_any(venue_keywords)
        or _contains_any(catering_keywords)
        or _contains_any(equipment_keywords)
    ):
        return "all"

    return None


def _shape_follow_up_question(question: str, mode: str) -> str:
    """Wrap follow-up prompt with mode-specific grounded instructions."""
    mode_norm = (mode or 'explain').strip().lower()
    if mode_norm == 're-optimize-budget':
        return (
            "Mode: re-optimize-budget.\n"
            "Task: adjust only budget-related allocations and tradeoffs.\n"
            "Constraints: keep all non-budget sections unchanged unless directly impacted by budget changes.\n"
            "Do not invent new vendors or prices that are not grounded in the existing plan context.\n\n"
            f"Question: {question}"
        )
    if mode_norm == 'risk-review':
        return (
            "Mode: risk-review.\n"
            "Task: analyze and improve risk register, mitigation actions, and contingency sequencing.\n"
            "Constraints: stay grounded in existing event details and vendor assumptions.\n"
            "Do not introduce unverified external facts.\n\n"
            f"Question: {question}"
        )
    return (
        "Mode: explain.\n"
        "Task: clarify and explain the existing plan for the requested audience.\n"
        "Constraints: stay grounded in the provided plan and do not fabricate missing facts.\n\n"
        f"Question: {question}"
    )


@app.route('/api/follow-up/<task_id>', methods=['POST'])
@login_required
@csrf_protect
def follow_up(task_id: str):
    """Handle follow-up questions about an existing event plan.

    The answer is generated using the stored markdown plan and venue data
    without re-running the full crew. Responses are streamed back over the
    existing SSE channel via add_stream_message.
    """
    if not validate_task_id(task_id):
        return jsonify({'success': False, 'error': 'Invalid task ID'}), 400

    # Ensure user is authenticated and owns the event
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401
    tenant_id = session.get('tenant_id')

    limit_key = f"ratelimit:follow_up:{tenant_id}:{user_id}"
    follow_up_limit = rate_limiter.check(
        limit_key,
        limit=FOLLOW_UP_MAX_ATTEMPTS,
        window_seconds=FOLLOW_UP_WINDOW_SECONDS,
    )
    if not follow_up_limit.allowed:
        _log_security_event(
            'follow_up_rate_limited',
            user_id=user_id,
            tenant_id=tenant_id,
            retry_after_seconds=follow_up_limit.retry_after_seconds,
        )
        return _rate_limit_response(
            'Too many follow-up requests. Please try again later.',
            code='follow_up_rate_limited',
            retry_after_seconds=follow_up_limit.retry_after_seconds,
        )

    data = request.get_json() or {}
    question = (data.get('question') or '').strip()
    mode = (data.get('mode') or 'explain').strip().lower()
    allowed_modes = {'explain', 're-optimize-budget', 'risk-review'}
    if mode not in allowed_modes:
        return jsonify({'success': False, 'error': 'Invalid mode'}), 400

    if not question:
        return jsonify({'success': False, 'error': 'Question is required'}), 400
    shaped_question = _shape_follow_up_question(question, mode)

    # Ensure we have a completed task and base context
    event_for_hydration: Event | None = None
    task_info = task_store.get_task(task_id)
    if task_info is None:
        # Try to hydrate from DB
        query = Event.query.filter_by(task_id=task_id, user_id=user_id)
        if tenant_id is not None:
            query = query.filter_by(tenant_id=tenant_id)
        event_for_hydration = query.first()
        if not event_for_hydration:
            return jsonify({'success': False, 'error': 'Event not found'}), 404

        task_info = {
            'status': 'completed',
            'message': 'Event planning completed successfully!',
            'result': event_for_hydration.result or '',
            'venue_data': event_for_hydration.get_venue_data() or {},
            'plan_json': event_for_hydration.plan_json or {},
            'quality_gates': event_for_hydration.quality_gates or {},
            'quality_score': event_for_hydration.quality_score or 0.0,
            'revision_count': event_for_hydration.revision_count or 0,
            'messages': [],
            'user_id': user_id,
            'tenant_id': tenant_id,
            'event_details': {
                'event_topic': event_for_hydration.event_topic,
                'event_description': event_for_hydration.event_description or '',
                'event_city': event_for_hydration.event_city or '',
                'tentative_date': event_for_hydration.tentative_date.isoformat()
                if event_for_hydration.tentative_date
                else '',
                'event_date_mode': event_for_hydration.event_date_mode,
                'event_start_date': event_for_hydration.event_start_date.isoformat()
                if event_for_hydration.event_start_date
                else None,
                'event_end_date': event_for_hydration.event_end_date.isoformat()
                if event_for_hydration.event_end_date
                else None,
                'event_date_display': event_for_hydration.event_date_display(),
                'expected_participants': event_for_hydration.expected_participants or 0,
                'budget': event_for_hydration.budget or 0,
                'venue_type': event_for_hydration.venue_type or '',
            },
        }
        task_store.create_task(task_id, task_info)

    if task_info.get('status') not in {'completed', 'needs_revision'}:
        return jsonify({
            'success': False,
            'error': 'Initial event planning is not completed yet',
        }), 409

    # Append user turn to in-memory conversation
    history_raw = task_info.setdefault('conversation', [])
    history: list[ConversationTurn] = []
    for turn in history_raw:
        try:
            history.append(ConversationTurn(role=turn['role'], content=turn['content']))
        except Exception:
            continue

    history_raw.append({'role': 'user', 'content': question, 'timestamp': datetime.now().isoformat()})
    task_store.update_task(task_id, {'conversation': history_raw})

    # Initial status message for the stream
    add_stream_message(task_id, '💬 Considering your follow-up question...', 'status')

    try:
        markdown_result = task_info.get('result') or ''
        venue_data = task_info.get('venue_data') or {}
        event_details = task_info.get('event_details') or {}

        # Decide whether this question needs fresh venue/vendor facts via MCP
        scope = None
        # Honor the same MCP toggle convention as Agents
        env_use_mcp = os.getenv('USE_PERPLEXITY_MCP')
        use_mcp = env_use_mcp and env_use_mcp.lower() in ("1", "true", "yes", "on")
        if use_mcp:
            scope = _detect_mcp_search_scope(shaped_question)

        # Decide answer generation strategy. For now, multi-variant responses
        # are only generated via the OpenAI follow-up helper; the Perplexity MCP
        # path continues to return a single factual variant which we wrap into a
        # one-element variants list for consistent JSON structure.
        variant_answers: list[VariantAnswer]

        if use_mcp and scope:
            # Log that we are using Perplexity MCP for this follow-up
            logger.info("Task %s follow-up using Perplexity MCP with scope '%s'", task_id, scope)
            try:
                mcp_tool = PerplexityMCPVenueSearchTool()
                mcp_input = {
                    'event_city': event_details.get('event_city') or '',
                    'event_topic': event_details.get('event_topic') or '',
                    'venue_type': event_details.get('venue_type') or '',
                    'budget': event_details.get('budget') or 0,
                    'tentative_date': event_details.get('tentative_date') or '',
                    'expected_participants': event_details.get('expected_participants') or 0,
                    'search_scope': scope,
                    'max_results': 5,
                }
                mcp_result = mcp_tool._run(**mcp_input) or ""
                # Treat the MCP output as a single "direct" variant so the
                # frontend can still render it via the same multi-variant UI.
                variant_answers = [
                    VariantAnswer(
                        id="variant_mcp",
                        label="Option 1 – MCP factual answer",
                        description=(
                            "Direct answer based on Perplexity MCP venue/vendor search "
                            "results."
                        ),
                        markdown=str(mcp_result).strip(),
                    )
                ]
            except Exception as mcp_exc:  # noqa: BLE001
                logger.warning(
                    "Perplexity MCP follow-up failed for task %s: %s. Falling back to plan-only answer.",
                    task_id,
                    mcp_exc,
                )
                variant_answers = generate_multi_variant_follow_up_answers(
                    event_markdown=markdown_result,
                    venue_data=venue_data,
                    question=shaped_question,
                    history=history,
                    event_details=event_details,
                )
        else:
            # Log that we are using only the stored plan/venue context
            logger.info("Task %s follow-up answering from stored plan context only", task_id)
            variant_answers = generate_multi_variant_follow_up_answers(
                event_markdown=markdown_result,
                venue_data=venue_data,
                question=shaped_question,
                history=history,
                event_details=event_details,
            )

        if not variant_answers:
            raise RuntimeError("Expected at least one follow-up answer variant, got none")

        # Convert each variant to HTML and stream as grouped content via SSE
        from src.utils.markdown_to_html import markdown_to_html

        variant_payloads = []
        for answer in variant_answers:
            html = markdown_to_html(answer.markdown)
            variant_payloads.append(
                {
                    'id': answer.id,
                    'label': answer.label,
                    'description': answer.description,
                    'answer_markdown': answer.markdown,
                    'answer_html': html,
                }
            )

        # Stream a simple grouped HTML view for any open SSE listeners. The
        # frontend currently fetches JSON for follow-ups, but streaming keeps
        # CLI and future UIs consistent.
        import re as _re

        for payload in variant_payloads:
            header_html = f"<h3>{payload['label']}</h3>"  # safe: generated text
            add_stream_message(task_id, header_html, 'content')

            html_result = payload['answer_html']
            pattern = r'(<h[123]>.*?</h[123]>|<p>.*?</p>|<ul>.*?</ul>)'
            blocks = _re.findall(html_result, pattern, _re.DOTALL)

            if blocks:
                for block in blocks:
                    if block.strip():
                        add_stream_message(task_id, block, 'content')
            else:
                add_stream_message(task_id, html_result, 'content')

        add_stream_message(task_id, '✅ Follow-up answer completed.', 'status')

        # Append assistant answer(s) to conversation history (store markdown)
        for answer in variant_answers:
            history_raw.append(
                {
                    'role': 'assistant',
                    'content': answer.markdown,
                    'timestamp': datetime.now().isoformat(),
                }
            )
        task_store.update_task(task_id, {'conversation': history_raw})

        # Return the multi-variant payload as JSON so non-SSE clients (and the
        # frontend) can render the follow-up response directly.
        primary = variant_payloads[0]
        grounding_score = compute_grounding_score(
            primary.get('answer_markdown') or '',
            plan_json=task_info.get('plan_json') if isinstance(task_info.get('plan_json'), dict) else None,
            event_details=event_details if isinstance(event_details, dict) else None,
        )
        return jsonify(
            {
                'success': True,
                # Backwards-compatible top-level fields for existing clients
                'answer_markdown': primary['answer_markdown'],
                'answer_html': primary['answer_html'],
                # New structured variants array for multi-option UIs
                'variants': variant_payloads,
                'status': 'completed',
                'mode': mode,
                'grounding_score': grounding_score,
                'message': 'Follow-up answer completed.',
            }
        )

    except Exception as e:  # noqa: BLE001
        logger.error("Follow-up generation failed for task %s: %s", task_id, e, exc_info=True)
        add_stream_message(task_id, f"❌ Error during follow-up: {e}", 'status')
        return jsonify({'success': False, 'error': 'Failed to generate follow-up answer'}), 500


@app.route('/api/status/<task_id>', methods=['GET'])
@login_required
def get_status(task_id: str):
    """
    Get the status of an event planning task.

    Args:
        task_id: Unique task identifier

    Returns:
        JSON with task status, stage telemetry, quality gates, and result.
    """
    if not validate_task_id(task_id):
        return jsonify({
            'success': False,
            'error': 'Invalid task ID'
        }), 400

    user_id = session.get('user_id')
    tenant_id = session.get('tenant_id')
    task_info = task_store.get_task(task_id)
    if task_info is None:
        event_query = Event.query.filter_by(task_id=task_id, user_id=user_id)
        if tenant_id is not None:
            event_query = event_query.filter_by(tenant_id=tenant_id)
        event = event_query.first()
        if not event:
            return jsonify({
                'success': False,
                'error': 'Task not found'
            }), 404
        task_info = {
            'status': 'completed',
            'stage': event.last_stage or 'stage_f_final_compose',
            'message': 'Event planning completed successfully!',
            'result': event.result or '',
            'venue_data': event.get_venue_data() or {},
            'plan_json': event.plan_json or {},
            'realtime_intelligence': (
                (event.plan_json or {}).get('realtime_intelligence')
                if isinstance(event.plan_json, dict)
                else {}
            ) or {},
            'quality_gates': event.quality_gates or {},
            'quality_score': event.quality_score or 0.0,
            'revision_count': event.revision_count or 0,
        }
    elif task_info.get('user_id') not in (None, user_id):
        return jsonify({'success': False, 'error': 'Task not found'}), 404
    elif tenant_id is not None and task_info.get('tenant_id') not in (None, tenant_id):
        return jsonify({'success': False, 'error': 'Task not found'}), 404

    status = task_info['status']

    response = {
        'success': True,
        'task_id': task_id,
        'status': status,
        'stage': task_info.get('stage'),
        'quality_gates': task_info.get('quality_gates') or {},
        'quality_score': task_info.get('quality_score', 0.0),
        'revision_count': int(task_info.get('revision_count') or 0),
        'realtime_intelligence': task_info.get('realtime_intelligence') or {},
        'message': task_info.get('message', '')
    }

    if status in {'completed', 'needs_revision'}:
        response['result'] = task_info.get('result', '')
        response['venue_data'] = task_info.get('venue_data')
        response['plan_json'] = task_info.get('plan_json') or {}
        response['output_file'] = task_info.get('output_file')
    elif status == 'failed':
        response['error'] = task_info.get('error', 'Unknown error')

    return jsonify(response)

@app.route('/api/download/<task_id>', methods=['GET'])
@login_required
def download_result(task_id: str):
    """Download the event plan in specified format (md, docx, or pdf).

    This works for both in-memory tasks (recent runs) and historical events
    stored in the database. If a requested file does not yet exist on disk,
    it is generated on demand from the stored markdown plan.
    """
    if not validate_task_id(task_id):
        return jsonify({'error': 'Invalid task ID'}), 400

    # Determine requested format from query parameter, default to 'docx'
    file_format = request.args.get('format', 'docx').lower()
    if file_format not in ['docx']:
        return jsonify({'error': 'Invalid format. Only docx is supported'}), 400

    # Ensure user is authenticated and owns the event when loading from DB
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'User not authenticated'}), 401

    markdown_result: str | None = None
    venue_data: dict[str, Any] | None = None
    generated_files: dict[str, str] = {}

    tenant_id = session.get('tenant_id')

    task_info = task_store.get_task(task_id)
    if task_info is not None and task_info.get('user_id') in (None, user_id) and task_info.get('tenant_id') in (None, tenant_id):
        if task_info.get('status') not in {'completed', 'needs_revision'}:
            return jsonify({'error': 'Task not completed yet'}), 400

        markdown_result = task_info.get('result') or ''
        venue_data = task_info.get('venue_data') or {}
        generated_files = task_info.get('generated_files', {}) or {}
    else:
        # Fallback: hydrate from database for historical events
        query = Event.query.filter_by(task_id=task_id, user_id=user_id)
        if tenant_id is not None:
            query = query.filter_by(tenant_id=tenant_id)
        event = query.first()
        if not event:
            return jsonify({'error': 'Task not found'}), 404

        markdown_result = event.result or ''
        venue_data = event.get_venue_data() or {}

    if not markdown_result:
        return jsonify({'error': 'No stored event plan found for this task'}), 404

    # If we already have a generated file path and it exists, use it.
    output_file = generated_files.get(file_format)

    # Otherwise, generate the requested format on demand from markdown
    if not output_file or not os.path.exists(output_file):
        base_filename = f"event_plan_{task_id}"
        try:
            new_files = generate_documents(
                content=markdown_result,
                base_filename=base_filename,
                formats=[file_format],
                venue_data=venue_data,
            )
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to generate %s for task %s: %s", file_format, task_id, e, exc_info=True)
            return jsonify({'error': f'Failed to generate {file_format.upper()} file'}), 500

        output_file = new_files.get(file_format)
        if not output_file or not os.path.exists(output_file):
            return jsonify({'error': f'{file_format.upper()} file not found'}), 404

        if task_info is not None:
            merged_files = dict(generated_files)
            merged_files.update(new_files)
            task_store.update_task(task_id, {'generated_files': merged_files})

    directory = os.path.dirname(output_file)
    filename = os.path.basename(output_file)

    # Set appropriate download name and mimetype (only DOCX is exposed)
    download_names = {
        'docx': 'event_plan.docx',
    }

    mimetypes = {
        'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    }

    return send_from_directory(
        directory,
        filename,
        as_attachment=True,
        download_name=download_names[file_format],
        mimetype=mimetypes[file_format]
    )


@app.route('/api/stream/<task_id>')
@login_required
def stream_updates(task_id: str):
    """
    Server-Sent Events endpoint for streaming task updates.

    Args:
        task_id: Unique task identifier

    Returns:
        SSE stream of task messages
    """
    if not validate_task_id(task_id):
        return Response(
            "data: " + json.dumps({'error': 'Invalid task ID'}) + "\n\n",
            mimetype='text/event-stream'
        )

    def generate():
        user_id = session.get('user_id')
        tenant_id = session.get('tenant_id')
        task_info = task_store.get_task(task_id)
        if task_info is None:
            yield f"data: {json.dumps({'error': 'Task not found'})}\\n\\n"
            return
        if task_info.get('user_id') not in (None, user_id):
            yield f"data: {json.dumps({'error': 'Task not found'})}\\n\\n"
            return
        if tenant_id is not None and task_info.get('tenant_id') not in (None, tenant_id):
            yield f"data: {json.dumps({'error': 'Task not found'})}\\n\\n"
            return

        last_index = 0
        while True:
            current = task_store.get_task(task_id)
            if current is None:
                yield f"data: {json.dumps({'error': 'Task not found'})}\n\n"
                break
            if current.get('user_id') not in (None, user_id):
                yield f"data: {json.dumps({'error': 'Task not found'})}\n\n"
                break
            if tenant_id is not None and current.get('tenant_id') not in (None, tenant_id):
                yield f"data: {json.dumps({'error': 'Task not found'})}\n\n"
                break

            new_messages = task_store.get_messages_since(task_id, last_index)
            for msg in new_messages:
                yield f"data: {json.dumps(msg)}\n\n"

            last_index += len(new_messages)

            status = current.get('status')
            if status == 'completed':
                yield f"data: {json.dumps({'type': 'complete', 'task_id': task_id})}\n\n"
                break
            if status == 'needs_revision':
                yield f"data: {json.dumps({'type': 'needs_revision', 'task_id': task_id, 'quality_gates': current.get('quality_gates') or {}, 'quality_score': current.get('quality_score', 0.0)})}\n\n"
                break
            if status == 'failed':
                yield f"data: {json.dumps({'type': 'error', 'content': current.get('error', 'Unknown error')})}\n\n"
                break

            time.sleep(0.5)

    return Response(stream_with_context(generate()), mimetype='text/event-stream')


@app.after_request
def apply_security_headers(response: Response) -> Response:
    """Apply standard security headers to all responses.

    HSTS is only enabled when FLASK_ENV is set to 'production' to avoid
    interfering with local HTTP development.
    """
    csp = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self'"
    )
    response.headers.setdefault('Content-Security-Policy', csp)
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    # Modern browsers ignore this in favour of CSP; keep explicit for clarity
    response.headers.setdefault('X-XSS-Protection', '0')

    if FLASK_ENV == 'production':
        # 180 days HSTS with subdomains; adjust to your deployment needs.
        response.headers.setdefault(
            'Strict-Transport-Security',
            'max-age=15552000; includeSubDomains'
        )

    return response


@app.route('/api/csrf-token', methods=['GET'])
def csrf_token_endpoint():
    """Return a CSRF token for this session for use with JSON fetch calls.

    The token is returned in both the JSON body and an ``X-CSRF-Token``
    response header so that frontend code (including non-form JS fetch
    calls) can reliably read it. We also mark the response as ``no-store``
    to avoid any caching issues.
    """
    token = _get_csrf_token()

    response = jsonify({
        'success': True,
        'csrf_token': token,
    })

    # Expose the token in a response header for clients that prefer to read
    # it from headers instead of the JSON body.
    response.headers['X-CSRF-Token'] = token
    # Prevent intermediaries/browsers from caching this per-session value.
    response.headers['Cache-Control'] = 'no-store'

    return response


# Start the generic run worker when the module is imported.
_start_run_worker_if_needed()


@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint."""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat()
    })


if __name__ == '__main__':
    # Create Result directory if it doesn't exist
    os.makedirs('Result', exist_ok=True)

    logger.info("=" * 60)
    logger.info("EVENT PLANNER WEB APPLICATION - STARTING")
    logger.info("=" * 60)

    # Run Flask app with safe defaults; override via environment variables
    debug = os.getenv('FLASK_DEBUG', 'false').lower() == 'true'
    host = os.getenv('FLASK_HOST', '127.0.0.1')
    port = int(os.getenv('FLASK_PORT', '5000'))

    app.run(debug=debug, host=host, port=port, threaded=True)
