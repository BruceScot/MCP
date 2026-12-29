"""kb-mcp: KBE knowledge base over MCP (shares the platform database)."""

from __future__ import annotations

from typing import Annotated

from kbe_platform.interface import Services
from kbe_shared.config import get_settings
from kbe_shared.db import init_db
from pydantic import Field

from . import Server

server = Server(name="kbe-kb", instructions="KBE 知识库：CATIA V5R34 API、KBE 函数库、设计规范、历史案例、修复经验。")
_svc: Services | None = None


async def svc() -> Services:
    global _svc
    if _svc is None:
        _svc = Services.build(get_settings())
        await init_db(_svc.engine)
    return _svc


@server.tool()
async def kb_search(
    query: Annotated[str, Field(description="自然语言或 API 名称")],
    kinds: Annotated[list[str] | None, Field(description="api/doc/funclib/case/errorfix/rule/code/recipe")] = None,
    k: Annotated[int, Field(ge=1, le=30)] = 8,
) -> list[dict]:
    """混合检索知识库（关键词 + 向量 + 可选重排）。"""
    s_ = await svc()
    async with s_.sm() as s:
        return [h.to_dict() for h in await s_.kb.search(s, query, kinds, k)]


@server.tool()
async def kb_api(name: Annotated[str, Field(description="接口名，或 接口.成员，或 成员名")]) -> dict:
    """精确查询 CATIA API（R34 类型库），接口名返回全部成员（含继承）。"""
    s_ = await svc()
    async with s_.sm() as s:
        model = await s_.kb.api_model(s)
        if "." not in name and model.canonical(name):
            iface = model.canonical(name)
            return {
                "interface": iface,
                "bases": model.bases(iface)[1:],
                "members": [m.signature for m in model.members_of(iface)],
            }
        return {"members": [m.signature for m in await s_.kb.lookup_api(s, [name])]}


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
