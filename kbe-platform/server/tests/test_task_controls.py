"""The task window as a control panel (operations asked for in the discussion), revising the spec from any stop,
and the queue for a designer's CATIA."""

from __future__ import annotations

import asyncio

import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.llm.tools import AgentResult
from kbe_platform.models import Requirement, Task, User
from kbe_platform.nodes.hub import NodeConnection
from kbe_platform.services import Services
from kbe_platform.workflow import actions, task_chat


@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def _task(s, stage: str, status: str, context: dict | None = None) -> tuple[Task, Requirement, User]:
    u = User(username="alice")
    s.add(u)
    await s.flush()
    r = Requirement(title="t", description="d", language="csharp", created_by=u.id)
    s.add(r)
    await s.flush()
    t = Task(requirement_id=r.id, owner_id=u.id, stage=stage, status=status, context=context or {})
    s.add(t)
    await s.flush()
    return t, r, u


def test_operations_follow_the_task_state():
    t = Task(stage="repair", status="needs_human")
    assert task_chat.allowed_actions(t) == ["retry", "restart", "respec", "test_mode", "skip", "cancel"]
    t.stage, t.status = "approach", "waiting_human"  # task 28: "继续执行选型" in the discussion had no operation
    assert {"choose", "approach_mode", "respec"} <= set(task_chat.allowed_actions(t))
    t.stage = "review"
    assert "approve" not in task_chat.allowed_actions(t) and "approve" in task_chat.allowed_actions(t, admin=True)
    t.stage = "repair"
    t.status = "needs_human"
    t.status = "running"
    assert task_chat.allowed_actions(t) == ["cancel"]
    text, action = task_chat.take_action("好的，重新开始。\n【操作】restart", t)
    assert action is None and "不能执行" in text and "【操作】" not in text
    t.status = "failed"
    text, action = task_chat.take_action("可以重试。\n【操作】retry：断言改用 value_mm 比较", t)
    assert text == "可以重试。" and action == {
        "name": "retry",
        "label": task_chat.ACTIONS["retry"],
        "note": "断言改用 value_mm 比较",
    }
    assert task_chat.take_action("没有操作", t) == ("没有操作", None)


async def test_an_operation_asked_in_the_discussion_runs_once(svc, monkeypatch):
    async def agent(llm, messages, tools, **kw):
        assert "【操作】名称" in messages[0]["content"]  # the model is told what it may ask for
        return AgentResult("好的，这就按你的说明重试测试设计。\n【操作】retry：断言改用 value_mm 比较", [])

    monkeypatch.setattr(task_chat, "run_agent", agent)
    async with svc.sm() as s:
        t, r, _ = await _task(s, "testspec", "needs_human")
        await s.commit()  # the trace is written in a session of its own
        out = await task_chat.chat(svc, s, t, r, "帮我重试测试设计")
        reply = out["history"][-1]
        assert reply["action"]["name"] == "retry" and "【操作】" not in reply["content"]
        assert out["history"][-2]["at"] <= reply["at"]  # the question is stamped when it was asked
        action = task_chat.mark_action_done(t, len(out["history"]) - 1)
        assert action["note"] == "断言改用 value_mm 比较"
        with pytest.raises(actions.ActionError, match="已经执行过"):
            task_chat.mark_action_done(t, len(out["history"]) - 1)


async def test_the_spec_can_be_revised_from_any_stop(svc):
    async with svc.sm() as s:
        t, _, u = await _task(s, "repair", "needs_human", {"spec": {"summary": "s"}, "test_spec": {"x": 1}, "plan": {}})
        t.repair_round = 4
        await actions.revise_spec(s, t, u, "第一条验收标准改为与 value_mm 一致")
        assert (t.stage, t.status, t.repair_round) == ("spec", "queued", 0)
        ctx = t.context
        assert ctx["spec_feedback"].startswith("第一条") and "test_spec" not in ctx and "plan" not in ctx
        assert "修改规格" in ctx["user_guidance"][-1]["text"] and ctx["journal"][-1]["kind"] == "designer"
        t.status = "running"
        with pytest.raises(actions.ActionError):
            await actions.revise_spec(s, t, u, "x")


async def test_catia_is_used_in_arrival_order_and_the_queue_is_visible():
    conn = NodeConnection(None, 1, 1, "alice", "pc", {})
    order: list[str] = []
    release = asyncio.Event()

    async def use(label, task_id=None, hold=False):
        async with conn.use(label, "task" if task_id else "assistant", task_id):
            order.append(label)
            if hold:
                await release.wait()

    first = asyncio.create_task(use("运行任务 #1 的测试", 1, hold=True))
    await asyncio.sleep(0)
    second = asyncio.create_task(use("设计助手调用 catia_measure"))
    third = asyncio.create_task(use("运行任务 #2 的测试", 2))
    await asyncio.sleep(0.01)
    assert conn.task_queue(1)["state"] == "running"
    assert conn.task_queue(2) == conn.task_queue(2) | {"state": "waiting", "ahead": 2}
    assert [w["label"] for w in conn.queue()["waiting"]] == ["设计助手调用 catia_measure", "运行任务 #2 的测试"]
    assert conn.busy_text() == "正在运行任务 #1 的测试"
    with pytest.raises(TimeoutError):
        async with conn.use("设计助手调用 catia_status", "assistant", wait_s=0.01):
            pass
    assert len(conn.queue()["waiting"]) == 2  # the one that gave up left the queue
    release.set()
    await asyncio.gather(first, second, third)
    assert order == ["运行任务 #1 的测试", "设计助手调用 catia_measure", "运行任务 #2 的测试"]
    assert conn.queue() == {"holder": None, "waiting": []}


def test_confirming_an_operation_in_the_window_runs_it(tmp_path):
    from fastapi.testclient import TestClient

    from kbe_platform.main import create_app

    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "d", llm_provider="fake"),
        start_engine=False,
    )
    with TestClient(app) as c:
        tid = c.post("/api/requirements", json={"title": "t", "description": "d", "language": "csharp"}).json()["task"]["id"]
        svc = app.state.svc

        async def stop_it():
            async with svc.sm() as s:
                t = await s.get(Task, tid)
                t.status, t.stage = "needs_human", "testspec"
                action = {"name": "retry", "label": "重试", "note": "改用 value_mm"}
                t.context = {
                    "task_chat": [{"role": "user", "content": "重试"}, {"role": "assistant", "content": "好", "action": action}]
                }
                await s.commit()

        c.portal.call(stop_it)
        assert c.post(f"/api/tasks/{tid}/chat-action", json={"index": 0}).status_code == 409  # not an operation
        r = c.post(f"/api/tasks/{tid}/chat-action", json={"index": 1})
        assert r.status_code == 200, r.text
        t = c.get(f"/api/tasks/{tid}").json()
        assert t["status"] == "queued" and t["context"]["task_chat"][1]["action"]["done"]
        assert t["context"]["user_guidance"][-1]["text"] == "改用 value_mm" and t["catia_queue"] is None
        assert c.post(f"/api/tasks/{tid}/chat-action", json={"index": 1}).status_code == 409  # only once
        assert c.post(f"/api/tasks/{tid}/respec", json={"comment": "x"}).status_code == 409  # queued: not now


def test_approach_questions_belong_to_the_options():
    import pytest
    from pydantic import ValidationError

    from kbe_platform.workflow.schemas import Approach, question_text

    opts = [{"key": "A", "title": "a", "how": "x"}, {"key": "B", "title": "b", "how": "y"}]
    a = Approach(options=opts, recommended="A", need_choice=True, questions=["老格式的问题", {"text": "q", "options": ["B"]}])
    assert a.questions[0].options == ["A", "B"] and a.questions[1].options == ["B"]
    assert question_text(a.questions[1].model_dump()) == "（关于方案 B）q" and question_text("旧") == "旧"
    with pytest.raises(ValidationError, match="要先列为选项"):  # a question about a route that is not offered
        Approach(options=opts, recommended="A", need_choice=True, questions=[{"text": "用 C 吗", "options": ["C"]}])


def test_chosen_route_carries_the_selection_answers_and_its_own_test():
    from kbe_platform.workflow.stages import approach_prompt

    a = {
        "options": [{"key": "A", "title": "a", "how": "x"}, {"key": "B", "title": "b", "how": "y"}],
        "recommended": "A",
        "questions": [{"text": "间距怎么给？", "options": ["B"]}, {"text": "只关于 A", "options": ["A"]}],
        "test_how": "建零件读点坐标",
    }
    text = approach_prompt(
        {"approach": a, "approach_choice": {"key": "B"}, "approach_chat": [{"role": "designer", "text": "间距由用户输入"}]}
    )
    assert "间距由用户输入" in text and "间距怎么给？" in text and "只关于 A" not in text
    assert "按推荐方案 A 写的" in text  # B chosen: the overall test method must be adapted


def test_the_discussion_drives_the_pipeline(tmp_path):
    """Confirming the spec and choosing a route with the answers, from the discussion (task 28)."""
    from fastapi.testclient import TestClient

    from kbe_platform.main import create_app

    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "d", llm_provider="fake"),
        start_engine=False,
    )
    with TestClient(app) as c:
        tid = c.post("/api/requirements", json={"title": "t", "description": "d", "language": "csharp"}).json()["task"]["id"]
        svc = app.state.svc

        async def waiting(stage: str, action: dict, extra: dict | None = None):
            async with svc.sm() as s:
                t = await s.get(Task, tid)
                t.status, t.stage = "waiting_human", stage
                chat = [{"role": "user", "content": "继续"}, {"role": "assistant", "content": "好", "action": action}]
                t.context = {"spec": {"summary": "s"}, "task_chat": chat} | (extra or {})
                await s.commit()

        c.portal.call(waiting, "spec_review", {"name": "approve_spec", "label": "确认规格", "note": ""})
        r = c.post(f"/api/tasks/{tid}/chat-action", json={"index": 1})
        assert r.status_code == 200, r.text
        t = c.get(f"/api/tasks/{tid}").json()
        assert (t["stage"], t["status"]) == ("approach", "queued")

        options = {"options": [{"key": "A", "title": "函数库", "how": "x"}, {"key": "B", "title": "原生", "how": "y"}]}
        note = "A：隐藏状态显示为空；写入用 ValuateFromString"
        c.portal.call(waiting, "approach", {"name": "choose", "label": "选型", "note": note}, {"approach": options})
        r = c.post(f"/api/tasks/{tid}/chat-action", json={"index": 1})
        assert r.status_code == 200, r.text
        t = c.get(f"/api/tasks/{tid}").json()
        assert (t["stage"], t["status"]) == ("plan", "queued")
        assert t["context"]["approach_choice"]["key"] == "A" and "ValuateFromString" in t["context"]["approach_choice"]["note"]

        c.portal.call(waiting, "review", {"name": "approve", "label": "评审通过", "note": ""})
        r = c.post(f"/api/tasks/{tid}/chat-action", json={"index": 1}, headers={"X-KBE-User": "bob"})
        assert r.status_code == 409  # a developer cannot pass the code review through the discussion either


async def test_my_tasks_are_the_users_on_this_computer(svc):
    """Workbench "我的任务" (designer 12-23: user + this computer): the browser's address matches the user's Bridge."""
    from types import SimpleNamespace

    from kbe_platform.api.requirements import _task_nodes
    from kbe_platform.models import CodeVersion, Node, TestRun

    async with svc.sm() as s:
        t, _, u = await _task(s, "execute", "waiting_human")
        other = Task(requirement_id=t.requirement_id, owner_id=u.id, stage="spec", status="queued", context={})
        s.add(other)
        pc = Node(user_id=u.id, hostname="PC-A", ip="10.0.0.5")
        laptop = Node(user_id=u.id, hostname="PC-B", ip="10.0.0.9")
        s.add_all([pc, laptop])
        await s.flush()
        cv = CodeVersion(task_id=t.id, version=1, source="llm", code="x")
        s.add(cv)
        await s.flush()
        s.add(TestRun(task_id=t.id, code_version_id=cv.id, node_id=laptop.id))
        await s.flush()
        user = SimpleNamespace(id=u.id)
        on_a = await _task_nodes(s, [t, other], user, "10.0.0.5")
        on_b = await _task_nodes(s, [t, other], user, "10.0.0.9")
        stranger = await _task_nodes(s, [t], SimpleNamespace(id=u.id + 100), "10.0.0.9")
    assert on_a[t.id] == {"node_host": "PC-B", "here": False}  # tested on the other computer
    assert on_b[t.id] == {"node_host": "PC-B", "here": True}
    assert on_a[other.id]["here"] and on_b[other.id]["here"]  # not tested yet: any computer with the user's Bridge
    assert not stranger[t.id]["here"]  # someone else's task
