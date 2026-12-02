from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..kb.ingest import SUPPORTED, ingest_paths
from ..kb.service import KINDS
from ..models import KnowledgeChunk, KnowledgeDoc, SystemMeta, User
from ..services import Services, start_kb_job
from . import serializers as ser
from .deps import get_session, get_svc, require_admin

router = APIRouter(prefix="/api/kb", tags=["knowledge"])


@router.get("/search")
async def search(
    q: str, kinds: str | None = None, k: int = 8, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)
):
    hits = await svc.kb.search(s, q, kinds.split(",") if kinds else None, k)
    return [h.to_dict() for h in hits]


@router.get("/api/{name}")
async def api_lookup(name: str, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """'Interface' -> all members (with inherited ones); 'Interface.Member' or 'Member' -> matching members."""
    model = await svc.kb.api_model(s)
    if "." not in name and model.canonical(name):
        iface = model.canonical(name)
        return {
            "interface": iface,
            "bases": model.bases(iface)[1:],
            "derived": model.derived(iface),
            "doc": model.interfaces[iface].get("doc", ""),
            "members": [{"signature": m.signature, "kind": m.kind, "doc": m.doc} for m in model.members_of(iface)],
        }
    mems = await svc.kb.lookup_api(s, [name])
    return {"members": [{"signature": m.signature, "kind": m.kind, "doc": m.doc, "interface": m.interface} for m in mems]}


@router.get("/stats")
async def stats(s: AsyncSession = Depends(get_session)):
    rows = (await s.execute(select(KnowledgeDoc.kind, func.count()).group_by(KnowledgeDoc.kind))).all()
    chunks = (await s.execute(select(func.count()).select_from(KnowledgeChunk))).scalar_one()
    meta = await s.get(SystemMeta, "api")
    return {"docs": dict(rows), "chunks": chunks, "api": meta.value if meta else None}


@router.get("/docs")
async def list_docs(kind: str | None = None, limit: int = 200, s: AsyncSession = Depends(get_session)):
    q = select(KnowledgeDoc).order_by(KnowledgeDoc.id.desc()).limit(limit)
    if kind:
        q = q.where(KnowledgeDoc.kind == kind)
    docs = (await s.execute(q)).scalars().all()
    counts = dict(
        (
            await s.execute(
                select(KnowledgeChunk.doc_id, func.count())
                .where(KnowledgeChunk.doc_id.in_([d.id for d in docs]))
                .group_by(KnowledgeChunk.doc_id)
            )
        ).all()
    )
    return [ser.kdoc(d, counts.get(d.id, 0)) for d in docs]


@router.get("/docs/{did}")
async def get_doc(did: int, s: AsyncSession = Depends(get_session)):
    d = await s.get(KnowledgeDoc, did)
    if d is None:
        raise HTTPException(404)
    chunks = (
        (await s.execute(select(KnowledgeChunk.text).where(KnowledgeChunk.doc_id == did).order_by(KnowledgeChunk.seq)))
        .scalars()
        .all()
    )
    return ser.kdoc(d, len(chunks)) | {"chunks_text": list(chunks)}


class DocIn(BaseModel):
    kind: str = Field(description=f"one of {KINDS}")
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1)
    source: str = ""
    is_code: bool = False


@router.post("/docs")
async def add_doc(body: DocIn, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    if body.kind not in KINDS or body.kind == "api":
        raise HTTPException(400, f"kind must be one of {[k for k in KINDS if k != 'api']}")
    d = await svc.kb.add_document(
        s, kind=body.kind, title=body.title, content=body.content, source=body.source, is_code=body.is_code
    )
    await s.commit()
    return ser.kdoc(d)


@router.post("/upload")
async def upload(file: UploadFile, kind: str = "doc", s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Upload md / txt / html / docx / pdf / bas / CATScript / cs / vb (code -> kind 'code'); re-uploading
    a file with the same name replaces it."""
    name = Path(file.filename or "upload").name
    if Path(name).suffix.lower() not in SUPPORTED:
        raise HTTPException(400, f"不支持的文件类型，支持：{' '.join(sorted(SUPPORTED))}")
    if kind not in KINDS or kind == "api":
        raise HTTPException(400, "invalid kind")
    dest = Path(svc.settings.data_dir) / "uploads" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(await file.read())
    try:
        result = await ingest_paths(svc, s, [dest], kind)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    if result["errors"]:
        raise HTTPException(400, "；".join(result["errors"]))
    doc = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source == str(dest.resolve())))).scalars().first()
    return ser.kdoc(doc) if doc else result


class DocPatch(BaseModel):
    enabled: bool | None = None
    title: str | None = None


@router.patch("/docs/{did}")
async def patch_doc(did: int, body: DocPatch, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    d = await s.get(KnowledgeDoc, did)
    if d is None:
        raise HTTPException(404)
    if body.enabled is not None:
        d.enabled = body.enabled
        svc.kb.invalidate()
    if body.title:
        d.title = body.title
    await s.commit()
    return ser.kdoc(d)


@router.delete("/docs/{did}")
async def delete_doc(did: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    d = await s.get(KnowledgeDoc, did)
    if d is None:
        raise HTTPException(404)
    if d.kind == "api":
        raise HTTPException(400, "API docs are replaced with kbe-admin import-api")
    await svc.kb.delete_document(s, did)
    await s.commit()
    return {"ok": True}


@router.post("/import-api")
async def import_api(file: UploadFile, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Replace the CATIA API tables with a type-library export (JSON from kbe-admin export-typelib)."""
    data = json.loads((await file.read()).decode("utf-8-sig"))
    if "interfaces" not in data:
        raise HTTPException(400, "not an API export")
    res = await svc.kb.import_api(s, data)
    await s.commit()
    return res


# ------------------------------------------------------------------ RAG maintenance
@router.get("/rag")
async def rag_status(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Retrieval pipeline status: index, embeddings, enrichment coverage, background jobs."""
    return await svc.kb.rag_status(s) | {"jobs": svc.jobs.list()}


class JobIn(BaseModel):
    type: str = Field(description="embed | reembed | enrich | backfill")
    kinds: list[str] | None = None
    limit: int | None = Field(None, ge=1)


@router.post("/jobs")
async def start_job(body: JobIn, svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)):
    if body.type not in ("embed", "reembed", "enrich", "backfill"):
        raise HTTPException(400, "type must be embed / reembed / enrich / backfill")
    if body.type in ("embed", "reembed") and not svc.kb.embedder.enabled:
        raise HTTPException(409, "没有配置向量模型（KBE_EMBED_PROVIDER=none），见 docs/RAG.md")
    try:
        job = start_kb_job(svc, body.type, body.model_dump(exclude_none=True, exclude={"type"}))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return job.to_dict()


@router.get("/jobs")
async def list_jobs(svc: Services = Depends(get_svc)):
    return svc.jobs.list()


@router.post("/import-chm")
async def import_chm_upload(file: UploadFile, svc: Services = Depends(get_svc), _admin: User = Depends(require_admin)):
    """Upload the CATIA V5 Automation help (.chm); decompiled with hh.exe and imported in the background."""
    name = Path(file.filename or "help.chm").name
    if not name.lower().endswith(".chm"):
        raise HTTPException(400, "需要 .chm 文件")
    dest = Path(svc.settings.data_dir) / "uploads" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(await file.read())
    try:
        job = start_kb_job(svc, "chm", {"path": str(dest)})
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return job.to_dict()
