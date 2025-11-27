import os
import sys

# Ensure the project root is in the Python path to resolve module imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Ensure required environment vars are set before importing the app module
os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import json
from datetime import datetime, timezone

import pytest
from flask import current_app

import app as app_module
from models import db, User, UserIdentity, utcnow
from src.tools import resilient_venue_search as rvs
from src.utils.markdown_to_html import _format_inline, markdown_to_html
from werkzeug.exceptions import BadRequest


@pytest.fixture(scope="function", autouse=True)
def app_context():
    """Provide a fresh app context and clean in-memory DB per test.

    We reuse the Flask app from app_module but drop/recreate all tables
    so tests are isolated from each other.
    """
    app = app_module.app
    with app.app_context():
        db.drop_all()
        db.create_all()
        yield app
        db.session.remove()


# ---------------------------------------------------------------------------
# Tests for utcnow helper
# ---------------------------------------------------------------------------


def test_utcnow_returns_timezone_aware_utc_datetime():
    """utcnow should return a timezone-aware datetime in UTC."""
    dt = utcnow()
    assert isinstance(dt, datetime)
    # Must be timezone-aware
    assert dt.tzinfo is not None
    # And specifically UTC
    assert dt.tzinfo == timezone.utc


# ---------------------------------------------------------------------------
# Tests for _link_sso_identity
# ---------------------------------------------------------------------------


def test_link_sso_identity_links_existing_user_and_creates_identity(app_context):
    """_link_sso_identity links to existing user by email and creates UserIdentity."""
    # Arrange: existing user with matching email
    user = User(username="existing", email="user@example.com")
    user.set_password("dummy-password")
    db.session.add(user)
    db.session.commit()

    assert User.query.count() == 1
    assert UserIdentity.query.count() == 0

    # Act: call helper with same email and verified flag
    linked_user = app_module._link_sso_identity(
        provider="google",
        subject="sub-123",
        email="user@example.com",
        email_verified=True,
        claims={"preferred_username": "existing"},
    )

    # Assert: same user is returned, primary_email_verified is set,
    # and a UserIdentity row is created.
    assert linked_user.id == user.id
    assert linked_user.primary_email_verified is True

    identities = UserIdentity.query.all()
    assert len(identities) == 1
    identity = identities[0]
    assert identity.user_id == user.id
    assert identity.provider == "google"
    assert identity.subject == "sub-123"
    assert identity.email == "user@example.com"


def test_link_sso_identity_creates_new_sso_only_user_when_no_match(app_context):
    """_link_sso_identity creates a new SSO-only user and identity when no user exists."""
    assert User.query.count() == 0
    assert UserIdentity.query.count() == 0

    # Act: call helper with an email that does not yet exist
    created_user = app_module._link_sso_identity(
        provider="google",
        subject="sub-999",
        email="newuser@example.com",
        email_verified=True,
        claims={"preferred_username": "newuser"},
    )

    # Assert: user was created with SSO-only flag and verified primary email
    assert created_user.id is not None
    assert created_user.username is not None
    assert created_user.email == "newuser@example.com"
    assert created_user.sso_only is True
    assert created_user.primary_email_verified is True

    identities = UserIdentity.query.filter_by(provider="google", subject="sub-999").all()
    assert len(identities) == 1
    identity = identities[0]
    assert identity.user_id == created_user.id
    assert identity.email == "newuser@example.com"


# ---------------------------------------------------------------------------
# Tests for _normalize_and_validate_event_dates
# ---------------------------------------------------------------------------


def test_normalize_and_validate_event_dates_valid_range_sets_fields(app_context):
    """Valid date range populates tentative_date and event_date_display."""
    start = "2026-05-20"
    end = "2026-05-22"
    details = {
        "event_date_mode": "range",
        "event_start_date": start,
        "event_end_date": end,
        # No tentative_date provided on purpose – should be synthesized
    }

    app_module._normalize_and_validate_event_dates(details)

    assert details["event_date_mode"] == "range"
    assert details["event_start_date"] == start
    assert details["event_end_date"] == end
    # tentative_date synthesized from start of the range
    assert details["tentative_date"] == start
    assert details["event_date_display"] == f"between {start} and {end}"


# ---------------------------------------------------------------------------
# Tests for ResilientVenueSearchTool fallback behavior
# ---------------------------------------------------------------------------


def test_resilient_venue_search_falls_back_to_mcp_when_google_has_no_venues(monkeypatch):
    """ResilientVenueSearchTool uses MCP fallback when Google Places returns no venues."""

    class FakeGooglePlacesTool:
        def _run(self, **kwargs):  # pragma: no cover - simple stub
            # Simulate a structured response with no venues
            return json.dumps({"venues": []})

    class FakeMcpTool:
        def _run(self, **kwargs):  # pragma: no cover - simple stub
            return "MCP venue markdown"

    # Ensure MCP path is enabled
    monkeypatch.setenv("USE_PERPLEXITY_MCP", "true")
    monkeypatch.setattr(rvs, "GooglePlacesVenueSearchTool", FakeGooglePlacesTool)
    monkeypatch.setattr(rvs, "PerplexityMCPVenueSearchTool", FakeMcpTool)

    tool = rvs.ResilientVenueSearchTool()
    result_json = tool._run(
        event_city="Austin, TX",
        event_topic="AI retreat",
        venue_type="Resort",
        budget=40000,
        tentative_date="2026-05-20",
        expected_participants=60,
    )

    data = json.loads(result_json)
    assert data["source"] == "perplexity_mcp"
    assert data["venues_markdown"] == "MCP venue markdown"


# ---------------------------------------------------------------------------
# Tests for markdown _format_inline security
# ---------------------------------------------------------------------------


def test_format_inline_blocks_javascript_scheme_directly():
    """_format_inline should not render javascript: links as <a> tags."""
    malicious = "Click [here](javascript:alert('x'))"
    rendered = _format_inline(malicious)

    # The link should be reduced to plain text with no anchor tag or script scheme
    assert "<a " not in rendered
    assert "javascript:" not in rendered.lower()
    assert "Click" in rendered and "here" in rendered


def test_markdown_to_html_blocks_malicious_link_end_to_end():
    """markdown_to_html end-to-end should also block javascript: links."""
    malicious = "Click [here](javascript:alert('x'))"
    html = markdown_to_html(malicious)

    # Expect a simple paragraph with plain text only
    assert "<a " not in html
    assert "javascript:" not in html.lower()
    assert "Click" in html and "here" in html
