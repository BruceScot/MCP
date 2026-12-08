' ===================== KBE Runtime (由平台自动插入，请勿修改) =====================
' 入口：
'   CATMain()                      交互运行（用户在 CATIA 中执行宏）
'   KBE_TestMain(logPath, argText) 平台自动测试（SystemService.ExecuteScript 调用）
' 生成代码只需实现 Sub KBEMain()，并使用 KBE_Step / KBE_Log / KBE_Arg / KBE_Result / KBE_Fail。
Dim KBE_LogPath
Dim KBE_ArgText
Dim KBE_Interactive
Dim KBE_StepName

Sub CATMain()
    KBE_LogPath = ""
    KBE_ArgText = ""
    KBE_Interactive = True
    KBE_Run
End Sub

Sub KBE_TestMain(logPath, argText)
    KBE_LogPath = logPath
    KBE_ArgText = argText
    KBE_Interactive = False
    KBE_Run
End Sub

Sub KBE_Run()
    Dim errNo, errMsg
    KBE_StepName = "(start)"
    KBE_Log "START"
    On Error Resume Next
    KBEMain
    errNo = Err.Number
    errMsg = "ERROR step=[" & KBE_StepName & "] number=" & Err.Number & " source=" & Err.Source & " desc=" & Err.Description
    Err.Clear
    On Error GoTo 0
    If errNo <> 0 Then
        KBE_Log errMsg
        If KBE_Interactive Then MsgBox errMsg, 16, "KBE"
    Else
        KBE_Log "END OK"
    End If
End Sub

Sub KBE_Log(msg)
    Dim fso, f
    If KBE_LogPath = "" Then Exit Sub
    Set fso = CreateObject("Scripting.FileSystemObject")
    Set f = fso.OpenTextFile(KBE_LogPath, 8, True, -1)
    f.WriteLine msg
    f.Close
End Sub

Sub KBE_Step(stepName)
    KBE_StepName = stepName
    KBE_Log "STEP " & stepName
End Sub

Sub KBE_Result(key, value)
    KBE_Log "RESULT " & key & "=" & value
End Sub

Sub KBE_Check(checkName, ok, detail)
    If ok Then
        KBE_Log "CHECK OK " & checkName & ": " & detail
    Else
        KBE_Log "CHECK FAIL " & checkName & ": " & detail
    End If
End Sub

Sub KBE_Message(msg)
    KBE_Log "MESSAGE " & msg
    If KBE_Interactive Then MsgBox msg, 64, "KBE"
End Sub

Sub KBE_Fail(msg)
    Err.Raise vbObjectError + 1000, "KBE", msg
End Sub

Function KBE_Arg(argName, defaultValue)
    Dim items, i, pos
    items = Split(KBE_ArgText, ";")
    For i = 0 To UBound(items)
        pos = InStr(items(i), "=")
        If pos > 0 Then
            If LCase(Trim(Left(items(i), pos - 1))) = LCase(argName) Then
                KBE_Arg = Mid(items(i), pos + 1)
                Exit Function
            End If
        End If
    Next
    If KBE_Interactive Then
        KBE_Arg = InputBox(argName, "KBE", defaultValue)
    Else
        KBE_Arg = defaultValue
    End If
End Function
' =================== End of KBE Runtime ===================
