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

public static partial class Kbe
{
    static string _logPath = "";
    static string _step = "(start)";
    static bool _interactive;
    static object _catia;
    static readonly Dictionary<string, string> _args = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    static readonly List<string[]> _fields = new List<string[]>();

    /// <summary>运行中的 CATIA.Application（后期绑定）。</summary>
    public static dynamic Catia
    {
        get
        {
            if (_catia == null)
            {
                try { _catia = Marshal.GetActiveObject("CATIA.Application"); }
                catch (COMException e)
                {
                    throw new KbeException(
                        "无法连接正在运行的 CATIA（COM 0x" + e.ErrorCode.ToString("X8") + "：" + e.Message + "）。"
                        + "请先启动 CATIA；若已启动，检查程序与 CATIA 的权限级别是否一致（程序文件所在目录不能带 Medium/Low 完整性标签）");
                }
            }
            return _catia;
        }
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
    }

    public static void Message(string message)
    {
        Log("MESSAGE " + message);
        if (_interactive) NativeUi.MessageBox(message, 0x40);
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

    /// <summary>显示参数对话框：确定返回 true（之后用 Arg 读取各项），取消返回 false（工具应直接返回，不修改模型）。
    /// 自动测试时不弹框：输入取测试给的值；测试输入 KBE_Cancel=1 时按“取消”处理。</summary>
    public static bool ShowForm(string title)
    {
        bool ok;
        if (_interactive)
        {
            Dictionary<string, string> values = NativeUi.ParameterForm(title, _fields, _args);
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
        bool interactive = argv == null || argv.Length == 0;
        Kbe.Init(interactive ? "" : argv[0], argv != null && argv.Length > 1 ? argv[1] : "", interactive);
        Kbe.Log("START");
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
            Kbe.Log(msg);
            if (interactive) NativeUi.MessageBox(msg, 0x10);
            return 1;
        }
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
    // Runs on its own STA thread: Windows Forms needs one, whatever the entry point is.
    internal static Dictionary<string, string> ParameterForm(string title, List<string[]> fields, Dictionary<string, string> current)
    {
        Dictionary<string, string> result = null;
        Thread t = new Thread(delegate()
        {
            using (Form f = new Form())
            {
                f.Text = string.IsNullOrEmpty(title) ? "KBE" : title;
                f.FormBorderStyle = FormBorderStyle.FixedDialog;
                f.MaximizeBox = false;
                f.MinimizeBox = false;
                f.StartPosition = FormStartPosition.CenterScreen;
                f.TopMost = true;
                f.AutoScaleMode = AutoScaleMode.Font;
                TableLayoutPanel grid = new TableLayoutPanel();
                grid.ColumnCount = 2;
                grid.AutoSize = true;
                grid.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                grid.Padding = new Padding(12);
                grid.Dock = DockStyle.Fill;
                List<TextBox> boxes = new List<TextBox>();
                foreach (string[] fd in fields)
                {
                    Label l = new Label();
                    l.Text = fd[1];
                    l.AutoSize = true;
                    l.Anchor = AnchorStyles.Left;
                    l.Margin = new Padding(0, 6, 12, 6);
                    TextBox b = new TextBox();
                    string v;
                    b.Text = current.TryGetValue(fd[0], out v) ? v : fd[2];
                    b.Width = 220;
                    b.Margin = new Padding(0, 3, 0, 3);
                    grid.Controls.Add(l);
                    grid.Controls.Add(b);
                    boxes.Add(b);
                }
                FlowLayoutPanel buttons = new FlowLayoutPanel();
                buttons.FlowDirection = FlowDirection.RightToLeft;
                buttons.AutoSize = true;
                buttons.Dock = DockStyle.Fill;
                buttons.Margin = new Padding(0, 10, 0, 0);
                Button cancel = new Button();
                cancel.Text = "取消";
                cancel.DialogResult = DialogResult.Cancel;
                Button ok = new Button();
                ok.Text = "确定";
                ok.DialogResult = DialogResult.OK;
                buttons.Controls.Add(cancel);
                buttons.Controls.Add(ok);
                grid.Controls.Add(buttons);
                grid.SetColumnSpan(buttons, 2);
                f.Controls.Add(grid);
                f.AcceptButton = ok;
                f.CancelButton = cancel;
                f.AutoSize = true;
                f.AutoSizeMode = AutoSizeMode.GrowAndShrink;
                if (f.ShowDialog() == DialogResult.OK)
                {
                    result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    for (int i = 0; i < fields.Count; i++) result[fields[i][0]] = boxes[i].Text;
                }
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
