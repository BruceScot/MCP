"""Tangent curve on a hem for a checking-fixture support (geometry read-back is replaced: the fake has none)."""

import pytest

from catia_mcp.tools import support

from .conftest import call


@pytest.fixture
def geo(tools, s, monkeypatch):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P0", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=50, y=0, z=0, name="P1", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P0", end="P1", name="Edge", geo_set="Inputs")
    call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=0, name="A", geo_set="Inputs")
    call(tools, s, "catia_gsd_plane_offset", reference="yz", offset=0, name="B", geo_set="Inputs")

    monkeypatch.setattr(support, "_plane_normal", lambda s, n: [0.0, 0.0, 1.0])  # section plane
    monkeypatch.setattr(support, "_line_dir", lambda s, n: [0.0, 1.0, 0.0])  # normal to A -> across = -X
    monkeypatch.setattr(
        support, "_xyz", lambda s, n: [10.0, 0, 0] if "Max" in n else [1.0, 0, 0] if "Min" in n else [0.0, 0, 0]
    )
    true_offset = 7.25

    def dist(s, a, b):
        if a == "Edge":
            return 5.0  # guide -> tangent point (chord)
        doc, part = s.part_doc()
        try:
            shape = support._find(part, a)
        except Exception:  # noqa: BLE001
            return 5.0  # guide -> tangent point (chord)
        if getattr(shape, "PassingPoint", None) is not None:
            return 1.0  # the simulator does not honour PassingPoint: the offset search takes over
        off = getattr(shape, "Offset", None)
        return abs(off - true_offset) if isinstance(off, float) else 0.0

    monkeypatch.setattr(support, "_dist", dist)
    return true_offset


def _names(app, geo_set):
    part = app.ActiveDocument.Part
    hb = next(h for h in part.all_sets() if h.Name == geo_set)
    return [x.Name for x in hb.HybridShapes._items]


def test_tangent_point_is_the_reflect_line_cut_by_the_section_plane(tools, s, app, geo):
    """The designer's manual construction (site 12-19, 0 mm): reflect line of B along the normal to A, 90°."""
    r = call(tools, s, "catia_tangent_point", guide="Edge", surface_a="A", surface_b="B", ratio=0.5)
    assert r["construction"] == "reflect_line" and r["point"].startswith("TgNear")
    part = app.ActiveDocument.Part
    reflect = support._find(part, r["reflect_line"])
    assert reflect.args[2] == 90.0  # angle between the normal to A and B's normal
    assert r["point"] in _names(app, support.CONSTRUCTION)


def test_tangent_point_falls_back_to_the_extremum_and_flags_an_arc_end(tools, s, app, geo, monkeypatch):
    def no_reflect(*a, **kw):
        raise RuntimeError("ReflectLine failed: no solution")

    monkeypatch.setattr(support, "catia_gsd_reflect_line", no_reflect)
    r = call(tools, s, "catia_tangent_point", guide="Edge", surface_a="A", surface_b="B", ratio=0.5)
    assert r["construction"] == "extremum" and r["point"].endswith("Max") and "no solution" in r["reflect_failed"]
    names = _names(app, support.CONSTRUCTION)
    assert r["point"] in names and not any(n.endswith("Min") for n in names)  # the other one is deleted
    assert "warning" not in r
    monkeypatch.setattr(support, "_at_section_end", lambda s, sec, p: True)  # the site's symptom: arc ends only
    r = call(tools, s, "catia_tangent_point", guide="Edge", surface_a="A", surface_b="B", ratio=0.5)
    assert "not a tangency" in r["warning"]


def test_tangent_curve_two_methods(tools, s, app, geo):
    # where CATIA does not honour PassingPoint (here: the simulator), the offset is solved to the point
    r = call(tools, s, "catia_tangent_curve", guide="Edge", surface_a="A", surface_b="B", name="TgPar")  # parallel
    assert abs(r["offset_mm"] - geo) < 1e-3 and r["deviation_mm"] < 1e-3 and r["name"] == "TgPar"
    assert "mode" not in r and len([n for n in _names(app, "Inputs") if n.startswith("Parallel")]) == 0
    assert [c["ratio"] for c in r["check"]] == [0.0, 1.0] and "sweep_line" in r["next"]
    with pytest.raises(Exception, match="parallel"):  # the isoparametric method was removed
        call(tools, s, "catia_tangent_curve", guide="Edge", surface_a="A", surface_b="B", method="isoparametric")

    r = call(
        tools, s, "catia_tangent_curve", guide="Edge", surface_a="A", surface_b="B", method="sections",
        sections=4, name="TgSec", geo_set="Support",
    )  # fmt: skip
    assert len(r["tangent_points"]) == 4 and "TgSec" in _names(app, "Support")


def test_parallel_curve_through_a_point(tools, s, app, geo):
    """Site log 12-19: 'parallel curve on Extract.2 through the intersection point' — offset solved, not guessed."""
    r = call(tools, s, "catia_gsd_parallel_curve", curve="Edge", support="B", through_point="P1", name="ParThrough")
    assert r["name"] == "ParThrough" and abs(r["offset_mm"] - geo) < 1e-3 and r["deviation_mm"] < 1e-3
    # like other GSD tools: type and set given; without geo_set it is not put in the construction set
    assert r["type"] and r["geometrical_set"] == "KBE_Geo" and "ParThrough" in _names(app, "KBE_Geo")


def test_without_geo_set_a_new_element_goes_to_kbe_geo_or_the_set_chosen_with_a_tool(tools, s, app):
    """Designer 12-27: points, curves and surfaces go to KBE_Geo; a set the user puts in work takes precedence."""
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P0", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=1, y=0, z=0, name="P1", geo_set="Support")
    call(tools, s, "catia_gsd_point", x=2, y=0, z=0, name="P2")
    assert _names(app, "Support") == ["P1"] and _names(app, "KBE_Geo") == ["P2"]
    call(tools, s, "catia_set_in_work", name="Inputs")
    call(tools, s, "catia_gsd_point", x=3, y=0, z=0, name="P3")
    call(tools, s, "catia_gsd_point", x=4, y=0, z=0, name="P4", geo_set="Support")
    call(tools, s, "catia_gsd_point", x=5, y=0, z=0, name="P5")
    assert _names(app, "Inputs") == ["P0", "P3", "P5"]


def test_parallel_curve_passes_through_the_tangent_point_by_definition(tools, s, app, geo, monkeypatch):
    """Site task 35: the parallel curve must be defined by guide + B + tangent point (CATIA's Point option), not by a
    distance; the offset search is only the fallback."""
    measure = support._dist

    def dist(s_, a, b):
        _, part = s_.part_doc()
        try:
            shape = support._find(part, a)
        except Exception:  # noqa: BLE001
            return measure(s_, a, b)
        return 0.0 if getattr(shape, "PassingPoint", None) is not None else measure(s_, a, b)

    monkeypatch.setattr(support, "_dist", dist)
    r = call(tools, s, "catia_tangent_curve", guide="Edge", surface_a="A", surface_b="B", name="TgPar")
    assert r["mode"] == "passing_point" and r["name"] == "TgPar" and r["deviation_mm"] == 0.0
    shape = support._find(app.ActiveDocument.Part, "TgPar")
    assert shape.PassingPoint is not None and "offset_mm" not in r
