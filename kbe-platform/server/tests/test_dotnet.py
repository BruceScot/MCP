import re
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
        # task 26: reported as invented API, and the repair coded around them
        "    static int L(string t, System.IO.FileStream fs) { fs.WriteByte(1); return t.LastIndexOf('x'); }\n"
        "    static string B() { return AppDomain.CurrentDomain.BaseDirectory; }\n"
    )
    code = GOOD.rstrip().rstrip("}") + extra + "}\n"
    unknown = [i.message for i in lint(code, "csharp", api).issues if i.code == "api-unknown-name"]
    assert not any(
        n in m
        for m in unknown
        for n in (
            "NextDouble",
            "Globalization",
            "CultureInfo",
            "Random",
            "WriteByte",
            "LastIndexOf",
            "BaseDirectory",
            "CurrentDomain",
        )
    ), unknown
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


LIBRARY_BATCH_TEST = """
using System; using System.Collections.Generic; using System.IO;
public class Named { public string Name; public Named(string n) { Name = n; } }
public class Coll<T> where T : Named { public List<T> L = new List<T>(); public int Count { get { return L.Count; } }
  public T Item(object k) { if (k is int) return L[(int)k - 1]; foreach (T x in L) if (x.Name == (string)k) return x;
    throw new Exception("no " + k); }
  public void Remove(string n) { L.RemoveAll(x => x.Name == n); } }
public class Doc : Named { public string Saved, Exported, Fmt; public Doc(string n) : base(n) { }
  public Spa Spa = new Spa(); public Spa GetWorkbench(string n) { return Spa; }
  public void SaveAs(string p) { Saved = p; } public void ExportData(string p, string f) { Exported = p; Fmt = f; } }
public class Docs : Coll<Doc> { public Doc Open(string p) { Doc d = new Doc(Path.GetFileName(p)); L.Add(d); return d; } }
public class App { public Docs Documents = new Docs(); public bool DisplayFileAlerts = true; }
public class Dim { public double Value; }
public class Cst : Named { public int Type; public object[] Refs; public Dim Dimension = new Dim();
    public Cst(string n) : base(n) { } }
public class Csts : Coll<Cst> {
  public Cst AddMonoEltCst(int t, object r) { Cst c = new Cst("C" + L.Count); c.Type = t; c.Refs = new[] { r };
    L.Add(c); return c; }
  public Cst AddBiEltCst(int t, object a, object b) { Cst c = new Cst("C" + L.Count); c.Type = t;
    c.Refs = new[] { a, b }; L.Add(c); return c; } }
public class Comp : Named { public Comp(string n) : base(n) { } public void ActivateDefaultShape() {
    } public Ref ReferenceProduct; }
public class Comps : Coll<Comp> {
  public void AddComponentsFromFiles(object[] files, string t) {
    L.Add(new Comp(Path.GetFileNameWithoutExtension((string)files[0]) + ".1")); }
  public Comp AddNewComponent(string t, string pn) { Comp c = new Comp(pn + ".1"); L.Add(c); return c; } }
public class Ref { public object Parent; }
public class Meas { public string R; public double Volume { get { return 2e-6; } } public double Area { get {
    return 3e-3; } }
  public Meas(string r) { R = r; }
  public double GetMinimumDistance(object o) {
    return R.EndsWith("!Face.1") && ((string)o).EndsWith("!xy plane") ? 4.5 : -1; }
  public void GetCOG(object[] a) { a[0] = 1.0; a[1] = 2.0; a[2] = 3.0; } }
public class Inertia : Named { public double Mass = 0.25; public Inertia() : base("Inertia.1") { } }
public class Inertias : Coll<Inertia> { public Inertia Add(object c) { Inertia i = new Inertia(); L.Add(i); return i; } }
public class Spa { public Inertias Inertias = new Inertias(); public Meas GetMeasurable(object r) {
    return new Meas((string)r); } }
public class Asm : Named { public Comps Products = new Comps(); public Csts Csts = new Csts();
    public int Updates; public Doc Parent;
  public Coll<Named> Clashes = new Coll<Named>(), Distances = new Coll<Named>(), Groups = new Coll<Named>();
  public Asm() : base("Asm") { Parent = new Doc("Asm.CATProduct"); }
  public Csts Connections(string n) { return Csts; } public void Update() { Updates++; }
  public object GetTechnologicalObject(string n) { return n == "Clashes" ? Clashes : n == "Distances" ? Distances : Groups; }
  public string CreateReferenceFromName(string p) { return p; } }
public class P : Named { public double Value; public string Text; public P(string n, double v) : base(n) { Value = v; }
  public void ValuateFromString(string t) { if (!t.EndsWith("mm")) throw new Exception("unit"); Text = t; } }
public class Ps : Coll<P> { public P CreateDimension(string n, string k, double v) { P p = new P(n, v);
    L.Add(p); return p; } }
public class Formula : Named { public string Expr; public object Target; public Formula(string n) : base(n) {
    } public void Modify(string e) { Expr = e; } }
public class Rels : Coll<Formula> { public Formula CreateFormula(string n, string c, object t, string e) {
  Formula f = new Formula(n); f.Target = t; f.Expr = e; L.Add(f); return f; } }
public class Shape : Named { public Shape(string n) : base(n) { } public object A, B; public double Off; }
public class Set : Named { public Coll<Shape> HybridShapes = new Coll<Shape>();
    public Coll<Set> HybridBodies = new Coll<Set>();
  public Set(string n) : base(n) { } public void AppendHybridShape(Shape s) { HybridShapes.L.Add(s); } }
public class Origin { public Shape PlaneXY = new Shape("xy plane"), PlaneYZ = new Shape("yz plane"),
    PlaneZX = new Shape("zx plane"); }
public class Factory {
  public Shape AddNewPlaneOffset(object r, double o, bool f) { Shape s = new Shape("Plane.1"); s.A = r;
    s.Off = o; return s; }
  public Shape AddNewPlaneNormal(object l, object p) { Shape s = new Shape("Plane.2"); s.A = l; s.B = p; return s; } }
public class Part { public Ps Parameters = new Ps(); public Rels Relations = new Rels();
    public Origin OriginElements = new Origin();
  public Coll<Set> HybridBodies = new Coll<Set>(); public Factory HybridShapeFactory = new Factory();
  public object CreateReferenceFromObject(object o) { return o; } }
public static class T { public static int Main() {
  App app = new App(); var flags = System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static;
  typeof(Kbe).GetField("_catia", flags).SetValue(null, app);
  string f = Path.GetFullPath("Door.CATPart"); File.WriteAllText(f, "");
  dynamic d1 = Kbe.OpenDocument(f), d2 = Kbe.OpenDocument(f);
  if (app.Documents.Count != 1 || (object)d1 != (object)d2) return 1;  // already open: reused
  Kbe.SaveAs(d1, Path.GetFullPath("out/sub/Door2.CATPart"));
  if (!Directory.Exists("out/sub") || app.DisplayFileAlerts != true) return 2;
  Kbe.Export(d1, Path.GetFullPath("out/Door.stp"), ""); if (((Doc)d1).Fmt != "stp") return 3;
  try { Kbe.OpenDocument("nope.CATPart"); return 4; } catch (KbeException) { }
  Asm asm = new Asm(); dynamic a = asm;
  dynamic door = Kbe.AddComponent(a, f); if (door.Name != "Door.1") return 5;
  Kbe.AddNewPart(a, "Frame");
  Kbe.FixComponent(a, "Frame.1"); if (asm.Csts.L[0].Type != 0
      || (string)asm.Csts.L[0].Refs[0] != "Asm/Frame.1/!Asm/Frame.1/") return 6;
  Kbe.AddConstraint(a, "offset", "Door.1", "Set.1/Face.1", "Frame.1", "xy plane", 12.5);
  Cst c = asm.Csts.L[1];
  if (c.Type != 1 || c.Dimension.Value != 12.5 || (string)c.Refs[0] != "Asm/Door.1/!Face.1" || asm.Updates != 1) return 7;
  Kbe.AddConstraint(a, "coincidence", "Door.1", "Axis", "Frame.1", "Axis", 0); if (asm.Csts.L[2].Type != 2) return 8;
  try { Kbe.AddConstraint(a, "glue", "Door.1", "A", "Frame.1", "B", 0); return 9; } catch (KbeException) { }
  try { Kbe.AddConstraint(a, "angle", "Door.1", "", "Frame.1", "B", 0); return 10; } catch (KbeException) { }
  if (Kbe.MeasureBetween(a, "Door.1", "Face.1", "Frame.1", "xy plane") != 4.5) return 11;
  Kbe.MassProps m = Kbe.GetMassProps(a, "Door.1");
  if (Math.Abs(m.VolumeMm3 - 2000) > 1e-6 || Math.Abs(m.AreaMm2 - 3000) > 1e-6 || m.MassKg != 0.25 || m.CogMm[2] != 3) return 12;
  if (asm.Parent.Spa.Inertias.Count != 0) return 13;  // temporary inertia removed
  Part part = new Part(); dynamic pt = part;
  part.Parameters.L.Add(new P("Part1\\\\Length.1", 10));
  if (Kbe.GetParam(pt, "Length.1") != 10) return 14;
  try { Kbe.GetParam(pt, "Length"); return 15; } catch (KbeException e) { if (!e.Message.Contains("Length.1")) return 16; }
  Kbe.SetParamText(pt, "Length.1", "25mm"); if (part.Parameters.L[0].Text != "25mm") return 17;
  try { Kbe.SetParamText(pt, "Length.1", "25"); return 18; } catch (KbeException) { }
  Kbe.SetAngle(pt, "Open", 30); if (part.Parameters.Item("Open").Value != 30) return 19;
  Kbe.AddFormula(pt, "F1", "Length.1", "Open * 2mm");
  Kbe.AddFormula(pt, "F1", "Length.1", "Open * 3mm");
    if (part.Relations.Count != 1 || part.Relations.L[0].Expr != "Open * 3mm") return 20;
  Set g = new Set("Geo"); Set sub = new Set("Sub"); sub.HybridShapes.L.Add(new Shape("Axis"));
    g.HybridBodies.L.Add(sub); part.HybridBodies.L.Add(g);
  if ((object)Kbe.FindElement(pt, "xy plane") != part.OriginElements.PlaneXY
      || Kbe.FindElement(pt, "Geo/Sub/Axis").Name != "Axis") return 21;
  try { Kbe.FindElement(pt, "Nope"); return 22; } catch (KbeException) { }
  dynamic pl = Kbe.AddPlaneOffset(pt, g, part.OriginElements.PlaneXY, 5, "P5");
    if (pl.Off != 5 || pl.Name != "P5") return 23;
  Kbe.AddPlaneNormal(pt, g, Kbe.FindElement(pt, "Axis"), pl, "N1"); if (g.HybridShapes.Item("N1") == null) return 24;
  asm.Clashes.L.Add(new Named("Clash_010deg")); asm.Distances.L.Add(new Named("Dist_010deg"));
  asm.Groups.L.Add(new Named("Dist_010deg_G1")); asm.Groups.L.Add(new Named("Mine"));
  if (Kbe.RemoveKbeObjects(a, "Dist_") != 2 || asm.Groups.Count != 1 || asm.Clashes.Count != 1) return 25;
  try { Kbe.RemoveKbeObjects(a, ""); return 26; } catch (KbeException) { }
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_library_batch_helpers(tmp_path):
    """Documents, assembly constraints, parameters, geometry, measurement and cleanup helpers on stand-in objects."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(LIBRARY_BATCH_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path)
    assert r.returncode == 0, f"check {r.returncode} failed"


RECORDER_TEST = r"""
using System; using System.Collections.Generic; using System.Dynamic; using System.IO; using System.Linq;
using System.Reflection;
public class R : DynamicObject, IConvertible {
  public static List<string> Log = new List<string>();
  public R() { }
  public override bool TryGetMember(GetMemberBinder b, out object r) {
    if (b.Name == "Count") r = 1; else if (b.Name == "Name") r = "P"; else r = new R(); return true; }
  public override bool TrySetMember(SetMemberBinder b, object v) { Log.Add("set " + b.Name + "=" + v); return true; }
  public override bool TryInvokeMember(InvokeMemberBinder b, object[] a, out object r) {
    foreach (object x in a) { object[] arr = x as object[]; if (arr != null && arr.Length > 0 && arr[0] == null)
      for (int i = 0; i < arr.Length; i++) arr[i] = 1.0; }
    Log.Add(b.Name + "(" + string.Join(",", a.Select(x => x is R ? "R" : x is Array ? "[" + ((Array)x).Length + "]"
      : Convert.ToString(x))) + ")");
    r = new R(); return true; }
  public override bool TryConvert(ConvertBinder b, out object r) {
    Type t = b.Type; r = t == typeof(int) ? (object)1 : t == typeof(double) ? 1.0 : t == typeof(bool) ? (object)true
      : t == typeof(string) ? "P" : (object)this; return true; }
  public void GetPoint(object[] p) { Log.Add("GetPoint"); for (int i = 0; i < 3; i++) p[i] = (double)(i + Log.Count % 2); }
  public void GetInertiaMatrix(object[] m) { Log.Add("GetInertiaMatrix"); for (int i = 0; i < 9; i++) m[i] = 1.0; }
  public void GetCOG(object[] p) { for (int i = 0; i < 3; i++) p[i] = 0.0; }
  public double Volume { get { return 1e-6; } } public double Area { get { return 1e-3; } }
  public override string ToString() { return "P"; }
  public TypeCode GetTypeCode() { return TypeCode.Object; }
  public bool ToBoolean(IFormatProvider p) { return true; } public double ToDouble(IFormatProvider p) { return 1; }
  public int ToInt32(IFormatProvider p) { return 1; } public string ToString(IFormatProvider p) { return "P"; }
  public char ToChar(IFormatProvider p) { throw new InvalidCastException(); }
  public sbyte ToSByte(IFormatProvider p) { return 1; } public byte ToByte(IFormatProvider p) { return 1; }
  public short ToInt16(IFormatProvider p) { return 1; } public ushort ToUInt16(IFormatProvider p) { return 1; }
  public uint ToUInt32(IFormatProvider p) { return 1; } public long ToInt64(IFormatProvider p) { return 1; }
  public ulong ToUInt64(IFormatProvider p) { return 1; } public float ToSingle(IFormatProvider p) { return 1; }
  public decimal ToDecimal(IFormatProvider p) { return 1; }
  public DateTime ToDateTime(IFormatProvider p) { throw new InvalidCastException(); }
  public object ToType(Type t, IFormatProvider p) { return Convert.ChangeType(1, t); } }
public static class T {
  static int failed = 0;
  static void Do(string what, Action a) { try { a(); } catch (Exception e) {
    failed++; Console.WriteLine("FAIL " + what + ": " + e); } }
  public static int Main() {
    typeof(Kbe).GetField("_catia", BindingFlags.Static | BindingFlags.NonPublic).SetValue(null, new R());
    dynamic part = new R(), gs = new R(), prod = new R(), mech = new R(), sk = null, doc = new R();
    File.WriteAllText("dt.txt", "P\n1\n");
    Do("documents", () => { Kbe.NewPart("PN"); Kbe.NewProduct("AS"); Kbe.Save(doc); Kbe.CloseDocument(doc, false);
      Kbe.ListDocuments(); });
    Do("assembly", () => { Kbe.ListComponents(prod); Kbe.ListConstraints(prod); });
    Do("kinematics", () => { Kbe.AddPrismaticJoint(mech, prod, "A.1", "L1", "P1", "B.1", "L2", "P2");
      Kbe.DriveLength(mech, 5); Kbe.ListJoints(mech); });
    Do("knowledge", () => { Kbe.SetInteger(part, "N", 3); Kbe.SetString(part, "S", "x"); Kbe.SetBoolean(part, "B", true);
      Kbe.ListRelations(part); Kbe.DeleteRelation(part, "F1");
      dynamic dt = Kbe.AddDesignTable(part, "DT", Path.GetFullPath("dt.txt"), new[] { "P" }, new[] { "P" });
      Kbe.SetDesignTableRow(part, dt, 2); });
    Do("measure", () => { Kbe.MeasureInPart(part, new R(), new R()); double[] b = Kbe.BoundingBox(part);
      if (b.Length != 6 || b[0] > b[3]) throw new Exception("box"); });
    Do("gsd", () => { object p = new R(); Kbe.AddLinePtDir(part, gs, p, 0, 0, 1, 10, "L");
      Kbe.AddPlane3Points(part, gs, p, p, p, "PL");
      Kbe.AddSpline(part, gs, new[] { p, p }, "S"); Kbe.AddCircle(part, gs, p, p, 5, "C"); Kbe.Project(part, gs, p, p, "PR");
      Kbe.Intersect(part, gs, p, p, "I"); Kbe.AddLoft(part, gs, new[] { p, p }, null, "LF"); Kbe.AddSweep(part, gs, p, p, "SW");
      Kbe.Extrude(part, gs, p, 0, 0, 1, 5, 0, "E"); Kbe.Revolve(part, gs, p, p, 0, 360, "RV");
      Kbe.Fill(part, gs, new[] { p }, "F");
      Kbe.Blend(part, gs, p, p, "BL"); Kbe.OffsetSurface(part, gs, p, 2, "O"); Kbe.Join(part, gs, new[] { p, p, p }, "J");
      Kbe.Split(part, gs, p, p, false, "SP"); Kbe.Trim(part, gs, p, p, false, true, "T"); Kbe.Symmetry(part, gs, p, p, "SY"); });
    Do("part", () => { object p = new R(); dynamic f = new R();
      Kbe.NewBody(part, "Body.2"); Kbe.SetInWork(part, f); Kbe.ListFeatures(part, null); Kbe.DeleteObject(part, f);
      object[] edges = Kbe.Edges(part, null).ToArray(); object[] faces = Kbe.Faces(part, null).ToArray();
      Kbe.Pad(part, f, 10, "Pad"); Kbe.Pocket(part, f, 5, "Pocket"); Kbe.Shaft(part, f, p, 360, "Shaft");
      Kbe.Groove(part, f, p, 360, "Groove"); Kbe.Fillet(part, edges, 2, "Fillet"); Kbe.Chamfer(part, edges, 1, 45, "Ch");
      Kbe.Hole(part, faces[0], 0, 0, 0, 6, 10, "Hole"); Kbe.RectPattern(part, f, 3, 10, p, 2, 10, null, "RP");
      Kbe.CircPattern(part, f, p, 6, 60, "CP"); Kbe.UserPattern(part, f, f, "UP"); Kbe.Mirror(part, p, "M");
      Kbe.Shell(part, faces, 1, 0, "Sh"); Kbe.Draft(part, faces, p, 0, 0, 1, 3, "D"); Kbe.Thickness(part, faces[0], 1, "Th");
      Kbe.SplitSolid(part, p, true, "Sp"); Kbe.ThickSurface(part, p, 1, 0, "TS"); Kbe.CloseSurface(part, p, "CS");
      Kbe.PocketOverlap(part, f, f, "PO");  // designer 12-25
      // designer 12-26: the recorder measures 1 mm everywhere: neither side comes nearer, an error
      try { Kbe.ThickSurfaceSideOf(part, f, p, f, 3, 0, "TSS"); throw new Exception("no side error"); }
      catch (KbeException e) { if (!e.Message.Contains("曲面旁边")) throw; }  // 12-27: neither side nearer
      try { Kbe.OrientToward(part, f, f, f, "OT"); } catch (KbeException) { }
      try { Kbe.PadToward(part, f, 10, f, "PT"); } catch (KbeException) { }  // designer 12-26: side rule
      try { Kbe.PocketToward(part, f, 5, f, "QT"); } catch (KbeException) { }
      try { Kbe.SplitSolidKeepingSideOf(part, p, f, "ST"); } catch (KbeException) { }
      Kbe.DirectionLine(part, "DL", new double[] { 0, 0, 0 }, new double[] { 0, 0, 1 });  // never throws
      dynamic own = new ExpandoObject(); own.Name = "Body.2";  // the recorder names everything "P", like PartBody
      foreach (string op in new[] { "add", "remove", "intersect", "assemble", "union_trim" }) Kbe.Boolean(part, own, f, op);
      try { Kbe.Boolean(part, f, f, "add"); throw new Exception("PartBody was changed"); }
      catch (KbeException) { }  // designer 12-25: PartBody is only read
    });
    Do("sketch", () => { sk = Kbe.SketchBegin(part, null, "xy plane"); Kbe.SketchLine(sk, 0, 0, 1, 1);
      Kbe.SketchRectangle(sk, 0, 0, 2, 2); Kbe.SketchCenteredRectangle(sk, 0, 0, 2, 2); Kbe.SketchCircle(sk, 0, 0, 1);
      Kbe.SketchArc(sk, 0, 0, 1, 0, 90); Kbe.SketchPoint(sk, 1, 1); Kbe.SketchSpline(sk, new double[] { 0, 0, 1, 1, 2, 0 });
      Kbe.SketchConstraint(part, sk, "length", new R(), null, 10); Kbe.ListSketchGeometry(sk); Kbe.SketchEnd(part, sk); });
    Do("sketch closed", () => { try { Kbe.SketchLine(sk, 0, 0, 1, 1); } catch (KbeException) { return; }
      throw new Exception("drawing in a closed sketch must fail"); });
    Do("view", () => { Kbe.FitAll(); Kbe.SetView("iso"); Kbe.CaptureImage(Path.GetFullPath("shots/a.jpg")); });
    Do("drawing", () => { dynamic d = Kbe.NewDrawing(); dynamic v = Kbe.AddView(d, new R(), "xy", 100, 100, 1, "Front");
      Kbe.AddProjectionView(d, v, "right", 200, 100, null);
      Kbe.AddSectionView(d, v, new double[] { 0, 0, 10, 0 }, 100, 200, false, null);
      Kbe.AddDetailView(d, v, 0, 0, 5, 200, 200, 2, null); Kbe.GenerateDimensions(d); Kbe.ListDimensions(v);
      Kbe.ViewGeometry(v); Kbe.AddDimension(v, "distance", new R(), new R(), 10, 10); Kbe.AddText(v, "KBE", 5, 5);
      Kbe.AddTable(v, 0, 0, new string[,] { { "a", "b" }, { "c", "" } }, 8, 30); Kbe.UpdateDrawing(d); });
    Do("mass", () => { var m = Kbe.GetMassProps(prod, "A.1"); if (m.InertiaMatrix == null || m.InertiaMatrix.Length != 9)
      throw new Exception("inertia"); });
    string log = string.Join("\n", R.Log);
    foreach (string want in new[] { "AddJoint(CATKinPrismaticJoint,[4])", "AddCommand(CATKinLengthCmd,R)",
        "PutCommandValues([1])",
        "CreateInteger(N,3)", "CreateDesignTable(DT,,False,", "set Configuration=2", "Search(Topology.Vertex,sel)",
        "AddNewLinePtDir(R,R,0,10,False)", "AddNewHybridSplit(R,R,-1)", "AddNewHybridTrim(R,1,R,-1)", "AddNewPad(R,10)",
        "AddNewSolidEdgeFilletWithConstantRadius(R,1,2)", "AddNewUnionTrim(R)", "OpenEdition()", "CloseEdition()",
        "CreateClosedCircle(0,0,1)", "AddMonoEltCst(5,R)", "set Value=10", "CaptureToFile(5,", "Reframe()",
        "DefineProjectionView(R,1)", "DefineSectionView([4],SectionView,Offset,0,R)", "DefineCircularDetailView(0,0,5,R)",
        "SetCellString(2,1,c)", "GetInertiaMatrix" })
      if (!log.Contains(want)) { failed++; Console.WriteLine("MISSING " + want); }
    if (failed > 0) Console.WriteLine(log);
    return failed; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_library_second_batch_calls_the_expected_catia_methods(tmp_path):
    """Every second-batch helper runs on a recording stand-in and makes the CATIA calls it is written to make."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(RECORDER_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-6000:]


REFERENCE_PASS_TEST = """
using System;
public class FaceRef { public string DisplayName = "RSur:(Face:(Brp:(Pad.1;1)))"; }
public class Feature { public string Name = "Line.1"; }
public class Ex { public object Input; public int PropagationType; public string Name; }
public class Factory { public Ex AddNewExtract(object r) { Ex e = new Ex(); e.Input = r; return e; } }
public class Set { public void AppendHybridShape(object s) { } }
public class Part { public Factory HybridShapeFactory = new Factory(); public void UpdateObject(object o) { }
  public object CreateReferenceFromObject(object o) {  // like CATIA: a Reference cannot be wrapped again
    if (o is FaceRef) throw new ArgumentException("The method CreateReferenceFromObject failed");
    return "ref:" + o.GetType().Name; } }
public static class T { public static int Main() {
  dynamic part = new Part(); FaceRef face = new FaceRef();
  if ((object)Kbe.Extract(part, new Set(), face, 3, "F").Input != (object)face) return 1;  // passed on as it is
  if ((string)Kbe.Extract(part, new Set(), new Feature(), 3, "L").Input != "ref:Feature") return 2;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_face_reference_is_used_as_it_is(tmp_path):
    """Task 34: FlangeSides gave the faces it found (References) to Extract; CATIA refuses CreateReferenceFromObject on
    a Reference, so the library passes a Reference on unchanged."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(REFERENCE_PASS_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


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


DIALOG_TEST = """
using System;
using System.Reflection;
public static class T
{
    static int step;
    static void Init(string args)
    {
        MethodInfo init = typeof(Kbe).GetMethod("Init", BindingFlags.NonPublic | BindingFlags.Static);
        init.Invoke(null, new object[] { "t.log", args, false });
        step = 0;
        Kbe.ChoiceField("Dir", "Direction", "CW|CCW", "");
        Kbe.OutputField("Angle", "Angle");
        Kbe.Chart("Distance", "deg", "mm");
        Kbe.ActionButton("Next", delegate { step++; Kbe.ChartPoint("d", step * 5, 1); });
        Kbe.ActionButton("Back", delegate { step--; });
    }
    static void Run() { Kbe.Result("Angle", Kbe.Arg("Dir", "")); Kbe.ChartPoint("d", 0, 2); }
    public static int Main()
    {
        Init("Dir=CCW;KBE_Actions=Next, Next,Back");
        if (!Kbe.ShowTool("t", Run) || step != 1) return 1;
        Init("");
        Kbe.ShowTool("t", Run);
        Init("Dir=left");
        try { Kbe.ShowTool("t", Run); return 2; } catch (KbeException) { }
        Init("KBE_Actions=Skip");
        try { Kbe.ShowTool("t", Run); return 3; } catch (KbeException) { }
        return 0;
    }
}
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_choice_fields_action_buttons_and_chart_in_tests(tmp_path):
    """Auto tests: a choice must be one of its options, KBE_Actions presses the buttons after Run, chart points are logged."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(DIALOG_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    lib = ["mcs", "-nologo", "-langversion:5", "-target:library", "-out:Kbe.Runtime.dll", *refs]
    subprocess.run([*lib, "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    assert subprocess.run(["mono", "T.exe"], cwd=tmp_path).returncode == 0
    log = (tmp_path / "t.log").read_text(encoding="utf-8")
    assert "RESULT Angle=CCW" in log and "ACTION Next" in log and "CHART d 10 1" in log
    assert "RESULT Angle=CW" in log  # default: the first option


ELEMENT_BUILD_TEST = """
using System;
public class Line { public string Name; }
public class Factory { public Line AddNewPointOnCurveFromPercent(object c, double r, bool b) { return new Line(); } }
public class Doc { public string Name = "Fixture.CATPart"; }
public class Set { public System.Collections.Generic.List<object> Items = new System.Collections.Generic.List<object>();
  public void AppendHybridShape(object s) { Items.Add(s); } }
public class Part { public Factory HybridShapeFactory = new Factory(); public Doc Parent = new Doc();
  public System.Collections.Generic.List<object> Inactive = new System.Collections.Generic.List<object>();
  public object CreateReferenceFromObject(object o) { return o; }
  public object FindObjectByName(string n) { return n == "P" ? null : new Line(); }  // the name P is free
  public void Inactivate(object o) { Inactive.Add(o); }
  public void UpdateObject(object o) { throw new Exception("The method UpdateObject failed"); } }
public static class T { public static int Main() {
  dynamic part = new Part(); Set set = new Set();
  try { Kbe.AddPointOnCurve(part, set, new Line(), 0.5, "P"); return 1; }
  catch (KbeException e) { if (!e.Message.Contains("“P”建不出来，已保留并停用")) return 2; }
  // 12-23: kept in the tree (deactivated) for the designer to see why
  if (set.Items.Count != 1 || part.Inactive.Count != 1 || part.Inactive[0] != set.Items[0]) return 3;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_an_element_catia_cannot_build_is_reported_at_once(tmp_path):
    """12-23: elements with a missing input stayed in the tree and the part failed to update later; the library
    builds each element when it is made and stops with its name. The element is kept, deactivated (designer 12-23:
    process data is not deleted)."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(ELEMENT_BUILD_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


ARG_LIST_TEST = """
using System;
public static class T { public static int Main() {
  Kbe.Init("t.log", "Faces=face@-105,0,3@PartBody,face@40,0,3@PanelRight;Guides=G1,G2;Picked=A | B", false);
  string[] f = Kbe.ArgList("Faces");
  if (f.Length != 2 || f[0] != "face@-105,0,3@PartBody" || f[1] != "face@40,0,3@PanelRight") return 1;
  if (Kbe.ArgList("Guides").Length != 2 || Kbe.ArgList("Picked")[1] != "B") return 2;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_list_of_faces_given_by_points_keeps_their_commas(tmp_path):
    """Task 46: the test input "face@-105,0,3@PartBody;face@40,0,3@PanelRight" reached the program cut at every
    comma ("face@-105"); ArgList keeps each face@x,y,z[@Body] whole."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(ARG_LIST_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    subprocess.run(["mcs", "-nologo", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


INFINITE_LINE_TEST = """
using System;
public class Line { public string Name; public double From, To; }
public class Factory {
  public object AddNewDirectionByCoord(double x, double y, double z) { return new object(); }
  public Line AddNewLinePtDir(object p, object d, double a, double b, bool o) {
    Line l = new Line(); l.From = a; l.To = b; return l; } }
public class Doc { public string Name = "Fixture.CATPart"; }
public class Set { public System.Collections.Generic.List<object> Items = new System.Collections.Generic.List<object>();
  public void AppendHybridShape(object s) { Items.Add(s); } }
public class Part { public Factory HybridShapeFactory = new Factory(); public Doc Parent = new Doc();
  public object CreateReferenceFromObject(object o) { return o; }
  public void UpdateObject(object o) { } }
public static class T { public static int Main() {
  dynamic part = new Part(); Set set = new Set();
  // task 56: the line has neither SetLengthType nor LengthType here; the library falls back to a ±50 m line
  Line l = (Line)Kbe.AddLineInfinite(part, set, new Line(), new double[] { 0, 0, 2 }, "TextNormalAxis");
  if (l.From != -50000.0 || l.To != 50000.0 || l.Name != "TextNormalAxis") return 1;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_an_infinite_line_falls_back_to_a_long_one_when_catia_takes_no_length_type(tmp_path):
    """Task 56: 'System.__ComObject has no LengthType' stopped the lettering frame."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(INFINITE_LINE_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


SKETCH_TO_CURVE_TEST = """
using System;
using System.Collections.Generic;
public class Shape { public string Name; public bool Updated; public object[] Inputs; }
public class Line2D { public double[] E; public bool Construction = false;
  public void GetEndPoints(object[] o) { for (int i = 0; i < 4; i++) o[i] = E[i]; } }
public class Elements { public List<object> L = new List<object>(); public int Count { get { return L.Count; } }
  public object Item(int i) { return L[i - 1]; } }
public class Sketch { public string Name = "Frame"; public Elements GeometricElements = new Elements(); public bool Empty;
  public void GetAbsoluteAxisData(object[] a) {
    double[] v = { 0, 0, 0, 1, 0, 0, 0, 1, 0 }; for (int i = 0; i < 9; i++) a[i] = Empty ? 0.0 : v[i]; } }
public class Join : Shape { public int N = 2; public void AddElement(object r) { N++; } }
public class Line : Shape { }
public class Factory { public int Points, Lines;
  public Shape AddNewPointCoord(double x, double y, double z) { Points++; return new Shape(); }
  public Shape AddNewLinePtPt(object a, object b) { Lines++; Line s = new Line(); s.Inputs = new object[] { a, b }; return s; }
  public Join AddNewJoin(object a, object b) { Join j = new Join(); j.Inputs = new object[] { a, b }; return j; } }
public class Doc { public string Name = "Fixture.CATPart"; }
public class Shapes { public List<object> L = new List<object>(); public int Count { get { return L.Count; } }
  public object Item(int i) { return L[i - 1]; } }
public class Set { public string Name; public Shapes HybridShapes = new Shapes(); public Sets HybridBodies = new Sets();
  public void AppendHybridShape(object s) { HybridShapes.L.Add(s); } }
public class Sets { public List<Set> L = new List<Set>(); public int Count { get { return L.Count; } }
  public Set Item(object i) { if (i is int) return L[(int)i - 1]; foreach (Set s in L) if (s.Name == (string)i) return s;
    throw new Exception("no set"); }
  public Set Add() { Set s = new Set(); L.Add(s); return s; } }
public class Part { static int n; public string Name = "Part" + n++; public Shapes Bodies = new Shapes();
  public object InWorkObject;
  public Factory HybridShapeFactory = new Factory(); public Doc Parent = new Doc(); public bool RefuseLines;
  public Sets HybridBodies = new Sets();
  public object CreateReferenceFromObject(object o) { return o; }
  public void Inactivate(object o) { }
  // CATIA refuses to build a shape whose inputs were never built (task 64)
  public void UpdateObject(object o) { Shape s = (Shape)o;
    if (RefuseLines && s is Line) throw new Exception("The method UpdateObject failed");
    if (s.Inputs != null) foreach (object i in s.Inputs)
      if (!((Shape)i).Updated) throw new Exception("The method UpdateObject failed");
    s.Updated = true; } }
public static class T { public static int Main() {
  dynamic part = new Part(); Set set = part.HybridBodies.Add(); set.Name = "Out";
  Sketch sk = new Sketch();
  double[][] r = { new double[] { 0, 0, 10, 0 }, new double[] { 10, 0, 10, 5 },
    new double[] { 10, 5, 0, 5 }, new double[] { 0, 5, 0, 0 } };
  foreach (double[] e in r) { Line2D l = new Line2D(); l.E = e; sk.GeometricElements.L.Add(l); }
  Line2D stray = new Line2D(); stray.E = new double[] { 50, 50, 60, 50 }; sk.GeometricElements.L.Add(stray);
  Shape c = (Shape)Kbe.SketchToCurve(part, set, sk, "Frame_Curve");
  if (!(c is Join) || !c.Updated || c.Name != "Frame_Curve") return 1;
  // designer 12-24: the corners are shared (4 points, not 8); the stray line touching no other is left out
  if (part.HybridShapeFactory.Points != 4 || part.HybridShapeFactory.Lines != 4 || ((Join)c).N != 4) return 2;
  // a refused line stops with the piece named; no datum copy of the sketch instead
  dynamic part2 = new Part(); part2.RefuseLines = true; Set set2 = part2.HybridBodies.Add(); set2.Name = "Out";
  try { Kbe.SketchToCurve(part2, set2, sk, "Frame_Curve"); return 3; }
  catch (KbeException e) { if (!e.Message.Contains("空间直线")) return 4; }
  // task 66: the axis read back as all zeros put every corner at the origin; it now stops and says so
  Sketch zero = new Sketch(); zero.Empty = true; zero.GeometricElements = sk.GeometricElements;
  try { Kbe.SketchToCurve(new Part(), set, zero, "Z_Curve"); return 5; }
  catch (KbeException e) { if (!e.Message.Contains("读不到草图")) return 6; }
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_sketch_is_copied_as_built_lines_joined(tmp_path):
    """Task 64: the sketch's points and lines were never built, and the join over them failed. Designer 12-24: the
    corners are shared, a stray line is left out, and a failure stops instead of falling back to a datum copy."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(SKETCH_TO_CURVE_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


CONTAINER_TEST = """
using System;
using System.Collections.Generic;
public class Named { public string Name; }
public class Coll<X> where X : Named, new() { public List<X> L = new List<X>(); public Action<X> Added;
  public int Count { get { return L.Count; } }
  public X Item(object i) { if (i is int) return L[(int)i - 1]; foreach (X x in L) if (x.Name == (string)i) return x;
    throw new Exception("no " + i); }
  public X Add() { X x = new X(); L.Add(x); if (Added != null) Added(x); return x; } }
public class Sketch : Named { }
public class Sketches : Coll<Sketch> { public Sketch Add(object plane) { return Add(); } }
public class Feature : Named { public string Kind; }
public class Body : Named { public Coll<Feature> Shapes = new Coll<Feature>(); public Sketches Sketches = new Sketches(); }
public class Set : Named { public Coll<Set> HybridBodies = new Coll<Set>(); public Coll<Named> HybridShapes = new Coll<Named>();
  public Sketches HybridSketches = new Sketches(); }
public class SF { public Part P; Feature Make(string k) { Feature f = ((Body)P.InWorkObject).Shapes.Add(); f.Kind = k; f.Name = k;
    P.InWorkObject = f; return f; }  // CATIA puts the new feature in work
  public Feature AddNewPad(object s, double l) { return Make("Pad"); }
  public Feature AddNewThickSurface(object s, int o, double a, double b) { return Make("Thick"); } }
public class Part { public string Name = "Door"; public Coll<Body> Bodies = new Coll<Body>();
  public Coll<Set> HybridBodies = new Coll<Set>(); public object InWorkObject;
  public Body MainBody; public SF ShapeFactory = new SF();
  public Part() { ShapeFactory.P = this; MainBody = Bodies.Add(); MainBody.Name = "PartBody";
    InWorkObject = MainBody;
    Bodies.Added = b => InWorkObject = b; HybridBodies.Added = b => InWorkObject = b; }
  public object CreateReferenceFromObject(object o) { return o; }
  public object FindObjectByName(string n) { foreach (Body b in Bodies.L) { if (b.Name == n) return b;
      foreach (Feature f in b.Shapes.L) if (f.Name == n) return f; } throw new Exception("not found"); }
  public void UpdateObject(object o) { } public void Update() { } }
public static class T { public static int Main() {
  Part p = new Part(); dynamic part = p; Set old = p.HybridBodies.Add(); old.Name = "KBE_Geo"; p.InWorkObject = p.MainBody;
  // an earlier run left KBE_Geo: all three containers of this run take the number 2
  if (Kbe.RunGeo(part).Name != "KBE_Geo_2" || Kbe.RunSketches(part).Name != "KBE_Sketch_2") return 1;
  if (p.InWorkObject != (object)p.MainBody) return 2;  // making a set leaves the in-work object alone
  Set process = Kbe.ProcessSet(part, "Circle_Construction");
  if (process.Name != "Circle_Construction" || ((Set)Kbe.RunGeo(part)).HybridBodies.L[0].Name != "KBE_Process"
      || (object)Kbe.ProcessSet(part, "Circle_Construction") != (object)process || p.HybridBodies.Count != 3) return 3;
  dynamic t1 = Kbe.ThickSurface(part, new Named(), 3, 0, "T");  // an empty KBE_Body takes the first solid
  if (p.MainBody.Shapes.Count != 0 || p.Bodies.L[1].Name != "KBE_Body_2" || p.Bodies.L[1].Shapes.Count != 1) return 4;
  p.InWorkObject = process;  // curves made in between take the in-work object away
  Kbe.Pad(part, new Sketch(), 5, "Pad"); if (p.Bodies.L[1].Shapes.Count != 2) return 5;
  dynamic t2 = Kbe.ThickSurface(part, new Named(), 3, 0, "T");  // a second one: a body of its own, a free name
  if (t2.Name != "T_2" || p.Bodies.Count != 3 || p.Bodies.L[2].Name != "T_Body" || p.Bodies.L[2].Shapes.Count != 1) return 6;
  p.InWorkObject = process;
  Kbe.Pad(part, new Sketch(), 5, "Pad"); if (p.Bodies.L[2].Shapes.Count != 2) return 7;  // operations follow the last solid
  // task 3 of 12-27: after an undo the kept object was the designer's Open_body.13; the set is looked up again
  Set geo = Kbe.RunGeo(part); geo.Name = "Open_body.13"; Set again = Kbe.RunGeo(part);
  if (again == geo || again.Name != "KBE_Geo_2" || (object)Kbe.RunGeo(part) != (object)again) return 8;
  return 0; } }
"""


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_run_builds_in_its_own_containers(tmp_path):
    """Designer 12-27: solids in KBE_Body, points / curves / surfaces in KBE_Geo, process data in its KBE_Process,
    sketches in KBE_Sketch, one number for all three; PartBody stays as it is; names are free ones."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(CONTAINER_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll"]
    lib = ["mcs", "-nologo", "-target:library", "-out:Kbe.Runtime.dll", *refs, "-r:System.Windows.Forms.dll"]
    subprocess.run([*lib, "-r:System.Drawing.dll", "KbeRuntime.cs", "KbeLib.cs"], cwd=tmp_path, check=True)
    subprocess.run(["mcs", "-nologo", "-out:T.exe", "-r:Kbe.Runtime.dll", *refs, "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


EDGE_FACES_TEST = """
using System; using System.Collections; using System.Collections.Generic; using System.IO;
public class Shape { public string Name; public double X; public bool Point; }
public class Shapes : List<Shape> { }
public class Body { public string Name = "PartBody"; public Shapes Shapes = new Shapes(); }
public class Set { public string Name = "S"; public void AppendHybridShape(object o) { } }
public class Refc { public string DisplayName = "r"; public string Kind; public double X, A, B, P; }
public class Item { public object Reference; }
public class Sel { public List<object> L = new List<object>(); public Part P; public void Clear() { L.Clear(); } public void Add(object o) { }
  public void Search(string q) { L.Clear(); foreach (Refc f in P.Faces) L.Add(new Item { Reference = f }); }
  public int Count { get { return L.Count; } } public object Item(int i) { return L[i - 1]; } public void Delete() { } }
public class Meas { public Refc R; public double Perimeter { get { if (R.P > 0) return R.P; throw new Exception("Perimeter failed"); } }
  public double Area { get { return R.X > 1 ? R.X / 1e6 : 1; } } public double GetMinimumDistance(object o) { Refc f = (Refc)o;
    if (T.Mode > 0 && R.Kind == "edge" || T.Mode > 1) throw new Exception("GetMinimumDistance failed");
    if (R.Kind == "point") { T.FromPoints++; return R.X >= f.A && R.X <= f.B ? 0 : 9; }
    return R.A <= f.B && R.B >= f.A ? 0 : 9; } }
public class Spa { public object GetMeasurable(object r) { return new Meas { R = (Refc)r }; } }
public class Doc { public string Name = "P.CATPart"; public Sel Selection; public object GetWorkbench(string n) { return new Spa(); } }
public class App { public object ActiveDocument; }
public class HSF { public object AddNewPointOnCurveFromPercent(object c, double r, bool b) { Refc e = (Refc)c;
    return new Shape { Point = true, X = e.A + r * (e.B - e.A) }; } }
public class Part { public string Name = "P"; public Doc Parent = new Doc(); public Body MainBody = new Body();
  public List<Body> Bodies = new List<Body>(); public HSF HybridShapeFactory = new HSF(); public List<Refc> Faces = new List<Refc>();
  public Part() { Parent.Selection = new Sel { P = this }; Bodies.Add(MainBody); MainBody.Shapes.Add(new Shape { Name = "ThickSurface.1" }); }
  public object FindObjectByName(string n) { throw new Exception("no"); }
  public object CreateReferenceFromName(string n) { if (n.Contains("RSur")) { if (n.Contains(";99)")) throw new Exception("unknown");
      return new Refc { Kind = "face", DisplayName = n }; }
    return n.Contains(";50)") ? new Refc { Kind = "edge", A = 0, B = 10 }
    : new Refc { Kind = "edge", A = 10.5, B = 20 }; }
  public object CreateReferenceFromBRepName(string n, object f) { return CreateReferenceFromName(n); }
  public object CreateReferenceFromObject(object o) { return new Refc { Kind = "point", X = ((Shape)o).X }; }
  public void UpdateObject(object o) { } public void Update() { } }
public static class T { public static int Mode, FromPoints;
  static string Edge(int n) { return "Selection_REdge:(Edge:(Face:(Brp:(ThickSurface.1;1:(Brp:(GSMBiDim.255;" + n
    + ")));None:();Cf14:()));ThickSurface.1_ResultOUT;Z0;G11486)"; }
  public static int Main() {
    string log = Path.GetFullPath("t.log"); Kbe.Init(log, "", false);
    Part p = new Part();
    typeof(Kbe).GetField("_catia", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static)
      .SetValue(null, new App { ActiveDocument = p.Parent });
    foreach (double[] f in new[] { new double[] { -5, 30 }, new double[] { 0, 10.2 }, new double[] { 10.4, 25 }, new double[] { 60, 70 } })
      p.Faces.Add(new Refc { Kind = "face", A = f[0], B = f[1] });
    object[] guides = { Edge(50), Edge(49) };
    int[] points = new int[2];
    for (Mode = 0; Mode < 2; Mode++) {  // 0: SP3, the edge is measured; 1: SP6, only points are
      FromPoints = 0;
      var r = Kbe.EdgeFaces(p, null, new Set(), guides, 3);
      points[Mode] = FromPoints;
      if (r.Count != 3 || r.Contains(p.Faces[3])) return 1 + Mode;
    }
    if (points[0] != 18 || points[1] <= 18) return 3;  // SP3: 6 points x the 3 touching faces, as before
    if (!File.ReadAllText(log).Contains("改用引导线上的点")) return 4;
    // widths from areas measured on SP3 (m2) and the guide along each face: no perimeter here
    var two2 = new List<object> { new Refc { X = 537.2 }, new Refc { X = 4633.6 } };
    var beside = new List<List<int>> { new List<int> { 0, 1 }, new List<int> { 0, 1 }, new List<int> { 1 } };
    var w = Kbe.FaceWidths(p, two2, beside, new List<double> { 85.5, 85.5, 129 });
    if (Math.Abs(w[0] - 3.14) > 0.01 || Math.Abs(w[1] - 15.45) > 0.01) return 9;
    if (!File.ReadAllText(log).Contains("沿引导线 171 mm，宽度 3.14 mm")) return 10;
    // site 12-28: a flange much longer than the guide beside it; the perimeter tells the sides, the guide does not
    var longer = new List<object> { new Refc { X = 6000, P = 4006 }, new Refc { X = 9000, P = 420 } };
    w = Kbe.FaceWidths(p, longer, new List<List<int>> { new List<int> { 0, 1 } }, new List<double> { 5 });
    if (Math.Abs(w[0] - 3) > 0.01 || Math.Abs(w[1] - 42.86) > 0.01) return 11;
    Mode = 2;  // nothing can be measured: the faces come from the names of the edges
    string two = Edge(50).Replace("Cf14:()));Thick", "Cf14:());Face:(Brp:(ThickSurface.1;1:(Brp:(GSMBiDim.255;49)));None:();Cf14:()));Thick");
    string next = two.Replace(";50)", ";51)");
    var named = Kbe.EdgeFaces(p, null, new Set(), new object[] { two, next }, 3);
    if (named.Count != 3 || ((Refc)named[0]).DisplayName
        != "Selection_RSur:(Face:(Brp:(ThickSurface.1;1:(Brp:(GSMBiDim.255;50)));None:();Cf14:());ThickSurface.1_ResultOUT;Z0;G11486)") return 7;
    Mode = 0;  // measured: searched, though the names tell the faces too (site 12-28)
    if (!p.Faces.Contains((Refc)Kbe.EdgeFaces(p, null, new Set(), new object[] { two }, 3)[0])) return 12;
    if (Kbe.EdgeFaces(p, null, new Set(), new object[] { two.Replace(";49)", ";99)") }, 3).Count != 2) return 8;
    // site 12-28: CATIA refuses edge to point: measured from the point; refused both ways: the elements are named
    Mode = 1;
    var on = new Shape { Name = "OnGuide", Point = true, X = 5 };
    if (Kbe.MeasureInPart(p, Edge(50), on) != 0 || Kbe.MeasureInPart(p, on, Edge(50)) != 0) return 13;
    if (!File.ReadAllText(log).Contains("交换两个元素后量得 0 mm")) return 14;
    Mode = 2;
    try { Kbe.MeasureInPart(p, Edge(50), on); return 15; }
    catch (KbeException e) { if (!e.Message.Contains("OnGuide") || !e.Message.Contains("GetMinimumDistance failed")) return 16; }
    try { Kbe.EdgeFaces(p, null, new Set(), guides, 3); return 5; }
    catch (Exception e) { return e.Message.Contains("共 4 个面") && e.Message.Contains("GetMinimumDistance failed") ? 0 : 6; } } }
"""  # noqa: E501


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_faces_beside_a_guide_when_catia_cannot_measure_from_the_edge(tmp_path):
    """V5R34 SP6 (assistant logs 12-27) refuses GetMinimumDistance from a picked edge; SP3 keeps its way."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(EDGE_FACES_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    subprocess.run(["mcs", "-nologo", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


OUTER_FACES_TEST = """
using System; using System.Collections.Generic; using System.IO;
public class Box { public double A, B, C, D; public Box(double a, double b, double c, double d) { A = a; B = b; C = c; D = d; }
  public double Dist(Box o) { return Math.Max(Math.Max(Math.Max(A - o.B, o.A - B), Math.Max(C - o.D, o.C - D)), 0); }
  public bool Line { get { return A == B || C == D; } } }
public class Shape { public string Name; public int PropagationType; public List<Box> L = new List<Box>(); public List<Shape> Of = new List<Shape>();
  public void AddElement(object r) { Shape x = ((Refc)r).S; Of.Add(x); L.AddRange(x.L); }
  public void SetTangencyContinuity(bool b) { } }
public class Refc { public string DisplayName; public Shape S; }
public class Coll<X> : List<X> { public X Item(int i) { return this[i - 1]; } }
public class Set { public string Name; public Sets HybridBodies = new Sets(); public Coll<Shape> HybridShapes = new Coll<Shape>();
  public void AppendHybridShape(object o) { Shape x = (Shape)o; if (x.Name == null) x.Name = "E" + ++T.N; HybridShapes.Add(x); } }
public class Sets : Coll<Set> { public Set Add() { Set x = new Set(); base.Add(x); return x; } }
public class Body { public string Name = "PartBody"; public Coll<Shape> Shapes = new Coll<Shape>(); }
public class Item { public object Reference; }
public class Vis { public void SetShow(int i) { } }
public class Sel { public Part P; object on; List<Item> found = new List<Item>(); public Vis VisProperties = new Vis();
  public void Clear() { found.Clear(); } public void Add(object o) { on = o; } public void Delete() { }
  public int Count { get { return found.Count; } } public Item Item(int i) { return found[i - 1]; }
  static Refc Seg(double a, double b, double c, double d) { var x = new Shape(); x.L.Add(new Box(a, b, c, d));
    return new Refc { DisplayName = "edge", S = x }; }
  public void Search(string q) { found.Clear();
    if (q.Contains("Face")) { foreach (Refc f in P.Faces) found.Add(new Item { Reference = f }); return; }
    foreach (Box b in ((Shape)on).L) { if (b.Line) { found.Add(new Item { Reference = Seg(b.A, b.B, b.C, b.D) }); continue; }
      foreach (Refc e in new[] { Seg(b.A, b.B, b.C, b.C), Seg(b.A, b.B, b.D, b.D), Seg(b.A, b.A, b.C, b.D), Seg(b.B, b.B, b.C, b.D) })
        found.Add(new Item { Reference = e }); } } }
public class Meas { public Shape S;
  double Sum(Func<Box, double> f) { double r = 0; foreach (Box b in S.L) r += f(b); return r; }
  public double Area { get { double a = Sum(b => (b.B - b.A) * (b.D - b.C)); if (a <= 0) throw new Exception("no area"); return a / 1e6; } }
  public double Perimeter { get { return Sum(b => 2 * (b.B - b.A + b.D - b.C)); } }
  public double Length { get { return Sum(b => b.B - b.A + b.D - b.C); } }
  public double GetMinimumDistance(object o) { double r = 1e9; foreach (Box a in S.L) foreach (Box b in ((Refc)o).S.L) r = Math.Min(r, a.Dist(b)); return r; }
  public void GetPointsOnCurve(object[] p) { Box a = S.L[0], b = S.L[S.L.Count - 1]; if (!a.Line) throw new Exception("no curve");
    double[] v = { a.A, a.C, 0, (a.A + b.B) / 2, (a.C + b.D) / 2, 0, b.B, b.D, 0 }; for (int i = 0; i < 9; i++) p[i] = v[i]; } }
public class Spa { public object GetMeasurable(object r) { return new Meas { S = ((Refc)r).S }; } }
public class Doc { public string Name = "P.CATPart"; public Sel Selection; public object GetWorkbench(string n) { return new Spa(); } }
public class App { public object ActiveDocument; }
public class HSF {
  public Shape AddNewPointCoord(double x, double y, double z) { var s = new Shape(); s.L.Add(new Box(x, x, y, y)); return s; }
  public Shape AddNewPointOnCurveFromPercent(object c, double r, bool b) { Box e = ((Refc)c).S.L[0];
    return AddNewPointCoord(e.A + r * (e.B - e.A), e.C + r * (e.D - e.C), 0); }
  public Shape AddNewExtract(object r) { var s = new Shape(); s.AddElement(r); return s; }
  public Shape AddNewJoin(object a, object b) { var s = new Shape(); s.AddElement(a); s.AddElement(b); return s; } }
public class Part { public string Name = "P"; public Doc Parent = new Doc(); public Body MainBody = new Body(); public Coll<Body> Bodies = new Coll<Body>();
  public Sets HybridBodies = new Sets(); public HSF HybridShapeFactory = new HSF(); public List<Refc> Faces = new List<Refc>(); public object InWorkObject;
  public Part() { Parent.Selection = new Sel { P = this }; Bodies.Add(MainBody); }
  public Refc Face(string n, double a, double b, double c, double d) { var s = new Shape(); s.L.Add(new Box(a, b, c, d));
    var r = new Refc { DisplayName = n, S = s }; Faces.Add(r); return r; }
  public object FindObjectByName(string n) { throw new Exception("no"); }
  public object CreateReferenceFromObject(object o) { if (!(o is Shape)) throw new Exception("a reference already"); return new Refc { S = (Shape)o }; }
  public void Inactivate(object o) { } public bool IsUpToDate(object o) { return true; }
  public void UpdateObject(object o) { if (T.Refuse != null && o is Shape && ((Shape)o).Name == T.Refuse) { T.Refuse = null; throw new Exception("not tangent"); } } public void Update() { } }
public static class T { public static int N; public static string Refuse;
  static Shape Guide(double a, double b) { var s = new Shape { Name = "G" + a }; s.L.Add(new Box(a, b, 0, 0)); return s; }
  public static int Main() {
    string log = Path.GetFullPath("t.log"); Kbe.Init(log, "", false);
    Part p = new Part();
    typeof(Kbe).GetField("_catia", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static).SetValue(null, new App { ActiveDocument = p.Parent });
    // x along the guide, y across it: panel | guide | two narrow strips | the rest of the flange | the layer after it
    p.Face("panel", 0, 20, -50, 0); p.Face("strip1", 0, 10, 0, 1.5); p.Face("strip2", 10, 20, 0, 1.5);
    Refc outer = p.Face("outer", 0, 20, 1.5, 30); p.Face("next layer", 0, 20, 30, 60);
    p.Face("strip past the guide", 20, 40, 0, 1.5); p.Face("panel past the guide", 20, 40, -50, 0); p.Face("inner", -20, 0, 0, 1.5);
    object[] guides = { Guide(0, 10), Guide(10, 20) };
    var set = new Set { Name = "Out" };
    var r = Kbe.FlangeSides(p, null, set, guides, "F");
    if (r.PanelFaces.Count != 1 || r.FlangeFaces.Count != 2) return 1;
    if (r.OuterFaces.Count != 1 || r.OuterFaces[0] != (object)outer) return 2;
    Shape f = r.Flange;
    if (f.Name != "F_Flange" || f.Of.Count != 2 || f.Of[0] != (Shape)r.Strip || f.L.Count != 3 || !set.HybridShapes.Contains(f)) return 3;
    if (((Shape)r.Strip).Name != "F_Strip" || set.HybridShapes.Contains((Shape)r.Strip)) return 4;
    if (!File.ReadAllText(log).Contains("翻边向外多取的面 1：outer")) return 5;
    // the outer face does not join (e.g. a sharp corner): the faces beside the guide alone, and it is said
    Refuse = "H_Flange";
    var h = Kbe.FlangeSides(p, null, new Set { Name = "Out2" }, guides, "H");
    if (h.Strip != null || h.OuterFaces.Count != 0 || ((Shape)h.Flange).L.Count != 2) return 6;
    if (!File.ReadAllText(log).Contains("翻边向外多取一层失败")) return 7;
    return 0; } }
"""  # noqa: E501


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_the_flange_takes_the_next_faces_outwards(tmp_path):
    """Designer 12-28: the faces beside the guide are only a part of the flange; one more layer outwards belongs to it."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(OUTER_FACES_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    subprocess.run(["mcs", "-nologo", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:], (tmp_path / "t.log").read_text("utf-8")[-2500:])


THICK_SIDE_TEST = """
using System; using System.Collections.Generic; using System.IO; using System.Reflection;
public class Num { public double Value; }
public class Pt { public string Name = "Q"; }
public class Surf { public string Name = "S"; }
public class Thick { public string Name = "T"; public Num TopOffset = new Num(), BotOffset = new Num(); }
public class Sketch { public string Name = "Sk"; public void GetAbsoluteAxisData(object[] a) { for (int i = 0; i < 9; i++) a[i] = 0.0; } }
public class Eval { public object Evaluate(string code, int l, string f, object[] a) {
  return new object[] { 10.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0 }; } }
public class App { public object ActiveDocument = new Doc(); public Eval SystemService = new Eval(); }
public class Face { public double Off; } public class Item { public object Reference; }
public class Sel { List<object> L = new List<object>(); public void Clear() { L.Clear(); } public void Add(object o) { }
  public void Search(string q) { foreach (double off in new[] { 9.0, 0.0, 30.0 }) L.Add(new Item { Reference = new Face { Off = off } }); }
  public int Count { get { return L.Count; } } public object Item(int i) { return L[i - 1]; } }
public class Meas { public object E; public double GetMinimumDistance(object o) { object x = E is Pt ? o : E;
  if (x is Thick && T.Refuse || x is Face && T.RefuseFaces) throw new Exception("GetMinimumDistance failed");
  if (x is Face) return ((Face)x).Off + Math.Max(T.D - (T.Second ? T.K.BotOffset : T.K.TopOffset).Value, 0);
  return x is Surf ? T.D : Math.Max(T.D - (T.Second ? T.K.BotOffset : T.K.TopOffset).Value, 0); } }
public class Spa { public object GetMeasurable(object r) { return new Meas { E = r }; } }
public class Doc { public string Name = "P.CATPart"; public Sel Selection = new Sel(); public object GetWorkbench(string n) { return new Spa(); } }
public class Part { public string Name = "P"; public Doc Parent = new Doc(); public object CreateReferenceFromObject(object o) { return o; }
  public void Inactivate(object o) { T.Log.Add("off"); } public void Update() { T.Log.Add("part"); }
  public void UpdateObject(object o) { if (!(o is Thick)) return; string v = T.K.TopOffset.Value + "/" + T.K.BotOffset.Value;
    if (T.Log.Count == 0 || T.Log[T.Log.Count - 1] != v) T.Log.Add(v);
    if (T.K.TopOffset.Value > T.MaxTop || T.K.BotOffset.Value > T.MaxBot) throw new Exception("UpdateObject failed"); } }
public static class T { public static double D = 50, MaxTop = 5, MaxBot = 99; public static bool Second = true, Refuse, RefuseFaces;
  public static Thick K = new Thick(); public static List<string> Log = new List<string>();
  static string Run(double a, double b) { Log.Clear();
    try { Kbe.OrientThick(new Part(), K, new Surf(), new Pt(), "Body.3", a, b, null, true); return "ok"; }
    catch (KbeException e) { return e.Message; } }
  static object Call(string name, params object[] a) {
    return typeof(Kbe).GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, a); }
  public static int Main() {
    typeof(Kbe).GetField("_catia", BindingFlags.NonPublic | BindingFlags.Static).SetValue(null, new App());
    // task 87: 15 mm fits only on the text's side, the second one; it is never tried on the other
    if (Run(15, 0) != "ok" || string.Join(" ", Log) != "0.1/0 0/0.1 0/15 part") { Console.WriteLine(string.Join(" ", Log)); return 1; }
    // the solid is not measured as a whole: the nearest of its faces; when those fail too, the names
    Refuse = true;
    if (Run(15, 0) != "ok" || K.BotOffset.Value != 15) return 6;
    if (Run(60, 0) != "ok" || K.BotOffset.Value != 60) return 7;  // the point ends up inside: not checked, not stopped
    RefuseFaces = true;
    string e0 = Run(15, 0);
    if (!e0.Contains(" T ") || !e0.Contains("3 个面也都量不出")) { Console.WriteLine(e0); return 8; }
    Refuse = RefuseFaces = false; Second = false;
    string e1 = Run(15, 0);
    if (!e1.Contains("方向已判断好") || !e1.Contains("UpdateObject failed") || !Log.Contains("off")) { Console.WriteLine(e1); return 2; }
    if (Run(3, 0) != "ok" || K.TopOffset.Value != 3) return 3;
    // task 87: read directly the sketch axis is all zeros and every point lay "on the plane"
    double[] plane = (double[])Call("SketchPlane", new Sketch());
    if (plane[0] != 10 || plane[3] != 1) return 4;
    if ((int)Call("SideValue", plane, new double[] { 9, 5, 5 }, "Body.3") != 1) return 5;
    return 0; } }
"""  # noqa: E501


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_the_thick_side_is_told_before_the_thickness_and_the_sketch_plane_is_read(tmp_path):
    """Task 87 (12-28): the thick on the wrong side failed with a warning only, then every pocket failed on its side."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(THICK_SIDE_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    subprocess.run(["mcs", "-nologo", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


THICK_DIRECTION_TEST = """
using System; using System.Collections.Generic; using System.Reflection;
public class Named { public string Name = "N"; }
public class Num { public double Value; }
public class Coll<X> where X : Named, new() { public List<X> L = new List<X>(); public Action<X> Added;
  public int Count { get { return L.Count; } }
  public X Item(object i) { if (i is int) return L[(int)i - 1]; foreach (X x in L) if (x.Name == (string)i) return x;
    throw new Exception("no " + i); }
  public X Add() { X x = new X(); L.Add(x); if (Added != null) Added(x); return x; } }
public class Surf : Named { }
public class Pt : Named { public double X, Y, Z; public bool Built; }
public class Line : Named { }
public class Thick : Named { public Num TopOffset = new Num(), BotOffset = new Num(); }
public class Body : Named { public Coll<Thick> Shapes = new Coll<Thick>(); }
public class Shapes : Coll<Named> { }
public class Set : Named { public Coll<Set> HybridBodies = new Coll<Set>(); public Shapes HybridShapes = new Shapes();
  public void AppendHybridShape(object o) { HybridShapes.L.Add((Named)o); } }
public class SF { public Part P; public Thick AddNewThickSurface(object s, int o, double a, double b) {
  Thick t = ((Body)P.InWorkObject).Shapes.Add(); t.TopOffset.Value = a; t.BotOffset.Value = b; T.K = t; P.InWorkObject = t; return t; } }
public class HF { public Pt AddNewPointCoord(double x, double y, double z) { T.Aux = new Pt { X = x, Y = y, Z = z }; return T.Aux; }
  public Line AddNewLineNormal(object s, object p, double a, double b, bool r) { return new Line(); } }
// the surface is z = 0 and its normal line points to +z; CATIA grows the First Offset to -z (task 82)
public class Meas { public object E;
  public void GetPoint(object[] a) { Pt p = (Pt)E; a[0] = p.X; a[1] = p.Y; a[2] = p.Z; }
  public void GetPointsOnCurve(object[] a) { for (int i = 0; i < 9; i++) a[i] = 0.0; a[5] = 5.0; a[8] = 10.0; }
  public double GetMinimumDistance(object o) { Pt p = E as Pt ?? (Pt)o; object x = E is Pt ? o : E;
    if (!p.Built) { T.Refused++; throw new Exception("GetMinimumDistance failed"); }  // site 12-28: not updated yet
    return x is Surf ? Math.Abs(p.Z) : Math.Max(Math.Abs(p.Z) - (p.Z > 0 ? T.K.BotOffset : T.K.TopOffset).Value, 0); } }
public class Spa { public object GetMeasurable(object r) { return new Meas { E = r }; } }
public class Doc : Named { public object GetWorkbench(string n) { return new Spa(); } }
public class Part { public string Name = "Door"; public Doc Parent = new Doc(); public Coll<Body> Bodies = new Coll<Body>();
  public Coll<Set> HybridBodies = new Coll<Set>(); public object InWorkObject; public Body MainBody;
  public SF ShapeFactory = new SF(); public HF HybridShapeFactory = new HF();
  public Part() { ShapeFactory.P = this; MainBody = Bodies.Add(); MainBody.Name = "PartBody"; InWorkObject = MainBody;
    Bodies.Added = b => InWorkObject = b; HybridBodies.Added = b => InWorkObject = b; }
  public object CreateReferenceFromObject(object o) { return o; }
  public object FindObjectByName(string n) { throw new Exception("not found"); }
  public void Inactivate(object o) { } public void UpdateObject(object o) { if (o is Pt) ((Pt)o).Built = true; } public void Update() { } }
public class App { public object ActiveDocument = null; }
public static class T { public static Thick K; public static Pt Aux; public static int Refused;
  public static int Main() {
    typeof(Kbe).GetField("_catia", BindingFlags.NonPublic | BindingFlags.Static).SetValue(null, new App());
    Part p = new Part(); dynamic part = p; Pt at = new Pt { X = 4, Y = 5, Name = "P", Built = true };
    Kbe.ThickSurfaceToward(part, Kbe.RunGeo(part), new Surf(), at, 0, 0.2, 1, 15, 0, "A");
    if (K.TopOffset.Value != 0 || K.BotOffset.Value != 15) { Console.WriteLine(K.TopOffset.Value + "/" + K.BotOffset.Value); return 1; }
    Kbe.ThickSurfaceToward(part, Kbe.RunGeo(part), new Surf(), at, 0, 0, -1, 15, 0, "B");
    if (K.TopOffset.Value != 15 || K.BotOffset.Value != 0) return 2;
    at.Z = -3;  // the point given is off the surface on the other side: the reference still lies on the right one
    Kbe.ThickSurfaceToward(part, Kbe.RunGeo(part), new Surf(), at, 0, 0, 1, 15, 0, "C");
    if (K.BotOffset.Value != 15) return 3;
    Kbe.ThickSurfaceToward(part, Kbe.RunGeo(part), new Surf(), at, 0, 0, 1, 2, 2, "D");
    if (K.TopOffset.Value != 2 || K.BotOffset.Value != 2) return 4;
    try { Kbe.ThickSurfaceToward(part, Kbe.RunGeo(part), new Surf(), at, 1, 0, 0, 2, 0, "E"); return 5; } catch (KbeException) { }
    if (Refused != 0) return 6;
    return 0; } }
"""  # noqa: E501


@pytest.mark.skipif(shutil.which("mcs") is None or shutil.which("mono") is None, reason="needs Mono")
def test_a_direction_vector_is_told_before_the_thickness_too(tmp_path):
    """Designer 12-28: ThickSurfaceToward tells the side like ThickSurfaceSideOf, not by the normal line."""
    import subprocess

    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        (tmp_path / name).write_text(asset(name), encoding="utf-8")
    (tmp_path / "T.cs").write_text(THICK_DIRECTION_TEST, encoding="utf-8")
    refs = ["-r:Microsoft.CSharp.dll", "-r:System.Core.dll", "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll"]
    subprocess.run(["mcs", "-nologo", "-out:T.exe", *refs, "KbeRuntime.cs", "KbeLib.cs", "T.cs"], cwd=tmp_path, check=True)
    r = subprocess.run(["mono", "T.exe"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])


def test_a_thrown_call_is_cast_for_the_microsoft_compiler():
    """Site 12-28: "throw Helper(part, ...)" with a dynamic argument is dynamic; csc refuses it (CS0155) and every program
    failed to compile, while Mono's mcs, used by the tests here, accepts it."""
    from kbe_platform.codecheck.dotnet import asset

    for name in ("KbeRuntime.cs", "KbeLib.cs"):
        assert not re.findall(r"\bthrow [A-Za-z_][\w.]*\(.*", asset(name)), name
