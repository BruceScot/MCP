"""Server <-> KBE Bridge WebSocket protocol (JSON text frames). Shared with the bridge (kept in sync by tests).

bridge -> server  {"type": "hello", "token": str, "hostname": str, "bridge_version": str, "workdir": str, "info": {...}}
server -> bridge  {"type": "welcome", "node_id": int, "user": str}  |  {"type": "reject", "reason": str}
both directions   {"type": "mcp", "data": <JSON-RPC message>}     (tunnel to/from the local catia-mcp, stdio)
server -> bridge  {"type": "req", "id": str, "op": "file_put"|"file_get"|"consent"|"restart_mcp", "args": {...}}
bridge -> server  {"type": "res", "id": str, "ok": bool, "result": ..., "error": str}
bridge -> server  {"type": "mcp_state", "state": "ready"|"exited", "detail": str}
"""

PROTOCOL_VERSION = 1
MCP_PROTOCOL_VERSION = "2025-06-18"
