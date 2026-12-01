"""kbe-bridge run | mcp | fake-mcp | init-config"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from .config import TEMPLATE, BridgeConfig, default_config_path


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="kbe-bridge", description="Connect local CATIA (catia-mcp) to the KBE platform")
    sub = ap.add_subparsers(dest="cmd")
    run = sub.add_parser("run", help="connect to the platform (default)")
    run.add_argument("--config", type=Path)
    run.add_argument("--log-level", default="INFO")
    sub.add_parser("mcp", help="(internal) run catia-mcp on stdio")
    sub.add_parser("fake-mcp", help="(internal) run the CATIA simulator on stdio")
    init = sub.add_parser("init-config", help="write a config template")
    init.add_argument("--path", type=Path, default=default_config_path())
    args = ap.parse_args(argv or ["run"])

    if args.cmd == "mcp":
        from catia_mcp.server import run as run_catia_mcp

        run_catia_mcp("stdio")
        return
    if args.cmd == "fake-mcp":
        from .fake_mcp import main as fake_main

        fake_main()
        return
    if args.cmd == "init-config":
        if args.path.exists():
            sys.exit(f"{args.path} already exists")
        args.path.parent.mkdir(parents=True, exist_ok=True)
        args.path.write_text(TEMPLATE, encoding="utf-8")
        print(f"written {args.path}")
        return

    cfg = BridgeConfig.load(getattr(args, "config", None))
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if cfg.log_file:
        handlers.append(logging.FileHandler(cfg.log_file, encoding="utf-8"))
    logging.basicConfig(
        level=getattr(args, "log_level", "INFO").upper(),
        handlers=handlers,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not cfg.token:
        sys.exit("no token configured: create one in the platform (执行节点) and put it into the config")
    from .relay import Bridge, Rejected

    try:
        asyncio.run(Bridge(cfg).run_forever())
    except Rejected:
        sys.exit(2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
