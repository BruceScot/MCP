"""Harness around the pipeline: journal, test-design budget, version scores, rollback and the repair ledger."""

from __future__ import annotations

import json

import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CodeVersion, Requirement, Task, User
from kbe_platform.services import Services
from kbe_platform.workflow import harness, stages
from kbe_platform.workflow.stages import StageContext


@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake", test_design_rounds=2
        )
    )
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def _task(s, stage: str, context: dict) -> tuple[Task, Requirement]:
    u = User(username="alice")
    s.add(u)
    await s.flush()
    r = Requirement(title="t", description="d", language="catscript", created_by=u.id)
    s.add(r)
    await s.flush()
    t = Task(requirement_id=r.id, owner_id=u.id, stage=stage, status="running", context=context)
    s.add(t)
    await s.flush()
    return t, r


def test_scores():
    assert harness.score({"kind": "static"}) == 0 and harness.score({"kind": "runtime"}) == 1
    assert harness.score({"kind": "assertion", "passed": 3, "total": 4}) == 2.75 and harness.score(None) == 3


async def test_test_design_budget_and_problem_memory(svc):
    async with svc.sm() as s:
        t, r = await _task(s, "testspec", {})
        ctx = StageContext(svc, s, t, r)
        assert harness.spend_test_round(ctx, "断言 A 写错")
        assert not harness.spend_test_round(ctx, "断言 A 写错")  # the same problem again: no new round for it
        assert harness.spend_test_round(ctx, "准备步骤缺少参数")
        assert not harness.spend_test_round(ctx, "断言 B 写错")  # test_design_rounds = 2
        assert "1. 断言 A 写错" in harness.test_problems_prompt(t.context)
        kinds = [(e["kind"], e["title"][:6]) for e in t.context["journal"]]
        assert kinds == [
            ("action", "重新设计测试"),
            ("problem", "重新设计后仍"),
            ("action", "重新设计测试"),
            ("problem", "测试设计已修"),
        ]


async def test_repair_goes_back_to_the_best_version_and_sees_earlier_attempts(svc):
    good = 'Sub CATMain()\n  KBE_Result "n", 3\nEnd Sub'
    worse = "Sub CATMain()\n  Err.Raise 1\nEnd Sub"
    async with svc.sm() as s:
        t, r = await _task(s, "repair", {"spec": {"summary": "建 3 个点"}})
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code=good))
        s.add(
            CodeVersion(
                task_id=t.id,
                version=2,
                source="repair",
                code=worse,
                notes=json.dumps({"explanation": "改用 Err.Raise 报告错误", "base": 1}, ensure_ascii=False),
            )
        )
        await s.flush()
        ctx = StageContext(svc, s, t, r)
        harness.record_score(ctx, 1, {"kind": "assertion", "version": 1, "summary": "点数为 2", "passed": 1, "total": 2})
        failure = {"kind": "runtime", "version": 2, "summary": "运行出错 Err 1"}
        harness.record_score(ctx, 2, failure)
        ctx.update(last_failure=failure)
        assert harness.best_version(ctx, 2) == 1

        prompts_seen: list[str] = []

        async def code(messages, **kw):
            prompts_seen.append(messages[-1]["content"])
            if len(prompts_seen) == 1:
                return good.replace("3", "4"), "点数算错了，改成 4。\n```vb\n...\n```"
            return worse, "再试 Err.Raise\n```vb\n...\n```"

        svc.llm.code = code
        tr = await stages.stage_repair(ctx)
        assert tr.stage == "check"
        p = prompts_seen[0]
        assert "## 当前代码（第 1 版）" in p and "点数为 2" in p  # repaired from v1 with v1's failure
        assert "第 2 版（修复 1 版）：改用 Err.Raise 报告错误；结果：运行出错 Err 1" in p
        latest = await ctx.latest_code()
        assert latest.version == 3 and json.loads(latest.notes)["base"] == 1
        titles = [e["title"] for e in t.context["journal"]]
        assert titles[0].startswith("第 2 版比第 1 版更差") and titles[-1].endswith("在第 1 版基础上生成第 3 版")

        # a repair that returns a version that already failed stops instead of testing it again
        harness.record_score(ctx, 3, {"kind": "assertion", "version": 3, "summary": "点数为 4", "passed": 1, "total": 2})
        tr = await stages.stage_repair(ctx)
        assert tr.status == "needs_human" and "与第 2 版完全相同" in tr.message


class _Docs:
    """A node's catia-mcp that only tracks open documents."""

    tools = [{"name": n} for n in ("catia_list_documents", "catia_save_as", "catia_close_document")]

    def __init__(self, names):
        self.docs, self.calls = list(names), []

    async def call_tool(self, tool, args, timeout=120):
        self.calls.append((tool, args.get("document")))
        if tool == "catia_list_documents":
            return {"documents": [{"name": n} for n in self.docs]}
        if tool == "catia_close_document":
            self.docs.remove(args["document"])
            if args["document"].endswith(".CATProduct"):  # closing a product releases its parts
                self.docs = [n for n in self.docs if n not in ("P1.CATPart", "P2.CATPart")]
        return {"ok": True}


async def test_documents_left_by_a_test_are_saved_and_closed(svc):
    mcp = _Docs(["Mine.CATPart", "Asm.CATProduct", "P1.CATPart", "P2.CATPart"])
    async with svc.sm() as s:
        t, r = await _task(s, "execute", {})
        ctx = StageContext(svc, s, t, r)
        await stages._close_test_documents(ctx, mcp, {"Mine.CATPart"}, "C:/runs/x")
    saves = [d for tool, d in mcp.calls if tool == "catia_save_as"]
    closes = [d for tool, d in mcp.calls if tool == "catia_close_document"]
    assert saves == ["P1.CATPart", "P2.CATPart", "Asm.CATProduct"]  # parts before the assembly that uses them
    assert closes == ["Asm.CATProduct"] and mcp.docs == ["Mine.CATPart"]  # the designer's own document stays


async def test_test_documents_are_closed_after_save_as_renamed_them(svc):
    """R34: SaveAs renames a document after its file, upper-cased (task 6: TestAsm.CATProduct -> TESTASM.CATProduct);
    the test model must still be closed, or the next test cannot reuse the part number."""

    class Upper(_Docs):
        async def call_tool(self, tool, args, timeout=120):
            if tool == "catia_save_as":
                self.calls.append((tool, args["document"]))
                stem, ext = args["document"].rsplit(".", 1)
                self.docs[self.docs.index(args["document"])] = f"{stem.upper()}.{ext}"
                return {"ok": True}
            if tool == "catia_close_document" and args["document"].endswith(".CATProduct"):
                self.calls.append((tool, args["document"]))
                self.docs = [n for n in self.docs if n.endswith(".CATPart") and n == "Mine.CATPart"]
                return {"ok": True}
            return await super().call_tool(tool, args, timeout)

    mcp = Upper(["Mine.CATPart", "TestAsm.CATProduct", "Part6.CATPart"])
    async with svc.sm() as s:
        t, r = await _task(s, "execute", {})
        await stages._close_test_documents(StageContext(svc, s, t, r), mcp, {"Mine.CATPart"}, "C:/runs/x")
    assert [d for tool, d in mcp.calls if tool == "catia_close_document"] == ["TESTASM.CATProduct"]
    assert mcp.docs == ["Mine.CATPart"]


async def test_the_test_model_is_made_active_before_the_program_runs(svc):
    class Mcp:
        tools = [{"name": "catia_activate_document"}]
        calls: list = []

        async def call_tool(self, tool, args, timeout=120):
            self.calls.append((tool, args))
            return {"ok": True}

    mcp = Mcp()
    setup = {"ok": True, "results": [{"step": 1, "tool": "catia_new_product", "result": {"document": "Asm.CATProduct"}}]}
    async with svc.sm() as s:
        t, r = await _task(s, "execute", {})
        await stages._activate_test_model(StageContext(svc, s, t, r), mcp, setup)
    assert mcp.calls == [("catia_activate_document", {"document": "Asm.CATProduct"})]


def test_setup_feedback_names_the_failed_step_first():
    """Task 21: the failing last preparation step was cut off the feedback, so the next design repeated it."""
    from kbe_platform.workflow.schemas import Assertion, SetupStep, TestSpec
    from kbe_platform.workflow.stages import _setup_feedback

    steps = [SetupStep(tool="catia_gsd_point", args={"x": i, "y": 0, "z": 0, "name": f"P{i}"}) for i in range(1, 40)]
    steps.append(SetupStep(tool="catia_update", args={"document": "product"}))
    ts = TestSpec(setup=steps, assertions=[Assertion(type="macro_ok")])
    results = [{"step": i, "tool": "catia_gsd_point", "ok": True, "result": {"ok": True, "name": f"P{i}"}} for i in range(1, 40)]
    results.append({"step": 40, "tool": "catia_update", "ok": False, "error": "Document 'product' is not open."})
    text = _setup_feedback({"ok": False, "executed": 40, "planned": 40, "failed": 1, "results": results}, ts)
    head = text[:1200]  # what the next test design is given
    assert "失败：第 40 步 catia_update" in head and '"document": "product"' in head and "is not open" in head
    assert "成功的步骤：1.catia_gsd_point" in text


def test_long_decision_keeps_its_whole_text():
    from kbe_platform.models import Task
    from kbe_platform.workflow import harness

    t = Task(context={})
    text = "按讨论修订：" + "旋转副的两个平面由用户选择；" * 40
    harness.record(t, "review", "action", text, "补充说明")
    e = t.context["journal"][-1]
    assert e["title"].endswith("……") and len(e["title"]) <= harness.TITLE_MAX + 2
    assert e["detail"].startswith(text) and e["detail"].endswith("补充说明")
    assert harness.same_title(e, text)


def test_setup_rejected_before_running_names_the_bad_arguments():
    """Task 23: catia-mcp rejected the whole setup (circle given as x / y / radius) and the next design only saw
    "0 steps run, 0 failed"."""
    from kbe_platform.workflow.schemas import TestSpec
    from kbe_platform.workflow.stages import _setup_feedback

    ts = TestSpec.model_validate(
        {
            "setup": [
                {"tool": "catia_new_part", "args": {}},
                {"tool": "catia_create_sketch", "args": {"elements": [{"type": "circle", "x": 0, "y": 0, "radius": 10}]}},
            ],
            "assertions": [{"type": "macro_ok"}],
        }
    )
    errors = [{"step": 2, "tool": "catia_create_sketch", "error": "elements.0.circle.cx: Field required"}]
    text = _setup_feedback({"ok": False, "executed": 0, "validation_errors": errors}, ts)
    assert "第 2 步 catia_create_sketch" in text and '"radius": 10' in text and "circle.cx: Field required" in text
