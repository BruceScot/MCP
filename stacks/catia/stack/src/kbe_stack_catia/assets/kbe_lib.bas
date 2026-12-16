' ===================== KBE 函数库 (由平台自动插入) =====================
Function KBE_ActivePart()
    Dim doc
    Set doc = CATIA.ActiveDocument
    If TypeName(doc) <> "PartDocument" Then KBE_Fail "当前文档不是 CATPart"
    Set KBE_ActivePart = doc.Part
End Function

Function KBE_FindGeoSet(part, setName)
    Dim i, hb
    Set KBE_FindGeoSet = Nothing
    For i = 1 To part.HybridBodies.Count
        Set hb = part.HybridBodies.Item(i)
        If hb.Name = setName Then
            Set KBE_FindGeoSet = hb
            Exit Function
        End If
    Next
End Function

Function KBE_GetOrCreateGeoSet(part, setName)
    Dim hb
    Set hb = KBE_FindGeoSet(part, setName)
    If hb Is Nothing Then
        Set hb = part.HybridBodies.Add()
        hb.Name = setName
    End If
    Set KBE_GetOrCreateGeoSet = hb
End Function

Function KBE_FindParam(part, paramName)
    Dim i, p, n
    Set KBE_FindParam = Nothing
    For i = 1 To part.Parameters.Count
        Set p = part.Parameters.Item(i)
        n = p.Name
        If n = paramName Or Right(n, Len(paramName) + 1) = "\" & paramName Then
            Set KBE_FindParam = p
            Exit Function
        End If
    Next
End Function

Function KBE_SetLength(part, paramName, valueMm)
    Dim p
    Set p = KBE_FindParam(part, paramName)
    If p Is Nothing Then
        Set p = part.Parameters.CreateDimension(paramName, "LENGTH", valueMm)
    Else
        p.Value = valueMm
    End If
    Set KBE_SetLength = p
End Function

Function KBE_SetReal(part, paramName, value)
    Dim p
    Set p = KBE_FindParam(part, paramName)
    If p Is Nothing Then
        Set p = part.Parameters.CreateReal(paramName, value)
    Else
        p.Value = value
    End If
    Set KBE_SetReal = p
End Function

Function KBE_AddPoint(part, geoSet, x, y, z, pointName)
    Dim pt
    Set pt = part.HybridShapeFactory.AddNewPointCoord(x, y, z)
    geoSet.AppendHybridShape pt
    If pointName <> "" Then pt.Name = pointName
    Set KBE_AddPoint = pt
End Function

Function KBE_AddLine(part, geoSet, p1, p2, lineName)
    Dim r1, r2, ln
    Set r1 = part.CreateReferenceFromObject(p1)
    Set r2 = part.CreateReferenceFromObject(p2)
    Set ln = part.HybridShapeFactory.AddNewLinePtPt(r1, r2)
    geoSet.AppendHybridShape ln
    If lineName <> "" Then ln.Name = lineName
    Set KBE_AddLine = ln
End Function

Sub KBE_Update(part)
    part.Update
End Sub

Function KBE_ToNumber(text)
    KBE_ToNumber = CDbl(Replace(Trim(text), ",", "."))
End Function
' =================== End of KBE 函数库 ===================
