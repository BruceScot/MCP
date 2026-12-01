# M0 现场验证清单（在真实的 CATIA V5R34 上完成）

平台代码已经在模拟 CATIA 上跑通了全流程。下面这些事项只有在真实环境中才能确认。请依次验证，并把结果记在每一项后面。

## 1. catia-mcp 基础

- [ ] 按照 `catia-mcp/docs/R34_VALIDATION.md` 完成 R34 验收（`catia_status`、`catia_diagnose`、建模、测量）。
- [ ] `CATIA_MCP_SAFETY=macro` 时，`python -m catia_mcp --list-tools` 的输出中包含 `catia_run_macro`。

## 2. 宏执行（最关键）

在 `CATIA_MCP_WORKDIR` 中放一个最小的宏 `t.CATScript`：

```vb
Sub KBE_TestMain(logPath, argText)
    Dim fso, f
    Set fso = CreateObject("Scripting.FileSystemObject")
    Set f = fso.OpenTextFile(logPath, 8, True, -1)
    f.WriteLine "START 中文 " & argText
    f.Close
End Sub
```

- [ ] 用 `catia_run_macro`（path=`t.CATScript`，function=`KBE_TestMain`，args=`["{log}", "a=1"]`，log_path=`t.log`）运行，返回 `ok: true`，`log` 中显示的中文正确。
- [ ] **文件编码**：分别把宏保存为 ANSI(GBK)、UTF-8 带 BOM、UTF-16 三种编码，确认 CATIA 能正确执行哪几种，以及代码中的中文字符串是否正常。然后据此设置 `KBE_MACRO_ENCODING`（默认值 `ansi`）。
- [ ] **错误语义**：在 `KBEMain` 中故意写一个运行时错误（例如访问 `Nothing` 的属性），确认运行时的 `On Error Resume Next` 能捕获，并且日志中出现 `ERROR step=[...]`，而 CATIA 没有弹出对话框。
- [ ] 宏中调用了 `MsgBox` 时，`catia_run_macro` 会一直阻塞到超时（这也是静态检查禁止 MsgBox 的原因）。确认超时后 catia-mcp 能恢复。
- [ ] `.catvba` 路线：手工创建一个 catvba 工程，用 `library_type="vba_project"` 运行，确认可行。再评估能否通过 VBE 对象模型把 `.bas` 文件自动导入 `.catvba`（需要打开“信任对 VBA 工程对象模型的访问”）。

## 3. 类型库导出

- [ ] 在装有 CATIA 的电脑上安装平台服务端包和 pywin32，运行：
  `kbe-admin export-typelib --catia "C:\Program Files\Dassault Systemes\B34\win_b64" --out api_v5r34.json`
- [ ] 检查导出结果：接口数量应在千级别；`Part.HybridShapeFactory` 的返回类型、`HybridShapeFactory.AddNewPointCoord` 的参数名、可选参数标记都正确；属性的只读标记正确。
- [ ] 在平台“知识库 → 导入 API”中上传这个文件，确认统计显示“R34 类型库（完整）”。
- [ ] 用几段真实的历史 KBE 代码调用 `/api/tasks/check`，评估误报率。误报的规则要调整，或补充 `BUILTIN_MEMBERS`。

## 4. Bridge

- [ ] 在设计师电脑上（普通用户权限）安装 Bridge，并能连接服务器（经过公司代理或防火墙）。
- [ ] `consent = "ask"` 时能弹出确认框，并且显示在 CATIA 窗口之上。
- [ ] CATIA 关闭或崩溃后，Bridge 能自动重启 catia-mcp；之后重新打开 CATIA，任务可以恢复。
- [ ] 断网重连后，处于 `waiting_node` 状态的任务能自动继续执行。

## 5. 模型

- [ ] 公司模型支持 `response_format: json_schema`，否则把档案改为 `guided_json` 或 `json_object`。
- [ ] 公司模型支持 `tools`（function calling），否则设计助手不可用（主流程不受影响）。
- [ ] Embedding 模型的维度与 `KBE_EMBED_DIM` 一致。Rerank 接口的格式为 `POST /rerank {model, query, documents}`。
- [ ] 用 `eval/run_eval.py` 跑 3 到 5 个真实需求，记录通过率、修复轮数和 token 消耗，作为基线。
