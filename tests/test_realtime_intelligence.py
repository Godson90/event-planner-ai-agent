import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.tools.realtime_intelligence import (
    SignalObservation,
    collect_realtime_intelligence,
    evaluate_source_freshness,
    _safe_error,
    evaluate_critical_field_confidence,
)


def test_critical_fields_confirmed_with_two_sources_and_authoritative():
    observations = [
        SignalObservation(field='price', value=2, source_id='google_places', source_type='authoritative_api'),
        SignalObservation(field='price', value=2, source_id='yelp_places', source_type='authoritative_api'),
        SignalObservation(field='availability', value=1, source_id='google_places', source_type='authoritative_api'),
        SignalObservation(field='availability', value=1, source_id='ticketmaster_discovery', source_type='authoritative_api'),
        SignalObservation(field='schedule', value=1, source_id='nws_weather', source_type='authoritative_api'),
        SignalObservation(field='schedule', value=1, source_id='ticketmaster_discovery', source_type='authoritative_api'),
    ]

    result = evaluate_critical_field_confidence(observations)

    assert result['minimum_source_requirement_met'] is True
    critical = result['critical_field_confidence']
    assert critical['price']['confirmed'] is True
    assert critical['availability']['confirmed'] is True
    assert critical['schedule']['confirmed'] is True


def test_critical_fields_not_confirmed_with_single_source_only():
    observations = [
        SignalObservation(field='price', value=2, source_id='google_places', source_type='authoritative_api'),
        SignalObservation(field='availability', value=1, source_id='google_places', source_type='authoritative_api'),
        SignalObservation(field='schedule', value=1, source_id='nws_weather', source_type='authoritative_api'),
    ]

    result = evaluate_critical_field_confidence(observations)

    assert result['minimum_source_requirement_met'] is False
    critical = result['critical_field_confidence']
    assert critical['price']['confirmed'] is False
    assert critical['availability']['confirmed'] is False
    assert critical['schedule']['confirmed'] is False


def test_mcp_only_sources_do_not_pass_confirmation_requirement():
    observations = [
        SignalObservation(field='price', value=2, source_id='mcp_a', source_type='mcp'),
        SignalObservation(field='price', value=2, source_id='mcp_b', source_type='mcp'),
        SignalObservation(field='availability', value=1, source_id='mcp_a', source_type='mcp'),
        SignalObservation(field='availability', value=1, source_id='mcp_b', source_type='mcp'),
        SignalObservation(field='schedule', value=1, source_id='mcp_a', source_type='mcp'),
        SignalObservation(field='schedule', value=1, source_id='mcp_b', source_type='mcp'),
    ]

    result = evaluate_critical_field_confidence(observations)

    assert result['minimum_source_requirement_met'] is False
    critical = result['critical_field_confidence']
    assert critical['price']['authoritative_source_count'] == 0
    assert critical['price']['confirmed'] is False


def test_safe_error_masks_sensitive_exception_messages():
    exc = Exception("request failed with key=supersecret")
    safe = _safe_error(exc)
    assert safe == "Exception"
    assert "supersecret" not in safe


def test_source_freshness_detects_stale_source():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    stale_time = (now - timedelta(hours=4)).isoformat()
    sources = [
        {"id": "google_routes", "status": "ok", "retrieved_at": stale_time},
        {"id": "ticketmaster_discovery", "status": "ok", "retrieved_at": now.isoformat()},
    ]

    result = evaluate_source_freshness(sources, now=now)

    assert result["all_sources_fresh"] is False
    assert "google_routes" in result["stale_sources"]
    assert result["source_ttl_seconds"]["google_routes"] > 0


def test_collect_realtime_intelligence_contains_snapshot_integrity(monkeypatch):
    monkeypatch.setenv("USE_PERPLEXITY_MCP", "false")
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    monkeypatch.delenv("YELP_API_KEY", raising=False)
    monkeypatch.delenv("TICKETMASTER_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_CALENDAR_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_CALENDAR_ID", raising=False)
    monkeypatch.delenv("MICROSOFT_TENANT_ID", raising=False)
    monkeypatch.delenv("MICROSOFT_CLIENT_ID", raising=False)
    monkeypatch.delenv("MICROSOFT_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("MICROSOFT_CALENDAR_USER", raising=False)
    monkeypatch.delenv("AMADEUS_CLIENT_ID", raising=False)
    monkeypatch.delenv("AMADEUS_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("AMADEUS_ORIGIN_IATA", raising=False)

    payload = collect_realtime_intelligence(
        {
            "event_topic": "Leadership Offsite",
            "event_city": "Austin, TX",
            "tentative_date": "2026-06-10",
            "venue_type": "Conference Hall",
        }
    )

    assert isinstance(payload.get("snapshot_integrity"), dict)
    snapshot = payload["snapshot_integrity"]
    assert snapshot.get("algorithm") == "sha256"
    assert isinstance(snapshot.get("bundle_hash"), str) and snapshot["bundle_hash"]
    assert isinstance(snapshot.get("source_hashes"), dict)
    assert len(snapshot["source_hashes"]) == len(payload.get("sources", []))
