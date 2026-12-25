# KBE 代码约定（平台生成的 VBA / CATScript 必须遵守）

## 结构
只实现 `Sub KBEMain()`（无参数）以及你自己的辅助 Sub/Function。平台会自动在代码前面插入运行时和函数库，并提供 `CATMain`（交互运行）和 `KBE_TestMain`（自动测试）两个入口。不要定义 CATMain、KBE_TestMain、KBE_Run，也不要重复定义任何 KBE_ 开头的函数。
所有可执行语句都必须写在过程内部。代码同时兼容 VBA 和 CATScript：可以使用 `Dim x As Type`，但不要使用 VBA 独有的类模块、UserForm 或 Declare。

## 输入、输出与日志
- 输入参数用 `KBE_Arg("名称", "默认值")` 读取（返回字符串），数值用 `KBE_ToNumber` 转换。不要使用 InputBox。
- 宏不能做多项输入的对话框：需求要求“对话框中输入全部参数”时仍用 KBE_Arg（交互运行时逐个弹出输入框），并在代码开头的注释中说明；需要真正的参数对话框请改用 C# 或 VB.NET。
- 每个业务步骤开始时调用 `KBE_Step "步骤说明"`。出错时，平台会报告是哪一步失败的。
- 关键结果用 `KBE_Result "键", 值` 输出，供自动测试校验。
- 提示信息用 `KBE_Message`，不要使用 MsgBox，否则会阻塞自动测试。
- 前置条件不满足时用 `KBE_Fail "原因"` 主动报错。

## CATIA 编程要点
- 对象赋值必须用 `Set`。
- 几何元素作为输入时，通常先用 `part.CreateReferenceFromObject(obj)` 转成 Reference。
- 线框/曲面元素创建后要 `geoSet.AppendHybridShape elem`，然后执行 `part.Update`（或 KBE_Update）。
- 长度单位为 mm，角度单位为度。
- 集合索引从 1 开始：`For i = 1 To coll.Count`。
- 循环结束只写 `Next`，**不要写成 `Next i`**：CATIA 的脚本引擎不接受，整个宏会编译失败（报 Unknown macro function）。
- 不确定某个 API 是否存在时，只使用知识库中给出的接口和成员，**不要编造 API**。

## 安全
禁止使用以下内容：Shell、Kill、RmDir、SendKeys、Stop、End 语句、WScript.Shell、HTTP 请求、删除文件或目录。
避免使用 `On Error Resume Next`；确实需要时，只在局部使用并立刻检查 `Err.Number`。

## 组合步骤与几何（多次测试总结，适用于所有需求）
- 草图不能直接投影到曲面：先转成空间曲线（草图 → 空间曲线），再投影（任务 51、64）。
- 投影前确认目标曲面在投影方向上覆盖被投影的元素（文字框投影到后盖曲面，不是投影到翻边支撑那样只在边上的窄带）；已经在曲面上的曲线不要再投影，投影到它不在上面的面结果为空（任务 72、74）。
- 前一步建出的元素直接用返回的对象传给下一步，不要按名称去模型里找（例如截断平面用函数返回值）；名称可能被改、重复或带后缀（任务 64、75）。
