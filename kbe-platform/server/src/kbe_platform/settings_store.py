"""Runtime settings edited on the System page: stored in the DB (SystemMeta) and layered over env/toml."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .config import Settings
from .llm.profiles import BUILTIN, load_profile
from .models import SystemMeta

META_KEY = "runtime_settings"


class RuntimeSettings(BaseModel):
    """Partial update from the UI; None = leave unchanged. Every field is applied without a restart."""

    llm_base_url: str | None = Field(None, min_length=1)
    llm_api_key: str | None = None  # write-only; never returned by the API
    llm_model: str | None = Field(None, min_length=1)
    llm_profile: str | None = Field(None, min_length=1)
    llm_timeout_s: float | None = Field(None, gt=0, le=3600)
    llm_max_output_tokens: int | None = Field(None, ge=256)
    max_repair_rounds: int | None = Field(None, ge=0, le=20)
    test_design_rounds: int | None = Field(None, ge=0, le=20)
    require_spec_approval: bool | None = None
    require_review: bool | None = None
    macro_encoding: Literal["ansi", "utf-8", "utf-8-sig", "utf-16"] | None = None
    rag_query_expansion: Literal["auto", "on", "off"] | None = None
    rerank_provider: Literal["none", "openai", "llm"] | None = None

    @field_validator("llm_base_url", "llm_model", "llm_profile")
    @classmethod
    def _not_blank(cls, v: str | None) -> str | None:
        if v is not None:
            v = v.strip()
            if not v:
                raise ValueError("不能为空")
        return v


KEYS = set(RuntimeSettings.model_fields)


def view(s: Settings) -> dict[str, Any]:
    profile = load_profile(s.llm_profile)
    return {
        "llm": {
            "base_url": s.llm_base_url,
            "model": s.llm_model,
            "profile": s.llm_profile,
            "timeout_s": s.llm_timeout_s,
            "max_output_tokens": s.llm_max_output_tokens,
            "effective_max_output_tokens": s.llm_max_output_tokens or profile.max_output_tokens,  # None: no limit
            "api_key_set": bool(s.llm_api_key and s.llm_api_key != "EMPTY"),
        },
        "workflow": {
            "max_repair_rounds": s.max_repair_rounds,
            "test_design_rounds": s.test_design_rounds,
            "require_spec_approval": s.require_spec_approval,
            "require_review": s.require_review,
            "macro_encoding": s.macro_encoding,
        },
        "rag": {"query_expansion": s.rag_query_expansion, "rerank": s.rerank_provider},
        "profiles": sorted(BUILTIN),
    }


def apply(settings: Settings, values: dict[str, Any]) -> None:
    for key, value in values.items():
        if key in KEYS:
            setattr(settings, key, value)


def restore(settings: Settings, base: dict[str, Any]) -> None:
    for key, value in base.items():
        if key in KEYS:
            setattr(settings, key, value)


async def load_and_apply(settings: Settings, s: AsyncSession) -> list[str]:
    meta = await s.get(SystemMeta, META_KEY)
    values = {k: v for k, v in (meta.value or {}).items() if k in KEYS} if meta else {}
    apply(settings, values)
    return sorted(values)


async def save(s: AsyncSession, values: dict[str, Any]) -> None:
    # Plain text in the DB, like kbe-local.toml; hosted deployments should inject secrets via env instead.
    meta = await s.get(SystemMeta, META_KEY)
    if meta is None:
        meta = SystemMeta(key=META_KEY, value={})
        s.add(meta)
    merged = dict(meta.value or {})
    merged.update({k: v for k, v in values.items() if k in KEYS})
    meta.value = merged


async def clear(s: AsyncSession) -> None:
    meta = await s.get(SystemMeta, META_KEY)
    if meta is not None:
        await s.delete(meta)
