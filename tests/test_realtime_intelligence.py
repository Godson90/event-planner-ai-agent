import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.tools.realtime_intelligence import (
    SignalObservation,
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
