"""The platform's public interface for technology stack packages (stacks/<name>/stack in the repository).

A stack package imports only this module from the platform, and registers itself under the entry point group
``kbe.stacks``:

    [project.entry-points."kbe.stacks"]
    catia = "kbe_stack_catia:STACK"

Everything else in kbe_shared, kbe_platform and kbe_pipeline is internal and may change without
notice. See docs/ARCHITECTURE_SPLIT.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ENTRY_POINT_GROUP = "kbe.stacks"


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
    # The stack's files read by the platform (KBE function library, runtimes, coding rules, glossary, module cards ...)
    assets: Path | None = None


__all__ = ["ENTRY_POINT_GROUP", "Stack"]
