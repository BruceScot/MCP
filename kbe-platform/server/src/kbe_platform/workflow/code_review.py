"""AI review of a new code version before it is checked and run (prompt ``code_review.md``).

Generate and repair hand their code to the model once more with the function library, the related API and the spec,
asking only for problems it can point to. A reviewed code that differs is saved as a new version (source ``review``);
every version is reviewed at most once, so the review never loops.

The review must keep the route chosen in 选型 (task 13: it swapped DMU Kinematics for moving the component). When it
finds the route itself cannot work, it says so (``结论：方案不可行``) and the task goes back to 选型 for the designer."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .. import prompts
from ..llm.gateway import LLMError, extract_code
from . import harness
from .context import dumps

if TYPE_CHECKING:
    from .stages import StageContext


class ApproachInfeasible(Exception):
    """The review found that the chosen route cannot work; the message is its reason."""


_VERDICT = re.compile(r"结论\s*[:：]\s*(通过|需要修改|方案不可行)")
_PROBLEM = re.compile(r"^\s*[-*]\s*(问题.*)$", re.M)


async def review_code(
    ctx: StageContext,
    code: str,
    *,
    source: str,
    api: str,
    failure: str = "",
    review_items: str = "",
    output_extra: str = "",
) -> tuple[str, str] | None:
    """(reviewed code, full answer) when the review changed the code, else None. ``source``: 生成 / 修复.
    Raises ApproachInfeasible when the review says the chosen route cannot work."""
    if ctx.lang.is_mcp:  # catia-mcp tools: checked against the real registry and the type library instead
        return None
    plan = {k: v for k, v in (ctx.get("plan") or {}).items() if k != "uncovered"}
    user = prompts.render(
        "code_review",
        stack=ctx.stack.key,
        lang=ctx.lang.key,
        source=source,
        spec=dumps(ctx.spec),
        plan=dumps(plan) if plan else "（无）",
        failure=f"\n## 这次修复要解决的失败\n{failure}\n" if failure else "",
        code=code,
        api=api,
        review_items=review_items,
        output_extra=output_extra,
        **ctx.lang_values(),
    )
    try:
        msg = await ctx.svc.llm.chat([ctx.system(), {"role": "user", "content": user}], purpose="code_review", tracer=ctx.trace)
    except LLMError as exc:  # the review is a help, not a gate
        harness.record(ctx.task, ctx.stage, "problem", "代码复查没有完成，按原代码继续", str(exc)[:500])
        return None
    text = msg.get("content") or ""
    verdict = _VERDICT.search(text)
    problems = "\n".join(_PROBLEM.findall(text))[:2000]
    if verdict is not None and verdict.group(1) == "方案不可行":
        reason = text[verdict.end() :].split("```")[0].strip()[:1500] or "复查认为当前方案不可行（没有给出原因）"
        harness.record(ctx.task, ctx.stage, "problem", "代码复查：当前方案不可行，需要回到选型", reason)
        raise ApproachInfeasible(reason)
    new = extract_code(text, ctx.lang.fences) if ctx.lang.fences else extract_code(text)
    if verdict is None or verdict.group(1) == "通过" or not new or new.strip() == code.strip():
        passed = verdict is None or verdict.group(1) == "通过"
        title = "代码复查：没有发现问题" if passed else "代码复查：列出了问题，但没有给出修改"
        harness.record(ctx.task, ctx.stage, "result", title, problems)
        return None
    harness.record(ctx.task, ctx.stage, "think", "代码复查：发现问题并修改", problems or text.split("```")[0].strip()[:1000])
    return new, text
