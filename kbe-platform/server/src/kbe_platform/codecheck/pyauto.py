"""Standalone Python Automation programs (pywin32): static check, assembly with the runtime, release files.

The tool's code defines ``run()``; the platform appends the runtime (class ``Kbe``) and the start-up lines, and the
node runs the single file with catia-mcp ``catia_run_program`` (``python KbeTool.py <log> <args>``).
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from typing import Any

from ..config import ASSETS_DIR
from .apimodel import ApiModel
from .checker import CheckResult, Issue, _suggest
from .pycom import unknown_members

PY_DIR = ASSETS_DIR / "python"
SCRIPT = "KbeTool.py"
ALLOWED_IMPORTS = {"math", "re", "json", "time", "datetime", "collections", "itertools", "functools"}
FORBIDDEN_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "print", "globals", "locals"}
RESERVED = {"Kbe", "KbeHost", "KbeError", "KbeEnvironmentError"}


def helpers() -> dict[str, Any]:
    return json.loads((PY_DIR / "kbe_lib.json").read_text(encoding="utf-8"))["functions"]


def asset(name: str) -> str:
    return (PY_DIR / name).read_text(encoding="utf-8")


def lint(code: str, api: ApiModel) -> CheckResult:
    issues: list[Issue] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        issues.append(Issue("error", "syntax", exc.lineno or 0, f"语法错误：{exc.msg}"))
        return CheckResult(ok=False, issues=issues, stats={"stage": "static", "errors": 1})
    known = helpers()
    has_run = False
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for m in mods:
                if m.split(".")[0] not in ALLOWED_IMPORTS:
                    issues.append(
                        Issue("error", "import", line, f"不允许导入 {m}", "只能导入 " + "、".join(sorted(ALLOWED_IMPORTS)))
                    )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            hint = "提示用 Kbe.message，输入用 Kbe.arg" if node.func.id in ("print", "input") else ""
            issues.append(Issue("error", "forbidden", line, f"不允许调用 {node.func.id}()", hint))
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if node.name in RESERVED:
                issues.append(Issue("error", "reserved", line, f"不要定义 {node.name}：运行时已提供"))
            if isinstance(node, ast.FunctionDef) and node.name == "run" and node in tree.body:
                has_run = True
                if node.args.args:
                    issues.append(Issue("error", "contract", line, "run() 不能有参数：输入用 Kbe.arg 读取"))
        elif isinstance(node, ast.If) and "__name__" in ast.unparse(node.test):
            issues.append(Issue("error", "contract", line, '不要写 if __name__ == "__main__"：平台会加上启动代码'))
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "Kbe":
            if node.attr not in known:
                issues.append(
                    Issue("error", "helper-unknown", line, f"KBE 函数库中没有 Kbe.{node.attr}", _suggest(node.attr, list(known)))
                )
    if not has_run:
        issues.append(Issue("error", "contract", 1, "没有入口函数 def run():"))
    issues += unknown_members(code, api)
    errors = sum(1 for i in issues if i.severity == "error")
    return CheckResult(ok=errors == 0, issues=issues, stats={"stage": "static", "errors": errors})


def assemble(code: str, *, title: str = "", task_id: int | None = None, version: int | None = None) -> str:
    """One file: header, the tool's code, the runtime, start-up lines (error lines refer to the tool's code)."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    header = [
        "# -*- coding: utf-8 -*-",
        f"# KBE 工具：{title}" if title else "# KBE 工具",
        f"# 由 KBE 平台生成  {stamp}" + (f"  task={task_id} v{version}" if task_id else ""),
        "# 交互运行：python KbeTool.py    自动测试：python KbeTool.py <logPath> <argText>（需要 Python 3 + pywin32）",
    ]
    body = code.strip("\n")
    first = len(header) + 1
    last = first + body.count("\n")
    footer = [
        f"_KBE_USER = ({first}, {last})",
        "if __name__ == '__main__':",
        "    sys.exit(KbeHost.run(sys.argv[1:], run))",
    ]
    return "\n".join([*header, body, "", asset("kbe_runtime.py").rstrip("\n"), "", *footer]) + "\n"


def deliverables(code: str, title: str, readme: str, task_id: int, version: int) -> dict[str, str]:
    return {SCRIPT: assemble(code, title=title, task_id=task_id, version=version), "README.md": readme}
