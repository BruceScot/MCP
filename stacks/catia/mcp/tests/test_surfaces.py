"""Wireframe and surface tools: what is passed to the HybridShapeFactory, and where the results go."""

import math

import pytest
from pydantic import ValidationError

from catia_mcp.core.errors import ValidationError_

from .conftest import call


def _shapes(app, geo_set="Inputs"):
    hb = app.ActiveDocument.Part.HybridBodies.Item(geo_set)
    return {sh.Name: sh for sh in hb.HybridShapes._items}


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
