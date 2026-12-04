// ===================== KBE .NET 函数库 (由平台提供，编译进 Kbe.Runtime.dll) =====================
// 后期绑定（dynamic）实现，引用 CATIA 互操作程序集时可直接赋值给强类型变量。
using System;

public static partial class Kbe
{
    public static dynamic ActivePart()
    {
        dynamic catia = Catia;  // 连接失败时抛出真实错误，不当作“没有打开的文档”
        dynamic doc;
        try { doc = catia.ActiveDocument; }
        catch (Exception) { throw new KbeException("CATIA 中没有打开的文档"); }
        try { return doc.Part; }
        catch (Exception) { throw new KbeException("当前文档不是 CATPart"); }
    }

    public static dynamic FindGeoSet(dynamic part, string name)
    {
        dynamic sets = part.HybridBodies;
        int n = sets.Count;
        for (int i = 1; i <= n; i++)
        {
            dynamic hb = sets.Item(i);
            if ((string)hb.Name == name) return hb;
        }
        return null;
    }

    public static dynamic GetOrCreateGeoSet(dynamic part, string name)
    {
        dynamic hb = FindGeoSet(part, name);
        if (hb == null)
        {
            hb = part.HybridBodies.Add();
            hb.Name = name;
        }
        return hb;
    }

    public static dynamic FindParam(dynamic part, string name)
    {
        dynamic ps = part.Parameters;
        int n = ps.Count;
        for (int i = 1; i <= n; i++)
        {
            dynamic p = ps.Item(i);
            string full = p.Name;
            if (full == name || full.EndsWith("\\" + name)) return p;
        }
        return null;
    }

    public static dynamic SetLength(dynamic part, string name, double valueMm)
    {
        dynamic p = FindParam(part, name);
        if (p == null) p = part.Parameters.CreateDimension(name, "LENGTH", valueMm);
        else p.Value = valueMm;
        return p;
    }

    public static dynamic SetReal(dynamic part, string name, double value)
    {
        dynamic p = FindParam(part, name);
        if (p == null) p = part.Parameters.CreateReal(name, value);
        else p.Value = value;
        return p;
    }

    public static dynamic AddPoint(dynamic part, dynamic geoSet, double x, double y, double z, string name)
    {
        dynamic pt = part.HybridShapeFactory.AddNewPointCoord(x, y, z);
        geoSet.AppendHybridShape(pt);
        if (!string.IsNullOrEmpty(name)) pt.Name = name;
        return pt;
    }

    public static dynamic AddLine(dynamic part, dynamic geoSet, dynamic p1, dynamic p2, string name)
    {
        dynamic r1 = part.CreateReferenceFromObject(p1);
        dynamic r2 = part.CreateReferenceFromObject(p2);
        dynamic ln = part.HybridShapeFactory.AddNewLinePtPt(r1, r2);
        geoSet.AppendHybridShape(ln);
        if (!string.IsNullOrEmpty(name)) ln.Name = name;
        return ln;
    }

    public static void Update(dynamic part)
    {
        part.Update();
    }
}
