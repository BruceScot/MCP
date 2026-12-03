from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__, settings_store
from ..llm.profiles import load_profile
from ..models import Task, ToolRelease, User
from ..services import Services
from ..settings_store import RuntimeSettings
from .deps import current_user, get_session, get_svc, require_admin

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health(svc: Services = Depends(get_svc)):
    return {"ok": True, "version": __version__, "nodes_online": len(svc.hub.conns)}


@router.get("/me")
async def me(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    is_admin = user.username in svc.settings.admin_users or "admin" in (user.roles or [])
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "roles": user.roles,
        "is_admin": is_admin,
    }


@router.get("/system/external-mcp")
async def external_status(svc: Services = Depends(get_svc)):
    """Connectivity and tool list of each configured external MCP server."""
    return await svc.external.status()


@router.get("/system/settings")
async def get_settings_view(svc: Services = Depends(get_svc)):
    """Effective settings for the System page (the API key itself is never returned)."""
    return settings_store.view(svc.settings)


@router.put("/system/settings")
async def put_settings(
    body: RuntimeSettings,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    _admin: User = Depends(require_admin),
):
    values = body.model_dump(exclude_none=True)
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
    await svc.rebuild_llm()
    return settings_store.view(svc.settings)


@router.delete("/system/settings")
async def reset_settings(
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)
):
    """Drop the page's overrides; values revert to kbe-local.toml / environment."""
    await settings_store.clear(s)
    settings_store.restore(svc.settings, svc.extras.get("settings_base") or {})
    await s.commit()
    await svc.rebuild_llm()
    return settings_store.view(svc.settings)


@router.post("/system/llm-test")
async def llm_test(svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)):
    """One tiny chat call with the current settings, so a wrong key/model is found before the next task."""
    t0 = time.monotonic()
    try:
        msg = await asyncio.wait_for(
            svc.llm.chat([{"role": "user", "content": "连接测试：请只回复 OK"}], purpose="settings-test", temperature=0),
            timeout=min(60.0, svc.settings.llm_timeout_s),
        )
        return {
            "ok": True,
            "model": svc.settings.llm_model,
            "reply": (msg.get("content") or "").strip()[:200],
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc) or repr(exc), "duration_ms": int((time.monotonic() - t0) * 1000)}


@router.get("/system")
async def system_info(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    st = svc.settings
    by_status = dict((await s.execute(select(Task.status, func.count()).group_by(Task.status))).all())
    releases = (await s.execute(select(func.count()).select_from(ToolRelease))).scalar_one()
    return {
        "version": __version__,
        "llm": {"provider": st.llm_provider, "model": st.llm_model, "profile": svc.llm.profile.model_dump()},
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
