"""The version the server reports and builds into packages is the one pyproject.toml declares."""

import re
from pathlib import Path

import catia_mcp


def test_package_version_matches_pyproject():
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8-sig")
    assert catia_mcp.__version__ == re.search(r'^version = "([^"]+)"', text, re.M).group(1)
