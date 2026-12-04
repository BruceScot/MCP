"""Administrators: let the model write catia-mcp tools for capability requests, review them, build and publish."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import toolgen
from ..models import CapabilityRequest, GeneratedTool, User
from ..nodes.packages import PackageInvalid, read_manifest
from ..services import Services
from .deps import get_session, get_svc, require_admin
from .mcp_packages import add_package, rollout

router = APIRouter(prefix="/api/toolgen", tags=["toolgen"])
log = logging.getLogger("kbe.toolgen")
LOG_LINES = 300
NO_SOURCE = "找不到 catia-mcp 源码：请设置 KBE_CATIA_MCP_SRC（含 src/catia_mcp 和 scripts/build_package.py 的目录）"
NO_COMPILER = "本机没有 Nuitka，不能编译：pip install nuitka 并安装 Visual Studio Build Tools，或下载代码手工构建"


def _src(svc: Services) -> Path:
    src = toolgen.source_dir(svc.settings)
    if src is None:
        raise HTTPException(409, NO_SOURCE)
    return src


def _work(svc: Services) -> Path:
    return toolgen.work_dir(svc.settings)


def _build_state(svc: Services) -> dict[str, Any]:
    return svc.extras.setdefault("toolgen_build", {"state": "idle", "log": [], "package_id": None})


def _out(t: GeneratedTool) -> dict[str, Any]:
    return {
        "id": t.id,
        "request_id": t.request_id,
        "module": t.module,
        "code": t.code,
        "tool_names": t.tool_names,
        "summary": t.summary,
        "status": t.status,
        "check": t.check,
        "package_id": t.package_id,
        "created_at": t.created_at.isoformat(),
    }


@router.get("")
async def overview(s: AsyncSession = Depends(get_session), _: User = Depends(require_admin), svc: Services = Depends(get_svc)):
    src = toolgen.source_dir(svc.settings)
    rows = (await s.execute(select(GeneratedTool).order_by(GeneratedTool.id.desc()))).scalars().all()
    build = _build_state(svc)
    return {
        "source": str(src) if src else None,
        "compiler": toolgen.compiler_available(),
        "default_version": f"{toolgen.base_version(src)}.gen{datetime.now(UTC):%Y%m%d%H%M}" if src else "",
        "tools": [_out(t) for t in rows],
        "build": {k: build[k] for k in ("state", "package_id", "version", "error", "started_at", "finished_at") if k in build}
        | {"log": build["log"][-80:]},
    }


class GenerateIn(BaseModel):
    request_id: int | None = None
    title: str = ""
    description: str = ""


@router.post("/generate")
async def generate(
    body: GenerateIn,
    s: AsyncSession = Depends(get_session),
    admin: User = Depends(require_admin),
    svc: Services = Depends(get_svc),
):
    src = _src(svc)
    req = await s.get(CapabilityRequest, body.request_id) if body.request_id else None
    if body.request_id and req is None:
        raise HTTPException(404, "没有这个能力需求")
    if req is None and not body.title.strip():
        raise HTTPException(422, "请描述要生成的能力")
    if req is not None:
        row = await toolgen.draft(svc, s, src, req, admin.id, body.description)
    else:
        text = f"{body.title}\n{body.description}".strip()
        code, summary, result, module = await toolgen.write(svc, src, text, None, svc.tracer(None, "toolgen"))
        row = GeneratedTool(request_id=None, created_by=admin.id, module=await toolgen.unique_module(s, module, None))
        row.code, row.summary, row.check, row.tool_names = code, summary, result, result.get("tools", [])
        s.add(row)
    await s.commit()
    return _out(row)


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=200_000)


async def _row(s: AsyncSession, tid: int) -> GeneratedTool:
    row = await s.get(GeneratedTool, tid)
    if row is None:
        raise HTTPException(404, "没有这个生成的工具")
    return row


@router.put("/{tid}")
async def save(
    tid: int,
    body: CodeIn,
    s: AsyncSession = Depends(get_session),
    _: User = Depends(require_admin),
    svc: Services = Depends(get_svc),
):
    """The administrator's edit: checked again; an approved module goes back to draft."""
    row = await _row(s, tid)
    if row.status == "retired":
        raise HTTPException(409, "已停用的工具不能修改")
    result = await toolgen.check(_src(svc), row.module, body.code, _work(svc) / "check")
    row.code, row.check, row.tool_names, row.status = body.code, result, result["tools"], "draft"
    await s.commit()
    return _out(row)


@router.post("/{tid}/approve")
async def approve(
    tid: int, s: AsyncSession = Depends(get_session), admin: User = Depends(require_admin), svc: Services = Depends(get_svc)
):
    row = await _row(s, tid)
    if not (row.check or {}).get("ok"):
        raise HTTPException(409, "检查没有通过，不能采用")
    row.status = "approved"
    req = await s.get(CapabilityRequest, row.request_id) if row.request_id else None
    if req is not None and req.status in ("open", "accepted"):
        # published automatically (and the requesters notified) once a node runs a package with these tools
        req.status, req.tool_names = "accepted", row.tool_names
        req.admin_note = req.admin_note or "由 AI 生成、管理员审核的 catia-mcp 新工具，随下一个 catia-mcp 版本发布。"
    await s.commit()
    return _out(row)


@router.post("/{tid}/retire")
async def retire(tid: int, s: AsyncSession = Depends(get_session), _: User = Depends(require_admin)):
    """Leave the module out of later builds (nodes keep it until a newer package is published)."""
    row = await _row(s, tid)
    row.status = "retired"
    await s.commit()
    return _out(row)


class BuildIn(BaseModel):
    version: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._+-]+$")
    compiled: bool = True
    publish: bool = False


@router.post("/build")
async def build(
    body: BuildIn,
    s: AsyncSession = Depends(get_session),
    admin: User = Depends(require_admin),
    svc: Services = Depends(get_svc),
):
    """Build a catia-mcp package with every approved module (in the background)."""
    src = _src(svc)
    state = _build_state(svc)
    if state["state"] == "running":
        raise HTTPException(409, "已有构建在进行")
    if body.compiled and not toolgen.compiler_available():
        raise HTTPException(409, NO_COMPILER)
    rows = (await s.execute(select(GeneratedTool).where(GeneratedTool.status == "approved"))).scalars().all()
    if not rows:
        raise HTTPException(409, "没有已采用的生成工具")
    modules = {r.module: r.code for r in rows}
    state.clear()
    state.update(
        state="running",
        log=[],
        package_id=None,
        version=body.version,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        modules=list(modules),
    )
    state["job"] = asyncio.create_task(_build_job(svc, src, modules, body, admin.id))
    return {"ok": True}


async def _build_job(svc: Services, src: Path, modules: dict[str, str], body: BuildIn, user_id: int) -> None:
    state = _build_state(svc)

    def line(text: str) -> None:
        state["log"] = (state["log"] + [text])[-LOG_LINES:]

    work = _work(svc) / "build"
    try:
        root = toolgen.prepare_build(src, modules, work)
        line(f"catia-mcp 源码：{src}；加入模块：{', '.join(sorted(modules))}")
        path = await toolgen.run_build(root, body.version, body.compiled, work / "dist", line)
        data = path.read_bytes()
        manifest = read_manifest(data)
        async with svc.sm() as s:
            pkg = add_package(s, svc, data, manifest, f"包含 AI 生成的工具：{', '.join(sorted(modules))}", user_id)
            await s.flush()
            for r in (await s.execute(select(GeneratedTool).where(GeneratedTool.module.in_(modules)))).scalars():
                r.package_id = pkg.id
            await s.commit()
            state["package_id"] = pkg.id
        line(f"已登记为 catia-mcp 包 #{pkg.id}（{manifest['version']}，{manifest['ext_suffix']}）")
        if body.publish:
            await rollout(svc).publish(pkg.id)
            line("已发布：在线执行节点会在 CATIA 空闲时安装")
        state["state"] = "done"
    except (PackageInvalid, RuntimeError, OSError) as exc:
        state.update(state="failed", error=str(exc))
        line(f"失败：{exc}")
    except Exception as exc:  # noqa: BLE001 - keep the server up, show it on the page
        log.exception("toolgen build failed")
        state.update(state="failed", error=repr(exc))
        line(f"失败：{exc!r}")
    finally:
        state["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        state.pop("job", None)
