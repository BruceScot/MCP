"""Pipeline stages. Each stage does one small job, persists its artefact and returns the next state.

spec -> [spec_review] -> plan -> generate -> check -> testspec -> execute -> [review] -> publish -> done
                                               ^        |                   |
                                               +-repair-+-------------------+   (bounded by max_repair_rounds)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompts
from ..codecheck import check_code
from ..codecheck.runtime import TEST_ENTRY, arg_text, assemble, deliverables, module_name
from ..models import CodeVersion, Requirement, Task, TestRun, ToolRelease
from ..nodes.hub import NodeError
from ..nodes.mcp_client import McpError
from ..services import Services
from .context import api_context, doc_context, dumps, funclib_text, rules_text, spec_query
from .schemas import Assertion, Plan, RequirementSpec, SetupStep, TestSpec
from .verify import MacroLog, Verifier

SETUP_TOOLS = [
    "catia_new_part",
    "catia_new_product",
    "catia_new_body",
    "catia_new_geometrical_set",
    "catia_create_sketch",
    "catia_sketch_add",
    "catia_pad",
    "catia_pocket",
    "catia_shaft",
    "catia_hole",
    "catia_fillet",
    "catia_chamfer",
    "catia_gsd_point",
    "catia_gsd_line",
    "catia_gsd_plane_offset",
    "catia_gsd_plane_3points",
    "catia_gsd_spline",
    "catia_gsd_extrude",
    "catia_create_parameter",
    "catia_set_parameter",
    "catia_create_formula",
    "catia_rename",
    "catia_update",
    "catia_add_new_part",
]
SETUP_TOOL_HELP = {
    "catia_new_part": "新建零件（无参数）",
    "catia_new_geometrical_set": '新建几何集 {"name": "Inputs"}',
    "catia_create_sketch": (
        '在平面上画草图 {"support": "xy", "name": "Sk", "elements": '
        '[{"type": "rectangle", "x": 0, "y": 0, "width": 80, "height": 50, "centered": true}]}'
    ),
    "catia_pad": '凸台 {"sketch": "Sk", "length": 20, "name": "Base"}',
    "catia_gsd_point": '坐标点 {"x": 0, "y": 0, "z": 0, "geo_set": "Inputs", "name": "P1"}',
    "catia_gsd_line": '两点直线 {"start": "P1", "end": "P2", "geo_set": "Inputs", "name": "L1"}',
    "catia_create_parameter": '新建参数 {"name": "Length", "kind": "length", "value": 20}',
}


@dataclass
class Transition:
    stage: str
    status: str  # queued | waiting_human | waiting_node | needs_human | done | failed
    message: str = ""


class StageContext:
    def __init__(self, svc: Services, s: AsyncSession, task: Task, req: Requirement):
        self.svc = svc
        self.s = s
        self.task = task
        self.req = req
        self.stage = task.stage
        self.profile = svc.llm.profile
        self.events: list[dict[str, Any]] = []  # flushed by the engine in the stage's own transaction

    async def trace(self, ev: dict[str, Any]) -> None:
        self.events.append(ev)

    def flush_events(self) -> None:
        from ..models import TraceEvent
        from ..services import _clip

        for ev in self.events:
            self.s.add(TraceEvent(task_id=self.task.id, stage=self.stage, **_clip(ev)))
        self.events.clear()

    # --- task context helpers -------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        return (self.task.context or {}).get(key, default)

    def update(self, **values: Any) -> None:
        self.task.context = {**(self.task.context or {}), **values}

    def pop(self, key: str) -> Any:
        ctx = dict(self.task.context or {})
        v = ctx.pop(key, None)
        self.task.context = ctx
        return v

    @property
    def spec(self) -> dict[str, Any]:
        return self.get("spec") or {}

    async def latest_code(self) -> CodeVersion | None:
        return (
            await self.s.execute(
                select(CodeVersion).where(CodeVersion.task_id == self.task.id).order_by(CodeVersion.version.desc()).limit(1)
            )
        ).scalar_one_or_none()

    async def add_code(self, code: str, source: str, notes: str = "") -> CodeVersion:
        n = (await self.s.execute(select(func.max(CodeVersion.version)).where(CodeVersion.task_id == self.task.id))).scalar()
        cv = CodeVersion(task_id=self.task.id, version=(n or 0) + 1, source=source, code=code, notes=notes)
        self.s.add(cv)
        await self.s.flush()
        return cv

    def system(self) -> dict[str, str]:
        return {"role": "system", "content": prompts.load("system")}


def failure_or_stop(ctx: StageContext, failure: dict[str, Any]) -> Transition:
    ctx.update(last_failure=failure)
    if ctx.task.repair_round >= ctx.svc.settings.max_repair_rounds:
        return Transition(
            "repair",
            "needs_human",
            f"已自动修复 {ctx.task.repair_round} 轮仍未通过，需要人工处理：{failure.get('summary', '')[:300]}",
        )
    return Transition("repair", "queued", failure.get("summary", "")[:500])


# =================================================================== stages
async def stage_spec(ctx: StageContext) -> Transition:
    feedback = ctx.pop("spec_feedback")
    knowledge = await doc_context(
        ctx.svc.kb, ctx.s, ctx.profile, f"{ctx.req.title}\n{ctx.req.description}", ["rule", "case", "doc"], ctx.trace
    )
    user = prompts.render(
        "spec",
        title=ctx.req.title,
        description=ctx.req.description,
        knowledge=knowledge,
        feedback=f"## 用户对上一版规格的意见\n{feedback}\n" if feedback else "",
    )
    spec = await ctx.svc.llm.structured(
        [ctx.system(), {"role": "user", "content": user}], RequirementSpec, purpose="spec", tracer=ctx.trace
    )
    ctx.update(spec=spec.model_dump())
    if ctx.svc.settings.require_spec_approval or spec.open_questions:
        q = "；".join(spec.open_questions)
        return Transition("spec_review", "waiting_human", "请确认需求规格" + (f"，待确认问题：{q}" if q else ""))
    return Transition("plan", "queued")


async def stage_plan(ctx: StageContext) -> Transition:
    q = spec_query(ctx.spec)
    api = await api_context(ctx.svc.kb, ctx.s, ctx.profile, query=q, tracer=ctx.trace)
    cases = await doc_context(ctx.svc.kb, ctx.s, ctx.profile, q, ["case", "code"], ctx.trace, k=3)
    user = prompts.render("plan", spec=dumps(ctx.spec), funclib=funclib_text(), api=api, cases=cases)
    plan = await ctx.svc.llm.structured([ctx.system(), {"role": "user", "content": user}], Plan, purpose="plan", tracer=ctx.trace)
    ctx.update(plan=plan.model_dump())
    return Transition("generate", "queued")


async def stage_generate(ctx: StageContext) -> Transition:
    plan = ctx.get("plan") or {}
    names = [a for st in plan.get("steps", []) for a in st.get("apis", [])]
    q = spec_query(ctx.spec)
    api = await api_context(ctx.svc.kb, ctx.s, ctx.profile, names=names, query=q, tracer=ctx.trace)
    cases = await doc_context(ctx.svc.kb, ctx.s, ctx.profile, q, ["case", "code"], ctx.trace, k=2)
    user = prompts.render(
        "generate", spec=dumps(ctx.spec), plan=dumps(plan), rules=rules_text(), funclib=funclib_text(), api=api, cases=cases
    )
    code, _ = await ctx.svc.llm.code([ctx.system(), {"role": "user", "content": user}], purpose="generate", tracer=ctx.trace)
    await ctx.add_code(code, "generate")
    return Transition("check", "queued")


async def stage_check(ctx: StageContext) -> Transition:
    cv = await ctx.latest_code()
    if cv is None:
        return Transition("generate", "queued")
    api = await ctx.svc.kb.api_model(ctx.s)
    result = check_code(cv.code, api)
    cv.check = result.to_dict()
    await ctx.trace(
        {
            "kind": "check",
            "name": f"static v{cv.version}",
            "ok": result.ok,
            "input": {"version": cv.version},
            "output": result.stats | {"summary": result.summary(15)},
        }
    )
    if not result.ok:
        return failure_or_stop(
            ctx,
            {
                "kind": "static",
                "version": cv.version,
                "summary": result.summary(30),
                "members": _members_in_issues(result.to_dict()),
            },
        )
    if not ctx.get("test_spec"):
        return Transition("testspec", "queued")
    return Transition("execute", "queued")


def _members_in_issues(check: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for i in check.get("issues", []):
        names += re.findall(r"([A-Z][A-Za-z0-9]+\.[A-Z][A-Za-z0-9]+)", i["message"] + " " + i.get("hint", ""))
        m = re.search(r"类型 (\w+) 没有成员", i["message"])
        if m:
            names.append(m.group(1) + ".Item")  # pulls the interface's neighbourhood into context
        names += re.findall(r"相近的成员：(.+)", i.get("hint", ""))
    out: list[str] = []
    for n in names:
        out += [x.strip() for x in n.split("、")]
    return list(dict.fromkeys(out))[:20]


async def stage_repair(ctx: StageContext) -> Transition:
    failure = ctx.get("last_failure") or {}
    if failure.get("kind") != "review":
        ctx.task.repair_round += 1
    cv = await ctx.latest_code()
    if cv is None:
        return Transition("generate", "queued")
    q = failure.get("summary", "")
    api = await api_context(
        ctx.svc.kb,
        ctx.s,
        ctx.profile,
        names=failure.get("members", []),
        query=spec_query(ctx.spec) + "\n" + q[:500],
        tracer=ctx.trace,
    )
    errorfix = await doc_context(ctx.svc.kb, ctx.s, ctx.profile, q[:1000], ["errorfix"], ctx.trace, k=3)
    kind_name = {"static": "静态检查", "runtime": "CATIA 运行测试", "assertion": "自动验证", "review": "人工评审"}.get(
        failure.get("kind", ""), "检查"
    )
    user = prompts.render(
        "repair",
        failure_kind=kind_name,
        spec=dumps(ctx.spec),
        version=cv.version,
        code=cv.code,
        failure=failure.get("detail") or q,
        api=api,
        errorfix=errorfix,
        rules=rules_text(),
    )
    code, text = await ctx.svc.llm.code([ctx.system(), {"role": "user", "content": user}], purpose="repair", tracer=ctx.trace)
    explanation = text.split("```")[0].strip()[:1000]
    await ctx.add_code(code, "repair", notes=json.dumps({"failure": failure, "explanation": explanation}, ensure_ascii=False))
    return Transition("check", "queued", f"第 {ctx.task.repair_round} 轮修复")


async def _tool_help(ctx: StageContext) -> str:
    conn = ctx.svc.hub.for_user(ctx.task.owner_id)
    schemas = {t["name"]: t for t in (conn.mcp.tools if conn and conn.mcp.ready.is_set() else [])}
    rows = []
    for name in SETUP_TOOLS:
        if name in schemas:
            t = schemas[name]
            props = t.get("inputSchema", {}).get("properties", {})
            rows.append(
                f"- {name}：{(t.get('description') or '').splitlines()[0]} 参数：{', '.join(props)}"
                + (f"；示例 {SETUP_TOOL_HELP[name]}" if name in SETUP_TOOL_HELP else "")
            )
        elif not schemas:
            rows.append(f"- {name}" + (f"：{SETUP_TOOL_HELP[name]}" if name in SETUP_TOOL_HELP else ""))
    return "\n".join(rows)


async def stage_testspec(ctx: StageContext) -> Transition:
    cv = await ctx.latest_code()
    feedback = ctx.pop("testspec_feedback")
    user = prompts.render(
        "testspec",
        spec=dumps(ctx.spec),
        code=cv.code if cv else "",
        tools=await _tool_help(ctx),
        feedback=f"## 上一次测试准备失败\n{feedback}\n请修正 setup。" if feedback else "",
    )
    ts = await ctx.svc.llm.structured(
        [ctx.system(), {"role": "user", "content": user}], TestSpec, purpose="testspec", tracer=ctx.trace
    )
    ts.setup = [st for st in ts.setup if st.tool in SETUP_TOOLS]
    if ctx.spec.get("target_document", "part") in ("part", "any") and (not ts.setup or ts.setup[0].tool != "catia_new_part"):
        ts.setup.insert(0, SetupStep(tool="catia_new_part"))
    if not any(a.type == "macro_ok" for a in ts.assertions):
        ts.assertions.insert(0, Assertion(type="macro_ok"))
    ctx.update(test_spec=ts.model_dump(exclude_none=True))
    return Transition("execute", "queued")


async def stage_execute(ctx: StageContext) -> Transition:
    st = ctx.svc.settings
    conn = ctx.svc.hub.for_user(ctx.task.owner_id)
    if conn is None or not conn.mcp.ready.is_set():
        return Transition("execute", "waiting_node", "等待执行节点：请在本机启动 CATIA 和 KBE Bridge")
    cv = await ctx.latest_code()
    ts = TestSpec.model_validate(ctx.get("test_spec"))
    title = ctx.spec.get("title") or ctx.req.title
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_dir = f"{st.run_dir}/task{ctx.task.id}_v{cv.version}_{stamp}"
    macro_path = f"{run_dir}/kbe_test.CATScript"
    started = datetime.now(UTC)
    if conn.lock.locked():
        return Transition("execute", "waiting_node", f"执行节点正在运行任务 {conn.busy_task}，稍后自动重试")
    run: TestRun | None = None
    async with conn.lock:
        conn.busy_task = ctx.task.id
        try:
            mcp = await conn.wait_mcp()
            summary = (
                f"任务 #{ctx.task.id}「{title}」第 {cv.version} 版将在您的 CATIA 中运行自动测试：\n"
                f"- 新建测试零件（{len(ts.setup)} 步准备）\n- 运行宏 {macro_path}\n- 读取结果后保存并关闭测试零件\n"
                "不会修改您已打开的文档。是否允许？"
            )
            if not await conn.consent("KBE 自动测试", summary):
                return Transition("execute", "needs_human", "用户拒绝了本次测试运行；可在任务页面点击重试")
            run = TestRun(task_id=ctx.task.id, code_version_id=cv.id, node_id=conn.node_id, run_dir=run_dir)
            ctx.s.add(run)
            full = assemble(cv.code, title=title, task_id=ctx.task.id, version=cv.version)
            await conn.request("file_put", {"path": macro_path, "text": full, "text_encoding": st.macro_encoding})
            await ctx.trace({"kind": "tool", "name": "file_put", "input": {"path": macro_path, "chars": len(full)}})

            status = await _call(ctx, mcp, "catia_status", {})
            if ts.setup:
                setup = await _call(ctx, mcp, "catia_batch", {"steps": [s.model_dump() for s in ts.setup]}, timeout=300)
                if not setup.get("ok"):
                    attempts = ctx.get("testspec_attempts", 0) + 1
                    ctx.update(testspec_attempts=attempts, testspec_feedback=dumps(setup)[:3000])
                    run.macro = {"setup": setup}
                    if attempts >= 3:
                        return Transition("testspec", "needs_human", "测试模型准备连续失败，请检查测试规格")
                    return Transition("testspec", "queued", "测试模型准备失败，重新生成测试规格")
            macro = await _call(
                ctx,
                mcp,
                "catia_run_macro",
                {
                    "path": macro_path,
                    "function": TEST_ENTRY,
                    "args": ["{log}", arg_text(ts.inputs)],
                    "log_path": f"{run_dir}/run.log",
                },
                timeout=st.macro_timeout_s,
            )
            log = MacroLog.parse(macro.get("log"))
            verifier = Verifier(mcp, macro, log)
            results = [await verifier.check(a) for a in ts.assertions]
            if ts.setup and ts.setup[0].tool in ("catia_new_part", "catia_new_product"):
                ext = "CATPart" if ts.setup[0].tool == "catia_new_part" else "CATProduct"
                try:
                    await _call(ctx, mcp, "catia_save_as", {"path": f"{run_dir}/test_model.{ext}"})
                    await _call(ctx, mcp, "catia_close_document", {})
                except McpError as exc:
                    await ctx.trace({"kind": "error", "name": "cleanup", "ok": False, "output": str(exc)})
        except (NodeError, McpError) as exc:
            if run is not None:
                run.macro = {"error": str(exc)}
            await ctx.trace({"kind": "error", "name": "execute", "ok": False, "output": str(exc)})
            if conn.node_id not in ctx.svc.hub.conns:
                return Transition("execute", "waiting_node", f"执行节点断开：{exc}")
            return Transition("execute", "needs_human", f"执行出错：{exc}")
        finally:
            conn.busy_task = None
    run.macro = {k: v for k, v in macro.items() if k != "log"} | {"catia": status.get("catia")}
    run.log = log.text
    run.assertions = results
    run.ok = all(r["ok"] for r in results)
    run.duration_s = (datetime.now(UTC) - started).total_seconds()
    ctx.update(testspec_attempts=0)
    if run.ok:
        if st.require_review:
            return Transition("review", "waiting_human", "自动测试通过，请评审代码")
        return Transition("publish", "queued")
    failed = [r for r in results if not r["ok"]]
    runtime_error = not macro.get("ok") or log.errors
    detail = {
        "macro_error": macro.get("error"),
        "log_errors": log.errors,
        "last_step": log.steps[-1] if log.steps else None,
        "failed_assertions": failed,
        "results": log.results,
        "log_tail": log.text[-2000:],
    }
    summary = (
        (log.errors[0] if log.errors else macro.get("error"))
        if runtime_error
        else "；".join(f"{r['assertion']['type']}: {r['detail']}" for r in failed)
    )
    return failure_or_stop(
        ctx,
        {
            "kind": "runtime" if runtime_error else "assertion",
            "version": cv.version,
            "summary": str(summary)[:1500],
            "detail": dumps(detail)[:6000],
        },
    )


async def _call(ctx: StageContext, mcp, tool: str, args: dict[str, Any], timeout: float = 120) -> dict[str, Any]:
    t0 = datetime.now(UTC)
    ok, out = True, None
    try:
        out = await mcp.call_tool(tool, args, timeout=timeout)
        return out if isinstance(out, dict) else {"result": out}
    except McpError as exc:
        ok, out = False, str(exc)
        raise
    finally:
        await ctx.trace(
            {
                "kind": "tool",
                "name": tool,
                "ok": ok,
                "input": args,
                "output": out,
                "duration_ms": int((datetime.now(UTC) - t0).total_seconds() * 1000),
            }
        )


async def stage_publish(ctx: StageContext) -> Transition:
    st = ctx.svc.settings
    cv = await ctx.latest_code()
    title = ctx.spec.get("title") or ctx.req.title
    name = module_name(title, f"KBE_Tool_{ctx.req.id}")
    n = (
        await ctx.s.execute(select(func.count()).select_from(ToolRelease).where(ToolRelease.requirement_id == ctx.req.id))
    ).scalar_one()
    version = n + 1
    readme = _readme(ctx, title, version)
    files = deliverables(name, title, cv.code, readme, ctx.task.id, cv.version)
    rel_dir = Path(st.data_dir) / "releases" / f"req{ctx.req.id}" / f"v{version}"
    rel_dir.mkdir(parents=True, exist_ok=True)
    stored = {}
    for fname, content in files.items():
        (rel_dir / fname).write_text(content, encoding="utf-8-sig" if not fname.endswith(".md") else "utf-8")
        stored[fname] = str(rel_dir / fname)
    if ctx.get("test_spec"):
        (rel_dir / "test_spec.json").write_text(dumps(ctx.get("test_spec")), encoding="utf-8")
        stored["test_spec.json"] = str(rel_dir / "test_spec.json")
    release = ToolRelease(
        requirement_id=ctx.req.id,
        task_id=ctx.task.id,
        code_version_id=cv.id,
        name=name,
        version=version,
        files=stored,
        released_by=ctx.task.owner_id,
    )
    ctx.s.add(release)
    await _learn(ctx, cv, title)
    return Transition("done", "done", f"已发布 {name} v{version}")


def _readme(ctx: StageContext, title: str, version: int) -> str:
    spec = ctx.spec
    lines = [f"# {title}（v{version}）", "", spec.get("summary", ""), "", "## 输入参数", ""]
    lines += [
        f"- `{p['name']}`（{p['type']}）：{p.get('description', '')}，默认 {p.get('default')}" for p in spec.get("inputs", [])
    ]
    lines += ["", "## 前提条件", ""] + [f"- {x}" for x in spec.get("preconditions", [])]
    lines += ["", "## 功能", ""] + [f"{i}. {x}" for i, x in enumerate(spec.get("behaviour", []), 1)]
    lines += [
        "",
        "## 使用方法",
        "",
        "- CATScript：在 CATIA 中 工具 → 宏 → 宏，选择 .CATScript 文件运行 `CATMain`。",
        "- VBA：在 VBA 编辑器中导入 .bas 模块，运行 `CATMain`。",
        "",
        f"由 KBE 平台生成：需求 #{ctx.req.id}，任务 #{ctx.task.id}。",
    ]
    return "\n".join(lines) + "\n"


async def _learn(ctx: StageContext, cv: CodeVersion, title: str) -> None:
    """Continuous improvement without training: successful cases and repair experience go back into RAG."""
    kb = ctx.svc.kb
    case = (
        f"需求：{ctx.req.title}\n{ctx.req.description}\n\n规格摘要：{ctx.spec.get('summary', '')}\n"
        f"功能：{'；'.join(ctx.spec.get('behaviour', []))}\n\n```vba\n{cv.code}\n```"
    )
    await kb.add_document(
        ctx.s,
        kind="case",
        title=f"案例：{title}",
        content="",
        source=f"task:{ctx.task.id}",
        origin="auto",
        meta={"task_id": ctx.task.id, "requirement_id": ctx.req.id},
        chunks=[case[:6000]],
    )
    versions = (
        (
            await ctx.s.execute(
                select(CodeVersion)
                .where(CodeVersion.task_id == ctx.task.id, CodeVersion.source == "repair")
                .order_by(CodeVersion.version)
            )
        )
        .scalars()
        .all()
    )
    for v in versions:
        try:
            notes = json.loads(v.notes or "{}")
        except json.JSONDecodeError:
            continue
        failure = notes.get("failure", {})
        if failure.get("kind") == "review":
            continue
        text = (
            f"错误类型：{failure.get('kind')}\n错误：{failure.get('summary', '')[:800]}\n"
            f"原因与修复：{notes.get('explanation', '')[:800]}"
        )
        await kb.add_document(
            ctx.s,
            kind="errorfix",
            title=f"修复经验：{failure.get('summary', '')[:60]}",
            content="",
            source=f"task:{ctx.task.id}:v{v.version}",
            origin="auto",
            chunks=[text],
        )


STAGES = {
    "spec": stage_spec,
    "plan": stage_plan,
    "generate": stage_generate,
    "check": stage_check,
    "repair": stage_repair,
    "testspec": stage_testspec,
    "execute": stage_execute,
    "publish": stage_publish,
}
HUMAN_STAGES = {"spec_review", "review"}
