"""Export to neutral formats, viewing and screenshots."""

from __future__ import annotations

import math
import os
import tempfile
from typing import Annotated, Literal, Optional

from pydantic import BeforeValidator, Field

from ..compat import Image
from ..core import enums
from ..core.errors import SafetyError
from ..core.session import Session
from ..registry import tool
from ._types import DocName


@tool("export", tier="write")
def catia_export(
    s: Session,
    path: Annotated[str, Field(description="Absolute output path; extension is set from the format.")],
    format: Annotated[
        Literal["step", "iges", "stl", "3dxml", "cgr", "vrml", "pdf", "dxf", "dwg"],
        Field(description="step/iges/stl/3dxml/cgr/vrml for parts & products; pdf/dxf/dwg for drawings."),
    ] = "step",
    document: DocName = None,
    overwrite: bool = False,
) -> dict:
    """Export a document to a neutral format with CATIA's own translator (Document.ExportData)."""
    doc = s.find_document(document) if document else s.active_document()
    kind = s.doc_kind(doc)
    ext = enums.EXPORT_FORMATS[format]
    if ext in ("pdf", "dxf", "dwg") and kind != "drawing":
        raise SafetyError(f"{format} export is for drawings; {doc.Name} is a {kind}.")
    if ext not in ("pdf", "dxf", "dwg") and kind == "drawing":
        raise SafetyError(f"Drawings export to pdf/dxf/dwg, not {format}.")
    root, cur = os.path.splitext(path)
    target = path if cur.lower().lstrip(".") == ext else root + "." + ext
    p = s.check_path(target, for_write=True, overwrite=overwrite)
    if p.exists():
        p.unlink()  # CATIA would otherwise show an overwrite dialog
    doc.ExportData(str(p), ext)
    if not p.exists():
        return {
            "ok": False,
            "path": str(p),
            "warning": "CATIA reported success but no file was written "
            "(translator licence missing or format unavailable?).",
        }
    return {"ok": True, "path": str(p), "bytes": p.stat().st_size, "format": format}


def _norm(v: tuple[float, float, float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


# View name -> (sight direction, up direction). Sight = direction the camera looks along.
_VIEWS = {
    "iso": ((-1.0, -1.0, -1.0), (-1 / 3, -1 / 3, 2 / 3)),
    "+x": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "-x": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "+y": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "-y": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "+z": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "-z": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
}
# names models use for the same views ('isometric' was rejected and the screenshot looked failed to the user)
_VIEW_ALIASES = {
    "isometric": "iso",
    "isometry": "iso",
    "axonometric": "iso",
    "等轴测": "iso",
    "轴测": "iso",
    "top": "-z",
}
_VIEW_ALIASES |= {"bottom": "+z", "俯视": "-z", "仰视": "+z"}


def _view_alias(v: object) -> object:
    return _VIEW_ALIASES.get(v.strip().lower(), v.strip().lower()) if isinstance(v, str) else v


ViewName = Annotated[
    Literal["iso", "+x", "-x", "+y", "-y", "+z", "-z"],
    BeforeValidator(_view_alias),
    Field(description="Camera looking direction: 'iso', or along an axis ('-z' = looking down from above)."),
]


def _set_view(s: Session, view: str) -> None:
    viewer = s.app.ActiveWindow.ActiveViewer
    sight, up = _VIEWS[view]
    vp = viewer.Viewpoint3D
    vp.PutSightDirection(_norm(sight))
    vp.PutUpDirection(_norm(up))
    viewer.Reframe()
    viewer.Update()


@tool("view", tier="read")
def catia_set_view(s: Session, view: ViewName = "iso") -> dict:
    """Orient the 3D view and fit everything in the window."""
    _set_view(s, view)
    return {"ok": True, "view": view}


@tool("view", tier="write")
def catia_set_visibility(
    s: Session,
    elements: Annotated[
        list[str], Field(min_length=1, description="Tree names of the elements, e.g. ['Point.1', 'Project.3'].")
    ],
    show: Annotated[bool, Field(description="false = hide (CATIA Hide/Show), true = show again.")] = False,
) -> dict:
    """Hide or show elements of the active part (CATIA Hide/Show). Use it for construction elements that are only
    inputs of the result (e.g. the points before a projection), so the user sees the result; nothing is deleted.
    The user's selection in CATIA is cleared."""
    doc, part = s.part_doc()
    objs = [s.find(part, n) for n in elements]
    sel = doc.Selection
    sel.Clear()
    for o in objs:
        sel.Add(o)
    sel.VisProperties.SetShow(0 if show else 1)  # catVisPropertyShowAttr / catVisPropertyNoShowAttr
    sel.Clear()
    return {"ok": True, "shown" if show else "hidden": [str(o.Name) for o in objs]}


@tool("view", tier="read")
def catia_fit_all(s: Session) -> dict:
    """Fit all geometry in the active window."""
    viewer = s.app.ActiveWindow.ActiveViewer
    viewer.Reframe()
    viewer.Update()
    return {"ok": True}


@tool("view", tier="read")
def catia_screenshot(
    s: Session,
    view: Annotated[
        Optional[ViewName], Field(description="Re-orient before capturing. Default: keep the view.")
    ] = None,
    save_to: Annotated[Optional[str], Field(description="Also keep the JPEG at this absolute path.")] = None,
) -> Image:
    """Capture the active CATIA window and return the image, so the result can be checked visually."""
    if view:
        _set_view(s, view)
    viewer = s.app.ActiveWindow.ActiveViewer
    if save_to:
        target = s.check_path(save_to, for_write=True)
        path, keep = str(target), True
    else:
        fd, path = tempfile.mkstemp(suffix=".jpg", prefix="catia_mcp_")
        os.close(fd)
        os.unlink(path)
        keep = False
    try:
        viewer.CaptureToFile(enums.CAPTURE_JPEG, path)
        with open(path, "rb") as fh:
            data = fh.read()
    finally:
        if not keep and os.path.exists(path):
            os.unlink(path)
    return Image(data=data, format="jpeg")
