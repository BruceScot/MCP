"""catia_pocket_overlap: the pockets' removed material rebuilt as pads and intersected (designer 12-25)."""

from .conftest import call


def _two_pockets(tools, s):
    call(tools, s, "catia_new_part")
    call(
        tools,
        s,
        "catia_create_sketch",
        elements=[{"type": "rectangle", "x": 0, "y": 0, "width": 50, "height": 50}],
        name="Blk",
    )
    call(tools, s, "catia_pad", sketch="Blk", length=20, name="Block")
    for n, cx in (("A", 10), ("B", 20)):
        call(tools, s, "catia_create_sketch", elements=[{"type": "circle", "cx": cx, "cy": 10, "r": 5}], name=f"Sk{n}")
        call(tools, s, "catia_pocket", sketch=f"Sk{n}", depth=5, second_depth=-1, name=f"Pocket{n}")


def test_overlapping_pockets_report_the_common_volume(tools, s, app):
    _two_pockets(tools, s)
    part = app.ActiveDocument.Part
    part.ShapeFactory.intersect_keeps = 12.5
    r = call(tools, s, "catia_pocket_overlap", pocket1="PocketA", pocket2="PocketB", name="Chk")
    assert r["overlap"] is True and r["volume_mm3"] == 12.5 and r["distance_mm"] == 0.0
    assert r["bodies"] == {"cut_a": "Chk_CutA", "cut_b": "Chk_CutB", "common": "Chk_Common"}
    cut = next(b for b in part.Bodies._items if b.Name == "Chk_CutA").Shapes._items[0]
    pocket = next(f for f in part.kbe.Shapes._items if f.Name == "PocketA")
    assert cut.Sketch is pocket.Sketch and cut.SecondLimit.Dimension.Value == -1
    assert cut.DirectionOrientation == pocket.DirectionOrientation
    assert part.InWorkObject is next(f for f in part.kbe.Shapes._items if f.Name == "PocketB")  # put back
    assert len(part.kbe.Shapes._items) == 3  # the pockets' body is unchanged


def test_the_cutter_goes_the_way_of_its_pocket(tools, s, app):
    """Direction probe 12-27: 0 is along the sketch normal for a pad and for a pocket, 1 against it for both."""
    _two_pockets(tools, s)
    part = app.ActiveDocument.Part
    part.ShapeFactory.intersect_keeps = 1.0
    way = {"PocketA": 0, "PocketB": 1}
    for f in part.kbe.Shapes._items:
        if f.Name in way:
            f.DirectionOrientation = way[f.Name]
    call(tools, s, "catia_pocket_overlap", pocket1="PocketA", pocket2="PocketB", name="Chk")
    pads = {b.Name: b.Shapes._items[0].DirectionOrientation for b in part.Bodies._items if b.Name.startswith("Chk_Cut")}
    assert pads["Chk_CutA"] == 0 and pads["Chk_CutB"] == 1


def test_an_empty_intersect_means_no_overlap(tools, s, app):
    _two_pockets(tools, s)
    app.ActiveDocument.Part.ShapeFactory.intersect_keeps = None
    r = call(tools, s, "catia_pocket_overlap", pocket1="PocketA", pocket2="PocketB")
    assert r["overlap"] is False and r["volume_mm3"] == 0.0
    assert any("no result" in w for w in r["warnings"])
