"""Runtime configuration, read from environment variables (see README)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

TIERS = ("read", "write", "macro", "dangerous")

ALL_TOOLSETS = (
    "session",
    "documents",
    "sketch",
    "part",
    "gsd",
    "assembly",
    "measure",
    "parameters",
    "properties",
    "export",
    "view",
    "drawing",
    "batch",
    "script",
)
# Always exposed regardless of CATIA_MCP_TOOLSETS.
CORE_TOOLSETS = ("session", "documents", "batch")


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    v = os.environ.get(name)
    return float(v) if v not in (None, "") else default


@dataclass
class Config:
    safety: str = "write"
    toolsets: tuple[str, ...] = ALL_TOOLSETS
    workdir: Path | None = None
    start_catia: bool = True
    offline: bool = False
    busy_timeout: float = 60.0
    call_timeout: float = 600.0
    hide_dialogs: bool = True
    volume_scale: float = 1e9  # Measurable.Volume (m^3) -> mm^3
    area_scale: float = 1e6  # Measurable.Area (m^2) -> mm^2
    topo_tolerance: float = 0.05  # mm, for edge@/face@ proximity tokens
    log_level: str = "INFO"
    log_file: str | None = None
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> Config:
        safety = os.environ.get("CATIA_MCP_SAFETY", "write").strip().lower()
        if safety not in TIERS:
            raise ValueError(f"CATIA_MCP_SAFETY must be one of {TIERS}, got {safety!r}")
        raw_sets = os.environ.get("CATIA_MCP_TOOLSETS", "all").strip().lower()
        if raw_sets in ("", "all"):
            toolsets = ALL_TOOLSETS
        else:
            wanted = {t.strip() for t in raw_sets.split(",") if t.strip()}
            unknown = wanted - set(ALL_TOOLSETS)
            if unknown:
                raise ValueError(f"Unknown toolsets {sorted(unknown)}; valid: {ALL_TOOLSETS}")
            toolsets = tuple(t for t in ALL_TOOLSETS if t in wanted or t in CORE_TOOLSETS)
        workdir = os.environ.get("CATIA_MCP_WORKDIR")
        return cls(
            safety=safety,
            toolsets=toolsets,
            workdir=Path(workdir).resolve() if workdir else None,
            start_catia=_bool("CATIA_MCP_START_CATIA", True),
            offline=_bool("CATIA_MCP_OFFLINE", False),
            busy_timeout=_float("CATIA_MCP_BUSY_TIMEOUT", 60.0),
            call_timeout=_float("CATIA_MCP_CALL_TIMEOUT", 600.0),
            hide_dialogs=_bool("CATIA_MCP_HIDE_DIALOGS", True),
            volume_scale=_float("CATIA_MCP_VOLUME_SCALE", 1e9),
            area_scale=_float("CATIA_MCP_AREA_SCALE", 1e6),
            topo_tolerance=_float("CATIA_MCP_TOPO_TOL", 0.05),
            log_level=os.environ.get("CATIA_MCP_LOG_LEVEL", "INFO").upper(),
            log_file=os.environ.get("CATIA_MCP_LOG_FILE") or None,
        )

    def tier_allows(self, tier: str) -> bool:
        return TIERS.index(tier) <= TIERS.index(self.safety)
