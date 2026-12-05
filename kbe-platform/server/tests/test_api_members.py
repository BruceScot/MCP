"""CATIA members that do not exist: caught in catia-mcp modules, explained to repair, sample library pointed out."""

from __future__ import annotations

from kbe_platform.codecheck.apimodel import ApiModel
from kbe_platform.codecheck.pycom import unknown_members, used_members
from kbe_platform.workflow.context import absent_members

API = {
    "release": "V5R34",
    "complete": True,
    "interfaces": {
        "HybridShapeFactory": {
            "members": {"AddNewBlend": {"kind": "method", "params": [], "returns": "HybridShapeBlend"}},
        },
        "HybridShapeBlend": {
            "members": {
                "SetCurve": {"kind": "method", "params": ["iLimit", "iCurve"]},
                "SetContinuity": {"kind": "method", "params": ["iLimit", "iContinuity"]},
                "SetTensionInDouble": {"kind": "method", "params": ["iLimit", "iType", "t1", "t2"]},
            },
        },
        "AnyObject": {"members": {"Name": {"kind": "property"}}},
        "Part": {"members": {"HybridShapeFactory": {"kind": "property", "returns": "HybridShapeFactory"}}},
    },
}

MODULE = """
from typing import Optional
from ..core.session import Session, safe_get

_CURVE_1 = ("FirstCurve", "Curve1")

def catia_gsd_blend(s: Session, curve1: str, name: Optional[str] = None) -> dict:
    hsf = s.part.HybridShapeFactory
    blend = hsf.AddNewBlend()
    blend.SetCurve(1, s.ref(curve1))
    blend.SecondCurve = s.ref(curve1)
    setattr(blend, "SetFirstCurve", 1)
    return {"name": safe_get(blend, "Name")}
"""


def test_used_members_include_names_written_as_strings():
    names = {n for n, _ in used_members(MODULE)}
    assert {"HybridShapeFactory", "AddNewBlend", "SetCurve", "SecondCurve", "SetFirstCurve", "Name"} <= names
    assert {"FirstCurve", "Curve1"} <= names  # a list of guessed member names
    assert "Optional" not in names and "Session" not in names  # Python names, not COM members


def test_unknown_members_only_with_the_complete_type_library():
    issues = unknown_members(MODULE, ApiModel.from_dict(API))
    by_name = {i.message.split("没有成员 ")[1].split("（")[0]: i for i in issues}
    assert set(by_name) == {"FirstCurve", "Curve1", "SecondCurve", "SetFirstCurve"}
    assert all(i.severity == "error" for i in issues)
    assert "SetCurve" in by_name["SetFirstCurve"].hint
    assert unknown_members(MODULE, ApiModel.from_dict(API | {"complete": False})) == []  # the sample: no verdict


def test_absent_members_show_what_the_object_really_has():
    model = ApiModel.from_dict(API)
    lines = absent_members(model, ["AddNewBlend.FirstCurve", "HybridShapeBlend.SetCurve", "Nothing.Here"])
    assert len(lines) == 1
    assert "HybridShapeBlend 没有成员 FirstCurve" in lines[0] and "SetCurve" in lines[0] and "SetTensionInDouble" in lines[0]
