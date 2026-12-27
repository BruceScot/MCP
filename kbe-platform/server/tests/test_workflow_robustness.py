"""Stopping instead of repairing when the platform cannot fix a failure; interrupted / stopped tasks."""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import select

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CodeVersion, KnowledgeChunk, Requirement, Task, TraceEvent, User
from kbe_platform.services import Services
from kbe_platform.workflow import actions, failures, stages
from kbe_platform.workflow.engine import MAX_INTERRUPTIONS, WorkflowEngine
from kbe_platform.workflow.failures import interactive_blocker, no_progress, run_blocker, transient
from kbe_platform.workflow.stages import StageContext, Transition, failure_or_stop


# ------------------------------------------------------------------ classification
def test_run_blocker_environment_vs_code():
    lic = run_blocker({"ok": False, "error": "No license available for DMU"}, True, [])
    assert lic and lic.category == "environment" and "已停止自动处理" in lic.message()
    rpc = run_blocker({"ok": False, "error": "The RPC server is unavailable. (0x800706BA)"}, True, [])
    assert rpc and rpc.category == "environment"
    missing = run_blocker({"ok": False, "error": "D:/w/kbe_test.CATScript does not exist"}, False, [])
    assert missing and missing.category == "environment"
    # code problems still go to repair
    assert run_blocker({"ok": False, "error": "Unknown macro function KBE_TestMain"}, False, []) is None
    assert run_blocker({"ok": False, "error": "Expected 'Next' not found"}, False, []) is None  # compile error wins
    assert run_blocker({"ok": False, "error": "Item not found: Geometrical Set.2"}, True, []) is None  # ran: code
    assert run_blocker({"ok": True}, True, [{"ok": False, "detail": "PointCount = 3，期望 5"}]) is None
    log = "ERROR step=[x] KbeException: 取不到 CATIA 的活动文档（E_FAIL；这个 CATIA 有 0 个打开的文档）"
    other = run_blocker({"ok": False, "error": "exit code 1", "log": log}, True, [])
    assert other and other.category == "environment" and "不同的 CATIA 进程" in other.reason
    # the program cannot use CATIA at all (task 1 / task 5 logs): environment, no code repair
    for log in (
        "STEP 连接 CATIA\nERROR step=[连接 CATIA] KbeEnvironmentException: 程序无法使用 CATIA：COMException 0x80004005；"
        "诊断：本程序 64 位；CNEXT 进程 2 个\n",
        "ERROR step=[获取活动零件] KbeException: 取不到 CATIA 的活动文档（对 COM 组件的调用返回了错误 HRESULT E_FAIL。；"
        "这个 CATIA 有 未知 个打开的文档；活动窗口：无）\n",
    ):
        b = run_blocker({"ok": False, "error": "exit code 1", "log": log}, True, [])
        assert b and b.category == "environment" and "CNEXT.exe" in b.advice, log
        assert ("CNEXT 进程 2 个" in b.reason) == ("KbeEnvironmentException" in log)  # the diagnostics reach the designer


def test_run_blocker_verification_only_when_every_failure_is_a_tool_error():
    tool_err = {"ok": False, "detail": "工具调用失败：unknown tool catia_measure_body", "error": True}
    real = {"ok": False, "detail": "PointCount = 3，期望 5"}
    b = run_blocker({"ok": True}, True, [{"ok": True}, tool_err])
    assert b and b.category == "verification"
    assert run_blocker({"ok": True}, True, [tool_err, real]) is None


def test_interactive_and_transient():
    code = 'Set sel = CATIA.ActiveDocument.Selection\nst = sel.SelectElement2(filter, "选择面", False)\n'
    b = interactive_blocker(code)
    assert b and "SelectElement2" in b.reason
    assert interactive_blocker("Sub KBEMain()\nEnd Sub") is None
    assert transient("node disconnected") and transient("catia-mcp restarted")
    assert not transient("tools/call: no answer within 600s")


def test_no_progress_signature():
    prev = {"kind": "runtime", "version": 2, "summary": "ERROR step=[建点] number=438 desc=对象不支持该属性 (line 12)"}
    same = {"kind": "runtime", "version": 3, "summary": "ERROR step=[建点] number=438 desc=对象不支持该属性 (line 15)"}
    assert no_progress(prev, same, 3).category == "no_progress"  # line numbers moved, same error
    assert no_progress(prev, same | {"version": 4}, 4) is None  # previous failure is not from the version before
    other = {"kind": "runtime", "version": 3, "summary": "ERROR step=[建点] number=91 desc=对象变量未设置"}
    assert no_progress(prev, other, 3) is None
    a1 = {"kind": "assertion", "version": 2, "summary": "result_value: PointCount = 3，期望 5"}
    a2 = {"kind": "assertion", "version": 3, "summary": "result_value: PointCount = 4，期望 5"}
    assert no_progress(a1, a2, 3) is None  # a changed value may be progress
    assert no_progress(a1, a2 | {"summary": a1["summary"]}, 3) is not None


# ------------------------------------------------------------------ engine / stages with a database
@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def _task(svc, language="catscript", **fields) -> int:
    async with svc.sm() as s:
        u = User(username="alice")
        s.add(u)
        await s.flush()
        r = Requirement(title="t", description="d", language=language, created_by=u.id)
        s.add(r)
        await s.flush()
        t = Task(requirement_id=r.id, owner_id=u.id, context={}, **fields)
        s.add(t)
        await s.commit()
        return t.id


async def test_recover_requeues_then_stops_a_stage_that_keeps_being_interrupted(svc):
    tid = await _task(svc, stage="execute", status="running")
    engine = WorkflowEngine(svc)
    for i in range(1, MAX_INTERRUPTIONS + 1):
        await engine.recover()
        async with svc.sm() as s:
            t = await s.get(Task, tid)
            assert t.context["interrupted"] == {"stage": "execute", "count": i}
            if i < MAX_INTERRUPTIONS:
                assert t.status == "queued"
                t.status = "running"  # claimed again and interrupted again
                await s.commit()
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.status == "needs_human" and "连续 3 次" in t.message and t.context["blocker"]["category"] == "interrupted"
        await actions.retry(s, t)  # a retry starts a fresh streak
        assert t.status == "queued" and "interrupted" not in t.context and "blocker" not in t.context


async def test_completed_stage_ends_the_interruption_streak(svc, monkeypatch):
    tid = await _task(svc, stage="publish", status="queued")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"interrupted": {"stage": "publish", "count": 2}}
        await s.commit()

    async def fake_publish(ctx):
        return Transition("done", "done", "ok")

    monkeypatch.setitem(stages.STAGES, "publish", fake_publish)
    monkeypatch.setattr("kbe_platform.workflow.engine.STAGES", stages.STAGES)
    await WorkflowEngine(svc).run_stage(tid)
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.status == "done" and "interrupted" not in t.context


async def test_stop_a_running_task(svc, monkeypatch):
    tid = await _task(svc, stage="plan", status="queued")
    started = asyncio.Event()

    async def slow_plan(ctx):
        started.set()
        await asyncio.sleep(60)
        return Transition("generate", "queued")

    monkeypatch.setitem(stages.STAGES, "plan", slow_plan)
    engine = WorkflowEngine(svc)
    await engine.start()
    try:
        await asyncio.wait_for(started.wait(), 10)
        assert engine.cancel_running(tid)
        for _ in range(100):
            async with svc.sm() as s:
                t = await s.get(Task, tid)
                if t.status == "cancelled":
                    break
            await asyncio.sleep(0.05)
        assert t.status == "cancelled" and "plan 阶段运行中停止" in t.message
        assert not engine.cancel_running(tid)  # nothing running any more
        async with svc.sm() as s:
            await actions.retry(s, await s.get(Task, tid))
            await s.commit()
    finally:
        await engine.stop()
    async with svc.sm() as s:
        names = [e.name for e in (await s.execute(TraceEvent.__table__.select())).all()]
        assert "cancelled" in names


async def test_repair_that_changes_nothing_stops(svc):
    tid = await _task(svc, stage="repair", status="running")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        from kbe_platform.models import CodeVersion

        s.add(CodeVersion(task_id=tid, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
        t.context = {"last_failure": {"kind": "runtime", "version": 1, "summary": "x"}}
        await s.commit()

    async def same_code(*a, **k):
        return "Sub KBEMain()\nEnd Sub", "没有发现问题"

    svc.llm.code = same_code
    tr = await WorkflowEngine(svc).run_stage(tid)
    assert tr.status == "needs_human" and tr.stage == "repair" and "没有改动代码" in tr.message


async def test_failure_or_stop_no_progress_only_after_a_repair(svc):
    tid = await _task(svc, stage="execute", status="running")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"last_failure": {"kind": "runtime", "version": 1, "summary": "ERROR number=438 line 3"}}
        req = await s.get(Requirement, t.requirement_id)
        ctx = StageContext(svc, s, t, req)
        again = {"kind": "runtime", "version": 2, "summary": "ERROR number=438 line 9"}
        tr = await failure_or_stop(ctx, dict(again), repaired=False)  # e.g. a designer's edit: still repaired
        assert tr.stage == "repair" and tr.status == "queued"
        t.context = {"last_failure": {"kind": "runtime", "version": 1, "summary": "ERROR number=438 line 3"}}
        tr = await failure_or_stop(ctx, dict(again), repaired=True)
        assert tr.status == "needs_human" and ctx.get("blocker")["category"] == "no_progress"
        assert any(e["name"] == "blocked" for e in ctx.events)


async def test_repair_that_finds_the_test_wrong_redesigns_the_test_once(svc):
    tid = await _task(svc, stage="repair", status="running")
    code = "Sub KBEMain()\nEnd Sub"
    async with svc.sm() as s:
        from kbe_platform.models import CodeVersion

        s.add(CodeVersion(task_id=tid, version=1, source="generate", code=code))
        t = await s.get(Task, tid)
        t.context = {"last_failure": {"kind": "assertion", "version": 1, "summary": "object_exists: Blend.1 不存在"}}
        await s.commit()

    async def test_issue(*a, **k):
        return code, "TEST_ISSUE: 元素名由参数 name 决定，应断言 {result.name}\n```vba\n" + code + "\n```"

    svc.llm.code = test_issue
    tr = await WorkflowEngine(svc).run_stage(tid)
    assert tr.stage == "testspec" and tr.status == "queued" and "测试断言有误" in tr.message
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        assert t.repair_round == 0 and "{result.name}" in t.context["testspec_hint"]
        t.stage, t.status = "repair", "running"  # the redesigned test fails and repair says the same again
        await s.commit()
    tr = await WorkflowEngine(svc).run_stage(tid)
    assert tr.stage == "review" and tr.status == "waiting_human"
    async with svc.sm() as s:
        assert (await s.get(Task, tid)).context["blocker"]["category"] == "verification"


async def test_no_progress_points_at_the_sample_api_library(svc):
    tid = await _task(svc, stage="execute", status="running")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"last_failure": {"kind": "runtime", "version": 1, "summary": "Property 'AddNewBlend.FirstCurve'"}}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        again = {"kind": "runtime", "version": 2, "summary": "Property 'AddNewBlend.FirstCurve'"}
        tr = await failure_or_stop(ctx, again, repaired=True)
        assert tr.status == "needs_human" and "内置样例" in ctx.get("blocker")["advice"] and "import-api" in tr.message


async def test_publish_learns_only_fixes_that_worked_including_human_edits(svc):
    """Task 7: two repairs kept guessing at the blend continuity (same error after each), a designer's edit
    sorting the points fixed it. Only the working fixes become (pending) repair experience."""
    from sqlalchemy import select

    from kbe_platform.models import CodeVersion, KnowledgeChunk, KnowledgeDoc, TestRun

    tid = await _task(svc, stage="repair", status="needs_human")
    check = "ERROR step=[CheckDocument] KbeException: 当前活动文档不是 CATPart"
    blend = "ERROR step=[UpdatePart] KbeException: 零件更新失败，失败对象：KBE_Blend_Surface。原因：The method Update failed"

    def fail(v: int, summary: str) -> dict:
        return {"kind": "runtime", "version": v, "summary": summary, "detail": "log"}

    async with svc.sm() as s:
        t = await s.get(Task, tid)
        user = await s.get(User, t.owner_id)

        async def version(n: int, source: str, notes: str, ok: bool) -> CodeVersion:
            cv = CodeVersion(task_id=tid, version=n, source=source, code=f"code v{n}\nline", notes=notes)
            s.add(cv)
            await s.flush()
            s.add(TestRun(task_id=tid, code_version_id=cv.id, ok=ok))
            return cv

        def repair(f: dict, why: str) -> str:
            return json.dumps({"failure": f, "explanation": why}, ensure_ascii=False)

        await version(1, "generate", "", False)
        await version(2, "repair", repair(fail(1, check), "IsAKindOf 不可用，改读 PartDocument.Part"), False)
        await version(3, "repair", repair(fail(2, blend), "G1 需要支撑面，回退 G0"), False)
        t.context = {"last_failure": fail(3, blend)}
        await s.flush()
        v4 = await actions.edit_code(s, t, user, "code v4\nline", note="先全量更新曲线")
        await s.flush()
        s.add(TestRun(task_id=tid, code_version_id=v4.id, ok=False))
        await version(5, "repair", repair(fail(4, blend), "SetContinuity 索引写错"), False)
        t.context = {"last_failure": fail(5, blend)}
        v6 = await actions.edit_code(s, t, user, "code v6\nSortByX(p);\nline")
        await s.flush()
        s.add(TestRun(task_id=tid, code_version_id=v6.id, ok=True))
        assert json.loads(v6.notes)["failure"]["version"] == 5
        await s.flush()

        req = await s.get(Requirement, t.requirement_id)
        await stages._learn(StageContext(svc, s, t, req), v6, "随机曲面")
        await s.commit()
        docs = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.kind == "errorfix"))).scalars().all()
        human = (await s.execute(select(KnowledgeChunk.text).where(KnowledgeChunk.kind == "errorfix"))).scalars().all()

    learned = {d.meta["code_version"]: d for d in docs}
    assert set(learned) == {2, 6}  # v3 / v4 / v5 failed the same way afterwards: not experience
    assert learned[6].meta["fixed_by"] == "human" and all(d.status == "pending" for d in docs)
    assert any("按 X 升序" in t for t in human)  # the designer's edit, summarized from the diff
    assert not any("回退 G0" in t or "SetContinuity" in t for t in human)


async def test_plan_must_cover_every_function_of_the_spec(svc):
    """A dialog in the spec has no CATIA API: the plan dropped it. It is asked for once more, and what is still missing
    goes to code generation as functions to implement from the spec."""
    from kbe_platform.workflow.schemas import Plan

    tid = await _task(svc, stage="plan", status="running")
    spec = {"summary": "s", "behaviour": ["启动后弹出对话框输入全部参数，取消则退出", "创建点", "更新零件"]}
    plans = [
        {"approach": "a", "steps": [{"id": 1, "description": "创建点", "behaviour": [2]}]},
        {
            "approach": "a",
            "steps": [{"id": 1, "description": "创建点", "behaviour": [2]}, {"id": 2, "description": "更新", "behaviour": [3]}],
        },
    ]
    seen: list[list[dict]] = []

    original = svc.llm.structured

    async def structured(messages, model, **kw):
        if kw.get("purpose") != "plan":  # query expansion
            return await original(messages, model, **kw)
        seen.append(list(messages))
        return Plan.model_validate(plans[len(seen) - 1])

    async def code(messages, **kw):
        seen.append(list(messages))
        return "Sub KBEMain()\nEnd Sub", ""

    svc.llm.structured, svc.llm.code = structured, code
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"spec": spec}
        req = await s.get(Requirement, t.requirement_id)
        ctx = StageContext(svc, s, t, req)
        tr = await stages.stage_plan(ctx)
        assert tr.stage == "generate"
        assert "1. 启动后弹出对话框输入全部参数，取消则退出" in seen[0][-1]["content"]  # numbered in the prompt
        assert "以下功能没有步骤落实" in seen[1][-1]["content"] and "1. 启动后弹出对话框" in seen[1][-1]["content"]
        assert ctx.get("plan")["uncovered"] == ["启动后弹出对话框输入全部参数，取消则退出"]
        await stages.stage_generate(ctx)
        prompt = seen[2][-1]["content"]
        assert "方案没有落实下面这些功能，请按规格实现：\n- 启动后弹出对话框" in prompt and '"uncovered"' not in prompt


def test_the_chosen_route_names_its_catia_apis_for_plan_and_code():
    from kbe_platform.workflow.stages import approach_apis

    opts = [
        {"key": "A", "tools": ["Kbe.MinDistance", "Mechanism.AddJoint", "Kbe.ShowTool", "Mechanisms.Add"]},
        {"key": "B", "tools": ["Clashes.Add"]},
    ]
    ctx = {"approach": {"options": opts}, "approach_choice": {"key": "A"}}
    assert approach_apis(ctx) == ["Mechanism.AddJoint", "Mechanisms.Add"]
    assert approach_apis({"approach": {"options": opts}}) == []


# ------------------------------------------------------------------ task 13 / 14: keep the chosen route
_DMU = {
    "approach": {
        "options": [
            {
                "key": "A",
                "title": "DMU 运动机构",
                "how": "建机构驱动",
                "tools": [
                    "Kbe.AddMechanism",
                    "Kbe.AddRevoluteJoint",
                    "Kbe.DriveAngle",
                    "Kbe.PickField（选轴）",
                    "Mechanism.AddJoint",
                ],
            },
            {"key": "B", "title": "改位置", "how": "Rotated", "tools": ["Kbe.Rotated", "Kbe.SetPosition"]},
        ],
        "recommended": "A",
    },
    "approach_choice": {"key": "A", "note": ""},
}


async def test_code_that_leaves_the_chosen_route_is_a_check_error(svc):
    """Task 13: the final code moved the part with Rotated + SetPosition although DMU Kinematics was chosen."""
    tid = await _task(svc, language="csharp", stage="check", status="running")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = dict(_DMU)
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        # how names no Kbe function: the tools list decides (PickField: plumbing)
        assert stages.approach_functions(ctx) == [["AddMechanism"], ["AddRevoluteJoint"], ["DriveAngle"]]
        moved = 'var p = Kbe.Rotated(pos, axis, 5); Kbe.SetPosition(product, "B.1", p);'
        issue = stages._approach_issue(ctx, moved)
        assert issue.severity == "error" and "Kbe.AddMechanism、Kbe.AddRevoluteJoint、Kbe.DriveAngle" in issue.message
        kept = 'var m = Kbe.AddMechanism(p, "A.1"); var j = Kbe.AddRevoluteJoint(m, p); Kbe.DriveAngle(m, 5);'
        assert stages._approach_issue(ctx, kept) is None
        t.context = {"approach_choice": {"key": "A"}}  # no route chosen: nothing to compare with
        assert stages._approach_issue(ctx, moved) is None
        # task 23: how names the route, alternatives with "/"; tools listing both drive functions no longer requires both
        opt = {
            "key": "A",
            "title": "DMU：建旋转副 + DriveAngle 驱动",
            "how": "Kbe.AddMechanism 建机构，Kbe.AddRevoluteJoint 建旋转副，每步 Kbe.MinDistance/Kbe.SaveDistance 测距",
            "tools": ["Kbe.AddMechanism", "Kbe.AddRevoluteJoint", "Kbe.DriveAngle", "Kbe.DriveCommands", "Kbe.SetPosition"],
        }
        t.context = {"approach": {"options": [opt]}, "approach_choice": {"key": "A"}}
        assert stages.approach_functions(ctx) == [
            ["AddMechanism"],
            ["AddRevoluteJoint"],
            ["MinDistance", "SaveDistance"],
            ["DriveAngle"],
        ]
        code = 'var m = Kbe.AddMechanism(p, "A.1"); Kbe.AddRevoluteJoint(m, p); Kbe.DriveAngle(m, 5);'
        code += " Kbe.SaveDistance(p, a, b, n);"
        assert stages._approach_issue(ctx, code) is None
        issue = stages._approach_issue(ctx, code.replace("Kbe.SaveDistance", "Measure"))
        assert "Kbe.MinDistance 或 Kbe.SaveDistance" in issue.message
        assert issue.severity == "warning"  # task 29: one side helper of four missing is not a swapped route


async def test_review_that_finds_the_route_infeasible_goes_back_to_approach(svc):
    """Task 13: instead of swapping the route itself, the review says it cannot work and the designer chooses again."""
    tid = await _task(svc, language="csharp", stage="generate", status="running")
    original = svc.llm.chat

    async def chat(messages, **kw):
        if kw.get("purpose") == "code_review":
            return {"content": "结论：方案不可行\n- 函数库没有按一根轴建旋转副的函数；依据：KBE 函数库\n建议：选方案 B"}
        return await original(messages, **kw)

    svc.llm.chat = chat
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = dict(_DMU) | {"spec": {"summary": "s", "behaviour": ["旋转 B"]}, "plan": {"approach": "a", "steps": []}}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        tr = await stages.stage_generate(ctx)
        assert tr.stage == "approach" and tr.status == "waiting_human" and "方案 A 不可行" in tr.message
        assert ctx.get("blocker")["category"] == "approach"
        assert ctx.get("approach_chat")[-1]["role"] == "review" and "按一根轴" in ctx.get("approach_chat")[-1]["text"]
        assert "代码复查认为方案 A 不可行" in stages._approach_chat(ctx.task.context)
        cv = await ctx.latest_code()
        assert cv.version == 1 and "方案不可行" in cv.notes  # the generated code is kept for the designer to read
        await s.commit()
    async with svc.sm() as s:  # the designer can choose again right away
        t = await s.get(Task, tid)
        t.stage, t.status = tr.stage, tr.status  # as the engine applies the transition
        await actions.choose_approach(s, t, await s.get(User, t.owner_id), "B")
        assert t.stage == "plan" and t.context["approach_choice"]["key"] == "B"


async def test_an_infeasible_route_is_remembered_after_a_restart_and_needs_confirming(svc):
    """Task 26: the review judged route C infeasible; after 重新开始 the finding was gone and C was chosen again,
    costing three generate / review / test / repair rounds."""
    tid = await _task(svc, language="csharp", stage="generate", status="running")
    original = svc.llm.chat

    async def chat(messages, **kw):
        if kw.get("purpose") == "code_review":
            return {"content": "结论：方案不可行\n- 规格要求 Position.SetComponents 复位，与 DriveAngle 驱动互斥"}
        return await original(messages, **kw)

    svc.llm.chat = chat
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = dict(_DMU) | {"spec": {"summary": "s", "behaviour": ["旋转 B"]}, "plan": {"approach": "a", "steps": []}}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        tr = await stages.stage_generate(ctx)
        assert tr.stage == "approach"
        title = _DMU["approach"]["options"][0]["title"]
        assert ctx.get("approach_reviews") == [{"title": title, "text": ctx.get("approach_reviews")[0]["text"]}]
        t.stage, t.status = "approach", "waiting_human"
        await actions.restart(s, t, await s.get(User, t.owner_id))
        assert "approach_chat" not in t.context and t.context["approach_reviews"][0]["title"] == title
        prompt = stages._approach_chat(t.context)  # the selection model sees it and judges it against the new spec
        assert "以前的代码复查结论" in prompt and f"方案“{title}”不可行" in prompt and "SetComponents" in prompt
        # the model marked the route infeasible: the designer has to confirm choosing it
        opts = [
            {"key": "A", "title": title, "how": "h", "infeasible": "规格要求 SetComponents"},
            {"key": "B", "title": "b", "how": "h"},
        ]
        t.context = t.context | {"approach": {"options": opts, "recommended": "B"}}
        t.stage, t.status = "approach", "waiting_human"
        with pytest.raises(actions.ActionError, match="不可行"):
            await actions.choose_approach(s, t, await s.get(User, t.owner_id), "A")
        await actions.choose_approach(s, t, await s.get(User, t.owner_id), "A", confirm=True)
        assert t.stage == "plan" and t.context["approach_choice"]["key"] == "A"


def test_an_infeasible_route_is_not_recommended():
    from kbe_platform.workflow.schemas import Approach

    opts = [{"key": "A", "title": "a", "how": "h", "infeasible": "x"}, {"key": "B", "title": "b", "how": "h"}]
    with pytest.raises(ValueError, match="不可行"):
        Approach(options=opts, recommended="A", need_choice=True)
    assert Approach(options=opts, recommended="B", need_choice=True).options[0].infeasible == "x"
    only = [opts[0]]  # every route infeasible: the designer decides
    assert Approach(options=only, recommended="A", need_choice=True).recommended == "A"


async def test_the_review_after_a_repair_is_shown_what_the_repair_changed(svc):
    from kbe_platform.workflow.code_review import review_code

    tid = await _task(svc, language="csharp", stage="repair", status="running")
    seen = []

    async def chat(messages, **kw):
        seen.append(messages[-1]["content"])
        return {"content": "结论：通过"}

    svc.llm.chat = chat
    before = "\n".join(f"line {i}" for i in range(60))
    after = before.replace("line 30", "line 30 fixed")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"spec": {"summary": "s"}}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        assert await review_code(ctx, after, source="修复", api="", before=before) is None
        assert await review_code(ctx, after, source="生成", api="") is None
    assert "这次修复的改动" in seen[0] and "+line 30 fixed" in seen[0] and "-line 30" in seen[0]
    assert "line 30 fixed" in seen[0].split("## 待复查的代码")[1]  # the full code is still there
    assert "这次修复的改动" not in seen[1]


async def test_same_library_error_in_two_versions_stops(svc):
    """Task 14: AddCommand inside Kbe.AddRevoluteJoint failed in v3 and v5 (v4 failed elsewhere); 4 repair rounds."""
    tid = await _task(svc, language="csharp", stage="execute", status="running")
    lib = "ERROR step=[建机构] KbeException: 给旋转副加角度命令失败：类型不匹配。 (0x80020005 (DISP_E_TYPEMISMATCH))"
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        tr = await failure_or_stop(ctx, {"kind": "runtime", "version": 3, "summary": lib, "detail": lib})
        assert tr.stage == "repair" and tr.status == "queued"
        other = "ERROR step=[建机构] KbeException: CreateReferenceFromName failed"
        tr = await failure_or_stop(ctx, {"kind": "runtime", "version": 4, "summary": other, "detail": other}, True)
        assert tr.status == "queued"
        again = lib.replace("类型不匹配", "类型不匹配（第二次）")
        tr = await failure_or_stop(ctx, {"kind": "designer", "version": 5, "summary": "设计师测试不通过", "detail": again}, True)
        assert tr.status == "needs_human" and ctx.get("blocker")["category"] == "library"
        assert "第 3 版、第 5 版" in tr.message and "给旋转副加角度命令失败" in tr.message
        own = {"kind": "runtime", "version": 6, "summary": "ERROR step=[x] KbeException: 没有选择轴"}  # Kbe.Fail in the code
        assert failures.library_error(own) == ""


async def test_manual_operation_reference_reaches_later_stages_and_can_be_corrected(svc):
    """The designer's experience: the model describes the manual CATIA operation well. It is asked once before 选型,
    goes into every later prompt marked unverified, and the designer can correct it."""
    tid = await _task(svc, language="csharp", stage="approach", status="running")
    seen: list[str] = []
    original = svc.llm.chat

    async def chat(messages, **kw):
        seen.append(kw.get("purpose"))
        return await original(messages, **kw)

    svc.llm.chat = chat
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"spec": {"summary": "创建坐标点", "behaviour": ["创建点"]}}  # off by default (12-23)
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        await stages.stage_approach(ctx)
        assert "manual_ops" not in seen and ctx.get("manual_ops") is None
        t.context = {"spec": {"summary": "创建坐标点", "behaviour": ["创建点"]}, "manual_ops_on": True}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        await stages.stage_approach(ctx)
        assert seen.count("manual_ops") == 1 and "零件设计" in ctx.get("manual_ops")["text"]
        system = ctx.system()["content"]
        assert "## 手动操作参考（模型知识，未验证" in system and "AddNewPointCoord" in system
        await stages.stage_approach(ctx)  # discussing or choosing again does not ask again
        assert seen.count("manual_ops") == 1
        t.stage, t.status = "approach", "waiting_human"
        await actions.set_manual_ops(s, t, await s.get(User, t.owner_id), "装配设计中手动旋转")
        assert t.status == "queued" and t.stage == "approach"
        system = ctx.system()["content"]
        assert "设计师修改过" in system and "装配设计中手动旋转" in system
        await s.commit()


def test_spec_versions_keep_every_different_spec():
    from kbe_platform.workflow import spec_versions as sv

    old = {"spec": {"title": "a"}}  # a task from before spec versions: its spec becomes v1
    ctx = sv.with_version(old, {"title": "b"}, "edit", by="alice", note="改标题")
    got = [(v["version"], v["source"], v["spec"]["title"]) for v in ctx["spec_versions"]]
    assert got == [(1, "earlier", "a"), (2, "edit", "b")]
    assert sv.with_version(ctx, {"title": "b"}, "edit")["spec_versions"] == ctx["spec_versions"]  # unchanged: no version
    chat = [{"role": "user", "stage": "spec_review", "at": "2999-01-01T00:00:00+00:00", "content": "确定"}]
    assert len(sv.unapplied_discussion(ctx | {"task_chat": chat})) == 1
    assert sv.unapplied_discussion(ctx | {"task_chat": [chat[0] | {"at": "2000-01-01T00:00:00+00:00"}]}) == []


async def test_each_numbered_step_of_the_requirement_finds_its_recipe(svc, monkeypatch):
    """Site 12-22: a 7-step fixture requirement got none of the 3 recipes in its spec - the spec stage did not
    search recipes, and the whole text was one query. Each numbered step is now searched on its own."""
    from kbe_platform.workflow.context import requirement_items

    text = "检具需求：\n1. 选择引导线，做翻边支撑\n   截断可选\n2. 文字实体最小外框草图\n3. 厚曲面\n4. 曲面上自动分布圆"
    assert requirement_items(text) == [
        "1. 选择引导线，做翻边支撑\n   截断可选", "2. 文字实体最小外框草图", "3. 厚曲面", "4. 曲面上自动分布圆"
    ]  # fmt: skip
    assert requirement_items("没有编号的需求") == []
    tid = await _task(svc, language="csharp", stage="spec", status="running")
    titles = {"翻边支撑": 1, "文字实体最小外框": 2, "曲面自动分布圆": 3, "其他配方": 4}
    asked: list[str] = []

    async def search(s, query, kinds=None, k=5, **kw):
        asked.append(query)
        hit = next((t for t in titles if t[:2] in query), None)  # the step names its recipe
        hits = [hit] if hit and len(query) < 40 else ["其他配方"]  # the whole text: one unrelated recipe wins
        return [Hit(chunk_id=titles[h], doc_id=titles[h], kind="recipe", title=h, text=h, score=1.0) for h in hits]

    from kbe_platform.kb.service import Hit

    async def whole(s, doc_id):
        return f"配方：{doc_id}"

    async def no_cite(self, hits):
        return None

    monkeypatch.setattr(StageContext, "cite", no_cite)
    monkeypatch.setattr(svc.kb, "search", search)
    monkeypatch.setattr(svc.kb, "document_text", whole)
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        req = await s.get(Requirement, t.requirement_id)
        req.description = text
        out = await StageContext(svc, s, t, req).recipes(text)
    assert len(asked) == 5  # four steps, then the whole text
    for doc in (1, 2, 3, 4):  # the three of the steps (the 厚曲面 step has none of its own), and the whole text's
        assert out.count(f"配方：{doc}") == 1


async def test_route_check_reads_alternatives_and_fallbacks_and_only_a_swapped_route_blocks(svc):
    """Task 34: "A（说明）或 B" and "A / 逐段 B" are alternatives, a fallback is not the route, and a side helper
    left out no longer sends the code to repair (the repairs added interference checks only to pass the check)."""
    from kbe_platform.codecheck.checker import CheckResult, Issue

    tid = await _task(svc, language="csharp", stage="check", status="running")
    how = (
        "3) 截断：Kbe.AddPlaneParallelThroughPoint（过点 (0,0,CutPositionZ)、平行 XY）或 Kbe.AddPlaneEquation 建平面，"
        "Kbe.SplitKeeping 保留一侧。4) Kbe.FlangeSupport 一次完成（备用：Kbe.ReflectLine、Kbe.Intersect 逐步）。"
        "5) Kbe.Join 后用 Kbe.CheckInterference / 逐段 Kbe.MinDistance 验证。"
    )
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"approach": {"options": [{"key": "A", "title": "配方", "how": how}]}, "approach_choice": {"key": "A"}}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        assert stages.approach_functions(ctx) == [
            ["AddPlaneParallelThroughPoint", "AddPlaneEquation"],
            ["SplitKeeping"],
            ["FlangeSupport"],
            ["Join"],
            ["CheckInterference", "MinDistance"],
        ]
        code = "Kbe.AddPlaneEquation(p, g, 0, 0, 1, 5, n); Kbe.SplitKeeping(); Kbe.FlangeSupport(); Kbe.Join();"
        issue = stages._approach_issue(ctx, code)
        assert issue.severity == "warning" and "Kbe.CheckInterference 或 Kbe.MinDistance" in issue.message
        clean = CheckResult(ok=True, issues=[], api_strict=True, stats={"errors": 0})
        kept = stages.with_route_issue(clean, issue)
        assert kept.ok and kept.stats["errors"] == 0 and kept.issues == [issue]  # shown to the review only
        swapped = stages.with_route_issue(clean, Issue("error", "approach", 1, "换了路线", ""))
        assert not swapped.ok and swapped.stats["errors"] == 1


async def test_approach_functions_are_checked_against_their_signatures(svc, monkeypatch):
    """Task 34: chosen by name only, Kbe.CheckInterference (assembly instances) was to check that surfaces are
    joined. The options are checked once against the signatures; a misused function makes the approach revise."""
    from kbe_platform.workflow.schemas import Approach, ApproachCheck, ApproachProblem

    tid = await _task(svc, language="csharp", stage="approach", status="running")
    first = Approach.model_validate(
        {
            "options": [{"key": "A", "title": "接合", "how": "Kbe.Join 接合后用 Kbe.CheckInterference 检查连通"}],
            "recommended": "A",
            "need_choice": False,
        }
    )
    fixed = Approach.model_validate(
        {
            "options": [{"key": "A", "title": "接合", "how": "Kbe.Join 接合，Kbe.GetArea 核对"}],
            "recommended": "A",
            "need_choice": False,
        }
    )
    prompts_seen: list[str] = []
    answers = iter([first, fixed])

    async def run(agent, user, **kw):
        prompts_seen.append(user)
        return next(answers)

    async def structured(messages, schema, **kw):
        assert schema is ApproachCheck
        prompts_seen.append(messages[-1]["content"])
        return ApproachCheck(problems=[ApproachProblem(option="A", function="Kbe.CheckInterference", problem="查装配组件")])

    monkeypatch.setattr(stages.llm_agent, "run", run)
    monkeypatch.setattr(svc.llm, "structured", structured)
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        t.context = {"spec": {"summary": "接合曲面", "behaviour": ["接合"]}, "manual_ops": {"text": "-"}}
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        await stages.stage_approach(ctx)
        check, again = prompts_seen[1], prompts_seen[2]
        assert "Kbe.CheckInterference(dynamic product" in check and "Kbe.Join(" in check
        assert "## 函数用途核对" in again and "Kbe.CheckInterference：查装配组件" in again
        assert "GetArea" in ctx.get("approach")["options"][0]["how"]


async def test_modules_named_in_the_requirement_keep_their_functions(svc):
    """Production work is mostly in assemblies: when the requirement says so, the assembly functions keep their full
    entries in later prompts even if the chosen route did not list the assembly module."""
    tid = await _task(svc, language="csharp", stage="plan", status="running")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        r = await s.get(Requirement, t.requirement_id)
        r.description = "在装配中编辑后盖零件，检查检具与零件的干涉"
        t.context = {
            "approach": {"options": [{"key": "A", "title": "曲面", "how": "x", "modules": ["创成式外形"]}]},
            "approach_choice": {"key": "A"},
        }
        ctx = StageContext(svc, s, t, r)
        assert {"gsd", "product", "spa"} <= set(ctx.modules)
        assert "Kbe.CheckInterference(dynamic product" in ctx.lang_values()["funclib"]
        t.context = {}  # no route chosen yet: the whole library, nothing to add
        assert StageContext(svc, s, t, r).modules == []


async def test_a_recipe_run_through_the_pipeline_keeps_its_published_program_as_reference(svc, monkeypatch):
    """Designer 12-23: a recipe is run through the pipeline once; the tested, published program is kept in a server
    folder and given next to the recipe later (whole for generate / repair, its calls for the plan)."""
    from types import SimpleNamespace

    from kbe_platform.api import kb as kb_api
    from kbe_platform.kb import recipe_refs
    from kbe_platform.kb.service import Hit

    svc.extras["engine"] = SimpleNamespace(wake=lambda: None)
    recipe = "标题：翻边支撑\n调用链：\n1. Kbe.FlangeSupport(…)\n要点：\n- 过程数据保留"
    tid = await _task(svc, language="csharp", stage="generate", status="running")
    async with svc.sm() as s:
        doc = await svc.kb.add_document(s, kind="recipe", title="配方：翻边支撑", content=recipe, stack="catia")
        user = await s.get(User, (await s.get(Task, tid)).owner_id)
        out = await kb_api.start_reference_program(doc.id, kb_api.RecipeRefIn(), s, user, svc)
        ref_task = await s.get(Task, out["task"]["id"])
        req = await s.get(Requirement, ref_task.requirement_id)
        assert req.title == "参考程序：翻边支撑" and "Kbe.FlangeSupport" in req.description
        assert ref_task.context["recipe_ref"]["doc_id"] == doc.id
        # designer 12-24: the draft is opened on the 提交需求 page; what is submitted from there is used
        draft = await kb_api.reference_program_draft(doc.id, s, svc)
        assert draft["title"] == "参考程序：翻边支撑" and "Kbe.FlangeSupport" in draft["description"]
        body = kb_api.RecipeRefIn(title=draft["title"], description=draft["description"] + "\n补充：X+ 加厚", ref_tools=[7])
        edited = await s.get(Task, (await kb_api.start_reference_program(doc.id, body, s, user, svc))["task"]["id"])
        assert (await s.get(Requirement, edited.requirement_id)).description.endswith("补充：X+ 加厚")
        assert edited.context["recipe_ref"]["doc_id"] == doc.id and edited.context.get("ref_tools") == [7]
        code = (
            "public static class KbeTool { public static void Run() {\n"
            '  var r = Kbe.FlangeSupport(part, null, g, gs, 20, 0.5, "F", null, null);\n'
            '  Kbe.Join(part, g, x, "J"); } }'
        )
        cv = CodeVersion(task_id=ref_task.id, version=3, source="repair", code=code)
        s.add(cv)
        await s.flush()
        ctx = StageContext(svc, s, ref_task, req)
        assert "参考程序" in await stages._save_recipe_reference(ctx, cv, 1)
        assert recipe_refs.listing(svc.settings, doc, await svc.kb.document_text(s, doc.id))[0]["release"] == 1
        await s.commit()
        doc_id = doc.id

    async def search(s, query, kinds=None, k=5, **kw):
        return [Hit(chunk_id=1, doc_id=doc_id, kind="recipe", title="配方：翻边支撑", text=recipe, score=1.0)]

    async def no_cite(self, hits):
        return None

    monkeypatch.setattr(StageContext, "cite", no_cite)
    monkeypatch.setattr(svc.kb, "search", search)
    async with svc.sm() as s:
        # the task that makes a recipe's reference program gets that recipe only, whatever its text finds or names
        other = await svc.kb.add_document(
            s, kind="recipe", title="配方：布圆测试", content="标题：布圆测试\n别的做法", stack="catia"
        )
        own = await s.get(Task, out["task"]["id"])
        own_req = await s.get(Requirement, own.requirement_id)
        own_req.description += "\n参考《布圆测试》"

        async def finds_other(s, query, kinds=None, k=5, **kw):
            return [Hit(chunk_id=2, doc_id=other.id, kind="recipe", title=other.title, text="别的做法", score=1.0)]

        with monkeypatch.context() as m:
            m.setattr(svc.kb, "search", finds_other)
            text = await StageContext(svc, s, own, own_req).recipes("布圆")
        assert "调用链：" in text and "别的做法" not in text
        t = await s.get(Task, tid)
        ctx = StageContext(svc, s, t, await s.get(Requirement, t.requirement_id))
        text = await ctx.recipes("翻边支撑")
        assert "【配方参考程序｜CATIA 中测试通过】" in text and "Kbe.FlangeSupport(part, null" in text and "改过" not in text
        t.stage = "plan"
        text = await ctx.recipes("翻边支撑")
        assert "Kbe.FlangeSupport、Kbe.Join" in text and "Kbe.FlangeSupport(part" not in text
        t.stage = "generate"
        chunk = (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))).scalars().first()
        chunk.text += "\n- 新要点"  # the recipe changed after its reference was made
        await s.flush()
        assert "配方在参考程序生成后改过" in await ctx.recipes("翻边支撑")


async def test_the_recipes_a_requirement_names_always_come_along(svc, monkeypatch):
    """Designer 12-27 (tasks 74 - 76 named three recipes and got two): named recipes do not depend on the search and
    do not take one of its rag_recipe_k places; switched off ones and very short titles in running text do not count."""
    from kbe_platform.kb.service import Hit

    tid = await _task(svc, language="csharp", stage="plan", status="running")
    ids = {}
    async with svc.sm() as s:
        for title, on in [("配方：圆角处理", True), ("配方：翻边支撑测试（教材）", True), ("配方：布圆测试", True),
                          ("配方：停用的配方", False), ("凸台", True), ("其他一", True), ("其他二", True)]:  # fmt: skip
            d = await svc.kb.add_document(
                s, kind="recipe", title=title, content=f"标题：{title}\n正文 {title}", source="test:" + title
            )
            d.enabled = on
            ids[title] = d.id
        await s.commit()

    async def search(s, query, kinds=None, k=5, **kw):
        return [Hit(1, ids[t], "recipe", t, "x", 1.0) for t in ("其他一", "配方：布圆测试", "其他二")]

    monkeypatch.setattr(svc.kb, "search", search)
    svc.settings.rag_recipe_k = 1
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        req = await s.get(Requirement, t.requirement_id)
        req.title, req.description = "工具", "依次参考：翻边支撑测试、《布圆测试》、停用的配方；拉伸凸台"
        ctx = StageContext(svc, s, t, req)
        text = await ctx.recipes("q")
        assert text.index("正文 配方：翻边支撑测试") < text.index("正文 配方：布圆测试") < text.index("正文 其他一")
        assert text.count("正文 配方：布圆测试") == 1
        assert not any(x in text for x in ("停用的配方", "圆角处理", "凸台", "其他二"))
        req.description = "按《凸台》做"
        assert "正文 凸台" in await ctx.recipes("q")


async def test_a_requirement_reuses_the_published_tools_it_names(svc, monkeypatch):
    """Designer 12-23: a requirement asks to reuse a published tool (chosen at submission or named in the text);
    the stages get its current release's program, whole for generate / repair, its calls otherwise."""
    from kbe_platform.models import ToolRelease

    async def no_hits(s, query, kinds=None, k=5, **kw):
        return []

    monkeypatch.setattr(svc.kb, "search", no_hits)
    tid = await _task(svc, language="csharp", stage="generate", status="running")
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        r0 = Requirement(title="翻边支撑", description="d", language="csharp", created_by=t.owner_id)
        s.add(r0)
        await s.flush()
        old = Task(requirement_id=r0.id, owner_id=t.owner_id, stage="done", status="done", context={})
        s.add(old)
        await s.flush()
        code = 'public static class KbeTool { public static void Run() { Kbe.FlangeSupport(part, null, g, gs, 20, 0.5, "F"); } }'
        cv = CodeVersion(task_id=old.id, version=2, source="repair", code=code)
        s.add(cv)
        await s.flush()
        s.add(ToolRelease(requirement_id=old.requirement_id, task_id=old.id, code_version_id=cv.id, name="翻边支撑",
                          version=1, released_by=old.owner_id))  # fmt: skip
        t = await s.get(Task, tid)
        req = await s.get(Requirement, t.requirement_id)
        ctx = StageContext(svc, s, t, req)
        assert await ctx.recipes("x") == "（无）"  # neither chosen nor named
        req.description = "参考《翻边支撑》的做法，再加一个圆角"
        text = await ctx.recipes("x")
        assert "【参考已发布工具｜CATIA 中测试通过】翻边支撑 v1" in text and "Kbe.FlangeSupport(part" in text
        req.description = "再加一个圆角"
        t.context = {**t.context, "ref_tools": [old.requirement_id]}
        t.stage = "plan"
        text = await ctx.recipes("x")
        assert "Kbe.FlangeSupport" in text and "Kbe.FlangeSupport(part" not in text
