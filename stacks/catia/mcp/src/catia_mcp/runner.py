"""catia-mcp-run: execute a JSON plan without an AI client (repeatable jobs, CI on a CATIA box).

    catia-mcp-run plan.json --dry-run   # validate only, CATIA not needed
    catia-mcp-run plan.json             # execute; exit code 1 if any step failed

A plan is {"steps": [{"tool": "...", "args": {...}}, ...]} or just the list.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Config
from .core.com import Apartment
from .core.session import Session
from .registry import load_all
from .server import setup_logging
from .tools.batch import Step, run_plan, validate_steps


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="catia-mcp-run")
    ap.add_argument("plan", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-going", action="store_true", help="continue after a failed step")
    args = ap.parse_args(argv)

    cfg = Config.from_env()
    setup_logging(cfg)
    load_all()
    data = json.loads(args.plan.read_text(encoding="utf-8"))
    raw_steps = data["steps"] if isinstance(data, dict) else data
    steps = [Step.model_validate(x) for x in raw_steps]
    plan, errors = validate_steps(cfg, steps)
    if errors:
        print(json.dumps({"ok": False, "validation_errors": errors}, indent=2, ensure_ascii=False))
        return 2
    if args.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "validated_steps": len(plan)}, indent=2))
        return 0
    apartment = Apartment(lambda: Session.connect(cfg), call_timeout=cfg.call_timeout)
    try:
        result = apartment.call(lambda s: run_plan(s, plan, stop_on_error=not args.keep_going))
    finally:
        apartment.shutdown()
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
