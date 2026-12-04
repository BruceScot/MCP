"""Technology stacks the platform develops for. A requirement's stack follows from its target language.

catia       CATIA V5 automation: macros / .NET programs, run and verified on the designer's PC through catia-mcp
teamcenter  Teamcenter SOA (Java) programs, run and verified against a test server through teamcenter-mcp

Per stack: which MCP server a node runs, its run / status tools, the prompt overlay (prompts/<stack>/) and
the knowledge base slice (knowledge_docs.stack, plus 'common' knowledge shared by all stacks).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Stack:
    key: str
    label: str
    app: str  # what the program talks to, for messages
    mcp: str  # MCP server name on the node
    status_tool: str
    run_program_tool: str
    run_macro_tool: str | None = None
    verifiable_default: str = ""


STACKS: dict[str, Stack] = {
    "catia": Stack(
        "catia",
        "CATIA V5",
        "CATIA",
        "catia-mcp",
        "catia_status",
        "catia_run_program",
        "catia_run_macro",
        "（尚未连接过执行节点，以下为 catia-mcp 常用只读能力）结构树与对象名称、几何集中的元素及数量、参数名与值、"
        "零件更新状态与错误、点坐标、长度 / 面积 / 体积 / 半径、重心、两元素间距离与角度、装配组件位置、干涉与间隙、"
        "产品属性（零件号、材料等）、宏运行日志中输出的结果值。",
    ),
    "teamcenter": Stack(
        "teamcenter",
        "Teamcenter",
        "Teamcenter",
        "teamcenter-mcp",
        "tc_status",
        "tc_run_program",
        None,
        "（尚未连接过 Teamcenter 执行节点，以下为 teamcenter-mcp 常用只读能力）按保存的查询查找对象（如按 Item ID）、"
        "按 UID 读取对象属性（object_name、item_id、object_type、release_status_list 等）、程序日志中输出的结果值"
        "（KbeTool 用 Kbe.result 输出的键值）。",
    ),
}
COMMON = "common"  # knowledge shared by every stack


def get_stack(key: str | None) -> Stack:
    return STACKS.get(key or "catia", STACKS["catia"])


def stack_of_tools(tools: list[dict]) -> str:
    """Which stack an MCP tool list belongs to (from the servers' _meta keys, e.g. teamcenter-mcp/tier)."""
    for t in tools:
        for k in t.get("_meta") or {}:
            for s in STACKS.values():
                if k.startswith(s.mcp + "/"):
                    return s.key
    return "catia"
