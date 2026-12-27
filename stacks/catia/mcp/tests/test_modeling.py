import pytest

from catia_mcp.config import Config
from catia_mcp.core.errors import (
    DocumentError,
    FeatureError,
    ReferenceError_,
    SafetyError,
    ValidationError_,
)
from catia_mcp.core.session import TMP_SET_NAME

from . import fake_catia
from .conftest import call

RECT = {"type": "rectangle", "x": 0, "y": 0, "width": 80, "height": 50, "centered": True}


def _block(tools, s):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="Base")
    return call(tools, s, "catia_pad", sketch="Base", length=20, name="Block")


def test_sketch_profile_is_connected(tools, s, app):
    call(tools, s, "catia_new_part")
    r = call(tools, s, "catia_create_sketch", elements=[RECT], name="S")
    assert r["elements_drawn"] == 4 and r["name"] == "S"
    sk = app.ActiveDocument.Part.sketch("S")
    lines = [g for g in sk.GeometricElements._items if hasattr(g, "coords")]
    points = [g for g in sk.GeometricElements._items if hasattr(g, "xy")]
    assert len(points) == 4  # corners shared by consecutive lines
    for a, b in zip(lines, lines[1:] + lines[:1], strict=True):
        assert a.EndPoint is b.StartPoint
    assert not sk.editing


def test_pad_reports_volume_and_name(tools, s):
    r = _block(tools, s)
    assert r["name"] == "Block" and r["verified"] is True
    assert r["volume_mm3"] == {"before": None, "after": 80000.0, "delta": 80000.0}


def test_pocket_removes_material(tools, s):
    _block(tools, s)
    call(tools, s, "catia_create_sketch", elements=[{"type": "circle", "cx": 0, "cy": 0, "r": 10}], name="HoleSk")
    r = call(tools, s, "catia_pocket", sketch="HoleSk", depth=20, mode="through_all", name="Bore")
    assert r["verified"] is True and r["volume_mm3"]["delta"] < 0


def test_silent_no_op_is_flagged(tools, s):
    call(tools, s, "catia_new_part")
    call(
        tools,
        s,
        "catia_create_sketch",
        elements=[{"type": "line", "x1": 0, "y1": 0, "x2": 10, "y2": 0, "construction": True}],
        name="Empty",
    )
    r = call(tools, s, "catia_pad", sketch="Empty", length=5)
    assert r["verified"] is False and "did not increase" in " ".join(r["warnings"])


def test_failed_feature_is_removed(tools, s, app):
    _block(tools, s)
    part = app.ActiveDocument.Part
    part.ShapeFactory.fail_next = True
    call(tools, s, "catia_create_sketch", elements=[RECT], name="S2")
    with pytest.raises(FeatureError) as e:
        call(tools, s, "catia_pad", sketch="S2", length=5, name="Bad")
    assert "invalid input" in str(e.value) and "removed" in str(e.value)
    assert [f.Name for f in part.kbe.Shapes._items] == ["Block"]


def test_name_collision_is_refused_before_creation(tools, s, app):
    _block(tools, s)
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_pad", sketch="Base", length=5, name="Block")
    assert app.ActiveDocument.Part.kbe.Shapes.Count == 1


def test_fillet_by_proximity_token_and_scratch_cleanup(tools, s, app):
    _block(tools, s)
    part = app.ActiveDocument.Part
    fake_catia.add_box_topology(part.kbe, 80, 50, 20)
    in_work_before = part.InWorkObject
    r = call(tools, s, "catia_fillet", edges=["edge@40,0,20", "edge@-40,0,20"], radius=3, name="R3")
    assert r["name"] == "R3" and r["verified"] is True
    fillet = part.kbe.Shapes.Item("R3")
    assert [e.point for e in fillet.edges] == [(40, 0, 20), (-40, 0, 20)]
    assert all(hb.Name != TMP_SET_NAME for hb in part.all_sets())
    assert part.InWorkObject is not None and in_work_before is not None


def test_proximity_token_errors(tools, s, app):
    _block(tools, s)
    fake_catia.add_box_topology(app.ActiveDocument.Part.kbe, 80, 50, 20)
    shapes_before = app.ActiveDocument.Part.kbe.Shapes.Count
    with pytest.raises(ReferenceError_) as e:
        call(tools, s, "catia_fillet", edges=["edge@10,10,10"], radius=1)
    assert "nearest is 20.6155 mm away" in str(e.value)
    assert app.ActiveDocument.Part.kbe.Shapes.Count == shapes_before  # nothing was created
    with pytest.raises(ReferenceError_):
        call(tools, s, "catia_fillet", edges=["edge#99"], radius=1)


def test_list_edges_tokens_round_trip(tools, s, app):
    _block(tools, s)
    fake_catia.add_box_topology(app.ActiveDocument.Part.kbe, 80, 50, 20)
    r = call(tools, s, "catia_list_edges")
    assert r["total"] == 12
    token = r["edges"][0]["token"]
    assert token == "edge@0,-25,0"
    assert call(tools, s, "catia_fillet", edges=[token], radius=1)["ok"]


def test_parameters_revert_on_failed_update(tools, s, app):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_create_parameter", name="Width", kind="length", value=80)
    part = app.ActiveDocument.Part
    part.fail_update_when = lambda p: p.Parameters.Item(1).Value > 100
    assert call(tools, s, "catia_set_parameter", name="Width", value=90)["new"] == "90mm"
    with pytest.raises(FeatureError) as e:
        call(tools, s, "catia_set_parameter", name="Width", value="500mm")
    assert "restored '90mm'" in str(e.value)
    assert part.Parameters.Item(1).Value == 90


def test_batch_executes_and_stops_on_error(tools, s, app):
    steps = [
        {"tool": "catia_new_part"},
        {"tool": "catia_create_sketch", "args": {"elements": [RECT], "name": "B"}},
        {"tool": "catia_pad", "args": {"sketch": "B", "length": 10, "name": "P"}},
        {"tool": "catia_pad", "args": {"sketch": "Missing", "length": 10}},
        {"tool": "catia_status"},
    ]
    r = call(tools, s, "catia_batch", steps=steps)
    assert r["ok"] is False and r["executed"] == 4 and r["failed"] == 1
    assert r["results"][2]["result"]["volume_mm3"]["after"] == 40000.0
    assert app.RefreshDisplay is True
    dry = call(tools, s, "catia_batch", steps=steps, dry_run=True)
    assert dry == {"ok": True, "dry_run": True, "validated_steps": 5}


def test_close_refuses_to_discard_changes(tools, s, app):
    call(tools, s, "catia_new_part")
    app.ActiveDocument.Saved = False
    with pytest.raises(DocumentError):
        call(tools, s, "catia_close_document")
    with pytest.raises(SafetyError):
        call(tools, s, "catia_close_document", discard_changes=True)
    s.cfg.safety = "dangerous"
    assert call(tools, s, "catia_close_document", discard_changes=True)["ok"]


def test_paths_are_confined_to_workdir(s, tmp_path):
    s.cfg = Config(workdir=tmp_path)
    assert s.check_path("out/a.stp", for_write=True) == tmp_path / "out" / "a.stp"
    with pytest.raises(SafetyError):
        s.check_path(str(tmp_path.parent / "evil.stp"), for_write=True)
    (tmp_path / "x.stp").write_text("x")
    with pytest.raises(SafetyError):
        s.check_path("x.stp", for_write=True)
    with pytest.raises(SafetyError):
        s.check_path("x.stp", for_write=True, overwrite=True)  # needs dangerous tier


def test_tree_and_diagnose(tools, s):
    _block(tools, s)
    tree = call(tools, s, "catia_get_tree")["tree"]
    assert tree["bodies"][0]["features"] == [] and tree["bodies"][1]["name"] == "KBE_Body"  # PartBody untouched
    assert tree["bodies"][1]["features"] == [{"name": "Block", "type": "Pad"}]
    assert [(h["name"], h["sketches"]) for h in tree["geometrical_sets"]] == [("KBE_Sketch", ["Base"])]
    diag = call(tools, s, "catia_diagnose")
    assert diag["checks"]["vbscript_evaluate"] is True
    assert diag["catia"]["label"] == "V5R34 SP1 (V5-6R2024)"


def test_solid_feature_after_wireframe_goes_back_into_the_body(tools, s, app):
    _block(tools, s)
    r = call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=20, name="Top")
    assert r["geometrical_set"] == "KBE_Geo"
    part = app.ActiveDocument.Part
    assert part.InWorkObject.Name == "Top"
    call(
        tools,
        s,
        "catia_create_sketch",
        support="Top",
        elements=[{"type": "circle", "cx": 0, "cy": 0, "r": 5}],
        name="BossSk",
    )
    r = call(tools, s, "catia_pad", sketch="BossSk", length=10, name="Boss")
    assert r["body"] == "KBE_Body" and r["verified"] is True
    assert [f.Name for f in part.kbe.Shapes._items] == ["Block", "Boss"]


def test_save_as_overwrite_keeps_the_old_file_when_saving_fails(tools, s, app, tmp_path):
    s.cfg = Config(workdir=tmp_path, safety="dangerous")
    call(tools, s, "catia_new_part")
    target = tmp_path / "Block.CATPart"
    target.write_text("old version")
    app.fail_save = True
    with pytest.raises(Exception, match="SaveAs failed"):
        call(tools, s, "catia_save_as", path=str(target), overwrite=True)
    assert target.read_text() == "old version" and not (tmp_path / "Block.CATPart.bak").exists()
    app.fail_save = False
    r = call(tools, s, "catia_save_as", path=str(target), overwrite=True)
    assert r["replaced"] and target.read_text().startswith("saved")
    assert not (tmp_path / "Block.CATPart.bak").exists()
    r = call(tools, s, "catia_save_as", path=str(target), overwrite=True)  # its own file: a plain save
    assert target.read_text().startswith("saved again") and "replaced" not in r


def test_save_to_folder_saves_the_assembly_with_its_parts_outside_the_work_folder(tools, s, app, tmp_path):
    s.cfg = Config(workdir=tmp_path / "work")
    call(tools, s, "catia_new_product", part_number="Asm")
    call(tools, s, "catia_add_new_part", part_number="Shaft")
    asm = next(d for d in app.Documents._items if d.Name.endswith(".CATProduct"))
    asm.Activate()
    target = tmp_path / "chosen" / "folder"  # outside the work folder: the user's choice
    r = call(tools, s, "catia_save_to_folder", folder=str(target))
    names = [p.split("\\")[-1].split("/")[-1] for p in r["saved"]]
    assert names == ["Shaft.CATPart", asm.Name]  # the part before the assembly that uses it
    assert (target / "Shaft.CATPart").read_text().startswith("saved") and (target / asm.Name).exists()
    r = call(tools, s, "catia_save_to_folder", folder=str(target))  # its own files now: plain saves
    assert (target / "Shaft.CATPart").read_text().startswith("saved again")
    other = tmp_path / "other"
    other.mkdir()
    (other / "Shaft.CATPart").write_text("keep me")
    with pytest.raises(Exception, match="already exist"):
        call(tools, s, "catia_save_to_folder", folder=str(other))
    assert (other / "Shaft.CATPart").read_text() == "keep me"
    with pytest.raises(Exception, match="not absolute"):
        call(tools, s, "catia_save_to_folder", folder="relative/dir")


def test_the_part_design_is_analysed_in_one_call(tools, s, app):
    _block(tools, s)
    call(tools, s, "catia_create_sketch", elements=[{"type": "circle", "cx": 0, "cy": 0, "r": 10}], name="HoleSk")
    call(tools, s, "catia_pocket", sketch="HoleSk", depth=8, name="Bore")
    r = call(tools, s, "catia_analyze_part")
    body = r["bodies"][1]
    assert body["features"][0] == {
        "name": "Block",
        "type": "Pad",
        "sketch": "Base",
        "length_mm": 20.0,
        "second_length_mm": 0.0,
        "limit_mode": 0,
        "symmetric": False,
    }
    assert body["features"][1]["type"] == "Pocket" and body["features"][1]["depth_mm"] == 8.0
    assert [sk["name"] for sk in r["geometrical_sets"][0]["sketches"]] == ["Base", "HoleSk"]
    assert r["feature_counts"] == {"Pad": 1, "Pocket": 1}
    assert "truncated" not in r and app.ActiveDocument.Part.kbe.Shapes.Count == 2  # nothing changed
    assert "truncated" not in call(tools, s, "catia_analyze_part", max_features=2)  # exactly all listed
    assert call(tools, s, "catia_analyze_part", max_features=1)["truncated"].startswith("1 more")


def test_the_analysis_shows_what_each_element_is_built_from(tools, s, app):
    """Relationships decide the order of operations: a line needs its points, a formula drives a parameter."""
    _block(tools, s)
    part = app.ActiveDocument.Part
    hb = part.HybridBodies.Add()
    hb.Name = "Pins"
    p1, p2 = fake_catia.HShape("HybridShapePointCoord"), fake_catia.HShape("HybridShapePointCoord")
    p1.Name, p2.Name = "P1", "P2"
    line = fake_catia.HShape(
        "HybridShapeLinePtPt", PtOrigin=fake_catia.Reference(p1), PtExtremity=fake_catia.Reference(p2)
    )
    line.Name = "PinAxis"
    for sh in (p1, line, p2):  # the line sits before one of its points in the tree
        hb.HybridShapes._add(sh)
    width = part.Parameters.CreateDimension("Width", "LENGTH", 40.0)
    part.Relations.CreateFormula("WidthRule", "", width, "Gap * 2")
    r = call(tools, s, "catia_analyze_part")
    els = {e["name"]: e for h in r["geometrical_sets"] for e in h["elements"]}
    assert els["PinAxis"]["uses"] == [{"role": "PtOrigin", "element": "P1"}, {"role": "PtExtremity", "element": "P2"}]
    assert "uses" not in els["P1"]
    order = r["creation_order"]
    assert order.index("P2") < order.index("PinAxis") and order.index("Base") < order.index("Block")
    assert {"element": "PinAxis", "uses": ["P1", "P2"]} in r["dependencies"]
    assert r["relations"] == 1 and r["formulas"][0]["expression"] == "Gap * 2"
    assert r["formulas"][0]["outputs"] == [width.Name]


def test_a_sketch_knows_the_plane_it_lies_on(tools, s, app):
    """The absolute axis gives the sketch plane; matching plane geometry names the support."""
    _block(tools, s)
    part = app.ActiveDocument.Part
    hb = part.HybridBodies.Add()
    hb.Name = "Refs"
    top = fake_catia.HShape("HybridShapePlaneOffset", plane_data=(5.0, 5.0, 20.0, 1, 0, 0, 0, 1, 0))
    top.Name = "TopPlane"
    hb.HybridShapes._add(top)
    body = part.MainBody
    on_top = body.Sketches.Add(None)
    on_top.Name = "Lid"
    on_top.axis_data = [0.0, 0.0, 20.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0]
    on_face = body.Sketches.Add(None)
    on_face.Name = "Side"
    on_face.axis_data = [0.0, 30.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    r = call(tools, s, "catia_analyze_part")
    sk = {k["name"]: k for x in r["bodies"] + r["geometrical_sets"] for k in x.get("sketches", [])}
    assert sk["Base"]["support"] == "xy plane" and sk["Base"]["plane"]["normal"] == [0, 0, 1]
    assert sk["Lid"]["support"] == "TopPlane"
    assert sk["Side"]["support"] is None and sk["Side"]["plane"]["origin"] == [0, 30, 0]
    order = r["creation_order"]
    assert order.index("TopPlane") < order.index("Lid")
    assert {"element": "Lid", "uses": ["TopPlane"]} in r["dependencies"]


def test_picked_elements_are_measured_on_request(tools, s, app):
    _block(tools, s)
    edge = fake_catia.Reference(None, "edge", point=(0, 0, 0), length=80.0)
    app.ActiveDocument.Selection.Add(edge)  # the designer picks an edge in CATIA
    plain = call(tools, s, "catia_get_selection")["items"][0]
    assert "measure" not in plain
    item = call(tools, s, "catia_get_selection", details=True)["items"][0]
    assert item["measure"]["length_mm"] == 80.0 and app.ActiveDocument.Selection.Count == 1


def test_pocket_second_limit_may_be_negative(tools, s, app):
    """Designer 12-25: some pockets need a negative Second Limit; depth + second_depth must stay > 0."""
    _block(tools, s)
    call(tools, s, "catia_create_sketch", elements=[{"type": "circle", "cx": 0, "cy": 0, "r": 10}], name="HoleSk")
    call(tools, s, "catia_pocket", sketch="HoleSk", depth=20, second_depth=-5, name="Bore")
    pocket = next(f for f in app.ActiveDocument.Part.kbe.Shapes._items if f.Name == "Bore")
    assert pocket.SecondLimit.Dimension.Value == -5 and pocket.SecondLimit.LimitMode == 0
    with pytest.raises(Exception, match="must be > 0"):
        call(tools, s, "catia_pocket", sketch="HoleSk", depth=5, second_depth=-5, name="Bore2")
