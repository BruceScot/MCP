from __future__ import annotations

import asyncio
import re
import time

from fastapi import APIRouter, Depends, HTTPException
from kbe_shared import settings_store
from kbe_shared.llm import models_file
from kbe_shared.llm.profiles import BUILTIN, load_profile
from kbe_shared.models import Task, ToolRelease, User
from kbe_shared.settings_store import RuntimeSettings
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__, auth, local_config, permissions
from ..services import Services
from .deps import current_user, get_session, get_svc, password_login, require, role

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health(svc: Services = Depends(get_svc)):
    return {"ok": True, "version": __version__, "nodes_online": len(svc.hub.conns)}


@router.get("/me")
async def me(user: User = Depends(current_user), svc: Services = Depends(get_svc)):
    r = role(user, svc)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "roles": user.roles,
        "role": r,
        "role_name": auth.ROLES[r],
        "is_admin": r == "admin",
        "permissions": permissions.of_role(r),  # what the pages show
        "local": svc.settings.local_mode,
        "login": password_login(svc),
        **release_info(svc),
    }


def release_info(svc: Services) -> dict:
    """What the browser compares to notice a platform update (new server version or a rebuilt web app)."""
    build = ""
    if svc.settings.web_dist:
        index = svc.settings.web_dist / "index.html"
        try:
            st = index.stat()
            build = f"{int(st.st_mtime)}-{st.st_size}"
        except OSError:
            pass
    return {"version": __version__, "web_build": build}


@router.get("/system/external-mcp")
async def external_status(svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
    """Connectivity and tool list of each configured external MCP server."""
    return await svc.external.status()


@router.get("/system/settings")
async def get_settings_view(svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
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
    _admin: User = Depends(require("system.manage")),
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
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))
):
    """Drop the page's overrides; values revert to kbe-local.toml / environment."""
    await settings_store.clear(s)
    settings_store.restore(svc.settings, svc.extras.get("settings_base") or {})
    await s.commit()
    await _rebuild(svc)
    return _view(svc)


@router.get("/system/local-config")
async def get_local_config(svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
    """The start-up settings in kbe-local.toml; null when the platform was not started by kbe-local."""
    path = svc.settings.local_config
    if path is None:
        return None
    try:
        return local_config.view(path)
    except (OSError, ValueError) as exc:
        raise HTTPException(422, f"读取 {path} 失败：{exc}") from exc


@router.put("/system/local-config")
async def put_local_config(body: dict, svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
    """Write changed start-up settings ({"section.key": value}) to kbe-local.toml; they apply after a restart."""
    path = svc.settings.local_config
    if path is None:
        raise HTTPException(404, "平台不是用 kbe-local 启动的，启动参数在服务器的环境变量中设置")
    try:
        changed = local_config.save(path, body)
        return local_config.view(path) | {"changed": changed}
    except (OSError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/system/models")
async def get_models(svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
    """The model configuration for editing on the System page (API keys are never returned)."""
    return _models_view(svc)


@router.put("/system/models")
async def put_models(body: dict, svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
    """Save the model configuration to models.toml and use it at once (embedding / rerank: after a restart)."""
    path = models_file.save_path(svc.settings)
    before, keys = _current(svc, path)
    cfg = {k: body.get(k) for k in ("providers", "models", "embedding", "rerank", "routes", "escalation") if body.get(k)}
    by_url = {}  # a new interface on an address that already has a key (another model of the same platform)
    for name, p in before.providers.items() if before else []:
        by_url.setdefault(p.base_url.strip().rstrip("/"), keys.get(name, "EMPTY"))
    for name, p in (cfg.get("providers") or {}).items():
        if isinstance(p, dict) and not (p.get("api_key") or "").strip():
            # left empty: keep the key that is already set
            p["api_key"] = keys.get(name) or by_url.get((p.get("base_url") or "").strip().rstrip("/"), "EMPTY")
    cfg["routes"] = {  # main AI purposes always use reasoning: only helper purposes are saved
        k: v for k, v in (cfg.get("routes") or {}).items() if k in models_file.ROUTABLE and v != models_file.PURPOSES[k][1]
    }
    try:
        mf = models_file.ModelsFile.model_validate(cfg)
    except ValueError as exc:
        raise HTTPException(422, f"模型配置有误：{exc}") from exc
    models_file.write(path, mf)
    await _rebuild(svc)
    kb_changed = (before.embedding, before.rerank) != (mf.embedding, mf.rerank) if before else bool(mf.embedding or mf.rerank)
    return _models_view(svc) | {"restart_needed": kb_changed}


def _current(svc: Services, path) -> tuple[models_file.ModelsFile | None, dict[str, str]]:
    """The saved configuration (if it parses) and the API keys by provider name, to keep keys left empty."""
    st = svc.settings
    if path.is_file():
        try:
            mf = models_file.parse(path)
            return mf, {n: p.api_key for n, p in mf.providers.items()}
        except ValueError:
            pass
    return None, {"default": st.llm_api_key, "embedding": st.embed_api_key, "rerank": st.rerank_api_key}


def _models_view(svc: Services) -> dict:
    st = svc.settings
    path = models_file.save_path(st)
    mf, error = None, None
    if path.is_file():
        try:
            mf = models_file.parse(path)
        except ValueError as exc:
            error = str(exc)
    if mf is not None:
        cfg = _one_model_per_interface(mf.model_dump(exclude={"path"}))
        for p in cfg["providers"].values():
            p["api_key_set"] = p["api_key"] not in ("", "EMPTY")
            p["api_key"] = ""
    else:  # no file yet: start from the single model configured so far (env / kbe-local.toml / System page)
        cfg = {
            "providers": {"default": _provider(st.llm_base_url, st.llm_api_key, st.llm_timeout_s)},
            "models": {
                "reasoning": {
                    "provider": "default",
                    "model": st.llm_model,
                    "profile": st.llm_profile,
                    "max_output_tokens": st.llm_max_output_tokens,
                }
            },
            "embedding": None,
            "rerank": None,
            "routes": {},
            "escalation": {"repair_after_rounds": 2},
        }
        if st.embed_provider == "openai":
            cfg["providers"]["embedding"] = _provider(st.embed_base_url, st.embed_api_key)
            cfg["embedding"] = {"provider": "embedding", "model": st.embed_model, "dim": st.embed_dim}
        if st.rerank_provider == "openai":
            cfg["providers"]["rerank"] = _provider(st.rerank_base_url, st.rerank_api_key)
            cfg["rerank"] = {"provider": "rerank", "model": st.rerank_model}
        cfg = _one_model_per_interface(cfg)
    # every purpose with the role configured for it (its default when the file says nothing)
    cfg["routes"] = {
        p: (mf.routes.get(p) if mf else None) or d for p, (_, d) in models_file.PURPOSES.items() if p in models_file.ROUTABLE
    }
    return {
        "path": str(path),
        "exists": path.is_file(),
        "error": error,
        "active": svc.llm.models_file is not None,
        "fake": st.llm_provider == "fake",
        "config": cfg,
        "roles": {r: {"label": label, "description": d} for r, (label, d) in models_file.ROLE_INFO.items()},
        "purposes": {
            p: {"label": label, "default": d} for p, (label, d) in models_file.PURPOSES.items() if p in models_file.ROUTABLE
        },
        "profiles": sorted(BUILTIN),
    }


def _one_model_per_interface(cfg: dict) -> dict:
    """The page sets the model name on the interface. A file where an interface has no model name takes it from what
    uses it; one interface used with several models becomes one interface per model (same address and key)."""
    providers = cfg["providers"]
    users = [cfg["models"][r] for r in cfg["models"]] + [x for x in (cfg.get("embedding"), cfg.get("rerank")) if x]
    for u in users:
        p = providers[u["provider"]]
        if not p.get("model"):
            p["model"] = u["model"]
        elif p["model"] != u["model"]:
            same = [n for n, q in providers.items() if q["base_url"] == p["base_url"] and q.get("model") == u["model"]]
            name = same[0] if same else None
            if name is None:
                base = re.sub(r"[^A-Za-z0-9_-]+", "_", u["model"])[:40] or "model"
                name, i = f"{u['provider']}_{base}", 2
                while name in providers:
                    name, i = f"{u['provider']}_{base}_{i}", i + 1
                providers[name] = p | {"model": u["model"]}
            u["provider"] = name
    return cfg


def _set(key: str) -> bool:
    return bool(key) and key != "EMPTY"


def _provider(url: str, key: str, timeout_s: float = 180.0) -> dict:
    return {"base_url": url, "timeout_s": timeout_s, "api_key": "", "api_key_set": _set(key)}


@router.post("/system/models/reload")
async def reload_models(svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
    """Read models.toml again (after editing keys or models) without restarting the platform."""
    await _rebuild(svc)
    return _view(svc)


async def _rebuild(svc: Services) -> None:
    try:
        await svc.rebuild_llm()
    except ValueError as exc:  # models.toml does not parse: the previous models stay in use
        raise HTTPException(422, f"模型配置有误，仍使用之前的模型：{exc}") from exc


@router.post("/system/llm-test")
async def llm_test(svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))):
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
async def system_info(
    s: AsyncSession = Depends(get_session), svc: Services = Depends(get_svc), _admin: User = Depends(require("system.manage"))
):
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
            "require_spec_approval": st.require_spec_approval,
            "require_review": st.require_review,
            "macro_encoding": st.macro_encoding,
        },
        "tasks": by_status,
        "releases": releases,
        "nodes_online": len(svc.hub.conns),
    }
