"""Mine retrieval evaluation cases from finished tasks: real requirements and the CATIA APIs the released
code actually uses.

    python eval/mine_cases.py --local-config %USERPROFILE%\\KBE\\kbe-local.toml --out eval/rag_cases_trace.json
    python eval/mine_cases.py --database-url postgresql+asyncpg://... --out eval/rag_cases_trace.json
    python eval/rag_eval.py --server http://127.0.0.1:8080 --cases eval/rag_cases_trace.json

For every task that reached 'done', the final code is scanned for Interface.Member calls known to the API model
(variables are resolved through the members' return types where the code says ``Set x = part.HybridShapeFactory``
and through the plan's API list). Each used member becomes a case "requirement text -> that API" (ids trace-<task>-<n>).
Review the file before adding it to rag_cases.json: drop trivial APIs (Part.Update on every case) as needed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

TRIVIAL = {"part.update", "document.part", "application.activedocument", "partdocument.part"}


def used_members(code: str, plan_apis: list[str], model) -> list[str]:
    found: list[str] = []
    for name in plan_apis:
        if "." in name:
            iface, mem = name.rsplit(".", 1)
            m = model.resolve_member(iface, mem) if model.canonical(iface) else None
            if m:
                found.append(f"{m.interface}.{m.name}")
    names = set(re.findall(r"\.([A-Z][A-Za-z0-9]+)\s*[\(\s]", code))
    for n in sorted(names):
        mems = model.members_named(n)
        if len(mems) == 1:  # unambiguous member name
            found.append(f"{mems[0].interface}.{mems[0].name}")
    out = []
    for f in dict.fromkeys(found):
        if f.lower() not in TRIVIAL:
            out.append(f)
    return out


async def mine(svc, per_task: int) -> list[dict]:
    from sqlalchemy import select

    from kbe_platform.models import CodeVersion, Requirement, Task

    cases: list[dict] = []
    async with svc.sm() as s:
        model = await svc.kb.api_model(s)
        tasks = (await s.execute(select(Task).where(Task.status == "done").order_by(Task.id))).scalars().all()
        for t in tasks:
            req = await s.get(Requirement, t.requirement_id)
            cv = (
                await s.execute(
                    select(CodeVersion).where(CodeVersion.task_id == t.id).order_by(CodeVersion.version.desc()).limit(1)
                )
            ).scalar_one_or_none()
            if req is None or cv is None:
                continue
            plan = (t.context or {}).get("plan") or {}
            apis = [a for st in plan.get("steps", []) for a in st.get("apis", [])]
            query = f"{req.title}\n{req.description}"[:400]
            for i, member in enumerate(used_members(cv.code, apis, model)[:per_task], 1):
                cases.append(
                    {"id": f"trace-{t.id}-{i}", "query": query, "kinds": ["api"], "expect": [member], "language": req.language}
                )
    return cases


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--local-config", help="kbe-local.toml (uses its data directory / database)")
    ap.add_argument("--database-url")
    ap.add_argument("--per-task", type=int, default=3)
    ap.add_argument("--out", default="eval/rag_cases_trace.json")
    args = ap.parse_args()
    if args.local_config:
        from kbe_platform.local import apply_env, load_config

        apply_env(load_config(Path(args.local_config)), fake_catia=False)
    import os

    if args.database_url:
        os.environ["KBE_DATABASE_URL"] = args.database_url
    from kbe_platform.config import get_settings
    from kbe_platform.services import Services

    get_settings.cache_clear()
    svc = Services.build(get_settings())

    async def run() -> list[dict]:
        try:
            return await mine(svc, args.per_task)
        finally:
            await svc.aclose()

    cases = asyncio.run(run())
    Path(args.out).write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(cases)} cases -> {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
