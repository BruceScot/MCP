"""Support both mcp 2.x (MCPServer) and mcp 1.x (FastMCP)."""

from __future__ import annotations

try:  # mcp >= 2
    from mcp.server.mcpserver import Image
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError

    SDK_MAJOR = 2
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server  # type: ignore[no-redef]
    from mcp.server.fastmcp import Image
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]

    SDK_MAJOR = 1

from mcp.types import ToolAnnotations

__all__ = ["Image", "Server", "ToolError", "ToolAnnotations", "SDK_MAJOR"]
