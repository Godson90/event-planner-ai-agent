"""Playwright-based browser control helper for Event Planner tests.

This module provides a minimal client for a local Node.js server
(`playwright_mcp/server.js`) that uses Playwright to drive a browser.

The protocol between Python and Node is intentionally simple:
- Python sends one JSON object per line on stdin: {"cmd": ..., "args": {...}}
- Node responds with one JSON object per line on stdout.

This is intended *only* for automated tests and is not wired into
production CrewAI agents.
"""
from __future__ import annotations

import json
import subprocess
import threading
from typing import Any, Dict, Optional, List


class MCPProcessClient:
    """Lightweight JSON-over-stdio client for the Playwright server."""

    def __init__(self, cmd: List[str]) -> None:
        self._cmd = cmd
        self._proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.Lock()

    def _ensure_proc(self) -> subprocess.Popen[str]:
        if self._proc and self._proc.poll() is None:
            return self._proc

        self._proc = subprocess.Popen(
            self._cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        return self._proc

    def call(self, cmd: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Send a single command and return the parsed JSON response."""
        proc = self._ensure_proc()
        payload = {"cmd": cmd, "args": args}
        line = json.dumps(payload) + "\n"

        assert proc.stdin is not None
        assert proc.stdout is not None

        with self._lock:
            proc.stdin.write(line)
            proc.stdin.flush()
            resp_line = proc.stdout.readline()

        if not resp_line:
            raise RuntimeError("No response from Playwright MCP server")

        try:
            data = json.loads(resp_line)
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise RuntimeError(f"Invalid JSON from Playwright MCP server: {resp_line}") from exc

        if not isinstance(data, dict):
            raise RuntimeError(f"Unexpected response type from Playwright MCP server: {data!r}")

        return data

    def close(self) -> None:
        """Request a graceful shutdown and clean up the process."""
        if self._proc and self._proc.poll() is None:
            try:
                # Ask the server to shut down politely
                self.call("shutdown", {})
            except Exception:
                # Fall back to terminate if graceful shutdown fails
                self._proc.terminate()
        self._proc = None


class PlaywrightMCPBrowserTool:
    """High-level helper used by tests to drive the Event Planner UI.

    This is intentionally *not* a CrewAI BaseTool; it is just a thin
    wrapper to make the pytest code more readable.
    """

    def __init__(
        self,
        server_script: Optional[str] = None,
        node_bin: str = "node",
    ) -> None:
        if server_script is None:
            # Default to path relative to project root
            server_script = "playwright_mcp/server.js"

        self._client = MCPProcessClient([node_bin, server_script])

    # ---- High-level operations used by the pytest script ----

    def open_url(self, url: str) -> Dict[str, Any]:
        return self._client.call("open_url", {"url": url})

    def fill_and_submit(
        self,
        selector: str,
        text: str,
        submit_selector: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"selector": selector, "text": text}
        if submit_selector:
            payload["submitSelector"] = submit_selector
        return self._client.call("fill_and_submit", payload)

    def click(self, selector: str) -> Dict[str, Any]:
        return self._client.call("click", {"selector": selector})

    def get_content(self, max_chars: int = 2000) -> Dict[str, Any]:
        return self._client.call("get_content", {"maxChars": max_chars})

    def close(self) -> None:
        self._client.close()
