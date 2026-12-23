"""ORM -> JSON dicts for API responses."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..codecheck.languages import get_language
from ..kb.service import doc_authority
from ..models import CodeVersion, KnowledgeDoc, Node, Requirement, Task, TestRun, ToolRelease, TraceEvent, User


def dt(v) -> str | None:
    return v.isoformat() if v else None


async def user_names(s: AsyncSession, ids) -> dict[int, str]:
    """User id -> display name (or user name), for the pages."""
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (await s.execute(select(User).where(User.id.in_(wanted)))).scalars()
    return {u.id: u.display_name or u.username for u in rows}


async def node_names(s: AsyncSession, ids) -> dict[int, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return {n.id: n.hostname for n in (await s.execute(select(Node).where(Node.id.in_(wanted)))).scalars()}


def task_brief(t: Task) -> dict[str, Any]:
    return {
        "id": t.id,
        "requirement_id": t.requirement_id,
        "stage": t.stage,
        "status": t.status,
        "message": t.message,
        "repair_round": t.repair_round,
        "created_at": dt(t.created_at),
        "updated_at": dt(t.updated_at),
    }


def requirement(
    r: Requirement, tasks: list[Task] | None = None, names: dict[int, str] | None = None, places: dict[int, dict] | None = None
) -> dict[str, Any]:
    out = {
        "id": r.id,
        "title": r.title,
        "description": r.description,
        "language": r.language,
        "stack": get_language(r.language).stack,
        "capability_request_id": r.capability_request_id,
        "created_by": r.created_by,
        "created_by_name": (names or {}).get(r.created_by, ""),
        "created_at": dt(r.created_at),
    }
    if tasks is not None:
        # the owner: whose PC (Bridge) runs the task's tests
        out["tasks"] = [
            task_brief(t)
            | {"owner_id": t.owner_id, "owner_name": (names or {}).get(t.owner_id, "")}
            | (places or {}).get(t.id, {})
            for t in tasks
        ]
    return out


def code_version(c: CodeVersion) -> dict[str, Any]:
    return {
        "id": c.id,
        "version": c.version,
        "source": c.source,
        "code": c.code,
        "notes": c.notes,
        "check": c.check,
        "created_at": dt(c.created_at),
        "updated_at": dt(c.updated_at or c.created_at),
    }


def test_run(r: TestRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "code_version_id": r.code_version_id,
        "node_id": r.node_id,
        "ok": r.ok,
        "run_dir": r.run_dir,
        "macro": r.macro,
        "assertions": r.assertions,
        "log": r.log,
        "duration_s": r.duration_s,
        "created_at": dt(r.created_at),
    }


def trace(e: TraceEvent, full: bool = False) -> dict[str, Any]:
    out = {
        "id": e.id,
        "stage": e.stage,
        "kind": e.kind,
        "name": e.name,
        "ok": e.ok,
        "duration_ms": e.duration_ms,
        "tokens_in": e.tokens_in,
        "tokens_out": e.tokens_out,
        "created_at": dt(e.created_at),
    }
    if full:
        out |= {"input": e.input, "output": e.output}
    return out


def node(n: Node, live: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "id": n.id,
        "user_id": n.user_id,
        "hostname": n.hostname,
        "ip": n.ip or "",
        "stack": ((n.info or {}).get("info") or {}).get("stack") or "catia",
        "online": bool(live),
        "info": n.info,
        "last_seen_at": dt(n.last_seen_at),
        "live": live,
    }


def kdoc(d: KnowledgeDoc, chunks: int | None = None) -> dict[str, Any]:
    return {
        "id": d.id,
        "kind": d.kind,
        "title": d.title,
        "source": d.source,
        "origin": d.origin,
        "meta": d.meta,
        "enabled": d.enabled,
        "status": d.status or "approved",
        "language": d.language,
        "stack": d.stack or "catia",
        "authority": doc_authority(d),
        "authority_set": d.authority is not None,
        "review": d.review,
        "ref_count": d.ref_count or 0,
        "chunks": chunks,
        "created_at": dt(d.created_at),
    }


def release(r: ToolRelease, req: Requirement | None = None, names: dict[int, str] | None = None) -> dict[str, Any]:
    return {
        "id": r.id,
        "requirement_id": r.requirement_id,
        "title": req.title if req else "",
        "language": req.language if req else "",
        "stack": get_language(req.language).stack if req else "",
        "released_by_name": (names or {}).get(r.released_by, ""),
        "task_id": r.task_id,
        "name": r.name,
        "version": r.version,
        "notes": r.notes or "",
        "files": sorted(r.files),
        "released_by": r.released_by,
        "created_at": dt(r.created_at),
        "updated_at": dt(r.updated_at or r.created_at),
    }


HIDDEN = "（代码只有管理员可见）"
_CODE_KEYS = {"code", "catscript", "macro", "script"}
_FENCED = re.compile(r"```.*?(?:```|$)", re.S)


def hide_code(v: Any) -> Any:
    """Task data as non-admins see it: no program code (code fields, ``` blocks in texts such as AI replies)."""
    if isinstance(v, dict):
        return {k: HIDDEN if k in _CODE_KEYS and isinstance(x, str) and x else hide_code(x) for k, x in v.items()}
    if isinstance(v, list):
        return [hide_code(x) for x in v]
    if isinstance(v, str) and "```" in v:
        return _FENCED.sub(HIDDEN, v)
    return v
