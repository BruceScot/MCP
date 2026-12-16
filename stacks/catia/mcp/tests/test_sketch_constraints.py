import pytest

from catia_mcp.core.errors import DocumentError, FeatureError, ReferenceError_, ValidationError_

from .conftest import call

RECT = {"type": "rectangle", "id": "r", "x": 0, "y": 0, "width": 80, "height": 50, "centered": True}
DIAG = {"type": "line", "id": "diag", "x1": -40, "y1": -25, "x2": 40, "y2": 25, "construction": True}
FULL = [
    {"type": "length", "elements": ["r.bottom"], "value": 80, "name": "Width"},
    {"type": "length", "elements": ["r.left"], "value": 50, "name": "Height"},
    {"type": "midpoint", "elements": ["O", "diag"]},
]


def _sketch(app, name):
    return app.ActiveDocument.Part.MainBody.Sketches.Item(name)


def test_fully_constrained_centred_rectangle(tools, s, app):
    call(tools, s, "catia_new_part")
    r = call(tools, s, "catia_create_sketch", elements=[RECT, DIAG], constraints=FULL, name="Plate")
    assert r["dof_estimate"] == 0 and r["constraint_state"] == "fully constrained"
    assert r["constraints_added"] == 7  # 4 shape (H/V) + 3 requested
    assert set(r["ids"]["r"]["parts"]) == {"bottom", "right", "top", "left", "p1", "p2", "p3", "p4"}
    assert r["ids"]["diag"]["parts"]["start"] == r["ids"]["r"]["parts"]["p1"]  # shared corner point
    sk = _sketch(app, "Plate")
    width = sk.Constraints.Item("Width")
    assert width.Type == 5 and width.Dimension.Value == 80
    assert not sk.editing


def test_under_and_over_constrained_are_reported(tools, s):
    call(tools, s, "catia_new_part")
    r = call(tools, s, "catia_create_sketch", elements=[RECT], name="Loose")
    assert r["dof_estimate"] == 4 and r["constraint_state"] == "under-constrained"
    r = call(
        tools,
        s,
        "catia_sketch_constrain",
        sketch="Loose",
        constraints=[
            {"type": "length", "elements": [r["ids"]["r"]["parts"]["bottom"]], "value": 80},
            {"type": "length", "elements": [r["ids"]["r"]["parts"]["top"]], "value": 80},
            {"type": "length", "elements": [r["ids"]["r"]["parts"]["left"]], "value": 50},
            {"type": "distance", "elements": [r["ids"]["r"]["parts"]["p1"], "V"], "value": 40},
            {"type": "distance", "elements": [r["ids"]["r"]["parts"]["p1"], "H"], "value": 25},
        ],
    )
    assert r["dof_estimate"] == -1 and r["constraint_state"].startswith("over-constrained")


def test_circle_diameter_and_concentric_to_origin(tools, s, app):
    call(tools, s, "catia_new_part")
    r = call(
        tools,
        s,
        "catia_create_sketch",
        elements=[{"type": "circle", "id": "c", "cx": 0, "cy": 0, "r": 4}],
        constraints=[
            {"type": "diameter", "elements": ["c"], "value": 10, "name": "D"},
            {"type": "coincident", "elements": ["c.center", "O"]},
        ],
        name="Bore",
    )
    assert r["dof_estimate"] == 0
    assert _sketch(app, "Bore").Constraints.Item("D").Dimension.Value == 5  # radius = d / 2


def test_failed_constraint_rolls_back_the_whole_sketch(tools, s, app):
    call(tools, s, "catia_new_part")
    sk_coll = app.ActiveDocument.Part.MainBody.Sketches
    from .fake_catia import SkConstraints

    SkConstraints.fail_types = {8}
    try:
        with pytest.raises(FeatureError) as e:
            call(
                tools,
                s,
                "catia_create_sketch",
                elements=[RECT],
                constraints=[{"type": "parallel", "elements": ["r.bottom", "r.top"]}],
                name="Bad",
            )
    finally:
        SkConstraints.fail_types = set()
    assert "Constraint 1 (parallel" in str(e.value)
    assert sk_coll.Count == 0


def test_constrain_existing_sketch_by_catia_names_and_rollback(tools, s, app):
    call(tools, s, "catia_new_part")
    r = call(tools, s, "catia_create_sketch", elements=[RECT], name="S")
    bottom = r["ids"]["r"]["parts"]["bottom"]
    sk = _sketch(app, "S")
    part = app.ActiveDocument.Part
    part.fail_update_when = lambda p: any(
        c.Dimension is not None and c.Dimension.Value > 500 for c in sk.Constraints._items
    )
    with pytest.raises(FeatureError) as e:
        call(
            tools,
            s,
            "catia_sketch_constrain",
            sketch="S",
            constraints=[{"type": "length", "elements": [bottom], "value": 900}],
        )
    assert "were removed" in str(e.value)
    assert sk.Constraints.Count == 4  # only the rectangle shape constraints remain
    ok = call(
        tools,
        s,
        "catia_sketch_constrain",
        sketch="S",
        constraints=[{"type": "length", "elements": [bottom], "value": 80, "name": "W"}],
    )
    assert ok["created"] == ["W"]
    r = call(tools, s, "catia_sketch_set_dimension", sketch="S", constraint="W", value=120)
    assert r == {"ok": True, "constraint": "W", "old": 80.0, "new": 120.0}
    with pytest.raises(FeatureError) as e:
        call(tools, s, "catia_sketch_set_dimension", sketch="S", constraint="W", value=600)
    assert "restored 120.0" in str(e.value)
    assert sk.Constraints.Item("W").Dimension.Value == 120


def test_endpoint_suffix_on_catia_names(tools, s, app):
    call(tools, s, "catia_new_part")
    r = call(
        tools,
        s,
        "catia_create_sketch",
        elements=[{"type": "line", "id": "l", "x1": 0, "y1": 0, "x2": 10, "y2": 5}],
        name="L",
    )
    line = r["ids"]["l"]["name"]
    r = call(
        tools,
        s,
        "catia_sketch_constrain",
        sketch="L",
        constraints=[
            {"type": "coincident", "elements": [f"{line}.start", "O"]},
            {"type": "horizontal", "elements": [line]},
            {"type": "length", "elements": [line], "value": 10},
        ],
    )
    assert r["dof_estimate"] == 0


def test_validation_happens_before_catia(tools, s, app):
    call(tools, s, "catia_new_part")
    bad = [
        ([{"type": "length", "elements": ["a", "b"], "value": 3}], "takes 1 element"),
        ([{"type": "parallel", "elements": ["a", "b"], "value": 3}], "takes no value"),
        ([{"type": "distance", "elements": ["a", "b"]}], "needs a value"),
        ([{"type": "radius", "elements": ["a"], "value": -1}], "> 0"),
        ([{"type": "horizontal", "elements": ["a"], "driven": True}], "only dimensional"),
    ]
    for csts, msg in bad:
        with pytest.raises(ValidationError_) as e:
            call(tools, s, "catia_create_sketch", elements=[RECT], constraints=csts)
        assert msg in str(e.value)
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_create_sketch", elements=[RECT, dict(RECT)])  # duplicate id
    with pytest.raises(FeatureError) as e:
        call(tools, s, "catia_create_sketch", elements=[RECT], constraints=[{"type": "horizontal", "elements": ["r"]}])
    assert "compound element" in str(e.value)
    assert app.ActiveDocument.Part.MainBody.Sketches.Count == 0


def test_sketch_info_and_delete(tools, s):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_create_sketch", elements=[RECT, DIAG], constraints=FULL, name="P")
    info = call(tools, s, "catia_sketch_info", sketch="P")
    assert info["axes"]["O"].startswith("Origin")
    pts = [e for e in info["elements"] if e["type"] == "Point2D"]
    assert sorted(tuple(p["xy"]) for p in pts) == [(-40, -25), (-40, 25), (40, -25), (40, 25)]
    width = next(c for c in info["constraints"] if c["name"] == "Width")
    assert width["type"] == "length" and width["value"] == 80 and width["parameter"].endswith("Length")
    assert info["dof_estimate"] == 0
    r = call(tools, s, "catia_sketch_delete", sketch="P", items=["Width"])
    assert r["dof_estimate"] == 1
    with pytest.raises(DocumentError):
        call(tools, s, "catia_sketch_delete", sketch="P", items=["Nope"])


def test_unknown_reference_message(tools, s):
    call(tools, s, "catia_new_part")
    call(tools, s, "catia_create_sketch", elements=[RECT], name="S")
    with pytest.raises(FeatureError) as e:
        call(
            tools,
            s,
            "catia_sketch_constrain",
            sketch="S",
            constraints=[{"type": "horizontal", "elements": ["Line.999"]}],
        )
    assert "No sketch element 'Line.999'" in str(e.value)
    assert isinstance(e.value.__cause__, ReferenceError_)


def test_slot_is_closed_tangent_and_constrainable(tools, s, app):
    call(tools, s, "catia_new_part")
    slot = {"type": "slot", "id": "slot1", "x1": 0, "y1": 0, "x2": 40, "y2": 0, "r": 5}
    r = call(
        tools,
        s,
        "catia_create_sketch",
        elements=[slot],
        constraints=[{"type": "radius", "elements": ["slot1.arc1"], "value": 5, "name": "R"}],
        name="Hole",
    )
    assert r["elements_drawn"] == 4 and r["constraints_added"] == 5  # 2 lines + 2 arcs; 4 tangencies + radius
    assert set(r["ids"]["slot1"]["parts"]) == {"side1", "side2", "arc1", "arc2", "c1", "c2"}
    sk = _sketch(app, "Hole")
    parts = {g.Name: g for g in sk.GeometricElements._items}
    names = r["ids"]["slot1"]["parts"]
    side1, side2, arc1, arc2 = (parts[names[k]] for k in ("side1", "side2", "arc1", "arc2"))
    assert side1.coords == (0, 5, 40, 5) and side2.coords == (40, -5, 0, -5)
    # one closed contour: every end point is shared
    assert side1.EndPoint is arc2.EndPoint and arc2.StartPoint is side2.StartPoint
    assert side2.EndPoint is arc1.EndPoint and arc1.StartPoint is side1.StartPoint
    tangents = [k for k in sk.Constraints._items if k.Type == 4]
    assert len(tangents) == 4
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_create_sketch", elements=[dict(slot, x2=0)], name="Bad")


def test_project_and_intersect_3d_geometry(tools, s, app):
    from .fake_catia import Factory2D

    call(tools, s, "catia_new_part")
    call(tools, s, "catia_gsd_point", x=10, y=0, z=30, name="P1", geo_set="Inputs")
    call(tools, s, "catia_gsd_point", x=60, y=0, z=30, name="P2", geo_set="Inputs")
    call(tools, s, "catia_gsd_line", start="P1", end="P2", name="L1", geo_set="Inputs")
    call(tools, s, "catia_create_sketch", support="xy", elements=[RECT], name="S")
    r = call(tools, s, "catia_sketch_project", sketch="S", elements=["L1", "P2"], construction=True)
    sk = _sketch(app, "S")
    made = [sk.GeometricElements.Item(n) for n in r["created"]]
    assert [g._type_name for g in made] == ["Line2D", "Point2D"] and all(g.Construction for g in made)
    assert made[0].source.Name == "L1"
    r = call(tools, s, "catia_sketch_project", sketch="S", elements=["L1"], mode="intersection")
    assert sk.GeometricElements.Item(r["created"][0])._type_name == "Point2D"
    before = sk.GeometricElements.Count
    Factory2D.fail_3d = True
    try:
        with pytest.raises(FeatureError, match="Nothing was kept"):
            call(tools, s, "catia_sketch_project", sketch="S", elements=["L1"])
    finally:
        Factory2D.fail_3d = False
    assert sk.GeometricElements.Count == before and not sk.editing


def test_sketch_translate_moves_one_feature_in_the_sketch_plane(tools, s, app):
    call(tools, s, "catia_new_part")
    circle = {"type": "circle", "cx": 0, "cy": 0, "r": 10}
    call(tools, s, "catia_create_sketch", elements=[circle], name="Sketch_Cylinder")
    sk = _sketch(app, "Sketch_Cylinder")
    r = call(tools, s, "catia_sketch_translate", sketch="Sketch_Cylinder", dx=10)
    assert r["ok"] and r["origin_after"] == [10, 0, 0] and r["in_sketch_hv_mm"] == [10, 0]
    assert sk.axis_data[:3] == [10, 0, 0] and sk.axis_data[3:] == [1, 0, 0, 0, 1, 0]
    with pytest.raises(ValidationError_, match="leaves the plane"):  # Z is the normal of an XY sketch
        call(tools, s, "catia_sketch_translate", sketch="Sketch_Cylinder", dz=5)
    with pytest.raises(ValidationError_):
        call(tools, s, "catia_sketch_translate", sketch="Sketch_Cylinder")
    # the part fails to update: the old position comes back
    app.ActiveDocument.Part.fail_update_when = lambda part: sk.axis_data[0] > 15
    with pytest.raises(FeatureError, match="Restored"):
        call(tools, s, "catia_sketch_translate", sketch="Sketch_Cylinder", dx=10)
    assert sk.axis_data[:3] == [10, 0, 0]
