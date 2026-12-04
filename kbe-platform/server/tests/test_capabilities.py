"""Missing catia-mcp capabilities: requests, notifications, automatic publishing, and where work stops for them."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from kbe_platform import capabilities, toolgen
from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CapabilityRequest, CodeVersion, GeneratedTool, Notification, Requirement, Task, User
from kbe_platform.nodes import catalog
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


async def _gap_task(svc) -> tuple[int, int]:
    """A task in testspec whose acceptance criteria need a measurement catia-mcp cannot do (fake model)."""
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
        tid, uid = t.id, alice.id
    await catalog.remember(svc.sm, MEASURE_TOOLS)
    real = svc.llm.structured

    async def structured(messages, model, **kw):
        if kw["purpose"] == "capability_check":
            return await real(messages, model, **kw)  # fake model: distances are not covered
        assert "tool_value" in messages[-1]["content"] and "missing_capabilities" in messages[-1]["content"]
        assert "scenarios" in messages[-1]["content"] and "reopen" in messages[-1]["content"]
        need = CapabilityNeed(title="统计几何集中的元素", description="需要读回几何集里点的数量")
        return TestSpec(assertions=[Assertion(type="macro_ok")], missing_capabilities=[need])

    svc.llm.structured = structured
    return tid, uid


async def test_a_missing_capability_is_developed_in_the_task_and_the_task_resumes_when_published(svc):
    tid, uid = await _gap_task(svc)
    engine = WorkflowEngine(svc)
    tr = await engine.run_stage(tid)
    assert tr.stage == "mcp" and tr.status == "queued" and "进入 MCP 开发" in tr.message

    tr = await engine.run_stage(tid)  # the model drafts the tool; an administrator reviews it
    assert tr.stage == "mcp" and tr.status == "waiting_human", tr.message
    assert "gen_count_geoset_elements（检查通过）" in tr.message and "发布后任务自动继续" in tr.message
    async with svc.sm() as s:
        req = await s.get(CapabilityRequest, 1)
        tool = (await s.execute(select(GeneratedTool))).scalar_one()
        assert tool.request_id == req.id and tool.check["ok"] and tool.created_by == uid
        admin = (await s.execute(select(Notification).where(Notification.user_id.is_(None)))).scalars().all()
        assert any("待审核" in n.title and n.link == f"/capabilities?id={req.id}" for n in admin)
        await capabilities.publish(s, req, None, tool.tool_names)
        await s.commit()
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.status == "queued" and t.stage == "mcp"  # resumed without anyone pressing retry
        note = (await s.execute(select(Notification).where(Notification.user_id == uid))).scalar_one()
        assert "自动继续" in note.body and note.link == f"/tasks/{tid}"

    tr = await engine.run_stage(tid)
    assert tr.stage == "testspec" and tr.status == "queued" and "catia_count_geoset_elements" in tr.message


async def test_a_rejected_capability_stops_the_task(svc):
    tid, _ = await _gap_task(svc)
    engine = WorkflowEngine(svc)
    await engine.run_stage(tid)
    await engine.run_stage(tid)
    async with svc.sm() as s:
        await capabilities.reject(s, await s.get(CapabilityRequest, 1), 1, "改为人工检查")
        await s.commit()
    tr = await engine.run_stage(tid)
    assert tr.stage == "mcp" and tr.status == "needs_human" and "改为人工检查" in tr.message


async def test_without_the_catia_mcp_source_the_task_stops_for_the_administrators(svc, monkeypatch):
    monkeypatch.setattr(toolgen, "source_dir", lambda settings: None)
    tid, uid = await _gap_task(svc)
    tr = await WorkflowEngine(svc).run_stage(tid)
    assert tr.stage == "testspec" and tr.status == "needs_human" and "已向管理员提交 CATIA 能力需求 #1" in tr.message
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.context["blocker"]["category"] == "capability" and t.context["blocker"]["requests"] == [1]
        req = await s.get(CapabilityRequest, 1)
        assert req.task_id == tid and req.source == "workflow" and req.details["stage"] == "testspec"
        await capabilities.publish(s, req, None, ["catia_measure_distance"])
        note = (await s.execute(select(Notification).where(Notification.user_id == uid))).scalar_one()
        assert note.link == f"/tasks/{tid}" and "重试" in note.body
        await actions.retry(s, t)
        assert t.status == "queued" and t.stage == "testspec" and "blocker" not in t.context


MEASURE_TOOLS = [
    {
        "name": "catia_measure",
        "description": "Measure one element: volume, area, length, radius, centre of gravity, end points, plane normal, "
        "point xyz.\n\nOnly the quantities that apply to the element are returned.",
        "inputSchema": {"properties": {"target": {"type": "string", "description": "Geometry reference"}}},
        "_meta": {"catia-mcp/group": "measure", "catia-mcp/tier": "read"},
    },
    {
        "name": "catia_measure_body",
        "description": "Volume, surface area, centre of gravity (and mass if a density is given) of a body.",
        "_meta": {"catia-mcp/group": "measure", "catia-mcp/tier": "read"},
    },
    {
        "name": "catia_pad",
        "description": "Pad (extrude) a sketch.",
        "_meta": {"catia-mcp/group": "part", "catia-mcp/tier": "write"},
    },
]


async def test_testspec_rechecks_a_claimed_gap_against_existing_tools(svc):
    """The reported bug: point coordinates can be measured (catia_measure), the model said they cannot."""
    async with svc.sm() as s:
        alice, _ = await _users(s)
        r = Requirement(title="点坐标", description="d", language="catscript", created_by=alice.id)
        s.add(r)
        await s.flush()
        spec = {"title": "t", "acceptance": ["宏运行无错误", "点 KBE_P1 的坐标为 (10, 0, 0)"]}
        t = Task(requirement_id=r.id, owner_id=alice.id, stage="testspec", status="queued", context={"spec": spec})
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
        await s.commit()
        tid = t.id
    await catalog.remember(svc.sm, MEASURE_TOOLS)  # no node connected: the last reported tool list is used
    real = svc.llm.structured
    prompts_seen = []

    async def structured(messages, model, **kw):
        if kw["purpose"] == "capability_check":
            return await real(messages, model, **kw)
        prompts_seen.append(messages[-1]["content"])
        if len(prompts_seen) == 1:
            need = CapabilityNeed(title="测量点的坐标", description="验证点 KBE_P1 的坐标", criteria=[2])
            return TestSpec(assertions=[Assertion(type="macro_ok", criteria=[1])], missing_capabilities=[need])
        check = Assertion(type="tool_value", tool="catia_measure", args={"target": "KBE_P1"}, path="point.0", criteria=[2])
        return TestSpec(assertions=[Assertion(type="macro_ok", criteria=[1]), check])

    svc.llm.structured = structured
    engine = WorkflowEngine(svc)
    tr = await engine.run_stage(tid)
    assert tr.stage == "testspec" and tr.status == "queued" and "已有工具" in tr.message
    tr = await engine.run_stage(tid)
    assert tr.stage == "execute", tr.message
    assert "catia_measure" in prompts_seen[1] and "point xyz" in prompts_seen[0]  # full description, not cut off
    assert "1. 宏运行无错误" in prompts_seen[0]
    async with svc.sm() as s:
        assert (await s.execute(select(CapabilityRequest))).first() is None  # nothing filed


async def test_uncovered_criteria_are_asked_for_once(svc):
    async with svc.sm() as s:
        alice, _ = await _users(s)
        r = Requirement(title="x", description="d", language="catscript", created_by=alice.id)
        s.add(r)
        await s.flush()
        spec = {"title": "t", "acceptance": ["宏运行无错误", "几何集 A 存在"]}
        t = Task(requirement_id=r.id, owner_id=alice.id, stage="testspec", status="queued", context={"spec": spec})
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
        await s.commit()
        tid = t.id
    seen = []

    async def structured(messages, model, **kw):
        seen.append(messages[-1]["content"])
        return TestSpec(assertions=[Assertion(type="macro_ok", criteria=[1])])

    svc.llm.structured = structured
    engine = WorkflowEngine(svc)
    tr = await engine.run_stage(tid)
    assert tr.stage == "testspec" and "[2]" in tr.message
    tr = await engine.run_stage(tid)
    assert tr.stage == "execute" and "2. 几何集 A 存在" in seen[1].split("上一次测试设计的问题")[1]
    async with svc.sm() as s:
        assert (await s.get(Task, tid)).context["test_spec"]["uncovered_criteria"] == ["几何集 A 存在"]


def test_catalog_search_bridges_chinese_and_english():
    cat = catalog.ToolCatalog(MEASURE_TOOLS)
    assert cat.search("测量点的坐标")[0]["name"] == "catia_measure"
    assert {t["name"] for t in cat.search("体积", tier="read")} == {"catia_measure", "catia_measure_body"}
    text = cat.prompt("点坐标", tier="read")
    assert "point xyz" in text and "catia_pad" not in text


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


def test_failed_assertions_name_the_acceptance_criteria():
    from kbe_platform.workflow.stages import _failed_text

    r = {"assertion": {"type": "tool_value", "criteria": [2, 9]}, "detail": "point.0 = 0，期望 10"}
    text = _failed_text(r, ["宏运行无错误", "点 P1 的 X 坐标为 10"])
    assert text == "tool_value: point.0 = 0，期望 10（验收标准 2：点 P1 的 X 坐标为 10）"
    assert _failed_text({"assertion": {"type": "macro_ok"}, "detail": "x"}, []) == "macro_ok: x"


async def test_spec_stage_knows_what_can_be_read_back(svc):
    async with svc.sm() as s:
        alice, _ = await _users(s)
        r = Requirement(title="创建点", description="在几何集中按坐标创建点", language="catscript", created_by=alice.id)
        s.add(r)
        await s.flush()
        t = Task(requirement_id=r.id, owner_id=alice.id, stage="spec", status="queued", context={})
        s.add(t)
        await s.commit()
        tid = t.id
    seen = []
    real = svc.llm.structured

    async def structured(messages, model, **kw):
        if kw["purpose"] == "spec":
            seen.append(messages[-1]["content"])
        return await real(messages, model, **kw)

    svc.llm.structured = structured
    await WorkflowEngine(svc).run_stage(tid)
    assert "尚未连接过执行节点" in seen[0]  # no tool list yet: the standard read capabilities
    await catalog.remember(svc.sm, MEASURE_TOOLS)
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.stage, t.status = "spec", "queued"
        await s.commit()
    await WorkflowEngine(svc).run_stage(tid)
    assert "point xyz" in seen[-1] and "catia_pad" not in seen[-1]  # read-only tools, full text
