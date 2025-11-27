"""Resilient venue search tool that layers Google Places, Perplexity MCP, and web search.

This tool is designed for the Event Planner agents as the primary venue
search entrypoint. It first attempts to use the structured Google Places
integration; if that fails (network/API issues or no usable venues), it
falls back to Perplexity MCP-based discovery when enabled, and finally to
plain web search via CustomSerperTool.

The goal is to always return *credible, factual* venue candidates or a
clear explanation that nothing suitable was found, rather than leaving the
agent without any signal.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from src.tools.google_places import GooglePlacesVenueSearchTool
from src.tools.perplexity_mcp import PerplexityMCPVenueSearchTool
from src.tools.custom_search import CustomSerperTool
from src.utils.logger import LOGGER


logger = LOGGER


class ResilientVenueSearchInput(BaseModel):
    """Input schema for resilient venue search.

    The unified date model fields are optional but recommended. ``tentative_date``
    is kept for compatibility with existing tasks and tools.
    """

    event_city: str = Field(..., description="City and state/country, e.g. 'Lewis Center OH'")
    event_topic: str = Field(..., description="Short description of the event topic or theme")
    venue_type: str = Field(..., description="Venue type, e.g. 'Conference Hall', 'Hotel Ballroom'")
    budget: int = Field(..., description="Total event budget in USD")
    tentative_date: str = Field(..., description="Primary event date (YYYY-MM-DD)")
    expected_participants: int = Field(..., description="Expected attendee count")
    # Unified date model (optional)
    event_date_mode: Optional[str] = Field(
        None,
        description="'single' or 'range'; when 'range', prefer event_start_date/event_end_date for reasoning.",
    )
    event_start_date: Optional[str] = Field(
        None,
        description="Range start date YYYY-MM-DD when event_date_mode == 'range'",
    )
    event_end_date: Optional[str] = Field(
        None,
        description="Range end date YYYY-MM-DD when event_date_mode == 'range'",
    )
    max_results: int = Field(5, description="Maximum number of venues to return")


class ResilientVenueSearchTool(BaseTool):
    """Resilient venue search with layered fallbacks.

    Preferred behavior:
    1. Use Google Places to get structured venue candidates (name, address,
       lat/lng, price_level, etc.).
    2. If Google Places fails or returns no venues, use Perplexity MCP-based
       venue discovery (when enabled) to get realistic markdown venue options.
    3. If MCP is unavailable, perform a conservative web search and summarize
       likely venues, clearly labelling any uncertainty.

    The tool returns a JSON string. Possible shapes:
    - {"source": "google_places", "venues": [...]}  # structured list
    - {"source": "perplexity_mcp", "venues_markdown": "..."}
    - {"source": "web_search", "summary_markdown": "..."}
    - {"error": "..."}
    """

    name: str = "resilient_venue_search"
    description: str = (
        "Primary venue search tool for Event Planner. Attempts Google Places first, "
        "then Perplexity MCP, then web search, always returning factual venue options "
        "or a clear explanation when none can be found."
    )
    args_schema: Type[BaseModel] = ResilientVenueSearchInput

    def _run(self, **kwargs: Any) -> str:
        try:
            params = ResilientVenueSearchInput(**kwargs)
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("ResilientVenueSearchTool input validation failed: %s", exc)
            return json.dumps({
                "error": f"Invalid input for ResilientVenueSearchTool: {exc}",
            })

        logger.info(
            "ResilientVenueSearchTool invoked for city=%s, topic=%s, venue_type=%s, mode=%s",
            params.event_city,
            params.event_topic,
            params.venue_type,
            (params.event_date_mode or "single"),
        )

        # 1) Try Google Places structured search
        google_payload: Dict[str, Any] = {
            "event_city": params.event_city,
            "event_topic": params.event_topic,
            "venue_type": params.venue_type,
            "budget": params.budget,
            "tentative_date": params.tentative_date,
            "expected_participants": params.expected_participants,
            "max_results": params.max_results,
        }

        google_result = self._try_google_places(google_payload)
        if google_result is not None:
            return google_result

        # 2) Try Perplexity MCP venue search (if enabled)
        mcp_result = self._try_perplexity_mcp(params)
        if mcp_result is not None:
            return mcp_result

        # 3) Final fallback: conservative web search summarization
        web_result = self._try_web_search(params)
        if web_result is not None:
            return web_result

        return json.dumps({
            "error": "All venue search backends failed (Google Places, MCP, and web search).",
        })

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _try_google_places(self, payload: Dict[str, Any]) -> Optional[str]:
        """Attempt venue discovery via Google Places.

        Returns a JSON string when successful (with at least one venue), or
        None when a fallback should be attempted.
        """
        try:
            tool = GooglePlacesVenueSearchTool()
        except Exception as exc:  # pragma: no cover - e.g., missing API key
            logger.warning("GooglePlacesVenueSearchTool unavailable: %s", exc)
            return None

        import json as _json

        try:
            raw = tool._run(**payload)
            data = _json.loads(raw)
        except Exception as exc:  # pragma: no cover - network/JSON errors
            logger.warning("Google Places search failed, falling back: %s", exc)
            return None

        if isinstance(data, dict) and data.get("venues"):
            logger.info("ResilientVenueSearchTool using Google Places backend with %d venues", len(data["venues"]))
            data["source"] = "google_places"
            return _json.dumps(data)

        logger.info("Google Places returned no venues; trying MCP/web search fallbacks")
        return None

    def _try_perplexity_mcp(self, params: ResilientVenueSearchInput) -> Optional[str]:
        """Attempt venue discovery via Perplexity MCP, if enabled.

        Returns a JSON string with markdown content, or None when skipped/failed.
        """
        env_use_mcp = os.getenv("USE_PERPLEXITY_MCP")
        use_mcp = bool(env_use_mcp and env_use_mcp.lower() in ("1", "true", "yes", "on"))
        if not use_mcp:
            return None

        try:
            tool = PerplexityMCPVenueSearchTool()
        except Exception as exc:  # pragma: no cover - MCP misconfigured
            logger.warning("PerplexityMCPVenueSearchTool unavailable: %s", exc)
            return None

        scope = "venue"
        logger.info("ResilientVenueSearchTool falling back to Perplexity MCP backend")
        try:
            markdown = tool._run(
                event_city=params.event_city,
                event_topic=params.event_topic,
                venue_type=params.venue_type,
                budget=params.budget,
                tentative_date=params.tentative_date,
                expected_participants=params.expected_participants,
                max_results=params.max_results,
                search_scope=scope,
            )
        except Exception as exc:  # pragma: no cover
            logger.warning("Perplexity MCP search failed, falling back to web search: %s", exc)
            return None

        if not markdown:
            logger.info("Perplexity MCP returned empty result; will try web search fallback")
            return None

        logger.info("ResilientVenueSearchTool using Perplexity MCP backend for venue results")

        return json.dumps({
            "source": "perplexity_mcp",
            "venues_markdown": markdown,
        })

    def _try_web_search(self, params: ResilientVenueSearchInput) -> Optional[str]:
        """Fallback: perform a conservative web search and summarize venues.

        This path is intentionally simple and conservative, giving the agent
        a textual starting point rather than structured data.
        """
        try:
            search_tool = CustomSerperTool()
        except Exception as exc:  # pragma: no cover - SERPER_API_KEY missing
            logger.warning("CustomSerperTool unavailable; cannot perform web search fallback: %s", exc)
            return None

        query = (
            f"best {params.venue_type} venues for {params.event_topic} in {params.event_city} "
            f"for about {params.expected_participants} people within a budget of ${params.budget}"
        )

        logger.info("ResilientVenueSearchTool using web search fallback with query: %s", query)
        try:
            search_text = search_tool._run(search_query=query)
        except Exception as exc:  # pragma: no cover
            logger.warning("Web search fallback failed: %s", exc)
            return None

        if not search_text:
            logger.info("Web search fallback returned empty result")
            return None

        # We keep the formatting light; downstream agents can reformat.
        summary = (
            "The primary structured venue search backends were unavailable, so "
            "these options are based on a general web search. Please verify all "
            "details (pricing, availability, and contact information) directly "
            "on the venues' official websites before finalizing any decision.\n\n"
            f"Search query used: {query}\n\n"
            f"Raw search summary:\n{search_text}"
        )

        return json.dumps({
            "source": "web_search",
            "summary_markdown": summary,
        })
