"""Google Places API tool for venue and vendor search.

This wraps the Google Places Text Search (and optionally Details) endpoints
so CrewAI agents can retrieve structured venue options.

Requirements:
- Environment variable `GOOGLE_PLACES_API_KEY` set to a valid API key.
- `requests` library installed.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Type

import requests
from crewai.tools import BaseTool
from pydantic import BaseModel, Field


class GooglePlacesVenueSearchInput(BaseModel):
    """Input schema for Google Places venue search."""

    event_city: str = Field(..., description="City and state/country, e.g. 'Lewis Center OH'")
    event_topic: str = Field(..., description="Short description of the event topic")
    venue_type: str = Field(..., description="Venue type, e.g. 'Conference Hall', 'Hotel Ballroom'")
    budget: int = Field(..., description="Total event budget in USD")
    tentative_date: str = Field(..., description="Tentative date YYYY-MM-DD (for context only)")
    expected_participants: int = Field(..., description="Expected attendee count")
    max_results: int = Field(5, description="Maximum number of venues to return")


class GooglePlacesVenueSearchTool(BaseTool):
    """Search for candidate venues using the Google Places API.

    This tool focuses on venue discovery and returns a normalized JSON
    structure with the most relevant fields for event planning:
    - name, address, place_id, location (lat/lng)
    - rating, user_ratings_total
    - price_level (0-4, if available)
    - website and phone (best-effort via Details API)

    NOTE: This tool does NOT guarantee live availability; it is for
    discovery and rough suitability only.
    """

    name: str = "google_places_venue_search"
    description: str = (
        "Use Google Places to search for event venues in a city, "
        "returning structured venue options with basic pricing level and contact info."
    )
    api_key: str = Field(default=None)
    args_schema: Type[BaseModel] = GooglePlacesVenueSearchInput

    _BASE_URL_SEARCH = "https://maps.googleapis.com/maps/api/place/textsearch/json"
    _BASE_URL_DETAILS = "https://maps.googleapis.com/maps/api/place/details/json"

    def __init__(self, **kwargs):
        api_key = kwargs.get("api_key") or os.getenv("GOOGLE_PLACES_API_KEY")
        if not api_key:
            raise RuntimeError("GOOGLE_PLACES_API_KEY is required.")
        kwargs["api_key"] = api_key
        super().__init__(**kwargs)

    # CrewAI calls this method internally
    def _run(self, **kwargs: Any) -> str:
        """Execute a venue search and return a JSON string with normalized results.

        We keep the response as a JSON string so the LLM can consume or forward
        it easily. The schema is:
        {
          "venues": [
            {
              "name": str,
              "address": str,
              "place_id": str,
              "lat": float,
              "lng": float,
              "rating": float | None,
              "user_ratings_total": int | None,
              "price_level": int | None,
              "website": str | None,
              "phone_number": str | None
            },
            ...
          ]
        }
        """
        import json

        try:
            params = GooglePlacesVenueSearchInput(**kwargs)
        except Exception as e:  # pragma: no cover - defensive
            return json.dumps({"error": f"Invalid input for GooglePlacesVenueSearchTool: {e}"})

        query = self._build_query(params)
        search_results = self._text_search(query)
        if "error" in search_results:
            return json.dumps(search_results)

        venues = self._normalize_results(search_results, max_results=params.max_results)
        # Optionally enrich with details (website, phone)
        enriched = [self._enrich_with_details(v) for v in venues]
        return json.dumps({"venues": enriched})

    # --- Internal helpers -------------------------------------------------

    def _build_query(self, params: GooglePlacesVenueSearchInput) -> str:
        # Focus on event venues in the city, biased by venue_type and event_topic
        return f"{params.venue_type} for {params.event_topic} event venue in {params.event_city}"

    def _text_search(self, query: str) -> Dict[str, Any]:
        try:
            resp = requests.get(
                self._BASE_URL_SEARCH,
                params={"query": query, "key": self.api_key},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            status = data.get("status")
            if status not in {"OK", "ZERO_RESULTS"}:
                return {"error": f"Google Places Text Search failed with status: {status}", "raw": data}
            return data
        except Exception as e:  # pragma: no cover - network failure path
            return {"error": f"Google Places Text Search request failed: {e}"}

    def _normalize_results(self, data: Dict[str, Any], max_results: int) -> List[Dict[str, Any]]:
        results = data.get("results", [])[: max_results or 5]
        normalized: List[Dict[str, Any]] = []
        for r in results:
            loc = (r.get("geometry") or {}).get("location") or {}
            normalized.append(
                {
                    "name": r.get("name"),
                    "address": r.get("formatted_address"),
                    "place_id": r.get("place_id"),
                    "lat": loc.get("lat"),
                    "lng": loc.get("lng"),
                    "rating": r.get("rating"),
                    "user_ratings_total": r.get("user_ratings_total"),
                    "price_level": r.get("price_level"),
                }
            )
        return normalized

    def _enrich_with_details(self, venue: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch website / phone if possible via Place Details.

        We keep this best-effort and swallow errors so the tool remains robust.
        """
        place_id = venue.get("place_id")
        if not place_id:
            return venue

        try:
            resp = requests.get(
                self._BASE_URL_DETAILS,
                params={
                    "place_id": place_id,
                    "fields": "formatted_phone_number,website",
                    "key": self.api_key,
                },
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            result = data.get("result") or {}
            venue["website"] = result.get("website")
            venue["phone_number"] = result.get("formatted_phone_number")
        except Exception:
            # Non-fatal – just return what we already have
            pass

        return venue
