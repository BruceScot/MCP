"""Missing catia-mcp capabilities: requests, notifications, automatic publishing, and where work stops for them."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from kbe_platform import capabilities
from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CapabilityRequest, CodeVersion, Notification, Requirement, Task, User
from kbe_platform.nodes import catalog
from kbe_platform.services import Services
from kbe_platform.workflow import actions, stages
from kbe_platform.workflow.engine import WorkflowEngine
from kbe_platform.workflow.schemas import Assertion, ManualCheck, TestSpec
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


async def _gap_task(svc, monkeypatch) -> tuple[int, int]:
    """A task whose stage files a capability request and stops (as execute does when the node lacks a tool)."""
    async with svc.sm() as s:
        alice, _ = await _users(s)
        r = Requirement(title="干涉检查工具", description="d", language="catscript", created_by=alice.id)
        s.add(r)
        await s.flush()
        t = Task(requirement_id=r.id, owner_id=alice.id, stage="testspec", status="running", context={"spec": {"title": "t"}})
        s.add(t)
        await s.flush()
        await s.commit()
        tid, uid = t.id, alice.id

    async def gap(ctx):
        return await stages.stop_for_capability(ctx, "testspec", [("统计几何集中的元素", "需要读回点的数量")], "缺工具")

    monkeypatch.setitem(stages.STAGES, "testspec", gap)
    return tid, uid


async def test_unverifiable_criteria_go_to_manual_checks_without_stopping(svc):
    """Spec-invented rules (X increasing, same seed reproducible) must not file requests or stop the task."""
    async with svc.sm() as s:
        alice, _ = await _users(s)
        r = Requirement(title="随机点建曲面", description="d", language="catscript", created_by=alice.id)
        s.add(r)
        await s.flush()
        spec = {"title": "t", "acceptance": ["宏运行无错误", "同 Seed 两次运行结果相同", "零件更新无错误"]}
        t = Task(requirement_id=r.id, owner_id=alice.id, stage="testspec", status="queued", context={"spec": spec})
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
        await s.commit()
        tid = t.id
    await catalog.remember(svc.sm, MEASURE_TOOLS)
    real = svc.llm.structured
    seen = []

    async def structured(messages, model, **kw):
        if kw["purpose"] == "capability_check":
            return await real(messages, model, **kw)  # fake model: nothing covers it
        seen.append((kw["purpose"], messages[-1]["content"]))
        if kw["purpose"] == "testspec":
            assert "manual_checks" in seen[-1][1] and "order" in seen[-1][1]
        check = ManualCheck(criteria=[2], how="用同一 Seed 运行两次，对比点坐标", reason="断言不能比较两次运行")
        return TestSpec(assertions=[Assertion(type="macro_ok", criteria=[1])], manual_checks=[check])

    svc.llm.structured = structured
    engine = WorkflowEngine(svc)
    tr = await engine.run_stage(tid)
    assert tr.stage == "execute" and tr.status == "queued", tr.message
    # criterion 3 had neither assertion nor manual check: one focused correction, not a whole new design
    assert [p for p, _ in seen] == ["testspec", "testspec#fix"]
    assert "3. 零件更新无错误" in seen[1][1].split("## 检查出的问题")[1]
    async with svc.sm() as s:
        assert (await s.execute(select(CapabilityRequest))).first() is None
        checks = (await s.get(Task, tid)).context["test_spec"]["manual_checks"]
        assert [c["criteria"] for c in checks] == [[2], [3]]


async def test_a_missing_capability_stops_the_task_until_published_then_it_resumes(svc, monkeypatch):
    tid, uid = await _gap_task(svc, monkeypatch)
    engine = WorkflowEngine(svc)
    tr = await engine.run_stage(tid)
    assert tr.stage == "testspec" and tr.status == "needs_human" and "已向管理员提交 CATIA 能力需求 #1" in tr.message
    assert "管理员发布新功能后任务自动继续" in tr.message
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.context["blocker"]["category"] == "capability" and t.context["blocker"]["requests"] == [1]
        req = await s.get(CapabilityRequest, 1)
        assert req.task_id == tid and req.source == "workflow" and req.details["stage"] == "testspec"
        await capabilities.publish(s, req, None, ["catia_count_geoset_elements"])
        await s.commit()
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.status == "queued" and t.stage == "testspec" and "blocker" not in t.context  # nobody pressed retry
        note = (await s.execute(select(Notification).where(Notification.user_id == uid))).scalar_one()
        assert "自动继续" in note.body and note.link == f"/tasks/{tid}"


async def test_a_rejected_capability_leaves_the_task_stopped(svc, monkeypatch):
    tid, uid = await _gap_task(svc, monkeypatch)
    await WorkflowEngine(svc).run_stage(tid)
    async with svc.sm() as s:
        await capabilities.reject(s, await s.get(CapabilityRequest, 1), 1, "改为人工检查")
        await s.commit()
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.status == "needs_human" and t.stage == "testspec"
        note = (await s.execute(select(Notification).where(Notification.user_id == uid))).scalar_one()
        assert "理由：改为人工检查。请人工处理" in note.body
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
            need = ManualCheck(criteria=[2], how="测量点 KBE_P1 的坐标", reason="没有测量点坐标的工具")
            return TestSpec(assertions=[Assertion(type="macro_ok", criteria=[1])], manual_checks=[need])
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
        seen.append((kw["purpose"], messages[-1]["content"]))
        return TestSpec(assertions=[Assertion(type="macro_ok", criteria=[1])])

    svc.llm.structured = structured
    tr = await WorkflowEngine(svc).run_stage(tid)
    # asked once, in a focused correction of the design (not a new design), then left to the reviewer
    assert tr.stage == "execute", tr.message
    assert [p for p, _ in seen] == ["testspec", "testspec#fix"]
    assert "2. 几何集 A 存在" in seen[1][1].split("## 检查出的问题")[1]
    async with svc.sm() as s:
        test_spec = (await s.get(Task, tid)).context["test_spec"]
        assert test_spec["uncovered_criteria"] == ["几何集 A 存在"] and test_spec["manual_checks"][0]["criteria"] == [2]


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
        return {"distance_mm": 2.5, "items": [{"v": 1}], "x": [1, 2.5, 4], "y": [3, 3, 1]}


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
    whole = await v.check(Assertion(type="tool_value", tool="catia_measure_between", path="items", expected="1"))
    assert whole["error"] and "不是单个值" in whole["detail"]  # malformed: no verdict on the code


async def test_tool_value_order():
    v = Verifier(FakeMcp(), {"ok": True}, MacroLog.parse("START\nEND OK"))
    check = lambda path, order: v.check(Assertion(type="tool_value", tool="catia_measure_between", path=path, order=order))  # noqa: E731
    assert (await check("x", "increasing"))["ok"]
    assert (await check("y", "non_increasing"))["ok"]
    down = await check("y", "decreasing")
    assert not down["ok"] and "error" not in down and "严格递减" in down["detail"]
    assert (await check("distance_mm", "increasing"))["error"]  # not a list


class TreeMcp:
    """A part with one geometrical set; the tool under test returned ``result``."""

    tools = [{"name": "catia_measure", "_meta": {"catia-mcp/tier": "read"}}, {"name": "catia_get_tree"}]

    def __init__(self, elements):
        self.elements = elements
        self.calls = []

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        if name == "catia_measure":
            return {"target": args.get("target"), "area_mm2": 120.05, "curves": [{"name": "Spline.1", "start": [0, 0, 0]}]}
        sets = [{"name": "NewSet", "elements": [{"name": e, "type": "HybridShapeBlend"} for e in self.elements]}]
        return {"tree": {"bodies": [{"name": "PartBody"}], "geometrical_sets": sets}}


def test_dig_selects_list_items_and_lengths():
    r = {"curves": [{"name": "Spline.1", "start": [0, 1, 2]}, {"name": "Spline.2", "length_mm": 5}]}
    assert dig(r, "curves[name=Spline.2].length_mm") == 5
    assert dig(r, "curves[name=Spline.1].start.#") == 3 and dig(r, "curves.#") == 2
    assert dig(r, "curves[name=Nope].length_mm") is None


async def test_assertions_refer_to_the_run_result():
    mcp = TreeMcp(["BlendTest"])
    run = {"ok": True, "result": {"name": "BlendTest", "area_mm2": 120.0, "geoset_created": True, "geoset": "NewSet"}}
    v = Verifier(mcp, run, MacroLog())
    a = Assertion(type="tool_value", tool="catia_measure", args={"target": "{result.name}"}, path="area_mm2")
    near = await v.check(a.model_copy(update={"expected": "{result.area_mm2}", "rel_tolerance": 1e-3}))
    assert near["ok"] and mcp.calls[-1] == ("catia_measure", {"target": "BlendTest"})
    far = await v.check(a.model_copy(update={"expected": "{result.area_mm2}", "rel_tolerance": 1e-5}))
    assert not far["ok"] and "error" not in far
    item = await v.check(Assertion(type="tool_value", tool="catia_measure", path="curves[name=Spline.1].start.#", expected="3"))
    assert item["ok"]
    assert (await v.check(Assertion(type="result_value", name="geoset_created", expected="true")))["ok"]
    assert (await v.check(Assertion(type="result_value", name="area_mm2", min=0.000001)))["ok"]
    gone = await v.check(Assertion(type="tool_value", tool="catia_measure", args={"target": "{result.nope}"}, path="area_mm2"))
    assert gone["error"] and "result.nope" in gone["detail"]  # the reference itself is wrong: no verdict on the code
    inside = await v.check(Assertion(type="object_exists", name="{result.name}", parent="{result.geoset}"))
    assert inside["ok"]
    wrong = await v.check(Assertion(type="object_exists", name="BlendTest", parent="Geometry"))
    assert not wrong["ok"] and "NewSet" in wrong["detail"]
    assert (await v.check(Assertion(type="object_count", parent="NewSet", min=1, max=1)))["ok"]


async def test_model_unchanged_compares_with_the_model_before_the_run():
    from kbe_platform.workflow.verify import snapshot

    before = await snapshot(TreeMcp(["Blend.1"]))
    same = await Verifier(TreeMcp(["Blend.1"]), {"ok": False}, MacroLog(), before).check(Assertion(type="model_unchanged"))
    assert same["ok"]
    more = await Verifier(TreeMcp(["Blend.1", "Blend.2"]), {"ok": True}, MacroLog(), before).check(
        Assertion(type="model_unchanged")
    )
    assert not more["ok"] and "Blend.2" in more["detail"] and "error" not in more
    blind = await Verifier(TreeMcp([]), {"ok": True}, MacroLog()).check(Assertion(type="model_unchanged"))
    assert blind["error"]


async def test_malformed_assertions_are_no_verdict_on_the_code():
    mcp = TreeMcp(["Blend.1"])
    run = {"ok": True, "result": {"name": "Blend.1", "area_mm2": 120.0, "warnings": [], "curves": [{"length_mm": 91.8}]}}
    v = Verifier(mcp, run, MacroLog())
    path = await v.check(Assertion(type="tool_value", tool="catia_measure", args={"target": "Blend.1"}, path="area", min=0))
    assert path["error"] and "area_mm2" in path["detail"]  # the fields the tool does return
    item = await v.check(Assertion(type="tool_value", tool="catia_measure", path="curves[name=Spline.9].start.#"))
    assert item["error"] and "Spline.1" in item["detail"]
    assert (await v.check(Assertion(type="result_value", name="warnings", expected="[]")))["ok"]
    assert (await v.check(Assertion(type="result_value", name="warnings.#", expected="0")))["ok"]
    none = await v.check(Assertion(type="result_value", name="curves.0.length_mm", expected="None"))
    assert none["error"] and "min" in none["detail"]
    # two calculations of the same area: a relative tolerance below 1e-4 is widened to 1e-4
    near = Assertion(type="tool_value", tool="catia_measure", args={"target": "Blend.1"}, path="area_mm2")
    assert (await v.check(near.model_copy(update={"expected": "120.04", "rel_tolerance": 1e-6})))["ok"]
    assert not (await v.check(near.model_copy(update={"expected": "121", "rel_tolerance": 1e-6})))["ok"]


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


async def test_investigation_reads_the_model_before_its_verdict(svc):
    from kbe_platform.workflow.investigate import investigate

    mcp = TreeMcp(["Point.1"])
    mcp.tools = [
        {"name": "catia_get_tree", "_meta": {"catia-mcp/tier": "read"}},
        {"name": "catia_pad", "_meta": {"catia-mcp/tier": "write"}},
    ]
    failed = [{"assertion": {"type": "object_count", "name_prefix": "KBE_P", "min": 5}, "detail": "匹配 1 个"}]
    out = await investigate(svc.llm, mcp, spec={}, code="", failed=failed, returned={}, scenarios=False)
    assert out["verdict"] == "code" and out["steps"] == 2  # looked at the tree, then decided
    assert mcp.calls == [("catia_get_tree", {})]  # only read tools are offered
