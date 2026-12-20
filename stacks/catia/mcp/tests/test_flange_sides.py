"""Faces on both sides of a guide, merged per side (hem support); thick surface in vehicle axes."""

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
    monkeypatch.setattr(
        fixture_ops, "_width", lambda s, ref: next(w for i, w in width.items() if unwrap(ref) is faces[i])
    )
    return on, width


def _set(app, name):
    hb = next(h for h in app.ActiveDocument.Part.HybridBodies._items if h.Name == name)
    return [x.Name for x in hb.HybridShapes._items]


def test_edge_faces_lists_each_side_along_several_guide_pieces(tools, s, app, scene):
    r = call(tools, s, "catia_edge_faces", edges=["G1", "G2"], samples=2)
    assert r["faces"] == ["face#3", "face#4", "face#5"] and "warning" not in r
    assert [x["faces"] for x in r["samples"]] == [["face#3", "face#4"]] * 2 + [["face#4", "face#5"]] * 2


def test_flange_sides_merges_the_faces_of_each_side(tools, s, app, scene):
    r = call(tools, s, "catia_flange_sides", guides=["G1", "G2"])
    assert (r["guide_copy"], r["panel"], r["flange"]) == ("Flange_Guide", "Flange_Panel", "Flange_Flange")
    assert [f["face"] for f in r["panel_faces"]] == ["face#3", "face#5"]
    assert [f["face"] for f in r["flange_faces"]] == ["face#4"]
    assert _set(app, "FlangeSupport") == ["Flange_Guide", "Flange_Panel", "Flange_Flange"]
    assert _set(app, "FlangeConstruction") == ["Flange_Guide1", "Flange_Guide2", "Flange_Panel1", "Flange_Panel2"]
    assert all(h.Name != "__mcp_tmp__" for h in app.ActiveDocument.Part.HybridBodies._items)
    with pytest.raises(Exception, match="already exists"):
        call(tools, s, "catia_flange_sides", guides=["G1", "G2"])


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

    call(tools, s, "catia_new_product", part_number="Asm")
    call(tools, s, "catia_add_new_part", part_number="P1")
    comp = app.ActiveDocument.Product.Products.Item("P1.1")
    comp.Position.SetComponents([0, 1, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0])  # part turned 90 deg about Z
    app.ActiveEditor = types.SimpleNamespace(ActiveObject=s.find_document("P1.CATPart").Part)
    call(tools, s, "catia_gsd_plane_offset", reference="zx", offset=0, name="S", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P", geo_set="Inputs")
    monkeypatch.setattr(support, "_line_dir", lambda s, n: [0.0, -1.0, 0.0])  # normal: part -Y = vehicle +X
    r = call(tools, s, "catia_thick_surface", surface="S", thickness=3, direction=[1, 0, 0], point="P", axes="vehicle")
    assert r["reversed"] is False and "P1.1" in r["axes"]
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
    assert fixture_ops._owner_body(s, part, [edge]) == "PartBody"
    assert fixture_ops._owner_body(s, part, ["Line.1"]) is None
