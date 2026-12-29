"""A task as one JSON document: everything needed to see where and why it got stuck, and to replay it later.

requirement, task state and context (spec, plan, test design, failures, journal, discussion), every code version,
test run, approval and trace event (prompts and model answers included), plus a summary to sort many exports by.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kbe_shared import serializers as shared_ser
from kbe_shared.models import Approval, CodeVersion, Requirement, Task, TestRun, TraceEvent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..api import serializers as ser

FORMAT = "kbe-task-export/1"


def summary(task: Task, codes: list[CodeVersion], runs: list[TestRun], events: list[TraceEvent]) -> dict[str, Any]:
    ctx = task.context or {}
    llm = [e for e in events if e.kind == "llm"]
    return {
        "stage": task.stage,
        "status": task.status,
        "message": task.message,
        "blocker": (ctx.get("blocker") or {}).get("category"),
        "last_failure": (ctx.get("last_failure") or {}).get("kind"),
        "repair_rounds": task.repair_round,
        "test_design_rounds": ctx.get("test_rounds", 0),
        "code_versions": len(codes),
        "test_runs": len(runs),
        "test_runs_passed": sum(1 for r in runs if r.ok),
        "llm_calls": len(llm),
        "tokens_in": sum(e.tokens_in or 0 for e in llm),
        "tokens_out": sum(e.tokens_out or 0 for e in llm),
        "journal_entries": len(ctx.get("journal") or []),
    }


# model calls whose prompts and answers are program code throughout (other texts only lose their ``` blocks)
CODE_CALLS = {"generate", "repair", "code_review", "investigate", "learn_fix"}


def without_code(data: dict[str, Any]) -> dict[str, Any]:
    """The export as non-admins get it: everything except program code (admins export the same task in full)."""
    out = ser.hide_code({k: v for k, v in data.items() if k != "trace"})
    out["code_versions"] = [c | {"code": ""} for c in out["code_versions"]]
    trace = []
    for e in data["trace"]:
        if e["kind"] == "llm" and e["name"].split("#")[0] in CODE_CALLS:
            e = e | {"input": ser.HIDDEN, "output": ser.HIDDEN}
        trace.append(ser.hide_code(e))
    out["trace"] = trace
    out["code_hidden"] = "代码只有管理员可见：管理员导出同一任务可得到含代码的完整记录"
    return out


async def live_run_logs(hub, task_id: int) -> list[dict[str, Any]]:
    """run.log of a program of this task that is still running (a test waiting for the designer, a manual run):
    read from the node, since the server gets the log only when the program ends (12-25: task 76 was exported
    during its run and the log had to be sent separately)."""
    found = []
    for conn in list(getattr(hub, "conns", {}).values()):
        holder = conn.holder or {}
        if holder.get("task_id") != task_id or not holder.get("log_path"):
            continue
        item = {"node": conn.hostname, "path": holder["log_path"], "since": holder.get("since"), "label": holder.get("label")}
        try:
            data = await conn.get_file(holder["log_path"])
            item["log"] = data.decode("utf-8-sig", errors="replace") if data is not None else None
        except Exception as exc:  # noqa: BLE001 - the export goes on without it
            item["error"] = str(exc)
        found.append(item)
    return found


async def export_task(s: AsyncSession, task: Task, hub=None) -> dict[str, Any]:
    req = await s.get(Requirement, task.requirement_id)
    tid = task.id
    codes = list((await s.execute(select(CodeVersion).where(CodeVersion.task_id == tid).order_by(CodeVersion.version))).scalars())
    runs = list((await s.execute(select(TestRun).where(TestRun.task_id == tid).order_by(TestRun.id))).scalars())
    approvals = list((await s.execute(select(Approval).where(Approval.task_id == tid).order_by(Approval.id))).scalars())
    events = list((await s.execute(select(TraceEvent).where(TraceEvent.task_id == tid).order_by(TraceEvent.id))).scalars())
    return {
        "format": FORMAT,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": summary(task, codes, runs, events),
        "requirement": ser.requirement(req),
        "task": ser.task_brief(task) | {"context": task.context},
        "code_versions": [ser.code_version(c) for c in codes],
        "test_runs": [ser.test_run(r) for r in runs],
        "approvals": [
            {"stage": a.stage, "decision": a.decision, "comment": a.comment, "created_at": shared_ser.dt(a.created_at)}
            for a in approvals
        ],
        "trace": [ser.trace(e, True) for e in events],
        # finished runs carry their log in test_runs[].log and task.context.manual_runs[].log
        "running_logs": await live_run_logs(hub, tid) if hub is not None else [],
    }
