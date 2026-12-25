"""catia_gsd_join: surfaces are joined with 'Check tangency' on, curves without (designer 12-25)."""

from types import SimpleNamespace

from catia_mcp.tools import gsd


class Join:
    def __init__(self):
        self.tangency = None

    def AddElement(self, _):  # noqa: N802 - COM name
        pass

    def SetTangencyContinuity(self, on):  # noqa: N802 - COM name
        self.tangency = on


def run(monkeypatch, area, **kw):
    made = []

    def build(s, label, name, geo_set, make, **extra):
        made.append(make(None, None, SimpleNamespace(AddNewJoin=lambda a, b: Join())))
        return {"name": name}

    def measurable(_):
        if area is None:
            raise RuntimeError("no area")
        return SimpleNamespace(Area=area)

    monkeypatch.setattr(gsd, "_extracted", lambda s, el, name: el)
    monkeypatch.setattr(gsd, "_build", build)
    monkeypatch.setattr(gsd.refs, "resolve_many", lambda s, d, p, el: list(el))
    s = SimpleNamespace(spa=lambda d: SimpleNamespace(GetMeasurable=measurable))
    out = gsd.catia_gsd_join(s, ["A", "B"], name="J", **kw)
    return out, made[0]


def test_surfaces_are_joined_with_check_tangency(monkeypatch):
    out, j = run(monkeypatch, 0.25)
    assert out["check_tangency"] is True and j.tangency is True


def test_curves_are_not(monkeypatch):
    out, j = run(monkeypatch, None)
    assert out["check_tangency"] is False and j.tangency is None


def test_it_can_be_turned_off(monkeypatch):
    out, j = run(monkeypatch, 0.25, check_tangency=False)
    assert out["check_tangency"] is False and j.tangency is None
