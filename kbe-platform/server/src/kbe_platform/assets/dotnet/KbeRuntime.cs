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

    public static double ToNumber(string text)
    {
        return double.Parse(text.Trim().Replace(',', '.'), NumberStyles.Float, CultureInfo.InvariantCulture);
    }

    internal static void Init(string logPath, string argText, bool interactive)
    {
        _logPath = logPath ?? "";
        _interactive = interactive;
        _args.Clear();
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
