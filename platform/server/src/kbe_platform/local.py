"""kbe-local: the whole platform on one PC, needing nothing but an OpenAI-compatible chat API.

    kbe-local init               write kbe-local.toml next to you (edit the [llm] section)
    (relative paths in kbe-local.toml are relative to its folder: the project folder holds venv, config, data, work, logs)
    kbe-local check              test the LLM endpoint (chat + JSON + tool-call protocol)
    kbe-local run                start server + bridge + browser (Ctrl+C to stop)
    kbe-local run --fake-catia   ... with the CATIA simulator (no CATIA needed)
    kbe-local copy-db            copy the SQLite data into the database set in [platform] database_url

One process: FastAPI server on 127.0.0.1, SQLite in data_dir (or PostgreSQL), the KBE Bridge connected to it with an
automatically created token, catia-mcp talking to the CATIA the user started. Retrieval is keyword
search over the built-in knowledge base, helped by LLM query expansion; tool calling is emulated.
Switching to the company platform later is configuration only (see docs/LOCAL_MODE.md).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
import sys
import webbrowser
from pathlib import Path
from typing import Any

try:
    import tomllib
except ImportError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

TEMPLATE = """\
# KBE 本地版配置（kbe-local run 读取）。只需要一个 OpenAI 兼容的大模型接口。
# 相对路径都相对于本文件所在的文件夹（项目文件夹）：数据 data、工作目录 work、日志 logs 默认都在这里。
# 本文件的设置都可以在网页「系统」中修改：“启动配置”写回本文件，重启后生效；“运行设置”和大模型立即生效，优先于本文件。
# 公司平台提供多种模型（推理 / 普通 / 视觉 / Embedding）时，改用仓库根目录的 models.toml（复制 models.example.toml），
# 它代替下面的 [llm]，并且按用途分配模型。

[llm]
base_url = "http://127.0.0.1:8000/v1"   # 大模型接口地址（以 /v1 结尾）
api_key  = "EMPTY"
model    = "your-model-name"
profile  = "maas"                        # maas：不依赖 function calling / guided decoding（推荐）
timeout_s = 180
# max_output_tokens = 32768               # 可选：输出上限（含推理模型的思考）。不填 = 平台不设上限，由模型服务决定；
                                         #   个别服务不填时默认值很小，回复被截断时再填一个足够大的数

[platform]
port = 8080
multi_user = false                       # true：局域网内其他人用 http://本机IP:端口 访问，需要登录（docs/LOCAL_MODE.md）
# web_dist = "platform/web/dist"      # 前端构建产物（pip 非开发安装时需要）
data_dir = "data"                        # 数据库、发布的工具、catia-mcp 包
log_dir = "logs"                         # 日志：kbe-local.log（平台、Bridge、catia-mcp）、kbe-embed.log
# 数据库：留空 = SQLite（data_dir/kbe.db）。PostgreSQL + pgvector：
#   database_url = "postgresql+asyncpg://kbe:密码@127.0.0.1:5432/kbe"   （密码含 @ : / 等字符时需 URL 编码）
#   切换前运行 kbe-local copy-db，把 SQLite 中已有的数据复制过去
database_url = ""
require_spec_approval = true             # 生成代码前请你确认需求规格
require_review = true                    # 发布前人工评审
rag_query_expansion = "auto"             # 让大模型把需求转成中英文检索词（没有向量模型时自动开启）
rag_recipe_k = 10                        # C# / Python 任务每次最多带几条操作配方（0 = 不带；需求中点名的配方必带，不占名额）
rerank = "none"                          # none / llm（让大模型对检索结果重排，多一次调用）
# api_db_path = "data/api_v5r34.json"   # R34 类型库导出（kbe-admin export-typelib）
# catia_mcp_src = "stacks/catia/mcp"     # catia-mcp 源码（开发 catia-mcp 工具、构建新包；默认：仓库中的 stacks/catia/mcp）
# macro_encoding = "ansi"
# dotnet_compiler = "node"               # C#/VB.NET 默认在本机平台上编译、程序在内存中运行；node = 交给 Bridge 编译（旧方式）

[rag]
# 向量 + 重排服务（kbe-embed，本机 NVIDIA 显卡运行 BGE-M3 / bge-reranker-v2-m3），见 docs/RAG.md
#   none  ：只用关键词检索（BM25 + 大模型查询扩展）
#   start ：kbe-local 启动时自动拉起本机 kbe-embed 服务（需 pip install -e pipeline/embed[models]）
#   url   ：连接已在运行的服务（embed_url）
embed_service = "none"
embed_url = "http://127.0.0.1:8002/v1"          # 仅 url 模式使用
embed_model = "D:/models/bge-m3"                  # 本地模型目录（或 BAAI/bge-m3，需能访问模型仓库）
rerank_model = "D:/models/bge-reranker-v2-m3"     # 留空则不用重排模型
device = "cuda"                                    # cuda / cpu / auto
embed_port = 8002                                  # start 模式下服务监听的端口
sparse = false                                     # true：BGE-M3 稀疏向量作为第三路召回（需要 FlagEmbedding）

[bridge]
workdir = "work"                         # 宏、程序、测试日志和测试模型
consent = "ask"                          # 每次在 CATIA 中运行测试前弹窗确认（ask / auto）
fake_catia = false                       # true：使用 CATIA 模拟器
start_catia = false                      # false：只连接你已经启动的 CATIA
dotnet_compiler = "auto"                 # C#/VB.NET 编译器：auto / csc.exe 路径
# dotnet_interop_dir = "interop"         # kbe-bridge gen-interop 生成的 CATIA 互操作程序集
"""

DEFAULT_CONFIG = "kbe-local.toml"


def _expand(p: str | os.PathLike) -> Path:
    return Path(os.path.expandvars(str(p))).expanduser().resolve()


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"{path} not found: run `kbe-local init` first")
    cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))  # Notepad / PowerShell 5 may add a BOM
    cfg["_base"] = str(path.resolve().parent)  # relative paths in the file are relative to its folder
    cfg["_path"] = str(path.resolve())
    return cfg


def cfg_path(cfg: dict[str, Any], value: str | os.PathLike) -> Path:
    """A path from kbe-local.toml: ~ and %VARS% expanded, relative to the config file's folder."""
    p = Path(os.path.expandvars(str(value))).expanduser()
    if not p.is_absolute():
        p = Path(cfg.get("_base") or ".") / p
    return p.resolve()


def log_dir(cfg: dict[str, Any]) -> Path:
    d = cfg_path(cfg, cfg.get("platform", {}).get("log_dir", "logs"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def sqlite_url(data_dir: Path) -> str:
    return f"sqlite+aiosqlite:///{(data_dir / 'kbe.db').as_posix()}"


def apply_env(cfg: dict[str, Any], fake_catia: bool) -> dict[str, Any]:
    """Translate kbe-local.toml into KBE_* settings (must run before settings are first read)."""
    llm, plat = cfg.get("llm", {}), cfg.get("platform", {})
    data = cfg_path(cfg, plat.get("data_dir", "data"))
    data.mkdir(parents=True, exist_ok=True)
    user = re.sub(r"[^A-Za-z0-9_.@-]", "_", getpass.getuser() or "local")[:100] or "local"
    env = {
        "KBE_LLM_PROVIDER": llm.get("provider", "openai"),
        "KBE_LLM_BASE_URL": llm.get("base_url", ""),
        "KBE_LLM_API_KEY": llm.get("api_key", "EMPTY"),
        "KBE_LLM_MODEL": llm.get("model", ""),
        "KBE_LLM_PROFILE": llm.get("profile", "maas"),
        "KBE_LLM_TIMEOUT_S": str(llm.get("timeout_s", 180)),
        "KBE_DATABASE_URL": plat.get("database_url") or sqlite_url(data),
        "KBE_DATA_DIR": str(data),
        "KBE_EMBED_PROVIDER": "none",
        "KBE_RERANK_PROVIDER": plat.get("rerank", "none"),
        "KBE_RAG_QUERY_EXPANSION": plat.get("rag_query_expansion", "auto"),
        "KBE_RAG_RECIPE_K": str(plat.get("rag_recipe_k", 10)),
        "KBE_REQUIRE_SPEC_APPROVAL": str(plat.get("require_spec_approval", True)).lower(),
        "KBE_REQUIRE_REVIEW": str(plat.get("require_review", True)).lower(),
        "KBE_DEV_DEFAULT_USER": user,
        "KBE_ADMIN_USERS": json.dumps([user]),
        "KBE_POLL_INTERVAL_S": "0.5",
        "KBE_REQUEUE_INTERVAL_S": "5",
    }
    if plat.get("multi_user"):  # other people on the network log in; this PC's user is an admin like on a server
        env["KBE_AUTH_MODE"] = "password"
    else:
        env["KBE_LOCAL_MODE"] = "1"
    if cfg.get("_path"):
        env["KBE_LOCAL_CONFIG"] = cfg["_path"]
    if plat.get("catia_mcp_src"):
        env["KBE_CATIA_MCP_SRC"] = str(cfg_path(cfg, plat["catia_mcp_src"]))
    models = cfg_path(cfg, "models.toml")  # models.toml next to kbe-local.toml (the project folder)
    if models.exists() and not os.environ.get("KBE_MODELS_FILE"):
        env["KBE_MODELS_FILE"] = str(models)
    if llm.get("max_output_tokens"):
        env["KBE_LLM_MAX_OUTPUT_TOKENS"] = str(llm["max_output_tokens"])
    if plat.get("dotnet_compiler"):
        env["KBE_DOTNET_COMPILER"] = plat["dotnet_compiler"]
    if fake_catia or cfg.get("bridge", {}).get("fake_catia"):
        env["KBE_MACRO_ENCODING"] = plat.get("macro_encoding", "utf-8")
        env.setdefault("KBE_DOTNET_COMPILER", "node")  # the CATIA simulator reads the source the node compiled
    elif plat.get("macro_encoding"):
        env["KBE_MACRO_ENCODING"] = plat["macro_encoding"]
    rag = cfg.get("rag", {})
    if rag.get("embed_service", "none") in ("start", "url"):
        env.update(
            {
                "KBE_EMBED_PROVIDER": "openai",
                # start: the service kbe-local launches on embed_port; url: a service started separately
                "KBE_EMBED_BASE_URL": f"http://127.0.0.1:{rag.get('embed_port', 8002)}/v1"
                if rag.get("embed_service") == "start"
                else rag.get("embed_url", "http://127.0.0.1:8002/v1"),
                "KBE_EMBED_MODEL": Path(str(rag.get("embed_model", "bge-m3"))).name or "bge-m3",
                "KBE_EMBED_DIM": str(rag.get("embed_dim", 1024)),
            }
        )
        if rag.get("sparse"):
            env["KBE_SPARSE_PROVIDER"] = "openai"
        if rag.get("rerank_model"):
            env.update(
                {
                    "KBE_RERANK_PROVIDER": "openai",
                    "KBE_RERANK_BASE_URL": env["KBE_EMBED_BASE_URL"],
                    "KBE_RERANK_MODEL": Path(str(rag["rerank_model"])).name,
                }
            )
    if plat.get("api_db_path"):
        env["KBE_API_DB_PATH"] = str(cfg_path(cfg, plat["api_db_path"]))
    web = find_web_dist(str(cfg_path(cfg, plat["web_dist"])) if plat.get("web_dist") else None)
    if web:
        env["KBE_WEB_DIST"] = str(web)
    # httpx reads the Windows system proxy; browsers always bypass loopback, so do the same here.
    no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    hosts = [h.strip() for h in no_proxy.split(",") if h.strip()]
    for h in ("localhost", "127.0.0.1", "::1"):
        if h not in hosts:
            hosts.append(h)
    override = _registry_proxy_override()  # the system's "do not use proxy for" list
    for h in _proxy_override_hosts(override):  # the part NO_PROXY can express (other libraries read it)
        if h not in hosts:
            hosts.append(h)
    if override:
        env["KBE_PROXY_BYPASS"] = override  # full list incl. IP wildcards, matched by netutil.bypasses_proxy
    env["NO_PROXY"] = env["no_proxy"] = ",".join(hosts)
    # A NO_PROXY-only environment makes getproxies() skip the registry entirely, so mirror the system proxy into env.
    if not (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")):
        try:
            from urllib.request import getproxies_registry

            reg = getproxies_registry()
        except Exception:  # noqa: BLE001
            reg = {}
        for scheme in ("http", "https"):
            if reg.get(scheme):
                env.setdefault(f"{scheme}_PROXY", reg[scheme])
                env.setdefault(f"{scheme.lower()}_proxy", reg[scheme])
    if "KBE_LOCAL_MODE" not in env:
        os.environ.pop("KBE_LOCAL_MODE", None)
    os.environ.update(env)
    return {"user": user, "data": data, "multi_user": bool(plat.get("multi_user"))}


def _registry_proxy_override() -> str:
    """Windows Internet Settings 'ProxyOverride' (the bypass list of the system proxy), '' elsewhere."""
    if sys.platform != "win32":
        return ""
    try:  # pragma: no cover - Windows only
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            return str(winreg.QueryValueEx(k, "ProxyOverride")[0] or "")
    except OSError:  # pragma: no cover
        return ""


def _proxy_override_hosts(raw: str) -> list[str]:
    """ProxyOverride ('*.intra.com;10.*;<local>') -> the NO_PROXY entries httpx can match:
    '*.intra.com' -> '.intra.com', plain hosts and IPs as they are. IP wildcards ('10.*') and
    '<local>' cannot be expressed; they are handled through KBE_PROXY_BYPASS (netutil)."""
    out: list[str] = []
    for item in (x.strip() for x in raw.replace(",", ";").split(";")):
        if not item or item.lower() == "<local>":
            continue
        if item.startswith("*.") and "*" not in item[2:]:
            out.append(item[1:])
        elif "*" not in item:
            out.append(item)
    return out


def find_web_dist(configured: str | None) -> Path | None:
    here = Path(__file__).resolve()
    for cand in ([_expand(configured)] if configured else []) + [here.parent / "web_dist", here.parents[3] / "web" / "dist"]:
        if (cand / "index.html").exists():
            return cand
    return None


async def _ensure_login(svc, user: str) -> None:
    """multi_user: this PC's user is an admin and needs a password to log in like everybody else."""
    from kbe_shared.models import User
    from sqlalchemy import select

    from . import auth

    async with svc.sm() as s:
        u = (await s.execute(select(User).where(User.username == user))).scalar_one()
        if "admin" not in (u.roles or []):
            u.roles = [*(u.roles or []), "admin"]
        if u.password_hash:
            await s.commit()
            return
        print(f"多人登录已开启：请为本机管理员账号 {user} 设置登录密码（至少 8 位，包含字母和数字）")
        while True:
            pw = await asyncio.to_thread(getpass.getpass, "密码：")
            if problem := auth.password_problem(pw):
                print(problem)
                continue
            if pw != await asyncio.to_thread(getpass.getpass, "再输入一次："):
                print("两次输入不一致")
                continue
            break
        u.password_hash = auth.hash_password(pw)
        await s.commit()
    print(f"已设置。网页登录用户名：{user}")


def _lan_addresses() -> list[str]:
    """This PC's IPv4 addresses that other people on the network can use."""
    import socket

    found: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in found:
                found.append(ip)
    except OSError:
        pass
    try:  # the address of the default route (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
            if not ip.startswith("127.") and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found


async def _local_token(svc, user: str, data: Path) -> str:
    from kbe_shared.models import BridgeToken, User
    from sqlalchemy import select

    from .nodes.hub import LOCAL_TOKEN, hash_token, new_token

    token_file = data / "local_bridge_token"
    async with svc.sm() as s:
        u = (await s.execute(select(User).where(User.username == user))).scalar_one_or_none()
        if u is None:
            u = User(username=user, display_name=user, roles=["designer", "reviewer", "admin"])
            s.add(u)
            await s.flush()
        if token_file.exists():
            token = token_file.read_text(encoding="utf-8").strip()
            row = (await s.execute(select(BridgeToken).where(BridgeToken.token_hash == hash_token(token)))).scalar_one_or_none()
            if row is not None and not row.revoked:
                await s.commit()
                return token
        token = new_token()
        s.add(BridgeToken(user_id=u.id, name=LOCAL_TOKEN, token_hash=hash_token(token), prefix=token[:10]))
        await s.commit()
    token_file.write_text(token, encoding="utf-8")
    return token


async def start_embed_service(rag: dict[str, Any], logs: Path | None = None):
    """[rag] embed_service = "start": launch kbe-embed next to the platform and wait until the models are loaded."""
    if rag.get("embed_service") != "start":
        return None
    import httpx

    port = int(rag.get("embed_port", 8002))
    cmd = [
        sys.executable,
        "-m",
        "kbe_embed",
        "serve",
        "--port",
        str(port),
        "--device",
        str(rag.get("device", "auto")),
        "--embed-model",
        str(rag.get("embed_model", "BAAI/bge-m3")),
        "--rerank-model",
        str(rag.get("rerank_model", "")),
    ] + (["--sparse"] if rag.get("sparse") else [])
    print(f"启动向量服务：{' '.join(cmd[2:])}（首次加载模型需要一些时间）")
    out = open(logs / "kbe-embed.log", "ab") if logs else None  # noqa: SIM115 - the service outlives this function
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=out, stderr=asyncio.subprocess.STDOUT if out else None)
    url = f"http://127.0.0.1:{port}/health"
    async with httpx.AsyncClient(trust_env=False) as c:
        for _ in range(600):
            if proc.returncode is not None:
                raise SystemExit(f"kbe-embed exited with {proc.returncode}: check the model paths / CUDA (kbe-embed check)")
            try:
                h = (await c.get(url, timeout=2)).json()
                emb = h.get("embedding") or {}
                if emb.get("dim"):
                    os.environ["KBE_EMBED_DIM"] = str(emb["dim"])
                print(f"向量服务就绪：{emb.get('model')}（{emb.get('dim')} 维），重排 {(h.get('rerank') or {}).get('model')}")
                return proc
            except (httpx.HTTPError, ValueError):
                await asyncio.sleep(1)
    proc.terminate()
    raise SystemExit("kbe-embed did not become ready within 10 minutes")


# Windows exit codes of a process killed by a native fault (the log then has no Python traceback, see faulthandler)
_EXIT_CODES = {
    0xC0000005: "访问冲突（原生代码崩溃，常见于 PyTorch / CUDA 与显卡或 Python 版本不匹配）",
    0xC0000409: "原生代码主动中止（CUDA / C++ 库检测到错误）",
    0xC00000FD: "栈溢出",
    0xC0000374: "堆损坏（原生代码崩溃）",
}


async def watch_embed_service(proc, logs: Path | None) -> None:
    """Say when kbe-embed stops while the platform runs: searches then use keywords only, and the reason is in its log."""
    code = await proc.wait()
    unsigned = code & 0xFFFFFFFF
    reason = _EXIT_CODES.get(unsigned, "")
    where = logs / "kbe-embed.log" if logs else "上面的输出"
    print(
        f"向量服务已退出：退出码 {code}（0x{unsigned:08X}）{('，' + reason) if reason else ''}。"
        f"检索暂时只用关键词，平台照常运行；原因见 {where}，修好后重启平台"
    )


async def run(cfg: dict[str, Any], port: int, fake_catia: bool, open_browser: bool) -> None:
    import uvicorn

    try:
        from kbe_bridge.config import BridgeConfig
        from kbe_bridge.relay import Bridge
    except ImportError as exc:
        raise SystemExit("kbe-bridge is not installed: pip install -e platform/bridge") from exc
    meta = apply_env(cfg, fake_catia)  # before anything reads (and caches) the settings
    embed_proc = await start_embed_service(cfg.get("rag", {}), log_dir(cfg))
    embed_watch = asyncio.create_task(watch_embed_service(embed_proc, log_dir(cfg))) if embed_proc else None
    from kbe_shared.config import get_settings

    get_settings.cache_clear()
    from .main import create_app

    settings = get_settings()
    from kbe_shared.llm import models_file

    mf = models_file.load(settings)  # models.toml (several models by role) replaces [llm]
    if mf:
        models_file.apply(settings, mf)
    if not settings.llm_base_url or not settings.llm_model:
        raise SystemExit("set [llm] base_url and model in kbe-local.toml")
    app = create_app(settings)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="0.0.0.0" if meta["multi_user"] else "127.0.0.1",
            port=port,
            log_level="warning",
            ws_max_size=64 * 1024 * 1024,
        )
    )
    serve = asyncio.create_task(server.serve())
    while not server.started:
        if serve.done():
            serve.result()
            return
        await asyncio.sleep(0.1)
    token = await _local_token(app.state.svc, meta["user"], meta["data"])
    if meta["multi_user"]:
        await _ensure_login(app.state.svc, meta["user"])
    b = cfg.get("bridge", {})
    bcfg = BridgeConfig(
        server_url=f"ws://127.0.0.1:{port}/ws/bridge",
        token=token,
        workdir=cfg_path(cfg, b.get("workdir", "work")),
        consent=b.get("consent", "ask"),
        start_catia=bool(b.get("start_catia", False)),
        fake_catia=fake_catia or bool(b.get("fake_catia", False)),
        dotnet_compiler=b.get("dotnet_compiler", "auto"),
        dotnet_interop_dir=str(cfg_path(cfg, b["dotnet_interop_dir"])) if b.get("dotnet_interop_dir") else None,
        packages_dir=meta["data"] / "mcp_packages",
        hostname=f"{os.environ.get('COMPUTERNAME') or 'local'}",
        with_platform=True,
    )
    bridge_task = asyncio.create_task(Bridge(bcfg).run_forever())
    url = f"http://127.0.0.1:{port}"
    from kbe_bridge.diagnose import ELEVATED_WARNING, is_elevated

    if not bcfg.fake_catia and is_elevated():
        print(ELEVATED_WARNING)
    print(f"KBE 本地版已启动：{url}  （用户 {meta['user']}，数据 {meta['data']}，工作目录 {bcfg.workdir}，日志 {log_dir(cfg)}）")
    print(
        f"大模型：{settings.llm_model} @ {settings.llm_base_url}  档案 {settings.llm_profile}"
        + (f"  （{mf.path}：{'、'.join(f'{r}={m.model}' for r, m in mf.models.items())}）" if mf else "")
        + ("  [CATIA 模拟器]" if bcfg.fake_catia else "  [连接本机 CATIA]")
    )
    if meta["multi_user"]:
        lan = "、".join(f"http://{ip}:{port}" for ip in _lan_addresses()) or f"http://本机IP:{port}"
        print(f"多人登录：其他人用 {lan} 访问，在登录页注册；你用 {meta['user']} 登录后在「用户管理」中分配角色")
        print(f"其他人访问不了时，检查 Windows 防火墙是否放行 TCP {port} 端口（见 docs/LOCAL_MODE.md）")
    if settings.web_dist is None:
        print("提示：没有找到前端构建产物（web/dist），先在 platform/web 下执行 npm install && npm run build")
    if open_browser:
        webbrowser.open(url)
    try:
        await serve
    finally:
        bridge_task.cancel()
        await asyncio.gather(bridge_task, return_exceptions=True)
        if embed_watch:
            embed_watch.cancel()
        if embed_proc and embed_proc.returncode is None:
            embed_proc.terminate()


async def check(cfg: dict[str, Any]) -> bool:
    """Probe the LLM endpoint with the three things the platform needs from it."""
    from kbe_shared.config import Settings
    from kbe_shared.llm.gateway import make_gateway
    from kbe_shared.llm.tools import ToolDef, run_agent
    from pydantic import BaseModel

    apply_env(cfg, fake_catia=False)
    st = Settings()
    gw = make_gateway(st)
    ok = True
    print(f"模型 {st.llm_model} @ {st.llm_base_url}，档案 {gw.profile.name}")
    try:
        msg = await gw.chat([{"role": "user", "content": "只回复两个字：正常"}], purpose="check")
        print(f"[通过] 对话：{(msg.get('content') or '').strip()[:40]}")
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] 对话：{exc}")
        await gw.aclose()
        return False

    class Probe(BaseModel):
        language: str
        version: int

    try:
        r = await gw.structured(
            [{"role": "user", "content": "CATIA V5 R34 的 R 后面的数字是多少？language 填 VBA。"}], Probe, purpose="check"
        )
        print(f"[通过] JSON 结构化输出：{r.model_dump()}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"[失败] JSON 结构化输出：{exc}")

    async def add(args: dict[str, Any]) -> Any:
        return {"sum": args.get("a", 0) + args.get("b", 0)}

    tool = ToolDef(
        "add",
        "两数相加",
        {"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]},
        add,
    )
    try:
        res = await run_agent(
            gw, [{"role": "user", "content": "用 add 工具计算 17+25，然后告诉我结果"}], [tool], purpose="check", max_steps=4
        )
        used = any(s["tool"] == "add" and s["ok"] for s in res.steps)
        verdict = "通过" if used and "42" in res.answer else "警告"
        how = "原生" if gw.route("check").profile.native_tools else "平台模拟"
        print(f"[{verdict}] 工具调用（{how}）：调用 {len(res.steps)} 次，回答：{res.answer[:60]}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"[失败] 工具调用：{exc}")
    await gw.aclose()
    return ok


async def copy_db(cfg: dict[str, Any]) -> None:
    """SQLite in data_dir -> the database of [platform] database_url (must be new and empty)."""
    from kbe_shared.config import get_settings
    from kbe_shared.db import copy_database, make_engine
    from sqlalchemy.ext.asyncio import create_async_engine

    plat = cfg.get("platform", {})
    data = cfg_path(cfg, plat.get("data_dir", "data"))
    if not plat.get("database_url"):
        raise SystemExit("请先在 kbe-local.toml 的 [platform] 中填写 database_url（目标数据库）")
    if not (data / "kbe.db").exists():
        raise SystemExit(f"{data / 'kbe.db'} 不存在：没有需要复制的数据，直接 kbe-local run 即可")
    apply_env(cfg, fake_catia=False)
    get_settings.cache_clear()
    src, dst = create_async_engine(sqlite_url(data)), make_engine(get_settings())
    try:
        counts = await copy_database(src, dst)
    finally:
        await src.dispose()
        await dst.dispose()
    for name, n in counts.items():
        print(f"{name:20s} {n}")
    print("复制完成。原 SQLite 文件保留未动；向量列已一并复制（维度须与 embed_dim 一致）。")


def setup_logging(folder: Path) -> None:
    """Console and logs/kbe-local.log (platform, bridge, catia-mcp's stderr relayed by the bridge)."""
    import logging
    from logging.handlers import RotatingFileHandler

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file = RotatingFileHandler(folder / "kbe-local.log", maxBytes=10_000_000, backupCount=5, encoding="utf-8")
    console = logging.StreamHandler()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (file, console):
        h.setFormatter(fmt)
        root.addHandler(h)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="kbe-local", description="KBE platform, local edition (server + bridge in one)")
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("init", help="write a kbe-local.toml template")
    i.add_argument("--config", type=Path, default=Path(DEFAULT_CONFIG))
    i.add_argument("--web-dist", help="folder of the built front end (platform/web/dist)")
    c = sub.add_parser("check", help="test the LLM endpoint")
    c.add_argument("--config", type=Path, default=Path(DEFAULT_CONFIG))
    r = sub.add_parser("run", help="start the platform")
    r.add_argument("--config", type=Path, default=Path(DEFAULT_CONFIG))
    r.add_argument("--port", type=int)
    r.add_argument("--fake-catia", action="store_true", help="use the CATIA simulator")
    r.add_argument("--no-browser", action="store_true")
    d = sub.add_parser("copy-db", help="copy the SQLite data into [platform] database_url")
    d.add_argument("--config", type=Path, default=Path(DEFAULT_CONFIG))
    argv = list(sys.argv[1:] if argv is None else argv)
    args = ap.parse_args(argv or ["run"])
    if args.cmd == "init":
        if args.config.exists():
            raise SystemExit(f"{args.config} already exists")
        text = TEMPLATE
        if args.web_dist:  # kept as given: a relative path is relative to the config's folder
            web = Path(args.web_dist).as_posix()
            text = text.replace('# web_dist = "platform/web/dist"  ', f'web_dist = "{web}"')
        args.config.write_text(text, encoding="utf-8")
        print(f"已生成 {args.config}，请填写 [llm] 后运行：kbe-local check，然后 kbe-local run")
        return
    cfg = load_config(args.config)
    if args.cmd == "check":
        sys.exit(0 if asyncio.run(check(cfg)) else 1)
    if args.cmd == "copy-db":
        asyncio.run(copy_db(cfg))
        return
    setup_logging(log_dir(cfg))
    port = args.port or int(cfg.get("platform", {}).get("port", 8080))
    try:
        asyncio.run(run(cfg, port, args.fake_catia, not args.no_browser))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
