"""Public server entry points: the MCP server object and its HTTP transport."""
from __future__ import annotations

from . import tools  # noqa: F401  — import side effect: registers all tools
from .instance import (
    ALLOWED_HOSTS, apply_tool_profile, build_http_app, mcp, transport_security_settings,
)

# Narrow the registry to the configured profile. Runs on first import, i.e. after
# every tool module has registered itself and before anything can call a tool.
REMOVED_TOOLS = apply_tool_profile()

__all__ = ["mcp", "build_http_app", "transport_security_settings", "ALLOWED_HOSTS",
           "REMOVED_TOOLS", "apply_tool_profile"]

