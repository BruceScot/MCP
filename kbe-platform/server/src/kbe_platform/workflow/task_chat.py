"""Discussing a stopped task with the model.

When a task stops (a blocker, failed repairs, a missing capability, an interruption) or waits for code review, the
designer can ask the model why, what to do and what the options are. The model sees the requirement, the spec, the
stage, the reason it stopped, the last failure, the test design and results and the latest code, and can search the
knowledge base. (The spec review has its own discussion: spec_chat.py.)

The discussion ends in a short instruction that the designer edits and confirms: on retry it is stored in the task
(``user_guidance``) and every later stage sees it in its system prompt, so the designer's intent reaches plan, code,
test design and repair. For a code review the instruction becomes the review comment instead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..codecheck.languages import get_language
from ..llm.tools import run_agent
from ..models import CodeVersion, Requirement, Task, TestRun
from ..services import Services
from .actions import ActionError
from .context import doc_context, dumps, kb_tools, spec_query

HISTORY_SENT = 20
CHAT_STATUSES = ("needs_human", "failed", "cancelled", "waiting_node")
STAGE_NAMES = {
    "spec": "整理规格",
    "spec_review": "规格确认",
    "plan": "实现方案",
    "generate": "生成代码",
    "check": "代码检查",
    "testspec": "测试设计",
    "execute": "CATIA 测试",
    "repair": "自动修复",
    "review": "代码评审",
    "publish": "发布",
}


def can_chat(task: Task) -> bool:
    return task.status in CHAT_STATUSES or (task.status == "waiting_human" and task.stage == "review")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def _situation(s: AsyncSession, task: Task) -> str:
    """Everything about where the task stopped, for the model (bounded in size)."""
    ctx = task.context or {}
    stage = STAGE_NAMES.get(task.stage, task.stage)
    parts = [f"阶段：{stage}（{task.stage}），状态：{task.status}，自动修复轮数：{task.repair_round}"]
    if task.message:
        parts.append(f"平台给出的说明：{task.message}")
    if ctx.get("blocker"):
        parts.append("停止原因（结构化）：\n" + dumps(ctx["blocker"])[:2000])
    if ctx.get("last_failure"):
        f = ctx["last_failure"]
        parts.append(f"最近一次失败（{f.get('kind', '')}）：{f.get('summary', '')}\n{str(f.get('detail', ''))[:2500]}")
    if ctx.get("test_spec"):
        parts.append("测试设计：\n" + dumps(ctx["test_spec"])[:2000])
    run = (await s.execute(select(TestRun).where(TestRun.task_id == task.id).order_by(TestRun.id.desc()))).scalars().first()
    if run is not None:
        lines = [
            f"- {'通过' if a.get('ok') else '失败'}：{dumps(a.get('assertion'))[:200]} {a.get('detail', '')}"
            for a in run.assertions or []
        ]
        parts.append(f"最近一次 CATIA 测试（{'通过' if run.ok else '未通过'}）：\n" + "\n".join(lines)[:2000])
    cv = (
        (await s.execute(select(CodeVersion).where(CodeVersion.task_id == task.id).order_by(CodeVersion.version.desc())))
        .scalars()
        .first()
    )
    if cv is not None:
        parts.append(f"最新代码 v{cv.version}（{cv.source}）：\n{cv.code[:6000]}")
    if ctx.get("user_guidance"):
        parts.append("设计师之前给出的说明：\n" + "\n".join(f"- {g['text']}" for g in ctx["user_guidance"]))
    return "\n\n".join(parts)


async def chat(svc: Services, s: AsyncSession, task: Task, req: Requirement, message: str) -> dict[str, Any]:
    if not can_chat(task):
        raise ActionError("任务停下（失败、需要人工处理、已取消、等待节点）或等待代码评审时才能在这里讨论")
    ctx = task.context or {}
    history = list(ctx.get("task_chat") or [])
    tracer = svc.tracer(task.id, "discussion")
    spec = ctx.get("spec") or {}
    knowledge = await doc_context(
        svc.kb,
        s,
        svc.llm.profile,
        f"{spec_query(spec) if spec else req.title}\n{message}",
        ["rule", "case", "errorfix", "doc"],
        tracer,
        language=get_language(req.language).key,
        stack=get_language(req.language).stack,
    )
    system = prompts.render(
        "task_chat",
        title=req.title,
        description=req.description,
        spec=dumps(spec) if spec else "（尚未生成）",
        situation=await _situation(s, task),
        knowledge=knowledge,
    )
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-HISTORY_SENT:]]
    messages.append({"role": "user", "content": message})
    tools = kb_tools(svc.kb, s, svc.llm.profile.rag_doc_k)
    result = await run_agent(svc.llm, messages, tools, purpose="task_chat", tracer=tracer)
    steps = [{"tool": st["tool"], "args": st.get("args"), "ok": st.get("ok")} for st in result.steps]
    history += [
        {"role": "user", "content": message, "at": _now(), "stage": task.stage},
        {"role": "assistant", "content": result.answer, "at": _now(), "stage": task.stage, "steps": steps},
    ]
    task.context = {**ctx, "task_chat": history}
    return {"answer": result.answer, "history": history}


async def conclude(svc: Services, s: AsyncSession, task: Task, req: Requirement) -> str:
    """A short instruction from the discussion, for the designer to edit before it is used."""
    if not can_chat(task):
        raise ActionError("任务当前状态不能使用讨论结论")
    history = [m for m in (task.context or {}).get("task_chat") or [] if m.get("stage") == task.stage]
    if not history:
        raise ActionError("还没有讨论这一步")
    conversation = "\n\n".join(f"【{'设计师' if m['role'] == 'user' else '助手'}】{m['content']}" for m in history)
    user = prompts.render(
        "task_conclude",
        stage=STAGE_NAMES.get(task.stage, task.stage),
        review="代码评审意见（发给修复阶段）" if task.stage == "review" else "重试时给平台的补充说明",
        title=req.title,
        conversation=conversation,
    )
    msg = await svc.llm.chat([{"role": "user", "content": user}], purpose="task_chat", tracer=svc.tracer(task.id, "discussion"))
    text = (msg.get("content") or "").strip()
    if not text:
        raise ActionError("模型没有给出结论，请再试一次或直接手写")
    return text


def add_guidance(task: Task, text: str) -> None:
    """Keep the designer's confirmed instruction; every later stage gets it in its system prompt."""
    ctx = dict(task.context or {})
    notes = list(ctx.get("user_guidance") or [])
    notes.append({"stage": task.stage, "text": text.strip()[:3000], "at": _now()})
    ctx["user_guidance"] = notes[-8:]
    task.context = ctx


def guidance_prompt(ctx: dict[str, Any]) -> str:
    notes = ctx.get("user_guidance") or []
    if not notes:
        return ""
    lines = "\n".join(f"- （{STAGE_NAMES.get(n['stage'], n['stage'])}之后）{n['text']}" for n in notes)
    return f"\n\n## 设计师在任务中途给出的说明（优先于你自己的判断，必须遵守）\n{lines}"
