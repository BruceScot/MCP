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
def test_cut_keeps_the_side_opposite_to_the_axis_and_flips_when_catia_kept_the_other(tools, s, app, part, monkeypatch):
    cogs = iter([[3.0, 0, 0], [-4.0, 0, 0]])  # CATIA first keeps the +X part: the split is redone flipped
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: next(cogs))
    r = call(tools, s, "catia_cut_by_axis", element="Surf", axis="X", name="SurfCut", geo_set="Out")
    assert r["flipped"] is True and r["kept"] == "negative" and r["centre_along_axis_mm"] == -4
    out = _shapes(app, "Out")
    assert list(out) == ["SurfCut"] and out["SurfCut"].orientation == -1  # the first split was removed
    plane = _shapes(app, fixture_ops.CUT_CONSTRUCTION)[r["plane"]]
    assert plane.args == (1.0, 0.0, 0.0, 0.0)  # through the origin, normal to X

    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0, 0, 2.0])
    r = call(tools, s, "catia_cut_by_axis", element="Surf", axis="Z", keep="positive", name="Up", geo_set="Out")
    assert r["flipped"] is False and r["centre_along_axis_mm"] == 2


def test_extent_along_axis_reads_both_sides(tools, s, app, part, monkeypatch):
    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [10.0, 0, 0])
    monkeypatch.setattr(fixture_ops, "_dist", lambda s, p, e: fixture_ops._FAR - (5 if p.endswith("_P") else 15))
    r = call(tools, s, "catia_extent_along_axis", elements=["Surf"], axis="X")
    assert r["elements"] == [{"element": "Surf", "min_mm": -5, "max_mm": 15, "side": "both"}]
    assert TMP_SET_NAME not in _set_names(app)


# ---------------------------------------------------------------- circles on a surface
@pytest.fixture
def panel(monkeypatch):
    """Panel 100 x 60 mm in XY around the origin, normal +Z."""
    monkeypatch.setattr(frame, "_cog", lambda s, n: [0.0, 0.0, 0.0])
    monkeypatch.setattr(frame, "_xyz", lambda s, n: [0.0, 0.0, 0.0])
    monkeypatch.setattr(frame, "_line_dir", lambda s, n: [0.0, 0.0, 1.0])
    explicit = {"_C1": [0.0, 0.0, 0.0], "_C2": [4.0, 0.0, 0.0]}

    def xyz(s, n):
        m = re.search(r"_C(-?\d+)_(-?\d+)$", n)
        if m:
            return [20.0 * int(m.group(1)), 20.0 * int(m.group(2)), 0.0]
        return explicit[n[n.rindex("_") :]]

    def dist(s, a, b):
        reach = {"_Eu0": 50, "_Eu1": 50, "_Ev0": 30, "_Ev1": 30}
        for k, v in reach.items():
            if a.endswith(k):
                return fixture_ops._FAR - v
        x, y, _ = xyz(s, a)
        return min(50 - abs(x), 30 - abs(y))  # to the boundary

    monkeypatch.setattr(fixture_ops, "_xyz", xyz)
    monkeypatch.setattr(fixture_ops, "_dist", dist)


def test_circle_centres_grid_checked_against_edge_and_spacing(tools, s, app, part, panel):
    r = call(tools, s, "catia_circle_centres", surface="Panel", diameter=10, gap=10, edge_min=2, edge_preferred=8)
    assert r["count"] == 15 and r["rejected"] == []  # 5 x 3 grid, pitch 20
    status = [c["status"] for c in r["centres"]]
    assert status[:3] == ["ok"] * 3 and set(status[3:]) == {"below_preferred_edge"}  # preferred ones first
    assert r["centres"][0]["xyz"] == [0, 0, 0] and r["centres"][1]["nearest_gap_mm"] == 10
    assert TMP_SET_NAME not in _set_names(app)

    r = call(tools, s, "catia_circle_centres", surface="Panel", diameter=10, gap=10, edge_min=6)
    assert r["count"] == 3 and {c["status"] for c in r["rejected"]} == {"too_close_to_edge"}

    r = call(tools, s, "catia_circle_centres", surface="Panel", diameter=10, gap=1, centres=[[0, 0, 3], [4, 0, 3]])
    assert r["count"] == 1 and r["rejected"][0]["status"] == "too_close_to_circle"


def test_circles_on_surface_builds_a_sketch_per_circle_on_the_tangent_plane(tools, s, app, part, panel):
    r = call(
        tools, s, "catia_circles_on_surface", surface="Panel", diameter=10, gap=10, edge_min=6, name="Hole",
    )  # fmt: skip
    assert r["sketches"] == ["Hole_S1", "Hole_S2", "Hole_S3"] and len(r["rejected"]) == 12
    built = _shapes(app, fixture_ops.CIRCLE_CONSTRUCTION)
    assert {"Hole_T1", "Hole_T2", "Hole_T3"} <= set(built)
    assert not [n for n in built if re.search(r"_C-?2_|_C-?\d+_-?1$", n)]  # rejected centres removed
    sketches = {sk.Name: sk for sk in app.ActiveDocument.Part.MainBody.Sketches._items}
    circles = [g.circle for g in sketches["Hole_S2"].GeometricElements._items if hasattr(g, "circle")]
    assert circles == [(r["centres"][1]["xyz"][0], 0.0, 5.0)]  # sketch coordinates of the centre, radius 5


def test_extrude_up_to_an_element_on_one_side(tools, s, app, part):
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P0", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=1, y=0, z=0, name="P1", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P0", end="P1", name="Tan", geo_set="Inputs")
    call(tools, s, "catia_gsd_extrude", profile="Tan", length1=0, length2=20, up_to1="Flat", name="Ex", geo_set="Out")
    ex = _shapes(app, "Out")["Ex"]
    assert ex.FirstLimitType == 2 and ex.FirstUptoElement.target.Name == "Flat"
    assert not hasattr(ex, "SecondLimitType")  # side 2 keeps its length
