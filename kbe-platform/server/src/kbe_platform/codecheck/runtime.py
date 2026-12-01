"""Assemble user code with the KBE runtime + function library, and build release files."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from ..config import ASSETS_DIR

TEST_ENTRY = "KBE_TestMain"


def _asset(name: str) -> str:
    return (ASSETS_DIR / name).read_text(encoding="utf-8")


def runtime_source() -> str:
    return _asset("kbe_runtime.bas")


def library_source() -> str:
    return _asset("kbe_lib.bas")


def assemble(code: str, *, title: str = "", task_id: int | None = None, version: int | None = None) -> str:
    """Full macro: header + runtime + function library + user code (VBA/CATScript compatible)."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    header = [
        "' ==========================================================================",
        f"' KBE 工具：{title}" if title else "' KBE 工具",
        f"' 由 KBE 平台生成  {stamp}" + (f"  task={task_id} v{version}" if task_id else ""),
        "' 交互运行入口：CATMain    自动测试入口：KBE_TestMain(logPath, argText)",
        "' ==========================================================================",
    ]
    return "\n".join(header) + "\n" + runtime_source() + "\n" + library_source() + "\n" + code.strip() + "\n"


def module_name(title: str, fallback: str = "KBE_Tool") -> str:
    ascii_name = re.sub(r"[^A-Za-z0-9_]", "", title.replace(" ", "_"))
    name = ascii_name if ascii_name and ascii_name[0].isalpha() else fallback
    return name[:31]


def to_bas(full_source: str, name: str) -> str:
    return f'Attribute VB_Name = "{name}"\n' + full_source


def arg_text(inputs: dict[str, str]) -> str:
    """inputs -> 'k=v;k=v' as read by KBE_Arg (';' and '=' are not allowed inside values)."""
    return ";".join(f"{k}={str(v).replace(';', ',')}" for k, v in inputs.items())


def deliverables(name: str, title: str, code: str, readme: str, task_id: int, version: int) -> dict[str, str]:
    full = assemble(code, title=title, task_id=task_id, version=version)
    return {
        f"{name}.CATScript": full,
        f"{name}.bas": to_bas(full, name),
        "README.md": readme,
    }
