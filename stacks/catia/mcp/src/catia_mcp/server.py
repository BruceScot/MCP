"""MCP server assembly: registry -> MCP tools, all executed on the CATIA apartment."""

from __future__ import annotations

import functools
import logging
import os
import sys
from collections.abc import Callable
from typing import Any

from . import __version__
from .compat import SDK_MAJOR, Server, ToolAnnotations, ToolError
from .config import Config
from .core import popups
from .core.com import Apartment, describe_exception
from .core.errors import CatiaMcpError
from .core.session import RetryPolicy, Session
from .registry import ToolSpec, load_all

log = logging.getLogger("catia_mcp")

INSTRUCTIONS = """\
CATIA V5 automation server (COM). Units: millimetres and degrees. Work method:

1. catia_status first (connects, shows the CATIA release and open documents).
2. Model in small verified steps: sketch -> feature -> read the result. Every
   solid feature reports volume_mm3 before/after and `verified`; if verified is
   false, read the warning and fix the cause before continuing.
3. Give every feature a meaningful `name`; later tools refer to objects by name.
4. Designate geometry with tokens, never guessed BRep names: 'xy'|'yz'|'zx',
   a tree name ('Pad.1'), 'face@X,Y,Z' / 'edge@X,Y,Z' (a point ON the face/edge),
   or 'edge#N' / 'face#N' from catia_list_edges / catia_list_faces.
5. For a known sequence use catia_batch: all steps are validated before CATIA is
   touched, then executed in one round trip.
6. Sketch coordinates are the sketch's local H/V axes. On 'xy' they are X/Y.
7. If calls fail with 'CATIA rejected calls', a dialog is open in CATIA. Results and
   errors carry the text of CATIA's message boxes ('catia_dialogs'); read them with
   catia_read_dialogs, and close them with close=true once the user has seen them.
"""


def _with_dialogs(message: str) -> str:
    boxes = popups.read()
    return f"{message}\n{popups.note(boxes)}" if boxes else message


def _make_handler(spec: ToolSpec, apartment: Apartment, cfg: Config) -> Callable[..., Any]:
    fn = spec.fn

    def run(**kwargs: Any) -> Any:
        try:
            if not spec.com:
                # catia_run_program: the program attaches to CATIA itself, so the apartment stays free and the
                # program can ask the platform to use other tools on this CATIA while it runs (KBE runtime AI)
                return fn(Session(None, cfg, RetryPolicy(cfg.busy_timeout)), **kwargs)
            # a tool with its own time limit waits that long
            limit = kwargs.get("timeout_s")
            wait = float(limit) + 60 if isinstance(limit, (int, float)) and limit > 0 else None
            # a message box CATIA opened during the call is reported with the result (or the error)
            return popups.attach(apartment.call(lambda s: fn(s, **kwargs), timeout=wait))
        except ToolError:
            raise
        except CatiaMcpError as exc:
            log.info("%s: %s", spec.name, exc)
            raise ToolError(_with_dialogs(str(exc))) from exc
        except Exception as exc:  # noqa: BLE001 - report COM details to the model
            log.exception("%s crashed", spec.name)
            raise ToolError(_with_dialogs(f"{spec.name} failed: {describe_exception(exc)}")) from exc

    async def handler(**kwargs: Any) -> Any:
        # in a worker thread: a long tool (a running program) must not block other requests (mcp 1.x runs plain
        # functions on the event loop)
        import anyio.to_thread

        return await anyio.to_thread.run_sync(functools.partial(run, **kwargs))

    sig = spec.public_signature
    handler.__name__ = spec.name
    handler.__qualname__ = spec.name
    handler.__doc__ = spec.description
    handler.__signature__ = sig  # type: ignore[attr-defined]
    handler.__annotations__ = {p.name: p.annotation for p in sig.parameters.values()}
    if sig.return_annotation is not sig.empty:
        handler.__annotations__["return"] = sig.return_annotation
    return handler


def exposed_specs(cfg: Config) -> list[ToolSpec]:
    return [spec for spec in load_all().values() if spec.group in cfg.toolsets and cfg.tier_allows(spec.tier)]


def build_server(cfg: Config, apartment: Apartment | None = None) -> tuple[Any, Apartment]:
    apartment = apartment or Apartment(lambda: Session.connect(cfg), call_timeout=cfg.call_timeout)
    # Tools reach the config / apartment through the session; batch needs the cfg too.
    server = Server(name="catia-mcp", instructions=INSTRUCTIONS)
    for spec in exposed_specs(cfg):
        kwargs: dict[str, Any] = dict(
            name=spec.name,
            description=spec.description,
            annotations=ToolAnnotations(
                title=spec.name.removeprefix("catia_").replace("_", " "),
                readOnlyHint=spec.tier == "read",
                destructiveHint=spec.destructive,
                openWorldHint=False,
            ),
        )
        # Clients (the KBE assistant) group tools by these; older SDKs without `meta` just omit them.
        meta = {"catia-mcp/group": spec.group, "catia-mcp/tier": spec.tier}
        try:
            server.add_tool(_make_handler(spec, apartment, cfg), meta=meta, **kwargs)
        except TypeError:
            server.add_tool(_make_handler(spec, apartment, cfg), **kwargs)
    return server, apartment


def setup_logging(cfg: Config) -> None:
    # stdout belongs to the MCP stdio transport: log to stderr / file only.
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if cfg.log_file:
        handlers.append(logging.FileHandler(cfg.log_file, encoding="utf-8"))
    logging.basicConfig(
        level=cfg.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def run(transport: str = "stdio", host: str = "127.0.0.1", port: int = 8000) -> None:
    cfg = Config.from_env()
    setup_logging(cfg)
    server, apartment = build_server(cfg)
    # a package installed by the KBE Bridge: its version (e.g. 0.1.34) is the one the platform shows; the source
    # version stays as written in __init__.py (designer 12-25: "0.1.3" after installing 0.1.34 looked wrong)
    package = os.environ.get("KBE_MCP_PACKAGE_VERSION")
    log.info(
        "catia-mcp %s (mcp SDK %s) safety=%s toolsets=%s tools=%d",
        f"{package} (source {__version__})" if package else __version__,
        SDK_MAJOR,
        cfg.safety,
        ",".join(cfg.toolsets),
        len(exposed_specs(cfg)),
    )
    try:
        if transport == "stdio":
            server.run("stdio")
        elif SDK_MAJOR >= 2:
            server.run("streamable-http", host=host, port=port)
        else:
            server.settings.host = host
            server.settings.port = port
            server.run("streamable-http")
    finally:
        apartment.shutdown()
