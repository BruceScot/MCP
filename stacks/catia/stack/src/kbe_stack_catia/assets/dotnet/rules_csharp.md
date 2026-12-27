# KBE C# 代码约定（必须遵守）

## 结构
只编写一个文件，包含 `public static class KbeTool`，并在其中实现入口 `public static void Run()`（无参数），可以有其他私有静态方法。
平台会自动提供运行时（静态类 `Kbe`）和 `Main` 入口。不要定义 `Main`，也不要定义名为 Kbe、KbeHost、KbeEntry、KbeException 的类。
可以在文件开头写 `using System;` 等常用命名空间。

## 语言版本
{csharp_version}

## CATIA 对象
{binding}

## C# 写法
- 输入参数用 `Kbe.Arg("名称", "默认值")` 读取（返回 string），数值用 `Kbe.ToNumber` 转换（返回 double，赋给 int 时要显式转换 `(int)`）。
- 不要使用 MessageBox、Console.ReadLine。
- 遍历集合：`for (int i = 1; i <= coll.Count; i++) { dynamic x = coll.Item(i); }`。
- 取消对话框时直接返回：`if (!Kbe.ShowForm("标题")) return;`。
- 恢复现场（复位零件、机构）写在 `try { … } finally { … }` 中，不写 catch。

## 安全
禁止：Process.Start、删除文件或目录、注册表、网络访问、DllImport、Environment.Exit。
不要自己连接 CATIA（GetActiveObject / CreateObject）或调用 ReleaseComObject：运行时在工具开始前已连接并自检 CATIA，用 `Kbe.Catia`。
