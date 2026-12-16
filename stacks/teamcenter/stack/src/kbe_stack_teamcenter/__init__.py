"""Teamcenter technology stack for the KBE platform: Teamcenter SOA (Java) programs, run and verified against a
test server through teamcenter-mcp (stacks/teamcenter/mcp).

assets/java holds the Java runtime (Kbe.java, KbeMain.java), its function list and the coding rules.
This package imports only kbe_platform.sdk (docs/ARCHITECTURE_SPLIT.md)."""

from pathlib import Path

from kbe_platform.sdk import Stack

STACK = Stack(
    key="teamcenter",
    label="Teamcenter",
    app="Teamcenter",
    mcp="teamcenter-mcp",
    status_tool="tc_status",
    run_program_tool="tc_run_program",
    run_macro_tool=None,
    verifiable_default=(
        "（尚未连接过 Teamcenter 执行节点，以下为 teamcenter-mcp 常用只读能力）按保存的查询查找对象（如按 Item ID）、"
        "按 UID 读取对象属性（object_name、item_id、object_type、release_status_list 等）、程序日志中输出的结果值"
        "（KbeTool 用 Kbe.result 输出的键值）。"
    ),
    assets=Path(__file__).resolve().parent / "assets",
)
