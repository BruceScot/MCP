"""AI inside a running KBE program: run tokens, Kbe.Ask / Kbe.Look / Kbe.Agent endpoints (fake model, fake node)."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from kbe_platform.config import Settings
from kbe_platform.runtime_ai import TOKENS, program_env


class FakeMcp:
    def __init__(self) -> None:
        self.ready = asyncio.Event()
        self.ready.set()
        self.calls: list[tuple[str, dict]] = []
        self.tools = [
            {"name": "catia_status", "description": "Status.", "_meta": {"catia-mcp/group": "session", "catia-mcp/tier": "read"}},
            {
                "name": "catia_move_component",
                "description": "Move a component.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"instance": {"type": "string"}, "translation": {"type": "array"}},
                },
                "_meta": {"catia-mcp/group": "assembly", "catia-mcp/tier": "write"},
            },
            {
                "name": "catia_run_macro",
                "description": "Run a macro.",
                "_meta": {"catia-mcp/group": "script", "catia-mcp/tier": "macro"},
            },
        ]

    async def call_tool(self, name: str, args: dict[str, Any], timeout: float = 60, images=None) -> Any:
        self.calls.append((name, args))
        return {"ok": True, "document": "Product1.CATProduct"} if name == "catia_status" else {"ok": True}


class FakeConn:
    user_id, node_id, hostname, username, ip = 1, 7, "pc", "alice", ""
    server_url = "http://127.0.0.1:8080"

    def __init__(self) -> None:
        self.mcp = FakeMcp()
        self.notes: list[str] = []

    def note(self, kind: str, text: str, ok: bool = True) -> None:
        self.notes.append(text)


def test_a_program_run_gets_a_token_only_while_it_runs():
    conn = FakeConn()
    spec = {"name": "catia_run_program", "inputSchema": {"properties": {"path": {}, "env": {}}}}

    async def go():
        async with program_env(conn, spec, 5, "任务 #5") as extra:
            token = extra["env"]["KBE_RUN_TOKEN"]
            assert extra["env"]["KBE_SERVER"] == "http://127.0.0.1:8080"
            g = TOKENS.get(token)
            assert g and (g.user_id, g.node_id, g.task_id) == (1, 7, 5)
        assert TOKENS.get(token) is None  # ends with the run
        old = {"name": "catia_run_program", "inputSchema": {"properties": {"path": {}}}}
        async with program_env(conn, old, 5, "x") as extra:  # an older catia-mcp: no env parameter, no token
            assert extra == {}

    asyncio.run(go())


def test_ask_look_and_agent_with_confirmation(tmp_path):
    from fastapi.testclient import TestClient

    from kbe_platform.main import create_app

    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "d", llm_provider="fake"),
        start_engine=False,
    )
    with TestClient(app) as c:
        svc = app.state.svc
        conn = FakeConn()
        svc.hub.conns[conn.node_id] = conn
        token = TOKENS.issue(conn.user_id, conn.node_id, None, "工具运行")
        h = {"X-KBE-Run": token}
        try:
            assert c.post("/api/runtime/ask", json={"question": "q"}).status_code == 401  # no token
            assert c.post("/api/runtime/ask", json={"question": "q"}, headers={"X-KBE-Run": "bogus"}).status_code == 401

            r = c.post("/api/runtime/ask", json={"question": "销孔间距取多少？", "context": "测得 119.98"}, headers=h)
            assert r.status_code == 200 and r.text.startswith("OK\n12 mm\n"), r.text

            img = base64.b64encode(b"\xff\xd8 not really a jpeg").decode()
            r = c.post("/api/runtime/look", json={"question": "几个孔？", "image_b64": img}, headers=h)
            assert r.text.startswith("ERROR\n") and "视觉模型" in r.text  # no vision model configured

            # the AI wants to change the model: the program shows the plan, nothing ran yet
            r = c.post("/api/runtime/agent", json={"goal": "把零件移动到位"}, headers=h)
            assert r.text.startswith("PENDING\n") and "catia_move_component" in r.text, r.text
            assert ("catia_move_component", {"instance": "Part1.1", "translation": [10, 0, 0]}) not in conn.mcp.calls
            r = c.post("/api/runtime/agent/confirm", json={"approve": True}, headers=h)
            assert ("catia_move_component", {"instance": "Part1.1", "translation": [10, 0, 0]}) in conn.mcp.calls
            assert r.text.startswith("DONE\n"), r.text
            assert c.post("/api/runtime/agent/confirm", json={"approve": True}, headers=h).text.startswith("ERROR")
            # the conversation window: after a conclusion the designer asks again, the AI keeps the history
            r = c.post("/api/runtime/agent/message", json={"text": "再往 X 移 5 mm"}, headers=h)
            assert r.text.split("\n", 1)[0] in {"PENDING", "DONE"}, r.text
            if r.text.startswith("PENDING"):  # a new instruction instead of the planned step
                r = c.post("/api/runtime/agent/message", json={"text": "算了，不用移"}, headers=h)
                assert r.text.split("\n", 1)[0] in {"PENDING", "DONE"}, r.text

            # refused without an opinion: stops
            assert c.post("/api/runtime/agent", json={"goal": "再移动一次"}, headers=h).text.startswith("PENDING")
            r = c.post("/api/runtime/agent/confirm", json={"approve": False}, headers=h)
            assert (
                r.text.startswith("CANCELLED")
                and conn.mcp.calls.count(("catia_move_component", {"instance": "Part1.1", "translation": [10, 0, 0]})) == 1
            )
            assert any("Kbe.Agent" in n for n in conn.notes)
            assert c.post("/api/runtime/agent/message", json={"text": "还在吗"}, headers=h).text.startswith("ERROR")

            trace = c.portal.call(_runtime_trace, svc)
            assert {"runtime_ask", "runtime_agent"} <= {e for e in trace}
        finally:
            TOKENS.revoke(token)
        assert c.post("/api/runtime/ask", json={"question": "q"}, headers=h).status_code == 401  # run ended


async def _runtime_trace(svc) -> set[str]:
    from sqlalchemy import select

    from kbe_platform.models import TraceEvent

    async with svc.sm() as s:
        rows = (await s.execute(select(TraceEvent).where(TraceEvent.stage == "runtime"))).scalars()
        return {r.name for r in rows}
