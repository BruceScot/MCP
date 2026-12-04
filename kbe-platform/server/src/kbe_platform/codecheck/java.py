"""Teamcenter Java (SOA) support: pre-compile lint, javac-output parsing, build inputs and release files.

As for .NET, the authoritative check is the compiler (javac with the SOA client jars) on an execution node;
this module adds the platform contract, safety rules and Kbe library names.
"""

from __future__ import annotations

import difflib
import json
import re
from functools import lru_cache
from typing import Any

from ..config import ASSETS_DIR
from .checker import CheckResult, Issue

JAVA_DIR = ASSETS_DIR / "java"
ASSEMBLY = "KbeTool"
MAIN_CLASS = "KbeMain"

FORBIDDEN = [
    (r"\bRuntime\s*\.\s*getRuntime\s*\(\s*\)\s*\.\s*exec\b|\bProcessBuilder\b", "禁止启动外部进程"),
    (r"\bFiles\s*\.\s*delete\w*\b|\.\s*delete\s*\(\s*\)", "禁止删除文件"),
    (r"\bjava\s*\.\s*net\b|\bURLConnection\b|\bHttpClient\b|\bSocket\b", "禁止网络访问（SOA 之外）"),
    (r"\bSystem\s*\.\s*exit\b|\bRuntime\s*\.\s*getRuntime\s*\(\s*\)\s*\.\s*halt\b", "禁止直接退出进程"),
    (r"\bsetAccessible\s*\(", "禁止反射访问私有成员"),
    (r"\bnew\s+Connection\s*\(|\bSessionService\b", "登录由平台负责：用 Kbe.connection()，不要自己建连接或登录"),
]
INTERACTIVE = [
    (r"\bSystem\s*\.\s*in\b|\bScanner\b|\bConsole\b", "测试运行时会阻塞：请用 Kbe.arg"),
    (r"\bJOptionPane\b|\bjavax\s*\.\s*swing\b|\bjava\s*\.\s*awt\b", "测试运行时会阻塞：请用 Kbe.message"),
]
SECRETS = re.compile(r"(?i)\b(password|passwd|pwd)\b\s*=\s*\"[^\"]+\"|\"https?://[^\"]+/tc\b")
_JAVAC_LINE = re.compile(
    r"^(?P<file>[^\r\n:]+(?::\\[^\r\n:]+)?\.java):(?P<line>\d+):\s*(?P<sev>error|warning):\s*(?P<msg>.*)$", re.M
)


@lru_cache
def helpers() -> dict[str, Any]:
    return json.loads((JAVA_DIR / "kbe_lib.json").read_text(encoding="utf-8"))["functions"]


def asset(name: str) -> str:
    return (JAVA_DIR / name).read_text(encoding="utf-8")


def _strip(code: str) -> str:
    """Blank out comments and string literals (keeping line structure) for pattern checks."""
    out = re.sub(r'"(?:[^"\\\n]|\\.)*"', lambda m: '"' + " " * (len(m.group()) - 2) + '"', code)
    out = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), out, flags=re.S)
    return re.sub(r"//[^\n]*", "", out)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def lint(code: str, language: str = "tcjava", api: Any = None) -> CheckResult:
    issues: list[Issue] = []
    clean = _strip(code)

    def add(sev: str, rule: str, line: int, msg: str, hint: str = "") -> None:
        issues.append(Issue(sev, rule, line, msg, hint))

    if not re.search(r"\bclass\s+KbeTool\b", clean):
        add(
            "error",
            "entry",
            1,
            "缺少 public class KbeTool",
            "代码结构：public class KbeTool { public static void run() throws Exception { ... } }",
        )
    if not re.search(r"\bstatic\s+void\s+run\s*\(\s*\)", clean):
        add("error", "entry", 1, "缺少入口 public static void run()（无参数）")
    for m in re.finditer(r"\bstatic\s+void\s+main\s*\(", clean):
        add("error", "reserved-name", _line_of(clean, m.start()), "不要定义 main：入口由平台生成")
    for m in re.finditer(r"^\s*package\s+[\w.]+\s*;", clean, re.M):
        add("error", "package", _line_of(clean, m.start()), "不要写 package：KbeTool 必须在默认包中")
    for m in re.finditer(r"\bclass\s+(Kbe|KbeMain|KbeException)\b", clean):
        add("error", "reserved-name", _line_of(clean, m.start()), f"{m.group(1)} 是平台运行时保留名")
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

    for pattern, msg in FORBIDDEN:
        for m in re.finditer(pattern, clean, re.M):
            add("error", "forbidden", _line_of(clean, m.start()), msg)
    for pattern, msg in INTERACTIVE:
        for m in re.finditer(pattern, clean):
            add("error", "interactive", _line_of(clean, m.start()), "不要读控制台或弹框", msg)
    for m in SECRETS.finditer(code):  # on the raw code: credentials live in string literals
        add("error", "credentials", _line_of(code, m.start()), "代码中不能出现密码或服务器地址：连接由 Kbe.connection() 提供")

    lib = helpers()
    for m in re.finditer(r"\bKbe\s*\.\s*([A-Za-z_]\w*)", clean):
        name = m.group(1)
        if name not in lib:
            close = difflib.get_close_matches(name, list(lib), n=3, cutoff=0.5)
            add(
                "error",
                "helper-unknown",
                _line_of(clean, m.start()),
                f"Kbe 中没有 {name}",
                ("相近的函数：" + "、".join(close)) if close else "可用函数见 KBE 函数库",
            )
    issues.sort(key=lambda i: (i.line, i.severity != "error"))
    errors = [i for i in issues if i.severity == "error"]
    return CheckResult(
        ok=not errors,
        issues=issues,
        api_strict=False,
        stats={"stage": "lint", "errors": len(errors), "warnings": len(issues) - len(errors)},
    )


def parse_compiler_output(output: str, user_file: str) -> list[Issue]:
    """javac: 'path/KbeTool.java:12: error: cannot find symbol' + context lines (symbol / location) that follow."""
    issues = []
    lines = (output or "").splitlines()
    for idx, line in enumerate(lines):
        m = _JAVAC_LINE.match(line)
        if not m:
            continue
        f = m.group("file").strip().replace("\\", "/").rsplit("/", 1)[-1]
        msg = m.group("msg").strip()
        for extra in lines[idx + 1 : idx + 5]:  # 'symbol:' / 'location:' explain 'cannot find symbol'
            s = extra.strip()
            if s.startswith(("symbol:", "location:", "required:", "found:", "reason:")):
                msg += "；" + s
            elif _JAVAC_LINE.match(extra):
                break
        prefix = "" if f == user_file else f"[{f}] "
        issues.append(Issue(m.group("sev"), "javac", int(m.group("line")) if f == user_file else 1, prefix + msg))
    return issues


_NO_KBE = re.compile(r"symbol:\s*method\s+(\w+)\(.*location:\s*class Kbe")


def add_api_hints(issues: list[Issue], api: Any = None) -> None:
    """For 'cannot find symbol ... location: class Kbe' suggest real Kbe functions."""
    for i in issues:
        m = _NO_KBE.search(i.message)
        if m:
            close = difflib.get_close_matches(m.group(1), list(helpers()), n=3, cutoff=0.5)
            if close:
                i.hint = "相近的函数：" + "、".join(close)


def build_files(code: str, language: str = "tcjava") -> dict[str, str]:
    return {
        "Kbe.java": asset("Kbe.java"),
        "KbeMain.java": asset("KbeMain.java"),
        f"{ASSEMBLY}.java": code.strip() + "\n",
    }


# ASCII only: cmd.exe reads .cmd files in the OEM code page.
BUILD_CMD = r"""@echo off
rem Build the KBE tool with a JDK 11+ (javac on PATH). Set SOA_LIBS to the Teamcenter SOA client jar folder.
setlocal
cd /d "%~dp0"
if "%SOA_LIBS%"=="" (echo Set SOA_LIBS to the folder with the Teamcenter SOA client jars & exit /b 1)
if not exist classes mkdir classes
javac --release 11 -encoding UTF-8 -cp "%SOA_LIBS%\*" -d classes Kbe.java KbeMain.java KbeTool.java || exit /b 1
echo Built classes\KbeMain.class
"""
RUN_CMD = r"""@echo off
rem Run the KBE tool: run.cmd <log file> "<name=value;name=value>"
rem Teamcenter account from the environment: KBE_TC_HOST, KBE_TC_USER, KBE_TC_PASSWORD, KBE_TC_GROUP, KBE_TC_ROLE
setlocal
cd /d "%~dp0"
if "%SOA_LIBS%"=="" (echo Set SOA_LIBS to the folder with the Teamcenter SOA client jars & exit /b 1)
java -Dfile.encoding=UTF-8 -cp "classes;%SOA_LIBS%\*" KbeMain %*
"""


def deliverables(code: str, language: str, readme: str) -> dict[str, str]:
    files = build_files(code, language)
    files["build.cmd"] = BUILD_CMD
    files["run.cmd"] = RUN_CMD
    files["README.md"] = readme
    return files
