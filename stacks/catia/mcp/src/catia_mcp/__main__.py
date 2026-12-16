"""Entry point: ``python -m catia_mcp [--transport stdio|streamable-http]``."""

from __future__ import annotations

import argparse


def main() -> None:
    ap = argparse.ArgumentParser(prog="catia-mcp", description="MCP server for CATIA V5")
    ap.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    ap.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default: localhost only)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--list-tools", action="store_true", help="print the exposed tools and exit")
    args = ap.parse_args()
    if args.list_tools:
        from .config import Config
        from .server import exposed_specs

        cfg = Config.from_env()
        for spec in exposed_specs(cfg):
            first = spec.description.splitlines()[0]
            print(f"{spec.name:34} [{spec.group}/{spec.tier}] {first}")
        return
    from .server import run

    run(args.transport, args.host, args.port)


if __name__ == "__main__":
    main()
