"""The platform's public interface for the pipeline: kbe_pipeline imports only this module from kbe_platform.

Everything else in kbe_platform is internal. Before changing a name or a signature listed here, tell the owner of
``pipeline/``. The other direction (what the platform calls in the pipeline) is plugin.py.
"""

from __future__ import annotations

from .activity import client_ip
from .api.deps import current_user, get_session, get_svc, is_admin, require_admin
from .api.mcp_packages import add_package, rollout
from .nodes.builds import base_version, compiler_available, source_dir
from .nodes.catalog import GROUP_LABELS, ToolCatalog, describe, group_of, tier_of
from .nodes.catalog import load as load_catalog
from .nodes.hub import NodeConnection, NodeError
from .nodes.mcp_client import McpClient, McpError, ToolCallError
from .nodes.packages import PackageInvalid, read_manifest
from .nodes.updates import bump_epoch
from .plugin import ManualRunError, Plugin
from .services import Services, clip_event

__all__ = [
    "GROUP_LABELS",
    "ManualRunError",
    "McpClient",
    "McpError",
    "NodeConnection",
    "NodeError",
    "PackageInvalid",
    "Plugin",
    "Services",
    "ToolCallError",
    "ToolCatalog",
    "add_package",
    "base_version",
    "bump_epoch",
    "client_ip",
    "clip_event",
    "compiler_available",
    "current_user",
    "describe",
    "get_session",
    "get_svc",
    "group_of",
    "is_admin",
    "load_catalog",
    "read_manifest",
    "require_admin",
    "rollout",
    "source_dir",
    "tier_of",
]
