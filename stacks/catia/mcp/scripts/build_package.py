"""Build a catia-mcp package for the KBE platform: compiled with Nuitka, so designer PCs get no source code.

    python scripts/build_package.py --version 1.4.0

Run it on Windows with the same Python version (major.minor, 64-bit) as kbe-bridge.exe, and with a C compiler
Nuitka can use (Visual Studio Build Tools). The result, ``dist/catia-mcp-<version>-<tag>.zip``, holds the
compiled module and ``manifest.json`` (version, Python tag, tools, file hashes). Upload it on the platform's
"执行节点" page and publish: connected bridges install it when CATIA is idle and restart catia-mcp, without
restarting the platform or the bridge.

``--source-for-testing`` packs the .py sources instead (no compiler needed). It is for tests and demos only:
the package then contains readable source code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "catia_mcp"

# Run in a fresh interpreter with only the build output in front of sys.path, so the installed / source
# catia_mcp cannot be picked up by mistake.
INSPECT = """
import json, sys
sys.path.insert(0, sys.argv[1])
import catia_mcp
from catia_mcp.registry import load_all
compiled = hasattr(catia_mcp, "__compiled__")
tools = [
    {"name": s.name, "group": s.group, "tier": s.tier, "description": s.description.splitlines()[0]}
    for s in sorted(load_all().values(), key=lambda s: s.name)
]
print(json.dumps({"compiled": compiled, "version": catia_mcp.__version__, "tools": tools}))
"""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def compile_package(out: Path) -> str:
    cmd = [
        sys.executable,
        "-m",
        "nuitka",
        "--mode=package",
        str(SRC),
        f"--output-dir={out}",
        "--no-pyi-file",
        "--remove-output",
        "--assume-yes-for-downloads",
    ]
    print(" ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)
    built = [p for p in out.iterdir() if p.name.startswith("catia_mcp.") and p.suffix in (".pyd", ".so")]
    if len(built) != 1:
        raise SystemExit(f"expected one compiled catia_mcp module in {out}, found {[p.name for p in built]}")
    return built[0].name[len("catia_mcp") :]  # e.g. .cp313-win_amd64.pyd


def copy_sources(out: Path) -> str:
    shutil.copytree(SRC, out / "catia_mcp", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return "source"


def build(version: str, source: bool, dist: Path) -> Path:
    # a fresh folder each time: a scanner or a build that is still running can hold files of an earlier one
    (ROOT / "build").mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="package-", dir=ROOT / "build"))
    try:
        return _build(version, source, dist, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _build(version: str, source: bool, dist: Path, work: Path) -> Path:
    tag = copy_sources(work) if source else compile_package(work)
    probe = subprocess.run(
        [sys.executable, "-c", INSPECT, str(work)], check=True, capture_output=True, text=True, encoding="utf-8"
    )
    info = json.loads(probe.stdout.strip().splitlines()[-1])
    if info["compiled"] == source:
        raise SystemExit("the build output was not the module that got imported; check sys.path / PYTHONPATH")
    files = {p.relative_to(work).as_posix(): sha256(p) for p in sorted(work.rglob("*")) if p.is_file()}
    manifest = {
        "format": 1,
        "name": "catia-mcp",
        "version": version,
        "module_version": info["version"],
        "ext_suffix": tag,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "platform": sysconfig.get_platform(),
        "compiled": not source,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "tools": info["tools"],
        "files": files,
    }
    dist.mkdir(parents=True, exist_ok=True)
    label = "source" if source else tag.strip(".").rsplit(".", 1)[0]
    target = dist / f"catia-mcp-{version}-{label}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for name in files:
            z.write(work / name, f"files/{name}")
    print(f"{target}  ({len(info['tools'])} tools, {'source' if source else 'compiled'})")
    return target


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", required=True, help="package version shown on the platform, e.g. 1.4.0")
    ap.add_argument("--dist", type=Path, default=ROOT / "dist")
    ap.add_argument("--source-for-testing", action="store_true", help="pack .py sources (tests / demos only)")
    args = ap.parse_args()
    build(args.version, args.source_for_testing, args.dist)


if __name__ == "__main__":
    main()
