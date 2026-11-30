import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.core.event_plan_v2 import build_event_plan_v2, evaluate_quality_gates


def _base_event_details() -> dict:
    return {
        "event_topic": "Leadership Offsite",
        "event_description": "Annual executive planning summit",
        "event_city": "Austin, TX",
        "tentative_date": "2026-06-10",
        "event_date_display": "2026-06-10",
        "expected_participants": 120,
        "budget": 50000,
        "venue_type": "Conference Hall",
        "constraints": {"must_exclude": []},
        "planning_preferences": {"quality_mode": "high", "risk_tolerance": "medium", "style": "detailed"},
    }


def test_citation_allowlist_gate_rejects_unapproved_domains(monkeypatch):
    details = _base_event_details()
    now = datetime.now(timezone.utc).isoformat()
    details["realtime_intelligence"] = {
        "minimum_source_requirement_met": True,
        "sources": [
            {
                "id": "google_places",
                "status": "ok",
                "retrieved_at": now,
                "ttl_seconds": 3600,
            }
        ],
    }
    markdown = "Proposed venue source: https://untrusted.example.com/venue"

    monkeypatch.setenv("CITATION_SOURCE_ALLOWLIST_ENFORCED", "true")
    monkeypatch.setenv("CITATION_ALLOWLIST_DOMAINS", "trustedplanner.com")
    monkeypatch.setenv("SOURCE_FRESHNESS_ENFORCEMENT", "true")
    monkeypatch.setenv("REALTIME_SOURCE_ENFORCEMENT", "true")

    plan = build_event_plan_v2(details, markdown, venue_data={})
    evaluation = evaluate_quality_gates(plan, details)

    gate = evaluation.gates["citation_source_integrity"]
    assert gate["passed"] is False
    assert "Disallowed citation source" in gate["message"]


def test_source_freshness_gate_rejects_stale_sources(monkeypatch):
    details = _base_event_details()
    stale_time = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    details["realtime_intelligence"] = {
        "minimum_source_requirement_met": True,
        "sources": [
            {
                "id": "google_routes",
                "status": "ok",
                "retrieved_at": stale_time,
                "ttl_seconds": 300,
            }
        ],
    }
    markdown = "Reference source: https://maps.google.com/?q=venue"

    monkeypatch.setenv("CITATION_SOURCE_ALLOWLIST_ENFORCED", "true")
    monkeypatch.setenv("SOURCE_FRESHNESS_ENFORCEMENT", "true")
    monkeypatch.setenv("REALTIME_SOURCE_ENFORCEMENT", "true")

    plan = build_event_plan_v2(details, markdown, venue_data={})
    evaluation = evaluate_quality_gates(plan, details)

    gate = evaluation.gates["source_freshness_integrity"]
    assert gate["passed"] is False
    assert "Stale source snapshots detected" in gate["message"]
