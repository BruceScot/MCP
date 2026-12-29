from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from kbe_platform.interface import Services, can, current_user, get_session, get_svc, require
from kbe_shared.llm.gateway import LLMError
from kbe_shared.models import KnowledgeChunk, KnowledgeDoc, SystemMeta, User
from kbe_shared.textterms import index_terms
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from .. import prompts
from ..kb import candidates, library, recipe_refs, recipe_stats, recipes, repo
from ..kb import files as kb_files
from ..kb import glossary as kb_glossary
from ..kb.ingest import SUPPORTED, code_language, ingest_paths
from ..kb.jobs import start_kb_job
from ..kb.service import KINDS
from ..workflow import actions
from . import serializers as ser

router = APIRouter(prefix="/api/kb", tags=["knowledge"])


@router.get("/search")
async def search(
    q: str,
    kinds: str | None = None,
    k: int = 8,
    language: str | None = None,
    stack: str | None = None,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
):
    """stack: only that stack's and common knowledge (as the workflow searches); empty = everything."""
    hits = await svc.kb.search(s, q, kinds.split(",") if kinds else None, k, language=language or None, stack=stack or None)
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
async def list_docs(
    response: Response,
    kind: str | None = None,
    status: str | None = None,
    stack: str | None = None,
    file: str | None = None,
    q: str | None = None,
    sort: str = "",
    samples: bool = False,
    made: str = "",
    limit: int = 200,
    s: AsyncSession = Depends(get_session),
):
    """file: only the documents of that file (key from /files); q: title keywords (all must match);
    sort=refs: most cited first; samples: macro samples only; made=yes|no: whether a recipe was drafted from it.
    Each row lists the recipes drafted from it (recipes) and the number of matching rows (X-Total-Count)."""
    words = (q or "").split()
    order = [KnowledgeDoc.id.desc()]
    if sort == "refs":  # most cited first (recipes: tasks that retrieved them)
        order.insert(0, func.coalesce(KnowledgeDoc.ref_count, 0).desc())
    q = select(KnowledgeDoc)
    for w in words:
        q = q.where(KnowledgeDoc.title.ilike(f"%{w}%"))
    if file:
        q = q.where(kb_files.where_file(file))
    if kind:
        q = q.where(KnowledgeDoc.kind == kind)
    if stack == "catia":  # NULL = from before stacks = CATIA
        q = q.where(or_(KnowledgeDoc.stack.is_(None), KnowledgeDoc.stack == "catia"))
    elif stack:
        q = q.where(KnowledgeDoc.stack == stack)
    if status == "approved":
        q = q.where(or_(KnowledgeDoc.status.is_(None), KnowledgeDoc.status == "approved"))
    elif status:
        q = q.where(KnowledgeDoc.status == status)
    if samples:
        q = q.where(recipes.sample_filter())
    if made in ("yes", "no"):
        rec = aliased(KnowledgeDoc)
        has = select(rec.id).where(rec.kind == "recipe", rec.source == literal("doc:") + cast(KnowledgeDoc.id, String)).exists()
        q = q.where(has if made == "yes" else ~has)
    total = (await s.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    docs = (await s.execute(q.order_by(*order).limit(limit))).scalars().all()
    response.headers["X-Total-Count"] = str(total)
    made_from = await recipes.made_from(s, [d.id for d in docs if d.kind == "doc"])
    counts = dict(
        (
            await s.execute(
                select(KnowledgeChunk.doc_id, func.count())
                .where(KnowledgeChunk.doc_id.in_([d.id for d in docs]))
                .group_by(KnowledgeChunk.doc_id)
            )
        ).all()
    )
    return [ser.kdoc(d, counts.get(d.id, 0)) | {"file": kb_files.file_key(d), "recipes": made_from.get(d.id, [])} for d in docs]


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


class RecipeRefIn(BaseModel):
    language: Literal["csharp", "vbnet", "pyauto"] = "csharp"
    # designer 12-24: the draft is reviewed on the 提交需求 page first (published tools to reuse can be chosen there)
    title: str | None = Field(None, min_length=1, max_length=300)
    description: str | None = Field(None, min_length=1, max_length=50000)
    manual_ops: bool = False
    ref_tools: list[int] = Field(default_factory=list, max_length=5)


@router.get("/docs/{did}/reference-programs")
async def reference_programs(did: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """The recipe's reference programs (designer 12-23), without their code."""
    d = await s.get(KnowledgeDoc, did)
    if d is None or d.kind != "recipe":
        raise HTTPException(404, "不是操作配方")
    return recipe_refs.listing(svc.settings, d, await svc.kb.document_text(s, did))


@router.get("/docs/{did}/reference-programs/{language}")
async def reference_program(did: int, language: str, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    d = await s.get(KnowledgeDoc, did)
    ref = None if d is None else recipe_refs.load(svc.settings, d, await svc.kb.document_text(s, did), language)
    if ref is None:
        raise HTTPException(404, "这个配方还没有该语言的参考程序")
    return {"code": ref["code"], "stale": ref["stale"], **ref["info"]}


@router.get("/docs/{did}/reference-draft")
async def reference_program_draft(did: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """The requirement drafted from the recipe, for the 提交需求 page."""
    d = await s.get(KnowledgeDoc, did)
    if d is None or d.kind != "recipe":
        raise HTTPException(404, "不是操作配方")
    name = d.title.removeprefix("配方：")
    text = await svc.kb.document_text(s, did)
    return {
        "title": f"参考程序：{name}"[:300],
        "description": prompts.render("recipe_reference", stack=d.stack, title=name, recipe=text),
    }


@router.post("/docs/{did}/reference-programs")
async def start_reference_program(
    did: int,
    body: RecipeRefIn,
    s: AsyncSession = Depends(get_session),
    user: User = Depends(current_user),
    svc: Services = Depends(get_svc),
):
    """A requirement drafted from the recipe; its published program becomes the recipe's reference."""
    d = await s.get(KnowledgeDoc, did)
    if d is None or d.kind != "recipe":
        raise HTTPException(404, "不是操作配方")
    text = await svc.kb.document_text(s, did)
    name = d.title.removeprefix("配方：")
    desc = body.description or prompts.render("recipe_reference", stack=d.stack, title=name, recipe=text)
    req, task = await actions.create_requirement(
        s,
        user,
        body.title or f"参考程序：{name}"[:300],
        desc,
        body.language,
        manual_ops=body.manual_ops,
        ref_tools=body.ref_tools,
    )
    task.context = {**(task.context or {}), "recipe_ref": {"doc_id": d.id, "title": d.title}}
    await s.commit()
    svc.extras["engine"].wake()
    return {"requirement": ser.requirement(req), "task": ser.task_brief(task)}


class DocIn(BaseModel):
    kind: str = Field(description=f"one of {KINDS}")
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1)
    source: str = ""
    is_code: bool = False
    language: Literal["catscript", "vba", "csharp", "vbnet", "tcjava", "pyauto"] | None = None
    authority: int | None = Field(None, ge=0, le=3)
    stack: Literal["catia", "teamcenter", "common"] | None = None


@router.post("/docs")
async def add_doc(body: DocIn, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    if body.kind not in KINDS or body.kind == "api":
        raise HTTPException(400, f"kind must be one of {[k for k in KINDS if k != 'api']}")
    d = await svc.kb.add_document(
        s,
        kind=body.kind,
        title=body.title,
        content=body.content,
        source=body.source,
        is_code=body.is_code,
        language=body.language,
        authority=body.authority,
        stack=body.stack,
    )
    await s.commit()
    return ser.kdoc(d)


@router.post("/upload")
async def upload(
    file: UploadFile,
    kind: str = "doc",
    stack: Literal["catia", "teamcenter", "common"] | None = None,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    user: User = Depends(current_user),
):
    """Upload md / txt / html / docx / pdf / chm / bas / CATScript / cs / vb (code -> kind 'code') into the
    knowledge-base folder; re-uploading a file with the same name replaces it."""
    name = Path(file.filename or "upload").name
    if Path(name).suffix.lower() not in SUPPORTED:
        raise HTTPException(400, f"不支持的文件类型，支持：{' '.join(sorted(SUPPORTED))}")
    if kind not in KINDS or kind == "api":
        raise HTTPException(400, "invalid kind")
    folder_kind = "code" if kind == "doc" and code_language(name) else kind
    dest = library.upload_folder(svc, folder_kind, stack) / name  # the folder says what was chosen here
    dest.parent.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    async with library.exclusive(svc):
        dest.write_bytes(content)
        try:
            result = await ingest_paths(svc, s, [dest], kind, stack=stack, allow_api_help=can(user, svc, "kb.manage"))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, str(exc)) from exc
        if result["errors"]:
            dest.unlink(missing_ok=True)  # not knowledge: do not leave it in the folder for the scan
            raise HTTPException(400, "；".join(result["errors"]))
    doc = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source == str(dest.resolve())))).scalars().first()
    return ser.kdoc(doc) if doc else result


# ------------------------------------------------------------------ files
@router.get("/files")
async def list_files(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """The files the knowledge base was built from (knowledge folder, CHM help, API type library, built-in knowledge)."""
    return await kb_files.list_files(s, library.root(svc))


async def _file_docs(s: AsyncSession, key: str) -> list[KnowledgeDoc]:
    docs = await kb_files.file_docs(s, key)
    if not docs:
        raise HTTPException(404, "知识库中没有这个文件")
    return docs


class FilePatch(BaseModel):
    key: str
    enabled: bool


@router.patch("/files")
async def patch_file(body: FilePatch, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    docs = await _file_docs(s, body.key)
    for d in docs:
        d.enabled = body.enabled
    await s.flush()
    await svc.kb.sync_docs(s, [d.id for d in docs])
    await s.commit()
    return {"ok": True, "docs": len(docs)}


@router.delete("/files")
async def delete_file(
    key: str, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), user: User = Depends(current_user)
):
    """Delete everything that came from a file (and the stored upload). The CHM help needs an administrator."""
    t = kb_files.file_type(key)
    if t in ("typelib", "builtin"):
        raise HTTPException(400, "API 类型库只能用新的导出文件替换；内置资料可以停用，不能删除")
    if t == "repo":
        raise HTTPException(400, repo.READ_ONLY)
    if t == "chm" and not can(user, svc, "kb.manage"):
        raise HTTPException(403, "删除 CHM 帮助需要管理员")
    async with library.exclusive(svc):
        docs = await _file_docs(s, key)
        path = kb_files.file_path(key, docs)
        for d in docs:
            await svc.kb.delete_document(s, d.id)
        await s.commit()
        kb_files.remove_upload(svc.settings.data_dir, path)
    return {"ok": True, "docs": len(docs)}


@router.get("/files/download")
async def download_file(key: str, s: AsyncSession = Depends(get_session)):
    """The original of an uploaded / ingested file (only paths the knowledge base holds)."""
    path = kb_files.file_path(key, await _file_docs(s, key))
    if not path or not Path(path).is_file():
        raise HTTPException(404, "原文件已不在服务器上")
    return FileResponse(path, filename=Path(path).name)


class RevealIn(BaseModel):
    key: str = ""  # "" = the knowledge-base folder itself


@router.post("/files/reveal")
async def reveal_file(body: RevealIn, request: Request, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Open the file's folder in Explorer (local edition, browser on the server PC); elsewhere returns the path
    for the page to copy."""
    if body.key:
        path = kb_files.file_path(body.key, await _file_docs(s, body.key))
        if not path or not Path(path).exists():
            raise HTTPException(404, "原文件已不在服务器上")
        target = Path(path)
    else:
        target = library.root(svc)
        target.mkdir(parents=True, exist_ok=True)
    opened = library.can_open(svc, request.client.host if request.client else None)
    if opened:
        library.open_in_explorer(target)
    return {"opened": opened, "path": str(target)}


@router.get("/library")
async def library_status(request: Request, svc: Services = Depends(get_svc)):
    """The knowledge-base folder: where it is, whether this browser can open it, the last scan."""
    return {
        "path": str(library.root(svc)),
        "can_open": library.can_open(svc, request.client.host if request.client else None),
        "interval_s": library.SYNC_INTERVAL_S,
        "formats": sorted(SUPPORTED),
        "kind_folders": library.KIND_FOLDER,
        "stack_folders": library.STACK_FOLDER,
        **library.status(svc),
    }


@router.post("/library/sync")
async def library_sync(svc: Services = Depends(get_svc)):
    """Scan the folder now (in the background; GET /library shows the result)."""
    if not library.status(svc)["running"]:
        task = asyncio.create_task(library.sync(svc), name="kb-library-sync")
        svc.extras.setdefault("library_tasks", set()).add(task)
        task.add_done_callback(svc.extras["library_tasks"].discard)
    return library.status(svc) | {"running": True}


@router.post("/files/replace")
async def replace_file(key: str, file: UploadFile, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Replace an uploaded file with a new one (a new version, or a file with another name). Type, stack, authority
    and the enabled switch are kept; the old file's knowledge is removed."""
    if kb_files.file_type(key) != "upload":
        raise HTTPException(400, "只能替换上传的文件；CHM 帮助和 API 类型库请重新导入")
    old = (await _file_docs(s, key))[0]
    name = Path(file.filename or "upload").name
    if Path(name).suffix.lower() not in SUPPORTED:
        raise HTTPException(400, f"不支持的文件类型，支持：{' '.join(sorted(SUPPORTED))}")
    folder = Path(key).parent if library.inside(key, library.root(svc)) else library.root(svc)  # same subfolder
    dest = (folder / name).resolve()
    if str(dest) != key and await kb_files.file_docs(s, str(dest)):
        raise HTTPException(409, f"知识库中已有同名文件 {name}，请先删除它或直接替换它")
    keep = {"enabled": old.enabled, "authority": old.authority, "language": old.language}
    kind, stack = ("doc" if old.kind == "code" else old.kind), old.stack
    dest.parent.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    async with library.exclusive(svc):
        dest.write_bytes(content)
        try:
            result = await ingest_paths(svc, s, [dest], kind, stack=stack)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, str(exc)) from exc
        if result["errors"]:
            if str(dest) != key:
                dest.unlink(missing_ok=True)
            raise HTTPException(400, "；".join(result["errors"]))
        if str(dest) != key:
            for d in await kb_files.file_docs(s, key):
                await svc.kb.delete_document(s, d.id)
        new = (await kb_files.file_docs(s, str(dest)))[0]
        new.enabled, new.authority = keep["enabled"], keep["authority"]
        if old.kind != "code" or new.kind == "code":
            new.language = new.language or keep["language"]
        await s.flush()
        await svc.kb.sync_docs(s, [new.id])
        await s.commit()
        if str(dest) != key:
            kb_files.remove_upload(svc.settings.data_dir, key)
    return {"key": str(dest), "unchanged": bool(result["skipped"])}


class DocPatch(BaseModel):
    enabled: bool | None = None
    title: str | None = None
    kind: Literal["doc", "funclib", "case", "errorfix", "rule", "code", "recipe", "module"] | None = None
    language: Literal["catscript", "vba", "csharp", "vbnet", "tcjava", "pyauto", ""] | None = None  # "" = language neutral
    stack: Literal["catia", "teamcenter", "common"] | None = None
    authority: int | None = Field(None, ge=-1, le=3)  # -1 = back to the default for the kind / origin


@router.patch("/docs/{did}")
async def patch_doc(did: int, body: DocPatch, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    async with library.exclusive(svc):  # the file may move; the folder scan must not see it half way
        d = await s.get(KnowledgeDoc, did)
        if d is None:
            raise HTTPException(404)
        if body.kind is not None and d.kind == "api":
            raise HTTPException(400, "API docs keep their type")
        if repo.is_repo(d) and any(v is not None for k, v in body.model_dump().items() if k in repo.GIT_FIELDS):
            raise HTTPException(400, repo.READ_ONLY)
        # A file of the knowledge-base folder follows its type / stack into the matching folder
        src = Path(d.source or "")
        move_to = None
        changed = (body.kind and body.kind != d.kind) or (body.stack and body.stack != (d.stack or "catia"))
        if changed and d.origin == "import" and library.inside(src, library.root(svc)) and src.is_file():
            target = library.placed_path(svc, src, body.kind or d.kind, body.stack or d.stack)
            if target.resolve() != src.resolve():
                if target.exists():
                    raise HTTPException(409, f"目标位置已有同名文件：{target}")
                move_to = target
        if body.enabled is not None:
            d.enabled = body.enabled
        if body.title:
            d.title = body.title
        if body.kind is not None and body.kind != d.kind:
            d.kind = body.kind
            for c in (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.doc_id == d.id))).scalars():
                c.kind = d.kind
                c.terms = index_terms(d.kind, svc.kb.search_text(c.text, c.enrichment))
            svc.kb.invalidate()
        if body.language is not None:
            d.language = body.language or None
        if body.stack is not None:
            d.stack = body.stack
        if body.authority is not None:
            d.authority = None if body.authority < 0 else body.authority
        if move_to is not None:
            move_to.parent.mkdir(parents=True, exist_ok=True)
            src.replace(move_to)
            d.source = str(move_to.resolve())
        await s.flush()
        await svc.kb.sync_docs(s, [d.id])
        await s.commit()
        return ser.kdoc(d)


@router.delete("/docs/{did}")
async def delete_doc(did: int, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    d = await s.get(KnowledgeDoc, did)
    if d is None:
        raise HTTPException(404)
    if d.kind == "api":
        raise HTTPException(400, "API docs are replaced with kbe-admin import-api")
    if repo.is_repo(d):
        raise HTTPException(400, repo.READ_ONLY)
    await svc.kb.delete_document(s, did)
    await s.commit()
    return {"ok": True}


@router.post("/import-api")
async def import_api(file: UploadFile, s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Replace the CATIA API tables with a type-library export (JSON from kbe-admin export-typelib)."""
    data = json.loads((await file.read()).decode("utf-8-sig"))
    if "interfaces" not in data:
        raise HTTPException(400, "not an API export")
    # the CHM help import writes descriptions into the same tables: never both at once
    async with library.exclusive(svc):
        res = await svc.kb.import_api(s, data)
        await s.commit()
    return res


# ------------------------------------------------------------------ RAG maintenance
@router.get("/rag")
async def rag_status(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Retrieval pipeline status: index, embeddings, enrichment coverage, background jobs."""
    return await svc.kb.rag_status(s) | {"jobs": svc.jobs.list()}


JOB_TYPES = ("embed", "reembed", "sparse", "enrich", "backfill", "retokenize")


class JobIn(BaseModel):
    type: str = Field(description=" | ".join(JOB_TYPES))
    kinds: list[str] | None = None
    limit: int | None = Field(None, ge=1)


@router.post("/jobs")
async def start_job(body: JobIn, svc: Services = Depends(get_svc), _admin: User = Depends(require("kb.manage"))):
    if body.type not in JOB_TYPES:
        raise HTTPException(400, "type must be " + " / ".join(JOB_TYPES))
    if body.type in ("embed", "reembed") and not svc.kb.embedder.enabled:
        raise HTTPException(409, "没有配置向量模型（KBE_EMBED_PROVIDER=none），见 docs/RAG.md")
    if body.type == "sparse" and not svc.kb.sparse.enabled:
        raise HTTPException(409, "没有启用稀疏检索（KBE_SPARSE_PROVIDER=none），见 docs/RAG.md")
    try:
        job = start_kb_job(svc, body.type, body.model_dump(exclude_none=True, exclude={"type"}))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return job.to_dict()


@router.get("/jobs")
async def list_jobs(svc: Services = Depends(get_svc)):
    return svc.jobs.list()


@router.post("/import-chm")
async def import_chm_upload(
    file: UploadFile,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    _admin: User = Depends(require("kb.manage")),
):
    """Upload the CATIA V5 Automation help (.chm) into the knowledge-base folder; the folder scan (started now,
    in the background) recognises it and imports it as API help."""
    name = Path(file.filename or "help.chm").name
    if not name.lower().endswith(".chm"):
        raise HTTPException(400, "需要 .chm 文件")
    dest = library.root(svc) / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    async with library.exclusive(svc):
        dest.write_bytes(content)
        for d in (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source.like("chm:%")))).scalars():
            d.meta = {k: v for k, v in (d.meta or {}).items() if k != "imported"}  # import again even if unchanged
        await s.commit()
    return await library_sync(svc)


# ------------------------------------------------------------------ operation recipes (drafts wait for review)
class MacroRecipeIn(BaseModel):
    title: str = Field("", max_length=200)
    description: str = Field("", max_length=2000)
    code: str = Field(min_length=10, max_length=60000)


@router.post("/recipes/from-macro")
async def recipe_from_macro(
    body: MacroRecipeIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    user: User = Depends(current_user),
):
    """A macro the designer recorded in CATIA (Tools > Macro > Start Recording) -> a recipe draft for review."""
    material = (f"操作说明：{body.description}\n\n" if body.description else "") + f"录制的宏：\n{body.code}"
    try:
        d = await recipes.draft(
            svc,
            s,
            origin="macro",
            material=material,
            title=body.title,
            source=f"macro:{user.username}",
            meta={"recorded_by": user.username},
        )
    except LLMError as exc:
        raise HTTPException(502, f"大模型调用失败：{exc}") from exc
    if d is None:
        raise HTTPException(422, "宏中没有找到可以整理成配方的 CATIA 调用链")
    await s.commit()
    return ser.kdoc(d, 1)


class DocsRecipeIn(BaseModel):
    doc_ids: list[int] = Field(min_length=1, max_length=10)
    auto_approve: bool = False  # trusted material (official samples): approve unless the chain names unknown members


@router.post("/recipes/from-docs")
async def recipe_from_docs(
    body: DocsRecipeIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    admin: User = Depends(require("kb.manage")),
):
    """Textbook / manual sections already in the knowledge base -> recipe drafts (one per section) for review,
    or approved at once with auto_approve when every member of the call chain appears in the section and the
    recipe is not a near duplicate of an existing one (duplicate_of)."""
    out = []
    for did in body.doc_ids:
        try:
            r = await recipes.draft_from_doc(svc, s, did, auto=body.auto_approve, user=admin.username)
        except LLMError as exc:
            await s.rollback()
            out.append({"doc_id": did, "ok": False, "error": f"大模型调用失败：{exc}"})
            continue
        if "recipe" in r:
            r["recipe"] = ser.kdoc(r["recipe"], 1)
        out.append(r)
    return out


class DocsRecipeJobIn(BaseModel):
    doc_ids: list[int] = []
    samples: bool = False  # every macro sample in the knowledge base (documents with a CATMain entry point)
    auto_approve: bool = False
    redo: bool = False  # also documents that already have a recipe


@router.post("/recipes/from-docs/job")
async def recipe_job(body: DocsRecipeJobIn, svc: Services = Depends(get_svc), admin: User = Depends(require("kb.manage"))):
    """Many documents -> recipes as a background job (progress under 检索管道 and on the knowledge page)."""
    ids = list(dict.fromkeys(body.doc_ids))
    if body.samples:
        async with svc.sm() as s:
            q = select(KnowledgeDoc.id).where(recipes.sample_filter(), KnowledgeDoc.enabled.is_not(False))
            ids += [i for i in (await s.execute(q.order_by(KnowledgeDoc.id))).scalars() if i not in ids]
    if not ids:
        raise HTTPException(400, "没有要整理的资料")

    async def run(job, progress):
        async with svc.sm() as s:
            return await recipes.draft_many(
                svc, s, ids, auto=body.auto_approve, redo=body.redo, user=admin.username, progress=progress
            )

    try:
        job = svc.jobs.start("recipe", {"docs": len(ids), "auto_approve": body.auto_approve}, run)
    except RuntimeError as exc:
        raise HTTPException(409, "已有整理配方的任务在运行") from exc
    return job.to_dict()


@router.get("/recipes/duplicates")
async def recipe_duplicates(s: AsyncSession = Depends(get_session), _admin: User = Depends(require("kb.manage"))):
    """Groups of near-duplicate recipes; the first of each group is the suggested one to keep."""
    return await recipes.duplicate_groups(s)


class BulkDeleteIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)


@router.post("/docs/delete")
async def delete_docs(
    body: BulkDeleteIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    _admin: User = Depends(require("kb.manage")),
):
    """Delete many knowledge entries at once (API entries are replaced by importing the type library instead)."""
    docs = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.id.in_(body.ids)))).scalars().all()
    deleted = [d.id for d in docs if d.kind != "api" and not repo.is_repo(d)]
    for did in deleted:
        await svc.kb.delete_document(s, did)
    await s.commit()
    return {"deleted": len(deleted), "skipped": len(body.ids) - len(deleted)}


# ------------------------------------------------------------------ review of learned knowledge
@router.get("/review")
async def review_queue(
    response: Response,
    status: str = "pending",
    kind: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
):
    """Learned cases / repair experience / recipes waiting for an administrator, a page at a time, with their text,
    the task they came from and look-alike knowledge already in use (to spot duplicates; keyword match only)."""
    where = [KnowledgeDoc.status == status, *([KnowledgeDoc.kind == kind] if kind else [])]
    response.headers["X-Total-Count"] = str(await s.scalar(select(func.count()).select_from(KnowledgeDoc).where(*where)))
    docs = (
        (
            await s.execute(
                select(KnowledgeDoc).where(*where).order_by(KnowledgeDoc.id.desc()).offset((page - 1) * size).limit(size)
            )
        )
        .scalars()
        .all()
    )
    texts: dict[int, list[str]] = {d.id: [] for d in docs}
    for did, t in (
        await s.execute(
            select(KnowledgeChunk.doc_id, KnowledgeChunk.text)
            .where(KnowledgeChunk.doc_id.in_(list(texts)))
            .order_by(KnowledgeChunk.seq)
        )
    ).all():
        texts[did].append(t)
    out = []
    for d in docs:
        text_ = "\n".join(texts[d.id])
        out.append(
            ser.kdoc(d, len(texts[d.id]))
            | {
                "text": text_,
                "task_id": (d.meta or {}).get("task_id"),
                "similar": await svc.kb.similar_docs(s, text_[:600], [d.kind], exclude=d.id),
            }
        )
    return out


@router.get("/review/count")
async def review_count(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    return {"pending": await svc.kb.pending_count(s)}


class ReviewIn(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = ""
    title: str | None = Field(None, max_length=500)
    content: str | None = None  # edited text (approve after correcting it)


class ReviewBatchIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)
    decision: Literal["approve", "reject"]
    comment: str = ""


@router.post("/review/batch")
async def review_batch(
    body: ReviewBatchIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    admin: User = Depends(require("kb.manage")),
):
    """Approve or reject several items at once (e.g. recipes drafted from official samples)."""
    done = 0
    for d in (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.id.in_(body.ids)))).scalars().all():
        if d.status in ("pending", "rejected"):
            await svc.kb.review_doc(s, d, body.decision, admin.username, body.comment)
            done += 1
    await s.commit()
    return {"done": done, "skipped": len(body.ids) - done}


@router.post("/review/{did}")
async def review_decide(
    did: int,
    body: ReviewIn,
    s: AsyncSession = Depends(get_session),
    svc: Services = Depends(get_svc),
    admin: User = Depends(require("kb.manage")),
):
    d = await s.get(KnowledgeDoc, did)
    if d is None:
        raise HTTPException(404)
    edit = body.decision == "approve" and bool(body.title or body.content)
    if d.status not in ("pending", "rejected", "approved") and not (
        edit and d.kind != "api" and d.origin not in ("import", "repo")
    ):
        raise HTTPException(409, "这份资料不需要审核")
    await svc.kb.review_doc(s, d, body.decision, admin.username, body.comment, body.title, body.content)
    await s.commit()
    return ser.kdoc(d)


@router.get("/library-candidates")
async def library_candidates(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """CATIA API members that keep failing in tasks: what to wrap in the KBE function library next."""
    return await candidates.library_candidates(s, await svc.kb.api_model(s))


@router.get("/recipes/stats")
async def recipes_stats(s: AsyncSession = Depends(get_session)):
    """How often the programs built with each recipe worked in CATIA."""
    return await recipe_stats.recipe_stats(s)


@router.get("/feedback/flagged")
async def feedback_flagged(s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc)):
    """Chunks often retrieved by tasks that failed: candidates for a second look."""
    return await svc.kb.flagged_chunks(s)


# ------------------------------------------------------------------ glossary
@router.get("/glossary")
async def get_glossary(s: AsyncSession = Depends(get_session)):
    return kb_glossary.view(await kb_glossary.load(s))


class TermIn(BaseModel):
    zh: str = Field(min_length=1, max_length=40)
    en: list[str] = Field(min_length=1, max_length=10)


@router.put("/glossary/terms")
async def put_term(body: TermIn, s: AsyncSession = Depends(get_session), _admin: User = Depends(require("kb.manage"))):
    data = await kb_glossary.load(s)
    zh = body.zh.strip()
    data["terms"][zh] = [w.strip().lower() for w in body.en if w.strip()]
    data["removed"] = [x for x in data["removed"] if x != zh]
    data["candidates"] = [c for c in data["candidates"] if c["zh"] != zh]
    await kb_glossary.save(s, data)
    await s.commit()
    return kb_glossary.view(data)


@router.delete("/glossary/terms/{zh}")
async def delete_term(zh: str, s: AsyncSession = Depends(get_session), _admin: User = Depends(require("kb.manage"))):
    """Remove a custom term, or hide a built-in one."""
    data = await kb_glossary.load(s)
    if zh in data["terms"]:
        del data["terms"][zh]
    elif zh not in data["removed"]:
        data["removed"].append(zh)
    await kb_glossary.save(s, data)
    await s.commit()
    return kb_glossary.view(data)


@router.post("/glossary/mine")
async def mine_glossary(s: AsyncSession = Depends(get_session), _admin: User = Depends(require("kb.manage"))):
    """Propose new terms from enrichment results and API descriptions (an administrator accepts them)."""
    data = await kb_glossary.load(s)
    data["candidates"] = await kb_glossary.mine(s)
    await kb_glossary.save(s, data)
    await s.commit()
    return kb_glossary.view(data)


@router.post("/glossary/candidates/{zh}/dismiss")
async def dismiss_candidate(zh: str, s: AsyncSession = Depends(get_session), _admin: User = Depends(require("kb.manage"))):
    data = await kb_glossary.load(s)
    data["candidates"] = [c for c in data["candidates"] if c["zh"] != zh]
    await kb_glossary.save(s, data)
    await s.commit()
    return kb_glossary.view(data)


@router.get("/funclib")
async def function_libraries(user: User = Depends(current_user)):
    """The KBE function libraries exactly as the prompts and the static checks read them (one per language family)."""
    from ..codecheck import dotnet, pyauto
    from ..codecheck.apimodel import load_helpers
    from ..kb import modules as catalog_modules

    names = {"runtime": "运行时", **{k: m.name for k, m in catalog_modules.MODULES.items()}}

    def rows(catalogue: dict, prefix: str) -> list[dict]:
        out = []
        for name, h in catalogue.items():
            if h.get("returns") == "class":
                kind, sig = "class", f"{prefix}{name} {{ {', '.join(h.get('fields') or [])} }}"
            elif h.get("params") is None:
                kind, sig = "property", f"{prefix}{name}"
            else:
                kind, sig = "function", f"{prefix}{name}({', '.join(h['params'])})"
            tag = h.get("module") or ""
            out.append(
                {
                    "name": name,
                    "kind": kind,
                    "signature": sig,
                    "returns": h.get("returns") or "",
                    "doc": h.get("doc", ""),
                    "module": tag,
                    "module_name": names.get(tag, ""),
                }
            )
        return out

    return [
        {"key": "dotnet", "label": "C# / VB.NET", "items": rows(dotnet.helpers(), "Kbe.")},
        {"key": "python", "label": "Python", "items": rows(pyauto.helpers(), "Kbe.")},
        {"key": "vba", "label": "CATScript / VBA", "items": rows(load_helpers(), "")},
    ]
