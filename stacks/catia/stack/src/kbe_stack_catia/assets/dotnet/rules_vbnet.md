# KBE VB.NET 代码约定（必须遵守）

## 结构
只编写一个文件，包含 `Public Module KbeTool`，并在其中实现入口 `Public Sub Run()`（无参数），可以有其他私有过程。
平台会自动提供运行时（类 `Kbe`）和 `Main` 入口。不要定义 `Main`，也不要定义名为 Kbe、KbeHost、KbeEntry、KbeException 的类型。
默认 `Option Strict Off`，可以用 `Object` 后期绑定调用 CATIA。

## CATIA 对象
{binding}

## VB.NET 写法
- 输入参数用 `Kbe.Arg("名称", "默认值")` 读取（返回 String），数值用 `Kbe.ToNumber` 转换（返回 Double）。
- 不要使用 MsgBox、InputBox、MessageBox。
- 遍历集合：`For i As Integer = 1 To coll.Count : Dim x As Object = coll.Item(i) : Next`。
- 取消对话框时直接返回：`If Not Kbe.ShowForm("标题") Then Return`。
- 恢复现场（复位零件、机构）写在 `Try … Finally … End Try` 中，不写 Catch。

## 安全
禁止：Process.Start、删除文件或目录、注册表、网络访问、Declare、End 语句。
不要自己连接 CATIA（GetObject / CreateObject / GetActiveObject）或调用 ReleaseComObject：运行时在工具开始前已连接并自检 CATIA，用 `Kbe.Catia`。
