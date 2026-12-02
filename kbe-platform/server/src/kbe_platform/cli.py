"""Command line: ``kbe-server`` (run the platform) and ``kbe-admin`` (maintenance)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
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


def admin() -> None:
    ap = argparse.ArgumentParser(prog="kbe-admin", description="KBE platform maintenance")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="create tables and seed the knowledge base")
    p = sub.add_parser("export-typelib", help="(Windows + CATIA) export CATIA type libraries to API JSON")
    p.add_argument("--catia", required=True, help=r"e.g. C:\Program Files\Dassault Systemes\B34\win_b64")
    p.add_argument("--out", required=True)
    p = sub.add_parser("import-api", help="replace the API tables with an exported JSON")
    p.add_argument("path")
    p = sub.add_parser("ingest", help="add files/folders to the knowledge base")
    p.add_argument("paths", nargs="+")
    p.add_argument("--kind", default="doc", choices=["doc", "code", "case", "rule", "errorfix", "funclib"])
    sub.add_parser("reembed", help="recompute all embeddings (after enabling/changing the embedding model)")
    p = sub.add_parser("search", help="query the knowledge base")
    p.add_argument("query")
    p.add_argument("--kinds")
    args = ap.parse_args()

    if args.cmd == "export-typelib":
        from .kb.typelib_export import main as export_main

        export_main(args.catia, args.out)
        return
    if args.cmd == "init-db":

        async def run(svc, s):
            return await svc.kb.seed(s)
    elif args.cmd == "import-api":

        async def run(svc, s):
            return await svc.kb.import_api(s, json.loads(Path(args.path).read_text(encoding="utf-8-sig")))
    elif args.cmd == "reembed":

        async def run(svc, s):
            return {"chunks": await svc.kb.reembed(s)}

    elif args.cmd == "ingest":

        async def run(svc, s):
            return await _ingest(svc, s, args.paths, args.kind)
    else:

        async def run(svc, s):
            hits = await svc.kb.search(s, args.query, args.kinds.split(",") if args.kinds else None, 8)
            return [{"score": round(h.score, 4), "kind": h.kind, "title": h.title, "text": h.text[:200]} for h in hits]

    print(json.dumps(asyncio.run(_with_services(run)), ensure_ascii=False, indent=1, default=str))


TEXT_EXT = {".md", ".txt", ".html", ".htm", ".bas", ".catscript", ".catvbs", ".vbs", ".cls", ".cs", ".vb"}
CODE_EXT = {".bas", ".catscript", ".catvbs", ".vbs", ".cls", ".cs", ".vb"}


async def _ingest(svc, s, paths: list[str], kind: str) -> dict:
    from .kb.chunking import html_to_text

    files = []
    for p in map(Path, paths):
        files += [f for f in p.rglob("*") if f.suffix.lower() in TEXT_EXT] if p.is_dir() else [p]
    added = 0
    for f in files:
        raw = f.read_bytes()
        for enc in ("utf-8-sig", "gbk", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            continue
        is_code = f.suffix.lower() in CODE_EXT
        if f.suffix.lower() in (".html", ".htm"):
            text = html_to_text(text)
        await svc.kb.add_document(
            s,
            kind="code" if is_code and kind == "doc" else kind,
            title=f.name,
            content=text,
            source=str(f),
            origin="import",
            is_code=is_code,
        )
        added += 1
    return {"files": added}
