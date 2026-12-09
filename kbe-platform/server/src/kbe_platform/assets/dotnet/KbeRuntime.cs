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

    public static void Log(object message)
    {
        if (_logPath.Length == 0) return;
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

    /// <summary>Self-check written into the program: one log line CHECK OK / CHECK FAIL; never stops the program.</summary>
    public static bool Check(string name, bool ok, string detail)
    {
        Log("CHECK " + (ok ? "OK " : "FAIL ") + name + ": " + (detail ?? ""));
        return ok;
    }

    public static void Message(string message)
    {
        Log("MESSAGE " + message);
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

    /// <summary>声明参数对话框中一个“在 CATIA 中选择”的输入项：文本框旁有“选择”按钮，点击后对话框保持显示（输入项暂时变灰），
    /// 用户在 CATIA 中点选一个对象（filter 为 CATIA 选择过滤类型，如 "Product"、"HybridShape"、"Face"），
    /// 对象名称（产品为实例名，如 "Part2.1"）自动填入。之后用 Arg 读取名称。自动测试时取测试给的值。</summary>
    public static void PickField(string name, string label, string filter)
    {
        _fields.Add(new string[] { name, label ?? name, "", string.IsNullOrEmpty(filter) ? "AnyObject" : filter });
    }

    /// <summary>显示参数对话框：确定返回 true（之后用 Arg 读取各项），取消返回 false（工具应直接返回，不修改模型）。
    /// 自动测试时不弹框：输入取测试给的值；测试输入 KBE_Cancel=1 时按“取消”处理。</summary>
    public static bool ShowForm(string title)
    {
        bool ok;
        if (_interactive)
        {
            Dictionary<string, string> values = NativeUi.ParameterForm(title, _fields, _args, Pick, null, null, "", "确定", "取消");
            ok = values != null;
            if (ok) foreach (KeyValuePair<string, string> kv in values) _args[kv.Key] = kv.Value;
        }
        else
        {
            string c;
            ok = !(_args.TryGetValue("KBE_Cancel", out c) && (c.Trim() == "1" || c.Trim().ToLowerInvariant() == "true"));
        }
        Log(ok ? "FORM " + title : "CANCELLED");
        return ok;
    }

    // “选择”: runs on the main thread (the one that holds CATIA) while the dialog stays open; null = nothing picked
    static string Pick(string field)
    {
        string[] fd = _fields.Find(delegate(string[] x) { return x[0] == field; });
        return PickInCatia(fd[3], fd[1]);
    }

    /// <summary>声明工具对话框中的一个结果项（名称、说明）：只读显示，计算中 Kbe.Result(同名, 值) 的值显示在这里。</summary>
    public static void OutputField(string name, string label)
    {
        _outputs.Add(new string[] { name, label ?? name });
    }

    /// <summary>输入和结果在同一个对话框中：显示全部 Field / PickField 输入项和 OutputField 结果项，按钮“运行”“关闭”。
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
            Log("FORM " + title);
            run();
            return true;
        }
        bool ran = false;
        string status = "";
        while (true)
        {
            Dictionary<string, string> values = NativeUi.ParameterForm(title, _fields, _args, Pick, _outputs, _shown, status, "运行", "关闭");
            if (values == null)
            {
                Log(ran ? "FORM CLOSED" : "CANCELLED");
                return ran;
            }
            foreach (KeyValuePair<string, string> kv in values) _args[kv.Key] = kv.Value;
            Log("FORM " + title);
            _shown.Clear();
            _status = new System.Text.StringBuilder();
            try
            {
                run();
                ran = true;
                status = _status.Length > 0 ? _status.ToString() : "完成";
            }
            catch (Exception e)
            {
                Exception inner = e;
                while (inner is TargetInvocationException && inner.InnerException != null) inner = inner.InnerException;
                Log("ERROR step=[" + _step + "] " + inner.GetType().Name + ": " + inner.Message);
                status = "出错：" + inner.Message;
            }
            finally
            {
                _status = null;
            }
        }
    }

    // Selection.SelectElement2 in the active document: waits until the user picks one object (Esc cancels).
    static string PickInCatia(string filter, string prompt)
    {
        try
        {
            dynamic sel = ActiveDocument().Selection;
            sel.Clear();
            string status = sel.SelectElement2(new object[] { filter }, "请选择：" + prompt, false);
            string name = status == "Normal" && sel.Count > 0 ? Convert.ToString(sel.Item(1).Value.Name) : null;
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
        try
        {
            object connect = Kbe.Catia;  // 先连接并自检：连不上是环境问题，不进入工具代码
            body();
            Kbe.Log("END OK");
            return 0;
        }
        catch (Exception e)
        {
            Exception inner = e;
            while (inner is TargetInvocationException && inner.InnerException != null) inner = inner.InnerException;
            string msg = "ERROR step=[" + Kbe.CurrentStep + "] " + inner.GetType().Name + ": " + inner.Message;
            Kbe.Log(msg);
            if (interactive) NativeUi.MessageBox(msg, 0x10);
            return 1;
        }
        finally
        {
            filter.Dispose();
        }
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

    internal static void Row(TableLayoutPanel grid, string label, TextBox box, Control extra)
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

internal static class NativeUi
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    internal static void MessageBox(string text, uint icon)
    {
        try { MessageBoxW(IntPtr.Zero, text, "KBE", icon); } catch (Exception) { Console.WriteLine(text); }
    }

    // One dialog with every declared input (label + text box, prefilled), OK / Cancel. null = cancelled.
    // A pick field (4th element = selection filter) has a "选择" button: the dialog stays open with its inputs
    // disabled (it can still be moved) while the calling thread runs pick(field name) in CATIA; a non-null
    // result fills the box. Closing is refused while a pick runs.
    // Runs on its own STA thread: Windows Forms needs one, whatever the entry point is; CATIA calls stay on the caller.
    // Output fields (read-only, values from shown) and a status line make it a tool dialog; it reopens where it was.
    static System.Drawing.Point? _lastLocation;

    internal static Dictionary<string, string> ParameterForm(
        string title, List<string[]> fields, Dictionary<string, string> current, Func<string, string> pick,
        List<string[]> outputs, Dictionary<string, string> shown, string status, string okText, string cancelText)
    {
        Dictionary<string, string> result = null;
        Queue<KeyValuePair<string, TextBox>> requests = new Queue<KeyValuePair<string, TextBox>>();
        AutoResetEvent signal = new AutoResetEvent(false);
        bool closed = false;
        bool picking = false;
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
                f.FormBorderStyle = FormBorderStyle.FixedDialog;
                f.MaximizeBox = false;
                f.MinimizeBox = false;
                f.ShowIcon = false;
                f.StartPosition = FormStartPosition.CenterScreen;
                if (outputs != null && _lastLocation.HasValue)
                {
                    f.StartPosition = FormStartPosition.Manual;
                    f.Location = _lastLocation.Value;
                }
                f.TopMost = true;
                f.AutoScaleMode = AutoScaleMode.Dpi;
                f.Padding = new Padding(14, 10, 14, 12);
                // page: [输入参数] [计算结果] [status / pick hint] [buttons], one column
                TableLayoutPanel page = new TableLayoutPanel();
                page.ColumnCount = 1;
                page.AutoSize = true;
                page.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                page.Dock = DockStyle.Fill;
                List<Control> lockable = new List<Control>();
                inputs = lockable;
                List<TextBox> boxes = new List<TextBox>();
                TableLayoutPanel grid = Style.Grid();
                foreach (string[] fd in fields)
                {
                    TextBox b = Style.Box(false);
                    string v;
                    b.Text = current.TryGetValue(fd[0], out v) ? v : fd[2];
                    boxes.Add(b);
                    Control extra = null;
                    if (fd.Length >= 4)
                    {
                        Button choose = Style.Button("选择…", 72);
                        string fieldName = fd[0];
                        string fieldLabel = fd[1];
                        TextBox target = b;
                        choose.Click += delegate
                        {
                            picking = true;
                            foreach (Control c in lockable) c.Enabled = false;
                            hint.Text = "请在 CATIA 中选择：" + fieldLabel + "（Esc 取消）";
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
                if (outputs != null && !string.IsNullOrEmpty(status))
                {
                    Label st = Style.Note(status, status.StartsWith("出错") ? Style.Error : Style.Ok);
                    page.Controls.Add(st);
                }
                hint = Style.Note("", Style.Accent);
                hint.Visible = false;
                page.Controls.Add(hint);
                FlowLayoutPanel buttons = new FlowLayoutPanel();
                buttons.FlowDirection = FlowDirection.RightToLeft;
                buttons.AutoSize = true;
                buttons.Dock = DockStyle.Fill;
                buttons.Margin = new Padding(0, 12, 0, 0);
                Button cancel = Style.Button(cancelText, 88);
                cancel.DialogResult = DialogResult.Cancel;
                Button ok = Style.Button(okText, 88);
                ok.DialogResult = DialogResult.OK;
                buttons.Controls.Add(cancel);
                buttons.Controls.Add(ok);
                lockable.Add(buttons);
                page.Controls.Add(buttons);
                f.Controls.Add(page);
                f.AcceptButton = ok;
                f.CancelButton = cancel;
                f.AutoSize = true;
                f.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                form = f;
                f.FormClosing += delegate(object sender, FormClosingEventArgs e) { if (picking) e.Cancel = true; };
                DialogResult answer = f.ShowDialog();
                if (outputs != null) _lastLocation = f.Location;
                if (answer == DialogResult.OK)
                {
                    result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    for (int i = 0; i < fields.Count; i++) result[fields[i][0]] = boxes[i].Text;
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
        return result;
    }

    // Microsoft.VisualBasic.Interaction.InputBox via reflection: no compile-time reference needed.
    internal static string InputBox(string prompt, string defaultValue)
    {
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
        return defaultValue;
    }
}
