"""C# / VB.NET support: pre-compile lint, compiler-output parsing, build inputs and release files.

The authoritative check for .NET code is the compiler, run on an execution node (KBE Bridge);
this module adds what the compiler cannot know: the platform contract, safety rules, and hints
from the CATIA API model for "does not contain a definition" errors.
"""

from __future__ import annotations

import difflib
import json
import re
from functools import lru_cache
from typing import Any

from kbe_shared.stacks import asset

from .apimodel import ApiModel
from .checker import CheckResult, Issue

DOTNET_DIR = asset("dotnet")
ASSEMBLY = "KbeTool"

FORBIDDEN = [
    (r"\bProcess\s*\.\s*Start\b", "禁止启动外部进程（Process.Start）"),
    (r"\bFile\s*\.\s*Delete\b|\bDirectory\s*\.\s*Delete\b", "禁止删除文件或目录"),
    (r"\bRegistry\w*\b", "禁止访问注册表"),
    (r"\bWebClient\b|\bHttpClient\b|\bWebRequest\b|\bTcpClient\b", "禁止网络访问"),
    (r"\bEnvironment\s*\.\s*Exit\b|\bApplication\s*\.\s*Exit\b|\bEnd\s*$", "禁止直接退出进程"),
    (r"\bDllImport\b|\bDeclare\s+(Function|Sub|Auto|Ansi|Unicode)\b", "禁止调用本机 API（DllImport / Declare）"),
    (r"\bSendKeys\b", "禁止 SendKeys"),
    (
        r"\bGetActiveObject\b|\b(GetObject|CreateObject)\s*\(|\bReleaseComObject\b",
        "不要自己连接或释放 CATIA 对象：用 Kbe.Catia / Kbe.ActivePart() 等（运行时负责连接、自检和重试）",
    ),
]
INTERACTIVE = [
    (r"\bMessageBox\s*\.\s*Show\b|\bMsgBox\s*\(", "测试运行时会阻塞：请用 Kbe.Message"),
    (r"\bInputBox\s*\(|\bConsole\s*\.\s*Read(Line|Key)?\b", "测试运行时会阻塞：请用 Kbe.Arg"),
    (
        r"\.\s*ShowDialog\s*\(|\bApplication\s*\.\s*Run\s*\(|\bNew\s+(System\.Windows\.Forms\.)?Form\b|\bnew\s+(System\.Windows\.Forms\.)?Form\s*\(",
        "测试运行时会阻塞：参数对话框请用 Kbe.Field + Kbe.ShowForm（在 CATIA 中选择对象用 Kbe.PickField）",
    ),
    (
        r"\bSelectElement[234]?\b",
        "测试运行时会一直等待点选：在 CATIA 中选择对象请用 Kbe.PickField + Kbe.ShowForm（交互运行时有“选择”按钮，测试时取测试输入）",
    ),
]
# Members that are not CATIA API but common .NET / runtime names (for the 'unknown member' warning).
# .NET types whose members are not CATIA API (task 6: StringComparison.OrdinalIgnoreCase, double.IsNaN)
DOTNET_TYPES = {
    "system",
    "string",
    "double",
    "int",
    "long",
    "bool",
    "char",
    "decimal",
    "float",
    "object",
    "math",
    "convert",
    "stringcomparison",
    "stringcomparer",
    "datetime",
    "timespan",
    "environment",
    "cultureinfo",
    "numberstyles",
    "array",
    "enumerable",
    "int32",
    "int64",
    "boolean",
    "path",
    "file",
    "directory",
    "regex",
    "list",
    "dictionary",
    "stringbuilder",
    "encoding",
    "console",
    "linq",
    "exception",
}

DOTNET_COMMON = {
    "tostring",
    "equals",
    "gethashcode",
    "gettype",
    "length",
    "count",
    "format",
    "parse",
    "tryparse",
    "add",
    "remove",
    "contains",
    "containskey",
    "trim",
    "trimstart",
    "trimend",
    "replace",
    "split",
    "substring",
    "indexof",
    "startswith",
    "endswith",
    "toupper",
    "tolower",
    "toupperinvariant",
    "tolowerinvariant",
    "join",
    "concat",
    "isnullorempty",
    "isnullorwhitespace",
    "abs",
    "round",
    "max",
    "min",
    "sqrt",
    "pow",
    "sin",
    "cos",
    "tan",
    "atan2",
    "pi",
    "floor",
    "ceiling",
    "now",
    "today",
    "keys",
    "values",
    "clear",
    "insert",
    "sort",
    "reverse",
    "toarray",
    "tolist",
    "first",
    "last",
    "any",
    "all",
    "where",
    "select",
    "orderby",
    "sum",
    "average",
    "writeline",
    "write",
    "appendalltext",
    "readalltext",
    "exists",
    "combine",
    "getfilename",
    "getdirectoryname",
    "message",
    "innerexception",
    "invariantculture",
    "cultureinfo",
    "globalization",
    "numberstyles",
    "next",
    "nextdouble",
    "append",
    "appendline",
    "newline",
    "value",
    "key",
    "item",
    "name",
    "todouble",
    "toint32",
    "chr",
    "cstr",
    "cdbl",
    "cint",
    "ubound",
    "lbound",
    "isnothing",
}
_COMPILER_LINE = re.compile(
    r"^(?P<file>[^\r\n(]+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\)\s*:\s*(?P<sev>error|warning)\s+(?P<code>[A-Z]+\d+)\s*:\s*(?P<msg>.*)$",
    re.M,
)


@lru_cache
def helpers() -> dict[str, Any]:
    return json.loads((DOTNET_DIR / "kbe_lib.json").read_text(encoding="utf-8"))["functions"]


@lru_cache
def bcl() -> tuple[frozenset[str], frozenset[str]]:
    """Lower-case public type and member names of the .NET Framework (task 26: WriteByte, LastIndexOf,
    AppDomain.CurrentDomain.BaseDirectory were reported as invented API and the repair coded around them)."""
    data = json.loads((DOTNET_DIR / "dotnet_bcl.json").read_text(encoding="utf-8"))
    return frozenset(data["types"]), frozenset(data["members"])


def asset(name: str) -> str:
    return (DOTNET_DIR / name).read_text(encoding="utf-8")


def _strip(code: str, vb: bool) -> str:
    """Blank out comments and string literals (keeping line structure) for pattern checks."""
    out = re.sub(r'"(?:[^"\\\n]|\\.|"")*"', lambda m: '"' + " " * (len(m.group()) - 2) + '"', code)
    if vb:
        out = re.sub(r"'[^\n]*", "", out)
    else:
        out = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), out, flags=re.S)
        out = re.sub(r"//[^\n]*", "", out)
    return out


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def lint(code: str, language: str, api: ApiModel) -> CheckResult:
    vb = language == "vbnet"
    issues: list[Issue] = []
    clean = _strip(code, vb)

    def add(sev: str, rule: str, line: int, msg: str, hint: str = "") -> None:
        issues.append(Issue(sev, rule, line, msg, hint))

    # --- contract ------------------------------------------------------------------
    if vb:
        if not re.search(r"(?im)^\s*(public\s+)?(module|class)\s+KbeTool\b", clean):
            add("error", "entry", 1, "缺少 Module KbeTool", "代码结构：Public Module KbeTool ... Public Sub Run() ... End Module")
        if not re.search(r"(?im)^\s*(public\s+)?(shared\s+)?sub\s+Run\s*\(\s*\)", clean):
            add("error", "entry", 1, "缺少入口 Public Sub Run()（无参数）")
        for m in re.finditer(r"(?im)^\s*(public\s+|private\s+)?(shared\s+)?(sub|function)\s+Main\b", clean):
            add("error", "reserved-name", _line_of(clean, m.start()), "不要定义 Main：入口由平台生成")
    else:
        if not re.search(r"\bclass\s+KbeTool\b", clean):
            add(
                "error",
                "entry",
                1,
                "缺少 public static class KbeTool",
                "代码结构：public static class KbeTool { public static void Run() { ... } }",
            )
        if not re.search(r"\bstatic\s+void\s+Run\s*\(\s*\)", clean):
            add("error", "entry", 1, "缺少入口 public static void Run()（无参数）")
        for m in re.finditer(r"\bstatic\s+(int|void)\s+Main\s*\(", clean):
            add("error", "reserved-name", _line_of(clean, m.start()), "不要定义 Main：入口由平台生成")
        depth = 0
        for i, ch in enumerate(clean):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    add("error", "syntax", _line_of(clean, i), "多余的 }")
                    depth = 0
        if depth > 0:
            add("error", "syntax", clean.count("\n") + 1, f"缺少 {depth} 个 }}")
    for m in re.finditer(r"\b(class|module)\s+(Kbe|KbeHost|KbeEntry|KbeException)\b", clean, re.I):
        add("error", "reserved-name", _line_of(clean, m.start()), f"{m.group(2)} 是平台运行时保留名")

    # --- safety -------------------------------------------------------------------------
    for pattern, msg in FORBIDDEN:
        for m in re.finditer(pattern, clean, re.M):
            add("error", "forbidden", _line_of(clean, m.start()), msg)
    for pattern, msg in INTERACTIVE:
        for m in re.finditer(pattern, clean):
            add("error", "interactive", _line_of(clean, m.start()), "不要直接弹框或读控制台", msg)

    form = re.search(r"\bKbe\s*\.\s*ShowForm\s*\(", clean)
    if form:  # task 6: reading an input before the dialog pops up an extra input box when the designer runs it
        for m in re.finditer(r"\bKbe\s*\.\s*Arg\s*\(", clean[: form.start()]):
            add(
                "error",
                "interactive",
                _line_of(clean, m.start()),
                "在 Kbe.ShowForm 之前调用了 Kbe.Arg：设计师运行时会先多弹出一个输入框",
                "先用 Kbe.Field / Kbe.PickField 声明全部输入并调用 Kbe.ShowForm，之后再用 Kbe.Arg 读取；"
                "测试给出的输入会预填在对话框中，不需要先读取再判断是否弹出对话框",
            )

    # --- Kbe library calls (exact) and API names (heuristic) ------------------------------
    lib = helpers()
    lib_lower = {k.lower(): k for k in lib}
    lib_fields = {f.lower() for v in lib.values() for f in v.get("fields") or []}  # Kbe.Conflict.ValueMm ...
    for m in re.finditer(r"\bKbe\s*\.\s*([A-Za-z_]\w*)", clean):
        name = m.group(1)
        if name.lower() not in lib_lower:
            close = difflib.get_close_matches(name, list(lib), n=3, cutoff=0.5)
            add(
                "error",
                "helper-unknown",
                _line_of(clean, m.start()),
                f"Kbe 中没有 {name}",
                ("相近的函数：" + "、".join(close)) if close else "可用函数见 KBE 函数库",
            )
    known = api.all_member_names()
    # an empty object argument of a CATIA method: null / Nothing arrives as VT_EMPTY -> DISP_E_TYPEMISMATCH
    empty = "Nothing" if vb else "null"
    for m in re.finditer(r"\.\s*([A-Z]\w*)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)", clean):
        name = m.group(1).lower()
        if (name in known or re.match(r"(add|set)\w", name)) and name not in DOTNET_COMMON:
            if re.search(rf"(^|,)\s*{empty}\s*(,|$)", m.group(2)):
                add(
                    "error",
                    "com-null",
                    _line_of(clean, m.start()),
                    f"CATIA 方法 {m.group(1)} 的参数不能直接传 {empty}",
                    "对象参数要传空时用 Kbe.Nothing（否则 CATIA 报类型不匹配 DISP_E_TYPEMISMATCH）",
                )
    bcl_types, bcl_members = bcl()
    seen: set[str] = set()
    for m in re.finditer(r"(?<!Kbe)(?<!Kbe\s)\.\s*([A-Z][A-Za-z0-9_]*)\b", clean):
        name = m.group(1)
        low = name.lower()
        if low in seen or low in known or low in DOTNET_COMMON or low in bcl_members or low in lib_lower or low in lib_fields:
            continue
        seen.add(low)
        prev = clean[max(0, m.start() - 4) : m.start()]
        if prev.endswith("Kbe"):
            continue
        root = re.search(r"([A-Za-z_]\w*)(?:\s*\.\s*[A-Za-z_]\w*)*\s*$", clean[max(0, m.start() - 200) : m.start()])
        if root and (root.group(1).lower() in DOTNET_TYPES or root.group(1).lower() in bcl_types):  # .NET, not CATIA
            continue
        close = difflib.get_close_matches(
            name, sorted({mm.name for ms in api.members.values() for mm in ms.values()}), n=3, cutoff=0.7
        )
        add(
            "warning",
            "api-unknown-name",
            _line_of(clean, m.start()),
            f"API 库中没有名为 {name} 的成员（可能是编造的 API）",
            ("相近的成员：" + "、".join(close)) if close else "",
        )
    issues.sort(key=lambda i: (i.line, i.severity != "error"))
    errors = [i for i in issues if i.severity == "error"]
    return CheckResult(
        ok=not errors,
        issues=issues,
        api_strict=api.complete,
        stats={"stage": "lint", "errors": len(errors), "warnings": len(issues) - len(errors)},
    )


def parse_compiler_output(output: str, user_file: str) -> list[Issue]:
    issues = []
    for m in _COMPILER_LINE.finditer(output or ""):
        f = m.group("file").strip().replace("\\", "/").rsplit("/", 1)[-1]
        prefix = "" if f == user_file else f"[{f}] "
        issues.append(
            Issue(m.group("sev"), m.group("code"), int(m.group("line")) if f == user_file else 1, prefix + m.group("msg").strip())
        )
    return issues


_Q = "[`'\u2018\u2019]"  # csc uses '...', mcs uses `...'
_NO_MEMBER = re.compile(
    rf"{_Q}(?:[\w.]+\.)?(\w+){_Q} does not contain a definition for {_Q}(\w+){_Q}"
    rf"|{_Q}(\w+){_Q} is not a member of {_Q}(?:[\w.]+\.)?(\w+){_Q}"
)


def add_api_hints(issues: list[Issue], api: ApiModel) -> None:
    """For 'X does not contain a definition for Y' compiler errors on CATIA types, suggest real members."""
    for i in issues:
        m = _NO_MEMBER.search(i.message)
        if not m:
            continue
        iface, member = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        if iface == "Kbe":
            close = difflib.get_close_matches(member, list(helpers()), n=3, cutoff=0.5)
        elif api.canonical(iface):
            names = [x.name for x in api.members_of(iface)] + [x.name for d in api.derived(iface) for x in api.members_of(d)]
            close = difflib.get_close_matches(member, sorted(set(names)), n=3, cutoff=0.5)
        else:
            continue
        if close:
            i.hint = "相近的成员：" + "、".join(close)


def build_files(code: str, language: str) -> dict[str, str]:
    ext = "vb" if language == "vbnet" else "cs"
    return {
        "KbeRuntime.cs": asset("KbeRuntime.cs"),
        "KbeLib.cs": asset("KbeLib.cs"),
        f"KbeEntry.{ext}": asset(f"KbeEntry.{ext}"),
        f"{ASSEMBLY}.{ext}": code.strip() + "\n",
    }


# ASCII only: cmd.exe reads .cmd files in the OEM code page.
BUILD_CMD = r"""@echo off
rem Build the KBE tool with the .NET Framework 4.x compiler that ships with Windows (no Visual Studio needed).
rem For CATIA interop assemblies (strongly typed code) set KBE_INTEROP to the folder with the *.dll files.
setlocal enabledelayedexpansion
set FW=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319
if not exist "%FW%\csc.exe" set FW=%WINDIR%\Microsoft.NET\Framework\v4.0.30319
set REFS=/r:Kbe.Runtime.dll /r:System.Core.dll
if defined KBE_INTEROP for %%f in ("%KBE_INTEROP%\*.dll") do set REFS=!REFS! /r:"%%f"
"%FW%\csc.exe" /nologo /target:library /out:Kbe.Runtime.dll /r:Microsoft.CSharp.dll /r:System.Core.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll KbeRuntime.cs KbeLib.cs || exit /b 1
{exe_line}
echo Built {assembly}.exe
"""


def deliverables(code: str, language: str, readme: str) -> dict[str, str]:
    files = build_files(code, language)
    if language == "vbnet":
        exe = r'"%FW%\vbc.exe" /nologo /target:exe /out:KbeTool.exe %REFS% KbeEntry.vb KbeTool.vb || exit /b 1'
    else:
        exe = r'"%FW%\csc.exe" /nologo /target:exe /out:KbeTool.exe /r:Microsoft.CSharp.dll %REFS% KbeEntry.cs KbeTool.cs || exit /b 1'
    files["build.cmd"] = BUILD_CMD.replace("{exe_line}", exe).replace("{assembly}", ASSEMBLY)
    files["README.md"] = readme
    return files
