"""Part Design: sketch-based features, dress-up, patterns, bodies and booleans."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core import containers, enums, refs
from ..core.com import unwrap
from ..core.errors import FeatureError, ValidationError_
from ..core.features import FeatureBuilder
from ..core.session import Session, iter_collection, safe_get, type_name
from ..registry import tool
from ._types import NewName, PositiveLength, Ref, RefList, Toward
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
    toward: str | list[str] | None = None,
) -> dict:
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    if toward and (reverse or symmetric):
        raise ValidationError_("'toward' decides the direction: leave out 'reverse' and 'symmetric'.")
    plane = xyz = None
    if toward:
        from .fixture_ops import _point_or_cog

        plane, xyz = _sketch_plane(s, sk), _point_or_cog(s, toward)
    if mode in ("up_to_plane", "up_to_surface") and not up_to:
        raise ValidationError_(f"mode={mode} needs 'up_to'.")
    limit_ref = refs.resolve(s, doc, part, up_to) if up_to else None
    pad = kind == "Pad"
    with FeatureBuilder(s, doc, part, label=kind, name=name, expect="add" if pad else "remove", new_solid=pad) as fb:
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
        if plane is not None:
            feat.DirectionOrientation = _side_value(plane, xyz)
        out = fb.commit(sketch=sketch, mode=mode)
    if plane is not None:
        out["toward"] = toward
        out |= _set_and_check(s, doc, part, feat, "DirectionOrientation", plane, xyz, True)
    return out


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
    toward: Annotated[
        Optional[Toward],
        Field(
            description="Build toward the side of this point (projected onto the sketch plane; any other element "
            "stands for its centre of gravity); the direction is set before building and checked after. Same as "
            "Kbe.PadToward."
        ),
    ] = None,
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
        toward=toward,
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
    toward: Annotated[
        Optional[Toward],
        Field(
            description="Build toward the side of this point (projected onto the sketch plane; any other element "
            "stands for its centre of gravity); the direction is set before building and checked after. Same as "
            "Kbe.PocketToward."
        ),
    ] = None,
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
        toward=toward,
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
    with FeatureBuilder(
        s, doc, part, label=kind, name=name, expect="add" if kind == "Shaft" else "remove", new_solid=kind == "Shaft"
    ) as fb:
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
    """Create a new body and put it in work: solids built later in this session go there instead of KBE_Body. Not
    needed to protect PartBody (solids never go there unless it is put in work with catia_set_in_work)."""
    _, part = s.part_doc()
    if name and s.name_taken(part, name):
        raise ValidationError_(f"{name!r} already exists.")
    body = part.Bodies.Add()
    if name:
        body.Name = name
    part.InWorkObject = body
    containers.choose(s, part, body)
    return {"ok": True, "name": str(body.Name), "in_work": True}


@tool("part", tier="write")
def catia_set_in_work(s: Session, name: Annotated[str, Field(description="Body, feature or geometrical set.")]) -> dict:
    """Define the in-work object: later solids go into that body (also PartBody, which is not built in otherwise),
    later wireframe / surface elements into that geometrical set."""
    _, part = s.part_doc()
    obj = s.find(part, name)
    part.InWorkObject = obj
    containers.choose(s, part, obj)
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
    toward: Annotated[
        Optional[Toward],
        Field(
            description="Keep the side of this point instead of 'keep' (planar cutter only; any other element "
            "stands for its centre of gravity): set before cutting and checked after. Same as "
            "Kbe.SplitSolidKeepingSideOf."
        ),
    ] = None,
) -> dict:
    """Split the solid with a plane or surface and keep one side (removes material)."""
    from .fixture_ops import _plane_ref, _point_or_cog

    doc, part = s.part_doc()
    cut = refs.resolve(s, doc, part, cutter)
    plane = xyz = None
    side = 0 if keep == "positive" else 1
    if toward:
        plane = _plane_ref(s, cut)
        if plane is None:
            raise ValidationError_(f"{cutter} is not planar: 'toward' needs a plane.", hint="Use 'keep'.")
        xyz = _point_or_cog(s, toward)
        side = _side_value(plane, xyz)
    with FeatureBuilder(s, doc, part, label="Split", name=name, expect="remove") as fb:
        feat = fb.track(part.ShapeFactory.AddNewSplit(cut, side))
        out = fb.commit(keep=keep if not toward else f"side of {toward}")
    if plane is not None:
        out |= _set_and_check(s, doc, part, feat, "SplittingSide", plane, xyz, False)
    return out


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
    thickness: Annotated[
        float,
        Field(
            ge=0,
            description="Thickness in the first direction (mm). To thicken away from 'toward': 0, with the "
            "thickness in thickness2.",
        ),
    ],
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
        Optional[Toward],
        Field(
            description="Thicken toward the side where this point lies; any other element stands for its centre of "
            "gravity (give a point near the text, on its side, rather than a large solid). The side is "
            "told first, with a trial thickness of 0.1 mm measured against the point; then the thickness is set. "
            "Preferred over direction + point. Same method as Kbe.ThickSurfaceSideOf."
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
            description="Keep it apart from other solids (default): built in KBE_Body when that is empty, else in a "
            "new body <name>_Body. No Boolean with the solids already there (task 82: thickened in PartBody against "
            "the panel solid it failed to update with 'Tangent configurations'), and the side is checked on the "
            "built solid. False: added to the solids of the in-work body."
        ),
    ] = True,
    name: NewName = None,
) -> dict:
    """Thicken a surface into a solid.

    Use: with 'toward' the first thickness grows toward the side of a point, a body / solid (its centre of gravity)
    or a list (their mean, e.g. all text solids). The reference must lie above or below the surface. With direction
    and point instead, the side is told by the surface normal at the point.
    Not for: turning a thick surface already built (catia_orient_toward).
    Output: name, body, side_checked, swapped, direction_line.
    Other side: keep 'toward', give thickness=0 and thickness2=the thickness.
    Placed in: KBE_Body when it holds no solid yet, else a new body <name>_Body (no Boolean with other solids),
    visible; the reference point, its projection and the direction line in KBE_Process, hidden.
    Errors: 'does not project onto the surface': the reference lies beside it; nothing is thickened: ask the user for
    a point above the surface on the side meant, do not retry with another name. 'The side is known, but ... cannot
    be built': the thickness is too large for the surface there; ask for a smaller one.
    Same method as Kbe.ThickSurfaceSideOf.
    """
    if thickness + thickness2 <= 0:
        raise ValidationError_("Give a thickness above 0 on at least one side.")
    doc, part = s.part_doc()
    # before the reference point, its projection and the new body: a taken name left them behind (assistant log 12-27)
    if name and s.name_taken(part, name):
        raise ValidationError_(
            f"An object named {name!r} already exists.", hint="Leave name out, or choose another name."
        )
    name = name or s.free_name(part, "Thick")
    side, info = 0, {}
    if toward is not None:
        if direction is not None:
            raise ValidationError_("Give either toward or direction + point, not both.")
        target = _toward_point(s, toward, name)
        info |= {"toward": toward, "toward_point": target}
        if thickness != thickness2:
            info["toward_foot"] = [
                round(v, 3) for v in _toward_foot(s, doc, part, target, refs.resolve(s, doc, part, surface))
            ]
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
        body = s.ensure_work_body(part, new_solid=True)
        if int(body.Shapes.Count) > 0:
            own = f"{name}_Body"
            body = part.Bodies.Add()
            body.Name = s.free_name(part, own) if s.name_taken(part, own) else own
            part.InWorkObject = body
        info["body"] = str(body.Name)
    r = refs.resolve(s, doc, part, surface)
    sided = toward is not None and thickness != thickness2
    built = (TRIAL_THICKNESS, 0.0) if sided else (thickness, thickness2)
    with FeatureBuilder(s, doc, part, label="ThickSurface", name=name, expect="add", new_solid=True) as fb:
        thick = fb.track(part.ShapeFactory.AddNewThickSurface(r, side, *built))
        out = fb.commit(surface=surface, **info)
    if sided:
        pt = refs.resolve(s, doc, part, out["toward_point"])
        foot = out.pop("toward_foot")
        out |= _orient_thick(s, doc, part, thick, r, pt, out["toward_point"], thickness, thickness2, foot, new=True)
        before, after = out["volume_mm3"]["before"], s.volume_mm3(doc, part, fb.body)  # not the trial's
        out["volume_mm3"] = {
            "before": before,
            "after": after and round(after, 4),
            "delta": after and round(after - (before or 0.0), 4),
        }
    elif body is not None and direction is not None and thickness != thickness2:
        out |= _check_thick_side(s, doc, part, body, thick, r, direction, thickness > thickness2)
    return out


def _toward_point(s: Session, toward: str | list[str], label: str | None) -> str:
    """The point the thick grows toward: the element itself when it is a point, else a point at its centre of
    gravity (<label>_Toward, hidden, in ThickConstruction)."""
    from .fixture_ops import _point_or_cog
    from .gsd import catia_gsd_point
    from .support import _hide, _xyz

    try:
        _xyz(s, toward)
        return toward
    except Exception:  # noqa: BLE001 - not a point: a point at its centre of gravity
        pass
    xyz = _point_or_cog(s, toward)
    name = None
    if label:  # assistant log 12-27: a retry after a failed check met the point of the first try
        _, part = s.part_doc()
        name = f"{label}_Toward"
        for i in range(2, 100):
            try:
                s.find(part, name)
            except Exception:  # noqa: BLE001 - free
                break
            name = f"{label}_Toward_{i}"
    target = catia_gsd_point(s, *xyz, name=name, geo_set="ThickConstruction")["name"]
    _hide(s, target)
    return target


def _toward_foot(s: Session, doc: Any, part: Any, target: str, surface: Any) -> list[float]:
    """The toward point projected onto the surface (normal projection), checked before the thick is built (assistant
    log 12-27: the centre of gravity of a large solid lay beside the surface; the thick and its direction line then
    failed). The projection '<target>_DirFoot' stays in KBE_Directions, hidden, also when it fails (to look at).
    Same as Kbe.TowardFoot."""
    from .gsd import _target_set

    name = f"{target}_DirFoot"
    for i in range(2, 100):
        try:
            s.find(part, name)
        except Exception:  # noqa: BLE001 - free
            break
        name = f"{target}_DirFoot_{i}"
    proj = part.HybridShapeFactory.AddNewProject(refs.resolve(s, doc, part, target), surface)
    proj.Name = name
    _target_set(s, part, DIR_SET).AppendHybridShape(proj)
    try:
        part.UpdateObject(proj)
        foot = list(s.vbs_array(s.spa(doc).GetMeasurable(part.CreateReferenceFromObject(proj)), "GetPoint", 3))
    except Exception as exc:
        raise FeatureError(
            f"{target} does not project onto the surface ({exc}): it lies beside it, not above or below, so the "
            f"side cannot be told. A centre of gravity of a large solid often lies so. {DIR_SET}/{name} is kept.",
            hint="Give a point above the surface on the side meant (e.g. a point on the text over the surface).",
        ) from exc
    finally:
        s.hide(doc, proj)
    return foot


def _refresh(part: Any) -> dict:
    """Update the whole part after a feature was edited in place: UpdateObject(feature) alone leaves its body and the
    part marked "to update" in the tree (designer 12-27, cleared by Local Update). Same as Kbe's Refresh."""
    try:
        part.Update()
        return {}
    except Exception as exc:  # noqa: BLE001 - the feature itself is built and checked
        return {"update_warning": f"The part could not be fully updated: {exc}"}


TRIAL_THICKNESS = 0.1  # mm


def _orient_thick(
    s: Session,
    doc: Any,
    part: Any,
    thick: Any,
    surface: Any,
    pt: Any,
    target: str,
    t1: float,
    t2: float,
    foot: list[float] | None = None,
    new: bool = False,
) -> dict:
    """The side first, then the thickness (designer 12-28; task 87: 15 mm on the surface's own side could not be
    built, so the side was never told). With d the point's distance to the surface, a trial of 0.1 mm (less when the
    point is nearer) on the First Offset leaves it at d - trial when that side faces the point, at d when not; then
    the trial on the Second Offset must bring it nearer, else the point lies beside the surface. The normal line is
    not used: its direction need not match the side CATIA thickens to (task 82, assistant log 12-26). Then t1 is set
    on the side facing the point, t2 on the other, and the distance checked: max(d - t1, 0).
    Same method as Kbe.ThickSurfaceSideOf / Kbe.OrientToward (OrientThick)."""
    spa = s.spa(doc)

    def put(top: float, bottom: float, what: str) -> None:
        thick.TopOffset.Value, thick.BotOffset.Value = float(top), float(bottom)
        try:
            part.UpdateObject(thick)
        except Exception as exc:  # noqa: BLE001
            if new:
                try:
                    part.Inactivate(thick)
                except Exception:  # noqa: BLE001
                    pass
                kept = f"{thick.Name} is kept, deactivated."
            else:
                thick.TopOffset.Value, thick.BotOffset.Value = float(t1), float(t2)
                _refresh(part)
                kept = f"{thick.Name} has its thicknesses back."
            raise FeatureError(f"{what} ({str(exc).splitlines()[0]}). {kept}", hint=_THICK_HINT) from exc

    def measured() -> float:
        return float(spa.GetMeasurable(part.CreateReferenceFromObject(thick)).GetMinimumDistance(pt))

    d = float(spa.GetMeasurable(surface).GetMinimumDistance(pt))
    if d < 0.02:
        put(t1, t2, "The thick cannot be built")
        warning = f"{target} lies on the surface: the side could not be told, the surface's own orientation is used."
        return {"side_checked": False, "warning": warning}
    line: dict = {}
    if foot is not None:
        aim = list(s.vbs_array(spa.GetMeasurable(pt), "GetPoint", 3))
        line = _direction_line(s, doc, part, str(thick.Name), foot, [a - b for a, b in zip(aim, foot, strict=True)])
    trial = min(TRIAL_THICKNESS, d / 2)
    tol = trial / 4
    cannot = f"The surface cannot even be thickened by {trial:.3f} mm: it has a gap, an overlap or a sharp corner"
    put(trial, 0.0, cannot)
    tries = [measured()]
    same = abs(tries[0] - (d - trial)) <= tol
    if not same:
        put(0.0, trial, cannot)
        tries.append(measured())
        if abs(tries[0] - d) > tol or abs(tries[1] - (d - trial)) > tol:
            put(t1, t2, "The side cannot be told, and the thick cannot be built")
            _refresh(part)
            raise FeatureError(
                f"The side cannot be told: the surface is {d:.3f} mm from {target}; a trial of {trial:.3f} mm on each "
                f"side leaves {tries[0]:.3f} / {tries[1]:.3f} mm, one should be {d - trial:.3f}. The point lies beside "
                f"the surface (its nearest point on the surface is on the boundary), not above or below it. "
                f"{thick.Name} is kept in the surface's own orientation to look at.",
                hint="Give a point above the surface on the side meant (e.g. on the solid, over the surface), not a "
                "large solid whose centre of gravity lies beside it; or a new name when trying again.",
            )
    put(
        *((t1, t2) if same else (t2, t1)),
        f"The side is known, but {t1:g} mm toward {target} and {t2:g} mm away from it cannot be built",
    )
    refreshed = _refresh(part)
    good, bad, got = max(d - t1, 0.0), max(d - t2, 0.0), measured()
    if abs(got - good) > max(0.02, abs(good - bad) / 4):
        raise FeatureError(
            f"{target} is {got:.3f} mm from the thick, expected {good:.3f}.", hint="Check the thick in CATIA."
        )
    return (
        {
            "side_checked": True,
            "swapped": not same,
            "distance_to_surface_mm": round(d, 3),
            "trial": {"thickness_mm": round(trial, 3), "measured_mm": [round(x, 3) for x in tries]},
            "expected_mm": round(good, 3),
            "measured_mm": round(got, 3),
        }
        | line
        | refreshed
    )


_THICK_HINT = "Too thick for a tight bend of the surface? Try a smaller thickness, or check the surface in CATIA."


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
    return out | _refresh(part)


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
    with FeatureBuilder(s, doc, part, label="CloseSurface", name=name, expect="add", new_solid=True) as fb:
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
    # the same value is the same side for a pad and a pocket (catia_direction_probe, V5R32, 12-27); set it, because
    # their defaults differ
    pad.DirectionOrientation = int(safe_get(pocket, "DirectionOrientation", enums.PRISM_REGULAR))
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
        "note": "The cutters are pads with the pockets' sketches, limits and direction.",
    }
    if warnings:
        out["warnings"] = warnings
    return out


def _body_of(s: Session, part: Any, feature: Any) -> Any:
    name = str(feature.Name)
    for bname, obj, kind in s.iter_part_objects(part):
        if kind == "shape" and str(obj.Name) == name:
            return next(b for b in iter_collection(part.Bodies) if str(b.Name) == bname)
    raise ValidationError_(f"{name} is not a feature of a body.")


def _vol_cog(s: Session, doc: Any, part: Any, body: Any) -> tuple[float, list[float]]:
    try:
        m = s.spa(doc).GetMeasurable(part.CreateReferenceFromObject(body))
        return float(m.Volume), list(s.vbs_array(m, "GetCOG", 3))
    except Exception:  # noqa: BLE001 - an empty body
        return 0.0, [0.0, 0.0, 0.0]


def _material_cog(s: Session, doc: Any, part: Any, feat: Any) -> list[float]:
    """Centre of gravity of the material a solid feature adds or removes: its body measured with the feature
    inactive and active (the feature stays active)."""
    body = _body_of(s, part, feat)
    part.Inactivate(feat)
    part.Update()
    v0, c0 = _vol_cog(s, doc, part, body)
    part.Activate(feat)
    part.Update()
    v1, c1 = _vol_cog(s, doc, part, body)
    if abs(v1 - v0) < 1e-12:
        raise ValidationError_(f"{feat.Name} changes no volume: no side to tell.")
    return [(v1 * y - v0 * x) / (v1 - v0) for x, y in zip(c0, c1, strict=True)]


def _plane_side(plane: list[float], q: list[float]) -> float:
    return sum((x - y) * z for x, y, z in zip(q, plane[0:3], plane[3:6], strict=True))


DIR_SET = containers.DIR_SET
DIR_LENGTH = 20.0  # mm


def _direction_line(s: Session, doc: Any, part: Any, name: str, start: list[float], vector: list[float]) -> dict:
    """A direction line in place of the Preview arrow (designer 12-26, shared by every side rule): from start along
    vector, DIR_LENGTH mm, '<name>_Dir' with its end points '<name>_DirStart' / '<name>_DirEnd' in the set
    KBE_Directions; all hidden (process data; show them to look). A failure only warns. Same as Kbe.DirectionLine."""
    from .gsd import _target_set

    try:
        n = math.sqrt(sum(v * v for v in vector))
        if n < 1e-9:
            raise ValueError("zero direction")
        end = [a + DIR_LENGTH * b / n for a, b in zip(start, vector, strict=True)]
        hb, hsf = _target_set(s, part, DIR_SET), part.HybridShapeFactory
        made = []
        for xyz, suffix in ((start, "_DirStart"), (end, "_DirEnd")):
            pt = hsf.AddNewPointCoord(*xyz)
            pt.Name = name + suffix
            hb.AppendHybridShape(pt)
            made.append(pt)
        line = hsf.AddNewLinePtPt(*(part.CreateReferenceFromObject(p) for p in made))
        line.Name = name + "_Dir"
        hb.AppendHybridShape(line)
        part.UpdateObject(line)
        for obj in (*made, line):
            s.hide(doc, obj)
        return {"direction_line": f"{DIR_SET}/{name}_Dir"}
    except Exception as exc:  # noqa: BLE001 - the feature is built; the line only helps to look
        return {"direction_line_warning": f"The direction line was not made: {exc}"}


def _plane_line(s: Session, doc: Any, part: Any, name: str, plane: list[float], xyz: list[float], value: int) -> dict:
    """Direction line of a side rule: from the point's projection onto the plane, along the normal for value 0 and
    against it for 1 (the grow / cut direction, or toward the side a split keeps)."""
    n = math.sqrt(sum(v * v for v in plane[3:6])) or 1.0
    u = [v / n for v in plane[3:6]]
    h = sum((a - b) * c for a, b, c in zip(xyz, plane[0:3], u, strict=True))
    start = [a - h * c for a, c in zip(xyz, u, strict=True)]
    return _direction_line(s, doc, part, name, start, [c if value == 0 else -c for c in u])


def _sketch_plane(s: Session, sketch: Any) -> list[float]:
    """Origin and normal (H x V) of a sketch."""
    a = list(s.vbs_array(sketch, "GetAbsoluteAxisData", 9))
    h, v = a[3:6], a[6:9]
    return a[0:3] + [h[1] * v[2] - h[2] * v[1], h[2] * v[0] - h[0] * v[2], h[0] * v[1] - h[1] * v[0]]


def _side_value(plane: list[float], xyz: list[float]) -> int:
    """The direction value that points to the side of xyz, by the direction probe (designer 12-26, V5R32 SP6):
    Pad / Pocket DirectionOrientation 0 grows / cuts along the sketch normal (H x V), 1 against it; solid Split
    SplittingSide 0 keeps the side the plane's normal points to, 1 the other. So: 0 when the point projects onto
    the plane from the normal's side, else 1. Same rule as Kbe.SideValue."""
    hp = _plane_side(plane, xyz)
    if abs(hp) < 1e-3:
        raise ValidationError_("The point lies on the plane: no side to tell.", hint="Give a point off the plane.")
    return 0 if hp > 0 else 1


def _set_and_check(
    s: Session, doc: Any, part: Any, feat: Any, attr: str, plane: list[float], xyz: list[float], same: bool
) -> dict:
    """Set the direction value by the rule, then check it on the built material (_check_material); a flip there
    means the rule did not hold for this feature and is reported."""
    value = _side_value(plane, xyz)
    before = int(getattr(feat, attr))
    if before != value:
        setattr(feat, attr, value)
        part.UpdateObject(feat)

    def flip() -> None:
        setattr(feat, attr, 1 - int(getattr(feat, attr)))

    out = {"basis": "projection", attr: value, "changed": before != value}
    out |= _check_material(s, doc, part, feat, plane, xyz, same, flip)
    if out.get("flipped"):
        out["warning"] = (
            f"The side rule set {attr}={value} but the material was on the wrong side: flipped. Please report this "
            "(the rule comes from the direction probe)."
        )
        out[attr] = int(getattr(feat, attr))
    out |= _plane_line(s, doc, part, str(feat.Name), plane, xyz, int(getattr(feat, attr)))
    return out | _refresh(part)


def _check_material(
    s: Session, doc: Any, part: Any, feat: Any, plane: list[float], xyz: list[float], same: bool, flip: Any
) -> dict:
    """The material a feature adds or removes must lie on the point's side of the plane (same=True: a pad grows
    toward it, a pocket cuts toward it) or on the other side (same=False: a split removes the far side and keeps
    the point's side); else flip() and measure again."""
    hp = _plane_side(plane, xyz)
    if abs(hp) < 1e-3:
        raise ValidationError_("The point lies on the plane: no side to tell.")
    want = 1 if same else -1
    first = _plane_side(plane, _material_cog(s, doc, part, feat))
    if abs(first) < 1e-3:
        return {"side_checked": False, "warning": "The material lies on both sides of the plane."}
    if first * hp * want > 0:
        return {"side_checked": True, "flipped": False}
    flip()
    part.UpdateObject(feat)
    out = {"side_checked": True, "flipped": True}
    if _plane_side(plane, _material_cog(s, doc, part, feat)) * hp * want <= 0:
        out["warning"] = "Still on the wrong side after flipping: check it in CATIA."
    return out


@tool("part", tier="write")
def catia_orient_toward(
    s: Session,
    feature: Annotated[
        str, Field(description="An existing ThickSurface, Pad, Pocket, solid Split or GSD Split, e.g. 'Pocket.2'.")
    ],
    toward: Annotated[
        Toward,
        Field(
            description="A point on the side meant (the side to grow / cut toward, or to keep); any other element "
            "stands for its centre of gravity (give a point near the place meant rather than a large solid)."
        ),
    ],
) -> dict:
    """Turn an existing feature toward the side of a point - one side rule for all (designer 12-26):
    ThickSurface: a trial of 0.1 mm tells which side faces the point, then the two thicknesses are set (_orient_thick).
    Pad / Pocket: the point projected onto the sketch plane gives its side; the direction value is set by the rule
    of the direction probe (_side_value), then checked on the added / removed material. Solid Split (planar
    cutter): the same, keeping the point's side. GSD Split: the kept part on the point's side (same rule as
    catia_gsd_split_keep_side). Measured again after a change; 'warning' when still wrong. Same method as
    Kbe.OrientToward."""
    from .fixture_ops import _keep_side, _plane_ref, _point_or_cog

    doc, part = s.part_doc()
    feat = s.find(part, feature)
    kind = type_name(feat)
    head = {"ok": True, "feature": feature, "type": kind}
    if kind == "ThickSurface":
        target = _toward_point(s, toward, None)
        pt = refs.resolve(s, doc, part, target)
        t1, t2 = float(feat.TopOffset.Value), float(feat.BotOffset.Value)
        if t1 == t2:
            return head | {"side_checked": False, "warning": "Both thicknesses are equal: no side to turn."}
        return (
            head
            | {"basis": "distance", "toward_point": target}
            | _orient_thick(
                s, doc, part, feat, feat.Surface, pt, target, t1, t2, _toward_foot(s, doc, part, target, feat.Surface)
            )
        )
    if kind in ("Pad", "Pocket"):
        plane = _sketch_plane(s, feat.Sketch)
        xyz = _point_or_cog(s, toward)
        return head | _set_and_check(s, doc, part, feat, "DirectionOrientation", plane, xyz, True)
    if kind == "Split":
        plane = _plane_ref(s, feat.Surface)
        if plane is None:
            raise ValidationError_(f"{feature} is cut by a surface that is not planar: no side rule for it.")
        xyz = _point_or_cog(s, toward)
        return head | _set_and_check(s, doc, part, feat, "SplittingSide", plane, xyz, False)
    if kind == "HybridShapeSplit":
        cut = feat.CuttingElem
        return head | _keep_side(
            s, feature, str(safe_get(cut, "DisplayName", "cutting element")), _plane_ref(s, cut), toward
        )
    raise ValidationError_(f"{feature} is a {kind}: only ThickSurface, Pad, Pocket and Split can be turned.")


@tool("part", tier="write")
def catia_direction_probe(s: Session) -> dict:
    """方向对照测试 (designer 12-26): in a NEW part (the open models are not touched), build each kind with known
    geometry and record which side the material goes for each direction value, i.e. what the Preview arrow shows:
    Pad and Pocket on a sketch on the XY plane (sketch normal measured), solid Split by the XY plane, ThickSurface on
    a flat surface in the XY plane (orientation 0 / 1, then the two thicknesses swapped). Sides are told by centres
    of gravity: '+Z' / '-Z'. Every feature is left in the new part to look at; a case that fails records its error
    and the others still run."""
    s.app.Documents.Add("Part")
    doc, part = s.part_doc()
    sf, hsf = part.ShapeFactory, part.HybridShapeFactory
    xy = part.CreateReferenceFromObject(part.OriginElements.PlaneXY)

    def side(z: float) -> str:
        return "+Z" if z > 1e-3 else "-Z" if z < -1e-3 else "0"

    def new_body(name: str) -> Any:
        b = part.Bodies.Add()
        b.Name = name
        part.InWorkObject = b
        return b

    def rect(body: Any, half: float, name: str) -> Any:
        sketches = safe_get(body, "Sketches")
        sk = (body.HybridSketches if sketches is None else sketches).Add(xy)
        sk.Name = name
        f2d = sk.OpenEdition()
        c = [(-half, -half), (half, -half), (half, half), (-half, half)]
        for (x1, y1), (x2, y2) in zip(c, c[1:] + c[:1], strict=True):
            f2d.CreateLine(x1, y1, x2, y2)
        sk.CloseEdition()
        part.UpdateObject(sk)
        return sk

    def block(name: str) -> Any:  # a 40 x 40 x 40 block centred on the XY plane
        b = new_body(name)
        pad = sf.AddNewPad(rect(b, 20, name + "_Sketch"), 20)
        pad.IsSymmetric = True
        part.Update()
        return b

    def body_z(b: Any) -> float:
        return _vol_cog(s, doc, part, b)[1][2]

    cases: dict[str, Any] = {}

    def run(key: str, fn: Any) -> None:
        try:
            cases[key] = fn()
        except Exception as exc:  # noqa: BLE001 - recorded; the next case still runs
            cases[key] = {"error": f"{type(exc).__name__}: {exc}"}

    def prism(kind: str) -> dict:
        b = block("Probe_" + kind) if kind == "Pocket" else new_body("Probe_" + kind)
        sk = rect(b, 5, f"Probe_{kind}_Sketch")
        a = s.vbs_array(sk, "GetAbsoluteAxisData", 9)
        normal = [a[4] * a[8] - a[5] * a[7], a[5] * a[6] - a[3] * a[8], a[3] * a[7] - a[4] * a[6]]
        feat = sf.AddNewPad(sk, 10) if kind == "Pad" else sf.AddNewPocket(sk, 5)
        feat.Name = "Probe_" + kind
        part.Update()
        rows = []
        for _ in range(2):
            z = body_z(b) if kind == "Pad" else _material_cog(s, doc, part, feat)[2]
            rows.append({"DirectionOrientation": int(feat.DirectionOrientation), "material": side(z)})
            feat.DirectionOrientation = 1 - int(feat.DirectionOrientation)
            part.Update()
        feat.DirectionOrientation = rows[0]["DirectionOrientation"]  # left as built
        part.Update()
        return {"sketch_normal": side(normal[2]), "results": sorted(rows, key=lambda r: r["DirectionOrientation"])}

    def split() -> dict:
        b = block("Probe_Split")
        feat = sf.AddNewSplit(xy, 0)
        feat.Name = "Probe_Split"
        part.Update()
        rows = []
        for _ in range(2):
            rows.append({"SplittingSide": int(feat.SplittingSide), "kept": side(body_z(b))})
            feat.SplittingSide = 1 - int(feat.SplittingSide)
            part.Update()
        n = s.vbs_array(s.spa(doc).GetMeasurable(xy), "GetPlane", 9)
        return {"plane_normal": side(n[3] * n[7] - n[4] * n[6]), "results": rows}

    def thick() -> dict:
        hb = part.HybridBodies.Add()
        hb.Name = "Probe_Thick_Geometry"
        line = hsf.AddNewLinePtPt(hsf.AddNewPointCoord(-10, 0, 0), hsf.AddNewPointCoord(10, 0, 0))
        hb.AppendHybridShape(line)
        surf = hsf.AddNewExtrude(line, 10, 0, hsf.AddNewDirectionByCoord(0, 1, 0))
        surf.Name = "Probe_Thick_Surface"
        hb.AppendHybridShape(surf)
        part.Update()
        sref = part.CreateReferenceFromObject(surf)
        rows = []
        for orientation in (0, 1):
            b = new_body(f"Probe_Thick_{orientation}")
            t = sf.AddNewThickSurface(sref, orientation, 3, 0)
            t.Name = f"Probe_Thick_{orientation}"
            part.Update()
            row = {"orientation": orientation, "first_thickness_3_side": side(body_z(b))}
            if orientation == 0:
                t.TopOffset.Value, t.BotOffset.Value = 0.0, 3.0
                part.Update()
                row["after_swapping_thicknesses"] = side(body_z(b))
                t.TopOffset.Value, t.BotOffset.Value = 3.0, 0.0
                part.Update()
            rows.append(row)
        n = s.vbs_array(s.spa(doc).GetMeasurable(sref), "GetPlane", 9)
        return {"surface_measured_normal": side(n[3] * n[7] - n[4] * n[6]), "results": rows}

    def set_sketch() -> dict:  # a pad and a pocket from sketches in a geometrical set, as KBE_Sketch (12-27)
        hb = part.HybridBodies.Add()
        hb.Name = "Probe_Sketch_Set"
        b = new_body("Probe_SetSketch")
        rows = {}
        for kind, half in (("Pad", 20), ("Pocket", 5)):
            sk = rect(hb, half, f"Probe_Set{kind}_Sketch")
            part.InWorkObject = b
            before = s.volume_mm3(doc, part, b) or 0.0
            feat = sf.AddNewPad(sk, 10) if kind == "Pad" else sf.AddNewPocket(sk, 5)
            feat.Name = f"Probe_Set{kind}"
            if kind == "Pad":
                feat.IsSymmetric = True  # material on both sides: the pocket cuts whichever way it goes
            part.Update()
            rows[kind] = round((s.volume_mm3(doc, part, b) or 0.0) - before, 1)
        return {"body": str(b.Name), "sketches_in": str(hb.Name), "volume_change_mm3": rows}

    run("pad", lambda: prism("Pad"))
    run("pocket", lambda: prism("Pocket"))
    run("split", split)
    run("thick_surface", thick)
    run("sketch_in_geometrical_set", set_sketch)
    return {
        "document": str(doc.Name),
        "cases": cases,
        "note": "Send these results to the developer; the features stay in the new part (Preview arrows can be "
        "compared by editing them).",
    }
