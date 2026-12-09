import shutil
from pathlib import Path

import pytest

from kbe_platform.codecheck import load_api_model
from kbe_platform.codecheck.dotnet import add_api_hints, build_files, deliverables, lint, parse_compiler_output
from kbe_platform.codecheck.languages import get_language
from kbe_platform.llm.fake import CSHARP, VBNET

GOOD = CSHARP.replace("{INT}", "int ").replace("{CAST}", "(int)")


@pytest.fixture(scope="module")
def api():
    return load_api_model()


def codes(r, sev=None):
    return [i.code for i in r.issues if sev is None or i.severity == sev]


def test_lint_contract_and_safety(api):
    assert lint(GOOD, "csharp", api).ok
    assert lint(VBNET, "vbnet", api).ok
    r = lint(
        'public static class X { static void Main() { System.Diagnostics.Process.Start("cmd"); MessageBox.Show("x"); }',
        "csharp",
        api,
    )
    assert {"entry", "reserved-name", "forbidden", "interactive", "syntax"} <= set(codes(r, "error"))
    r = lint(GOOD.replace("Kbe.AddPoint", "Kbe.AddPiont"), "csharp", api)
    issue = next(i for i in r.issues if i.code == "helper-unknown")
    assert "AddPoint" in issue.hint
    r = lint("// Process.Start in a comment is fine\n" + GOOD.replace('"KBE_Points"', '"Process.Start"'), "csharp", api)
    assert r.ok


def test_dotnet_framework_names_are_not_reported_as_unknown_api(api):
    extra = (
        "    static double R(System.Random rnd) { return rnd.NextDouble() + rnd.Next(3); }\n"
        "    static string F(double v) { return v.ToString(System.Globalization.CultureInfo.InvariantCulture); }\n"
        "    static object X(dynamic part) { return part.MadeUpMember; }\n"
    )
    code = GOOD.rstrip().rstrip("}") + extra + "}\n"
    unknown = [i.message for i in lint(code, "csharp", api).issues if i.code == "api-unknown-name"]
    assert not any(n in m for m in unknown for n in ("NextDouble", "Globalization", "CultureInfo", "Random")), unknown
    assert any("MadeUpMember" in m for m in unknown)  # invented CATIA members are still reported


def test_compiler_output_parsing_and_hints(api):
    out = (
        "C:\\w\\src\\KbeTool.cs(8,13): error CS0266: Cannot implicitly convert type 'double' to 'int'\n"
        "KbeTool.cs(12,9): error CS1061: 'HybridShapeFactory' does not contain a definition for 'AddNewPontCoord'\n"
        "KbeRuntime.cs(3,1): warning CS0168: x\n"
        "KbeTool.cs(14,5): error CS0117: `Kbe' does not contain a definition for `AddPiont'\n"
    )
    issues = parse_compiler_output(out, "KbeTool.cs")
    assert [i.line for i in issues] == [8, 12, 1, 14] and issues[2].message.startswith("[KbeRuntime.cs]")
    add_api_hints(issues, api)
    assert "AddNewPointCoord" in issues[1].hint and "AddPoint" in issues[3].hint


def test_build_files_and_release():
    files = build_files(GOOD, "csharp")
    assert set(files) == {"KbeRuntime.cs", "KbeLib.cs", "KbeEntry.cs", "KbeTool.cs"}
    rel = deliverables(VBNET, "vbnet", "# r")
    assert "vbc.exe" in rel["build.cmd"] and "KbeTool.vb" in rel
    assert get_language("csharp").is_dotnet and not get_language("vba").is_dotnet
    assert "C# 5" in get_language("csharp").rules({"csharp_version": "5"})
    assert "强类型" in get_language("csharp").rules({"interop": True, "interop_libs": ["MECMOD"]})


@pytest.mark.skipif(shutil.which("mcs") is None, reason="needs the Mono C# compiler")
async def test_real_compile_with_bridge_builder(tmp_path):
    builder = pytest.importorskip("kbe_bridge.builder")
    tc = builder.discover()
    bad = CSHARP.replace("{INT}", "int ").replace("{CAST}", "")
    r = await builder.build(tmp_path, tc, {"language": "csharp", "out_dir": "b1", "files": build_files(bad, "csharp")})
    assert not r["ok"] and r["runtime_ok"]
    issues = parse_compiler_output(r["output"], "KbeTool.cs")
    assert any(i.code == "CS0266" for i in issues)
    r = await builder.build(tmp_path, tc, {"language": "csharp", "out_dir": "b2", "files": build_files(GOOD, "csharp")})
    assert r["ok"], r.get("output")
    assert Path(tmp_path, "b2", "bin", "KbeTool.exe").exists() and Path(tmp_path, "b2", "bin", "Kbe.Runtime.dll").exists()
    assert len(list((tmp_path / ".kbe_cache").iterdir())) == 1  # runtime compiled once


def test_parameter_dialog_uses_the_runtime_form(api):
    form = GOOD.replace(
        "public static void Run()\n    {",
        'public static void Run()\n    {\n        Kbe.Field("Count", "点数", "5");\n'
        '        if (!Kbe.ShowForm("批量创建点")) return;',
    )
    assert form != GOOD and lint(form, "csharp", api).ok  # Kbe.Field / Kbe.ShowForm are runtime functions
    own = GOOD.replace("public static void Run()\n    {", "public static void Run()\n    {\n        new Form().ShowDialog();")
    r = lint(own, "csharp", api)
    assert not r.ok and any("Kbe.ShowForm" in (i.hint or "") for i in r.issues if i.code == "interactive")
    vb = VBNET.replace("Public Sub Run()", "Public Sub Run()\n        Dim f As New Form()")
    assert vb != VBNET and "interactive" in codes(lint(vb, "vbnet", api), "error")


def test_an_empty_object_argument_must_be_kbe_nothing(api):
    loft = "        dynamic loft = factory.AddNewLoft();\n        loft.AddSectionToLoft(r1, 1, null);\n"
    code = GOOD.replace("public static void Run()\n    {", "public static void Run()\n    {\n" + loft)
    assert code != GOOD
    r = lint(code, "csharp", api)
    assert "com-null" in codes(r, "error") and any("Kbe.Nothing" in (i.hint or "") for i in r.issues)
    assert "com-null" not in codes(lint(code.replace(", null)", ", Kbe.Nothing)"), "csharp", api))
    vb = VBNET.replace("Public Sub Run()", "Public Sub Run()\n        loft.AddSectionToLoft(r1, 1, Nothing)")
    assert "com-null" in codes(lint(vb, "vbnet", api), "error")
    assert "helper-unknown" not in codes(lint(GOOD.replace("Kbe.Update", "Kbe.ActiveProduct(); Kbe.Update"), "csharp", api))


WRAPPER_TEST = """
using System; using System.Collections.Generic;
public class FakeDoc { public string Name { get { return "A.CATPart"; } } public FakeDoc Self() { return this; }
  public void GetCoordinates(object[] c) { c[0] = 1.0; c[1] = 2.0; c[2] = 3.0; }
  public double Value { get; set; } }
public class FakeDocs { public List<FakeDoc> L = new List<FakeDoc> { new FakeDoc(), new FakeDoc() };
  public int Count { get { return L.Count; } }
  public FakeDoc Item(object i) { return L[Convert.ToInt32(i) - 1]; }
  public object[] All() { return new object[] { L[0], 5 }; }
  public bool Same(object a, object b) { return ReferenceEquals(a, b); } }
public static class T { public static int Main() {
  dynamic docs = ComDispatch.For(new FakeDocs());
  if ((int)docs.Count != 2) return 1;
  dynamic d = docs.Item(1); if ((string)d.Name != "A.CATPart") return 2;
  dynamic d2 = docs[2]; if (d2 == null || d == d2) return 3;
  if (!(d == docs.Item(1)) || !(d.Self() == d)) return 4;
  object[] c = new object[3]; d.GetCoordinates(c); if ((double)c[2] != 3.0) return 5;
  d.Value = 4.5; if ((double)d.Value != 4.5) return 6;
  int k = 0; foreach (dynamic x in docs) { k++; if ((string)x.Name != "A.CATPart") return 7; } if (k != 2) return 7;
  object[] all = docs.All(); if (!(all[0] is ComDispatch) || (int)all[1] != 5) return 8;
  if (!(bool)docs.Same(d, docs.Item(1))) return 9;
  FakeDoc raw = d; if (raw.Name != "A.CATPart") return 10;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_idispatch_wrapper_behaves_like_late_binding(tmp_path):
    """ComDispatch (used when C# dynamic cannot talk to CATIA) supports what generated code does with CATIA objects."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(WRAPPER_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    assert subprocess.run(["mono", "T.exe"], cwd=tmp_path).returncode == 0


ROTATION_TEST = """
using System;
public class Pos { public double[] M = { 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0 };
  public void GetComponents(object[] a) { for (int i = 0; i < 12; i++) a[i] = M[i]; }
  public void SetComponents(object[] a) { for (int i = 0; i < 12; i++) M[i] = Convert.ToDouble(a[i]); } }
public class Comp { public Pos Position = new Pos(); public void ActivateDefaultShape() { } }
public class Comps { public Comp Door = new Comp(), Frame = new Comp();
  public Comp Item(object n) { if ((string)n == "Door.1") return Door; if ((string)n == "Frame.1") return Frame;
    throw new Exception("no " + n); } }
public class Meas { public string R; public Meas(string r) { R = r; }
  public double GetMinimumDistance(object other) {
    return R == "Asm/Door.1/!Asm/Door.1/" && (string)other == "Asm/Frame.1/!Asm/Frame.1/" ? 7.5 : -1; }
  public void GetPointsOnCurve(object[] p) {
    double[] v = { 0, 0, 0, 0, 0, 5, 0, 0, 10 }; for (int i = 0; i < 9; i++) p[i] = v[i]; } }
public class Spa { public Meas GetMeasurable(object r) { return new Meas((string)r); } }
public class Doc { public Spa GetWorkbench(string n) { return new Spa(); } }
public class Asm { public string Name = "Asm"; public Comps Products = new Comps(); public Doc Parent = new Doc();
  public string CreateReferenceFromName(string p) { return p; } }
public static class T { public static int Main() {
  double[] p0 = { 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0 };
  double[] r = Kbe.Rotated(p0, new double[] { 5, 0, 0 }, new double[] { 0, 0, 2 }, 180);
  if (Math.Abs(r[9] - 10) > 1e-9 || Math.Abs(r[0] + 1) > 1e-9 || Math.Abs(r[11]) > 1e-9) return 1;
  dynamic asm = new Asm();
  Kbe.SetPosition(asm, "Door.1", r);
  double[] g = Kbe.GetPosition(asm, "Door.1"); if (Math.Abs(g[9] - 10) > 1e-9) return 2;
  if (Kbe.MinDistance(asm, "Door.1", "Frame.1") != 7.5) return 3;
  double[] ax = Kbe.LineAxis(asm, "Door.1", "Hinge"); if (ax[5] != 1 || ax[2] != 0) return 4;
  try { Kbe.GetPosition(asm, "Nope.1"); return 5; } catch (KbeException) { }
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_rotation_check_helpers(tmp_path):
    """Kbe.Rotated / GetPosition / SetPosition / MinDistance / LineAxis on stand-in objects (no CATIA)."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(ROTATION_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    assert subprocess.run(["mono", "T.exe"], cwd=tmp_path).returncode == 0


KINEMATICS_TEST = """
using System; using System.Collections.Generic;
public class Comp { public string Name; public Comp(string n) { Name = n; } public void ActivateDefaultShape() { } }
public class Comps { public List<Comp> L = new List<Comp> { new Comp("Door.1"), new Comp("Frame.1") };
  public int Count { get { return L.Count; } }
  public Comp Item(object n) { if (n is int) return L[(int)n - 1]; foreach (Comp c in L) if (c.Name == (string)n) return c;
    throw new Exception("no " + n); } }
public class Mech { public object FixedPart; public string JointType; public object[] Connectors; public string CmdType;
  public double Value = double.NaN; public int Updates;
  public object AddJoint(string type, object[] c) { JointType = type; Connectors = c; return "J"; }
  public object AddCommand(string type, object joint) {
    if ((string)joint != "J") throw new Exception("joint"); CmdType = type; return "C"; }
  public void PutCommandValues(object[] v) { Value = Convert.ToDouble(v[0]); }
  public void Update() { Updates++; } }
public class Mechs { public Mech M = new Mech(); public Mech Add() { return M; } }
public class Conflicts { public int Count { get { return 0; } } }
public class Clash { public string Name = "Interference.1"; public object FirstGroup, SecondGroup; public int ComputationType,
  InterferenceType; public double Clearance; public Conflicts Conflicts = new Conflicts(); public void Compute() { } }
public class Group { public string Name = "Group.1"; public void AddExplicit(object c) { } }
public class Clashes { public List<Clash> L = new List<Clash>(); public Clash Add() { Clash c = new Clash(); L.Add(c); return c; }
  public void Remove(string n) { L.RemoveAll(x => x.Name == n); } }
public class Groups { public int N; public Group Add() { N++; return new Group(); } public void Remove(string n) { N--; } }
public class Asm { public string Name = "Asm"; public Comps Products = new Comps(); public Mechs Mechanisms = new Mechs();
  public Clashes Clashes = new Clashes(); public Groups Groups = new Groups();
  public object GetTechnologicalObject(string n) {
    if (n == "Mechanisms") return Mechanisms; if (n == "Clashes") return Clashes; return Groups; }
  public string CreateReferenceFromName(string p) { return p; } }
public static class T { public static int Main() {
  Asm asm = new Asm(); dynamic a = asm;
  dynamic m = Kbe.AddMechanism(a, "Frame.1");
  if (asm.Mechanisms.M.FixedPart != asm.Products.L[1]) return 1;
  Kbe.AddRevoluteJoint(m, a, "Frame.1", "Axis", "xy plane", "Door.1", "Hinge", "Plane.1");
  Mech k = asm.Mechanisms.M;
  if (k.JointType != "CATKinRevoluteJoint" || k.CmdType != "CATKinAngleCmd") return 2;
  if ((string)k.Connectors[0] != "Asm/Frame.1/!Axis" || (string)k.Connectors[1] != "Asm/Door.1/!Hinge"
      || (string)k.Connectors[2] != "Asm/Frame.1/!xy plane" || (string)k.Connectors[3] != "Asm/Door.1/!Plane.1") return 3;
  Kbe.DriveAngle(m, 30); if (k.Value != 30 || k.Updates != 1) return 4;
  try { Kbe.AddRevoluteJoint(m, a, "Frame.1", "Axis", "", "Door.1", "Hinge", "Plane.1"); return 8; }
  catch (KbeException e) { if (!e.Message.Contains("fixedPlane")) return 9; }  // task 15: empty plane
  Kbe.AddRevoluteJoint(m, a, "Frame.1", "Frame.1/Inputs/Axis", "xy plane", "Door.1", "Door.1/Hinge", "Plane.1");
  if ((string)k.Connectors[0] != "Asm/Frame.1/!Axis" || (string)k.Connectors[1] != "Asm/Door.1/!Hinge") return 10;
  try { Kbe.AddMechanism(a, "Nope.1"); return 5; } catch (KbeException) { }
  Kbe.CheckInterference(a, new[] { "Door.1" }, new[] { "Frame.1" }, 0);
  if (asm.Clashes.L.Count != 0 || asm.Groups.N != 0) return 6;  // temporary objects removed
  Kbe.SaveInterference(a, new[] { "Door.1" }, new[] { "Frame.1" }, 0, "Clash_030deg");
  if (asm.Clashes.L.Count != 1 || asm.Clashes.L[0].Name != "Clash_030deg" || asm.Groups.N != 2) return 7;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_kinematics_and_saved_interference_helpers(tmp_path):
    """Kbe.AddMechanism / AddRevoluteJoint / DriveAngle / SaveInterference on stand-in objects (no CATIA)."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(KINEMATICS_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    assert subprocess.run(["mono", "T.exe"], cwd=tmp_path).returncode == 0


TOOL_DIALOG_TEST = """
using System; using System.IO;
public static class T { public static int Main() {
  string log = Path.GetFullPath("t.log");
  Kbe.Init(log, "Part1=Part1.1;Part2=Part2.1", false);
  Kbe.PickField("Part1", "零件 1", "Product"); Kbe.OutputField("Total", "冲突总数");
  bool ran = Kbe.ShowTool("干涉分析", delegate { Kbe.Result("Total", Kbe.Arg("Part1", "") == "Part1.1" ? 1 : 0); });
  string text = File.ReadAllText(log);
  if (!ran || !text.Contains("FORM 干涉分析") || !text.Contains("RESULT Total=1")) return 1;
  Kbe.Init(log, "KBE_Cancel=1", false);
  if (Kbe.ShowTool("干涉分析", delegate { throw new Exception("must not run"); })) return 2;
  if (!File.ReadAllText(log).Contains("CANCELLED")) return 3;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_tool_dialog_runs_once_with_the_test_inputs(tmp_path, api):
    """Kbe.ShowTool (inputs and results in one dialog) does not open a window in a test: it runs once."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    code = GOOD.replace(
        "public static void Run()\n    {",
        'public static void Run()\n    {\n        Kbe.PickField("A", "零件", "Product");\n'
        '        Kbe.OutputField("D", "距离");\n        Kbe.ShowTool("测量", Calc);\n'
        '        if (string.Equals("a", "A", StringComparison.OrdinalIgnoreCase) && double.IsNaN(0.0)) return;',
    )
    assert code != GOOD
    r = lint(code, "csharp", api)
    assert r.ok and "api-unknown-name" not in codes(r), r.issues  # .NET members are not CATIA API
    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(TOOL_DIALOG_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    subprocess.run(["mcs", "-nologo", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"], cwd=tmp_path, check=True)
    assert subprocess.run(["mono", "T.exe"], cwd=tmp_path).returncode == 0


def test_tools_use_the_runtime_connection(api):
    own = GOOD.replace(
        "public static void Run()\n    {",
        'public static void Run()\n    {\n        dynamic app = Marshal.GetActiveObject("CATIA.Application");',
    )
    assert own != GOOD and "forbidden" in codes(lint(own, "csharp", api), "error")
    for line in ('Dim app = GetObject(, "CATIA.Application")', 'Dim app = CreateObject("CATIA.Application")'):
        vb = VBNET.replace("Public Sub Run()", "Public Sub Run()\n        " + line)
        assert "forbidden" in codes(lint(vb, "vbnet", api), "error"), line
    # fields of the runtime's result classes are not "unknown API" (task 5: Kbe.Conflict.ValueMm)
    conflicts = GOOD.replace(
        "public static void Run()\n    {",
        "public static void Run()\n    {\n        foreach (Kbe.Conflict c in "
        "Kbe.CheckInterference(null, new string[0], new string[0], 0))"
        " Kbe.Result(c.First.ToLowerInvariant(), c.ValueMm);",
    )
    assert "api-unknown-name" not in codes(lint(conflicts, "csharp", api))


PICK_TEST = """
public static class T { public static int Main() {
  Kbe.Init("", "Instance=Part2.1;Gap=5", false);
  Kbe.PickField("Instance", "要检查的零件", "Product");
  Kbe.Field("Gap", "间隙", "1");
  if (!Kbe.ShowForm("干涉检查")) return 1;
  if (Kbe.Arg("Instance", "") != "Part2.1" || Kbe.Arg("Gap", "") != "5") return 2;
  Kbe.Init("", "KBE_Cancel=1", false);
  Kbe.PickField("Instance", "要检查的零件", "Product");
  return Kbe.ShowForm("干涉检查") ? 3 : 0;
} }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_pick_field_takes_the_test_input_when_run_by_the_platform(tmp_path):
    """Automatic tests do not pick in CATIA: the object name comes from the test inputs, cancel still works."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(PICK_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    build = ["mcs", "-nologo", "-langversion:5", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"]
    subprocess.run(build, cwd=tmp_path, check=True)
    assert subprocess.run(["mono", "T.exe"], cwd=tmp_path).returncode == 0


def test_selecting_in_catia_directly_blocks_tests(api):
    code = GOOD.replace(
        "public static void Run()\n    {",
        "public static void Run()\n    {\n        dynamic sel = Kbe.ActiveDocument().Selection;\n"
        '        string s = sel.SelectElement2(new object[] { "Product" }, "x", false);',
    )
    assert code != GOOD
    issues = [i for i in lint(code, "csharp", api).issues if i.code == "interactive"]
    assert issues and "Kbe.PickField" in issues[0].hint


def test_reading_an_input_before_the_dialog_is_an_error(api):
    """Task 6 / 7: Kbe.Arg before Kbe.ShowForm pops up input boxes before the dialog when the designer runs it."""
    body = (
        'string g = Kbe.Arg("group1", "");\n        Kbe.PickField("group1", "第一个零件", "Product");\n'
        '        if (!Kbe.ShowForm("干涉")) return;\n        g = Kbe.Arg("group1", "");'
    )
    code = GOOD.replace("public static void Run()\n    {", "public static void Run()\n    {\n        " + body)
    found = [i for i in lint(code, "csharp", api).issues if i.code == "interactive"]
    assert len(found) == 1 and "ShowForm 之前" in found[0].message
