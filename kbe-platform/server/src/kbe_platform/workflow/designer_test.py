"""Tests with the designer: semi-automatic and manual test modes (C# / VB.NET programs on CATIA).

Dialogs and picking parts in CATIA cannot be judged by assertions. In these modes there is no test design and no
test model (designer 12-25: AI-written assertions failed far more often than the code): the designer prepares their
own model in CATIA, the platform starts the program interactively on it (its dialog in front of CATIA) and the
designer operates it. Afterwards

* ``semi``: the model reads the run log once (prompts/testlog.md): how the run went, each function of the spec, the
  problems with their evidence; shown to the designer and handed to the repair;
* ``manual``: nothing is analysed;

and the designer gives one verdict (pass / fail + a note) on the task page. A failed verdict goes to repair with the
note. The platform closes no document: they are the designer's.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from ..models import TestRun
from ..nodes.hub import NodeError
from ..nodes.mcp_client import McpError
from . import harness
from .schemas import LogReview, TestSpec
from .verify import MacroLog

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


# semi / manual: no test design, no test model; the designer prepares CATIA and starts from the program's dialog
DESIGNER_SPEC = {
    "description": "设计师测试：在设计师自己准备的数模上运行，测试环境由设计师在 CATIA 中准备",
    "assertions": [{"type": "macro_ok"}],
}
# the log given to the review: head and tail (a long run logs thousands of lines)
LOG_HEAD, LOG_TAIL = 6000, 18000


def default_mode(spec_text: str, lang, stack: str) -> str:
    """Semi-automatic where the designer can take part (C# / VB.NET on CATIA; designer's choice 12-22), else automatic."""
    return "semi" if supported(lang, stack) else "auto"


def _log_excerpt(text: str) -> str:
    if len(text) <= LOG_HEAD + LOG_TAIL:
        return text
    return text[:LOG_HEAD] + f"\n……（中间省略 {len(text) - LOG_HEAD - LOG_TAIL} 个字符）……\n" + text[-LOG_TAIL:]


async def review_log(ctx, out: dict[str, Any], log: MacroLog) -> dict[str, Any] | None:
    """Read the run log once: status, each function of the spec, problems (semi-automatic test)."""
    from ..prompts import render
    from .stages import dumps

    status = [
        "程序正常结束" if out.get("ok") and not log.errors else "程序报错或没有正常结束",
        f"报错：{'；'.join(log.errors)[:1500]}" if log.errors else "",
        f"程序输出的结果：{dumps(log.results)[:1500]}" if log.results else "",
        f"运行工具的错误：{str(out.get('error'))[:500]}" if out.get("error") else "",
    ]
    user = render("testlog", spec=dumps(ctx.spec), status="\n".join(x for x in status if x), log=_log_excerpt(log.text))
    try:
        review = await ctx.svc.llm.structured(
            [ctx.system(), {"role": "user", "content": user}], LogReview, purpose="testlog", tracer=ctx.trace
        )
    except Exception as exc:  # noqa: BLE001 - the designer still sees the log and gives the verdict
        await ctx.trace({"kind": "error", "name": "testlog", "ok": False, "output": str(exc)})
        return None
    return review.model_dump()


async def run(ctx, conn) -> Any:
    """Start the program interactively on the designer's model, wait for it to end, read the log; ask for a verdict."""
    from .stages import Transition, _build, _call, arg_text, compile_failure

    mode = mode_of(ctx)
    st = ctx.svc.settings
    cv = await ctx.latest_code()
    ts = TestSpec.model_validate(ctx.get("test_spec") or DESIGNER_SPEC)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_dir = f"{st.run_dir}/task{ctx.task.id}_v{cv.version}_{mode}_{stamp}"
    exe = f"{run_dir}/bin/{ctx.lang.toolkit.ASSEMBLY}.exe"
    started = datetime.now(UTC)
    label = f"等待设计师在 CATIA 中测试任务 #{ctx.task.id}（第 {cv.version} 版）"
    run: TestRun | None = None
    async with conn.use(label, "task", ctx.task.id):
        conn.busy_task = ctx.task.id
        try:
            mcp = await conn.wait_mcp()
            summary = (
                f"任务 #{ctx.task.id} 第 {cv.version} 版将在您的 CATIA 中{MODES[mode]}测试：\n"
                "- 请先在 CATIA 中打开您准备好的数模（零件或装配），再点允许\n"
                "- 平台以交互方式启动程序，由您操作对话框\n"
                + ("- 程序结束后平台读取运行日志，分析运行情况和问题\n" if mode == "semi" else "")
                + "- 请回到任务页给出测试结论；平台不关闭任何文档\n是否允许？"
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
            args = {"path": exe, "args": ["{log}", arg_text(ts.inputs), "--interactive"], "log_path": f"{run_dir}/run.log"}
            conn.holder["log_path"] = args["log_path"]  # the export reads it while the program runs (12-25)
            args |= build.get("run") or {}
            out = await _call(
                ctx, mcp, ctx.stack.run_program_tool, args | {"timeout_s": RUN_TIMEOUT_S}, timeout=RUN_TIMEOUT_S + 30
            )
            log = MacroLog.parse(out.get("log"))
        except (NodeError, McpError) as exc:
            if run is not None:
                run.macro = {"error": str(exc)}
                try:  # what the program logged before the connection broke
                    data = await conn.get_file(f"{run_dir}/run.log")
                    run.log = data.decode("utf-8-sig", errors="replace") if data else None
                except Exception:  # noqa: BLE001 - the node may be gone
                    pass
            return Transition("execute", "needs_human", f"执行出错：{exc}")
        finally:
            conn.busy_task = None
    review = await review_log(ctx, out, log) if mode == "semi" else None  # CATIA is free again meanwhile
    run.macro = {k: v for k, v in out.items() if k != "log"} | {"mode": mode} | ({"log_review": review} if review else {})
    run.log = log.text
    run.assertions = []
    run.ok = False  # until the designer's verdict
    run.duration_s = (datetime.now(UTC) - started).total_seconds()
    await ctx.s.flush()
    ctx.update(pending_verdict={"run_id": run.id, "version": cv.version, "mode": mode, "run_dir": run_dir})
    ran = "程序运行出错" if not out.get("ok") or log.errors else "程序正常结束"
    seen = f"；日志分析：{review['summary']}" if review else ""
    harness.record(
        ctx.task,
        ctx.stage,
        "result",
        f"第 {cv.version} 版{MODES[mode]}测试：{ran}{seen[:300]}，等待设计师给出结论",
        "\n".join(f"- {p}" for p in (review or {}).get("problems") or []),
    )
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
    log = MacroLog.parse(run.log) if run else None
    review = (run.macro or {}).get("log_review") if run else None
    detail = [f"设计师在 CATIA 中测试第 {version} 版后判定不通过。", f"设计师的说明：{note}"]
    if log and log.errors:
        detail.append("程序报错：" + "；".join(log.errors)[:800])
    if review:
        missed = [f for f in review.get("findings") or [] if f.get("ok") is False]
        detail.append(f"日志分析：{review.get('summary', '')}")
        if missed:
            detail.append(
                "日志显示没做到的功能：\n"
                + "\n".join(f"- {f['item']}（依据：{f.get('evidence', '')[:200]}）" for f in missed[:8])
            )
        if review.get("problems"):
            detail.append("日志分析出的问题：\n" + "\n".join(f"- {p[:400]}" for p in review["problems"][:8]))
    if log and log.results:
        detail.append(f"程序输出的结果：{log.results}")
    failure = {"kind": "designer", "version": version, "summary": f"设计师测试不通过：{note[:300]}", "detail": "\n".join(detail)}
    cv = await ctx.latest_code()
    return await failure_or_stop(ctx, failure, repaired=cv.source == "repair")
