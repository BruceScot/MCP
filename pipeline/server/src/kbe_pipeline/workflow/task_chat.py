"""Discussing a stopped task with the model.

When a task stops (a blocker, failed repairs, a missing capability, an interruption) or waits for code review, the
designer can ask the model why, what to do and what the options are. The model sees the requirement, the spec, the
stage, the reason it stopped, the last failure, the test design and results and the latest code, and can search the
knowledge base. While the spec waits for confirmation the same discussion is about the spec (the model sees the spec
as it is in the editor), and its conclusion becomes a revised spec shown as a diff in the editor.

The discussion ends in a short instruction that the designer edits and confirms: on retry it is stored in the task
(``user_guidance``) and every later stage sees it in its system prompt, so the designer's intent reaches plan, code,
test design and repair. For a code review the instruction becomes the review comment instead.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from kbe_platform.interface import Services
from kbe_shared import progress
from kbe_shared.llm.tools import run_agent
from kbe_shared.models import Approval, CodeVersion, Requirement, Task, TestRun
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..codecheck.languages import get_language
from . import harness, spec_versions
from .actions import SKIPPABLE_STATUS, STAGE_NAMES, ActionError
from .context import doc_context, dumps, kb_tools, spec_query
from .schemas import RequirementSpec

HISTORY_SENT = 20
CHAT_STATUSES = ("needs_human", "failed", "cancelled", "waiting_node")


# What the designer can ask for in the discussion. The model writes the request as the last line of its answer
# (no function calling); the platform checks it against the task's state and shows a button: the designer confirms.
ACTIONS = {
    "retry": "重试当前阶段（说明交给之后的每个阶段）",
    "restart": "从需求规格开始重新运行整条流水线",
    "respec": "按说明修改规格，之后重新生成方案、代码和测试",
    "spec_revise": "按讨论修订规格（生成新的规格版本，仍停在规格确认）",
    "approve_spec": "确认规格，进入选型（讨论中还有没写进规格的回复时，先按讨论修订再确认）",
    "choose": "选定技术方案并回答选型问题（说明写“方案字母：对问题的回答”，如 `A：隐藏状态显示为空`）",
    "approach_mode": "设置选型方式（说明写 auto 或 manual）",
    "test_mode": "设置测试方式（说明写 auto、semi 或 manual）",
    "verdict": "给出半自动 / 手动测试的结论（说明以“通过”开头，或以“不通过：”开头并写明哪里不符合需求）",
    "run": "在设计师的 CATIA 中手动运行最新一版程序（对话框弹出，阶段不变）",
    "skip": "跳过当前阶段",
    "approve": "评审通过并发布（仅管理员）",
    "reject": "评审驳回（说明写原因；以“规格：”或“测试：”开头时改规格或重新设计测试，否则修改代码；仅管理员）",
    "cancel": "取消任务（正在运行时先停止）",
}
_ACTION_LINE = re.compile(r"^[ \t]*【操作】[ \t]*([a-z_]+)[ \t]*[:：]?[ \t]*(.*)$", re.M)
_WAITING = ("waiting_human", "needs_human", "failed", "cancelled", "waiting_node")


def allowed_actions(task: Task, reviewer: bool = False) -> list[str]:
    """Every control of the pipeline the task's state allows; the designer confirms each one with a button."""
    st, stage = task.status, task.stage
    waiting = st == "waiting_human"
    out = []
    if st in ("failed", "needs_human", "cancelled", "waiting_node"):
        out.append("retry")
    if st not in ("running", "queued"):
        out.append("restart")
    if waiting and stage == "spec_review":
        out += ["spec_revise", "approve_spec"]
    elif st not in ("running", "queued", "done"):
        out.append("respec")
    if waiting and stage == "approach":
        out.append("choose")
    if st not in ("running", "queued") and stage in ("spec", "spec_review", "approach"):
        out.append("approach_mode")
    if st not in ("running", "queued", "done"):
        out.append("test_mode")
    if waiting and stage == "execute":
        out.append("verdict")
    if st not in ("running", "queued") and stage in ("check", "testspec", "execute", "review", "done"):
        out.append("run")  # compiled programs only: the platform says so when the language cannot be run by hand
    if st in SKIPPABLE_STATUS and (stage != "review" or reviewer):
        out.append("skip")
    if reviewer and waiting and stage == "review":
        out += ["approve", "reject"]
    if st not in ("done", "cancelled"):
        out.append("cancel")
    return list(dict.fromkeys(out))


def _actions_prompt(task: Task, reviewer: bool = False) -> str:
    names = allowed_actions(task, reviewer)
    if not names:
        return "（当前状态没有可执行的操作）"
    lines = "\n".join(f"- {n}：{ACTIONS[n]}" for n in names)
    return (
        f"{lines}\n设计师要求平台执行操作（例如“继续”“确认规格”“选 A”“重试”“按讨论改规格”）时，在回答最后单独写一行："
        "`【操作】名称：给平台的说明`（例如 `【操作】retry：断言改用 value_mm 比较`、`【操作】choose：A：…`）。"
        "一次只写一个操作；设计师已经在讨论中回答过的问题，写进说明里交给平台，不要再问一遍。"
        "平台会请设计师点按钮确认后执行。设计师只是提问时不要写这一行。"
    )


def take_action(answer: str, task: Task, reviewer: bool = False) -> tuple[str, dict[str, Any] | None]:
    """The operation the answer asks for (removed from the text), if the task's state allows it."""
    found = list(_ACTION_LINE.finditer(answer))
    if not found:
        return answer, None
    m = found[-1]
    text = _ACTION_LINE.sub("", answer).strip()
    name, note = m.group(1), m.group(2).strip().strip("`").strip()
    if name not in ACTIONS:
        return text, None
    if name not in allowed_actions(task, reviewer):
        return text + f"\n\n（任务当前在 {task.stage} 阶段、状态 {task.status}，不能执行：{ACTIONS[name]}）", None
    return text, {"name": name, "label": ACTIONS[name], "note": note}


def mark_action_done(task: Task, index: int) -> dict[str, Any]:
    ctx = dict(task.context or {})
    history = list(ctx.get("task_chat") or [])
    if not 0 <= index < len(history) or not (history[index].get("action") or {}).get("name"):
        raise ActionError("这条消息没有可执行的操作")
    action = dict(history[index]["action"])
    if action.get("done"):
        raise ActionError("这个操作已经执行过了")
    history[index] = history[index] | {"action": action | {"done": _now()}}
    task.context = ctx | {"task_chat": history}
    return action


def can_chat(task: Task) -> bool:
    return task.status in CHAT_STATUSES or task.status == "waiting_human"


def _spec_review(task: Task) -> bool:
    return task.stage == "spec_review" and task.status == "waiting_human"


def _history(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """The discussion; spec discussions of older tasks were kept apart (spec_chat)."""
    return [m | {"stage": "spec_review"} for m in ctx.get("spec_chat") or []] + list(ctx.get("task_chat") or [])


def _editor_spec(task: Task, spec: dict[str, Any] | None) -> dict[str, Any]:
    """The spec as it is in the editor (possibly edited), else the stored one."""
    return RequirementSpec.model_validate(spec).model_dump() if spec else dict((task.context or {}).get("spec") or {})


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
    if ctx.get("journal"):
        parts.append("任务过程记录（最近的在后）：\n" + harness.journal_text(ctx))
    return "\n\n".join(parts)


async def chat(
    svc: Services,
    s: AsyncSession,
    task: Task,
    req: Requirement,
    message: str,
    spec: dict[str, Any] | None = None,
    reviewer: bool = False,
) -> dict[str, Any]:
    ctx = task.context or {}
    asked = _now()
    history = _history(ctx)
    on_spec = _spec_review(task)
    tracer = svc.tracer(task.id, "spec_review" if on_spec else "discussion")
    spec = _editor_spec(task, spec) if on_spec else ctx.get("spec") or {}
    knowledge = await doc_context(
        svc.kb,
        s,
        svc.llm.profile,
        f"{spec_query(spec) if spec else req.title}\n{message}",
        ["rule", "case", "doc"] if on_spec else ["rule", "case", "errorfix", "doc"],
        tracer,
        language=get_language(req.language).key,
        stack=get_language(req.language).stack,
    )
    if on_spec:
        system = prompts.render(
            "spec_chat",
            title=req.title,
            description=req.description,
            spec=dumps(spec),
            knowledge=knowledge,
            actions="（无：设计师点“提交”生成新版本规格，点“确认规格”确认）",  # for prompts edited before 12-17
        )
    else:
        system = prompts.render(
            "task_chat",
            title=req.title,
            description=req.description,
            spec=dumps(spec) if spec else "（尚未生成）",
            situation=await _situation(s, task),
            knowledge=knowledge,
            actions=_actions_prompt(task, reviewer),
        )
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-HISTORY_SENT:]]
    messages.append({"role": "user", "content": message})
    tools = kb_tools(svc.kb, s, svc.llm.profile.rag_doc_k)
    result = await run_agent(svc.llm, messages, tools, purpose="spec_chat" if on_spec else "task_chat", tracer=tracer)
    steps = [{"tool": st["tool"], "args": st.get("args"), "ok": st.get("ok")} for st in result.steps]
    # in spec review the designer submits the discussion (a new spec version) or confirms the spec with the page's
    # buttons: the answers carry no operations
    answer, action = (result.answer, None) if on_spec else take_action(result.answer, task, reviewer)
    reply = {"role": "assistant", "content": answer, "at": _now(), "stage": task.stage, "steps": steps}
    if thought := progress.thinking():
        reply["thinking"] = thought[-8000:]
    history += [
        {"role": "user", "content": message, "at": asked, "stage": task.stage},
        reply | ({"action": action} if action else {}),
    ]
    task.context = {k: v for k, v in ctx.items() if k != "spec_chat"} | {"task_chat": history}
    return {"answer": answer, "steps": result.steps, "history": history, "thinking": thought}


async def conclude(svc: Services, s: AsyncSession, task: Task, req: Requirement) -> str:
    """A short instruction from the discussion, for the designer to edit before it is used."""
    if not can_chat(task):
        raise ActionError("任务当前状态不能使用讨论结论")
    conversation = _conversation(task)
    if not conversation:
        raise ActionError("还没有讨论这一步")
    kind = {
        "review": "评审意见（驳回时交给所选的阶段：修改代码、重新设计测试或修改规格）",
        "spec_review": "规格修改意见（平台据此修订规格）",
    }
    user = prompts.render(
        "task_conclude",
        stage=STAGE_NAMES.get(task.stage, task.stage),
        review="重新设计测试时给平台的说明"
        if ((task.context or {}).get("blocker") or {}).get("category") == "verification"
        else kind.get(task.stage, "重试时给平台的补充说明"),
        title=req.title,
        conversation=conversation,
    )
    msg = await svc.llm.chat([{"role": "user", "content": user}], purpose="task_chat", tracer=svc.tracer(task.id, "discussion"))
    text = (msg.get("content") or "").strip()
    if not text:
        raise ActionError("模型没有给出结论，请再试一次或直接手写")
    return text


def _conversation(task: Task) -> str:
    history = [m for m in _history(task.context or {}) if m.get("stage") == task.stage]
    return "\n\n".join(f"【{'设计师' if m['role'] == 'user' else '助手'}】{m['content']}" for m in history)


async def revise_spec(
    svc: Services,
    s: AsyncSession,
    task: Task,
    req: Requirement,
    spec: dict[str, Any] | None,
    instruction: str = "",
    by: str = "",
    user_id: int | None = None,
) -> dict[str, Any]:
    """A revised spec from the discussion and its confirmed conclusion. It becomes the current spec at once, as a
    new spec version (source revise); the task page shows it as a diff against the version before, and the
    designer still confirms the spec to move on."""
    if not _spec_review(task):
        raise ActionError("只有在“规格确认”阶段等待确认时才能修订规格")
    conversation, instruction = _conversation(task), instruction.strip()
    if not conversation and not instruction:
        raise ActionError("还没有讨论内容")
    user = prompts.render(
        "spec_revise",
        title=req.title,
        description=req.description,
        spec=dumps(_editor_spec(task, spec)),
        conversation=conversation or "（无）",
        instruction=instruction or "（没有单独整理，按讨论记录）",
    )
    new = await svc.llm.structured(
        [{"role": "system", "content": prompts.load("system")}, {"role": "user", "content": user}],
        RequirementSpec,
        purpose="spec_revise",
        tracer=svc.tracer(task.id, "spec_review"),
    )
    revised = new.model_dump()
    ctx = dict(task.context or {})
    if instruction:  # what the designer typed before submitting: part of the discussion, shown in 过程与讨论
        chat = list(ctx.get("task_chat") or [])
        chat.append({"role": "user", "content": instruction, "at": _now(), "stage": "spec_review", "applied": True})
        ctx["task_chat"] = chat
    task.context = spec_versions.with_version(ctx, revised, "revise", by=by, note=instruction)
    version = (task.context.get("spec_versions") or [{}])[-1].get("version")
    title = f"提交讨论，生成规格 v{version}"
    note = title + (f"：{instruction}" if instruction else "")
    s.add(
        Approval(
            task_id=task.id, stage="spec_review", decision="spec_revise", comment=note[:4000], user_id=user_id or task.owner_id
        )
    )
    harness.record(task, "spec_review", "designer", f"{by}：{title}" if by else title, instruction)
    return revised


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
