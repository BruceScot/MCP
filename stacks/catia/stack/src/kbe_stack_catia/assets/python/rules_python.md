# KBE Python 程序约定（必须遵守）

## 结构
只编写一个模块，定义入口函数 `def run():`（无参数），可以有其他辅助函数。
平台会自动加上运行时（类 `Kbe`）和启动代码：不要写 `if __name__ == "__main__":`，不要定义名为 Kbe、KbeHost、KbeError 的类。
语法按 Python 3.8：不要用 match 语句、`X | Y` 类型写法等新语法。

## 可以导入的模块
只允许 `math`、`re`、`json`、`time`、`datetime`、`collections`、`itertools`、`functools`。
不要导入 win32com / pythoncom / os / sys / subprocess / socket，不要用 open、eval、exec。

## CATIA 对象
运行时用 pywin32 后期绑定连接 CATIA：用 `Kbe.catia()` 取 CATIA.Application，不要自己 GetActiveObject / Dispatch。
CATIA 成员名必须与知识库中的 API 完全一致（区分大小写，PascalCase），**不要编造 API**。
- 集合索引从 1 开始：`for i in range(1, coll.Count + 1): x = coll.Item(i)`。
- 只读属性直接读：`part.HybridBodies`；无参数的方法要加括号：`part.Update()`、`hb.AppendHybridShape(p)`。
- 需要 CATIA 填写数组参数的方法（`GetCoordinates`、`GetComponents`、`GetPointsOnCurve` 等）用 `Kbe.array_call(obj, "方法名", 个数)`，不要自己传列表。
- 几何元素作为输入时，通常先 `part.CreateReferenceFromObject(obj)` 转成 Reference。
- 线框 / 曲面元素创建后 `geoset.AppendHybridShape(elem)`，最后 `Kbe.update(part)`。
- 活动文档用 `Kbe.active_part()`（零件）或 `Kbe.active_product()`（产品 / 装配）。
- 长度单位 mm，角度单位 度。

## 输入、输出与日志
- 输入参数用 `Kbe.arg("名称", "默认值")` 读取（返回 str），数值用 `Kbe.to_number`（返回 float，需要整数时 `int(...)`）。
- 需求要求“对话框中输入参数、确定执行、取消退出”时：每个输入 `Kbe.field("名称", "说明", "默认值")`，再 `if not Kbe.show_form("标题"): return`，之后用 `Kbe.arg` 读取。不要在 show_form 之前调用 `Kbe.arg`，不要自己写 tkinter 窗口。
- 每个业务步骤开始时 `Kbe.step("步骤说明")`；关键结果 `Kbe.result("键", 值)`；提示 `Kbe.message`；主动报错 `Kbe.fail("原因")`。不要用 print / input。
- 不要捕获并吞掉异常：异常交给运行时记录（`try/finally` 恢复模型状态可以）。

## 组合步骤与几何（多次测试总结，适用于所有需求）
- 草图不能直接投影到曲面：先转成空间曲线（草图 → 空间曲线（直线逐段 `AddNewLinePtPt` 后接合）），再投影（任务 51、64）。
- 投影前确认目标曲面在投影方向上覆盖被投影的元素（文字框投影到后盖曲面，不是投影到翻边支撑那样只在边上的窄带）；已经在曲面上的曲线不要再投影，投影到它不在上面的面结果为空（任务 72、74）。
- 前一步建出的元素直接用返回的对象传给下一步，不要按名称去模型里找（例如截断平面用函数返回值）；名称可能被改、重复或带后缀（任务 64、75）。
