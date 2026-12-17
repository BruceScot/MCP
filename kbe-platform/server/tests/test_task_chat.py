"""Discussing a stopped task: chat with the situation, a conclusion, retry with it, later stages see it."""

from __future__ import annotations

import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CodeVersion, Requirement, Task, User
from kbe_platform.services import Services
from kbe_platform.workflow import actions, task_chat
from kbe_platform.workflow.engine import WorkflowEngine


@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def _stopped_task(svc) -> int:
    async with svc.sm() as s:
        u = User(username="alice")
        s.add(u)
        await s.flush()
        r = Requirement(title="创建点", description="按坐标创建点", language="catscript", created_by=u.id)
        s.add(r)
        await s.flush()
        ctx = {
            "spec": {"title": "t", "acceptance": ["宏运行无错误", "点 P1 的坐标为 (10, 0, 0)"]},
            "blocker": {"category": "verification", "reason": "断言字段路径不存在"},
            "last_failure": {"kind": "assertion", "summary": "tool_value: point 不存在"},
        }
        t = Task(requirement_id=r.id, owner_id=u.id, stage="testspec", status="needs_human", context=ctx, message="测试设计有误")
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
        await s.commit()
        return t.id


async def test_discuss_conclude_and_retry_with_guidance(svc):
    tid = await _stopped_task(svc)
    calls = svc.llm._transport.calls
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        req = await s.get(Requirement, t.requirement_id)
        out = await task_chat.chat(svc, s, t, req, "为什么停了？")
        await s.commit()
        assert "停下的直接原因" in out["answer"] and len(out["history"]) == 2
        system = next(b for p, b in reversed(calls) if p == "task_chat")["messages"][0]["content"]
        # the model sees why it stopped, the failure and the code
        assert "断言字段路径不存在" in system and "tool_value: point 不存在" in system and "Sub KBEMain" in system
        text = await task_chat.conclude(svc, s, t, req)
        assert text.startswith("- 点的名称统一用 KBE_P1")
        await actions.retry(s, t, text)
        await s.commit()
        assert t.status == "queued" and t.context["user_guidance"][0]["stage"] == "testspec"
        assert "blocker" not in t.context and t.context["task_chat"]  # the discussion is kept

    calls.clear()
    await WorkflowEngine(svc).run_stage(tid)
    testspec = next(b for p, b in calls if p == "testspec")
    assert "设计师在任务中途给出的说明" in testspec["messages"][0]["content"]
    assert "KBE_P1" in testspec["messages"][0]["content"]


async def test_only_stopped_tasks_or_code_review_hand_a_conclusion_over(svc):
    """Asking is always possible (task_chat.chat); a conclusion goes to the platform only where it can be used."""
    tid = await _stopped_task(svc)
    async with svc.sm() as s:
        t = await s.get(Task, tid)
        req = await s.get(Requirement, t.requirement_id)
        with pytest.raises(actions.ActionError, match="还没有讨论"):
            await task_chat.conclude(svc, s, t, req)
        for status, stage, ok in [
            ("queued", "testspec", False),
            ("running", "execute", False),
            ("waiting_human", "review", True),
            ("waiting_human", "spec_review", True),
            ("waiting_human", "approach", True),  # the discussion drives the pipeline wherever it waits
        ]:
            t.status, t.stage = status, stage
            assert task_chat.can_chat(t) is ok
        with pytest.raises(actions.ActionError, match="规格确认"):
            await task_chat.revise_spec(svc, s, t, req, None, "x")
