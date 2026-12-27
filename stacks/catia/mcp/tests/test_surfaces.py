"""Wireframe and surface tools: what is passed to the HybridShapeFactory, and where the results go."""

import math

import pytest
from pydantic import ValidationError

from catia_mcp.core.errors import FeatureError, ValidationError_

from .conftest import call


def _shapes(app):
    return {sh.Name: sh for hb in app.ActiveDocument.Part.all_sets() for sh in hb.HybridShapes._items}


@pytest.fixture
def wire(tools, s):
    """A new part with points P1 (origin), P2 (100,0,0), P3 (0,50,0) and the line L1 = P1-P2 in 'Inputs'."""
    call(tools, s, "catia_new_part")
    for name, xyz in (("P1", (0, 0, 0)), ("P2", (100, 0, 0)), ("P3", (0, 50, 0))):
        call(tools, s, "catia_gsd_point", x=xyz[0], y=xyz[1], z=xyz[2], name=name, geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P1", end="P2", name="L1", geo_set="Inputs")


def test_reference_elements(tools, s, app, wire):
    call(tools, s, "catia_gsd_point_on_curve", curve="L1", value=0.25, name="Q1", geo_set="Inputs")
    call(tools, s, "catia_gsd_point_on_curve", curve="L1", value=30, mode="distance", reverse=True, name="Q2")
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_gsd_point_on_curve", curve="L1", value=1.5)
    call(tools, s, "catia_gsd_line_pt_dir", point="P1", direction=[0, 0, 1], length=50, length_back=10, name="Up")
    call(tools, s, "catia_gsd_line_pt_dir", point="P3", direction="L1", length=20, name="Along")
    with pytest.raises(ValidationError):  # direction is required
        call(tools, s, "catia_gsd_line_pt_dir", point="P1", length=50)
    call(tools, s, "catia_gsd_plane_angle", reference="xy", axis="L1", angle=30, name="Tilted")
    call(tools, s, "catia_gsd_plane_normal", curve="L1", point="Q1", name="Section")
    sh = _shapes(app)
    assert sh["Q1"].ratio == 0.25 and sh["Q1"].orientation is False
    assert sh["Q2"].dist == 30 and sh["Q2"].orientation is True
    assert (sh["Up"].start, sh["Up"].end) == (-10, 50) and sh["Up"].dir.v == (0, 0, 1)
    assert sh["Along"].dir.ref.target is sh["L1"]
    assert sh["Tilted"].angle == 30 and sh["Tilted"].axis.target is sh["L1"]
    assert sh["Section"].curve.target is sh["L1"] and sh["Section"].pt.target is sh["Q1"]


def test_curves(tools, s, app, wire):
    r = call(tools, s, "catia_gsd_circle", center="P1", support="xy", radius=12, name="C1", geo_set="Inputs")
    assert r["geometrical_set"] == "Inputs"
    call(tools, s, "catia_gsd_project", element="P2", support="xy", name="PrN")
    call(tools, s, "catia_gsd_project", element="L1", support="xy", direction=[0, 1, 1], name="PrD")
    call(tools, s, "catia_gsd_intersection", first="L1", second="yz", name="X1")
    sh = _shapes(app)
    assert sh["C1"].r == 12 and sh["C1"].limitation == 1  # whole circle
    assert sh["PrN"].Normal is True and sh["PrD"].Normal is False and sh["PrD"].Direction.v == (0, 1, 1)
    assert sh["X1"].a.target is sh["L1"]


def test_construction_inputs_can_be_hidden(tools, s, app, wire):
    """Points projected onto a surface: the user should see the projected points, not the points before."""
    r = call(tools, s, "catia_gsd_project", element="P2", support="xy", name="OnXY", hide_input=True)
    sh = _shapes(app)
    assert r["hidden"] == ["P2"] and sh["P2"]._hidden and not getattr(sh["OnXY"], "_hidden", False)
    r = call(tools, s, "catia_set_visibility", elements=["P2"], show=True)
    assert r["shown"] == ["P2"] and not sh["P2"]._hidden
    assert call(tools, s, "catia_set_visibility", elements=["P1", "L1"])["hidden"] == ["P1", "L1"]


def test_isometric_is_accepted_as_a_view_name(tools):
    spec = tools["catia_screenshot"]
    assert spec.validate({"view": "isometric"})["view"] == "iso"
    assert spec.validate({"view": "Top"})["view"] == "-z"
    with pytest.raises(Exception):  # noqa: B017 - pydantic error
        spec.validate({"view": "sideways"})


def test_surfaces_and_operations(tools, s, app, wire):
    call(tools, s, "catia_gsd_circle", center="P1", support="yz", radius=5, name="C1")
    call(tools, s, "catia_gsd_circle", center="P2", support="yz", radius=8, name="C2")
    call(tools, s, "catia_gsd_sweep", profile="C1", guide="L1", name="Tube")
    r = call(tools, s, "catia_gsd_loft", sections=["C1", "C2"], name="Cone")
    assert r["sections"] == 2
    call(tools, s, "catia_gsd_loft", sections=["C1", "C2"], guides=["L1"], name="Cone2")
    with pytest.raises(ValidationError):
        call(tools, s, "catia_gsd_loft", sections=["C1"])
    call(tools, s, "catia_gsd_plane_offset", reference="yz", offset=50, name="Mid", geo_set="Inputs")
    call(tools, s, "catia_gsd_split", element="Tube", cutting="Mid", keep_other_side=True, name="Half")
    call(tools, s, "catia_gsd_trim", first="Tube", second="Cone", flip_second=True, name="T")
    call(tools, s, "catia_gsd_symmetry", element="Tube", reference="zx", name="TubeR")
    call(tools, s, "catia_gsd_translate", element="Tube", direction=[1, 0, 0], distance=20, name="TubeM")
    call(tools, s, "catia_gsd_rotate", element="Tube", axis="L1", angle=90, name="TubeRot")
    sh = _shapes(app)
    assert sh["Tube"].profile.target is sh["C1"] and sh["Tube"].guide.target is sh["L1"]
    assert [r.target.Name for r in sh["Cone"].sections] == ["C1", "C2"] and sh["Cone"].guides == []
    assert [r.target.Name for r in sh["Cone2"].guides] == ["L1"]
    assert sh["Half"].orientation == -1 and sh["T"].orient == (1, -1)
    assert sh["TubeR"].ref.target is app.ActiveDocument.Part.OriginElements.PlaneZX
    assert sh["TubeM"].dist == 20 and sh["TubeM"].dir.v == (1, 0, 0)
    assert math.isclose(sh["TubeRot"].angle, 90)


def test_wireframe_toolbar(tools, s, app, wire):
    """Wireframe toolbar commands beyond point / line / plane / circle / spline (site log 12-17: tangent plane)."""
    call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=0, name="Base", geo_set="Inputs")
    call(tools, s, "catia_gsd_point_on_plane", plane="Base", h=10, v=20, name="OnPlane", geo_set="Inputs")
    call(tools, s, "catia_gsd_point_on_plane", plane="Base", h=5, v=0, reference_point="P2", name="OnPlane2")
    call(tools, s, "catia_gsd_point_on_surface", surface="Base", direction=[1, 0, 0], distance=15, name="OnSurf")
    call(tools, s, "catia_gsd_point_between", point1="P1", point2="P2", name="Mid")
    call(tools, s, "catia_gsd_extremum", element="L1", direction=[1, 0, 0], name="Far")
    call(tools, s, "catia_gsd_line_normal", surface="Base", point="P3", length=30, length_back=5, name="Normal")
    call(tools, s, "catia_gsd_line_tangent", curve="L1", point="Mid", length=10, name="Tan")
    call(tools, s, "catia_gsd_line_angle", curve="L1", surface="Base", point="Mid", angle=90, length=40, name="Ang")
    r = call(tools, s, "catia_gsd_polyline", points=["P1", "P2", "P3"], closed=True, name="Tri")
    assert r["vertices"] == 3
    call(tools, s, "catia_gsd_plane_tangent", surface="Base", point="OnPlane", name="TangentPlane")
    call(tools, s, "catia_gsd_plane_through", mode="parallel_through_point", reference="xy", point="P3", name="Par")
    call(tools, s, "catia_gsd_plane_through", mode="point_and_line", point="P3", line1="L1", name="PL")
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_gsd_plane_through", mode="two_lines", line1="L1")
    call(tools, s, "catia_gsd_plane_equation", a=0, b=0, c=1, d=25, name="Z25")
    call(tools, s, "catia_gsd_parallel_curve", curve="L1", support="Base", distance=8, name="L1par")
    call(tools, s, "catia_gsd_corner", element1="L1", element2="Normal", support="Base", radius=3, name="Cor")
    call(tools, s, "catia_gsd_connect_curve", curve1="L1", point1="P2", curve2="Tan", point2="Mid", name="Con")
    call(tools, s, "catia_gsd_helix", axis="L1", start_point="P3", pitch=5, height=50, name="Hx")
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_gsd_spine", guides=["L1"])  # guides alone: CATIA refuses (R30)
    call(tools, s, "catia_gsd_spine", sections=["Base"], guides=["L1"], name="Sp")
    sh = _shapes(app)
    on = sh["OnPlane"].args
    assert on[0].target is sh["Base"] and on[1:] == (10, 20)
    assert sh["OnPlane2"]._type_name == "PointOnPlaneWithReference" and sh["OnPlane2"].args[1].target is sh["P2"]
    assert sh["OnSurf"].args[1].v == (1, 0, 0) and sh["OnSurf"].args[2] == 15
    assert sh["Mid"].args[2] == 0.5 and sh["Far"].args[2] == 1
    assert sh["Normal"].args[2:4] == (-5, 30)
    assert [a[1].target.Name for a in sh["Tri"].added] == ["P1", "P2", "P3"] and sh["Tri"].Closure is True
    tp = sh["TangentPlane"]
    assert tp._type_name == "PlaneTangent" and tp.args[0].target is sh["Base"] and tp.args[1].target is sh["OnPlane"]
    assert sh["Par"]._type_name == "PlaneOffsetPt" and sh["PL"]._type_name == "Plane1Line1Pt"
    assert sh["Z25"].args == (0, 0, 1, 25)
    assert sh["Con"].args[3] == 1 and sh["Hx"].args[3:5] == (5, 50)
    assert sh["PL"].args[0].target is sh["L1"] and sh["PL"].args[1].target is sh["P3"]  # line first
    assert sh["Cor"].args[4:6] == (1, -1)
    assert [a[0] for a in sh["Sp"].added] == ["AddSection", "AddGuide"]


def test_surfaces_and_operations_toolbars(tools, s, app, wire):
    call(tools, s, "catia_gsd_sphere", center="P1", radius=20, name="Ball", geo_set="Inputs")
    call(tools, s, "catia_gsd_cylinder", center="P1", radius=5, direction=[0, 0, 1], length1=30, name="Cyl")
    call(tools, s, "catia_gsd_healing", elements=["Ball", "Cyl"], name="Healed")
    call(tools, s, "catia_gsd_boundary", surface="Cyl", name="Edge")
    call(tools, s, "catia_gsd_extract", element="Cyl", propagation="tangent", name="Ex")
    call(tools, s, "catia_gsd_shape_fillet", surface1="Ball", surface2="Cyl", radius=2, flip2=True, name="F")
    call(tools, s, "catia_gsd_scaling", element="Ball", center="P1", ratio=2, name="Big")
    call(tools, s, "catia_gsd_affinity", element="Ball", z_ratio=0.5, name="Flat")
    call(tools, s, "catia_gsd_extrapolate", boundary="Edge", element="Cyl", length=10, name="Longer")
    call(tools, s, "catia_gsd_invert_orientation", element="Cyl", name="Inv")
    call(tools, s, "catia_gsd_near", element="Healed", reference="P1", name="Piece")
    sh = _shapes(app)
    assert sh["Ball"].args[2] == 20 and sh["Ball"].Limitation == 1
    assert sh["Cyl"].args[1:4] == (5, 30, 0) and sh["Cyl"].args[4].v == (0, 0, 1)
    assert sh["Healed"].added[0][1].target is sh["Cyl"]
    assert sh["Ex"].PropagationType == 2
    assert sh["F"].args[2:5] == (2, 1, -1)
    assert sh["Big"].args[2] == 2 and sh["Flat"].args[1:] == (1.0, 1.0, 0.5)
    assert sh["Longer"].args[2] == 10 and sh["Inv"].args[1] == -1


def test_batch_steps_may_carry_a_reason(tools, s, app, wire):
    """Some models add "reason" to every batch step (site log 12-17): it is commentary, not an argument."""
    r = call(
        tools,
        s,
        "catia_batch",
        steps=[{"tool": "catia_gsd_point", "args": {"x": 1, "y": 2, "z": 3, "reason": "输入点"}}],
    )
    assert r["ok"] and r["executed"] == 1


def test_inspect_reads_back_a_built_element(tools, s, app, wire):
    call(tools, s, "catia_gsd_sphere", center="P1", radius=20, name="Ball", geo_set="Inputs")
    sh = _shapes(app)
    sh["Ball"].Radius = 20.0  # the fake keeps raw args; give it the property CATIA exposes
    r = call(tools, s, "catia_gsd_inspect", target="Ball")
    assert r["type"] == "Sphere" and r["values"]["Radius"] == 20.0
    assert "geometry" in r or "geometry_error" in r


def _all_shapes(part):
    return [x for hb in part.all_sets() for x in hb.HybridShapes._items]


def test_r30_fixes(tools, s, app, wire):
    """Field test on V5R30: closed curves, corner sides, point on plane, surface edge fillet."""
    # a closed curve needs a reference point; without one the failure says so
    part = app.ActiveDocument.Part
    part.fail_update_when = lambda p: any(hasattr(x, "ratio") for x in _all_shapes(p))
    with pytest.raises(FeatureError) as e:
        call(tools, s, "catia_gsd_point_on_curve", curve="L1", value=0.5)
    assert "reference_point" in str(e.value)
    part.fail_update_when = None
    call(tools, s, "catia_gsd_point_on_curve", curve="L1", value=0.5, reference_point="P1", name="Half")
    assert _shapes(app)["Half"]._type_name == "PointOnCurveWithReferenceFromPercent"

    # corner: the sides CATIA refuses are skipped
    part.fail_update_when = lambda p: any(x._type_name == "Corner" and x.args[4:6] != (-1, 1) for x in _all_shapes(p))
    r = call(tools, s, "catia_gsd_corner", element1="L1", element2="L1", support="xy", radius=3, name="Cor")
    assert (r["orientation1"], r["orientation2"]) == (-1, 1)
    part.fail_update_when = None

    # point on plane never up to date (R30): built by coordinates instead
    part.IsUpToDate = lambda obj: getattr(obj, "_type_name", "") != "PointOnPlane"
    call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=5, name="Pz", geo_set="Inputs")
    _shapes(app)["Pz"].plane_data = (0.0, 0.0, 5.0, 1, 0, 0, 0, 1, 0)
    r = call(tools, s, "catia_gsd_point_on_plane", plane="Pz", h=10, v=20, name="OnPz", geo_set="Inputs")
    on = _shapes(app)["OnPz"]
    assert on._type_name == "Point" and on.xyz == (10.0, 20.0, 5.0) and r["warnings"]

    # surface edge fillet comes from ShapeFactory and lands in the geometrical set
    call(tools, s, "catia_gsd_edge_fillet", edge="L1", radius=2, name="EF", geo_set="Inputs")
    assert _shapes(app)["EF"].args[1:] == (1, 2)


def test_sweep_line_with_surfaces_and_template_instance(tools, s, app, wire, tmp_path):
    """Support along a part edge: line sweep normal to A / tangent to B; adaptive sweep through a PowerCopy."""
    part = app.ActiveDocument.Part
    r = call(tools, s, "catia_gsd_sweep_line", guide="L1", surface="P1", angle=90, length1=15, name="Normal")
    sw = _shapes(app)["Normal"]
    assert sw.Mode == 4 and sw.angles == {1: 90} and sw.lengths == {1: 15, 2: 0} and r["solution"] == 1
    assert sw.FirstGuideSurf is not None

    # tangency: CATIA refuses solution 1 here, the next one is kept
    part.fail_update_when = lambda p: any(getattr(x, "Mode", 0) == 5 and x.SolutionNo == 1 for x in _all_shapes(p))
    r = call(tools, s, "catia_gsd_sweep_line", guide="L1", surface="P1", mode="tangency_surface", name="Tan")
    assert r["solution"] == 2 and _shapes(app)["Tan"].Mode == 5
    part.fail_update_when = None

    s.cfg.workdir = tmp_path  # the template must be inside CATIA_MCP_WORKDIR (like every opened file)
    (tmp_path / "support.CATPart").write_text("x")
    outside = tmp_path.parent / "support.CATPart"
    outside.write_text("x")
    with pytest.raises(Exception, match="outside CATIA_MCP_WORKDIR"):
        call(tools, s, "catia_instantiate_template", template_path=str(outside), template_name="S", inputs={})
    r = call(
        tools, s, "catia_instantiate_template", template_path=str(tmp_path / "support.CATPart"),
        template_name="SupportSweep", inputs={"Guide": "L1", "SurfaceA": "P1"}, geo_set="Support",
    )  # fmt: skip
    assert r["ok"] and r["template"] == "SupportSweep" and len(r["created"]) == 2
    from .fake_catia import InstanceFactory

    assert set(InstanceFactory.log[-1][1]) == {"Guide", "SurfaceA"}
    with pytest.raises(Exception, match="not found"):
        call(tools, s, "catia_instantiate_template", template_path="support.CATPart", template_name="X", inputs={})


def test_split_keeps_the_side_touching_an_element(tools, s, app, wire, monkeypatch):
    """Assistant log 12-20: the split kept the side away from the panel; the kept side is now checked."""
    from catia_mcp.tools import gsd

    call(tools, s, "catia_gsd_plane_offset", reference="yz", offset=50, name="Mid", geo_set="Inputs")
    call(tools, s, "catia_gsd_extrude", profile="L1", direction=[0, 0, 1], length1=10, name="Ext")
    touching = {1: 3.0, -1: 0.0}  # CATIA keeps the far side first
    monkeypatch.setattr(gsd, "_touch_mm", lambda s, n, o: touching[_shapes(app)[n].orientation])
    r = call(tools, s, "catia_gsd_split", element="Ext", cutting="Mid", keep_touching="L1", name="Kept")
    assert r["flipped"] is True and r["touching_mm"] == 0 and _shapes(app)["Kept"].orientation == -1
    assert [n for n in _shapes(app) if n.startswith("Kept")] == ["Kept"]  # flipped in place, not rebuilt
    touching = {1: 3.0, -1: 2.0}
    r = call(tools, s, "catia_gsd_split", element="Ext", cutting="Mid", keep_touching="L1", name="Kept2")
    assert "warning" in r and r["basis"] == "nearer" and _shapes(app)["Kept2"].orientation == -1
    # assistant log 12-26: the text solid touches both sides; the plane decides by its centre of gravity
    from catia_mcp.tools import fixture_ops

    touching = {1: 0.0, -1: 0.0}
    monkeypatch.setattr(fixture_ops, "_plane_of", lambda s, n: [50, 0, 0, 1, 0, 0])
    cogs = {"L1": [20, 0, 0], "Kept3": None}
    monkeypatch.setattr(
        fixture_ops,
        "_point_or_cog",
        lambda s, n: cogs[n] or [80 if _shapes(app)["Kept3"].orientation == 1 else 20, 0, 0],
    )
    r = call(tools, s, "catia_gsd_split", element="Ext", cutting="Mid", keep_touching="L1", name="Kept3")
    assert r["basis"] == "plane" and _shapes(app)["Kept3"].orientation == -1  # the side of L1's centre
    monkeypatch.setattr(fixture_ops, "_plane_of", lambda s, n: None)
    with pytest.raises(Exception, match="Both sides"):
        call(tools, s, "catia_gsd_split", element="Ext", cutting="Mid", keep_touching="L1", name="Kept4")


def test_edit_flips_a_split_and_changes_extrude_limits(tools, s, app, wire):
    call(tools, s, "catia_gsd_plane_offset", reference="yz", offset=50, name="Mid", geo_set="Inputs")
    call(tools, s, "catia_gsd_extrude", profile="L1", direction=[0, 0, 1], length1=10, length2=5, name="Ext")
    call(tools, s, "catia_gsd_split", element="Ext", cutting="Mid", name="Half")
    sh = _shapes(app)
    sh["Half"].inverted = 0
    sh["Half"].InvertOrientation = lambda: setattr(sh["Half"], "inverted", sh["Half"].inverted + 1)
    r = call(tools, s, "catia_gsd_edit", target="Half", flip=True)
    assert r["changed"] == ["kept side"] and sh["Half"].inverted == 1
    ext = sh["Ext"]
    ext.Orientation, ext.FirstLimitType, ext.SecondLimitType, ext.FirstUptoElement = True, 1, 1, None
    ext.BeginOffset, ext.EndOffset = type("L", (), {"Value": 10})(), type("L", (), {"Value": 5})()
    r = call(tools, s, "catia_gsd_edit", target="Ext", flip=True, up_to1="Mid", length2=30)
    assert r["changed"] == ["direction", "limit 1 up to Mid", "limit 2 = 30.0 mm"]
    assert ext.Orientation is False and ext.FirstLimitType == 2 and ext.FirstUptoElement.target is sh["Mid"]
    assert ext.EndOffset.Value == 30
    with pytest.raises(ValidationError_, match="extrude only"):
        call(tools, s, "catia_gsd_edit", target="Half", length1=5)
    with pytest.raises(ValidationError_, match="Nothing to change"):
        call(tools, s, "catia_gsd_edit", target="Ext")


def test_a_line_sketch_becomes_lines_sharing_their_corners_and_stray_lines_are_left_out(tools, s, app):
    """Designer 12-24: the datum copy of a frame sketch projected to nothing or to one open piece; a sketch of lines is
    rebuilt as 3D lines sharing their corner points (4 for a rectangle), with no datum fallback."""
    from catia_mcp.tools import gsd

    rect = {"type": "rectangle", "x": 0, "y": 0, "width": 80, "height": 50, "centered": True}
    stray = {"type": "line", "x1": 200, "y1": 200, "x2": 210, "y2": 200}
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_create_sketch", support="xy", elements=[rect, stray], name="Frame")
    r = gsd.catia_gsd_sketch_to_curve(s, "Frame")
    assert r["how"] == "lines" and r["segments"] == 4 and r["corners"] == 4 and r["closed"]
    assert len(r["left_out"]) == 1
    hb = next(h for h in app.ActiveDocument.Part.all_sets() if h.Name == "Frame_Curve_Pieces")
    names = [x.Name for x in hb.HybridShapes._items]
    assert sorted(n for n in names if "_P" in n) == [f"Frame_Curve_P{k}" for k in (1, 2, 3, 4)]
    assert hb._hidden


@pytest.mark.parametrize("picked", [["edge#1", "edge#2"], ["face#1", "face#2"], ["edge@0,-25,0", "edge@0,25,0"]])
def test_join_extracts_edges_and_faces_of_a_solid_first(tools, s, app, wire, monkeypatch, picked):
    """Rule G04: they cannot be joined directly; elements that stand on their own are used as they are."""
    from catia_mcp.core.com import unwrap
    from catia_mcp.tools import gsd_toolbars

    from . import fake_catia

    _, part = s.part_doc()
    fake_catia.add_box_topology(unwrap(s.work_body(part)), 80, 50, 20)
    extract, taken = gsd_toolbars.catia_gsd_extract, []

    def extracting(s, element, *a, **kw):
        taken.append(element)
        return extract(s, element, *a, **kw)

    monkeypatch.setattr(gsd_toolbars, "catia_gsd_extract", extracting)
    call(tools, s, "catia_gsd_join", elements=[*picked, "L1"], name="J")
    assert taken == picked
    pieces = next(h for h in app.ActiveDocument.Part.all_sets() if h.Name == "J_Pieces")
    assert [x.Name for x in pieces.HybridShapes._items] == ["J_Pieces_1", "J_Pieces_2"] and pieces._hidden
    assert "J" in _shapes(app)
