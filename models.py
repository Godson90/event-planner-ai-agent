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
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
        }
        
        if include_result:
            data['result'] = self.result
            data['venue_data'] = self.get_venue_data()
        
        return data
    
    def __repr__(self):
        return f'<Event {self.task_id}: {self.event_topic}>'



class BlogPost(db.Model):
    __tablename__ = "blog_posts"
    """Blog post model for public Event Planner AI articles."""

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
