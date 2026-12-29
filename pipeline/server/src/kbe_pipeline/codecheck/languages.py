"""Target languages of generated KBE code: what the prompts say, how code is checked and delivered.

script : CATScript / VBA   -> platform static checker, run as macro (catia_run_macro)
dotnet : C# / VB.NET        -> lint + compiler on a node (KBE Bridge), run as program (catia_run_program)
java   : Teamcenter Java    -> lint + javac on a node (KBE Bridge),    run as program (tc_run_program)
python : Python Automation  -> platform static checker (pyauto), run as program (catia_run_program, python + pywin32)
mcp    : catia-mcp tool     -> static + import check on the server (toolgen), loaded into the node's catia-mcp and
                               called as an MCP tool; released into the next catia-mcp package by an administrator

Each language belongs to one technology stack (stacks.py); a requirement's stack follows from its language.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kbe_shared.stacks import asset

from ..kb import modules as catalog_modules
from . import dotnet, java, pyauto
from .apimodel import load_helpers


@dataclass(frozen=True)
class Language:
    key: str
    label: str
    family: str  # script | dotnet | java | python | mcp
    fence: str  # code fence the model must use
    fences: tuple[str, ...]  # fences accepted when extracting code
    source_name: str  # user code file name (compiled languages) / module name suffix
    contract: str
    stack: str = "catia"

    @property
    def is_dotnet(self) -> bool:
        return self.family == "dotnet"

    @property
    def is_mcp(self) -> bool:
        """A catia-mcp tool module (Python) rather than a program that uses CATIA."""
        return self.family == "mcp"

    @property
    def is_compiled(self) -> bool:
        """Compiled on a node and run as a program (C#, VB.NET, Java) rather than run as a macro."""
        return self.family in ("dotnet", "java")

    @property
    def is_program(self) -> bool:
        """Run as a program (catia_run_program / tc_run_program) with <log> <args>, not as a macro."""
        return self.is_compiled or self.family == "python"

    @property
    def toolkit(self) -> Any:
        """Module with lint / parse_compiler_output / add_api_hints / build_files / deliverables for the family."""
        return java if self.family == "java" else dotnet

    def funclib(self, modules: list[str] | None = None, used: list[str] | None = None, index: bool = False) -> str:
        """The function library for a prompt. A catalogue tagged by CATIA module (.NET) can be cut down:
        index = names grouped by module only (the approach chooses modules); modules = full entries of those
        modules (plus runtime and documents) and of the functions the current code already uses (used), and
        only the names of the others."""
        if self.is_mcp:
            return "（catia-mcp 工具不使用 KBE 函数库，使用下方的 catia-mcp 内部接口）"
        if self.is_compiled or self.family == "python":
            rows = []
            catalogue = pyauto.helpers() if self.family == "python" else self.toolkit.helpers()
            tagged = any(h.get("module") for h in catalogue.values())
            if tagged and index:
                return catalog_modules.catalogue_index(catalogue)
            keep = None
            if tagged and modules:
                keep = set(modules) | set(catalog_modules.ALWAYS)
            for name, h in catalogue.items():
                if keep is not None and h.get("module") not in keep and name not in (used or ()):
                    continue
                if h["params"] is None:
                    rows.append(f"- `Kbe.{name}`（属性，{h['returns']}）：{h['doc']}")
                else:
                    rows.append(f"- `Kbe.{name}({', '.join(h['params'])})` → {h['returns']}：{h['doc']}")
            if keep is not None:
                others = catalog_modules.catalogue_index(catalogue, sorted(keep))
                if others:
                    rows.append(
                        "\n其他模块的函数（选型没有用到，只列名称；确实需要时可以调用，参数按名称含义，编译报错时再修正）：\n"
                        + others
                    )
            return "\n".join(rows)
        rows = []
        for name, h in load_helpers().items():
            sig = f"{name}({', '.join(h['params'])})" + (f" As {h['returns']}" if h.get("returns") else "")
            rows.append(f"- `{sig}`：{h['doc']}")
        return "\n".join(rows)

    def rules(self, caps: dict[str, Any] | None = None) -> str:
        if self.is_mcp:
            return asset("mcp/rules_mcp.md").read_text(encoding="utf-8")
        if self.family == "python":
            return pyauto.asset("rules_python.md") + "\n" + catia_rules()
        if self.family == "java":
            version = (caps or {}).get("java_version") or "11"
            return java.asset("rules_java.md").replace(
                "{java_version}", f"编译目标 Java {version}（javac --release {version}）：不要使用更新版本的语法和 API。"
            )
        if not self.is_dotnet:
            return asset("coding_rules.md").read_text(encoding="utf-8") + "\n" + catia_rules()
        caps = caps or {}
        text = dotnet.asset("rules_csharp.md" if self.key == "csharp" else "rules_vbnet.md")
        version = caps.get("csharp_version") or "5"
        csv = (
            '编译器只支持 **C# 5**：不要使用字符串插值 $""、?.、nameof、out var、=> 表达式体、元组、模式匹配等新语法。'
            if version == "5"
            else f"编译器支持 C# {version}，目标框架 .NET Framework 4.x。"
        )
        if caps.get("interop"):
            libs = (
                "、".join(caps.get("interop_libs") or []) or "INFITF、MECMOD、PARTITF、HybridShapeTypeLib、KnowledgewareTypeLib"
            )
            binding = (
                f"已引用 CATIA 互操作程序集（{libs}），**优先使用强类型**，例如 "
                "`MECMOD.Part part = Kbe.ActivePart();`，编译器会检查接口和成员是否存在。命名空间以知识库中 API 的“库”为准。"
            )
        else:
            binding = (
                "没有引用互操作程序集：CATIA 对象一律用 `dynamic`（VB.NET 用 `Object`）后期绑定，例如 "
                "`dynamic part = Kbe.ActivePart();`。成员名必须与知识库中的 API 完全一致（编译器不会检查）。"
            )
        text = text.replace("{csharp_version}", csv).replace("{binding}", binding)
        return "\n".join([text, dotnet.asset("rules_dotnet.md"), catia_rules()])


def catia_rules(programs: bool = True) -> str:
    """The CATIA modelling rules shared by every language and the design assistant (kept once, in
    rules/rules_catia.md); programs=False leaves out the part that only applies to generated programs."""
    path = asset("rules/rules_catia.md")
    text = path.read_text(encoding="utf-8") if path.exists() else ""  # no CATIA stack installed
    return text if programs else text.split("\n## 二、")[0].rstrip() + "\n"


LANGUAGES: dict[str, Language] = {
    "catscript": Language(
        "catscript",
        "CATScript 宏",
        "script",
        "vba",
        ("vba", "vb", "vbscript", "catscript", "basic"),
        "KbeTool",
        "Sub KBEMain() 及辅助过程",
    ),
    "vba": Language(
        "vba", "VBA 模块", "script", "vba", ("vba", "vb", "vbscript", "catscript", "basic"), "KbeTool", "Sub KBEMain() 及辅助过程"
    ),
    "csharp": Language(
        "csharp",
        "C# 程序",
        "dotnet",
        "csharp",
        ("csharp", "cs", "c#"),
        "KbeTool.cs",
        "public static class KbeTool { public static void Run() { ... } }",
    ),
    "vbnet": Language(
        "vbnet",
        "VB.NET 程序",
        "dotnet",
        "vbnet",
        ("vbnet", "vb.net", "vb"),
        "KbeTool.vb",
        "Public Module KbeTool ... Public Sub Run() ... End Module",
    ),
    "pyauto": Language(
        "pyauto",
        "Python 程序（Automation）",
        "python",
        "python",
        ("python", "py"),
        pyauto.SCRIPT,
        "def run(): ...（模块级函数，用类 Kbe 访问 CATIA、参数和日志）",
    ),
    "mcppy": Language(
        "mcppy",
        "Python（catia-mcp 工具）",
        "mcp",
        "python",
        ("python", "py"),
        "gen_tool.py",
        "一个 catia-mcp 工具模块：@tool(...) def catia_xxx(s: Session, ...) -> dict",
    ),
    "tcjava": Language(
        "tcjava",
        "Teamcenter Java 程序（SOA）",
        "java",
        "java",
        ("java",),
        "KbeTool.java",
        "public class KbeTool { public static void run() throws Exception { ... } }",
        "teamcenter",
    ),
}


def get_language(key: str | None) -> Language:
    return LANGUAGES.get((key or "catscript").lower(), LANGUAGES["catscript"])
