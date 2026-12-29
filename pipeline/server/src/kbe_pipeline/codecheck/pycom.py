"""CATIA members a catia-mcp module (Python) uses that the R34 type library does not have.

COM members are PascalCase: ``hb.SetCurve(1, ref)``, ``getattr(blend, "FirstCurve")``, ``safe_get(x, "Name")``.
Python has no static types, so the check is by name only: a member name that no interface of the type library has
cannot work on any object. Only meaningful with the complete type library (``ApiModel.complete``)."""

from __future__ import annotations

import ast
import re

from .apimodel import ApiModel
from .checker import Issue, _suggest

_PASCAL = re.compile(r"^[A-Z][A-Za-z0-9]{2,}$")
_ALL_CAPS = re.compile(r"^[A-Z0-9_]+$")
# calls whose string argument is a member name of a COM object
_BY_NAME = {"getattr", "setattr", "hasattr", "safe_get", "safe_set", "vbs_array", "vbs_call", "invoke"}


def _imported(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
    return names


def _root(node: ast.expr) -> str:
    while isinstance(node, ast.Attribute):
        node = node.value
    if isinstance(node, ast.Call):
        return _root(node.func)
    return node.id if isinstance(node, ast.Name) else ""


def _callee(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def used_members(code: str) -> list[tuple[str, int]]:
    """(member name, line) of COM members the module uses: attributes of objects, and member names written as
    strings (in getattr / setattr / safe_get ... calls, or in lists of candidate names)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    skip = _imported(tree)
    out: list[tuple[str, int]] = []

    def name_ok(n: str) -> bool:
        return bool(_PASCAL.match(n)) and not _ALL_CAPS.match(n)

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and name_ok(node.attr) and _root(node.value) not in skip:
            out.append((node.attr, node.lineno))
        elif isinstance(node, ast.Call) and _callee(node) in _BY_NAME:
            for arg in node.args[1:3]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and name_ok(arg.value):
                    out.append((arg.value, node.lineno))
        elif isinstance(node, (ast.Tuple, ast.List)) and len(node.elts) >= 2:
            texts = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if len(texts) == len(node.elts) and all(name_ok(t) for t in texts):  # candidate member names
                out += [(t, node.lineno) for t in texts]
    return out


def unknown_members(code: str, model: ApiModel) -> list[Issue]:
    """Errors for member names the type library does not have (one per name)."""
    if not model.complete:
        return []
    known = model.all_member_names()
    names = sorted({m.name for ms in model._by_name.values() for m in ms})
    issues: list[Issue] = []
    seen: set[str] = set()
    for name, line in used_members(code):
        if name.lower() in known or name.lower() in seen:
            continue
        seen.add(name.lower())
        issues.append(
            Issue(
                "error",
                "com-member",
                line,
                f"第 {line} 行：R34 类型库中没有成员 {name}（任何 CATIA 接口都没有这个属性或方法）",
                _suggest(name, names),
            )
        )
    return issues
