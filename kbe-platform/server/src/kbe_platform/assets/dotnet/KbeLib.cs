// ===================== KBE .NET 函数库 (由平台提供，编译进 Kbe.Runtime.dll) =====================
// 后期绑定（dynamic）实现，引用 CATIA 互操作程序集时可直接赋值给强类型变量。
using System;

public static partial class Kbe
{
    /// <summary>传给 COM 方法的“空对象”（VBA 的 Nothing）。dynamic / 后期绑定把 null 传成空变体（VT_EMPTY），
    /// CATIA 要求对象参数时报 DISP_E_TYPEMISMATCH；DispatchWrapper(null) 传的是空的 IDispatch。</summary>
    public static object Nothing
    {
        get { return new System.Runtime.InteropServices.DispatchWrapper(null); }
    }

    /// <summary>当前激活的文档；失败时说明这个 CATIA 有几个打开的文档（0 个通常是连到了另一个 CATIA 进程）。</summary>
    public static dynamic ActiveDocument()
    {
        dynamic catia = Catia;  // 连接失败时抛出真实错误，不当作“没有打开的文档”
        try { return catia.ActiveDocument; }
        catch (Exception e)
        {
            string count = "未知", names = "", window = "无";
            try
            {
                dynamic docs = catia.Documents;
                int n = (int)docs.Count;
                count = Convert.ToString(n);
                for (int i = 1; i <= n; i++) names += (i > 1 ? "、" : "") + Convert.ToString(docs.Item(i).Name);
            }
            catch (Exception) { }
            try { window = Convert.ToString(catia.ActiveWindow.Name); } catch (Exception) { }
            throw new KbeException("取不到 CATIA 的活动文档（" + e.Message + "；这个 CATIA 有 " + count + " 个打开的文档"
                + (names.Length > 0 ? "：" + names : "") + "；活动窗口：" + window + "）");
        }
    }

    public static dynamic ActivePart()
    {
        dynamic doc = ActiveDocument();
        try { return doc.Part; }
        catch (Exception) { throw new KbeException("当前文档不是 CATPart：" + Convert.ToString(doc.Name)); }
    }

    public static dynamic ActiveProduct()
    {
        dynamic doc = ActiveDocument();
        string name = Convert.ToString(doc.Name);
        if (!name.EndsWith(".CATProduct", StringComparison.OrdinalIgnoreCase))
            throw new KbeException("当前文档不是 CATProduct：" + name);
        return doc.Product;
    }

    /// <summary>干涉分析的一处冲突。Type：clash 干涉 / contact 接触 / clearance 间隙；ValueMm：干涉为负（DMU 估计的穿透深度），间隙为正。</summary>
    public sealed class Conflict
    {
        public string Type;
        public double ValueMm;
        public string First;
        public string Second;
    }

    /// <summary>两组组件之间的干涉检查（DMU 空间分析，需要许可证；不需要切换工作台）。临时的干涉和分组对象用完即删。
    /// 做法与 catia-mcp 的 catia_check_interference 相同（R34 实测）：显式设置两个分组，计算类型 BETWEEN_ALL (3)。</summary>
    public static System.Collections.Generic.List<Conflict> CheckInterference(
        dynamic product, string[] group1, string[] group2, double clearanceMm)
    {
        dynamic products = product.Products;
        for (int i = 1; i <= (int)products.Count; i++)
        {
            try { products.Item(i).ActivateDefaultShape(); } catch (Exception) { }  // 不激活几何时读数为 0
        }
        dynamic clashes = product.GetTechnologicalObject("Clashes");
        dynamic groups = product.GetTechnologicalObject("Groups");
        dynamic clash = clashes.Add();
        dynamic g1 = null, g2 = null;
        var result = new System.Collections.Generic.List<Conflict>();
        try
        {
            g1 = groups.Add();
            g2 = groups.Add();
            foreach (string n in group1) g1.AddExplicit(products.Item(n));
            foreach (string n in group2) g2.AddExplicit(products.Item(n));
            clash.FirstGroup = g1;
            clash.SecondGroup = g2;
            clash.ComputationType = 3;  // CLASH_BETWEEN_ALL：BETWEEN_TWO 不出结果
            if (clearanceMm > 0) { clash.InterferenceType = 1; clash.Clearance = clearanceMm; }
            else clash.InterferenceType = 0;
            clash.Compute();
            var seen = new System.Collections.Generic.HashSet<string>();
            dynamic conflicts = clash.Conflicts;
            for (int i = 1; i <= (int)conflicts.Count; i++)
            {
                dynamic c = conflicts.Item(i);
                string a = Convert.ToString(c.FirstProduct.Name), b = Convert.ToString(c.SecondProduct.Name);
                string key = string.CompareOrdinal(a, b) < 0 ? a + "|" + b : b + "|" + a;
                if (!seen.Add(key)) continue;  // 分组重叠时同一对会出现两次
                int t = (int)c.Type;
                result.Add(new Conflict
                {
                    Type = t == 0 ? "clash" : t == 1 ? "contact" : t == 2 ? "clearance" : Convert.ToString(t),
                    ValueMm = Convert.ToDouble(c.Value),
                    First = a,
                    Second = b
                });
            }
        }
        finally
        {
            try { clashes.Remove(clash.Name); } catch (Exception) { }
            if (g1 != null) try { groups.Remove(g1.Name); } catch (Exception) { }
            if (g2 != null) try { groups.Remove(g2.Name); } catch (Exception) { }
        }
        return result;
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

    /// <summary>更新零件；失败时说明哪些元素没能更新（Part.IsUpToDate），便于定位是哪一个特征的输入有问题。</summary>
    public static void Update(dynamic part)
    {
        try { part.Update(); }
        catch (Exception e)
        {
            var broken = new System.Collections.Generic.List<string>();
            try
            {
                dynamic bodies = part.HybridBodies;
                for (int i = 1; i <= (int)bodies.Count; i++) CollectNotUpToDate(part, bodies.Item(i), broken);
                dynamic solids = part.Bodies;
                for (int i = 1; i <= (int)solids.Count; i++)
                {
                    dynamic shapes = solids.Item(i).Shapes;
                    for (int k = 1; k <= (int)shapes.Count; k++) AddIfNotUpToDate(part, shapes.Item(k), broken);
                }
            }
            catch (Exception) { }
            throw new KbeException("零件更新失败（" + e.Message + "）" + (broken.Count > 0
                ? "；没能更新的元素：" + string.Join("、", broken.ToArray()) + "（检查这些元素的输入，例如点是否重合、曲线是否退化）"
                : ""));
        }
    }

    static void CollectNotUpToDate(dynamic part, dynamic body, System.Collections.Generic.List<string> broken)
    {
        dynamic shapes = body.HybridShapes;
        for (int k = 1; k <= (int)shapes.Count; k++) AddIfNotUpToDate(part, shapes.Item(k), broken);
        dynamic children = body.HybridBodies;
        for (int k = 1; k <= (int)children.Count; k++) CollectNotUpToDate(part, children.Item(k), broken);
    }

    static void AddIfNotUpToDate(dynamic part, dynamic shape, System.Collections.Generic.List<string> broken)
    {
        if (broken.Count >= 10) return;
        try { if (!(bool)part.IsUpToDate(shape)) broken.Add(Convert.ToString(shape.Name)); } catch (Exception) { }
    }
}
