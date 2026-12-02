from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__
from ..models import Task, ToolRelease, User
from ..services import Services
from .deps import current_user, get_session, get_svc

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health(svc: Services = Depends(get_svc)):
    return {"ok": True, "version": __version__, "nodes_online": len(svc.hub.conns)}


@router.get("/me")
async def me(user: User = Depends(current_user)):
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "roles": user.roles}


@router.get("/system/external-mcp")
async def external_status(svc: Services = Depends(get_svc)):
    """Connectivity and tool list of each configured external MCP server."""
    return await svc.external.status()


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
