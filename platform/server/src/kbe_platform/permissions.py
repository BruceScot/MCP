"""Which role may do what: the only place that connects roles with functions.

Routes and pages (platform and pipeline) ask for a permission by name and never for a role: ``require("kb.manage")``,
``can(user, svc, "code.view")`` and, on the pages, ``can("kb.manage")`` (the names come with /api/me). To add a role
or to change what a role may do, change this file only (a new role also needs its name in auth.ROLES). The pipeline
asks the platform to add a line here when it needs a new permission.
"""

from __future__ import annotations

# name -> (what it allows, roles that have it besides admin; admin has every permission)
PERMISSIONS: dict[str, tuple[str, frozenset[str]]] = {
    # pipeline
    "pipeline.use": ("使用开发功能（需求、任务、设计助手、能力需求）", frozenset({"developer"})),
    "code.view": ("查看代码和模型调用内容、导出含代码的任务", frozenset()),
    "code.edit": ("修改代码", frozenset()),
    "tasks.review": ("人工评审", frozenset()),
    "kb.manage": ("管理知识库、审核知识", frozenset()),
    "prompts.manage": ("编辑和发布提示词", frozenset()),
    "semantics.view": ("查看语义复盘", frozenset()),
    "capabilities.manage": ("处理所有能力需求、AI 生成工具", frozenset()),
    # platform
    "releases.manage": ("下载工具文件、运行旧版本、切换工具的当前版本", frozenset()),
    "nodes.manage": ("查看和管理所有执行节点、令牌和操作记录", frozenset()),
    "programs.publish": ("打包和发布 KBE Bridge、catia-mcp", frozenset()),
    "users.manage": ("管理用户", frozenset()),
    "system.manage": ("修改系统设置", frozenset()),
}


def allowed(role: str, permission: str) -> bool:
    return role == "admin" or role in PERMISSIONS[permission][1]


def of_role(role: str) -> list[str]:
    return [p for p in PERMISSIONS if allowed(role, p)]
