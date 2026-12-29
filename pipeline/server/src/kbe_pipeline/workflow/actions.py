"""Human actions on tasks (called by the REST API)."""

from __future__ import annotations

import json
from typing import Any

from kbe_shared.models import Approval, CodeVersion, Requirement, Task, User, utcnow
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck.languages import get_language
from . import spec_versions
from .schemas import Assertion, Plan, RequirementSpec, SetupStep, TestSpec


class ActionError(ValueError):
    pass


def _designer(task: Task, title: str, detail: str = "", user: User | None = None) -> None:
    """The designer's input or decision, in the task's record (shown under 过程与讨论 with what they wrote)."""
    from .harness import record

    by = (user.display_name or user.username) if user else ""
    record(task, task.stage, "designer", f"{by}：{title}" if by else title, detail.strip())


def _requeue(task: Task, stage: str, message: str = "", detail: str = "", user: User | None = None) -> None:
    if message:  # every requeue here is the designer's decision: part of the task's record
        _designer(task, message, detail, user)
    task.stage = stage
    task.status = "queued"
    task.message = message
    task.updated_at = utcnow()


def new_task_context(language: str, manual_ops: bool = False, ref_tools: list[int] | None = None) -> dict[str, Any]:
    """A new run's starting context: the test mode is known from the language (shown from the start, not only after
    the spec); the manual-operation reference before 选型 only when asked for at submission (off by default)."""
    from .designer_test import default_mode

    lang = get_language(language)
    ctx: dict[str, Any] = {"test_mode": default_mode("", lang, lang.stack)}
    if manual_ops:
        ctx["manual_ops_on"] = True
    if ref_tools:
        ctx["ref_tools"] = list(dict.fromkeys(ref_tools))  # published tools (requirement ids) to reuse
    return ctx


async def create_requirement(
    s: AsyncSession,
    user: User,
    title: str,
    description: str,
    language: str,
    capability_request_id: int | None = None,
    manual_ops: bool = False,
    ref_tools: list[int] | None = None,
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
    ctx = new_task_context(language, manual_ops, ref_tools)
    task = Task(requirement_id=req.id, owner_id=user.id, stage="spec", status="queued", context=ctx)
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
    spec_source: str = "edit",
    ignore_discussion: bool = False,
) -> None:
    if task.status != "waiting_human":
        raise ActionError(f"任务当前状态为 {task.status}，不需要审批")
    if task.stage == "spec_review" and spec is None and not ignore_discussion:
        # task 15: the designer answered the open questions in the discussion and confirmed the unchanged spec
        pending = spec_versions.unapplied_discussion(task.context or {})
        if pending:
            raise ActionError(
                f"规格讨论中有 {len(pending)} 条您的回复还没有写进规格：请在讨论区点“生成结论”→“修订规格”，"
                "核对修订版后再确认；确实不需要修改时选择“忽略讨论，直接确认”"
            )
    s.add(Approval(task_id=task.id, stage=task.stage, decision="approve", comment=comment, user_id=user.id))
    if task.stage == "spec_review":
        ctx = dict(task.context or {})
        if spec is not None:
            source = spec_source if spec_source in ("edit", "revise") else "edit"
            new = RequirementSpec.model_validate(spec).model_dump()
            ctx = spec_versions.with_version(ctx, new, source, by=user.display_name or user.username, note=comment)
        if test_spec is not None:
            ctx["test_spec"] = TestSpec.model_validate(test_spec).model_dump()
        task.context = ctx
        edited = "（修改了规格）" if spec is not None else ""
        _requeue(task, "approach", f"规格已确认{edited}", comment, user)
    elif task.stage == "review":
        _requeue(task, "publish", "评审通过", comment, user)
    else:
        raise ActionError(f"阶段 {task.stage} 不支持审批")


REJECT_TARGETS = {"code": "修改代码", "test": "重新设计测试", "spec": "修改规格"}
# the test design and the counters of its automatic corrections: a new design starts with all of them again
_TEST_STATE = (
    "test_spec",
    "testspec_hint",
    "assertions_fixed",
    "test_redesigns",
    "coverage_retried",
    "capability_rechecked",
    "names_retried",
)


async def reject(s: AsyncSession, task: Task, user: User, comment: str, target: str = "code") -> None:
    """Send the task back with the reviewer's comment. At code review ``target`` says where the problem is:
    the code (repair it, then check the test against the comment), the test (design it again, code unchanged) or
    the spec (write it again from the comment). The comment is kept for every later stage (user_guidance)."""
    if task.status != "waiting_human":
        raise ActionError(f"任务当前状态为 {task.status}，不能驳回")
    if not comment.strip():
        raise ActionError("驳回时请填写意见")
    if task.stage == "review" and target not in REJECT_TARGETS:
        raise ActionError(f"不支持的退回目标：{target}")
    s.add(Approval(task_id=task.id, stage=task.stage, decision="reject", comment=comment, user_id=user.id))
    if task.stage == "spec_review":
        task.context = dict(task.context or {}) | {"spec_feedback": comment}
        _requeue(task, "spec", "驳回规格，按意见重新整理", comment, user)
        return
    if task.stage != "review":
        raise ActionError(f"阶段 {task.stage} 不支持驳回")
    from .task_chat import add_guidance

    add_guidance(task, f"评审驳回（{REJECT_TARGETS[target]}）：{comment}")
    ctx = {k: v for k, v in (task.context or {}).items() if k not in _STALE and k not in _TEST_STATE}
    hint = f"评审人驳回了上一版，意见：{comment}\n请按意见设计测试：断言要检查评审要求的结果，不再检查被意见否定的旧要求。"
    if target == "code":  # the test is designed again after the repair, so it checks what the reviewer asked for
        ctx |= {"last_failure": {"kind": "review", "summary": comment, "detail": f"评审意见：{comment}"}, "testspec_hint": hint}
        task.context = ctx
        _requeue(task, "repair", "评审驳回：修改代码", comment, user)
    elif target == "test":
        ctx |= {"testspec_hint": hint}
        task.context = ctx
        _requeue(task, "testspec", "评审驳回：重新设计测试", comment, user)
    else:
        task.context = ctx
        _back_to_spec(task, comment, "评审驳回：修改规格", user)


def _back_to_spec(task: Task, comment: str, message: str, user: User | None = None) -> None:
    ctx = {k: v for k, v in (task.context or {}).items() if k not in (*_STALE, *_TEST_STATE, "last_failure", "plan")}
    task.context = ctx | {"spec_feedback": comment}
    task.repair_round = 0
    _requeue(task, "spec", message, comment, user)


async def revise_spec(s: AsyncSession, task: Task, user: User, comment: str) -> None:
    """The requirement was understood wrongly: write the spec again from the designer's comment, whatever stage
    the task stopped in; plan, code and test follow from the new spec (earlier versions stay as history)."""
    if task.status in ("running", "queued", "done"):
        raise ActionError("任务正在运行、排队或已完成时不能修改规格" + ("，请先点“停止”" if task.status == "running" else ""))
    if not comment.strip():
        raise ActionError("请说明规格要怎么改")
    from .task_chat import add_guidance

    s.add(Approval(task_id=task.id, stage=task.stage, decision="respec", comment=comment, user_id=user.id))
    add_guidance(task, f"修改规格：{comment}")
    _back_to_spec(task, comment, "修改规格", user)


async def retry(s: AsyncSession, task: Task, guidance: str = "") -> None:
    # at review after a verification problem, retry means "design the test again"
    redo_test = task.status == "waiting_human" and ((task.context or {}).get("blocker") or {}).get("category") == "verification"
    if task.status not in ("failed", "needs_human", "cancelled", "waiting_node") and not redo_test:
        raise ActionError(f"任务当前状态为 {task.status}，不能重试")
    if guidance.strip():  # conclusion of the discussion, confirmed by the designer: seen by every later stage
        from .task_chat import add_guidance

        add_guidance(task, guidance)
    if task.status == "needs_human" and task.stage == "repair":
        task.repair_round = 0
    # a retry starts a fresh attempt: forget why it stopped and the interruption counters
    task.context = {k: v for k, v in (task.context or {}).items() if k not in _STALE}
    _requeue(
        task, "testspec" if redo_test else task.stage, "重试", f"设计师的说明：{guidance.strip()}" if guidance.strip() else ""
    )


async def set_test_mode(s: AsyncSession, task: Task, req: Requirement, mode: str) -> None:
    """auto / semi / manual (C# / VB.NET programs on CATIA). A test designed for another mode is designed again."""
    from .designer_test import MODES, supported

    if mode not in MODES:
        raise ActionError(f"没有测试方式 {mode}")
    if mode != "auto" and not supported(get_language(req.language), get_language(req.language).stack):
        raise ActionError("半自动 / 手动测试只支持 CATIA 上的 C# / VB.NET 程序")
    if task.status in ("running", "queued"):
        raise ActionError("任务正在自动处理，请等它停下后再修改测试方式")
    ctx = dict(task.context or {})
    if ctx.get("test_mode", "auto") == mode:
        return
    ctx = {k: v for k, v in ctx.items() if k not in (*_TEST_STATE, "pending_verdict")} | {"test_mode": mode}
    task.context = ctx
    if task.stage in ("testspec", "execute") and task.status != "done":
        _requeue(task, "testspec", f"测试方式改为{MODES[mode]}，重新设计测试")
    else:
        _designer(task, f"测试方式改为{MODES[mode]}")


APPROACH_MODES = {"auto": "自动", "manual": "手动"}


async def set_approach_mode(s: AsyncSession, task: Task, mode: str) -> None:
    """auto: the model decides whether to ask the designer; manual: it lays out core modules and tools and waits."""
    if mode not in APPROACH_MODES:
        raise ActionError(f"没有选型方式 {mode}")
    if task.status in ("running", "queued"):
        raise ActionError("任务正在自动处理，请等它停下后再修改选型方式")
    if task.stage not in ("spec", "spec_review", "approach") or task.status == "done":
        raise ActionError("已过选型阶段，不能再修改选型方式")
    ctx = dict(task.context or {})
    if ctx.get("approach_mode", "auto") == mode:
        return
    task.context = ctx | {"approach_mode": mode}
    if task.stage == "approach":
        _requeue(task, "approach", f"选型方式改为{APPROACH_MODES[mode]}，重新选型")
    else:
        _designer(task, f"选型方式改为{APPROACH_MODES[mode]}")


async def set_manual_ops(s: AsyncSession, task: Task, user: User, text: str) -> None:
    """The designer corrects the manual-operation reference; at 选型 the routes are worked out again with it."""
    if task.status in ("running", "queued"):
        raise ActionError("任务正在自动处理，请等它停下后再修改")
    ctx = dict(task.context or {})
    task.context = ctx | {"manual_ops": {"text": text.strip(), "by": user.display_name or user.username}}
    s.add(Approval(task_id=task.id, stage=task.stage, decision="manual_ops", comment=text.strip()[:4000], user_id=user.id))
    if task.stage == "approach" and task.status == "waiting_human":
        _requeue(task, "approach", "修改手动操作参考，重新选型", text, user)
    else:
        _designer(task, "修改手动操作参考", text, user)


def _waiting_for_approach(task: Task) -> dict[str, Any]:
    ctx = task.context or {}
    if not (task.stage == "approach" and task.status == "waiting_human" and ctx.get("approach")):
        raise ActionError("现在不需要选型")
    return ctx


async def choose_approach(s: AsyncSession, task: Task, user: User, key: str, note: str = "", confirm: bool = False) -> None:
    """The designer picks one of the routes (with an optional note); planning follows it. A route the code review
    judged infeasible needs ``confirm`` (each attempt at it costs a generate, review, test and repair round)."""
    ctx = _waiting_for_approach(task)
    opts = {o["key"]: o for o in ctx["approach"].get("options") or []}
    if key not in opts:
        raise ActionError(f"没有选项 {key}")
    if opts[key].get("infeasible") and not confirm:
        raise ActionError(f"方案 {key} 被代码复查判定为不可行：{opts[key]['infeasible'][:300]}")
    s.add(Approval(task_id=task.id, stage="approach", decision="choose", comment=f"{key} {note}".strip(), user_id=user.id))
    task.context = ctx | {"approach_choice": {"key": key, "note": note.strip(), "by": user.display_name or user.username}}
    _requeue(task, "plan", f"选定方案 {key}. {opts[key]['title']}", note.strip(), user)


async def discuss_approach(s: AsyncSession, task: Task, user: User, message: str) -> None:
    """The designer answers the questions or asks back: the model revises the options with it."""
    ctx = _waiting_for_approach(task)
    if not message.strip():
        raise ActionError("请输入回复")
    chat = [*(ctx.get("approach_chat") or []), {"role": "model", "approach": ctx["approach"]}]
    chat.append({"role": "designer", "text": message.strip(), "by": user.display_name or user.username})
    task.context = ctx | {"approach_chat": chat}
    _requeue(task, "approach", "回复选型，请修订选项", message.strip(), user)


async def verdict(s: AsyncSession, task: Task, user: User, ok: bool, comment: str = "", retry: bool = False) -> None:
    """The designer's overall verdict on a semi-automatic / manual test run; ``retry`` runs the same version again
    (the designer set something up wrongly, or wants to look once more) without judging the code."""
    ctx = task.context or {}
    if not (task.stage == "execute" and task.status == "waiting_human" and ctx.get("pending_verdict")):
        raise ActionError("现在不需要给出测试结论")
    if not ok and not retry and not comment.strip():
        raise ActionError("请说明哪里不符合需求：修复代码时要用到")
    decision = "retest" if retry else "pass" if ok else "fail"
    s.add(Approval(task_id=task.id, stage="execute", decision=decision, comment=comment, user_id=user.id))
    by = user.display_name or user.username
    task.context = ctx | {"verdict": {"ok": ok and not retry, "retry": retry, "comment": comment.strip(), "by": by}}
    title = "重新测试" if retry else f"测试结论：{'通过' if ok else '不通过'}"
    _requeue(task, "execute", title, comment.strip(), user)


async def cancel(s: AsyncSession, task: Task) -> None:
    if task.status in ("done", "cancelled"):
        raise ActionError("任务已结束")
    if task.status == "running":
        raise ActionError("任务正在运行，但不在本服务进程中，无法停止；请稍后再试")
    _designer(task, "取消任务")
    task.status = "cancelled"
    task.message = "已取消"


# why it stopped and the interruption counters: forgotten when a stage starts afresh
_STALE = (
    "blocker",
    "interrupted",
    "execute_interruptions",
    "testspec_attempts",
    "capability_rechecked",
    "coverage_retried",
    "names_retried",
)
SKIPPABLE_STATUS = ("waiting_human", "waiting_node", "needs_human", "failed", "cancelled")
STAGE_NAMES = {  # the same titles as STAGES in web/src/api.ts
    "spec": "需求规格",
    "spec_review": "规格确认",
    "approach": "选型",
    "plan": "技术方案",
    "generate": "生成代码",
    "check": "检查/编译",
    "repair": "自动修复",
    "testspec": "测试设计",
    "execute": "运行验证",
    "review": "人工评审",
    "publish": "发布",
}


async def _latest_code(s: AsyncSession, task: Task) -> CodeVersion | None:
    from sqlalchemy import select

    q = select(CodeVersion).where(CodeVersion.task_id == task.id).order_by(CodeVersion.version.desc()).limit(1)
    return (await s.execute(q)).scalar_one_or_none()


def minimal_test_spec(req: Requirement, ctx: dict[str, Any], tools: list[str]) -> TestSpec:
    """Used when test design is skipped: run the code once on a fresh model and only check that it runs."""
    lang = get_language(req.language)
    setup: list[SetupStep] = []
    if lang.stack == "catia" and (ctx.get("spec") or {}).get("target_document", "part") in ("part", "any"):
        setup = [SetupStep(tool="catia_new_part")]
    params = (ctx.get("spec") or {}).get("inputs", [])
    defaults = {p["name"]: str(p["default"]) for p in params if p.get("default") not in (None, "")}
    tool = tools[0] if lang.is_mcp and tools else None
    return TestSpec(setup=setup, inputs=defaults, tool=tool, assertions=[Assertion(type="macro_ok")])


async def skip(
    s: AsyncSession, task: Task, user: User, *, require_spec_approval: bool = True, require_review: bool = True, reason: str = ""
) -> str:
    """Go past the current stage without its result (the designer's decision, recorded as an approval)."""
    if task.status not in SKIPPABLE_STATUS:
        hint = "，请先点“停止”" if task.status == "running" else ""
        raise ActionError(f"任务当前状态为 {task.status}，不能跳过{hint}")
    req = await s.get(Requirement, task.requirement_id)
    ctx = {k: v for k, v in (task.context or {}).items() if k not in _STALE}
    stage = task.stage
    if stage == "spec":
        spec = RequirementSpec(title=req.title, summary=req.description[:500]).model_dump()
        ctx = spec_versions.with_version(ctx, spec, "skip", by=user.display_name or user.username)
        nxt = ("spec_review", "waiting_human") if require_spec_approval else ("approach", "queued")
    elif stage == "spec_review":
        nxt = ("approach", "queued")
    elif stage == "approach":  # go on with the recommendation, if there is one
        a = ctx.get("approach") or {}
        if a.get("recommended"):
            ctx["approach_choice"] = {"key": a["recommended"], "note": "", "skipped": True}
        nxt = ("plan", "queued")
    elif stage == "plan":
        ctx["plan"] = Plan(approach="（方案阶段已跳过：按需求规格直接生成代码）", steps=[]).model_dump()
        nxt = ("generate", "queued")
    elif stage == "generate":
        if await _latest_code(s, task) is None:
            raise ActionError("还没有代码，不能跳过生成：请在“代码”页提交代码")
        nxt = ("check", "queued")
    elif stage in ("check", "repair"):
        if await _latest_code(s, task) is None:
            raise ActionError("还没有代码，不能跳过")
        nxt = ("execute", "queued") if stage == "repair" and ctx.get("test_spec") else ("testspec", "queued")
    elif stage == "testspec":
        cv = await _latest_code(s, task)
        tools = list((((cv.check if cv else None) or {}).get("stats") or {}).get("tools") or [])
        if get_language(req.language).is_mcp and not tools:
            raise ActionError("检查阶段没有找到模块中的工具，不能跳过测试设计")
        ctx["test_spec"] = minimal_test_spec(req, ctx, tools).model_dump(exclude_none=True) | {"skipped": True}
        nxt = ("execute", "queued")
    elif stage == "execute":
        nxt = ("review", "waiting_human") if require_review else ("publish", "queued")
    elif stage == "review":
        nxt = ("publish", "queued")
    elif stage == "publish":
        nxt = ("done", "done")
    else:
        raise ActionError(f"阶段 {stage} 不能跳过")
    ctx["skipped"] = [*ctx.get("skipped", []), stage]
    task.context = ctx
    note = f"已跳过{STAGE_NAMES.get(stage, stage)}" + (f"：{reason}" if reason.strip() else "")
    if stage == "testspec":
        note += "（测试只检查代码能运行）"
    if stage == "publish":
        note += "，没有发布工具"
    s.add(Approval(task_id=task.id, stage=stage, decision="skip", comment=reason or note, user_id=user.id))
    _designer(task, note, user=user)
    task.stage, task.status, task.message, task.updated_at = nxt[0], nxt[1], note, utcnow()
    return note


async def restart(s: AsyncSession, task: Task, user: User) -> None:
    """Run the whole pipeline again from the spec. Earlier code versions and test runs stay as history."""
    if task.status in ("running", "queued"):
        raise ActionError("任务正在运行或排队，请先点“停止”再重新开始")
    s.add(Approval(task_id=task.id, stage=task.stage, decision="restart", comment="从需求规格重新开始", user_id=user.id))
    old = task.context or {}  # the record of what happened stays, and so do the spec versions and the routes found infeasible
    task.context = {k: old[k] for k in ("journal", "spec_versions", "approach_reviews") if k in old}
    task.repair_round = 0
    _requeue(task, "spec", "重新开始：从需求规格开始重新运行流水线", user=user)


async def optimize(s: AsyncSession, task: Task, user: User, request: str) -> None:
    """Improve a published tool: back to repair with the designer's request; publishing it makes a new version.

    The task as it was is kept in ``optimizing`` so that cancel_optimize can put everything back."""
    from kbe_shared.models import ToolRelease
    from sqlalchemy import select

    from .task_chat import add_guidance

    if task.stage != "done" or task.status != "done":
        raise ActionError("只有已完成（已发布）的任务才能优化")
    rel = (
        await s.execute(select(ToolRelease).where(ToolRelease.task_id == task.id).order_by(ToolRelease.version.desc()).limit(1))
    ).scalar_one_or_none()
    cv = await _latest_code(s, task)
    if rel is None or cv is None:
        raise ActionError("这个任务还没有发布工具，不能优化")
    old = dict(task.context or {})
    snapshot = {k: v for k, v in old.items() if k != "journal"}
    by = user.display_name or user.username
    ctx = {k: v for k, v in old.items() if k not in _STALE and k not in _TEST_STATE}
    ctx["optimizing"] = {
        "request": request.strip(),
        "by": by,
        "at": utcnow().isoformat(),
        "from_code": cv.version,
        "release_id": rel.id,
        "release_version": rel.version,
        "message": task.message,
        "repair_round": task.repair_round,
        "context": snapshot,
    }
    want = request.strip()
    hint = f"设计师要求优化已发布的工具：{want}\n请按要求设计测试：断言要检查优化后的结果。"
    # repaired like a reviewer's comment (no score, no rollback to an earlier version), named as an optimisation
    ctx["last_failure"] = {"kind": "review", "label": "optimize", "summary": want, "detail": f"优化要求：{want}"}
    ctx["testspec_hint"] = hint
    task.context = ctx
    add_guidance(task, f"优化已发布的 v{rel.version}：{request.strip()}")
    s.add(Approval(task_id=task.id, stage="publish", decision="optimize", comment=request.strip(), user_id=user.id))
    task.repair_round = 0
    _requeue(task, "repair", f"优化工具（基于 v{rel.version}）：{request.strip()}", user=user)


async def cancel_optimize(s: AsyncSession, task: Task, user: User) -> None:
    """Drop an optimisation: delete the code versions and test runs it made, and restore the task as published."""
    from kbe_shared.models import TestRun
    from sqlalchemy import delete, select

    from .harness import record

    opt = (task.context or {}).get("optimizing")
    if not opt:
        raise ActionError("这个任务没有进行中的优化")
    if task.status == "running":
        raise ActionError("任务正在运行，请先点“停止”再取消优化")
    made = select(CodeVersion.id).where(CodeVersion.task_id == task.id, CodeVersion.version > opt["from_code"])
    await s.execute(delete(TestRun).where(TestRun.code_version_id.in_(made)))
    await s.execute(delete(CodeVersion).where(CodeVersion.task_id == task.id, CodeVersion.version > opt["from_code"]))
    journal = (task.context or {}).get("journal")
    task.context = dict(opt["context"]) | ({"journal": journal} if journal is not None else {})
    by = user.display_name or user.username
    s.add(Approval(task_id=task.id, stage=task.stage, decision="cancel_optimize", comment=opt["request"], user_id=user.id))
    record(task, task.stage, "action", f"取消优化，恢复到已发布的 v{opt['release_version']}", f"操作人：{by}")
    task.stage, task.status, task.repair_round = "done", "done", opt.get("repair_round", 0)
    task.message, task.updated_at = opt.get("message") or f"已发布 v{opt['release_version']}", utcnow()


async def edit_code(s: AsyncSession, task: Task, user: User, code: str, note: str = "") -> CodeVersion:
    if task.status == "running":
        raise ActionError("任务正在运行，请稍后再提交代码")
    from sqlalchemy import func, select

    n = (await s.execute(select(func.max(CodeVersion.version)).where(CodeVersion.task_id == task.id))).scalar()
    info: dict[str, Any] = {"note": note or f"由 {user.username} 修改"}
    failure = (task.context or {}).get("last_failure") or {}
    if failure.get("version") == n:  # the failure this edit answers: kept so a working fix can be learned
        info["failure"] = {k: failure.get(k) for k in ("kind", "version", "summary")}
        info["failure"]["detail"] = str(failure.get("detail", ""))[-4000:]
    notes = json.dumps(info, ensure_ascii=False)
    cv = CodeVersion(task_id=task.id, version=(n or 0) + 1, source="human", code=code, notes=notes)
    s.add(cv)
    task.repair_round = 0
    _requeue(task, "check", f"人工修改代码（第 {cv.version} 版），重新检查", note, user)
    return cv
