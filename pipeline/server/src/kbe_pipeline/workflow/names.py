"""Names a test relies on, checked against the code before anything runs.

The test designer reads the whole program but still guesses names (``{result.Point1}`` while the program outputs
``KBE_G1_P1``). The result keys a program outputs (``Kbe.Result("key", ...)`` / ``KBE_Result "key", ...``) and the
object names written in its code are listed for it, and assertions that use neither are sent back once.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

_RESULT = re.compile(r'\b(?:Kbe\s*\.\s*[Rr]esult\s*\(|KBE_Result\b\s*\(?)\s*"([^"\r\n]+)"')
_DYNAMIC = re.compile(r"\b(?:Kbe\s*\.\s*[Rr]esult\s*\(|KBE_Result\b\s*\(?)\s*[A-Za-z_]")
_LITERAL = re.compile(r'"([^"\r\n]{2,80})"')
_REF = re.compile(r"\{result\.([^{}]+)\}")
_AUTO_NAME = re.compile(r"\.\d+$")  # Point.1, Geometrical Set.2: named by CATIA, not by the code
_NAME_FIELDS = ("name", "parent")
_NAMED_TYPES = ("object_exists", "object_count")


@dataclass
class CodeNames:
    keys: list[str] = field(default_factory=list)  # result keys, in the order the code outputs them
    dynamic: bool = False  # some key is computed at run time: keys may be incomplete
    literals: set[str] = field(default_factory=set)

    def prompt(self) -> str:
        keys = "、".join(self.keys) or "（代码没有输出结果）"
        more = "；另有运行时拼出的键名，以代码为准" if self.dynamic else ""
        names = sorted(n for n in self.literals if re.fullmatch(r"[A-Za-z_][\w.\-]*", n))[:60]
        return (
            f"- 程序输出的结果键（{{result.键}} 与 result_value 只能用这些）：{keys}{more}\n"
            f"- 代码中写出的名称（对象名多半在其中，也可能由这些前缀拼出）：{'、'.join(names) or '（无）'}"
        )


def code_names(code: str) -> CodeNames:
    keys = list(dict.fromkeys(_RESULT.findall(code)))
    return CodeNames(keys=keys, dynamic=bool(_DYNAMIC.search(code)), literals=set(_LITERAL.findall(code)))


def _assertions(test_spec: dict[str, Any]) -> list[dict[str, Any]]:
    out = list(test_spec.get("assertions") or [])
    for sc in test_spec.get("scenarios") or []:
        out += sc.get("assertions") or []
    return out


def _key_ok(path: str, n: CodeNames) -> bool:
    head = re.split(r"[.\[]", path, maxsplit=1)[0]
    return n.dynamic or path in n.keys or head in n.keys


def _name_ok(name: str, n: CodeNames, known: str) -> bool:
    if name in n.literals or name in known or name == "PartBody" or _AUTO_NAME.search(name):
        return True
    return any(len(lit) >= 3 and name.startswith(lit) for lit in n.literals)  # "KBE_P1_" + i


def mismatches(test_spec: dict[str, Any], n: CodeNames, known: str = "") -> list[str]:
    """Assertions using a result key the code never outputs, or a fixed object name that appears neither in the code
    nor in ``known`` (the spec, the test setup)."""
    problems: list[str] = []
    for a in _assertions(test_spec):
        text = json.dumps(a, ensure_ascii=False)
        for path in _REF.findall(text):
            if not _key_ok(path, n):
                problems.append(f"{a.get('type')}：引用了 {{result.{path}}}，程序没有输出结果键 {path}")
        if a.get("type") == "result_value" and a.get("name") and not _key_ok(str(a["name"]), n):
            problems.append(f"result_value：程序没有输出结果键 {a['name']}")
        if a.get("type") in _NAMED_TYPES or a.get("parent"):
            for f in _NAME_FIELDS:
                v = a.get(f)
                if isinstance(v, str) and v and "{result." not in v and not _name_ok(v, n, known):
                    problems.append(f"{a.get('type')}：对象名 {v} 在代码和规格中都没有出现")
    return list(dict.fromkeys(problems))


def referenced(test_spec: dict[str, Any]) -> list[str]:
    """Result keys and object names the current test relies on (repair must keep them)."""
    out: list[str] = []
    for a in _assertions(test_spec):
        out += [f"结果键 {p}" for p in _REF.findall(json.dumps(a, ensure_ascii=False))]
        if a.get("type") == "result_value" and a.get("name"):
            out.append(f"结果键 {a['name']}")
        if a.get("type") in _NAMED_TYPES or a.get("parent"):
            out += [f"对象名 {a[f]}" for f in _NAME_FIELDS if isinstance(a.get(f), str) and a[f] and "{result." not in a[f]]
    return list(dict.fromkeys(out))
