"""Surface curvature, cut by an axis plane, circles on a surface (geometry read-back replaced: the fake measures
nothing)."""

import math
import re

import pytest

from catia_mcp.core.session import TMP_SET_NAME
from catia_mcp.tools import fixture_ops, frame

from .conftest import call


def _set_names(app):
    return [h.Name for h in app.ActiveDocument.Part.HybridBodies._items]


def _shapes(app, geo_set):
    hb = next(h for h in app.ActiveDocument.Part.HybridBodies._items if h.Name == geo_set)
    return {x.Name: x for x in hb.HybridShapes._items}


@pytest.fixture
def part(tools, s):
    call(tools, s, "catia_new_part")
    for n in ("Flat", "Roll", "Surf", "Panel"):
        call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=0, name=n, geo_set="Inputs")


# ---------------------------------------------------------------- curvature
def _roll(name):
    """Curv2 is a half roll of radius 5 around X (angle by point name); Curv1 is flat (a circle of points)."""
    count = 16
    m = re.match(r"Curv(\d)_(B|M)(\d+)", name)
    if m:
        k = int(m.group(3))
        a = math.pi * k / count if m.group(2) == "B" else math.pi * (k + count / 4) / count
    else:  # the centre
        k, a = 0, math.pi / 2
    if name.startswith("Curv1"):
        b = 2 * math.pi * k / count
        return [100 * math.cos(b), 100 * math.sin(b), 0.0], [0.0, 0.0, 1.0]
    return [0.0, 5 * math.cos(a), 5 * math.sin(a)], [0.0, math.cos(a), math.sin(a)]


def test_surface_curvature_tells_the_flange_from_the_panel(tools, s, app, part, monkeypatch):
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0.0, 0.0, 0.0])
    monkeypatch.setattr(fixture_ops, "_xyz", lambda s, n: _roll(n)[0])
    monkeypatch.setattr(fixture_ops, "_line_dir", lambda s, n: _roll(n.removesuffix("_N"))[1])
    before = _set_names(app)
    r = call(tools, s, "catia_surface_curvature", surfaces=["Flat", "Roll"])
    flat, roll = r["surfaces"]
    assert flat["min_radius_mm"] is None and flat["normal_spread_deg"] == 0 and flat["class"] == "panel"
    assert roll["min_radius_mm"] == pytest.approx(5, abs=1e-3) and roll["class"] == "flange"
    assert roll["normal_spread_deg"] == pytest.approx(180 - 180 / 16, abs=1e-3)
    assert r["most_curved"] == "Roll" and r["flange"] == ["Roll"]
    assert _set_names(app) == before  # nothing left behind

    r = call(tools, s, "catia_surface_curvature", surfaces=["Roll"], flange_radius=4)
    assert r["surfaces"][0]["class"] == "panel"  # the threshold decides


# ---------------------------------------------------------------- cut by an axis
def test_cut_keeps_the_side_the_user_gives_and_flips_when_catia_kept_the_other(tools, s, app, part, monkeypatch):
    cogs = iter([[3.0, 0, 0], [-4.0, 0, 0]])  # CATIA first keeps the +X part: the split is redone flipped
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: next(cogs))
    r = call(tools, s, "catia_cut_by_axis", element="Surf", axis="X", keep="negative", name="SurfCut", geo_set="Out")
    assert r["flipped"] is True and r["kept"] == "negative" and r["kept_by"] == "user"
    assert r["centre_along_axis_mm"] == -4
    out = _shapes(app, "Out")
    assert list(out) == ["SurfCut"] and out["SurfCut"].orientation == -1  # the first split was removed
    plane = _shapes(app, fixture_ops.CUT_CONSTRUCTION)[r["plane"]]
    assert plane.args == (1.0, 0.0, 0.0, 0.0)  # through the origin, normal to X


def test_cut_without_a_side_keeps_the_side_of_the_centre_of_gravity(tools, s, app, part, monkeypatch):
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0, 0, 2.0])  # the element (and the result) above Z = 0
    r = call(tools, s, "catia_cut_by_axis", element="Surf", axis="Z", name="Up", geo_set="Out")
    assert r["kept"] == "positive" and r["kept_by"] == "centre_of_gravity" and r["flipped"] is False

    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0, 0, 0.0])
    with pytest.raises(Exception, match="give 'keep'"):
        call(tools, s, "catia_cut_by_axis", element="Surf", axis="Z", geo_set="Out")


def test_extent_along_axis_reads_both_sides(tools, s, app, part, monkeypatch):
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [10.0, 0, 0])
    monkeypatch.setattr(fixture_ops, "_dist", lambda s, p, e: fixture_ops._FAR - (5 if p.endswith("_P") else 15))
    r = call(tools, s, "catia_extent_along_axis", elements=["Surf"], axis="X")
    assert r["elements"] == [{"element": "Surf", "min_mm": -5, "max_mm": 15, "side": "both"}]
    assert TMP_SET_NAME not in _set_names(app)


# ---------------------------------------------------------------- circles on a surface
HOLE = (30.0, 0.0, 4.0)  # a hole in the panel near the right edge: centre x, y and radius


def _row_point(t):
    """Point at arc length t on the row 13 mm inside the 100 x 60 panel (74 x 34), from (37, 0) anticlockwise."""
    for (x0, y0), (x1, y1) in [((37, 0), (37, 17)), ((37, 17), (-37, 17)), ((-37, 17), (-37, -17)),
                               ((-37, -17), (37, -17)), ((37, -17), (37, 0))]:  # fmt: skip
        seg = math.hypot(x1 - x0, y1 - y0)
        if t <= seg + 1e-9:
            return [x0 + (x1 - x0) * t / seg, y0 + (y1 - y0) * t / seg, 0.0]
        t -= seg
    raise AssertionError(t)


@pytest.fixture
def panel(monkeypatch):
    """Panel 100 x 60 mm in XY around the origin, normal +Z, with a hole of radius 4 at (30, 0)."""
    monkeypatch.setattr(frame, "_cog", lambda s, n: [0.0, 0.0, 0.0])
    monkeypatch.setattr(frame, "_xyz", lambda s, n: [0.0, 0.0, 0.0])
    monkeypatch.setattr(frame, "_line_dir", lambda s, n: [0.0, 0.0, 1.0])
    explicit = {"_C1": [0.0, 0.0, 0.0], "_C2": [4.0, 0.0, 0.0]}

    ratios = {}
    point_on_curve = fixture_ops.catia_gsd_point_on_curve

    def on_curve(s, curve, value, **kw):
        ratios[kw["name"]] = value
        return point_on_curve(s, curve, value, **kw)

    def xyz(s, n):
        if re.search(r"_K\d+$", n):
            return _row_point(216.0 * ratios.get(n, 0.0))  # on the 216 mm row
        return explicit[n[n.rindex("_") :]]

    monkeypatch.setattr(fixture_ops, "catia_gsd_point_on_curve", on_curve)
    monkeypatch.setattr(fixture_ops, "_row_samples", lambda s, row, start, m, tag, g: [
        _row_point(216.0 * j / m) for j in range(m + 1)
    ])  # fmt: skip

    def dist(s, point, boundary):
        x, y, _ = xyz(s, point)
        return min(50 - abs(x), 30 - abs(y), math.hypot(x - HOLE[0], y - HOLE[1]) - HOLE[2])

    monkeypatch.setattr(fixture_ops, "_xyz", xyz)
    monkeypatch.setattr(fixture_ops, "_dist", dist)
    monkeypatch.setattr(fixture_ops, "_length", lambda s, n: 216.0)


def test_circle_centres_along_the_outer_contour_checked_against_holes_and_spacing(tools, s, app, part, panel):
    r = call(
        tools, s, "catia_circle_centres", surface="Panel", diameter=10, gap=10, edge_min=2, edge_preferred=8,
        spacing_tolerance=0,
    )  # fmt: skip
    first = r["rejected"][0]
    assert first["xyz"] == [37.0, 0.0, 0.0] and first["status"] == "too_close_to_edge"  # next to the hole
    # designer 12-23: the points, rejected ones too, are kept (hidden) to look at the process
    kept = _shapes(app, fixture_ops.CIRCLE_CHECK)
    assert first["point"] == "Hc1_K0" and "Hc1_K0" in kept and "Hc1_Row0" in kept
    assert next(h for h in app.ActiveDocument.Part.HybridBodies._items if h.Name == fixture_ops.CIRCLE_CHECK)._hidden
    assert r["count"] >= 6 and all(c["status"] == "ok" and c["edge_gap_mm"] == 8 for c in r["centres"])
    assert all(c["nearest_gap_mm"] is None or c["nearest_gap_mm"] >= 10 for c in r["centres"])
    assert {c["status"] for c in r["rejected"][1:]} <= {"too_close_to_circle"}  # across a corner
    gaps = [c["nearest_gap_mm"] for c in r["centres"][1:]]
    assert max(gaps) - min(gaps) < 1.5  # equal straight distances: corners do not leave holes in the row
    assert TMP_SET_NAME not in _set_names(app)

    r = call(
        tools, s, "catia_circle_centres", surface="Panel", diameter=10, gap=1, spacing_tolerance=0,
        centres=[[0, 0, 3], [4, 0, 3]],
    )  # fmt: skip
    assert r["count"] == 1 and r["rejected"][0]["status"] == "too_close_to_circle"

    strict = call(
        tools, s, "catia_circle_centres", surface="Panel", diameter=2, gap=3, spacing_tolerance=0,
        centres=[[0, 0, 3], [4, 0, 3]],
    )  # fmt: skip
    assert strict["count"] == 1
    relaxed = call(
        tools, s, "catia_circle_centres", surface="Panel", diameter=2, gap=3, spacing_tolerance=1.5,
        centres=[[0, 0, 3], [4, 0, 3]],
    )  # fmt: skip
    assert relaxed["count"] == 2 and relaxed["centres"][1]["nearest_gap_mm"] == 2.0


def test_circle_centres_when_the_surface_centre_does_not_project_onto_it(tools, s, app, part, panel, monkeypatch):
    """Task 57: the centre of gravity of the picked surface did not project onto it (Project.2 / .3 failed); the
    nearest point of its boundary and the normal there are used instead."""

    def no_projection(*a, **k):
        raise fixture_ops.FeatureError("Project failed: The method UpdateObject failed")

    xyz = fixture_ops._xyz
    monkeypatch.setattr(fixture_ops, "_axes", no_projection)
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0.0, 0.0, 5.0])
    monkeypatch.setattr(fixture_ops, "_line_dir", lambda s, n: [0.0, 0.0, 1.0])
    monkeypatch.setattr(fixture_ops, "_xyz", lambda s, n: [0.0, -30.0, 0.0] if n.endswith("_CenterB") else xyz(s, n))
    r = call(tools, s, "catia_circle_centres", surface="Panel", diameter=10, gap=10, edge_min=2, edge_preferred=8)
    assert r["count"] >= 6


def test_a_closed_curve_on_the_surface_is_an_inner_boundary(tools, s, app, part, panel, monkeypatch):
    """Designer 12-23: a whole surface plus a closed curve on it (the lettering frame): the hole is cut by the curve,
    the piece touching the outer edge is kept, and centres inside the curve are rejected."""
    splits = []

    def record(s, element, cutting, **kw):  # the fake cannot measure the side: the holed surface keeps the name
        splits.append((element, cutting, kw.get("keep_touching")))
        return {"name": element}

    dist = fixture_ops._dist
    monkeypatch.setattr(fixture_ops, "catia_gsd_split", record)
    # the point in the upper row's middle lies inside the frame (off the holed surface)
    frame_off = {"Panel": 0.0, "outer": 5.0}  # the frame lies on the panel, 5 mm from its outer edge

    def fake_dist(s, a, b):
        if a == "Frame":
            return frame_off["outer"] if b.endswith("_Outer0") else frame_off["Panel"]
        if b == "Panel":  # off the holed surface: inside the frame
            x, y, _ = fixture_ops._xyz(s, a)
            return 5.0 if y > 16 and abs(x) < 12 else 0.0
        return dist(s, a, b)

    monkeypatch.setattr(fixture_ops, "_dist", fake_dist)
    args = {
        "surface": "Panel", "diameter": 10, "gap": 10, "edge_min": 2, "edge_preferred": 8, "spacing_tolerance": 0,
        "inner_boundaries": ["Frame"],
    }  # fmt: skip
    r = call(tools, s, "catia_circle_centres", **args)
    assert splits == [("Panel", "Frame", "Hc1_Outer0")]
    inside = [c for c in r["rejected"] if c["status"] == "inside_inner_boundary"]
    assert inside and all(c["xyz"][1] > 16 and abs(c["xyz"][0]) < 12 for c in inside)
    assert all(not (c["xyz"][1] > 16 and abs(c["xyz"][0]) < 12) for c in r["centres"])
    assert all("inner_gap_mm" in c for c in r["centres"])  # each circle checked against the inner boundary

    # the inner boundary itself is checked first: closed, on the surface, clear of the outer edge
    monkeypatch.setattr(fixture_ops, "_curve_ends", lambda s, n: ([0.0, 0.0, 0.0], [3.0, 0.0, 0.0]))
    with pytest.raises(Exception, match="not closed"):
        call(tools, s, "catia_circle_centres", **args)
    monkeypatch.setattr(fixture_ops, "_curve_ends", lambda s, n: None)
    frame_off["Panel"] = 2.0
    with pytest.raises(Exception, match="not on the surface"):
        call(tools, s, "catia_circle_centres", **args)
    frame_off["Panel"] = 0.0
    frame_off["outer"] = 0.0
    with pytest.raises(Exception, match="touches the outer edge"):
        call(tools, s, "catia_circle_centres", **args)


def test_circles_on_surface_puts_all_circles_in_one_sketch_normal_to_the_direction(tools, s, app, part, panel):
    r = call(
        tools, s, "catia_circles_on_surface", surface="Panel", diameter=10, gap=10, edge_min=2, edge_preferred=8,
        name="Hole",
    )  # fmt: skip
    assert r["sketch"] == "Hole_Sketch" and r["direction"] == [0, 0, 1]  # default: the surface normal
    built = _shapes(app, fixture_ops.CIRCLE_CONSTRUCTION)
    assert built[r["plane"]].args == (0.0, 0.0, 1.0, 0.0) and "Hole_K0" in built  # process data is kept...
    sets = app.ActiveDocument.Part.HybridBodies
    construction = next(
        sets.Item(i) for i in range(1, sets.Count + 1) if sets.Item(i).Name == fixture_ops.CIRCLE_CONSTRUCTION
    )
    assert construction._hidden  # ...and hidden
    sketch = next(sk for sk in app.ActiveDocument.Part.MainBody.Sketches._items if sk.Name == "Hole_Sketch")
    circles = [g.circle for g in sketch.GeometricElements._items if hasattr(g, "circle")]
    assert circles == [(c["xyz"][0], c["xyz"][1], 5.0) for c in r["centres"]]

    r = call(
        tools, s, "catia_circles_on_surface", surface="Panel", diameter=10, gap=10, direction=[0, 0, -2], name="H2",
    )  # fmt: skip
    assert r["direction"] == [0, 0, -1]


def test_circle_sketches_builds_one_sketch_per_centre_on_a_plane_through_it(tools, s, app, part, panel, monkeypatch):
    # designer 12-25: each plane is tangent to the surface at its centre; the fake's tangent plane faces -Z and the
    # direction [0, 0, 1] only says which side is outward
    monkeypatch.setattr(fixture_ops, "_plane_normal", lambda s, name: [0.0, 0.0, -1.0])
    args = {
        "surface": "Panel", "radius": 1, "spacing": 0, "direction": [0, 0, 1], "edge_min": 2,
        "centres": [[0, 0, 3], [4, 0, 3]], "name": "Dot",
    }  # fmt: skip
    r = call(tools, s, "catia_circle_sketches", **args)
    assert [x["sketch"] for x in r["sketches"]] == ["Dot_Sketch1", "Dot_Sketch2"]
    assert [x["plane"] for x in r["sketches"]] == ["Dot_Plane1", "Dot_Plane2"]
    planes = _shapes(app, "Dot_Construction")
    assert [planes[f"Dot_Plane{i}"]._type_name for i in (1, 2)] == ["PlaneTangent", "PlaneTangent"]
    assert [x["normal"] for x in r["sketches"]] == [[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]]
    construction = next(h for h in app.ActiveDocument.Part.HybridBodies._items if h.Name == "Dot_Construction")
    assert construction._hidden
    sketches = list(app.ActiveDocument.Part.MainBody.Sketches._items)
    assert [sk.Name for sk in sketches if sk.Name.startswith("Dot_")] == ["Dot_Sketch1", "Dot_Sketch2"]
    circles = [
        g.circle
        for sk in sketches
        if sk.Name.startswith("Dot_")
        for g in sk.GeometricElements._items
        if hasattr(g, "circle")
    ]
    # designer 12-24: each sketch's axis is set with its origin at the centre, so each circle is at (0, 0) there
    assert circles == [(0.0, 0.0, 1.0), (0.0, 0.0, 1.0)]
    origins = [sk.axis_data[:3] for sk in sketches if sk.Name.startswith("Dot_")]
    assert origins == [[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]]

    r = call(tools, s, "catia_circle_sketches", **dict(args, centres=[[0, 0, 3]], replace=True))
    assert r["count"] == 1 and [x["sketch"] for x in r["sketches"]] == ["Dot_Sketch1"]
    # designer 12-23: the earlier result is kept, renamed and hidden, not deleted
    assert r["kept_old"] == "Dot_Old1"
    sketches = app.ActiveDocument.Part.MainBody.Sketches._items
    names = [sk.Name for sk in sketches if sk.Name.startswith("Dot_")]
    assert names == ["Dot_Old1_Sketch1", "Dot_Old1_Sketch2", "Dot_Sketch1"]
    old = next(h for h in app.ActiveDocument.Part.HybridBodies._items if h.Name == "Dot_Old1_Construction")
    assert old._hidden and "Dot_Plane1" in _shapes(app, "Dot_Old1_Construction")
    with pytest.raises(Exception, match="already exist"):
        call(tools, s, "catia_circle_sketches", **args)


def test_circle_sketches_reuse_the_set_the_query_filled(tools, s, app, part, panel, monkeypatch):
    """Tasks 61 / 62: the recipe queries centres into <name>_Construction first; the sketches step then refused
    ('already exist'). A set without sketches is reused; a geometrical set given as the surface is refused."""
    monkeypatch.setattr(fixture_ops, "_plane_normal", lambda s, name: [0.0, 0.0, 1.0])  # the fake has no tangent plane
    call(tools, s, "catia_new_geometrical_set", name="Dot_Construction")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="Dot_K0", geo_set="Dot_Construction")
    args = {
        "surface": "Panel", "radius": 1, "spacing": 0, "direction": [0, 0, 1], "edge_min": 2,
        "centres": [[0, 0, 3], [4, 0, 3]], "name": "Dot",
    }  # fmt: skip
    r = call(tools, s, "catia_circle_sketches", **args)
    assert r["count"] == 2 and r["kept_old"] is None and r["construction"] == "Dot_Construction"
    with pytest.raises(Exception, match="geometrical set"):
        call(tools, s, "catia_circle_centres", surface="Dot_Construction", diameter=2, gap=0)


def test_extrude_up_to_an_element_on_one_side(tools, s, app, part):
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P0", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=1, y=0, z=0, name="P1", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P0", end="P1", name="Tan", geo_set="Inputs")
    call(tools, s, "catia_gsd_extrude", profile="Tan", length1=0, length2=20, up_to1="Flat", name="Ex", geo_set="Out")
    ex = _shapes(app, "Out")["Ex"]
    assert ex.FirstLimitType == 2 and ex.FirstUptoElement.target.Name == "Flat"
    assert not hasattr(ex, "SecondLimitType")  # side 2 keeps its length


def test_a_face_of_a_solid_is_extracted_before_it_is_cut(tools, s, app, part, monkeypatch):
    assert fixture_ops._is_face("face#159@PartBody") and fixture_ops._is_face("Selection_RSur:(Face:(Brp:(Pad.1;1)))")
    assert not fixture_ops._is_face("GSMExtract.2") and not fixture_ops._is_face("Selection_BorderREdge:(BEdge:(...))")
    extracted = []

    def extract(s, ref, propagation, name, geo_set):
        extracted.append((ref, propagation, geo_set))
        return {"name": "Surf"}  # the extract (an existing surface in the fake)

    monkeypatch.setattr(fixture_ops, "catia_gsd_extract", extract)
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0, 0, -1.0])
    r = call(tools, s, "catia_cut_by_axis", element="face#159@PartBody", axis="Z", name="Low", geo_set="Out")
    assert extracted == [("face#159@PartBody", "none", fixture_ops.CUT_CONSTRUCTION)] and r["kept"] == "negative"


def test_circle_centres_move_off_the_surface_along_its_normal(tools, s, app, part, panel, monkeypatch):
    """Designer 12-25: the centre moves 'offset' outward along the surface normal; the sketch plane goes through it,
    normal to the surface normal; the tangent plane and the moved centre are kept."""
    monkeypatch.setattr(fixture_ops, "_plane_normal", lambda s, name: [0.0, 0.0, 1.0])
    r = call(
        tools, s, "catia_circle_sketches",
        surface="Panel", radius=1, spacing=0, edge_min=2, centres=[[0, 0, 3]], name="Dot", offset=2,
    )  # fmt: skip
    shapes = _shapes(app, "Dot_Construction")
    assert shapes["Dot_Plane1"].args == (0.0, 0.0, 1.0, 2.0) and "Dot_Tangent1" in shapes and "Dot_Centre1" in shapes
    assert r["sketches"][0]["centre"] == [0.0, 0.0, 2.0] and r["sketches"][0]["on_surface"] == [0.0, 0.0, 0.0]
