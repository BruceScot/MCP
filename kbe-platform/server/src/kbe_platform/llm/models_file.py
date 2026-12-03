"""Several models, one file: ``models.toml`` at the repository root says which model does which job.

The company platform offers models with different strengths (strong reasoning without images, vision, strong at
both but expensive, cheap general models, embedding). The platform needs them by role, not by vendor:

* ``reasoning`` (required): requirement understanding, plans, code, repairs, test design, the assistant;
* ``general``: high-volume helper calls (query expansion, offline enrichment, LLM rerank); default: reasoning;
* ``vision``: describes CATIA screenshots for the text-only models; none = screenshots are only shown to the user;
* ``premium``: repairs that the reasoning model failed ``escalation.repair_after_rounds`` times; none = no escalation.

Plus ``[embedding]`` / ``[rerank]`` for the knowledge base. API keys live only in this file (it is git-ignored);
see ``models.example.toml``. The file replaces the ``llm_*`` settings (environment, kbe-local.toml, System page).
It is not read when ``llm_provider = "fake"`` (tests, demos without a model).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from ..config import PACKAGE_DIR, Settings

FILE_NAME = "models.toml"
ROLES = ("reasoning", "general", "vision", "premium")
Role = Literal["reasoning", "general", "vision", "premium"]
# purpose -> role; every other purpose uses reasoning
DEFAULT_ROUTES: dict[str, str] = {"expand": "general", "enrich": "general", "rerank": "general", "vision": "vision"}
REPO_ROOT = PACKAGE_DIR.parents[3]  # <repo>/kbe-platform/server/src/kbe_platform


class Provider(BaseModel):
    base_url: str = Field(min_length=1)
    api_key: str = "EMPTY"
    timeout_s: float = Field(180.0, gt=0)


class RoleModel(BaseModel):
    provider: str
    model: str = Field(min_length=1)
    profile: str = "maas"
    max_output_tokens: int | None = Field(None, ge=256)
    timeout_s: float | None = Field(None, gt=0)


class Embedding(BaseModel):
    provider: str
    model: str = Field(min_length=1)
    dim: int = Field(1024, gt=0)


class Rerank(BaseModel):
    provider: str
    model: str = Field(min_length=1)


class Escalation(BaseModel):
    repair_after_rounds: int = Field(2, ge=1)


class ModelsFile(BaseModel):
    providers: dict[str, Provider]
    models: dict[Role, RoleModel]
    embedding: Embedding | None = None
    rerank: Rerank | None = None
    routes: dict[str, Role] = {}
    escalation: Escalation = Escalation()
    path: str = ""

    @model_validator(mode="after")
    def _check(self) -> ModelsFile:
        if "reasoning" not in self.models:
            raise ValueError("[models.reasoning] 是必填的（需求理解、代码生成、修复、测试设计都用它）")
        used = [(f"models.{r}", m.provider) for r, m in self.models.items()]
        used += [(s, x.provider) for s, x in (("embedding", self.embedding), ("rerank", self.rerank)) if x]
        for section, name in used:
            if name not in self.providers:
                raise ValueError(f"[{section}] 的 provider = {name!r} 没有在 [providers.{name}] 中定义")
        return self

    def role_of(self, purpose: str) -> str:
        """Role configured for a purpose (falls back to reasoning when that role has no model)."""
        role = self.routes.get(purpose) or DEFAULT_ROUTES.get(purpose, "reasoning")
        return role if role in self.models else "reasoning"

    def settings_for(self, base: Settings, role: str) -> Settings:
        m = self.models[role]
        p = self.providers[m.provider]
        update: dict[str, Any] = {
            "llm_provider": "openai",
            "llm_base_url": p.base_url,
            "llm_api_key": p.api_key,
            "llm_model": m.model,
            "llm_profile": m.profile,
            "llm_timeout_s": m.timeout_s or p.timeout_s,
            "llm_max_output_tokens": m.max_output_tokens,
        }
        return base.model_copy(update=update)


def find(settings: Settings) -> Path | None:
    if settings.models_file:
        return Path(settings.models_file).expanduser()
    for d in (Path.cwd(), REPO_ROOT):
        if (d / FILE_NAME).is_file():
            return d / FILE_NAME
    return None


def load(settings: Settings) -> ModelsFile | None:
    """The models file, or None (no file, or the fake model). Errors name the file."""
    if settings.llm_provider == "fake":
        return None
    path = find(settings)
    if path is None:
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        return ModelsFile.model_validate({**data, "path": str(path)})
    except (OSError, ValueError) as exc:  # tomllib / pydantic errors are ValueErrors
        raise ValueError(f"{path}: {exc}") from exc


def apply(settings: Settings, mf: ModelsFile) -> None:
    """Make the file the source of the model settings: llm_* (reasoning), embedding, rerank."""
    main = mf.settings_for(settings, "reasoning")
    for key in ("llm_provider", "llm_base_url", "llm_api_key", "llm_model", "llm_profile", "llm_timeout_s"):
        setattr(settings, key, getattr(main, key))
    settings.llm_max_output_tokens = main.llm_max_output_tokens
    if mf.embedding:
        p = mf.providers[mf.embedding.provider]
        settings.embed_provider = "openai"
        settings.embed_base_url, settings.embed_api_key = p.base_url, p.api_key
        settings.embed_model, settings.embed_dim = mf.embedding.model, mf.embedding.dim
    if mf.rerank:
        p = mf.providers[mf.rerank.provider]
        settings.rerank_provider = "openai"
        settings.rerank_base_url, settings.rerank_api_key = p.base_url, p.api_key
        settings.rerank_model = mf.rerank.model


def view(mf: ModelsFile) -> dict[str, Any]:
    """For the System page (no keys)."""
    roles = {
        r: {
            "model": m.model,
            "provider": m.provider,
            "base_url": mf.providers[m.provider].base_url,
            "profile": m.profile,
            "api_key_set": mf.providers[m.provider].api_key not in ("", "EMPTY"),
        }
        for r, m in mf.models.items()
    }
    purposes = sorted({*DEFAULT_ROUTES, *mf.routes})
    return {
        "path": mf.path,
        "roles": roles,
        "routes": {p: mf.role_of(p) for p in purposes},
        "embedding": mf.embedding.model if mf.embedding else None,
        "rerank": mf.rerank.model if mf.rerank else None,
        "repair_escalation": f"第 {mf.escalation.repair_after_rounds} 轮之后的修复改用 premium"
        if "premium" in mf.models
        else None,
    }
