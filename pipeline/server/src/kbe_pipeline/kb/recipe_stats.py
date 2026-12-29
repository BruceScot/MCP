"""How often the programs built with a recipe worked in CATIA (Knowledge page, 配方成功率).

A run counts for a recipe when the task retrieved the recipe and the tested program calls at least half of the
building functions of its call chain, one of them its own (being retrieved is not being used). A program often joins
several recipes: an error is counted only for the recipe whose functions the failing step calls, when that can be
told; otherwise for all of them, marked as not located. Runs that say nothing about the recipe (compile error,
cancelled, no verdict) are not counted.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from kbe_shared.models import CodeVersion, KnowledgeChunk, KnowledgeDoc, Requirement, Task, TestRun
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..workflow.verify import MacroLog
from .recipes import chain_members

USED = 0.5
RUNS = 30  # listed per recipe, newest first
_MEMBER = re.compile(r"\.([A-Za-z_]\w*)")
_STEP = re.compile(r"""\b(?:Kbe|kbe)\.(?:Step|step)\(\s*["']([^"']*)["']""")
_FAILED_STEP = re.compile(r"^ERROR step=\[(.*?)\] ")
# say nothing about which recipe a program follows
_COMMON = {"kbe", "item", "items", "count", "name", "value", "update", "updateobject", "add", "part", "activedocument"}
_READS = ("get", "list", "inspect", "measure", "read", "find", "is", "has")


def plain_title(title: str) -> str:
    return re.sub(r"^配方[：:]\s*|（[^（）]*）\s*$", "", title or "").strip()


def _norm(names: Any) -> set[str]:
    """C# AddPoint and Python add_point are the same function."""
    return {n.lower().replace("_", "") for n in names}


def _runtime() -> set[str]:
    """Functions every program uses (steps, dialog, log)."""
    from kbe_shared import stacks

    lib = json.loads(stacks.asset("dotnet/kbe_lib.json").read_text(encoding="utf-8-sig"))["functions"]
    return _norm(n for n, f in lib.items() if f.get("module") == "runtime")


def key_functions(recipe: str, common: set[str]) -> set[str]:
    """The functions that build something; reading ones (GetLineDirection, ListSketchGeometry) are in any program."""
    return {n for n in _norm(chain_members(recipe)) - common if not n.startswith(_READS)}


def follows(calls: set[str], names: set[str], own: set[str]) -> bool:
    """Does a program follow the recipe? own: the functions no other recipe has (none = a near duplicate exists)."""
    return bool(names) and len(names & calls) >= USED * len(names) and (not own or bool(own & calls))


def outcome(run: TestRun) -> tuple[str, str]:
    """(pass | fail | skip, reason)"""
    macro, log = run.macro or {}, MacroLog.parse(run.log)
    verdict = macro.get("verdict")
    cancelled = "CANCELLED" in log.text.splitlines() and not log.errors and not log.results
    if verdict:
        if verdict.get("retry"):
            return "skip", "重新测试"
        if verdict.get("ok"):
            return "pass", ""
        if cancelled:
            return "skip", "设计师取消，没有做完"
        note = str(verdict.get("comment") or "").strip()
        return "fail", "；".join(x for x in ("设计师判定不通过：" + (note or "没有写原因"), *log.errors[-1:]) if x)
    if run.ok:
        return "pass", ""
    if "build" in macro:
        return "skip", "编译未通过"
    if not log.started:
        return "skip", "程序没有运行起来"
    if log.errors:
        return "fail", log.errors[-1]
    if cancelled:
        return "skip", "设计师取消，没有做完"
    # an assertion that could not be judged (error) says something about the test design, not about the program
    bad = [str(a.get("detail") or "") for a in run.assertions or [] if a.get("ok") is False and not a.get("error")]
    if bad:
        return "fail", "自动检查不符：" + "；".join(bad[:3])
    return "skip", "没有测试结论"


def located(errors: list[str], code: str, used: dict[str, set[str]]) -> set[str]:
    """The recipes whose own functions the failing step calls (functions that no other recipe of the program has)."""
    m = _FAILED_STEP.match(errors[-1]) if errors else None
    if not m:
        return set()
    marks = [(s.start(), s.group(1)) for s in _STEP.finditer(code)]
    i = next((n for n, (_, title) in enumerate(marks) if title == m.group(1)), None)
    if i is None:
        return set()
    end = marks[i + 1][0] if i + 1 < len(marks) else len(code)
    calls = _norm(_MEMBER.findall(code[marks[i][0] : end]))
    owners = Counter(f for names in used.values() for f in names)
    return {t for t, names in used.items() if any(owners[f] == 1 for f in names & calls)}


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=UTC)  # SQLite returns times without a zone


def _changed(d: KnowledgeDoc) -> datetime:
    """A changed file is imported again as a new document; an edit on the Knowledge page is in the review record."""
    review = d.review or {}
    edited = [_utc(datetime.fromisoformat(review["at"]))] if review.get("edited") and review.get("at") else []
    return max([_utc(d.created_at), *edited])


def _empty() -> dict[str, Any]:
    return {"pass": 0, "fail": 0, "not_located": 0, "tasks": set(), "tasks_passed": set()}


def _summary(c: dict[str, Any]) -> dict[str, Any]:
    n = c["pass"] + c["fail"]
    return {
        "pass": c["pass"],
        "fail": c["fail"],
        "not_located": c["not_located"],
        "rate": round(c["pass"] / n, 3) if n else None,
        "tasks": len(c["tasks"]),
        "tasks_passed": len(c["tasks_passed"]),
    }


async def recipe_stats(s: AsyncSession) -> list[dict[str, Any]]:
    """One row per approved recipe title: retrieved / used by how many tasks, and the runs of the programs that used
    it: all of them, and those of programs written after the recipe was last changed (current)."""
    docs: dict[str, KnowledgeDoc] = {}
    q = select(KnowledgeDoc).where(KnowledgeDoc.kind == "recipe").order_by(KnowledgeDoc.id)
    for d in (await s.execute(q)).scalars():
        if d.status not in (None, "approved"):
            continue
        t = plain_title(d.title)
        # the same title twice: the one in use, the one kept in the repository first
        if t not in docs or (d.enabled, d.origin == "repo") >= (docs[t].enabled, docs[t].origin == "repo"):
            docs[t] = d
    changed = {t: _changed(d) for t, d in docs.items()}
    texts: dict[int, str] = defaultdict(str)
    ids = [d.id for d in docs.values()]
    q = select(KnowledgeChunk.doc_id, KnowledgeChunk.text).where(KnowledgeChunk.doc_id.in_(ids))
    for did, text in (await s.execute(q.order_by(KnowledgeChunk.doc_id, KnowledgeChunk.seq))).all():
        texts[did] += text + "\n"
    common = _runtime() | _COMMON
    names = {t: key_functions(texts[d.id], common) for t, d in docs.items()}
    owners = Counter(f for t, fs in names.items() if docs[t].enabled for f in fs)
    own = {t: {f for f in fs if owners[f] <= 1} for t, fs in names.items()}

    retrieved: dict[str, set[int]] = defaultdict(set)
    by_task: dict[int, tuple[str, set[str]]] = {}
    rows = (await s.execute(select(Task.id, Task.context, Requirement.title).join(Requirement))).all()
    for tid, ctx, title in rows:
        got = (ctx or {}).get("knowledge_used") or (ctx or {}).get("recipes_used") or {}
        mine = {plain_title(e.get("title", "")) for e in got.values() if e.get("kind", "recipe") == "recipe"} & docs.keys()
        for t in mine:
            retrieved[t].add(tid)
        if mine:
            by_task[tid] = (title, mine)

    total, current = defaultdict(_empty), defaultdict(_empty)
    listed: dict[str, list[dict[str, Any]]] = defaultdict(list)
    used_by: dict[str, set[int]] = defaultdict(set)
    q = select(TestRun, CodeVersion).join(CodeVersion, TestRun.code_version_id == CodeVersion.id).order_by(TestRun.id.desc())
    for run, cv in (await s.execute(q.where(TestRun.task_id.in_(list(by_task))))).all():
        title, mine = by_task[run.task_id]
        calls = _norm(_MEMBER.findall(cv.code or ""))
        used = {t: names[t] for t in mine if follows(calls, names[t], own[t])}
        if not used:
            continue
        result, reason = outcome(run)
        where = located(MacroLog.parse(run.log).errors, cv.code, used) if result == "fail" else set()
        for t in used:
            used_by[t].add(run.task_id)
            elsewhere = bool(where) and t not in where
            is_current = _utc(cv.created_at) >= changed[t]
            verdict = "skip" if elsewhere else result
            listed[t].append(
                {
                    "run_id": run.id,
                    "task_id": run.task_id,
                    "task": title,
                    "version": cv.version,
                    "at": run.created_at.isoformat(),
                    "result": verdict,
                    "current": is_current,
                    "located": t in where,
                    "reason": (f"出错的步骤属于配方：{'、'.join(sorted(where))}。" if elsewhere else "") + reason[:400],
                }
            )
            if verdict == "skip":
                continue
            for c in (total[t], current[t]) if is_current else (total[t],):
                c[verdict] += 1
                c["tasks"].add(run.task_id)
                if verdict == "pass":
                    c["tasks_passed"].add(run.task_id)
                elif t not in where and len(used) > 1:
                    c["not_located"] += 1
    out = [
        {
            "doc_id": d.id,
            "title": t,
            "enabled": d.enabled,
            "changed_at": changed[t].isoformat(),
            "retrieved": len(retrieved[t]),
            "used": len(used_by[t]),
            "total": _summary(total[t]),
            "current": _summary(current[t]),
            "runs": listed[t][:RUNS],
            "runs_total": len(listed[t]),
        }
        for t, d in docs.items()
        if retrieved[t]
    ]
    out.sort(key=lambda r: (-r["used"], -r["retrieved"], r["title"]))
    return out
