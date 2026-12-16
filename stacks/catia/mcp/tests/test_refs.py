import pytest

from catia_mcp.core import refs
from catia_mcp.core.com import unwrap
from catia_mcp.core.errors import ReferenceError_

from . import fake_catia
from .conftest import call


@pytest.mark.parametrize(
    "token,kind,extra",
    [
        ("xy", "origin", {"name": "PlaneXY"}),
        ("ZX plane", "origin", {"name": "PlaneZX"}),
        ("xz", "origin", {"name": "PlaneZX"}),
        ("Pad.1", "name", {"name": "Pad.1"}),
        ("Geometrical Set.1", "name", {"name": "Geometrical Set.1"}),
        ("edge@40,25,10", "proximity", {"topo": "edge", "point": (40.0, 25.0, 10.0), "scope": None}),
        ("FACE@ -1.5e1, .5 ,0@Body.2", "proximity", {"topo": "face", "point": (-15.0, 0.5, 0.0), "scope": "Body.2"}),
        ("edge#12", "index", {"topo": "edge", "index": 12}),
        ("face#3@Pad.1", "index", {"topo": "face", "index": 3, "scope": "Pad.1"}),
    ],
)
def test_parse(token, kind, extra):
    t = refs.parse(token)
    assert t.kind == kind
    for k, v in extra.items():
        assert getattr(t, k) == v


@pytest.mark.parametrize("token", ["", "edge@1,2", "face#0", "edge@a,b,c"])
def test_parse_rejects(token):
    with pytest.raises(ReferenceError_):
        refs.parse(token)


def test_format_point():
    assert refs.format_point((40.0, -0.5, 1.23456)) == "40,-0.5,1.2346"
    assert refs.format_point((0.0, 0.0, 0.0)) == "0,0,0"


def _box(s, tools, part_number="Dup"):
    """A part with a fake 80 x 50 x 20 box topology on its in-work body."""
    call(tools, s, "catia_new_part", part_number=part_number)
    doc, part = s.part_doc()
    body = unwrap(s.work_body(part))
    fake_catia.add_box_topology(body, 80, 50, 20)
    return doc, part, body


def test_coincident_edge_copies_collapse_to_one_candidate(s, tools):
    """CATIA can report the same edge twice; that is not an ambiguity."""
    doc, part, body = _box(s, tools)
    body._topology["edge"].append(body._topology["edge"][0])  # same edge, second copy

    groups = refs.resolve_groups(s, doc, part, ["edge@0,-25,0"])
    assert len(groups[0]) == 2, "both copies must stay reachable for retries"
    primary = refs.resolve(s, doc, part, "edge@0,-25,0")
    assert unwrap(primary) is unwrap(groups[0][0])
    assert len(refs.resolve_many(s, doc, part, ["edge@0,-25,0"])) == 1
    assert call(tools, s, "catia_list_edges")["total"] == 12


def test_different_edges_through_one_point_stay_ambiguous(s, tools):
    doc, part, body = _box(s, tools)
    # Same point, different geometry: a real ambiguity the resolver must report.
    body._topology["edge"].append(fake_catia.Reference(body, "edge", (0, -25, 0), 50))

    with pytest.raises(ReferenceError_):
        refs.resolve(s, doc, part, "edge@0,-25,0")
