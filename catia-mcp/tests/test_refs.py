import pytest

from catia_mcp.core import refs
from catia_mcp.core.errors import ReferenceError_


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
