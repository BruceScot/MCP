"""catia-mcp tool modules (language mcppy): checks, capability request -> requirement, admin review, package build."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kbe_platform import toolgen
from kbe_platform.config import Settings
from kbe_platform.llm.fake import FAKE_TOOL
from kbe_platform.main import create_app
from kbe_platform.models import CapabilityRequest, GeneratedTool, McpPackage, Task, User

pytest.importorskip("catia_mcp")
SRC = Path(__file__).resolve().parents[3] / "stacks" / "catia" / "mcp"


def test_static_check_rejects_unsafe_or_conflicting_code():
    existing = toolgen.existing_tools(SRC)
    assert "catia_measure" in existing
    assert toolgen.static_check(FAKE_TOOL, existing)["ok"]
    bad = (
        "import os\nfrom ..registry import tool\n\n"
        "@tool('measure', tier='read')\ndef catia_measure(s) -> dict:\n    '''x'''\n    return {'d': open('a').read()}\n\n"
        "@tool('measure', tier='read')\ndef read_thing(x) -> dict:\n    return {}\n"
    )
    errors = "\n".join(toolgen.static_check(bad, existing)["errors"])
    expected_errors = ("不允许导入 os", "不允许调用 open()", "已有同名工具", "必须以 catia_ 开头", "第一个参数必须是 s")
    for expected in (*expected_errors, "缺少说明"):
        assert expected in errors
    assert "语法错误" in toolgen.static_check("def (:", existing)["errors"][0]


def test_develop_requirement_review_guard_and_build(tmp_path):
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db",
        data_dir=tmp_path / "data",
        llm_provider="fake",
        catia_mcp_src=SRC,
    )
    with TestClient(create_app(settings, start_engine=False)) as c:
        v = c.get("/api/toolgen").json()
        assert v["source"] == str(SRC) and v["tools"] == []
        svc = c.app.state.svc

        async def file_request() -> int:
            async with svc.sm() as s:
                u = (await s.execute(select(User).where(User.username == "dev"))).scalar_one()
                r = CapabilityRequest(
                    title="统计几何集中的元素",
                    description="需要读回几何集里点的数量",
                    source="workflow",
                    requested_by=u.id,
                    details={"reason": "无法验证点数"},
                )
                s.add(r)
                await s.commit()
                return r.id

        # a capability request becomes a "Python（catia-mcp 工具）" requirement (administrators only, once)
        rid = c.portal.call(file_request)
        assert c.post(f"/api/capabilities/{rid}/develop", headers={"X-KBE-User": "bob"}).status_code == 403
        out = c.post(f"/api/capabilities/{rid}/develop").json()
        assert c.post(f"/api/capabilities/{rid}/develop").status_code == 409
        req = c.get(f"/api/requirements/{out['requirement_id']}").json()
        assert req["language"] == "mcppy" and req["capability_request_id"] == rid
        assert "统计几何集中的元素" in req["title"] and "无法验证点数" in req["description"]
        cap = next(x for x in c.get("/api/capabilities").json()["requests"] if x["id"] == rid)
        assert cap["requirement_id"] == out["requirement_id"] and cap["develop_task_id"] == out["task_id"]

        # the code review of a catia-mcp tool is for administrators only
        async def to_review() -> None:
            async with svc.sm() as s:
                t = await s.get(Task, out["task_id"])
                t.stage, t.status = "review", "waiting_human"
                s.add(
                    GeneratedTool(
                        module="gen_req1",
                        code=FAKE_TOOL,
                        tool_names=["catia_count_geoset_elements"],
                        status="approved",
                        request_id=rid,
                        created_by=t.owner_id,
                    )
                )
                await s.commit()

        c.portal.call(to_review)
        tid = out["task_id"]
        assert c.post(f"/api/tasks/{tid}/approve", json={}, headers={"X-KBE-User": "bob"}).status_code == 403
        assert c.post(f"/api/tasks/{tid}/reject", json={"comment": "x"}, headers={"X-KBE-User": "bob"}).status_code == 403
        assert c.post(f"/api/tasks/{tid}/approve", json={}).status_code == 200

        # build a (source, demo) package with the adopted module; it is registered like an uploaded one
        assert c.post("/api/toolgen/build", json={"version": "9.9.0", "compiled": False}).status_code == 200
        deadline = time.time() + 120
        while (b := c.get("/api/toolgen").json()["build"])["state"] == "running" and time.time() < deadline:
            time.sleep(0.3)
        assert b["state"] == "done", b["log"]

        async def package() -> McpPackage:
            async with svc.sm() as s:
                return (await s.execute(select(McpPackage))).scalar_one()

        pkg = c.portal.call(package)
        assert pkg.id == b["package_id"] and pkg.version == "9.9.0"
        assert "catia_count_geoset_elements" in {t["name"] for t in pkg.manifest["tools"]}
        tools = c.get("/api/toolgen").json()["tools"]
        assert tools[0]["package_id"] == pkg.id
        assert c.post(f"/api/toolgen/{tools[0]['id']}/retire").json()["status"] == "retired"
        assert c.post("/api/toolgen/build", json={"version": "9.9.1", "compiled": False}).status_code == 409
