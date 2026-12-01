"""Drafting (experimental): generative views of a part/product and sheet export.

Views are independent "front views" defined by their projection plane; they are
associative to the 3D model but not linked to each other as projection views.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import Field

from ..core.errors import DocumentError
from ..core.session import Session, safe_get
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
