from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__, settings_store
from ..llm import models_file
from ..llm.profiles import load_profile
from ..models import Task, ToolRelease, User
from ..services import Services
from ..settings_store import RuntimeSettings
from .deps import current_user, get_session, get_svc, is_admin, require_admin

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health(svc: Services = Depends(get_svc)):
    return {"ok": True, "version": __version__, "nodes_online": len(svc.hub.conns)}


@router.get("/me")
async def me(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "roles": user.roles,
        "is_admin": is_admin(user, svc),
    }


@router.get("/system/external-mcp")
async def external_status(svc: Services = Depends(get_svc)):
    """Connectivity and tool list of each configured external MCP server."""
    return await svc.external.status()


@router.get("/system/settings")
async def get_settings_view(svc: Services = Depends(get_svc)):
    """Effective settings for the System page (the API key itself is never returned)."""
    return _view(svc)


def _view(svc: Services) -> dict:
    mf = svc.llm.models_file
    return settings_store.view(svc.settings) | {"models_file": models_file.view(mf) if mf else None}


@router.put("/system/settings")
async def put_settings(
    body: RuntimeSettings,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    _admin: User = Depends(require_admin),
):
    values = body.model_dump(exclude_none=True)
    mf = svc.llm.models_file
    if mf and any(k.startswith("llm_") for k in values):
        raise HTTPException(409, f"大模型连接由 {mf.path} 管理，请在该文件中修改，然后在本页点“重新加载”")
    if not values.get("llm_api_key"):
        values.pop("llm_api_key", None)  # empty = keep the current key
    if "llm_profile" in values:
        try:
            load_profile(values["llm_profile"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    await settings_store.save(s, values)
    await s.commit()
    settings_store.apply(svc.settings, values)
    await _rebuild(svc)
    return _view(svc)


@router.delete("/system/settings")
async def reset_settings(
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)
):
    """Drop the page's overrides; values revert to kbe-local.toml / environment."""
    await settings_store.clear(s)
    settings_store.restore(svc.settings, svc.extras.get("settings_base") or {})
    await s.commit()
    await _rebuild(svc)
    return _view(svc)


@router.post("/system/models/reload")
async def reload_models(svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)):
    """Read models.toml again (after editing keys or models) without restarting the platform."""
    await _rebuild(svc)
    return _view(svc)


async def _rebuild(svc: Services) -> None:
    try:
        await svc.rebuild_llm()
    except ValueError as exc:  # models.toml does not parse: the previous models stay in use
        raise HTTPException(422, f"模型配置有误，仍使用之前的模型：{exc}") from exc


@router.post("/system/llm-test")
async def llm_test(svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)):
    """One tiny chat call per model (each role of models.toml), so a wrong key/model is found before the next task."""
    gateways = getattr(svc.llm, "gateways", None) or {"reasoning": svc.llm}
    results = await asyncio.gather(*(_ping(role, gw) for role, gw in gateways.items()))
    first = results[0]
    return first | {"ok": all(r["ok"] for r in results), "roles": results if len(results) > 1 else []}


async def _ping(role: str, gw) -> dict:
    t0 = time.monotonic()
    out = {"role": role, "model": gw.settings.llm_model}
    try:
        msg = await asyncio.wait_for(
            gw.chat([{"role": "user", "content": "连接测试：请只回复 OK"}], purpose="settings-test", temperature=0),
            timeout=min(60.0, gw.settings.llm_timeout_s),
        )
        return out | {"ok": True, "reply": (msg.get("content") or "").strip()[:200], "duration_ms": _ms(t0)}
    except Exception as exc:  # noqa: BLE001
        return out | {"ok": False, "error": str(exc) or repr(exc), "duration_ms": _ms(t0)}


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


@router.get("/system")
async def system_info(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    st = svc.settings
    by_status = dict((await s.execute(select(Task.status, func.count()).group_by(Task.status))).all())
    releases = (await s.execute(select(func.count()).select_from(ToolRelease))).scalar_one()
    return {
        "version": __version__,
        "llm": {"provider": st.llm_provider, "model": st.llm_model, "profile": svc.llm.profile.model_dump()},
        "models_file": models_file.view(svc.llm.models_file) if svc.llm.models_file else None,
        "embedding": {"provider": st.embed_provider, "model": st.embed_model, "dim": st.embed_dim},
        "rerank": {"provider": st.rerank_provider, "model": st.rerank_model},
        "rag": {
            "query_expansion": st.rag_query_expansion,
            "mcp_server": st.rag_mcp_server or None,
            "mcp_kinds": st.rag_mcp_kinds if st.rag_mcp_server else [],
        },
        "external_mcp": [
            {"name": c.get("name"), "transport": c.get("transport", "http"), "assistant_tools": c.get("assistant_tools") or []}
            for c in st.external_mcp
        ],
        "database": svc.engine.dialect.name,
        "workflow": {
            "max_repair_rounds": st.max_repair_rounds,
            "require_spec_approval": st.require_spec_approval,
            "require_review": st.require_review,
            "macro_encoding": st.macro_encoding,
        },
        "tasks": by_status,
        "releases": releases,
        "nodes_online": len(svc.hub.conns),
    }
