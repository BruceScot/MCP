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

import json
import re
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from ..config import PACKAGE_DIR, Settings

FILE_NAME = "models.toml"
ROLES = ("reasoning", "general", "vision", "premium")
Role = Literal["reasoning", "general", "vision", "premium"]
ROLE_INFO = {
    "reasoning": (
        "推理模型",
        "必填。逻辑推理强的文本模型：需求理解、计划、代码生成与修复、测试设计、设计助手。决定任务成功率，用最好的文本模型。",
    ),
    "general": (
        "普通模型",
        "可选。性价比高的模型：检索词扩展、知识库离线增强、检索结果重排。调用量大、任务简单；不配置时由推理模型承担。",
    ),
    "vision": (
        "视觉模型",
        "可选。能看图片的模型：把设计助手中的 CATIA 截图描述成文字，交给推理模型判断。不配置时截图只给用户看。",
    ),
    "premium": (
        "高端模型",
        "可选。推理和图片都擅长、成本更高的模型：推理模型修复多轮仍失败后接手修复；整理操作配方、总结修复经验等知识库管理工作也默认用它；流水线各阶段可在分工中改用它。不配置时不升级，这些工作由推理模型承担。",
    ),
}
# purpose -> (what it is, default role); every purpose not listed uses reasoning
PURPOSES: dict[str, tuple[str, str]] = {
    "spec": ("需求理解：把中文需求整理成结构化规格", "reasoning"),
    "spec_chat": ("规格讨论：在规格确认时回答设计师的问题", "reasoning"),
    "spec_revise": ("按讨论修订规格", "reasoning"),
    "manual_ops": ("手动操作参考：选型前问模型在 CATIA 界面中手动怎样完成（未验证，设计师可修改）", "reasoning"),
    "approach": ("选型：比较可行的实现方式并推荐", "reasoning"),
    "approach_check": ("选型核对：代码是否按选定的方式实现", "reasoning"),
    "plan": ("技术方案：拆解步骤、选择 API", "reasoning"),
    "generate": ("生成代码（12-23 起默认用高端模型；没有配置高端模型时用推理模型）", "premium"),
    "repair": ("自动修复代码（12-23 起默认用高端模型；没有配置高端模型时用推理模型）", "premium"),
    "code_review": ("代码复查：生成和修复后、运行前再读一遍代码", "reasoning"),
    "recipe": ("整理操作配方：录制宏 / 教材 / 已发布工具 → 与语言无关的调用链（知识库管理，默认用高端模型）", "premium"),
    "testspec": ("测试设计：把验收标准变成 CATIA 中的检查（自动测试）", "reasoning"),
    "testlog": ("测试日志分析：半自动测试运行后读日志，判断运行情况、分析问题", "reasoning"),
    "investigate": ("断言失败时查看实际模型：判断是代码还是断言的问题", "reasoning"),
    "model_knowledge": ("从设计数模整理知识：数模分析和截图 → 案例、设计规则、配方草稿（知识库管理，默认用高端模型）", "premium"),
    "learn_fix": ("发布时总结人工修复：从代码改动写出修复经验（知识库管理，默认用高端模型）", "premium"),
    "capability_check": ("能力判断：现有 catia-mcp 工具能否满足某项需要", "reasoning"),
    "assistant": ("设计助手：对话操作 CATIA", "reasoning"),
    "task_chat": ("任务中断后与设计师讨论", "reasoning"),
    "requirement_draft": ("把设计助手中的操作整理成 KBE 工具需求", "reasoning"),
    "expand": ("检索词扩展：中文需求 → 中英文检索词和 API 名", "general"),
    "enrich": ("知识库离线增强：为资料生成摘要、问题和关键词（批量）", "general"),
    "rerank": ("检索结果重排（选择“大模型重排”时）", "general"),
    "runtime_ask": ("KBE 程序运行中提问（Kbe.Ask）：程序代码无法判断的问题", "reasoning"),
    "runtime_agent": ("KBE 程序运行中交给 AI 操作 CATIA（Kbe.Agent），每一步修改由设计师确认", "reasoning"),
    "vision": ("截图理解：设计助手中的 CATIA 截图转成文字；KBE 程序运行中看图（Kbe.Look）", "vision"),
}
DEFAULT_ROUTES: dict[str, str] = {p: r for p, (_, r) in PURPOSES.items() if r != "reasoning"}
# the pipeline's stages: reasoning by default; a route may move them to the premium model (12-23: the designer
# allows high-end models in the pipeline)
PIPELINE = frozenset(
    {
        "spec", "spec_chat", "spec_revise", "manual_ops", "approach", "approach_check", "plan", "generate", "repair",
        "code_review", "testspec", "testlog", "investigate", "capability_check", "task_chat",
    }
)  # fmt: skip
# what a route can move: retrieval helpers, knowledge-base management, pictures and the pipeline's stages. The design
# assistant and the AI in KBE programs always use the reasoning model (the repair escalation to premium stays: it is
# its own setting)
ROUTABLE = frozenset(DEFAULT_ROUTES) | PIPELINE
NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
REPO_ROOT = PACKAGE_DIR.parents[3]  # <repo>/kbe-platform/server/src/kbe_platform


class Provider(BaseModel):
    base_url: str = Field(min_length=1)
    api_key: str = "EMPTY"
    model: str = ""  # the model this interface serves; roles / embedding / rerank without their own model use it
    timeout_s: float = Field(180.0, gt=0)


class RoleModel(BaseModel):
    provider: str
    model: str = ""
    profile: str = "maas"
    max_output_tokens: int | None = Field(None, ge=256)
    timeout_s: float | None = Field(None, gt=0)
    # true: the interface parses OpenAI 'tools' (function calling) for this model; the design assistant and the
    # process discussion then call tools natively. Unset: as the profile says (maas: emulated in the prompt).
    native_tools: bool | None = None


class Embedding(BaseModel):
    provider: str
    model: str = ""
    dim: int = Field(1024, gt=0)


class Rerank(BaseModel):
    provider: str
    model: str = ""


class Escalation(BaseModel):
    repair_after_rounds: int = Field(2, ge=1)


class ModelsFile(BaseModel):
    providers: dict[str, Provider] = Field(min_length=1)
    models: dict[Role, RoleModel]
    embedding: Embedding | None = None
    rerank: Rerank | None = None
    routes: dict[str, Role] = {}
    escalation: Escalation = Escalation()
    path: str = ""

    @model_validator(mode="after")
    def _check(self) -> ModelsFile:
        for name in [*self.providers, *self.routes]:
            if not NAME.match(name):
                raise ValueError(f"名称 {name!r} 只能用英文字母、数字、下划线和减号")
        if "reasoning" not in self.models:
            raise ValueError("[models.reasoning] 是必填的（需求理解、代码生成、修复、测试设计都用它）")
        used = [(f"models.{r}", m.provider) for r, m in self.models.items()]
        used += [(s, x.provider) for s, x in (("embedding", self.embedding), ("rerank", self.rerank)) if x]
        for section, name in used:
            if name not in self.providers:
                raise ValueError(f"[{section}] 的 provider = {name!r} 没有在 [providers.{name}] 中定义")
        users = [(f"models.{r}", m) for r, m in self.models.items()]
        users += [(s, x) for s, x in (("embedding", self.embedding), ("rerank", self.rerank)) if x]
        for section, x in users:
            x.model = x.model.strip() or self.providers[x.provider].model.strip()
            if not x.model:
                raise ValueError(f"[{section}] 没有模型名称：请在接口 {x.provider} 中填写模型名称")
        return self

    def role_of(self, purpose: str) -> str:
        """Role configured for a purpose (falls back to reasoning when that role has no model)."""
        if purpose not in ROUTABLE:
            return "reasoning"
        role = self.routes.get(purpose) or PURPOSES[purpose][1]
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
            "llm_native_tools": m.native_tools,
        }
        return base.model_copy(update=update)


def find(settings: Settings) -> Path | None:
    if settings.models_file:
        return Path(settings.models_file).expanduser()
    for d in (Path.cwd(), REPO_ROOT, Path(settings.data_dir)):
        if (d / FILE_NAME).is_file():
            return d / FILE_NAME
    return None


def save_path(settings: Settings) -> Path:
    """Where the System page writes the file: the one in use, else the repository root (source checkout) or data_dir."""
    found = find(settings)
    if found:
        return found
    return (REPO_ROOT if (REPO_ROOT / "kbe-platform").is_dir() else Path(settings.data_dir)) / FILE_NAME


def load(settings: Settings) -> ModelsFile | None:
    """The models file, or None (no file, or the fake model). Errors name the file."""
    if settings.llm_provider == "fake":
        return None
    path = find(settings)
    return parse(path) if path and path.is_file() else None  # KBE_MODELS_FILE may name a file not created yet


def parse(path: Path) -> ModelsFile:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        return ModelsFile.model_validate({**data, "path": str(path)})
    except (OSError, ValueError) as exc:  # tomllib / pydantic errors are ValueErrors
        raise ValueError(f"{path}: {exc}") from exc


def apply(settings: Settings, mf: ModelsFile, kb: bool = True) -> None:
    """Make the file the source of the model settings: llm_* (reasoning), and embedding / rerank when ``kb``
    (at startup only: the knowledge-base clients are created once, a change takes effect after a restart)."""
    main = mf.settings_for(settings, "reasoning")
    for key in ("llm_provider", "llm_base_url", "llm_api_key", "llm_model", "llm_profile", "llm_timeout_s"):
        setattr(settings, key, getattr(main, key))
    settings.llm_max_output_tokens = main.llm_max_output_tokens
    settings.llm_native_tools = main.llm_native_tools
    if not kb:
        return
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
            "native_tools": m.native_tools,
            "api_key_set": mf.providers[m.provider].api_key not in ("", "EMPTY"),
        }
        for r, m in mf.models.items()
    }
    purposes = sorted(ROUTABLE)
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


def _toml(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return repr(v)
    return json.dumps(str(v), ensure_ascii=False)  # a JSON string is a valid TOML basic string


def _table(name: str, values: dict[str, Any], comment: str = "") -> str:
    lines = [f"# {comment}"] if comment else []
    lines.append(f"[{name}]")
    lines += [f"{k} = {_toml(v)}" for k, v in values.items() if v is not None]
    return "\n".join(lines)


def dump(mf: ModelsFile) -> str:
    """The file as the System page saves it (with explanations, so it can still be edited by hand)."""
    out = [
        "# KBE 大模型配置。由「系统 → 设置 → 大模型」保存，也可以手工编辑（改完在网页点“重新读取”）。",
        "# 说明见 kbe-platform/docs/MODELS.md。API Key 是明文：注意文件权限，不要提交到 Git。",
        "",
        "# ---- 接口：OpenAI 兼容地址（以 /v1 结尾）、API Key 和这个接口的模型名称",
    ]
    for name, p in mf.providers.items():
        out += [_table(f"providers.{name}", p.model_dump(exclude_defaults=False) | {"model": p.model or None}), ""]
    out.append("# ---- 模型（按角色）。profile = maas：只用 /chat/completions，不依赖 function calling / guided decoding")
    for role in ROLES:
        if role in mf.models:
            out += [_table(f"models.{role}", mf.models[role].model_dump(), f"{ROLE_INFO[role][0]}：{ROLE_INFO[role][1]}"), ""]
    if mf.embedding:
        out += [_table("embedding", mf.embedding.model_dump(), "向量模型（知识库检索）；dim 必须与模型一致"), ""]
    if mf.rerank:
        out += [_table("rerank", mf.rerank.model_dump(), "重排模型（POST /rerank）"), ""]
    if mf.routes:
        out += [_table("routes", dict(mf.routes), "某个用途改用其他角色（默认见 docs/MODELS.md）"), ""]
    out += [_table("escalation", mf.escalation.model_dump(), "第几轮之后的修复改用高端模型"), ""]
    return "\n".join(out)


def write(path: Path, mf: ModelsFile) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(dump(mf), encoding="utf-8")
    tmp.replace(path)
