"""Tools that close the gaps against the reference CATIA MCP server: kinematics, knowledgeware, measurement,
part design, surfaces, sketch splines and drafting (fake CATIA)."""

from types import SimpleNamespace

import pytest

from catia_mcp.core.errors import DocumentError, ValidationError_

from .conftest import call
from .test_modeling import _block


@pytest.fixture
def slide(tools, s, app):
    """Product with a fixed rail and a carriage, both with a line along x and a plane containing it."""
    call(tools, s, "catia_new_product")
    prod = app.ActiveDocument.Product
    rail = prod.add_box("Rail.1", (100, 10, 10))
    rail.lines["Guide"] = ((0, 0, 0), (100, 0, 0))
    cart = prod.add_box("Cart.1", (10, 10, 10), (0, 0, 10))
    cart.lines["Track"] = ((0, 0, 0), (10, 0, 0))
    return prod, cart


def test_prismatic_joint_driven_by_length(tools, s, slide):
    prod, cart = slide
    m = call(tools, s, "catia_kin_create_mechanism", fixed_instance="Rail.1", name="Slide")
    assert m["mechanism"] == "Slide" and prod.work_mode == 0
    j = call(
        tools,
        s,
        "catia_kin_add_joint",
        kind="prismatic",
        fixed_instance="Rail.1",
        fixed_line="Rail.1/Inputs/Guide",
        fixed_plane="xy",
        moving_instance="Cart.1",
        moving_line="Track",
        moving_plane="xy",
    )
    assert j["joint"].startswith("Prismatic") and j["dof"] == 0
    r = call(tools, s, "catia_kin_drive", values=[40])
    assert r["commands"][0]["type"] == "CATKinLengthCmd" and r["commands"][0]["value"] == 40
    assert cart.Position._m[9:12] == pytest.approx([40, 0, 10])
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_kin_drive", values=[1, 2])
    [mech] = call(tools, s, "catia_list_mechanisms")["mechanisms"]
    assert mech["fixed_part"] == "Rail.1" and mech["joints"][0]["type"] == "CATKinPrismaticJoint"


def test_joint_needs_a_mechanism(tools, s, slide):
    with pytest.raises(DocumentError):
        call(tools, s, "catia_kin_drive", values=[1])


def test_relations_and_design_table(tools, s, app, tmp_path):
    _block(tools, s)
    s.cfg.workdir = tmp_path
    part = app.ActiveDocument.Part
    call(tools, s, "catia_create_parameter", name="Count", kind="integer", value=4)
    call(tools, s, "catia_create_parameter", name="Label", kind="string", value="A")
    call(tools, s, "catia_create_parameter", name="Width", kind="length", value=10)
    assert [p._type_name for p in part.Parameters._items] == ["IntParam", "StrParam", "Length"]
    sheet = tmp_path / "sizes.txt"
    sheet.write_text("W\tN\n20\t3\n30\t5\n", encoding="utf-8")
    r = call(tools, s, "catia_create_design_table", path="sizes.txt", associations={"W": "Width", "N": "Count"}, row=2)
    assert r["configurations"] == 2 and r["row"] == 2
    assert part.Parameters.Item("Part1\\Width").Value == 30 and part.Parameters.Item("Part1\\Count").Value == 5
    call(tools, s, "catia_create_formula", target="Count", expression="Width / 10")
    rels = call(tools, s, "catia_list_relations")["relations"]
    assert [x["type"] for x in rels] == ["DesignTable", "Formula"] and rels[1]["expression"] == "Width / 10"
    call(tools, s, "catia_delete_relation", name=rels[1]["name"])
    assert len(call(tools, s, "catia_list_relations")["relations"]) == 1
    with pytest.raises(DocumentError):
        call(tools, s, "catia_delete_relation", name="Nope")


def test_bounding_box_and_inertia(tools, s, app):
    _block(tools, s)  # 80 x 50 x 20 block centred on xy
    from .fake_catia import add_box_topology

    add_box_topology(app.ActiveDocument.Part.kbe, 80, 50, 20)
    r = call(tools, s, "catia_bounding_box")
    assert r["min"][1:] == [-25, 0] and r["max"][1:] == [25, 20] and r["edges"] == 12
    call(tools, s, "catia_new_product")
    app.ActiveDocument.Product.add_box("A.1", (10, 10, 10))
    m = call(tools, s, "catia_measure_component", instance="A.1")
    assert len(m["inertia_matrix"]) == 9 and m["inertia_matrix"][0] == m["mass_kg"]


def test_assembly_constraints_are_listed(tools, s, app):
    call(tools, s, "catia_new_product")
    prod = app.ActiveDocument.Product
    from types import SimpleNamespace

    el = SimpleNamespace(DisplayName="A.1/xy plane")
    c = SimpleNamespace(Name="Offset.1", Type=1, Status=0, Dimension=SimpleNamespace(Value=5.0))
    c.GetConstraintElement = lambda i: el
    prod.constraints._add(c)
    [x] = call(tools, s, "catia_list_constraints")["constraints"]
    assert x == {
        "name": "Offset.1",
        "type": "offset",
        "type_code": 1,
        "status": 0,
        "value": 5.0,
        "elements": ["A.1/xy plane", "A.1/xy plane"],
    }


def test_new_part_design_features(tools, s, app):
    _block(tools, s)
    part = app.ActiveDocument.Part
    face = "face#1"
    from .fake_catia import add_box_topology

    add_box_topology(part.kbe, 80, 50, 20)
    assert call(tools, s, "catia_thickness", faces=[face], offset=2)["volume_mm3"]["delta"] == 2000
    assert call(tools, s, "catia_draft", faces=[face, "face#2"], neutral="xy", angle=3)["verified"] is True
    assert part.kbe.Shapes._items[-1].faces[1] is not None
    r = call(tools, s, "catia_split_solid", cutter="yz", keep="negative")
    assert r["volume_mm3"]["delta"] < 0 and part.kbe.Shapes._items[-1].side == 1
    call(tools, s, "catia_create_sketch", support="xy", elements=[{"type": "point", "x": 5, "y": 5}], name="Pts")
    call(tools, s, "catia_user_pattern", feature="Block", positions="Pts", name="UP")
    assert part.kbe.Shapes.Item("UP").positions[0].Name == "Pts"
    call(tools, s, "catia_new_body", name="Tool")
    call(tools, s, "catia_create_sketch", support="xy", elements=[{"type": "circle", "cx": 0, "cy": 0, "r": 5}])
    tool_sketch = part.all_sketches()[-1].Name
    call(tools, s, "catia_pad", sketch=tool_sketch, length=5)
    r = call(tools, s, "catia_boolean", operation="union_trim", body="Tool", target="KBE_Body")
    assert part.kbe.Shapes.Item(r["name"]).tool.Name == "Tool"


def test_surface_to_solid_and_blend(tools, s, app):
    call(tools, s, "catia_new_part")
    for name, xyz in (("P1", (0, 0, 0)), ("P2", (100, 0, 0)), ("P3", (0, 50, 0)), ("P4", (100, 50, 0))):
        call(tools, s, "catia_gsd_point", x=xyz[0], y=xyz[1], z=xyz[2], name=name, geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P1", end="P2", name="L1", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P3", end="P4", name="L2", geo_set="Inputs")
    r = call(tools, s, "catia_gsd_blend", curve1="L1", curve2="L2", name="B")
    shapes = app.ActiveDocument.Part.geo_set("KBE_Geo").HybridShapes
    assert r["name"] == "B" and set(shapes.Item("B").curves) == {1, 2}
    assert call(tools, s, "catia_thick_surface", surface="B", thickness=2)["volume_mm3"]["delta"] == 2000
    assert call(tools, s, "catia_close_surface", surface="B")["verified"] is True


def test_thick_surface_side_follows_the_given_direction(tools, s, app, monkeypatch):
    """Designer 12-28: a direction is told like toward - a point 1 mm off the surface on its side, then the trial."""
    from catia_mcp.tools import part_design, support

    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_plane_offset", reference="yz", offset=0, name="S", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=0, y=7, z=0, name="P", geo_set="Inputs")
    built, checks, marks = [], [], []
    fake = app.ActiveDocument.Part.ShapeFactory
    real = type(fake).AddNewThickSurface
    monkeypatch.setattr(type(fake), "AddNewThickSurface", lambda self, *a: built.append(a[1:]) or real(self, *a))
    monkeypatch.setattr(support, "_line_dir", lambda s, n: [-1.0, 0.0, 0.0])  # surface normal points to -X
    monkeypatch.setattr(support, "_xyz", lambda s, n: (0.0, 7.0, 0.0))
    gap = SimpleNamespace(GetMinimumDistance=lambda o: 0.0)
    monkeypatch.setattr(s, "spa", lambda doc: SimpleNamespace(GetMeasurable=lambda r: gap))
    monkeypatch.setattr(part_design, "_toward_mark", lambda s, xyz, label: marks.append((xyz, label)) or "P")
    monkeypatch.setattr(part_design, "_orient_thick", lambda *a, **k: checks.append(a[7:]) or {"swapped": True})
    r = call(tools, s, "catia_thick_surface", surface="S", thickness=3, direction=[1, 0, 0], point="P", name="A")
    assert marks == [([1.0, 7.0, 0.0], "A")] and built == [(0, 0.1, 0.0)] and r["swapped"]
    assert checks == [(3.0, 0.0, [0.0, 7.0, 0.0])]
    call(tools, s, "catia_thick_surface", surface="S", thickness=3, direction=[-1, 0, 0.2], point="P")
    assert marks[-1][0] == [-1.0, 7.0, 0.0]
    with pytest.raises(Exception, match="lies in the surface"):
        call(tools, s, "catia_thick_surface", surface="S", thickness=3, direction=[0, 1, 0], point="P")
    call(tools, s, "catia_thick_surface", surface="S", thickness=3, thickness2=3, direction=[1, 0, 0], point="P")
    assert built[-1] == (0, 3.0, 3.0) and len(checks) == 2  # the same on both sides: nothing to tell


def test_thick_surface_side_is_told_by_a_trial_before_the_thickness_is_set(monkeypatch):
    """Designer 12-28 (task 87): the side first, on 0.1 mm; the thickness that cannot be built stops with the reason."""
    from types import SimpleNamespace

    from catia_mcp.tools import part_design

    thick = SimpleNamespace(TopOffset=SimpleNamespace(Value=0.1), BotOffset=SimpleNamespace(Value=0.0), Name="T")
    state = {"d": 50.0, "side": "BotOffset", "beside": False, "limit": {}}  # the point lies on the second side
    log = []

    class Measurable:
        def __init__(self, what):
            self.what = what

        def GetMinimumDistance(self, other):  # noqa: N802 - CATIA name
            whats = {self.what, getattr(other, "what", other)}
            if "T" in whats and state.get("refuse") or "F" in whats and state.get("refuse_faces"):
                raise RuntimeError("The method GetMinimumDistance failed")
            if self.what == "S" or state["beside"]:
                return state["d"]
            return max(state["d"] - getattr(thick, state["side"]).Value, 0.0)

    def update(o):
        log.append((thick.TopOffset.Value, thick.BotOffset.Value))
        for side, most in state["limit"].items():
            if getattr(thick, side).Value > most:
                raise RuntimeError("The method UpdateObject failed")

    part = SimpleNamespace(
        CreateReferenceFromObject=lambda o: "T",
        UpdateObject=update,
        Update=lambda: log.append("part"),
        Inactivate=lambda o: log.append("off"),
    )
    measure = SimpleNamespace(GetMeasurable=lambda r: r if isinstance(r, Measurable) else Measurable(r))
    s = SimpleNamespace(spa=lambda doc: measure)

    def orient(t1, t2, new=True):
        log.clear()
        return part_design._orient_thick(s, None, part, thick, Measurable("S"), "Q", "Q", t1, t2, new=new)

    state["limit"] = {"TopOffset": 5.0}  # task 87: 15 mm fits only on the text's side, not on the surface's own
    r = orient(15.0, 0.0)
    assert r["swapped"] and r["trial"]["measured_mm"] == [50.0, 49.9] and r["measured_mm"] == 35.0
    assert log == [(0.1, 0.0), (0.0, 0.1), (0.0, 15.0), "part"]  # never 15 mm on the wrong side
    r = orient(0.0, 5.0)  # away from the point
    assert log[-2] == (5.0, 0.0) and r["measured_mm"] == 50.0
    state["side"] = "TopOffset"
    assert orient(3.0, 0.0)["swapped"] is False and log == [(0.1, 0.0), (3.0, 0.0), "part"]
    with pytest.raises(Exception, match="side is known, but 15 mm toward Q.*deactivated"):
        orient(15.0, 0.0)
    assert log[-1] == "off"
    with pytest.raises(
        Exception, match="thicknesses back"
    ):  # an existing thick (catia_orient_toward) is left as it was
        thick.TopOffset.Value, thick.BotOffset.Value = 0.0, 15.0
        state["side"] = "BotOffset"
        state["limit"] = {"BotOffset": 5.0, "TopOffset": 20.0}
        orient(15.0, 0.0, new=False)
    assert (thick.TopOffset.Value, thick.BotOffset.Value) == (15.0, 0.0)

    # site 12-28 (SP3): the solid is not measured as a whole: the nearest of its faces
    state["limit"], state["refuse"] = {}, True
    monkeypatch.setattr(part_design.refs, "topology", lambda *a: [Measurable("F"), Measurable("F")])
    r = orient(15.0, 0.0)
    assert r["swapped"] and r["side_checked"] and r["measured_mm"] == 35.0
    r = orient(60.0, 0.0)  # the point ends up inside: built on the side told, not checked
    assert r["swapped"] and not r["side_checked"] and "not checked" in r["warning"]
    state["refuse_faces"] = True
    with pytest.raises(Exception, match="between T and Q"):
        orient(15.0, 0.0)
    state["refuse"] = state["refuse_faces"] = False

    state["limit"], state["d"] = {}, 0.05  # nearer than the trial, thicker than the distance on both sides
    r = orient(10.0, 5.0)
    assert r["trial"]["thickness_mm"] == 0.025 and r["swapped"] and log[-2] == (5.0, 10.0)
    state["d"], state["beside"] = 224.218, True  # assistant log 12-27: the point beside the surface
    with pytest.raises(Exception, match="beside the surface"):
        orient(15.0, 0.0)
    assert (thick.TopOffset.Value, thick.BotOffset.Value) == (15.0, 0.0) and log[-1] == "part"
    state["d"] = 0.0
    assert orient(3.0, 0.0)["side_checked"] is False
    state["d"], state["limit"] = 50.0, {"TopOffset": 0.0}
    with pytest.raises(Exception, match="cannot even be thickened"):
        orient(3.0, 0.0)


def test_thick_surface_toward_builds_orientation_0_then_checks(tools, s, app, monkeypatch):
    from catia_mcp.tools import part_design

    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_plane_offset", reference="yz", offset=0, name="S", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=50, y=0, z=0, name="Q", geo_set="Inputs")
    sides, checks, built = [], [], []
    fake = app.ActiveDocument.Part.ShapeFactory
    real = type(fake).AddNewThickSurface
    monkeypatch.setattr(
        type(fake), "AddNewThickSurface", lambda self, *a: sides.append(a[1]) or built.append(a[2:]) or real(self, *a)
    )
    monkeypatch.setattr(part_design, "_orient_thick", lambda *a, **k: checks.append(a[4:]) or {"swapped": True})
    monkeypatch.setattr(part_design, "_toward_foot", lambda *a: [0.0, 0.0, 0.0])
    r = call(tools, s, "catia_thick_surface", surface="S", thickness=3, toward="Q", name="T1")
    assert sides == [0] and [c[2:] for c in checks] == [("Q", 3.0, 0.0, [0.0, 0.0, 0.0])]
    assert built == [(0.1, 0.0)]  # the trial
    assert r["toward_point"] == "Q" and r["swapped"] and "toward_foot" not in r

    # assistant log 12-27: "away from it" = the thickness on the second side; thickness=0 was refused
    call(tools, s, "catia_thick_surface", surface="S", thickness=0, thickness2=5, toward="Q", name="T0")
    assert sides.pop() == 0 and checks[-1][3:5] == (0.0, 5.0)
    with pytest.raises(Exception, match="above 0"):
        call(tools, s, "catia_thick_surface", surface="S", thickness=0, toward="Q")

    # assistant log 12-27: a made-up name was taken; the failed call left a body and reference points behind
    part = app.ActiveDocument.Part
    bodies, drawn = part.Bodies.Count, len(checks)
    with pytest.raises(Exception, match="already exists"):
        call(tools, s, "catia_thick_surface", surface="S", thickness=3, toward="Q", name="T1")
    assert part.Bodies.Count == bodies and len(checks) == drawn
    r = call(tools, s, "catia_thick_surface", surface="S", thickness=3, toward="Q")
    assert (r["name"], r["body"]) == ("Thick.1", "Thick.1_Body") and sides.pop() == 0

    def beside(*a):  # assistant log 12-27: the point does not project onto the surface: nothing is built
        raise part_design.FeatureError("Q does not project onto the surface")

    monkeypatch.setattr(part_design, "_toward_foot", beside)
    with pytest.raises(Exception, match="does not project"):
        call(tools, s, "catia_thick_surface", surface="S", thickness=3, toward="Q", name="T2")
    assert sides == [0]
    with pytest.raises(Exception, match="either toward or direction"):
        call(tools, s, "catia_thick_surface", surface="S", thickness=3, toward="Q", direction=[1, 0, 0], point="Q")


def test_sketch_spline(tools, s, app):
    call(tools, s, "catia_new_part")
    r = call(
        tools,
        s,
        "catia_create_sketch",
        elements=[{"type": "spline", "points": [[0, 0], [10, 5], [20, 0]]}],
        name="Curve",
    )
    assert r["elements_drawn"] == 1
    sk = app.ActiveDocument.Part.sketch("Curve")
    [sp] = [g for g in sk.GeometricElements._items if hasattr(g, "control_points")]
    assert sp.control_points == [(0, 0), (10, 5), (20, 0)]


def test_drawing_step_by_step(tools, s, app):
    _block(tools, s)
    part_doc = app.ActiveDocument.Name
    d = call(tools, s, "catia_new_drawing", sheet_size="A3")
    assert d["document"].endswith(".CATDrawing")
    v = call(tools, s, "catia_drawing_add_view", source=part_doc, plane="front_xz", x=100, y=150, name="Front view")
    assert v["view"] == "Front view"
    call(tools, s, "catia_drawing_projection_view", parent="Front view", direction="top", x=100, y=60)
    call(tools, s, "catia_drawing_section_view", parent="Front view", profile=[0, -30, 0, 30], x=250, y=150)
    call(tools, s, "catia_drawing_detail_view", parent="Front view", center_x=0, center_y=0, radius=10, x=250, y=60)
    sheet = app.ActiveDocument.Sheets.ActiveSheet
    defs = {v.Name: v.GenerativeBehavior.definition[0] for v in sheet.Views._items[2:]}
    assert defs == {"Front view": "front", "Top view": "projection", "Section view": "section", "Detail view": "detail"}
    assert sheet.Views.Item("Top view").GenerativeBehavior.definition[2] == 2
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_drawing_add_view", source=part_doc, name="Front view")
    g = call(tools, s, "catia_drawing_generate_dimensions")
    assert g["dimensions"]["Front view"] == 1
    assert call(tools, s, "catia_drawing_list_dimensions", view="Front view")["dimensions"][0]["value"] == 0.0
    view = sheet.Views.Item("Front view")
    from .fake_catia import Obj

    view.GeometricElements._add(Obj("Line"))
    [el] = call(tools, s, "catia_drawing_list_view_geometry", view="Front view")["elements"]
    dim = call(
        tools, s, "catia_drawing_add_dimension", view="Front view", kind="length", elements=[el["name"]], x=0, y=0
    )
    assert dim["value"] == 10.0
    call(tools, s, "catia_drawing_add_text", text="KBE", x=10, y=10)
    assert sheet.Views.Item("Background View").Texts._items[0].Text == "KBE"
    t = call(tools, s, "catia_drawing_add_table", cells=[["Part", "Qty"], ["Block", "1"]], x=300, y=20)
    assert t["rows"] == 2 and sheet.Views.Item("Background View").Tables._items[0].cells[(2, 1)] == "Block"
    with pytest.raises(DocumentError):
        call(tools, s, "catia_drawing_list_dimensions", view="Nope")


def test_sew_surface_and_face_fillet(tools, s, app):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P1", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=100, y=0, z=0, name="P2", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P1", end="P2", name="L1", geo_set="Inputs")
    call(tools, s, "catia_gsd_extrude", profile="L1", direction=[0, 0, 1], length1=20, name="E")
    part = app.ActiveDocument.Part
    call(
        tools,
        s,
        "catia_create_sketch",
        support="xy",
        elements=[{"type": "rectangle", "x": 0, "y": 0, "width": 40, "height": 30}],
    )
    call(tools, s, "catia_pad", sketch=part.all_sketches()[0].Name, length=10)
    r = call(tools, s, "catia_sew_surface", surface="E", flip=True, name="Sew")
    assert r["ok"] and part.kbe.Shapes.Item("Sew").side == 1
    r = call(tools, s, "catia_face_fillet", face1="P1", face2="P2", radius=3, name="FF")
    assert r["ok"] and part.kbe.Shapes.Item("FF").radius == 3


def test_orient_toward_checks_added_or_removed_material_against_the_plane(monkeypatch):
    """Designer 12-26: one side rule for pad / pocket / solid split: the material's side of the plane."""
    from types import SimpleNamespace

    from catia_mcp.tools import part_design

    state = {"flipped": False}
    # the pocket first removes material on +X, the point is on -X
    monkeypatch.setattr(
        part_design, "_material_cog", lambda s, d, p, f: [-5.0, 0, 0] if state["flipped"] else [5.0, 0, 0]
    )
    part = SimpleNamespace(UpdateObject=lambda f: None)
    plane = [0, 0, 0, 1, 0, 0]

    def flip():
        state["flipped"] = True

    r = part_design._check_material(None, None, part, None, plane, [-20, 0, 0], True, flip)  # pocket cuts toward
    assert r["flipped"] is True and "warning" not in r
    state["flipped"] = False
    r = part_design._check_material(None, None, part, None, plane, [-20, 0, 0], False, flip)  # split keeps -X side
    assert r["flipped"] is False  # the removed material is on +X: the point's side is kept
    with pytest.raises(Exception, match="on the plane"):
        part_design._check_material(None, None, part, None, plane, [0, 3, 0], True, flip)


def test_side_rule_sets_the_value_from_the_projection_then_checks(monkeypatch):
    """Designer 12-26 probe: value 0 = along the plane normal (pad grows, pocket cuts, split keeps that side)."""
    from types import SimpleNamespace

    from catia_mcp.tools import part_design

    plane = [0, 0, 0, 0, 0, 1]
    lines = []
    monkeypatch.setattr(part_design, "_plane_line", lambda s, d, p, name, pl, xyz, value: lines.append(value) or {})
    assert part_design._side_value(plane, [3, 4, 10]) == 0
    assert part_design._side_value(plane, [3, 4, -10]) == 1
    feat = SimpleNamespace(DirectionOrientation=0, Name="Pocket.1")
    part = SimpleNamespace(UpdateObject=lambda f: None)
    # the material follows the value as the probe found: 0 -> +Z, 1 -> -Z
    monkeypatch.setattr(
        part_design, "_material_cog", lambda *a: [0, 0, 5.0 if feat.DirectionOrientation == 0 else -5.0]
    )
    r = part_design._set_and_check(None, None, part, feat, "DirectionOrientation", plane, [0, 0, -20], True)
    assert r["DirectionOrientation"] == 1 and r["changed"] is True and r["flipped"] is False and "warning" not in r
    # a split keeps the point's side: the removed material is on the other side
    split = SimpleNamespace(SplittingSide=1, Name="Split.1")
    monkeypatch.setattr(part_design, "_material_cog", lambda *a: [0, 0, -5.0 if split.SplittingSide == 0 else 5.0])
    r = part_design._set_and_check(None, None, part, split, "SplittingSide", plane, [0, 0, 20], False)
    assert r["SplittingSide"] == 0 and "warning" not in r
    # a rule that does not hold is flipped and reported
    monkeypatch.setattr(
        part_design, "_material_cog", lambda *a: [0, 0, -5.0 if feat.DirectionOrientation == 0 else 5.0]
    )
    r = part_design._set_and_check(None, None, part, feat, "DirectionOrientation", plane, [0, 0, 20], True)
    assert r["flipped"] is True and "report" in r["warning"] and feat.DirectionOrientation == 1
    assert lines == [1, 0, 1]  # the direction line follows the final value


def test_direction_line_starts_at_the_projection_along_the_final_direction(monkeypatch):
    """Designer 12-26: shared direction line in place of the Preview arrow."""
    from catia_mcp.tools import part_design

    got = []
    monkeypatch.setattr(part_design, "_direction_line", lambda s, d, p, name, start, vec: got.append((start, vec)))
    part_design._plane_line(None, None, None, "Pad.1", [0, 0, 5, 0, 0, 2], [3, 4, 20], 0)
    part_design._plane_line(None, None, None, "Pad.1", [0, 0, 5, 0, 0, 2], [3, 4, 20], 1)
    assert got == [([3, 4, 5], [0, 0, 1]), ([3, 4, 5], [0, 0, -1])]


def test_direction_probe_runs_every_case_in_a_new_part(s):
    """Designer 12-26: the probe works in a new part and records each case (the fake cannot measure every side,
    so a case may hold an error; none may stop the others)."""
    from catia_mcp.tools.part_design import catia_direction_probe

    before = s.app.Documents.Count
    out = catia_direction_probe(s)
    assert s.app.Documents.Count == before + 1
    assert set(out["cases"]) == {"pad", "pocket", "split", "thick_surface", "sketch_in_geometrical_set"}
    for case in out["cases"].values():
        assert "results" in case or "error" in case or case["volume_change_mm3"]["Pad"] > 0


def test_direction_line_is_built_hidden_in_its_set(s):
    from catia_mcp.tools import part_design

    s.app.Documents.Add("Part")
    doc, part = s.part_doc()
    out = part_design._direction_line(s, doc, part, "Pad.1", [0, 0, 0], [0, 0, 3])
    assert out == {"direction_line": "KBE_Directions/Pad.1_Dir"}
    shapes = part.geo_set("KBE_Directions").HybridShapes
    names = [str(shapes.Item(i).Name) for i in range(1, shapes.Count + 1)]
    assert names == ["Pad.1_DirStart", "Pad.1_DirEnd", "Pad.1_Dir"]
    assert "warning" in next(iter(part_design._direction_line(s, doc, part, "Z", [0, 0, 0], [0, 0, 0])))
