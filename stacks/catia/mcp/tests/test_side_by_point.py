"""Side of a surface / of a split from a point off it (designer 12-25)."""

from types import SimpleNamespace

import pytest

from catia_mcp.tools import fixture_ops as fo


@pytest.fixture
def fake(monkeypatch):
    st = SimpleNamespace(flips=0, hidden=[], cog={True: [0, 0, -5], False: [0, 0, 5]}, dist={False: 3.0, True: 9.0})
    monkeypatch.setattr(fo, "catia_gsd_project", lambda s, e, sup, name, geo_set: {"name": name})
    monkeypatch.setattr(fo, "catia_gsd_plane_tangent", lambda s, sup, pt, name, geo_set: {"name": name})
    monkeypatch.setattr(fo, "catia_gsd_split", lambda s, e, c, name, geo_set: {"name": name or "Split.1"})
    monkeypatch.setattr(fo, "_hide", lambda s, n: st.hidden.append(n))

    def flip(s, target, flip):
        st.flips += 1

    monkeypatch.setattr(fo, "catia_gsd_edit", flip)
    monkeypatch.setattr(fo, "_cog", lambda s, n: st.cog[st.flips % 2 == 1])
    monkeypatch.setattr(fo, "_touch_mm", lambda s, n, o: st.dist[st.flips % 2 == 1])
    return st


def test_the_normal_is_turned_to_the_point(fake, monkeypatch):
    monkeypatch.setattr(fo, "_plane_normal", lambda s, n: [0.0, 0.0, 1.0])
    monkeypatch.setattr(fo, "_xyz", lambda s, n: {"Out": [1, 2, -4], "N_Foot": [1, 2, 0]}[n])
    r = fo.catia_surface_normal_toward(None, "Panel", "Out", name="N")
    assert r["normal"] == [0.0, 0.0, -1.0] and r["foot"] == [1, 2, 0] and r["distance_mm"] == 4
    assert fake.hidden == ["N_Foot", "N_Tangent"]


def test_a_point_on_the_surface_is_refused(fake, monkeypatch):
    monkeypatch.setattr(fo, "_plane_normal", lambda s, n: [0.0, 0.0, 1.0])
    monkeypatch.setattr(fo, "_xyz", lambda s, n: [1, 2, 0])
    with pytest.raises(Exception, match="lies on"):
        fo.catia_surface_normal_toward(None, "Panel", "Out", name="N")


def test_a_plane_keeps_the_side_of_the_point(fake, monkeypatch):
    monkeypatch.setattr(fo, "_plane_of", lambda s, n: [0, 0, 0, 0, 0, 1])
    monkeypatch.setattr(fo, "_xyz", lambda s, n: [0, 0, -2])  # below the plane: the first kept part is above
    r = fo.catia_gsd_split_keep_side(None, "Panel", "CP", "Out", name="S")
    assert r["basis"] == "plane" and r["flipped"] is True and fake.flips == 1


def test_another_cutter_keeps_the_nearer_side(fake, monkeypatch):
    monkeypatch.setattr(fo, "_plane_of", lambda s, n: None)
    monkeypatch.setattr(fo, "_xyz", lambda s, n: [0, 0, 0])
    r = fo.catia_gsd_split_keep_side(None, "Panel", "Curve", "Out", name="S")
    assert r["basis"] == "distance" and r["flipped"] is False and r["distance_mm"] == 3.0
    assert fake.flips == 2  # measured the other side, then back to the nearer one


def test_a_solid_stands_for_its_centre_of_gravity(fake, monkeypatch):
    """Assistant log 12-26: keep the side where the text solids are, given as Body.3."""
    monkeypatch.setattr(fo, "_plane_of", lambda s, n: [0, 0, 0, 0, 0, 1])

    def not_a_point(s, n):
        raise RuntimeError("GetPoint failed")

    monkeypatch.setattr(fo, "_xyz", not_a_point)
    monkeypatch.setattr(fo, "_point_or_cog", lambda s, n: [0, 0, -2] if n == "Body.3" else None)
    r = fo.catia_gsd_split_keep_side(None, "Panel", "CP", "Body.3", name="S")
    assert r["basis"] == "plane" and r["flipped"] is True


def test_a_missing_name_suggests_similar_ones(tools, s, app):
    """Assistant log 12-26: 'Point.327' was asked for, the part has 'Plane.327'."""
    from .conftest import call

    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=5, name="Plane.327", geo_set="Inputs")
    with pytest.raises(Exception, match="Similar names: Plane.327"):
        call(tools, s, "catia_gsd_inspect", target="Point.327")


def test_a_solid_feature_is_measured_as_its_body():
    """Assistant logs 12-26 / 12-27: measuring Solid.1 of Body.3 gave the centre of gravity of PartBody."""

    class Coll(list):
        @property
        def Count(self):
            return len(self)

        def Item(self, i):
            return self[i - 1]

    def body(name, feature):
        return SimpleNamespace(Name=name, Shapes=Coll([SimpleNamespace(Name=feature)]))

    b3 = body("Body.3", "Solid.1")
    part = SimpleNamespace(
        Bodies=Coll([body("PartBody", "ThickSurface.1"), b3]), CreateReferenceFromObject=lambda o: o.Name
    )
    cogs = {"Body.3": (3616.9, -397.1, 403.2), "Solid.1": (3614.7, 0.0, 452.9)}
    asked = []

    def vbs_array(m, method, n):
        if method != "GetCOG":
            raise RuntimeError("not a point")
        asked.append(m)
        return cogs[m]

    s = SimpleNamespace(
        part_doc=lambda: (None, part),
        find=lambda p, n: b3 if n == "Body.3" else b3.Shapes[0],
        ref=lambda p, o: o.Name,
        spa=lambda d: SimpleNamespace(GetMeasurable=lambda r: r),
        vbs_array=vbs_array,
    )
    assert fo._point_or_cog(s, "Solid.1") == [3616.9, -397.1, 403.2]
    assert fo._point_or_cog(s, "Body.3") == [3616.9, -397.1, 403.2]
    assert asked == ["Body.3", "Body.3"]


def test_measuring_a_solid_feature_by_name_measures_its_body(tools, s, app):
    """Designer 12-27: "测量实体.1" gave the volume of PartBody whichever measuring tool the assistant picked."""
    from .conftest import call

    call(tools, s, "catia_new_part")
    rect = [{"type": "rectangle", "x": 0, "y": 0, "width": 10, "height": 10}]
    call(tools, s, "catia_create_sketch", support="xy", elements=rect, name="S1")
    call(tools, s, "catia_pad", sketch="S1", length=100, name="Panel")
    call(tools, s, "catia_new_body", name="FAW-VW")
    call(tools, s, "catia_create_sketch", support="xy", elements=rect, name="S2")
    call(tools, s, "catia_pad", sketch="S2", length=5, name="实体.1")
    text = call(tools, s, "catia_measure_body", body="FAW-VW")["volume_mm3"]
    assert text != call(tools, s, "catia_measure_body", body="PartBody")["volume_mm3"]
    r = call(tools, s, "catia_measure_body", body="实体.1")
    assert (r["body"], r["volume_mm3"]) == ("FAW-VW", text)
    r = call(tools, s, "catia_measure", target="实体.1")
    assert (r["measured_body"], r["volume_mm3"]) == ("FAW-VW", text)
    r = call(tools, s, "catia_gsd_inspect", target="实体.1")
    assert (r["measured_body"], r["geometry"]["volume_mm3"]) == ("FAW-VW", text)
