"""Designer 12-27: solids in KBE_Body, points / curves / surfaces in KBE_Geo, process data in its KBE_Process,
sketches in KBE_Sketch, one number for all; PartBody only when the user puts it in work."""

from .conftest import call
from .test_modeling import RECT, _block


def _names(coll):
    return [x.Name for x in coll._items]


def test_everything_goes_to_the_containers_of_the_session(tools, s, app):
    _block(tools, s)
    part = app.ActiveDocument.Part
    call(tools, s, "catia_gsd_point", x=0, y=0, z=30, name="P")
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="Q", geo_set="CutConstruction")
    call(tools, s, "catia_create_sketch", elements=[RECT], name="S2")
    r = call(tools, s, "catia_pocket", sketch="S2", depth=2)  # a point was in work: the cut follows the last solid
    assert r["body"] == "KBE_Body" and part.MainBody.Shapes.Count == 0
    assert _names(part.HybridBodies) == ["KBE_Sketch", "KBE_Geo"]
    assert _names(part.geo_set("KBE_Geo").HybridBodies) == ["KBE_Process"]
    assert _names(part.geo_set("KBE_Process").HybridBodies) == ["CutConstruction"]
    assert _names(part.geo_set("KBE_Sketch").HybridSketches) == ["Base", "S2"]


def test_a_later_session_takes_the_next_number_for_all_containers(tools, s, app):
    call(tools, s, "catia_new_part")
    part = app.ActiveDocument.Part
    part.HybridBodies.Add().Name = "KBE_Geo"  # left by an earlier run
    call(tools, s, "catia_create_sketch", elements=[RECT], name="S")
    r = call(tools, s, "catia_pad", sketch="S", length=5)
    assert r["body"] == "KBE_Body_2" and part.geo_set("KBE_Sketch_2")


def test_part_body_is_built_in_only_when_the_user_puts_it_in_work(tools, s, app):
    _block(tools, s)
    call(tools, s, "catia_set_in_work", name="PartBody")
    assert call(tools, s, "catia_pad", sketch="Base", length=5)["body"] == "PartBody"
    call(tools, s, "catia_new_body", name="Mine")
    assert call(tools, s, "catia_pad", sketch="Base", length=5)["body"] == "Mine"


def test_a_second_thick_surface_gets_a_body_of_its_own(tools, s, app):
    call(tools, s, "catia_new_part")
    for n, (x, y) in {"P1": (0, 0), "P2": (100, 0)}.items():
        call(tools, s, "catia_gsd_point", x=x, y=y, z=0, name=n)
    call(tools, s, "catia_gsd_line", start="P1", end="P2", name="L")
    call(tools, s, "catia_gsd_extrude", profile="L", direction=[0, 1, 0], length1=10, name="E")
    one = call(tools, s, "catia_thick_surface", surface="E", thickness=2, name="A")
    two = call(tools, s, "catia_thick_surface", surface="E", thickness=2, name="B")
    assert (one["body"], two["body"]) == ("KBE_Body", "B_Body")
