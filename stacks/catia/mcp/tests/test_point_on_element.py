"""catia_point_on_element: a point on any element, by its kind (designer 12-25)."""

from types import SimpleNamespace

import pytest

from catia_mcp.tools import fixture_ops as fo


@pytest.fixture
def fake(monkeypatch):
    st = SimpleNamespace(made=[], hidden=[], m={})
    part = SimpleNamespace()
    s = SimpleNamespace(
        part_doc=lambda: (None, part),
        spa=lambda d: SimpleNamespace(GetMeasurable=lambda r: SimpleNamespace(**st.m)),
        find=lambda p, n: SimpleNamespace(Name=n, Shapes=[]),
    )
    monkeypatch.setattr(fo.refs, "resolve", lambda s, d, p, e: e)
    monkeypatch.setattr(fo, "_hide", lambda s, n: st.hidden.append(n))
    monkeypatch.setattr(fo, "_xyz", lambda s, n: [1.0, 2.0, 3.0])

    def maker(kind):
        def make(s, *a, name, geo_set=None, **kw):
            st.made.append((kind, a))
            return {"name": name}

        return make

    for k in ("catia_gsd_extract", "catia_gsd_point_on_surface", "catia_gsd_point_on_curve", "catia_gsd_point"):
        monkeypatch.setattr(fo, k, maker(k))
    faces = [{"index": "face#1@Body.3", "area_mm2": 5}, {"index": "face#2@Body.3", "area_mm2": 50}]
    monkeypatch.setattr(fo, "catia_list_faces", lambda s, scope: {"faces": faces})
    st.s = s
    return st


def test_a_solid_gets_a_point_on_its_largest_face(fake):
    fake.m = {"Volume": 1e-6, "Area": 1e-3}
    r = fo.catia_point_on_element(fake.s, "Body.3", name="P")
    assert fake.made[0] == ("catia_gsd_extract", ("face#2@Body.3",)) and fake.hidden == ["P_Face"]
    assert fake.made[1][0] == "catia_gsd_point_on_surface" and r["how"].startswith("solid")


def test_a_curve_gets_its_middle(fake):
    fake.m = {"Length": 0.1}
    r = fo.catia_point_on_element(fake.s, "Line.1", name="P")
    assert fake.made == [("catia_gsd_point_on_curve", ("Line.1", 0.5))] and r["how"].startswith("curve")


def test_a_surface_gets_its_middle_and_a_face_is_extracted_first(fake):
    fake.m = {"Area": 0.2}
    fo.catia_point_on_element(fake.s, "Join.1", name="P")
    assert [k for k, _ in fake.made] == ["catia_gsd_point_on_surface"]
    fake.made.clear()
    fo.catia_point_on_element(fake.s, "Selection_RSur:(Face:(Brp:(Pad.1;1)))", name="P")
    assert [k for k, _ in fake.made] == ["catia_gsd_extract", "catia_gsd_point_on_surface"]


def test_a_point_is_copied(fake):
    fake.m = {}
    r = fo.catia_point_on_element(fake.s, "Point.1", name="P")
    assert fake.made == [("catia_gsd_point", (1.0, 2.0, 3.0))] and r["how"].startswith("point")
