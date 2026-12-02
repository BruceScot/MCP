import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.kb.service import parse_rag_result
from kbe_platform.nodes.external import ExternalMcp
from kbe_platform.services import Services

HERE = Path(__file__).parent


def test_parse_rag_result_shapes():
    assert parse_rag_result(["a", "b"])[1]["text"] == "b"
    r = parse_rag_result({"documents": [{"page_content": "x", "source": "s.md", "relevance_score": 0.5}]})
    assert r == [{"title": "s.md", "text": "x", "score": 0.5}]
    assert parse_rag_result({"text": "single"})[0]["text"] == "single"
    assert parse_rag_result(None) == []


async def test_stdio_external_mcp_and_rag_merge(tmp_path):
    cfg = {"name": "rag", "transport": "stdio", "command": [sys.executable, str(HERE / "rag_mcp_server.py")]}
    s = Services.build(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db",
            external_mcp=[cfg],
            rag_mcp_server="rag",
            rag_mcp_tool="search",
            rag_mcp_args={"query": "{query}"},
        )
    )
    try:
        await init_db(s.engine)
        async with s.sm() as session:
            await s.kb.seed(session)
            events = []

            async def tracer(e):
                events.append(e)

            hits = await s.kb.search(session, "安装孔 直径", kinds=["rule"], k=5, tracer=tracer)
            assert any(h.title == "企业规范：孔位" and "8.5mm" in h.text for h in hits)
            assert any(e["name"] == "mcp:rag" for e in events)
            # API kinds are never sent to the company RAG
            assert not [h for h in await s.kb.search(session, "AddNewPointCoord", kinds=["api"]) if h.title.startswith("企业")]
        st = await s.external.status()
        assert st == [{"name": "rag", "ok": True, "tools": ["search"]}]
    finally:
        await s.aclose()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_streamable_http_external_mcp(tmp_path):
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "kbe_platform.mcp_servers.code", "--transport", "streamable-http", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        ext = ExternalMcp({"name": "code", "transport": "http", "url": f"http://127.0.0.1:{port}/mcp"})
        tools = [t["name"] for t in await ext.tools()]
        assert {"code_check", "code_assemble"} <= set(tools)
        r = await ext.call("code_check", {"code": "Sub KBEMain()\n MsgBox 1\nEnd Sub"})
        assert r["ok"] is False and any(i["code"] == "interactive" for i in r["issues"])
        await ext.close()
    finally:
        proc.terminate()
        proc.wait(10)


async def test_unknown_external_server():
    from kbe_platform.nodes.external import ExternalMcpManager
    from kbe_platform.nodes.mcp_client import McpError

    with pytest.raises(McpError):
        ExternalMcpManager([]).get("missing")
