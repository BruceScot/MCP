"""catia_batch: validate a whole plan, then execute it in one round trip."""

from __future__ import annotations

from typing import Annotated, Any

import pydantic
from pydantic import BaseModel, Field

from ..compat import Image
from ..config import Config
from ..core.com import describe_exception
from ..core.errors import CatiaMcpError
from ..core.session import Session
from ..registry import REGISTRY, ToolSpec, tool


class Step(BaseModel):
    tool: str = Field(description="Tool name, e.g. 'catia_pad'.")
    args: dict[str, Any] = Field(default_factory=dict, description="Arguments of that tool.")


def validate_steps(cfg: Config, steps: list[Step]) -> tuple[list[tuple[ToolSpec, dict[str, Any]]], list[dict]]:
    """Check every step against its tool's schema and the safety tier. Touches nothing."""
    plan: list[tuple[ToolSpec, dict[str, Any]]] = []
    errors: list[dict] = []
    for i, step in enumerate(steps, start=1):
        spec = REGISTRY.get(step.tool)
        if spec is None or spec.name == "catia_batch":
            errors.append({"step": i, "tool": step.tool, "error": "unknown tool (or nested catia_batch)"})
            continue
        if not cfg.tier_allows(spec.tier):
            errors.append({"step": i, "tool": step.tool, "error": f"needs safety tier '{spec.tier}'"})
            continue
        try:
            # "reason" is commentary some models add to every step, not an argument
            plan.append((spec, spec.validate({k: v for k, v in step.args.items() if k != "reason"})))
        except pydantic.ValidationError as exc:
            msgs = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
            names = ", ".join(spec.model.model_fields)
            errors.append({"step": i, "tool": step.tool, "error": "; ".join(msgs), "parameters": names})
    return plan, errors


def run_plan(s: Session, plan: list[tuple[ToolSpec, dict[str, Any]]], stop_on_error: bool) -> dict:
    results: list[dict] = []
    failed = 0
    try:
        s.app.RefreshDisplay = False
    except Exception:  # noqa: BLE001
        pass
    try:
        for i, (spec, kwargs) in enumerate(plan, start=1):
            try:
                r = spec.fn(s, **kwargs)
                if isinstance(r, Image):
                    r = {"image": "captured (images are not returned inside a batch)"}
                entry = {"step": i, "tool": spec.name, "ok": True, "result": r}
                if isinstance(r, dict) and r.get("verified") is False:
                    entry["ok_but_unverified"] = True
                results.append(entry)
            except CatiaMcpError as exc:
                failed += 1
                results.append({"step": i, "tool": spec.name, "ok": False, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                failed += 1
                results.append({"step": i, "tool": spec.name, "ok": False, "error": describe_exception(exc)})
            if failed and stop_on_error:
                break
    finally:
        try:
            s.app.RefreshDisplay = True
        except Exception:  # noqa: BLE001
            pass
    return {
        "ok": failed == 0 and len(results) == len(plan),
        "executed": len(results),
        "planned": len(plan),
        "failed": failed,
        "results": results,
    }


@tool("batch", tier="write")
def catia_batch(
    s: Session,
    steps: Annotated[
        list[Step],
        Field(
            min_length=1,
            max_length=500,
            description='Ordered steps: [{"tool": "catia_create_sketch", "args": {...}}, '
            '{"tool": "catia_pad", "args": {...}}]',
        ),
    ],
    dry_run: Annotated[bool, Field(description="Only validate the steps.")] = False,
    stop_on_error: bool = True,
) -> dict:
    """Run several tools in one call. Every step is validated against its tool schema first;
    if any step is invalid nothing is executed. Steps may call tools hidden by CATIA_MCP_TOOLSETS.
    """
    plan, errors = validate_steps(s.cfg, steps)
    if errors:
        return {"ok": False, "executed": 0, "validation_errors": errors}
    if dry_run:
        return {"ok": True, "dry_run": True, "validated_steps": len(plan)}
    return run_plan(s, plan, stop_on_error)
