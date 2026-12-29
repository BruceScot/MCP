"""Pipeline stages. Each stage does one small job, persists its artefact and returns the next state.

spec -> [spec_review] -> plan -> generate -> check -> testspec -> execute -> [review] -> publish -> done
                                               ^        |                   |
                                               +-repair-+-------------------+   (no round limit; stops on no progress)

Target languages (codecheck/languages.py):
  script (CATScript / VBA)  check = platform static checker;            run = catia_run_macro
  dotnet (C# / VB.NET)      check = lint + compiler on the user's node;  run = catia_run_program
  java   (Teamcenter SOA)   check = lint + javac on a Teamcenter node;   run = tc_run_program

The technology stack (stacks.py) follows from the language: it picks the node, the prompt overlay, the knowledge
slice and the MCP tools. CATIA tests build a fresh test model first; Teamcenter tests run against the test server
and delete the objects the program reports as created afterwards.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kbe_platform.interface import (
    McpClient,
    McpError,
    NodeConnection,
    NodeError,
    Services,
    ToolCallError,
    load_catalog,
    source_dir,
)
from kbe_platform.interface import describe as describe_tool
from kbe_shared import progress
from kbe_shared.llm import agent as llm_agent
from kbe_shared.llm.gateway import LLMError
from kbe_shared.models import (
    CapabilityRequest,
    CodeVersion,
    GeneratedTool,
    KnowledgeDoc,
    Notification,
    Requirement,
    Task,
    TestRun,
    ToolRelease,
)
from kbe_shared.stacks import get_stack
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import capabilities, prompts, runtime_ai, toolgen
from ..codecheck import check_code, dotnet_build, pyauto
from ..codecheck.checker import CheckResult, Issue
from ..codecheck.languages import Language, get_language
from ..codecheck.pycom import unknown_members
from ..codecheck.runtime import TEST_ENTRY, arg_text, assemble, deliverables, module_name
from ..kb import modules as catalog_modules
from ..kb import recipe_refs, recipes
from ..kb.recipes import RECIPE_LANGS
from ..kb.service import RETRIEVABLE, Hit, doc_authority, stack_clause
from . import agents, designer_test, harness, spec_versions, testcheck
from .code_review import ApproachInfeasible, review_code
from .context import (
    api_context,
    doc_context,
    dumps,
    expand_query,
    format_hits,
    repair_queries,
    requirement_items,
    spec_query,
    trace_hits,
)
from .failures import (
    Blocker,
    _signature,
    interactive_blocker,
    library_blocker,
    library_error,
    no_progress,
    run_blocker,
    transient,
)
from .investigate import investigate
from .names import code_names, mismatches, referenced
from .schemas import (
    Approach,
    ApproachCheck,
    ApproachProblem,
    Assertion,
    ManualCheck,
    Plan,
    RequirementSpec,
    SetupStep,
    TestSpec,
    question_text,
)
from .task_chat import guidance_prompt
from .verify import MacroLog, Verifier, snapshot

# Repairs that go nowhere are often about members the bundled sample API library does not describe.
API_SAMPLE_NOTE = (
    "。注意：当前知识库中的 CATIA API 库是内置样例（只有少量接口），修复时查不到正确的成员；"
    "请按 docs/KB_GUIDE.md 用 kbe-admin export-typelib / import-api 导入 R34 类型库后再重试"
)
MCP_NO_SOURCE = "平台找不到 catia-mcp 源码：请设置 KBE_CATIA_MCP_SRC（含 src/catia_mcp 的目录）"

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
    "catia_sketch_project",
    "catia_gsd_point_on_curve",
    "catia_gsd_line_pt_dir",
    "catia_gsd_plane_angle",
    "catia_gsd_plane_normal",
    "catia_gsd_circle",
    "catia_gsd_project",
    "catia_gsd_intersection",
    "catia_gsd_revolve",
    "catia_gsd_offset",
    "catia_gsd_sweep",
    "catia_gsd_loft",
    "catia_gsd_join",
    "catia_gsd_fill",
    "catia_gsd_split",
    "catia_create_parameter",
    "catia_set_parameter",
    "catia_create_formula",
    "catia_rename",
    "catia_update",
    "catia_add_new_part",
    "catia_edit_component",
    "catia_set_position",
]
SETUP_TOOL_HELP = {
    "catia_new_part": "新建零件（无参数）",
    "catia_new_product": '新建产品（装配） {"part_number": "TestAsm"}',
    "catia_add_new_part": '在产品中加入新零件，之后的零件工具建在它里面 {"part_number": "Part1"}',
    "catia_edit_component": '回到产品中的另一个零件建模 {"instance": "Part1.1"}',
    "catia_set_position": '摆放零件 {"instance": "Part2.1", "origin": [15, 0, 0]}',
    "catia_new_geometrical_set": '新建几何集 {"name": "Inputs"}',
    "catia_create_sketch": (
        '在平面上画草图 {"support": "xy", "name": "Sk", "elements": '
        '[{"type": "rectangle", "x": 0, "y": 0, "width": 80, "height": 50, "centered": true}]}；'
        'elements 中的其他图形：圆 {"type": "circle", "cx": 0, "cy": 0, "r": 10}，'
        '直线 {"type": "line", "x1": 0, "y1": 0, "x2": 10, "y2": 0}，点 {"type": "point", "x": 0, "y": 0}'
    ),
    "catia_pad": '凸台 {"sketch": "Sk", "length": 20, "name": "Base"}',
    "catia_gsd_point": '坐标点 {"x": 0, "y": 0, "z": 0, "geo_set": "Inputs", "name": "P1"}',
    "catia_gsd_line": '两点直线 {"start": "P1", "end": "P2", "geo_set": "Inputs", "name": "L1"}',
    "catia_gsd_circle": '圆 {"center": "P1", "support": "yz", "radius": 5, "geo_set": "Inputs", "name": "C1"}',
    "catia_gsd_sweep": '扫掠曲面 {"profile": "C1", "guide": "L1", "geo_set": "Inputs", "name": "Tube"}',
    "catia_create_parameter": '新建参数 {"name": "Length", "kind": "length", "value": 20}',
}
MAX_EXECUTE_INTERRUPTIONS = 3
FAILURE_NAMES = {
    "static": "静态检查",
    "compile": "编译",
    "runtime": "运行测试",
    "assertion": "自动验证",
    "review": "人工评审",
    "designer": "设计师测试",
    "optimize": "优化要求",
}


@dataclass
class Transition:
    stage: str
    status: str  # queued | waiting_human | waiting_node | needs_human | done | failed
    message: str = ""


def _recipe_hit(d: KnowledgeDoc) -> Hit:
    """A recipe taken without a search."""
    return Hit(0, d.id, "recipe", d.title, "", 1.0, authority=doc_authority(d), origin=d.origin, language=d.language)


class StageContext:
    def __init__(self, svc: Services, s: AsyncSession, task: Task, req: Requirement):
        self.svc = svc
        self.s = s
        self.task = task
        self.req = req
        self.stage = task.stage
        self.profile = svc.llm.profile
        self.lang: Language = get_language(req.language)
        self.stack = get_stack(self.lang.stack)
        self.events: list[dict[str, Any]] = []  # flushed by the engine in the stage's own transaction
        self.cards = ""  # module cards of the chosen approach (load_modules)
        self.code_kbe: list[str] = []  # Kbe.* functions the latest code calls (load_modules)

    @property
    def modules(self) -> list[str]:
        """CATIA modules of the chosen approach (empty before 选型, and for other stacks)."""
        if self.stack.key != "catia" or self.lang.is_mcp or self.stage in ("spec", "approach"):
            return []  # the approach stage chooses afresh: no bias from an earlier choice
        catalogue = self.lang.toolkit.helpers() if self.lang.is_dotnet else {}
        keys = catalog_modules.from_approach(self.task.context or {}, catalogue)
        if not keys:
            return []
        # modules the requirement names keep their full function entries even when the route left them out
        # (production work is mostly in assemblies: "装配" / "组件" / "干涉" must still reach assembly functions)
        named = catalog_modules.match([self.req.title or "", self.req.description or ""])
        return [k for k in catalog_modules.MODULES if k in keys or k in named]

    async def load_modules(self) -> None:
        """The cards of the chosen modules (the designer may have edited them in the knowledge base)."""
        self.cards = await self.svc.kb.module_cards(self.s, self.modules)
        cv = await self.latest_code() if self.modules else None
        if cv is not None:  # review / repair: functions the code already uses keep their full entries
            self.code_kbe = sorted(set(re.findall(r"\bKbe\.(\w+)", cv.code or "")))

    async def trace(self, ev: dict[str, Any]) -> None:
        self.events.append(ev)

    def flush_events(self) -> None:
        from kbe_platform.interface import clip_event
        from kbe_shared.models import TraceEvent

        for ev in self.events:
            self.s.add(TraceEvent(task_id=self.task.id, stage=self.stage, **clip_event(ev)))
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

    def node(self) -> NodeConnection | None:
        return self.svc.hub.for_user(self.task.owner_id, self.stack.key)

    def server_compiler(self) -> dotnet_build.Compiler | None:
        """C# / VB.NET are compiled on the server when it has a compiler (the source never reaches the PC)."""
        if not self.lang.is_dotnet:
            return None
        c = dotnet_build.discover(self.svc.settings.dotnet_compiler)
        return c if c and c.can(self.lang.key) else None

    def build_caps(self) -> dict[str, Any]:
        """What the compiler for this language family can do: the server's, else the node's (hello info 'dotnet' / 'java')."""
        if self.server_compiler():
            return {self.lang.key: True, "compiler": "server", "csharp_version": "5", "interop": False}
        conn = self.node()
        return ((conn.hello.get("info") or {}).get(self.lang.family) or {}) if conn else {}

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
        # the designer's instructions from discussions of earlier stops reach every later stage
        system = prompts.load("system", self.stack.key, self.lang.key)
        context = self.task.context or {}
        return {
            "role": "system",
            "content": system
            + manual_ops_prompt(context)
            + approach_prompt(context)
            + module_cards_prompt(self.cards)
            + guidance_prompt(context),
        }

    def lang_values(self) -> dict[str, Any]:
        values = {
            "lang_name": self.lang.label,
            "fence": self.lang.fence,
            "contract": self.lang.contract,
            "funclib": self.lang.funclib(self.modules, self.code_kbe),
            "rules": self.lang.rules(self.build_caps()),
        }
        if self.lang.is_mcp:  # what the model learns about catia-mcp, read from its source
            src = source_dir(self.svc.settings)
            if src is None:
                raise RuntimeError(MCP_NO_SOURCE)
            conv = toolgen.conventions(src)
            values["rules"] = values["rules"].replace("{toolsets}", conv["toolsets"])
            existing = toolgen.existing_tools(src, skip=[self.mcp_module()])
            values |= {
                "internal_api": conv["api"],
                "types": conv["types"],
                "example": conv["example"],
                "existing": "\n".join(f"- {n}（{d}）" for n, d in sorted(existing.items())),
            }
        return values

    def mcp_module(self) -> str:
        """The catia-mcp module a catia-mcp tool task writes (fixed per requirement)."""
        return f"gen_req{self.req.id}"

    async def docs(self, query: str, kinds: list[str], k: int | None = None) -> str:
        """Retrieved documents of this task's language and stack (recorded as knowledge this task used)."""
        hits: list = []
        text = await doc_context(
            self.svc.kb,
            self.s,
            self.profile,
            query,
            kinds,
            self.trace,
            k=k,
            language=self.lang.key,
            stack=self.stack.key,
            hits_out=hits,
            modules=self.modules,
        )
        await self.cite(hits)
        return text

    async def cases(self, query: str, k: int, recipes: bool = True) -> str:
        """Cases and code of this language (k of them; 0 = none); with 'recipes', C# / Python programs also get
        operation recipes for the query (stages that show recipes on their own call recipes() instead)."""
        cases = await self.docs(query, ["case", "code"], k=k) if k else "（无）"
        if not recipes:
            return cases
        recipes = await self.recipes(query, by_step=False)
        if recipes == "（无）":
            return cases
        return recipes if cases == "（无）" else f"{recipes}\n\n{cases}"

    async def recipes(self, query: str, by_step: bool = True) -> str:
        """Operation recipes for C# / Python programs: the best one for each numbered step of the requirement
        (a recipe matches one step; against the whole multi-step text it loses its place to the others), then the
        best for the whole query, up to rag_recipe_k documents (more when the steps found more). The recipes the
        requirement names always come along, first and on top of that number (designer 12-27). A reference program
        of a recipe gets that recipe only: its requirement holds the recipe's text, which finds the others too."""
        tools = await self.tool_references()
        rk = self.svc.settings.rag_recipe_k
        if self.lang.key not in RECIPE_LANGS or rk <= 0:
            return tools or "（无）"
        own = await self.s.get(KnowledgeDoc, (self.get("recipe_ref") or {}).get("doc_id") or 0)
        if own is not None and own.kind == "recipe":
            return await self._recipe_text([_recipe_hit(own)], tools)
        named = await self.named_recipes()
        found: list = []
        for item in requirement_items(self.req.description or "") if by_step else []:
            await doc_context(self.svc.kb, self.s, self.profile, item, ["recipe"], self.trace, k=1,
                              language=self.lang.key, stack=self.stack.key, hits_out=found, modules=self.modules)  # fmt: skip
        step_docs = list(dict.fromkeys(h.doc_id for h in found))
        whole: list = []
        # the search counts chunks and a recipe has several: with k=rk two recipes took all places (tasks 74 - 76)
        # (3 per recipe: every candidate goes through the rerank model)
        await doc_context(self.svc.kb, self.s, self.profile, query, ["recipe"], self.trace, k=rk * 3,
                          language=self.lang.key, stack=self.stack.key, hits_out=whole, modules=self.modules)  # fmt: skip
        first = [h.doc_id for h in named]
        step_docs = [d for d in step_docs if d not in first]
        docs = step_docs + [d for d in dict.fromkeys(h.doc_id for h in whole) if d not in step_docs and d not in first]
        docs = first + docs[: max(rk, len(step_docs))]
        keep = set(docs)
        hits = named + [h for h in found + whole if h.doc_id in keep]
        return await self._recipe_text(hits, tools)

    async def _recipe_text(self, hits: list[Hit], tools: str) -> str:
        """The recipes whole, their reference programs and the tools to reuse, as one prompt section."""
        await self.cite(hits)
        text = await format_hits(self.svc.kb, self.s, self.profile, hits)
        refs = await self.recipe_references(list(dict.fromkeys(h.doc_id for h in hits)))
        parts = [p for p in ("" if text == "（无）" else text, refs, tools) if p]
        return "\n\n".join(parts) or "（无）"

    async def named_recipes(self) -> list[Hit]:
        """The recipes whose title the requirement contains, in the order it names them (《title》 or the plain
        title; without the '配方：' in front and the '（教材）' behind). Titles under 4 characters only as 《title》."""
        text = f"{self.req.title or ''}\n{self.req.description or ''}"
        where = [KnowledgeDoc.kind == "recipe", RETRIEVABLE, stack_clause(self.stack.key)]
        docs = (await self.s.execute(select(KnowledgeDoc).where(*where).order_by(KnowledgeDoc.id))).scalars().all()
        at: dict[str, tuple[int, KnowledgeDoc]] = {}
        for d in docs:
            title = re.sub(r"^配方[：:]\s*|（教材）\s*$", "", d.title).strip()
            pos = text.find(title if len(title) >= 4 else f"《{title}》")
            if title and pos >= 0 and (title not in at or doc_authority(d) > doc_authority(at[title][1])):
                at[title] = (pos, d)
        rows = [d for _, d in sorted(at.values(), key=lambda x: x[0])]
        hits = [_recipe_hit(d) for d in rows]
        if hits:
            await self.trace({"kind": "rag", "name": "recipe", "input": {"named": True}, "output": trace_hits(hits)})
        return hits

    async def tool_references(self) -> str:
        """Published tools the designer asked to reuse (designer 12-23): chosen at submission, or named in the
        requirement (《name》 or the plain name). Their current release's program: whole for generate / repair
        (the first MAX_FULL of this language), the library calls in order otherwise."""
        rows = (await self.s.execute(select(ToolRelease).order_by(ToolRelease.id))).scalars().all()
        newest: dict[int, ToolRelease] = {}
        for r in rows:
            if r.requirement_id != self.req.id:
                newest[r.requirement_id] = r
        if not newest:
            return ""
        text = self.req.description or ""
        wanted = [i for i in self.get("ref_tools") or [] if i in newest]
        wanted += [i for i, r in newest.items() if i not in wanted and len(r.name) >= 2 and r.name in text]
        out, full_left = [], recipe_refs.MAX_FULL if self.task.stage in recipe_refs.FULL_STAGES else 0
        for rid in wanted[:5]:
            req = await self.s.get(Requirement, rid)
            rel = await self.s.get(ToolRelease, req.current_release_id) if req and req.current_release_id else None
            rel = rel or newest[rid]
            cv = await self.s.get(CodeVersion, rel.code_version_id)
            if cv is None:
                continue
            same = req is not None and req.language == self.lang.key
            lang = req.language if req else ""
            out.append(recipe_refs.tool_section(rel.name, rel.version, lang, cv.code, same and full_left > 0))
            full_left -= same
        return "\n\n".join(out)

    async def recipe_references(self, doc_ids: list[int]) -> str:
        """The reference programs of these recipes (designer 12-23): whole for generate / repair (the first
        MAX_FULL), their library calls in order for the other stages."""
        out, full_left = [], recipe_refs.MAX_FULL if self.task.stage in recipe_refs.FULL_STAGES else 0
        for doc_id in doc_ids:
            doc = await self.s.get(KnowledgeDoc, doc_id)
            if doc is None or doc.kind != "recipe":
                continue
            ref = recipe_refs.load(self.svc.settings, doc, await self.svc.kb.document_text(self.s, doc_id), self.lang.key)
            if ref is None:
                continue
            out.append(recipe_refs.section(doc.title, ref, full_left > 0))
            full_left -= 1
        return "\n\n".join(out)

    async def cite(self, hits: list) -> None:
        """Record which knowledge this task used, in which stages (shown on the task page); a document's citation
        count (knowledge base) goes up once per task, the first time a task retrieves it."""
        hits = [h for h in hits if h.source == "kb"]  # company RAG results have no document here
        if not hits:
            return
        ctx = self.task.context or {}
        used = dict(ctx.get("knowledge_used") or ctx.get("recipes_used") or {})
        stage = self.stage
        for h in hits:
            key = str(h.doc_id)
            entry = dict(used.get(key) or {"doc_id": h.doc_id, "kind": h.kind, "title": h.title, "stages": []})
            doc = await self.s.get(KnowledgeDoc, h.doc_id)
            if doc is not None:
                if key not in used:
                    doc.ref_count = (doc.ref_count or 0) + 1
                entry["ref_count"] = doc.ref_count  # citations in the knowledge base so far, this task included
                entry["kind"] = doc.kind
            if stage not in entry["stages"]:
                entry["stages"] = [*entry["stages"], stage]
            used[key] = entry
        self.update(knowledge_used=used)

    async def apis(self, names: list[str], query: str) -> str:
        """API members by name plus semantic API search, for this task's stack."""
        hits: list = []
        text = await api_context(
            self.svc.kb,
            self.s,
            self.profile,
            names=names,
            query=query,
            tracer=self.trace,
            stack=self.stack.key,
            hits_out=hits,
            modules=self.modules,
        )
        await self.cite(hits)
        return text

    async def rag_terms(self) -> dict[str, list[str]]:
        """Search terms from the chat model (once per task) when there is no embedding model to bridge
        Chinese requirements and English API documentation."""
        mode = self.svc.settings.rag_query_expansion
        if mode == "off" or (mode == "auto" and self.svc.kb.embedder.enabled):
            return {"keywords": [], "apis": []}
        cached = self.get("rag_terms")
        if cached is None:
            try:
                exp = await expand_query(self.svc.llm, f"{self.req.title}\n{self.req.description}", self.trace)
                cached = exp.model_dump()
            except Exception as exc:  # noqa: BLE001 - retrieval still works without it
                await self.trace({"kind": "error", "name": "expand", "ok": False, "output": str(exc)})
                cached = {"keywords": [], "apis": []}
            self.update(rag_terms=cached)
        return cached

    async def query(self, base: str) -> tuple[str, list[str]]:
        terms = await self.rag_terms()
        extra = " ".join(terms.get("keywords", []))
        return (f"{base}\n{extra}" if extra else base), list(terms.get("apis", []))


async def stop_with(ctx: StageContext, stage: str, blocker: Blocker, status: str = "needs_human") -> Transition:
    """Stop automatic processing with a reason the designer can act on (kept in the context for the page)."""
    if blocker.category == "no_progress" and ctx.stack.key == "catia" and not (await ctx.svc.kb.api_model(ctx.s)).complete:
        blocker = Blocker(blocker.category, blocker.reason, blocker.advice + API_SAMPLE_NOTE)
    ctx.update(blocker=blocker.to_dict() | {"stage": stage})
    harness.record(ctx.task, ctx.stage, "action", f"停止自动处理：{blocker.reason}", blocker.advice)
    await ctx.trace({"kind": "info", "name": "blocked", "ok": False, "output": blocker.to_dict()})
    return Transition(stage, status, blocker.message())


async def stop_for_capability(
    ctx: StageContext, stage: str, needs: list[tuple[str, str]], reason: str, details: dict[str, Any] | None = None
) -> Transition:
    """catia-mcp lacks something the task needs: file request(s) to the administrators and stop until published
    (the task goes on by itself then, see capabilities.resume_tasks)."""
    ids = []
    for title, description in needs:
        req = await capabilities.file_request(
            ctx.s,
            title=title,
            description=description,
            source="workflow",
            user_id=ctx.task.owner_id,
            task_id=ctx.task.id,
            details={"stage": stage, "requirement": ctx.req.title, "reason": reason, **(details or {})},
        )
        ids.append(req.id)
    refs = "、".join(f"#{i}" for i in ids)
    blocker = Blocker(
        "capability",
        reason,
        f"已向管理员提交 {ctx.stack.app} 能力需求 {refs}；管理员发布新功能后任务自动继续，并在平台内通知你",
    )
    tr = await stop_with(ctx, stage, blocker)
    ctx.update(blocker=ctx.get("blocker") | {"requests": ids})
    return tr


async def failure_or_stop(ctx: StageContext, failure: dict[str, Any], repaired: bool = False) -> Transition:
    """Send a failure to repair, unless rounds are used up or the last repair made no progress."""
    previous = ctx.get("last_failure")
    ctx.update(last_failure=failure)
    harness.record(
        ctx.task,
        ctx.stage,
        "problem",
        f"{FAILURE_NAMES.get(failure.get('kind', ''), '检查')}未通过"
        + (f"（第 {failure['version']} 版）" if failure.get("version") is not None else "")
        + f"：{str(failure.get('summary', ''))[:150]}",
        str(failure.get("detail") or failure.get("summary") or ""),
    )
    if failure.get("version") is not None:
        harness.record_score(ctx, failure["version"], failure)
    lib = library_error(failure) if failure.get("version") is not None else ""
    if lib:  # the same failure inside the function library in two versions: repairing the code cannot fix it
        seen = ctx.get("library_errors") or {}
        versions = sorted({*seen.get(lib, []), failure["version"]})
        ctx.update(library_errors=seen | {lib: versions})
        if len(versions) >= 2:
            return await stop_with(ctx, "repair", library_blocker(lib, versions))
    if repaired and failure.get("version") is not None:
        blocker = no_progress(previous, failure, failure["version"])
        if blocker:
            return await stop_with(ctx, "repair", blocker)
    return Transition("repair", "queued", failure.get("summary", "")[:500])


# =================================================================== spec / plan / generate
# =================================================================== approach (选型)
APPROACH_KEYS = ("approach", "approach_choice", "approach_chat", "manual_ops")


def approach_prompt(context: dict[str, Any]) -> str:
    """The chosen route reaches every later stage (plan, code, test, repair) through the system prompt."""
    a, choice = context.get("approach"), context.get("approach_choice")
    if not a or not choice:
        return ""
    opt = next((o for o in a.get("options") or [] if o.get("key") == choice.get("key")), None)
    if opt is None:
        return ""
    lines = [f"方案 {opt['key']}：{opt['title']}", f"做法：{opt.get('how', '')}"]
    if opt.get("modules"):
        lines.append("CATIA 模块：" + "、".join(opt["modules"]))
    if opt.get("tools"):
        lines.append("使用：" + "、".join(opt["tools"]))
    if opt.get("risks"):
        lines.append("需要确认：" + "；".join(opt["risks"]))
    if choice.get("note"):
        lines.append(f"设计师补充：{choice['note']}")
    # what the designer said in the selection discussion (answers to the questions) also binds the later stages
    said = [m["text"] for m in context.get("approach_chat") or [] if m.get("role") == "designer" and m.get("text")]
    if said:
        lines.append("设计师在选型讨论中的回答和要求：" + "；".join(said))
    open_q = [
        question_text(q)
        for q in a.get("questions") or []
        if isinstance(q, str) or not q.get("options") or opt["key"] in q["options"]
    ]
    if open_q:
        lines.append("选型时提出的问题（以设计师的回答为准；没回答的按合理假设实现，并在结果中说明假设）：" + "；".join(open_q))
    test_how = opt.get("test_how") or a.get("test_how")
    if test_how:  # the overall test_how is written for the recommended option
        other = not opt.get("test_how") and opt["key"] != a.get("recommended")
        tools = f"（核对用 {'、'.join(a['verify_tools'])}）" if a.get("verify_tools") else ""
        note = f"（按推荐方案 {a.get('recommended')} 写的，测试设计要按所选方案 {opt['key']} 调整）" if other else ""
        lines.append(f"测试做法：{test_how}{tools}{note}")
    return "\n\n## 已确定的实现方案（选型结论：按它实现和测试，修复时也不要换路线）\n" + "\n".join(lines)


def module_cards_prompt(cards: str) -> str:
    """Cards of the modules the approach chose: what each module can do, where to enter, the known pitfalls."""
    if not cards:
        return ""
    return (
        "\n\n## 所选方案用到的 CATIA 模块（模块卡片：先在这些模块里找做法；卡片中的函数和接口以函数库、API 资料为准）\n" + cards
    )


def manual_ops_prompt(context: dict[str, Any]) -> str:
    """How a designer would do it by hand in CATIA (asked before 选型; the designer may correct it): the workbench,
    the commands and what each dialog needs tell plan and code which objects and geometry the API calls need."""
    text = ((context.get("manual_ops") or {}).get("text") or "").strip()
    if not text:
        return ""
    by = "设计师修改过" if (context.get("manual_ops") or {}).get("by") else "模型知识，未验证"
    return (
        f"\n\n## 手动操作参考（{by}：用来理解在 CATIA 中怎样操作、要准备哪些几何；"
        "对象名、方法名和参数以 KBE 函数库和 API 资料为准）\n" + text
    )


async def ensure_manual_ops(ctx: StageContext) -> None:
    """Ask once per spec how the task is done by hand (kept when the designer discusses or chooses again); only when
    switched on at submission."""
    if ctx.get("manual_ops") is not None or not ctx.get("manual_ops_on"):
        return
    user = prompts.render("manual_ops", stack=ctx.stack.key, lang=ctx.lang.key, spec=dumps(ctx.spec))
    try:
        msg = await ctx.svc.llm.chat([ctx.system(), {"role": "user", "content": user}], purpose="manual_ops", tracer=ctx.trace)
    except LLMError as exc:  # a help, not a gate
        harness.record(ctx.task, ctx.stage, "problem", "没有得到手动操作参考，继续选型", str(exc)[:500])
        return
    text = (msg.get("content") or "").strip()[:6000]
    ctx.update(manual_ops={"text": text, "by": ""})
    harness.record(ctx.task, ctx.stage, "think", "手动操作参考（模型知识，未验证）", text)


def approach_apis(context: dict[str, Any]) -> list[str]:
    """CATIA API members the chosen route names, so that plan and code see their documentation."""
    a, choice = context.get("approach") or {}, context.get("approach_choice") or {}
    opt = next((o for o in a.get("options") or [] if o.get("key") == choice.get("key")), None)
    return [x for x in (opt or {}).get("tools") or [] if "." in x and not x.startswith("Kbe.")]


def _approach_chat(context: dict[str, Any]) -> str:
    chat = context.get("approach_chat") or []
    in_chat = {m.get("text") for m in chat if m.get("role") == "review"}
    earlier = [r for r in context.get("approach_reviews") or [] if r.get("text") not in in_chat]
    head = ""
    if earlier:
        head = "\n## 以前的代码复查结论（规格修改前作出的；判断在当前规格下是否仍然成立）\n" + "\n".join(
            f"- 方案“{r['title']}”不可行：{r['text']}" for r in earlier
        )
        head += "\n"
    if not chat:
        return head
    rows = []
    for m in chat:
        if m.get("role") == "designer":
            rows.append(f"设计师：{m['text']}")
        elif m.get("role") == "review":
            rows.append(f"代码复查认为方案 {m.get('key', '')} 不可行：{m['text']}")
        else:
            a = m.get("approach") or {}
            opts = "；".join(f"{o['key']}. {o['title']}" for o in a.get("options") or [])
            asked = "；".join(question_text(q) for q in a.get("questions") or [])
            asked = f"，提出的问题：{asked}" if asked else ""
            rows.append(f"你上一轮的选项：{opts}（推荐 {a.get('recommended', '')}）{asked}")
    return head + "\n## 之前的选型讨论（按设计师的回答修订）\n" + "\n".join(rows) + "\n"


async def back_to_approach(ctx: StageContext, reason: str) -> Transition:
    """The code review found the chosen route cannot work (instead of switching routes itself, task 13): the
    designer chooses again, with the reason in the approach discussion."""
    key = (ctx.get("approach_choice") or {}).get("key", "")
    if not ctx.get("approach"):  # no 选型 for this language: the designer decides in the chat
        return await stop_with(
            ctx,
            ctx.stage,
            Blocker("approach", f"代码复查认为当前实现方案不可行：{reason[:300]}", "请在对话中说明怎样实现后点“重试”"),
        )
    ctx.update(approach_chat=[*(ctx.get("approach_chat") or []), {"role": "review", "key": key, "text": reason}])
    # kept when the pipeline restarts from the spec (task 26: route C, judged infeasible, was chosen again)
    opt = next((o for o in (ctx.get("approach") or {}).get("options") or [] if o.get("key") == key), {})
    reviews = [*(ctx.get("approach_reviews") or []), {"title": opt.get("title", key), "text": reason[:1500]}]
    ctx.update(approach_reviews=reviews[-5:])
    return await stop_with(
        ctx,
        "approach",
        Blocker(
            "approach",
            f"代码复查认为所选方案 {key} 不可行：{reason[:300]}",
            "请重新选择方案；如果这个方案可以实现，在选型讨论中说明做法（例如函数库还缺什么），平台会按你的说明修订",
        ),
        status="waiting_human",
    )


def _library(ctx: StageContext) -> dict[str, Any]:
    """The function library of the task's language (empty for languages without one)."""
    if ctx.lang.family == "python":
        return pyauto.helpers()
    return ctx.lang.toolkit.helpers() if ctx.lang.is_compiled else {}


async def _approach_misuses(ctx: StageContext, a: Approach) -> list[ApproachProblem]:
    """The approach sees only the names of the library functions. Its options are checked once against the
    signatures and descriptions of the functions they use: a function whose parameters do not fit the use."""
    lib = _library(ctx)
    used = {n for o in a.options for n in re.findall(r"\bKbe\.(\w+)", f"{o.how} {' '.join(o.tools)}")}
    names = sorted(n for n in used if n in lib and lib[n]["params"] is not None and n.lower() not in _PLUMBING)
    if not names:
        return []
    functions = "\n".join(f"- `Kbe.{n}({', '.join(lib[n]['params'])})` → {lib[n]['returns']}：{lib[n]['doc']}" for n in names)
    options = "\n\n".join(f"选项 {o.key}：{o.title}\n做法：{o.how}" for o in a.options)
    user = prompts.render("approach_check", spec=dumps(ctx.spec), options=options, functions=functions)
    check = await ctx.svc.llm.structured(
        [ctx.system(), {"role": "user", "content": user}], ApproachCheck, purpose="approach_check", tracer=ctx.trace
    )
    keys = {o.key for o in a.options}
    return [p for p in check.problems if p.function and p.option in keys]


async def stage_approach(ctx: StageContext) -> Transition:
    """Choose how to build it before planning: Automation code on CATIA only. Stops for the designer only when
    there is a real choice or an open question (or the designer is already discussing it)."""
    if ctx.stack.key != "catia" or ctx.lang.is_mcp:
        return Transition("plan", "queued")
    manual = ctx.get("approach_mode", "auto") == "manual"  # manual: always lay out modules and tools for the designer
    await ensure_manual_ops(ctx)
    q, apis = await ctx.query(spec_query(ctx.spec))
    catalog = await load_catalog(ctx.svc, ctx.node(), ctx.stack.key)
    user = prompts.render(
        "approach",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        spec=dumps(ctx.spec),
        api=await ctx.apis(apis, q),
        # site rules decide modules (task 8: rotation checks belong to DMU Kinematics); searched apart from the
        # cases so that they never lose a top-k place to them
        site_rules=await ctx.docs(q, ["rule"], k=3),
        recipes=await ctx.recipes(q),
        cases=await ctx.cases(q, k=3, recipes=False),
        tools=catalog.prompt(q, tier="read", k=8) if catalog else ctx.stack.verifiable_default,
        chat=_approach_chat(ctx.task.context or {}),
        module_list="\n".join(f"- {m.name}（{', '.join(m.libraries)}）" for m in catalog_modules.MODULES.values()),
        **(ctx.lang_values() | {"funclib": ctx.lang.funclib(index=True)}),
    )
    if manual:
        user += "\n" + prompts.render("approach_manual")
    a = await llm_agent.run(
        agents.approach, user, gateway=ctx.svc.llm, purpose="approach", system=ctx.system()["content"], tracer=ctx.trace
    )
    problems = await _approach_misuses(ctx, a)
    if problems:  # task 34: chosen by name only, Kbe.CheckInterference (assembly instances) was to check a surface
        notes = "\n".join(
            f"- 选项 {p.option}：{p.function}：{p.problem}" + (f"；改为：{p.fix}" if p.fix else "") for p in problems
        )
        await ctx.trace({"kind": "info", "name": "approach_check", "ok": False, "output": notes})
        user += (
            "\n\n## 函数用途核对（平台按函数签名核对了上一版选型）\n"
            "以下函数的用途与签名不符，请修订这些选项（其余内容保持不变），输出完整结果：\n" + notes
        )
        a = await llm_agent.run(
            agents.approach, user, gateway=ctx.svc.llm, purpose="approach", system=ctx.system()["content"], tracer=ctx.trace
        )
    ctx.update(approach=a.model_dump())
    rec = next(o for o in a.options if o.key == a.recommended)
    if not manual and not a.need_choice and not a.questions and not ctx.get("approach_chat") and not rec.infeasible:
        ctx.update(approach_choice={"key": rec.key, "note": "", "auto": True})
        return Transition("plan", "queued", f"选型：{rec.title}")
    asked = "；".join(question_text(q.model_dump()) for q in a.questions)
    asked = f"，请回答：{asked}" if asked else ""
    what = "核心模块和工具" if manual else "实现路线"
    return Transition("approach", "waiting_human", f"请选择{what}（推荐 {rec.key}：{rec.title}）{asked}")


async def stage_spec(ctx: StageContext) -> Transition:
    feedback = ctx.pop("spec_feedback")
    for key in APPROACH_KEYS:  # a new spec is chosen for again
        ctx.pop(key)
    q, _ = await ctx.query(f"{ctx.req.title}\n{ctx.req.description}")
    knowledge = await ctx.docs(q, ["rule", "case", "doc"])
    recipes = await ctx.recipes(q)  # the call chains the designer keeps for steps like these
    # acceptance criteria are only useful if the test can read the quantity back: show what the MCP server can read
    # (until a node of the stack has reported its tool list: the stack's default description)
    catalog = await load_catalog(ctx.svc, ctx.node(), ctx.stack.key)
    query = f"{ctx.req.title}\n{ctx.req.description}"
    verifiable = catalog.prompt(query, tier="read", k=6) if catalog else ctx.stack.verifiable_default
    user = prompts.render(
        "spec",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        title=ctx.req.title,
        description=ctx.req.description,
        knowledge=knowledge,
        recipes=recipes,
        verifiable=verifiable,
        feedback=f"## 用户对上一版规格的意见\n{feedback}\n" if feedback else "",
    )
    spec = await ctx.svc.llm.structured(
        [ctx.system(), {"role": "user", "content": user}], RequirementSpec, purpose="spec", tracer=ctx.trace
    )
    source = "regenerate" if feedback else "generate"
    ctx.task.context = spec_versions.with_version(ctx.task.context or {}, spec.model_dump(), source, note=feedback or "")
    if "test_mode" not in ctx.task.context:  # dialogs / picking in CATIA: the designer takes part in the test
        ctx.update(test_mode=designer_test.default_mode(dumps(ctx.spec), ctx.lang, ctx.stack.key))
    if ctx.svc.settings.require_spec_approval or spec.open_questions:
        q = "；".join(spec.open_questions)
        return Transition("spec_review", "waiting_human", "请确认需求规格" + (f"，待确认问题：{q}" if q else ""))
    return Transition("approach", "queued")


def _uncovered(plan: Plan, behaviour: list[str]) -> list[int]:
    done = {n for st in plan.steps for n in st.behaviour}
    return [i for i in range(1, len(behaviour) + 1) if i not in done]


async def stage_plan(ctx: StageContext) -> Transition:
    q, apis = await ctx.query(spec_query(ctx.spec))
    api = await ctx.apis(approach_apis(ctx.task.context or {}) + apis, q)
    recipes = await ctx.recipes(q)
    cases = await ctx.cases(q, k=3, recipes=False)
    behaviour = [str(b) for b in ctx.spec.get("behaviour") or []]
    user = prompts.render(
        "plan",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        spec=dumps(ctx.spec),
        behaviour="\n".join(f"{i}. {b}" for i, b in enumerate(behaviour, 1)) or "（规格中没有功能条目）",
        api=api,
        recipes=recipes,
        cases=cases,
        **ctx.lang_values(),
    )
    messages = [ctx.system(), {"role": "user", "content": user}]
    plan = await ctx.svc.llm.structured(messages, Plan, purpose="plan", tracer=ctx.trace)
    missing = _uncovered(plan, behaviour)
    if missing:  # every function of the confirmed spec must reach a step: ask once more
        await ctx.trace({"kind": "info", "name": "plan_coverage", "ok": False, "output": missing})
        messages += [
            {"role": "assistant", "content": plan.model_dump_json()},
            {
                "role": "user",
                "content": "以下功能没有步骤落实（没有步骤的 behaviour 包含它们的编号）：\n"
                + "\n".join(f"{i}. {behaviour[i - 1]}" for i in missing)
                + "\n请补充步骤（没有 CATIA API 的功能 apis 可以为空），输出完整的修订方案，格式同上。",
            },
        ]
        plan = await ctx.svc.llm.structured(messages, Plan, purpose="plan", tracer=ctx.trace)
        missing = _uncovered(plan, behaviour)
    data = plan.model_dump()
    if missing:  # still missing: generate is told to implement them from the spec
        data["uncovered"] = [behaviour[i - 1] for i in missing]
    ctx.update(plan=data)
    return Transition("generate", "queued")


async def stage_generate(ctx: StageContext) -> Transition:
    plan = ctx.get("plan") or {}
    q, apis = await ctx.query(spec_query(ctx.spec))
    names = [a for st in plan.get("steps", []) for a in st.get("apis", [])] + approach_apis(ctx.task.context or {}) + apis
    api = await ctx.apis(names, q)
    recipes = await ctx.recipes(q)
    cases = await ctx.cases(q, k=2, recipes=False)
    user = prompts.render(
        "generate",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        spec=dumps(ctx.spec),
        plan=dumps({k: v for k, v in plan.items() if k != "uncovered"}),
        uncovered=(
            "\n方案没有落实下面这些功能，请按规格实现：\n" + "\n".join(f"- {b}" for b in plan["uncovered"])
            if plan.get("uncovered")
            else ""
        ),
        api=api,
        recipes=recipes,
        cases=cases,
        **ctx.lang_values(),
    )
    code, _ = await ctx.svc.llm.code(
        [ctx.system(), {"role": "user", "content": user}], purpose="generate", tracer=ctx.trace, fences=ctx.lang.fences
    )
    notes = ""
    try:
        reviewed = await review_code(ctx, code, source="生成", api=api)
    except ApproachInfeasible as exc:
        await ctx.add_code(code, "generate", notes=json.dumps({"review": f"方案不可行：{exc}"}, ensure_ascii=False))
        return await back_to_approach(ctx, str(exc))
    if reviewed is not None:
        code, text = reviewed
        notes = json.dumps({"review": _review_problems(text)}, ensure_ascii=False)
    await ctx.add_code(code, "generate", notes=notes)
    return Transition("check", "queued")


# =================================================================== check
_SELECTION = re.compile(r"(选择|选取|点选|拾取)[^。；，,\n]{0,12}(零件|部件|组件|实例|元素|对象|曲面|平面|面|边|几何)")


# Library functions that only carry the tool (log, arguments, dialogs, active document): not what makes a route
_PLUMBING = {
    *("step", "log", "result", "message", "fail", "arg", "field", "pickfield", "showform", "outputfield", "showtool"),
    *("tonumber", "catia", "nothing", "activedocument", "activepart", "activeproduct", "update"),
}


# "Kbe.A / Kbe.B", "Kbe.A 或 Kbe.B", also with a note in brackets after A or a few words before B (task 34:
# "Kbe.AddPlaneParallelThroughPoint（过点…）或 Kbe.AddPlaneEquation", "Kbe.CheckInterference / 逐段 Kbe.MinDistance")
_ALT = r"\s*(?:[（(](?:[^（）()]|[（(][^（）()]*[）)]){0,80}[）)])?\s*(?:/|／|或)\s*[\u4e00-\u9fff]{0,4}\s*"
# a fallback: "（备用：Kbe.X …）" or "备用：Kbe.X …" up to the end of the sentence
_FALLBACK = re.compile(r"[（(]\s*(?:备用|降级)[：:][^（）()]*[）)]|(?:备用|降级)[：:][^。；;\n]*")


def approach_functions(ctx: StageContext) -> list[list[str]]:
    """Function library functions the chosen route is built on, as groups of alternatives (one of each group must be
    called). Taken from the option's title and how (the route itself); its tools list only when those name none.
    Task 23: tools listed Kbe.DriveAngle and Kbe.DriveCommands as two ways to drive the joint, both were required,
    and the repairs swapped one for the other round after round. "Kbe.A / Kbe.B" (or "A 或 B") is one group."""
    if ctx.stack.key != "catia" or not (ctx.lang.is_compiled or ctx.lang.family == "python"):
        return []
    a, choice = ctx.get("approach") or {}, ctx.get("approach_choice") or {}
    opt = next((o for o in a.get("options") or [] if o.get("key") == choice.get("key")), None)
    if opt is None:
        return []
    lib = _library(ctx)

    def core(name: str) -> bool:
        return name in lib and name.replace("_", "").lower() not in _PLUMBING

    def groups(texts: list[str], bare: bool = False) -> list[list[str]]:
        out: list[list[str]] = []
        name = r"(?:Kbe\.)?[A-Za-z_][A-Za-z0-9_]*" if bare else r"Kbe\.[A-Za-z_][A-Za-z0-9_]*"
        for text in texts:
            text = _FALLBACK.sub("", text)  # task 34: what is used only when something fails is not the route
            for m in re.finditer(rf"{name}(?:{_ALT}{name})*", text):
                names = [n for n in re.findall(r"(?:Kbe\.)?([A-Za-z_][A-Za-z0-9_]*)", m.group(0)) if core(n)]
                if not bare:
                    names = [n for n in re.findall(r"Kbe\.(\w+)", m.group(0)) if core(n)]
                if names and not any(set(names) & set(g) for g in out):
                    out.append(list(dict.fromkeys(names)))
        return out

    route = groups([opt.get("how") or ""]) + groups([opt.get("title") or ""], bare=True)
    merged: list[list[str]] = []
    for g in route:
        if not any(set(g) & set(m) for m in merged):
            merged.append(g)
    return merged or groups(opt.get("tools") or [])


def _approach_issue(ctx: StageContext, code: str) -> Issue | None:
    """Task 13: the code review swapped the chosen DMU Kinematics route for moving the component, and nothing
    noticed. A version that leaves out the route's core functions is not the chosen route."""
    route = approach_functions(ctx)
    missing = [" 或 ".join(f"Kbe.{n}" for n in g) for g in route if not any(re.search(rf"\bKbe\.{n}\b", code) for n in g)]
    if not missing:
        return None
    key = (ctx.get("approach_choice") or {}).get("key", "")
    # Task 29: the approach named a side helper (SelectedComponents for an input check) and a version that did
    # the check another way failed to compile. A swapped route leaves out most of it; one missing helper is a hint.
    return Issue(
        "error" if len(missing) * 2 >= len(route) else "warning",
        "approach",
        1,
        f"没有按选型实现：方案 {key} 要用 " + "、".join(missing) + "，代码中没有调用",
        "按“已确定的实现方案”实现，不要换路线；这个方案确实做不到时，由设计师重新选型",
    )


def with_route_issue(result: CheckResult, issue: Issue) -> CheckResult:
    """Only a swapped route (most of it missing, an error) sends the code back; a side helper left out (a warning)
    is shown to the review. Task 34: the repairs added interference checks that had no use, only to pass this check."""
    swapped = issue.severity == "error"
    return CheckResult(
        ok=result.ok and not swapped,
        issues=[*result.issues, issue],
        api_strict=result.api_strict,
        stats=result.stats | {"errors": result.stats.get("errors", 0) + 1} if swapped else result.stats,
    )


async def stage_check(ctx: StageContext) -> Transition:
    cv = await ctx.latest_code()
    if cv is None:
        return Transition("generate", "queued")
    api = await ctx.svc.kb.api_model(ctx.s)
    if ctx.lang.is_mcp:
        result = await _mcp_check(ctx, cv)
        cv.check = result.to_dict()
    elif ctx.lang.is_compiled:
        result, waiting = await _compiled_check(ctx, cv, api)
        if waiting:
            return waiting
    elif ctx.lang.family == "python":
        result = pyauto.lint(cv.code, api)
        cv.check = result.to_dict()
    else:
        result = check_code(cv.code, api)
        cv.check = result.to_dict()
    off_route = _approach_issue(ctx, cv.code)
    if off_route is not None:
        await ctx.trace({"kind": "info", "name": "approach_missing", "ok": False, "output": off_route.message})
        result = with_route_issue(result, off_route)
        cv.check = result.to_dict()
    if ctx.lang.key in ("csharp", "vbnet") and _SELECTION.search(dumps(ctx.spec)) and "PickField" not in cv.code:
        # task 6: the selection dialog was dropped while repairing; the reviewer has to see that
        note = "需求要求在 CATIA 中选择对象，代码中没有 Kbe.PickField：这项交互可能被省略了，请在评审时确认"
        issues = [*(cv.check or {}).get("issues", []), Issue("warning", "selection", 1, note).__dict__]
        cv.check = (cv.check or {}) | {"issues": issues}
        await ctx.trace({"kind": "info", "name": "selection_missing", "ok": False, "output": note})
        if cv.source == "repair" and result.ok:
            q = select(CodeVersion.code).where(CodeVersion.task_id == ctx.task.id, CodeVersion.version == cv.version - 1)
            before = (await ctx.s.execute(q)).scalar_one_or_none() or ""
            if "PickField" in before:  # task 6 v9-v11: the repair dropped the selection to get past a test input
                result = CheckResult(
                    ok=False,
                    issues=[
                        *result.issues,
                        Issue(
                            "error",
                            "selection",
                            1,
                            "修复时去掉了 Kbe.PickField：需求要求在 CATIA 中选择对象，这项交互不能删除",
                            "保留 PickField 和对话框；测试给出的输入会预填到这一项（测试时不弹框）",
                        ),
                    ],
                    api_strict=result.api_strict,
                    stats=result.stats | {"errors": result.stats.get("errors", 0) + 1},
                )
                cv.check = result.to_dict()
    await ctx.trace(
        {
            "kind": "check",
            "name": f"{'compile' if ctx.lang.is_compiled else 'static'} v{cv.version}",
            "ok": result.ok,
            "input": {"version": cv.version},
            "output": result.stats | {"summary": result.summary(15)},
        }
    )
    if not result.ok:
        kind = "compile" if ctx.lang.is_compiled and result.stats.get("stage") == "compile" else "static"
        return await failure_or_stop(
            ctx,
            {"kind": kind, "version": cv.version, "summary": result.summary(30), "members": _members_in_issues(result.to_dict())},
            repaired=cv.source == "repair",
        )
    if not ctx.get("test_spec"):
        return Transition("testspec", "queued")
    return Transition("execute", "queued")


async def _mcp_check(ctx: StageContext, cv: CodeVersion) -> CheckResult:
    """A catia-mcp tool module: static rules, then imported with the real catia-mcp registry (in another process)."""
    src = source_dir(ctx.svc.settings)
    if src is None:
        raise RuntimeError(MCP_NO_SOURCE)
    work = toolgen.work_dir(ctx.svc.settings) / f"task{ctx.task.id}"
    r = await toolgen.check(src, ctx.mcp_module(), cv.code, work, await _generated_tools(ctx))
    issues = [Issue("error", "mcp", _line_of(e), e) for e in r["errors"]]
    issues += [Issue("warning", "mcp", _line_of(w), w) for w in r.get("warnings", [])]
    if r["ok"] and not r["tools"]:
        issues.append(Issue("error", "mcp", 0, "模块中没有用 @tool 注册的 catia_ 工具"))
    com = unknown_members(cv.code, await ctx.svc.kb.api_model(ctx.s))  # e.g. blend.FirstCurve: not in R34
    issues += com
    stats = {"stage": "mcp", "tools": r["tools"], "imported": r.get("imported", [])}
    return CheckResult(ok=r["ok"] and bool(r["tools"]) and not com, issues=issues, stats=stats)


async def _generated_tools(ctx: StageContext) -> dict[str, str]:
    """Tools of catia-mcp modules released by other requirements (they go into the next package)."""
    rows = (
        await ctx.s.execute(
            select(GeneratedTool).where(GeneratedTool.status == "approved", GeneratedTool.module != ctx.mcp_module())
        )
    ).scalars()
    return {n: f"{r.module}（已采用，待发布）" for r in rows for n in r.tool_names}


def _line_of(text: str) -> int:
    m = re.search(r"第 (\d+) 行", text)
    return int(m.group(1)) if m else 0


def memory_run(conn: NodeConnection | None, run_tool: str) -> bool:
    """The node can run a server-compiled program from memory (bridge loader + catia-mcp stdin)."""
    if conn is None or not ((conn.hello.get("info") or {}).get("dotnet") or {}).get("memory_run"):
        return False
    tool = next((t for t in conn.mcp.tools if t.get("name") == run_tool), None)
    return bool(tool) and "stdin_b64" in ((tool.get("inputSchema") or {}).get("properties") or {})


async def _build(
    ctx: StageContext, conn: NodeConnection | None, code: str, out_dir: str, run: bool = True, keep: bool = False
) -> dict[str, Any]:
    """Compile a program. ``run``: also prepare it on the node; the result's ``run`` holds the catia-mcp run arguments
    (path, and the program itself as ``stdin_b64`` when it was compiled on the server and runs from memory).
    ``keep``: keep the server-compiled program as ``payload`` (for the release)."""
    t0 = datetime.now(UTC)
    kit = ctx.lang.toolkit
    files = kit.build_files(code, ctx.lang.key)
    server = ctx.server_compiler()
    if server and run and not memory_run(conn, ctx.stack.run_program_tool):
        server = None  # an older node: compile and run there, as before
    ok, res = True, None
    try:
        if server is None:
            res = await conn.request(
                "build",
                {"language": ctx.lang.key, "out_dir": out_dir, "assembly": kit.ASSEMBLY, "files": files},
                timeout=ctx.svc.settings.dotnet_build_timeout_s,
            )
            if ctx.lang.is_dotnet:
                res["run"] = {"path": res.get("exe") or f"{out_dir}/bin/{kit.ASSEMBLY}.exe"}
            return res
        with progress.doing("服务器编译程序"):
            res = await dotnet_build.build(
                server,
                files,
                ctx.lang.key,
                kit.ASSEMBLY,
                Path(ctx.svc.settings.data_dir) / "dotnet_cache",
                ctx.svc.settings.dotnet_build_timeout_s,
            )
        program = res.get("payload") if keep else res.pop("payload", None)
        if run and res.get("ok"):
            loader = await conn.request("loader", {"source": kit.asset("KbeLoader.cs")}, timeout=120)
            if not loader.get("ok"):
                res.update(ok=False, error="执行节点上的程序加载器编译失败：" + str(loader.get("output") or "")[-1500:])
            else:
                res["run"] = {"path": loader["path"], "stdin_b64": program}
        return res
    except NodeError as exc:
        ok, res = False, str(exc)
        raise
    finally:
        shown = res
        if isinstance(res, dict):  # the program itself does not go into the trace
            shown = {k: v for k, v in res.items() if k not in ("run", "payload")}
            if "run" in res:
                shown["run_path"] = res["run"].get("path")
        await ctx.trace(
            {
                "kind": "tool",
                "name": "build",
                "ok": ok and bool(isinstance(res, dict) and res.get("ok")),
                "input": {"out_dir": out_dir, "language": ctx.lang.key, "where": "server" if server else "node"},
                "output": shown,
                "duration_ms": int((datetime.now(UTC) - t0).total_seconds() * 1000),
            }
        )


def compile_issues(build: dict[str, Any], lang: Language, api) -> list:
    kit = lang.toolkit
    issues = kit.parse_compiler_output(build.get("output", ""), lang.source_name)
    if not build.get("runtime_ok", True):
        issues += kit.parse_compiler_output(build.get("runtime_output", ""), lang.source_name)
    if not build.get("ok") and not any(i.severity == "error" for i in issues):
        issues.append(Issue("error", "build", 1, (build.get("error") or build.get("output") or "编译失败")[:1500]))
    kit.add_api_hints(issues, api)
    return issues


async def _compiled_check(ctx: StageContext, cv: CodeVersion, api) -> tuple[CheckResult, Transition | None]:
    lint = ctx.lang.toolkit.lint(cv.code, ctx.lang.key, api)
    if not lint.ok:
        cv.check = lint.to_dict()
        return lint, None
    conn = ctx.node()
    caps = ctx.build_caps()
    if conn is None and not ctx.server_compiler():
        cv.check = lint.to_dict() | {"compiled": False}
        need = "需要 JDK 和 teamcenter-mcp" if ctx.lang.family == "java" else "需要 .NET Framework 编译器"
        return lint, Transition(
            "check", "waiting_node", f"需要{ctx.stack.label}执行节点编译 {ctx.lang.label}：请启动 KBE Bridge（{need}）"
        )
    if not caps.get(ctx.lang.key):  # connected, but it cannot compile this language: waiting will not help
        cv.check = lint.to_dict() | {"compiled": False}
        return lint, await stop_with(ctx, "check", _no_compiler(ctx))
    build = await _build(ctx, conn, cv.code, f"kbe_builds/task{ctx.task.id}_v{cv.version}", run=False)
    issues = lint.issues + compile_issues(build, ctx.lang, api)
    errors = [i for i in issues if i.severity == "error"]
    result = CheckResult(
        ok=bool(build.get("ok")) and not errors,
        issues=issues,
        api_strict=api.complete,
        stats={
            "stage": "compile",
            "compiler": build.get("compiler"),
            "errors": len(errors),
            "warnings": len(issues) - len(errors),
        },
    )
    cv.check = result.to_dict() | {"compiled": True}
    return result, None


def _no_compiler(ctx: StageContext) -> Blocker:
    if ctx.lang.family == "java":
        how = (
            "请在 Teamcenter 执行节点上安装 JDK 11 以上（或在 Bridge 配置 javac 路径）并配置 SOA 库目录，"
            "重启 KBE Bridge 后点“重试”"
        )
    else:
        how = "请在设计师电脑上安装 .NET Framework 4.x（或在 Bridge 配置中指定编译器路径），重启 KBE Bridge 后点“重试”"
    return Blocker("capability", f"已连接的执行节点没有 {ctx.lang.label} 编译器", how)


def _members_in_issues(check: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for i in check.get("issues", []):
        names += re.findall(r"([A-Z][A-Za-z0-9]+\.[A-Z][A-Za-z0-9]+)", i["message"] + " " + i.get("hint", ""))
        m = re.search(r"类型 (\w+) 没有成员", i["message"])
        if m:
            names.append(m.group(1) + ".Item")  # pulls the interface's neighbourhood into context
        names += re.findall(r"相近的(?:成员|函数)：(.+)", i.get("hint", ""))
    out: list[str] = []
    for n in names:
        out += [x.strip() for x in n.split("、")]
    return list(dict.fromkeys(out))[:20]


# =================================================================== repair
async def stage_repair(ctx: StageContext) -> Transition:
    failure = ctx.get("last_failure") or {}
    if failure.get("kind") != "review":
        ctx.task.repair_round += 1
    cv = await ctx.latest_code()
    if cv is None:
        return Transition("generate", "queued")
    versions = list(
        (await ctx.s.execute(select(CodeVersion).where(CodeVersion.task_id == ctx.task.id).order_by(CodeVersion.version)))
        .scalars()
        .all()
    )
    best = harness.best_version(ctx, cv.version) if failure.get("kind") != "review" else None
    if best is not None:  # the last repair made things worse: repair the best version again, differently
        got = (ctx.get("scores") or {})[str(best)]
        harness.record(
            ctx.task,
            ctx.stage,
            "action",
            f"第 {cv.version} 版比第 {best} 版更差，回到第 {best} 版重新修复",
            f"第 {best} 版：{got['summary']}\n第 {cv.version} 版：{(ctx.get('scores') or {})[str(cv.version)]['summary']}",
        )
        cv = next(v for v in versions if v.version == best)
        failure = got.get("failure") or {"kind": got["kind"], "summary": got["summary"], "version": best}
    q = failure.get("summary", "")
    base, apis = await ctx.query(spec_query(ctx.spec))
    rq = repair_queries(failure, base)  # what to look up depends on what failed
    api = await ctx.apis(rq["names"] + apis, rq["api_query"])
    errorfix = await ctx.docs(rq["fix_query"], ["errorfix"], k=3)
    # recipes: the ones the code was written from (same query as plan / generate). Task 34: searched with the error
    # text they were unrelated textbook recipes (material libraries, structure nibbling) round after round
    recipe_text = await ctx.recipes(base)  # recipes for C# / Python; tools to reuse for every language
    cases = await ctx.cases(rq["case_query"], k=2, recipes=False) if rq["case_query"] else "（无）"
    for extra in (recipe_text, cases):
        if extra != "（无）":
            errorfix += "\n\n" + extra
    user = prompts.render(
        "repair",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        failure_kind=FAILURE_NAMES.get(failure.get("label") or failure.get("kind", ""), "检查"),
        spec=dumps(ctx.spec),
        version=cv.version,
        code=cv.code,
        failure=failure.get("detail") or q,
        api=api,
        errorfix=errorfix,
        test_names="、".join(referenced(ctx.get("test_spec") or {})) or "（无）",
        attempts=harness.attempts_prompt(ctx, versions),
        **ctx.lang_values(),
    )
    llm = ctx.svc.llm
    mf = llm.models_file
    # models.toml: once the reasoning model has failed a few rounds, the stronger (more expensive) model repairs
    role = "premium" if mf and llm.has_role("premium") and ctx.task.repair_round > mf.escalation.repair_after_rounds else None
    if role:
        info = {"role": role, "round": ctx.task.repair_round}
        await ctx.trace({"kind": "info", "name": "escalation", "ok": True, "output": info})
    try:
        code, text = await llm.code(
            [ctx.system(), {"role": "user", "content": user}],
            purpose="repair",
            tracer=ctx.trace,
            fences=ctx.lang.fences,
            role=role,
        )
    except LLMError as exc:  # no code in the answer (the model only reasoned, or ran out of output tokens)
        return await stop_with(
            ctx,
            "repair",
            Blocker(
                "no_progress",
                f"第 {ctx.task.repair_round} 轮修复时模型没有给出代码（{str(exc)[:200]}）",
                "通常是模型把输出额度都用在了推理上。可以点“重试”再修复一次，或在对话中说明修复方向、人工修改代码",
            ),
        )
    issue = _test_issue(text)
    if issue and failure.get("kind") == "assertion" and code.strip() == cv.code.strip():
        return await _test_redesign(ctx, issue)
    explanation = text.split("```")[0].strip()[:1000]
    if explanation:
        harness.record(ctx.task, ctx.stage, "think", f"修复第 {cv.version} 版：失败原因分析", explanation)
    scores = ctx.get("scores") or {}
    failed = [v for v in versions if v.version != cv.version and scores.get(str(v.version), {}).get("kind", "passed") != "passed"]
    same = next((v for v in failed if v.code.strip() == code.strip()), None)
    if same is not None:  # back to an earlier version that already failed
        got = scores[str(same.version)]
        return await stop_with(
            ctx,
            "repair",
            Blocker(
                "no_progress",
                f"第 {ctx.task.repair_round} 轮修复得到的代码与第 {same.version} 版完全相同"
                + f"（它的结果：{got['summary'][:150]}）",
                "模型在几种写法之间来回，请在对话中说明正确做法、人工修改代码，或补充相关 API 说明后点“重试”",
            ),
        )
    if code.strip() == cv.code.strip():
        return await stop_with(
            ctx,
            "repair",
            Blocker(
                "no_progress",
                f"第 {ctx.task.repair_round} 轮修复没有改动代码，模型找不到修复办法",
                "请人工修改代码，或补充相关 API 说明、修复经验后点“重试”",
            ),
        )
    notes = {"failure": failure, "explanation": explanation, "base": cv.version}
    try:
        before = cv.code if cv.source != "human" else ""  # a designer's edit was never reviewed: review it all
        reviewed = await review_code(ctx, code, source="修复", api=api, failure=failure.get("detail") or q, before=before)
    except ApproachInfeasible as exc:
        notes["review"] = f"方案不可行：{exc}"
        await ctx.add_code(code, "repair", notes=json.dumps(notes, ensure_ascii=False))
        return await back_to_approach(ctx, str(exc))
    if reviewed is not None and not any(v.code.strip() == reviewed[0].strip() for v in versions):
        code, text = reviewed
        notes["review"] = _review_problems(text)
    new = await ctx.add_code(code, "repair", notes=json.dumps(notes, ensure_ascii=False))
    title = f"第 {ctx.task.repair_round} 轮修复：在第 {cv.version} 版基础上生成第 {new.version} 版"
    harness.record(ctx.task, ctx.stage, "action", title)
    return Transition("check", "queued", f"第 {ctx.task.repair_round} 轮修复")


def _test_issue(text: str) -> str:
    """The repair model's verdict that the code is right and an assertion is wrong (``TEST_ISSUE: reason``)."""
    m = re.search(r"TEST_ISSUE\s*[:：]\s*(.+)", text)
    return m.group(1).strip()[:1500] if m else ""


async def _test_redesign(ctx: StageContext, issue: str, repaired: bool = True) -> Transition:
    """The code meets the spec but an assertion does not (said by repair, or found by looking at the model after
    the run): design the test again once (a repair round spent on it does not count); if the new test is judged
    wrong as well, the reviewer checks the code instead of repairs going on."""
    if repaired:
        ctx.task.repair_round = max(0, ctx.task.repair_round - 1)
    await ctx.trace({"kind": "info", "name": "test_issue", "ok": True, "output": issue})
    if repaired:  # said by repair (a finding from looking at the model is already in the journal)
        harness.record(ctx.task, ctx.stage, "think", "修复时判断代码符合规格、是测试断言写错了", issue)
    if not harness.spend_test_round(ctx, f"断言与规格不符（代码符合规格）：{issue}"):
        return await stop_with(
            ctx,
            "review",
            Blocker(
                "verification",
                f"修复阶段判断代码符合规格、是测试断言有误（重新设计测试后仍然如此）：{issue[:300]}",
                "这是测试设计的问题，不是代码问题，已转人工评审：请核对失败的断言和代码后评审；"
                "需要自动验证时，可在对话中说明怎样验证再点“重试”",
            ),
            status="waiting_human",
        )
    ctx.update(
        test_redesigns=ctx.get("test_redesigns", 0) + 1,
        testspec_hint=f"修复阶段核对后认为代码符合需求规格，是上一次测试的断言写错了：\n{issue}\n"
        "请据此改正断言（对象名、期望值、字段路径以工具实际返回为准，可用 {result.字段} 引用本次运行的返回值）。",
    )
    return Transition("testspec", "queued", f"代码符合规格、测试断言有误，重新设计测试：{issue[:200]}")


# =================================================================== test spec
def _params(tool: dict[str, Any]) -> str:
    """Parameter names of a tool, required ones marked with *."""
    schema = tool.get("inputSchema") or {}
    required = set(schema.get("required") or [])
    return ", ".join(f"{p}*" if p in required else p for p in schema.get("properties") or {}) or "（无）"


def _node_schemas(ctx: StageContext) -> dict[str, dict[str, Any]]:
    conn = ctx.node()
    tools = conn.mcp.tools if conn and conn.mcp.ready.is_set() else []
    return {t["name"]: t for t in tools}


def _review_problems(text: str) -> str:
    """The problems a code review listed (kept in the version's notes)."""
    return text.split("```")[0].replace("结论：需要修改", "").strip()[:2000]


async def _fix_test_spec(ctx: StageContext, ts: TestSpec, found: list[str], acceptance: list[str]) -> TestSpec:
    """One focused correction of the design (much shorter than designing again); the design as it was on failure."""
    tools = _node_schemas(ctx)
    used = list(SETUP_TOOLS) + [a.tool for a in [*ts.assertions, *(x for sc in ts.scenarios for x in sc.assertions)] if a.tool]
    rows = [f"- {n}：{_params(tools[n])}" for n in dict.fromkeys(used) if n in tools]
    user = prompts.render(
        "testspec_fix",
        acceptance="\n".join(f"{i}. {a}" for i, a in enumerate(acceptance, 1)) or "（规格中没有验收标准）",
        test_spec=dumps(ts.model_dump(exclude_none=True)),
        problems="\n".join(f"- {p}" for p in found),
        tools="\n".join(rows) or "（执行节点未连接，按原设计中的工具）",
    )
    try:
        fixed = await ctx.svc.llm.structured(
            [ctx.system(), {"role": "user", "content": user}], TestSpec, purpose="testspec#fix", tracer=ctx.trace
        )
    except LLMError as exc:
        await ctx.trace({"kind": "error", "name": "testspec_fix", "ok": False, "output": str(exc)})
        return ts
    if ts.inputs and not fixed.inputs:  # task 6 v8: the correction dropped the inputs and the program got none
        fixed.inputs = dict(ts.inputs)
    return fixed


def _untested(ts: TestSpec, acceptance: list[str]) -> list[int]:
    done = {c for a in ts.assertions for c in a.criteria} | {c for m in ts.manual_checks for c in m.criteria}
    done |= {c for sc in ts.scenarios for a in sc.assertions for c in a.criteria}
    return [i for i in range(1, len(acceptance) + 1) if i not in done]


def _chosen_tools(ctx: StageContext, catalog: Any) -> str:
    """The verification tools the approach named, in full (task 6: catia_check_interference was only listed by name
    and the test design believed it was not available)."""
    names = set((ctx.get("approach") or {}).get("verify_tools") or []) if ctx.get("approach_choice") else set()
    rows = [describe_tool(t) for t in (catalog.tools if catalog else []) if t.get("name") in names]
    return ("\n\n选型确定的核对工具（可以直接用于 tool_value 断言）：\n" + "\n".join(rows)) if rows else ""


async def _tool_help(ctx: StageContext) -> str:
    if ctx.stack.key != "catia":
        return "（不需要准备测试模型：程序直接在测试服务器上运行，setup 保持为空列表）"
    conn = ctx.node()
    schemas = {t["name"]: t for t in (conn.mcp.tools if conn and conn.mcp.ready.is_set() else [])}
    rows = []
    for name in SETUP_TOOLS:
        if name in schemas:
            t = schemas[name]
            rows.append(
                f"- {name}：{(t.get('description') or '').splitlines()[0]} 参数：{_params(t)}"
                + (f"；示例 {SETUP_TOOL_HELP[name]}" if name in SETUP_TOOL_HELP else "")
            )
        elif not schemas:
            rows.append(f"- {name}" + (f"：{SETUP_TOOL_HELP[name]}" if name in SETUP_TOOL_HELP else ""))
    return "\n".join(rows)


async def stage_testspec(ctx: StageContext) -> Transition:
    cv = await ctx.latest_code()
    catalog = await load_catalog(ctx.svc, ctx.node(), ctx.stack.key)
    acceptance = [str(a) for a in ctx.spec.get("acceptance") or []]
    feedback = []
    failed_setup = ctx.pop("testspec_feedback")
    if failed_setup:
        feedback.append(f"## 上一次测试准备失败\n{failed_setup}\n请修正 setup。")
    hint = ctx.pop("testspec_hint")
    if hint:
        feedback.append(f"## 上一次测试设计的问题\n{hint}")
    earlier = harness.test_problems_prompt(ctx.task.context or {})
    if earlier:
        feedback.append(earlier)
    mode = designer_test.mode_of(ctx)
    if mode != "auto":  # semi / manual: the designer runs the program on their own model and judges (12-25)
        ctx.update(test_spec=designer_test.DESIGNER_SPEC)
        how = "运行后平台读取日志分析" if mode == "semi" else "不做自动分析"
        harness.record(
            ctx.task, ctx.stage, "action", f"{designer_test.MODES[mode]}测试：跳过测试设计，在设计师准备的数模上运行，{how}"
        )
        return Transition("execute", "queued")
    query = "\n".join([ctx.spec.get("summary", ""), *acceptance])
    names = code_names(cv.code) if cv and not ctx.lang.is_mcp else None  # a catia-mcp tool returns its own fields
    user = prompts.render(
        "testspec",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        spec=dumps(ctx.spec),
        acceptance="\n".join(f"{i}. {a}" for i, a in enumerate(acceptance, 1)) or "（规格中没有验收标准）",
        code=cv.code if cv else "",
        outputs=names.prompt() if names else "（以工具返回的字段为准）",
        tools=await _tool_help(ctx),
        verify_tools=catalog.prompt(query, tier="read", k=10) + _chosen_tools(ctx, catalog),
        feedback="\n\n".join(feedback),
        **ctx.lang_values(),
    )
    ts = await ctx.svc.llm.structured(
        [ctx.system(), {"role": "user", "content": user}], TestSpec, purpose="testspec", tracer=ctx.trace
    )
    # Criteria the model could not turn into assertions never stop the task: they go to the reviewer as manual checks.
    if ts.manual_checks and catalog and mode == "auto" and not ctx.get("capability_rechecked"):
        covered = []
        for n in ts.manual_checks:
            text = "；".join(acceptance[i - 1] for i in n.criteria if 0 < i <= len(acceptance)) or n.how
            m = await capabilities.check_existing(ctx.svc.llm, catalog, text, n.reason or n.how, tier="read", tracer=ctx.trace)
            if m:
                covered.append({"need": text, "tools": m.tools, "how": m.how})
        hint_ = "以下验收标准现有工具能读回需要的量，请用 tool_value 断言验证，不要列入 manual_checks：\n" + "\n".join(
            f"- “{c['need']}”：可以用 {'、'.join(c['tools'])}。{c['how']}" for c in covered
        )
        ctx.update(capability_rechecked=True)
        if covered and harness.spend_test_round(ctx, hint_):  # the model overlooked existing tools: design again
            ctx.update(testspec_hint=hint_)
            await ctx.trace({"kind": "info", "name": "capability_check", "ok": True, "output": covered})
            return Transition("testspec", "queued", "能力检查发现已有工具可以验证，重新设计测试")
    if names:  # names the code does not have: fixed before a run is spent on them
        known = dumps(ctx.spec) + json.dumps([st.model_dump() for st in ts.setup], ensure_ascii=False)
        wrong = mismatches(ts.model_dump(exclude_none=True), names, known)
        if wrong:
            await ctx.trace({"kind": "info", "name": "test_names", "ok": False, "output": wrong})
        hint_ = (
            "以下断言用了代码中没有的名字，请对照代码改正（名字由程序输出时用 {result.键}，键名必须是程序实际输出的）：\n"
            + "\n".join(f"- {w}" for w in wrong)
            + "\n"
            + names.prompt()
        )
        if wrong and harness.spend_test_round(ctx, hint_):
            ctx.update(names_retried=True, testspec_hint=hint_)
            return Transition("testspec", "queued", "断言用了代码中没有的结果键或对象名，重新设计测试")
    # Problems visible without CATIA (tool names and arguments, scenarios, estimated values) and criteria without a
    # check are corrected in one focused call, instead of a CATIA run or a whole new design each.
    catia = ctx.stack.key == "catia"
    schemas = {n: s.get("inputSchema") or {} for n, s in _node_schemas(ctx).items()}

    def check(spec: TestSpec) -> list[str]:
        return testcheck.problems(spec, schemas, catia=catia, mcp_tool=ctx.lang.is_mcp)

    found, uncovered = check(ts), (_untested(ts, acceptance) if mode == "auto" else [])
    if found or uncovered:
        missing = "\n".join(f"{i}. {acceptance[i - 1]}" for i in uncovered)
        asks = found + ([f"以下验收标准没有对应的断言（criteria 中没有它们的编号）：\n{missing}"] if uncovered else [])
        await ctx.trace({"kind": "info", "name": "testspec_check", "ok": False, "output": asks})
        ts = await _fix_test_spec(ctx, ts, asks, acceptance)
        found, uncovered = check(ts), (_untested(ts, acceptance) if mode == "auto" else [])
        if found:
            hint_ = "测试设计检查出以下问题（修正一次后仍存在）：\n" + "\n".join(f"- {p}" for p in found)
            await ctx.trace({"kind": "info", "name": "testspec_check", "ok": False, "output": found})
            if harness.spend_test_round(ctx, hint_):
                ctx.update(testspec_hint=hint_)
                return Transition("testspec", "queued", "测试设计检查出问题，重新设计测试")
    if uncovered:  # still no check after the correction: the reviewer looks at them
        ts.manual_checks.append(ManualCheck(criteria=uncovered, how="对照验收标准在 CATIA 中检查", reason="测试设计没有给出断言"))
    if cv and "PickField" in cv.code and not any("选择" in m.how for m in ts.manual_checks):
        ts.manual_checks.append(
            ManualCheck(
                how="代码页点“运行”：在对话框中点“选择…”，在 CATIA 中点选对象，确认名称自动填入，确定后按所选对象执行",
                reason="在 CATIA 中点选需要人操作；自动测试直接给出对象名称",
            )
        )
    ts.setup = [st for st in ts.setup if st.tool in SETUP_TOOLS] if ctx.stack.key == "catia" else []
    for sc in ts.scenarios:
        sc.setup = [st for st in sc.setup if st.tool in SETUP_TOOLS] if ctx.stack.key == "catia" else []
        if not ctx.lang.is_mcp:
            sc.tool = None  # the program under test runs in every scenario
    ts.reopen = ts.reopen and ctx.stack.key == "catia" and mode == "auto"
    if ctx.stack.key == "catia":
        target = ctx.spec.get("target_document", "part")
        if target == "product":  # a part made before the product is not part of the test assembly
            while ts.setup and ts.setup[0].tool == "catia_new_part":
                ts.setup.pop(0)
        first = {"part": "catia_new_part", "any": "catia_new_part", "product": "catia_new_product"}.get(target)
        if first and (not ts.setup or ts.setup[0].tool != first):
            ts.setup.insert(0, SetupStep(tool=first))
    if ctx.lang.is_mcp:  # the tool under test is one the module registers (check stage)
        tools = list(((cv.check if cv else None) or {}).get("stats", {}).get("tools") or [])
        if tools and ts.tool not in tools:
            ts.tool = tools[0]
        for sc in ts.scenarios:
            if sc.tool and sc.tool not in tools:
                sc.tool = None
        ts.setup = [st for st in ts.setup if st.tool in SETUP_TOOLS]
    if not any(a.type == "macro_ok" for a in ts.assertions):
        ts.assertions.insert(0, Assertion(type="macro_ok"))
    spec = ts.model_dump(exclude_none=True)
    if uncovered:  # shown to the reviewer
        spec["uncovered_criteria"] = [acceptance[i - 1] for i in uncovered]
    if ts.manual_checks:
        await ctx.trace({"kind": "info", "name": "manual_checks", "ok": True, "output": spec["manual_checks"]})
    ctx.update(test_spec=spec)
    harness.record(
        ctx.task,
        ctx.stage,
        "result",
        f"测试设计：{len(ts.assertions)} 条断言、{len(ts.setup)} 步测试模型准备、{len(ts.scenarios)} 个后续场景"
        + (f"、{len(ts.manual_checks)} 项人工核对" if ts.manual_checks else ""),
        "\n".join(f"- {dumps(a.model_dump(exclude_none=True))[:240]}" for a in ts.assertions),
    )
    return Transition("execute", "queued")


# =================================================================== execute
async def compile_failure(ctx: StageContext, cv: CodeVersion, build: dict[str, Any]) -> Transition:
    api = await ctx.svc.kb.api_model(ctx.s)
    issues = compile_issues(build, ctx.lang, api)
    return await failure_or_stop(
        ctx,
        {
            "kind": "compile",
            "version": cv.version,
            "summary": CheckResult(ok=False, issues=issues).summary(30),
            "members": _members_in_issues({"issues": [i.__dict__ for i in issues]}),
        },
        repaired=cv.source == "repair",
    )


async def setup_failure(ctx: StageContext, mcp: McpClient, ts: TestSpec, setup: dict[str, Any]) -> Transition:
    """The test model could not be built: design the test again (a few times), then hand over to the reviewer."""
    attempts = ctx.get("testspec_attempts", 0) + 1
    first = (setup.get("results") or [{}])[0]
    if first.get("ok") is False and first.get("tool") in ("catia_new_product", "catia_new_part"):
        # the very first step cannot be wrong: CATIA itself refused a new document (task 6: a test model with the
        # same part number was still open), so designing the test again would only fail the same way
        docs = sorted(await _open_documents(mcp))
        return await stop_with(
            ctx,
            ctx.stage,
            Blocker(
                "environment",
                f"CATIA 不能新建测试模型（{str(first.get('error') or '')[:200]}）",
                "通常是之前的测试模型还开着（零件号重复）。请在 CATIA 中关闭不需要的文档后点“重试”"
                + (f"。当前打开的文档：{'、'.join(docs[:20])}" if docs else ""),
            ),
        )
    feedback = _setup_feedback(setup, ts) + _setup_params(mcp, ts)
    harness.record(ctx.task, ctx.stage, "problem", "测试模型准备失败", feedback)
    if not harness.spend_test_round(ctx, f"测试模型准备失败：{feedback[:1200]}"):
        # the test design keeps failing: hand the code to the reviewer, not back again
        return await stop_with(
            ctx,
            "review",
            Blocker(
                "verification",
                f"测试模型准备 {attempts} 次失败，自动测试没有运行：{str(setup.get('error') or '')[:200]}",
                "这是测试设计的问题，不是代码问题。请在 CATIA 中手动运行代码核对后评审；"
                "也可以在对话中说明测试模型应该怎样准备，再点“重试”",
            ),
            status="waiting_human",
        )
    ctx.update(testspec_attempts=attempts, testspec_feedback=feedback)
    return Transition("testspec", "queued", "测试模型准备失败，重新生成测试规格")


async def stage_execute(ctx: StageContext) -> Transition:
    st = ctx.svc.settings
    conn = ctx.node()
    verdict = ctx.pop("verdict")
    if verdict:  # the designer's verdict on a semi-automatic / manual test
        return await designer_test.apply_verdict(ctx, conn, verdict)
    tc = ctx.stack.key == "teamcenter"
    if conn is None or not conn.mcp.ready.is_set():
        where = "请启动 Teamcenter 执行节点（KBE Bridge + teamcenter-mcp）" if tc else "请在本机启动 CATIA 和 KBE Bridge"
        return Transition("execute", "waiting_node", f"等待执行节点：{where}")
    if ctx.lang.is_compiled and not ctx.build_caps().get(ctx.lang.key):
        return await stop_with(ctx, "execute", _no_compiler(ctx))
    if not ctx.get("test_spec"):
        return Transition("testspec", "queued")
    if designer_test.mode_of(ctx) != "auto":
        return await designer_test.run(ctx, conn)
    dev = ctx.lang.is_mcp  # a catia-mcp tool module: loaded into the node's catia-mcp for the test, then removed
    if dev and not (conn.hello.get("info") or {}).get("mcp_dev"):
        return await stop_with(
            ctx,
            "execute",
            Blocker(
                "environment",
                "执行节点的 KBE Bridge 不能临时加载待测的 catia-mcp 工具（版本过旧）",
                "请在执行节点上更新 KBE Bridge，然后点“重试”",
            ),
        )
    cv = await ctx.latest_code()
    ts = TestSpec.model_validate(ctx.get("test_spec"))
    blocker = interactive_blocker(cv.code)
    if blocker:  # an unattended run would hang until the timeout: hand it to the reviewer instead
        return await stop_with(ctx, "review", blocker, status="waiting_human")
    available = {t["name"] for t in conn.mcp.tools}
    steps = [*ts.setup, *(st for sc in ts.scenarios for st in sc.setup)]
    needed = [s.tool for s in steps] + (["catia_batch"] if steps else [])
    run_tool = ctx.stack.run_program_tool if ctx.lang.is_program else ctx.stack.run_macro_tool
    if dev:
        run_tool = ts.tool or ""
        if not run_tool:
            return Transition("testspec", "queued", "测试规格没有指定被测工具，重新设计测试")
    needed += [ctx.stack.status_tool] + ([] if dev else [run_tool])
    if ts.reopen:
        needed += ["catia_save_as", "catia_close_document", "catia_open_document", "catia_save"]
    missing = sorted({n for n in needed if n not in available})
    if missing:
        names = "、".join(missing)
        return await stop_for_capability(
            ctx,
            "execute",
            [
                (
                    f"执行节点缺少 {ctx.stack.mcp} 工具：{names}",
                    f"节点 {conn.hostname} 的 {ctx.stack.mcp} 没有 {names}，{ctx.stack.app} 验证需要它们。"
                    + (
                        "可能是 teamcenter-mcp 版本较旧。"
                        if tc
                        else "可能是 catia-mcp 版本较旧，或 CATIA_MCP_TOOLSETS / CATIA_MCP_SAFETY 限制了工具"
                        "（运行宏需要 macro 级别）。"
                    ),
                )
            ],
            f"执行节点的 {ctx.stack.mcp} 没有测试需要的工具：{names}",
            {"missing_tools": missing, "node": conn.hostname},
        )
    title = ctx.spec.get("title") or ctx.req.title
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_dir = f"{st.run_dir}/task{ctx.task.id}_v{cv.version}_{stamp}"
    if ctx.lang.family == "java":
        target = f"{run_dir}/classes"
    elif ctx.lang.is_dotnet:
        target = f"{run_dir}/bin/{ctx.lang.toolkit.ASSEMBLY}.exe"
    elif dev:
        target = ctx.mcp_module()
    elif ctx.lang.family == "python":
        target = f"{run_dir}/{pyauto.SCRIPT}"
    else:
        target = f"{run_dir}/kbe_test.CATScript"
    started = datetime.now(UTC)
    run: TestRun | None = None
    loaded = False
    opened: set[str] | None = None  # documents open before the test: everything else is closed afterwards
    async with conn.use(f"运行任务 #{ctx.task.id} 的测试（第 {cv.version} 版）", "task", ctx.task.id):
        conn.busy_task = ctx.task.id
        try:
            mcp = await conn.wait_mcp()
            what = f"编译并运行程序 {target}" if ctx.lang.is_compiled else f"运行宏 {target}"
            if ctx.lang.family == "python":
                what = f"运行 Python 程序 {target}"
            if dev:
                what = f"临时加载新工具模块 {target}（重启 catia-mcp），调用 {run_tool}；测试结束后卸载"
            if tc:
                summary = (
                    f"任务 #{ctx.task.id}「{title}」第 {cv.version} 版将在 Teamcenter 测试环境中运行自动测试：\n"
                    f"- {what}（使用本节点配置的测试账号）\n- 用只读工具检查结果\n"
                    "- 删除程序报告为新建的测试对象\n是否允许？"
                )
            else:
                summary = (
                    f"任务 #{ctx.task.id}「{title}」第 {cv.version} 版将在您的 CATIA 中运行自动测试：\n"
                    f"- 新建测试零件（{len(ts.setup)} 步准备）\n- {what}\n- 读取结果后保存并关闭测试零件\n"
                    "不会修改您已打开的文档。是否允许？"
                )
            if not await conn.consent("KBE 自动测试", summary):
                return Transition("execute", "needs_human", conn.refused())
            run = TestRun(task_id=ctx.task.id, code_version_id=cv.id, node_id=conn.node_id, run_dir=run_dir)
            ctx.s.add(run)
            program: dict[str, Any] = {}
            if ctx.lang.is_compiled:
                build = await _build(ctx, conn, cv.code, run_dir)
                program = build.get("run") or {}
                if not build.get("ok"):
                    run.macro = {"build": {k: v for k, v in build.items() if k != "files"}}
                    return await compile_failure(ctx, cv, build)
            elif dev:
                loaded = True
                await conn.request("mcp_dev", {"modules": {target: cv.code}}, timeout=60)
                mcp = await conn.wait_mcp(90)
                await ctx.trace({"kind": "tool", "name": "mcp_dev", "input": {"module": target}})
                tools = {t["name"] for t in mcp.tools}
                absent = sorted({run_tool, *(sc.tool for sc in ts.scenarios if sc.tool)} - tools)
                if absent:  # the module did not load in the node's catia-mcp (it passed the import check on the platform)
                    exits = conn.mcp_exits[-1] if conn.mcp_exits else ""
                    return await failure_or_stop(
                        ctx,
                        {
                            "kind": "runtime",
                            "version": cv.version,
                            "summary": f"执行节点的 catia-mcp 加载模块 {target} 后没有工具 {'、'.join(absent)}"
                            + (f"：{exits[-1200:]}" if exits else ""),
                        },
                        repaired=cv.source == "repair",
                    )
            elif ctx.lang.family == "python":
                full = pyauto.assemble(cv.code, title=title, task_id=ctx.task.id, version=cv.version)
                await conn.request("file_put", {"path": target, "text": full, "text_encoding": "utf-8"})
                await ctx.trace({"kind": "tool", "name": "file_put", "input": {"path": target, "chars": len(full)}})
            else:
                full = assemble(cv.code, title=title, task_id=ctx.task.id, version=cv.version)
                await conn.request("file_put", {"path": target, "text": full, "text_encoding": st.macro_encoding})
                await ctx.trace({"kind": "tool", "name": "file_put", "input": {"path": target, "chars": len(full)}})

            status = await _call(ctx, mcp, ctx.stack.status_tool, {})
            opened = await _open_documents(mcp) if steps else set()  # what was open before the test
            if ts.setup:
                setup = await _call(ctx, mcp, "catia_batch", {"steps": [s.model_dump() for s in ts.setup]}, timeout=300)
                if not setup.get("ok"):
                    run.macro = {"setup": setup}
                    await _close_test_documents(ctx, mcp, opened, run_dir)  # the next attempt starts clean
                    return await setup_failure(ctx, mcp, ts, setup)
            if ts.setup:  # the program works on the active document: make it the test model, whatever setup left active
                await _activate_test_model(ctx, mcp, setup)
            before = await _before(mcp, ts.assertions)
            macro = await _run_once(ctx, mcp, run_tool, target, ts.inputs, f"{run_dir}/run.log", program)
            created = list(macro.get("created") or [])
            log = MacroLog.parse(macro.get("log"))
            model = ""
            if ts.setup and ts.setup[0].tool in ("catia_new_part", "catia_new_product"):
                model = f"{run_dir}/test_model.{'CATPart' if ts.setup[0].tool == 'catia_new_part' else 'CATProduct'}"
            saved = False
            if ts.reopen and model and macro.get("ok"):  # check what was saved, not what is in memory
                await _save_new_parts(ctx, mcp, opened, run_dir, model)
                await _call(ctx, mcp, "catia_save_as", {"path": model})
                await _call(ctx, mcp, "catia_close_document", {})
                await _call(ctx, mcp, "catia_open_document", {"path": model})
                saved = True
            results = [await Verifier(mcp, macro, log, before).check(a) for a in ts.assertions]
            for i, sc in enumerate(ts.scenarios, 1):  # further runs on the same model
                tool = sc.tool or run_tool
                if sc.setup:  # changes to the test model before this run (e.g. move a part away)
                    prep = await _call(ctx, mcp, "catia_batch", {"steps": [s.model_dump() for s in sc.setup]}, timeout=300)
                    if not prep.get("ok"):
                        detail = f"场景准备失败，没有运行：{dumps(prep)[:800]}"
                        failed = {"assertion": {"type": "scenario_setup"}, "ok": False, "error": True, "detail": detail}
                        results.append(failed | {"scenario": sc.name})
                        continue
                before = await _before(mcp, sc.assertions)
                log_i = f"{run_dir}/run_s{i}.log"
                m = await _run_once(ctx, mcp, tool, target, ts.inputs | sc.inputs, log_i, program if tool == run_tool else None)
                created += list(m.get("created") or [])
                checks = sc.assertions
                if not any(a.type in ("macro_ok", "macro_error") for a in checks):
                    checks = [Assertion(type="macro_ok"), *checks]
                v = Verifier(mcp, m, MacroLog.parse(m.get("log")), before)
                results += [await v.check(a) | {"scenario": sc.name} for a in checks]
            after = None
            if (not macro.get("ok") or log.errors) and not tc and "catia_get_tree" in {t["name"] for t in mcp.tools}:
                try:  # what the program had built when it failed: helps to see which step went wrong
                    after = [" / ".join(x for x in o if x) for o in (await snapshot(mcp))[:80]]
                except McpError as exc:
                    await ctx.trace({"kind": "error", "name": "snapshot", "ok": False, "output": str(exc)})
            finding = None
            real = [r for r in results if not r["ok"] and not r.get("error")]
            if real and macro.get("ok") and not log.errors and not _fix_assertions_first(ctx, results):
                finding = await _investigate(ctx, mcp, cv.code, real, macro.get("result") or log.results, bool(ts.scenarios))
            if tc and created:  # test data stays out of the test server once verified
                try:
                    await _call(ctx, mcp, "tc_delete_objects", {"uids": created})
                except McpError as exc:
                    await ctx.trace({"kind": "error", "name": "cleanup", "ok": False, "output": str(exc)})
            if model:
                try:
                    if not saved:
                        await _save_new_parts(ctx, mcp, opened, run_dir, model)
                    await _call(ctx, mcp, "catia_save" if saved else "catia_save_as", {} if saved else {"path": model})
                    await _call(ctx, mcp, "catia_close_document", {})
                except McpError as exc:
                    await ctx.trace({"kind": "error", "name": "cleanup", "ok": False, "output": str(exc)})
                await _close_test_documents(ctx, mcp, opened, run_dir)
        except (NodeError, McpError) as exc:
            err = str(exc)
            if run is not None:
                run.macro = {"error": err}
            await ctx.trace({"kind": "error", "name": "execute", "ok": False, "output": err})
            if opened is not None and conn.mcp.ready.is_set():  # left open, the next run meets the same part numbers
                await _close_test_documents(ctx, conn.mcp, opened, run_dir)
            # A reconnecting bridge replaces the connection object under the same node id.
            if ctx.svc.hub.conns.get(conn.node_id) is not conn or transient(err):
                n = ctx.get("execute_interruptions", 0) + 1
                ctx.update(execute_interruptions=n)
                if n >= MAX_EXECUTE_INTERRUPTIONS:
                    return await stop_with(
                        ctx,
                        "execute",
                        Blocker(
                            "interrupted",
                            f"测试过程中执行节点或 {ctx.stack.mcp} 连续中断 {n} 次（最近一次：{err[:200]}）",
                            f"如果每次都在运行程序时中断，可能是代码让 {ctx.stack.app} 崩溃，请人工检查代码；"
                            f"否则请检查执行节点、{ctx.stack.app} 和网络，然后点“重试”",
                        ),
                    )
                return Transition("execute", "waiting_node", f"执行中断（第 {n} 次），执行节点恢复后自动重试：{err}")
            if "no answer within" in err and tc:
                await _restart_mcp(ctx, conn)
                return await stop_with(
                    ctx,
                    "execute",
                    Blocker(
                        "environment",
                        f"Teamcenter 程序没有在规定时间内完成：{err}",
                        "可能是 Teamcenter 服务器响应慢、程序死循环或查询结果过多。请检查程序和测试服务器，然后点“重试”",
                    ),
                )
            if "no answer within" in err:
                await _restart_mcp(ctx, conn)
                return await stop_with(
                    ctx,
                    "execute",
                    Blocker(
                        "environment",
                        f"CATIA 没有在规定时间内完成：{err}",
                        "CATIA 可能停在对话框上，或宏运行时间过长 / 陷入死循环。"
                        "请在 CATIA 中关闭对话框（必要时等宏结束或重启 CATIA）；"
                        "如果是死循环请人工修改代码；然后点“重试”。平台已重启 catia-mcp，下次运行不会排在卡住的调用后面",
                    ),
                )
            return Transition("execute", "needs_human", f"执行出错：{exc}")
        finally:
            if loaded:  # back to the node's own tools, also after a failure
                try:
                    await conn.request("mcp_dev", {"modules": {}}, timeout=60)
                except NodeError as exc:
                    await ctx.trace({"kind": "error", "name": "mcp_dev", "ok": False, "output": str(exc)})
            conn.busy_task = None
    run.macro = {k: v for k, v in macro.items() if k != "log"} | {"catia": status.get("catia")}
    if finding:
        run.macro["investigation"] = finding
    run.log = log.text
    run.assertions = results
    run.ok = all(r["ok"] for r in results)
    run.duration_s = (datetime.now(UTC) - started).total_seconds()
    ctx.update(testspec_attempts=0, execute_interruptions=0)
    passed = sum(1 for r in results if r["ok"])
    harness.record(
        ctx.task,
        ctx.stage,
        "result",
        f"第 {cv.version} 版测试{'通过' if run.ok else '未通过'}：断言 {passed}/{len(results)} 条通过"
        + ("" if macro.get("ok") and not log.errors else "，程序运行出错"),
        "\n".join(f"- {'✓' if r['ok'] else '✗'} {_failed_text(r, ctx.spec.get('acceptance') or [])[:200]}" for r in results),
    )
    if finding:
        verdict = {"code": "代码没有做到规格要求", "test": "代码符合规格，是断言写错了", "unsure": "无法判断"}
        title = f"查看测试模型后的判断：{verdict.get(finding['verdict'], finding['verdict'])}"
        harness.record(ctx.task, ctx.stage, "think", title, finding.get("reason", ""))
    if run.ok:
        harness.record_score(ctx, cv.version, None)
        if st.require_review:
            return Transition("review", "waiting_human", "自动测试通过，请评审代码")
        return Transition("publish", "queued")
    broken = _malformed(results)
    if broken and macro.get("ok") and not log.errors and _fix_assertions_first(ctx, results):
        # the code ran; some assertions are malformed (a wrong field path, a guessed name ...): fix the test
        lines = "\n".join(f"- {dumps(r['assertion'])[:300]}\n  {r['detail'][:400]}" for r in broken[:8])
        hint_ = f"代码运行成功，但下列断言本身无法判断（字段路径、对象名或期望值写错），请按实际返回改正：\n{lines}"
        if harness.spend_test_round(ctx, hint_):
            ctx.update(assertions_fixed=True, testspec_hint=hint_)
            return Transition("testspec", "queued", f"{len(broken)} 条断言写法有误，按实际返回重新设计测试")
    blocker = run_blocker(macro, log.started or dev, results)
    if blocker and blocker.category == "verification":  # only the checks failed to run: no verdict on the code
        return await stop_with(
            ctx,
            "review",
            Blocker(
                "verification",
                blocker.reason,
                "这是测试设计或验证工具的问题，不是代码问题，已转人工评审：请在 CATIA 中核对这些验收标准后评审；"
                "需要自动验证时，可在对话中说明怎样验证再点“重试”，或在能力需求页提交缺少的只读工具",
            ),
            status="waiting_human",
        )
    if blocker:
        return await stop_with(ctx, "execute", blocker)
    if finding and finding["verdict"] == "test":  # the model as it is meets the spec: the assertions are wrong
        return await _test_redesign(ctx, finding["reason"], repaired=False)
    failed = [r for r in results if not r["ok"] and not r.get("error")]  # checks that could not run are not code failures
    runtime_error = not macro.get("ok") or log.errors
    detail = {
        "error": macro.get("error"),
        "log_errors": log.errors,
        "last_step": log.steps[-1] if log.steps else None,
        "failed_assertions": failed,
        "results": log.results,
        "log_tail": log.text[-2000:],
        **({"investigation": finding["reason"]} if finding and finding["verdict"] == "code" else {}),
        **({"model_after_failure": after} if after else {}),
        **({"stderr": (macro.get("stderr") or "")[-1500:]} if ctx.lang.is_program else {}),
    }
    summary = (
        (log.errors[0] if log.errors else macro.get("error"))
        if runtime_error
        else "；".join(_failed_text(r, ctx.spec.get("acceptance") or []) for r in failed)
    )
    if "Unknown macro function" in str(summary):
        summary = f"{summary}（CATIA 这个报错通常表示脚本编译失败：先检查语法，例如 Next 后不能带循环变量、语句必须在 Sub 内）"
    return await failure_or_stop(
        ctx,
        {
            "kind": "runtime" if runtime_error else "assertion",
            "version": cv.version,
            "summary": str(summary)[:1500],
            "detail": dumps(detail)[:6000],
            "passed": passed,
            "total": len(results),
        },
        repaired=cv.source == "repair",
    )


async def _before(mcp: McpClient, assertions: list[Assertion]) -> list | None:
    """The model's objects before a run whose assertions compare with them (model_unchanged)."""
    if not any(a.type == "model_unchanged" for a in assertions):
        return None
    if "catia_get_tree" not in {t["name"] for t in mcp.tools}:
        return None  # the assertion reports that it could not be checked
    return await snapshot(mcp)


def _malformed(results: list[dict]) -> list[dict]:
    """Assertions that could not be judged because of how they are written (not a missing tool)."""
    return [r for r in results if r.get("error") and not r.get("missing_tool")]


def _fix_assertions_first(ctx: StageContext, results: list[dict]) -> bool:
    """Malformed assertions are corrected before anything else is concluded."""
    return bool(_malformed(results))


async def _activate_test_model(ctx: StageContext, mcp: McpClient, setup: dict[str, Any]) -> None:
    results = setup.get("results") or [{}]
    name = ((results[0] or {}).get("result") or {}).get("document")
    if not name or "catia_activate_document" not in {t["name"] for t in mcp.tools}:
        return
    try:
        await _call(ctx, mcp, "catia_activate_document", {"document": name})
    except McpError as exc:
        await ctx.trace({"kind": "error", "name": "activate", "ok": False, "output": str(exc)})


async def _open_documents(mcp: McpClient) -> set[str]:
    if "catia_list_documents" not in {t["name"] for t in mcp.tools}:
        return set()
    out = await mcp.call_tool("catia_list_documents", {})
    docs = (out if isinstance(out, dict) else {}).get("documents") or []
    return {str(d.get("name") if isinstance(d, dict) else d) for d in docs}


async def _save_new_parts(ctx: StageContext, mcp: McpClient, opened: set[str], run_dir: str, model: str) -> None:
    """The parts of a test assembly are saved into the run folder before the assembly that uses them."""
    if not model.endswith(".CATProduct"):
        return
    for name in sorted(await _open_documents(mcp) - opened):
        if name.lower().endswith(".catpart"):
            await _call(ctx, mcp, "catia_save_as", {"path": f"{run_dir}/{name}", "document": name})


async def _close_test_documents(ctx: StageContext, mcp: McpClient, opened: set[str], run_dir: str) -> None:
    """Close what the test opened and is still open (a failed setup, the parts of a test assembly), so the next run
    does not meet them (CATIA refuses a part number that is already loaded). Saved into the run folder first:
    parts, then products; closing a product releases its parts."""
    before = {n.casefold() for n in opened}

    async def new_documents() -> list[str]:  # SaveAs renames a document after its file, upper-cased on R34
        return [n for n in await _open_documents(mcp) if n.casefold() not in before]

    try:
        new = await new_documents()
        if not new:
            return
        for name in sorted(new, key=lambda n: (not n.lower().endswith(".catpart"), n)):
            await _call(ctx, mcp, "catia_save_as", {"path": f"{run_dir}/{name}", "document": name})
        for name in sorted(await new_documents(), key=lambda n: (n.lower().endswith(".catpart"), n)):  # products first
            if name.casefold() in {n.casefold() for n in await _open_documents(mcp)}:
                await _call(ctx, mcp, "catia_close_document", {"document": name})
        left = await new_documents()
        if left:
            await ctx.trace({"kind": "error", "name": "cleanup", "ok": False, "output": f"测试打开的文档没能关闭：{left}"})
    except McpError as exc:
        await ctx.trace({"kind": "error", "name": "cleanup", "ok": False, "output": str(exc)})


def _setup_feedback(setup: dict[str, Any], ts: TestSpec) -> str:
    """Which preparation steps failed, with their arguments and errors, before the list of those that worked.
    The raw result used to be cut at 3000 characters: a failing last step (task 21: catia_update with
    document "product") never reached the next test design, which repeated it."""
    results = setup.get("results") or []
    args = {i: st.args for i, st in enumerate(ts.setup, 1)}
    failed = [r for r in results if r.get("ok") is False]
    lines = [f"准备步骤 {len(results)}/{setup.get('planned', len(ts.setup))} 步已执行，{len(failed)} 步失败。"]
    if setup.get("error") and not failed:
        lines.append(f"错误：{str(setup['error'])[:800]}")
    for v in setup.get("validation_errors") or []:  # rejected before anything ran (task 23: circle given as x / y / radius)
        lines.append(
            f"参数不合法（catia-mcp 在执行前拒绝了整个准备过程）：第 {v.get('step')} 步 {v.get('tool')}，"
            f"参数 {dumps(args.get(v.get('step'), {}))[:400]}\n  错误：{str(v.get('error') or '')[:800]}"
        )
    for r in failed:
        lines.append(
            f"失败：第 {r.get('step')} 步 {r.get('tool')}，参数 {dumps(args.get(r.get('step'), {}))[:400]}\n"
            f"  错误：{str(r.get('error') or r.get('result') or '')[:800]}"
        )
    done = [f"{r.get('step')}.{r.get('tool')}" for r in results if r.get("ok") is not False]
    if done:
        lines.append("成功的步骤：" + "、".join(done))
    return "\n".join(lines)


def _setup_params(mcp: McpClient, ts: TestSpec) -> str:
    """The parameters of the setup tools the design used, so the next design calls them correctly."""
    schemas = {t["name"]: t.get("inputSchema", {}).get("properties", {}) for t in mcp.tools}
    rows = [f"- {st.tool}：{', '.join(schemas[st.tool])}" for st in ts.setup if st.tool in schemas and schemas[st.tool]]
    return ("\n这些准备工具接受的参数：\n" + "\n".join(dict.fromkeys(rows))) if rows else ""


async def _investigate(
    ctx: StageContext, mcp: McpClient, code: str, failed: list[dict], returned: Any, scenarios: bool
) -> dict | None:
    """Read the test model (still open) to tell a code failure from a wrong assertion; None when undecided."""
    try:
        finding = await investigate(
            ctx.svc.llm, mcp, spec=ctx.spec, code=code, failed=failed, returned=returned, scenarios=scenarios, tracer=ctx.trace
        )
    except Exception as exc:  # noqa: BLE001 - only advice: the assertions stay the verdict
        await ctx.trace({"kind": "error", "name": "investigate", "ok": False, "output": str(exc)})
        return None
    await ctx.trace({"kind": "info", "name": "investigate", "ok": finding is not None, "output": finding})
    return finding


def _failed_text(result: dict, acceptance: list[str]) -> str:
    """A failed assertion with the acceptance criteria it checks, so repair knows what the user wanted."""
    a = result["assertion"]
    crit = "；".join(f"验收标准 {n}：{acceptance[n - 1]}" for n in a.get("criteria") or [] if 0 < n <= len(acceptance))
    where = f"[场景：{result['scenario']}] " if result.get("scenario") else ""
    return f"{where}{a['type']}: {result['detail']}" + (f"（{crit}）" if crit else "")


async def _run_once(
    ctx: StageContext,
    mcp: McpClient,
    run_tool: str,
    target: str,
    inputs: dict[str, str],
    log_path: str,
    program: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One run of the tool under test with these inputs (macro, compiled program, or catia-mcp tool).
    ``program``: the build's run arguments (a server-compiled .NET program runs from memory through the loader)."""
    st = ctx.svc.settings
    if ctx.lang.is_mcp:  # inputs are JSON values written as text; the tool's own error is the run's error
        try:
            out = await _call(ctx, mcp, run_tool, {k: _json_value(v) for k, v in inputs.items()}, timeout=st.macro_timeout_s)
        except ToolCallError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "result": out}
    if ctx.lang.is_program:
        run_args = {"path": target, "args": ["{log}", arg_text(inputs)], "log_path": log_path, "timeout_s": st.macro_timeout_s}
        run_args |= program or {}
        if ctx.lang.family == "java":
            run_args["main_class"] = ctx.lang.toolkit.MAIN_CLASS
        return await _call(ctx, mcp, run_tool, run_args, timeout=st.macro_timeout_s + 30)
    return await _call(
        ctx,
        mcp,
        "catia_run_macro",
        {"path": target, "function": TEST_ENTRY, "args": ["{log}", arg_text(inputs)], "log_path": log_path},
        timeout=st.macro_timeout_s,
    )


def _json_value(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


async def _restart_mcp(ctx: StageContext, conn: NodeConnection) -> None:
    """A tool call timed out: catia-mcp is still blocked in CATIA. Restart it so later calls do not queue behind it
    (this does not stop a macro still running inside CATIA)."""
    try:
        await conn.request("restart_mcp", {}, timeout=30)
        await ctx.trace({"kind": "tool", "name": "restart_mcp", "ok": True})
    except NodeError as exc:
        await ctx.trace({"kind": "error", "name": "restart_mcp", "ok": False, "output": str(exc)})


def _shown(key: str, value: Any) -> Any:
    if key == "stdin_b64":
        return "（程序，从内存运行）"
    if key == "env":  # the run token is a credential
        return {k: ("***" if k == runtime_ai.ENV_TOKEN else v) for k, v in value.items()}
    return value


async def _call(ctx: StageContext, mcp, tool: str, args: dict[str, Any], timeout: float = 120) -> dict[str, Any]:
    t0 = datetime.now(UTC)
    ok, out = True, None
    try:
        if tool == ctx.stack.run_program_tool:  # the program may ask the AI during this run (Kbe.Ask / Look / Agent)
            conn = next((c for c in ctx.svc.hub.conns.values() if c.mcp is mcp), None)
            spec = next((t for t in getattr(mcp, "tools", []) if t.get("name") == tool), None)
            async with runtime_ai.program_env(conn, spec, ctx.task.id, f"任务 #{ctx.task.id}") as extra:
                args = args | extra
                out = await mcp.call_tool(tool, args, timeout=timeout)
        else:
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
                "input": {k: _shown(k, v) for k, v in args.items()},
                "output": out,
                "duration_ms": int((datetime.now(UTC) - t0).total_seconds() * 1000),
            }
        )


# =================================================================== publish
async def stage_publish(ctx: StageContext) -> Transition:
    st = ctx.svc.settings
    cv = await ctx.latest_code()
    title = ctx.spec.get("title") or ctx.req.title
    name = module_name(title, f"KBE_Tool_{ctx.req.id}")
    n = (await ctx.s.execute(select(func.max(ToolRelease.version)).where(ToolRelease.requirement_id == ctx.req.id))).scalar_one()
    version = (n or 0) + 1
    opt = ctx.get("optimizing") or {}
    notes = f"优化（基于 v{opt['release_version']}）：{opt['request']}" if opt else "首次发布" if version == 1 else "重新发布"
    readme = _readme(ctx, title, version)
    if ctx.lang.is_mcp:
        name = ctx.mcp_module()
        files = {f"{name}.py": cv.code, "README.md": readme}
    elif ctx.lang.is_compiled:
        files = ctx.lang.toolkit.deliverables(cv.code, ctx.lang.key, readme)
    elif ctx.lang.family == "python":
        files = pyauto.deliverables(cv.code, title, readme, ctx.task.id, cv.version)
    else:
        files = deliverables(name, title, cv.code, readme, ctx.task.id, cv.version)
    rel_dir = Path(st.data_dir) / "releases" / f"req{ctx.req.id}" / f"v{version}"
    rel_dir.mkdir(parents=True, exist_ok=True)
    stored = {}
    for fname, content in files.items():
        enc = "utf-8" if fname.endswith((".md", ".cmd", ".java", ".py")) else "utf-8-sig"
        (rel_dir / fname).write_text(content, encoding=enc)
        stored[fname] = str(rel_dir / fname)
    if ctx.lang.is_dotnet:  # Java tools are released as sources + build.cmd (the SOA jars are not ours to ship)
        stored |= await _fetch_binaries(ctx, cv, rel_dir)
    if ctx.get("test_spec"):
        (rel_dir / "test_spec.json").write_text(dumps(ctx.get("test_spec")), encoding="utf-8")
        stored["test_spec.json"] = str(rel_dir / "test_spec.json")
    ctx.s.add(
        ToolRelease(
            requirement_id=ctx.req.id,
            task_id=ctx.task.id,
            code_version_id=cv.id,
            name=name,
            version=version,
            files=stored,
            released_by=ctx.task.owner_id,
            notes=notes,
        )
    )
    await ctx.s.flush()
    ctx.req.current_release_id = (
        await ctx.s.execute(select(func.max(ToolRelease.id)).where(ToolRelease.requirement_id == ctx.req.id))
    ).scalar_one()
    if opt:  # the optimisation is published: nothing left to cancel
        ctx.pop("optimizing")
    await _learn(ctx, cv, title)
    saved = await _save_recipe_reference(ctx, cv, version)
    if ctx.lang.is_mcp:
        tools = await _adopt_module(ctx, cv, title)
        return Transition("done", "done", f"已采用 {name}（{'、'.join(tools)}），等待管理员构建并发布 catia-mcp")
    return Transition("done", "done", f"已发布 {name} v{version}{saved}")


async def _save_recipe_reference(ctx: StageContext, cv: CodeVersion, version: int) -> str:
    """A task started from a recipe ("生成参考程序"): the published, tested program becomes its reference."""
    doc_id = (ctx.get("recipe_ref") or {}).get("doc_id")
    doc = await ctx.s.get(KnowledgeDoc, doc_id) if doc_id else None
    if doc is None or doc.kind != "recipe":
        return ""
    text = await ctx.svc.kb.document_text(ctx.s, doc.id)
    meta = {"task_id": ctx.task.id, "requirement_id": ctx.req.id, "release": version, "code_version": cv.version}
    recipe_refs.save(ctx.svc.settings, doc, text, ctx.lang.key, cv.code, meta)
    return f"；已保存为配方《{doc.title}》的参考程序"


async def _adopt_module(ctx: StageContext, cv: CodeVersion, title: str) -> list[str]:
    """A reviewed catia-mcp module goes into the next catia-mcp package: the administrators build and publish it."""
    module = ctx.mcp_module()
    tools = list(((cv.check or {}).get("stats") or {}).get("tools") or [])
    row = (await ctx.s.execute(select(GeneratedTool).where(GeneratedTool.module == module))).scalar_one_or_none()
    if row is None:
        row = GeneratedTool(module=module, created_by=ctx.task.owner_id)
        ctx.s.add(row)
    row.request_id = ctx.req.capability_request_id
    row.code, row.tool_names, row.status = cv.code, tools, "approved"
    row.summary = f"需求 #{ctx.req.id}「{title}」任务 #{ctx.task.id} 第 {cv.version} 版"
    row.check = {"ok": True, "errors": [], "warnings": [], "tools": tools}
    names = "、".join(tools)
    req = await ctx.s.get(CapabilityRequest, ctx.req.capability_request_id) if ctx.req.capability_request_id else None
    if req is not None and req.status in ("open", "accepted"):
        # published (and the waiting tasks resumed) once a node runs a package with these tools
        req.status, req.tool_names = "accepted", tools
    ctx.s.add(
        Notification(
            user_id=None,
            kind="mcp_module",
            title=f"catia-mcp 新工具待发布：{names}",
            body=f"需求 #{ctx.req.id}「{title}」已通过测试和评审，模块 {module} 已采用。"
            "请在「能力需求与通知 → AI 生成工具」中构建并发布 catia-mcp 新版本"
            + (f"；发布后能力需求 #{req.id} 的任务会自动继续。" if req is not None else "。"),
            link="/capabilities?tab=toolgen",
        )
    )
    return tools


async def _fetch_binaries(ctx: StageContext, cv: CodeVersion, rel_dir: Path) -> dict[str, str]:
    """KbeTool.exe + Kbe.Runtime.dll of the tested version: compiled on the server again, or copied from the node that
    built them (sources and build.cmd are always released)."""
    names = (f"{ctx.lang.toolkit.ASSEMBLY}.exe", "Kbe.Runtime.dll")
    if ctx.server_compiler():
        res = await _build(ctx, None, cv.code, "", run=False, keep=True)
        if not res.get("ok"):
            return {}
        tool, runtime = dotnet_build.unpack(res["payload"])[::-1]
        for fname, data in zip(names, (tool, runtime), strict=True):
            (rel_dir / fname).write_bytes(data)
        return {fname: str(rel_dir / fname) for fname in names}
    run = (
        await ctx.s.execute(
            select(TestRun).where(TestRun.code_version_id == cv.id, TestRun.ok.is_(True)).order_by(TestRun.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    conn = ctx.node()
    out: dict[str, str] = {}
    if run is None or conn is None:
        return out
    for fname in names:
        try:
            data = await conn.get_file(f"{run.run_dir}/bin/{fname}")
        except NodeError as exc:
            await ctx.trace({"kind": "error", "name": "fetch_binary", "ok": False, "output": str(exc)})
            continue
        if data:
            (rel_dir / fname).write_bytes(data)
            out[fname] = str(rel_dir / fname)
    return out


def _readme(ctx: StageContext, title: str, version: int) -> str:
    spec = ctx.spec
    lines = [f"# {title}（v{version}）", "", spec.get("summary", ""), "", "## 输入参数", ""]
    lines += [
        f"- `{p['name']}`（{p['type']}）：{p.get('description', '')}，默认 {p.get('default')}" for p in spec.get("inputs", [])
    ]
    lines += ["", "## 前提条件", ""] + [f"- {x}" for x in spec.get("preconditions", [])]
    lines += ["", "## 功能", ""] + [f"{i}. {x}" for i, x in enumerate(spec.get("behaviour", []), 1)]
    lines += ["", "## 使用方法", ""]
    if ctx.lang.family == "java":
        lines += [
            "- 需要 JDK 11 以上和 Teamcenter SOA 客户端库：设置环境变量 `SOA_LIBS` 为 SOA jar 所在目录，运行 `build.cmd` 编译。",
            "- 运行前设置 `KBE_TC_HOST`、`KBE_TC_USER`、`KBE_TC_PASSWORD`（以及需要时的 `KBE_TC_GROUP`、`KBE_TC_ROLE`），"
            '然后 `run.cmd run.log "参数名=值;参数名=值"`。账号不写在代码里。',
            "- 也可以通过 KBE 平台的 Teamcenter 执行节点（teamcenter-mcp 的 tc_run_program）运行。",
        ]
    elif ctx.lang.family == "python":
        lines += [
            "- 需要 Python 3.8 以上和 pywin32（`pip install pywin32`）。",
            "- 先启动 CATIA 并打开模型，然后运行 `python KbeTool.py`（交互运行，参数在对话框中输入）。",
        ]
    elif ctx.lang.is_dotnet:
        lines += [
            "- 先启动 CATIA 并打开模型，然后双击 `KbeTool.exe`（与 `Kbe.Runtime.dll` 放在同一目录）。",
            "- 需要重新编译时运行 `build.cmd`（使用 Windows 自带的 .NET Framework 编译器）。",
        ]
    else:
        lines += [
            "- CATScript：在 CATIA 中 工具 → 宏 → 宏，选择 .CATScript 文件运行 `CATMain`。",
            "- VBA：在 VBA 编辑器中导入 .bas 模块，运行 `CATMain`。",
        ]
    lines += ["", f"由 KBE 平台生成（{ctx.lang.label}）：需求 #{ctx.req.id}，任务 #{ctx.task.id}。"]
    return "\n".join(lines) + "\n"


async def _learn(ctx: StageContext, cv: CodeVersion, title: str) -> None:
    """Continuous improvement without training: successful cases and repair experience go back into RAG.
    They wait as 'pending' until an administrator approves them on the knowledge review page; only approved
    knowledge is retrieved."""
    status = "pending"
    kb = ctx.svc.kb
    case = (
        f"需求：{ctx.req.title}\n{ctx.req.description}\n\n规格摘要：{ctx.spec.get('summary', '')}\n"
        f"功能：{'；'.join(ctx.spec.get('behaviour', []))}\n\n语言：{ctx.lang.label}\n```{ctx.lang.fence}\n{cv.code}\n```"
    )
    learned = []
    doc = await kb.add_document(
        ctx.s,
        kind="case",
        title=f"案例：{title}（{ctx.lang.label}）",
        content="",
        source=f"task:{ctx.task.id}",
        origin="auto",
        meta={"task_id": ctx.task.id, "requirement_id": ctx.req.id, "language": ctx.lang.key, "code_version": cv.version},
        chunks=[case[:6000]],
        status=status,
        language=ctx.lang.key,
        stack=ctx.stack.key,
    )
    learned.append(doc.title)
    versions = (
        (await ctx.s.execute(select(CodeVersion).where(CodeVersion.task_id == ctx.task.id).order_by(CodeVersion.version)))
        .scalars()
        .all()
    )
    passed = set(
        (await ctx.s.execute(select(TestRun.code_version_id).where(TestRun.task_id == ctx.task.id, TestRun.ok))).scalars()
    )
    notes = {v.version: _notes(v) for v in versions}
    # the failure each version ran into, as recorded by the next repair / human edit
    recorded = [n["failure"] for n in notes.values() if isinstance(n.get("failure"), dict)]
    failed = {f["version"]: f for f in recorded if isinstance(f.get("version"), int)}
    previous: CodeVersion | None = None
    for v in versions:
        fixed = notes[v.version].get("failure") or {}
        prev, previous = previous, v
        if v.source not in ("repair", "human") or not fixed or fixed.get("kind") == "review":
            continue
        # only fixes that worked: the version passed a test, or its next failure is a different one
        own = failed.get(v.version)
        if not (v.id in passed or (own is not None and _signature(own) != _signature(fixed))):
            continue
        if v.source == "repair":
            explanation = notes[v.version].get("explanation", "")
        else:
            explanation = await _human_fix(ctx, fixed, prev.code if prev else "", v.code, notes[v.version].get("note", ""))
        text = (
            f"语言：{ctx.lang.label}\n错误类型：{FAILURE_NAMES.get(fixed.get('kind', ''), fixed.get('kind'))}\n"
            f"错误：{fixed.get('summary', '')[:800]}\n原因与修复：{explanation[:1200]}"
        )
        doc = await kb.add_document(
            ctx.s,
            kind="errorfix",
            title=f"修复经验：{fixed.get('summary', '')[:60]}",
            content="",
            source=f"task:{ctx.task.id}:v{v.version}",
            origin="auto",
            meta={"task_id": ctx.task.id, "failure_kind": fixed.get("kind"), "code_version": v.version, "fixed_by": v.source},
            chunks=[text],
            status=status,
            language=ctx.lang.key,
            stack=ctx.stack.key,
        )
        learned.append(doc.title)
    if ctx.lang.key in RECIPE_LANGS:
        try:  # the call chain of a tool tested in CATIA, for later C# / Python tasks (language neutral)
            recipe = await recipes.draft(
                ctx.svc,
                ctx.s,
                origin="task",
                material=f"{title}\n{ctx.spec.get('summary', '')}\n\n```{ctx.lang.fence}\n{cv.code}\n```",
                title=title,
                source=f"task:{ctx.task.id}",
                meta={"task_id": ctx.task.id, "code_version": cv.version, "language": ctx.lang.key},
                tracer=ctx.trace,
            )
            if recipe is not None:
                learned.append(recipe.title)
        except LLMError as exc:
            await ctx.trace({"kind": "error", "name": "recipe", "ok": False, "output": str(exc)})
    await ctx.trace(
        {
            "kind": "info",
            "name": "learn",
            "output": {"documents": learned, "status": status},
        }
    )


def _notes(v: CodeVersion) -> dict[str, Any]:
    """Repair notes are {failure, explanation}; human edits {note, failure}; older human edits plain text."""
    try:
        n = json.loads(v.notes or "{}")
    except json.JSONDecodeError:
        return {"note": v.notes}
    return n if isinstance(n, dict) else {}


async def _human_fix(ctx: StageContext, failure: dict[str, Any], before: str, after: str, note: str) -> str:
    """What a designer's edit changed and why it fixed the failure, in a few sentences (from the diff)."""
    diff = "\n".join(difflib.unified_diff(before.splitlines(), after.splitlines(), "修改前", "修改后", n=2, lineterm=""))[:8000]
    user = (
        f"错误：{failure.get('summary', '')}\n\n错误详情（节选）：\n{str(failure.get('detail', ''))[-1500:]}\n\n"
        f"设计师的说明：{note or '（无）'}\n\n代码改动（unified diff）：\n{diff}"
    )
    try:
        msg = await ctx.svc.llm.chat(
            [{"role": "system", "content": prompts.load("learn_fix")}, {"role": "user", "content": user}],
            purpose="learn_fix",
            tracer=ctx.trace,
        )
        text = str(msg.get("content") or "").strip()
    except Exception as exc:  # noqa: BLE001 - learning must not block publishing
        await ctx.trace({"kind": "error", "name": "learn_fix", "ok": False, "output": str(exc)})
        text = ""
    return text or f"人工修复。{note}\n改动：\n{diff[:1000]}"


STAGES = {
    "spec": stage_spec,
    "approach": stage_approach,
    "plan": stage_plan,
    "generate": stage_generate,
    "check": stage_check,
    "repair": stage_repair,
    "testspec": stage_testspec,
    "execute": stage_execute,
    "publish": stage_publish,
}
