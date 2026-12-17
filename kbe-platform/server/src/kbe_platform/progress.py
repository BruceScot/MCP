"""What a running pipeline stage is doing right now (model call, knowledge search, node tool), for the task page.

Kept in memory only: the engine marks the task it runs (a context variable, so every await under the stage
sees it), and the LLM gateway, the knowledge search and the MCP client report their step. Nothing is stored.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_task: ContextVar[int | None] = ContextVar("kbe_progress_task", default=None)
_now: dict[int, dict[str, Any]] = {}

# LLM call purposes as the designer reads them
PURPOSES = {
    "spec": "写需求规格",
    "spec_revise": "按讨论修订规格",
    "spec_chat": "讨论规格",
    "manual_ops": "整理手动操作参考",
    "approach": "选型",
    "plan": "制定开发计划",
    "generate": "生成代码",
    "code_review": "复查代码",
    "repair": "修复代码",
    "testspec": "设计测试",
    "investigate": "分析失败原因",
    "learn_fix": "总结修复经验",
    "expand": "扩展检索词",
    "enrich": "补充知识",
    "recipe": "整理配方",
    "task_chat": "过程讨论",
}


@contextmanager
def running(task_id: int) -> Iterator[None]:
    """The engine runs a stage of this task."""
    token = _task.set(task_id)
    _now[task_id] = _entry("处理中")
    try:
        yield
    finally:
        _task.reset(token)
        _now.pop(task_id, None)


@contextmanager
def doing(text: str) -> Iterator[None]:
    """A step of the running stage; the step around it shows again when it ends. No-op outside a stage."""
    tid = _task.get()
    if tid is None or tid not in _now:
        yield
        return
    outer = _now[tid]
    _now[tid] = _entry(text)
    try:
        yield
    finally:
        if tid in _now:
            _now[tid] = outer


def llm(purpose: str) -> str:
    what = PURPOSES.get(purpose.split("#")[0])
    retry = "（重试）" if "#" in purpose else ""
    return f"大模型思考中：{what}{retry}" if what else f"大模型思考中{retry}"


def of(task_id: int) -> dict[str, Any] | None:
    """{"text", "since"} while a stage of the task runs, else None."""
    return _now.get(task_id)


def _entry(text: str) -> dict[str, Any]:
    return {"text": text, "since": datetime.now(UTC).isoformat()}
