"""Missing catia-mcp capabilities: requests, notifications, automatic publishing, and where work stops for them."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from kbe_platform import capabilities
from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CapabilityRequest, CodeVersion, Notification, Requirement, Task, User
from kbe_platform.services import Services
from kbe_platform.workflow import actions
from kbe_platform.workflow.engine import WorkflowEngine
from kbe_platform.workflow.schemas import Assertion, CapabilityNeed, TestSpec
from kbe_platform.workflow.verify import MacroLog, Verifier, dig


@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def _users(s):
    alice, bob = User(username="alice"), User(username="bob")
    s.add_all([alice, bob])
    await s.flush()
    return alice, bob


async def test_requests_join_notify_and_publish_when_a_node_offers_the_tools(svc):
    async with svc.sm() as s:
        alice, bob = await _users(s)
        r1 = await capabilities.file_request(s, title="测量最小距离", description="d", source="assistant", user_id=alice.id)
        r2 = await capabilities.file_request(s, title="测量最小距离 ", description="x", source="workflow", user_id=bob.id)
        assert r1.id == r2.id and r2.requesters[0]["user_id"] == bob.id  # same need: joined, not duplicated
        admin_notes = (await s.execute(select(Notification).where(Notification.user_id.is_(None)))).scalars().all()
        assert len(admin_notes) == 2 and "alice" in admin_notes[0].body and "bob 也需要" in admin_notes[1].body
        r1.status, r1.tool_names = "accepted", ["catia_measure_distance"]
        await s.commit()
        rid = r1.id

    assert await capabilities.on_node_tools(svc.sm, ["catia_status"]) == 0  # not there yet
    assert await capabilities.on_node_tools(svc.sm, ["catia_status", "catia_measure_distance"]) == 1
    async with svc.sm() as s:
        req = await s.get(CapabilityRequest, rid)
        assert req.status == "published" and req.resolved_by is None
        mine = (await s.execute(select(Notification).where(Notification.user_id.is_not(None)))).scalars().all()
        assert sorted(n.user_id for n in mine) == [1, 2] and all(n.kind == "capability_published" for n in mine)
        assert "catia_measure_distance" in mine[0].body and mine[0].link == "/assistant"


async def test_testspec_stops_and_files_a_request_when_criteria_cannot_be_verified(svc):
    async with svc.sm() as s:
        alice, _ = await _users(s)
        r = Requirement(title="干涉检查工具", description="d", language="catscript", created_by=alice.id)
        s.add(r)
        await s.flush()
        t = Task(requirement_id=r.id, owner_id=alice.id, stage="testspec", status="running", context={"spec": {"title": "t"}})
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
        await s.commit()
        tid = t.id

    async def structured(messages, model, **kw):
        assert "tool_value" in messages[-1]["content"] and "missing_capabilities" in messages[-1]["content"]
        need = CapabilityNeed(title="测量两个零件之间的最小距离", description="验收标准要求间隙 ≥ 2 mm")
        return TestSpec(assertions=[Assertion(type="macro_ok")], missing_capabilities=[need])

    svc.llm.structured = structured
    tr = await WorkflowEngine(svc).run_stage(tid)
    assert tr.stage == "testspec" and tr.status == "needs_human" and "已向管理员提交 CATIA 能力需求 #1" in tr.message
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.context["blocker"]["category"] == "capability" and t.context["blocker"]["requests"] == [1]
        req = await s.get(CapabilityRequest, 1)
        assert req.task_id == tid and req.source == "workflow" and req.details["stage"] == "testspec"
        await capabilities.publish(s, req, None, ["catia_measure_distance"])
        note = (await s.execute(select(Notification).where(Notification.user_id == alice.id))).scalar_one()
        assert note.link == f"/tasks/{tid}" and "重试" in note.body
        await actions.retry(s, t)
        assert t.status == "queued" and t.stage == "testspec" and "blocker" not in t.context


class FakeMcp:
    tools = [
        {"name": "catia_measure_between", "_meta": {"catia-mcp/tier": "read"}},
        {"name": "catia_move_component", "annotations": {"readOnlyHint": False}},
    ]

    async def call_tool(self, name, args):
        return {"distance_mm": 2.5, "items": [{"v": 1}]}


async def test_tool_value_assertion():
    v = Verifier(FakeMcp(), {"ok": True}, MacroLog.parse("START\nEND OK"))
    ok = await v.check(Assertion(type="tool_value", tool="catia_measure_between", path="distance_mm", min=2))
    assert ok["ok"] and "2.5" in ok["detail"]
    eq = await v.check(Assertion(type="tool_value", tool="catia_measure_between", path="items.0.v", expected="2"))
    assert not eq["ok"] and "error" not in eq  # a real verdict on the code
    write = await v.check(Assertion(type="tool_value", tool="catia_move_component"))
    assert write["error"] and "只读" in write["detail"]
    missing = await v.check(Assertion(type="tool_value", tool="catia_explode"))
    assert missing["error"] and missing["missing_tool"] == "catia_explode"
    assert dig({"a": [{"b": 3}]}, "a.0.b") == 3 and dig({"a": []}, "a.0") is None
