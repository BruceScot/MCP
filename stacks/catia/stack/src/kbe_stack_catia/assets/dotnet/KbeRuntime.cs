// ===================== KBE .NET Runtime (由平台提供，请勿修改) =====================
// 编译为 Kbe.Runtime.dll。C# 5 语法，可用 Windows 自带的 .NET Framework 4.x csc 编译。
// 生成的工具只需实现 KbeTool.Run()，通过静态类 Kbe 使用日志、参数、结果和 CATIA 连接。
// 入口：KbeTool.exe                       交互运行（连接用户已打开的 CATIA）
//       KbeTool.exe <logPath> <argText>   平台自动测试
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

public class KbeException : Exception
{
    public KbeException(string message) : base(message) { }
}

/// <summary>CATIA / 电脑环境的问题（不是代码问题）：平台据此停下请人处理，不做代码修复。</summary>
public class KbeEnvironmentException : KbeException
{
    public KbeEnvironmentException(string message) : base(message) { }
}

[ComImport, Guid("00020400-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IDispatchInfo
{
    [PreserveSig] int GetTypeInfoCount(out uint count);
    [PreserveSig] int GetTypeInfo(uint index, int lcid, out IntPtr info);
}

/// <summary>只用 IDispatch（GetIDsOfNames + Invoke）调用 CATIA 对象，不需要类型信息，与 CATScript / VBA 的后期绑定相同。
/// 属性、方法、Item 索引、foreach、传数组由 CATIA 填写（GetCoordinates 等）都可用；可转换为互操作接口类型。</summary>
public sealed class ComDispatch : System.Dynamic.DynamicObject, System.Collections.IEnumerable
{
    readonly object _raw;

    ComDispatch(object raw) { _raw = raw; }

    /// <summary>包装一个 COM 对象（同一对象返回同一包装）。</summary>
    public static ComDispatch For(object raw) { return (ComDispatch)Wrap(raw); }

    /// <summary>原始 COM 对象（需要传给只认 COM 对象的 .NET API 时用）。</summary>
    public object Raw { get { return _raw; } }

    internal static object Wrap(object v)
    {
        if (v == null || v is ComDispatch || v is string || v is decimal || v is DateTime || v is DBNull) return v;
        Type t = v.GetType();
        if (t.IsPrimitive || t.IsEnum || v is DispatchWrapper) return v;
        Array a = v as Array;
        if (a != null)
        {
            if (a.Rank != 1 || t.GetElementType() != typeof(object)) return v;
            Array w = Array.CreateInstance(typeof(object), new int[] { a.Length }, new int[] { a.GetLowerBound(0) });
            for (int i = a.GetLowerBound(0); i <= a.GetUpperBound(0); i++) w.SetValue(Wrap(a.GetValue(i)), i);
            return w;
        }
        return Wrappers.GetValue(v, delegate(object o) { return new ComDispatch(o); });
    }

    // 同一个 CATIA 对象总是同一个包装：a == b 按对象比较（与 VBA 的 Is 相同）
    static readonly System.Runtime.CompilerServices.ConditionalWeakTable<object, ComDispatch> Wrappers =
        new System.Runtime.CompilerServices.ConditionalWeakTable<object, ComDispatch>();

    internal static object Unwrap(object v)
    {
        ComDispatch d = v as ComDispatch;
        if (d != null) return d._raw;
        object[] a = v as object[];
        if (a == null) return v;
        bool any = false;
        foreach (object x in a) if (x is ComDispatch) any = true;
        if (!any) return v;
        object[] r = new object[a.Length];
        for (int i = 0; i < a.Length; i++) r[i] = Unwrap(a[i]);
        return r;
    }

    object Call(string name, BindingFlags flags, object[] args)
    {
        object[] raw = new object[args.Length];
        for (int i = 0; i < args.Length; i++) raw[i] = Unwrap(args[i]);
        ParameterModifier[] mods = null;
        if (raw.Length > 0)
        {
            ParameterModifier m = new ParameterModifier(raw.Length);
            bool any = false;
            for (int i = 0; i < raw.Length; i++) if (raw[i] is Array) { m[i] = true; any = true; }
            if (any) mods = new ParameterModifier[] { m };
        }
        object r;
        try { r = _raw.GetType().InvokeMember(name, flags, null, _raw, raw, mods, null, null); }
        catch (TargetInvocationException e)
        {
            if (e.InnerException == null) throw;
            System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(e.InnerException).Throw();
            throw;
        }
        // 数组参数按引用传：CATIA 填写的值（GetCoordinates、GetComponents ...）写回调用者的数组
        for (int i = 0; i < raw.Length; i++)
        {
            Array src = raw[i] as Array, dst = args[i] as Array;
            if (src == null || dst == null || ReferenceEquals(src, dst) || src.Length != dst.Length) continue;
            for (int k = 0; k < src.Length; k++)
            {
                object v = src.GetValue(src.GetLowerBound(0) + k);
                dst.SetValue(dst.GetType().GetElementType() == typeof(object) ? Wrap(v) : v, dst.GetLowerBound(0) + k);
            }
        }
        return Wrap(r);
    }

    /// <summary>按名称读属性（属性名在运行时才知道时用）；没有这个属性时抛异常。</summary>
    public object Get(string name) { return Call(name, BindingFlags.GetProperty, new object[0]); }

    public override bool TryGetMember(System.Dynamic.GetMemberBinder binder, out object result)
    {
        result = Call(binder.Name, BindingFlags.GetProperty, new object[0]);
        return true;
    }

    public override bool TrySetMember(System.Dynamic.SetMemberBinder binder, object value)
    {
        object v = Unwrap(value);
        bool obj = v != null && Marshal.IsComObject(v);
        Call(binder.Name, obj ? BindingFlags.PutRefDispProperty : BindingFlags.SetProperty, new object[] { value });
        return true;
    }

    public override bool TryInvokeMember(System.Dynamic.InvokeMemberBinder binder, object[] args, out object result)
    {
        result = Call(binder.Name, BindingFlags.InvokeMethod | BindingFlags.GetProperty, args);
        return true;
    }

    public override bool TryGetIndex(System.Dynamic.GetIndexBinder binder, object[] indexes, out object result)
    {
        result = Call("Item", BindingFlags.InvokeMethod | BindingFlags.GetProperty, indexes);
        return true;
    }

    public override bool TryConvert(System.Dynamic.ConvertBinder binder, out object result)
    {
        if (binder.Type.IsInstanceOfType(this)) { result = this; return true; }
        if (binder.Type.IsInstanceOfType(_raw)) { result = _raw; return true; }
        result = null;
        return false;
    }

    public System.Collections.IEnumerator GetEnumerator()
    {
        int n = Convert.ToInt32(Call("Count", BindingFlags.GetProperty, new object[0]));
        for (int i = 1; i <= n; i++) yield return Call("Item", BindingFlags.InvokeMethod | BindingFlags.GetProperty, new object[] { i });
    }

    public override string ToString() { return "ComDispatch(" + _raw.GetType().Name + ")"; }
}

public static partial class Kbe
{
    static string _logPath = "";
    static string _step = "(start)";
    static bool _interactive;
    static object _catia;
    static readonly Dictionary<string, string> _args = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    static readonly List<string[]> _fields = new List<string[]>();
    static readonly List<string[]> _outputs = new List<string[]>();
    static readonly Dictionary<string, string> _shown = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    static System.Text.StringBuilder _status;  // not null while ShowTool runs the calculation
    static readonly List<KeyValuePair<string, Action>> _actions = new List<KeyValuePair<string, Action>>();
    // the document each picked element belongs to (selection name -> e.g. "Panel.CATPart"): in an assembly the
    // designer picks on another part than the one the tool models in, and a reference built from that name in the
    // wrong part makes a feature with a missing input (12-23)
    static readonly Dictionary<string, string> _pickedIn = new Dictionary<string, string>();

    static string Picked(dynamic item)
    {
        string name = Convert.ToString(item.Value.Name);
        string doc = "";
        try { doc = Convert.ToString(item.LeafProduct.ReferenceProduct.Parent.Name); } catch (Exception) { }
        if (doc != "") _pickedIn[name] = doc;
        return name;
    }

    // The document a picked element came from ("" when unknown: typed names, test inputs, a part document alone).
    internal static string PickedIn(string name)
    {
        string doc;
        return name != null && _pickedIn.TryGetValue(name, out doc) ? doc : "";
    }
    static KbeChartData _chart;  // null: the tool dialog has no chart
    internal const string ActionKey = "\u0001action";
    internal const int ConfirmPressed = -2;  // ParameterForm: 确定 rather than 运行 or a tool button

    /// <summary>运行中的 CATIA.Application（后期绑定）。第一次使用时连接并自检，见 Connect。</summary>
    public static dynamic Catia
    {
        get
        {
            if (_catia == null) _catia = Connect(_interactive ? 3 : 20);
            return _catia;
        }
    }

    /// <summary>连接正在运行的 CATIA 并试读 Documents.Count。
    /// 先用 IDispatch 直接调用（不需要类型信息，与 CATScript、catia-mcp 相同），再试 C# dynamic；
    /// dynamic 不可用时（它先向 CATIA 取类型信息，类型库注册异常时报 E_FAIL）改用 ComDispatch。
    /// CATIA 忙或刚打开文档时重试到 waitSeconds；仍失败抛 KbeEnvironmentException（附 CNEXT 进程等诊断）。</summary>
    static object Connect(int waitSeconds)
    {
        string step = _step;
        Step("连接 CATIA");
        DateTime until = DateTime.Now.AddSeconds(waitSeconds);
        Exception last = null;
        int attempts = 0;
        while (true)
        {
            attempts++;
            object app = null;
            try
            {
                app = Marshal.GetActiveObject("CATIA.Application");
                object docs = app.GetType().InvokeMember("Documents", BindingFlags.GetProperty, null, app, null);
                int count = Convert.ToInt32(docs.GetType().InvokeMember("Count", BindingFlags.GetProperty, null, docs, null));
                string viaDynamic = null;
                try
                {
                    dynamic d = app;
                    int n = (int)d.Documents.Count;
                    if (n < 0) viaDynamic = "Count < 0";
                }
                catch (Exception e) { viaDynamic = Describe(e); }
                object result = app;
                string binding = "dynamic";
                if (viaDynamic != null)
                {
                    result = ComDispatch.For(app);
                    binding = "IDispatch（C# dynamic 不可用：" + viaDynamic + "；" + TypeInfoState(app) + "）";
                }
                Log("CATIA 已连接：打开的文档 " + count + " 个，调用方式 " + binding + (attempts > 1 ? "，第 " + attempts + " 次尝试" : ""));
                _step = step;
                return result;
            }
            catch (Exception e)
            {
                last = e;
                if (DateTime.Now >= until) break;
                Thread.Sleep(500);
            }
        }
        throw new KbeEnvironmentException("程序无法使用 CATIA（尝试 " + attempts + " 次，" + waitSeconds + " 秒）：" + Describe(last).TrimEnd('.', '。')
            + "。" + Diagnostics() + "。catia-mcp 能操作 CATIA 而本程序不能时，通常是有多个 CNEXT 进程，"
            + "或程序与 CATIA 的权限级别不同（程序文件所在目录不能带 Medium/Low 完整性标签）");
    }

    internal static string Describe(Exception e)
    {
        while (e is TargetInvocationException && e.InnerException != null) e = e.InnerException;
        if (e == null) return "";
        COMException c = e as COMException;
        return e.GetType().Name + (c != null ? " 0x" + c.ErrorCode.ToString("X8") : "") + " " + e.Message;
    }

    static string TypeInfoState(object app)
    {
        try
        {
            IntPtr info;
            int hr = ((IDispatchInfo)app).GetTypeInfo(0, 0, out info);
            if (info != IntPtr.Zero) Marshal.Release(info);
            return "GetTypeInfo 0x" + hr.ToString("X8");
        }
        catch (Exception e) { return "GetTypeInfo " + Describe(e); }
    }

    static string Diagnostics()
    {
        StringBuilder sb = new StringBuilder("诊断：本程序 " + (IntPtr.Size == 8 ? "64" : "32") + " 位");
        try
        {
            System.Diagnostics.Process[] ps = System.Diagnostics.Process.GetProcessesByName("CNEXT");
            sb.Append("；CNEXT 进程 " + ps.Length + " 个");
            foreach (System.Diagnostics.Process p in ps)
            {
                sb.Append("（PID " + p.Id);
                try { sb.Append("，启动于 " + p.StartTime.ToString("HH:mm:ss")); } catch (Exception) { }
                try { sb.Append("，窗口“" + p.MainWindowTitle + "”，" + (p.Responding ? "有响应" : "无响应")); } catch (Exception) { }
                sb.Append("）");
            }
        }
        catch (Exception e) { sb.Append("；读不到进程列表：" + e.Message); }
        return sb.ToString();
    }

    public static bool Interactive { get { return _interactive; } }
    public static string CurrentStep { get { return _step; } }

    static readonly object _logLock = new object();

    public static void Log(object message)
    {
        if (_logPath.Length == 0) return;
        lock (_logLock)  // the CATIA popup watcher writes from a timer thread
            File.AppendAllText(_logPath, Convert.ToString(message, CultureInfo.InvariantCulture) + "\r\n", new UTF8Encoding(false));
    }

    public static void Step(string name)
    {
        _step = name;
        Log("STEP " + name);
    }

    public static void Result(string key, object value)
    {
        Log("RESULT " + key + "=" + Convert.ToString(value, CultureInfo.InvariantCulture));
        if (value is double || value is float)
            _shown[key] = Convert.ToDouble(value).ToString("0.####", CultureInfo.InvariantCulture);
        else
            _shown[key] = Convert.ToString(value, CultureInfo.InvariantCulture);
    }

    public static void Message(string message)
    {
        Log("MESSAGE " + message);
        LogTree(null, "提示");  // designer 12-23: warnings come with the tree's state for the analysis
        if (_status != null) _status.Append(_status.Length > 0 ? "；" : "").Append(message);  // shown in the tool dialog
        else if (_interactive) NativeUi.MessageBox(message, 0x40);
    }

    public static void Fail(string message)
    {
        throw new KbeException(message);
    }

    public static string Arg(string name, string defaultValue)
    {
        string v;
        if (_args.TryGetValue(name, out v)) return v;
        if (_interactive) return NativeUi.InputBox(name, defaultValue);
        return defaultValue;
    }

    /// <summary>声明参数对话框中的一个输入项（名称、说明、默认值），随后用 ShowForm 一次显示全部输入项。</summary>
    public static void Field(string name, string label, string defaultValue)
    {
        _fields.Add(new string[] { name, label ?? name, defaultValue ?? "" });
    }

    /// <summary>声明参数对话框中一个“在 CATIA 中选择”的输入项（一个对象）。选择方式和 MultiPickField 一样：
    /// 先在 CATIA 中选中对象再点“选择…”（选了多个时取第一个）；或者光标停在这个文本框时，在 CATIA 中选中的对象直接填入。
    /// 点“选择…”时 CATIA 中没有已选对象，则等用户在 CATIA 中点选一个（filter 为 CATIA 选择过滤类型，如 "Product"、"HybridShape"、
    /// "Face"，Esc 取消）。对象名称（产品为实例名，如 "Part2.1"）填入文本框，之后用 Arg 读取。自动测试时取测试给的值。</summary>
    public static void PickField(string name, string label, string filter)
    {
        _fields.Add(new string[] { name, label ?? name, "", string.IsNullOrEmpty(filter) ? "AnyObject" : filter });
    }

    /// <summary>声明参数对话框中一个“多选”输入项：用户在 CATIA 中选中一个或多个对象（Ctrl 多选），再点输入项旁的“选择…”；
    /// 或者光标停在这个文本框时，在 CATIA 中选中的对象直接填入。名称按选择顺序填入（用“ | ”分隔），之后用 Kbe.ArgList(name) 读取。
    /// 自动测试时取测试给的值（多个名称用 | 分隔）。</summary>
    public static void MultiPickField(string name, string label)
    {
        _fields.Add(new string[] { name, label ?? name, "", MultiPick });
    }

    internal const string MultiPick = "*";
    // a face / edge given by a point on it, as catia-mcp writes it: face@x,y,z or face@x,y,z@Body (test inputs)
    internal const string ProximityPattern = @"(?:face|edge)@\s*-?[\d.]+\s*,\s*-?[\d.]+\s*,\s*-?[\d.]+(?:@[^,|]+)?";  // filter of a MultiPickField: read the current selection

    /// <summary>读取多个名称的输入项（MultiPickField，或用 | 分隔的文字）：按顺序返回名称数组，空则返回空数组。</summary>
    public static string[] ArgList(string name)
    {
        var r = new List<string>();
        string v = Arg(name, "") ?? "";
        // the dialog joins picks with " | "; task 34: a test design wrote "Guide_1,Guide_2" (picked names have no comma).
        // Task 46: a test input "face@-105,0,3@PartBody,face@40,0,3@PanelRight" (a face by a point on it) keeps its commas.
        if (v.IndexOf('|') >= 0)
        {
            foreach (string x in v.Split('|')) if (x.Trim().Length > 0) r.Add(x.Trim());
            return r.ToArray();
        }
        foreach (System.Text.RegularExpressions.Match m in System.Text.RegularExpressions.Regex.Matches(v, ProximityPattern + "|[^,]+",
            System.Text.RegularExpressions.RegexOptions.IgnoreCase))
            if (m.Value.Trim().Length > 0) r.Add(m.Value.Trim());
        return r.ToArray();
    }

    /// <summary>声明参数对话框中的一个选项输入项：options 用竖线分隔（如 "顺时针|逆时针"），不超过 3 项显示为单选按钮，
    /// 更多时显示为下拉框；defaultValue 为默认选中的一项（空则选第一项）。之后用 Kbe.Arg 读取所选文字。
    /// 自动测试时取测试给的值，值不在选项中时报错。</summary>
    public static void ChoiceField(string name, string label, string options, string defaultValue)
    {
        string[] items = SplitOptions(options);
        if (items.Length == 0) throw new KbeException("ChoiceField " + name + " 没有选项：options 用竖线分隔，如 \"顺时针|逆时针\"");
        string def = string.IsNullOrEmpty(defaultValue) ? items[0] : defaultValue;
        _fields.Add(new string[] { name, label ?? name, def, "", string.Join("|", items) });
    }

    internal static string[] SplitOptions(string options)
    {
        List<string> items = new List<string>();
        foreach (string o in (options ?? "").Split('|'))
            if (o.Trim().Length > 0) items.Add(o.Trim());
        return items.ToArray();
    }

    /// <summary>显示参数对话框：确定返回 true（之后用 Arg 读取各项），取消返回 false（工具应直接返回，不修改模型）。
    /// 自动测试时不弹框：输入取测试给的值；测试输入 KBE_Cancel=1 时按“取消”处理。</summary>
    public static bool ShowForm(string title)
    {
        bool ok;
        if (_interactive)
        {
            Dictionary<string, string> values = NativeUi.ParameterForm(title, _fields, _args, Pick, null, null, "", "确定", "取消", null, null);
            ok = values != null;
            if (ok) foreach (KeyValuePair<string, string> kv in values) _args[kv.Key] = kv.Value;
        }
        else
        {
            string c;
            ok = !(_args.TryGetValue("KBE_Cancel", out c) && (c.Trim() == "1" || c.Trim().ToLowerInvariant() == "true"));
            if (ok) CheckChoices();
        }
        Log(ok ? "FORM " + title : "CANCELLED");
        if (ok) FormAccepted = true;
        return ok;
    }

    /// <summary>The designer has pressed OK in a ShowForm dialog of this run: a failure afterwards can be retried.</summary>
    internal static bool FormAccepted;

    // Task 30: a ShowForm tool stopped on an error and the designer could not try other inputs. Before running the
    // tool again, the declared fields, outputs and actions are cleared (the tool declares them again); the inputs
    // stay, so the dialog shows what was entered last time.
    internal static void ResetForRetry()
    {
        _fields.Clear();
        _outputs.Clear();
        _shown.Clear();
        _actions.Clear();
        _chart = null;
        FormAccepted = false;
    }

    // test inputs for a choice must be one of its options (an interactive user can only pick one); missing: the default
    static void CheckChoices()
    {
        foreach (string[] fd in _fields)
        {
            if (fd.Length < 5) continue;
            string v;
            if (!_args.TryGetValue(fd[0], out v) || v.Trim().Length == 0)
            {
                _args[fd[0]] = fd[2];  // not given: the default choice, as the dialog would show
                continue;
            }
            if (Array.IndexOf(SplitOptions(fd[4]), v.Trim()) < 0)
                throw new KbeException("输入 " + fd[0] + "=" + v + " 不是可选项之一（" + fd[4].Replace("|", " / ") + "）");
            _args[fd[0]] = v.Trim();
        }
    }

    // “选择…” and the watch of a focused pick box: run on the main thread (the one that holds CATIA) while the dialog
    // stays open. A watch (PollPrefix + field) only reads the current selection ("" = nothing selected, never asks);
    // the button takes the current selection, or (single field, nothing selected) waits for a pick; null = nothing.
    internal const string PollPrefix = "\u0001";

    static string Pick(string field)
    {
        bool poll = field.StartsWith(PollPrefix, StringComparison.Ordinal);
        if (poll) field = field.Substring(PollPrefix.Length);
        string[] fd = _fields.Find(delegate(string[] x) { return x[0] == field; });
        bool multi = fd[3] == MultiPick;
        List<string> names;
        try { names = CurrentSelection(); }
        catch (Exception e)
        {
            if (poll) return "";
            Log("PICK selection read failed: " + e.Message);
            names = new List<string>();
        }
        if (names.Count > 0)
        {
            if (!poll) Log("PICK selected " + string.Join(" | ", names.ToArray()));
            return multi ? string.Join(" | ", names.ToArray()) : names[0];
        }
        if (poll) return "";
        if (!multi) return PickInCatia(fd[3], fd[1]);
        NativeUi.MessageBox("CATIA 中没有已选的对象：请先在 CATIA 中选中（Ctrl 多选），再点“选择…”。", 0x40);
        return null;
    }

    static List<string> CurrentSelection()
    {
        var r = new List<string>();
        dynamic sel = ActiveDocument().Selection;
        for (int i = 1; i <= (int)sel.Count; i++) r.Add(Picked(sel.Item(i)));
        return r;
    }

    /// <summary>声明工具对话框中的一个结果项（名称、说明）：只读显示，计算中 Kbe.Result(同名, 值) 的值显示在这里。</summary>
    public static void OutputField(string name, string label)
    {
        _outputs.Add(new string[] { name, label ?? name });
    }

    /// <summary>在工具对话框（Kbe.ShowTool）中加一个按钮（如“上一步”“下一步”“复位”）：点击时先读取对话框中的输入，
    /// 再调用 action（在主线程上，可以使用 CATIA），之后对话框带着结果重新显示。与“运行”不同，按钮不清空结果和图表，
    /// 适合逐步操作。自动测试时，在“运行”之后按测试输入 KBE_Actions（按钮文字，逗号分隔，如 "下一步,下一步"）依次调用。</summary>
    public static void ActionButton(string label, Action action)
    {
        if (string.IsNullOrEmpty(label) || action == null) throw new KbeException("ActionButton 需要按钮文字和要执行的方法");
        _actions.Add(new KeyValuePair<string, Action>(label, action));
    }

    /// <summary>在工具对话框（Kbe.ShowTool）中显示一个折线图：标题、横轴说明（如 "角度 (°)"）、纵轴说明（如 "距离 (mm)"）。
    /// 计算中用 Kbe.ChartPoint 添加数据点；每次点“运行”前清空，ActionButton 不清空（需要时调用 Kbe.ChartClear）。</summary>
    public static void Chart(string title, string xLabel, string yLabel)
    {
        _chart = new KbeChartData(title ?? "", xLabel ?? "", yLabel ?? "");
    }

    /// <summary>给图表的某条曲线（series，如 "最小距离"）添加一个点。测试时写日志 CHART series x y。</summary>
    public static void ChartPoint(string series, double x, double y)
    {
        string s = string.IsNullOrEmpty(series) ? "数据" : series;
        Log("CHART " + s + " " + x.ToString("0.####", CultureInfo.InvariantCulture) + " " + y.ToString("0.####", CultureInfo.InvariantCulture));
        if (_chart != null) _chart.Points.Add(new KbeChartPoint(s, x, y));
    }

    /// <summary>清空图表中的全部数据点。</summary>
    public static void ChartClear()
    {
        if (_chart != null) _chart.Points.Clear();
    }

    /// <summary>输入和结果在同一个对话框中：显示全部 Field / PickField 输入项和 OutputField 结果项，按钮“确定”“运行”“关闭”。
    /// 点“确定”：输入和上次成功运行时相同就直接关闭，否则先运行，成功后关闭（出错时对话框保留并显示错误）。
    /// 点“运行”执行 run（在主线程上，可以使用 CATIA），之后对话框带着结果重新显示在原位置，可以改输入再运行；
    /// Kbe.Message 和出错信息显示在对话框底部，不另外弹框。点“关闭”结束，返回是否运行过。
    /// 自动测试时不弹框：用测试给的输入运行一次（KBE_Cancel=1 时不运行，返回 false），出错照常报告。</summary>
    public static bool ShowTool(string title, Action run)
    {
        if (!_interactive)
        {
            string c;
            if (_args.TryGetValue("KBE_Cancel", out c) && (c.Trim() == "1" || c.Trim().ToLowerInvariant() == "true"))
            {
                Log("CANCELLED");
                return false;
            }
            CheckChoices();
            Log("FORM " + title);
            run();
            string names;
            if (_args.TryGetValue("KBE_Actions", out names))
            {
                foreach (string raw in names.Split(','))
                {
                    string name = raw.Trim();
                    if (name.Length == 0) continue;
                    KeyValuePair<string, Action> a = _actions.Find(delegate(KeyValuePair<string, Action> x) { return x.Key == name; });
                    if (a.Value == null) throw new KbeException("测试输入 KBE_Actions 中的按钮“" + name + "”不存在（代码中没有同名的 Kbe.ActionButton）");
                    Log("ACTION " + name);
                    a.Value();
                }
            }
            return true;
        }
        bool ran = false;
        string status = "";
        string lastRun = null;  // the inputs of the last run that succeeded: 确定 with the same inputs only closes
        while (true)
        {
            List<string> labels = new List<string>();
            foreach (KeyValuePair<string, Action> a in _actions) labels.Add(a.Key);
            Dictionary<string, string> values = NativeUi.ParameterForm(title, _fields, _args, Pick, _outputs, _shown, status, "运行", "关闭", labels, _chart, "确定");
            if (values == null)
            {
                Log(ran ? "FORM CLOSED" : "CANCELLED");
                return ran;
            }
            int action = -1;
            string pressed;
            if (values.TryGetValue(ActionKey, out pressed))
            {
                action = int.Parse(pressed, CultureInfo.InvariantCulture);
                values.Remove(ActionKey);
            }
            foreach (KeyValuePair<string, string> kv in values) _args[kv.Key] = kv.Value;
            bool confirm = action == ConfirmPressed;
            string inputs = InputsKey(values);
            if (confirm && inputs == lastRun)
            {
                Log("FORM OK");
                return true;
            }
            if (action < 0)
            {
                Log("FORM " + title);
                _shown.Clear();
                ChartClear();
            }
            else Log("ACTION " + _actions[action].Key);
            _status = new System.Text.StringBuilder();
            try
            {
                if (action < 0) run();
                else _actions[action].Value();
                ran = true;
                status = _status.Length > 0 ? _status.ToString() : "完成";
                if (action < 0) lastRun = inputs;
                if (confirm)
                {
                    Log("FORM OK");
                    return true;
                }
            }
            catch (Exception e)
            {
                Exception inner = e;
                while (inner is TargetInvocationException && inner.InnerException != null) inner = inner.InnerException;
                Log("ERROR step=[" + _step + "] " + inner.GetType().Name + ": " + inner.Message);
                LogTree(null, "出错");
                status = "出错：" + inner.Message;
            }
            finally
            {
                _status = null;
            }
        }
    }

    static string InputsKey(Dictionary<string, string> values)
    {
        var keys = new List<string>(values.Keys);
        keys.Sort(StringComparer.Ordinal);
        var b = new System.Text.StringBuilder();
        foreach (string k in keys) b.Append(k).Append('\u0001').Append(values[k]).Append('\u0002');
        return b.ToString();
    }

    // Selection.SelectElement2 in the active document: waits until the user picks one object (Esc cancels).
    static string PickInCatia(string filter, string prompt)
    {
        Busy.Pause();  // the designer works in CATIA now
        try
        {
            dynamic sel = ActiveDocument().Selection;
            sel.Clear();
            string status = sel.SelectElement2(new object[] { filter }, "请选择：" + prompt, false);
            string name = status == "Normal" && sel.Count > 0 ? Picked(sel.Item(1)) : null;
            Log("PICK " + filter + " " + status + (name != null ? " " + name : ""));
            sel.Clear();
            return name;
        }
        catch (Exception e)
        {
            Log("PICK " + filter + " failed: " + e.Message);
            NativeUi.MessageBox("在 CATIA 中选择失败：" + e.Message + "\r\n可以直接在对话框中输入名称。", 0x30);
            return null;
        }
        finally { Busy.Resume(); }
    }

    /// <summary>当前文档中用户已选对象的名称，按选择的先后顺序（第一个选的在最前）。
    /// 面 / 边的名称（Selection_RSur:...）可直接作引用传给 Kbe 函数。没有选择时返回空列表。</summary>
    public static System.Collections.Generic.List<string> SelectedNames()
    {
        var r = new System.Collections.Generic.List<string>();
        dynamic sel = ActiveDocument().Selection;
        for (int i = 1; i <= (int)sel.Count; i++) r.Add(Picked(sel.Item(i)));
        Log("SELECTED " + string.Join(" | ", r.ToArray()));
        return r;
    }

    /// <summary>已选对象各自所属的组件实例名（与 SelectedNames 顺序一致；不在装配中或读不到时为空字符串）。
    /// 在装配中建模时用 Kbe.ComponentPart(product, 实例名) 取这个组件的零件，在它里面使用选中的元素。</summary>
    public static System.Collections.Generic.List<string> SelectedComponents()
    {
        var r = new System.Collections.Generic.List<string>();
        dynamic sel = ActiveDocument().Selection;
        for (int i = 1; i <= (int)sel.Count; i++)
        {
            string c = "";
            try { c = Convert.ToString(sel.Item(i).LeafProduct.Name); } catch (Exception) { }
            r.Add(c);
        }
        return r;
    }

    /// <summary>让用户在 CATIA 中依次选择几个对象（每个提示选一个，顺序严格按 prompts），返回名称数组；
    /// 用户按 Esc 取消时返回 null。filter 为 CATIA 选择过滤类型（如 "Face"、"Edge"、"HybridShape"、"AnyObject"）。
    /// 自动测试时不选择，取测试输入 Pick1、Pick2……</summary>
    public static string[] PickInOrder(string filter, string[] prompts)
    {
        var names = new string[prompts.Length];
        for (int i = 0; i < prompts.Length; i++)
        {
            if (!_interactive)
            {
                string v;
                names[i] = _args.TryGetValue("Pick" + (i + 1), out v) ? v : null;
                continue;
            }
            names[i] = PickInCatia(string.IsNullOrEmpty(filter) ? "AnyObject" : filter, (i + 1) + "/" + prompts.Length + " " + prompts[i]);
            if (names[i] == null) return null;
        }
        Log("PICKED " + string.Join(" | ", names));
        return names;
    }

    public static double ToNumber(string text)
    {
        return double.Parse(text.Trim().Replace(',', '.'), NumberStyles.Float, CultureInfo.InvariantCulture);
    }

    internal static void Init(string logPath, string argText, bool interactive)
    {
        _logPath = logPath ?? "";
        _interactive = interactive;
        _args.Clear();
        _fields.Clear();
        _outputs.Clear();
        _shown.Clear();
        _actions.Clear();
        _pickedIn.Clear();
        _chart = null;
        foreach (string item in (argText ?? "").Split(';'))
        {
            int pos = item.IndexOf('=');
            if (pos > 0) _args[item.Substring(0, pos).Trim()] = item.Substring(pos + 1);
        }
    }
}

public static class KbeHost
{
    /// <summary>由生成的 Main 调用：初始化、运行工具、记录结果，返回进程退出码。</summary>
    public static int Run(string[] argv, Action body)
    {
        // 双击运行没有参数：弹出对话框。平台自动测试：日志路径 + 参数，不弹框。
        // 平台“手动运行”：日志路径 + 空参数 + --interactive，弹出对话框并写日志。
        int n = argv == null ? 0 : argv.Length;
        bool interactive = n == 0 || (n > 2 && argv[2] == "--interactive");
        Kbe.Init(n > 0 ? argv[0] : "", n > 1 ? argv[1] : "", interactive);
        Kbe.Log("START");
        IDisposable filter = RetryFilter.Register();
        IDisposable popups = CatiaPopups.Watch();  // designer 12-24: every CATIA popup (errors, licence) goes to the log
        try
        {
            object connect = Kbe.Catia;  // 先连接并自检：连不上是环境问题，不进入工具代码
            while (true)
            {
                try
                {
                    body();
                    Kbe.Log("END OK");
                    return 0;
                }
                catch (Exception e)
                {
                    Exception inner = e;
                    while (inner is TargetInvocationException && inner.InnerException != null) inner = inner.InnerException;
                    string msg = "ERROR step=[" + Kbe.CurrentStep + "] " + inner.GetType().Name + ": " + inner.Message;
                    CatiaPopups.LogNew();  // a popup shown with the error is logged before it
                    Kbe.Log(msg);
                    Kbe.LogTree(null, "出错");
                    if (!interactive) return 1;
                    if (!Kbe.FormAccepted) { NativeUi.MessageBox(msg, 0x10); return 1; }
                    // MB_YESNO | MB_ICONERROR: IDYES = 6
                    if (NativeUi.Ask(msg + "\n\n修改输入（或在 CATIA 中重新选择）后重试吗？", 0x14) != 6) return 1;
                    Kbe.Log("RETRY");
                    Kbe.ResetForRetry();
                }
            }
        }
        catch (Exception e)
        {
            Exception inner = e;
            while (inner is TargetInvocationException && inner.InnerException != null) inner = inner.InnerException;
            string msg = "ERROR step=[" + Kbe.CurrentStep + "] " + inner.GetType().Name + ": " + inner.Message;
            CatiaPopups.LogNew();
            Kbe.Log(msg);
            Kbe.LogTree(null, "出错");
            if (interactive) NativeUi.MessageBox(msg, 0x10);
            return 1;
        }
        finally
        {
            popups.Dispose();
            filter.Dispose();
        }
    }
}

// CATIA's own popups (error boxes, licence messages) read from the windows of the CATIA process (CNEXT.exe), not
// through COM (a modal box blocks COM calls), as catia-mcp does: a visible window of CNEXT that is owned by a CATIA
// window, or a standard dialog box (#32770) without owner, and shows text. Each one is logged once:
// "CATIA 弹窗 step=[...] 「title」 texts". Windows only; reading never breaks the program.
static class CatiaPopups
{
    delegate bool EnumProc(IntPtr hwnd, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr hwnd, uint cmd);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder name, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam, uint flags, uint ms, out IntPtr result);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint msg, IntPtr wParam, StringBuilder lParam, uint flags, uint ms, out IntPtr result);

    static readonly object _lock = new object();
    static readonly HashSet<string> _seen = new HashSet<string>();
    static readonly Dictionary<uint, bool> _catia = new Dictionary<uint, bool>();

    public static IDisposable Watch()
    {
        return new System.Threading.Timer(delegate(object state) { LogNew(); }, null, 500, 1000);
    }

    public static void LogNew()
    {
        if (Environment.OSVersion.Platform != PlatformID.Win32NT) return;
        try
        {
            lock (_lock)
            {
                foreach (string[] box in Read())
                {
                    string key = box[0] + "\u0001" + box[1] + "\u0001" + box[2];
                    if (!_seen.Add(key)) continue;
                    Kbe.Log("CATIA 弹窗 step=[" + Kbe.CurrentStep + "] 「" + box[1] + "」 " + box[2]);
                }
            }
        }
        catch (Exception) { }
    }

    // [hwnd, title, texts of the controls]
    static List<string[]> Read()
    {
        var found = new List<string[]>();
        EnumWindows(delegate(IntPtr hwnd, IntPtr l)
        {
            if (found.Count >= 10 || !IsWindowVisible(hwnd)) return true;
            uint pid;
            GetWindowThreadProcessId(hwnd, out pid);
            if (!IsCatia(pid)) return true;
            var cls = new StringBuilder(128);
            GetClassName(hwnd, cls, 128);
            bool dialog = cls.ToString() == "#32770";
            if (GetWindow(hwnd, 4) == IntPtr.Zero && !dialog) return true;  // GW_OWNER: the main window has none
            var parts = new List<string>();
            EnumChildWindows(hwnd, delegate(IntPtr h, IntPtr l2)
            {
                string t = IsWindowVisible(h) ? Text(h) : "";
                if (t.Length > 0 && !parts.Contains(t)) parts.Add(t);
                return true;
            }, IntPtr.Zero);
            if (parts.Count > 0 || dialog)  // a toolbar shows no text: skipped
            {
                string body = string.Join(" | ", parts.ToArray());
                if (body.Length > 600) body = body.Substring(0, 600);
                found.Add(new[] { hwnd.ToString(), Text(hwnd), body });
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }

    static bool IsCatia(uint pid)
    {
        bool yes;
        if (_catia.TryGetValue(pid, out yes)) return yes;
        try { yes = string.Equals(System.Diagnostics.Process.GetProcessById((int)pid).ProcessName, "CNEXT", StringComparison.OrdinalIgnoreCase); }
        catch (Exception) { yes = false; }
        _catia[pid] = yes;
        return yes;
    }

    // WM_GETTEXT is marshalled across processes; a hung window times out (SMTO_ABORTIFHUNG, 200 ms)
    static string Text(IntPtr hwnd)
    {
        IntPtr n;
        if (SendMessageTimeout(hwnd, 0x000E, IntPtr.Zero, IntPtr.Zero, 0x0002, 200, out n) == IntPtr.Zero) return "";
        int size = Math.Min(n.ToInt32(), 4000) + 1;
        if (size <= 1) return "";
        var buf = new StringBuilder(size);
        IntPtr got;
        SendMessageTimeout(hwnd, 0x000D, (IntPtr)size, buf, 0x0002, 200, out got);
        return buf.ToString().Trim();
    }
}

[ComImport, Guid("00000016-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IOleMessageFilter
{
    [PreserveSig] int HandleInComingCall(int callType, IntPtr caller, int tickCount, IntPtr interfaceInfo);
    [PreserveSig] int RetryRejectedCall(IntPtr callee, int tickCount, int rejectType);
    [PreserveSig] int MessagePending(IntPtr callee, int tickCount, int pendingType);
}

/// <summary>CATIA 忙（正在更新、刚打开文档）时拒绝调用（RPC_E_CALL_REJECTED）：60 秒内自动重试，而不是让工具报错。</summary>
internal sealed class RetryFilter : IOleMessageFilter, IDisposable
{
    [DllImport("ole32.dll")]
    static extern int CoRegisterMessageFilter(IOleMessageFilter newFilter, out IOleMessageFilter oldFilter);

    bool _registered;

    internal static IDisposable Register()
    {
        RetryFilter f = new RetryFilter();
        try
        {
            IOleMessageFilter old;
            if (Thread.CurrentThread.GetApartmentState() == ApartmentState.STA)
                f._registered = CoRegisterMessageFilter(f, out old) == 0;
        }
        catch (Exception) { }  // 非 Windows（开发机上的 Mono）没有 ole32
        return f;
    }

    public void Dispose()
    {
        if (!_registered) return;
        _registered = false;
        try { IOleMessageFilter old; CoRegisterMessageFilter(null, out old); } catch (Exception) { }
    }

    public int HandleInComingCall(int callType, IntPtr caller, int tickCount, IntPtr interfaceInfo) { return 0; }

    public int RetryRejectedCall(IntPtr callee, int tickCount, int rejectType)
    {
        return rejectType == 2 && tickCount < 60000 ? 200 : -1;  // SERVERCALL_RETRYLATER：200 ms 后重试
    }

    public int MessagePending(IntPtr callee, int tickCount, int pendingType) { return 2; }  // PENDINGMSG_WAITDEFPROCESS
}

// Look of the parameter / tool dialog: Windows visual styles, a crisp font on high-DPI screens, inputs and results
// in their own groups with aligned columns, buttons of one size.
internal static class Style
{
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    static bool _ready;
    internal static System.Drawing.Font Font;
    internal static readonly System.Drawing.Color Ok = System.Drawing.Color.FromArgb(0, 128, 60);
    internal static readonly System.Drawing.Color Error = System.Drawing.Color.FromArgb(192, 32, 32);
    internal static readonly System.Drawing.Color Accent = System.Drawing.Color.FromArgb(0, 95, 184);

    internal static void Init()
    {
        if (_ready) return;
        _ready = true;
        try { SetProcessDPIAware(); } catch (Exception) { }  // not on Windows (tests): ignore
        try { Application.EnableVisualStyles(); } catch (Exception) { }
        Font = System.Drawing.SystemFonts.MessageBoxFont;
        foreach (System.Drawing.FontFamily ff in System.Drawing.FontFamily.Families)
        {
            if (ff.Name == "Microsoft YaHei UI") { Font = new System.Drawing.Font(ff, 9f); break; }
        }
    }

    /// <summary>l: the base width of a dialog at 96 dpi. A dialog is l wide (wider only when its inputs need it) and at most
    /// l tall (the content scrolls); a chart takes a second column of l on the right, and the AI windows open beside it.</summary>
    internal const int Unit = 520;

    internal static int UnitPx(Control c)
    {
        using (System.Drawing.Graphics g = c.CreateGraphics()) return (int)Math.Round(Unit * g.DpiX / 96f);
    }

    /// <summary>Size the dialog: the left column (page above the buttons, the buttons wrapping within it) is l wide, the
    /// right column (right: a chart, or null) another l; never taller than l nor larger than the screen's working area.
    /// Placed where it was last time when that is still on screen, else centred.</summary>
    internal static void FitToScreen(Form f, Control page, Control buttons, Control left, Control right, System.Drawing.Point? last)
    {
        System.Drawing.Rectangle wa = Screen.FromPoint(last ?? Cursor.Position).WorkingArea;
        System.Drawing.Size chrome = f.Size - f.ClientSize;
        int unit = UnitPx(f), bar = SystemInformation.VerticalScrollBarWidth;
        int columns = right != null ? 2 : 1;
        System.Drawing.Size content = page.GetPreferredSize(System.Drawing.Size.Empty);
        int l = Math.Min(Math.Max(unit, content.Width + bar), (wa.Width - chrome.Width - f.Padding.Horizontal) / columns);
        foreach (Control c in buttons.Controls)  // rows of buttons wrap within the column
            if (c is FlowLayoutPanel) c.MaximumSize = new System.Drawing.Size(l - buttons.Padding.Horizontal, 0);
        int bh = buttons.GetPreferredSize(new System.Drawing.Size(l, 0)).Height;
        buttons.Height = bh;
        int h = content.Height + bh + buttons.Margin.Vertical;
        if (right != null)
        {
            left.Width = l;
            h = Math.Max(h, right.GetPreferredSize(System.Drawing.Size.Empty).Height);
        }
        int w = Math.Min(columns * l + f.Padding.Horizontal, wa.Width - chrome.Width);
        h = Math.Min(h + f.Padding.Vertical, Math.Min(unit + f.Padding.Vertical, wa.Height - chrome.Height));  // at most l tall
        f.ClientSize = new System.Drawing.Size(w, h);
        f.MinimumSize = new System.Drawing.Size(Math.Min(f.Width, 320), Math.Min(f.Height, bh + chrome.Height + f.Padding.Vertical + 80));
        System.Drawing.Point at = last ?? new System.Drawing.Point(wa.Left + (wa.Width - f.Width) / 2, wa.Top + (wa.Height - f.Height) / 2);
        at.X = Math.Max(wa.Left, Math.Min(at.X, wa.Right - f.Width));
        at.Y = Math.Max(wa.Top, Math.Min(at.Y, wa.Bottom - f.Height));
        f.Location = at;
    }

    internal static TableLayoutPanel Grid()
    {
        TableLayoutPanel g = new TableLayoutPanel();
        g.ColumnCount = 3;  // label | box | 选择…
        g.RowCount = 0;
        for (int i = 0; i < 3; i++) g.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        g.AutoSize = true;
        g.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        g.Padding = new Padding(4, 2, 4, 2);
        return g;
    }

    internal static TextBox Box(bool readOnly)
    {
        TextBox b = new TextBox();
        b.Width = 240;
        b.Margin = new Padding(0, 4, 0, 4);
        if (readOnly)
        {
            b.ReadOnly = true;
            b.TabStop = false;
            b.BackColor = System.Drawing.SystemColors.Window;
            b.Font = new System.Drawing.Font(Font, System.Drawing.FontStyle.Bold);
        }
        return b;
    }

    internal static Button Button(string text, int width)
    {
        Button b = new Button();
        b.Text = text;
        b.Size = new System.Drawing.Size(width, 28);
        b.Margin = new Padding(8, 3, 0, 3);
        b.UseVisualStyleBackColor = true;
        return b;
    }

    // up to 3 options: radio buttons in a row; more: a drop-down list. Adds the reader of the chosen text.
    internal static Control Choice(string[] options, string initial, List<Func<string>> readers)
    {
        string pick = Array.IndexOf(options, (initial ?? "").Trim()) >= 0 ? initial.Trim() : options[0];
        if (options.Length > 3)
        {
            ComboBox c = new ComboBox();
            c.DropDownStyle = ComboBoxStyle.DropDownList;
            c.Width = 240;
            c.Margin = new Padding(0, 4, 0, 4);
            c.Items.AddRange(options);
            c.SelectedItem = pick;
            readers.Add(delegate { return Convert.ToString(c.SelectedItem); });
            return c;
        }
        FlowLayoutPanel row = new FlowLayoutPanel();
        row.AutoSize = true;
        row.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        row.WrapContents = false;
        row.Margin = new Padding(0, 2, 0, 2);
        List<RadioButton> radios = new List<RadioButton>();
        foreach (string o in options)
        {
            RadioButton r = new RadioButton();
            r.Text = o;
            r.AutoSize = true;
            r.Margin = new Padding(0, 4, 14, 4);
            r.Checked = o == pick;
            radios.Add(r);
            row.Controls.Add(r);
        }
        readers.Add(delegate
        {
            foreach (RadioButton r in radios) if (r.Checked) return r.Text;
            return pick;
        });
        return row;
    }

    internal static void Row(TableLayoutPanel grid, string label, Control box, Control extra)
    {
        Label l = new Label();
        l.Text = label;
        l.AutoSize = true;
        l.Anchor = AnchorStyles.Left;
        l.Margin = new Padding(0, 4, 14, 4);
        int row = grid.RowCount;
        grid.RowCount = row + 1;
        grid.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        grid.Controls.Add(l, 0, row);
        grid.Controls.Add(box, 1, row);
        if (extra != null) grid.Controls.Add(extra, 2, row);
    }

    internal static GroupBox Group(string title, Control content, List<Control> lockable)
    {
        GroupBox g = new GroupBox();
        g.Text = title;
        g.AutoSize = true;
        g.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        g.Dock = DockStyle.Fill;
        g.Padding = new Padding(8, 6, 8, 8);
        g.Margin = new Padding(0, 4, 0, 6);
        content.Location = new System.Drawing.Point(8, 22);  // below the caption; no docking: AutoSize stays exact
        g.Controls.Add(content);
        if (lockable != null) lockable.Add(g);
        return g;
    }

    internal static Label Note(string text, System.Drawing.Color color)
    {
        Label l = new Label();
        l.Text = text;
        l.AutoSize = true;
        l.MaximumSize = new System.Drawing.Size(420, 0);
        l.ForeColor = color;
        l.Margin = new Padding(2, 6, 0, 0);
        return l;
    }
}

internal sealed class KbeChartPoint
{
    internal readonly string Series;
    internal readonly double X;
    internal readonly double Y;
    internal KbeChartPoint(string series, double x, double y) { Series = series; X = x; Y = y; }
}

internal sealed class KbeChartData
{
    internal readonly string Title;
    internal readonly string XLabel;
    internal readonly string YLabel;
    internal readonly List<KbeChartPoint> Points = new List<KbeChartPoint>();
    internal KbeChartData(string title, string xLabel, string yLabel) { Title = title; XLabel = xLabel; YLabel = yLabel; }
}

// Line chart drawn with GDI+ (no chart library needed): one polyline per series, axis ranges from the data.
internal sealed class ChartView : Control
{
    static readonly System.Drawing.Color[] Palette =
    {
        System.Drawing.Color.FromArgb(0, 95, 184), System.Drawing.Color.FromArgb(214, 96, 0),
        System.Drawing.Color.FromArgb(0, 140, 70), System.Drawing.Color.FromArgb(150, 60, 170),
    };
    readonly KbeChartData _data;

    internal ChartView(KbeChartData data)
    {
        _data = data;
        Size = new System.Drawing.Size(440, 240);
        BackColor = System.Drawing.SystemColors.Window;
        DoubleBuffered = true;
    }

    static string Num(double v) { return v.ToString("0.##", CultureInfo.InvariantCulture); }

    protected override void OnPaint(PaintEventArgs e)
    {
        System.Drawing.Graphics g = e.Graphics;
        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
        System.Drawing.Font font = Style.Font ?? Font;
        System.Drawing.Rectangle plot = new System.Drawing.Rectangle(52, 10, Width - 64, Height - 52);
        using (System.Drawing.Pen axis = new System.Drawing.Pen(System.Drawing.Color.Gray))
            g.DrawRectangle(axis, plot);
        if (_data.Points.Count == 0)
        {
            TextRenderer.DrawText(g, "暂无数据（点“运行”后显示）", font, plot, System.Drawing.Color.Gray,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            return;
        }
        double x0 = double.MaxValue, x1 = double.MinValue, y0 = double.MaxValue, y1 = double.MinValue;
        List<string> series = new List<string>();
        foreach (KbeChartPoint p in _data.Points)
        {
            x0 = Math.Min(x0, p.X); x1 = Math.Max(x1, p.X);
            y0 = Math.Min(y0, p.Y); y1 = Math.Max(y1, p.Y);
            if (!series.Contains(p.Series)) series.Add(p.Series);
        }
        if (x1 - x0 < 1e-9) { x0 -= 1; x1 += 1; }
        if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1; }
        double pad = (y1 - y0) * 0.08;
        y0 -= pad; y1 += pad;
        System.Drawing.Color text = System.Drawing.SystemColors.ControlText;
        using (System.Drawing.Pen grid = new System.Drawing.Pen(System.Drawing.Color.Gainsboro))
        {
            for (int i = 0; i <= 4; i++)
            {
                int y = plot.Bottom - i * plot.Height / 4;
                if (i > 0 && i < 4) g.DrawLine(grid, plot.Left, y, plot.Right, y);
                TextRenderer.DrawText(g, Num(y0 + (y1 - y0) * i / 4), font, new System.Drawing.Rectangle(0, y - 9, 48, 18), text,
                    TextFormatFlags.Right | TextFormatFlags.VerticalCenter);
            }
        }
        TextRenderer.DrawText(g, Num(x0), font, new System.Drawing.Point(plot.Left - 4, plot.Bottom + 3), text);
        string right = Num(x1);
        TextRenderer.DrawText(g, right, font, new System.Drawing.Point(plot.Right - TextRenderer.MeasureText(right, font).Width + 4, plot.Bottom + 3), text);
        TextRenderer.DrawText(g, _data.XLabel, font, new System.Drawing.Rectangle(plot.Left, plot.Bottom + 3, plot.Width, 18), text,
            TextFormatFlags.HorizontalCenter);
        string legend = _data.YLabel;
        for (int s = 0; s < series.Count; s++)
        {
            System.Drawing.Color c = Palette[s % Palette.Length];
            List<System.Drawing.PointF> pts = new List<System.Drawing.PointF>();
            foreach (KbeChartPoint p in _data.Points)
            {
                if (p.Series != series[s]) continue;
                pts.Add(new System.Drawing.PointF(
                    (float)(plot.Left + (p.X - x0) / (x1 - x0) * plot.Width),
                    (float)(plot.Bottom - (p.Y - y0) / (y1 - y0) * plot.Height)));
            }
            using (System.Drawing.Pen pen = new System.Drawing.Pen(c, 2f))
            using (System.Drawing.SolidBrush dot = new System.Drawing.SolidBrush(c))
            {
                if (pts.Count > 1) g.DrawLines(pen, pts.ToArray());
                foreach (System.Drawing.PointF pt in pts) g.FillEllipse(dot, pt.X - 2.5f, pt.Y - 2.5f, 5, 5);
            }
        }
        // legend: y-axis label, then one colour swatch per series
        int lx = plot.Left;
        int ly = Height - 20;
        if (legend.Length > 0)
        {
            TextRenderer.DrawText(g, legend + "：", font, new System.Drawing.Point(lx, ly), text);
            lx += TextRenderer.MeasureText(legend + "：", font).Width;
        }
        for (int s = 0; s < series.Count; s++)
        {
            using (System.Drawing.SolidBrush b = new System.Drawing.SolidBrush(Palette[s % Palette.Length]))
                g.FillRectangle(b, lx, ly + 5, 12, 8);
            TextRenderer.DrawText(g, series[s], font, new System.Drawing.Point(lx + 16, ly), text);
            lx += 16 + TextRenderer.MeasureText(series[s], font).Width + 12;
        }
    }
}

// While the program works after the designer pressed 运行 / 确定 / a step button: the dialog's picture stays where
// it was, greyed and in front, with 强制关闭 as the only action. Paused while another dialog or a CATIA selection
// needs the designer; gone when the program ends (background thread).
internal static class Busy
{
    static readonly object _lock = new object();
    static Form _win;
    static string _title;
    static System.Drawing.Rectangle _bounds;
    static System.Drawing.Bitmap _shot;
    static int _paused;

    // the dialog has just been accepted: show its picture until the next dialog
    internal static void Run(string title, System.Drawing.Rectangle bounds, System.Drawing.Bitmap shot)
    {
        lock (_lock) { _title = title; _bounds = bounds; _shot = shot; _paused = 0; }
        Show();
    }

    // the program goes on without its dialog picture (cancelled, or the last dialog closed)
    internal static void Stop()
    {
        lock (_lock) { _shot = null; _paused = 0; }
        Hide();
    }

    internal static void Pause()
    {
        lock (_lock) _paused++;
        Hide();
    }

    internal static void Resume()
    {
        lock (_lock) { if (_paused > 0) _paused--; }
        Show();
    }

    static void Hide()
    {
        Form w;
        lock (_lock) { w = _win; _win = null; }
        if (w == null) return;
        try { w.Invoke((MethodInvoker)delegate { w.Tag = "end"; w.Close(); }); } catch (Exception) { }
    }

    static void Show()
    {
        string title;
        System.Drawing.Rectangle bounds;
        System.Drawing.Bitmap shot;
        lock (_lock)
        {
            if (_win != null || _shot == null || _paused > 0 || !Kbe.Interactive) return;
            title = _title; bounds = _bounds; shot = _shot;
        }
        ManualResetEvent ready = new ManualResetEvent(false);
        Thread t = new Thread(delegate()
        {
            Form f = null;
            try
            {
                Style.Init();
                f = new Form();
                f.Text = title + "（运行中）";
                f.Font = Style.Font;
                f.FormBorderStyle = FormBorderStyle.FixedDialog;
                f.MaximizeBox = false;
                f.MinimizeBox = false;
                f.ShowIcon = false;
                f.ShowInTaskbar = false;
                f.StartPosition = FormStartPosition.Manual;
                // not always on top (designer request 12-22: it gets in the way of debugging); shown in front once
                f.Shown += delegate { f.Activate(); };
                f.Bounds = bounds;
                System.Drawing.Bitmap grey = new System.Drawing.Bitmap(shot.Width, shot.Height);
                using (System.Drawing.Graphics g = System.Drawing.Graphics.FromImage(grey))
                {
                    g.DrawImage(shot, 0, 0, shot.Width, shot.Height);
                    using (System.Drawing.SolidBrush veil = new System.Drawing.SolidBrush(System.Drawing.Color.FromArgb(150, System.Drawing.SystemColors.Control)))
                        g.FillRectangle(veil, 0, 0, shot.Width, shot.Height);
                }
                PictureBox pic = new PictureBox();
                pic.Dock = DockStyle.Fill;
                pic.Image = grey;
                pic.SizeMode = PictureBoxSizeMode.Normal;
                pic.Enabled = false;
                Panel bar = new Panel();
                bar.Dock = DockStyle.Bottom;
                bar.Height = (int)Math.Round(Style.UnitPx(f) * 52 / (double)Style.Unit);
                bar.Padding = new Padding(12, 8, 12, 8);
                bar.BackColor = System.Drawing.SystemColors.Control;
                Label text = new Label();
                text.Dock = DockStyle.Fill;
                text.TextAlign = System.Drawing.ContentAlignment.MiddleLeft;
                text.Text = "正在运行，请稍候（运行中不能操作）";
                Button kill = Style.Button("强制关闭", 96);
                kill.Dock = DockStyle.Right;
                bar.Controls.Add(text);
                bar.Controls.Add(kill);
                f.Controls.Add(pic);
                f.Controls.Add(bar);
                DateTime started = DateTime.Now;
                System.Windows.Forms.Timer tick = new System.Windows.Forms.Timer();
                tick.Interval = 1000;
                tick.Tick += delegate
                {
                    int sec = (int)(DateTime.Now - started).TotalSeconds;
                    string step = Kbe.CurrentStep;
                    text.Text = "正在运行" + (string.IsNullOrEmpty(step) ? "" : "：" + step) + "（" + sec + " 秒，运行中不能操作）";
                };
                kill.Click += delegate { ForceClose(f); };
                f.FormClosing += delegate(object sender, FormClosingEventArgs e)
                {
                    if (f.Tag as string == "end") return;
                    e.Cancel = true;  // the title-bar X asks the same as 强制关闭
                    ForceClose(f);
                };
                f.Shown += delegate { tick.Start(); ready.Set(); };
                f.FormClosed += delegate { tick.Stop(); };
                lock (_lock) _win = f;
                Application.Run(f);
            }
            catch (Exception) { }
            finally
            {
                lock (_lock) { if (_win == f) _win = null; }
                ready.Set();
            }
        });
        t.IsBackground = true;
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        ready.WaitOne(3000);
    }

    static void ForceClose(Form f)
    {
        string text = "强制关闭会立即结束这个工具。\r\n正在进行的 CATIA 操作可能只完成了一半，请检查模型（可以用 CATIA 的撤销）。\r\n\r\n确定强制关闭？";
        if (System.Windows.Forms.MessageBox.Show(f, text, "KBE", MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
        try { Kbe.Log("FORCE_CLOSE step=[" + Kbe.CurrentStep + "]"); } catch (Exception) { }
        System.Diagnostics.Process.GetCurrentProcess().Kill();
    }

    // the dialog's client area as it is on screen (taken while it is still shown)
    internal static System.Drawing.Bitmap Shot(Form f)
    {
        try
        {
            System.Drawing.Size size = f.ClientSize;
            if (size.Width <= 0 || size.Height <= 0) return null;
            System.Drawing.Bitmap b = new System.Drawing.Bitmap(size.Width, size.Height);
            using (System.Drawing.Graphics g = System.Drawing.Graphics.FromImage(b))
                g.CopyFromScreen(f.PointToScreen(System.Drawing.Point.Empty), System.Drawing.Point.Empty, size);
            return b;
        }
        catch (Exception) { return null; }
    }
}

internal static class NativeUi
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    internal static void MessageBox(string text, uint icon)
    {
        Busy.Pause();
        try { MessageBoxW(IntPtr.Zero, text, "KBE", icon); } catch (Exception) { Console.WriteLine(text); }
        finally { Busy.Resume(); }
    }

    // a message box with buttons (e.g. MB_YESNO): the button pressed (IDYES = 6, IDNO = 7); 0 when no box can be shown
    internal static int Ask(string text, uint type)
    {
        Busy.Pause();
        try { return MessageBoxW(IntPtr.Zero, text, "KBE", type); } catch (Exception) { Console.WriteLine(text); return 0; }
        finally { Busy.Resume(); }
    }

    // One dialog with every declared input (label + text box, prefilled), OK / Cancel. null = cancelled.
    // A pick field (4th element = selection filter) has a "选择" button: the dialog stays open with its inputs
    // disabled (it can still be moved) while the calling thread runs pick(field name) in CATIA; a non-null
    // result fills the box. Closing is refused while a pick runs.
    // Runs on its own STA thread: Windows Forms needs one, whatever the entry point is; CATIA calls stay on the caller.
    // Output fields (read-only, values from shown) and a status line make it a tool dialog; it reopens where it was.
    static System.Drawing.Point? _lastLocation;
    static System.Drawing.Rectangle? _lastBounds;  // the tool dialog: the AI windows open beside it (its right column)

    // l wide, at most l tall, to the right of the tool dialog (left of it when there is no room), else centred
    static void PlaceBeside(Form f)
    {
        System.Drawing.Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
        System.Drawing.Point at = new System.Drawing.Point(wa.Left + (wa.Width - f.Width) / 2, wa.Top + (wa.Height - f.Height) / 2);
        if (_lastBounds.HasValue)
        {
            System.Drawing.Rectangle b = _lastBounds.Value;
            wa = Screen.FromRectangle(b).WorkingArea;
            at = new System.Drawing.Point(b.Right + 8 + f.Width <= wa.Right ? b.Right + 8 : b.Left - 8 - f.Width, b.Top);
        }
        at.X = Math.Max(wa.Left, Math.Min(at.X, wa.Right - f.Width));
        at.Y = Math.Max(wa.Top, Math.Min(at.Y, wa.Bottom - f.Height));
        f.Location = at;
    }

    internal static Dictionary<string, string> ParameterForm(
        string title, List<string[]> fields, Dictionary<string, string> current, Func<string, string> pick,
        List<string[]> outputs, Dictionary<string, string> shown, string status, string okText, string cancelText,
        List<string> actions, KbeChartData chart, string confirmText = null)
    {
        Busy.Pause();  // this dialog is the designer's now
        System.Drawing.Bitmap shot = null;
        System.Drawing.Rectangle shotBounds = System.Drawing.Rectangle.Empty;
        int pressed = -1;
        Dictionary<string, string> result = null;
        Queue<KeyValuePair<string, TextBox>> requests = new Queue<KeyValuePair<string, TextBox>>();
        AutoResetEvent signal = new AutoResetEvent(false);
        bool closed = false;
        bool picking = false;
        TextBox watched = null;  // the pick box that has the focus: CATIA's selection is copied into it
        string watchedField = null, lastSeen = null;
        bool polling = false;
        Form form = null;
        List<Control> inputs = null;
        Label hint = null;
        Thread t = new Thread(delegate()
        {
            Style.Init();
            using (Form f = new Form())
            {
                f.Text = string.IsNullOrEmpty(title) ? "KBE" : title;
                f.Font = Style.Font;
                // resizable: a dialog taller than the screen scrolls, and the buttons stay at the bottom
                f.FormBorderStyle = FormBorderStyle.Sizable;
                f.MaximizeBox = false;
                f.MinimizeBox = false;
                f.ShowIcon = false;
                f.StartPosition = FormStartPosition.Manual;
                // in front when it opens (CATIA has the focus), but not always on top: the designer can switch to CATIA
                f.TopMost = true;
                f.Shown += delegate { f.TopMost = false; f.Activate(); };
                f.AutoScaleMode = AutoScaleMode.Dpi;
                f.Padding = new Padding(14, 10, 14, 12);
                // page: [输入参数] [计算结果] [status / pick hint] [buttons], one column
                TableLayoutPanel page = new TableLayoutPanel();
                page.ColumnCount = 1;
                page.AutoSize = true;
                page.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                page.Location = new System.Drawing.Point(0, 0);
                List<Control> lockable = new List<Control>();
                inputs = lockable;
                List<Func<string>> readers = new List<Func<string>>();
                TableLayoutPanel grid = Style.Grid();
                foreach (string[] fd in fields)
                {
                    string v;
                    string initial = current.TryGetValue(fd[0], out v) ? v : fd[2];
                    if (fd.Length >= 5)
                    {
                        Style.Row(grid, fd[1], Style.Choice(Kbe.SplitOptions(fd[4]), initial, readers), null);
                        continue;
                    }
                    TextBox b = Style.Box(false);
                    b.Text = initial;
                    readers.Add(delegate { return b.Text; });
                    Control extra = null;
                    if (fd.Length == 4)
                    {
                        Button choose = Style.Button("选择…", 72);
                        string fieldName = fd[0];
                        string fieldLabel = fd[1];
                        bool multi = fd[3] == Kbe.MultiPick;
                        TextBox target = b;
                        b.Enter += delegate { watched = target; watchedField = fieldName; lastSeen = null; };
                        b.Leave += delegate { if (watched == target) watched = null; };
                        choose.Click += delegate
                        {
                            picking = true;
                            foreach (Control c in lockable) c.Enabled = false;
                            hint.Text = "读取 CATIA 中已选的对象：" + fieldLabel
                                + (multi ? "" : "（没有已选对象时请在 CATIA 中选择一个，Esc 取消）");
                            hint.Visible = true;
                            lock (requests) requests.Enqueue(new KeyValuePair<string, TextBox>(fieldName, target));
                            signal.Set();
                        };
                        extra = choose;
                    }
                    Style.Row(grid, fd[1], b, extra);
                }
                if (fields.Count > 0) page.Controls.Add(Style.Group(outputs != null ? "输入参数" : "参数", grid, lockable));
                if (outputs != null && outputs.Count > 0)
                {
                    TableLayoutPanel results = Style.Grid();
                    foreach (string[] od in outputs)
                    {
                        TextBox b = Style.Box(true);
                        string v;
                        b.Text = shown != null && shown.TryGetValue(od[0], out v) ? v : "";
                        Style.Row(results, od[1], b, null);
                    }
                    page.Controls.Add(Style.Group("计算结果", results, null));
                }
                Control right = null;  // the chart, in a second column of l
                if (outputs != null && chart != null)
                {
                    ChartView view = new ChartView(chart);
                    view.Size = new System.Drawing.Size(Style.Unit - 40, 300);
                    right = Style.Group(chart.Title.Length > 0 ? chart.Title : "图表", view, null);
                }
                if (outputs != null && !string.IsNullOrEmpty(status))
                {
                    Label st = Style.Note(status, status.StartsWith("出错") ? Style.Error : Style.Ok);
                    page.Controls.Add(st);
                }
                hint = Style.Note("", Style.Accent);
                hint.Visible = false;
                page.Controls.Add(hint);
                // buttons: the tool's own buttons in their declared order, wrapping within the left column; below them
                // OK / cancel on the right
                TableLayoutPanel buttons = new TableLayoutPanel();
                buttons.ColumnCount = 1;
                buttons.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
                buttons.Dock = DockStyle.Bottom;
                buttons.Margin = new Padding(0, 12, 0, 0);
                buttons.Padding = new Padding(0, 8, 0, 0);
                FlowLayoutPanel steps = new FlowLayoutPanel();
                steps.WrapContents = true;
                steps.AutoSize = true;
                steps.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                steps.Margin = new Padding(0);
                FlowLayoutPanel main = new FlowLayoutPanel();
                main.FlowDirection = FlowDirection.RightToLeft;
                main.AutoSize = true;
                main.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                main.Anchor = AnchorStyles.Right;
                main.Margin = new Padding(0);
                Button cancel = Style.Button(cancelText, 88);
                cancel.DialogResult = DialogResult.Cancel;
                Button ok = Style.Button(okText, 88);
                ok.DialogResult = DialogResult.OK;
                main.Controls.Add(cancel);
                main.Controls.Add(ok);
                if (confirmText != null)  // designer 12-24: 确定 runs (if needed) and closes, as in CATIA
                {
                    Button confirm = Style.Button(confirmText, 88);
                    confirm.Click += delegate
                    {
                        pressed = Kbe.ConfirmPressed;
                        form.DialogResult = DialogResult.OK;
                    };
                    main.Controls.Add(confirm);
                }
                if (actions != null && actions.Count > 0) buttons.Controls.Add(steps);
                buttons.Controls.Add(main);
                if (actions != null)
                {
                    for (int i = 0; i < actions.Count; i++)
                    {
                        Button extra = Style.Button(actions[i], Math.Max(88, TextRenderer.MeasureText(actions[i], Style.Font).Width + 24));
                        int index = i;
                        extra.Click += delegate
                        {
                            pressed = index;
                            form.DialogResult = DialogResult.OK;
                        };
                        steps.Controls.Add(extra);
                    }
                }
                lockable.Add(buttons);
                Panel scroll = new Panel();
                scroll.AutoScroll = true;
                scroll.Dock = DockStyle.Fill;
                scroll.Controls.Add(page);
                Panel left = new Panel();  // inputs, results, status and the buttons
                left.Dock = right != null ? DockStyle.Left : DockStyle.Fill;
                left.Controls.Add(scroll);  // docked after the buttons: it fills what they leave
                left.Controls.Add(buttons);
                if (right != null)
                {
                    Panel side = new Panel();
                    side.AutoScroll = true;
                    side.Dock = DockStyle.Fill;
                    side.Padding = new Padding(12, 0, 0, 0);
                    right.Dock = DockStyle.None;
                    right.Location = new System.Drawing.Point(12, 0);
                    side.Controls.Add(right);
                    f.Controls.Add(side);  // fills what the left column leaves
                }
                f.Controls.Add(left);
                f.AcceptButton = ok;
                f.CancelButton = cancel;
                f.Load += delegate { Style.FitToScreen(f, page, buttons, left, right, outputs != null ? _lastLocation : null); };
                form = f;
                f.FormClosing += delegate(object sender, FormClosingEventArgs e)
                {
                    if (picking) { e.Cancel = true; return; }
                    if (f.DialogResult == DialogResult.OK) { shot = Busy.Shot(f); shotBounds = f.Bounds; }  // shown while it runs
                };
                System.Windows.Forms.Timer watch = new System.Windows.Forms.Timer();
                watch.Interval = 700;
                watch.Tick += delegate
                {
                    if (watched == null || picking || polling) return;
                    polling = true;
                    lock (requests) requests.Enqueue(new KeyValuePair<string, TextBox>(Kbe.PollPrefix + watchedField, watched));
                    signal.Set();
                };
                f.Shown += delegate { watch.Start(); };
                f.FormClosed += delegate { watch.Stop(); };
                DialogResult answer = f.ShowDialog();
                if (outputs != null) { _lastLocation = f.Location; _lastBounds = f.Bounds; }
                if (answer == DialogResult.OK)
                {
                    result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    for (int i = 0; i < fields.Count; i++) result[fields[i][0]] = readers[i]();
                    if (pressed != -1) result[Kbe.ActionKey] = pressed.ToString(CultureInfo.InvariantCulture);
                }
            }
            closed = true;
            signal.Set();
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        // Pick requests are served here, on the calling thread, while the dialog stays on screen.
        while (true)
        {
            signal.WaitOne();
            while (true)
            {
                KeyValuePair<string, TextBox> request;
                lock (requests)
                {
                    if (requests.Count == 0) break;
                    request = requests.Dequeue();
                }
                string value = null;
                if (request.Key.StartsWith(Kbe.PollPrefix, StringComparison.Ordinal))
                {
                    try { value = pick(request.Key); }
                    catch (Exception) { value = ""; }
                    TextBox polled = request.Value;
                    form.BeginInvoke((MethodInvoker)delegate
                    {
                        polling = false;
                        if (watched != polled) return;
                        // a new selection is copied in; the selection already there when the box got the focus
                        // only fills an empty box
                        bool first = lastSeen == null;
                        if (value.Length > 0 && value != lastSeen && (!first || polled.Text.Length == 0)) polled.Text = value;
                        lastSeen = value;
                    });
                    continue;
                }
                try { value = pick(request.Key); }
                finally
                {
                    TextBox box = request.Value;
                    form.BeginInvoke((MethodInvoker)delegate
                    {
                        if (value != null) box.Text = value;
                        hint.Visible = false;
                        foreach (Control c in inputs) c.Enabled = true;
                        picking = false;
                        form.Activate();
                    });
                }
            }
            if (closed) break;
        }
        t.Join();
        if (result != null && shot != null) Busy.Run(title ?? "KBE", shotBounds, shot);
        else Busy.Stop();
        return result;
    }

    // The AI's answer (or planned model change) for the designer to confirm. editable: the answer box can be changed.
    // withNote: a change the designer may refuse with an opinion; returns "" for "执行", "\u0001" + opinion for a
    // refusal with one, null for a plain refusal. Otherwise returns the (edited) answer, null when cancelled.
    internal static string AiDialog(string title, string intro, string answer, bool editable, byte[] image,
        string okText, string cancelText, bool withNote)
    {
        Busy.Pause();
        try { return AiDialogCore(title, intro, answer, editable, image, okText, cancelText, withNote); }
        finally { Busy.Resume(); }
    }

    static string AiDialogCore(string title, string intro, string answer, bool editable, byte[] image,
        string okText, string cancelText, bool withNote)
    {
        string result = null;
        Thread t = new Thread(delegate()
        {
            Style.Init();
            using (Form f = new Form())
            {
                f.Text = title;
                f.Font = Style.Font;
                f.FormBorderStyle = FormBorderStyle.Sizable;
                f.MaximizeBox = false;
                f.MinimizeBox = false;
                f.ShowIcon = false;
                f.StartPosition = FormStartPosition.Manual;
                f.TopMost = true;
                f.Shown += delegate { f.TopMost = false; f.Activate(); };
                f.AutoScaleMode = AutoScaleMode.Dpi;
                f.Padding = new Padding(14, 10, 14, 12);
                TableLayoutPanel page = new TableLayoutPanel();
                page.ColumnCount = 1;
                page.AutoSize = true;
                page.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                Label q = Style.Note(intro, System.Drawing.SystemColors.ControlText);
                q.MaximumSize = new System.Drawing.Size(Style.Unit - 40, 0);
                page.Controls.Add(q);
                if (image != null)
                {
                    try
                    {
                        PictureBox pic = new PictureBox();
                        pic.Image = System.Drawing.Image.FromStream(new MemoryStream(image));
                        pic.SizeMode = PictureBoxSizeMode.Zoom;
                        pic.Size = new System.Drawing.Size(Style.Unit - 40, 260);
                        pic.Margin = new Padding(0, 6, 0, 0);
                        page.Controls.Add(pic);
                    }
                    catch (Exception) { }
                }
                TextBox box = null;
                if (!withNote || editable)
                {
                    Label cap = Style.Note(withNote ? "不同意时写下意见（AI 会按意见调整；不写则停止）：" : "AI 的回答（第一行是结论，可以修改）：",
                        System.Drawing.SystemColors.GrayText);
                    page.Controls.Add(cap);
                    box = new TextBox();
                    box.Multiline = true;
                    box.ScrollBars = ScrollBars.Vertical;
                    box.Size = new System.Drawing.Size(Style.Unit - 40, withNote ? 60 : 140);
                    box.Margin = new Padding(0, 4, 0, 0);
                    box.Text = (answer ?? "").Replace("\r\n", "\n").Replace("\n", "\r\n");
                    page.Controls.Add(box);
                }
                FlowLayoutPanel buttons = new FlowLayoutPanel();
                buttons.FlowDirection = FlowDirection.RightToLeft;
                buttons.Dock = DockStyle.Bottom;
                buttons.AutoSize = true;
                buttons.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                buttons.Margin = new Padding(0, 10, 0, 0);
                Button cancel = Style.Button(cancelText, 88);
                cancel.DialogResult = DialogResult.Cancel;
                Button ok = Style.Button(okText, 88);
                ok.DialogResult = DialogResult.OK;
                buttons.Controls.Add(cancel);
                buttons.Controls.Add(ok);
                Panel scroll = new Panel();
                scroll.AutoScroll = true;
                scroll.Dock = DockStyle.Fill;
                scroll.Controls.Add(page);
                f.Controls.Add(scroll);
                f.Controls.Add(buttons);
                f.AcceptButton = withNote ? ok : null;  // a multi-line answer box needs Enter
                f.CancelButton = cancel;
                f.Load += delegate { Style.FitToScreen(f, page, buttons, null, null, null); PlaceBeside(f); };
                DialogResult r = f.ShowDialog();
                if (withNote)
                {
                    string note = box == null ? "" : box.Text.Trim();
                    result = r == DialogResult.OK ? "" : (note.Length > 0 ? "\u0001" + note : null);
                }
                else if (r == DialogResult.OK) result = box.Text.Replace("\r\n", "\n");
            }
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        t.Join();
        return result;
    }

    // Kbe.Agent as a conversation: the designer talks with the AI, approves or refuses each model change, sends new
    // instructions at any time and takes the conclusion. post(path, json) returns { status, text } (see Kbe.AiPost).
    // Returns the conclusion, or null when the designer ends the conversation without taking one.
    internal static string AgentChat(string goal, Func<string, string, string[]> post, Action<string> log)
    {
        Busy.Pause();
        try { return AgentChatCore(goal, post, log); }
        finally { Busy.Resume(); }
    }

    static string AgentChatCore(string goal, Func<string, string, string[]> post, Action<string> log)
    {
        string result = null;
        Thread t = new Thread(delegate()
        {
            Style.Init();
            using (Form f = new Form())
            {
                f.Text = "与 AI 对话（AI 通过 catia-mcp 操作当前 CATIA）";
                f.Font = Style.Font;
                f.FormBorderStyle = FormBorderStyle.Sizable;
                f.MinimizeBox = true;
                f.ShowIcon = false;
                f.StartPosition = FormStartPosition.Manual;
                f.AutoScaleMode = AutoScaleMode.Dpi;
                f.Padding = new Padding(10);
                f.ClientSize = new System.Drawing.Size(Style.Unit, Style.Unit);
                f.MinimumSize = new System.Drawing.Size(460, 360);
                f.Shown += delegate { f.Activate(); };

                TextBox history = new TextBox();
                history.Multiline = true;
                history.ReadOnly = true;
                history.ScrollBars = ScrollBars.Vertical;
                history.Dock = DockStyle.Fill;
                history.BackColor = System.Drawing.SystemColors.Window;

                Label state = Style.Note("", System.Drawing.SystemColors.GrayText);
                state.Dock = DockStyle.Top;
                state.AutoSize = false;
                state.Height = 24;

                TextBox input = new TextBox();
                input.Multiline = true;
                input.ScrollBars = ScrollBars.Vertical;
                input.Dock = DockStyle.Fill;

                Button send = Style.Button("发送", 88);
                Button run = Style.Button("执行这一步", 110);
                Button take = Style.Button("采用结论", 100);
                Button end = Style.Button("结束", 80);
                FlowLayoutPanel buttons = new FlowLayoutPanel();
                buttons.FlowDirection = FlowDirection.RightToLeft;
                buttons.Dock = DockStyle.Bottom;
                buttons.AutoSize = true;
                buttons.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                buttons.Controls.Add(end);
                buttons.Controls.Add(take);
                buttons.Controls.Add(run);
                buttons.Controls.Add(send);
                f.Load += delegate
                {
                    int l = Style.UnitPx(f);
                    f.ClientSize = new System.Drawing.Size(l, l);  // l x l: the right column beside the tool dialog
                    PlaceBeside(f);
                };

                Panel bottom = new Panel();
                bottom.Dock = DockStyle.Bottom;
                bottom.Height = 120;
                bottom.Padding = new Padding(0, 6, 0, 0);
                bottom.Controls.Add(input);
                bottom.Controls.Add(buttons);
                f.Controls.Add(history);
                f.Controls.Add(state);
                f.Controls.Add(bottom);

                string status = "";  // PENDING / DONE / "" while the AI is working
                string answer = null;
                bool busy = false;
                Action refresh = delegate
                {
                    run.Enabled = !busy && status == "PENDING";
                    take.Enabled = !busy && status == "DONE";
                    send.Enabled = !busy;
                    state.Text = busy ? "AI 处理中……（可以先看 CATIA，不要关闭本窗口）"
                        : status == "PENDING" ? "AI 准备修改模型：点“执行这一步”，或在下面写意见后点“发送”让 AI 调整"
                        : status == "DONE" ? "AI 已给出结论：点“采用结论”返回程序，或继续提问 / 提要求"
                        : "出错了：可以发送新的要求重试，或点“结束”";
                };
                Action<string, string> say = delegate(string who, string text)
                {
                    string line = who + "：" + (text ?? "").Replace("\r\n", "\n").Replace("\n", "\r\n");
                    history.AppendText((history.TextLength > 0 ? "\r\n\r\n" : "") + line);
                };
                Action<string, string> call = null;
                call = delegate(string path, string json)
                {
                    busy = true;
                    refresh();
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        string[] r;
                        try { r = post(path, json); }
                        catch (Exception ex) { r = new string[] { "ERROR", ex.Message }; }
                        f.BeginInvoke((MethodInvoker)delegate
                        {
                            busy = false;
                            status = r[0];
                            log("AI " + r[0] + " " + r[1]);
                            if (r[0] == "PENDING") say("AI（待确认的修改）", r[1]);
                            else if (r[0] == "DONE") { answer = r[1]; say("AI", r[1]); }
                            else if (r[0] == "CANCELLED") say("系统", r[1]);
                            else say("系统（出错）", r[1]);
                            refresh();
                        });
                    });
                };
                send.Click += delegate
                {
                    string text = input.Text.Trim();
                    if (text.Length == 0) return;
                    input.Text = "";
                    say("我", text);
                    log("AI USER " + text);
                    if (status == "PENDING")  // a different instruction instead of the planned step
                        call("agent/confirm", "{\"approve\":false,\"note\":" + Kbe.Json(text) + "}");
                    else
                        call("agent/message", "{\"text\":" + Kbe.Json(text) + "}");
                };
                run.Click += delegate
                {
                    say("我", "同意执行");
                    log("AI STEP CONFIRMED");
                    call("agent/confirm", "{\"approve\":true,\"note\":\"\"}");
                };
                take.Click += delegate
                {
                    result = answer;
                    log("AI ACCEPTED");
                    f.Close();
                };
                end.Click += delegate { f.Close(); };
                f.FormClosing += delegate(object sender, FormClosingEventArgs e)
                {
                    if (busy && result == null)
                    {
                        if (System.Windows.Forms.MessageBox.Show(f, "AI 还在处理，确定结束对话？", "KBE", MessageBoxButtons.YesNo) != DialogResult.Yes)
                        {
                            e.Cancel = true;
                            return;
                        }
                    }
                    if (result == null && status == "PENDING")
                    {
                        try { post("agent/confirm", "{\"approve\":false,\"note\":\"\"}"); }
                        catch (Exception) { }
                    }
                    if (result == null) log("AI CANCELLED by the designer");
                };
                say("程序", goal);
                f.Load += delegate { call("agent", null); };
                f.ShowDialog();
            }
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        t.Join();
        return result;
    }

    // Microsoft.VisualBasic.Interaction.InputBox via reflection: no compile-time reference needed.
    internal static string InputBox(string prompt, string defaultValue)
    {
        Busy.Pause();
        try
        {
            Type t = Type.GetType("Microsoft.VisualBasic.Interaction, Microsoft.VisualBasic, Version=10.0.0.0, Culture=neutral, PublicKeyToken=b03f5f7f11d50a3a");
            if (t != null)
            {
                object r = t.GetMethod("InputBox").Invoke(null, new object[] { prompt, "KBE", defaultValue, -1, -1 });
                return Convert.ToString(r);
            }
        }
        catch (Exception) { }
        finally { Busy.Resume(); }
        return defaultValue;
    }
}

// ===================== AI during the run: Kbe.Ask / Kbe.Look / Kbe.Agent =====================
// The platform starts the program with KBE_RUN_TOKEN and KBE_SERVER (only for this run). Every answer of the AI is
// shown to the designer first (it can be edited or refused); in automatic tests it is taken as is and logged.
public static partial class Kbe
{
    /// <summary>向大模型提问：程序代码无法判断的事（例如从测量数据判断零件类型、选一个标准尺寸）。
    /// context 是程序收集的数据（测量值、名称等），可为 ""。回答的第一行是结论。
    /// 回答先显示给设计师确认（可修改）；返回采用的文字，设计师取消时返回 null。</summary>
    public static string Ask(string question, string context)
    {
        string[] r = AiPost("ask", "{\"question\":" + Json(question) + ",\"context\":" + Json(context) + "}");
        if (r[0] != "OK") throw new KbeException("AI 提问失败：" + r[1]);
        return AiConfirm("AI 回答", question, r[1], null);
    }

    /// <summary>截取 CATIA 当前视图交给视觉模型，问一个看图才能回答的问题。回答先给设计师确认（可修改）；
    /// 返回采用的文字，设计师取消时返回 null。</summary>
    public static string Look(string question)
    {
        string file = Path.Combine(Path.GetTempPath(), "kbe_look_" + Guid.NewGuid().ToString("N") + ".jpg");
        try
        {
            Catia.ActiveWindow.ActiveViewer.CaptureToFile(5, file);  // 5 = catCaptureFormatJPEG
            byte[] image = File.ReadAllBytes(file);
            string body = "{\"question\":" + Json(question) + ",\"image_b64\":\"" + Convert.ToBase64String(image) + "\",\"mime\":\"image/jpeg\"}";
            string[] r = AiPost("look", body);
            if (r[0] != "OK") throw new KbeException("AI 看图失败：" + r[1]);
            return AiConfirm("AI 看图回答", question, r[1], image);
        }
        finally
        {
            try { File.Delete(file); } catch (Exception) { }
        }
    }

    /// <summary>把一项程序做不到的工作交给 AI：AI 通过 catia-mcp 查询并操作同一个 CATIA。
    /// 运行时打开对话窗口：设计师可以随时和 AI 对话、提要求；AI 每一步修改模型前都等设计师点“执行这一步”
    /// （或写意见让 AI 调整）；AI 给出结论后设计师点“采用结论”返回。
    /// 返回结论文字（第一行是可直接使用的结果），设计师结束对话时返回 null。</summary>
    public static string Agent(string goal, string context)
    {
        string start = "{\"goal\":" + Json(goal) + ",\"context\":" + Json(context) + "}";
        Log("AI Q " + OneLine(goal));
        if (_interactive)
            return NativeUi.AgentChat(goal, delegate(string path, string json) { return AiPost(path, json ?? start); },
                delegate(string line) { Log(OneLine(line)); });
        string[] r = AiPost("agent", start);  // automatic test: every step approved, the conclusion taken as is
        while (true)
        {
            if (r[0] == "PENDING")
            {
                string note;
                bool approve = AiStep(r[1], out note);
                r = AiPost("agent/confirm", "{\"approve\":" + (approve ? "true" : "false") + ",\"note\":" + Json(note) + "}");
            }
            else if (r[0] == "DONE") return AiConfirm("AI 完成", goal, r[1], null);
            else if (r[0] == "CANCELLED")
            {
                Log("AI CANCELLED " + r[1]);
                return null;
            }
            else throw new KbeException("AI 操作失败：" + r[1]);
        }
    }

    static string AiConfirm(string title, string question, string answer, byte[] image)
    {
        Log("AI Q " + OneLine(question));
        Log("AI A " + OneLine(answer));
        if (!_interactive) return answer;  // automatic test: taken as is
        string taken = NativeUi.AiDialog(title + "（请确认，可修改）", question, answer, true, image, "采用", "取消", false);
        Log(taken == null ? "AI REFUSED" : (taken == answer ? "AI ACCEPTED" : "AI EDITED " + OneLine(taken)));
        return taken;
    }

    static bool AiStep(string plan, out string note)
    {
        Log("AI STEP " + OneLine(plan));
        note = "";
        if (!_interactive) return true;
        string answer = NativeUi.AiDialog("AI 准备修改模型（请确认）", plan,
            "", true, null, "执行", "不同意", true);
        if (answer == null) { Log("AI STEP REFUSED"); return false; }
        if (answer.StartsWith("\u0001"))  // refused with an opinion: the AI adjusts
        {
            note = answer.Substring(1);
            Log("AI STEP REFUSED " + OneLine(note));
            return false;
        }
        Log("AI STEP CONFIRMED");
        return true;
    }

    static string OneLine(string s)
    {
        s = s ?? "";
        s = s.Replace("\r", " ").Replace("\n", " / ");
        return s.Length > 500 ? s.Substring(0, 500) + "…" : s;
    }

    internal static string Json(string s)
    {
        StringBuilder b = new StringBuilder("\"");
        foreach (char c in s ?? "")
        {
            if (c == '"' || c == '\\') b.Append('\\').Append(c);
            else if (c == '\n') b.Append("\\n");
            else if (c == '\r') b.Append("\\r");
            else if (c == '\t') b.Append("\\t");
            else if (c < ' ') b.Append("\\u").Append(((int)c).ToString("x4"));
            else b.Append(c);
        }
        return b.Append('"').ToString();
    }

    // POST to the platform with this run's token; returns { status, text } (status: first line of the answer).
    static string[] AiPost(string path, string json)
    {
        string token = Environment.GetEnvironmentVariable("KBE_RUN_TOKEN");
        string server = Environment.GetEnvironmentVariable("KBE_SERVER");
        if (string.IsNullOrEmpty(token) || string.IsNullOrEmpty(server))
            throw new KbeException("AI 功能只能在平台启动的运行中使用（测试、手动运行或工具库中的“运行”）：没有运行令牌");
        string step = _step;
        Step("AI：" + path);
        System.Net.HttpWebRequest req = (System.Net.HttpWebRequest)System.Net.WebRequest.Create(server.TrimEnd('/') + "/api/runtime/" + path);
        req.Method = "POST";
        req.Proxy = null;  // the platform is reached directly, like the bridge does (no system proxy)
        req.Timeout = 900000;  // an agent round may take minutes
        req.ReadWriteTimeout = 900000;
        req.ContentType = "application/json; charset=utf-8";
        req.Headers["X-KBE-Run"] = token;
        byte[] data = Encoding.UTF8.GetBytes(json);
        string text;
        try
        {
            using (Stream s = req.GetRequestStream()) s.Write(data, 0, data.Length);
            using (System.Net.WebResponse resp = req.GetResponse())
            using (StreamReader rd = new StreamReader(resp.GetResponseStream(), Encoding.UTF8)) text = rd.ReadToEnd();
        }
        catch (System.Net.WebException e)
        {
            string detail = e.Message;
            if (e.Response != null)
            {
                try
                {
                    using (StreamReader rd = new StreamReader(e.Response.GetResponseStream(), Encoding.UTF8)) detail = rd.ReadToEnd();
                }
                catch (Exception) { }
            }
            throw new KbeException("连接平台的 AI 服务失败（" + server + "）：" + detail);
        }
        _step = step;
        int nl = text.IndexOf('\n');
        return nl < 0 ? new string[] { text.Trim(), "" } : new string[] { text.Substring(0, nl).Trim(), text.Substring(nl + 1).TrimEnd() };
    }
}
