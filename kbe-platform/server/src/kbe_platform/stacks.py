"""Technology stacks the platform develops for. A requirement's stack follows from its target language.

catia       CATIA V5 automation: macros / .NET programs, run and verified on the designer's PC through catia-mcp
teamcenter  Teamcenter SOA (Java) programs, run and verified against a test server through teamcenter-mcp

Per stack: which MCP server a node runs, its run / status tools, the prompt overlay (prompts/<stack>/), its files
(assets: function library, runtimes, rules ...) and the knowledge base slice (knowledge_docs.stack, plus 'common'
knowledge shared by all stacks). The stacks are separate packages (stacks/<name>/stack), found through the
kbe_platform.stacks entry points; they import only kbe_platform.sdk.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points
from pathlib import Path

from .sdk import ENTRY_POINT_GROUP, Stack

log = logging.getLogger(__name__)
DEFAULT = "catia"


def _load() -> dict[str, Stack]:
    """The installed stack packages (entry point group kbe_platform.stacks), the default stack first."""
    found: dict[str, Stack] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            stack = ep.load()
        except Exception:
            log.exception("cannot load technology stack %s", ep.value)
            continue
        if isinstance(stack, Stack):
            found[stack.key] = stack
    if not found:
        log.error("no technology stack installed: pip install stacks/catia/stack (see docs/ARCHITECTURE_SPLIT.md)")
    return dict(sorted(found.items(), key=lambda kv: (kv[0] != DEFAULT, kv[0])))


STACKS: dict[str, Stack] = _load()
COMMON = "common"  # knowledge shared by every stack


def get_stack(key: str | None) -> Stack:
    return STACKS.get(key or DEFAULT) or STACKS[DEFAULT]


def stack_of_tools(tools: list[dict]) -> str:
    """Which stack an MCP tool list belongs to (from the servers' _meta keys, e.g. teamcenter-mcp/tier)."""
    for t in tools:
        for k in t.get("_meta") or {}:
            for s in STACKS.values():
                if k.startswith(s.mcp + "/"):
                    return s.key
    return DEFAULT


def asset(rel: str) -> Path:
    """A stack file by its path inside the stacks' assets folders (e.g. "dotnet/KbeLib.cs"): the first stack that has it."""
    dirs = [s.assets for s in STACKS.values() if s.assets]
    for d in dirs:
        if (d / rel).exists():
            return d / rel
    return (dirs[0] if dirs else Path("assets")) / rel
