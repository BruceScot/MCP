"""CATIA V5 technology stack for the KBE platform: macros / .NET / Python programs, run and verified on the
designer's PC through catia-mcp (stacks/catia/mcp).

assets/ holds the CATIA knowledge the platform reads: the KBE function library (dotnet/KbeLib.cs, kbe_lib.bas,
*kbe_lib.json), the runtimes, the coding rules, the glossary, the module cards and the sample API model.
This package imports only kbe_platform.sdk (docs/ARCHITECTURE_SPLIT.md)."""

from pathlib import Path

from kbe_platform.sdk import Stack

STACK = Stack(
    key="catia",
    label="CATIA V5",
    app="CATIA",
    mcp="catia-mcp",
    status_tool="catia_status",
    run_program_tool="catia_run_program",
    run_macro_tool="catia_run_macro",
    verifiable_default=(
        "（尚未连接过执行节点，以下为 catia-mcp 常用只读能力）结构树与对象名称、几何集中的元素及数量、参数名与值、"
        "零件更新状态与错误、点坐标、长度 / 面积 / 体积 / 半径、重心、两元素间距离与角度、装配组件位置、干涉与间隙、"
        "产品属性（零件号、材料等）、宏运行日志中输出的结果值。"
    ),
    assets=Path(__file__).resolve().parent / "assets",
)
