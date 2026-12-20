"""Importing this package registers every tool in ``catia_mcp.registry.REGISTRY``."""

from . import (  # noqa: F401
    assembly,
    batch,
    documents,
    drawing,
    export_view,
    fixture_ops,
    frame,
    gsd,
    gsd_toolbars,
    kinematics,
    macro,
    measure,
    parameters,
    part_design,
    properties,
    session_tools,
    sketch,
    support,
)
