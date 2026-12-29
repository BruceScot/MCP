from __future__ import annotations

import io
import json
import zipfile
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from kbe_platform.interface import Services, can, current_user, get_session, get_svc, require
from kbe_shared import progress
from kbe_shared import serializers as shared_ser
from kbe_shared.models import Approval, CodeVersion, Requirement, Task, TestRun, ToolRelease, TraceEvent, User
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck import check_code, pyauto
from ..codecheck.languages import get_language
from ..codecheck.runtime import assemble
from ..workflow import actions, spec_versions, task_chat
from ..workflow.export import export_task, without_code
from ..workflow.manual_run import ManualRunError, manual_run
from . import serializers as ser

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


async def _task(s: AsyncSession, tid: int) -> Task:
    t = await s.get(Task, tid)
    if t is None:
        raise HTTPException(404, "task not found")
    return t


@router.get("")
async def list_tasks(s: AsyncSession = Depends(get_session), status: str | None = None, limit: int = 100):
    q = select(Task).order_by(Task.updated_at.desc()).limit(limit)
    if status:
        q = q.where(Task.status.in_(status.split(",")))
    rows = (await s.execute(q)).scalars().all()
    reqs = {
        r.id: r
        for r in (await s.execute(select(Requirement).where(Requirement.id.in_({t.requirement_id for t in rows})))).scalars()
    }
    return [ser.task_brief(t) | {"title": reqs[t.requirement_id].title if t.requirement_id in reqs else ""} for t in rows]


STUCK = "needs_human,waiting_human,failed"


@router.get("/export")
async def export_tasks(
    s: AsyncSession = Depends(get_session),
    status: str = STUCK,
    limit: int = 50,
    _: User = Depends(require("code.view")),
    svc: Services = Depends(get_svc),
):
    """Several tasks (by default the ones that stopped) as a zip of exports, plus an index to sort them by.
    Needs code.view: the export holds every code version."""
    rows = (
        (await s.execute(select(Task).where(Task.status.in_(status.split(","))).order_by(Task.updated_at.desc()).limit(limit)))
        .scalars()
        .all()
    )
    buf = io.BytesIO()
    index = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for t in rows:
            data = await export_task(s, t, svc.hub)
            z.writestr(f"task_{t.id}.json", json.dumps(data, ensure_ascii=False, indent=1, default=str))
            index.append({"task": t.id, "title": data["requirement"]["title"]} | data["summary"])
        z.writestr("index.json", json.dumps(index, ensure_ascii=False, indent=1))
    return Response(
        buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="kbe_tasks.zip"'}
    )


@router.get("/{tid}/export")
async def export_one(
    tid: int, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    """One task as a JSON file (for analysing where and why it stopped): every record, prompts and model answers
    included. Users without code.view get it without program code."""
    data = await export_task(s, await _task(s, tid), svc.hub)
    if not can(user, svc, "code.view"):
        data = without_code(data)
    body = json.dumps(data, ensure_ascii=False, indent=1, default=str)
    disposition = f'attachment; filename="kbe_task_{tid}.json"'
    return Response(body, media_type="application/json", headers={"Content-Disposition": disposition})


@router.get("/{tid}")
async def get_task(
    tid: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), user: User = Depends(current_user)
):
    """Users without code.view get no program code: code versions without code, test runs without their macro, context and
    discussion without code blocks."""
    t = await _task(s, tid)
    req = await s.get(Requirement, t.requirement_id)
    codes = (await s.execute(select(CodeVersion).where(CodeVersion.task_id == tid).order_by(CodeVersion.version))).scalars().all()
    runs = (await s.execute(select(TestRun).where(TestRun.task_id == tid).order_by(TestRun.id))).scalars().all()
    approvals = (await s.execute(select(Approval).where(Approval.task_id == tid).order_by(Approval.id))).scalars().all()
    names = await shared_ser.user_names(s, [t.owner_id, req.created_by, *(a.user_id for a in approvals)])
    nodes = await shared_ser.node_names(s, [r.node_id for r in runs])
    code = can(user, svc, "code.view")
    rels = (await s.execute(select(ToolRelease).where(ToolRelease.task_id == tid).order_by(ToolRelease.version))).scalars().all()
    cur = req.current_release_id
    if cur is None:  # released before version management: the newest release is the current one
        q = select(func.max(ToolRelease.id)).where(ToolRelease.requirement_id == req.id)
        cur = (await s.execute(q)).scalar_one()
    context = dict(t.context or {})
    if isinstance(context.get("optimizing"), dict):  # the saved state to restore on cancel is not for the page
        context["optimizing"] = {k: v for k, v in context["optimizing"].items() if k != "context"}
    out = ser.task_brief(t) | {
        "owner_name": names.get(t.owner_id, ""),
        "requirement": ser.requirement(req, names=names),
        "context": context if code else ser.hide_code(context),
        "releases": [{"id": r.id, "version": r.version, "notes": r.notes or "", "current": r.id == cur} for r in rels],
        "activity": progress.of(t.id),  # what the running stage does right now
        "catia_queue": next((q for c in svc.hub.conns.values() if (q := c.task_queue(t.id))), None),
        "code_versions": [ser.code_version(c) | ({} if code else {"code": ""}) for c in codes],
        "test_runs": [
            ser.test_run(r) | {"node_name": nodes.get(r.node_id, "")} | ({} if code else {"macro": ser.hide_code(r.macro)})
            for r in runs
        ],
        "approvals": [
            {
                "stage": a.stage,
                "decision": a.decision,
                "comment": a.comment,
                "user_id": a.user_id,
                "user_name": names.get(a.user_id, ""),
                "created_at": shared_ser.dt(a.created_at),
            }
            for a in approvals
        ],
        "code_visible": code,
    }
    return out


@router.get("/{tid}/trace")
async def get_trace(
    tid: int,
    s: AsyncSession = Depends(get_session),
    full: bool = False,
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    full = full and can(user, svc, "code.view")  # model calls carry code and knowledge: their contents need code.view
    rows = (await s.execute(select(TraceEvent).where(TraceEvent.task_id == tid).order_by(TraceEvent.id))).scalars().all()
    return [ser.trace(e, full) for e in rows]


@router.get("/{tid}/trace/{eid}")
async def get_trace_event(tid: int, eid: int, s: AsyncSession = Depends(get_session), _: User = Depends(require("code.view"))):
    e = await s.get(TraceEvent, eid)
    if e is None or e.task_id != tid:
        raise HTTPException(404)
    return ser.trace(e, True)


@router.get("/{tid}/code/{version}/full")
async def full_code(tid: int, version: int, s: AsyncSession = Depends(get_session), _: User = Depends(require("code.view"))):
    """User code assembled with runtime + function library (what actually runs in CATIA)."""
    t = await _task(s, tid)
    cv = (
        await s.execute(select(CodeVersion).where(CodeVersion.task_id == tid, CodeVersion.version == version))
    ).scalar_one_or_none()
    if cv is None:
        raise HTTPException(404)
    req = await s.get(Requirement, t.requirement_id)
    lang = get_language(req.language)
    if lang.is_compiled:
        files = lang.toolkit.build_files(cv.code, lang.key)
        return {
            "version": version,
            "language": lang.key,
            "source": "\n\n".join(f"// ===== {name} =====\n{text}" for name, text in files.items()),
        }
    title = (t.context or {}).get("spec", {}).get("title", "")
    build = pyauto.assemble if lang.family == "python" else assemble
    return {"version": version, "language": lang.key, "source": build(cv.code, title=title, task_id=tid, version=version)}


class SpecIn(BaseModel):
    spec: dict[str, Any] | None = None  # the spec as currently in the editor (may have unsaved edits)
    instruction: str = Field("", max_length=4000)  # the discussion's conclusion, as confirmed by the designer


async def _spec_call(s: AsyncSession, tid: int, fn, *args) -> Any:
    t = await _task(s, tid)
    req = await s.get(Requirement, t.requirement_id)
    try:
        with progress.live(f"task:{tid}"):  # the page shows the model's thinking meanwhile (chat-live)
            return t, await fn(s, t, req, *args)
    except (actions.ActionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{tid}/chat-live")
async def task_chat_live(tid: int, s: AsyncSession = Depends(get_session)):
    """The thinking and tool steps of the discussion turn running for this task, or null."""
    await _task(s, tid)
    return progress.live_of(f"task:{tid}")


@router.post("/{tid}/spec-revise")
async def spec_revise(
    tid: int,
    body: SpecIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    user: User = Depends(current_user),
):
    """A revised spec from the discussion: stored at once as a new spec version (the designer still confirms it)."""
    by = user.display_name or user.username
    _, spec = await _spec_call(
        s, tid, lambda *a: task_chat.revise_spec(svc, *a, by=by, user_id=user.id), body.spec, body.instruction
    )
    await s.commit()
    return {"spec": spec}


class Decision(BaseModel):
    comment: str = ""
    target: str = "code"  # reject at code review: code | test | spec
    spec: dict[str, Any] | None = None
    test_spec: dict[str, Any] | None = None
    spec_source: str = "edit"  # edit | revise (the edited spec came from a revision of the discussion)
    ignore_discussion: bool = False  # confirm the spec although the discussion has replies after its last version


async def _act(s: AsyncSession, svc: Services, fn, *args) -> dict:
    try:
        await fn(s, *args)
    except actions.ActionError as exc:
        raise HTTPException(409, str(exc)) from exc
    await s.commit()
    svc.extras["engine"].wake()
    return {"ok": True}


@router.post("/{tid}/approve")
async def approve(
    tid: int,
    body: Decision,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    t = await _task(s, tid)
    await _review_guard(s, svc, t, user)
    try:
        await actions.approve(s, t, user, body.comment, body.spec, body.test_spec, body.spec_source, body.ignore_discussion)
    except (actions.ActionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    await s.commit()
    svc.extras["engine"].wake()
    return {"ok": True}


@router.post("/{tid}/reject")
async def reject(
    tid: int,
    body: Decision,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    t = await _task(s, tid)
    await _review_guard(s, svc, t, user)
    return await _act(s, svc, actions.reject, t, user, body.comment, body.target)


async def _review_guard(s: AsyncSession, svc: Services, t: Task, user: User) -> None:
    """The code review has its own permission (the spec is confirmed by developers)."""
    if t.stage == "review" and not can(user, svc, "tasks.review"):
        raise HTTPException(403, "没有权限：人工评审。需要时请联系管理员")


class RetryIn(BaseModel):
    guidance: str = Field("", max_length=4000)  # the designer's instruction (e.g. the discussion's conclusion)


@router.post("/{tid}/retry")
async def retry(tid: int, body: RetryIn | None = None, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    return await _act(s, svc, actions.retry, await _task(s, tid), body.guidance if body else "")


class TestModeIn(BaseModel):
    mode: str = Field(pattern="^(auto|semi|manual)$")


@router.post("/{tid}/test-mode")
async def set_test_mode(tid: int, body: TestModeIn, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    t = await _task(s, tid)
    return await _act(s, svc, actions.set_test_mode, t, await s.get(Requirement, t.requirement_id), body.mode)


class ApproachModeIn(BaseModel):
    mode: str = Field(pattern="^(auto|manual)$")


@router.post("/{tid}/approach-mode")
async def set_approach_mode(
    tid: int, body: ApproachModeIn, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)
):
    return await _act(s, svc, actions.set_approach_mode, await _task(s, tid), body.mode)


class ApproachChoiceIn(BaseModel):
    key: str = Field(min_length=1, max_length=8)
    note: str = Field("", max_length=4000)
    confirm: bool = False  # choose a route the code review judged infeasible


@router.post("/{tid}/approach/choose")
async def choose_approach(
    tid: int,
    body: ApproachChoiceIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    return await _act(s, svc, actions.choose_approach, await _task(s, tid), user, body.key, body.note, body.confirm)


class ManualOpsIn(BaseModel):
    text: str = Field("", max_length=6000)


@router.post("/{tid}/manual-ops")
async def set_manual_ops(
    tid: int,
    body: ManualOpsIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    return await _act(s, svc, actions.set_manual_ops, await _task(s, tid), user, body.text)


class ApproachMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@router.post("/{tid}/approach/discuss")
async def discuss_approach(
    tid: int,
    body: ApproachMessageIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    return await _act(s, svc, actions.discuss_approach, await _task(s, tid), user, body.message)


class VerdictIn(BaseModel):
    ok: bool = False
    comment: str = Field("", max_length=4000)
    retry: bool = False  # run the same version again instead of judging it


@router.post("/{tid}/verdict")
async def verdict(
    tid: int,
    body: VerdictIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    return await _act(s, svc, actions.verdict, await _task(s, tid), user, body.ok, body.comment, body.retry)


class SkipIn(BaseModel):
    reason: str = Field("", max_length=2000)


@router.post("/{tid}/skip")
async def skip(
    tid: int,
    body: SkipIn | None = None,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Go past the current stage (e.g. a test design that keeps failing): the next stage runs without its result."""
    t = await _task(s, tid)
    await _review_guard(s, svc, t, user)
    st = svc.settings
    try:
        note = await actions.skip(
            s,
            t,
            user,
            require_spec_approval=st.require_spec_approval,
            require_review=st.require_review,
            reason=body.reason if body else "",
        )
    except actions.ActionError as exc:
        raise HTTPException(409, str(exc)) from exc
    await s.commit()
    svc.extras["engine"].wake()
    return {"ok": True, "message": note}


class RespecIn(BaseModel):
    comment: str = Field(min_length=1, max_length=4000)


@router.post("/{tid}/respec")
async def respec(
    tid: int,
    body: RespecIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Write the spec again from the designer's comment, from any stage the task stopped in."""
    return await _act(s, svc, actions.revise_spec, await _task(s, tid), user, body.comment)


@router.post("/{tid}/restart")
async def restart(
    tid: int, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    """Run the whole pipeline again from the spec (code versions and test runs are kept as history)."""
    return await _act(s, svc, actions.restart, await _task(s, tid), user)


class OptimizeIn(BaseModel):
    request: str = Field(min_length=1, max_length=4000)


@router.post("/{tid}/optimize")
async def optimize(
    tid: int,
    body: OptimizeIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Improve a published tool: back to repair with the request; publishing it again makes a new version."""
    return await _act(s, svc, actions.optimize, await _task(s, tid), user, body.request)


@router.post("/{tid}/optimize/cancel")
async def cancel_optimize(
    tid: int, s: AsyncSession = Depends(get_session), user: User = Depends(current_user), svc: Services = Depends(get_svc)
):
    """Drop the optimisation: its code versions and test runs are deleted, the task is back to the published state."""
    return await _act(s, svc, actions.cancel_optimize, await _task(s, tid), user)


class TaskChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    spec: dict[str, Any] | None = None  # spec review: the spec as currently in the editor


@router.post("/{tid}/chat")
async def task_chat_message(
    tid: int,
    body: TaskChatIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    user: User = Depends(current_user),
):
    """Discuss a stopped task, the spec awaiting confirmation or the code under review; kept in the task."""
    reviewer = can(user, svc, "tasks.review")
    _, out = await _spec_call(s, tid, lambda *a: task_chat.chat(svc, *a, reviewer=reviewer), body.message, body.spec)
    await s.commit()
    return out if can(user, svc, "code.view") else ser.hide_code(out)


class ChatActionIn(BaseModel):
    index: int  # the assistant message in the discussion that proposed the operation


@router.post("/{tid}/chat-action")
async def task_chat_action(
    tid: int,
    body: ChatActionIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Carry out the operation the designer asked for in the discussion, once they confirm it."""
    t = await _task(s, tid)
    try:
        action = task_chat.mark_action_done(t, body.index)
    except actions.ActionError as exc:
        raise HTTPException(409, str(exc)) from exc
    name, note = action["name"], action.get("note") or ""
    if name not in task_chat.allowed_actions(t, can(user, svc, "tasks.review")):  # the task moved on since it was proposed
        raise HTTPException(409, f"任务现在在 {t.stage} 阶段、状态 {t.status}，不能再执行：{action['label']}")
    if name == "retry":
        out = await retry(tid, RetryIn(guidance=note), s, svc)
    elif name == "restart":
        out = await restart(tid, s, user, svc)
    elif name == "respec":
        if not note:
            raise HTTPException(409, "没有说明规格要怎么改：请在讨论中说清楚，或用“修改规格”按钮")
        out = await respec(tid, RespecIn(comment=note), s, user, svc)
    elif name in ("spec_revise", "approve_spec"):
        out = await _spec_from_discussion(t, s, user, svc, note, approve=name == "approve_spec")
    elif name == "choose":
        key, _, answer = note.partition("：") if "：" in note else note.partition(":")
        out = await choose_approach(tid, ApproachChoiceIn(key=key.strip()[:8] or "?", note=answer.strip()), s, user, svc)
    elif name == "approach_mode":
        out = await set_approach_mode(tid, ApproachModeIn(mode=_word(note, ("auto", "manual"))), s, svc)
    elif name == "test_mode":
        out = await set_test_mode(tid, TestModeIn(mode=_word(note, ("auto", "semi", "manual"))), s, svc)
    elif name == "verdict":
        again = note.startswith(("重试", "重新测试"))
        ok = not again and not note.startswith(("不通过", "不合格", "失败"))
        out = await verdict(tid, VerdictIn(ok=ok, comment=note, retry=again), s, user, svc)
    elif name == "run":
        out = await run_manually(tid, RunIn(), s, user, svc)
    elif name == "skip":
        out = await skip(tid, SkipIn(reason=note), s, user, svc)
    elif name == "approve":
        out = await approve(tid, Decision(comment=note), s, user, svc)
    elif name == "reject":
        target = "spec" if note.startswith("规格") else "test" if note.startswith("测试") else "code"
        out = await reject(tid, Decision(comment=note or "讨论中驳回", target=target), s, user, svc)
    else:
        out = await cancel(tid, s, svc)
    await s.commit()  # the operation is marked as done in the discussion
    return out


def _word(note: str, words: tuple[str, ...]) -> str:
    found = [w for w in words if w in note.lower()]
    if not found:
        raise HTTPException(409, f"说明中没有写选哪一种（{' / '.join(words)}）")
    return found[0]


async def _spec_from_discussion(t: Task, s: AsyncSession, user: User, svc: Services, note: str, approve: bool) -> dict:
    """Write what the discussion settled into the spec (a new version); with ``approve`` confirm it as well. A spec
    with nothing left to apply from the discussion is confirmed as it is."""
    req = await s.get(Requirement, t.requirement_id)
    by = user.display_name or user.username
    pending = spec_versions.unapplied_discussion(t.context or {})
    spec = None
    if pending or not approve:
        try:
            spec = await task_chat.revise_spec(svc, s, t, req, None, note, by=by)
        except (actions.ActionError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
    if not approve:
        await s.commit()
        return {"spec": spec}
    try:
        await actions.approve(s, t, user, note, ignore_discussion=True)  # the revision is already the current spec
    except (actions.ActionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    await s.commit()
    svc.extras["engine"].wake()
    return {"ok": True, "spec": spec}


@router.post("/{tid}/chat-conclude")
async def task_chat_conclude(
    tid: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), user: User = Depends(current_user)
):
    """The discussion as an instruction for the designer to edit, then send with retry (or as the review comment)."""
    _, text = await _spec_call(s, tid, lambda *a: task_chat.conclude(svc, *a))
    return {"text": text if can(user, svc, "code.view") else ser.hide_code(text)}


class RunIn(BaseModel):
    version: int | None = None  # default: the latest version


@router.post("/{tid}/run")
async def run_manually(
    tid: int,
    body: RunIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """Run a compiled version on the designer's CATIA with its dialog, for a manual test (stage unchanged)."""
    t = await _task(s, tid)
    stmt = select(CodeVersion).where(CodeVersion.task_id == tid)
    stmt = stmt.where(CodeVersion.version == body.version) if body.version else stmt.order_by(CodeVersion.version.desc())
    cv = (await s.execute(stmt.limit(1))).scalar_one_or_none()
    if cv is None:
        raise HTTPException(404, "没有这个代码版本")
    req = await s.get(Requirement, t.requirement_id)
    try:
        out = await manual_run(svc, s, t, req, cv, user)
    except ManualRunError as exc:
        await s.commit()  # the build / run trace is kept
        raise HTTPException(409, str(exc)) from exc
    await s.commit()
    return out


@router.post("/{tid}/cancel")
async def cancel(tid: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    t = await _task(s, tid)
    if t.status == "running" and svc.extras["engine"].cancel_running(tid):
        return {"ok": True, "stopping": True}  # the engine marks it cancelled once the stage has stopped
    return await _act(s, svc, actions.cancel, t)


class CodeIn(BaseModel):
    code: str
    note: str = ""
    language: str = "catscript"


@router.post("/{tid}/code")
async def edit_code(
    tid: int,
    body: CodeIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(require("code.edit")),
    svc: Services = Depends(get_svc),
):
    """A code version edited by hand."""
    t = await _task(s, tid)
    try:
        cv = await actions.edit_code(s, t, user, body.code, body.note)
    except actions.ActionError as exc:
        raise HTTPException(409, str(exc)) from exc
    await s.commit()
    svc.extras["engine"].wake()
    return ser.code_version(cv)


@router.post("/check")
async def check_only(
    body: CodeIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    _: User = Depends(require("code.edit")),
):
    """Run the static checker (script) or the pre-compile lint (C#/VB.NET) on arbitrary code."""
    api = await svc.kb.api_model(s)
    lang = get_language(body.language)
    if lang.family == "python":
        return pyauto.lint(body.code, api).to_dict()
    return (lang.toolkit.lint(body.code, lang.key, api) if lang.is_compiled else check_code(body.code, api)).to_dict()
