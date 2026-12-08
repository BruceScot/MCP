"""Python Automation programs: static check, and the assembled script run against a stand-in for pywin32."""

import subprocess
import sys

from kbe_platform.codecheck import pyauto
from kbe_platform.codecheck.apimodel import ApiModel
from kbe_platform.codecheck.languages import get_language
from kbe_platform.workflow.verify import MacroLog

TOOL = """import math


def run():
    n = int(Kbe.to_number(Kbe.arg("Count", "3")))
    Kbe.step("创建坐标点")
    part = Kbe.active_part()
    hb = Kbe.get_or_create_geoset(part, "KBE_Points")
    for i in range(1, n + 1):
        Kbe.add_point(part, hb, i * 10.0, 0, math.sqrt(4), "P%d" % i)
    Kbe.update(part)
    Kbe.result("PointCount", hb.HybridShapes.Count)
    Kbe.check("PointCount", hb.HybridShapes.Count == n, "点数 %d" % hb.HybridShapes.Count)
    if n > 5:
        Kbe.fail("too many")
"""

# a stand-in for win32com.client: just enough CATIA for the tool above
FAKE_WIN32COM = """
class _Coll:
    def __init__(self, items=None):
        self.items = items if items is not None else []
    @property
    def Count(self):
        return len(self.items)
    def Item(self, i):
        return self.items[i - 1]

class _Obj:
    Name = ""

class _HB(_Obj):
    def __init__(self):
        self.HybridShapes = _Coll()
    def AppendHybridShape(self, s):
        self.HybridShapes.items.append(s)

class _Bodies(_Coll):
    def Add(self):
        hb = _HB(); self.items.append(hb); return hb

class _Factory:
    def AddNewPointCoord(self, x, y, z):
        return _Obj()

class _Part:
    def __init__(self):
        self.HybridBodies = _Bodies(); self.HybridShapeFactory = _Factory()
    def Update(self):
        pass

class _Doc:
    Name = "Part1.CATPart"
    def __init__(self):
        self.Part = _Part()

class _App:
    def __init__(self):
        self.ActiveDocument = _Doc(); self.Documents = _Coll([self.ActiveDocument])

def GetActiveObject(progid):
    return _App()
"""


def _run(tmp_path, args):
    (tmp_path / "win32com").mkdir(exist_ok=True)
    (tmp_path / "win32com" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "win32com" / "client.py").write_text(FAKE_WIN32COM, encoding="utf-8")
    script = tmp_path / "KbeTool.py"
    script.write_text(pyauto.assemble(TOOL, title="批量创建点", task_id=1, version=1), encoding="utf-8")
    log = tmp_path / "run.log"
    env = {"PYTHONPATH": str(tmp_path), "PATH": ""}
    r = subprocess.run([sys.executable, str(script), str(log), args], capture_output=True, env=env, timeout=60)
    return r.returncode, MacroLog.parse(log.read_text(encoding="utf-8"))


def test_assembled_script_runs_and_logs(tmp_path):
    code, log = _run(tmp_path, "Count=4")
    assert code == 0 and log.ended_ok and log.started, log.text
    assert log.results["PointCount"] == "4"
    assert "STEP 创建坐标点" in log.text and "CHECK OK PointCount" in log.text


def test_errors_name_the_step_and_the_tool_line(tmp_path):
    code, log = _run(tmp_path, "Count=6")
    assert code == 1 and not log.ended_ok
    assert "step=[创建坐标点] KbeError: too many (KbeTool line 15)" in log.errors[0]


def test_lint():
    api = ApiModel()
    ok = pyauto.lint(TOOL, api)
    assert ok.ok, ok.summary()
    bad = pyauto.lint(
        'import os\n\ndef run(x):\n    print(1)\n    Kbe.AddPoint(1)\n\nif __name__ == "__main__":\n    run(1)\n', api
    )
    codes = {i.code for i in bad.issues}
    assert {"import", "forbidden", "contract", "helper-unknown"} <= codes
    assert not pyauto.lint("def main():\n    pass\n", api).ok


def test_language_registry():
    lang = get_language("pyauto")
    assert lang.is_program and not lang.is_compiled and lang.fence == "python"
    assert "Kbe.add_point" in lang.funclib() and "pywin32" in lang.rules()
