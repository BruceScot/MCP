"""Roles and permissions: what each role may do, and that nobody else asks for roles (kbe_platform/permissions.py)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from kbe_platform import auth, permissions
from kbe_platform.api.deps import require

REPO = Path(__file__).resolve().parents[3]
PIPELINE = REPO / "pipeline" / "server" / "src" / "kbe_pipeline"
WEB = [REPO / "platform" / "web" / "src", REPO / "pipeline" / "web", REPO / "shared" / "web"]


def sources(root: Path, *suffixes: str):
    files = [f for x in suffixes for f in sorted(root.rglob(f"*{x}"))]
    assert files, root
    return [(f.relative_to(REPO).as_posix(), f.read_text(encoding="utf-8")) for f in files]


def test_what_each_role_may_do():
    assert permissions.of_role("admin") == list(permissions.PERMISSIONS)
    assert permissions.of_role("developer") == ["pipeline.use"]
    assert permissions.of_role("user") == []


def test_the_table_names_only_known_roles():
    for name, (label, roles) in permissions.PERMISSIONS.items():
        assert label and roles <= set(auth.ROLES), name


def test_a_misspelt_permission_fails_at_once():
    with pytest.raises(KeyError):
        require("kb.mange")


def test_names_used_by_the_server_and_the_pages_exist():
    used = set()
    for root in (PIPELINE, REPO / "platform" / "server" / "src" / "kbe_platform"):
        for _, text in sources(root, ".py"):
            used |= set(re.findall(r'''(?:require\(|can\(user, svc, )"([^"]+)"''', text))
    for _, text in sources(PIPELINE, "plugin.py"):
        used |= {n for n in re.findall(r'router, "([^"]*)"\)', text) if n}
    for root in WEB:
        for _, text in sources(root, ".ts", ".vue"):
            used |= set(re.findall(r"""(?:\bcan\(|needs: )["']([^"']+)["']""", text))
    assert used == set(permissions.PERMISSIONS)  # nothing unknown, nothing left over


def test_nobody_asks_for_a_role():
    """The pipeline and the pages must not depend on the roles: only the platform's table does."""
    pattern = re.compile(r"is_admin|require_admin|role_of\(user|user\.roles\b|me\.value\??\.role\b|me\?\.role\b")
    found = [(p, m) for p, text in sources(PIPELINE, ".py") for m in pattern.findall(text)]
    found += [(p, m) for root in WEB for p, text in sources(root, ".ts", ".vue") for m in pattern.findall(text)]
    assert found == []
