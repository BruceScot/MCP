"""End to end: HTTP API + workflow engine + real KBE Bridge (WebSocket) + CATIA simulator (MCP stdio) + fake LLM.

Covers: requirement -> spec approval -> plan -> generate (static error) -> repair -> check -> test spec
-> run in "CATIA" through the bridge -> verify -> review -> publish -> knowledge learned; plus the assistant.
"""

from __future__ import annotations

import asyncio
import io
import json
import socket
import sqlite3
import threading
import time
import zipfile

import httpx
import pytest
import uvicorn

pytest.importorskip("kbe_bridge")
from kbe_bridge.config import BridgeConfig  # noqa: E402
from kbe_bridge.relay import Bridge  # noqa: E402

from kbe_platform.api.serializers import HIDDEN  # noqa: E402
from kbe_platform.config import Settings  # noqa: E402
from kbe_platform.main import create_app  # noqa: E402

ADMIN = {"X-KBE-User": "dev"}  # an administrator: knowledge base, code, call details, code review


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def _automatic_tests(monkeypatch):
    """These pipelines run against the simulated CATIA: the automatic test, not the designer's manual default."""
    from kbe_platform.workflow import designer_test

    monkeypatch.setattr(designer_test, "default_mode", lambda spec_text, lang, stack: "auto")


@pytest.fixture
def server(tmp_path):
    port = free_port()
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db",
        data_dir=tmp_path / "data",
        llm_provider="fake",
        poll_interval_s=0.05,
        requeue_interval_s=0.5,
        macro_encoding="utf-8",
    )
    app = create_app(settings)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", tmp_path
    srv.should_exit = True
    th.join(10)


async def wait_status(c: httpx.AsyncClient, tid: int, statuses: set[str], timeout: float = 30) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        t = (await c.get(f"/api/tasks/{tid}")).json()
        if t["status"] in statuses:
            return t
        await asyncio.sleep(0.1)
    raise AssertionError(f"task {tid} stuck in {t['stage']}/{t['status']}: {t['message']}")


async def _json(c: httpx.AsyncClient, url: str):
    return (await c.get(url, headers=ADMIN if url.startswith("/api/kb") else None)).json()


async def wait_until(get, ok, timeout: float = 30):
    """Poll ``await get()`` until ``ok(value)``."""
    t0 = time.monotonic()
    value = None
    while time.monotonic() - t0 < timeout:
        value = await get()
        if ok(value):
            return value
        await asyncio.sleep(0.2)
    raise AssertionError(f"condition not met within {timeout}s: {value}")


async def test_full_pipeline_with_bridge(server):
    base, tmp = server
    headers = {"X-KBE-User": "alice"}
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        r = (
            await c.post("/api/requirements", json={"title": "批量创建坐标点", "description": "在零件中沿X方向等间距创建N个点"})
        ).json()
        tid = r["task"]["id"]

        t = await wait_status(c, tid, {"waiting_human"})
        assert t["stage"] == "spec_review" and t["context"]["spec"]["title"] == "批量创建坐标点"
        # discuss the spec with the model like any other stage (it searches the knowledge base), conclude, revise
        assert (await c.post(f"/api/tasks/{tid}/spec-revise", json={})).status_code == 409  # nothing discussed yet
        edited = dict(t["context"]["spec"], summary="设计师在编辑器里改过的概述")
        r = (await c.post(f"/api/tasks/{tid}/chat", json={"message": "验收标准够不够？", "spec": edited})).json()
        assert "KBE_Points" in r["answer"] and r["steps"][0]["tool"] == "kb_search"
        assert [(m["role"], m["stage"]) for m in r["history"]] == [("user", "spec_review"), ("assistant", "spec_review")]
        conclusion = (await c.post(f"/api/tasks/{tid}/chat-conclude")).json()["text"]
        body = {"spec": edited, "instruction": conclusion}
        revised = (await c.post(f"/api/tasks/{tid}/spec-revise", json=body)).json()["spec"]
        assert revised["summary"] == edited["summary"]  # the revision starts from the editor content
        assert revised["acceptance"][-1] == "几何集 KBE_Points 中的点数等于参数 Count"
        t = (await c.get(f"/api/tasks/{tid}")).json()
        assert t["context"]["spec"] == revised  # the revision is the current spec at once, as a new version
        versions = t["context"]["spec_versions"]
        assert [(v["version"], v["source"], v["by"]) for v in versions] == [(1, "generate", ""), (2, "revise", "alice")]
        assert versions[1]["note"] == conclusion.strip()[:1000] and versions[1]["created_at"]
        # 12-23: what was typed before submitting is in the discussion, and the submission in 过程与讨论
        assert [m["role"] for m in t["context"]["task_chat"]] == ["user", "assistant", "user"]
        assert t["context"]["task_chat"][-1]["content"] == conclusion.strip()
        assert any(e["kind"] == "designer" and "生成规格 v2" in e["title"] for e in t["context"]["journal"])
        assert t["approvals"][-1]["decision"] == "spec_revise"
        trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
        assert {"spec_chat", "spec_revise"} <= {e["name"] for e in trace if e["stage"] == "spec_review"}
        # task 15: a reply after the latest version is not in the spec yet: confirming asks first
        await c.post(f"/api/tasks/{tid}/chat", json={"message": "数量上限要不要写？"})
        r = await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        assert r.status_code == 409 and "还没有写进规格" in r.json()["detail"]
        body = {"comment": "ok", "ignore_discussion": True}
        assert (await c.post(f"/api/tasks/{tid}/approve", json=body, headers=ADMIN)).status_code == 200
        t = (await c.get(f"/api/tasks/{tid}")).json()
        assert t["context"]["spec"]["acceptance"] == revised["acceptance"] and len(t["context"]["spec_versions"]) == 2
        assert (await c.post(f"/api/tasks/{tid}/spec-revise", json={})).status_code == 409  # spec confirmed

        # no node yet -> the task waits for one after passing the static checks
        t = await wait_status(c, tid, {"waiting_node"})
        versions = t["code_versions"]
        assert [v["source"] for v in versions] == ["generate", "repair"]
        assert versions[0]["check"]["ok"] is False and versions[1]["check"]["ok"] is True
        assert t["context"]["test_spec"]["assertions"][0]["type"] == "macro_ok"

        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work",
                consent="auto",
                fake_catia=True,
                hostname="pc-alice",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=40)
            assert t["stage"] == "review", t["message"]
            run = t["test_runs"][-1]
            assert run["ok"], run["assertions"]
            assert "RESULT PointCount=3" in run["log"]
            assert (tmp / "work" / run["run_dir"] / "kbe_test.CATScript").exists()
            assert (tmp / "work" / run["run_dir"] / "test_model.CATPart").exists()
            # the error-input scenario ran on the reopened model and the tool refused as expected
            scen = [r for r in run["assertions"] if r.get("scenario") == "数量为 0 时报错"]
            assert [r["assertion"]["type"] for r in scen] == ["macro_error", "object_count"], run["assertions"]
            assert "Count" in scen[0]["detail"] and all(r["ok"] for r in scen)
            assert (tmp / "work" / run["run_dir"] / "run_s1.log").exists()
            trace = (await c.get(f"/api/tasks/{tid}/trace", params={"full": True}, headers=ADMIN)).json()
            prep = [e for e in trace if e["name"] == "catia_batch" and e["stage"] == "execute"]
            assert any("KBE_Other" in json.dumps(e["input"]) for e in prep)  # the scenario's own setup ran first

            nodes = (await c.get("/api/nodes")).json()
            assert nodes[0]["online"] and nodes[0]["live"]["mcp_ready"]

            chat = (
                await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "现在打开了什么？"}]})
            ).json()
            assert chat["steps"][0]["tool"] == "catia_status" and chat["steps"][0]["ok"]

            # CATIA console: grouped tools (all of the node's), read-only tools run directly, model changes wait
            info = (await c.get("/api/assistant/tools")).json()
            assert info["node"]["ready"]
            groups = {g["group"]: {x["name"]: x for x in g["tools"]} for g in info["groups"]}
            assert groups["assembly"]["catia_move_component"]["confirm"] is True
            assert groups["assembly"]["catia_check_interference"]["confirm"] is False
            st = (await c.post("/api/assistant/status")).json()
            assert st["catia"]["catia"]["label"].startswith("V5R34")

            history = [{"role": "user", "content": "把 Part1.1 沿 X 移动 10 mm"}]
            r = (await c.post("/api/assistant/chat", json={"messages": history})).json()
            assert r["pending"]["tool"] == "catia_move_component" and r["pending"]["group"] == "assembly"
            assert r["answer"] == "把 Part1.1 沿 X 移动 10 mm" and not r["steps"]
            clash = (
                await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "检查当前装配有没有干涉"}]})
            ).json()
            assert clash["pending"] is None  # read-only: not asked

            history.append({"role": "assistant", "content": r["answer"]})
            r = (
                await c.post(
                    "/api/assistant/chat",
                    json={"messages": history, "confirmed": {"tool": r["pending"]["tool"], "args": r["pending"]["args"]}},
                )
            ).json()
            assert r["steps"][0]["confirmed"] and r["steps"][0]["ok"] and '"origin": [10.0, 0.0, 0.0]' in r["steps"][0]["result"]
            assert r["steps"][1]["tool"] == "catia_screenshot" and r["pending"] is None
            assert r["images"][0]["mimeType"] == "image/png" and len(r["images"][0]["data"]) > 100
            bad = await c.post(
                "/api/assistant/chat",
                json={"messages": history, "confirmed": {"tool": "catia_no_such_tool", "args": {}}},
            )
            assert bad.status_code == 409  # unknown tools cannot be confirmed
            # the exported assistant log carries this user's model and tool calls
            trace = (await c.get("/api/assistant/trace")).json()
            assert any(t["kind"] == "tool" and t["name"] == "catia_move_component" for t in trace)
            assert any(t["kind"] == "llm" for t in trace)
            later = (await c.get("/api/assistant/trace", params={"since": "2999-01-01T00:00:00Z"})).json()
            assert later == []  # cleared conversation: the exported log starts after it
            other = (await c.get("/api/assistant/trace", headers={"X-KBE-User": "someone-else"})).json()
            assert other == []

            # several model changes for one request: one catia_batch, confirmed once, every step on the card
            ask = [{"role": "user", "content": "画一条样条曲线"}]
            r = (await c.post("/api/assistant/chat", json={"messages": ask})).json()
            plan = r["pending"]
            assert plan["tool"] == "catia_batch" and plan["tier"] == "write"
            assert [st["tool"] for st in plan["steps"]] == ["catia_gsd_point"] * 3 + ["catia_gsd_spline"]
            assert all(st["title"] and st["tier"] == "write" for st in plan["steps"])
            ask.append({"role": "assistant", "content": r["answer"]})
            ok_plan = {"tool": plan["tool"], "args": plan["args"]}
            # no part open yet: the batch stops at step 1 and the confirmed call is reported as failed
            r = (await c.post("/api/assistant/chat", json={"messages": ask, "confirmed": ok_plan})).json()
            assert r["steps"][0]["confirmed"] and r["steps"][0]["ok"] is False, r["steps"][0]
            new_part = {"tool": "catia_new_part", "args": {}}  # the points need an open part
            assert (await c.post("/api/assistant/chat", json={"messages": ask, "confirmed": new_part})).status_code == 200
            r = (await c.post("/api/assistant/chat", json={"messages": ask, "confirmed": ok_plan})).json()
            assert r["steps"][0]["tool"] == "catia_batch" and r["steps"][0]["confirmed"] and r["steps"][0]["ok"]
            assert '"failed": 0' in r["steps"][0]["result"], r["steps"][0]["result"]

            # the open design model -> a case, rules and a recipe, all waiting for an administrator's review
            mk = (await c.post("/api/assistant/model-knowledge", json={"note": "定位点"})).json()
            assert [d["kind"] for d in mk["drafts"]] == ["case", "rule", "recipe"], mk
            assert all(d["status"] == "pending" for d in mk["drafts"]) and mk["questions"]
            assert mk["images"] and mk["document"].endswith(".CATPart")
            assert mk["relations"] and mk["order"]  # what each element is built from decides the order
            case = (await c.get(f"/api/kb/docs/{mk['drafts'][0]['id']}", headers=ADMIN)).json()
            assert "建模顺序" in case["chunks_text"][0] and "KBE_Line ← P1" in case["chunks_text"][0]
            ids = [d["id"] for d in mk["drafts"]]
            assert (await c.post("/api/kb/docs/delete", json={"ids": ids}, headers=ADMIN)).status_code == 200

            # the model wrongly says no tool reads point coordinates: checked against the catalog, nothing is filed
            r = (await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "读取点 P1 的坐标"}]})).json()
            assert r["capability_request"] is None and "catia_measure" in r["answer"], r
            assert (await c.get("/api/capabilities")).json()["requests"] == []
            rev = (await c.get("/api/semantics/review", headers={"X-KBE-User": "dev"})).json()
            assert rev["rechecked"][0]["where"] == "设计助手" and rev["rechecked"][0]["tools"] == ["catia_measure"]
            assert (await c.get("/api/semantics/review")).status_code == 403  # administrators only

            # no tool can do it: the assistant pauses and files a capability request for the administrators
            r = (await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "生成装配爆炸图"}]})).json()
            req = r["capability_request"]
            assert req and f"#{req['request_id']}" in r["answer"] and r["pending"] is None
            mine = (await c.get("/api/capabilities")).json()
            assert not mine["admin"] and mine["requests"][0]["requested_by"] == "alice"
            admin = {"X-KBE-User": "dev"}
            note = (await c.get("/api/notifications", headers=admin)).json()
            assert note["unread"] >= 1 and "生成装配爆炸图" in note["items"][0]["title"] and "alice" in note["items"][0]["body"]
            rid = req["request_id"]
            accept = {"action": "accept", "tool_names": ["catia_status"]}
            assert (await c.post(f"/api/capabilities/{rid}", json=accept)).status_code == 403  # alice is not an admin
            # the tool is already on the connected node (published without downtime): published at once, alice notified
            r = await c.post(f"/api/capabilities/{rid}", json=accept, headers=admin)
            assert r.json()["status"] == "published"
            note = (await c.get("/api/notifications")).json()
            assert note["unread"] == 1 and note["items"][0]["kind"] == "capability_published"
            assert note["items"][0]["link"] == "/assistant"
            assert (await c.post("/api/notifications/read", json={})).status_code == 200
            assert (await c.get("/api/notifications")).json()["unread"] == 0

            assert (await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)).status_code == 200
            t = await wait_status(c, tid, {"done"})
            # the admin's operation log: alice's bridge, her CATIA jobs and web actions, with her address
            log = (await c.get("/api/activity", headers={"X-KBE-User": "dev"})).json()["entries"]
            mine = [e for e in log if e["user"] == "alice" and e["ip"] == "127.0.0.1"]  # other tests share the log
            assert any(e["kind"] == "bridge" and "已连接" in e["text"] for e in mine)
            assert any(e["kind"] == "catia" and e["text"].startswith("完成") for e in mine)
            assert any(e["kind"] == "web" and f"/api/tasks/{tid}/" in e["text"] for e in mine)
            assert (await c.get("/api/activity")).status_code == 403
            assert (await c.get("/api/nodes")).json()[0]["ip"] == "127.0.0.1"
            toks = (await c.get("/api/bridge-tokens", headers={"X-KBE-User": "dev"})).json()  # admin: everybody's
            used = [t for t in toks if t["user"] == "alice" and t["last_used_at"]]
            assert used and used[0]["last_ip"] == "127.0.0.1" and used[0]["last_host"]
            assert all(t["user"] == "alice" for t in (await c.get("/api/bridge-tokens")).json())
            rel = (await c.get("/api/releases", headers={"X-KBE-User": "dev"})).json()[0]
            assert set(rel["files"]) >= {"README.md", "test_spec.json"} and any(f.endswith(".bas") for f in rel["files"])
            bas = next(f for f in rel["files"] if f.endswith(".bas"))
            body = (await c.get(f"/api/releases/{rel['id']}/files/{bas}", headers={"X-KBE-User": "dev"})).text
            assert body.lstrip("﻿").startswith("Attribute VB_Name")

            stats = (await c.get("/api/kb/stats", headers=ADMIN)).json()
            assert stats["docs"].get("case") == 1 and stats["docs"].get("errorfix") == 1
            # learned knowledge waits for an administrator; it is not retrieved until approved
            assert (await c.get("/api/kb/review/count", headers=ADMIN)).json()["pending"] == 2
            queue = (await c.get("/api/kb/review", headers=ADMIN)).json()
            case = next(d for d in queue if d["kind"] == "case")
            assert case["task_id"] == tid and case["language"] == "catscript" and case["status"] == "pending"
            hits = (await c.get("/api/kb/search", params={"q": case["text"][:200], "kinds": "case"}, headers=ADMIN)).json()
            assert not hits
            r = await c.post(f"/api/kb/review/{case['id']}", json={"decision": "approve"})  # alice is not an admin
            assert r.status_code == 403
            r = await c.post(
                f"/api/kb/review/{case['id']}", json={"decision": "approve", "comment": "ok"}, headers={"X-KBE-User": "dev"}
            )
            assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["authority"] == 2
            hits = (await c.get("/api/kb/search", params={"q": case["text"][:200], "kinds": "case"}, headers=ADMIN)).json()
            assert hits and hits[0]["doc_id"] == case["id"] and hits[0]["authority"] == 2
            assert (await c.get("/api/kb/review/count", headers=ADMIN)).json()["pending"] == 1
            # the queue comes a page at a time, filtered by kind; several items are decided at once
            r = await c.get("/api/kb/review", params={"kind": "errorfix", "size": 1}, headers=ADMIN)
            assert r.headers["X-Total-Count"] == "1" and [d["kind"] for d in r.json()] == ["errorfix"]
            assert (await c.get("/api/kb/review", params={"kind": "case"}, headers=ADMIN)).json() == []
            fix_id = r.json()[0]["id"]
            batch = {"ids": [fix_id], "decision": "reject", "comment": "dup"}
            assert (await c.post("/api/kb/review/batch", json=batch)).status_code == 403
            r = await c.post("/api/kb/review/batch", json=batch, headers={"X-KBE-User": "dev"})
            assert r.json() == {"done": 1, "skipped": 0}
            assert (await c.get("/api/kb/review/count", headers=ADMIN)).json()["pending"] == 0
            assert [d["id"] for d in (await c.get("/api/kb/review", params={"status": "rejected"}, headers=ADMIN)).json()] == [
                fix_id
            ]
            r = await c.post("/api/kb/review/batch", json={**batch, "decision": "approve"}, headers={"X-KBE-User": "dev"})
            assert r.json()["done"] == 1 and (await c.get("/api/kb/review/count", headers=ADMIN)).json()["pending"] == 0
            # an approved entry is corrected later from the knowledge page: new text, still approved
            edit = {"decision": "approve", "title": "修正后的经验", "content": "修正后的内容 FixedNote", "comment": "edit"}
            r = await c.post(f"/api/kb/review/{fix_id}", json=edit, headers={"X-KBE-User": "dev"})
            assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["title"] == "修正后的经验"
            assert (await c.get(f"/api/kb/docs/{fix_id}", headers=ADMIN)).json()["chunks_text"] == [
                "修正后的经验\n修正后的内容 FixedNote"
            ]
            trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
            kinds = {e["kind"] for e in trace}
            assert {"llm", "rag", "check", "tool", "info"} <= kinds

            # code that waits for a selection in CATIA cannot be tested unattended: stop with a reason, no repair
            code = (
                "Sub KBEMain()\n    Dim sel\n    Set sel = CATIA.ActiveDocument.Selection\n"
                '    st = sel.SelectElement2(f, "选择面", False)\nEnd Sub'
            )
            assert (await c.post(f"/api/tasks/{tid}/code", json={"code": code}, headers=ADMIN)).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"})
            assert t["stage"] == "review" and "SelectElement2" in t["message"] and "已停止自动处理" in t["message"]
            assert t["context"]["blocker"]["category"] == "interactive" and t["repair_round"] == 0
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_rejected_token_and_reject_flow(server):
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, timeout=30) as c:
        bridge = Bridge(
            BridgeConfig(server_url=base.replace("http", "ws") + "/ws/bridge", token="bogus", workdir=tmp / "w2", fake_catia=True)
        )
        from kbe_bridge.relay import Rejected

        with pytest.raises(Rejected):
            await bridge.session()

        tid = (await c.post("/api/requirements", json={"title": "x", "description": "y"})).json()["task"]["id"]
        await wait_status(c, tid, {"waiting_human"})
        assert (await c.post(f"/api/tasks/{tid}/reject", json={"comment": ""}, headers=ADMIN)).status_code == 409
        assert (await c.post(f"/api/tasks/{tid}/reject", json={"comment": "数量默认值改为 10"}, headers=ADMIN)).status_code == 200
        t = await wait_status(c, tid, {"waiting_human"})
        assert t["stage"] == "spec_review" and len(t["approvals"]) == 1
        assert (await c.post(f"/api/tasks/{tid}/cancel")).status_code == 200
        chk = (await c.post("/api/tasks/check", json={"code": "Sub KBEMain()\n MsgBox 1\nEnd Sub"})).json()
        assert not chk["ok"]


@pytest.mark.parametrize("language", ["csharp", "vbnet"])
async def test_dotnet_pipeline(server, language):
    """C# (real mcs when installed, else simulated) / VB.NET (simulated compiler): compile error -> repair -> run."""
    base, tmp = server
    headers = {"X-KBE-User": f"u_{language}"}
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / f"work_{language}",
                consent="auto",
                fake_catia=True,
                hostname=f"pc-{language}",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            tid = (
                await c.post(
                    "/api/requirements", json={"title": "批量创建坐标点", "description": "沿X方向创建N个点", "language": language}
                )
            ).json()["task"]["id"]
            await wait_status(c, tid, {"waiting_human"})
            await wait_until(lambda: _json(c, "/api/nodes"), lambda n: n and n[0]["live"].get("mcp_ready"))
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review", t["message"]
            versions = t["code_versions"]
            if language == "csharp":  # first version has an int <- double conversion only the compiler finds
                assert [v["source"] for v in versions] == ["generate", "repair"]
                assert not versions[0]["check"]["ok"]
                assert any(i["code"] == "CS0266" for i in versions[0]["check"]["issues"])
            assert versions[-1]["check"]["ok"] and versions[-1]["check"]["compiled"]
            run = t["test_runs"][-1]
            assert run["ok"], run["assertions"]
            assert "RESULT PointCount=3" in run["log"]
            if language == "csharp":  # Kbe.Ask: the program asked the platform's model with this run's token
                assert "RESULT AiAnswer=12 mm" in run["log"], run["log"]
                trace = (await c.get(f"/api/tasks/{tid}/trace", params={"full": True}, headers=ADMIN)).json()
                runs = [e for e in trace if e["name"] == "catia_run_program"]
                assert runs and runs[-1]["input"]["env"]["KBE_RUN_TOKEN"] == "***", runs[-1]["input"]
            exe = tmp / f"work_{language}" / run["run_dir"] / "bin" / "KbeTool.exe"
            assert exe.exists()
            full = (await c.get(f"/api/tasks/{tid}/code/{versions[-1]['version']}/full", headers=ADMIN)).json()
            assert full["language"] == language and "KbeHost" in full["source"]

            # the designer runs the compiled version by hand (dialog shown, log kept); the task stays in review
            manual = (await c.post(f"/api/tasks/{tid}/run", json={})).json()
            # it works on what is open in CATIA: the test model was closed, so the simulator has no document
            assert not manual["ok"] and "No active document" in manual["error"] and "START" in manual["log"], manual
            t = (await c.get(f"/api/tasks/{tid}")).json()
            assert (t["stage"], t["status"]) == ("review", "waiting_human")
            assert t["context"]["manual_runs"][-1]["version"] == versions[-1]["version"]
            first = (await c.post(f"/api/tasks/{tid}/run", json={"version": versions[0]["version"]})).json()
            if language == "csharp":  # the first version did not compile
                assert "没有编译通过" in first["detail"]

            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            await wait_status(c, tid, {"done"})
            rel = next(r for r in (await c.get("/api/releases", headers={"X-KBE-User": "dev"})).json() if r["task_id"] == tid)
            ext = "vb" if language == "vbnet" else "cs"
            assert {f"KbeTool.{ext}", "KbeRuntime.cs", "build.cmd", "KbeTool.exe", "Kbe.Runtime.dll"} <= set(rel["files"])
            if language == "csharp":
                await _optimize_published_tool(c, tid, rel)
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def _optimize_published_tool(c: httpx.AsyncClient, tid: int, v1: dict) -> None:
    """Optimise a published tool: back to repair, published again as v2; a second optimisation is cancelled."""
    assert v1["current"] and v1["notes"] == "首次发布"
    n_code = len((await c.get(f"/api/tasks/{tid}")).json()["code_versions"])
    r = await c.post(f"/api/tasks/{tid}/optimize", json={"request": "点数改为 5 个"})
    assert r.status_code == 200, r.text
    t = (await c.get(f"/api/tasks/{tid}")).json()
    assert t["stage"] == "repair" and t["context"]["optimizing"]["release_version"] == 1
    assert "context" not in t["context"]["optimizing"]  # the saved state is not sent to the page
    t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
    assert t["stage"] == "review", t["message"]
    assert len(t["code_versions"]) > n_code
    await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
    t = await wait_status(c, tid, {"done"})
    assert "optimizing" not in t["context"]
    rels = sorted((r for r in (await _json(c, "/api/releases")) if r["task_id"] == tid), key=lambda r: r["version"])
    assert [r["version"] for r in rels] == [1, 2] and [r["current"] for r in rels] == [False, True]
    assert rels[1]["notes"] == "优化（基于 v1）：点数改为 5 个"
    assert [r["current"] for r in t["releases"]] == [False, True]

    # a second optimisation is cancelled: its code is deleted and the task is back as published
    n_code = len(t["code_versions"])
    await c.post(f"/api/tasks/{tid}/optimize", json={"request": "再加一个按钮"})
    await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
    r = await c.post(f"/api/tasks/{tid}/optimize/cancel")
    assert r.status_code == 200, r.text
    t = (await c.get(f"/api/tasks/{tid}")).json()
    assert (t["stage"], t["status"]) == ("done", "done") and "optimizing" not in t["context"]
    assert len(t["code_versions"]) == n_code
    assert t["context"]["journal"][-1]["title"] == "取消优化，恢复到已发布的 v2"
    assert (await c.post(f"/api/tasks/{tid}/optimize/cancel")).status_code == 409

    # roll back: the admin makes v1 current again
    assert (await c.post(f"/api/releases/{rels[0]['id']}/current", headers=ADMIN)).status_code == 200
    rels = sorted((r for r in (await _json(c, "/api/releases")) if r["task_id"] == tid), key=lambda r: r["version"])
    assert [r["current"] for r in rels] == [True, False]


RECORDED_MACRO = """Language="VBSCRIPT"
Sub CATMain()
Set partDocument1 = CATIA.ActiveDocument
Set part1 = partDocument1.Part
Set hybridShapeFactory1 = part1.HybridShapeFactory
Set hybridShapePointCoord1 = hybridShapeFactory1.AddNewPointCoord(10.000000, 0.000000, 0.000000)
Set hybridBodies1 = part1.HybridBodies
Set hybridBody1 = hybridBodies1.Item("Geometrical Set.1")
hybridBody1.AppendHybridShape hybridShapePointCoord1
part1.InWorkObject = hybridShapePointCoord1
part1.Update
End Sub
"""


async def test_python_automation_pipeline(server):
    """Python Automation script: static check finds a C# helper name -> repair -> run with python on the node -> release.
    Operation recipes: a recorded macro and a textbook section become drafts; once approved they reach generation;
    the released tool leaves a recipe draft of its own."""
    base, tmp = server
    headers = {"X-KBE-User": "u_pyauto"}
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_pyauto",
                consent="auto",
                fake_catia=True,
                hostname="pc-pyauto",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            admin = {"X-KBE-User": "dev"}
            # official samples: approved at once when every member of the chain is in the sample and the recipe is new
            sample = (
                "Sub CATMain()\nSet part = CATIA.ActiveDocument.Part\n"
                "Set p = part.HybridShapeFactory.AddNewPointCoord(1, 2, 3)\nbody.AppendHybridShape p\npart.Update"
            )
            full = {"kind": "doc", "title": "CAAGsiPoint.CATScript", "content": sample + "\nSet b = part.HybridBodies.Add()"}
            short = {"kind": "doc", "title": "CAAGsiPointShort", "content": sample.replace("Sub CATMain()\n", "")}
            ids = [(await c.post("/api/kb/docs", json=d, headers=ADMIN)).json()["id"] for d in (full, short)]
            auto = (await c.post("/api/kb/recipes/from-docs", json={"doc_ids": ids, "auto_approve": True}, headers=admin)).json()
            assert [(a["approved"], a["unsupported"]) for a in auto] == [(True, []), (False, ["HybridBodies", "Add"])]
            assert auto[0]["recipe"]["status"] == "approved" and auto[1]["recipe"]["status"] == "pending"
            assert auto[1]["duplicate_of"]["id"] == auto[0]["recipe"]["id"]  # same call chain as the first
            # which documents have recipes; macro samples (a CATMain entry point); the rest of the filter in one job
            listed = (await c.get("/api/kb/docs", params={"made": "yes", "kind": "doc"}, headers=ADMIN)).json()
            rids = [a["recipe"]["id"] for a in auto]
            assert {d["id"]: d["recipes"] for d in listed} == {ids[0]: [rids[0]], ids[1]: [rids[1]]}
            assert [d["id"] for d in (await c.get("/api/kb/docs", params={"samples": True}, headers=ADMIN)).json()] == [ids[0]]
            job = (await c.post("/api/kb/recipes/from-docs/job", json={"samples": True}, headers=admin)).json()
            finished = lambda js: js[0]["id"] == job["id"] and js[0]["state"] == "done"  # noqa: E731
            done = await wait_until(lambda: _json(c, "/api/kb/jobs"), finished)
            assert done[0]["result"]["skipped"] == 1 and done[0]["result"]["drafted"] == 0  # already has a recipe
            groups = (await c.get("/api/kb/recipes/duplicates", headers=admin)).json()
            assert [[r["id"] for r in g] for g in groups] == [[auto[0]["recipe"]["id"], auto[1]["recipe"]["id"]]]
            assert (await c.post("/api/kb/docs/delete", json={"ids": [auto[1]["recipe"]["id"]]})).status_code == 403
            gone = (await c.post("/api/kb/docs/delete", json={"ids": [auto[1]["recipe"]["id"]]}, headers=admin)).json()
            assert gone == {"deleted": 1, "skipped": 0}

            macro = {"title": "创建坐标点", "description": "录制：插入点，坐标 10,0,0", "code": RECORDED_MACRO}
            recipe = (await c.post("/api/kb/recipes/from-macro", json=macro, headers=ADMIN)).json()
            assert recipe["kind"] == "recipe" and recipe["status"] == "pending" and "录制宏" in recipe["title"]
            no_chain = {"code": 'Sub CATMain()\n  CATIA.StartWorkbench "PrtCfg"\nEnd Sub'}
            assert (await c.post("/api/kb/recipes/from-macro", json=no_chain, headers=ADMIN)).status_code == 422
            book = {"kind": "doc", "title": "教材 3.2 草图", "content": "草图的约束只在界面中操作，本节不涉及编程。"}
            doc = (await c.post("/api/kb/docs", json=book, headers=ADMIN)).json()
            drafts = (await c.post("/api/kb/recipes/from-docs", json={"doc_ids": [doc["id"]]}, headers=admin)).json()
            assert drafts == [{"doc_id": doc["id"], "ok": False, "error": "没有调用链"}]
            assert (await c.post("/api/kb/recipes/from-docs", json={"doc_ids": [doc["id"]]})).status_code == 403
            ok = await c.post(f"/api/kb/review/{recipe['id']}", json={"decision": "approve"}, headers=admin)
            assert ok.status_code == 200

            body = {"title": "批量创建坐标点", "description": "沿X方向创建N个点", "language": "pyauto"}
            tid = (await c.post("/api/requirements", json=body)).json()["task"]["id"]
            await wait_status(c, tid, {"waiting_human"})
            await wait_until(lambda: _json(c, "/api/nodes"), lambda n: n and n[0]["live"].get("mcp_ready"))
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review", t["message"]
            versions = t["code_versions"]
            assert [v["source"] for v in versions] == ["generate", "repair"]
            assert any(i["code"] == "helper-unknown" for i in versions[0]["check"]["issues"])
            run = t["test_runs"][-1]
            assert run["ok"], run["assertions"]
            assert "RESULT PointCount=3" in run["log"]
            assert (tmp / "work_pyauto" / run["run_dir"] / "KbeTool.py").exists()
            full = (await c.get(f"/api/tasks/{tid}/code/{versions[-1]['version']}/full", headers=ADMIN)).json()
            assert "class KbeHost" in full["source"] and "sys.exit(KbeHost.run" in full["source"]

            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            await wait_status(c, tid, {"done"})
            rel = next(r for r in (await c.get("/api/releases", headers={"X-KBE-User": "dev"})).json() if r["task_id"] == tid)
            assert set(rel["files"]) >= {"KbeTool.py", "README.md"}
            trace = (await c.get(f"/api/tasks/{tid}/trace", params={"full": True}, headers=ADMIN)).json()
            used = [e for e in trace if e["kind"] == "rag" and e["name"] == "recipe" and e["stage"] == "generate"]
            assert used and "在几何集中创建坐标点" in json.dumps(used[-1]["output"], ensure_ascii=False)
            # the task lists the recipes it used and where; the recipe counts the task once, however many stages
            cited = (await c.get(f"/api/tasks/{tid}")).json()["context"]["knowledge_used"]
            entry = cited[str(recipe["id"])]
            assert "generate" in entry["stages"] and entry["ref_count"] == 1 and entry["kind"] == "recipe"
            assert {"recipe", "api"} <= {
                e["kind"] for e in cited.values()
            }  # other knowledge is listed too (code rules are not retrieved)
            top = (await c.get("/api/kb/docs", params={"kind": "recipe", "sort": "refs"}, headers=ADMIN)).json()
            counts = [d["ref_count"] for d in top]
            assert counts == sorted(counts, reverse=True) and {d["id"]: d["ref_count"] for d in top}[recipe["id"]] == 1
            pending = (await c.get("/api/kb/review", headers=ADMIN)).json()
            assert any(d["kind"] == "recipe" and d["task_id"] == tid and "已发布工具" in d["title"] for d in pending)
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_catia_mcp_tool_pipeline(server):
    """Python (catia-mcp tool): generated, import-checked, loaded into the node's catia-mcp for the test, reviewed by
    an administrator, adopted for the next catia-mcp package."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "carol"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_mcp",
                consent="auto",
                fake_catia=True,
                hostname="pc-mcp",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            body = {"title": "统计几何集中的元素", "description": "返回几何集中元素的数量", "language": "mcppy"}
            r = (await c.post("/api/requirements", json=body)).json()
            tid, req_id = r["task"]["id"], r["requirement"]["id"]
            t = await wait_status(c, tid, {"waiting_human"})
            assert t["context"]["spec"]["rules"] == ["工具名 catia_count_geoset_elements，只读"]
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review", t["message"]
            cv = t["code_versions"][-1]
            assert cv["check"]["ok"] and cv["check"]["stats"]["tools"] == ["catia_count_geoset_elements"]
            run = t["test_runs"][-1]
            assert run["ok"], run["assertions"]
            by_type = {(a.get("scenario"), a["assertion"]["type"]): a for a in run["assertions"]}
            assert "count = 3" in by_type[(None, "result_value")]["detail"]
            assert by_type[("几何集不存在时报错", "macro_error")]["ok"]
            trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
            assert [e["stage"] for e in trace if e["name"] == "mcp_dev"] == ["execute"]
            # the module was unloaded again: the node runs its own catia-mcp tools
            assert not bridge.dev_tools and not (tmp / "work_mcp" / "kbe_dev_tools").exists()

            # only an administrator reviews a catia-mcp tool
            assert (await c.post(f"/api/tasks/{tid}/approve", json={})).status_code == 403
            assert (await c.post(f"/api/tasks/{tid}/approve", json={}, headers={"X-KBE-User": "dev"})).status_code == 200
            t = await wait_status(c, tid, {"done"})
            assert "等待管理员构建并发布" in t["message"]
            tools = (await c.get("/api/toolgen", headers={"X-KBE-User": "dev"})).json()["tools"]
            assert [(x["module"], x["status"], x["tool_names"]) for x in tools] == [
                (f"gen_req{req_id}", "approved", ["catia_count_geoset_elements"])
            ]
            rel = next(r for r in (await c.get("/api/releases", headers={"X-KBE-User": "dev"})).json() if r["task_id"] == tid)
            assert {f"gen_req{req_id}.py", "README.md"} <= set(rel["files"])
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


def _stick_in_testspec(db_path, tid: int) -> None:
    """Pretend test design stopped (e.g. for a missing capability)."""
    db = sqlite3.connect(db_path)
    ctx = json.loads(db.execute("select context from tasks where id=?", (tid,)).fetchone()[0])
    ctx.pop("test_spec", None)
    ctx["blocker"] = {"category": "capability", "stage": "testspec"}
    db.execute("update tasks set stage='testspec', status='needs_human', context=? where id=?", (json.dumps(ctx), tid))
    db.commit()
    db.close()


async def test_skip_stages_and_restart(server):
    """A stage that keeps stopping (here: test design) is skipped; restart runs the pipeline again from the spec."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "dora"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        r = (await c.post("/api/requirements", json={"title": "批量创建坐标点", "description": "沿X方向创建N个点"})).json()
        tid = r["task"]["id"]
        await wait_status(c, tid, {"waiting_human"})
        r = (await c.post(f"/api/tasks/{tid}/skip", json={"reason": "规格没问题"}, headers=ADMIN)).json()
        assert r["message"] == "已跳过规格确认：规格没问题"
        t = await wait_status(c, tid, {"waiting_node"})  # plan, generate, check, testspec ran; no node yet
        assert t["stage"] == "execute"

        # restart: the whole pipeline again from the spec; code versions stay as history
        assert (await c.post(f"/api/tasks/{tid}/restart")).status_code == 200
        t = await wait_status(c, tid, {"waiting_human"})
        assert t["stage"] == "spec_review" and "test_spec" not in t["context"] and len(t["code_versions"]) == 2
        assert [(a["stage"], a["decision"]) for a in t["approvals"]] == [("spec_review", "skip"), ("execute", "restart")]

        # test design is stuck: skip it -> a minimal test (fresh part, spec defaults, only checks the code runs)
        await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        await wait_status(c, tid, {"waiting_node"})
        _stick_in_testspec(tmp / "kbe.db", tid)
        r = (await c.post(f"/api/tasks/{tid}/skip", json={}, headers=ADMIN)).json()
        assert "已跳过测试设计" in r["message"]
        t = (await c.get(f"/api/tasks/{tid}")).json()
        ts = t["context"]["test_spec"]
        assert t["stage"] == "execute" and ts["skipped"] and "blocker" not in t["context"]
        assert ts["setup"] == [{"tool": "catia_new_part", "args": {}}] and ts["inputs"] == {"Count": "5", "Spacing": "10"}

        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_skip",
                consent="auto",
                fake_catia=True,
                hostname="pc-skip",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review", t["message"]
            run = t["test_runs"][-1]
            assert run["ok"] and [a["assertion"]["type"] for a in run["assertions"]] == ["macro_ok"]
            # skipping the review publishes, skipping publish would end without a release
            assert (await c.post(f"/api/tasks/{tid}/skip", json={}, headers=ADMIN)).status_code == 200
            t = await wait_status(c, tid, {"done"})
            assert any(r["task_id"] == tid for r in (await c.get("/api/releases", headers={"X-KBE-User": "dev"})).json())
            r = await c.post(f"/api/tasks/{tid}/skip", json={}, headers=ADMIN)
            assert r.status_code == 409  # nothing left to skip
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


def _add_broken_assertion(db_path, tid: int, tool: str = "catia_no_such_tool", path: str = "x", assertion=None) -> None:
    """A test design whose check cannot run (a read tool the node does not have, a field the tool does not return)."""
    db = sqlite3.connect(db_path)
    ctx = json.loads(db.execute("select context from tasks where id=?", (tid,)).fetchone()[0])
    a = assertion or {"type": "tool_value", "tool": tool, "path": path, "expected": "1", "criteria": [1]}
    ctx["test_spec"]["assertions"].append(a)
    db.execute("update tasks set context=? where id=?", (json.dumps(ctx), tid))
    db.commit()
    db.close()


async def test_a_broken_check_goes_to_review_not_back(server):
    """Verification problems are no verdict on the code: no capability request, no repair, no jump back."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "erin"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        r = (await c.post("/api/requirements", json={"title": "批量创建坐标点", "description": "沿X方向创建N个点"})).json()
        tid = r["task"]["id"]
        await wait_status(c, tid, {"waiting_human"})
        await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        await wait_status(c, tid, {"waiting_node"})
        _add_broken_assertion(tmp / "kbe.db", tid)
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_broken",
                consent="auto",
                fake_catia=True,
                hostname="pc-broken",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and t["status"] == "waiting_human", t["message"]
            assert t["context"]["blocker"]["category"] == "verification"
            assert len(t["code_versions"]) == 2  # generate + the earlier static repair: nothing new
            assert (await c.get("/api/capabilities")).json()["requests"] == []
            # "design the test again" from the review
            assert (await c.post(f"/api/tasks/{tid}/retry", json={})).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and "blocker" not in t["context"] and t["test_runs"][-1]["ok"], t["message"]
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_assistant_emulated_tools_without_node(server):
    base, _ = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "nobody"}, timeout=30) as c:
        r = (
            await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "HybridShapeFactory 有哪些方法"}]})
        ).json()
        assert r["mode"] == "emulated"
        assert r["steps"][0]["tool"] == "kb_api" and "AddNewPointCoord" in r["steps"][0]["result"]
        assert (await c.get("/api/system")).status_code == 403  # the System page is for admins
        info = (await c.get("/api/system", headers={"X-KBE-User": "dev"})).json()
        assert info["embedding"]["provider"] == "none" and info["llm"]["profile"]["name"] == "maas"


async def test_a_wrong_field_path_redesigns_the_test_once_instead_of_repairing(server):
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "erin"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        r = (await c.post("/api/requirements", json={"title": "批量创建坐标点", "description": "沿X方向创建N个点"})).json()
        tid = r["task"]["id"]
        await wait_status(c, tid, {"waiting_human"})
        await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        await wait_status(c, tid, {"waiting_node"})
        _add_broken_assertion(tmp / "kbe.db", tid, tool="catia_get_tree", path="tree.area")
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_path",
                consent="auto",
                fake_catia=True,
                hostname="pc-path",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and t["status"] == "waiting_human", t["message"]
            first, last = t["test_runs"][0], t["test_runs"][-1]
            broken = [a for a in first["assertions"] if a.get("error")]
            assert not first["ok"] and broken and "可用字段" in broken[0]["detail"]
            assert last["ok"] and t["repair_round"] == 1  # the earlier static repair only: no repair for the test
            assert t["context"]["assertions_fixed"] and "blocker" not in t["context"]
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_a_failed_assertion_is_checked_against_the_model_before_repair(server):
    """A guessed object name fails as a real verdict; looking at the model shows the code is right: test again."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "erin"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        r = (await c.post("/api/requirements", json={"title": "批量创建坐标点", "description": "沿X方向创建N个点"})).json()
        tid = r["task"]["id"]
        await wait_status(c, tid, {"waiting_human"})
        await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        await wait_status(c, tid, {"waiting_node"})
        _add_broken_assertion(tmp / "kbe.db", tid, assertion={"type": "object_exists", "name": "KBE_WrongName", "criteria": [1]})
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_look",
                consent="auto",
                fake_catia=True,
                hostname="pc-look",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and t["status"] == "waiting_human", t["message"]
            first, last = t["test_runs"][0], t["test_runs"][-1]
            assert not first["ok"] and first["macro"]["investigation"]["verdict"] == "test"
            assert last["ok"] and t["repair_round"] == 1  # no repair round for the wrong assertion
            assert t["context"]["test_redesigns"] == 1
            trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
            looked = [e for e in trace if e["name"] == "catia_get_tree" and e["stage"] == "execute"]
            assert looked and any(e["name"] == "investigate" for e in trace)
            # the journal tells the story: the run, what looking at the model concluded, the new design, the pass
            journal = [(e["stage"], e["kind"], e["title"]) for e in t["context"]["journal"]]
            POINTS = "点按规格建在 KBE_Points 中"  # noqa: N806
            ex = [(k, title) for st, k, title in journal if st == "execute"]
            assert ex[1:] == [
                ("result", "第 2 版测试未通过：断言 7/8 条通过"),
                ("think", "查看测试模型后的判断：代码符合规格，是断言写错了"),
                ("action", "重新设计测试（第 1 次修正）：断言与规格不符（代码符合规格）：模型中没有 KBE_WrongName，" + POINTS),
                ("result", "第 2 版测试通过：断言 7/7 条通过"),
            ]
            # export: one task as JSON, the stopped ones as a zip with an index
            mine = (await c.get(f"/api/tasks/{tid}/export")).json()  # developers too: everything but the code
            assert mine["code_hidden"] and mine["summary"]["test_runs"] == 2
            admin = {"X-KBE-User": "dev"}
            data = (await c.get(f"/api/tasks/{tid}/export", headers=admin)).json()
            assert data["format"] == "kbe-task-export/1" and data["summary"]["test_runs"] == 2
            assert data["summary"]["test_design_rounds"] == 1 and data["trace"][0]["input"] is not None
            z = zipfile.ZipFile(
                io.BytesIO((await c.get("/api/tasks/export", params={"status": "waiting_human"}, headers=admin)).content)
            )
            index = json.loads(z.read("index.json"))
            assert [i["task"] for i in index] == [tid] and f"task_{tid}.json" in z.namelist()
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_generated_and_repaired_code_is_reviewed_before_it_runs(server):
    """The model reads each new version once more (function library, API, spec) and fixes what it finds."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "vera"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        body = {"title": "批量创建坐标点（复查）", "description": "沿X方向创建N个点"}
        tid = (await c.post("/api/requirements", json=body)).json()["task"]["id"]
        await wait_status(c, tid, {"waiting_human"})
        await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_codereview",
                consent="auto",
                fake_catia=True,
                hostname="pc-codereview",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())
        try:
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and t["status"] == "waiting_human", t["message"]
            assert all(v["code"] == "" for v in t["code_versions"])  # a developer sees no code
            assert (await c.get(f"/api/tasks/{tid}/code/1/full")).status_code == 403
            assert all("input" not in e for e in (await c.get(f"/api/tasks/{tid}/trace", params={"full": True})).json())
            assert (await c.post(f"/api/tasks/{tid}/code", json={"code": "x"})).status_code == 403
            mine = (await c.get(f"/api/tasks/{tid}/export")).json()  # a developer's export: complete, without code
            assert mine["code_hidden"] and all(v["code"] == "" for v in mine["code_versions"])
            assert any(e["kind"] == "llm" and e["input"] for e in mine["trace"])  # prompts and answers are in it
            assert all(e["input"] == HIDDEN for e in mine["trace"] if e["kind"] == "llm" and e["name"].startswith("generate"))
            assert "' reviewed: " not in json.dumps(mine, ensure_ascii=False)
            assert (await c.post(f"/api/tasks/{tid}/approve", json={})).status_code == 403  # admins review code
            versions = (await c.get(f"/api/tasks/{tid}", headers=ADMIN)).json()["code_versions"]
            # one version per generate / repair: the reviewed code, with what the review found in its notes
            assert [v["source"] for v in versions] == ["generate", "repair"]
            assert all(v["code"].startswith("' reviewed: ") for v in versions)
            assert "没有提示 Count 的上限" in json.loads(versions[0]["notes"])["review"]
            assert "没有提示 Count 的上限" in json.loads(versions[1]["notes"])["review"]
            journal = [(e["stage"], e["title"]) for e in t["context"]["journal"]]
            assert ("generate", "代码复查：发现问题并修改") in journal and ("repair", "代码复查：发现问题并修改") in journal
            review_in = json.dumps(await _trace_input(c, tid, "code_review"), ensure_ascii=False)
            assert "KBE 函数库" in review_in and "这次修复要解决的失败" in review_in
            # the repair itself also sees the function library (it used to guess Kbe signatures)
            assert "KBE 函数库" in json.dumps(await _trace_input(c, tid, "repair"), ensure_ascii=False)
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_review_rejection_goes_where_the_reviewer_says(server):
    """Reject at code review: code (repair, then a new test design), test (new design, same code), spec."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "rita"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        tid = (await c.post("/api/requirements", json={"title": "批量创建坐标点", "description": "沿X方向创建N个点"})).json()[
            "task"
        ]["id"]
        await wait_status(c, tid, {"waiting_human"})
        await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
        bridge = Bridge(
            BridgeConfig(
                server_url=base.replace("http", "ws") + "/ws/bridge",
                token=token,
                workdir=tmp / "work_reject",
                consent="auto",
                fake_catia=True,
                hostname="pc-reject",
            )
        )
        btask = asyncio.create_task(bridge.run_forever())

        async def at_review():
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and t["status"] == "waiting_human", t["message"]
            return t

        def testspecs(trace):
            return sum(1 for e in trace if e["stage"] == "testspec" and e["name"] == "testspec")

        try:
            t = await at_review()
            versions, designs = len(t["code_versions"]), testspecs((await c.get(f"/api/tasks/{tid}/trace")).json())
            r = await c.post(f"/api/tasks/{tid}/reject", json={"comment": "点名改成 KBE_Pt", "target": "code"}, headers=ADMIN)
            assert r.status_code == 200
            t = await at_review()
            trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
            assert len(t["code_versions"]) == versions + 1 and t["code_versions"][-1]["source"] == "repair"
            assert testspecs(trace) == designs + 1  # the test was designed again with the comment
            assert "点名改成 KBE_Pt" in t["context"]["user_guidance"][-1]["text"]

            r = await c.post(f"/api/tasks/{tid}/reject", json={"comment": "测试没有检查间距", "target": "test"}, headers=ADMIN)
            t = await at_review()
            trace = (await c.get(f"/api/tasks/{tid}/trace")).json()
            assert len(t["code_versions"]) == versions + 1 and testspecs(trace) == designs + 2  # same code, new test

            r = await c.post(f"/api/tasks/{tid}/reject", json={"comment": "x", "target": "nowhere"}, headers=ADMIN)
            assert r.status_code == 409
            r = await c.post(
                f"/api/tasks/{tid}/reject", json={"comment": "数量应由选中的曲线决定", "target": "spec"}, headers=ADMIN
            )
            t = await wait_status(c, tid, {"waiting_human"})
            assert t["stage"] == "spec_review" and "test_spec" not in t["context"] and t["repair_round"] == 0
            assert [a["decision"] for a in t["approvals"]].count("reject") == 3
            assert len(t["context"]["user_guidance"]) == 3
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_semi_automatic_and_manual_tests_end_with_the_designers_verdict(server):
    """No test design, no test model: the program runs interactively on the designer's own model; semi reads the log
    afterwards (no assertions); the designer gives the verdict."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "hana"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        cfg = BridgeConfig(
            server_url=base.replace("http", "ws") + "/ws/bridge",
            token=token,
            workdir=tmp / "work_designer",
            consent="auto",
            fake_catia=True,
            hostname="pc-designer",
        )
        btask = asyncio.create_task(Bridge(cfg).run_forever())
        try:
            body = {"title": "批量创建坐标点", "description": "沿X方向创建N个点", "language": "csharp"}
            tid = (await c.post("/api/requirements", json=body)).json()["task"]["id"]
            t = await wait_status(c, tid, {"waiting_human"})
            assert t["context"]["test_mode"] == "auto"  # no dialog in the spec
            assert (await c.post(f"/api/tasks/{tid}/test-mode", json={"mode": "semi"})).status_code == 200
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "execute" and t["status"] == "waiting_human", t["message"]
            pending = t["context"]["pending_verdict"]
            run = t["test_runs"][-1]
            assert pending["mode"] == "semi" and run["macro"]["mode"] == "semi" and not run["ok"]
            assert run["assertions"] == [] and not t["context"]["test_spec"].get("setup")  # no assertions, no model
            assert "opened" not in pending and await _trace_input(c, tid, "catia_batch") is None
            # the log is read once after the run: the designer had no part open, so the program stopped with an error
            review = run["macro"]["log_review"]
            assert review["status"] == "error" and review["problems"], review
            assert "ERROR" in json.dumps(await _trace_input(c, tid, "testlog"), ensure_ascii=False)
            assert any("跳过测试设计" in e["title"] for e in t["context"]["journal"])
            assert "--interactive" in json.dumps(await _trace_input(c, tid, "catia_run_program"))
            # the designer opens their part and retries: the same version runs again, no verdict and no repair
            new_part = {
                "messages": [{"role": "user", "content": "新建零件"}],
                "confirmed": {"tool": "catia_new_part", "args": {}},
            }
            assert (await c.post("/api/assistant/chat", json=new_part)).json()["steps"][0]["ok"]
            runs, rounds = len(t["test_runs"]), t["repair_round"]
            r = await c.post(f"/api/tasks/{tid}/verdict", json={"retry": True, "comment": "忘了先选曲面"})
            assert r.status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "execute" and t["context"]["pending_verdict"]["version"] == pending["version"]
            assert len(t["test_runs"]) == runs + 1 and t["test_runs"][-2]["macro"]["verdict"]["retry"]
            assert t["repair_round"] == rounds  # no repair round
            assert t["test_runs"][-1]["macro"]["log_review"]["status"] == "ok"  # on the designer's part it ran through
            # the designer's inputs and decisions are in the task record (过程与讨论)
            mine = [e for e in t["context"]["journal"] if e["kind"] == "designer"]
            assert any("测试方式改为" in e["title"] for e in mine) and any("规格已确认" in e["title"] for e in mine)
            assert any(e["title"].endswith("重新测试") and e["detail"] == "忘了先选曲面" for e in mine)
            # a failed verdict needs a note; with one, the code is repaired and tested with the designer again
            assert (await c.post(f"/api/tasks/{tid}/verdict", json={"ok": False})).status_code == 409
            note = "对话框中点的间距不对"
            assert (await c.post(f"/api/tasks/{tid}/verdict", json={"ok": False, "comment": note})).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["context"]["last_failure"]["kind"] == "designer" and note in t["context"]["last_failure"]["detail"]
            assert t["test_runs"][-1]["macro"]["verdict"]["comment"] == note
            assert note in json.dumps(await _trace_input(c, tid, "repair"), ensure_ascii=False)  # repair got the note
            assert "日志分析" in t["context"]["last_failure"]["detail"]  # and what the log review said
            # (the simulated model cannot change the code: the repair stops; go on with the code as it is)
            assert t["stage"] == "repair" and t["status"] == "needs_human", t["message"]
            assert await _trace_input(c, tid, "catia_close_document") is None  # the designer's documents stay
            # manual: no test design and no test model (the designer prepares CATIA), nothing checked automatically
            assert (await c.post(f"/api/tasks/{tid}/test-mode", json={"mode": "manual"})).status_code == 200
            assert (await c.post(f"/api/tasks/{tid}/skip", json={}, headers=ADMIN)).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "execute" and t["context"]["pending_verdict"]["mode"] == "manual", t["message"]
            assert t["test_runs"][-1]["assertions"] == [] and "log_review" not in t["test_runs"][-1]["macro"]
            closes = len(await _trace_all(c, tid, "catia_close_document"))
            assert (await c.post(f"/api/tasks/{tid}/verdict", json={"ok": True})).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["stage"] == "review" and t["test_runs"][-1]["ok"], t["message"]
            assert len(await _trace_all(c, tid, "catia_close_document")) == closes  # the designer's documents stay
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_the_designer_chooses_the_approach_after_answering_its_questions(server):
    """Selection (选型) stops only when there is a choice; the answer revises it and the choice reaches later stages."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "hana"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        cfg = BridgeConfig(
            server_url=base.replace("http", "ws") + "/ws/bridge",
            token=token,
            workdir=tmp / "work_approach",
            consent="auto",
            fake_catia=True,
            hostname="pc-designer",
        )
        btask = asyncio.create_task(Bridge(cfg).run_forever())
        try:
            body = {"title": "批量创建坐标点（多方案）", "description": "沿X方向创建N个点", "language": "csharp"}
            tid = (await c.post("/api/requirements", json=body)).json()["task"]["id"]
            await wait_status(c, tid, {"waiting_human"})
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"})
            assert t["stage"] == "approach" and "请回答" in t["message"], t["message"]
            a = t["context"]["approach"]
            assert [o["key"] for o in a["options"]] == ["A", "B"] and a["questions"]
            assert (await c.post(f"/api/tasks/{tid}/approach/choose", json={"key": "Z"})).status_code == 409
            # the answer goes back to the model, which revises the options (and asks nothing more)
            r = await c.post(f"/api/tasks/{tid}/approach/discuss", json={"message": "间距由用户输入，默认 10 mm"})
            assert r.status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"})
            assert t["stage"] == "approach" and not t["context"]["approach"]["questions"]
            assert "间距由用户输入" in json.dumps(await _trace_input(c, tid, "approach"), ensure_ascii=False)
            note = "点要放进几何集 KBE_Points"
            assert (await c.post(f"/api/tasks/{tid}/approach/choose", json={"key": "A", "note": note})).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["context"]["approach_choice"] == {"key": "A", "note": note, "by": "hana"}
            plan_in = json.dumps(await _trace_input(c, tid, "plan"), ensure_ascii=False)
            assert "已确定的实现方案" in plan_in and note in plan_in  # the choice reaches the later stages
            assert "选型确定的核对工具" in json.dumps(await _trace_input(c, tid, "testspec"), ensure_ascii=False)
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def test_manual_approach_mode_lays_out_modules_and_waits(server):
    """Manual selection always stops with core modules and tools; switching back to auto re-runs it and continues."""
    base, tmp = server
    async with httpx.AsyncClient(base_url=base, headers={"X-KBE-User": "hana"}, timeout=30) as c:
        token = (await c.post("/api/bridge-tokens", json={"name": "pc"})).json()["token"]
        cfg = BridgeConfig(
            server_url=base.replace("http", "ws") + "/ws/bridge",
            token=token,
            workdir=tmp / "work_approach_mode",
            consent="auto",
            fake_catia=True,
            hostname="pc-designer",
        )
        btask = asyncio.create_task(Bridge(cfg).run_forever())
        try:
            rule = {"kind": "rule", "title": "批量创建坐标点的模块", "content": "批量创建坐标点用创成式外形设计模块。"}
            assert (await c.post("/api/kb/docs", json=rule | {"stack": "catia"}, headers=ADMIN)).status_code == 200
            body = {"title": "批量创建坐标点", "description": "沿X方向创建N个点", "language": "csharp"}
            tid = (await c.post("/api/requirements", json=body)).json()["task"]["id"]
            await wait_status(c, tid, {"waiting_human"})
            assert (await c.post(f"/api/tasks/{tid}/approach-mode", json={"mode": "x"})).status_code == 422
            assert (await c.post(f"/api/tasks/{tid}/approach-mode", json={"mode": "manual"})).status_code == 200
            await c.post(f"/api/tasks/{tid}/approve", json={}, headers=ADMIN)
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"})
            # one route and no question, yet manual mode waits for the designer
            assert t["stage"] == "approach" and "核心模块和工具" in t["message"], t["message"]
            assert t["context"]["approach"]["options"][0]["modules"] == ["创成式外形设计"]
            approach_in = json.dumps(await _trace_input(c, tid, "approach"), ensure_ascii=False)
            assert "手动选型" in approach_in and "批量创建坐标点用创成式外形设计模块" in approach_in  # site rules reach it
            assert (await c.post(f"/api/tasks/{tid}/approach-mode", json={"mode": "auto"})).status_code == 200
            t = await wait_status(c, tid, {"waiting_human", "needs_human", "failed"}, timeout=60)
            assert t["context"]["approach_choice"]["auto"] is True and t["stage"] != "approach"
            assert (await c.post(f"/api/tasks/{tid}/approach-mode", json={"mode": "manual"})).status_code == 409
        finally:
            btask.cancel()
            await asyncio.gather(btask, return_exceptions=True)


async def _trace_all(c: httpx.AsyncClient, tid: int, name: str) -> list:
    trace = (await c.get(f"/api/tasks/{tid}/trace", params={"full": True}, headers=ADMIN)).json()
    return [e for e in trace if e["name"] == name]


async def _trace_input(c: httpx.AsyncClient, tid: int, name: str):
    trace = (await c.get(f"/api/tasks/{tid}/trace", params={"full": True}, headers=ADMIN)).json()
    found = [e for e in trace if e["name"] == name]
    return found[-1]["input"] if found else None
