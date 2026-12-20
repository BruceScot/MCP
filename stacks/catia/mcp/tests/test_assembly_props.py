"""Interference, component measure / move, body transforms, properties and material (fake CATIA)."""

import types

import pytest

from catia_mcp.core.errors import DocumentError, ValidationError_

from .conftest import call
from .test_modeling import _block


@pytest.fixture
def asm(tools, s, app):
    """Product with three 10 mm cubes: A at 0, B overlapping A by 2 mm in x, C 5 mm away from B."""
    call(tools, s, "catia_new_product")
    prod = app.ActiveDocument.Product
    prod.add_box("A.1", (10, 10, 10), (0, 0, 0))
    prod.add_box("B.1", (10, 10, 10), (8, 0, 0))
    prod.add_box("C.1", (10, 10, 10), (23, 0, 0))
    return prod


def test_interference_all_and_between_groups(tools, s, asm):
    r = call(tools, s, "catia_check_interference")
    assert r["counts"] == {"clash": 1, "contact": 0, "clearance": 0}
    c = r["conflicts"][0]
    assert {c["first"], c["second"]} == {"A.1", "B.1"} and c["value_mm"] == pytest.approx(-2)
    r = call(tools, s, "catia_check_interference", group1=["B.1"], group2=["C.1"], clearance=6)
    assert call(tools, s, "catia_check_interference", group1="B.1", group2=" C.1 ,", clearance=6) == r  # text names
    assert r["counts"]["clearance"] == 1 and r["conflicts"][0]["value_mm"] == pytest.approx(5)
    assert asm.clashes.Count == 0 and asm.groups.Count == 0  # temporary objects removed
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_check_interference", group1=["A.1"])

    r = call(tools, s, "catia_check_interference", keep=True)
    assert r["clash"].startswith("Interference.") and len(r["groups"]) == 2  # kept for inspection
    assert asm.clashes.Count == 1 and asm.groups.Count == 2
    call(tools, s, "catia_check_interference")  # a later run cleans only its own temporary objects
    assert asm.clashes.Count == 1 and asm.groups.Count == 2


def test_measure_and_move_component(tools, s, asm):
    r = call(tools, s, "catia_measure_components", instance1="B.1", instance2="C.1")
    assert r["distance_mm"] == pytest.approx(5)
    m = call(tools, s, "catia_measure_component", instance="A.1")
    assert m["volume_mm3"] == pytest.approx(1000) and m["center_of_gravity"] == [5, 5, 5]

    r = call(tools, s, "catia_move_component", instance="C.1", translation=[-5, 0, 0])
    assert r["after"]["origin"] == [18, 0, 0]
    assert call(tools, s, "catia_measure_components", instance1="B.1", instance2="C.1")["distance_mm"] == 0
    assert call(tools, s, "catia_check_interference")["counts"]["contact"] == 1

    # 90 deg about z through the component origin: x axis -> y axis, origin unchanged
    r = call(tools, s, "catia_move_component", instance="A.1", rotation_axis="z", angle=90)
    pos = r["after"]
    assert pos["x_axis"] == pytest.approx([0, 1, 0], abs=1e-9) and pos["origin"] == pytest.approx([0, 0, 0])
    # about a centre: origin (0,0,0) rotated 180 deg about z through (5,0,0) -> (10,0,0)
    r = call(tools, s, "catia_move_component", instance="A.1", rotation_axis=[0, 0, 2], angle=180, center=[5, 0, 0])
    assert r["after"]["origin"] == pytest.approx([10, 0, 0], abs=1e-9)
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_move_component", instance="A.1")


def test_rotation_sweep_finds_the_contact_range_and_the_deepest_clash(tools, s, app):
    """A 10 mm cube turns clockwise about z through its corner towards a block at x = 12: its corner reaches
    x = 10 (cos a + sin a), so it touches from 13.05 to 76.95 deg and goes 2.14 mm deep at 45 deg."""
    call(tools, s, "catia_new_product")
    prod = app.ActiveDocument.Product
    door = prod.add_box("Door.1", (10, 10, 10))
    door.lines["Hinge"] = ((0, 0, 0), (0, 0, 10))
    prod.add_box("Frame.1", (10, 10, 10), (12, 0, 0))
    before = list(door.Position._m)
    r = call(tools, s, "catia_rotation_sweep", instance="Door.1", target="Frame.1", end_deg=-90, step_deg=5)
    assert len(r["samples"]) == 19 and r["samples"][0] == {
        "angle_deg": 0,
        "distance_mm": 2,
        "penetration_mm": 0,
        "state": "clear",
    }
    [rng] = r["ranges"]
    assert rng["from_deg"] == pytest.approx(-13.05, abs=0.05) and rng["to_deg"] == pytest.approx(-76.95, abs=0.05)
    assert r["max_penetration"] == {"angle_deg": -45, "penetration_mm": pytest.approx(2.1421, abs=1e-3)}
    assert r["min_distance"]["distance_mm"] == 0
    assert door.Position._m == before and prod.clashes.Count == 0 and prod.groups.Count == 0  # restored, cleaned
    # the same axis taken from a line of the component; with a clearance the range widens
    r2 = call(
        tools,
        s,
        "catia_rotation_sweep",
        instance="Door.1",
        target="Frame.1",
        end_deg=-90,
        step_deg=5,
        axis_instance="Door.1",
        axis_element="Hinge",
        clearance=1,
        penetration=False,
    )
    assert r2["axis"] == {"point": [0, 0, 0], "direction": [0, 0, 1]}
    assert r2["ranges"][0]["from_deg"] > -13.05 and "max_penetration" not in r2
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_rotation_sweep", instance="Door.1", target="Frame.1", end_deg=360, step_deg=0.1)
    with pytest.raises(DocumentError):
        call(
            tools,
            s,
            "catia_rotation_sweep",
            instance="Door.1",
            target="Frame.1",
            end_deg=10,
            axis_instance="Door.1",
            axis_element="Nope",
        )


def test_translate_and_rotate_body(tools, s, app):
    _block(tools, s)
    r = call(tools, s, "catia_translate_body", direction=[0, 0, 1], distance=15, name="Up15")
    assert r["ok"] and r["name"] == "Up15" and r["volume_mm3"]["delta"] == 0
    feat = app.ActiveDocument.Part.MainBody.Shapes.Item("Up15")
    hs = feat.HybridShape
    assert hs.VectorType == 0 and hs.DistanceValue == 15 and hs.Direction.Name.startswith("Direction")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="O", geo_set="Ref")
    call(tools, s, "catia_gsd_line_pt_dir", point="O", direction=[0, 0, 1], length=10, name="Zax", geo_set="Ref")
    r = call(tools, s, "catia_rotate_body", axis="Zax", angle=30, body="PartBody")
    assert r["ok"] and r["body"] == "PartBody"
    rot = app.ActiveDocument.Part.MainBody.Shapes._items[-1].HybridShape
    assert rot.RotationType == 0 and rot.AngleValue == 30 and rot.Axis.target.Name == "Zax"


def test_measure_point(tools, s, app):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_point", x=1, y=2, z=3, name="P")
    assert call(tools, s, "catia_measure", target="P")["point"] == [1, 2, 3]


def test_properties_part_and_component(tools, s, app, asm):
    r = call(
        tools,
        s,
        "catia_set_properties",
        instance="B.1",
        part_number="KBE-001",
        revision="B",
        source="bought",
        user_properties={"Supplier": "ACME"},
    )
    assert r["changed"]["part_number"] == ["B", "KBE-001"] and r["changed"]["source"] == ["unknown", "bought"]
    g = call(tools, s, "catia_get_properties", instance="B.1")
    assert g["revision"] == "B" and g["user_properties"] == {"Supplier": "ACME"}
    call(tools, s, "catia_set_properties", instance="B.1", user_properties={"Supplier": "Other"})
    assert call(tools, s, "catia_get_properties", instance="B.1")["user_properties"] == {"Supplier": "Other"}
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_set_properties", instance="B.1")

    call(tools, s, "catia_new_part")
    call(tools, s, "catia_set_properties", nomenclature="Bracket", description="KBE test")
    g = call(tools, s, "catia_get_properties")
    assert g["nomenclature"] == "Bracket" and g["description"] == "KBE test"


def test_apply_material(tools, s, app, tmp_path):
    _block(tools, s)
    cat = tmp_path / "startup" / "materials" / "Catalog.CATMaterial"
    cat.parent.mkdir(parents=True)
    cat.write_text("x")
    app.SystemService.env["CATStartupPath"] = str(tmp_path / "startup")
    part_doc = app.ActiveDocument
    r = call(tools, s, "catia_apply_material", material="Steel")
    assert r["ok"] and part_doc.Part.material == "Steel"
    assert app.ActiveDocument is part_doc and app.Documents.Count == 1  # catalog closed
    call(tools, s, "catia_apply_material", material="PA66", family="Plastic", catalog=str(cat), body="PartBody")
    assert part_doc.Part.MainBody.material == "PA66"
    with pytest.raises(ValidationError_) as e:
        call(tools, s, "catia_apply_material", material="Gold")
    assert "Steel" in e.value.hint


def test_list_points(tools, s):
    call(tools, s, "catia_new_part")
    for i, x in enumerate((5, 1, 9), 1):
        call(tools, s, "catia_gsd_point", x=x, y=i, z=0, name=f"A{i}", geo_set="GroupA")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=7, name="B1", geo_set="GroupB")
    r = call(tools, s, "catia_list_points", geo_set="GroupA")
    assert r["count"] == 3 and [p["name"] for p in r["points"]] == ["A1", "A2", "A3"]
    assert r["x"] == [5, 1, 9] and r["y"] == [1, 2, 3]
    assert call(tools, s, "catia_list_points", name_prefix="B")["z"] == [7]
    assert call(tools, s, "catia_list_points")["count"] == 4


def test_build_parts_inside_a_new_assembly(tools, s, app):
    """A test assembly built with tools only: part tools work in the component being edited."""
    from .test_modeling import RECT

    call(tools, s, "catia_new_product", part_number="Asm")
    product_doc = app.ActiveDocument
    assert call(tools, s, "catia_add_new_part", part_number="P1")["editing"] == "P1.1"
    call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="S1")
    call(tools, s, "catia_pad", sketch="S1", length=20, name="B1")
    call(tools, s, "catia_add_new_part", part_number="P2")
    call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="S2")
    assert app.ActiveDocument is product_doc  # the product stays the active document
    p1, p2 = (s.find_document(n).Part.MainBody for n in ("P1.CATPart", "P2.CATPart"))
    assert p1.Sketches.Item("S1") and p1.Shapes.Count == 1 and p2.Sketches.Item("S2")

    call(tools, s, "catia_edit_component", instance="P1.1")
    call(tools, s, "catia_pad", sketch="S1", length=5, name="B1b")
    assert p1.Shapes.Count == 2
    assert [c["instance"] for c in call(tools, s, "catia_list_components")["components"]] == ["P1.1", "P2.1"]

    call(tools, s, "catia_new_product")  # another product: nothing is being edited there
    with pytest.raises(DocumentError, match="catia_edit_component"):
        call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="S3")

    # the designer double-clicked a part in CATIA: ActiveEditor.ActiveObject is that part
    app.ActiveEditor = types.SimpleNamespace(ActiveObject=s.find_document("P2.CATPart").Part)
    call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="S3")
    assert p2.Sketches.Item("S3")


def test_measure_says_when_nothing_could_be_measured(tools, s, app):
    """An element CATIA cannot measure (empty, not updated after a failed macro) is an error, not a bare result."""
    from catia_mcp.core.errors import FeatureError

    call(tools, s, "catia_new_part")
    with pytest.raises(FeatureError, match="not updated"):
        call(tools, s, "catia_measure", target="PartBody")


def test_the_user_selection_is_read_without_changing_it(tools, s, app):
    call(tools, s, "catia_new_product", part_number="Asm")
    call(tools, s, "catia_add_new_part", part_number="P1")
    call(tools, s, "catia_add_new_part", part_number="P2")
    assert call(tools, s, "catia_get_selection")["count"] == 0
    doc = app.ActiveDocument
    doc.Selection.Add(doc.Product.Products.Item("P2.1"))  # the designer picks P2 in the tree
    r = call(tools, s, "catia_get_selection")
    assert r["items"] == [{"order": 1, "name": "P2.1", "type": "Product", "part_number": "P2"}]
    assert doc.Selection.Count == 1

    # three objects picked in order: read back in that order, or asked for one at a time
    doc.Selection.Clear()
    for n in ("P2.1", "P1.1"):
        doc.Selection.Add(doc.Product.Products.Item(n))
    assert [i["name"] for i in call(tools, s, "catia_get_selection")["items"]] == ["P2.1", "P1.1"]
    from . import fake_catia

    class Leaf:
        Name = "P1.1"

    face = fake_catia.HShape("Face")
    face.Name = "Selection_RSur:(Face:(Brp:(GSMPlane.12);None:();Cf14:());GSMPlane.12;Z0;G1)"
    doc.Selection.Clear()
    doc.Selection.Add(face)
    orig = fake_catia.SelectedElement.__init__

    def init(self, ref):
        orig(self, ref)
        self.LeafProduct = Leaf()

    fake_catia.SelectedElement.__init__ = init
    try:
        assert call(tools, s, "catia_get_selection")["items"][0]["component"] == "P1.1"
    finally:
        fake_catia.SelectedElement.__init__ = orig
    from .fake_catia import Selection

    Selection.picks[:] = [doc.Product.Products.Item(n) for n in ("P1.1", "P2.1", "P1.1")]
    r = call(tools, s, "catia_pick_in_order", prompts=["曲面 A", "曲面 B", "引导线"])
    assert r["names"] == ["P1.1", "P2.1", "P1.1"] and doc.Selection.prompts[0].startswith("1/3 曲面 A")
    r = call(tools, s, "catia_pick_in_order", prompts=["A"])  # nothing more to pick: Esc
    assert r["cancelled"] and doc.Selection.Count == 0


def test_stored_clashes_and_kinematics_mechanisms_are_listed(tools, s, app):
    """What a rotation-check tool leaves behind: a revolute mechanism driven by an angle and saved clashes."""
    call(tools, s, "catia_new_product")
    prod = app.ActiveDocument.Product
    door = prod.add_box("Door.1", (10, 10, 10))
    door.lines["Hinge"] = ((0, 0, 0), (0, 0, 10))
    frame = prod.add_box("Frame.1", (10, 10, 10), (12, 0, 0))
    frame.lines["Axis"] = ((-12, 0, 0), (-12, 0, 10))
    assert call(tools, s, "catia_list_mechanisms")["mechanisms"] == []
    mech = prod.GetTechnologicalObject("Mechanisms").Add()
    mech.FixedPart = frame
    ref = prod.CreateReferenceFromName
    joint = mech.AddJoint(
        "CATKinRevoluteJoint",
        [ref("P/Frame.1/!Axis"), ref("P/Door.1/!Hinge"), ref("P/Frame.1/!xy"), ref("P/Door.1/!xy")],
    )
    mech.AddCommand("CATKinAngleCmd", joint)
    mech.PutCommandValues([-45.0])
    mech.Update()
    call(tools, s, "catia_check_interference", group1=["Door.1"], group2=["Frame.1"], keep=True)
    [m] = call(tools, s, "catia_list_mechanisms")["mechanisms"]
    assert m["fixed_part"] == "Frame.1" and m["dof"] == 0
    assert [j["type"] for j in m["joints"]] == ["CATKinRevoluteJoint"]
    assert m["commands"][0]["type"] == "CATKinAngleCmd" and m["commands"][0]["value"] == -45.0
    [c] = call(tools, s, "catia_list_clashes")["clashes"]
    assert c["counts"]["clash"] == 1 and c["conflicts"] == 1


def test_list_distances_reads_kept_distance_objects(tools, s, app):
    call(tools, s, "catia_new_product")
    prod = app.ActiveDocument.Product
    a = prod.add_box("A.1", (10, 10, 10))
    b = prod.add_box("B.1", (10, 10, 10), (25, 0, 0))
    assert call(tools, s, "catia_list_distances")["distances"] == []
    groups = prod.GetTechnologicalObject("Groups")
    g1, g2 = groups.Add(), groups.Add()
    g1.AddExplicit(a)
    g2.AddExplicit(b)
    d = prod.GetTechnologicalObject("Distances").Add()
    d.FirstGroup, d.SecondGroup, d.ComputationType = g1, g2, 1
    d.Compute()
    d.Name = "Dist_000deg"
    [r] = call(tools, s, "catia_list_distances")["distances"]
    assert r["name"] == "Dist_000deg" and r["value_mm"] == 15.0
    assert r["first"] == ["A.1"] and r["second"] == ["B.1"] and r["computation_type"] == 1


def test_copy_elements_from_one_component_to_another(tools, s, app):
    """Fixture design: the product's surface goes into the fixture part as a result (site 12-19)."""
    call(tools, s, "catia_new_product", part_number="Asm")
    call(tools, s, "catia_add_new_part", part_number="Product")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P", geo_set="Skin")
    call(tools, s, "catia_add_new_part", part_number="Fixture")
    r = call(
        tools, s, "catia_copy_to_component", source_instance="Product.1", elements=["P"], target_instance="Fixture.1"
    )
    assert r["ok"] and r["pasted"] == ["P"] and app.ActiveDocument.Selection.paste_format == "CATPrtResultWithOutLink"
    fixture = s.find_document("Fixture.CATPart").Part
    assert fixture.HybridBodies.Item("Copied").HybridShapes.Item("P")
    with pytest.raises(DocumentError):
        call(
            tools,
            s,
            "catia_copy_to_component",
            source_instance="Product.1",
            elements=["Nope"],
            target_instance="Fixture.1",
        )


def test_delete_in_a_part_edited_inside_an_assembly(tools, s, app, monkeypatch):
    """12-20 field log: the part document's Selection.Delete fails while the part is edited in the assembly; the
    temporary set of a failed call stayed behind and the next call clashed on its names ('Curv1_Bnd')."""
    from catia_mcp.core.session import TMP_SET_NAME

    call(tools, s, "catia_new_product", part_number="Asm")
    call(tools, s, "catia_add_new_part", part_number="P1")
    part_doc = s.find_document("P1.CATPart")
    part_doc.fail_selection_delete = True
    call(tools, s, "catia_gsd_point", x=1, y=2, z=3, name="Pt", geo_set="Work")
    assert call(tools, s, "catia_delete", names=["Pt"])["deleted"] == ["Pt"]
    assert part_doc.Part.HybridBodies.Item("Work").HybridShapes.Count == 0

    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="Curv1_Bnd", geo_set=TMP_SET_NAME)  # left over
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="Q", geo_set="Work")
    from catia_mcp.tools import fixture_ops

    monkeypatch.setattr(fixture_ops, "_cog", lambda s, n: [0.0, 0, 0])
    monkeypatch.setattr(fixture_ops, "_dist", lambda s, p, e: fixture_ops._FAR - 1)
    call(tools, s, "catia_extent_along_axis", elements=["Q"], axis="X")
    sets = part_doc.Part.HybridBodies
    assert TMP_SET_NAME not in [str(sets.Item(i).Name) for i in range(1, sets.Count + 1)]
