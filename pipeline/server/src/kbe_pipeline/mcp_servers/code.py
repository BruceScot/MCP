"""code-mcp: static checking and runtime assembly for KBE VBA/CATScript code."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from kbe_shared.config import get_settings
from pydantic import Field

from ..codecheck import check_code, load_api_model
from ..codecheck.runtime import assemble
from . import Server

server = Server(name="kbe-code", instructions="KBE 代码工具：静态检查（语法块、安全规则、CATIA API 校验）和运行时组装。")
_api = None


def api():
    global _api
    if _api is None:
        p = get_settings().api_db_path
        _api = load_api_model(Path(p) if p else None)
    return _api


@server.tool()
def code_check(code: Annotated[str, Field(description="包含 Sub KBEMain() 的 VBA/CATScript 代码")]) -> dict:
    """静态检查代码，返回问题列表（error 必须修复）。"""
    return check_code(code, api()).to_dict()


@server.tool()
def code_assemble(code: str, title: str = "") -> str:
    """把用户代码与 KBE 运行时、函数库组装成可在 CATIA 中直接运行的完整宏。"""
    return assemble(code, title=title)


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8100)
    a = ap.parse_args()
    if a.transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
