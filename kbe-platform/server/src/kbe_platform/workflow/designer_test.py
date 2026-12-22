"""Tests with the designer: semi-automatic and manual test modes (C# / VB.NET programs on CATIA).

Dialogs and picking parts in CATIA cannot be judged by assertions alone. In these modes the platform still builds
the test model (the test design's setup), then starts the program interactively on it: its dialog shows in front of
CATIA, prefilled with the test inputs, and the designer operates it. Afterwards

* ``semi``: the automatic checks of the test design run as usual and are shown to the designer;
* ``manual``: nothing is checked automatically;

and the designer gives one verdict (pass / fail + a note) on the task page. The test documents stay open until then,
so the designer can look at the result in CATIA. A failed verdict goes to repair with the note.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from ..models import TestRun
from ..nodes.hub import NodeError
from ..nodes.mcp_client import McpError
from . import harness
from .schemas import TestSpec
from .verify import MacroLog, Verifier

MODES = {"auto": "自动", "semi": "半自动", "manual": "手动"}
# the designer operates the dialog and picks parts: give them time (catia_run_program allows up to an hour)
RUN_TIMEOUT_S = 3600.0
_INTERACTIVE = re.compile(
    r"对话框|弹出|弹窗|窗口|界面|(选择|选取|点选|拾取)[^。；，,\n]{0,12}(零件|部件|组件|实例|元素|对象|面|边)"
)


def supported(lang, stack: str) -> bool:
    """Only programs with the platform's interactive runtime (parameter dialog, picking) can be run this way."""
    return bool(lang.is_dotnet) and stack == "catia"


def mode_of(ctx) -> str:
    mode = ctx.get("test_mode") or "auto"
    return mode if mode in MODES and supported(ctx.lang, ctx.stack.key) else "auto"


# manual: no test design, no test model; the designer prepares CATIA and starts from the program's dialog
MANUAL_SPEC = {"description": "手动测试：测试环境由设计师在 CATIA 中准备", "assertions": [{"type": "macro_ok"}]}


def default_mode(spec_text: str, lang, stack: str) -> str:
    """Semi-automatic where the designer can take part (C# / VB.NET on CATIA; designer's choice 12-22), else automatic."""
    return "semi" if supported(lang, stack) else "auto"


async def run(ctx, conn) -> Any:
    """Build the test model, start the program interactively on it, wait for it to end; then ask for a verdict."""
    from .stages import (
        Transition,
        _activate_test_model,
        _before,
        _build,
        _call,
        _close_test_documents,
        _open_documents,
        arg_text,
        compile_failure,
        setup_failure,
    )

    mode = mode_of(ctx)
    st = ctx.svc.settings
    cv = await ctx.latest_code()
    ts = TestSpec.model_validate(ctx.get("test_spec"))
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_dir = f"{st.run_dir}/task{ctx.task.id}_v{cv.version}_{mode}_{stamp}"
    exe = f"{run_dir}/bin/{ctx.lang.toolkit.ASSEMBLY}.exe"
    started = datetime.now(UTC)
    label = f"等待设计师在 CATIA 中测试任务 #{ctx.task.id}（第 {cv.version} 版）"
    run: TestRun | None = None
    opened: set[str] | None = None
    async with conn.use(label, "task", ctx.task.id):
        conn.busy_task = ctx.task.id
        try:
            mcp = await conn.wait_mcp()
            summary = (
                f"任务 #{ctx.task.id} 第 {cv.version} 版将在您的 CATIA 中进行{MODES[mode]}测试：\n"
                f"- 新建测试模型（{len(ts.setup)} 步准备）\n- 以交互方式启动程序，对话框已按测试输入预填，请您操作\n"
                "- 程序结束后请回到任务页给出测试结论；测试模型保持打开，给出结论后关闭\n"
                "不会修改您已打开的文档。是否允许？"
            )
            if mode == "manual":
                summary = (
                    f"任务 #{ctx.task.id} 第 {cv.version} 版将在您的 CATIA 中手动测试：\n"
                    "- 请先在 CATIA 中准备好测试环境（打开零件或装配），再点允许\n"
                    "- 平台以交互方式启动程序，由您操作对话框\n"
                    "- 程序结束后请回到任务页给出测试结论；平台不关闭任何文档\n是否允许？"
                )
            # the designer may be away from the CATIA computer: 10 minutes to answer (2 minutes timed out, tasks 43/44)
            if not await conn.consent(f"KBE {MODES[mode]}测试", summary, timeout=600):
                return Transition("execute", "needs_human", conn.refused())
            run = TestRun(task_id=ctx.task.id, code_version_id=cv.id, node_id=conn.node_id, run_dir=run_dir)
            ctx.s.add(run)
            build = await _build(ctx, conn, cv.code, run_dir)
            if not build.get("ok"):
                run.macro = {"build": {k: v for k, v in build.items() if k != "files"}}
                return await compile_failure(ctx, cv, build)
            opened = await _open_documents(mcp)
            if ts.setup:
                setup = await _call(ctx, mcp, "catia_batch", {"steps": [s.model_dump() for s in ts.setup]}, timeout=300)
                if not setup.get("ok"):
                    run.macro = {"setup": setup}
                    await _close_test_documents(ctx, mcp, opened, run_dir)
                    return await setup_failure(ctx, mcp, ts, setup)
                await _activate_test_model(ctx, mcp, setup)
            before = await _before(mcp, ts.assertions) if mode == "semi" else None
            args = {"path": exe, "args": ["{log}", arg_text(ts.inputs), "--interactive"], "log_path": f"{run_dir}/run.log"}
            args |= build.get("run") or {}
            out = await _call(
                ctx, mcp, ctx.stack.run_program_tool, args | {"timeout_s": RUN_TIMEOUT_S}, timeout=RUN_TIMEOUT_S + 30
            )
            log = MacroLog.parse(out.get("log"))
            results = [await Verifier(mcp, out, log, before).check(a) for a in ts.assertions] if mode == "semi" else []
        except (NodeError, McpError) as exc:
            if run is not None:
                run.macro = {"error": str(exc)}
            if opened is not None and conn.mcp.ready.is_set():
                await _close_test_documents(ctx, conn.mcp, opened, run_dir)
            return Transition("execute", "needs_human", f"执行出错：{exc}")
        finally:
            conn.busy_task = None
    run.macro = {k: v for k, v in out.items() if k != "log"} | {"mode": mode}
    run.log = log.text
    run.assertions = results
    run.ok = False  # until the designer's verdict
    run.duration_s = (datetime.now(UTC) - started).total_seconds()
    await ctx.s.flush()
    keep = {"opened": sorted(opened)} if mode != "manual" else {}  # manual: the designer's documents stay
    ctx.update(pending_verdict={"run_id": run.id, "version": cv.version, "mode": mode, "run_dir": run_dir} | keep)
    passed = sum(1 for r in results if r["ok"])
    ran = "程序运行出错" if not out.get("ok") or log.errors else "程序正常结束"
    checks = f"，自动检查 {passed}/{len(results)} 条通过" if results else ""
    harness.record(ctx.task, ctx.stage, "result", f"第 {cv.version} 版{MODES[mode]}测试：{ran}{checks}，等待设计师给出结论")
    return Transition("execute", "waiting_human", "请在 CATIA 中查看测试模型，然后在本页给出测试结论（通过 / 不通过 + 说明）")


async def apply_verdict(ctx, conn, verdict: dict[str, Any]) -> Any:
    """The designer's verdict on the last run: review (or publish) when it passed, repair with the note when not."""
    from .stages import Transition, _close_test_documents, failure_or_stop

    pending = ctx.pop("pending_verdict") or {}
    run = await ctx.s.get(TestRun, pending["run_id"]) if pending.get("run_id") else None
    if conn is not None and conn.mcp.ready.is_set() and "opened" in pending:  # the test model was kept open
        try:
            async with conn.use(f"关闭任务 #{ctx.task.id} 的测试模型", "task", ctx.task.id, wait_s=120):
                await _close_test_documents(ctx, conn.mcp, set(pending.get("opened") or []), pending.get("run_dir", ""))
        except (TimeoutError, NodeError, McpError) as exc:
            await ctx.trace({"kind": "error", "name": "cleanup", "ok": False, "output": str(exc)})
    ok, note = bool(verdict.get("ok")), str(verdict.get("comment") or "").strip()
    version = pending.get("version") or (await ctx.latest_code()).version
    if run is not None:
        run.ok = ok  # a retry is not a pass: the run stays failed, marked by its verdict (retry)
        run.macro = dict(run.macro or {}) | {"verdict": verdict}
    if verdict.get("retry"):  # the same version again: no judgement on the code, no repair round
        return Transition("execute", "queued", f"按设计师要求重新测试第 {version} 版")
    if ok:
        harness.record_score(ctx, version, None)
        if ctx.svc.settings.require_review:
            return Transition("review", "waiting_human", "设计师测试通过，请评审代码")
        return Transition("publish", "queued")
    results = run.assertions if run else []
    failed = [r for r in results if not r.get("ok") and not r.get("error")]
    # checks that could not be carried out (task 6: a wrong result path) say nothing about the code: kept apart,
    # so the repair does not chase them
    broken = [r for r in results if r.get("error")]
    log = MacroLog.parse(run.log) if run else None
    detail = [f"设计师在 CATIA 中测试第 {version} 版后判定不通过。", f"设计师的说明：{note}"]
    if log and log.errors:
        detail.append("程序报错：" + "；".join(log.errors)[:800])
    if failed:
        detail.append("未通过的自动检查：\n" + "\n".join(f"- {r.get('detail', '')[:300]}" for r in failed[:8]))
    if broken:
        detail.append(
            "（以下自动检查本身写错了、无法判断，与代码无关，不要为它们修改代码："
            + "；".join(r.get("detail", "")[:200] for r in broken[:5])
            + "）"
        )
    if log and log.results:
        detail.append(f"程序输出的结果：{log.results}")
    failure = {"kind": "designer", "version": version, "summary": f"设计师测试不通过：{note[:300]}", "detail": "\n".join(detail)}
    cv = await ctx.latest_code()
    return await failure_or_stop(ctx, failure, repaired=cv.source == "repair")
