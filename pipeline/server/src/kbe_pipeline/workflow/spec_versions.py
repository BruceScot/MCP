"""Versions of a task's requirement spec (``context.spec_versions``).

The spec is the basis of everything after it, and it changes: generated, regenerated from the designer's comment,
edited or revised from the discussion while it waits for confirmation. Each change that gives a different spec is
kept with its source, author and time, so the task page shows which version the work followed and what changed.
Task 15: the discussion's conclusion never reached the spec (it was confirmed unchanged), and nothing showed that.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

SOURCES = {
    "generate": "模型生成",
    "regenerate": "按意见重新生成",
    "edit": "设计师修改",
    "revise": "按讨论修订",
    "skip": "跳过规格阶段（按需求原文）",
    "earlier": "之前的规格",
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def with_version(context: dict[str, Any], spec: dict[str, Any], source: str, by: str = "", note: str = "") -> dict[str, Any]:
    """``context`` with ``spec`` as the current spec, plus a new version when it differs from the latest one."""
    versions = list(context.get("spec_versions") or [])
    if not versions and context.get("spec") and context["spec"] != spec:  # a task from before spec versions
        versions.append({"version": 1, "source": "earlier", "by": "", "note": "", "created_at": None, "spec": context["spec"]})
    if not versions or versions[-1]["spec"] != spec:
        versions.append(
            {
                "version": len(versions) + 1,
                "source": source,
                "by": by,
                "note": note.strip()[:1000],
                "created_at": _now(),
                "spec": spec,
            }
        )
    return context | {"spec": spec, "spec_versions": versions}


def latest_at(context: dict[str, Any]) -> str:
    """When the current spec version was made ('' when unknown)."""
    versions = context.get("spec_versions") or []
    return (versions[-1].get("created_at") or "") if versions else ""


def unapplied_discussion(context: dict[str, Any]) -> list[dict[str, Any]]:
    """Designer messages in the spec discussion after the current spec version: what may not be in the spec yet."""
    since = latest_at(context)
    return [
        m
        for m in context.get("task_chat") or []
        if m.get("stage") == "spec_review" and m.get("role") == "user" and not m.get("applied") and (m.get("at") or "") >= since
    ]
