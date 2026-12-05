"""Look at the model before trusting a failed assertion.

When the code ran without errors but assertions failed, the model reads the actual state of the test model through
the read-only MCP tools (the test model is still open) and says whether the code or the assertion is wrong. The
assertions stay the verdict: this only decides where the task goes next (repair the code, or design the test again)
and gives repair what was actually found.
"""

from __future__ import annotations

from typing import Any

from .. import prompts
from ..llm.tools import ToolDef, run_agent
from ..nodes.catalog import tier_of
from ..nodes.mcp_client import McpClient
from .context import dumps

MAX_STEPS = 8
VERDICT = "report_verdict"


def _read_tools(mcp: McpClient) -> list[ToolDef]:
    def make(t: dict[str, Any]) -> ToolDef:
        async def handler(args: dict[str, Any]) -> Any:
            return await mcp.call_tool(t["name"], args)

        schema = t.get("inputSchema") or {"type": "object", "properties": {}}
        return ToolDef(t["name"], t.get("description") or "", schema, handler)

    return [make(t) for t in mcp.tools if tier_of(t) == "read"]


def _verdict_tool() -> ToolDef:
    async def handler(args: dict[str, Any]) -> Any:
        return {"final": True, "message": args.get("reason", ""), **args}

    return ToolDef(
        VERDICT,
        "给出结论（结束调查）：失败是代码的问题还是断言的问题",
        {
            "type": "object",
            "properties": {
                "verdict": {
                    "type": "string",
                    "enum": ["code", "test", "unsure"],
                    "description": "code：代码没有做到规格要求；test：代码符合规格，是断言写错了；unsure：无法判断",
                },
                "reason": {"type": "string", "description": "依据：看到的实际状态，以及断言应当怎样改或代码哪里不对"},
            },
            "required": ["verdict", "reason"],
        },
        handler,
        final=True,
    )


async def investigate(
    llm: Any,
    mcp: McpClient,
    *,
    spec: dict[str, Any],
    code: str,
    failed: list[dict[str, Any]],
    returned: Any,
    scenarios: bool,
    tracer: Any = None,
) -> dict[str, Any] | None:
    """{"verdict": "code" | "test" | "unsure", "reason": ..., "steps": n}, or None when no verdict was reached."""
    tools = _read_tools(mcp)
    if not tools:
        return None
    user = prompts.render(
        "investigate",
        spec=dumps(spec),
        code=code[:8000],
        failed="\n".join(f"- {dumps(r['assertion'])[:400]}\n  结果：{str(r.get('detail', ''))[:400]}" for r in failed[:10]),
        returned=dumps(returned)[:3000] if returned not in (None, {}, "") else "（无）",
        scenarios="主运行之后还运行了测试场景，模型是全部运行之后的状态。" if scenarios else "",
    )
    result = await run_agent(
        llm,
        [{"role": "user", "content": user}],
        [*tools, _verdict_tool()],
        purpose="investigate",
        tracer=tracer,
        max_steps=MAX_STEPS,
    )
    if not result.final or result.final.get("verdict") not in ("code", "test", "unsure"):
        return None
    return {"verdict": result.final["verdict"], "reason": str(result.final.get("reason", ""))[:1500], "steps": len(result.steps)}
