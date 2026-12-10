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
        return Interference(product, group1, group2, clearanceMm, null);
    }

    /// <summary>同 CheckInterference，但干涉对象（命名为 name）和两个分组留在产品中，可以在 DMU 中查看；
    /// 需求要求“把干涉计算对象存储到 CATIA 中”时用它。</summary>
    public static System.Collections.Generic.List<Conflict> SaveInterference(
        dynamic product, string[] group1, string[] group2, double clearanceMm, string name)
    {
        if (string.IsNullOrEmpty(name)) throw new KbeException("SaveInterference 需要干涉对象的名称");
        return Interference(product, group1, group2, clearanceMm, name);
    }

    static System.Collections.Generic.List<Conflict> Interference(
        dynamic product, string[] group1, string[] group2, double clearanceMm, string keepName)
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
            if (keepName != null)
            {
                try { clash.Name = keepName; } catch (Exception) { }  // 名称只为便于查看：改不了名不影响结果
            }
            else
            {
                try { clashes.Remove(clash.Name); } catch (Exception) { }
                if (g1 != null) try { groups.Remove(g1.Name); } catch (Exception) { }
                if (g2 != null) try { groups.Remove(g2.Name); } catch (Exception) { }
            }
        }
        return result;
    }

    static dynamic Component(dynamic product, string instance)
    {
        try { return product.Products.Item(instance); }
        catch (Exception) { throw new KbeException("装配中没有组件实例：" + instance); }
    }

    static double[] Doubles(object[] a)
    {
        double[] r = new double[a.Length];
        for (int i = 0; i < a.Length; i++) r[i] = Convert.ToDouble(a[i]);
        return r;
    }

    /// <summary>组件在产品坐标系中的位置：12 个数 = X 轴、Y 轴、Z 轴方向和原点（mm）。</summary>
    public static double[] GetPosition(dynamic product, string instance)
    {
        dynamic pos = ComDispatch.For((object)Component(product, instance).Position);  // 数组按引用传，由 CATIA 填写
        object[] m = new object[12];
        pos.GetComponents(m);
        return Doubles(m);
    }

    /// <summary>按 GetPosition 的 12 个数放置组件（绝对位置；有装配约束时下次更新以约束为准）。</summary>
    public static void SetPosition(dynamic product, string instance, double[] position)
    {
        if (position == null || position.Length != 12) throw new KbeException("位置要 12 个数");
        object[] m = new object[12];
        for (int i = 0; i < 12; i++) m[i] = position[i];
        Component(product, instance).Position.SetComponents(m);
    }

    /// <summary>把位置（GetPosition 的 12 个数）绕轴转动 angleDeg 度（右手定则），返回新位置，不改模型。
    /// axisPoint：轴上一点；axisDirection：轴方向（不必是单位向量）。旋转校核时始终从初始位置算，避免累计误差。</summary>
    public static double[] Rotated(double[] position, double[] axisPoint, double[] axisDirection, double angleDeg)
    {
        double n = Math.Sqrt(axisDirection[0] * axisDirection[0] + axisDirection[1] * axisDirection[1] + axisDirection[2] * axisDirection[2]);
        if (n < 1e-12) throw new KbeException("旋转轴方向不能是零向量");
        double x = axisDirection[0] / n, y = axisDirection[1] / n, z = axisDirection[2] / n;
        double a = angleDeg * Math.PI / 180, c = Math.Cos(a), s = Math.Sin(a), t = 1 - c;
        double[,] r = {
            { t * x * x + c, t * x * y - s * z, t * x * z + s * y },
            { t * x * y + s * z, t * y * y + c, t * y * z - s * x },
            { t * x * z - s * y, t * y * z + s * x, t * z * z + c } };
        double[] o = new double[12];
        for (int k = 0; k < 4; k++)
        {
            double[] v = new double[3];
            for (int i = 0; i < 3; i++) v[i] = position[3 * k + i] - (k == 3 ? axisPoint[i] : 0);
            for (int i = 0; i < 3; i++)
                o[3 * k + i] = r[i, 0] * v[0] + r[i, 1] * v[1] + r[i, 2] * v[2] + (k == 3 ? axisPoint[i] : 0);
        }
        return o;
    }

    static dynamic Spa(dynamic product)
    {
        dynamic doc;
        try { doc = product.Parent; doc.GetWorkbench("SPAWorkbench"); }  // 根产品的 Parent 是产品文档
        catch (Exception) { doc = ActiveDocument(); }
        return doc.GetWorkbench("SPAWorkbench");
    }

    static dynamic ComponentRef(dynamic product, string instance, string element)
    {
        Component(product, instance);
        if (element != null)
        {
            // Kbe.PickField / test inputs may give "Part1.1/Inputs/L1": the reference needs the name in the component
            element = element.Trim();
            if (element.StartsWith(instance + "/")) element = element.Substring(instance.Length + 1);
            int slash = element.LastIndexOf('/');
            if (slash >= 0) element = element.Substring(slash + 1);
        }
        string root = Convert.ToString(product.Name);
        string path = root + "/" + instance + "/!" + (element == null ? root + "/" + instance + "/" : element);
        return product.CreateReferenceFromName(path);
    }

    /// <summary>两个组件实体（主几何体）之间的最小距离（mm，产品坐标系）；0 表示接触或干涉，要区分时再用 CheckInterference。
    /// 与 catia-mcp 的 catia_measure_components 同一做法。</summary>
    public static double MinDistance(dynamic product, string instance1, string instance2)
    {
        foreach (string n in new string[] { instance1, instance2 })
        {
            try { Component(product, n).ActivateDefaultShape(); } catch (KbeException) { throw; } catch (Exception) { }
        }
        dynamic m = Spa(product).GetMeasurable(SolidRef(product, instance1));
        return Convert.ToDouble(m.GetMinimumDistance(SolidRef(product, instance2)));
    }

    /// <summary>同 MinDistance，但用 DMU 空间分析的“距离”对象（命名为 name）测量，并把它和两个分组留在产品中：
    /// 特征树中可以看到，3D 中显示最短距离线和数值。需求要求在 CATIA 中显示每一步的距离时用它（每一步一个名称，如 "Dist_030deg"），
    /// 不要找 3D 文字标注接口。返回最短距离（mm）。</summary>
    public static double SaveDistance(dynamic product, string instance1, string instance2, string name)
    {
        if (string.IsNullOrEmpty(name)) throw new KbeException("SaveDistance 需要距离对象的名称");
        dynamic first = Component(product, instance1), second = Component(product, instance2);
        foreach (dynamic c in new object[] { first, second })
        {
            try { c.ActivateDefaultShape(); } catch (Exception) { }
        }
        dynamic distances;
        try { distances = product.GetTechnologicalObject("Distances"); }
        catch (Exception e) { throw new KbeException("取不到 DMU 距离分析对象（需要 SPA 许可证）：" + e.Message); }
        dynamic groups = product.GetTechnologicalObject("Groups");
        dynamic g1 = groups.Add(), g2 = groups.Add();
        g1.AddExplicit(first);
        g2.AddExplicit(second);
        dynamic d = distances.Add();
        d.FirstGroup = g1;
        d.SecondGroup = g2;
        d.ComputationType = 1;  // catDistanceComputationTypeBetweenTwo
        d.MeasureType = 0;      // catDistanceMeasureTypeMinimum
        d.Compute();
        try { d.Name = name; } catch (Exception) { }  // 名称只为便于查看：改不了名不影响结果
        return Convert.ToDouble(d.Value);
    }

    // tasks 19 / 20: measured as a whole, a component's reference planes and axis lines (infinite, and shared with the
    // other part through a revolute joint) meet the other component's, so the distance always read 0: measure the main body
    static dynamic SolidRef(dynamic product, string instance)
    {
        string body = null;
        try { body = Convert.ToString(Component(product, instance).ReferenceProduct.Parent.Part.MainBody.Name); }
        catch (KbeException) { throw; }
        catch (Exception) { }  // a sub-assembly or an unloaded part: the whole component
        return ComponentRef(product, instance, string.IsNullOrEmpty(body) ? null : body);
    }

    /// <summary>DMU Kinematics：在产品中新建机构，fixedInstance 为固定件（需要 KIN 许可证）。之后用 AddRevoluteJoint 加旋转副、
    /// DriveAngle 按角度驱动。机构留在产品中（可在 DMU Kinematics 中查看和模拟）。</summary>
    public static dynamic AddMechanism(dynamic product, string fixedInstance)
    {
        dynamic fixedPart = Component(product, fixedInstance);
        dynamic mechanisms;
        try { mechanisms = product.GetTechnologicalObject("Mechanisms"); }
        catch (Exception e) { throw new KbeException("取不到 DMU Kinematics 机构（需要 KIN 许可证）：" + e.Message); }
        dynamic mechanism = mechanisms.Add();
        mechanism.FixedPart = fixedPart;
        return mechanism;
    }

    /// <summary>在机构中加旋转副并加角度命令：两个组件各给一条直线 / 轴线（重合为转轴）和一个平面（重合限定轴向位置），
    /// 元素名为组件中的名称（如 "HingeAxis"、"xy plane"）。返回旋转副。</summary>
    public static dynamic AddRevoluteJoint(dynamic mechanism, dynamic product,
        string fixedInstance, string fixedLine, string fixedPlane,
        string movingInstance, string movingLine, string movingPlane)
    {
        // task 15: empty plane names gave "The method AddJoint failed"; a revolute joint needs all four elements
        string[] names = { fixedLine, fixedPlane, movingLine, movingPlane };
        string[] what = { "固定件的直线 fixedLine", "固定件的平面 fixedPlane", "转动件的直线 movingLine", "转动件的平面 movingPlane" };
        for (int i = 0; i < names.Length; i++)
        {
            if (string.IsNullOrEmpty(names[i]) || names[i].Trim().Length == 0)
                throw new KbeException("旋转副需要两个零件各一条直线（轴线）和一个平面，" + what[i] + " 不能为空"
                    + "（平面与转轴垂直、两件的平面重合，限定轴向位置；可让用户选择，或在零件中建好）");
        }
        object[] connectors = {
            ComponentRef(product, fixedInstance, fixedLine), ComponentRef(product, movingInstance, movingLine),
            ComponentRef(product, fixedInstance, fixedPlane), ComponentRef(product, movingInstance, movingPlane) };
        dynamic joint;
        try { joint = mechanism.AddJoint("CATKinRevoluteJoint", connectors); }
        catch (Exception e) { throw new KbeException("建旋转副失败：" + e.Message
            + "（检查：元素名称正确；直线和平面是独立的线框元素，不是草图里的线；两条直线共线；两个平面都与转轴垂直、且互相重合。"
            + "平面经过转轴（包含转轴）时也会失败）"); }
        // Mechanism.AddCommand(commandType, joint): the type comes first (Dassault sample CAAKiiMechanismCreation);
        // tasks 9 and 14 failed with the arguments swapped. IDispatch keeps the joint a plain object.
        dynamic byDispatch = ComDispatch.For((object)mechanism);
        try { byDispatch.AddCommand("CATKinAngleCmd", (object)joint); }
        catch (Exception e) { throw new KbeException("给旋转副加角度命令失败：" + e.Message); }
        return joint;
    }

    /// <summary>把机构的角度命令（机构只有这一个命令）设为 angleDeg 度并更新，被驱动的组件随之转动（绝对角度，
    /// 从建立旋转副时的位置算起）。旋转校核：每一步 DriveAngle 后再 MinDistance / CheckInterference，最后 DriveAngle(m, 0) 复位。</summary>
    public static void DriveAngle(dynamic mechanism, double angleDeg)
    {
        mechanism.PutCommandValues(new object[] { angleDeg });
        mechanism.Update();
    }

    /// <summary>组件中一条直线 / 轴线 / 直边（如 "HingeAxis"）在产品坐标系中的位置：返回 6 个数 = 起点 xyz、单位方向 xyz。</summary>
    public static double[] LineAxis(dynamic product, string instance, string element)
    {
        dynamic m = ComDispatch.For((object)Spa(product).GetMeasurable(ComponentRef(product, instance, element)));
        object[] p = new object[9];
        try { m.GetPointsOnCurve(p); }
        catch (Exception e)
        {
            throw new KbeException(instance + " 中的 " + element + " 读不出直线（名称要能在组件中找到；草图构造线、无限长直线读不出端点，"
                + "请改用 3D 直线、实体直边或给出轴上一点和方向）：" + e.Message);
        }
        double[] d = Doubles(p);
        double dx = d[6] - d[0], dy = d[7] - d[1], dz = d[8] - d[2], n = Math.Sqrt(dx * dx + dy * dy + dz * dz);
        if (n < 1e-9) throw new KbeException(element + " 长度为 0");
        return new double[] { d[0], d[1], d[2], dx / n, dy / n, dz / n };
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
