"""Human actions on tasks (called by the REST API)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Approval, CodeVersion, Requirement, Task, User, utcnow
from .schemas import RequirementSpec, TestSpec


class ActionError(ValueError):
    pass


def _requeue(task: Task, stage: str, message: str = "") -> None:
    task.stage = stage
    task.status = "queued"
    task.message = message
    task.updated_at = utcnow()


async def create_requirement(
    s: AsyncSession, user: User, title: str, description: str, language: str, capability_request_id: int | None = None
) -> tuple[Requirement, Task]:
    req = Requirement(
        title=title,
        description=description,
        language=language,
        created_by=user.id,
        capability_request_id=capability_request_id,
    )
    s.add(req)
    await s.flush()
    task = Task(requirement_id=req.id, owner_id=user.id, stage="spec", status="queued", context={})
    s.add(task)
    await s.flush()
    return req, task


async def approve(
    s: AsyncSession,
    task: Task,
    user: User,
    comment: str = "",
    spec: dict[str, Any] | None = None,
    test_spec: dict[str, Any] | None = None,
) -> None:
    if task.status != "waiting_human":
        raise ActionError(f"任务当前状态为 {task.status}，不需要审批")
    s.add(Approval(task_id=task.id, stage=task.stage, decision="approve", comment=comment, user_id=user.id))
    if task.stage == "spec_review":
        ctx = dict(task.context or {})
        if spec is not None:
            ctx["spec"] = RequirementSpec.model_validate(spec).model_dump()
        if test_spec is not None:
            ctx["test_spec"] = TestSpec.model_validate(test_spec).model_dump()
        task.context = ctx
        _requeue(task, "plan", "规格已确认")
    elif task.stage == "review":
        _requeue(task, "publish", "评审通过")
    else:
        raise ActionError(f"阶段 {task.stage} 不支持审批")


async def reject(s: AsyncSession, task: Task, user: User, comment: str) -> None:
    if task.status != "waiting_human":
        raise ActionError(f"任务当前状态为 {task.status}，不能驳回")
    if not comment.strip():
        raise ActionError("驳回时请填写意见")
    s.add(Approval(task_id=task.id, stage=task.stage, decision="reject", comment=comment, user_id=user.id))
    ctx = dict(task.context or {})
    if task.stage == "spec_review":
        ctx["spec_feedback"] = comment
        task.context = ctx
        _requeue(task, "spec", "按意见重新整理规格")
    elif task.stage == "review":
        ctx["last_failure"] = {"kind": "review", "summary": comment, "detail": f"评审意见：{comment}"}
        task.context = ctx
        _requeue(task, "repair", "按评审意见修改")
    else:
        raise ActionError(f"阶段 {task.stage} 不支持驳回")


async def retry(s: AsyncSession, task: Task, guidance: str = "") -> None:
    if task.status not in ("failed", "needs_human", "cancelled", "waiting_node"):
        raise ActionError(f"任务当前状态为 {task.status}，不能重试")
    if guidance.strip():  # conclusion of the discussion, confirmed by the designer: seen by every later stage
        from .task_chat import add_guidance

        add_guidance(task, guidance)
    if task.status == "needs_human" and task.stage == "repair":
        task.repair_round = 0
    # a retry starts a fresh attempt: forget why it stopped and the interruption counters
    stale = (
        "blocker",
        "interrupted",
        "execute_interruptions",
        "testspec_attempts",
        "capability_rechecked",
        "coverage_retried",
    )
    task.context = {k: v for k, v in (task.context or {}).items() if k not in stale}
    _requeue(task, task.stage, "重试")


async def cancel(s: AsyncSession, task: Task) -> None:
    if task.status in ("done", "cancelled"):
        raise ActionError("任务已结束")
    if task.status == "running":
        raise ActionError("任务正在运行，但不在本服务进程中，无法停止；请稍后再试")
    task.status = "cancelled"
    task.message = "已取消"


async def edit_code(s: AsyncSession, task: Task, user: User, code: str, note: str = "") -> CodeVersion:
    if task.status == "running":
        raise ActionError("任务正在运行，请稍后再提交代码")
    from sqlalchemy import func, select

    n = (await s.execute(select(func.max(CodeVersion.version)).where(CodeVersion.task_id == task.id))).scalar()
    cv = CodeVersion(task_id=task.id, version=(n or 0) + 1, source="human", code=code, notes=note or f"由 {user.username} 修改")
    s.add(cv)
    task.repair_round = 0
    _requeue(task, "check", "人工修改代码，重新检查")
    return cv
