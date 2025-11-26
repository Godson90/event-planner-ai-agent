#!/usr/bin/env python
"""Simple Perplexity configuration health check for CrewAI.

This CLI script inspects and validates the current Perplexity-related
configuration for both:

- The Perplexity LLM backend used by `Agents`
- The Perplexity MCP venue search tool

It is intended as a lightweight sanity check you can run manually, for
example before deploying or when debugging configuration issues.

Usage (from the project root):

    python perplexity_healthcheck.py

Exit code:
- 0: All Perplexity components that are **enabled** via environment
     variables look healthy.
- 1: At least one enabled Perplexity component appears misconfigured.

Components are considered "enabled" when:
- LLM: `PERPLEXITY_API_KEY` is set
- MCP: `USE_PERPLEXITY_MCP` is set to a truthy value (1/true/yes/on)
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict

from dotenv import load_dotenv

# Load environment variables from .env if present
load_dotenv()

# Local imports after sys.path is set up (project root)
# When executed from the project root, Python will already have the
# current directory on sys.path, so `src.*` imports should work.
from src.core.agents import Agents
from src.tools.perplexity_mcp import PerplexityMCPVenueSearchTool


TRUTHY_VALUES = {"1", "true", "yes", "on"}


def _is_truthy(value: str | None) -> bool:
    return bool(value) and value.lower() in TRUTHY_VALUES


def check_perplexity_llm() -> Dict[str, Any]:
    """Check Perplexity LLM configuration via the Agents factory.

    We treat the LLM check as *required* only if PERPLEXITY_API_KEY is set.
    In that case, Agents() should prefer Perplexity as the backend.
    """

    api_key = os.getenv("PERPLEXITY_API_KEY")
    model = os.getenv("PERPLEXITY_MODEL", "sonar-small-chat")
    base_url = os.getenv("PERPLEXITY_API_BASE", "https://api.perplexity.ai")

    status: Dict[str, Any] = {
        "enabled": bool(api_key),
        "ok": True,  # assume OK unless we hit an exception
        "model": model,
        "base_url": base_url,
        "error": None,
    }

    if not api_key:
        # Perplexity LLM is not in use; this is not an error.
        status["ok"] = True
        status["note"] = "PERPLEXITY_API_KEY not set; using default OpenAI configuration."
        return status

    # If we reach here, Perplexity is expected to be used as the LLM backend.
    try:
        # Constructing Agents() should configure crewai.LLM for Perplexity
        # when PERPLEXITY_API_KEY is set. We don't force an actual network
        # call here to avoid consuming tokens on every health check.
        _ = Agents()
    except Exception as exc:  # pragma: no cover - defensive
        status["ok"] = False
        status["error"] = f"Failed to construct Agents with Perplexity LLM: {exc!s}"

    return status


def check_perplexity_mcp() -> Dict[str, Any]:
    """Check Perplexity MCP venue search tool configuration.

    MCP usage is considered *enabled* only when USE_PERPLEXITY_MCP is
    explicitly set to a truthy value. In that case we expect
    PERPLEXITY_MCP_SERVER_URL to be present and tool construction to
    succeed.
    """

    env_use_mcp = os.getenv("USE_PERPLEXITY_MCP")
    use_mcp = _is_truthy(env_use_mcp)

    server_url = os.getenv("PERPLEXITY_MCP_SERVER_URL")
    tool_name = os.getenv("PERPLEXITY_MCP_TOOL_NAME", "search")

    status: Dict[str, Any] = {
        "enabled": bool(use_mcp),
        "ok": True,  # assume OK unless we hit an exception when enabled
        "server_url": server_url,
        "tool_name": tool_name,
        "error": None,
    }

    if not use_mcp:
        # MCP is opt-in; if it's not enabled, that's not an error.
        status["ok"] = True
        status["note"] = (
            "USE_PERPLEXITY_MCP is not truthy; MCP-based tools are disabled "
            "(this is expected if you are not using Perplexity MCP)."
        )
        return status

    # From here on, MCP is expected to be configured and available.
    if not server_url:
        status["ok"] = False
        status["error"] = (
            "USE_PERPLEXITY_MCP is enabled but PERPLEXITY_MCP_SERVER_URL is not set. "
            "Set PERPLEXITY_MCP_SERVER_URL to your MCP server SSE endpoint."
        )
        return status

    try:
        # Tool construction will validate that PERPLEXITY_MCP_SERVER_URL is
        # present and that MCPToolWrapper can be instantiated. We avoid
        # calling _run() here to keep the check fast and side-effect free.
        _ = PerplexityMCPVenueSearchTool()
    except Exception as exc:  # pragma: no cover - defensive
        status["ok"] = False
        status["error"] = f"Failed to construct PerplexityMCPVenueSearchTool: {exc!s}"

    return status


def main() -> int:
    """Run all Perplexity-related health checks and print JSON summary."""

    llm_status = check_perplexity_llm()
    mcp_status = check_perplexity_mcp()

    # We only consider a component failure fatal if it is explicitly enabled.
    enabled_components = [s for s in (llm_status, mcp_status) if s.get("enabled")]
    any_error = any(not s.get("ok", False) for s in enabled_components)

    overall_status = "ok" if not any_error else "degraded"

    result = {
        "status": overall_status,
        "perplexity_llm": llm_status,
        "perplexity_mcp": mcp_status,
    }

    print(json.dumps(result, indent=2))
    return 0 if overall_status == "ok" else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
