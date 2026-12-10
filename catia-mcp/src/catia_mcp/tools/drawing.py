"""Drafting (experimental): sheets, generative views, dimensions, texts and tables.

catia_create_drawing makes independent views in one call. The finer tools build a drawing step by step:
catia_new_drawing -> catia_drawing_add_view (front view) -> projection / section / detail views ->
dimensions, texts, tables. They work on the active CATDrawing; views are named on the active sheet.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core.com import describe_exception
from ..core.errors import DocumentError, FeatureError, ValidationError_
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool

# view -> (H direction, V direction) of the projection plane, in model coordinates
_PLANES = {
    "front_xz": (1, 0, 0, 0, 0, 1),  # looking along +Y
    "top_xy": (1, 0, 0, 0, 1, 0),  # looking along -Z
    "side_yz": (0, 1, 0, 0, 0, 1),  # looking along -X
}
ISO = (-0.7071, 0.7071, 0.0, -0.4082, -0.4082, 0.8165)


@tool("drawing", tier="write")
def catia_create_drawing(
    s: Session,
    source: Annotated[str, Field(description="Open CATPart/CATProduct document name to draw.")],
    views: Annotated[
        list[Literal["front_xz", "top_xy", "side_yz", "iso"]],
        Field(min_length=1, description="Views to create."),
    ] = ["front_xz", "top_xy", "side_yz", "iso"],  # noqa: B006
    scale: Annotated[float, Field(gt=0, description="View scale, e.g. 0.5 for 1:2.")] = 1.0,
    sheet_size: Annotated[Optional[Literal["A0", "A1", "A2", "A3", "A4"]], Field(description="Paper size.")] = None,
) -> dict:
    """Create a CATDrawing with generative views of an open part or product (experimental)."""
    src = s.find_document(source)
    kind = s.doc_kind(src)
    if kind not in ("part", "product"):
        raise DocumentError(f"{source} is a {kind}; choose a part or product.")
    src_product = safe_get(src, "Product")
    drw = s.app.Documents.Add("Drawing")
    sheet = drw.Sheets.ActiveSheet
    if sheet_size:
        sizes = {"A0": 0, "A1": 1, "A2": 2, "A3": 3, "A4": 4}  # CatPaperSize catPaperA0..A4
        sheet.PaperSize = sizes[sheet_size]
    created = []
    positions = [(120, 200), (120, 80), (300, 200), (300, 80)]  # sheet mm, fits A3 landscape
    for i, v in enumerate(views):
        view = sheet.Views.Add(v)
        x, y = positions[i % len(positions)]
        view.X, view.Y = x, y
        view.Scale = scale
        gb = view.GenerativeBehavior
        gb.Document = src_product
        if v == "iso":
            gb.DefineIsometricView(*ISO)
        else:
            gb.DefineFrontView(*_PLANES[v])
        gb.Update()
        created.append(str(view.Name))
    return {"ok": True, "document": str(drw.Name), "views": created, "scale": scale}


PaperSize = Optional[Literal["A0", "A1", "A2", "A3", "A4"]]
_PAPER = {"A0": 0, "A1": 1, "A2": 2, "A3": 3, "A4": 4}  # CatPaperSize
ViewName = Annotated[str, Field(description="View name on the active sheet, e.g. 'Front view'.")]
XY = Annotated[float, Field(description="Sheet coordinate (mm).")]


def _sheet(s: Session) -> tuple[Any, Any]:
    doc = s.active_document()
    if s.doc_kind(doc) != "drawing":
        raise DocumentError(f"{doc.Name} is not a drawing.", hint="Create one with catia_new_drawing or activate it.")
    return doc, doc.Sheets.ActiveSheet


def _view(sheet: Any, name: str) -> Any:
    views = list(iter_collection(sheet.Views))
    for v in views:
        if str(v.Name) == name:
            return v
    raise DocumentError(f"No view {name!r} on the active sheet.", hint=f"Views: {[str(v.Name) for v in views]}")


def _new_view(sheet: Any, name: str, x: float, y: float, scale: Optional[float]) -> Any:
    if any(str(v.Name) == name for v in iter_collection(sheet.Views)):
        raise ValidationError_(f"A view named {name!r} already exists.")
    v = sheet.Views.Add(name)
    v.X, v.Y = x, y
    if scale is not None:
        v.Scale = scale
    return v


def _generate(v: Any, label: str) -> dict:
    try:
        v.GenerativeBehavior.Update()
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"{label} could not be generated: {describe_exception(exc)}") from exc
    return {
        "ok": True,
        "view": str(v.Name),
        "x": safe_get(v, "X"),
        "y": safe_get(v, "Y"),
        "scale": safe_get(v, "Scale"),
    }


@tool("drawing", tier="write")
def catia_new_drawing(s: Session, sheet_size: Annotated[PaperSize, Field(description="Paper size.")] = "A3") -> dict:
    """New empty CATDrawing (one sheet); then add views with catia_drawing_add_view."""
    drw = s.app.Documents.Add("Drawing")
    sheet = drw.Sheets.ActiveSheet
    if sheet_size:
        sheet.PaperSize = _PAPER[sheet_size]
    return {"ok": True, "document": str(drw.Name), "sheet": str(sheet.Name), "sheet_size": sheet_size}


@tool("drawing", tier="write")
def catia_drawing_add_view(
    s: Session,
    source: Annotated[str, Field(description="Open CATPart / CATProduct document to draw.")],
    plane: Annotated[Literal["front_xz", "top_xy", "side_yz", "iso"], Field(description="Projection.")] = "front_xz",
    x: XY = 150.0,
    y: XY = 150.0,
    scale: Annotated[float, Field(gt=0)] = 1.0,
    name: Annotated[str, Field(min_length=1)] = "Front view",
) -> dict:
    """Main (front) view of a part or product on the active sheet; parent of projection / section / detail views."""
    _, sheet = _sheet(s)
    src = s.find_document(source)
    if s.doc_kind(src) not in ("part", "product"):
        raise DocumentError(f"{source} is not a part or product.")
    v = _new_view(sheet, name, x, y, scale)
    gb = v.GenerativeBehavior
    gb.Document = safe_get(src, "Product")
    if plane == "iso":
        gb.DefineIsometricView(*ISO)
    else:
        gb.DefineFrontView(*_PLANES[plane])
    return _generate(v, name)


@tool("drawing", tier="write")
def catia_drawing_projection_view(
    s: Session,
    parent: ViewName,
    direction: Literal["left", "right", "top", "bottom", "rear"],
    x: XY,
    y: XY,
    name: Annotated[Optional[str], Field(description="Default: '<direction> view'.")] = None,
) -> dict:
    """Projection view of a parent view (same scale, aligned with it)."""
    _, sheet = _sheet(s)
    pv = _view(sheet, parent)
    v = _new_view(sheet, name or f"{direction.capitalize()} view", x, y, None)
    gb = v.GenerativeBehavior
    gb.Document = pv.GenerativeBehavior.Document
    gb.DefineProjectionView(pv.GenerativeBehavior, ["left", "right", "top", "bottom", "rear"].index(direction))
    return _generate(v, "Projection view")


@tool("drawing", tier="write")
def catia_drawing_section_view(
    s: Session,
    parent: ViewName,
    profile: Annotated[
        list[float], Field(min_length=4, description="Cutting line in parent view mm: [x1, y1, x2, y2, ...].")
    ],
    x: XY,
    y: XY,
    cut_only: Annotated[bool, Field(description="Section cut (only the cut faces) instead of a section view.")] = False,
    name: Annotated[Optional[str], Field(description="Default: 'Section view'.")] = None,
) -> dict:
    """Section view (or section cut) of a parent view along a cutting polyline."""
    if len(profile) % 2:
        raise ValidationError_("profile needs x, y pairs.")
    _, sheet = _sheet(s)
    pv = _view(sheet, parent)
    v = _new_view(sheet, name or "Section view", x, y, None)
    gb = v.GenerativeBehavior
    gb.Document = pv.GenerativeBehavior.Document
    gb.DefineSectionView(list(profile), "SectionCut" if cut_only else "SectionView", "Offset", 0, pv.GenerativeBehavior)
    return _generate(v, "Section view")


@tool("drawing", tier="write")
def catia_drawing_detail_view(
    s: Session,
    parent: ViewName,
    center_x: Annotated[float, Field(description="Circle centre in the parent view (mm).")],
    center_y: float,
    radius: Annotated[float, Field(gt=0)],
    x: XY,
    y: XY,
    scale: Annotated[float, Field(gt=0, description="Detail scale, e.g. 2 for 2:1.")] = 2.0,
    name: Annotated[Optional[str], Field(description="Default: 'Detail view'.")] = None,
) -> dict:
    """Circular detail (enlarged) view of part of a parent view."""
    _, sheet = _sheet(s)
    pv = _view(sheet, parent)
    v = _new_view(sheet, name or "Detail view", x, y, scale)
    gb = v.GenerativeBehavior
    gb.Document = pv.GenerativeBehavior.Document
    gb.DefineCircularDetailView(center_x, center_y, radius, pv.GenerativeBehavior)
    return _generate(v, "Detail view")


@tool("drawing", tier="write")
def catia_drawing_generate_dimensions(s: Session) -> dict:
    """Generate dimensions in every view from the 3D constraints and parameters of the model."""
    _, sheet = _sheet(s)
    try:
        sheet.GenerateDimensions()
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"Generating dimensions failed: {describe_exception(exc)}") from exc
    counts = {str(v.Name): int(v.Dimensions.Count) for v in iter_collection(sheet.Views)}
    return {"ok": True, "dimensions": counts}


@tool("drawing", tier="read")
def catia_drawing_list_dimensions(s: Session, view: ViewName) -> dict:
    """Dimensions of a view with their values (mm or degrees), to check a drawing."""
    _, sheet = _sheet(s)
    v = _view(sheet, view)
    out = []
    for d in iter_collection(v.Dimensions):
        value = None
        try:
            value = round(float(d.GetValue().Value), 4)
        except Exception:  # noqa: BLE001
            pass
        out.append({"name": str(safe_get(d, "Name", "")), "type": safe_get(d, "DimType"), "value": value})
    return {"view": view, "dimensions": out}


@tool("drawing", tier="read")
def catia_drawing_list_view_geometry(s: Session, view: ViewName) -> dict:
    """2D geometry drawn in a view (not the generated projection), with names for catia_drawing_add_dimension."""
    _, sheet = _sheet(s)
    v = _view(sheet, view)
    items = [
        {"index": i, "name": str(safe_get(g, "Name", ""))}
        for i, g in enumerate(iter_collection(v.GeometricElements), 1)
    ]
    return {"view": view, "elements": items}


@tool("drawing", tier="write")
def catia_drawing_add_dimension(
    s: Session,
    view: ViewName,
    kind: Literal["distance", "length", "angle", "radius", "diameter"],
    elements: Annotated[
        list[str], Field(min_length=1, max_length=2, description="Names from catia_drawing_list_view_geometry.")
    ],
    x: XY,
    y: XY,
) -> dict:
    """Dimension 2D geometry drawn in a view; the dimension line goes through (x, y)."""
    _, sheet = _sheet(s)
    v = _view(sheet, view)
    by_name = {str(safe_get(g, "Name", "")): g for g in iter_collection(v.GeometricElements)}
    missing = [e for e in elements if e not in by_name]
    if missing:
        raise DocumentError(f"Not in view {view!r}: {missing}", hint="Use catia_drawing_list_view_geometry.")
    code = ["distance", "length", "angle", "radius", "diameter"].index(kind)
    geoms = [by_name[e] for e in elements]
    try:
        d = v.Dimensions.Add(code, geoms, [x, y] * len(geoms), 0)
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"Dimension failed: {describe_exception(exc)}") from exc
    value = None
    try:
        value = round(float(d.GetValue().Value), 4)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "dimension": str(safe_get(d, "Name", "")), "value": value}


@tool("drawing", tier="write")
def catia_drawing_add_text(
    s: Session,
    text: Annotated[str, Field(min_length=1)],
    x: XY,
    y: XY,
    view: Annotated[Optional[str], Field(description="View name; default: the sheet background (title block).")] = None,
    font_size: Annotated[Optional[float], Field(gt=0, description="Character height (mm).")] = None,
) -> dict:
    """Text in a view or on the sheet background (title block, notes)."""
    _, sheet = _sheet(s)
    v = _view(sheet, view) if view else sheet.Views.Item("Background View")
    t = v.Texts.Add(text, x, y)
    if font_size:
        try:
            t.SetFontSize(0, 0, font_size)
        except Exception:  # noqa: BLE001 - keep the default size
            pass
    return {"ok": True, "text": str(safe_get(t, "Name", "")), "view": str(v.Name)}


@tool("drawing", tier="write")
def catia_drawing_add_table(
    s: Session,
    cells: Annotated[list[list[str]], Field(min_length=1, description="Rows of cell texts (title block, BOM).")],
    x: XY,
    y: XY,
    row_height: Annotated[float, Field(gt=0)] = 8.0,
    column_width: Annotated[float, Field(gt=0)] = 30.0,
    view: Annotated[Optional[str], Field(description="View name; default: the sheet background.")] = None,
) -> dict:
    """Table in a view or on the sheet background, filled with the given cells."""
    cols = max(len(r) for r in cells)
    if cols == 0:
        raise ValidationError_("cells has no columns.")
    _, sheet = _sheet(s)
    v = _view(sheet, view) if view else sheet.Views.Item("Background View")
    t = v.Tables.Add(x, y, len(cells), cols, row_height, column_width)
    for r, row in enumerate(cells, 1):
        for c, text in enumerate(row, 1):
            if text:
                t.SetCellString(r, c, text)
    return {"ok": True, "table": str(safe_get(t, "Name", "")), "rows": len(cells), "columns": cols}
