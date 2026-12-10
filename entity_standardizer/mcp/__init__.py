"""Model Context Protocol (MCP) Server package for Entity Standardizer."""

from __future__ import annotations

from typing import Any

__all__ = ["handle_mcp_request"]


def __getattr__(name: str) -> Any:
    if name == "handle_mcp_request":
        from entity_standardizer.mcp.server import handle_mcp_request

        return handle_mcp_request
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
