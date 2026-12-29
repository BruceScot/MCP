"""kbe-admin commands of the knowledge base (the platform adds them to its own, see plugin.py)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


async def _progress(done: int, total: int) -> None:
    print(f"\r  {done}/{total}", end="", file=sys.stderr, flush=True)


def _export_typelib(args: argparse.Namespace) -> None:
    from .kb.typelib_export import main

    main(args.catia, args.out)


async def _import_api(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    return await svc.kb.import_api(s, json.loads(Path(args.path).read_text(encoding="utf-8-sig")))


async def _ingest(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    from .kb.ingest import ingest_paths

    return await ingest_paths(svc, s, args.paths, args.kind, progress=_progress, stack=args.stack)


async def _ingest_chm(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    from .kb.chm import import_chm

    return await import_chm(svc, s, Path(args.path), work_dir=Path(svc.settings.data_dir) / "chm", progress=_progress)


async def _enrich(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    from .kb.enrich import enrich_pending

    return await enrich_pending(svc, args.kinds.split(","), args.limit, args.concurrency, progress=_progress)


async def _embed(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    return {"embedded": await svc.kb.embed_missing(s, progress=_progress)}


async def _reembed(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    return {"embedded": await svc.kb.reembed(s, progress=_progress)}


async def _rag_status(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    await svc.kb.backfill_terms(s)
    return await svc.kb.rag_status(s)


async def _search(svc: Any, s: Any, args: argparse.Namespace) -> Any:
    hits = await svc.kb.search(s, args.query, args.kinds.split(",") if args.kinds else None, 8)
    return [{"score": round(h.score, 4), "kind": h.kind, "title": h.title, "text": h.text[:200]} for h in hits]


def add_commands(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("export-typelib", help="(Windows + CATIA) export CATIA type libraries to API JSON")
    p.add_argument("--catia", required=True, help=r"e.g. C:\Program Files\Dassault Systemes\B34\win_b64")
    p.add_argument("--out", required=True)
    p.set_defaults(standalone=_export_typelib)
    p = sub.add_parser("import-api", help="replace the API tables with an exported JSON")
    p.add_argument("path")
    p.set_defaults(run=_import_api)
    p = sub.add_parser("ingest", help="add files/folders (md, txt, html, docx, pdf, bas, CATScript, cs, vb, java); incremental")
    p.add_argument("paths", nargs="+")
    p.add_argument("--kind", default="doc", choices=["doc", "code", "case", "rule", "errorfix", "funclib", "recipe", "module"])
    p.add_argument("--stack", choices=["catia", "teamcenter", "common"], help="technology stack (default: catia)")
    p.set_defaults(run=_ingest)
    p = sub.add_parser("ingest-chm", help="import the CATIA V5 Automation help (.chm file or extracted folder)")
    p.add_argument("path")
    p.set_defaults(run=_ingest_chm)
    p = sub.add_parser("enrich", help="LLM enrichment of chunks (Chinese summary, questions, keywords, APIs)")
    p.add_argument("--kinds", default="code,doc,rule,case")
    p.add_argument("--limit", type=int)
    p.add_argument("--concurrency", type=int, default=3)
    p.set_defaults(run=_enrich)
    p = sub.add_parser("embed", help="embed chunks that have no vector yet (all of them if the model changed)")
    p.set_defaults(run=_embed)
    p = sub.add_parser("reembed", help="recompute all embeddings")
    p.set_defaults(run=_reembed)
    p = sub.add_parser("rag-status", help="index / embedding / enrichment status")
    p.set_defaults(run=_rag_status)
    p = sub.add_parser("search", help="query the knowledge base")
    p.add_argument("query")
    p.add_argument("--kinds")
    p.set_defaults(run=_search)
