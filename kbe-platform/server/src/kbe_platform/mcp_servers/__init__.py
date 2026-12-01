"""Platform capabilities exposed as MCP servers (stdio), for external agents / IDEs and future reuse.

    python -m kbe_platform.mcp_servers.kb      # knowledge base: search, API lookup
    python -m kbe_platform.mcp_servers.code    # static checker + runtime assembly

The platform's own workflow calls the same services in-process.
"""

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server  # type: ignore[no-redef]

__all__ = ["Server"]
