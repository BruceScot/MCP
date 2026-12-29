"""Module boundaries of the repository (docs/ARCHITECTURE_SPLIT.md): who may import whom.

shared   (kbe_shared)     imports neither the platform nor the pipeline
platform (kbe_platform)   never imports the pipeline; it loads it through an entry point (plugin.py)
pipeline (kbe_pipeline)   imports only kbe_platform.interface from the platform
stacks   (kbe_stack_*)    import only kbe_shared.sdk; nobody imports a stack package or catia-mcp, the stacks are found
                          through entry points
catia-mcp, KBE Bridge     never import any of the above (they run on the designers' PCs)
The pages follow the same rule: platform/web imports the pipeline's pages only in src/plugins.ts.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SHARED = REPO / "shared" / "server" / "src" / "kbe_shared"
PLATFORM = REPO / "platform" / "server" / "src" / "kbe_platform"
PIPELINE = REPO / "pipeline" / "server" / "src" / "kbe_pipeline"
BRIDGE = REPO / "platform" / "bridge" / "src" / "kbe_bridge"
CATIA_MCP = REPO / "stacks" / "catia" / "mcp" / "src" / "catia_mcp"
STACK_PACKAGES = sorted(REPO.glob("stacks/*/stack/src/kbe_stack_*"))


def imports(root: Path) -> list[tuple[str, str]]:
    """(file, imported module) for every absolute import under root; the stacks' assets (code for the designer
    PCs) are not part of the package's own code."""
    found = []
    for f in sorted(root.rglob("*.py")):
        if "assets" in f.relative_to(root).parts:
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"), str(f))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            found += [(str(f.relative_to(REPO)), n) for n in names]
    return found


def offending(root: Path, forbidden) -> list[str]:
    return [f"{f}: import {m}" for f, m in imports(root) if forbidden(m)]


def under(m: str, *pkgs: str) -> bool:
    return any(m == p or m.startswith(p + ".") for p in pkgs)


def test_stack_packages_exist():
    assert {p.name for p in STACK_PACKAGES} >= {"kbe_stack_catia", "kbe_stack_teamcenter"}


def outside(m: str) -> bool:
    """Never imported by the server packages."""
    return m.startswith("kbe_stack_") or under(m, "catia_mcp")


def test_packages_exist():
    for root in (SHARED, PLATFORM, PIPELINE, BRIDGE, CATIA_MCP):
        assert imports(root), root


def test_shared_imports_neither_platform_nor_pipeline():
    assert offending(SHARED, lambda m: outside(m) or under(m, "kbe_platform", "kbe_pipeline")) == []


def test_platform_does_not_import_the_pipeline():
    assert offending(PLATFORM, lambda m: outside(m) or under(m, "kbe_pipeline")) == []


def test_pipeline_uses_only_the_platform_interface():
    bad = offending(PIPELINE, lambda m: outside(m) or (under(m, "kbe_platform") and m != "kbe_platform.interface"))
    assert bad == []


@pytest.mark.parametrize("pkg", STACK_PACKAGES, ids=lambda p: p.name)
def test_stacks_use_only_the_sdk(pkg: Path):
    bad = offending(
        pkg,
        lambda m: (
            under(m, "kbe_platform", "kbe_pipeline", "kbe_bridge", "catia_mcp")
            or (under(m, "kbe_shared") and m != "kbe_shared.sdk")
        ),
    )
    assert bad == []


def test_catia_mcp_and_bridge_do_not_import_the_server():
    for root in (CATIA_MCP, BRIDGE):
        bad = offending(root, lambda m: under(m, "kbe_shared", "kbe_platform", "kbe_pipeline") or m.startswith("kbe_stack_"))
        assert bad == []


def web_imports(root: Path) -> list[tuple[str, str]]:
    found = []
    for f in sorted([*root.rglob("*.ts"), *root.rglob("*.vue")]):
        for m in re.findall(r"""(?:from\s+|import\(\s*|import\s+)["']([^"']+)["']""", f.read_text(encoding="utf-8")):
            found.append((f.relative_to(REPO).as_posix(), m))
    return found


def test_web_pages_follow_the_same_rule():
    platform = web_imports(REPO / "platform" / "web" / "src")
    pipeline = web_imports(REPO / "pipeline" / "web")
    shared = web_imports(REPO / "shared" / "web")
    assert platform and pipeline and shared
    assert [x for x in platform if x[1].startswith("@pipeline") and x[0] != "platform/web/src/plugins.ts"] == []
    assert [x for x in pipeline if x[1].startswith("@platform")] == []
    assert [x for x in shared if x[1].startswith(("@platform", "@pipeline"))] == []
    # a relative path must not leave its own folder: use @shared
    assert [x for x in [*platform, *pipeline, *shared] if re.match(r"(\.\./)+(platform|pipeline|shared)/", x[1])] == []
