"""Module boundaries of the repository (docs/ARCHITECTURE_SPLIT.md): who may import whom.

platform (kbe_platform)   never imports a stack package or catia-mcp; it finds the stacks through entry points
stacks (kbe_stack_*)      import only kbe_platform.sdk from the platform
catia-mcp, KBE Bridge     never import the platform or a stack package
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
PLATFORM = REPO / "kbe-platform" / "server" / "src" / "kbe_platform"
BRIDGE = REPO / "kbe-platform" / "bridge" / "src" / "kbe_bridge"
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


def test_platform_does_not_import_stacks_or_catia_mcp():
    assert offending(PLATFORM, lambda m: m.startswith("kbe_stack_") or under(m, "catia_mcp")) == []


@pytest.mark.parametrize("pkg", STACK_PACKAGES, ids=lambda p: p.name)
def test_stacks_use_only_the_sdk(pkg: Path):
    bad = offending(
        pkg, lambda m: (under(m, "kbe_platform") and not under(m, "kbe_platform.sdk")) or under(m, "kbe_bridge", "catia_mcp")
    )
    assert bad == []


def test_catia_mcp_and_bridge_do_not_import_the_platform():
    for root in (CATIA_MCP, BRIDGE):
        assert offending(root, lambda m: under(m, "kbe_platform") or m.startswith("kbe_stack_")) == []
