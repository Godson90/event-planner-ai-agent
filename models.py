"""
Database models for CrewAI Event Planner.
"""
from datetime import datetime, timedelta, timezone
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
import json


def utcnow() -> datetime:
    """Return a timezone-aware UTC datetime.

    Python's ``datetime.utcnow`` is deprecated; this helper centralizes the
    recommended ``datetime.now(timezone.utc)`` usage.
    """
    return datetime.now(timezone.utc)


db = SQLAlchemy()


class User(db.Model):
    """User model for authentication and profile management."""
    
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    # Simple admin flag for protecting privileged endpoints (e.g., settings UI)
    is_admin = db.Column(db.Boolean, default=False, nullable=False, index=True)
    last_login = db.Column(db.DateTime, nullable=True)

    # Password reset support
    password_reset_token = db.Column(db.String(255), nullable=True, index=True)
    password_reset_sent_at = db.Column(db.DateTime, nullable=True)

    # SSO-related flags
    primary_email_verified = db.Column(db.Boolean, nullable=False, default=False)
    sso_only = db.Column(db.Boolean, nullable=False, default=False)
    
    # Relationship to events
    events = db.relationship('Event', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    # Relationship to external identities
    identities = db.relationship('UserIdentity', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    # Relationship to tenant memberships (organizations/workspaces)
    tenant_memberships = db.relationship(
        'TenantMembership',
        backref='user',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )
    
    def set_password(self, password):
        """Hash and set the user's password."""
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        """Verify the password against the stored hash."""
        return check_password_hash(self.password_hash, password)
    
    def update_last_login(self):
        """Update the last login timestamp."""
        self.last_login = utcnow()
        db.session.commit()

    # Password reset helpers
    def set_reset_token(self, raw_token: str) -> None:
        """Hash and store a password reset token with current timestamp."""
        self.password_reset_token = generate_password_hash(raw_token)
        self.password_reset_sent_at = utcnow()
        db.session.commit()

    def verify_reset_token(self, raw_token: str, max_age_seconds: int = 3600) -> bool:
        """Verify that a reset token matches and is not expired."""
        if not self.password_reset_token or not self.password_reset_sent_at:
            return False
        age = (utcnow() - self.password_reset_sent_at).total_seconds()
        if age > max_age_seconds:
            return False
        return check_password_hash(self.password_reset_token, raw_token)

    def clear_reset_token(self) -> None:
        """Clear any stored reset token and timestamp."""
        self.password_reset_token = None
        self.password_reset_sent_at = None
        db.session.commit()
    
    def to_dict(self, include_email=True):
        """Convert user to dictionary for JSON serialization."""
        data = {
            'id': self.id,
            'username': self.username,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_login': self.last_login.isoformat() if self.last_login else None,
        }
        if include_email:
            data['email'] = self.email
        return data
    
    def __repr__(self):
        return f'<User {self.username}>'


class Event(db.Model):
    """Event model for storing event planning history.

    The unified event date model supports either a single concrete date or a
    flexible date range. For backward compatibility, ``tentative_date``
    continues to store the primary event date, while the new fields capture
    richer semantics when available.
    """
    
    __tablename__ = 'events'
    
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.String(36), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    # Owning tenant/organization for this event; nullable for legacy rows
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=True, index=True)
    
    # Event details
    event_topic = db.Column(db.String(200), nullable=False)
    event_description = db.Column(db.Text)
    event_city = db.Column(db.String(100))
    # Primary event date used historically and for single-date events
    tentative_date = db.Column(db.Date)
    expected_participants = db.Column(db.Integer)
    budget = db.Column(db.Integer)
    venue_type = db.Column(db.String(100))
    # Unified date model (optional)
    # "single" or "range"; None means legacy single-date semantics.
    event_date_mode = db.Column(db.String(16))
    event_start_date = db.Column(db.Date)
    event_end_date = db.Column(db.Date)
    
    # Results
    result = db.Column(db.Text)  # Markdown content
    venue_data = db.Column(db.Text)  # JSON blob
    # Structured EventPlanV2 payload and quality metadata
    plan_json = db.Column(db.JSON, nullable=True)
    quality_gates = db.Column(db.JSON, nullable=True)
    quality_score = db.Column(db.Float, nullable=True)
    revision_count = db.Column(db.Integer, nullable=False, default=0)
    last_stage = db.Column(db.String(64), nullable=True)
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    
    def __init__(self, **kwargs):
        """Initialize event with automatic expiration date."""
        super(Event, self).__init__(**kwargs)
        if not self.expires_at:
            self.expires_at = utcnow() + timedelta(days=30)
    
    def set_venue_data(self, venue_dict):
        """Store venue data as JSON string."""
        if venue_dict:
            self.venue_data = json.dumps(venue_dict)
        else:
            self.venue_data = None
    
    def get_venue_data(self):
        """Retrieve venue data as dictionary."""
        if self.venue_data:
            try:
                return json.loads(self.venue_data)
            except json.JSONDecodeError:
                return None
        return None

    def event_date_display(self) -> str | None:
        """Return a human-readable summary of the event date or range.

        This mirrors the semantics used in prompts, e.g.:
        - "2025-09-20" for single-date events
        - "between 2025-09-20 and 2025-09-22" for ranges
        """
        # Prefer explicit unified fields when present.
        if self.event_date_mode == 'range' and self.event_start_date and self.event_end_date:
            return f"between {self.event_start_date.isoformat()} and {self.event_end_date.isoformat()}"
        # Fallback to tentative_date / single-date semantics.
        if self.tentative_date:
            return self.tentative_date.isoformat()
        return None
    
    def to_dict(self, include_result: bool = False) -> dict:
        """Convert event to dictionary for JSON serialization."""
        data = {
            'id': self.id,
            'task_id': self.task_id,
            'event_topic': self.event_topic,
            'event_description': self.event_description,
            'event_city': self.event_city,
            'tentative_date': self.tentative_date.isoformat() if self.tentative_date else None,
            'event_date_mode': self.event_date_mode,
            'event_start_date': self.event_start_date.isoformat() if self.event_start_date else None,
            'event_end_date': self.event_end_date.isoformat() if self.event_end_date else None,
            'event_date_display': self.event_date_display(),
            'expected_participants': self.expected_participants,
            'budget': self.budget,
            'venue_type': self.venue_type,
            'quality_score': self.quality_score,
            'revision_count': self.revision_count,
            'last_stage': self.last_stage,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
        }
        
        if include_result:
            data['result'] = self.result
            data['venue_data'] = self.get_venue_data()
            data['plan_json'] = self.plan_json or {}
            data['quality_gates'] = self.quality_gates or {}
        
        return data
    
    def __repr__(self):
        return f'<Event {self.task_id}: {self.event_topic}>'



class Tenant(db.Model):
    """Tenant / organization in the multi-tenant SaaS platform.

    This represents a logical customer organization or workspace. Users can
    belong to one or more tenants via TenantMembership records.
    """

    __tablename__ = 'tenants'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    slug = db.Column(db.String(255), unique=True, nullable=False, index=True)
    region = db.Column(db.String(32), nullable=True, index=True)
    plan = db.Column(db.String(32), nullable=False, default='standard', index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    memberships = db.relationship(
        'TenantMembership',
        backref='tenant',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )

    def __repr__(self):  # pragma: no cover - simple repr
        return f'<Tenant {self.slug}>'


class TenantMembership(db.Model):
    """Join table between users and tenants with role-based access.

    A user can belong to multiple tenants with different roles. The "role"
    field will be used to implement RBAC semantics such as Org Admin,
    Event Manager, Contributor, or Viewer.
    """

    __tablename__ = 'tenant_memberships'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'tenant_id', name='uq_tenant_memberships_user_tenant'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    role = db.Column(db.String(32), nullable=False, default='viewer', index=True)
    is_default = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    last_accessed_at = db.Column(db.DateTime, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f'<TenantMembership user_id={self.user_id} tenant_id={self.tenant_id} role={self.role}>'


class BlogPost(db.Model):
    __tablename__ = "blog_posts"
    """Blog post model for public Planora AI articles."""

    __tablename__ = 'blog_posts'

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(255), unique=True, nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False)
    summary = db.Column(db.String(512))
    content_markdown = db.Column(db.Text, nullable=False)
    published_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    is_published = db.Column(db.Boolean, default=True, nullable=False, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "slug": self.slug,
            "title": self.title,
            "summary": self.summary,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "is_published": self.is_published,
        }

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<BlogPost {self.slug}>"


class UserIdentity(db.Model):
    """Link external IdP identities (SSO) to local users.

    Each row represents a single external identity, identified by the
    combination of `provider` (e.g. "google", "azuread") and `subject`
    (the IdP's unique user identifier, typically the OIDC `sub` claim).
    """

    __tablename__ = 'user_identities'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    provider = db.Column(db.String(64), nullable=False)
    subject = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    last_login = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.UniqueConstraint('provider', 'subject', name='uq_user_identities_provider_subject'),
    )

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f'<UserIdentity {self.provider}:{self.subject} -> user_id={self.user_id}>'


class SsoConfig(db.Model):
    """Persisted Single Sign-On configuration for the application.

    This table is expected to contain a single row that drives runtime SSO
    behavior and is editable from the admin "Settings → SSO" UI.
    """

    __tablename__ = 'sso_config'

    id = db.Column(db.Integer, primary_key=True)

    # Global SSO settings
    sso_enabled = db.Column(db.Boolean, nullable=False, default=False)
    enabled_providers_raw = db.Column(
        db.Text,
        nullable=False,
        default='[]',  # JSON-encoded list like ["google", "microsoft"]
    )
    allow_local_login = db.Column(db.Boolean, nullable=False, default=True)
    allow_sso_signup = db.Column(db.Boolean, nullable=False, default=True)
    # Comma-separated domain list; parsing/validation is handled in service layer.
    allowed_email_domains = db.Column(db.Text, nullable=True)

    # Google OIDC
    google_client_id = db.Column(db.String(255), nullable=True)
    google_client_secret = db.Column(db.String(255), nullable=True)
    google_discovery_url = db.Column(db.String(512), nullable=True)

    # Microsoft Entra ID (Azure AD) OIDC
    microsoft_tenant_id = db.Column(db.String(128), nullable=True)
    microsoft_client_id = db.Column(db.String(255), nullable=True)
    microsoft_client_secret = db.Column(db.String(255), nullable=True)
    microsoft_discovery_url = db.Column(db.String(512), nullable=True)

    # UX / display
    login_sso_caption = db.Column(db.Text, nullable=True)

    # Audit fields
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    updated_by_user = db.relationship('User', foreign_keys=[updated_by_user_id])

    def get_enabled_providers(self) -> list[str]:
        """Return enabled providers as a list from the JSON-encoded column."""
        try:
            raw = self.enabled_providers_raw or '[]'
            value = json.loads(raw)
            if isinstance(value, list):
                return [str(p).strip().lower() for p in value if str(p).strip()]
        except Exception:
            pass
        return []

    def set_enabled_providers(self, providers: list[str]) -> None:
        """Persist enabled providers list as JSON in the raw column."""
        normalized = [str(p).strip().lower() for p in (providers or []) if str(p).strip()]
        self.enabled_providers_raw = json.dumps(normalized)

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<SsoConfig enabled={self.sso_enabled} providers={self.get_enabled_providers()}>"


class Crew(db.Model):
    """Crew model representing a reusable group of agents per tenant."""

    __tablename__ = 'crews'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    tags = db.Column(db.Text, nullable=True)  # simple comma-separated tags for now
    default_model = db.Column(db.String(255), nullable=True)
    visibility = db.Column(db.String(32), nullable=False, default='private', index=True)
    settings = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    agents = db.relationship(
        'CrewAgent',
        backref='crew',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )
    workflows = db.relationship(
        'Workflow',
        backref='crew',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )

    def tags_list(self) -> list[str]:
        if not self.tags:
            return []
        return [t.strip() for t in self.tags.split(',') if t.strip()]

    def set_tags_from_list(self, tags: list[str]) -> None:
        self.tags = ','.join(sorted({t.strip() for t in (tags or []) if t.strip()}))

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'name': self.name,
            'description': self.description,
            'tags': self.tags_list(),
            'default_model': self.default_model,
            'visibility': self.visibility,
            'settings': self.settings or {},
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<Crew id={self.id} name={self.name!r}>"


class CrewAgent(db.Model):
    """Agent definition bound to a Crew.

    Agents are defined per crew so different crews can reuse similar roles with
    different prompts, tools, or model settings.
    """

    __tablename__ = 'crew_agents'
    __table_args__ = (
        db.UniqueConstraint('crew_id', 'agent_key', name='uq_crew_agents_crew_agent_key'),
    )

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    crew_id = db.Column(db.Integer, db.ForeignKey('crews.id'), nullable=False, index=True)
    agent_key = db.Column(db.String(128), nullable=False)  # stable identifier within crew
    name = db.Column(db.String(255), nullable=False)
    role = db.Column(db.Text, nullable=False)
    system_prompt = db.Column(db.Text, nullable=False)
    model = db.Column(db.String(255), nullable=True)
    temperature = db.Column(db.Float, nullable=True)
    tools = db.Column(db.JSON, nullable=True)  # list of tool keys
    config = db.Column(db.JSON, nullable=True)  # arbitrary extra config
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {
            'id': self.agent_key,
            'name': self.name,
            'role': self.role,
            'system_prompt': self.system_prompt,
            'model': self.model,
            'temperature': self.temperature,
            'tools': self.tools or [],
            'config': self.config or {},
        }

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<CrewAgent crew_id={self.crew_id} agent_key={self.agent_key!r}>"


class Workflow(db.Model):
    """Workflow definition (DAG) bound to a Crew."""

    __tablename__ = 'workflows'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    crew_id = db.Column(db.Integer, db.ForeignKey('crews.id'), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=False)
    slug = db.Column(db.String(255), nullable=False, index=True)
    description = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(32), nullable=False, default='draft', index=True)
    current_version = db.Column(db.Integer, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    versions = db.relationship(
        'WorkflowVersion',
        backref='workflow',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )
    runs = db.relationship(
        'Run',
        backref='workflow',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )

    def to_dict(self, include_graph: bool = True) -> dict:
        latest_version: WorkflowVersion | None = None
        if self.current_version is not None:
            latest_version = (
                self.versions.filter_by(version=self.current_version).first()
            )
        base: dict = {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'crew_id': self.crew_id,
            'name': self.name,
            'slug': self.slug,
            'description': self.description,
            'status': self.status,
            'version': self.current_version,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_graph and latest_version is not None:
            base['nodes'] = latest_version.nodes or []
            base['edges'] = latest_version.edges or []
        return base

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<Workflow id={self.id} slug={self.slug!r}>"


class WorkflowVersion(db.Model):
    """Versioned snapshot of a workflow's nodes/edges."""

    __tablename__ = 'workflow_versions'
    __table_args__ = (
        db.UniqueConstraint('workflow_id', 'version', name='uq_workflow_versions_workflow_version'),
    )

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    workflow_id = db.Column(db.Integer, db.ForeignKey('workflows.id'), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    version_label = db.Column(db.String(64), nullable=True)
    nodes = db.Column(db.JSON, nullable=False)
    edges = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(32), nullable=False, default='draft', index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<WorkflowVersion workflow_id={self.workflow_id} version={self.version}>"


class Run(db.Model):
    """Execution of a workflow version."""

    __tablename__ = 'runs'

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    workflow_id = db.Column(db.Integer, db.ForeignKey('workflows.id'), nullable=False, index=True)
    workflow_version = db.Column(db.Integer, nullable=False)
    status = db.Column(
        db.String(32),
        nullable=False,
        default='queued',
        index=True,
    )
    input = db.Column(db.JSON, nullable=True)
    output = db.Column(db.JSON, nullable=True)
    error = db.Column(db.JSON, nullable=True)
    trigger_type = db.Column(db.String(32), nullable=True)
    trigger_source = db.Column(db.String(64), nullable=True)
    # "metadata" is reserved by SQLAlchemy's declarative base, so we use
    # a different attribute name while keeping the underlying column name
    # as "metadata" for clarity.
    meta = db.Column('metadata', db.JSON, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    webhook_url = db.Column(db.String(512), nullable=True)
    idempotency_key = db.Column(db.String(128), nullable=True, index=True)

    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)

    steps = db.relationship(
        'RunStep',
        backref='run',
        lazy='dynamic',
        cascade='all, delete-orphan',
    )

    def to_dict(self, include_steps: bool = True) -> dict:
        data: dict = {
            'id': self.public_id,
            'workflow_id': self.workflow_id,
            'tenant_id': self.tenant_id,
            'status': self.status,
            'input': self.input or {},
            'output': self.output,
            'error': self.error,
'metadata': self.meta or {},
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
        }
        if include_steps:
            data['steps'] = [s.to_dict() for s in self.steps.order_by(RunStep.id.asc())]
        return data

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<Run public_id={self.public_id} status={self.status}>"


class RunStep(db.Model):
    """Individual step execution within a Run."""

    __tablename__ = 'run_steps'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    run_id = db.Column(db.Integer, db.ForeignKey('runs.id'), nullable=False, index=True)
    node_id = db.Column(db.String(255), nullable=False)
    type = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(32), nullable=False, default='queued', index=True)
    input = db.Column(db.JSON, nullable=True)
    output = db.Column(db.JSON, nullable=True)
    error = db.Column(db.JSON, nullable=True)
    attempt = db.Column(db.Integer, nullable=False, default=0)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            'id': str(self.id),
            'node_id': self.node_id,
            'type': self.type,
            'status': self.status,
            'input': self.input or {},
            'output': self.output,
            'error': self.error,
            'attempt': self.attempt,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
        }

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<RunStep id={self.id} node_id={self.node_id!r} status={self.status}>"


class Integration(db.Model):
    """Per-tenant external integration configuration (e.g., Slack, Notion)."""

    __tablename__ = 'integrations'

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    type = db.Column(db.String(64), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=False)
    config = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(32), nullable=False, default='active', index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {
            'id': self.public_id,
            'tenant_id': self.tenant_id,
            'type': self.type,
            'name': self.name,
            'config': self.config or {},
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self) -> str:  # pragma: no cover - simple repr
        return f"<Integration public_id={self.public_id} type={self.type} name={self.name!r}>"
