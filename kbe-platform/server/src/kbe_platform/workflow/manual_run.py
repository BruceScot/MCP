"""Manual run of a compiled code version on the designer's CATIA (the "运行" button on the task page).

Unlike the automatic test, the program runs interactively: its parameter dialog (and selection buttons) appear in
front of CATIA and work on whatever model the designer has open. The log is still written, so the page shows the
steps, results and errors. The task's stage and status are not changed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ..models import CodeVersion, Requirement, Task, User
from ..nodes.hub import NodeError
from ..nodes.mcp_client import McpError
from ..services import Services
from .verify import MacroLog

# The designer fills the dialog and picks parts in CATIA: give them time (catia_run_program allows up to an hour).
MANUAL_RUN_TIMEOUT_S = 1800.0
KEEP_RUNS = 5  # manual runs remembered in the task context


class ManualRunError(RuntimeError):
    pass


async def manual_run(svc: Services, s, task: Task, req: Requirement, cv: CodeVersion, user: User) -> dict[str, Any]:
    from .stages import StageContext, _build, _call  # stages imports a lot; keep this module light to import

    ctx = StageContext(svc, s, task, req)
    ctx.stage = "manual_run"
    if not (ctx.lang.is_dotnet and ctx.stack.key == "catia"):
        raise ManualRunError(f"{ctx.lang.label} 代码不能在这里手动运行（只支持 C# / VB.NET 程序）")
    if task.status in ("running", "queued"):
        raise ManualRunError("任务正在自动处理，请等它停下后再手动运行")
    check = cv.check or {}
    if not (check.get("compiled") and check.get("ok")):
        raise ManualRunError(f"第 {cv.version} 版还没有编译通过，不能运行")
    conn = ctx.node()
    if conn is None or not conn.mcp.ready.is_set():
        raise ManualRunError("执行节点没有连接：请在本机启动 CATIA 和 KBE Bridge")
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_dir = f"{svc.settings.run_dir}/task{task.id}_v{cv.version}_manual_{stamp}"
    exe = f"{run_dir}/bin/{ctx.lang.toolkit.ASSEMBLY}.exe"
    started = datetime.now(UTC)
    out: dict[str, Any] = {}
    try:
        async with conn.use(f"手动运行任务 #{task.id}（第 {cv.version} 版）", "task", task.id):
            if user.id != task.owner_id and not await conn.consent(
                "KBE 手动运行",
                f"{user.display_name or user.username} 要在您的 CATIA 中运行任务 #{task.id} 第 {cv.version} 版的程序，"
                "程序会作用于当前打开的文档。是否允许？",
            ):
                raise ManualRunError("CATIA 所在电脑的用户拒绝了这次运行")
            build = await _build(ctx, conn, cv.code, run_dir)
            if not build.get("ok"):
                raise ManualRunError("编译失败：" + str(build.get("error") or build.get("output") or "")[:800])
            mcp = await conn.wait_mcp()
            args = {"path": exe, "args": ["{log}", "", "--interactive"], "log_path": f"{run_dir}/run.log"}
            out = await _call(
                ctx,
                mcp,
                ctx.stack.run_program_tool,
                args | {"timeout_s": MANUAL_RUN_TIMEOUT_S},
                timeout=MANUAL_RUN_TIMEOUT_S + 30,
            )
    except (NodeError, McpError) as exc:
        raise ManualRunError(f"运行出错：{exc}") from exc
    finally:
        ctx.flush_events()
    log = MacroLog.parse(out.get("log"))
    result = {
        "version": cv.version,
        "at": started.isoformat(timespec="seconds"),
        "by": user.display_name or user.username,
        "ok": bool(out.get("ok")) and not log.errors,
        "exit_code": out.get("exit_code"),
        "error": out.get("error") or ("；".join(log.errors)[:800] if log.errors else ""),
        "results": log.results,
        "messages": log.messages,
        "log": log.text[-6000:],
        "duration_s": round((datetime.now(UTC) - started).total_seconds(), 1),
    }
    runs = list(ctx.get("manual_runs", []))[-(KEEP_RUNS - 1) :] + [result]
    ctx.update(manual_runs=runs)
    return result
