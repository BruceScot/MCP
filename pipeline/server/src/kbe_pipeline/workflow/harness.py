"""The harness around the pipeline: the platform, not the model, keeps track of what happened and decides what next.

* journal   - what the task thought, ran into, did and got, in order (``task.context["journal"]``). The task page shows
              it together with the discussion in one window; the discussion model reads its tail; exports carry it.
              kinds: think (a model's analysis / hypothesis), problem (a failure, analysed), action (what the platform
              decided: design the test again, roll back, stop ...), result (a test outcome, a new design).
* test design corrections - corrections of the test design (wrong names, uncovered criteria, failed setup, malformed or
              wrong assertions) are counted, not limited; a correction that runs into the same problem again stops.
              Every new design sees all problems found so far.
* version scores - each code version gets a score from how far it got (check / compile < runtime error < ran, plus
              the share of assertions passed). Repair starts from the best version, so a repair that made things
              worse is rolled back instead of repaired further; and it sees what earlier repairs tried.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kbe_shared.models import Task

JOURNAL_MAX = 300
KINDS = ("think", "problem", "action", "result", "designer")  # designer: the designer's inputs and decisions
TEST_PROBLEMS_KEPT = 8


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


TITLE_MAX = 300
DETAIL_MAX = 20000  # the task page showed long model answers cut off at the old 4000


def _clip_detail(text: str) -> str:
    return (
        text if len(text) <= DETAIL_MAX else text[:DETAIL_MAX] + f"\n……（后面还有 {len(text) - DETAIL_MAX} 字，见导出的任务记录）"
    )


def same_title(entry: dict[str, Any], title: str) -> bool:
    return entry.get("title") in (title, title[:TITLE_MAX] + "……")


def record(task: Task, stage: str, kind: str, title: str, detail: Any = "") -> None:
    """Append to the task's journal (kept in the task context, bounded)."""
    if kind not in KINDS:
        raise ValueError(kind)
    if not isinstance(detail, str):
        import json

        detail = json.dumps(detail, ensure_ascii=False, default=str, indent=1)
    if len(title) > TITLE_MAX:  # a long decision keeps all of its text: the head as title, the whole in the detail
        detail = title + ("\n\n" + detail if detail else "")
        title = title[:TITLE_MAX] + "……"
    entry = {"at": _now(), "stage": stage, "kind": kind, "title": title, "detail": _clip_detail(detail or "")}
    ctx = dict(task.context or {})
    ctx["journal"] = [*(ctx.get("journal") or []), entry][-JOURNAL_MAX:]
    task.context = ctx


def journal_text(ctx: dict[str, Any], n: int = 30) -> str:
    """The latest entries, for a model."""
    names = {"think": "分析", "problem": "问题", "action": "决定", "result": "结果", "designer": "设计师"}
    lines = []
    for e in (ctx.get("journal") or [])[-n:]:
        detail = (e.get("detail") or "").replace("\n", " ")[:300]
        lines.append(f"- [{e['stage']}·{names.get(e['kind'], e['kind'])}] {e['title']}" + (f"：{detail}" if detail else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- test design
def spend_test_round(ctx, problem: str) -> bool:
    """Spend a test-design correction on ``problem`` (``ctx``: StageContext). False when the last correction ran into
    the same problem: the caller then stops (the reviewer checks the code) instead of designing again."""
    used = ctx.get("test_rounds", 0)
    earlier = ctx.get("test_problems") or []
    if earlier and earlier[-1]["problem"] == problem[:1500]:  # the correction changed nothing: do not loop on it
        record(ctx.task, ctx.stage, "problem", "重新设计后仍是同样的问题，不再为它重新设计", problem)
        return False
    problems = [*earlier, {"round": used + 1, "at": _now(), "problem": problem[:1500]}]
    ctx.update(test_rounds=used + 1, test_problems=problems[-TEST_PROBLEMS_KEPT:])
    first = problem.strip().splitlines()[0][:120] if problem.strip() else ""
    record(ctx.task, ctx.stage, "action", f"重新设计测试（第 {used + 1} 次修正）：{first}", problem)
    return True


def test_problems_prompt(ctx: dict[str, Any]) -> str:
    """Every problem earlier test designs of this task ran into (the latest one is also in the feedback)."""
    problems = ctx.get("test_problems") or []
    if len(problems) < 2:
        return ""
    lines = "\n".join(f"{p['round']}. {p['problem'][:600]}" for p in problems[:-1])
    return f"## 之前几次测试设计出现过的问题（不要再犯）\n{lines}"


# ---------------------------------------------------------------- code versions
def score(failure: dict[str, Any] | None) -> float:
    """How far a version got: 0 check / compile failed, 1 run failed, 2..3 ran (plus the share of passed
    assertions); 3 = passed."""
    if failure is None:
        return 3.0
    kind = failure.get("kind")
    if kind == "runtime":
        return 1.0
    if kind == "assertion":
        total = failure.get("total") or 0
        return 2.0 + ((failure.get("passed") or 0) / total if total else 0.0)
    return 0.0


def record_score(ctx, version: int, failure: dict[str, Any] | None) -> None:
    """Remember a version's score and failure (bounded) for rollback and the repair ledger."""
    if failure is not None and failure.get("kind") == "review":
        return  # a reviewer's comment says nothing about how far the code got
    scores = dict(ctx.get("scores") or {})
    kept = None
    if failure is not None:  # what repair needs when it goes back to this version
        kept = {k: failure.get(k) for k in ("kind", "version", "summary", "members", "passed", "total") if k in failure}
        kept["detail"] = str(failure.get("detail") or "")[:2500]
    scores[str(version)] = {
        "score": score(failure),
        "kind": (failure or {}).get("kind", "passed"),
        "summary": str((failure or {}).get("summary", "通过"))[:600],
        **({"failure": kept} if kept else {}),
    }
    ctx.update(scores=dict(sorted(scores.items(), key=lambda kv: int(kv[0]))[-20:]))


def best_version(ctx, latest: int) -> int | None:
    """The version repair should start from when the latest one scored lower than an earlier one."""
    scores = {int(k): v["score"] for k, v in (ctx.get("scores") or {}).items()}
    if latest not in scores:
        return None
    best = max(scores, key=lambda v: (scores[v], v))
    return best if scores[best] > scores[latest] else None


def attempts_prompt(ctx, versions: list[Any]) -> str:
    """What earlier repairs of this task tried and what came of it (``versions``: CodeVersion rows, oldest first)."""
    import json

    scores = ctx.get("scores") or {}
    lines = []
    for cv in versions:
        if cv.source != "repair":
            continue
        try:
            note = json.loads(cv.notes or "{}")
        except ValueError:
            note = {}
        why = (note.get("explanation") or "").replace("\n", " ")[:300]
        got = scores.get(str(cv.version))
        outcome = f"结果：{got['summary'][:200]}" if got else "结果：未测试"
        lines.append(f"- 第 {cv.version} 版（修复 {note.get('base', cv.version - 1)} 版）：{why or '（没有说明）'}；{outcome}")
    return "\n".join(lines[-6:]) or "（这是第一次修复）"
