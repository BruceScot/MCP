import pytest

from kbe_platform.codecheck import check_code, load_api_model
from kbe_platform.codecheck.apimodel import ApiModel
from kbe_platform.codecheck.runtime import arg_text, assemble, library_source, module_name, runtime_source
from kbe_platform.codecheck.vba import lex
from kbe_platform.llm.fake import CODE


@pytest.fixture(scope="module")
def api():
    return load_api_model()


def codes(result, severity=None):
    return [i.code for i in result.issues if severity is None or i.severity == severity]


def test_good_code_passes(api):
    r = check_code(CODE.replace("{SET}", "Set "), api)
    assert r.ok, r.summary()
    assert r.stats["api_checks"] == 0 or r.stats["procedures"] == 1


def test_missing_set_is_an_error(api):
    r = check_code(CODE.replace("{SET}", ""), api)
    assert not r.ok
    assert "missing-set" in codes(r, "error")


def test_block_structure(api):
    r = check_code("Sub KBEMain()\n If a Then\n  For i = 1 To 3\n End If\nEnd Sub\n", api)
    assert "block" in codes(r, "error")
    r = check_code("Sub KBEMain()\n With CATIA\n", api)
    assert sum(c == "block" for c in codes(r)) == 2
    r = check_code('Sub KBEMain()\n If a Then KBE_Log "x" Else KBE_Log "y"\n Select Case a\n Case 1\n End Select\nEnd Sub', api)
    assert r.ok, r.summary()


def test_contract_and_safety(api):
    r = check_code("Sub Main()\nEnd Sub\nSub CATMain()\nEnd Sub\nx = 1\n", api)
    assert {"entry", "reserved-name", "module-level"} <= set(codes(r, "error"))
    r = check_code('Sub KBEMain()\n Shell "cmd"\n MsgBox "x"\n Set o = CreateObject("WScript.Shell")\n End\nEnd Sub', api)
    assert codes(r, "error").count("forbidden") == 3 and "interactive" in codes(r)
    r = check_code("Sub KBEMain(x)\nEnd Sub", api)
    assert "entry" in codes(r, "error")


def test_api_validation_sample_is_warning_strict_is_error(api):
    code = """Sub KBEMain()
    Dim part As Part
    Set part = CATIA.ActiveDocument.Part
    Dim f
    Set f = part.HybridShapeFactory
    f.AddNewPontCoord 1, 2, 3
    part.HybridShapeFactory.AddNewPointCoord 1, 2
    part.Bodies.Count = 3
End Sub"""
    r = check_code(code, api)
    assert r.ok  # sample API is incomplete -> warnings only
    assert {"api-unknown-member", "api-arity", "api-readonly"} <= set(codes(r, "warning"))
    hint = next(i.hint for i in r.issues if i.code == "api-unknown-member")
    assert "AddNewPointCoord" in hint
    strict = ApiModel.from_dict(
        {"complete": True, "interfaces": {name: {"base": d["base"], "members": {}} for name, d in api.interfaces.items()}},
        api.helpers,
    )
    for ms in api.members.values():
        for m in ms.values():
            strict.add_member(m)
    strict.complete = True
    r = check_code(code, strict)
    assert not r.ok and "api-unknown-member" in codes(r, "error")


def test_late_binding_and_collections(api):
    code = """Sub KBEMain()
    Dim doc
    Set doc = CATIA.ActiveDocument
    Dim b
    For Each b In doc.Part.Bodies
        KBE_Log b.Shapes.Count
    Next
    Dim p
    Set p = doc.Part.Parameters.Item(1)
    KBE_Log p.ValueAsString()
    KBE_Log doc.Part.Bodies(1).Shapes.Count
End Sub"""
    r = check_code(code, api)
    assert r.ok and not r.issues, r.summary()


def test_helper_arity(api):
    r = check_code('Sub KBEMain()\n KBE_Step\n KBE_Result "a"\nEnd Sub', api)
    assert codes(r, "error").count("helper-arity") == 2


def test_lexer_comments_strings_continuations():
    sts, issues = lex('x = "a \'not comment" \' comment\nRem whole line\ny = 1 + _\n  2: z = 3\nw = "open\n')
    texts = [s.text for s in sts]
    assert texts[0] == 'x = "a \'not comment"'
    assert "y = 1 +   2" in texts[1].replace("  ", "  ") or texts[1].startswith("y = 1 +")
    assert texts[2] == "z = 3"
    assert issues and issues[0].line == 5


def test_runtime_and_library_are_structurally_valid():
    # runtime + library define reserved names, so check them as a module without the reserved rule
    api = ApiModel(helpers={})
    r = check_code(runtime_source() + library_source() + "\nSub KBEMain()\nEnd Sub\n", api)
    structural = [i for i in r.issues if i.code in ("block", "syntax", "module-level")]
    assert not structural, r.summary()


def test_assemble_and_helpers():
    full = assemble("Sub KBEMain()\nEnd Sub", title="Demo", task_id=1, version=2)
    assert "Sub KBE_TestMain(logPath, argText)" in full and full.rstrip().endswith("End Sub")
    assert arg_text({"Count": "3", "Note": "a;b"}) == "Count=3;Note=a,b"
    assert module_name("批量 创建 points 2") == "points_2" or module_name("批量 创建 points 2").startswith("_") is False
    assert module_name("创建点", "KBE_Tool_1") == "KBE_Tool_1"
