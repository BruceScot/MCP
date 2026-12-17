// KBE 程序加载器（平台提供，请勿修改）：在用户电脑上由 KBE Bridge 编译一次，之后所有 C# / VB.NET 工具都由它启动。
// 平台在服务器上编译好工具，运行时把程序集从标准输入交给加载器，加载器只在内存中加载运行，不写磁盘。
// 标准输入：[4 字节长度][Kbe.Runtime.dll][4 字节长度][KbeTool.exe]（长度为小端 Int32）；命令行参数原样交给工具。
using System;
using System.IO;
using System.Reflection;

public static class KbeLoader
{
    [STAThread]
    public static int Main(string[] args)
    {
        Stream input = Console.OpenStandardInput();
        byte[] runtimeBytes = Next(input);
        byte[] toolBytes = Next(input);
        Assembly runtime = Assembly.Load(runtimeBytes);
        string runtimeName = runtime.GetName().Name;
        AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e)
        {
            return new AssemblyName(e.Name).Name == runtimeName ? runtime : null;
        };
        Assembly tool = Assembly.Load(toolBytes);
        MethodInfo main = tool.EntryPoint;
        if (main == null)
        {
            Console.Error.WriteLine("KbeLoader: the program has no entry point");
            return 2;
        }
        object result;
        try
        {
            result = main.Invoke(null, main.GetParameters().Length == 0 ? null : new object[] { args });
        }
        catch (TargetInvocationException e)
        {
            Console.Error.WriteLine(e.InnerException != null ? e.InnerException.ToString() : e.ToString());
            return 1;
        }
        return result is int ? (int)result : 0;
    }

    static byte[] Next(Stream s)
    {
        int length = BitConverter.ToInt32(Exactly(s, 4), 0);
        return Exactly(s, length);
    }

    static byte[] Exactly(Stream s, int length)
    {
        byte[] buffer = new byte[length];
        int done = 0;
        while (done < length)
        {
            int n = s.Read(buffer, done, length - done);
            if (n <= 0) throw new EndOfStreamException("KbeLoader: the program was not sent completely");
            done += n;
        }
        return buffer;
    }
}
