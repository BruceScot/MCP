"""Part Design: sketch-based features, dress-up, patterns, bodies and booleans."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core import enums, refs
from ..core.com import unwrap
from ..core.errors import ValidationError_
from ..core.features import FeatureBuilder
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool
from ._types import NewName, PositiveLength, Ref, RefList
from .gsd import Direction, _direction

SketchName = Annotated[str, Field(description="Profile sketch name, e.g. 'Sketch.1'.")]
LimitMode = Annotated[
    Literal["dimension", "up_to_next", "up_to_last", "through_all", "up_to_plane", "up_to_surface"],
    Field(description="First limit type. 'through_all' = up to last."),
]
UpTo = Annotated[Optional[str], Field(description="Limiting plane/face token for up_to_plane / up_to_surface.")]


def _candidate_combinations(groups: list[list[Any]], limit: int = 6) -> list[list[Any]]:
    """Reference choices to try in order: primaries first, then coincident copies."""
    combos = [[group[0] for group in groups]]
    swapped = [group[-1] for group in groups]
    if swapped != combos[0]:
        combos.append(swapped)
    for i, group in enumerate(groups):
        for candidate in group[1:]:
            choice = [g[0] for g in groups]
            choice[i] = candidate
            if choice not in combos:
                combos.append(choice)
            if len(combos) >= limit:
                return combos
    return combos


def _build_trying(combos: list[list[Any]], build: Any) -> dict:
    """Call ``build(choice)`` until CATIA accepts one; raise the last failure."""
    last: Exception | None = None
    for choice in combos:
        try:
            return build(choice)
        except Exception as exc:  # noqa: BLE001 - a coincident copy may be accepted instead
            last = exc
    assert last is not None
    raise last


def _prism(
    s: Session,
    *,
    kind: str,
    sketch: str,
    depth: float,
    mode: str,
    second_depth: float | None,
    symmetric: bool,
    reverse: bool,
    up_to: str | None,
    name: str | None,
) -> dict:
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    if mode in ("up_to_plane", "up_to_surface") and not up_to:
        raise ValidationError_(f"mode={mode} needs 'up_to'.")
    limit_ref = refs.resolve(s, doc, part, up_to) if up_to else None
    expect = "add" if kind == "Pad" else "remove"
    with FeatureBuilder(s, doc, part, label=kind, name=name, expect=expect) as fb:
        sf = part.ShapeFactory
        feat = fb.track(sf.AddNewPad(sk, depth) if kind == "Pad" else sf.AddNewPocket(sk, depth))
        first = feat.FirstLimit
        first.LimitMode = enums.LIMIT_MODES[mode]
        if mode == "dimension":
            first.Dimension.Value = depth
        if limit_ref is not None:
            first.LimitingElement = limit_ref
        if symmetric:
            feat.IsSymmetric = True
        elif second_depth is not None:
            if mode == "dimension" and depth + second_depth <= 0:
                raise ValidationError_(
                    f"depth ({depth}) + second_depth ({second_depth}) must be > 0: nothing would be cut / added."
                )
            feat.SecondLimit.LimitMode = enums.LIMIT_MODES["dimension"]
            feat.SecondLimit.Dimension.Value = second_depth
        if reverse:
            feat.DirectionOrientation = enums.PRISM_INVERSE
        return fb.commit(sketch=sketch, mode=mode)


@tool("part", tier="write")
def catia_pad(
    s: Session,
    sketch: SketchName,
    length: PositiveLength,
    mode: LimitMode = "dimension",
    second_length: Annotated[Optional[float], Field(description="Length on the other side (mm).")] = None,
    symmetric: Annotated[bool, Field(description="Mirrored extent: 'length' on both sides.")] = False,
    reverse: Annotated[bool, Field(description="Extrude in the opposite direction.")] = False,
    up_to: UpTo = None,
    name: NewName = None,
) -> dict:
    """Pad (extrude) a closed sketch profile. Reports the body volume change."""
    return _prism(
        s,
        kind="Pad",
        sketch=sketch,
        depth=length,
        mode=mode,
        second_depth=second_length,
        symmetric=symmetric,
        reverse=reverse,
        up_to=up_to,
        name=name,
    )


@tool("part", tier="write")
def catia_pocket(
    s: Session,
    sketch: SketchName,
    depth: PositiveLength,
    mode: LimitMode = "dimension",
    second_depth: Annotated[
        Optional[float],
        Field(
            description="Second Limit (mm), on the other side of the sketch plane. May be negative: the cut then "
            "starts that far past the sketch plane (designer 12-25); depth + second_depth must be > 0."
        ),
    ] = None,
    symmetric: bool = False,
    reverse: Annotated[bool, Field(description="Cut in the opposite direction.")] = False,
    up_to: UpTo = None,
    name: NewName = None,
) -> dict:
    """Pocket (cut) with a closed sketch profile. Reports the body volume change."""
    return _prism(
        s,
        kind="Pocket",
        sketch=sketch,
        depth=depth,
        mode=mode,
        second_depth=second_depth,
        symmetric=symmetric,
        reverse=reverse,
        up_to=up_to,
        name=name,
    )


def _axis_ref(s: Session, doc: Any, part: Any, sk: Any, axis: str) -> Any:
    a = axis.strip().upper()
    if a in ("H", "V"):
        abs_axis = sk.AbsoluteAxis
        line = abs_axis.HorizontalReference if a == "H" else abs_axis.VerticalReference
        return s.ref(part, line)
    return refs.resolve(s, doc, part, axis)


def _revolve(
    s: Session, *, kind: str, sketch: str, axis: str, angle: float, second_angle: float, name: str | None
) -> dict:
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    axis_ref = _axis_ref(s, doc, part, sk, axis)
    with FeatureBuilder(s, doc, part, label=kind, name=name, expect="add" if kind == "Shaft" else "remove") as fb:
        sf = part.ShapeFactory
        feat = fb.track(sf.AddNewShaft(sk) if kind == "Shaft" else sf.AddNewGroove(sk))
        feat.RevoluteAxis = axis_ref
        feat.FirstAngle.Value = angle
        feat.SecondAngle.Value = second_angle
        return fb.commit(sketch=sketch, axis=axis)


AxisArg = Annotated[
    str,
    Field(description="Rotation axis: 'H' or 'V' (the sketch's own axes), or a line/edge token."),
]


@tool("part", tier="write")
def catia_shaft(
    s: Session,
    sketch: SketchName,
    axis: AxisArg = "V",
    angle: Annotated[float, Field(gt=0, le=360)] = 360.0,
    second_angle: Annotated[float, Field(ge=0, le=360)] = 0.0,
    name: NewName = None,
) -> dict:
    """Shaft (revolve a profile into a solid) around an axis in the sketch plane."""
    return _revolve(s, kind="Shaft", sketch=sketch, axis=axis, angle=angle, second_angle=second_angle, name=name)


@tool("part", tier="write")
def catia_groove(
    s: Session,
    sketch: SketchName,
    axis: AxisArg = "V",
    angle: Annotated[float, Field(gt=0, le=360)] = 360.0,
    second_angle: Annotated[float, Field(ge=0, le=360)] = 0.0,
    name: NewName = None,
) -> dict:
    """Groove (revolved cut) around an axis in the sketch plane."""
    return _revolve(s, kind="Groove", sketch=sketch, axis=axis, angle=angle, second_angle=second_angle, name=name)


@tool("part", tier="write")
def catia_hole(
    s: Session,
    face: Annotated[Ref, Field(description="Planar face to drill into, e.g. 'face@0,0,20'.")],
    point: Annotated[
        list[float], Field(min_length=3, max_length=3, description="Hole centre [x,y,z] ON the face (mm).")
    ],
    diameter: PositiveLength,
    depth: Annotated[Optional[float], Field(gt=0, description="Depth in mm; omit for a through hole.")] = None,
    hole_type: Literal["simple", "counterbored"] = "simple",
    head_diameter: Annotated[Optional[float], Field(gt=0, description="Counterbore diameter (mm).")] = None,
    head_depth: Annotated[Optional[float], Field(gt=0, description="Counterbore depth (mm).")] = None,
    reverse: Annotated[bool, Field(description="Drill in the opposite direction.")] = False,
    name: NewName = None,
) -> dict:
    """Drill a hole at a point of a planar face, normal to the face."""
    if hole_type == "counterbored" and (head_diameter is None or head_depth is None):
        raise ValidationError_("A counterbored hole needs head_diameter and head_depth.")
    if head_diameter is not None and head_diameter <= diameter:
        raise ValidationError_("head_diameter must be larger than diameter.")
    doc, part = s.part_doc()
    face_ref = refs.resolve(s, doc, part, face)
    x, y, z = point
    with FeatureBuilder(s, doc, part, label="Hole", name=name, expect="remove") as fb:
        hole = fb.track(part.ShapeFactory.AddNewHoleFromPoint(x, y, z, face_ref, depth or 10.0))
        hole.Type = enums.HOLE_COUNTERBORED if hole_type == "counterbored" else enums.HOLE_SIMPLE
        hole.Diameter.Value = diameter
        if depth is None:
            hole.BottomLimit.LimitMode = enums.LIMIT_UP_TO_LAST
        else:
            hole.BottomLimit.Dimension.Value = depth
        if hole_type == "counterbored":
            hole.HeadDiameter.Value = head_diameter
            hole.HeadDepth.Value = head_depth
        if reverse:
            hole.Reverse()
        return fb.commit(through=depth is None)


@tool("part", tier="write")
def catia_fillet(
    s: Session,
    edges: Annotated[RefList, Field(description="Edges to round, e.g. ['edge@40,25,10'].")],
    radius: PositiveLength,
    tangency_propagation: Annotated[bool, Field(description="Extend along tangent edges.")] = True,
    name: NewName = None,
) -> dict:
    """Constant-radius edge fillet on one or more edges."""
    doc, part = s.part_doc()
    groups = refs.resolve_groups(s, doc, part, edges)
    prop = enums.FILLET_TANGENCY if tangency_propagation else enums.FILLET_MINIMAL

    def build(choice: list[Any]) -> dict:
        with FeatureBuilder(s, doc, part, label="Fillet", name=name, expect="change") as fb:
            f = fb.track(part.ShapeFactory.AddNewSolidEdgeFilletWithConstantRadius(choice[0], prop, radius))
            for r in choice[1:]:
                f.AddObjectToFillet(r)
            return fb.commit(edges=len(choice))

    return _build_trying(_candidate_combinations(groups), build)


@tool("part", tier="write")
def catia_chamfer(
    s: Session,
    edges: RefList,
    length: PositiveLength,
    angle_or_length2: Annotated[float, Field(gt=0, description="Angle (deg) or second length (mm).")] = 45.0,
    mode: Literal["length_angle", "length_length"] = "length_angle",
    reverse: bool = False,
    tangency_propagation: bool = True,
    name: NewName = None,
) -> dict:
    """Chamfer one or more edges."""
    doc, part = s.part_doc()
    groups = refs.resolve_groups(s, doc, part, edges)

    def build(choice: list[Any]) -> dict:
        with FeatureBuilder(s, doc, part, label="Chamfer", name=name, expect="change") as fb:
            c = fb.track(
                part.ShapeFactory.AddNewChamfer(
                    choice[0],
                    enums.CHAMFER_TANGENCY if tangency_propagation else enums.CHAMFER_MINIMAL,
                    enums.CHAMFER_LENGTH_ANGLE if mode == "length_angle" else enums.CHAMFER_LENGTH_LENGTH,
                    enums.CHAMFER_REVERSE if reverse else enums.CHAMFER_NO_REVERSE,
                    length,
                    angle_or_length2,
                )
            )
            for r in choice[1:]:
                c.AddElementToChamfer(r)
            return fb.commit(edges=len(choice))

    return _build_trying(_candidate_combinations(groups), build)


@tool("part", tier="write")
def catia_shell(
    s: Session,
    faces_to_remove: Annotated[RefList, Field(description="Faces to open, e.g. ['face@0,0,20'].")],
    inside_thickness: Annotated[float, Field(ge=0, description="Wall thickness inside (mm).")] = 1.0,
    outside_thickness: Annotated[float, Field(ge=0, description="Wall thickness outside (mm).")] = 0.0,
    name: NewName = None,
) -> dict:
    """Hollow the body, removing the given faces."""
    if inside_thickness == 0 and outside_thickness == 0:
        raise ValidationError_("At least one thickness must be > 0.")
    doc, part = s.part_doc()
    face_refs = refs.resolve_many(s, doc, part, faces_to_remove)
    with FeatureBuilder(s, doc, part, label="Shell", name=name, expect="change") as fb:
        sh = fb.track(part.ShapeFactory.AddNewShell(face_refs[0], inside_thickness, outside_thickness))
        for r in face_refs[1:]:
            sh.AddFaceToRemove(r)
        return fb.commit(faces=len(face_refs))


@tool("part", tier="write")
def catia_mirror(
    s: Session,
    plane: Annotated[Ref, Field(description="Mirror plane: 'xy'|'yz'|'zx', a plane name or a planar face.")],
    name: NewName = None,
) -> dict:
    """Mirror the whole in-work body about a plane (the result keeps the original)."""
    doc, part = s.part_doc()
    plane_ref = refs.resolve(s, doc, part, plane)
    with FeatureBuilder(s, doc, part, label="Mirror", name=name, expect="add") as fb:
        fb.track(part.ShapeFactory.AddNewMirror(plane_ref))
        return fb.commit(plane=plane)


@tool("part", tier="write")
def catia_rect_pattern(
    s: Session,
    feature: Annotated[str, Field(description="Feature to copy, e.g. 'Pocket.1'.")],
    direction1: Annotated[Ref, Field(description="First direction: a straight edge or line token.")],
    count1: Annotated[int, Field(ge=1)],
    spacing1: PositiveLength,
    direction2: Annotated[Optional[str], Field(description="Second direction (needed when count2 > 1).")] = None,
    count2: Annotated[int, Field(ge=1)] = 1,
    spacing2: Annotated[float, Field(gt=0)] = 10.0,
    reverse1: bool = False,
    reverse2: bool = False,
    name: NewName = None,
) -> dict:
    """Rectangular pattern of a feature (instance counts include the original)."""
    if count2 > 1 and not direction2:
        raise ValidationError_("count2 > 1 needs direction2.")
    doc, part = s.part_doc()
    shape = s.find(part, feature)
    d1 = refs.resolve(s, doc, part, direction1)
    d2 = refs.resolve(s, doc, part, direction2) if direction2 else d1
    with FeatureBuilder(s, doc, part, label="RectPattern", name=name, expect="change") as fb:
        fb.track(
            part.ShapeFactory.AddNewRectPattern(
                shape, count1, count2, spacing1, spacing2, 1, 1, d1, d2, reverse1, reverse2, 0.0
            )
        )
        return fb.commit(instances=count1 * count2)


@tool("part", tier="write")
def catia_circ_pattern(
    s: Session,
    feature: Annotated[str, Field(description="Feature to copy, e.g. 'Hole.1'.")],
    axis: Annotated[Ref, Field(description="Rotation axis: a line/edge, or a cylindrical face token.")],
    count: Annotated[int, Field(ge=2, description="Number of instances including the original.")],
    angular_spacing: Annotated[
        Optional[float], Field(gt=0, le=360, description="Degrees between instances. Default: 360/count.")
    ] = None,
    reverse: bool = False,
    name: NewName = None,
) -> dict:
    """Circular pattern of a feature around an axis."""
    doc, part = s.part_doc()
    shape = s.find(part, feature)
    axis_ref = refs.resolve(s, doc, part, axis)
    step = angular_spacing if angular_spacing is not None else 360.0 / count
    with FeatureBuilder(s, doc, part, label="CircPattern", name=name, expect="change") as fb:
        fb.track(
            part.ShapeFactory.AddNewCircPattern(
                shape, 1, count, 0.0, step, 1, 1, axis_ref, axis_ref, reverse, 0.0, True
            )
        )
        return fb.commit(instances=count, angular_spacing=step)


@tool("part", tier="write")
def catia_new_body(s: Session, name: NewName = None) -> dict:
    """Create a new body and make it the in-work object (for multi-body modelling)."""
    _, part = s.part_doc()
    if name and s.name_taken(part, name):
        raise ValidationError_(f"{name!r} already exists.")
    body = part.Bodies.Add()
    if name:
        body.Name = name
    part.InWorkObject = body
    return {"ok": True, "name": str(body.Name), "in_work": True}


@tool("part", tier="write")
def catia_set_in_work(s: Session, name: Annotated[str, Field(description="Body, feature or geometrical set.")]) -> dict:
    """Define the in-work object: new features are inserted after it / into its body."""
    _, part = s.part_doc()
    obj = s.find(part, name)
    part.InWorkObject = obj
    return {"ok": True, "in_work": str(obj.Name)}


@tool("part", tier="write")
def catia_boolean(
    s: Session,
    operation: Literal["add", "remove", "intersect", "assemble", "union_trim"],
    body: Annotated[str, Field(description="Body to combine (consumed by the operation).")],
    target: Annotated[Optional[str], Field(description="Receiving body. Default: the in-work body.")] = None,
    name: NewName = None,
) -> dict:
    """Boolean operation of a body into the target body (Add / Remove / Intersect / Assemble / Union Trim).

    Assemble keeps the signs of the body's features (a body of pockets removes material); Union Trim adds
    the body and trims it against the target (the faces to keep / remove are then edited in CATIA).
    """
    doc, part = s.part_doc()
    tool_body = s.find(part, body)
    if target:
        part.InWorkObject = s.find(part, target)
    if str(s.work_body(part).Name) == str(tool_body.Name):
        raise ValidationError_("The body to combine is the in-work body; set a different target.")
    expect = {"add": "add", "remove": "remove", "intersect": "change", "assemble": None, "union_trim": None}[operation]
    label = {"union_trim": "UnionTrim"}.get(operation, operation.capitalize())
    with FeatureBuilder(s, doc, part, label=label, name=name, expect=expect) as fb:
        sf = part.ShapeFactory
        method = getattr(
            sf,
            {
                "add": "AddNewAdd",
                "remove": "AddNewRemove",
                "intersect": "AddNewIntersect",
                "assemble": "AddNewAssemble",
                "union_trim": "AddNewUnionTrim",
            }[operation],
        )
        fb.track(method(tool_body))
        return fb.commit(operation=operation, combined_body=body)


BodyName = Annotated[Optional[str], Field(description="Body to transform. Default: the in-work body.")]


def _in_work(s: Session, part: Any, body: str | None) -> None:
    if body:
        part.InWorkObject = s.find(part, body)


@tool("part", tier="write")
def catia_translate_body(
    s: Session,
    direction: Direction,
    distance: Annotated[float, Field(description="Distance along the direction (mm); negative moves backwards.")],
    body: BodyName = None,
    name: NewName = None,
) -> dict:
    """Move a whole body (Part Design Translation feature; the body volume stays the same)."""
    doc, part = s.part_doc()
    _in_work(s, part, body)
    with FeatureBuilder(s, doc, part, label="Translate", name=name) as fb:
        feat = fb.track(part.ShapeFactory.AddNewTranslate2(0.0))
        hs = feat.HybridShape
        hs.VectorType = 0  # direction + distance
        hs.Direction = _direction(s, doc, part, part.HybridShapeFactory, direction)
        hs.DistanceValue = distance
        return fb.commit(direction=direction, distance=distance)


@tool("part", tier="write")
def catia_rotate_body(
    s: Session,
    axis: Annotated[
        Ref,
        Field(
            description="Rotation axis: a line or straight edge token. "
            "No line yet? Create one first with catia_gsd_line_pt_dir."
        ),
    ],
    angle: Annotated[float, Field(description="Angle in degrees (right-hand rule about the axis).")],
    body: BodyName = None,
    name: NewName = None,
) -> dict:
    """Rotate a whole body about an axis (Part Design Rotation feature)."""
    doc, part = s.part_doc()
    _in_work(s, part, body)
    axis_ref = refs.resolve(s, doc, part, axis)
    with FeatureBuilder(s, doc, part, label="Rotate", name=name) as fb:
        feat = fb.track(part.ShapeFactory.AddNewRotate2(axis_ref, 0.0))
        hs = feat.HybridShape
        hs.RotationType = 0  # axis + angle
        hs.Axis = axis_ref
        hs.AngleValue = angle
        return fb.commit(axis=axis, angle=angle)


@tool("part", tier="write")
def catia_user_pattern(
    s: Session,
    feature: Annotated[str, Field(description="Feature to copy, e.g. 'Hole.1'.")],
    positions: Annotated[str, Field(description="Sketch whose points locate the copies, e.g. 'Sketch.3'.")],
    name: NewName = None,
) -> dict:
    """User pattern: copy a feature onto every point of a sketch (bolt holes, irregular layouts)."""
    doc, part = s.part_doc()
    feat = s.find(part, feature)
    sketch = s.find(part, positions)
    with FeatureBuilder(s, doc, part, label="UserPattern", name=name, expect=None) as fb:
        pat = fb.track(part.ShapeFactory.AddNewUserPattern(feat, 1))
        pat.AddFeatureToLocatePositions(sketch)
        return fb.commit(feature=feature, positions=positions)


@tool("part", tier="write")
def catia_draft(
    s: Session,
    faces: Annotated[RefList, Field(description="Faces to draft, e.g. ['face@40,0,10'].")],
    neutral: Annotated[Ref, Field(description="Neutral element: a plane or planar face that keeps its size.")],
    angle: Annotated[float, Field(gt=0, lt=90, description="Draft angle in degrees.")],
    pulling_direction: Annotated[
        list[float], Field(min_length=3, max_length=3, description="Pulling direction [dx,dy,dz] (mould opening).")
    ] = [0.0, 0.0, 1.0],  # noqa: B006
    name: NewName = None,
) -> dict:
    """Draft (taper) faces by an angle about a neutral element, for moulded or cast parts."""
    doc, part = s.part_doc()
    face_refs = refs.resolve_many(s, doc, part, faces)
    neutral_ref = refs.resolve(s, doc, part, neutral)
    d = pulling_direction
    if not any(d):
        raise ValidationError_("pulling_direction must not be zero.")
    with FeatureBuilder(s, doc, part, label="Draft", name=name, expect="change") as fb:
        dr = fb.track(part.ShapeFactory.AddNewDraft(face_refs[0], neutral_ref, 0, None, d[0], d[1], d[2], 0, angle, 0))
        domain = dr.DraftDomains.Item(1)
        for r in face_refs[1:]:
            domain.AddFaceToDraft(r)
        return fb.commit(faces=len(face_refs), angle_deg=angle)


@tool("part", tier="write")
def catia_thickness(
    s: Session,
    faces: Annotated[RefList, Field(description="Faces to offset.")],
    offset: Annotated[float, Field(description="mm; positive adds material, negative removes it.")],
    name: NewName = None,
) -> dict:
    """Thickness: offset faces of the solid outwards (add material) or inwards (remove material)."""
    if offset == 0:
        raise ValidationError_("offset must not be 0.")
    doc, part = s.part_doc()
    face_refs = refs.resolve_many(s, doc, part, faces)
    expect = "add" if offset > 0 else "remove"
    with FeatureBuilder(s, doc, part, label="Thickness", name=name, expect=expect) as fb:
        th = fb.track(part.ShapeFactory.AddNewThickness(face_refs[0], offset))
        for r in face_refs[1:]:
            th.AddFaceToThicken(r)
        return fb.commit(faces=len(face_refs), offset_mm=offset)


@tool("part", tier="write")
def catia_split_solid(
    s: Session,
    cutter: Annotated[Ref, Field(description="Plane or surface that cuts the solid.")],
    keep: Annotated[
        Literal["positive", "negative"], Field(description="Side kept; if the wrong side remains, use the other.")
    ] = "positive",
    name: NewName = None,
) -> dict:
    """Split the solid with a plane or surface and keep one side (removes material)."""
    doc, part = s.part_doc()
    cut = refs.resolve(s, doc, part, cutter)
    with FeatureBuilder(s, doc, part, label="Split", name=name, expect="remove") as fb:
        fb.track(part.ShapeFactory.AddNewSplit(cut, 0 if keep == "positive" else 1))
        return fb.commit(keep=keep)


def _vehicle_to_part(s: Session, d: list[float]) -> tuple[list[float], str]:
    """A direction in the top product's axes, expressed in the axes of the part being worked on.

    The part is found under the active product (first instance whose document is the part's); each instance's
    position (axes in its parent) is undone from the top down. A part opened on its own keeps its axes."""
    doc, _ = s.part_doc()
    active = s.app.ActiveDocument
    if unwrap(active) is unwrap(doc) or safe_get(active, "Part") is not None:
        return d, "part axes (the part is opened on its own: taken as the vehicle axes)"
    target = str(safe_get(doc, "FullName", ""))

    def walk(product: Any, chain: list[Any], depth: int) -> list[Any] | None:
        for c in iter_collection(safe_get(product, "Products")):
            path = chain + [c]
            ref_doc = safe_get(safe_get(c, "ReferenceProduct"), "Parent")
            if ref_doc is not None and str(safe_get(ref_doc, "FullName", "")) == target:
                return path
            if depth < 20 and (found := walk(c, path, depth + 1)):
                return found
        return None

    path = walk(active.Product, [], 0)
    if path is None:
        raise ValidationError_(f"The part {target} is not found under the active product.", hint="Use axes='part'.")
    for c in path:
        m = s.vbs_array(c.Position, "GetComponents", 12)
        d = [sum(m[3 * k + i] * d[i] for i in range(3)) for k in range(3)]  # transpose of [x y z] columns
    return d, "vehicle axes via " + " / ".join(str(c.Name) for c in path)


@tool("part", tier="write")
def catia_thick_surface(
    s: Session,
    surface: Annotated[Ref, Field(description="Surface to thicken, e.g. 'Extrude.1'.")],
    thickness: Annotated[float, Field(gt=0, description="Thickness in the first direction (mm).")],
    thickness2: Annotated[float, Field(ge=0, description="Thickness in the opposite direction (mm).")] = 0.0,
    direction: Annotated[
        Optional[list[float]],
        Field(
            min_length=3,
            max_length=3,
            description="Side the first thickness grows to, e.g. [1, 0, 0] for +X (needs point). "
            "Omitted: the surface's own orientation.",
        ),
    ] = None,
    point: Annotated[
        Optional[Ref], Field(description="A point on the surface where its normal is compared with direction.")
    ] = None,
    toward: Annotated[
        Optional[Ref],
        Field(
            description="Thicken toward the side where this element lies (a point, a body such as 'Body.3', a solid "
            "or any element; its centre of gravity is used). Preferred over direction + point (designer 12-26). "
            "Same method as Kbe.ThickSurfaceSideOf."
        ),
    ] = None,
    axes: Annotated[
        Literal["part", "vehicle"],
        Field(
            description="Axes of direction: 'vehicle' = the top product's (whole-car) axes when the part is edited "
            "in an assembly (the part's own axes when it is opened alone)."
        ),
    ] = "part",
    new_body: Annotated[
        bool,
        Field(
            description="Build it in a new body <name or Thick>_Body (default): no Boolean with the solids already "
            "in the in-work body (task 82: thickened in PartBody against the panel solid it failed to update with "
            "'Tangent configurations'), and the side is checked on the built solid. False: in the in-work body."
        ),
    ] = True,
    name: NewName = None,
) -> dict:
    """Thick surface: turn a surface into a solid of the given thickness (in a new body by default).

    With direction and point, the side is chosen from the surface normal at the point (no need to know which way
    the surface is oriented); the result reports the normal and whether the side was reversed. In a new body the
    built solid is then measured (its centre of gravity against the surface's) and a wrong side is swapped in place
    ('side_checked', 'swapped')."""
    doc, part = s.part_doc()
    side, info = 0, {}
    if toward is not None:
        if direction is not None:
            raise ValidationError_("Give either toward or direction + point, not both.")
        side, direction, info = _side_toward(s, surface, toward, name)
    elif direction is not None:
        if point is None:
            raise ValidationError_("direction needs point: a point on the surface where its normal is read.")
        from .frame import _scratch
        from .gsd_toolbars import catia_gsd_line_normal
        from .support import _line_dir

        with _scratch(s) as tmp:
            normal = _line_dir(
                s, catia_gsd_line_normal(s, surface, point, 10.0, name="ThickNormal", geo_set=tmp)["name"]
            )
        if axes == "vehicle":
            direction, info["axes"] = _vehicle_to_part(s, list(direction))
        dot = sum(a * b for a, b in zip(normal, direction, strict=True))
        if abs(dot) < 1e-6:
            raise ValidationError_("direction lies in the surface at point: give a direction across the surface.")
        side = 0 if dot > 0 else 1
        info |= {"surface_normal": [round(x, 4) for x in normal], "reversed": side == 1}
    body = None
    if new_body:
        body = part.Bodies.Add()
        body.Name = f"{name or 'Thick'}_Body"
        part.InWorkObject = body
        info["body"] = str(body.Name)
    r = refs.resolve(s, doc, part, surface)
    with FeatureBuilder(s, doc, part, label="ThickSurface", name=name, expect="add") as fb:
        thick = fb.track(part.ShapeFactory.AddNewThickSurface(r, side, thickness, thickness2))
        out = fb.commit(surface=surface, **info)
    if body is not None and direction is not None and thickness != thickness2:
        out |= _check_thick_side(s, doc, part, body, thick, r, direction, thickness > thickness2)
    return out


def _distance(s: Session, a: str, b: str) -> float:
    doc, part = s.part_doc()
    spa = s.spa(doc)
    return float(spa.GetMeasurable(refs.resolve(s, doc, part, a)).GetMinimumDistance(refs.resolve(s, doc, part, b)))


def _side_toward(s: Session, surface: str, toward: str, label: str | None) -> tuple[int, list[float], dict]:
    """The thick's orientation (0 / 1) toward an element, decided before the thick is built (designer 12-26: choose
    the side at creation, do not edit it afterwards): a point at the element (its own position, else its centre of
    gravity, <label>_Toward) and an offset probe of the surface (<label>_SideProbe, orientation 0 like the thick's;
    CATIA's default names when no label is given):
    the probe nearer to the point means orientation 0. Both stay, hidden, in ThickConstruction. Also returns the
    direction from the surface's centre of gravity to the point, for the check on the built solid. Same method as
    Kbe.ThickSurfaceSideOf."""
    from .fixture_ops import _point_or_cog
    from .frame import _cog
    from .gsd import catia_gsd_offset, catia_gsd_point
    from .support import _hide, _xyz

    gs = "ThickConstruction"
    xyz = _point_or_cog(s, toward)
    try:
        _xyz(s, toward)
        target = toward  # a point
    except Exception:  # noqa: BLE001 - not a point: a point at its centre of gravity
        target = catia_gsd_point(s, *xyz, name=f"{label}_Toward" if label else None, geo_set=gs)["name"]
        _hide(s, target)
    d0 = _distance(s, surface, target)
    if d0 < 0.01:
        raise ValidationError_(f"{toward} lies on {surface} ({d0:.4f} mm): no side to thicken toward.")
    probe = catia_gsd_offset(s, surface, min(1.0, d0 / 2), name=f"{label}_SideProbe" if label else None, geo_set=gs)[
        "name"
    ]
    _hide(s, probe)
    d1 = _distance(s, probe, target)
    side = 0 if d1 < d0 else 1
    direction = [a - b for a, b in zip(xyz, _cog(s, surface), strict=True)]
    return side, direction, {"toward": toward, "toward_point": target, "side_probe": probe, "reversed": side == 1}


def _check_thick_side(
    s: Session, doc: Any, part: Any, body: Any, thick: Any, surface: Any, direction: list[float], first: bool
) -> dict:
    """Task 82: the normal line's direction need not match the side CATIA thickens to; the solid's centre of gravity
    minus the surface's must lie on the side of the thicker offset, else the side is swapped."""
    spa = s.spa(doc)
    sign = 1 if first else -1

    def h() -> float:
        a = s.vbs_array(spa.GetMeasurable(part.CreateReferenceFromObject(body)), "GetCOG", 3)
        b = s.vbs_array(spa.GetMeasurable(surface), "GetCOG", 3)
        return sign * sum((x - y) * d for x, y, d in zip(a, b, direction, strict=True))

    try:
        before = h()
    except Exception as e:  # noqa: BLE001 - not measurable: reported, not fatal
        return {"side_checked": False, "warning": f"The side could not be checked: {e}"}
    if before > 0:
        return {"side_checked": True, "swapped": False}
    try:
        thick.swap_OffsetSide()
    except Exception:  # noqa: BLE001 - older releases: swap the two offsets instead
        try:
            t = float(thick.TopOffset.Value)
            thick.TopOffset.Value = float(thick.BotOffset.Value)
            thick.BotOffset.Value = t
        except Exception as e:  # noqa: BLE001 - reported: the designer reverses it by hand
            return {
                "side_checked": True,
                "swapped": False,
                "warning": f"The side is wrong but could not be swapped ({e}): use Reverse Direction in CATIA.",
            }
    part.UpdateObject(thick)
    after = h()
    out = {"side_checked": True, "swapped": True}
    if after <= 0:
        out["warning"] = "The side is still wrong after swapping: check it in CATIA (Reverse Direction)."
    return out


@tool("part", tier="write")
def catia_sew_surface(
    s: Session,
    surface: Annotated[Ref, Field(description="Surface to sew onto the solid, e.g. 'Join.1'.")],
    flip: Annotated[bool, Field(description="Keep the material on the other side of the surface.")] = False,
    name: NewName = None,
) -> dict:
    """Sew surface: add or remove material up to a surface that rests on the in-work body (Sew Surface)."""
    doc, part = s.part_doc()
    r = refs.resolve(s, doc, part, surface)
    with FeatureBuilder(s, doc, part, label="SewSurface", name=name, expect="change") as fb:
        fb.track(part.ShapeFactory.AddNewSewSurface(r, 1 if flip else 0))
        return fb.commit(surface=surface)


@tool("part", tier="write")
def catia_face_fillet(
    s: Session,
    face1: Annotated[Ref, Field(description="First face (need not share an edge with the second).")],
    face2: Ref,
    radius: PositiveLength,
    name: NewName = None,
) -> dict:
    """Face-face fillet between two faces of the body that do not share an edge (Face-Face Fillet)."""
    doc, part = s.part_doc()
    a, b = refs.resolve(s, doc, part, face1), refs.resolve(s, doc, part, face2)
    sf = part.ShapeFactory
    with FeatureBuilder(s, doc, part, label="FaceFillet", name=name, expect="change") as fb:
        try:  # the name differs between releases (to verify on site)
            f = sf.AddNewSolidFaceFillet(a, b, radius)
        except AttributeError:
            f = sf.AddNewFaceFillet(a, b, radius)
        fb.track(f)
        return fb.commit()


@tool("part", tier="write")
def catia_close_surface(
    s: Session,
    surface: Annotated[Ref, Field(description="Closed (watertight) surface, e.g. a Join of all faces.")],
    name: NewName = None,
) -> dict:
    """Close surface: fill a closed surface to make a solid (in the in-work body)."""
    doc, part = s.part_doc()
    r = refs.resolve(s, doc, part, surface)
    with FeatureBuilder(s, doc, part, label="CloseSurface", name=name, expect="add") as fb:
        fb.track(part.ShapeFactory.AddNewCloseSurface(r))
        return fb.commit(surface=surface)


def _cutter_body(s: Session, part: Any, pocket: Any, name: str) -> Any:
    """A new body with a pad that has the pocket's sketch and limits: the material the pocket removes."""
    sketch = safe_get(pocket, "Sketch")
    if sketch is None:
        raise ValidationError_(f"'{pocket.Name}' is not a pocket (it has no sketch).")
    body = part.Bodies.Add()
    body.Name = name
    part.InWorkObject = body
    pad = part.ShapeFactory.AddNewPad(sketch, 1.0)
    pad.Name = f"{name}_Pad"
    for src, dst in ((pocket.FirstLimit, pad.FirstLimit), (pocket.SecondLimit, pad.SecondLimit)):
        mode = int(src.LimitMode)
        dst.LimitMode = mode
        if mode == enums.LIMIT_OFFSET:
            dst.Dimension.Value = float(src.Dimension.Value)
        elif safe_get(src, "LimitingElement") is not None:
            dst.LimitingElement = src.LimitingElement
    pad.IsSymmetric = bool(safe_get(pocket, "IsSymmetric", False))
    # a pocket goes against the sketch normal where a pad with the same orientation goes along it
    regular = int(safe_get(pocket, "DirectionOrientation", enums.PRISM_REGULAR)) == enums.PRISM_REGULAR
    pad.DirectionOrientation = enums.PRISM_INVERSE if regular else enums.PRISM_REGULAR
    part.UpdateObject(pad)
    return body


@tool("part", tier="write")
def catia_pocket_overlap(
    s: Session,
    pocket1: Annotated[str, Field(description="First pocket (name).")],
    pocket2: Annotated[str, Field(description="Second pocket (name).")],
    name: NewName = None,
) -> dict:
    """Whether the material two pockets remove overlaps (designer 12-25), by a boolean intersect.

    Each pocket's removed material is rebuilt as a pad with its sketch and limits in a new body (<name>_CutA,
    <name>_CutB); a copy of A (<name>_Common) is intersected with a copy of B: its volume is the overlap. An
    empty intersect (CATIA fails to update it) means no overlap; the minimum distance between the two cutters is
    then reported. Nothing in the pockets' bodies changes; the bodies are kept, hidden except a non-empty common
    part, and the in-work object is put back.
    """
    doc, part = s.part_doc()
    label = name or "PocketOverlap"
    p1, p2 = s.find(part, pocket1), s.find(part, pocket2)
    work = safe_get(part, "InWorkObject")
    spa = s.spa(doc)
    warnings: list[str] = []
    try:
        cut_a = _cutter_body(s, part, p1, f"{label}_CutA")
        cut_b = _cutter_body(s, part, p2, f"{label}_CutB")
        common = _cutter_body(s, part, p1, f"{label}_Common")
        tool_b = _cutter_body(s, part, p2, f"{label}_CutB_Tool")
        part.InWorkObject = common
        inter = part.ShapeFactory.AddNewIntersect(tool_b)
        inter.Name = f"{label}_Intersect"
        try:
            part.UpdateObject(inter)
            volume = float(spa.GetMeasurable(part.CreateReferenceFromObject(common)).Volume) * 1e9
        except Exception as e:  # noqa: BLE001 - an empty intersect does not update: no overlap
            volume = 0.0
            warnings.append(f"The intersect has no result ({e}): taken as no overlap.")
            try:
                part.Inactivate(inter)  # kept for the designer, but it must not break later updates
            except Exception:  # noqa: BLE001
                pass
        overlap = volume > 1e-6
        distance = 0.0 if overlap else None
        if not overlap:
            try:
                ra, rb = part.CreateReferenceFromObject(cut_a), part.CreateReferenceFromObject(cut_b)
                distance = round(float(spa.GetMeasurable(ra).GetMinimumDistance(rb)), 6)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"The distance between the cutters could not be measured: {e}")
        for b in [cut_a, cut_b, tool_b] + ([] if overlap else [common]):
            try:
                s.hide(doc, b)
            except Exception:  # noqa: BLE001 - only visibility
                pass
    finally:
        if work is not None:
            part.InWorkObject = work
    out = {
        "overlap": overlap,
        "volume_mm3": round(volume, 3),
        "distance_mm": distance,
        "bodies": {"cut_a": str(cut_a.Name), "cut_b": str(cut_b.Name), "common": str(common.Name)},
        "note": "The cutters are pads with the pockets' sketches and limits, the direction reversed.",
    }
    if warnings:
        out["warnings"] = warnings
    return out
