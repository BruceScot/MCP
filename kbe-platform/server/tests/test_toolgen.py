"""AI-generated catia-mcp tools: checks, review, approval accepts the capability request, build registers a package."""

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
from kbe_platform.models import CapabilityRequest, McpPackage, User

pytest.importorskip("catia_mcp")
SRC = Path(__file__).resolve().parents[3] / "catia-mcp"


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


def test_generate_review_approve_and_build(tmp_path):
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
                    title="统计几何集中的元素", description="需要读回几何集里点的数量", source="workflow", requested_by=u.id
                )
                s.add(r)
                await s.commit()
                return r.id

        rid = c.portal.call(file_request)
        row = c.post("/api/toolgen/generate", json={"request_id": rid}).json()
        assert row["check"]["ok"], row["check"]
        assert row["tool_names"] == ["catia_count_geoset_elements"] and row["module"] == "gen_count_geoset_elements"
        imported = row["check"]["imported"][0]
        assert imported["group"] == "gsd" and imported["tier"] == "read" and "geoset" in imported["parameters"]
        prompt = next(b for p, b in svc.llm._transport.calls if p == "toolgen")["messages"][0]["content"]
        assert "def part_doc" in prompt and "catia_measure" in prompt and "统计几何集中的元素" in prompt

        # an edit that breaks the import is caught by the import check and blocks approval
        broken = FAKE_TOOL.replace('@tool("gsd"', '@tool("nosuchgroup"')
        r = c.put(f"/api/toolgen/{row['id']}", json={"code": broken}).json()
        assert not r["check"]["ok"] and "nosuchgroup" in r["check"]["errors"][0]
        assert c.post(f"/api/toolgen/{row['id']}/approve").status_code == 409
        assert c.put(f"/api/toolgen/{row['id']}", json={"code": FAKE_TOOL}).json()["check"]["ok"]
        assert c.post(f"/api/toolgen/{row['id']}/approve").json()["status"] == "approved"
        caps = c.get("/api/capabilities").json()["requests"]
        assert caps[0]["status"] == "accepted" and caps[0]["tool_names"] == ["catia_count_geoset_elements"]

        # build a (source, demo) package with the approved module; it is registered like an uploaded one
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
        assert c.get("/api/toolgen").json()["tools"][0]["package_id"] == pkg.id
