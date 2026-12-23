"""Frame of lettering on a tailgate (geometry read-back replaced: the fake measures nothing)."""

import pytest

from catia_mcp.core.session import TMP_SET_NAME
from catia_mcp.tools import frame

from .conftest import call

# two letters, x (= u) from -10 to 20 and y (= v) from -3 to 4; panel z = 0, centre at the origin
LETTERS = {"LetterA": (-10, 0, -3, 4), "LetterB": (5, 20, -2, 1)}


@pytest.fixture
def scene(tools, s, monkeypatch):
    call(tools, s, "catia_new_part")
    for n in ("LetterA", "LetterB", "R0"):
        call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name=n, geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=1, y=0, z=0, name="R1", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="R0", end="R1", name="CharLine", geo_set="Inputs")
    call(tools, s, "catia_gsd_plane_offset", reference="xy", offset=0, name="Panel", geo_set="Inputs")

    monkeypatch.setattr(frame, "_cog", lambda s, n: [5.0, 0.5, 3.0])
    monkeypatch.setattr(frame, "_xyz", lambda s, n: [0.0, 0.0, 0.0])
    # the panel normal is +Z; the character line's tangent leans out of the panel (its Z part is removed)
    monkeypatch.setattr(frame, "_line_dir", lambda s, n: [0.0, 0.0, 1.0] if n.endswith("_N") else [0.98, 0.0, 0.2])

    def dist(s, plane, solid):
        x0, x1, y0, y1 = LETTERS[solid]
        reach = {"Pu1": x1, "Pu0": -x0, "Pv1": y1, "Pv0": -y0}[plane.rsplit("_", 1)[1]]
        return frame._FAR - reach

    monkeypatch.setattr(frame, "_dist", dist)


def _set_names(app):
    return [h.Name for h in app.ActiveDocument.Part.HybridBodies._items]


def _shapes(app, geo_set):
    hb = next(h for h in app.ActiveDocument.Part.HybridBodies._items if h.Name == geo_set)
    return {x.Name: x for x in hb.HybridShapes._items}


def test_letters_extent_reads_without_leaving_anything(tools, s, app, scene):
    before = _set_names(app)
    r = call(tools, s, "catia_letters_extent", solids=["LetterA", "LetterB"], panel="Panel", reference="CharLine")
    assert r["extent_mm"] == {"u_min": -10, "u_max": 20, "v_min": -3, "v_max": 4} and r["size_mm"] == [30, 7]
    assert r["u"] == [1.0, 0.0, 0.0] and r["v"] == [0.0, 1.0, 0.0] and r["normal"] == [0.0, 0.0, 1.0]
    assert _set_names(app) == before and TMP_SET_NAME not in _set_names(app)  # scratch removed


def test_projected_frame_builds_four_named_curves_on_the_panel(tools, s, app, scene):
    r = call(
        tools, s, "catia_projected_frame", solids=["LetterA", "LetterB"], panel="Panel", reference="CharLine",
        margin=1, name="Logo", geo_set="Frame",
    )  # fmt: skip
    assert r["curves"] == {"U1": "Logo_U1", "V2": "Logo_V2", "U2": "Logo_U2", "V1": "Logo_V1"}
    assert r["size_mm"] == [30, 7] and r["margin_mm"] == 1
    frame_set = _shapes(app, "Frame")
    assert set(frame_set) == {"Logo_U1", "Logo_U2", "Logo_V1", "Logo_V2"}
    side = frame_set["Logo_U1"]
    assert side.Normal is False and side.Direction is not None  # projected along the panel normal at the centre
    built = _shapes(app, frame.CONSTRUCTION)
    assert built["Logo_P1"].xyz == (-11, -4, 0) and built["Logo_P3"].xyz == (21, 5, 0)  # extents + margin
    assert {"Logo_U", "Logo_V", "Logo_N", "Logo_Center"} <= set(built)  # axis lines to translate the curves along
    assert TMP_SET_NAME not in _set_names(app)

    # e.g. "move the left side 5 mm outwards": along the frame's own u axis
    out = call(tools, s, "catia_gsd_translate", element="Logo_V1", direction="Logo_U", distance=-5, geo_set="Frame")
    assert out["ok"]


def test_reference_along_the_normal_is_refused(tools, s, app, scene):
    with pytest.raises(Exception, match="along the panel normal"):
        call(tools, s, "catia_letters_extent", solids=["LetterA"], panel="Panel", reference=[0, 0, 1])


def test_a_frame_is_not_built_twice_under_one_name(tools, s, app, scene):
    """Assistant log 12-20: after the frame was built the model called again and failed on 'Logo_Cog'."""
    args = {"solids": ["LetterA", "LetterB"], "panel": "Panel", "reference": "CharLine", "name": "Logo"}
    call(tools, s, "catia_projected_frame", **args)
    assert app.ActiveDocument.Part.HybridBodies.Item(frame.CONSTRUCTION)._hidden  # process data kept, hidden
    with pytest.raises(Exception, match="already exists"):
        call(tools, s, "catia_projected_frame", **args)


def test_frame_sketch_defaults_to_5mm_and_adds_a_third_sketch_only_when_offset2_is_given(tools, s, app, scene):
    r = call(
        tools, s, "catia_frame_sketch", solids=["LetterA", "LetterB"], panel="Panel", reference="CharLine",
        margin=5, name="Logo",
    )  # fmt: skip
    assert r["sketch"] == "Logo_Sketch1" and r["corners"][0] == [-15, -8, 0] and r["corners"][2] == [25, 9, 0]
    outer = r["sketches"][1]
    assert outer["sketch"] == "Logo_Sketch2" and outer["margin_mm"] == 10 and outer["corners"][0] == [-20, -13, 0]
    assert len(r["sketches"]) == 2 and r["offset2_mm"] is None
    for name in ("Logo_Sketch1", "Logo_Sketch2"):
        sketch = next(sk for sk in app.ActiveDocument.Part.MainBody.Sketches._items if sk.Name == name)
        lines = [g for g in sketch.GeometricElements._items if getattr(g, "coords", None) and len(g.coords) == 4]
        assert len(lines) == 4
    assert TMP_SET_NAME not in _set_names(app)

    three = call(
        tools, s, "catia_frame_sketch", solids=["LetterA", "LetterB"], panel="Panel", reference="CharLine",
        margin=0, offset=5, offset2=7, name="Three",
    )  # fmt: skip
    assert [x["sketch"] for x in three["sketches"]] == ["Three_Sketch1", "Three_Sketch2", "Three_Sketch3"]
    s3 = three["sketches"][2]
    assert s3["margin_mm"] == 12 and s3["corners"][0] == [-22, -15, 0] and three["offset2_mm"] == 7
    assert TMP_SET_NAME not in _set_names(app)

    one = call(
        tools, s, "catia_frame_sketch", solids=["LetterA", "LetterB"], panel="Panel", reference="CharLine",
        offset=0, name="Only",
    )  # fmt: skip
    assert [x["sketch"] for x in one["sketches"]] == ["Only_Sketch1"]
    with pytest.raises(Exception, match="offset2 needs sketch 2"):
        call(
            tools, s, "catia_frame_sketch", solids=["LetterA", "LetterB"], panel="Panel", reference="CharLine",
            offset=0, offset2=5, name="Bad",
        )  # fmt: skip


def test_a_frame_sketch_rerun_keeps_the_earlier_frame(tools, s, app, scene):
    """Designer 12-23: nothing is deleted; the earlier sketches and plane are renamed Logo_Old1_... and hidden."""
    args = {"solids": ["LetterA", "LetterB"], "panel": "Panel", "reference": "CharLine", "name": "Logo"}
    first = call(tools, s, "catia_frame_sketch", **args)
    again = call(tools, s, "catia_frame_sketch", **args)
    assert "kept_old" not in first and again["kept_old"] == "Logo_Old1"
    assert again["sketch"] == "Logo_Sketch1" and again["plane"] == "Logo_Plane"
    names = {sk.Name for sk in app.ActiveDocument.Part.MainBody.Sketches._items}
    assert {"Logo_Sketch1", "Logo_Sketch2", "Logo_Old1_Sketch1", "Logo_Old1_Sketch2"} <= names


def test_a_feature_of_a_body_stands_for_the_body(tools, s, app):
    call(tools, s, "catia_new_part")
    rect = {"type": "rectangle", "id": "r", "x": 0, "y": 0, "width": 10, "height": 5}
    call(tools, s, "catia_create_sketch", support="xy", elements=[rect], name="S")
    call(tools, s, "catia_pad", sketch="S", length=2, name="Solid.1")
    assert frame._bodies(s, ["Solid.1", "PartBody", "Other"]) == ["PartBody", "Other"]


def test_the_run_direction_falls_back_when_the_edge_takes_no_projection(monkeypatch):
    """Task 40: the run picked as an edge of the solid: projecting onto it fails; an extracted curve is used."""
    from catia_mcp.tools import frame

    tried = []

    def project(s, el, support, name=None, geo_set=None, **kw):
        tried.append(support)
        if support == "EdgeOfSolid":
            raise RuntimeError("The method UpdateObject failed")
        return {"name": name}

    monkeypatch.setattr(frame, "catia_gsd_project", project)
    monkeypatch.setattr(frame, "catia_gsd_extract", lambda s, el, name=None, geo_set=None: {"name": name})
    monkeypatch.setattr(frame, "catia_gsd_line_tangent", lambda s, c, p, ln, name=None, geo_set=None: {"name": name})
    monkeypatch.setattr(frame, "_line_dir", lambda s, n: [1.0, 0.0, 0.0])
    monkeypatch.setattr(frame, "_delete", lambda s, n: None)
    assert frame._run_direction(None, "C", "EdgeOfSolid", "F", "Cons") == [1.0, 0.0, 0.0]
    assert tried == ["EdgeOfSolid", "F_RefC"]


def test_with_the_letter_normal_the_plane_is_built_first_and_the_panel_is_not_projected_on(tools, s, app, scene):
    """Tasks 43/44: projecting the centre onto a panel joined from picked faces failed; the plane comes first."""
    projected = []
    real = frame.catia_gsd_project
    frame.catia_gsd_project = lambda *a, **k: projected.append(a) or real(*a, **k)
    try:
        r = call(
            tools, s, "catia_letters_extent", solids=["LetterA", "LetterB"], panel="Panel", reference=[1, 0, 0],
            normal=[0, 0, 2],
        )  # fmt: skip
    finally:
        frame.catia_gsd_project = real
    assert projected == [] and r["normal"] == [0.0, 0.0, 1.0] and r["extent_mm"]["u_max"] == 20


def test_a_sketch_is_projected_as_a_3d_curve_and_the_text_normal_line_is_infinite(tools, s, app, scene):
    """Task 51: CATIA did not project the frame sketch itself (made into space lines first), and the line along the
    picked text normal stopped short of the panel (now infinite)."""
    lines = []
    real = frame.catia_gsd_line_pt_dir
    frame.catia_gsd_line_pt_dir = lambda *a, **k: lines.append(k.get("infinite")) or real(*a, **k)
    try:
        call(
            tools, s, "catia_frame_sketch", solids=["LetterA", "LetterB"], panel="Panel", reference=[1, 0, 0],
            normal=[0, 0, 1], name="Tf",
        )  # fmt: skip
    finally:
        frame.catia_gsd_line_pt_dir = real
    assert lines == [True]
    r = call(tools, s, "catia_gsd_project", element="Tf_Sketch2", support="Panel", direction=[0, 0, 1], name="Tf_O2")
    assert r["name"] == "Tf_O2"
    made = {x.Name: x for h in app.ActiveDocument.Part.HybridBodies._items for x in h.HybridShapes._items}
    assert "Tf_Sketch2_Curve" in made and "Tf_Sketch2_Curve_L4" in made  # 4 sides rebuilt in space, then joined
    assert made["Tf_O2"].elem.Name == "Tf_Sketch2_Curve"  # the projection takes the curve, not the sketch
    assert "Tf_Sketch2_Curve_P1a" in made


def test_with_the_letter_normal_the_run_is_its_ends_projected_onto_the_frame_plane(tools, s, app, scene, monkeypatch):
    """Designer 12-23: the text normal alone sets the plane; the run's start and end projected onto it give the long
    side (projecting the centre onto the run failed in task 64)."""
    monkeypatch.setattr(frame.refs, "resolve", lambda *a: "ref")
    monkeypatch.setattr(s, "spa", lambda doc: type("Spa", (), {"GetMeasurable": lambda self, r: r})())
    monkeypatch.setattr(s, "vbs_array", lambda *a: (0, 0, 7, 5, 1, 7, 10, 0, -3))  # start, middle, end
    made = []
    monkeypatch.setattr(frame, "catia_gsd_point", lambda s_, *xyz, **k: made.append((k["name"], list(xyz))))
    t = frame._run_on_plane(s, "Run", [0.0, 0.0, 1.0], [1.0, 2.0, 0.0], "F", "Cons")
    assert t == [10.0, 0.0, 0.0]
    assert made == [("F_Run1", [0.0, 0.0, 0.0]), ("F_Run2", [10.0, 0.0, 0.0])]
