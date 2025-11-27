"""Perplexity MCP-based tool for venue and vendor discovery.

This tool replaces the direct Google Places API integration by delegating
venue and vendor search to a Perplexity MCP server.

Usage expectations
------------------
- You must run a Perplexity MCP server that exposes a search-like tool
  over HTTP/SSE. Typical examples are MCP servers that accept an input
  such as `{"query": "..."}` and return natural-language results.
- Configure the connection via environment variables:

  PERPLEXITY_MCP_SERVER_URL   # e.g. http://127.0.0.1:8000/sse
  PERPLEXITY_MCP_TOOL_NAME    # name of the tool on the MCP server (default: "search")

The CrewAI agents will call this tool with structured event parameters
(city, budget, participants, etc.). The tool composes a rich natural-
language query and forwards it to the MCP server. Whatever text the MCP
server returns is passed back to the agent (usually markdown).

NOTE: This tool does not attempt to normalize results into a strict JSON
schema (lat/lng, price_level, etc.). The venue and logistics agents are
already designed to consume natural-language descriptions with contact
and pricing details, so a textual response from the MCP server is
sufficient.
"""
from __future__ import annotations

import os
from typing import Any, Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

try:
    # Provided by crewai in the virtual environment
    from crewai.tools.mcp_tool_wrapper import MCPToolWrapper
except ImportError as exc:  # pragma: no cover - defensive
    raise ImportError(
        "MCP support is not available. Install the 'mcp' package and use a "
        "CrewAI version that includes MCPToolWrapper."
    ) from exc


class PerplexityVenueSearchInput(BaseModel):
    """Input schema for Perplexity-based venue & vendor discovery."""

    event_city: str = Field(
        ..., description="City and state/country, e.g. 'Lewis Center OH'"
    )
    event_topic: str = Field(
        ..., description="Short description of the event topic or theme"
    )
    venue_type: str = Field(
        ..., description="Venue type, e.g. 'Conference Hall', 'Hotel Ballroom'"
    )
    budget: int = Field(..., description="Total event budget in USD")
    tentative_date: str = Field(
        ..., description="Tentative date YYYY-MM-DD (for context only)"
    )
    expected_participants: int = Field(
        ..., description="Expected attendee count"
    )
    max_results: int = Field(
        5, description="Maximum number of distinct venue or vendor options to retrieve"
    )
    search_scope: str = Field(
        "venue",
        description=(
            "What to prioritize in this search: 'venue', 'catering', "
            "'equipment', or 'all'. The agent usually sets this implicitly "
            "via the task instructions, but tools may override it."
        ),
    )


class PerplexityMCPVenueSearchTool(BaseTool):
    """Search for venues and local vendors using a Perplexity MCP server.

    This tool is intended as a drop-in replacement for the
    GooglePlacesVenueSearchTool. Instead of calling the Google Places
    HTTP API directly, it connects to a Perplexity MCP server and calls
    a single search tool on that server with a richly structured query
    string built from the event details.

    The MCP tool is expected to:
    - Use the provided query text to search for real venues or vendors
    - Return natural-language or markdown-formatted results that include
      names, addresses, websites, phone numbers, and realistic price
      estimates when possible.
    """

    name: str = "perplexity_mcp_venue_search"
    description: str = (
        "Use a Perplexity MCP server to discover event venues and local "
        "service providers (catering and equipment rentals)."
    )
    args_schema: Type[BaseModel] = PerplexityVenueSearchInput

    # Underlying MCP tool wrapper. Defined at the class level so that even
    # pydantic/internal copies of this tool instance always have the
    # attribute present (it may be None when misconfigured).
    _mcp_tool: MCPToolWrapper | None = None

    def __init__(self, **kwargs: Any) -> None:
        """Initialize Perplexity MCP tool wrapper.

        Environment variables (can be overridden via kwargs):
        - PERPLEXITY_MCP_SERVER_URL: HTTP/SSE endpoint for MCP server
        - PERPLEXITY_MCP_TOOL_NAME: Tool name exposed by MCP server
        """
        server_url = kwargs.pop("server_url", None) or os.getenv(
            "PERPLEXITY_MCP_SERVER_URL"
        )
        tool_name = kwargs.pop("tool_name", None) or os.getenv(
            "PERPLEXITY_MCP_TOOL_NAME", "search"
        )

        if not server_url:
            raise RuntimeError(
                "PERPLEXITY_MCP_SERVER_URL is required for "
                "PerplexityMCPVenueSearchTool."
            )

        # Configure the underlying MCP tool. We keep the schema minimal and
        # send a single 'query' argument that contains our composed prompt.
        self._mcp_tool = MCPToolWrapper(
            mcp_server_params={"url": server_url},
            tool_name=tool_name,
            tool_schema={
                "description": (
                    "Perplexity search tool used for venue and vendor discovery "
                    "in the Event Planner application."
                ),
                # We do not specify args_schema here; MCPToolWrapper can
                # operate with a plain dict of arguments.
            },
            server_name="perplexity",
        )

        super().__init__(**kwargs)

    # CrewAI calls _run() under the hood
    def _run(self, **kwargs: Any) -> str:
        params = PerplexityVenueSearchInput(**kwargs)
        query = self._build_query(params)

        # Forward to MCP tool. By convention we send the query as a single
        # 'query' argument. Adjust your MCP server to expect this shape.
        if self._mcp_tool is None:
            # MCP is not configured correctly; return a clear, non-crashing
            # message so the calling agent can surface this gracefully.
            return (
                "Perplexity MCP venue search tool is not configured. "
                "Ensure PERPLEXITY_MCP_SERVER_URL (and optionally "
                "PERPLEXITY_MCP_TOOL_NAME) are set, or disable "
                "USE_PERPLEXITY_MCP."
            )

        try:
            # Access the underlying MCP wrapper's private _run to avoid its
            # own pydantic args_schema, since we're just passing a dict.
            return self._mcp_tool._run(query=query, max_results=params.max_results)
        except Exception as exc:  # pragma: no cover - defensive
            return (
                "Error while calling Perplexity MCP venue search tool: "
                f"{exc!s}"
            )

    def _build_query(self, params: PerplexityVenueSearchInput) -> str:
        """Compose a rich natural-language query for the MCP server.

        The downstream MCP tool is expected to understand this query and
        return realistic venues or vendors constrained by budget and
        participant count.
        """

        scope_text = {
            "venue": "focus primarily on finding suitable venues",
            "catering": "focus primarily on finding catering providers",
            "equipment": "focus primarily on equipment/AV rental providers",
            "all": "find a mix of venues, catering, and equipment providers",
        }.get(params.search_scope.lower(), "focus primarily on finding suitable venues")

        return (
            "You are helping plan a real-world event and must return only "
            "real, verifiable options (no fictional places).\n\n"
            f"City: {params.event_city}\n"
            f"Event topic: {params.event_topic}\n"
            f"Venue type: {params.venue_type}\n"
            f"Tentative date: {params.tentative_date}\n"
            f"Total budget: ${params.budget}\n"
            f"Expected participants: {params.expected_participants}\n"
            f"Search scope: {params.search_scope} ({scope_text}).\n\n"
            "Return a concise markdown report with up to "
            f"{params.max_results} of the BEST options. For each option, "
            "include:\n"
            "- Name\n"
            "- Full address (including city and state/country)\n"
            "- Website URL\n"
            "- Phone number and email if available\n"
            "- Realistic price estimate in USD and what it includes\n"
            "- 1–2 bullet points on why it fits this event and budget.\n\n"
            "If the budget is clearly unrealistic for the city and scope, "
            "explain why and suggest concrete adjustments (cheaper areas, "
            "venue types, or reduced guest count)."
        )
