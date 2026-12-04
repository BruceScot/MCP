"""Spec review discussion: while a spec waits for the designer, they can discuss it with the model, which sees the
requirement, the current spec and retrieved rules / cases / documents, and can search the knowledge base itself.
On request the discussion is turned into a revised spec. The revision is only a proposal: it is shown to the
designer as a diff in the spec editor and takes effect when they confirm the spec (actions.approve)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..codecheck.languages import get_language
from ..llm.tools import run_agent
from ..models import Requirement, Task
from ..services import Services
from .actions import ActionError
from .context import doc_context, dumps, kb_tools, spec_query
from .schemas import RequirementSpec

HISTORY_SENT = 20  # earlier messages sent back to the model; the full history stays in the task


def _current_spec(task: Task, spec: dict[str, Any] | None) -> dict[str, Any]:
    """The spec under discussion: what the designer has in the editor (possibly edited), else the stored one."""
    if task.stage != "spec_review" or task.status != "waiting_human":
        raise ActionError("只有在“规格确认”阶段等待确认时才能讨论规格")
    return RequirementSpec.model_validate(spec).model_dump() if spec else dict((task.context or {}).get("spec") or {})


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def chat(
    svc: Services, s: AsyncSession, task: Task, req: Requirement, message: str, spec: dict[str, Any] | None
) -> dict[str, Any]:
    current = _current_spec(task, spec)
    history = list((task.context or {}).get("spec_chat") or [])
    tracer = svc.tracer(task.id, "spec_review")
    profile = svc.llm.profile
    knowledge = await doc_context(
        svc.kb,
        s,
        profile,
        f"{spec_query(current)}\n{message}",
        ["rule", "case", "doc"],
        tracer,
        language=get_language(req.language).key,
        stack=get_language(req.language).stack,
    )
    system = prompts.render("spec_chat", title=req.title, description=req.description, spec=dumps(current), knowledge=knowledge)
    messages = [{"role": "system", "content": system}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-HISTORY_SENT:]]
    messages.append({"role": "user", "content": message})
    result = await run_agent(svc.llm, messages, kb_tools(svc.kb, s, profile.rag_doc_k), purpose="spec_chat", tracer=tracer)
    steps = [{"tool": st["tool"], "args": st.get("args"), "ok": st.get("ok")} for st in result.steps]
    history += [
        {"role": "user", "content": message, "at": _now()},
        {"role": "assistant", "content": result.answer, "at": _now(), "steps": steps},
    ]
    task.context = {**(task.context or {}), "spec_chat": history}
    return {"answer": result.answer, "steps": result.steps, "history": history}


async def revise(svc: Services, s: AsyncSession, task: Task, req: Requirement, spec: dict[str, Any] | None) -> dict:
    """A revised spec from the discussion (not stored: the designer reviews it and confirms)."""
    current = _current_spec(task, spec)
    history = (task.context or {}).get("spec_chat") or []
    if not history:
        raise ActionError("还没有讨论内容")
    conversation = "\n\n".join(f"【{'设计师' if m['role'] == 'user' else '助手'}】{m['content']}" for m in history)
    user = prompts.render(
        "spec_revise", title=req.title, description=req.description, spec=dumps(current), conversation=conversation
    )
    new = await svc.llm.structured(
        [{"role": "system", "content": prompts.load("system")}, {"role": "user", "content": user}],
        RequirementSpec,
        purpose="spec_revise",
        tracer=svc.tracer(task.id, "spec_review"),
    )
    return new.model_dump()
