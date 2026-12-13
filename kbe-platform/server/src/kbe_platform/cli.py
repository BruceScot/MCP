"""Command line: ``kbe-server`` (run the platform) and ``kbe-admin`` (maintenance)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path


def serve() -> None:
    ap = argparse.ArgumentParser(prog="kbe-server", description="KBE platform server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--log-level", default="info")
    args = ap.parse_args()
    import uvicorn

    from .main import create_app

    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level=args.log_level, ws_max_size=64 * 1024 * 1024)


async def _with_services(fn):
    from .config import get_settings
    from .db import init_db
    from .services import Services

    svc = Services.build(get_settings())
    try:
        await init_db(svc.engine)
        async with svc.sm() as s:
            result = await fn(svc, s)
            await s.commit()
            return result
    finally:
        await svc.aclose()


async def _progress(done: int, total: int) -> None:
    print(f"\r  {done}/{total}", end="", file=sys.stderr, flush=True)


def admin() -> None:
    ap = argparse.ArgumentParser(prog="kbe-admin", description="KBE platform maintenance")
    ap.add_argument("--local-config", type=Path, help="use the settings of a kbe-local.toml (local edition)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="create tables and seed the knowledge base")
    p = sub.add_parser("export-typelib", help="(Windows + CATIA) export CATIA type libraries to API JSON")
    p.add_argument("--catia", required=True, help=r"e.g. C:\Program Files\Dassault Systemes\B34\win_b64")
    p.add_argument("--out", required=True)
    p = sub.add_parser("import-api", help="replace the API tables with an exported JSON")
    p.add_argument("path")
    p = sub.add_parser("ingest", help="add files/folders (md, txt, html, docx, pdf, bas, CATScript, cs, vb, java); incremental")
    p.add_argument("paths", nargs="+")
    p.add_argument("--kind", default="doc", choices=["doc", "code", "case", "rule", "errorfix", "funclib", "recipe", "module"])
    p.add_argument("--stack", choices=["catia", "teamcenter", "common"], help="technology stack (default: catia)")
    p = sub.add_parser("ingest-chm", help="import the CATIA V5 Automation help (.chm file or extracted folder)")
    p.add_argument("path")
    p = sub.add_parser("enrich", help="LLM enrichment of chunks (Chinese summary, questions, keywords, APIs)")
    p.add_argument("--kinds", default="code,doc,rule,case")
    p.add_argument("--limit", type=int)
    p.add_argument("--concurrency", type=int, default=3)
    sub.add_parser("embed", help="embed chunks that have no vector yet (all of them if the model changed)")
    sub.add_parser("reembed", help="recompute all embeddings")
    sub.add_parser("rag-status", help="index / embedding / enrichment status")
    p = sub.add_parser("search", help="query the knowledge base")
    p.add_argument("query")
    p.add_argument("--kinds")
    p = sub.add_parser("user-add", help="create a user (or give an existing one a password and a role)")
    p.add_argument("username")
    p.add_argument("--role", required=True, choices=["admin", "developer", "user"])
    p.add_argument("--display", default="")
    p = sub.add_parser("user-password", help="set a user's password (closes their logins)")
    p.add_argument("username")
    p = sub.add_parser("user-role", help="change a user's role")
    p.add_argument("username")
    p.add_argument("role", choices=["admin", "developer", "user"])
    sub.add_parser("user-list", help="list users and roles")
    p = sub.add_parser("release", help="release a program to the users' PCs (only possible here, on the server)")
    p.add_argument("what", choices=["mcp", "bridge"], help="mcp: catia-mcp package; bridge: KBE Bridge package")
    p.add_argument("path", nargs="?", type=Path, help="package zip (or --id of one already registered)")
    p.add_argument("--id", type=int)
    p.add_argument("--note", default="")
    sub.add_parser("release-list", help="registered and released packages")
    args = ap.parse_args()
    if args.cmd == "release" and (args.path is None) == (args.id is None):
        ap.error("release: give a package file or --id, not both")
    password = None
    if args.cmd in ("user-add", "user-password"):
        import getpass

        password = getpass.getpass("新密码：")
        if password != getpass.getpass("再输入一次："):
            sys.exit("两次输入的密码不一样")

    if args.cmd == "export-typelib":
        from .kb.typelib_export import main as export_main

        export_main(args.catia, args.out)
        return
    if args.local_config:
        from .config import get_settings
        from .local import apply_env, load_config

        apply_env(load_config(args.local_config), fake_catia=False)
        get_settings.cache_clear()

    async def run(svc, s):
        cmd = args.cmd
        if cmd == "init-db":
            return await svc.kb.seed(s)
        if cmd == "import-api":
            return await svc.kb.import_api(s, json.loads(Path(args.path).read_text(encoding="utf-8-sig")))
        if cmd == "ingest":
            from .kb.ingest import ingest_paths

            return await ingest_paths(svc, s, args.paths, args.kind, progress=_progress, stack=args.stack)
        if cmd == "ingest-chm":
            from .kb.chm import import_chm

            return await import_chm(svc, s, Path(args.path), work_dir=Path(svc.settings.data_dir) / "chm", progress=_progress)
        if cmd == "enrich":
            from .kb.enrich import enrich_pending

            return await enrich_pending(svc, args.kinds.split(","), args.limit, args.concurrency, progress=_progress)
        if cmd == "embed":
            return {"embedded": await svc.kb.embed_missing(s, progress=_progress)}
        if cmd == "reembed":
            return {"embedded": await svc.kb.reembed(s, progress=_progress)}
        if cmd == "rag-status":
            await svc.kb.backfill_terms(s)
            return await svc.kb.rag_status(s)
        if cmd.startswith("user-") or cmd.startswith("release"):
            from . import admin_ops as ops

            data_dir = Path(svc.settings.data_dir)
            calls = {
                "user-add": lambda: ops.user_add(s, args.username, getattr(args, "role", ""), password, args.display),
                "user-password": lambda: ops.user_password(s, args.username, password),
                "user-role": lambda: ops.user_role(s, args.username, args.role),
                "user-list": lambda: ops.user_list(s),
                "release-list": lambda: ops.release_list(s),
            }
            try:
                if cmd == "release":
                    fn = ops.release_mcp if args.what == "mcp" else ops.release_bridge
                    return await fn(s, data_dir, args.path, args.id, args.note)
                return await calls[cmd]()
            except ops.AdminError as exc:
                sys.exit(str(exc))
        hits = await svc.kb.search(s, args.query, args.kinds.split(",") if args.kinds else None, 8)
        return [{"score": round(h.score, 4), "kind": h.kind, "title": h.title, "text": h.text[:200]} for h in hits]

    result = asyncio.run(_with_services(run))
    print(file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
