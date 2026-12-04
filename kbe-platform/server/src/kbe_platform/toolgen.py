"""AI-generated catia-mcp tools.

An administrator starts from a capability request. The model writes one catia-mcp tool module that follows the
catia-mcp conventions (``@tool`` functions whose first parameter is the CATIA ``Session``), learning them from the
catia-mcp source itself: the session / reference helpers, the shared parameter types, an example module and the
list of existing tools. The module is checked statically (allowed imports, no file / process / eval access, tool
names, docstrings, no duplicates) and then imported in a separate interpreter together with the real catia-mcp
registry, which builds every tool's argument schema.

The administrator reviews and edits the code and approves it. A build copies the catia-mcp source, adds every
approved module, runs ``scripts/build_package.py`` (compiled with Nuitka; a source package only for demos) and
registers the result like an uploaded package, so it is published to the nodes the usual way. The capability
request is accepted with the new tool names, and ``capabilities.on_node_tools`` publishes it once a node runs them.

Generated code never runs on the platform server other than the import check (module level only); it runs in
CATIA on a designer PC after an administrator approved it.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
import shutil
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import prompts
from .config import Settings
from .llm.models_file import REPO_ROOT
from .models import CapabilityRequest, GeneratedTool

log = logging.getLogger("kbe.toolgen")

ALLOWED_IMPORTS = {
    "__future__",
    "typing",
    "math",
    "re",
    "json",
    "datetime",
    "collections",
    "itertools",
    "functools",
    "dataclasses",
    "enum",
    "statistics",
    "pydantic",
}
ALLOWED_TEXT = ", ".join(sorted(ALLOWED_IMPORTS))
ALLOWED_RELATIVE = ("core", "registry", "config", "tools")  # ..core.x, ..registry, ..config; . / ._types / .measure
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint", "globals", "vars"}
FORBIDDEN_ATTRS = {"__globals__", "__builtins__", "__subclasses__", "__code__", "__dict__"}
MODULE = re.compile(r"^gen_[a-z0-9_]{1,60}$")
CODE_BLOCK = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)

# Run in a fresh interpreter: the real catia-mcp registry plus the generated module, as part of the package.
IMPORT_CHECK = r"""
import importlib.util, json, sys
sys.path.insert(0, sys.argv[1])
from catia_mcp.config import ALL_TOOLSETS
from catia_mcp.registry import load_all
before = set(load_all())
spec = importlib.util.spec_from_file_location("catia_mcp.tools." + sys.argv[2], sys.argv[3])
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
out, errors = [], []
for name, t in load_all().items():
    if name in before:
        continue
    if t.group not in ALL_TOOLSETS:
        errors.append(f"{name}: group '{t.group}' is not a catia-mcp toolset {list(ALL_TOOLSETS)}")
    schema = t.model.model_json_schema()
    out.append({"name": name, "group": t.group, "tier": t.tier, "destructive": t.destructive,
                "description": t.description, "parameters": schema.get("properties", {}),
                "required": schema.get("required", [])})
print(json.dumps({"tools": out, "errors": errors}, ensure_ascii=False))
"""


def source_dir(settings: Settings) -> Path | None:
    """The catia-mcp checkout (src/catia_mcp + scripts/build_package.py), or None."""
    for d in (settings.catia_mcp_src, REPO_ROOT / "catia-mcp"):
        if d and (Path(d) / "src" / "catia_mcp" / "registry.py").is_file():
            return Path(d)
    return None


def compiler_available() -> bool:
    return find_spec("nuitka") is not None


def base_version(src: Path) -> str:
    m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", (src / "src" / "catia_mcp" / "__init__.py").read_text("utf-8"))
    return m.group(1) if m else "0"


# --- what the model learns about catia-mcp ------------------------------------------------------------------------


def _tool_functions(tree: ast.Module) -> Iterable[tuple[ast.FunctionDef, ast.Call]]:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for d in node.decorator_list:
                if isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "tool":
                    yield node, d


def existing_tools(src: Path, skip: Iterable[str] = ()) -> dict[str, str]:
    """name -> 'group/tier: first doc line' of the tools in the catia-mcp source (without the skipped modules)."""
    out: dict[str, str] = {}
    for f in sorted((src / "src" / "catia_mcp" / "tools").glob("*.py")):
        if f.stem in skip:
            continue
        for fn, deco in _tool_functions(ast.parse(f.read_text("utf-8"))):
            group = deco.args[0].value if deco.args and isinstance(deco.args[0], ast.Constant) else "?"
            tier = next((k.value.value for k in deco.keywords if k.arg == "tier" and isinstance(k.value, ast.Constant)), "write")
            out[fn.name] = f"{group}/{tier}: {(ast.get_docstring(fn) or '').splitlines()[0] if ast.get_docstring(fn) else ''}"
    return out


def _api_summary(path: Path) -> str:
    """Public functions / methods / classes of a module: signature and first doc line."""
    tree = ast.parse(path.read_text("utf-8"))
    lines: list[str] = []

    def sig(fn: ast.FunctionDef, indent: str) -> None:
        if fn.name.startswith("_") and fn.name != "__init__":
            return
        doc = (ast.get_docstring(fn) or "").splitlines()
        ret = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
        lines.append(f"{indent}def {fn.name}({ast.unparse(fn.args)}){ret}" + (f"  # {doc[0]}" if doc else ""))

    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            sig(node, "")
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            doc = (ast.get_docstring(node) or "").splitlines()
            lines.append(f"class {node.name}({', '.join(ast.unparse(b) for b in node.bases)})" + (f"  # {doc[0]}" if doc else ""))
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    sig(item, "    ")
    return "\n".join(lines)


def conventions(src: Path) -> dict[str, str]:
    pkg = src / "src" / "catia_mcp"
    toolsets = (pkg / "config.py").read_text("utf-8").split("ALL_TOOLSETS = (", 1)[1].split(")", 1)[0]
    modules = ("core/session.py", "core/refs.py", "core/errors.py", "core/com.py")
    return {
        "api": "\n\n".join(f"# catia_mcp/{p}\n{_api_summary(pkg / p)}" for p in modules),
        "types": (pkg / "tools" / "_types.py").read_text("utf-8"),
        "example": (pkg / "tools" / "measure.py").read_text("utf-8")[:7000],
        "toolsets": ", ".join(re.findall(r'"(\w+)"', toolsets)),
    }


def extract_code(text: str) -> str:
    blocks = CODE_BLOCK.findall(text or "")
    return max(blocks, key=len).strip() + "\n" if blocks else ""


def module_name(tools: list[str]) -> str:
    base = tools[0].removeprefix("catia_") if tools else "tool"
    return ("gen_" + re.sub(r"[^a-z0-9_]", "_", base.lower()))[:64]


# --- checks -------------------------------------------------------------------------------------------------------


def static_check(code: str, existing: dict[str, str]) -> dict[str, Any]:
    """Errors block approval; warnings are shown. Also returns the tool names found."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return {"ok": False, "errors": [f"语法错误：第 {exc.lineno} 行：{exc.msg}"], "warnings": [], "tools": []}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    errors.append(f"第 {node.lineno} 行：不允许导入 {a.name}（只能用 catia-mcp 内部模块和 {ALLOWED_TEXT}）")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level == 0 and mod.split(".")[0] not in ALLOWED_IMPORTS:
                errors.append(f"第 {node.lineno} 行：不允许导入 {mod}")
            elif node.level == 2 and mod.split(".")[0] not in ALLOWED_RELATIVE:
                errors.append(f"第 {node.lineno} 行：不允许导入 ..{mod}")
            elif node.level > 2:
                errors.append(f"第 {node.lineno} 行：相对导入层级过深")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            errors.append(f"第 {node.lineno} 行：不允许调用 {node.func.id}()")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            errors.append(f"第 {node.lineno} 行：不允许访问 {node.attr}")
    tools: list[str] = []
    for fn, deco in _tool_functions(tree):
        tools.append(fn.name)
        if not fn.name.startswith("catia_"):
            errors.append(f"{fn.name}：工具名必须以 catia_ 开头")
        if fn.name in existing:
            errors.append(f"{fn.name}：catia-mcp 中已有同名工具（{existing[fn.name]}）")
        if not fn.args.args or fn.args.args[0].arg != "s":
            errors.append(f"{fn.name}：第一个参数必须是 s: Session")
        if not ast.get_docstring(fn):
            errors.append(f"{fn.name}：缺少说明（docstring），助手和测试设计靠它找到这个工具")
        tier = next((k.value.value for k in deco.keywords if k.arg == "tier" and isinstance(k.value, ast.Constant)), "write")
        if tier != "read" and fn.name.startswith(("catia_get_", "catia_list_", "catia_measure", "catia_read_")):
            warnings.append(f"{fn.name}：名字像只读工具，但 tier={tier}（修改模型的工具会先请设计师确认）")
        if tier in ("macro", "dangerous"):
            warnings.append(f"{fn.name}：tier={tier}，只有放开到该安全级别的执行节点才会提供")
    if not tools:
        errors.append("没有找到 @tool 装饰的工具函数")
    if len(tools) != len(set(tools)):
        errors.append("工具名重复")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "tools": tools}


async def import_check(src: Path, module: str, code: str, work: Path) -> dict[str, Any]:
    """Import the module with the real catia-mcp registry in another interpreter: schemas, group names."""
    work.mkdir(parents=True, exist_ok=True)
    path = work / f"{module}.py"
    path.write_text(code, encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-c", IMPORT_CHECK, str(src / "src"), module, str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 60)
    except TimeoutError:
        proc.kill()
        return {"ok": False, "errors": ["导入检查超时（模块加载时不应执行耗时操作）"], "tools": []}
    if proc.returncode != 0:
        tail = err.decode("utf-8", "replace").strip().splitlines()[-6:]
        return {"ok": False, "errors": ["导入失败：\n" + "\n".join(tail)], "tools": []}
    data = json.loads(out.decode("utf-8").strip().splitlines()[-1])
    return {"ok": not data["errors"], "errors": data["errors"], "tools": data["tools"]}


async def check(src: Path, module: str, code: str, work: Path) -> dict[str, Any]:
    st = static_check(code, existing_tools(src, skip=[module]))
    result = {**st, "imported": []}
    if st["ok"]:
        imp = await import_check(src, module, code, work)
        result["errors"] = imp["errors"]
        result["imported"] = imp["tools"]
        result["ok"] = imp["ok"]
    result["checked_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return result


# --- build ----------------------------------------------------------------------------------------------------------


def prepare_build(src: Path, modules: dict[str, str], work: Path) -> Path:
    """A copy of the catia-mcp source with the generated modules registered in tools/__init__.py."""
    shutil.rmtree(work, ignore_errors=True)
    root = work / "catia-mcp"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "build", "dist", "*.egg-info")
    shutil.copytree(src / "src", root / "src", ignore=ignore)
    shutil.copytree(src / "scripts", root / "scripts", ignore=ignore)
    tools = root / "src" / "catia_mcp" / "tools"
    lines = []
    for module, code in sorted(modules.items()):
        (tools / f"{module}.py").write_text(code, encoding="utf-8")
        lines.append(f"from . import {module}  # noqa: F401,E402 - generated on the KBE platform")
    init = tools / "__init__.py"
    init.write_text(init.read_text("utf-8").rstrip() + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return root


async def run_build(root: Path, version: str, compiled: bool, dist: Path, log_line) -> Path:
    cmd = [sys.executable, str(root / "scripts" / "build_package.py"), "--version", version, "--dist", str(dist)]
    if not compiled:
        cmd.append("--source-for-testing")
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=str(root), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    assert proc.stdout is not None
    async for raw in proc.stdout:
        log_line(raw.decode("utf-8", "replace").rstrip())
    if await proc.wait() != 0:
        raise RuntimeError(f"build_package.py 退出码 {proc.returncode}")
    zips = sorted(dist.glob("catia-mcp-*.zip"), key=lambda p: p.stat().st_mtime)
    if not zips:
        raise RuntimeError("构建没有生成包")
    return zips[-1]


# ------------------------------------------------------------------ drafting (admin page and the workflow's mcp stage)
ATTEMPTS = 2  # one more try with the check errors when the first module fails them


def work_dir(settings: Settings) -> Path:
    return Path(settings.data_dir) / "toolgen"


def request_text(req: CapabilityRequest, extra: str = "") -> str:
    parts = [f"标题：{req.title}", f"说明：{req.description}"]
    d = {k: v for k, v in (req.details or {}).items() if v}
    if d:
        parts.append("提出时的情况：" + json.dumps(d, ensure_ascii=False)[:3000])
    if extra:
        parts.append(f"补充：{extra}")
    return "\n".join(parts)


async def write(svc: Any, src: Path, request: str, module_hint: str | None, tracer: Any) -> tuple[str, str, dict[str, Any], str]:
    """Ask the model for a module; retry once with the check errors. Returns code, summary, check, module."""
    conv = conventions(src)
    feedback, code, summary, result, module = "", "", "", {}, module_hint or "gen_tool"
    for attempt in range(ATTEMPTS):
        existing = existing_tools(src, skip=[module_hint] if module_hint else [])
        user = prompts.render(
            "toolgen",
            request=request,
            existing="\n".join(f"- {n}（{d}）" for n, d in sorted(existing.items())),
            feedback=feedback,
            **conv,
        )
        msg = await svc.llm.chat([{"role": "user", "content": user}], purpose="toolgen", tracer=tracer)
        text = msg.get("content") or ""
        code = extract_code(text)
        summary = CODE_BLOCK.sub("", text).strip()[:2000]
        if not code:
            result = {"ok": False, "errors": ["模型没有输出 python 代码块"], "warnings": [], "tools": [], "imported": []}
            feedback = "\n## 上一次的问题\n上一次的回答里没有 ```python 代码块，请输出完整模块。\n"
            continue
        module = module_hint or module_name(static_check(code, {})["tools"])
        result = await check(src, module, code, work_dir(svc.settings) / "check")
        if result["ok"]:
            break
        log.info("generated tool failed its check (attempt %d): %s", attempt + 1, result["errors"])
        feedback = (
            "\n## 上一次生成的模块没有通过检查，请修正后重新输出完整模块\n"
            + "\n".join(f"- {e}" for e in result["errors"])
            + f"\n\n上一次的代码：\n```python\n{code}\n```\n"
        )
    return code, summary, result, module


async def unique_module(s: AsyncSession, module: str, own_id: int | None) -> str:
    taken = {m for (m,) in (await s.execute(select(GeneratedTool.module).where(GeneratedTool.id != (own_id or 0)))).all()}
    name, n = module, 2
    while name in taken:
        name, n = f"{module}_{n}", n + 1
    return name


async def draft(
    svc: Any, s: AsyncSession, src: Path, req: CapabilityRequest, user_id: int, extra: str = "", tracer: Any = None
) -> GeneratedTool:
    """Write (or rewrite) the draft module for a capability request; the administrator reviews it."""
    row = (
        await s.execute(select(GeneratedTool).where(GeneratedTool.request_id == req.id, GeneratedTool.status == "draft"))
    ).scalar_one_or_none()
    code, summary, result, module = await write(
        svc, src, request_text(req, extra), row.module if row else None, tracer or svc.tracer(None, "toolgen")
    )
    if row is None:
        row = GeneratedTool(request_id=req.id, created_by=user_id, module=await unique_module(s, module, None))
        s.add(row)
    row.code, row.summary, row.check, row.tool_names = code, summary, result, result.get("tools", [])
    await s.flush()
    return row
