"""Prompt templates on the web: view, edit a draft, publish a version, restore an earlier one (admin only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from kbe_platform.interface import bump_epoch, get_session, require
from kbe_shared import serializers as shared_ser
from kbe_shared.models import PromptVersion, User
from kbe_shared.stacks import STACKS
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import prompt_store
from ..codecheck.languages import LANGUAGES

router = APIRouter(prefix="/api/prompts", tags=["prompts"])


def _check_name(name: str) -> None:
    """A built-in template, or a language / stack specific copy of one (e.g. csharp/generate.md)."""
    if not prompt_store.NAME.match(name):
        raise HTTPException(422, "模板名不对")
    if name in prompt_store.builtin_names():
        return
    folder, _, base = name.partition("/")
    if not base or base not in prompt_store.builtin_names() or (folder not in LANGUAGES and folder not in STACKS):
        raise HTTPException(404, "没有这个模板")


async def _draft(s: AsyncSession, name: str) -> PromptVersion | None:
    q = select(PromptVersion).where(PromptVersion.name == name, PromptVersion.status == "draft")
    return (await s.execute(q)).scalar_one_or_none()


@router.get("")
async def list_prompts(s: AsyncSession = Depends(get_session), _: User = Depends(require("prompts.manage"))):
    pub = await prompt_store.published(s)
    drafts = {r.name for r in (await s.execute(select(PromptVersion).where(PromptVersion.status == "draft"))).scalars()}
    names = sorted(set(prompt_store.builtin_names()) | set(pub) | drafts)
    names_by = await shared_ser.user_names(s, [r.created_by for r in pub.values() if r.created_by])
    out = []
    for name in names:
        row = pub.get(name)
        _, file_source = prompt_store.file_content(name)
        active = row is not None and row.content is not None
        out.append(
            {
                "name": name,
                "source": "published" if active else file_source,
                "version": row.version if row else 0,
                "updated_at": shared_ser.dt(row.updated_at or row.created_at) if row else None,
                "updated_by": names_by.get(row.created_by, "") if row else "",
                "draft": name in drafts,
            }
        )
    return out


@router.get("/item")
async def get_prompt(name: str, s: AsyncSession = Depends(get_session), _: User = Depends(require("prompts.manage"))):
    _check_name(name)
    file_text, file_source = prompt_store.file_content(name)
    if file_text is None:  # a new language-specific copy starts from the generic template
        file_text, file_source = prompt_store.file_content(name.partition("/")[2])
    versions = (
        (
            await s.execute(
                select(PromptVersion)
                .where(PromptVersion.name == name, PromptVersion.status == "published")
                .order_by(PromptVersion.version.desc())
            )
        )
        .scalars()
        .all()
    )
    draft = await _draft(s, name)
    names = await shared_ser.user_names(
        s, [v.created_by for v in versions if v.created_by] + ([draft.created_by] if draft else [])
    )
    current = versions[0] if versions and versions[0].content is not None else None
    return {
        "name": name,
        "file": file_text or "",
        "file_source": file_source,
        "current": current.content if current else file_text or "",
        "version": versions[0].version if versions else 0,
        "source": "published" if current else file_source,
        "placeholders": sorted(prompt_store.placeholders(file_text or "")),
        "draft": _draft_view(draft, names),
        "history": [
            {
                "version": v.version,
                "note": v.note,
                "reset": v.content is None,
                "content": v.content,
                "by": names.get(v.created_by, ""),
                "created_at": shared_ser.dt(v.created_at),
            }
            for v in versions
        ],
    }


def _draft_view(draft: PromptVersion | None, names: dict[int, str]) -> dict | None:
    if draft is None:
        return None
    when = shared_ser.dt(draft.updated_at or draft.created_at)
    return {"content": draft.content, "updated_at": when, "by": names.get(draft.created_by)}


class DraftIn(BaseModel):
    name: str
    content: str = Field(max_length=200_000)


@router.put("/draft")
async def save_draft(body: DraftIn, s: AsyncSession = Depends(get_session), admin: User = Depends(require("prompts.manage"))):
    _check_name(body.name)
    row = await _draft(s, body.name)
    if row is None:
        row = PromptVersion(name=body.name, status="draft", version=0)
        s.add(row)
    row.content = body.content
    row.created_by = admin.id
    await s.commit()
    return {"ok": True}


@router.delete("/draft")
async def drop_draft(name: str, s: AsyncSession = Depends(get_session), _: User = Depends(require("prompts.manage"))):
    row = await _draft(s, name)
    if row:
        await s.delete(row)
        await s.commit()
    return {"ok": True}


class PublishIn(BaseModel):
    name: str
    content: str | None = Field(default=None, max_length=200_000)  # None: back to the file
    note: str = Field(default="", max_length=500)
    base_version: int | None = None  # the version the editor started from (conflict check)


async def _publish(s: AsyncSession, name: str, content: str | None, note: str, user_id: int) -> int:
    latest = (
        await s.execute(
            select(PromptVersion.version)
            .where(PromptVersion.name == name, PromptVersion.status == "published")
            .order_by(PromptVersion.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none() or 0
    s.add(PromptVersion(name=name, status="published", version=latest + 1, content=content, note=note, created_by=user_id))
    if draft := await _draft(s, name):
        await s.delete(draft)
    await bump_epoch(s)
    await s.flush()
    await prompt_store.reload(s)  # this process at once; other processes through the release epoch
    return latest + 1


@router.post("/publish")
async def publish(body: PublishIn, s: AsyncSession = Depends(get_session), admin: User = Depends(require("prompts.manage"))):
    _check_name(body.name)
    if body.content is not None:
        if not body.content.strip():
            raise HTTPException(422, "模板不能为空；要用回内置版本请点“恢复内置”")
        if problem := prompt_store.problems(body.content):
            raise HTTPException(422, problem)
    current = (await prompt_store.published(s)).get(body.name)
    if body.base_version is not None and (current.version if current else 0) != body.base_version:
        raise HTTPException(409, "这个模板刚被别人发布过新版本，请刷新后在新版本上修改")
    version = await _publish(s, body.name, body.content, body.note.strip(), admin.id)
    await s.commit()
    return {"ok": True, "version": version}


class RestoreIn(BaseModel):
    name: str
    version: int  # 0 = the file (built-in / KBE_PROMPT_DIR)


@router.post("/restore")
async def restore(body: RestoreIn, s: AsyncSession = Depends(get_session), admin: User = Depends(require("prompts.manage"))):
    """Publish an earlier version again (as a new version), or go back to the file."""
    _check_name(body.name)
    content = None
    if body.version:
        row = (
            await s.execute(
                select(PromptVersion).where(
                    PromptVersion.name == body.name, PromptVersion.status == "published", PromptVersion.version == body.version
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "没有这个版本")
        content = row.content
    note = f"恢复第 {body.version} 版" if body.version else "恢复内置版本"
    version = await _publish(s, body.name, content, note, admin.id)
    await s.commit()
    return {"ok": True, "version": version}
