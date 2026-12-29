"""Minimal stdio MCP server imitating a company RAG service (tests only)."""

import json
import sys

for line in sys.stdin:
    msg = json.loads(line)
    rid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "company-rag"}}
    elif method == "tools/list":
        res = {
            "tools": [
                {
                    "name": "search",
                    "description": "企业知识检索",
                    "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
                }
            ]
        }
    elif method == "tools/call":
        q = msg["params"]["arguments"].get("query", "")
        out = {"results": [{"title": "企业规范：孔位", "content": f"安装孔直径 8.5mm（查询：{q[:20]}）", "score": 0.9}]}
        res = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "isError": False}
    elif rid is None:
        continue
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}, ensure_ascii=False) + "\n")
    sys.stdout.flush()
