"""Faces on both sides of a guide, merged per side (hem support); thick surface in vehicle axes."""

import contextlib

import pytest

from catia_mcp.core.com import unwrap
from catia_mcp.core.errors import FeatureError
from catia_mcp.tools import fixture_ops, support

from . import fake_catia
from .conftest import call


@pytest.fixture
def scene(tools, s, monkeypatch):
    """Two guide pieces; panel faces face#3 (piece 1) and face#5 (piece 2), one flange face#4 along both."""
    call(tools, s, "catia_new_part")
    doc, part = s.part_doc()
    body = unwrap(s.work_body(part))
    fake_catia.add_box_topology(body, 80, 50, 20)
    faces = body._topology["face"]
    faces += [fake_catia.Reference(body, "face", (x, 0, 10)) for x in (10, 20, 30)]  # face#3..5
    for name, x in (("P0", 0), ("P1", 50), ("P2", 100)):
        call(tools, s, "catia_gsd_point", x=x, y=0, z=0, name=name, geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P0", end="P1", name="G1", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P1", end="P2", name="G2", geo_set="Inputs")
    on = {"Along1": {2, 3}, "Along2": {3, 4}}  # face indexes (0-based) through the points of each piece
    on |= {"G1": on["Along1"], "G2": on["Along2"]}  # the guide pieces touch the same faces

    def dist(self, other):
        name = str(getattr(self.ref.target, "Name", ""))
        hit = on.get(name.split("_")[0], set())
        return 0.0 if any(other is faces[i] for i in hit) else 40.0

    monkeypatch.setattr(fake_catia.Measurable, "GetMinimumDistance", dist)
    width = {2: 300.0, 3: 6.0, 4: 450.0}  # panel, flange (hem strip), panel
    along = {2: 50, 3: 100, 4: 50}  # mm of guide along each face; both pieces are 50 mm long
    monkeypatch.setattr(
        fixture_ops, "_area", lambda s, ref: next(w * along[i] for i, w in width.items() if unwrap(ref) is faces[i])
    )
    monkeypatch.setattr(fixture_ops, "_length", lambda s, curve: 50.0)
    return on, width


def _set(app, name):
    hb = next(h for h in app.ActiveDocument.Part.all_sets() if h.Name == name)
    return [x.Name for x in hb.HybridShapes._items]


def test_edge_faces_lists_each_side_along_several_guide_pieces(tools, s, app, scene):
    r = call(tools, s, "catia_edge_faces", edges=["G1", "G2"], samples=2)
    assert r["faces"] == ["face#3", "face#4", "face#5"] and "warning" not in r
    assert [x["faces"] for x in r["samples"]] == [["face#3", "face#4"]] * 2 + [["face#4", "face#5"]] * 2


def test_edge_faces_when_catia_cannot_measure_from_the_edge(tools, s, app, scene, monkeypatch):
    """V5R34 SP6 (12-27): distances fail from the picked edge and work from a point; SP3 does not need the points."""
    as_sp3 = call(tools, s, "catia_edge_faces", edges=["G1", "G2"])
    plain = fake_catia.Measurable.GetMinimumDistance

    def sp6(self, other):
        if str(getattr(self.ref.target, "Name", "")) in ("G1", "G2"):
            raise RuntimeError("The method GetMinimumDistance failed")
        return plain(self, other)

    monkeypatch.setattr(fake_catia.Measurable, "GetMinimumDistance", sp6)
    assert call(tools, s, "catia_edge_faces", edges=["G1", "G2"]) == as_sp3

    def one_of_two(self, other):
        if str(getattr(self.ref.target, "Name", "")) == "G2":
            raise RuntimeError("The method GetMinimumDistance failed")
        return plain(self, other)

    monkeypatch.setattr(fake_catia.Measurable, "GetMinimumDistance", one_of_two)
    assert call(tools, s, "catia_edge_faces", edges=["G1", "G2"]) == as_sp3

    def nothing(self, other):
        raise RuntimeError("The method GetMinimumDistance failed")

    monkeypatch.setattr(fake_catia.Measurable, "GetMinimumDistance", nothing)
    with pytest.raises(FeatureError, match="cannot measure.*GetMinimumDistance failed"):
        call(tools, s, "catia_edge_faces", edges=["G1", "G2"])


def _picked(a, b):
    face = "Face:(Brp:(ThickSurface.1;1:(Brp:(GSMBiDim.1;%{})));None:();Cf14:());"
    return (
        f"Selection_REdge:(Edge:({face.format(a)}{face.format(b)}None:(Limits1:();Limits2:());Cf14:());"
        "ThickSurface.1_ResultOUT;Z0;G11486)"
    )


def test_the_faces_beside_a_picked_edge_come_from_its_name_when_nothing_is_measured(tools, s, app, monkeypatch):
    """Site 12-28: only the last resort; faces taken by name gave wrong widths where the searched ones had worked."""
    names = [
        f"Selection_RSur:(Face:(Brp:(ThickSurface.1;1:(Brp:(GSMBiDim.1;%{n})));None:();Cf14:());"
        "ThickSurface.1_ResultOUT;Z0;G11486)"  # the form CATIA gives the same face when it is picked (task 82)
        for n in (26, 25, 33)
    ]
    assert fixture_ops.refs.edge_face_names(_picked(26, 25)) == names[:2]
    assert fixture_ops.refs.edge_face_names("Line.1") == []
    call(tools, s, "catia_new_part")
    known = {n: object() for n in names}
    monkeypatch.setattr(fixture_ops, "_owner_body", lambda s, part, guides: "PartBody")
    monkeypatch.setattr(
        fixture_ops.refs, "resolve", lambda s, doc, part, n: known.setdefault(n, object()) if "%99" not in n else {}[n]
    )
    monkeypatch.setattr(fixture_ops.refs, "topology", lambda *a, **k: [object()])
    monkeypatch.setattr(fixture_ops, "catia_gsd_point_on_curve", lambda s, g, r, name, geo_set: {"name": name})
    monkeypatch.setattr(s, "spa", lambda doc: type("Spa", (), {"GetMeasurable": lambda self, r: Area()})())

    class Area:
        Area = 1.0  # and no GetMinimumDistance

    r = call(tools, s, "catia_edge_faces", edges=[_picked(26, 25), _picked(33, 25)], samples=2)
    assert r["faces"] == names and "warning" not in r
    assert [x["faces"] for x in r["samples"]] == [names[:2]] * 2 + [[names[2], names[1]]] * 2
    assert fixture_ops._faces_by_name(s, [_picked(26, 25), "Line.1"]) == {}
    assert fixture_ops._faces_by_name(s, [_picked(26, 99)]) == {}  # a name CATIA does not know: searched


def test_the_width_of_a_face_is_its_area_over_the_guide_along_it(s, monkeypatch):
    """Task 4 (12-27): V5R34 SP6 gave perimeters that made hem strips 157 mm wide. Values measured on SP3."""
    monkeypatch.setattr(fixture_ops, "_area", lambda s, ref: ref)
    monkeypatch.setattr(fixture_ops, "_length", lambda s, g: {"G1": 171.03, "G2": 60.0}[g])
    monkeypatch.setattr(fixture_ops, "_perimeter", lambda s, ref: 0.0)  # not measurable
    rows = [{"guide": "G1", "faces": ["flange", "panel"]}] * 3 + [{"guide": "G2", "faces": ["strip", "panel"]}] * 2
    r = fixture_ops._widths(s, {"flange": 537.2, "panel": 4633.6, "strip": 180.0}, rows, {"G1": 3, "G2": 3})
    assert r["flange"]["width_mm"] == pytest.approx(3.14, abs=0.01)  # 3.086 from the perimeter on SP3
    assert r["panel"]["along_guide_mm"] == pytest.approx(171.03 + 40)  # a point on a joint is left out
    assert r["strip"]["width_mm"] == pytest.approx(4.5)

    # site 12-28: a flange much longer than the guide beside it; the perimeter tells the sides, the guide does not
    monkeypatch.setattr(fixture_ops, "_perimeter", lambda s, ref: {6000.0: 4006.0, 9000.0: 420.0}[ref])
    r = fixture_ops._widths(s, {"flange": 6000.0, "panel": 9000.0}, rows[:3], {"G1": 3})
    assert r["flange"]["width_mm"] == pytest.approx(3.0, abs=0.01) and r["panel"]["width_mm"] > 42
    # SP6 task 4: the perimeters tell nothing, the guide does
    monkeypatch.setattr(fixture_ops, "_perimeter", lambda s, ref: {537.2: 6.8, 4633.6: 37.5}[ref])
    r = fixture_ops._widths(s, {"flange": 537.2, "panel": 4633.6}, rows[:3], {"G1": 3})
    assert r["flange"]["width_mm"] == pytest.approx(3.14, abs=0.01)


def test_edges_along_a_curve_are_found_by_their_middle_when_the_edge_cannot_be_measured(tools, s, app, monkeypatch):
    call(tools, s, "catia_new_part")
    doc, part = s.part_doc()
    body = unwrap(s.work_body(part))
    fake_catia.add_box_topology(body, 80, 50, 20)
    for name, y in (("On", 0), ("Off", 30)):
        call(tools, s, "catia_gsd_point", x=0, y=y, z=0, name=name, geo_set="Inputs")

    def dist(self, other):
        if self.ref.kind == "edge":
            raise RuntimeError("The method GetMinimumDistance failed")
        return abs(self.ref.target.xyz[1] - other.target.xyz[1])

    monkeypatch.setattr(fake_catia.Measurable, "GetMinimumDistance", dist)
    edges = fixture_ops.refs.topology(s, doc, part, "edge", "PartBody", unique=True)
    want = [f"edge#{i}@PartBody" for i, e in enumerate(edges, 1) if abs(unwrap(e).point[1]) < 0.01]
    got = fixture_ops._edges_along(s, "PartBody", "On", "Off")
    assert got == want and 0 < len(got) < len(edges)


def test_flange_sides_merges_the_faces_of_each_side(tools, s, app, scene):
    r = call(tools, s, "catia_flange_sides", guides=["G1", "G2"])
    assert (r["guide_copy"], r["panel"], r["flange"]) == ("Flange_Guide", "Flange_Panel", "Flange_Flange")
    assert [f["face"] for f in r["panel_faces"]] == ["face#3", "face#5"]
    assert [f["face"] for f in r["flange_faces"]] == ["face#4"]
    assert _set(app, "FlangeSupport") == ["Flange_Guide", "Flange_Panel", "Flange_Flange"]
    assert _set(app, "Flange_Construction") == [
        "Flange_Guide1",
        "Flange_Guide2",
        "Flange_Panel1",
        "Flange_Panel2",
        "Flange_Strip",
    ]
    assert all(h.Name != "__mcp_tmp__" for h in app.ActiveDocument.Part.all_sets())
    with pytest.raises(Exception, match="already exists"):
        call(tools, s, "catia_flange_sides", guides=["G1", "G2"])


def test_the_flange_takes_the_next_faces_outwards(tools, s, app, scene, monkeypatch):
    """Designer 12-28: the faces beside the guide are only a part of the flange; one more layer belongs to it."""
    seen = {}

    def outer(s, strip, guide, scope, known):
        seen.update(strip=strip, guide=guide, known=known)
        doc, part = s.part_doc()
        return {"face#1": fixture_ops.refs.topology(s, doc, part, "face", None, unique=True)[0]}

    plain = fixture_ops._outer_faces
    monkeypatch.setattr(fixture_ops, "_outer_faces", outer)
    r = call(tools, s, "catia_flange_sides", guides=["G1", "G2"])
    assert seen == {"strip": "Flange_Strip", "guide": "Flange_Guide", "known": ["face#3", "face#4", "face#5"]}
    assert (r["flange"], r["strip"], r["outer_faces"]) == ("Flange_Flange", "Flange_Strip", ["face#1"])
    assert "warning" not in r and _set(app, "Flange_Construction")[-2:] == ["Flange_Strip", "Flange_Outer1"]

    # nothing further out: the faces beside the guide alone, and it is said
    monkeypatch.setattr(fixture_ops, "_outer_faces", plain)
    r = call(tools, s, "catia_flange_sides", guides=["G1", "G2"], name="F2")
    assert (
        r["flange"] == "F2_Flange"
        and r["outer_faces"] == []
        and r["strip"] is None
        and "only the faces" in r["warning"]
    )


def test_the_outer_faces_lie_across_the_outward_edges(s, monkeypatch):
    """Rectangles (x along the guide, y across it): the strip beside the guide, the flange beyond it, and the strip
    that runs on past the guide's end, which is not outwards."""
    import types

    boxes = {
        "face#1": (0, 20, -50, 0),  # panel
        "face#2": (0, 20, 0, 1.5),  # strip
        "face#3": (0, 20, 1.5, 30),  # the flange beyond
        "face#4": (0, 20, 30, 60),  # a second layer: not taken
        "face#5": (20, 40, 0, 1.5),  # along the hem past the guide
    }
    edges = [(0, 20, 0, 0), (0, 20, 1.5, 1.5), (0, 0, 0, 1.5), (20, 20, 0, 1.5)]
    named = {"Strip": boxes["face#2"], "Guide": edges[0]}

    def gap(a, b):
        return max(a[0] - b[1], b[0] - a[1], a[2] - b[3], b[2] - a[3], 0)

    class Meas:
        def __init__(self, box):
            self.box = box

        def GetMinimumDistance(self, other):
            return gap(self.box, other)

    @contextlib.contextmanager
    def temp_points(doc, part, points):
        yield [(x, x, y, y) for x, y, _ in points]

    monkeypatch.setattr(s, "part_doc", lambda: (None, None))
    monkeypatch.setattr(s, "spa", lambda doc: types.SimpleNamespace(GetMeasurable=Meas))
    monkeypatch.setattr(s, "temp_points", temp_points)
    monkeypatch.setattr(
        s,
        "vbs_array",
        lambda m, *_: [m.box[0], m.box[2], 0, sum(m.box[:2]) / 2, sum(m.box[2:]) / 2, 0, m.box[1], m.box[3], 0],
    )
    monkeypatch.setattr(fixture_ops.refs, "resolve", lambda s, doc, part, n: named[n])
    monkeypatch.setattr(
        fixture_ops.refs,
        "topology",
        lambda s, d, p, kind, scope, unique: edges if kind == "edge" else list(boxes.values()),
    )
    assert list(fixture_ops._outer_faces(s, "Strip", "Guide", None, ["face#1", "face#2"])) == ["face#3"]
    assert fixture_ops._outer_faces(s, "Strip", "Guide", None, ["Selection_RSur:(Face:(A);X;Z0;G1)"]) == {}


def test_flange_sides_asks_to_adjust_the_guide(tools, s, app, scene):
    on, width = scene
    width[3] = 200.0  # the faces at piece 1 are of similar width (no hem strip there)
    with pytest.raises(FeatureError, match="similar width") as e:
        call(tools, s, "catia_flange_sides", guides=["G1", "G2"])
    assert "调整引导线" in str(e.value.hint)
    width[3] = 6.0
    on["Along2"] = {4}  # piece 2 is not on a boundary between two faces at its points
    r = call(tools, s, "catia_edge_faces", edges=["G1", "G2"])
    assert "调整引导线" in r["warning"]
    with pytest.raises(FeatureError, match="not on the boundary"):
        call(tools, s, "catia_flange_sides", guides=["G1", "G2"], name="F2")


def test_thick_surface_direction_in_vehicle_axes(tools, s, app, monkeypatch):
    import types

    from catia_mcp.tools import part_design

    call(tools, s, "catia_new_product", part_number="Asm")
    call(tools, s, "catia_add_new_part", part_number="P1")
    comp = app.ActiveDocument.Product.Products.Item("P1.1")
    comp.Position.SetComponents([0, 1, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0])  # part turned 90 deg about Z
    app.ActiveEditor = types.SimpleNamespace(ActiveObject=s.find_document("P1.CATPart").Part)
    call(tools, s, "catia_gsd_plane_offset", reference="zx", offset=0, name="S", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P", geo_set="Inputs")
    monkeypatch.setattr(support, "_line_dir", lambda s, n: [0.0, -1.0, 0.0])  # normal: part -Y = vehicle +X
    monkeypatch.setattr(support, "_xyz", lambda s, n: (0.0, 0.0, 0.0))
    gap = types.SimpleNamespace(GetMinimumDistance=lambda o: 0.0)
    monkeypatch.setattr(s, "spa", lambda doc: types.SimpleNamespace(GetMeasurable=lambda r: gap))
    marks = []
    monkeypatch.setattr(part_design, "_toward_mark", lambda s, xyz, label: marks.append(xyz) or "P")
    monkeypatch.setattr(part_design, "_orient_thick", lambda *a, **k: {})
    r = call(tools, s, "catia_thick_surface", surface="S", thickness=3, direction=[1, 0, 0], point="P", axes="vehicle")
    assert marks == [[0.0, -1.0, 0.0]] and "P1.1" in r["axes"]
    with pytest.raises(Exception, match="lies in the surface"):
        call(tools, s, "catia_thick_surface", surface="S", thickness=3, direction=[1, 0, 0], point="P")


def test_faces_are_searched_in_the_body_the_picked_edge_belongs_to(tools, s, app):
    """Site 12-20: the edge was on PartBody's ThickSurface.1 while Body.3 was in work; nothing was found there."""
    from .test_modeling import RECT

    call(tools, s, "catia_new_part")
    call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="S1")
    call(tools, s, "catia_pad", sketch="S1", length=10, name="ThickSurface.1")
    call(tools, s, "catia_new_body", name="Body.3")
    doc, part = s.part_doc()
    edge = "Selection_REdge:(Edge:(Face:(Brp:(ThickSurface.1;1:(Brp:(GSMBiDim.1;%26)));None:();Cf14:()));Z0;G1)"
    assert fixture_ops._owner_body(s, part, [edge]) == "KBE_Body"
    assert fixture_ops._owner_body(s, part, ["Line.1"]) is None


def test_flange_support_works_on_the_joined_guide_with_one_section(tools, s, app, scene, monkeypatch):
    """Site 12-21: two picked curves got points all along each one, and only the first got a support. The chain
    must join them and take a single section on the joined curve."""
    calls = {"tangent": [], "parallel": [], "extrapolate": [], "join": []}

    def tangent(s, guide, a, b, ratio, tag, strip=None):
        calls["tangent"].append((guide, a, b, ratio))
        return {"point": f"X{ratio}", "construction": "reflect_line"}

    def parallel(s, guide, b, point, name, geo_set=None):
        calls["parallel"].append((guide, b, point))
        return {"name": name, "deviation_mm": 0.0}

    join = fixture_ops.catia_gsd_join

    def joining(s, elements, name=None, geo_set=None):
        if name == "Flange":
            calls["join"].append(list(elements))
            return {"name": name}
        return join(s, elements, name=name, geo_set=geo_set)

    monkeypatch.setattr(fixture_ops, "_tangent_point", tangent)
    monkeypatch.setattr(fixture_ops, "_parallel_through", parallel)
    monkeypatch.setattr(fixture_ops, "_dist", lambda s, a, b: 0.0)
    monkeypatch.setattr(fixture_ops, "catia_gsd_split", lambda s, e, c, keep_touching, name, geo_set: {"name": name})
    monkeypatch.setattr(fixture_ops, "_edges_along", lambda s, surf, curve, away: [f"edge#2@{surf}", f"edge#5@{surf}"])
    monkeypatch.setattr(
        fixture_ops,
        "catia_gsd_extrapolate",
        lambda s, b, e, length, name, geo_set: calls["extrapolate"].append((b, e, length)) or {"name": name},
    )
    monkeypatch.setattr(fixture_ops, "catia_gsd_join", joining)

    r = call(tools, s, "catia_flange_support", guides=["G1", "G2"], length=15)
    assert r["guide_copy"] == "Flange_Guide" and r["guide_pieces"] == 2
    assert calls["tangent"][0] == ("Flange_Guide", "Flange_Panel", "Flange_Flange", 0.5)  # one section, joined guide
    assert [c[3] for c in calls["tangent"][1:]] == [0.0, 1.0]  # only the end checks besides it
    assert calls["parallel"] == [("Flange_Guide", "Flange_Flange", "X0.5")]
    # task 36: one extrapolation along the whole cut (the parallel curve), not one per edge
    assert calls["extrapolate"] == [("Flange_Pra", "Flange_C", 15)] and r["extrapolated_by"] == "parallel"
    assert calls["join"] == [["Flange_D", "Flange_C"]] and r["result"] == "Flange"
    assert [c["distance_mm"] for c in r["check"]] == [0.0, 0.0]
    assert [w for w in r["warnings"] if "only the faces beside" not in w] == []


def test_flange_support_falls_back_to_the_joined_edges_then_edge_by_edge(monkeypatch):
    made, deleted = [], []

    def extrapolate(s, b, e, length, name, geo_set):
        if b in refuse:
            raise RuntimeError("Extrapolate failed")
        made.append((b, name))
        return {"name": name}

    monkeypatch.setattr(fixture_ops, "catia_gsd_extrapolate", extrapolate)
    monkeypatch.setattr(fixture_ops, "catia_gsd_join", lambda s, el, name, geo_set: {"name": name})
    monkeypatch.setattr(fixture_ops, "_delete", lambda s, n: deleted.append(n))
    monkeypatch.setattr(fixture_ops, "keep_failed", lambda s: contextlib.nullcontext())
    aside = []
    monkeypatch.setattr(fixture_ops, "_set_aside", lambda s, n, new: aside.append(new))
    refuse = {"Pra"}
    assert fixture_ops._extrapolate_along(None, "Pra", ["e1", "e2"], "C", 5, "F_D", "Cons") == (["F_D"], "joined")
    assert made == [("F_D_Edge", "F_D")]
    refuse = {"Pra", "F_D_Edge"}
    made.clear()
    out = fixture_ops._extrapolate_along(None, "Pra", ["e1", "e2"], "C", 5, "F_D", "Cons")
    assert out == (["F_D1", "F_D2"], "edges")
    assert deleted == [] and aside == ["F_D_Failed_parallel", "F_D_Failed_parallel", "F_D_Failed_joined"]  # kept


def test_a_point_on_a_joint_of_the_guide_is_skipped_not_an_error():
    """Task 40: several picked guides (or one joined curve): a point on the joint touches three faces."""
    rows = [{"guide": "G", "ratio": 0.25, "faces": ["a", "b"]}, {"guide": "G", "ratio": 0.5, "faces": ["a", "b", "c"]}]
    assert fixture_ops._not_two(rows) == [] and fixture_ops._two_sided(rows) == rows[:1]
    assert fixture_ops._not_two([{"guide": "G", "ratio": 0.5, "faces": ["a"]}])
    assert fixture_ops._picked_edge("Selection_REdge:(Edge:(Face:(Brp:(X;1))))")
    assert not fixture_ops._picked_edge("KBE_G0")


def test_a_z_cut_cuts_the_guide_then_the_flange_at_the_point_z(monkeypatch):
    """Plane Z = the point's Z; the guide keeps its midpoint side, the flange the new guide's side."""
    made = []
    monkeypatch.setattr(
        fixture_ops,
        "catia_gsd_plane_equation",
        lambda s, a, b, c, d, name, geo_set: made.append((a, b, c, d, geo_set)) or {"name": name},
    )
    monkeypatch.setattr(fixture_ops, "catia_gsd_point_on_curve", lambda s, curve, ratio, name, geo_set: {"name": name})
    splits = []
    monkeypatch.setattr(
        fixture_ops,
        "catia_gsd_split",
        lambda s, e, cut, keep_touching, name, geo_set: splits.append((e, cut, keep_touching)) or {"name": name},
    )
    g, f, at, plane = fixture_ops._cut_flange(None, "F_Guide", "F_Flange", "Z", [1.0, 2.0, 460.0], "F", "FCons", "Out")
    assert made == [(0.0, 0.0, 1.0, 460.0, "Out")] and at == 460.0 and (g, f, plane) == ("F_GZ", "F_FZ", "F_CPZ")
    assert splits == [("F_Guide", "F_CPZ", "F_MidZ"), ("F_Flange", "F_CPZ", "F_MidZ2")]


def test_a_distance_catia_refuses_is_measured_the_other_way_round(tools, s, app, monkeypatch):
    """Site 12-28: 'The method GetMinimumDistance failed' stopped a program without naming the elements."""
    call(tools, s, "catia_new_part")
    for name, x in (("A", 0), ("B", 7)):
        call(tools, s, "catia_gsd_point", x=x, y=0, z=0, name=name, geo_set="Inputs")
    plain = fake_catia.Measurable.GetMinimumDistance
    refused = {"A"}

    def dist(self, other):
        if str(self.ref.target.Name) in refused:
            raise RuntimeError("The method GetMinimumDistance failed")
        return plain(self, other)

    monkeypatch.setattr(fake_catia.Measurable, "GetMinimumDistance", dist)
    assert call(tools, s, "catia_measure_distance", a="A", b="B")["distance_mm"] == 7
    refused.add("B")
    with pytest.raises(FeatureError, match="between A and B, in either direction.*GetMinimumDistance failed"):
        call(tools, s, "catia_measure_distance", a="A", b="B")
