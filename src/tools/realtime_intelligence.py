"""Real-time intelligence aggregator for event planning quality checks.

Authoritative APIs are treated as source of truth. MCP sources are optional
integration enrichers and never the sole basis for critical field validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from typing import Any, Dict, Iterable, List, Optional

import requests

from src.tools.google_places import GooglePlacesVenueSearchTool
from src.tools.perplexity_mcp import PerplexityMCPVenueSearchTool
from src.utils.logger import LOGGER


logger = LOGGER


TIMEOUT_SECONDS = 10
DEFAULT_SOURCE_FRESHNESS_SECONDS = 1800
SOURCE_TTL_DEFAULTS: Dict[str, int] = {
    "google_places": 3600,
    "yelp_places": 3600,
    "nws_weather": 7200,
    "ticketmaster_discovery": 1800,
    "google_routes": 900,
    "google_calendar": 900,
    "microsoft_graph_calendar": 900,
    "amadeus_travel": 1800,
    "perplexity_mcp": 1800,
}
SENSITIVE_QUERY_KEYS = {
    "key",
    "apikey",
    "api_key",
    "token",
    "access_token",
    "client_secret",
    "password",
}


@dataclass
class SignalObservation:
    """Normalized cross-source signal entry."""

    field: str
    value: Any
    source_id: str
    source_type: str  # authoritative_api | mcp


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        redacted_query: List[tuple[str, str]] = []
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key.lower() in SENSITIVE_QUERY_KEYS:
                redacted_query.append((key, "***"))
            else:
                redacted_query.append((key, value))
        return urlunparse(parsed._replace(query=urlencode(redacted_query, doseq=True)))
    except Exception:
        return url


def _safe_error(exc: Exception) -> str:
    """Return a sanitized error descriptor without secret-bearing payloads."""
    if isinstance(exc, requests.HTTPError):
        status = getattr(getattr(exc, "response", None), "status_code", None)
        return f"http_error_{status}" if status is not None else "http_error"
    # Keep only class-level error details to avoid leaking request URLs/tokens.
    return exc.__class__.__name__


def _parse_event_window(event_details: Dict[str, Any]) -> tuple[datetime, datetime]:
    date_raw = str(event_details.get("tentative_date") or "").strip()
    try:
        dt = datetime.fromisoformat(date_raw)
    except Exception:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return start, end


def _price_level_from_amount(amount: float) -> float:
    if amount < 300:
        return 1.0
    if amount < 700:
        return 2.0
    if amount < 1300:
        return 3.0
    return 4.0


def _parse_iso_datetime(value: Any) -> Optional[datetime]:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _source_ttl_seconds(source_id: str) -> int:
    if not source_id:
        return DEFAULT_SOURCE_FRESHNESS_SECONDS
    env_key = "REALTIME_SOURCE_TTL_" + re.sub(r"[^A-Za-z0-9]+", "_", source_id).upper()
    env_override = _as_int(os.getenv(env_key), 0)
    if env_override > 0:
        return env_override
    default_override = _as_int(os.getenv("REALTIME_SOURCE_FRESHNESS_SECONDS"), 0)
    baseline = default_override if default_override > 0 else DEFAULT_SOURCE_FRESHNESS_SECONDS
    source_specific = SOURCE_TTL_DEFAULTS.get(source_id)
    if source_specific is None:
        return baseline
    # Honor stricter source-specific default unless deployment chooses tighter global baseline.
    return min(source_specific, baseline)


def _sha256_json(payload: Dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def evaluate_source_freshness(
    sources: List[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Evaluate whether successful sources satisfy freshness TTL policy."""
    if isinstance(now, datetime):
        if now.tzinfo is None:
            now_dt = now.replace(tzinfo=timezone.utc)
        else:
            now_dt = now.astimezone(timezone.utc)
    else:
        now_dt = datetime.now(timezone.utc)

    stale_sources: List[str] = []
    source_ages: Dict[str, Optional[int]] = {}
    source_ttls: Dict[str, int] = {}
    evaluated = 0

    for source in sources:
        if not isinstance(source, dict):
            continue
        source_id = str(source.get("id") or "unknown")
        status = str(source.get("status") or "").strip().lower()
        ttl_seconds = _source_ttl_seconds(source_id)
        source_ttls[source_id] = ttl_seconds

        retrieved_at = _parse_iso_datetime(source.get("retrieved_at"))
        age_seconds: Optional[int] = None
        stale = False
        if retrieved_at is not None:
            age_seconds = max(0, int((now_dt - retrieved_at).total_seconds()))

        if status == "ok":
            evaluated += 1
            if retrieved_at is None:
                stale = True
            elif age_seconds is not None and age_seconds > ttl_seconds:
                stale = True
            if stale:
                stale_sources.append(source_id)

        source_ages[source_id] = age_seconds
        source["age_seconds"] = age_seconds
        source["ttl_seconds"] = ttl_seconds
        source["stale"] = stale if status == "ok" else None

    return {
        "all_sources_fresh": len(stale_sources) == 0,
        "evaluated_sources": evaluated,
        "stale_sources": stale_sources,
        "source_ages_seconds": source_ages,
        "source_ttl_seconds": source_ttls,
        "evaluated_at": now_dt.isoformat(),
    }


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _price_level_from_symbol(value: str) -> Optional[float]:
    """Convert '$$$' style pricing to a 1-4 numeric level."""
    if not value:
        return None
    symbols = value.count("$")
    if symbols <= 0:
        return None
    return float(max(1, min(symbols, 4)))


def _normalize_price_value(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        symbol_level = _price_level_from_symbol(stripped)
        if symbol_level is not None:
            return symbol_level
        if stripped.isdigit():
            return float(stripped)
    return None


def _extract_first_url(text: str) -> Optional[str]:
    if not text:
        return None
    match = re.search(r"https?://[^\s)\]\">]+", text)
    if not match:
        return None
    return match.group(0).strip().rstrip(".,;")


def _extract_price_hint_from_text(text: str) -> Optional[float]:
    """Extract rough price-level signal from unstructured text."""
    if not text:
        return None

    symbol_match = re.search(r"\${1,4}", text)
    if symbol_match:
        level = _price_level_from_symbol(symbol_match.group(0))
        if level is not None:
            return level

    # Fallback: infer rough level from first explicit dollar amount.
    amount_match = re.search(r"\$\s*([0-9][0-9,]*)", text)
    if not amount_match:
        return None
    amount = _as_int(amount_match.group(1).replace(",", ""), 0)
    if amount <= 0:
        return None
    if amount < 2000:
        return 1.0
    if amount < 6000:
        return 2.0
    if amount < 15000:
        return 3.0
    return 4.0


def _agreement_score_binary(values: Iterable[Any]) -> float:
    normalized = [1 if bool(v) else 0 for v in values]
    if len(normalized) <= 1:
        return 0.5
    ones = sum(normalized)
    zeros = len(normalized) - ones
    dominant = max(ones, zeros)
    return dominant / float(len(normalized))


def _agreement_score_price(values: Iterable[Any]) -> float:
    numeric = [v for v in (_normalize_price_value(x) for x in values) if v is not None]
    if len(numeric) <= 1:
        return 0.5
    max_diff = max(numeric) - min(numeric)
    # Fully aligned if diff <= 0.5, degraded as spread increases.
    if max_diff <= 0.5:
        return 1.0
    if max_diff <= 1.0:
        return 0.8
    if max_diff <= 2.0:
        return 0.6
    return 0.4


def _build_confidence_entry(field: str, observations: List[SignalObservation]) -> Dict[str, Any]:
    source_ids = sorted({o.source_id for o in observations})
    authoritative_count = len({o.source_id for o in observations if o.source_type == "authoritative_api"})

    values = [o.value for o in observations]
    if field == "price":
        agreement = _agreement_score_price(values)
    else:
        agreement = _agreement_score_binary(values)

    confirmed = len(source_ids) >= 2 and authoritative_count >= 1
    score = 20.0 + (18.0 * len(source_ids)) + (30.0 * agreement) + (12.0 * authoritative_count)
    if not confirmed:
        score = min(score, 65.0)

    return {
        "confirmed": confirmed,
        "score": round(_clamp(score), 1),
        "source_count": len(source_ids),
        "authoritative_source_count": authoritative_count,
        "sources": source_ids,
        "agreement_score": round(agreement, 3),
    }


def evaluate_critical_field_confidence(observations: List[SignalObservation]) -> Dict[str, Any]:
    """Evaluate critical fields with mandatory multi-source cross-checking."""
    grouped: Dict[str, List[SignalObservation]] = {
        "price": [],
        "availability": [],
        "schedule": [],
    }
    for obs in observations:
        if obs.field in grouped:
            grouped[obs.field].append(obs)

    confidence: Dict[str, Dict[str, Any]] = {}
    for field, field_observations in grouped.items():
        confidence[field] = _build_confidence_entry(field, field_observations)

    minimum_met = all(confidence[field]["confirmed"] for field in ("price", "availability", "schedule"))
    return {
        "critical_field_confidence": confidence,
        "minimum_source_requirement_met": minimum_met,
    }


def _collect_google_places(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "google_places",
        "provider": "Google Places API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": None,
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    if not os.getenv("GOOGLE_PLACES_API_KEY"):
        source["status"] = "not_configured"
        return source, observations

    try:
        tool = GooglePlacesVenueSearchTool()
        payload = {
            "event_city": event_details.get("event_city", ""),
            "event_topic": event_details.get("event_topic", ""),
            "venue_type": event_details.get("venue_type", "event venue"),
            "budget": _as_int(event_details.get("budget"), 0),
            "tentative_date": event_details.get("tentative_date", ""),
            "expected_participants": _as_int(event_details.get("expected_participants"), 0),
            "max_results": 5,
        }
        result = json.loads(tool._run(**payload))
        venues = result.get("venues") if isinstance(result, dict) else None
        if not isinstance(venues, list):
            source["status"] = "no_data"
            return source, observations

        source["status"] = "ok"
        source["fields"] = ["availability", "price"]
        source["metadata"] = {"venue_count": len(venues)}

        if venues:
            first = venues[0] if isinstance(venues[0], dict) else {}
            place_id = first.get("place_id")
            if place_id:
                source["url"] = f"https://maps.google.com/?q=place_id:{place_id}"
            price_level = first.get("price_level")
            if price_level is not None:
                observations.append(
                    SignalObservation(
                        field="price",
                        value=_normalize_price_value(price_level),
                        source_id=source["id"],
                        source_type=source["source_type"],
                    )
                )

        observations.append(
            SignalObservation(
                field="availability",
                value=1 if len(venues) > 0 else 0,
                source_id=source["id"],
                source_type=source["source_type"],
            )
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Google Places real-time source failed: %s", _safe_error(exc))
    return source, observations


def _collect_yelp(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "yelp_places",
        "provider": "Yelp Fusion API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": "https://api.yelp.com/v3/businesses/search",
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    api_key = os.getenv("YELP_API_KEY")
    if not api_key:
        source["status"] = "not_configured"
        return source, observations

    try:
        response = requests.get(
            "https://api.yelp.com/v3/businesses/search",
            headers={"Authorization": f"Bearer {api_key}"},
            params={
                "term": event_details.get("venue_type") or "event venue",
                "location": event_details.get("event_city") or "",
                "limit": 5,
                "sort_by": "rating",
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        businesses = payload.get("businesses") if isinstance(payload, dict) else None
        if not isinstance(businesses, list):
            source["status"] = "no_data"
            return source, observations

        source["status"] = "ok"
        source["fields"] = ["availability", "price"]
        source["metadata"] = {"venue_count": len(businesses)}
        if businesses:
            first = businesses[0] if isinstance(businesses[0], dict) else {}
            source["url"] = _redact_url(str(first.get("url") or source["url"] or ""))
            level = _normalize_price_value(first.get("price"))
            if level is not None:
                observations.append(
                    SignalObservation(
                        field="price",
                        value=level,
                        source_id=source["id"],
                        source_type=source["source_type"],
                    )
                )

        observations.append(
            SignalObservation(
                field="availability",
                value=1 if len(businesses) > 0 else 0,
                source_id=source["id"],
                source_type=source["source_type"],
            )
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Yelp real-time source failed: %s", _safe_error(exc))
    return source, observations


def _geocode_city_with_google(city: str) -> Optional[tuple[float, float]]:
    api_key = os.getenv("GOOGLE_PLACES_API_KEY")
    if not api_key or not city:
        return None
    try:
        response = requests.get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={"address": city, "key": api_key},
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list) or not results:
            return None
        location = ((results[0] or {}).get("geometry") or {}).get("location") or {}
        lat = float(location.get("lat"))
        lng = float(location.get("lng"))
        return lat, lng
    except Exception:
        return None


def _collect_nws_weather(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "nws_weather",
        "provider": "NOAA/NWS API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": None,
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    lat_lng = _geocode_city_with_google(str(event_details.get("event_city") or ""))
    if lat_lng is None:
        source["status"] = "not_configured_or_not_geocodable"
        return source, observations

    lat, lng = lat_lng
    try:
        points_resp = requests.get(
            f"https://api.weather.gov/points/{lat:.4f},{lng:.4f}",
            headers={"Accept": "application/geo+json"},
            timeout=TIMEOUT_SECONDS,
        )
        points_resp.raise_for_status()
        points_payload = points_resp.json()
        forecast_url = (((points_payload.get("properties") or {}).get("forecast")) if isinstance(points_payload, dict) else None)
        if not forecast_url:
            source["status"] = "no_data"
            return source, observations

        forecast_resp = requests.get(
            forecast_url,
            headers={"Accept": "application/geo+json"},
            timeout=TIMEOUT_SECONDS,
        )
        forecast_resp.raise_for_status()
        forecast_payload = forecast_resp.json()
        periods = ((((forecast_payload.get("properties") or {}).get("periods")) if isinstance(forecast_payload, dict) else None) or [])
        first = periods[0] if isinstance(periods, list) and periods else {}
        short_forecast = str(first.get("shortForecast") or "")

        source["status"] = "ok"
        source["url"] = forecast_url
        source["fields"] = ["schedule"]
        source["metadata"] = {"short_forecast": short_forecast}

        risky_tokens = ("storm", "thunder", "snow", "hurricane", "tornado")
        schedule_value = 0 if any(token in short_forecast.lower() for token in risky_tokens) else 1
        observations.append(
            SignalObservation(
                field="schedule",
                value=schedule_value,
                source_id=source["id"],
                source_type=source["source_type"],
            )
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("NWS weather source failed: %s", _safe_error(exc))
    return source, observations


def _collect_ticketmaster(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "ticketmaster_discovery",
        "provider": "Ticketmaster Discovery API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": "https://app.ticketmaster.com/discovery/v2/events.json",
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    api_key = os.getenv("TICKETMASTER_API_KEY")
    if not api_key:
        source["status"] = "not_configured"
        return source, observations

    start, _ = _parse_event_window(event_details)
    end = start + timedelta(days=2)

    try:
        response = requests.get(
            "https://app.ticketmaster.com/discovery/v2/events.json",
            params={
                "apikey": api_key,
                "city": event_details.get("event_city") or "",
                "startDateTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "endDateTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "size": 20,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        page = payload.get("page") if isinstance(payload, dict) else None
        overlap_count = _as_int((page or {}).get("totalElements"), 0)

        source["status"] = "ok"
        source["fields"] = ["availability", "schedule"]
        source["metadata"] = {"overlap_events": overlap_count}

        # Lower value means heavier overlap and likely tighter availability.
        availability_value = 1 if overlap_count <= 10 else 0
        schedule_value = 1 if overlap_count <= 15 else 0
        observations.extend(
            [
                SignalObservation(
                    field="availability",
                    value=availability_value,
                    source_id=source["id"],
                    source_type=source["source_type"],
                ),
                SignalObservation(
                    field="schedule",
                    value=schedule_value,
                    source_id=source["id"],
                    source_type=source["source_type"],
                ),
            ]
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Ticketmaster source failed: %s", _safe_error(exc))
    return source, observations


def _collect_google_routes(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "google_routes",
        "provider": "Google Distance Matrix API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": "https://developers.google.com/maps/documentation/distance-matrix",
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    api_key = os.getenv("GOOGLE_PLACES_API_KEY")
    travel_origin = str(os.getenv("TRAVEL_ORIGIN_LOCATION") or "").strip()
    event_city = str(event_details.get("event_city") or "").strip()
    if not api_key or not travel_origin or not event_city:
        source["status"] = "not_configured"
        return source, observations

    try:
        response = requests.get(
            "https://maps.googleapis.com/maps/api/distancematrix/json",
            params={
                "origins": travel_origin,
                "destinations": event_city,
                "departure_time": "now",
                "key": api_key,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("rows") if isinstance(payload, dict) else None
        first_row = rows[0] if isinstance(rows, list) and rows else {}
        elements = first_row.get("elements") if isinstance(first_row, dict) else None
        first_elem = elements[0] if isinstance(elements, list) and elements else {}
        duration = (first_elem.get("duration_in_traffic") or first_elem.get("duration") or {}) if isinstance(first_elem, dict) else {}
        seconds = _as_int(duration.get("value"), 0)

        if seconds <= 0:
            source["status"] = "no_data"
            return source, observations

        source["status"] = "ok"
        source["fields"] = ["schedule"]
        source["metadata"] = {
            "estimated_travel_minutes": int(seconds / 60),
        }
        # Longer travel windows increase schedule fragility.
        schedule_value = 1 if seconds <= 4 * 3600 else 0
        observations.append(
            SignalObservation(
                field="schedule",
                value=schedule_value,
                source_id=source["id"],
                source_type=source["source_type"],
            )
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Google Routes source failed: %s", _safe_error(exc))
    return source, observations


def _collect_google_calendar(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "google_calendar",
        "provider": "Google Calendar API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": "https://developers.google.com/calendar/api/v3/reference/events/list",
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    api_key = os.getenv("GOOGLE_CALENDAR_API_KEY")
    calendar_id = str(os.getenv("GOOGLE_CALENDAR_ID") or "").strip()
    if not api_key or not calendar_id:
        source["status"] = "not_configured"
        return source, observations

    start, end = _parse_event_window(event_details)
    try:
        response = requests.get(
            f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events",
            params={
                "key": api_key,
                "timeMin": start.isoformat().replace("+00:00", "Z"),
                "timeMax": end.isoformat().replace("+00:00", "Z"),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": 50,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        items = payload.get("items") if isinstance(payload, dict) else None
        busy_count = len(items) if isinstance(items, list) else 0

        source["status"] = "ok"
        source["fields"] = ["availability", "schedule"]
        source["metadata"] = {"busy_event_count": busy_count}

        availability_value = 1 if busy_count <= 5 else 0
        schedule_value = 1 if busy_count <= 3 else 0
        observations.extend(
            [
                SignalObservation(
                    field="availability",
                    value=availability_value,
                    source_id=source["id"],
                    source_type=source["source_type"],
                ),
                SignalObservation(
                    field="schedule",
                    value=schedule_value,
                    source_id=source["id"],
                    source_type=source["source_type"],
                ),
            ]
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Google Calendar source failed: %s", _safe_error(exc))
    return source, observations


def _collect_microsoft_calendar(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "microsoft_graph_calendar",
        "provider": "Microsoft Graph Calendar API",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": "https://learn.microsoft.com/graph/api/user-list-calendarview",
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    tenant_id = os.getenv("MICROSOFT_TENANT_ID")
    client_id = os.getenv("MICROSOFT_CLIENT_ID")
    client_secret = os.getenv("MICROSOFT_CLIENT_SECRET")
    calendar_user = str(os.getenv("MICROSOFT_CALENDAR_USER") or "").strip()
    if not all([tenant_id, client_id, client_secret, calendar_user]):
        source["status"] = "not_configured"
        return source, observations

    start, end = _parse_event_window(event_details)
    try:
        token_resp = requests.post(
            f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
                "scope": "https://graph.microsoft.com/.default",
            },
            timeout=TIMEOUT_SECONDS,
        )
        token_resp.raise_for_status()
        token_payload = token_resp.json()
        access_token = str(token_payload.get("access_token") or "").strip()
        if not access_token:
            source["status"] = "no_data"
            return source, observations

        view_resp = requests.get(
            f"https://graph.microsoft.com/v1.0/users/{calendar_user}/calendar/calendarView",
            headers={"Authorization": f"Bearer {access_token}"},
            params={
                "startDateTime": start.isoformat(),
                "endDateTime": end.isoformat(),
                "$top": 50,
            },
            timeout=TIMEOUT_SECONDS,
        )
        view_resp.raise_for_status()
        payload = view_resp.json()
        items = payload.get("value") if isinstance(payload, dict) else None
        busy_count = len(items) if isinstance(items, list) else 0

        source["status"] = "ok"
        source["fields"] = ["availability", "schedule"]
        source["metadata"] = {"busy_event_count": busy_count}

        availability_value = 1 if busy_count <= 5 else 0
        schedule_value = 1 if busy_count <= 3 else 0
        observations.extend(
            [
                SignalObservation(
                    field="availability",
                    value=availability_value,
                    source_id=source["id"],
                    source_type=source["source_type"],
                ),
                SignalObservation(
                    field="schedule",
                    value=schedule_value,
                    source_id=source["id"],
                    source_type=source["source_type"],
                ),
            ]
        )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Microsoft Graph calendar source failed: %s", _safe_error(exc))
    return source, observations


def _collect_amadeus_travel(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "amadeus_travel",
        "provider": "Amadeus APIs",
        "source_type": "authoritative_api",
        "retrieved_at": _now_iso(),
        "url": "https://developers.amadeus.com/self-service/apis-docs",
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    client_id = os.getenv("AMADEUS_CLIENT_ID")
    client_secret = os.getenv("AMADEUS_CLIENT_SECRET")
    origin_iata = str(os.getenv("AMADEUS_ORIGIN_IATA") or "").strip().upper()
    city = str(event_details.get("event_city") or "").strip()
    if not all([client_id, client_secret, origin_iata, city]):
        source["status"] = "not_configured"
        return source, observations

    base_url = str(os.getenv("AMADEUS_BASE_URL") or "https://api.amadeus.com").rstrip("/")
    date_raw = str(event_details.get("tentative_date") or "").strip()
    departure_date = date_raw if re.match(r"^\d{4}-\d{2}-\d{2}$", date_raw) else datetime.now(timezone.utc).date().isoformat()

    try:
        token_resp = requests.post(
            f"{base_url}/v1/security/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=TIMEOUT_SECONDS,
        )
        token_resp.raise_for_status()
        token_payload = token_resp.json()
        access_token = str(token_payload.get("access_token") or "").strip()
        if not access_token:
            source["status"] = "no_data"
            return source, observations

        headers = {"Authorization": f"Bearer {access_token}"}
        location_resp = requests.get(
            f"{base_url}/v1/reference-data/locations",
            headers=headers,
            params={"subType": "CITY", "keyword": city, "page[limit]": 1},
            timeout=TIMEOUT_SECONDS,
        )
        location_resp.raise_for_status()
        location_payload = location_resp.json()
        data = location_payload.get("data") if isinstance(location_payload, dict) else None
        first = data[0] if isinstance(data, list) and data else {}
        destination_iata = str(first.get("iataCode") or "").strip().upper()
        if not destination_iata:
            source["status"] = "no_data"
            return source, observations

        flights_resp = requests.get(
            f"{base_url}/v2/shopping/flight-offers",
            headers=headers,
            params={
                "originLocationCode": origin_iata,
                "destinationLocationCode": destination_iata,
                "departureDate": departure_date,
                "adults": 1,
                "max": 10,
            },
            timeout=TIMEOUT_SECONDS,
        )
        flights_resp.raise_for_status()
        flights_payload = flights_resp.json()
        offers = flights_payload.get("data") if isinstance(flights_payload, dict) else None
        offer_count = len(offers) if isinstance(offers, list) else 0

        source["status"] = "ok"
        source["fields"] = ["price", "availability", "schedule"]
        source["metadata"] = {"offer_count": offer_count}

        observations.append(
            SignalObservation(
                field="availability",
                value=1 if offer_count > 0 else 0,
                source_id=source["id"],
                source_type=source["source_type"],
            )
        )
        observations.append(
            SignalObservation(
                field="schedule",
                value=1 if offer_count >= 2 else 0,
                source_id=source["id"],
                source_type=source["source_type"],
            )
        )

        if offer_count > 0:
            prices: List[float] = []
            for offer in offers:
                if not isinstance(offer, dict):
                    continue
                total_raw = ((offer.get("price") or {}).get("total"))
                try:
                    prices.append(float(total_raw))
                except Exception:
                    continue
            if prices:
                avg_price = sum(prices) / len(prices)
                source["metadata"]["avg_ticket_price_usd"] = round(avg_price, 2)
                observations.append(
                    SignalObservation(
                        field="price",
                        value=_price_level_from_amount(avg_price),
                        source_id=source["id"],
                        source_type=source["source_type"],
                    )
                )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("Amadeus source failed: %s", _safe_error(exc))
    return source, observations


def _collect_mcp_enrichment(event_details: Dict[str, Any]) -> tuple[Dict[str, Any], List[SignalObservation]]:
    source = {
        "id": "perplexity_mcp",
        "provider": "Perplexity MCP",
        "source_type": "mcp",
        "retrieved_at": _now_iso(),
        "url": None,
        "fields": [],
        "status": "skipped",
    }
    observations: List[SignalObservation] = []

    env_use_mcp = os.getenv("USE_PERPLEXITY_MCP")
    use_mcp = bool(env_use_mcp and env_use_mcp.lower() in ("1", "true", "yes", "on"))
    if not use_mcp:
        source["status"] = "disabled"
        return source, observations

    try:
        tool = PerplexityMCPVenueSearchTool()
        markdown = tool._run(
            event_city=event_details.get("event_city", ""),
            event_topic=event_details.get("event_topic", ""),
            venue_type=event_details.get("venue_type", ""),
            budget=_as_int(event_details.get("budget"), 0),
            tentative_date=event_details.get("tentative_date", ""),
            expected_participants=_as_int(event_details.get("expected_participants"), 0),
            search_scope="all",
            max_results=5,
        )
        source["status"] = "ok"
        source["fields"] = ["price", "availability", "schedule"]
        source["url"] = _redact_url(_extract_first_url(markdown) or "")
        source["metadata"] = {"snippet": (markdown[:500] if isinstance(markdown, str) else "")}

        price_hint = _extract_price_hint_from_text(markdown if isinstance(markdown, str) else "")
        if price_hint is not None:
            observations.append(
                SignalObservation(
                    field="price",
                    value=price_hint,
                    source_id=source["id"],
                    source_type=source["source_type"],
                )
            )
        if isinstance(markdown, str) and markdown.strip():
            observations.extend(
                [
                    SignalObservation(
                        field="availability",
                        value=1,
                        source_id=source["id"],
                        source_type=source["source_type"],
                    ),
                    SignalObservation(
                        field="schedule",
                        value=1,
                        source_id=source["id"],
                        source_type=source["source_type"],
                    ),
                ]
            )
    except Exception as exc:  # noqa: BLE001
        source["status"] = "error"
        source["error"] = _safe_error(exc)
        logger.warning("MCP enrichment source failed: %s", _safe_error(exc))
    return source, observations


def collect_realtime_intelligence(event_details: Dict[str, Any]) -> Dict[str, Any]:
    """Collect domain-specific real-time signals and cross-check confidence.

    Critical fields are: price, availability, schedule.
    Minimum requirement: each critical field must be corroborated by at least
    two distinct sources, with at least one authoritative API source.
    """
    all_sources: List[Dict[str, Any]] = []
    observations: List[SignalObservation] = []

    for collector in (
        _collect_google_places,
        _collect_yelp,
        _collect_nws_weather,
        _collect_ticketmaster,
        _collect_google_routes,
        _collect_google_calendar,
        _collect_microsoft_calendar,
        _collect_amadeus_travel,
        _collect_mcp_enrichment,
    ):
        source, obs = collector(event_details)
        all_sources.append(source)
        observations.extend(obs)

    freshness = evaluate_source_freshness(all_sources)

    signed_at = _now_iso()
    source_hashes: Dict[str, str] = {}
    for index, source in enumerate(all_sources):
        source_id = str(source.get("id") or f"source_{index}")
        source_payload = {
            key: value
            for key, value in source.items()
            if key not in {"snapshot_hash", "snapshot_signed_at"}
        }
        digest = _sha256_json(source_payload)
        source["snapshot_hash"] = digest
        source["snapshot_signed_at"] = signed_at
        source_hashes[source_id] = digest

    bundle_hash = _sha256_json(
        {
            "generated_at": signed_at,
            "source_hashes": source_hashes,
        }
    )

    confidence_payload = evaluate_critical_field_confidence(observations)
    critical = confidence_payload.get("critical_field_confidence", {})
    minimum_met = bool(confidence_payload.get("minimum_source_requirement_met"))

    recommendations: List[str] = []
    if not minimum_met:
        recommendations.append(
            "Do not finalize price/availability/schedule decisions until each critical field has two-source confirmation."
        )
    for field in ("price", "availability", "schedule"):
        field_payload = critical.get(field) if isinstance(critical, dict) else None
        if isinstance(field_payload, dict) and not field_payload.get("confirmed"):
            recommendations.append(
                f"Add at least one more independent source for `{field}` (current sources: {field_payload.get('source_count', 0)})."
            )

    return {
        "generated_at": _now_iso(),
        "sources": all_sources,
        "freshness": freshness,
        "critical_field_confidence": critical,
        "minimum_source_requirement_met": minimum_met,
        "snapshot_integrity": {
            "algorithm": "sha256",
            "bundle_hash": bundle_hash,
            "signed_at": signed_at,
            "source_hashes": source_hashes,
        },
        "recommendations": recommendations,
        "security_posture": {
            "authoritative_first": True,
            "mcp_used_as_integration_layer": True,
            "credential_handling": "Environment variables only; never persist raw API keys in payloads.",
            "error_sanitization": True,
        },
    }
