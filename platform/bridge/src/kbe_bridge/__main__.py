"""kbe-bridge run | mcp | fake-mcp | init-config"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from .config import TEMPLATE, BridgeConfig, default_config_path


def utf8_console() -> None:
    """Chinese text the same on every PC, whatever its code page: the console shows UTF-8, Python writes UTF-8."""
    if sys.platform == "win32":  # pragma: no cover - Windows console
        import ctypes

        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def log_dir() -> Path | None:
    """logs\\ in the folder the bridge is installed in (next to kbe-bridge.cmd); none when run from source."""
    from .selfupdate import home

    root = home() or (Path(sys.executable).resolve().parent.parent if getattr(sys, "frozen", False) else None)
    return root / "logs" if root else None


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        prog="kbe-bridge", description="Connect local CATIA (catia-mcp) or Teamcenter (teamcenter-mcp) to the KBE platform"
    )
    sub = ap.add_subparsers(dest="cmd")
    run = sub.add_parser("run", help="connect to the platform (default)")
    run.add_argument("--config", type=Path)
    run.add_argument("--log-level", default="INFO")
    sub.add_parser("mcp", help="(internal) run catia-mcp on stdio")
    sub.add_parser("fake-mcp", help="(internal) run the CATIA simulator on stdio")
    gi = sub.add_parser("gen-interop", help="(Windows) generate CATIA interop assemblies with TlbImp")
    gi.add_argument("--catia", required=True, help=r"e.g. C:\Program Files\Dassault Systemes\B34\win_b64")
    gi.add_argument("--out", required=True, help="output folder, then set dotnet_interop_dir to it")
    gi.add_argument("--tlbimp", help="path to TlbImp.exe (default: search the Windows SDK)")
    doc = sub.add_parser("doctor", help="show what this PC can do (compilers, interop, catia-mcp, CATIA)")
    doc.add_argument("--config", type=Path)
    init = sub.add_parser("init-config", help="write a config template")
    init.add_argument("--path", type=Path, default=default_config_path())
    args = ap.parse_args(argv or ["run"])

    if args.cmd == "mcp":
        package = os.environ.get("KBE_MCP_PACKAGE")
        if package:  # compiled catia-mcp pushed by the platform (packages.py)
            sys.path.insert(0, package)
        try:
            from catia_mcp.server import run as run_catia_mcp
        except ImportError as exc:
            sys.exit(f"catia-mcp is not installed ({exc}); waiting for the platform to push a package")

        run_catia_mcp("stdio")
        return
    if args.cmd == "fake-mcp":
        from .fake_mcp import main as fake_main

        fake_main()
        return
    if args.cmd == "gen-interop":
        from .builder import gen_interop

        made = asyncio.run(gen_interop(args.catia, args.out, args.tlbimp))
        print(f"generated {len(made)} interop assemblies in {args.out}: {', '.join(made)}")
        return
    if args.cmd == "doctor":
        import json

        from .builder import discover
        from .diagnose import catia_attach, process_info
        from .javabuild import discover_java

        cfg = BridgeConfig.load(args.config)
        tc = discover(cfg.dotnet_compiler, cfg.dotnet_interop_dir, fake=cfg.fake_catia)
        try:
            import catia_mcp  # noqa: F401

            catia = "installed"
        except ImportError:
            catia = "missing (pip install catia-mcp)"
        print(
            json.dumps(
                {
                    "config": str(args.config or default_config_path()),
                    "workdir": str(cfg.workdir),
                    "packages_dir": str(cfg.packages_dir),
                    "process": process_info(),
                    "catia": catia_attach(),
                    "catia_mcp": catia,
                    "dotnet": tc.capabilities(),
                    "csc": tc.csc,
                    "vbc": tc.vbc,
                    "stack": cfg.stack,
                    "java": discover_java(cfg.javac, cfg.soa_libs_dir(), cfg.java_release).capabilities(),
                    "mcp_command": cfg.mcp_cmd(),
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        return
    if args.cmd == "init-config":
        if args.path.exists():
            sys.exit(f"{args.path} already exists")
        args.path.parent.mkdir(parents=True, exist_ok=True)
        args.path.write_text(TEMPLATE, encoding="utf-8")
        print(f"written {args.path}")
        return

    cfg = BridgeConfig.load(getattr(args, "config", None))
    utf8_console()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if cfg.log_file:
        handlers.append(logging.FileHandler(cfg.log_file, encoding="utf-8"))
    elif folder := log_dir():  # the installed bridge: <install folder>\logs, one file per day, 30 days kept
        folder.mkdir(parents=True, exist_ok=True)
        handlers.append(TimedRotatingFileHandler(folder / "kbe-bridge.log", when="midnight", backupCount=30, encoding="utf-8"))
    logging.basicConfig(
        level=getattr(args, "log_level", "INFO").upper(),
        handlers=handlers,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not cfg.token:
        sys.exit("no token configured: create one in the platform (执行节点) and put it into the config")
    from .relay import Bridge, Rejected
    from .selfupdate import RESTART_CODE, UpdateRestart

    try:
        asyncio.run(Bridge(cfg).run_forever())
    except Rejected:
        sys.exit(2)
    except UpdateRestart:
        sys.exit(RESTART_CODE)  # kbe-bridge.cmd installs the staged version and starts it
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
