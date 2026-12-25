"""Tasks 49 / 50 (12-23): problem elements listed on a failed update; a taken part number gets a suffix."""

from types import SimpleNamespace as NS

from catia_mcp.tools.session_tools import tree_problems


class Coll(list):
    @property
    def Count(self):  # noqa: N802 - CATIA collection
        return len(self)

    def Item(self, i):  # noqa: N802
        return self[i - 1]


def test_deactivated_and_failed_elements_are_listed_with_their_set():
    ok, bad, off, pad = NS(Name="Point.1"), NS(Name="Project.16"), NS(Name="Line.3"), NS(Name="Pad.1")
    inner = NS(Name="Construction", HybridShapes=Coll([off]), HybridBodies=Coll())
    gs = NS(Name="TextFrame", HybridShapes=Coll([ok, bad]), HybridBodies=Coll([inner]))
    body = NS(Name="PartBody", Shapes=Coll([pad]), HybridShapes=Coll(), HybridBodies=Coll())
    part = NS(
        Bodies=Coll([body]),
        HybridBodies=Coll([gs]),
        IsInactive=lambda x: x is off,
        IsUpToDate=lambda x: x is not bad,
    )
    assert tree_problems(part) == ["TextFrame/Project.16: not up to date", "TextFrame/Construction/Line.3: inactive"]


def test_a_new_part_takes_a_suffix_when_its_part_number_is_open_already():
    """Task 50: FlangeSupportTest.CATPart of the previous run was still open; CATIA refused the same part number."""
    from catia_mcp.tools.documents import _new

    class Product:
        taken = {"FlangeSupportTest"}

        def __setattr__(self, k, v):
            if k == "PartNumber" and v in self.taken:
                raise OSError("The method PartNumber failed")
            object.__setattr__(self, k, v)

    doc = NS(Name="Part3.CATPart", Product=Product())
    s = NS(app=NS(Documents=NS(Add=lambda kind: doc)))
    r = _new(s, "Part", "FlangeSupportTest")
    assert r["part_number"] == "FlangeSupportTest_2" and doc.Product.PartNumber == "FlangeSupportTest_2"
    assert "open already" in r["warnings"][0]


def test_new_elements_lists_what_a_run_added_with_its_state(tools, s):
    """Marked before a run, listed after it: only the added elements, with their set and whether they built."""
    from .conftest import call

    call(tools, s, "catia_new_part")
    assert call(tools, s, "catia_new_elements", mark=True)["marked"] >= 1
    call(tools, s, "catia_gsd_point", x=0, y=0, z=0, name="P0")
    call(tools, s, "catia_gsd_point", x=10, y=0, z=0, name="P1")
    out = call(tools, s, "catia_new_elements")
    names = [e["element"].rsplit("/", 1)[-1] for e in out["elements"]]
    assert out["count"] == len(names) and {"P0", "P1"} <= set(names), out
    assert out["problems"] == 0 and all(e["type"] for e in out["elements"])
