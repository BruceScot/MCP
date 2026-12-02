"""Target languages of generated KBE code: what the prompts say, how code is checked and delivered.

script : CATScript / VBA   -> platform static checker, run as macro (catia_run_macro)
dotnet : C# / VB.NET        -> lint + compiler on a node (KBE Bridge), run as program (catia_run_program)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..config import ASSETS_DIR
from . import dotnet
from .apimodel import load_helpers


@dataclass(frozen=True)
class Language:
    key: str
    label: str
    family: str  # script | dotnet
    fence: str  # code fence the model must use
    fences: tuple[str, ...]  # fences accepted when extracting code
    source_name: str  # user code file name (dotnet) / module name suffix
    contract: str

    @property
    def is_dotnet(self) -> bool:
        return self.family == "dotnet"

    def funclib(self) -> str:
        if self.is_dotnet:
            rows = []
            for name, h in dotnet.helpers().items():
                if h["params"] is None:
                    rows.append(f"- `Kbe.{name}`（属性，{h['returns']}）：{h['doc']}")
                else:
                    rows.append(f"- `Kbe.{name}({', '.join(h['params'])})` → {h['returns']}：{h['doc']}")
            return "\n".join(rows)
        rows = []
        for name, h in load_helpers().items():
            sig = f"{name}({', '.join(h['params'])})" + (f" As {h['returns']}" if h.get("returns") else "")
            rows.append(f"- `{sig}`：{h['doc']}")
        return "\n".join(rows)

    def rules(self, caps: dict[str, Any] | None = None) -> str:
        if not self.is_dotnet:
            return (ASSETS_DIR / "coding_rules.md").read_text(encoding="utf-8")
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
        return text.replace("{csharp_version}", csv).replace("{binding}", binding)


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
}


def get_language(key: str | None) -> Language:
    return LANGUAGES.get((key or "catscript").lower(), LANGUAGES["catscript"])
