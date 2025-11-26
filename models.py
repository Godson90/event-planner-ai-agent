"""
Database models for CrewAI Event Planner.
"""
from datetime import datetime, timedelta
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
import json

db = SQLAlchemy()


class User(db.Model):
    """User model for authentication and profile management."""
    
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    last_login = db.Column(db.DateTime, nullable=True)

    # Password reset support
    password_reset_token = db.Column(db.String(255), nullable=True, index=True)
    password_reset_sent_at = db.Column(db.DateTime, nullable=True)
    
    # Relationship to events
    events = db.relationship('Event', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    
    def set_password(self, password):
        """Hash and set the user's password."""
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        """Verify the password against the stored hash."""
        return check_password_hash(self.password_hash, password)
    
    def update_last_login(self):
        """Update the last login timestamp."""
        self.last_login = datetime.utcnow()
        db.session.commit()

    # Password reset helpers
    def set_reset_token(self, raw_token: str) -> None:
        """Hash and store a password reset token with current timestamp."""
        self.password_reset_token = generate_password_hash(raw_token)
        self.password_reset_sent_at = datetime.utcnow()
        db.session.commit()

    def verify_reset_token(self, raw_token: str, max_age_seconds: int = 3600) -> bool:
        """Verify that a reset token matches and is not expired."""
        if not self.password_reset_token or not self.password_reset_sent_at:
            return False
        age = (datetime.utcnow() - self.password_reset_sent_at).total_seconds()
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
    """Event model for storing event planning history."""
    
    __tablename__ = 'events'
    
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.String(36), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    
    # Event details
    event_topic = db.Column(db.String(200), nullable=False)
    event_description = db.Column(db.Text)
    event_city = db.Column(db.String(100))
    tentative_date = db.Column(db.Date)
    expected_participants = db.Column(db.Integer)
    budget = db.Column(db.Integer)
    venue_type = db.Column(db.String(100))
    
    # Results
    result = db.Column(db.Text)  # Markdown content
    venue_data = db.Column(db.Text)  # JSON blob
    
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    
    def __init__(self, **kwargs):
        """Initialize event with automatic expiration date."""
        super(Event, self).__init__(**kwargs)
        if not self.expires_at:
            self.expires_at = datetime.utcnow() + timedelta(days=30)
    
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
    
    def to_dict(self, include_result=False):
        """Convert event to dictionary for JSON serialization."""
        data = {
            'id': self.id,
            'task_id': self.task_id,
            'event_topic': self.event_topic,
            'event_description': self.event_description,
            'event_city': self.event_city,
            'tentative_date': self.tentative_date.isoformat() if self.tentative_date else None,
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
