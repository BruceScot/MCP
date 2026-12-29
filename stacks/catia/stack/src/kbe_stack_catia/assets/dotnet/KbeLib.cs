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

    // Task 50: generated code passed Kbe.Nothing (a DispatchWrapper around null) for "no body"; the library then used it
    // as a body and CATIA refused ("The method Add failed"). Null, Kbe.Nothing, Missing and DBNull all mean "none".
    static bool IsNothing(object x)
    {
        if (x == null || x is DBNull || x == Type.Missing || x is System.Reflection.Missing) return true;
        var w = x as System.Runtime.InteropServices.DispatchWrapper;
        return w != null && w.WrappedObject == null;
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
        catch (Exception) { }
        // In an assembly the designer double-clicks a part to edit it in context: the active document stays the
        // CATProduct and ActiveEditor.ActiveObject is that part (to be verified on V5R34, docs/M0_POC.md).
        try
        {
            dynamic obj = Catia.ActiveEditor.ActiveObject;
            object bodies = obj.HybridBodies;
            if (bodies != null) return obj;
        }
        catch (Exception) { }
        throw new KbeException("当前文档不是 CATPart：" + Convert.ToString(doc.Name)
            + "（在装配中请先双击要修改的零件，进入零件设计后再运行）");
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
                try { clash.Name = keepName; g1.Name = keepName + "_G1"; g2.Name = keepName + "_G2"; }
                catch (Exception) { }  // 名称只为便于查看和清理：改不了名不影响结果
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
        try { d.Name = name; g1.Name = name + "_G1"; g2.Name = name + "_G2"; }
        catch (Exception) { }  // 名称只为便于查看和清理：改不了名不影响结果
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

    // ===================== 第一批扩充（参考 catia-v5-mcp-server，MIT；真实 CATIA 上待验证，见 docs/M0_POC.md） =====================

    // ---------- 文档 ----------

    /// <summary>打开文件（CATPart / CATProduct / CATDrawing 等）；同名文档已经打开时直接返回它，不重复打开。</summary>
    public static dynamic OpenDocument(string path)
    {
        dynamic docs = Catia.Documents;
        string file = System.IO.Path.GetFileName(path);
        for (int i = 1; i <= (int)docs.Count; i++)
        {
            dynamic d = docs.Item(i);
            if (string.Equals(Convert.ToString(d.Name), file, StringComparison.OrdinalIgnoreCase)) return d;
        }
        if (!System.IO.File.Exists(path)) throw new KbeException("文件不存在：" + path);
        try { return docs.Open(path); }
        catch (Exception e) { throw new KbeException("打开文件失败：" + path + "（" + e.Message + "）"); }
    }

    /// <summary>另存为 path（目录不存在时创建；已有同名文件时覆盖，不弹 CATIA 的确认框）。</summary>
    public static void SaveAs(dynamic document, string path)
    {
        string dir = System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(path));
        if (!System.IO.Directory.Exists(dir)) System.IO.Directory.CreateDirectory(dir);
        dynamic catia = Catia;
        bool alerts = true;
        try { alerts = (bool)catia.DisplayFileAlerts; catia.DisplayFileAlerts = false; } catch (Exception) { }
        try { document.SaveAs(path); }
        catch (Exception e) { throw new KbeException("另存为失败：" + path + "（" + e.Message + "）"); }
        finally { try { catia.DisplayFileAlerts = alerts; } catch (Exception) { } }
    }

    /// <summary>导出为其他格式：format 为 "stp"、"igs"、"wrl"、"stl"、"3dxml"、"pdf"（工程图）等，即 ExportData 的类型名。
    /// 需要对应的导出许可证；已有同名文件时覆盖。</summary>
    public static void Export(dynamic document, string path, string format)
    {
        if (string.IsNullOrEmpty(format)) format = System.IO.Path.GetExtension(path).TrimStart('.');
        string dir = System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(path));
        if (!System.IO.Directory.Exists(dir)) System.IO.Directory.CreateDirectory(dir);
        dynamic catia = Catia;
        bool alerts = true;
        try { alerts = (bool)catia.DisplayFileAlerts; catia.DisplayFileAlerts = false; } catch (Exception) { }
        try { document.ExportData(path, format); }
        catch (Exception e) { throw new KbeException("导出 " + format + " 失败：" + path + "（" + e.Message + "；检查导出许可证和格式名）"); }
        finally { try { catia.DisplayFileAlerts = alerts; } catch (Exception) { } }
    }

    // ---------- 装配 ----------

    /// <summary>把已有文件插入装配，返回新的组件实例。</summary>
    public static dynamic AddComponent(dynamic product, string path)
    {
        if (!System.IO.File.Exists(path)) throw new KbeException("文件不存在：" + path);
        dynamic products = product.Products;
        int before = (int)products.Count;
        try { products.AddComponentsFromFiles(new object[] { path }, "All"); }
        catch (Exception e) { throw new KbeException("插入组件失败：" + path + "（" + e.Message + "）"); }
        if ((int)products.Count <= before) throw new KbeException("插入组件后装配中没有新组件：" + path);
        return products.Item((int)products.Count);
    }

    /// <summary>装配中组件实例 instance 的零件对象（ReferenceProduct.Parent.Part），用于在该零件中建模 / 查询。</summary>
    public static dynamic ComponentPart(dynamic product, string instance)
    {
        return Component(product, instance).ReferenceProduct.Parent.Part;
    }

    /// <summary>在装配中新建一个零件（零件号 partNumber），返回新的组件实例；它的零件是 instance.ReferenceProduct.Parent.Part。</summary>
    public static dynamic AddNewPart(dynamic product, string partNumber)
    {
        try { return product.Products.AddNewComponent("Part", partNumber); }
        catch (Exception e) { throw new KbeException("新建零件失败：" + partNumber + "（零件号重复时也会失败；" + e.Message + "）"); }
    }

    // CatConstraintType（装配约束和草图约束同一个枚举）
    const int CstFix = 0, CstOffset = 1, CstCoincidence = 2, CstAngle = 6, CstContact = 20;

    /// <summary>固定组件（装配约束“固定”），返回约束。</summary>
    public static dynamic FixComponent(dynamic product, string instance)
    {
        dynamic csts = product.Connections("CATIAConstraints");
        dynamic c;
        try { c = csts.AddMonoEltCst(CstFix, ComponentRef(product, instance, null)); }
        catch (Exception e) { throw new KbeException("固定组件失败：" + instance + "（" + e.Message + "）"); }
        try { c.Name = "Fix." + instance; } catch (Exception) { }
        return c;
    }

    /// <summary>两组件元素之间的装配约束，返回约束并更新装配。type：
    /// "coincidence"（相合：轴线对轴线、面对面）、"contact"（面接触）、"offset"（偏移，value 为距离 mm）、"angle"（角度，value 为度）。
    /// element 为组件内的元素名（"xy plane"、"几何图形集.1/Line.1" 只取最后一段同样可以）。更新失败（过约束、无法求解）时报错，约束保留。</summary>
    public static dynamic AddConstraint(dynamic product, string type, string instance1, string element1,
        string instance2, string element2, double value)
    {
        int t;
        switch ((type ?? "").ToLowerInvariant())
        {
            case "coincidence": t = CstCoincidence; break;
            case "contact": t = CstContact; break;
            case "offset": t = CstOffset; break;
            case "angle": t = CstAngle; break;
            default: throw new KbeException("约束类型只能是 coincidence / contact / offset / angle：" + type);
        }
        if (string.IsNullOrEmpty(element1) || string.IsNullOrEmpty(element2))
            throw new KbeException("装配约束需要两个组件各一个元素（面、轴线或基准面）；要固定整个组件用 FixComponent");
        dynamic r1 = ComponentRef(product, instance1, element1), r2 = ComponentRef(product, instance2, element2);
        dynamic c;
        try { c = product.Connections("CATIAConstraints").AddBiEltCst(t, r1, r2); }
        catch (Exception e)
        {
            throw new KbeException("建 " + type + " 约束失败：" + instance1 + "/" + element1 + " 与 " + instance2 + "/" + element2
                + "（" + e.Message + "；检查元素名称和类型是否匹配，如相合要求面对面或轴对轴）");
        }
        if (t == CstOffset || t == CstAngle) c.Dimension.Value = value;
        try { product.Update(); }
        catch (Exception e) { throw new KbeException("约束 " + Convert.ToString(c.Name) + " 已建立，但装配更新失败（可能过约束或无法求解）：" + e.Message); }
        return c;
    }

    // ---------- 参数与公式 ----------

    /// <summary>参数的数值（长度 mm、角度度，与 CATIA 界面一致）；找不到时报错并列出相近的参数名。</summary>
    public static double GetParam(dynamic part, string name)
    {
        return Convert.ToDouble(Param(part, name).Value);
    }

    /// <summary>按带单位的文字设置参数，如 "25mm"、"30deg"、"true"；参数不存在时报错。返回参数对象。</summary>
    public static dynamic SetParamText(dynamic part, string name, string text)
    {
        dynamic p = Param(part, name);
        try { p.ValuateFromString(text); }
        catch (Exception e) { throw new KbeException("参数 " + name + " 不能设为 \"" + text + "\"（" + e.Message + "；数值要带单位，如 25mm、30deg）"); }
        return p;
    }

    /// <summary>新建或修改角度参数（度）。</summary>
    public static dynamic SetAngle(dynamic part, string name, double valueDeg)
    {
        dynamic p = FindParam(part, name);
        if (p == null) p = part.Parameters.CreateDimension(name, "ANGLE", valueDeg);
        else p.Value = valueDeg;
        return p;
    }

    /// <summary>公式：参数 target = expression（知识工程语法，如 "Length.1 * 2 + 5mm"）。同名公式已存在时改写表达式。返回公式对象。</summary>
    public static dynamic AddFormula(dynamic part, string name, string target, string expression)
    {
        dynamic rels = part.Relations;
        dynamic f = null;
        try { f = rels.Item(name); } catch (Exception) { }
        try
        {
            if (f != null) f.Modify(expression);
            else f = rels.CreateFormula(name, "", Param(part, target), expression);
        }
        catch (KbeException) { throw; }
        catch (Exception e) { throw new KbeException("公式 " + name + " 无效：" + expression + "（" + e.Message + "；检查参数名和单位）"); }
        return f;
    }

    static dynamic Param(dynamic part, string name)
    {
        dynamic p = FindParam(part, name);
        if (p != null) return p;
        var near = new System.Collections.Generic.List<string>();
        try
        {
            dynamic ps = part.Parameters;
            for (int i = 1; i <= (int)ps.Count && near.Count < 8; i++)
            {
                string n = Convert.ToString(ps.Item(i).Name);
                if (n.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0) near.Add(n);
            }
        }
        catch (Exception) { }
        throw new KbeException("找不到参数：" + name + (near.Count > 0 ? "（相近的有：" + string.Join("、", near.ToArray()) + "）" : ""));
    }

    // ---------- 几何 ----------

    /// <summary>按名称找零件中的几何元素：基准面 "xy plane" / "yz plane" / "zx plane"、几何图形集（含子集）中的元素、草图，
    /// 或几何体及其中的特征（如 "Body.3"、"Solid.1"）。找不到时报错。</summary>
    public static dynamic FindElement(dynamic part, string name)
    {
        string key = (name ?? "").Trim();
        if (IsBRepName(key))
            throw new KbeException("这是在 CATIA 中选中的面 / 边（" + key.Substring(0, Math.Min(40, key.Length))
                + "…），不是特征，不能按名称查找：把这个名称直接传给 Kbe 建模 / 测量函数即可");
        int slash = key.LastIndexOf('/');
        if (slash >= 0) key = key.Substring(slash + 1);
        dynamic origin = part.OriginElements;
        switch (key.ToLowerInvariant())
        {
            case "xy plane": case "xy 平面": return origin.PlaneXY;
            case "yz plane": case "yz 平面": return origin.PlaneYZ;
            case "zx plane": case "zx 平面": return origin.PlaneZX;
        }
        dynamic sets = part.HybridBodies;
        for (int i = 1; i <= (int)sets.Count; i++)
        {
            dynamic hit = FindIn(sets.Item(i), key);
            if (hit != null) return hit;
        }
        dynamic sk = FindSketch(part, key);  // task 51: showing / projecting TextFrame_Sketch1 found nothing
        if (sk != null) return sk;
        // run.log 12-25: the letters picked in the dialog came as "Body.3" / "Solid.1" (a body, a solid in a body):
        // the distance check of SplitKeeping could not find them
        dynamic bodies = null;
        try { bodies = part.Bodies; } catch (Exception) { }
        for (int i = 1; bodies != null && i <= (int)bodies.Count; i++)
        {
            dynamic b = bodies.Item(i);
            if (Convert.ToString(b.Name) == key) return b;
            foreach (string coll in new[] { "Shapes", "HybridShapes" })
            {
                dynamic items = null;
                try { items = coll == "Shapes" ? b.Shapes : b.HybridShapes; } catch (Exception) { }
                if (items == null) continue;
                for (int k = 1; k <= (int)items.Count; k++)
                    if (Convert.ToString(items.Item(k).Name) == key) return items.Item(k);
            }
        }
        throw new KbeException("零件中找不到几何元素：" + name + "（查基准面、几何图形集、草图和几何体；名称要和特征树一致）");
    }

    // A sketch by name: in the bodies, then in the geometrical sets (sketches made there).
    static dynamic FindSketch(dynamic part, string name)
    {
        try
        {
            dynamic bodies = part.Bodies;
            for (int i = 1; i <= (int)bodies.Count; i++)
            {
                dynamic sks = bodies.Item(i).Sketches;
                for (int k = 1; k <= (int)sks.Count; k++)
                    if (Convert.ToString(sks.Item(k).Name) == name) return sks.Item(k);
            }
        }
        catch (Exception) { }  // no bodies to look in
        dynamic sets = part.HybridBodies;
        for (int i = 1; i <= (int)sets.Count; i++)
        {
            try
            {
                dynamic sks = sets.Item(i).HybridSketches;
                for (int k = 1; k <= (int)sks.Count; k++)
                    if (Convert.ToString(sks.Item(k).Name) == name) return sks.Item(k);
            }
            catch (Exception) { }
        }
        return null;
    }

    // The sketch an element stands for (a sketch object or its name), else null.
    static dynamic AsSketch(dynamic part, object element)
    {
        string name = element as string;
        if (name != null) return IsBRepName(name) ? null : FindSketch(part, name.Trim());
        if (element == null || IsReference(element)) return null;
        try { object g = ((dynamic)element).GeometricElements; return g != null ? element : null; }
        catch (Exception) { return null; }
    }

    static dynamic FindIn(dynamic set, string name)
    {
        dynamic shapes = set.HybridShapes;
        for (int k = 1; k <= (int)shapes.Count; k++)
        {
            dynamic x = shapes.Item(k);
            if (Convert.ToString(x.Name) == name) return x;
        }
        dynamic children = set.HybridBodies;
        for (int k = 1; k <= (int)children.Count; k++)
        {
            dynamic hit = FindIn(children.Item(k), name);
            if (hit != null) return hit;
        }
        return null;
    }

    /// <summary>与平面 basePlane 平行、相距 offsetMm 的平面（basePlane 可以是 FindElement 找到的对象）。</summary>
    public static dynamic AddPlaneOffset(dynamic part, dynamic geoSet, dynamic basePlane, double offsetMm, string name)
    {
        dynamic pl = part.HybridShapeFactory.AddNewPlaneOffset(part.CreateReferenceFromObject(basePlane), offsetMm, false);
        geoSet.AppendHybridShape(pl);
        if (!string.IsNullOrEmpty(name)) pl.Name = name;
        return pl;
    }

    /// <summary>过点 point、垂直于直线 line 的平面。建旋转副时用它在转轴上做“与转轴垂直”的平面（两个零件各一个、经过同一点）。</summary>
    public static dynamic AddPlaneNormal(dynamic part, dynamic geoSet, dynamic line, dynamic point, string name)
    {
        dynamic pl = part.HybridShapeFactory.AddNewPlaneNormal(part.CreateReferenceFromObject(line), part.CreateReferenceFromObject(point));
        geoSet.AppendHybridShape(pl);
        if (!string.IsNullOrEmpty(name)) pl.Name = name;
        return pl;
    }

    // ---------- 测量 ----------

    /// <summary>两个组件中两个元素之间的最小距离（mm），如面到面、轴线到点。element 写法同 AddConstraint。</summary>
    public static double MeasureBetween(dynamic product, string instance1, string element1, string instance2, string element2)
    {
        dynamic m = Spa(product).GetMeasurable(ComponentRef(product, instance1, element1));
        return Convert.ToDouble(m.GetMinimumDistance(ComponentRef(product, instance2, element2)));
    }

    public sealed class MassProps
    {
        public double VolumeMm3;
        public double AreaMm2;
        public double MassKg;      // 取自零件的材料；没有赋材料时为 0
        public double[] CogMm;     // 重心，产品坐标系
        public double[] InertiaMatrix;  // 惯性矩阵 3×3（按行，kg·m²），读不到时为 null
    }

    /// <summary>组件实体（主几何体）的体积、表面积、质量和重心。质量要求零件已赋材料，否则为 0。</summary>
    public static MassProps GetMassProps(dynamic product, string instance)
    {
        dynamic comp = Component(product, instance);
        try { comp.ActivateDefaultShape(); } catch (Exception) { }
        dynamic spa = Spa(product);
        dynamic m = ComDispatch.For((object)spa.GetMeasurable(SolidRef(product, instance)));
        var r = new MassProps();
        r.VolumeMm3 = Convert.ToDouble(m.Volume) * 1e9;   // Volume / Area 是国际单位（m³ / m²）
        r.AreaMm2 = Convert.ToDouble(m.Area) * 1e6;
        object[] cog = new object[3];
        m.GetCOG(cog);                                    // 重心坐标是 mm
        r.CogMm = Doubles(cog);
        dynamic inertias = null, inertia = null;
        try
        {
            inertias = spa.Inertias;
            inertia = inertias.Add(comp);
            r.MassKg = Convert.ToDouble(inertia.Mass);
            object[] im = new object[9];
            dynamic di = ComDispatch.For((object)inertia);
            di.GetInertiaMatrix(im);
            r.InertiaMatrix = Doubles(im);
        }
        catch (Exception) { }
        finally { if (inertia != null) try { inertias.Remove(inertia.Name); } catch (Exception) { } }
        return r;
    }

    // ---------- 清理 ----------

    /// <summary>删除产品中名称以 prefix 开头的干涉对象、距离对象和分组（SaveInterference / SaveDistance 留下的），返回删除个数。
    /// prefix 不能为空，避免误删设计师自己建的分析。</summary>
    public static int RemoveKbeObjects(dynamic product, string prefix)
    {
        if (string.IsNullOrEmpty(prefix)) throw new KbeException("RemoveKbeObjects 需要名称前缀，如 \"Dist_\"");
        int n = 0;
        foreach (string kind in new[] { "Clashes", "Distances", "Groups" })
        {
            dynamic coll;
            try { coll = product.GetTechnologicalObject(kind); } catch (Exception) { continue; }
            var names = new System.Collections.Generic.List<string>();
            for (int i = 1; i <= (int)coll.Count; i++)
            {
                string name = Convert.ToString(coll.Item(i).Name);
                if (name.StartsWith(prefix, StringComparison.Ordinal)) names.Add(name);
            }
            foreach (string name in names)
            {
                try { coll.Remove(name); n++; } catch (Exception) { }
            }
        }
        return n;
    }
}

// ===================== 第二批扩充：补齐与 catia-v5-mcp-server 对照中缺少的操作（只用替身对象测过，真实 CATIA 上待验证） =====================
public static partial class Kbe
{
    // ---------- 通用 ----------

    static dynamic Ref(dynamic part, object obj)
    {
        if (obj == null) throw new KbeException("对象参数为空（传入的几何元素或特征不存在）");
        string name = obj as string;
        string from = PickedIn(name), into = "";
        try { into = Convert.ToString(part.Parent.Name); } catch (Exception) { }
        if (from != "" && into != "" && from != into)
            throw new KbeException("选中的元素在 " + from + " 中，现在是在 " + into + " 中建模：不能直接引用别的零件里的元素"
                + "（会生成缺少输入、无法更新的元素）。先用 Kbe.CopyToComponent 把它带链接复制到 " + into
                + "，再用复制出的元素；或者在 " + from + " 中建模。元素：" + name);
        if (name != null && System.Text.RegularExpressions.Regex.IsMatch(name.Trim(), "^" + ProximityPattern + "$",
            System.Text.RegularExpressions.RegexOptions.IgnoreCase))
            return NearestTopology(part, name.Trim());
        if (name != null && IsBRepName(name))
        {
            // 用户手选的面 / 边：选择集给出的名称（Selection_RSur:(Face:(Brp:(...)))...;GSMLine.73;Z0;G11486)）。
            // 在装配中编辑的零件里，直接用这个字符串建的引用会被建模方法拒绝（12-19 现场），依次改用：
            // 整个特征（选的就是特征本身，如直线、平面、单面提取）→ CATIA 自己保存的零件内形式 → 原字符串。
            dynamic r = BRepRef(part, name);
            if (r != null) return r;
            try { return part.CreateReferenceFromName(name); }
            catch (Exception e) { throw new KbeException("选中的元素不在这个零件里（装配中先取对应零件）：" + e.Message); }
        }
        if (name != null) obj = FindElement(part, name);
        else if (IsReference(obj)) return obj;  // a face / edge from Faces, Edges, FlangeSides...: CATIA refuses to wrap it again
        return part.CreateReferenceFromObject(obj);
    }

    // "face@x,y,z[@Body]" / "edge@...": the face / edge of the body (default the main body) through that point, as
    // catia-mcp resolves it (task 46: test inputs written this way reached the program). Exactly one within 0.05 mm.
    static dynamic NearestTopology(dynamic part, string token)
    {
        var m = System.Text.RegularExpressions.Regex.Match(token,
            @"^(face|edge)@\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*(?:@(.+))?$", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
        string kind = m.Groups[1].Value.ToLowerInvariant() == "face" ? "Face" : "Edge";
        double x = double.Parse(m.Groups[2].Value, System.Globalization.CultureInfo.InvariantCulture);
        double y = double.Parse(m.Groups[3].Value, System.Globalization.CultureInfo.InvariantCulture);
        double z = double.Parse(m.Groups[4].Value, System.Globalization.CultureInfo.InvariantCulture);
        string scope = m.Groups[5].Success ? m.Groups[5].Value.Trim() : "";
        dynamic body = null;
        if (scope != "")
        {
            try { body = part.Bodies.Item(scope); }
            catch (Exception) { body = FindElement(part, scope); }
        }
        var candidates = Topology(part, body, kind);
        if (candidates.Count == 0) throw new KbeException(token + "：" + (scope == "" ? "主几何体" : scope) + " 中没有" + (kind == "Face" ? "面" : "边"));
        dynamic probeSet = part.HybridBodies.Add();
        try
        {
            dynamic pt = part.HybridShapeFactory.AddNewPointCoord(x, y, z);
            probeSet.AppendHybridShape(pt);
            part.UpdateObject(pt);
            dynamic pm = Measurable(part, pt);
            object best = null;
            double bestD = double.MaxValue;
            int within = 0;
            foreach (object c in candidates)
            {
                double d;
                try { d = Convert.ToDouble(pm.GetMinimumDistance(c)); } catch (Exception) { continue; }
                if (d <= 0.05) within++;
                if (d < bestD) { bestD = d; best = c; }
            }
            if (best == null || bestD > 0.05)
                throw new KbeException(token + "：没有" + (kind == "Face" ? "面" : "边") + "经过这个点（最近的相距 "
                    + (best == null ? "?" : bestD.ToString("0.###")) + " mm），点要取在面 / 边上");
            if (within > 1) Log("NearestTopology: " + token + " 附近有 " + within + " 个" + kind + "，取最近的");
            return best;
        }
        finally { try { DeleteObject(part, probeSet); } catch (Exception) { } }
    }

    // A CATIA Reference (it has DisplayName; features and other objects do not). Task 34 (12-22): FlangeSides passed the
    // faces it found (References) to Extract, and CreateReferenceFromObject on them failed.
    static bool IsReference(object obj)
    {
        try { return ((dynamic)obj).DisplayName != null; }
        catch (Exception) { return false; }
    }

    static dynamic BRepRef(dynamic part, string name)
    {
        string label = name.StartsWith("Selection_", StringComparison.Ordinal) ? name.Substring(10) : name;
        var m = System.Text.RegularExpressions.Regex.Match(label, @";([^;()]+);Z\d+;G\d+\)$");
        if (!m.Success) return null;
        string internalName = m.Groups[1].Value;
        dynamic selecting = FeatureByInternalName(part, internalName);
        if (selecting != null && (System.Text.RegularExpressions.Regex.IsMatch(label, @"Brp:\(" + System.Text.RegularExpressions.Regex.Escape(internalName) + @"[;)]")
            || (label.StartsWith("RSur:", StringComparison.Ordinal) && internalName.StartsWith("GSMExtract", StringComparison.Ordinal))))
            return part.CreateReferenceFromObject(selecting);
        dynamic feature = selecting;
        if (feature == null)
        {
            var b = System.Text.RegularExpressions.Regex.Match(label, @"Brp:\(([^;()]+)[;)]");
            if (b.Success) feature = FeatureByInternalName(part, b.Groups[1].Value);
        }
        if (feature == null) return null;
        try
        {
            return part.CreateReferenceFromBRepName(label.Substring(0, m.Index)
                + ";WithPermanentBody;WithoutBuildError;WithSelectingFeatureSupport;MFBRepVersion_CXR29)", feature);
        }
        catch (Exception) { return null; }
    }

    static dynamic FeatureByInternalName(dynamic part, string internalName)
    {
        foreach (string n in new[] { internalName, internalName.StartsWith("GSM", StringComparison.Ordinal) ? internalName.Substring(3) : null })
        {
            if (n == null) continue;
            try { dynamic o = part.FindObjectByName(n); if (o != null) return o; }
            catch (Exception) { }
            try { return FindElement(part, n); }
            catch (Exception) { }
        }
        return null;
    }

    static bool IsBRepName(string s)
    {
        return s.IndexOf("Brp:(", StringComparison.Ordinal) > 0 && s.IndexOf(":(", StringComparison.Ordinal) > 0;
    }

    // Adds the new element to the set and builds it at once (12-23: elements CATIA could not build - an input missing,
    // e.g. a point on a curve without its curve - stayed in the tree and the whole part failed to update later). An
    // element that cannot be built is deleted and the error names it.
    static dynamic Finish(dynamic part, dynamic geoSet, dynamic shape, string name)
    {
        Append(geoSet, shape, FreeName(part, name));
        try { part.UpdateObject(shape); }
        catch (Exception e)
        {
            string label = KeepFailed(part, shape);
            throw new KbeException("“" + label + "”建不出来，已保留并停用（可在树中查看它的输入）：CATIA 不接受它的输入"
                + "（输入为空、类型不对，或是别的零件里的元素）：" + e.Message);
        }
        return shape;
    }

    // Designer 12-23: an element CATIA cannot build stays in the tree for the designer to see why, deactivated so the
    // part's later updates do not stop on it; the tree's problem elements go to the log.
    static string KeepFailed(dynamic part, dynamic shape)
    {
        string label = "";
        try { label = Convert.ToString(shape.Name); } catch (Exception) { }
        try { part.Inactivate(shape); } catch (Exception) { }
        LogTree(part, "“" + label + "”建不出来");
        return label;
    }

    /// <summary>查询：零件树中已停用或没有更新成功的元素（几何图形集、实体中的特征），每项“位置/名称：状态”，最多 max 项。
    /// 程序出错、给出提示时运行时自动把它记到日志。</summary>
    public static string[] TreeProblems(dynamic part, int max)
    {
        var found = new System.Collections.Generic.List<string>();
        try
        {
            dynamic bodies = part.Bodies;
            for (int i = 1; i <= (int)bodies.Count && found.Count < max; i++) TreeVisit(part, bodies.Item(i), "", found, max, true);
        }
        catch (Exception) { }
        try
        {
            dynamic sets = part.HybridBodies;
            for (int i = 1; i <= (int)sets.Count && found.Count < max; i++) TreeVisit(part, sets.Item(i), "", found, max, false);
        }
        catch (Exception) { }
        return found.ToArray();
    }

    static void TreeVisit(dynamic part, dynamic owner, string path, System.Collections.Generic.List<string> found, int max, bool body)
    {
        string here = path;
        try { here = path + Convert.ToString(owner.Name) + "/"; } catch (Exception) { }
        foreach (string coll in body ? new[] { "Shapes", "HybridShapes" } : new[] { "HybridShapes" })
        {
            try
            {
                dynamic items = coll == "Shapes" ? owner.Shapes : owner.HybridShapes;
                for (int i = 1; i <= (int)items.Count && found.Count < max; i++)
                {
                    dynamic x = items.Item(i);
                    string state = null;
                    try { if ((bool)part.IsInactive(x)) state = "已停用"; } catch (Exception) { }
                    try { if (state == null && !(bool)part.IsUpToDate(x)) state = "没有更新成功"; } catch (Exception) { }
                    if (state == null) continue;
                    string name = "?";
                    try { name = Convert.ToString(x.Name); } catch (Exception) { }
                    found.Add(here + name + "：" + state);
                }
            }
            catch (Exception) { }
        }
        try
        {
            dynamic sub = owner.HybridBodies;
            for (int i = 1; i <= (int)sub.Count && found.Count < max; i++) TreeVisit(part, sub.Item(i), here, found, max, false);
        }
        catch (Exception) { }
    }

    static string _lastTree;

    // The tree's problem elements in the log (on errors and messages); the same list again is logged as "同上".
    internal static void LogTree(dynamic part, string why)
    {
        try
        {
            if (part == null) part = ActivePart();
            string[] p = TreeProblems(part, 40);
            string text = p.Length == 0 ? "没有停用或未更新的元素" : "停用或未更新的元素 " + p.Length + " 个：\n  " + string.Join("\n  ", p);
            if (text == _lastTree) { Log("TREE（" + why + "）同上"); return; }
            _lastTree = text;
            Log("TREE（" + why + "）零件 " + Convert.ToString(part.Name) + " " + text);
        }
        catch (Exception e)
        {
            Log("TREE（" + why + "）读不出零件树：" + e.Message);
        }
    }

    static dynamic Append(dynamic geoSet, dynamic shape, string name)
    {
        geoSet.AppendHybridShape(shape);
        if (!string.IsNullOrEmpty(name)) shape.Name = name;
        return shape;
    }

    static dynamic Solid(dynamic part, dynamic feature, string name)
    {
        if (!string.IsNullOrEmpty(name)) feature.Name = FreeName(part, name);
        return feature;
    }

    static dynamic Selection(dynamic part)
    {
        return part.Parent.Selection;  // Part 的 Parent 是零件文档
    }

    // ---------- 文档 ----------

    /// <summary>新建零件文档，零件号 partNumber（空串时用 CATIA 默认名）。返回零件文档；零件是 返回值.Part。</summary>
    public static dynamic NewPart(string partNumber)
    {
        dynamic doc = Catia.Documents.Add("Part");
        if (!string.IsNullOrEmpty(partNumber))
        {
            try { doc.Part.Name = partNumber; doc.Product.PartNumber = partNumber; }
            catch (Exception e) { throw new KbeException("零件号 " + partNumber + " 设置失败（可能与已打开的文档重复）：" + e.Message); }
        }
        return doc;
    }

    /// <summary>新建装配文档，零件号 partNumber。返回装配文档；根产品是 返回值.Product。</summary>
    public static dynamic NewProduct(string partNumber)
    {
        dynamic doc = Catia.Documents.Add("Product");
        if (!string.IsNullOrEmpty(partNumber))
        {
            try { doc.Product.PartNumber = partNumber; }
            catch (Exception e) { throw new KbeException("零件号 " + partNumber + " 设置失败（可能与已打开的文档重复）：" + e.Message); }
        }
        return doc;
    }

    /// <summary>保存已有文件的文档（新文档要用 SaveAs）。</summary>
    public static void Save(dynamic document)
    {
        try { document.Save(); }
        catch (Exception e) { throw new KbeException("保存 " + Convert.ToString(document.Name) + " 失败（新文档请用 SaveAs）：" + e.Message); }
    }

    /// <summary>关闭文档；save 为 true 时先保存。不弹“是否保存”的确认框（save 为 false 时放弃修改）。</summary>
    public static void CloseDocument(dynamic document, bool save)
    {
        if (save) Save(document);
        dynamic catia = Catia;
        bool alerts = true;
        try { alerts = (bool)catia.DisplayFileAlerts; catia.DisplayFileAlerts = false; } catch (Exception) { }
        try { document.Close(); }
        finally { try { catia.DisplayFileAlerts = alerts; } catch (Exception) { } }
    }

    /// <summary>已打开文档的名称。</summary>
    public static System.Collections.Generic.List<string> ListDocuments()
    {
        var r = new System.Collections.Generic.List<string>();
        dynamic docs = Catia.Documents;
        for (int i = 1; i <= (int)docs.Count; i++) r.Add(Convert.ToString(docs.Item(i).Name));
        return r;
    }

    // ---------- 装配 ----------

    /// <summary>把组件平移 (dx, dy, dz) mm（产品坐标系，相对当前位置）。</summary>
    public static void TranslateComponent(dynamic product, string instance, double dx, double dy, double dz)
    {
        double[] p = GetPosition(product, instance);
        p[9] += dx; p[10] += dy; p[11] += dz;
        SetPosition(product, instance, p);
    }

    /// <summary>装配中把零件组件 sourceInstance 的元素（树上的名称）复制到组件 targetInstance 的几何图形集 geoSetName
    /// （没有则新建），作为结果粘贴（link 为 true 时保持与源的链接）。返回粘贴出的元素名称。检具设计常用：
    /// 先把产品的曲面 / 边复制到检具零件，再在检具零件上加工。</summary>
    public static System.Collections.Generic.List<string> CopyToComponent(dynamic product, string sourceInstance, string[] elements,
        string targetInstance, string geoSetName, bool link)
    {
        if (elements == null || elements.Length == 0) throw new KbeException("要复制的元素为空");
        dynamic src = Component(product, sourceInstance).ReferenceProduct.Parent.Part;
        dynamic dst = Component(product, targetInstance).ReferenceProduct.Parent.Part;
        var objs = new System.Collections.Generic.List<object>();
        foreach (string e in elements) objs.Add(FindElement(src, e));
        dynamic set = GetOrCreateGeoSet(dst, geoSetName);
        var before = new System.Collections.Generic.HashSet<string>();
        for (int i = 1; i <= (int)set.HybridShapes.Count; i++) before.Add(Convert.ToString(set.HybridShapes.Item(i).Name));
        dynamic sel = product.Parent.Selection;  // 装配文档的选择集
        try
        {
            sel.Clear();
            foreach (object o in objs) sel.Add(o);
            sel.Copy();
            sel.Clear();
            sel.Add(set);
            sel.PasteSpecial(link ? "CATPrtResult" : "CATPrtResultWithOutLink");
        }
        catch (Exception e) { throw new KbeException("复制到 " + targetInstance + " 失败：" + e.Message); }
        finally { try { sel.Clear(); } catch (Exception) { } }
        Update(dst);
        var r = new System.Collections.Generic.List<string>();
        for (int i = 1; i <= (int)set.HybridShapes.Count; i++)
        {
            string n = Convert.ToString(set.HybridShapes.Item(i).Name);
            if (!before.Contains(n)) r.Add(n);
        }
        return r;
    }

    /// <summary>装配下一层组件的实例名。</summary>
    public static System.Collections.Generic.List<string> ListComponents(dynamic product)
    {
        var r = new System.Collections.Generic.List<string>();
        dynamic ps = product.Products;
        for (int i = 1; i <= (int)ps.Count; i++) r.Add(Convert.ToString(ps.Item(i).Name));
        return r;
    }

    public sealed class ConstraintInfo
    {
        public string Name;
        public int Type;      // CatConstraintType：0 固定、1 偏移、2 相合、6 角度、20 面接触 ...
        public int Status;    // CatConstraintStatus：0 正常，其余为未满足 / 断开等
        public double Value;  // 偏移 mm、角度度；没有数值的约束为 NaN
    }

    /// <summary>装配约束清单（名称、类型、状态、数值），核对约束是否建好时用。</summary>
    public static System.Collections.Generic.List<ConstraintInfo> ListConstraints(dynamic product)
    {
        var r = new System.Collections.Generic.List<ConstraintInfo>();
        dynamic csts = product.Connections("CATIAConstraints");
        for (int i = 1; i <= (int)csts.Count; i++)
        {
            dynamic c = csts.Item(i);
            var ci = new ConstraintInfo { Name = Convert.ToString(c.Name), Value = double.NaN };
            try { ci.Type = (int)c.Type; } catch (Exception) { }
            try { ci.Status = (int)c.Status; } catch (Exception) { }
            try { ci.Value = Convert.ToDouble(c.Dimension.Value); } catch (Exception) { }
            r.Add(ci);
        }
        return r;
    }

    // ---------- 运动机构 ----------

    /// <summary>DMU Kinematics 移动副（直线运动）：两个零件各一条沿运动方向的直线和一个平行于运动方向的平面，自动加长度命令。
    /// 之后用 DriveLength 驱动。元素写法同 AddRevoluteJoint。</summary>
    public static dynamic AddPrismaticJoint(dynamic mechanism, dynamic product,
        string fixedInstance, string fixedLine, string fixedPlane, string movingInstance, string movingLine, string movingPlane)
    {
        foreach (string s in new[] { fixedLine, fixedPlane, movingLine, movingPlane })
            if (string.IsNullOrEmpty(s)) throw new KbeException("移动副需要两个零件各一条直线和一个平面");
        object[] refs = {
            ComponentRef(product, fixedInstance, fixedLine), ComponentRef(product, movingInstance, movingLine),
            ComponentRef(product, fixedInstance, fixedPlane), ComponentRef(product, movingInstance, movingPlane) };
        dynamic joint;
        try { joint = mechanism.AddJoint("CATKinPrismaticJoint", refs); }
        catch (Exception e) { throw new KbeException("建移动副失败：" + e.Message + "（检查：两条直线共线、两个平面重合，都是独立的线框元素）"); }
        try { mechanism.AddCommand("CATKinLengthCmd", joint); }
        catch (Exception e) { throw new KbeException("给移动副加长度命令失败：" + e.Message); }
        return joint;
    }

    /// <summary>把机构的长度命令设为 mm 并更新（绝对值，从建立移动副时的位置算起）。机构只有一个命令时用。</summary>
    public static void DriveLength(dynamic mechanism, double mm)
    {
        DriveCommands(mechanism, new[] { mm });
    }

    /// <summary>机构有多个命令时，按命令顺序一次给出所有值（角度为度、长度为 mm）并更新。</summary>
    public static void DriveCommands(dynamic mechanism, double[] values)
    {
        object[] v = new object[values.Length];
        for (int i = 0; i < values.Length; i++) v[i] = values[i];
        try { mechanism.PutCommandValues(v); mechanism.Update(); }
        catch (Exception e) { throw new KbeException("驱动机构失败（值的个数要与命令个数相同）：" + e.Message); }
    }

    /// <summary>机构中运动副的名称。</summary>
    public static System.Collections.Generic.List<string> ListJoints(dynamic mechanism)
    {
        var r = new System.Collections.Generic.List<string>();
        dynamic js = mechanism.Joints;
        for (int i = 1; i <= (int)js.Count; i++) r.Add(Convert.ToString(js.Item(i).Name));
        return r;
    }

    // ---------- 知识工程 ----------

    /// <summary>新建或修改整数参数。</summary>
    public static dynamic SetInteger(dynamic part, string name, int value)
    {
        dynamic p = FindParam(part, name);
        if (p == null) p = part.Parameters.CreateInteger(name, value);
        else p.Value = value;
        return p;
    }

    /// <summary>新建或修改字符串参数。</summary>
    public static dynamic SetString(dynamic part, string name, string value)
    {
        dynamic p = FindParam(part, name);
        if (p == null) p = part.Parameters.CreateString(name, value);
        else p.Value = value;
        return p;
    }

    /// <summary>新建或修改布尔参数。</summary>
    public static dynamic SetBoolean(dynamic part, string name, bool value)
    {
        dynamic p = FindParam(part, name);
        if (p == null) p = part.Parameters.CreateBoolean(name, value);
        else p.Value = value;
        return p;
    }

    public sealed class RelationInfo
    {
        public string Name;
        public string Body;     // 公式表达式 / 规则脚本；读不到时为空
        public string Comment;
    }

    /// <summary>零件中的关系：公式、规则、检查、设计表。</summary>
    public static System.Collections.Generic.List<RelationInfo> ListRelations(dynamic part)
    {
        var r = new System.Collections.Generic.List<RelationInfo>();
        dynamic rels = part.Relations;
        for (int i = 1; i <= (int)rels.Count; i++)
        {
            dynamic x = rels.Item(i);
            var ri = new RelationInfo { Name = Convert.ToString(x.Name), Body = "", Comment = "" };
            try { ri.Body = Convert.ToString(x.Value); } catch (Exception) { }
            try { ri.Comment = Convert.ToString(x.Comment); } catch (Exception) { }
            r.Add(ri);
        }
        return r;
    }

    /// <summary>删除关系（公式、规则、检查、设计表），name 是 ListRelations 给出的名称。</summary>
    public static void DeleteRelation(dynamic part, string name)
    {
        try { part.Relations.Remove(name); }
        catch (Exception e) { throw new KbeException("删除关系 " + name + " 失败：" + e.Message); }
    }

    /// <summary>设计表：从 Excel / 文本表格（设计师电脑上的绝对路径）建立，并把列 columns[i] 关联到参数 parameters[i]；
    /// 之后用 SetDesignTableRow 选行（配置）。返回设计表。</summary>
    public static dynamic AddDesignTable(dynamic part, string name, string sheetPath, string[] columns, string[] parameters)
    {
        if (!System.IO.File.Exists(sheetPath)) throw new KbeException("设计表文件不存在：" + sheetPath);
        if (columns == null || parameters == null || columns.Length != parameters.Length)
            throw new KbeException("设计表的列名和参数名要一一对应");
        dynamic dt;
        try { dt = part.Relations.CreateDesignTable(name, "", false, sheetPath); }
        catch (Exception e) { throw new KbeException("建设计表失败：" + sheetPath + "（" + e.Message + "）"); }
        for (int i = 0; i < columns.Length; i++)
        {
            try { dt.AddAssociation(Param(part, parameters[i]), columns[i]); }
            catch (KbeException) { throw; }
            catch (Exception e) { throw new KbeException("设计表列 " + columns[i] + " 关联参数 " + parameters[i] + " 失败：" + e.Message); }
        }
        return dt;
    }

    /// <summary>设计表选用第 row 行（从 1 开始）并更新零件。</summary>
    public static void SetDesignTableRow(dynamic part, dynamic designTable, int row)
    {
        designTable.Configuration = row;
        Update(part);
    }

    // ---------- 测量 ----------

    /// <summary>零件内两个元素之间的最小距离（mm）；元素可以是对象或 FindElement 能找到的名称。</summary>
    public static double MeasureInPart(dynamic part, object element1, object element2)
    {
        string why;
        try { return Gap(part, element1, element2); }
        catch (Exception e) { why = e.Message; }
        // CATIA may refuse one direction and take the other (V5R34 SP6, 12-27: edge to face fails, point to face works),
        // and an element built but not updated has nothing to measure yet
        foreach (object x in new[] { element1, element2 })
            if (x != null && !(x is string) && !IsReference(x)) { try { part.UpdateObject((dynamic)x); } catch (Exception) { } }
        for (int k = 0; k < 2; k++)
        {
            try
            {
                double d = k == 0 ? Gap(part, element1, element2) : Gap(part, element2, element1);
                Log("测距：" + Describe(element1) + " 到 " + Describe(element2) + " 第一次量不出（" + why + "），"
                    + (k == 0 ? "更新元素" : "交换两个元素") + "后量得 " + d.ToString("0.####") + " mm");
                return d;
            }
            catch (Exception) { }
        }
        throw new KbeException("CATIA 量不出 " + Describe(element1) + " 到 " + Describe(element2)
            + " 的距离，交换方向也不行（元素未更新、建失败或没有几何？）：" + why);
    }

    static double Gap(dynamic part, object from, object to)
    {
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        return Convert.ToDouble(spa.GetMeasurable(Ref(part, SolidOwner(part, from, true)))
            .GetMinimumDistance(Ref(part, SolidOwner(part, to, true))));
    }

    /// <summary>零件主几何体的包围盒 {xmin, ymin, zmin, xmax, ymax, zmax}（mm），由实体所有顶点求得：
    /// 平面围成的实体是精确的，曲面可能超出顶点范围；完全由曲面围成（没有顶点）时报错。</summary>
    public static double[] BoundingBox(dynamic part)
    {
        dynamic body = part.MainBody;
        dynamic sel = Selection(part);
        var refs = new System.Collections.Generic.List<object>();
        try
        {
            sel.Clear();
            sel.Add(body);
            sel.Search("Topology.Vertex,sel");
            for (int i = 1; i <= (int)sel.Count && i <= 2000; i++) refs.Add(sel.Item(i).Reference);
        }
        finally { try { sel.Clear(); } catch (Exception) { } }
        if (refs.Count == 0) throw new KbeException("主几何体没有顶点（完全由曲面围成或为空），求不出包围盒");
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        double[] b = { double.MaxValue, double.MaxValue, double.MaxValue, double.MinValue, double.MinValue, double.MinValue };
        foreach (object r in refs)
        {
            dynamic m = ComDispatch.For((object)spa.GetMeasurable(r));
            object[] p = new object[3];
            m.GetPoint(p);
            for (int k = 0; k < 3; k++)
            {
                double v = Convert.ToDouble(p[k]);
                b[k] = Math.Min(b[k], v);
                b[k + 3] = Math.Max(b[k + 3], v);
            }
        }
        return b;
    }

    // ---------- 查询：读回线框 / 曲面元素 ----------

    // The body holding a solid feature (by name or object), else the element itself. Measuring the feature "Solid.1" of
    // Body.3 gave the volume and centre of gravity of PartBody (assistant logs 12-26 / 12-27); the body measures right.
    // Same as catia-mcp's refs.solid_owner. namesOnly: an object is measured as given (a thick just built).
    static object SolidOwner(dynamic part, object element, bool namesOnly)
    {
        string name = element as string;
        if (element == null || (name == null && (namesOnly || IsReference(element)))) return element;
        try
        {
            if (name == null) name = Convert.ToString(((dynamic)element).Name);
            dynamic bodies = part.Bodies;
            object owner = null;
            for (int i = 1; i <= (int)bodies.Count; i++)
            {
                dynamic b = bodies.Item(i);
                if (Convert.ToString(b.Name) == name) return (object)b;
                dynamic shapes = b.Shapes;
                for (int k = 1; owner == null && k <= (int)shapes.Count; k++)
                    if (Convert.ToString(shapes.Item(k).Name) == name) owner = (object)b;
            }
            return owner ?? element;
        }
        catch (Exception) { return element; }
    }

    static dynamic Measurable(dynamic part, object element)
    {
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        // A feature just built (Finish does not update) has no geometry yet: measuring it fails with an opaque
        // "GetPointsOnCurve failed" (task 35). Update it first; references (faces / edges) and names are left alone.
        if (!(element is string)) { try { part.UpdateObject(element); } catch (Exception) { } }
        try { return ComDispatch.For((object)spa.GetMeasurable(Ref(part, SolidOwner(part, element, true)))); }
        catch (Exception e) { throw new KbeException("测不了 " + Describe(element) + "（未更新、建失败或不是几何元素）：" + e.Message); }
    }

    static string Describe(object element)
    {
        string s = element as string;
        if (s != null) return s;
        var many = element as object[];
        if (many != null) return string.Join("、", Array.ConvertAll(many, x => Describe(x)));
        try { return Convert.ToString(((dynamic)element).Name); } catch (Exception) { return "元素"; }
    }

    /// <summary>点的坐标 {x, y, z}（mm）；element 是点对象或名称。</summary>
    public static double[] GetPointCoords(dynamic part, object element)
    {
        dynamic m = Measurable(part, element);
        object[] p = new object[3];
        m.GetPoint(p);
        return Doubles(p);
    }

    /// <summary>曲线 / 直线 / 边的长度（mm）。</summary>
    public static double GetLength(dynamic part, object element)
    {
        return Convert.ToDouble(Measurable(part, element).Length);
    }

    /// <summary>曲线的起点、中点、终点 {x1,y1,z1, xm,ym,zm, x2,y2,z2}（mm）。</summary>
    public static double[] GetCurveEnds(dynamic part, object element)
    {
        dynamic m = Measurable(part, element);
        object[] p = new object[9];
        try { m.GetPointsOnCurve(p); }
        catch (Exception e)
        {
            throw new KbeException("读不出 " + Describe(element) + " 的端点（建失败、输入不对，或不是一条曲线）：" + e.Message);
        }
        return Doubles(p);
    }

    /// <summary>元素的重心 {x, y, z}（mm）：实体（Body 或其中的特征）为体积重心，曲面为面积重心，曲线为长度重心。
    /// 例如求文字实体所在一侧：Kbe.AddPoint 在文字重心建点，再用 SurfaceNormalToward(曲面, 该点) 取指向文字一侧的法向。</summary>
    public static double[] GetCog(dynamic part, object element)
    {
        try { return Cog(Measurable(part, SolidOwner(part, element, false))); }
        catch (Exception e) { throw new KbeException("读不到 " + Describe(element) + " 的重心：" + e.Message); }
    }

    /// <summary>曲面 / 面的面积（mm²）。</summary>
    public static double GetArea(dynamic part, object element)
    {
        try { return Convert.ToDouble(Measurable(part, element).Area) * 1e6; }  // Area 是 m²
        catch (Exception e)
        {
            // task 45: "The method Area failed" on a joined support surface that had been built; the faces of the
            // element are measured one by one instead
            object obj = element is string && !IsBRepName((string)element) ? FindElement(part, (string)element) : element;
            System.Collections.Generic.List<object> faces = null;
            try { faces = Topology(part, obj, "Face"); } catch (Exception) { }
            if (faces == null || faces.Count == 0) throw new KbeException("测不了面积：" + Describe(element) + "：" + e.Message);
            double sum = 0;
            foreach (object f in faces) sum += Convert.ToDouble(Measurable(part, f).Area) * 1e6;
            Log("GetArea: " + Describe(element) + " 整体测面积失败，按 " + faces.Count + " 个面逐个测");
            return sum;
        }
    }

    /// <summary>平面（或平的面）的单位法向 {nx, ny, nz}；不是平面时报错。</summary>
    public static double[] GetPlaneNormal(dynamic part, object element)
    {
        dynamic m = Measurable(part, element);
        object[] a = new object[9];
        try { m.GetPlane(a); }
        catch (Exception e) { throw new KbeException(Describe(element) + " 不是平面：" + e.Message); }
        double[] v = Doubles(a);
        double nx = v[4] * v[8] - v[5] * v[7], ny = v[5] * v[6] - v[3] * v[8], nz = v[3] * v[7] - v[4] * v[6];
        double n = Math.Sqrt(nx * nx + ny * ny + nz * nz);
        if (n == 0) throw new KbeException(Describe(element) + " 的平面方向读不出来");
        return new double[] { nx / n, ny / n, nz / n };
    }

    /// <summary>直线的单位方向 {dx, dy, dz}（由起点指向终点）。</summary>
    public static double[] GetLineDirection(dynamic part, object element)
    {
        double[] e = GetCurveEnds(part, element);
        double dx = e[6] - e[0], dy = e[7] - e[1], dz = e[8] - e[2];
        double n = Math.Sqrt(dx * dx + dy * dy + dz * dz);
        if (n == 0) throw new KbeException(Describe(element) + " 是闭合曲线或长度为 0，没有方向");
        return new double[] { dx / n, dy / n, dz / n };
    }

    public sealed class ShapeInfo
    {
        public string Name;
        public string GeoSet;   // 所在几何图形集
        public System.Collections.Generic.Dictionary<string, double> Values =
            new System.Collections.Generic.Dictionary<string, double>();   // Radius、Pitch、Offset、Angle、Ratio、X/Y/Z…
        public System.Collections.Generic.Dictionary<string, string> Inputs =
            new System.Collections.Generic.Dictionary<string, string>();   // 属性 → 输入元素名称
    }

    static readonly string[] ShapeValueProps = {
        "X", "Y", "Z", "Ratio", "Distance", "Offset", "Angle", "Radius", "FirstRadius", "SecondRadius",
        "Pitch", "Height", "StartingAngle", "BeginOffset", "EndOffset", "Length", "Tolerance",
        "XRatio", "YRatio", "ZRatio", "PropagationType", "Orientation", "Type", "FirstLimitType", "SecondLimitType" };
    static readonly string[] ShapeInputProps = {
        "Point", "Point1", "Point2", "Curve", "Curve1", "Curve2", "Support", "Surface", "Plane", "Line", "Axis",
        "Center", "Direction", "Element", "Elem", "ElemToExtract", "FirstElem", "SecondElem", "FirstSupport",
        "SecondSupport", "Boundary", "Origin", "Reference", "Spine" , "FirstUptoElement", "SecondUptoElement" };

    /// <summary>读回线框 / 曲面元素的定义：数值参数（半径、螺距、偏移、角度、比例、坐标…，该类型有哪些读哪些）
    /// 和输入元素名称。element 是对象或名称。几何量用 GetPointCoords / GetLength / GetArea / GetPlaneNormal。</summary>
    public static ShapeInfo InspectShape(dynamic part, object element)
    {
        dynamic obj = element is string ? FindElement(part, (string)element) : element;
        ComDispatch d = ComDispatch.For(obj is ComDispatch ? ((ComDispatch)obj).Raw : (object)obj);
        var info = new ShapeInfo { Name = Convert.ToString(d.Get("Name")), GeoSet = "" };
        try { info.GeoSet = Convert.ToString(((dynamic)d).Parent.Parent.Name); } catch (Exception) { }
        foreach (string prop in ShapeValueProps)
        {
            try
            {
                object v = d.Get(prop);
                ComDispatch c = v as ComDispatch;
                if (c != null) v = c.Get("Value");   // Length / Angle / RealParam 对象
                if (v is bool || v == null) continue;
                if (v is int || v is short || v is double || v is float || v is long)
                    info.Values[prop] = Convert.ToDouble(v);
            }
            catch (Exception) { }
        }
        foreach (string prop in ShapeInputProps)
        {
            try
            {
                ComDispatch c = d.Get(prop) as ComDispatch;
                if (c == null) continue;
                string n = "";
                try { n = Convert.ToString(c.Get("DisplayName")); } catch (Exception) { }
                if (string.IsNullOrEmpty(n)) n = Convert.ToString(c.Get("Name"));
                if (!string.IsNullOrEmpty(n)) info.Inputs[prop] = n;
            }
            catch (Exception) { }
        }
        return info;
    }

    /// <summary>几何图形集里的元素名称（按树顺序，不含子集）。</summary>
    public static System.Collections.Generic.List<string> ListGeoSetElements(dynamic part, string geoSetName)
    {
        dynamic set = FindGeoSet(part, geoSetName);
        if (set == null) throw new KbeException("没有几何图形集 " + geoSetName);
        var r = new System.Collections.Generic.List<string>();
        dynamic shapes = set.HybridShapes;
        for (int i = 1; i <= (int)shapes.Count; i++) r.Add(Convert.ToString(shapes.Item(i).Name));
        return r;
    }

    // ---------- 线框与曲面 ----------

    /// <summary>过点 point、沿方向 (dx, dy, dz) 长 lengthMm 的直线。</summary>
    public static dynamic AddLinePtDir(dynamic part, dynamic geoSet, object point, double dx, double dy, double dz, double lengthMm, string name)
    {
        dynamic f = part.HybridShapeFactory;
        dynamic dir = f.AddNewDirectionByCoord(dx, dy, dz);
        return Finish(part, geoSet, f.AddNewLinePtDir(Ref(part, point), dir, 0.0, lengthMm, false), name);
    }

    /// <summary>过点 point、沿方向 direction（直线、平面的法向或 double[3]）的无限长直线：与曲面求交时不会因直线太短而交不到（任务 51：
    /// 设计师选的文字方向是有限长的，先做无限长直线再与后盖相交）。查询：GetLineDirection。</summary>
    public static dynamic AddLineInfinite(dynamic part, dynamic geoSet, object point, object direction, string name)
    {
        double[] d = DirectionOf(part, direction);
        dynamic f = part.HybridShapeFactory;
        // ±50 m: if CATIA takes no infinite type the line still reaches the panel (task 56: no LengthType property)
        dynamic line = f.AddNewLinePtDir(Ref(part, point), f.AddNewDirectionByCoord(d[0], d[1], d[2]), -50000.0, 50000.0, false);
        bool infinite = false;
        try { line.SetLengthType(1); infinite = true; }  // catLengthTypeInfinite
        catch (Exception)
        {
            try { line.LengthType = 1; infinite = true; }
            catch (Exception) { }
        }
        if (!infinite) Log("直线 " + (name ?? "") + "：CATIA 不接受无限长类型，改为两侧各 50 m 的直线");
        return Finish(part, geoSet, line, name);
    }

    /// <summary>三点平面。</summary>
    public static dynamic AddPlane3Points(dynamic part, dynamic geoSet, object p1, object p2, object p3, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlane3Points(Ref(part, p1), Ref(part, p2), Ref(part, p3)), name);
    }

    /// <summary>过各点的样条线（points 为点对象或名称，按顺序）。</summary>
    public static dynamic AddSpline(dynamic part, dynamic geoSet, object[] points, string name)
    {
        if (points == null || points.Length < 2) throw new KbeException("样条线至少要 2 个点");
        dynamic sp = part.HybridShapeFactory.AddNewSpline();
        foreach (object p in points) sp.AddPoint(Ref(part, p));
        return Finish(part, geoSet, sp, name);
    }

    /// <summary>圆心 center、支持面 support（平面）上半径 radiusMm 的整圆。</summary>
    public static dynamic AddCircle(dynamic part, dynamic geoSet, object center, object support, double radiusMm, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewCircleCtrRad(Ref(part, center), Ref(part, support), false, radiusMm), name);
    }

    /// <summary>把点或曲线沿法向投影到支持面上。</summary>
    public static dynamic Project(dynamic part, dynamic geoSet, object element, object support, string name)
    {
        if (AsSketch(part, element) != null) element = SketchToCurve(part, geoSet, element, null);  // task 51
        dynamic pr = part.HybridShapeFactory.AddNewProject(Ref(part, element), Ref(part, support));
        try { pr.Normal = true; } catch (Exception) { }
        return Finish(part, geoSet, pr, name);
    }

    /// <summary>把草图变成空间曲线（投影、分割、接合用：CATIA 不直接投影草图，任务 51）：只有直线的草图（如文字框）按草图中各直线的
    /// 端点在空间重建直线再接合成一条曲线（相邻直线共用角点；点和直线隐藏保留在 name_Pieces）；建不出来时停止并报告是哪一段，
    /// 不再改用草图的基准曲线（设计师 12-24：那样的副本投影后为空或只剩一段）。含圆弧等时做成隔离副本（Datum）。name 为空时用 草图名_Curve。
    /// 查询：MeasureLength / GetCurveEnds。</summary>
    public static dynamic SketchToCurve(dynamic part, dynamic geoSet, object sketch, string name)
    {
        dynamic sk = AsSketch(part, sketch);
        if (sk == null) throw new KbeException("不是草图：" + Describe(sketch));
        string label = string.IsNullOrEmpty(name) ? Convert.ToString(sk.Name) + "_Curve" : name;
        double[] a = SketchAxis(sk);
        var segs = new System.Collections.Generic.List<double[]>();
        var segNames = new System.Collections.Generic.List<string>();
        bool other = false;
        dynamic els = sk.GeometricElements;
        for (int i = 1; i <= (int)els.Count; i++)
        {
            dynamic e = els.Item(i);
            bool construction = false;
            try { construction = (bool)e.Construction; } catch (Exception) { }
            if (construction) continue;
            object[] ends = new object[4];
            try { e.GetEndPoints(ends); }
            catch (Exception) { continue; }  // points, the sketch axes
            bool curved = false;
            try { object r = e.Radius; curved = r != null; } catch (Exception) { }
            try { object r = e.MajorRadius; curved = curved || r != null; } catch (Exception) { }
            if (curved) { other = true; continue; }
            double[] xy = Doubles(ends);
            if (AllZero(xy)) xy = FilledByScript(e, "GetEndPoints", 4) ?? xy;  // task 66: the out-array came back empty
            var seg = new double[6];
            for (int k = 0; k < 3; k++)
            {
                seg[k] = a[k] + xy[0] * a[3 + k] + xy[1] * a[6 + k];
                seg[3 + k] = a[k] + xy[2] * a[3 + k] + xy[3] * a[6 + k];
            }
            if (Dist3(seg, 0, seg, 3) < 1e-6) continue;  // a zero-length line
            segs.Add(seg);
            string en = "";
            try { en = Convert.ToString(e.Name); } catch (Exception) { }
            segNames.Add(en);
        }
        string what = "草图 " + Convert.ToString(sk.Name);
        if (other)  // arcs / splines: only CATIA's own copy keeps them (not used for the lettering frames)
        {
            Log(what + " 含圆弧或样条，做成草图的基准曲线副本 " + label);
            dynamic datum = part.HybridShapeFactory.AddNewCurveDatum(part.CreateReferenceFromObject(sk));
            return Built(part, Finish(part, geoSet, datum, label), what + " 的空间副本");
        }
        if (segs.Count == 0) throw new KbeException(what + " 中没有直线，无法转成空间曲线");
        // Designer 12-24: the datum copy of the sketch projected to nothing or to one open piece, and is no longer used
        // as a fallback: a failure here stops with the piece that failed. The lines meeting at a corner share one
        // point (a rectangle: 4 points, 4 lines), so the join is connected by construction; a line touching no other
        // one (e.g. a reference line of the sketch) is left out and logged.
        var corners = new System.Collections.Generic.List<double[]>();
        var ends2 = new int[segs.Count, 2];
        for (int k = 0; k < segs.Count; k++)
            for (int t = 0; t < 2; t++)
            {
                int at = -1;
                for (int c = 0; c < corners.Count && at < 0; c++) if (Dist3(corners[c], 0, segs[k], 3 * t) < 1e-4) at = c;
                if (at < 0) { corners.Add(new[] { segs[k][3 * t], segs[k][3 * t + 1], segs[k][3 * t + 2] }); at = corners.Count - 1; }
                ends2[k, t] = at;
            }
        var degree = new int[corners.Count];
        for (int k = 0; k < segs.Count; k++) { degree[ends2[k, 0]]++; degree[ends2[k, 1]]++; }
        var keep = new System.Collections.Generic.List<int>();
        for (int k = 0; k < segs.Count; k++)
        {
            if (segs.Count > 1 && degree[ends2[k, 0]] == 1 && degree[ends2[k, 1]] == 1)
            {
                Log(what + " 的直线“" + segNames[k] + "”与其他直线都不相连，不放进空间曲线");
                continue;
            }
            keep.Add(k);
        }
        var kept = new int[corners.Count];
        foreach (int k in keep) { kept[ends2[k, 0]]++; kept[ends2[k, 1]]++; }
        int open = 0;
        foreach (int d in kept) if (d == 1) open++;
        dynamic pieces = ProcessSet(part, label + "_Pieces");
        var made = new dynamic[corners.Count];
        var lines = new object[keep.Count];
        try
        {
            for (int n = 0; n < keep.Count; n++)
            {
                int k = keep[n];
                string at = what + " 第 " + (k + 1) + " 条直线（" + segNames[k] + "）的";
                for (int t = 0; t < 2; t++)
                {
                    int c = ends2[k, t];
                    if (made[c] == null)
                        made[c] = Built(part, AddPoint(part, pieces, corners[c][0], corners[c][1], corners[c][2], label + "_P" + (c + 1)),
                            at + (t == 0 ? "起点" : "终点"));
                }
                lines[n] = Built(part, AddLine(part, keep.Count == 1 ? geoSet : pieces, made[ends2[k, 0]], made[ends2[k, 1]],
                    keep.Count == 1 ? label : label + "_L" + (n + 1)), at + "空间直线");
            }
        }
        finally { HideQuietly(part, pieces); }
        Log(what + " 转空间曲线：" + keep.Count + " 条直线、" + corners.Count + " 个角点" + (open > 0 ? "（不封闭）" : "（封闭）")
            + " → " + label);
        if (keep.Count == 1) return lines[0];
        return Join(part, geoSet, lines, label);
    }

    static double Dist3(double[] p, int i, double[] q, int j)
    {
        double dx = p[i] - q[j], dy = p[i + 1] - q[j + 1], dz = p[i + 2] - q[j + 2];
        return Math.Sqrt(dx * dx + dy * dy + dz * dz);
    }

    /// <summary>把点、曲线或整个草图沿方向 direction（直线、平面的法向或 double[3]）投影到支持面上（direction 为 null 时沿法向）。
    /// 文字框：草图 2 / 3 沿草图平面的法向投影到后盖。查询：读投影结果的端点 / 长度（GetCurveEnds、MeasureLength）。</summary>
    public static dynamic ProjectAlong(dynamic part, dynamic geoSet, object element, object support, object direction, string name)
    {
        if (AsSketch(part, element) != null) element = SketchToCurve(part, geoSet, element, null);  // task 51
        if (direction == null) return Project(part, geoSet, element, support, name);
        double[] d = DirectionOf(part, direction);
        dynamic f = part.HybridShapeFactory;
        dynamic pr = f.AddNewProject(Ref(part, element), Ref(part, support));
        pr.Normal = false;
        pr.Direction = f.AddNewDirectionByCoord(d[0], d[1], d[2]);  // a HybridShapeDirection, not a Reference (task 49)
        return Finish(part, geoSet, pr, name);
    }

    /// <summary>两个元素的相交（面与面得曲线，线与面得点）。</summary>
    public static dynamic Intersect(dynamic part, dynamic geoSet, object element1, object element2, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewIntersection(Ref(part, element1), Ref(part, element2)), name);
    }

    /// <summary>多截面曲面：sections 按顺序（至少 2 个），guides 可以为 null。</summary>
    public static dynamic AddLoft(dynamic part, dynamic geoSet, object[] sections, object[] guides, string name)
    {
        if (sections == null || sections.Length < 2) throw new KbeException("多截面曲面至少要 2 个截面");
        dynamic lf = part.HybridShapeFactory.AddNewLoft();
        foreach (object s in sections) lf.AddSectionToLoft(Ref(part, s), 1, Nothing);
        if (guides != null) foreach (object g in guides) lf.AddGuide(Ref(part, g));
        return Finish(part, geoSet, lf, name);
    }

    /// <summary>扫掠：轮廓 profile 沿引导线 guide（显式扫掠）。</summary>
    public static dynamic AddSweep(dynamic part, dynamic geoSet, object profile, object guide, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewSweepExplicit(Ref(part, profile), Ref(part, guide)), name);
    }

    /// <summary>直线扫掠（参考曲面）：沿导线 guide 扫一条与曲面 surface 成 angle 度的直线（90 = 垂直于曲面），
    /// 导线两侧长度 length1 / length2 mm。依次试解 1~4，用第一个 CATIA 接受的；方向不对时用 SweepLineSolution 换解。</summary>
    public static dynamic SweepLineNormal(dynamic part, dynamic geoSet, object guide, object surface, double angle, double length1, double length2, string name)
    {
        for (int sol = 1; sol <= 4; sol++)
        {
            dynamic shape = SweepLineSolution(part, geoSet, guide, surface, false, angle, length1, length2, sol, name);
            if (shape != null) return shape;
        }
        throw new KbeException("直线扫掠（参考曲面）建不出来：检查导线是否在曲面上、长度是否过大");
    }

    /// <summary>直线扫掠（相切曲面）：从导线 guide 出发、与曲面 surface 相切的直纹面，长度 length1 / length2 mm。</summary>
    public static dynamic SweepLineTangent(dynamic part, dynamic geoSet, object guide, object surface, double length1, double length2, string name)
    {
        for (int sol = 1; sol <= 4; sol++)
        {
            dynamic shape = SweepLineSolution(part, geoSet, guide, surface, true, 0, length1, length2, sol, name);
            if (shape != null) return shape;
        }
        throw new KbeException("直线扫掠（相切曲面）建不出来：检查导线与曲面的位置，可能没有相切解");
    }

    /// <summary>指定解编号 solution（1~4）的直线扫掠；tangency=false 为参考曲面（angle 有效），true 为相切曲面。
    /// CATIA 不接受时返回 null（已删除）。</summary>
    public static dynamic SweepLineSolution(dynamic part, dynamic geoSet, object guide, object surface, bool tangency, double angle, double length1, double length2, int solution, string name)
    {
        // mode 5: which property takes the surface is not documented, FirstGuideSurf first, then SecondGuideSurf
        for (int prop = 0; prop < (tangency ? 2 : 1); prop++)
        {
            int which = prop;
            dynamic shape = BuildChecked(part, geoSet, (Func<dynamic>)(() =>
            {
                dynamic sw = part.HybridShapeFactory.AddNewSweepLine(Ref(part, guide));
                sw.Mode = tangency ? 5 : 4;
                if (which == 0) sw.FirstGuideSurf = Ref(part, surface);
                else sw.SecondGuideSurf = Ref(part, surface);
                if (!tangency) sw.SetAngle(1, angle);
                sw.SetLength(1, length1);
                sw.SetLength(2, length2);
                sw.SolutionNo = solution;
                return sw;
            }), name);
            if (shape != null) return shape;
        }
        return null;
    }

    /// <summary>实例化模板（PowerCopy / UDF）：Automation 没有的命令（如自适应扫掠 Adaptive Sweep）由设计师手工做一次
    /// 并发布成 PowerCopy，程序用新的输入复用。roles[i] 是定义模板时的输入名，elements[i] 是对应元素。
    /// 返回新建的元素（实例本身在第一个）；读回用 InspectShape / ListGeoSetElements。</summary>
    public static System.Collections.Generic.List<dynamic> InstantiateTemplate(dynamic part, dynamic geoSet, string templatePath, string templateName, string[] roles, object[] elements, string name)
    {
        if (roles.Length != elements.Length) throw new KbeException("模板输入名和元素个数不一致");
        var before = new System.Collections.Generic.HashSet<string>();
        foreach (dynamic x in geoSet.HybridShapes) before.Add((string)x.Name);
        part.InWorkObject = geoSet;
        dynamic factory = part.GetCustomerFactory("InstanceFactory");
        try { factory.BeginInstanceFactory(templateName, templatePath); }
        catch (Exception ex) { throw new KbeException("找不到模板 " + templateName + "（" + templatePath + "）：" + ex.Message); }
        dynamic inst;
        try
        {
            factory.BeginInstantiate();
            for (int i = 0; i < roles.Length; i++) factory.PutInputData(roles[i], Ref(part, elements[i]));
            inst = factory.Instantiate();
            factory.EndInstantiate();
        }
        finally
        {
            try { factory.EndInstanceFactory(); } catch (Exception) { }
        }
        if (!string.IsNullOrEmpty(name)) inst.Name = name;
        part.Update();
        var created = new System.Collections.Generic.List<dynamic> { inst };
        foreach (dynamic x in geoSet.HybridShapes)
            if (!before.Contains((string)x.Name) && (string)x.Name != (string)inst.Name) created.Add(x);
        return created;
    }

    // ---------- 检具支撑：包边（曲面 B）上与“垂直于 A 的面”相切的曲线 ----------
    // 引导线（A/B 交线）上取点 → 垂直于引导线的平面 → 过点垂直于 A 的直线（方向 n）→ B 上沿 n 的反射线（90°）
    // 与平面的交点就是切点（做不出时用截线极值）。之后用平行曲线 / 多截面把切点延伸成曲线，
    // 再用 SweepLineNormal(曲线, A, 90°) 做出支撑面。构造元素都放在 geoSet 中。

    static dynamic Built(dynamic part, dynamic shape)
    {
        part.UpdateObject(shape);
        return shape;
    }

    // Built, naming the step when CATIA refuses ("The method UpdateObject failed" alone does not say which, task 35).
    static dynamic Built(dynamic part, dynamic shape, string what)
    {
        try { part.UpdateObject(shape); }
        catch (Exception e)
        {
            string label = KeepFailed(part, shape);
            throw new KbeException(what + "建不出来（“" + label + "”已保留并停用）：" + e.Message);
        }
        return shape;
    }

    static double[] Cross(double[] a, double[] b)
    {
        double[] c = { a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0] };
        double n = Math.Sqrt(c[0] * c[0] + c[1] * c[1] + c[2] * c[2]);
        if (n < 1e-12) throw new KbeException("方向退化：A 的法线与引导线平行？");
        return new double[] { c[0] / n, c[1] / n, c[2] / n };
    }

    /// <summary>切点：在引导线 guide（A 与包边 B 的交线）比例 ratio（0~1）处的截面上，垂直于 A 的直线与 B 相切的点。
    /// 做法与设计师手工验证的一致：B 上沿 A 的法线方向做反射线（90°），再与垂直于引导线的平面求交；
    /// 反射线做不出来时，改用 B 的截线沿“截面内垂直于法线方向”的极值点。
    /// 构造元素（引导线上的点、截面、A 的法线、反射线）留在 geoSet 中；读坐标用 GetPointCoords。</summary>
    public static dynamic TangentPoint(dynamic part, dynamic geoSet, object guide, object surfaceA, object surfaceB, double ratio, string name)
    {
        string method;
        return TangentPoint(part, geoSet, guide, surfaceA, surfaceB, ratio, name, out method);
    }

    // method: "reflect_line" (reflect line on B crossed with the section plane) or "extremum" (the fallback)
    // strip: a part of B tried when B as a whole has no reflect line (a flat outer flange parallel to the normal)
    static dynamic TangentPoint(dynamic part, dynamic geoSet, object guide, object surfaceA, object surfaceB, double ratio,
        string name, out string method, object strip = null)
    {
        method = "reflect_line";
        dynamic p = Built(part, AddPointOnCurve(part, geoSet, guide, ratio, null));
        dynamic pl = Built(part, Finish(part, geoSet, part.HybridShapeFactory.AddNewPlaneNormal(Ref(part, guide), Ref(part, p)), null));
        dynamic n = Built(part, AddLineNormal(part, geoSet, surfaceA, p, 10.0, null));
        foreach (object b in strip == null ? new[] { surfaceB } : new[] { surfaceB, strip })
        try
        {
            dynamic f = part.HybridShapeFactory;
            dynamic rl = Built(part, Finish(part, geoSet, f.AddNewReflectLine(Ref(part, b), f.AddNewDirection(Ref(part, n)), 90.0, 1, 1), null));
            dynamic tp = Built(part, Intersect(part, geoSet, pl, rl, null));
            // task 44: on a long joined guide the reflect line can cross the section plane more than once; the
            // part update then failed at this intersection. Keep the solution nearest the guide point.
            try { tp = Built(part, Near(part, geoSet, tp, p, null)); }
            catch (Exception) { }
            if (!string.IsNullOrEmpty(name)) tp.Name = name;
            return tp;
        }
        catch (Exception e)
        {
            Log("切点：反射线做不出来或与截面不相交（" + e.Message + "），改用" + (strip != null && b != strip ? "引导线旁的翻边面" : "截线的极值点（备用方法）"));
        }
        method = "extremum";
        dynamic sec = Built(part, Intersect(part, geoSet, pl, surfaceB, null));
        double[] a = Cross(GetPlaneNormal(part, pl), GetLineDirection(part, n));
        double[] o = GetPointCoords(part, p);
        dynamic best = null;
        double reach = -1;
        foreach (bool max in new[] { true, false })
        {
            dynamic e = Built(part, Extremum(part, geoSet, sec, a[0], a[1], a[2], max, null));
            double[] x = GetPointCoords(part, e);
            double r = Math.Abs((x[0] - o[0]) * a[0] + (x[1] - o[1]) * a[1] + (x[2] - o[2]) * a[2]);
            if (r > reach)
            {
                if (best != null) HideQuietly(part, best);  // nothing is deleted: the other candidate stays, hidden
                best = e;
                reach = r;
            }
            else HideQuietly(part, e);
        }
        if (!string.IsNullOrEmpty(name)) best.Name = name;
        return best;
    }

    /// <summary>切点线（平行曲线法）：引导线在 B 上的平行曲线（测地线距离），偏移量自动求解使曲线经过 ratio 处的切点。</summary>
    public static dynamic TangentCurveParallel(dynamic part, dynamic geoSet, object guide, object surfaceA, object surfaceB, double ratio, string name)
    {
        dynamic tp = TangentPoint(part, geoSet, guide, surfaceA, surfaceB, ratio, null);
        return ParallelCurveThrough(part, geoSet, guide, surfaceB, tp, name);
    }

    /// <summary>经过点的平行曲线：曲线 curve 在支持面 support 上的平行曲线，定义为“曲线 + 支持面 + 经过点”
    /// （CATIA 平行曲线对话框中的“点”方式，HybridShapeCurvePar.PassingPoint），修改点后曲线跟着变。
    /// CATIA 不接受经过点时，退回为求解测地线距离使曲线经过点（偏差写入日志，可用 MeasureInPart 读回）。</summary>
    public static dynamic ParallelCurveThrough(dynamic part, dynamic geoSet, object curve, object support, object point, string name)
    {
        object guide = curve, surfaceB = support, tp = point;
        double start = Math.Max(MeasureInPart(part, guide, tp), 0.01);
        dynamic exact = null;
        try
        {
            dynamic pp = part.HybridShapeFactory.AddNewCurvePar(Ref(part, guide), Ref(part, surfaceB), start, false, true);
            pp.PassingPoint = Ref(part, tp);
            exact = Built(part, Finish(part, geoSet, pp, null));
            double dv = MeasureInPart(part, exact, tp);
            if (dv <= 0.01)
            {
                Log("ParallelCurveThrough passing point, deviation=" + dv.ToString("0.#####", System.Globalization.CultureInfo.InvariantCulture) + " mm");
                if (!string.IsNullOrEmpty(name)) exact.Name = name;
                return exact;
            }
            Log("ParallelCurveThrough: passing point misses by " + dv.ToString("0.#####", System.Globalization.CultureInfo.InvariantCulture) + " mm, solving the offset");
        }
        catch (Exception e) { Log("ParallelCurveThrough: passing point refused (" + e.Message + "), solving the offset"); }
        if (exact != null) { try { DeleteObject(part, exact); } catch (Exception) { } }
        dynamic best = null;
        double bestDev = double.MaxValue;
        foreach (bool reverse in new[] { false, true })
        {
            dynamic c;
            try { c = Built(part, Finish(part, geoSet, part.HybridShapeFactory.AddNewCurvePar(Ref(part, guide), Ref(part, surfaceB), start, reverse, true), null)); }
            catch (Exception) { continue; }
            Func<double, double> dev = off =>
            {
                try { c.Offset.Value = off; } catch (Exception) { c.Offset = off; }
                part.UpdateObject(c);
                return MeasureInPart(part, c, tp);
            };
            double lo = start * 0.8, hi = start * 2.0, k = (Math.Sqrt(5) - 1) / 2;
            double a = hi - k * (hi - lo), b = lo + k * (hi - lo), fa = dev(a), fb = dev(b);
            for (int i = 0; i < 40 && hi - lo > 1e-4; i++)
            {
                if (fa < fb) { hi = b; b = a; fb = fa; a = hi - k * (hi - lo); fa = dev(a); }
                else { lo = a; a = b; fa = fb; b = lo + k * (hi - lo); fb = dev(b); }
            }
            double d = dev((lo + hi) / 2);
            if (d < bestDev)
            {
                if (best != null) DeleteObject(part, best);
                best = c;
                bestDev = d;
            }
            else DeleteObject(part, c);
        }
        if (best == null) throw new KbeException("引导线在 B 上的平行曲线两侧都建不出来");
        Log("ParallelCurveThrough deviation=" + bestDev.ToString("0.#####", System.Globalization.CultureInfo.InvariantCulture) + " mm");
        if (!string.IsNullOrEmpty(name)) best.Name = name;
        return best;
    }

    /// <summary>切点线（多截面法，备用）：沿引导线均匀取 sections 个截面求切点，样条连接后投影到 B 上。不依赖 B 的参数方向。</summary>
    public static dynamic TangentCurveSections(dynamic part, dynamic geoSet, object guide, object surfaceA, object surfaceB, int sections, string name)
    {
        if (sections < 3) sections = 3;
        object[] pts = new object[sections];
        for (int i = 0; i < sections; i++) pts[i] = TangentPoint(part, geoSet, guide, surfaceA, surfaceB, (double)i / (sections - 1), null);
        dynamic spline = Built(part, AddSpline(part, geoSet, pts, null));
        return Built(part, Project(part, geoSet, spline, surfaceB, name));
    }

    /// <summary>查询：曲线 curve 到 ratio 处真实切点的距离（mm，0 表示该处精确），用于校验切点线；构造元素留在 geoSet 中。</summary>
    public static double TangentDeviation(dynamic part, dynamic geoSet, object curve, object guide, object surfaceA, object surfaceB, double ratio)
    {
        return MeasureInPart(part, curve, TangentPoint(part, geoSet, guide, surfaceA, surfaceB, ratio, null));
    }

    /// <summary>拉伸曲面：轮廓沿方向 (dx, dy, dz) 向两侧拉伸 limit1 / limit2 mm。</summary>
    public static dynamic Extrude(dynamic part, dynamic geoSet, object profile, double dx, double dy, double dz, double limit1, double limit2, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return Finish(part, geoSet, f.AddNewExtrude(Ref(part, profile), limit1, limit2, f.AddNewDirectionByCoord(dx, dy, dz)), name);
    }

    /// <summary>旋转曲面：轮廓绕轴线 axis 从 angle1 到 angle2 度。</summary>
    public static dynamic Revolve(dynamic part, dynamic geoSet, object profile, object axis, double angle1, double angle2, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewRevol(Ref(part, profile), angle1, angle2, Ref(part, axis)), name);
    }

    /// <summary>由封闭边界曲线（一条或首尾相接的多条）填充曲面。</summary>
    public static dynamic Fill(dynamic part, dynamic geoSet, object[] boundaries, string name)
    {
        dynamic fl = part.HybridShapeFactory.AddNewFill();
        foreach (object b in boundaries) fl.AddBound(Ref(part, b));
        return Finish(part, geoSet, fl, name);
    }

    /// <summary>桥接曲面：连接两条曲线。</summary>
    public static dynamic Blend(dynamic part, dynamic geoSet, object curve1, object curve2, string name)
    {
        dynamic bl = part.HybridShapeFactory.AddNewBlend();
        bl.SetCurve(1, Ref(part, curve1));
        bl.SetCurve(2, Ref(part, curve2));
        return Finish(part, geoSet, bl, name);
    }

    /// <summary>偏移曲面 offsetMm。</summary>
    public static dynamic OffsetSurface(dynamic part, dynamic geoSet, object surface, double offsetMm, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewOffset(Ref(part, surface), offsetMm, false, 0.0), name);
    }

    /// <summary>接合两个以上的曲线或曲面。实体上选的面 / 边（选择名或 Faces、Edges 返回的引用）先逐个提取（不传播，放在隐藏的 name_Pieces）再接合。</summary>
    public static dynamic Join(dynamic part, dynamic geoSet, object[] elements, string name)
    {
        if (elements == null || elements.Length == 0) throw new KbeException("接合没有给元素");
        elements = Extracted(part, elements, name);
        if (elements.Length == 1)  // task 64: one picked face needs no join; it is used as it is (extracted when on a solid)
        {
            Log("接合只给了 1 个元素，直接使用它" + (string.IsNullOrEmpty(name) ? "" : "（未建 " + name + "）"));
            return elements[0];
        }
        dynamic j = part.HybridShapeFactory.AddNewJoin(Ref(part, elements[0]), Ref(part, elements[1]));
        for (int i = 2; i < elements.Length; i++) j.AddElement(Ref(part, elements[i]));
        if (HasArea(part, elements[0]))  // designer 12-25: surfaces are joined with "Check tangency" on
        {
            try { j.SetTangencyContinuity(true); }
            catch (Exception e) { Log("接合 " + (name ?? "") + " 无法打开 Check tangency（" + e.Message + "），按不检查相切接合"); }
        }
        return Finish(part, geoSet, j, name);
    }

    // a surface or a face (has an area), not a curve or an edge
    static bool HasArea(dynamic part, object element)
    {
        try { return Convert.ToDouble(Measurable(part, element).Area) > 0; }
        catch { return false; }
    }

    // Faces / edges picked on a solid (Selection_RSur:..., Selection_REdge:...) or found by Faces / Edges are extracted
    // one by one first (no propagation), in a hidden set name_Pieces: tasks 40/43/44 joined the picked faces of the
    // rear panel directly and the join kept only part of them (77560 of 399909 mm2); the designer extracts them first.
    static object[] Extracted(dynamic part, object[] elements, string name)
    {
        var out1 = new object[elements.Length];
        dynamic pieces = null;
        for (int i = 0; i < elements.Length; i++)
        {
            object e = elements[i];
            var s = e as string;
            bool topo = s != null ? IsBRepName(s) : IsReference(e);
            if (!topo) { out1[i] = e; continue; }
            if (pieces == null) pieces = ProcessSet(part, (string.IsNullOrEmpty(name) ? "Join" : name) + "_Pieces");
            out1[i] = Built(part, Extract(part, pieces, e, 3, null), "提取第 " + (i + 1) + " 个所选元素（" + Describe(e) + "）");
        }
        if (pieces != null) HideQuietly(part, pieces);
        return out1;
    }

    /// <summary>用 cutter 分割 element，保留一侧；keepOtherSide 为 true 时保留另一侧。</summary>
    public static dynamic Split(dynamic part, dynamic geoSet, object element, object cutter, bool keepOtherSide, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewHybridSplit(Ref(part, element), Ref(part, cutter), keepOtherSide ? 1 : -1), name);
    }

    /// <summary>分割并保留与 touching 相接的一侧（例如必须与引导线、外板连在一起的部分）：分割后测量，保留错了就翻转
    /// （CATIA 保留哪一侧取决于元素方向，事先猜不准）。两侧都不相接时保留离 touching 较近的一侧并在日志中警告；
    /// 两侧一样近（分不出）时才报错。两侧都相接时（例如文字实体跨过截断平面，设计助手日志 12-26）：截断元素是平面则保留 touching
    /// 重心所在的一侧，否则报错并提示改用 SplitKeepingSideOf。翻转都在原元素上进行，不删除重建。读回用 InspectShape / MeasureInPart。
    /// 与 catia-mcp 的 catia_gsd_split(keep_touching=...) 方法相同。</summary>
    public static dynamic SplitKeeping(dynamic part, dynamic geoSet, object element, object cutter, object touching, string name)
    {
        const double Touch = 0.01;  // mm
        dynamic split = Split(part, geoSet, element, cutter, false, name);
        part.UpdateObject(split);
        string sn = Convert.ToString(split.Name);
        string what = Convert.ToString(touching is string ? touching : "给定元素");
        double first = DistanceToAny(part, split, touching);
        FlipSide(part, split);
        double second = DistanceToAny(part, split, touching);
        bool keepSecond;
        if (first <= Touch && second <= Touch)
        {
            // assistant log 12-26: the text solid touched both sides of the cutting plane; the side holding its
            // centre of gravity is kept (planar cutter only)
            double[] plane = PlaneOf(part, cutter);
            if (plane == null)
            {
                FlipSide(part, split);
                throw new KbeException("分割 " + sn + " 的两侧都与" + what + "相接，分不出保留哪一侧：请用 Kbe.SplitKeepingSideOf 给一个保留侧的点");
            }
            Func<double[], double> side = q => (q[0] - plane[0]) * plane[3] + (q[1] - plane[1]) * plane[4] + (q[2] - plane[2]) * plane[5];
            double ho = side(PointOrCog(part, touching));
            if (Math.Abs(ho) < 0.001)
                throw new KbeException("分割 " + sn + " 的两侧都与" + what + "相接，且它的重心在截断平面上：请用 Kbe.SplitKeepingSideOf 给一个保留侧的点");
            keepSecond = side(Cog(Measurable(part, split))) * ho > 0;
            if (!keepSecond) FlipSide(part, split);
            Log("分割 " + sn + "：两侧都与" + what + "相接，按截断平面判断，保留" + what + "重心所在的一侧");
            return split;
        }
        if (first <= Touch || second <= Touch)
        {
            keepSecond = second <= Touch;
            if (!keepSecond) FlipSide(part, split);
            else Log("分割 " + sn + " 已翻转为与" + what + "相接的一侧");
            return split;
        }
        // run.log 12-25 (designer: the rule was too strict): neither side touches, e.g. letters standing off the
        // panel; the nearer side is the one meant
        if (Math.Abs(first - second) <= Touch)
        {
            FlipSide(part, split);
            throw new KbeException("分割 " + sn + " 的两侧都不与" + what + "相接，且两侧距离相同（"
                + first.ToString("0.###") + " mm），分不出保留哪一侧：请检查分割元素，或换一个参照元素");
        }
        if (first < second) FlipSide(part, split);
        Log("警告：分割 " + sn + " 的两侧都不与" + what + "相接（距离 " + first.ToString("0.###")
            + " / " + second.ToString("0.###") + " mm），保留较近的一侧（" + Math.Min(first, second).ToString("0.###") + " mm）");
        return split;
    }

    // {origin, normal} of a planar element, or null
    static double[] PlaneOf(dynamic part, object element)
    {
        try
        {
            object[] a = new object[9];
            Measurable(part, element).GetPlane(a);
            double[] n = GetPlaneNormal(part, element), v = Doubles(a);
            return new double[] { v[0], v[1], v[2], n[0], n[1], n[2] };
        }
        catch { return null; }
    }

    // touching may be several elements (task 75 passed the picked letter solids, a string[]: CATIA refused the array
    // as one reference); the side touching any of them is kept.
    static double DistanceToAny(dynamic part, object e, object touching)
    {
        var many = touching as System.Collections.IEnumerable;
        if (touching is string || many == null) return MeasureInPart(part, e, SolidOwner(part, touching, false));
        double best = double.PositiveInfinity;
        foreach (object t in many)
        {
            if (t == null) continue;
            best = Math.Min(best, MeasureInPart(part, e, SolidOwner(part, t, false)));
            if (best <= 0.001) break;
        }
        if (double.IsPositiveInfinity(best)) throw new KbeException("分割保留侧的参照元素为空");
        return best;
    }

    /// <summary>编辑已建元素：翻转分割保留的一侧、修剪第一个元素保留的一侧，或反转拉伸方向；后面依赖它的元素随更新改变，
    /// 不需要删除重建。更新失败时撤销并报错。读回用 InspectShape。</summary>
    public static void FlipSide(dynamic part, object element)
    {
        dynamic e = element is string ? FindElement(part, (string)element) : element;
        // the kind is told by its members (no type name through late binding): an extrude has BeginOffset,
        // a trim InvertFirstOrientation, a split InvertOrientation
        bool isExtrude = false;
        try { object probe = e.BeginOffset; isExtrude = probe != null; } catch (Exception) { }
        Action undo;
        if (isExtrude) { bool old = (bool)e.Orientation; e.Orientation = !old; undo = () => e.Orientation = old; }
        else
        {
            try { e.InvertFirstOrientation(); undo = () => e.InvertFirstOrientation(); }
            catch (Exception)
            {
                try { e.InvertOrientation(); undo = () => e.InvertOrientation(); }
                catch (Exception) { throw new KbeException(Convert.ToString(e.Name) + " 不能翻转：只支持分割、修剪、拉伸"); }
            }
        }
        UpdateOrUndo(part, e, undo, "翻转 " + Convert.ToString(e.Name));
    }

    /// <summary>编辑已建拉伸的两个限制：upToN 不为 null 时为“直到元素”，否则为长度 lengthN（mm）；更新失败时撤销并报错。
    /// 读回用 InspectShape（FirstLimitType / SecondLimitType：1 长度、2 直到元素）。</summary>
    public static void EditExtrudeLimits(dynamic part, object extrude, object upTo1, double length1, object upTo2, double length2)
    {
        dynamic e = extrude is string ? FindElement(part, (string)extrude) : extrude;
        object t1 = e.FirstLimitType, t2 = e.SecondLimitType, u1 = null, u2 = null;
        double l1 = Convert.ToDouble(e.BeginOffset.Value), l2 = Convert.ToDouble(e.EndOffset.Value);
        try { u1 = e.FirstUptoElement; } catch (Exception) { }
        try { u2 = e.SecondUptoElement; } catch (Exception) { }
        if (upTo1 != null) { e.FirstLimitType = 2; e.FirstUptoElement = Ref(part, upTo1); }
        else { e.FirstLimitType = 1; e.BeginOffset.Value = length1; }
        if (upTo2 != null) { e.SecondLimitType = 2; e.SecondUptoElement = Ref(part, upTo2); }
        else { e.SecondLimitType = 1; e.EndOffset.Value = length2; }
        Action undo = () =>
        {
            e.FirstLimitType = t1; e.SecondLimitType = t2; e.BeginOffset.Value = l1; e.EndOffset.Value = l2;
            if (u1 != null) e.FirstUptoElement = u1;
            if (u2 != null) e.SecondUptoElement = u2;
        };
        UpdateOrUndo(part, e, undo, "修改拉伸 " + Convert.ToString(e.Name) + " 的限制");
    }

    static void UpdateOrUndo(dynamic part, dynamic element, Action undo, string what)
    {
        try { part.UpdateObject(element); part.Update(); }
        catch (Exception ex)
        {
            try { undo(); part.Update(); } catch (Exception) { }
            throw new KbeException(what + "失败，已撤销：" + ex.Message);
        }
    }

    /// <summary>两个相交的曲线或曲面互相修剪成一个元素；reverse1 / reverse2 翻转各自保留的一侧。</summary>
    public static dynamic Trim(dynamic part, dynamic geoSet, object element1, object element2, bool reverse1, bool reverse2, string name)
    {
        return Finish(part, geoSet,
            part.HybridShapeFactory.AddNewHybridTrim(Ref(part, element1), reverse1 ? -1 : 1, Ref(part, element2), reverse2 ? -1 : 1), name);
    }

    /// <summary>关于平面的对称（镜像）副本。</summary>
    public static dynamic Symmetry(dynamic part, dynamic geoSet, object element, object plane, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewSymmetry(Ref(part, element), Ref(part, plane)), name);
    }

    // ---------- 线框与曲面：Wireframe / Surfaces / Operations 工具条 ----------

    static dynamic Dir(dynamic f, double dx, double dy, double dz)
    {
        if (dx == 0 && dy == 0 && dz == 0) throw new KbeException("方向不能是 (0, 0, 0)");
        return f.AddNewDirectionByCoord(dx, dy, dz);
    }

    // 建一个元素并立即更新；CATIA 不接受（更新报错或不是最新）时删除它并返回 null。
    static dynamic BuildChecked(dynamic part, dynamic geoSet, Func<dynamic> make, string name)
    {
        dynamic shape = Append(geoSet, make(), name);
        bool ok;
        try { part.UpdateObject(shape); ok = (bool)part.IsUpToDate(shape); }
        catch (Exception) { ok = false; }
        if (ok) return shape;
        try { DeleteObject(part, shape); } catch (KbeException) { }
        return null;
    }

    // 圆角类方向：依次尝试 (1,-1)、(1,1)、(-1,1)、(-1,-1)，用第一组 CATIA 接受的（哪组可行取决于几何）
    static dynamic TryOrientations(dynamic part, dynamic geoSet, Func<int, int, dynamic> make, string name, string what)
    {
        int[][] combos = { new[] { 1, -1 }, new[] { 1, 1 }, new[] { -1, 1 }, new[] { -1, -1 } };
        foreach (int[] c in combos)
        {
            int o1 = c[0], o2 = c[1];
            dynamic shape = BuildChecked(part, geoSet, (Func<dynamic>)(() => make(o1, o2)), name);
            if (shape != null) return shape;
        }
        throw new KbeException(what + "建不出来：四种方向都失败（检查元素是否相交 / 在支持面上，半径是否过大）");
    }

    /// <summary>曲线上的点：ratio 为 0~1 的长度比例（0.5 为中点）。闭合曲线（整圆）没有起点，要用 AddPointOnCurveFrom。</summary>
    public static dynamic AddPointOnCurve(dynamic part, dynamic geoSet, object curve, double ratio, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPointOnCurveFromPercent(Ref(part, curve), ratio, false), name);
    }

    /// <summary>曲线上的点，从曲线上的参考点 refPoint 起算 ratio（0~1）；闭合曲线（整圆、闭合样条）必须用这个。</summary>
    public static dynamic AddPointOnCurveFrom(dynamic part, dynamic geoSet, object curve, object refPoint, double ratio, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPointOnCurveWithReferenceFromPercent(
            Ref(part, curve), Ref(part, refPoint), ratio, false), name);
    }

    /// <summary>平面上的点：平面原点起 (h, v) mm。CATIA V5R30 上“平面上的点”特征更新后总不是最新，
    /// 这时改按坐标建点（不再关联平面：平面移动时点不跟着动）。函数内已更新。</summary>
    public static dynamic AddPointOnPlane(dynamic part, dynamic geoSet, object plane, double h, double v, string name)
    {
        dynamic f = part.HybridShapeFactory;
        dynamic pt = BuildChecked(part, geoSet, (Func<dynamic>)(() => f.AddNewPointOnPlane(Ref(part, plane), h, v)), name);
        if (pt != null) return pt;
        dynamic m = Measurable(part, plane);
        object[] a = new object[9];
        try { m.GetPlane(a); }
        catch (Exception e) { throw new KbeException("平面上的点建不出来，" + Describe(plane) + " 也读不出平面：" + e.Message); }
        double[] pl = Doubles(a);
        return Finish(part, geoSet, f.AddNewPointCoord(pl[0] + h * pl[3] + v * pl[6], pl[1] + h * pl[4] + v * pl[7],
            pl[2] + h * pl[5] + v * pl[8]), name);
    }

    /// <summary>曲面上的点：从参考点 refPoint（为 null 时用曲面中点）沿方向 (dx, dy, dz) 在曲面上走 distanceMm。</summary>
    public static dynamic AddPointOnSurface(dynamic part, dynamic geoSet, object surface, object refPoint, double dx, double dy, double dz, double distanceMm, string name)
    {
        dynamic f = part.HybridShapeFactory;
        dynamic pt = refPoint == null
            ? f.AddNewPointOnSurface(Ref(part, surface), Dir(f, dx, dy, dz), distanceMm)
            : f.AddNewPointOnSurfaceWithReference(Ref(part, surface), Ref(part, refPoint), Dir(f, dx, dy, dz), distanceMm);
        return Finish(part, geoSet, pt, name);
    }

    /// <summary>在任意元素上取一点（设计师 12-25），按元素类型自动处理：曲线 / 直线取中点；曲面 / 平面取曲面中点；实体（Body 或其中的
    /// 特征）先提取面积最大的一个面（name_Face，保留并隐藏）再取该面中点；实体上选中的面先提取再取点；点直接在同一位置复制一个点。
    /// 返回新建的点 name（默认 AnyPoint），日志写明怎么取的。点在元素表面上，不在实体内部（要内部的重心用 GetCog）。</summary>
    public static dynamic AnyPointOn(dynamic part, dynamic geoSet, object element, string name)
    {
        string label = string.IsNullOrEmpty(name) ? "AnyPoint" : name;
        dynamic m = Measurable(part, element);
        Func<Func<double>, double> read = f => { try { return f(); } catch { return 0; } };
        double volume = read(() => Convert.ToDouble(m.Volume)), area = read(() => Convert.ToDouble(m.Area));
        double length = read(() => Convert.ToDouble(m.Length));
        string what = Describe(element);
        dynamic pt;
        if (volume > 0)
        {
            dynamic obj = element is string ? FindElement(part, (string)element) : element;
            dynamic body = null;
            try { if (obj.Shapes != null) body = obj; }  // a Body
            catch { try { body = obj.Parent.Parent; } catch { body = null; } }  // a feature: Shapes -> Body
            var faces = Faces(part, body);
            if (faces.Count == 0) throw new KbeException(what + " 上找不到面，取不了点");
            object best = faces[0];
            double bestArea = -1;
            foreach (object f in faces)
            {
                double a = read(() => Convert.ToDouble(Measurable(part, f).Area));
                if (a > bestArea) { bestArea = a; best = f; }
            }
            dynamic face = Built(part, Extract(part, geoSet, best, 3, label + "_Face"), "提取 " + what + " 上面积最大的面");
            HideQuietly(part, face);
            pt = AddPointOnSurface(part, geoSet, face, null, 0, 0, 1, 0, label);
            Log("AnyPointOn: " + what + " 是实体，取其面积最大的面（" + faces.Count + " 个面中，已提取为 " + label + "_Face）的中点 → " + label);
        }
        else if (area > 0)
        {
            object surface = element;
            var sname = element as string;
            if (sname != null ? IsBRepName(sname) : IsReference(element))
            {
                surface = Built(part, Extract(part, geoSet, element, 3, label + "_Face"), "提取所选的面 " + what);
                HideQuietly(part, surface);
            }
            pt = AddPointOnSurface(part, geoSet, surface, null, 0, 0, 1, 0, label);
            Log("AnyPointOn: " + what + " 是曲面，取曲面中点 → " + label);
        }
        else if (length > 0)
        {
            pt = AddPointOnCurve(part, geoSet, element, 0.5, label);
            Log("AnyPointOn: " + what + " 是曲线，取中点 → " + label);
        }
        else
        {
            double[] c;
            try { c = GetPointCoords(part, element); }
            catch (Exception e) { throw new KbeException(what + " 不是实体、曲面、曲线或点，取不了点：" + e.Message); }
            pt = AddPoint(part, geoSet, c[0], c[1], c[2], label);
            Log("AnyPointOn: " + what + " 是点，在同一位置建点 → " + label);
        }
        return pt;
    }

    /// <summary>圆或圆弧的圆心点。</summary>
    public static dynamic AddPointCenter(dynamic part, dynamic geoSet, object circle, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPointCenter(Ref(part, circle)), name);
    }

    /// <summary>两点之间的点：ratio 0 为 p1、1 为 p2、0.5 为中点。</summary>
    public static dynamic AddPointBetween(dynamic part, dynamic geoSet, object p1, object p2, double ratio, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPointBetween(Ref(part, p1), Ref(part, p2), ratio, 1), name);
    }

    /// <summary>曲线上与方向 (dx, dy, dz) 相切的点。</summary>
    public static dynamic AddPointTangent(dynamic part, dynamic geoSet, object curve, double dx, double dy, double dz, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return Finish(part, geoSet, f.AddNewPointTangent(Ref(part, curve), Dir(f, dx, dy, dz)), name);
    }

    /// <summary>极值：元素沿方向 (dx, dy, dz) 最远（maximum=true）或最近的点 / 边 / 面，例如最高点。</summary>
    public static dynamic Extremum(dynamic part, dynamic geoSet, object element, double dx, double dy, double dz, bool maximum, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return Finish(part, geoSet, f.AddNewExtremum(Ref(part, element), Dir(f, dx, dy, dz), maximum ? 1 : 0), name);
    }

    /// <summary>与曲线成 angleDeg 角的直线（90 为曲线法线），在支持面 surface 上，从曲线上的点 point 出发，长 lengthMm。</summary>
    public static dynamic AddLineAngle(dynamic part, dynamic geoSet, object curve, object surface, object point, double angleDeg, double lengthMm, string name)
    {
        return Finish(part, geoSet,
            part.HybridShapeFactory.AddNewLineAngle(Ref(part, curve), Ref(part, surface), Ref(part, point), false, 0.0, lengthMm, angleDeg, false), name);
    }

    /// <summary>曲面法线：过点 point、垂直于曲面 surface，长 lengthMm。</summary>
    public static dynamic AddLineNormal(dynamic part, dynamic geoSet, object surface, object point, double lengthMm, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewLineNormal(Ref(part, surface), Ref(part, point), 0.0, lengthMm, false), name);
    }

    /// <summary>曲线在点 point 处的切线，长 lengthMm。</summary>
    public static dynamic AddLineTangent(dynamic part, dynamic geoSet, object curve, object point, double lengthMm, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewLineTangency(Ref(part, curve), Ref(part, point), 0.0, lengthMm, false), name);
    }

    /// <summary>折线：按顺序经过各点，closed 为 true 时首尾相连。</summary>
    public static dynamic AddPolyline(dynamic part, dynamic geoSet, object[] points, bool closed, string name)
    {
        if (points == null || points.Length < 2) throw new KbeException("折线至少要 2 个点");
        dynamic pl = part.HybridShapeFactory.AddNewPolyline();
        for (int i = 0; i < points.Length; i++) pl.InsertElement(Ref(part, points[i]), i + 1);
        pl.Closure = closed;
        return Finish(part, geoSet, pl, name);
    }

    /// <summary>曲面切平面：在曲面 surface 上的点 point 处与曲面相切的平面。</summary>
    public static dynamic AddPlaneTangent(dynamic part, dynamic geoSet, object surface, object point, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlaneTangent(Ref(part, surface), Ref(part, point)), name);
    }

    /// <summary>绕轴线 axis（位于参考平面内）与参考平面 plane 成 angleDeg 角的平面。</summary>
    public static dynamic AddPlaneAngle(dynamic part, dynamic geoSet, object plane, object axis, double angleDeg, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlaneAngle(Ref(part, plane), Ref(part, axis), angleDeg, false), name);
    }

    /// <summary>过点 point、与平面 plane 平行的平面。</summary>
    public static dynamic AddPlaneParallelThroughPoint(dynamic part, dynamic geoSet, object plane, object point, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlaneOffsetPt(Ref(part, plane), Ref(part, point)), name);
    }

    /// <summary>过两条直线的平面。</summary>
    public static dynamic AddPlane2Lines(dynamic part, dynamic geoSet, object line1, object line2, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlane2Lines(Ref(part, line1), Ref(part, line2)), name);
    }

    /// <summary>过点和直线的平面。</summary>
    public static dynamic AddPlanePointLine(dynamic part, dynamic geoSet, object point, object line, string name)
    {
        // API 名是 AddNewPlane1Line1Pt，先直线后点
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlane1Line1Pt(Ref(part, line), Ref(part, point)), name);
    }

    /// <summary>平面曲线所在的平面。</summary>
    public static dynamic AddPlaneOfCurve(dynamic part, dynamic geoSet, object planarCurve, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlane1Curve(Ref(part, planarCurve)), name);
    }

    /// <summary>方程平面 Ax + By + Cz = D（mm）。</summary>
    public static dynamic AddPlaneEquation(dynamic part, dynamic geoSet, double a, double b, double c, double d, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewPlaneEquation(a, b, c, d), name);
    }

    /// <summary>组合曲线：两条曲线各自拉伸后的交线。</summary>
    public static dynamic Combine(dynamic part, dynamic geoSet, object curve1, object curve2, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewCombine(Ref(part, curve1), Ref(part, curve2), 0), name);
    }

    /// <summary>反射线：曲面上法向与方向 (dx, dy, dz) 成 angleDeg 角的曲线（90 为轮廓线）。</summary>
    public static dynamic ReflectLine(dynamic part, dynamic geoSet, object surface, double dx, double dy, double dz, double angleDeg, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return Finish(part, geoSet, f.AddNewReflectLine(Ref(part, surface), Dir(f, dx, dy, dz), angleDeg, 1, 1), name);
    }

    /// <summary>平行曲线：在支持面 support 上与曲线 curve 相距 distanceMm。</summary>
    public static dynamic ParallelCurve(dynamic part, dynamic geoSet, object curve, object support, double distanceMm, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewCurvePar(Ref(part, curve), Ref(part, support), distanceMm, false, false), name);
    }

    /// <summary>圆角曲线：支持面 support 上两条曲线之间半径 radiusMm 的圆角；trim 为 true 时修剪并接合。
    /// 圆角在哪一侧由方向决定，函数依次尝试四种方向，用第一组成功的（函数内已更新）。</summary>
    public static dynamic Corner(dynamic part, dynamic geoSet, object curve1, object curve2, object support, double radiusMm, bool trim, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return TryOrientations(part, geoSet, (Func<int, int, dynamic>)((o1, o2) =>
            f.AddNewCorner(Ref(part, curve1), Ref(part, curve2), Ref(part, support), radiusMm, o1, o2, trim)), name, "圆角曲线");
    }

    /// <summary>连接曲线：从 curve1 上的 point1 到 curve2 上的 point2；continuity 0 点连续、1 相切、2 曲率。</summary>
    public static dynamic ConnectCurve(dynamic part, dynamic geoSet, object curve1, object point1, object curve2, object point2, int continuity, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewConnect(
            Ref(part, curve1), Ref(part, point1), 1, continuity, 1.0,
            Ref(part, curve2), Ref(part, point2), 1, continuity, 1.0, false), name);
    }

    /// <summary>螺旋线：绕轴线 axis，从起点 startPoint（到轴线的距离即半径），螺距 pitchMm、高 heightMm。</summary>
    public static dynamic AddHelix(dynamic part, dynamic geoSet, object axis, object startPoint, double pitchMm, double heightMm, bool clockwise, string name)
    {
        return Finish(part, geoSet,
            part.HybridShapeFactory.AddNewHelix(Ref(part, axis), false, Ref(part, startPoint), pitchMm, heightMm, clockwise, 0.0, 0.0, false), name);
    }

    /// <summary>脊线：垂直于各截面 / 平面 sections（至少一个），可再加引导线 guides（可为 null）。只有引导线时 CATIA 建不出来。</summary>
    public static dynamic AddSpine(dynamic part, dynamic geoSet, object[] sections, object[] guides, string name)
    {
        if (sections == null || sections.Length == 0)
            throw new KbeException("脊线至少需要一个截面或平面（只有引导线时 CATIA 建不出来）");
        dynamic sp = part.HybridShapeFactory.AddNewSpine();
        if (sections != null) foreach (object s in sections) sp.AddSection(Ref(part, s));
        if (guides != null) foreach (object g in guides) sp.AddGuide(Ref(part, g));
        return Finish(part, geoSet, sp, name);
    }

    /// <summary>以 center 为球心、半径 radiusMm 的整个球面。</summary>
    public static dynamic AddSphere(dynamic part, dynamic geoSet, object center, double radiusMm, string name)
    {
        dynamic sp = part.HybridShapeFactory.AddNewSphere(Ref(part, center), Nothing, radiusMm, -90.0, 90.0, 0.0, 360.0);
        sp.Limitation = 1;  // 球面是属性 Limitation，没有 SetLimitation 方法
        return Finish(part, geoSet, sp, name);
    }

    /// <summary>圆柱面：过点 center、沿方向 (dx, dy, dz)，半径 radiusMm，两侧长 length1 / length2 mm。</summary>
    public static dynamic AddCylinder(dynamic part, dynamic geoSet, object center, double radiusMm, double dx, double dy, double dz, double length1, double length2, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return Finish(part, geoSet, f.AddNewCylinder(Ref(part, center), radiusMm, length1, length2, Dir(f, dx, dy, dz)), name);
    }

    /// <summary>修复（Healing）：闭合曲面之间的小缝隙（默认合并距离）。</summary>
    public static dynamic Healing(dynamic part, dynamic geoSet, object[] surfaces, string name)
    {
        if (surfaces == null || surfaces.Length == 0) throw new KbeException("修复至少要 1 个曲面");
        dynamic h = part.HybridShapeFactory.AddNewHealing(Ref(part, surfaces[0]));
        for (int i = 1; i < surfaces.Length; i++) h.AddBodyToHeal(Ref(part, surfaces[i]));
        return Finish(part, geoSet, h, name);
    }

    /// <summary>曲线光顺：去掉曲线上微小的相切 / 曲率不连续（默认阈值）。</summary>
    public static dynamic CurveSmooth(dynamic part, dynamic geoSet, object curve, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewCurveSmooth(Ref(part, curve)), name);
    }

    /// <summary>曲面的完整边界曲线。</summary>
    public static dynamic Boundary(dynamic part, dynamic geoSet, object surface, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewBoundaryOfSurface(Ref(part, surface)), name);
    }

    /// <summary>提取面或边为独立元素；propagation 1 点连续、2 相切连续、3 不传播。</summary>
    public static dynamic Extract(dynamic part, dynamic geoSet, object element, int propagation, string name)
    {
        dynamic ex = part.HybridShapeFactory.AddNewExtract(Ref(part, element));
        ex.PropagationType = propagation;
        return Finish(part, geoSet, ex, name);
    }

    /// <summary>曲面圆角（双切）：两曲面间半径 radiusMm；flip1 / flip2 换到另一侧；trim 为 true 时修剪并接合。
    /// 方向不对时 CATIA 常报“半径过大”；不确定方向时用 ShapeFilletAuto。要用有界曲面，不要用无限平面。</summary>
    public static dynamic ShapeFillet(dynamic part, dynamic geoSet, object surface1, object surface2, double radiusMm, bool flip1, bool flip2, bool trim, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewFilletBiTangent(
            Ref(part, surface1), Ref(part, surface2), radiusMm, flip1 ? -1 : 1, flip2 ? -1 : 1, trim ? 1 : 0, 0), name);
    }

    /// <summary>曲面圆角（双切），自动找方向：依次尝试四种方向，用第一组成功的（函数内已更新）。</summary>
    public static dynamic ShapeFilletAuto(dynamic part, dynamic geoSet, object surface1, object surface2, double radiusMm, bool trim, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return TryOrientations(part, geoSet, (Func<int, int, dynamic>)((o1, o2) =>
            f.AddNewFilletBiTangent(Ref(part, surface1), Ref(part, surface2), radiusMm, o1, o2, trim ? 1 : 0, 0)), name, "曲面圆角");
    }

    /// <summary>三切圆角：用与三个曲面相切的圆角替换中间的曲面 removed。</summary>
    public static dynamic TritangentFillet(dynamic part, dynamic geoSet, object surface1, object surface2, object removed, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewFilletTriTangent(
            Ref(part, surface1), Ref(part, surface2), Ref(part, removed), 1, 1, 1, 1, 0), name);
    }

    /// <summary>曲面棱边圆角：接合曲面的尖棱 edge 上半径 radiusMm（相切传播）。</summary>
    public static dynamic EdgeFilletSurface(dynamic part, dynamic geoSet, object edge, double radiusMm, string name)
    {
        // ShapeFactory 的曲面版本（HybridShapeFactory 没有这个方法）；结果放进当前工作的几何图形集
        part.InWorkObject = geoSet;
        dynamic fillet = part.ShapeFactory.AddNewSurfaceEdgeFilletWithConstantRadius(Ref(part, edge), 1, radiusMm);
        if (!string.IsNullOrEmpty(name)) fillet.Name = name;
        return fillet;
    }

    /// <summary>平移副本：沿方向 (dx, dy, dz) 移动 distanceMm。</summary>
    public static dynamic Translate(dynamic part, dynamic geoSet, object element, double dx, double dy, double dz, double distanceMm, string name)
    {
        dynamic f = part.HybridShapeFactory;
        return Finish(part, geoSet, f.AddNewTranslate(Ref(part, element), Dir(f, dx, dy, dz), distanceMm), name);
    }

    /// <summary>旋转副本：绕轴线 axis 旋转 angleDeg 度。</summary>
    public static dynamic Rotate(dynamic part, dynamic geoSet, object element, object axis, double angleDeg, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewRotate(Ref(part, element), Ref(part, axis), angleDeg), name);
    }

    /// <summary>缩放副本：以点 center 为中心，比例 ratio（1 为不变）。</summary>
    public static dynamic Scaling(dynamic part, dynamic geoSet, object element, object center, double ratio, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewHybridScaling(Ref(part, element), Ref(part, center), ratio), name);
    }

    /// <summary>仿射副本：沿绝对坐标 X / Y / Z 分别按 xRatio / yRatio / zRatio 缩放。</summary>
    public static dynamic Affinity(dynamic part, dynamic geoSet, object element, double xRatio, double yRatio, double zRatio, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewAffinity(Ref(part, element), xRatio, yRatio, zRatio), name);
    }

    /// <summary>轴到轴：把元素从坐标系 referenceAxis 变换到 targetAxis 的副本。</summary>
    public static dynamic AxisToAxis(dynamic part, dynamic geoSet, object element, object referenceAxis, object targetAxis, string name)
    {
        return Finish(part, geoSet,
            part.HybridShapeFactory.AddNewAxisToAxis(Ref(part, element), Ref(part, referenceAxis), Ref(part, targetAxis)), name);
    }

    /// <summary>外插延伸：曲面 / 曲线 element 从边界 boundary（曲面的边或曲线端点）延长 lengthMm。</summary>
    public static dynamic Extrapolate(dynamic part, dynamic geoSet, object boundary, object element, double lengthMm, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewExtrapolLength(Ref(part, boundary), Ref(part, element), lengthMm), name);
    }

    /// <summary>反转方向：曲面或曲线方向反转后的副本。</summary>
    public static dynamic InvertOrientation(dynamic part, dynamic geoSet, object element, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewInverse(Ref(part, element), -1), name);
    }

    /// <summary>最近：多段元素中离参考元素 reference 最近的一段。</summary>
    public static dynamic Near(dynamic part, dynamic geoSet, object element, object reference, string name)
    {
        return Finish(part, geoSet, part.HybridShapeFactory.AddNewNear(Ref(part, element), Ref(part, reference)), name);
    }

    // ---------- 零件设计 ----------

    /// <summary>新建几何体并设为工作对象（之后的草图和特征建在其中）。</summary>
    public static dynamic NewBody(dynamic part, string name)
    {
        dynamic b = part.Bodies.Add();
        if (!string.IsNullOrEmpty(name)) b.Name = name;
        part.InWorkObject = b;
        _ownBodies.Add(Convert.ToString(b.Name));
        Run(part).LastBody = b;
        return b;
    }

    // Designer 12-25 / 12-27: what a KBE program builds goes into three containers of its run: solids in KBE_Body, points /
    // curves / surfaces in KBE_Geo (process data in its subset KBE_Process), sketches in KBE_Sketch; the designer's
    // PartBody (MainBody) is only read. A later run takes the next free number for all three (KBE_Body_2, KBE_Geo_2,
    // KBE_Sketch_2). Same as catia-mcp (core/containers.py).
    class RunSets
    {
        public string Suffix;
        public dynamic Body, Geo, Process, Sketches, LastBody;  // LastBody: where the last solid operation went
    }
    static readonly System.Collections.Generic.Dictionary<string, RunSets> _runs = new System.Collections.Generic.Dictionary<string, RunSets>();
    static readonly System.Collections.Generic.HashSet<string> _ownBodies = new System.Collections.Generic.HashSet<string>();

    static RunSets Run(dynamic part)
    {
        string key = Convert.ToString(part.Name);
        RunSets r;
        if (_runs.TryGetValue(key, out r)) return r;
        r = new RunSets();
        for (int k = 1; ; k++)
        {
            r.Suffix = k == 1 ? "" : "_" + k;
            if (!BodyNamed(part, "KBE_Body" + r.Suffix) && FindGeoSet(part, "KBE_Geo" + r.Suffix) == null
                && FindGeoSet(part, "KBE_Sketch" + r.Suffix) == null) break;
        }
        _runs[key] = r;
        Log("本次运行建的元素：实体在 KBE_Body" + r.Suffix + "，点线面在 KBE_Geo" + r.Suffix + "（过程元素在其中的 KBE_Process），草图在 KBE_Sketch"
            + r.Suffix + "（PartBody 只读不改）");
        return r;
    }

    // Still the container of that name: after an undo or a delete a kept object can stand for another set (task 3 of
    // 12-27: KBE_Geo_2 became the designer's Open_body.13). When it is not, it is looked up by name again, as catia-mcp does.
    static bool Is(dynamic obj, string name)
    {
        if (obj == null) return false;
        try { return Convert.ToString(obj.Name) == name; } catch (Exception) { return false; }
    }

    // a new geometrical set, the in-work object kept: CATIA puts a new set in work
    static dynamic NewSet(dynamic part, dynamic parent, string name)
    {
        object work = null;
        try { work = part.InWorkObject; } catch (Exception) { }
        dynamic hb = parent.HybridBodies.Add();
        hb.Name = name;
        if (work != null) { try { part.InWorkObject = work; } catch (Exception) { } }
        return hb;
    }

    /// <summary>本次运行的几何体 KBE_Body（之前的运行已有时加序号，如 KBE_Body_2）：第一次调用时新建并设为工作对象，之后一直返回同一个。
    /// KBE 函数建的实体和实体操作（Pad、Pocket、加厚、圆角等）放在这里，设计师模型的 PartBody 只读不改。</summary>
    public static dynamic RunBody(dynamic part)
    {
        RunSets r = Run(part);
        string name = "KBE_Body" + r.Suffix;
        if (!Is(r.Body, name)) r.Body = BodyNamed(part, name) ? part.Bodies.Item(name) : NewBody(part, name);
        return r.Body;
    }

    /// <summary>本次运行的几何图形集 KBE_Geo（序号与 RunBody 相同）：结果的点、曲线、曲面、平面放在这里，作各函数的 geoSet 参数。</summary>
    public static dynamic RunGeo(dynamic part)
    {
        RunSets r = Run(part);
        string name = "KBE_Geo" + r.Suffix;
        if (!Is(r.Geo, name)) { r.Geo = FindGeoSet(part, name) ?? NewSet(part, part, name); r.Process = null; }
        return r.Geo;
    }

    /// <summary>本次运行的过程元素集：KBE_Geo 下的子集 KBE_Process；给了 name 时是 KBE_Process 下名为 name 的子集（没有就建，
    /// 如 Circle_Construction）。作各函数的 constructionSet 参数；过程元素保留并隐藏，不删除。</summary>
    public static dynamic ProcessSet(dynamic part, string name)
    {
        RunSets r = Run(part);
        dynamic geo = RunGeo(part);
        if (!Is(r.Process, "KBE_Process")) r.Process = SubSet(geo, "KBE_Process") ?? NewSet(part, geo, "KBE_Process");
        if (string.IsNullOrEmpty(name)) return r.Process;
        return SubSet(r.Process, name) ?? NewSet(part, r.Process, name);
    }

    static dynamic SubSet(dynamic parent, string name)
    {
        dynamic sets = parent.HybridBodies;
        for (int i = 1; i <= (int)sets.Count; i++)
            if (Convert.ToString(sets.Item(i).Name) == name) return sets.Item(i);
        return null;
    }

    /// <summary>本次运行的草图集：几何图形集 KBE_Sketch（序号与 RunBody 相同）。草图函数的 body 传空时草图建在这里。</summary>
    public static dynamic RunSketches(dynamic part)
    {
        RunSets r = Run(part);
        string name = "KBE_Sketch" + r.Suffix;
        if (!Is(r.Sketches, name)) r.Sketches = FindGeoSet(part, name) ?? NewSet(part, part, name);
        return r.Sketches;
    }

    // a name no element has: name, name_2, ... (one CATIA call each; designer 12-27: repeated names led to errors)
    static string FreeName(dynamic part, string name)
    {
        if (string.IsNullOrEmpty(name)) return name;
        string free = name;
        for (int k = 2; k < 100 && NameTaken(part, free); k++) free = name + "_" + k;
        if (free != name) Log("名称 " + name + " 已被占用，改用 " + free);
        return free;
    }

    // the same for a group of sketches label_Sketch1..N: one prefix for all (an earlier run may have used it)
    static string FreePrefix(dynamic part, string label)
    {
        string free = label;
        for (int k = 2; k < 100 && NameTaken(part, free + "_Sketch1"); k++) free = label + "_" + k;
        if (free != label) Log("名称前缀 " + label + " 已被占用，改用 " + free);
        return free;
    }

    static bool NameTaken(dynamic part, string name)
    {
        try { return part.FindObjectByName(name) != null; } catch (Exception) { return false; }
    }

    static bool BodyNamed(dynamic part, string name)
    {
        dynamic bodies = part.Bodies;
        for (int i = 1; i <= (int)bodies.Count; i++)
            if (Convert.ToString(bodies.Item(i).Name) == name) return true;
        return false;
    }

    static bool IsMainBody(dynamic part, dynamic body)
    {
        try { return Convert.ToString(body.Name) == Convert.ToString(part.MainBody.Name); }
        catch (Exception) { return false; }
    }

    // where sketches go: the given body, or KBE_Sketch of this run when it is missing, the designer's PartBody or the run body
    static dynamic SketchesOf(dynamic part, dynamic body)
    {
        if (IsNothing(body) || IsMainBody(part, body) || IsRunBody(part, body)) return RunSketches(part).HybridSketches;
        return body.Sketches;
    }

    static bool IsRunBody(dynamic part, dynamic body)
    {
        RunSets r = Run(part);
        return Is(r.Body, "KBE_Body" + r.Suffix) && Is(body, "KBE_Body" + r.Suffix);
    }

    static dynamic NewSketch(dynamic part, dynamic body, object plane)
    {
        dynamic sketches = SketchesOf(part, body);
        object work = null;
        try { work = part.InWorkObject; } catch (Exception) { }
        dynamic sk = sketches.Add(Ref(part, plane));
        if (work != null) { try { part.InWorkObject = work; } catch (Exception) { } }  // the next solid goes where it would have
        return sk;
    }

    // the shape factory with a body of this run in work: the one in work, else the one the last solid operation went to
    // (points, curves and sketches made in between take the in-work object away), else KBE_Body; never PartBody
    static dynamic RunShapes(dynamic part)
    {
        RunSets r = Run(part);
        try
        {
            dynamic w = part.InWorkObject;
            if (w.Shapes != null && _ownBodies.Contains(Convert.ToString(w.Name))) { r.LastBody = w; return part.ShapeFactory; }
        }
        catch (Exception) { }
        bool own = false;
        try { own = r.LastBody != null && _ownBodies.Contains(Convert.ToString(r.LastBody.Name)); } catch (Exception) { }
        if (!own) r.LastBody = RunBody(part);
        part.InWorkObject = r.LastBody;
        return part.ShapeFactory;
    }

    // the same for a solid of its own (a thickened surface): in a body that holds nothing yet, else a new one
    // <label>_Body. In one body CATIA would add it to the solids there (task 82: "Tangent configurations") and measuring it
    // would measure them all.
    static dynamic SeparateShapes(dynamic part, string label)
    {
        dynamic sf = RunShapes(part);
        if ((int)Run(part).LastBody.Shapes.Count > 0) NewBody(part, FreeName(part, label + "_Body"));
        return sf;
    }

    /// <summary>设定工作对象（几何体、几何图形集或特征）：之后的特征插在它后面 / 建在它里面。</summary>
    public static void SetInWork(dynamic part, dynamic obj)
    {
        part.InWorkObject = obj;
        try { if (_ownBodies.Contains(Convert.ToString(obj.Name))) Run(part).LastBody = obj; } catch (Exception) { }
    }

    /// <summary>几何体中特征的名称（按特征树顺序）；body 为 null 时取主几何体。</summary>
    public static System.Collections.Generic.List<string> ListFeatures(dynamic part, dynamic body)
    {
        if (IsNothing(body)) body = part.MainBody;
        var r = new System.Collections.Generic.List<string>();
        dynamic shapes = body.Shapes;
        for (int i = 1; i <= (int)shapes.Count; i++) r.Add(Convert.ToString(shapes.Item(i).Name));
        return r;
    }

    /// <summary>删除零件中的对象（特征、草图、几何元素），依赖它的特征会报错，删除后请 Update 检查。</summary>
    public static void DeleteObject(dynamic part, dynamic obj)
    {
        Action<dynamic> act = sel => sel.Delete();
        OnSelection((object)part, (object)obj, act, "删除失败：");
    }

    /// <summary>隐藏（show = false）或重新显示零件中的元素、几何图形集（名称或对象）。过程数据（构造元素）用它隐藏，不删除。</summary>
    public static void SetVisible(dynamic part, object element, bool show)
    {
        object obj = element;
        string name = element as string;
        if (name != null)
        {
            obj = null;
            try { obj = part.HybridBodies.Item(name); } catch (Exception) { }
            if (obj == null) obj = FindElement(part, name);
        }
        Action<dynamic> act = sel => sel.VisProperties.SetShow(show ? 0 : 1);
        OnSelection((object)part, obj, act, "隐藏 / 显示失败：");
    }

    // A part edited inside an assembly (12-20 field log): the part document's Selection fails ("The method Delete
    // failed"); the active (product) document's selection works.
    static void OnSelection(object partObj, object obj, Action<dynamic> act, string what)
    {
        dynamic part = partObj;
        var docs = new System.Collections.Generic.List<object> { (object)part.Parent };
        try { object active = Catia.ActiveDocument; if (!ReferenceEquals(active, docs[0])) docs.Add(active); } catch (Exception) { }
        Exception first = null;
        foreach (dynamic d in docs)
        {
            dynamic sel = d.Selection;
            try
            {
                sel.Clear();
                sel.Add(obj);
                act(sel);
                return;
            }
            catch (Exception e) { if (first == null) first = e; }
            finally { try { sel.Clear(); } catch (Exception) { } }
        }
        throw new KbeException(what + (first != null ? first.Message : ""));
    }

    static void HideQuietly(dynamic part, object obj)
    {
        try { SetVisible(part, obj, false); } catch (Exception) { }
    }

    static System.Collections.Generic.List<object> Topology(dynamic part, dynamic body, string kind)
    {
        if (IsNothing(body)) body = part.MainBody;
        dynamic sel = Selection(part);
        var r = new System.Collections.Generic.List<object>();
        try
        {
            sel.Clear();
            sel.Add(body);
            sel.Search("Topology." + kind + ",sel");
            for (int i = 1; i <= (int)sel.Count; i++) r.Add(sel.Item(i).Reference);
        }
        finally { try { sel.Clear(); } catch (Exception) { } }
        return r;
    }

    /// <summary>几何体实体或曲面（如 Split 得到的面）的所有边（Reference 列表，顺序同 CATIA 拓扑）；body 为 null 时取主几何体。
    /// 倒圆角、倒角、按曲线找外插边界边用。</summary>
    public static System.Collections.Generic.List<object> Edges(dynamic part, dynamic body)
    {
        return Topology(part, body, "Edge");
    }

    /// <summary>与面 face 相接（共边或共顶点）的同一实体上的面（Reference 列表）；face 可以是 Reference、
    /// 用户选中面的名称（Selection_RSur:...）。body 为 null 时取主几何体。面很多时较慢（每个面测一次距离）。</summary>
    public static System.Collections.Generic.List<object> AdjacentFaces(dynamic part, dynamic body, object face)
    {
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        dynamic src = face is string ? Ref(part, face) : face;
        dynamic m = ComDispatch.For((object)spa.GetMeasurable(src));
        double area = Convert.ToDouble(m.Area);
        double[] c0 = Cog(m);
        var r = new System.Collections.Generic.List<object>();
        foreach (object f in Topology(part, body, "Face"))
        {
            try
            {
                if (Convert.ToDouble(m.GetMinimumDistance(f)) > 0.001) continue;
                dynamic fm = ComDispatch.For((object)spa.GetMeasurable(f));
                double[] c = Cog(fm);
                if (Math.Abs(Convert.ToDouble(fm.Area) - area) < 1e-9 && Dist(c, c0) < 1e-3) continue;  // 它自己
                r.Add(f);
            }
            catch (Exception) { }
        }
        return r;
    }

    const string AdjustGuide = "请调整引导线：它应在外板与翻边的交界上，每处两侧各一个面";

    // At samples points along each guide piece, the faces of the body passing through the point (normally two).
    static System.Collections.Generic.List<System.Collections.Generic.List<int>> FacesAlong(dynamic part, dynamic body, dynamic geoSet,
        object[] guides, int samples, System.Collections.Generic.List<object> faces, System.Collections.Generic.List<object> points,
        System.Collections.Generic.List<double> lengths = null,  // per row, the length of guide it stands for (mm)
        System.Collections.Generic.List<object> bodyFaces = null)  // gets every face of the body (none: faces told by name)
    {
        if (samples < 1) samples = 1;
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        if (IsNothing(body)) body = OwnerBody(part, guides);
        // only the faces touching the guides are checked at the points (site 12-20: a car panel body of a few hundred
        // faces timed out when every point was checked against every face)
        var curves = new System.Collections.Generic.List<object>();
        foreach (object g in guides) curves.Add(ComDispatch.For((object)spa.GetMeasurable(Ref(part, g))));
        var all = Topology(part, body, "Face");
        string where = Describe(IsNothing(body) ? part.MainBody : body), why = "";
        if (all.Count == 0) throw new KbeException("在 " + where + " 中没有取到面，找不到引导线两侧的面");
        var refused = new System.Collections.Generic.HashSet<object>();  // guides CATIA measured against no face at all
        var measured = new System.Collections.Generic.HashSet<object>();
        foreach (object f in all)
        {
            foreach (object c in curves)
            {
                try
                {
                    double d = Convert.ToDouble(((dynamic)c).GetMinimumDistance(f));
                    measured.Add(c);
                    if (d <= 0.001) { faces.Add(f); break; }
                }
                catch (Exception e) { why = e.Message; refused.Add(c); }
            }
        }
        refused.ExceptWith(measured);
        var pieces = GuidePieces(part, guides, samples);
        var probes = new System.Collections.Generic.List<object>();
        var middle = new System.Collections.Generic.List<object>();  // of a picked edge its middle point: the same two faces all along
        foreach (object[] piece in pieces)
        {
            object g = piece[0];
            int n = (int)piece[1];
            double len = lengths == null ? 0 : GetLength(part, g);
            for (int k = 1; k <= n; k++)
            {
                if (lengths != null) lengths.Add(len / n);
                dynamic p = Built(part, AddPointOnCurve(part, geoSet, g, (double)k / (n + 1), null));
                points.Add(p);
                object pm = ComDispatch.For((object)spa.GetMeasurable(part.CreateReferenceFromObject(p)));
                probes.Add(pm);
                if (!(g is string) || k == (n + 1) / 2) middle.Add(pm);
            }
        }
        if (refused.Count > 0)
        {
            // V5R34 SP6 (assistant logs 12-27): GetMinimumDistance fails from a picked edge to any face, but works from a
            // point to a face. SP3 measures the edge and never comes here.
            Log("CATIA 不能测量引导线到面的距离（" + why + "），改用引导线上的点查找两侧的面");
            bool any = false;
            foreach (object f in all)
                foreach (object c in middle)
                {
                    if (faces.Contains(f)) break;
                    try
                    {
                        double d = Convert.ToDouble(((dynamic)c).GetMinimumDistance(f));
                        any = true;
                        if (d <= 0.001) faces.Add(f);
                    }
                    catch (Exception e) { why = e.Message; }
                }
            if (!any && faces.Count == 0)
            {
                // last resort: the names of edges picked on a solid tell the two faces. Not the first choice: the faces taken
                // by name gave wrong widths where the searched ones had worked (SP6 task 4, 12-27; SP3, site 12-28)
                var own = IsNothing(body) ? null : FacesByName(part, guides, faces);
                if (own == null) throw new KbeException("CATIA 不能测量距离，找不到引导线两侧的面（" + where + " 共 " + all.Count
                    + " 个面，引导线和引导线上的点都测不出；CATIA：" + why + "）。这不是引导线选错");
                Log("引导线两侧的面按所选边的名称取得，共 " + faces.Count + " 个");
                var named = new System.Collections.Generic.List<System.Collections.Generic.List<int>>();
                for (int i = 0; i < pieces.Count; i++)
                    for (int k = 0; k < (int)pieces[i][1]; k++) named.Add(own[i]);
                return named;
            }
        }
        if (faces.Count == 0) Log("在 " + where + " 的 " + all.Count + " 个面中没有与引导线相接的面");
        if (bodyFaces != null) bodyFaces.AddRange(all);
        var rows = new System.Collections.Generic.List<System.Collections.Generic.List<int>>();
        foreach (object probe in probes)
            {
                dynamic m = probe;
                var hits = new System.Collections.Generic.List<int>();
                for (int f = 0; f < faces.Count; f++)
                {
                    try { if (Convert.ToDouble(m.GetMinimumDistance(faces[f])) <= 0.001) hits.Add(f); }
                    catch (Exception) { }
                }
                rows.Add(hits);
            }
        return rows;
    }

    // The names of the two faces beside a picked edge, taken from its own name:
    // "Selection_REdge:(Edge:(Face:(A);Face:(B);None:(Limits1:();Limits2:());Cf14:());GSMBiDim.1;Z0;G10454)"
    // -> "Selection_RSur:(Face:(A);GSMBiDim.1;Z0;G10454)" and the same with B, the form CATIA gives a picked face.
    static System.Collections.Generic.List<string> FaceNamesOfEdge(string edge)
    {
        var r = new System.Collections.Generic.List<string>();
        var tail = System.Text.RegularExpressions.Regex.Match(edge, @";[^;()]+;Z\d+;G\d+\)$");
        const string Head = "Selection_REdge:(Edge:(";
        if (!tail.Success || !edge.StartsWith(Head, StringComparison.Ordinal)) return r;
        int at = Head.Length;
        while (at < edge.Length && string.CompareOrdinal(edge, at, "Face:(", 0, 6) == 0)
        {
            int depth = 0, end = at + 5;
            for (; end < edge.Length; end++)
            {
                if (edge[end] == '(') depth++;
                else if (edge[end] == ')' && --depth == 0) break;
            }
            if (end >= edge.Length) break;
            r.Add("Selection_RSur:(" + edge.Substring(at, end + 1 - at) + tail.Value);
            at = end + 2;  // past ");"
        }
        return r;
    }

    // For each guide the two faces beside it (indexes into faces), read from the names of the picked edges. Null, with
    // faces empty, when a guide is not a picked edge or CATIA does not know a name: the faces are then searched.
    static System.Collections.Generic.List<System.Collections.Generic.List<int>> FacesByName(dynamic part, object[] guides,
        System.Collections.Generic.List<object> faces)
    {
        var names = new System.Collections.Generic.List<string>();
        var found = new System.Collections.Generic.List<object>();
        var rows = new System.Collections.Generic.List<System.Collections.Generic.List<int>>();
        foreach (object g in guides)
        {
            var two = g is string ? FaceNamesOfEdge((string)g) : new System.Collections.Generic.List<string>();
            if (two.Count != 2 || two[0] == two[1]) return null;
            var row = new System.Collections.Generic.List<int>();
            foreach (string n in two)
            {
                if (!names.Contains(n))
                {
                    try
                    {
                        object f = Ref(part, n);
                        if (Convert.ToDouble(ComDispatch.For((object)part.Parent.GetWorkbench("SPAWorkbench").GetMeasurable(f)).Get("Area")) <= 0) return null;
                        names.Add(n);
                        found.Add(f);
                    }
                    catch (Exception e) { Log("按名称取不到引导线一侧的面（" + e.Message + "），改在几何体中查找"); return null; }
                }
                row.Add(names.IndexOf(n));
            }
            rows.Add(row);
        }
        faces.AddRange(found);
        return rows;
    }

    // Whether the middle of an edge lies on an element: used when CATIA refuses to measure the edge itself (V5R34 SP6).
    static bool MiddleOn(dynamic part, dynamic geoSet, object edge, object element)
    {
        dynamic p = null;
        try
        {
            double[] e = GetCurveEnds(part, edge);
            p = Built(part, AddPoint(part, geoSet, e[3], e[4], e[5], null));
            return MeasureInPart(part, p, element) <= 0.01;
        }
        catch (Exception) { return false; }
        finally { if (p != null) DropAll(part, new System.Collections.Generic.List<object> { p }); }
    }

    // Each guide with how many points to take on it. Task 40: the generated code joined the picked edges into one curve
    // (and may cut it) before calling FlangeSides; three points on the whole curve missed some pieces (support only
    // along part of it) or fell on a joint. A curve made of several edges is split back into its edges; one that cannot
    // be split gets a point every ~20 mm.
    static System.Collections.Generic.List<object[]> GuidePieces(dynamic part, object[] guides, int samples)
    {
        var out1 = new System.Collections.Generic.List<object[]>();
        foreach (object g in guides)
        {
            if (!(g is string))
            {
                System.Collections.Generic.List<object> edges = null;
                try { edges = Topology(part, g, "Edge"); } catch (Exception) { }
                if (edges != null && edges.Count > 1)
                {
                    foreach (object e in edges) out1.Add(new object[] { e, samples });
                    continue;
                }
                double len = 0;
                try { len = GetLength(part, g); } catch (Exception) { }
                out1.Add(new object[] { g, Math.Max(samples, Math.Min(40, (int)(len / 20))) });
                continue;
            }
            out1.Add(new object[] { g, samples });
        }
        return out1;
    }

    // The body holding the feature a picked edge comes from ('...Brp:(ThickSurface.1;...'), else null (the main body).
    static dynamic OwnerBody(dynamic part, object[] guides)
    {
        foreach (object g in guides)
        {
            var name = g as string;
            if (name == null) continue;
            var m = System.Text.RegularExpressions.Regex.Match(name, @"Brp:\(([^;()]+)");
            if (!m.Success) continue;
            foreach (dynamic b in part.Bodies)
            {
                foreach (dynamic sh in b.Shapes)
                    if (Convert.ToString(sh.Name) == m.Groups[1].Value) return b;
            }
        }
        return null;
    }

    // Width of each face (mm), measured without building anything: a flange (hem strip) is narrow, the panel wide.
    // 2 x area / perimeter, which tells the sides on V5R34 SP3; area / length of the guide along the face only when that
    // cannot tell them: a face much longer than the guide beside it comes out far too wide (site 12-28: 1217 / 1814 mm
    // for the eleven guides that had worked with the perimeter). rows: the faces at each point, lengths: the length of
    // guide per point. Measurable.Area is in m2.
    internal static System.Collections.Generic.Dictionary<int, double> FaceWidths(dynamic part, System.Collections.Generic.List<object> faces,
        System.Collections.Generic.List<System.Collections.Generic.List<int>> rows, System.Collections.Generic.List<double> lengths)
    {
        var along = new System.Collections.Generic.SortedDictionary<int, double>();
        for (int i = 0; i < rows.Count; i++)
            foreach (int f in rows[i]) along[f] = (along.ContainsKey(f) ? along[f] : 0) + lengths[i];
        var around = new System.Collections.Generic.Dictionary<int, double>();
        var beside = new System.Collections.Generic.Dictionary<int, double>();
        foreach (var kv in along)
        {
            dynamic m = ComDispatch.For((object)part.Parent.GetWorkbench("SPAWorkbench").GetMeasurable(faces[kv.Key]));
            double area = Convert.ToDouble(m.Area) * 1e6, perimeter = double.NaN;
            try { perimeter = Convert.ToDouble(m.Perimeter); } catch (Exception) { }
            around[kv.Key] = perimeter > 0 ? 2 * area / perimeter : double.NaN;
            beside[kv.Key] = area / Math.Max(kv.Value, 1e-9);
            string name = "";
            try { name = Convert.ToString(((dynamic)faces[kv.Key]).DisplayName); } catch (Exception) { }
            Log("引导线旁的面 " + (kv.Key + 1) + "：面积 " + area.ToString("0.#") + " mm²；周长 " + perimeter.ToString("0.#") + " mm，宽度 "
                + around[kv.Key].ToString("0.##") + " mm；沿引导线 " + kv.Value.ToString("0.#") + " mm，宽度 " + beside[kv.Key].ToString("0.##")
                + " mm　" + name);
        }
        if (SidesTold(rows, around)) return around;
        Log("按面积和周长分不出翻边和外板，改用面积 / 引导线长度");
        return SidesTold(rows, beside) || around.ContainsValue(double.NaN) ? beside : around;
    }

    // At every point one face is at least three times as wide as the other.
    static bool SidesTold(System.Collections.Generic.List<System.Collections.Generic.List<int>> rows, System.Collections.Generic.Dictionary<int, double> width)
    {
        foreach (var row in rows)
        {
            double lo = double.MaxValue, hi = 0;
            foreach (int f in row)
            {
                if (double.IsNaN(width[f])) return false;
                lo = Math.Min(lo, width[f]);
                hi = Math.Max(hi, width[f]);
            }
            if (row.Count > 1 && hi < 3 * lo) return false;
        }
        return true;
    }

    static void DropAll(dynamic part, System.Collections.Generic.List<object> items)
    {
        foreach (object x in items)
        {
            try { DeleteObject(part, x); } catch (Exception) { HideQuietly(part, x); }
        }
    }

    /// <summary>引导线两侧的面（Reference 列表）：edges 为一条或首尾相连的几条边线 / 曲线，每段上取 samples 个点，
    /// 取经过这些点的面；每侧沿引导线可能有多个面。只在端点相碰的面不算（AdjacentFaces 会包含）。
    /// 某处不是正好 2 个面时写日志提示调整引导线。临时点建在 geoSet 后删除。body 为 null 时取主几何体。</summary>
    public static System.Collections.Generic.List<object> EdgeFaces(dynamic part, dynamic body, dynamic geoSet, object[] edges, int samples)
    {
        var faces = new System.Collections.Generic.List<object>();
        var points = new System.Collections.Generic.List<object>();
        var r = new System.Collections.Generic.List<object>();
        try
        {
            var rows = FacesAlong(part, body, geoSet, edges, samples, faces, points);
            var seen = new System.Collections.Generic.HashSet<int>();
            foreach (var row in rows)
            {
                if (row.Count != 2) Kbe.Log("EdgeFaces: 引导线上有一处找到 " + row.Count + " 个面。" + AdjustGuide);
                foreach (int f in row) if (seen.Add(f)) r.Add(faces[f]);
            }
        }
        finally { DropAll(part, points); }
        return r;
    }

    /// <summary>FlangeSides 的结果：引导线副本、外板、翻边（每侧多个面时已接合），各侧原来的面，外板沿引导线的边（外插延伸用）。</summary>
    public sealed class FlangeSidesResult
    {
        public dynamic GuideCopy;
        public dynamic Panel;
        public dynamic Flange;  // the faces beside the guide and the next ones outwards
        public dynamic Strip;   // only the faces beside the guide; null when there is nothing further out
        public System.Collections.Generic.List<object> OuterFaces = new System.Collections.Generic.List<object>();
        public System.Collections.Generic.List<object> PanelFaces = new System.Collections.Generic.List<object>();
        public System.Collections.Generic.List<object> FlangeFaces = new System.Collections.Generic.List<object>();
        public System.Collections.Generic.List<double> PanelWidths = new System.Collections.Generic.List<double>();
        public System.Collections.Generic.List<double> FlangeWidths = new System.Collections.Generic.List<double>();
        public System.Collections.Generic.List<object> PanelBoundary = new System.Collections.Generic.List<object>();
    }

    static dynamic Merged(dynamic part, dynamic geoSet, dynamic cons, System.Collections.Generic.List<object> pieces, string name, string failHint)
    {
        if (pieces.Count == 1) return Built(part, Extract(part, geoSet, pieces[0], 3, name));
        var items = new System.Collections.Generic.List<object>();
        for (int k = 0; k < pieces.Count; k++) items.Add(Built(part, Extract(part, cons, pieces[k], 3, name + (k + 1))));
        try { return Built(part, Join(part, geoSet, items.ToArray(), name)); }
        catch (Exception ex) { throw new KbeException(name + " 的几段接合失败（" + ex.Message + "）。" + failHint); }
    }

    // Designer 12-28: the faces beside the guide are only the first part of the flange; the ones across their outward edges
    // belong to it too (one layer). An edge ending at an end of the guide leads along the flange, not outwards. The faces
    // are found with the middle point of each edge (point to face: the measure every CATIA release accepts).
    // Same as catia-mcp _outer_faces.
    internal static System.Collections.Generic.List<object> OuterFaces(dynamic part, dynamic cons, object strip, object guide,
        System.Collections.Generic.List<object> bodyFaces, System.Collections.Generic.List<object> known)
    {
        var r = new System.Collections.Generic.List<object>();
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        double[] g = GetCurveEnds(part, guide);
        double[][] ends = { new[] { g[0], g[1], g[2] }, new[] { g[6], g[7], g[8] } };
        dynamic sm = Measurable(part, strip);
        var near = new System.Collections.Generic.List<object>();
        foreach (object f in bodyFaces)
        {
            if (known.Contains(f)) continue;
            try { if (Convert.ToDouble(sm.GetMinimumDistance(f)) > 0.001) continue; }
            catch (Exception) { }  // refused: decided at the points
            near.Add(f);
        }
        var points = new System.Collections.Generic.List<object>();
        try
        {
            foreach (object e in Topology(part, strip, "Edge"))
            {
                double[] c;
                try { c = GetCurveEnds(part, e); } catch (Exception) { continue; }
                double[] a = { c[0], c[1], c[2] }, b = { c[6], c[7], c[8] };
                if (Dist(a, ends[0]) < 0.01 || Dist(a, ends[1]) < 0.01 || Dist(b, ends[0]) < 0.01 || Dist(b, ends[1]) < 0.01) continue;
                dynamic p = Built(part, AddPoint(part, cons, c[3], c[4], c[5], null));
                points.Add(p);
                dynamic m = ComDispatch.For((object)spa.GetMeasurable(part.CreateReferenceFromObject(p)));
                foreach (object f in near)
                {
                    if (r.Contains(f)) continue;
                    try { if (Convert.ToDouble(m.GetMinimumDistance(f)) <= 0.001) r.Add(f); }
                    catch (Exception) { }
                }
            }
        }
        finally { DropAll(part, points); }
        return r;
    }

    // name_Flange: the faces beside the guide joined with the next layer outwards; only the former when there is none
    static void BuildFlange(dynamic part, dynamic geoSet, dynamic cons, FlangeSidesResult res, System.Collections.Generic.List<object> bodyFaces, string name)
    {
        try
        {
            dynamic strip = Merged(part, cons, cons, res.FlangeFaces, name + "_Strip", AdjustGuide);
            var known = new System.Collections.Generic.List<object>(res.FlangeFaces);
            known.AddRange(res.PanelFaces);
            var outer = OuterFaces(part, cons, strip, res.GuideCopy, bodyFaces, known);
            if (outer.Count > 0)
            {
                var items = new System.Collections.Generic.List<object> { strip };
                for (int k = 0; k < outer.Count; k++)
                {
                    string label = "";
                    try { label = Convert.ToString(((dynamic)outer[k]).DisplayName); } catch (Exception) { }
                    Log("翻边向外多取的面 " + (k + 1) + "：" + label);
                    items.Add(Built(part, Extract(part, cons, outer[k], 3, name + "_Outer" + (k + 1))));
                }
                res.Flange = Built(part, Join(part, geoSet, items.ToArray(), name + "_Flange"));
                res.Strip = strip;
                res.OuterFaces = outer;
                Log("翻边由引导线旁的 " + res.FlangeFaces.Count + " 个面和向外一层的 " + outer.Count + " 个面组成");
                return;
            }
            Log("警告：引导线旁的翻边面外侧没有找到相邻的面，只用引导线旁的 " + res.FlangeFaces.Count + " 个面");
        }
        catch (Exception e) { Log("警告：翻边向外多取一层失败（" + e.Message + "），只用引导线旁的 " + res.FlangeFaces.Count + " 个面"); }
        res.Flange = Merged(part, geoSet, cons, res.FlangeFaces, name + "_Flange", AdjustGuide);
    }

    /// <summary>翻边支撑的输入：由设计师选的引导线（一条，或首尾相连的几条）得到引导线副本 name_Guide、外板 name_Panel、
    /// 翻边 name_Flange。沿引导线取点找两侧的面（只查与引导线相接的面），每处两个面中较窄的（宽度 = 2 × 面积 / 周长，分不出时用
    /// 面积 / 该面所邻引导线的长度；只测量不建元素）是翻边、另一个是外板；翻边再越过这些窄面的外侧边向外多取一层面（OuterFaces；没有或接合不上时写警告，只用窄面）。
    /// 每侧的面提取（不传播：外板与翻边通常相切）后接合。某处不是正好 2 个面、
    /// 两个面宽度相差不到 3 倍、同一个面一处在外板侧一处在翻边侧时报错并提示调整引导线。只新建这三个结果（多段时各段放在
    /// name_Construction 并隐藏），取点用的临时点删除。body 为 null 时取引导线所在的几何体（再不行取主几何体）。</summary>
    public static FlangeSidesResult FlangeSides(dynamic part, dynamic body, dynamic geoSet, object[] guides, string name)
    {
        if (guides == null || guides.Length == 0) throw new KbeException("没有引导线");
        if (string.IsNullOrEmpty(name)) name = "Flange";
        dynamic cons = ProcessSet(part, name + "_Construction");
        var faces = new System.Collections.Generic.List<object>();
        var points = new System.Collections.Generic.List<object>();
        var lengths = new System.Collections.Generic.List<double>();
        var bodyFaces = new System.Collections.Generic.List<object>();
        var res = new FlangeSidesResult();
        try
        {
            System.Collections.Generic.List<System.Collections.Generic.List<int>> rows = FacesAlong(part, body, cons, guides, 3, faces, points, lengths, bodyFaces);
            foreach (var row in rows)
                if (row.Count < 2) throw new KbeException("引导线上有一处找到 " + row.Count + " 个面。" + AdjustGuide);
            // more than two: the point is on a joint of the guide (a vertex shared by more faces): no side to read there
            for (int i = rows.Count - 1; i >= 0; i--)
                if (rows[i].Count != 2) { rows.RemoveAt(i); lengths.RemoveAt(i); }
            if (rows.Count == 0) throw new KbeException("引导线上找不到两侧各一个面的位置。" + AdjustGuide);
            System.Collections.Generic.Dictionary<int, double> width = FaceWidths(part, faces, rows, lengths);
            var side = new System.Collections.Generic.Dictionary<int, bool>();  // true: flange
            foreach (var row in rows)
            {
                int a = row[0], b = row[1];
                int fl = width[a] < width[b] ? a : b, pn = fl == a ? b : a;
                if (width[pn] < 3 * width[fl])
                    throw new KbeException("引导线上有一处两侧的面宽度相近（" + width[fl].ToString("0.#") + " / "
                        + width[pn].ToString("0.#") + " mm），分不出哪个是翻边。" + AdjustGuide);
                bool was;
                if ((side.TryGetValue(fl, out was) && !was) || (side.TryGetValue(pn, out was) && was))
                    throw new KbeException("同一个面一处在外板侧、一处在翻边侧。" + AdjustGuide);
                side[fl] = true;
                side[pn] = false;
            }
            foreach (var kv in side)
            {
                if (kv.Value) { res.FlangeFaces.Add(faces[kv.Key]); res.FlangeWidths.Add(width[kv.Key]); }
                else { res.PanelFaces.Add(faces[kv.Key]); res.PanelWidths.Add(width[kv.Key]); }
            }
            res.GuideCopy = Merged(part, geoSet, cons, new System.Collections.Generic.List<object>(guides), name + "_Guide", "所选的几段引导线应首尾相连");
            res.Panel = Merged(part, geoSet, cons, res.PanelFaces, name + "_Panel", AdjustGuide);
            BuildFlange(part, geoSet, cons, res, bodyFaces, name);
            dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
            foreach (object e in Topology(part, res.Panel, "Edge"))
            {
                try
                {
                    dynamic m = ComDispatch.For((object)spa.GetMeasurable(e));
                    foreach (object p in points)
                        if (Convert.ToDouble(m.GetMinimumDistance(part.CreateReferenceFromObject(p))) <= 0.001) { res.PanelBoundary.Add(e); break; }
                }
                catch (Exception) { if (MiddleOn(part, cons, e, res.GuideCopy)) res.PanelBoundary.Add(e); }
            }
            if (res.PanelBoundary.Count != 1) Kbe.Log("FlangeSides: 外板沿引导线有 " + res.PanelBoundary.Count + " 条边，外插延伸可试用引导线副本");
        }
        finally
        {
            DropAll(part, points);
            HideQuietly(part, cons);
        }
        return res;
    }

    public sealed class FlangeSupportResult
    {
        public FlangeSidesResult Sides;
        public dynamic Guide;   // the guide used (joined, then cut by the Z / Y planes when given)
        public dynamic Flange;  // the flange surface used (F0: cut the same way)
        public System.Collections.Generic.List<object> CutPlanes = new System.Collections.Generic.List<object>();  // name_CPZ, name_CPY (results, visible)
        public dynamic KeepPoint;  // name_Keep: midpoint of the cut guide, on the kept side of every cut plane (null without cuts)
        public dynamic TangentPoint;
        public dynamic Parallel;
        public double DeviationMm;
        public dynamic Trimmed;
        public System.Collections.Generic.List<object> Edges = new System.Collections.Generic.List<object>();
        public System.Collections.Generic.List<object> Extensions = new System.Collections.Generic.List<object>();
        public dynamic Result;
        public System.Collections.Generic.List<double> CheckMm = new System.Collections.Generic.List<double>();
        public string TangentMethod;        // "reflect_line"，或 "extremum"（反射线做不出来时的备用方法）
        public string ExtrapolateBoundary;  // "parallel"（平行曲线作边界一次外插）、"joined"（接合的边）或 "edges"（逐段外插后接合）
        public System.Collections.Generic.List<string> Warnings = new System.Collections.Generic.List<string>();
    }

    /// <summary>翻边支撑一次完成（配方“翻边支撑”，与 catia-mcp catia_flange_support 相同）：
    /// guides 为设计师选的引导线（一条或首尾相连的几条）。先用 FlangeSides 把几段接合成一条 name_Guide 并找出外板 A、翻边 B；
    /// 只在接合后的引导线比例 ratio（通常 0.5）处做一组截面：点、法平面、A 的法线、B 的反射线、交点 = 切点 X；
    /// name_Pra = 接合引导线在 B 上经过 X 的平行曲线；name_C = B 被 Pra 分割后与 A 相接的一侧；
    /// C 沿 Pra 的整条边一次外插 lengthMm → name_D（边界用 Pra；不行时用这些边接合的曲线，再不行才逐段外插后接合）；结果 = D 与 C 接合，名称就是 name（A 不参与）。
    /// CheckMm：引导线两端处真实切点到 Pra 的距离（做不出时为 NaN）。过程数据保留并隐藏。读回用 InspectShape / MeasureInPart。</summary>
    public static FlangeSupportResult FlangeSupport(dynamic part, dynamic body, dynamic geoSet, object[] guides, double lengthMm,
        double ratio, string name)
    {
        return FlangeSupport(part, body, geoSet, guides, lengthMm, ratio, name, null, null);
    }

    /// <summary>同上，带截断（配方“翻边支撑”第 2 步）：cutZPoint / cutYPoint 为截断点（点元素、选中的点或 double[3]，
    /// 为 null 时不截）。给了 Z 向截断点时，经过它做垂直于 Z 轴的平面 name_CPZ（Z = 点的 Z 坐标），截断接合后的引导线
    /// （保留引导线中点一侧）→ name_GZ，再截断翻边曲面（保留与新引导线相接的一侧）→ name_FZ；Y 向同理（name_CPY），
    /// 两个都给时先 Z 后 Y，Y 在 Z 的结果上截。之后的切点、平行曲线、分割、外插都用截断后的引导线和翻边曲面
    /// （结果的 Guide / Flange）。截断平面是输出（放在 geoSet、不隐藏，也在结果的 CutPlanes 里），下一步可用它截断别的曲面
    /// （如文字框线用的后盖曲面）。截断平面与引导线不相交时报错。</summary>
    public static FlangeSupportResult FlangeSupport(dynamic part, dynamic body, dynamic geoSet, object[] guides, double lengthMm,
        double ratio, string name, object cutZPoint, object cutYPoint)
    {
        if (lengthMm <= 0) throw new KbeException("外插延伸长度必须大于 0");
        if (string.IsNullOrEmpty(name)) name = "Flange";
        dynamic cons = ProcessSet(part, name + "_Construction");
        int consBefore = ShapeCount(cons), setBefore = ShapeCount(geoSet);
        if (IsNothing(body)) body = null;
        try { return FlangeSupportCore(part, body, geoSet, guides, lengthMm, ratio, name, cutZPoint, cutYPoint); }
        catch (Exception)
        {
            // designer 12-23: process data is kept for the analysis; the elements CATIA could not build are deactivated
            // (Finish), so later whole-part updates do not stop on them (task 44)
            Log("FlangeSupport 失败：本次生成的元素保留（" + (ShapeCount(cons) - consBefore) + " 个在 " + name
                + "Construction，" + (ShapeCount(geoSet) - setBefore) + " 个在结果几何集），建不出来的已停用，供检查");
            LogTree(part, "FlangeSupport 失败");
            throw;
        }
    }

    /// <summary>根据曲面外的一个点判断曲面方向：把外部点 outside 投影到曲面 surface 上得到垂足 name_Foot，在垂足处做切平面
    /// name_Tangent，取其法向并翻到外部点所在的一侧。返回 6 个数 {nx, ny, nz, 垂足 x, y, z}：前 3 个是指向外部点一侧的单位法向。
    /// 过程元素保留并隐藏。外部点在曲面上（距离小于 0.001 mm）时报错；外部点投影不到曲面上（垂足落在曲面边界外）时投影会失败。</summary>
    public static double[] SurfaceNormalToward(dynamic part, dynamic geoSet, object surface, object outside, string name)
    {
        string label = string.IsNullOrEmpty(name) ? "NormalToward" : name;
        dynamic foot = Built(part, Project(part, geoSet, outside, surface, label + "_Foot"));
        dynamic tangent = Built(part, AddPlaneTangent(part, geoSet, surface, foot, label + "_Tangent"));
        double[] n = GetPlaneNormal(part, tangent);
        double[] o = GetPointCoords(part, outside), f = GetPointCoords(part, foot);
        double h = (o[0] - f[0]) * n[0] + (o[1] - f[1]) * n[1] + (o[2] - f[2]) * n[2];
        HideQuietly(part, foot);
        HideQuietly(part, tangent);
        if (Math.Abs(h) < 0.001)
            throw new KbeException("外部点 " + Describe(outside) + " 在曲面上（距离 " + Math.Abs(h).ToString("0.####") + " mm），判断不了方向：请给曲面外的点");
        if (h < 0) n = new double[] { -n[0], -n[1], -n[2] };
        Log("曲面方向：垂足 (" + f[0].ToString("0.###") + ", " + f[1].ToString("0.###") + ", " + f[2].ToString("0.###")
            + ") 处指向 " + Describe(outside) + " 一侧的法向为 (" + n[0].ToString("0.###") + ", " + n[1].ToString("0.###")
            + ", " + n[2].ToString("0.###") + ")，外部点距曲面 " + Math.Abs(h).ToString("0.###") + " mm");
        return new double[] { n[0], n[1], n[2], f[0], f[1], f[2] };
    }

    /// <summary>点取其位置，其他元素（几何体如 Body.3、实体、文字实体）取重心；object[]（如几个文字实体）取各自位置的平均。与 catia-mcp 的 _point_or_cog 相同。</summary>
    public static double[] PointOrCog(dynamic part, object element)
    {
        var many = element is string ? null : element as System.Collections.IEnumerable;
        if (many != null)
        {
            double[] sum = new double[3];
            int count = 0;
            foreach (object e in many)
            {
                double[] c = PointOrCog(part, e);
                for (int i = 0; i < 3; i++) sum[i] += c[i];
                count++;
            }
            if (count == 0) throw new KbeException("没有给参考元素");
            return new double[] { sum[0] / count, sum[1] / count, sum[2] / count };
        }
        try { return GetPointCoords(part, element); }
        catch (Exception) { return GetCog(part, element); }
    }

    /// <summary>根据曲面外的一个点判断截断后保留哪一侧：用 cutter 分割 element，保留外部点 outside 所在的一侧（不要求相接）。
    /// outside 不是点时（如文字实体、Body.3）取其重心（Kbe.PointOrCog）。与 catia-mcp 的 catia_gsd_split_keep_side 方法相同。
    /// cutter 是平面时按平面判断：外部点和保留部分的重心必须在平面同侧；不是平面时保留离外部点较近的一侧（两侧一样近时报错）。
    /// 保留错了就翻转（不删除重建）。日志写明判断依据。外部点在截断平面上时报错。</summary>
    public static dynamic SplitKeepingSideOf(dynamic part, dynamic geoSet, object element, object cutter, object outside, string name)
    {
        dynamic split = Split(part, geoSet, element, cutter, false, name);
        part.UpdateObject(split);
        return KeepSideOf(part, split, cutter, outside);
    }

    // The keep-side rule of SplitKeepingSideOf on an existing split (shared with OrientToward, designer 12-26).
    static dynamic KeepSideOf(dynamic part, dynamic split, object cutter, object outside)
    {
        double[] o = PointOrCog(part, outside);
        string sn = Convert.ToString(split.Name);
        double[] plane = null;  // {origin, normal}
        try
        {
            object[] a = new object[9];
            Measurable(part, cutter).GetPlane(a);
            double[] n = GetPlaneNormal(part, cutter), v = Doubles(a);
            plane = new double[] { v[0], v[1], v[2], n[0], n[1], n[2] };
        }
        catch { plane = null; }
        if (plane != null)
        {
            Func<double[], double> side = q => (q[0] - plane[0]) * plane[3] + (q[1] - plane[1]) * plane[4] + (q[2] - plane[2]) * plane[5];
            double ho = side(o);
            if (Math.Abs(ho) < 0.001) throw new KbeException("外部点 " + Describe(outside) + " 在截断平面上，判断不了保留哪一侧：请给不在平面上的点");
            double hk = side(Cog(Measurable(part, split)));
            if (hk * ho < 0)
            {
                FlipSide(part, split);
                hk = side(Cog(Measurable(part, split)));
            }
            if (hk * ho <= 0)
                throw new KbeException("分割 " + sn + " 的两侧重心都不在外部点 " + Describe(outside) + " 一侧，请检查截断平面和外部点");
            Log("分割 " + sn + "：按截断平面判断，保留外部点 " + Describe(outside) + " 所在的一侧");
            return split;
        }
        double first = DistanceToAny(part, split, outside);
        FlipSide(part, split);
        double second = DistanceToAny(part, split, outside);
        if (Math.Abs(first - second) <= 0.01)
            throw new KbeException("分割 " + sn + " 的两侧离外部点 " + Describe(outside) + " 一样近（" + first.ToString("0.###")
                + " mm），分不出保留哪一侧：截断元素不是平面时请换一个离某一侧明显更近的点");
        if (first < second) FlipSide(part, split);
        Log("分割 " + sn + "：截断元素不是平面，按距离判断，保留离外部点 " + Describe(outside) + " 较近的一侧（"
            + Math.Min(first, second).ToString("0.###") + " / " + Math.Max(first, second).ToString("0.###") + " mm）");
        return split;
    }

    /// <summary>用翻边支撑的截断平面（r.CutPlanes，先 Z 后 Y）依次截断另一个曲面（如后盖曲面 S1 → S2），保留与翻边支撑
    /// 相同的一侧（与 r.KeepPoint 相接，即截断后引导线所在的一侧）。没有截断平面时原样返回 element。最后的结果名为 name，
    /// 中间结果为 name_1、name_2…（保留，可查）。element 必须与引导线相接（引导线在它的边上），否则报错。</summary>
    public static dynamic CutLikeSupport(dynamic part, dynamic geoSet, object element, FlangeSupportResult r, string name)
    {
        if (r == null || r.CutPlanes.Count == 0) return element;
        if (IsNothing(r.KeepPoint)) throw new KbeException("翻边支撑结果没有 KeepPoint（截断前的旧结果？）：请重新执行翻边支撑");
        object cur = element;
        for (int i = 0; i < r.CutPlanes.Count; i++)
        {
            string n = i == r.CutPlanes.Count - 1 ? name : name + "_" + (i + 1);
            string plane = Convert.ToString(((dynamic)r.CutPlanes[i]).Name);
            try { cur = SplitKeeping(part, geoSet, cur, r.CutPlanes[i], r.KeepPoint, n); }
            catch (Exception e)
            {
                throw new KbeException("用截断平面 " + plane + " 截断 " + Describe(cur) + " 失败（要保留与翻边支撑相同的一侧，"
                    + "即截断后引导线所在的一侧；该曲面要与引导线相接）：" + e.Message);
            }
            Log("CutLikeSupport: " + plane + " 截断后保留与翻边支撑相同的一侧 → " + n);
        }
        return cur;
    }

    static int ShapeCount(dynamic set)
    {
        try { return set == null ? 0 : (int)set.HybridShapes.Count; }
        catch (Exception) { return 0; }
    }

    static FlangeSupportResult FlangeSupportCore(dynamic part, dynamic body, dynamic geoSet, object[] guides, double lengthMm,
        double ratio, string name, object cutZPoint, object cutYPoint)
    {
        var r = new FlangeSupportResult();
        r.Sides = FlangeSides(part, body, geoSet, guides, name);
        dynamic guide = r.Sides.GuideCopy, panel = r.Sides.Panel, flange = r.Sides.Flange;
        dynamic cons = ProcessSet(part, name + "_Construction");
        foreach (object[] cut in new[] { new object[] { "Z", cutZPoint, 2 }, new object[] { "Y", cutYPoint, 1 } })
        {
            if (cut[1] == null) continue;
            string axis = (string)cut[0];
            int k = (int)cut[2];
            double[] q = cut[1] as double[] ?? GetPointCoords(part, cut[1]);
            // the cut planes are results (in geoSet, kept visible): the next step cuts the panel surface with them too
            dynamic cp = Built(part, AddPlaneEquation(part, geoSet, k == 0 ? 1 : 0, k == 1 ? 1 : 0, k == 2 ? 1 : 0, q[k], name + "_CP" + axis),
                axis + " 向截断平面（" + axis + " = " + q[k].ToString("0.###") + "）");
            r.CutPlanes.Add(cp);
            dynamic mid = Built(part, AddPointOnCurve(part, cons, guide, 0.5, null));
            try { guide = SplitKeeping(part, cons, guide, cp, mid, name + "_G" + axis); }
            catch (Exception e)
            {
                throw new KbeException(axis + " 向截断平面（" + axis + " = " + q[k].ToString("0.###") + "）截不断引导线（截断点不在引导线范围内？）："
                    + e.Message);
            }
            dynamic mid2 = Built(part, AddPointOnCurve(part, cons, guide, 0.5, null));
            flange = SplitKeeping(part, cons, flange, cp, mid2, name + "_F" + axis);
            Log("FlangeSupport: 已按 " + axis + " = " + q[k].ToString("0.###") + " 截断引导线和翻边曲面");
        }
        r.Guide = guide;
        r.Flange = flange;
        // run.log 12-25: the panel cut kept the side of the letters, which touched neither side; the designer wants
        // the same side as the support's cut. The cut guide lies on the panel's edge, so its midpoint marks that side.
        if (r.CutPlanes.Count > 0) r.KeepPoint = Built(part, AddPointOnCurve(part, cons, guide, 0.5, name + "_Keep"));
        string method;
        r.TangentPoint = TangentPoint(part, cons, guide, panel, flange, ratio, name + "_X", out method, r.Sides.Strip);
        r.TangentMethod = method;
        if (method != "reflect_line") r.Warnings.Add("切点用了备用方法（截线极值点），不是反射线与截面的交点");
        r.Parallel = ParallelCurveThrough(part, cons, guide, flange, r.TangentPoint, name + "_Pra");
        r.DeviationMm = MeasureInPart(part, r.Parallel, r.TangentPoint);
        r.Trimmed = SplitKeeping(part, cons, flange, r.Parallel, panel, name + "_C");
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        object praRef = part.CreateReferenceFromObject(r.Parallel), panelRef = part.CreateReferenceFromObject(panel);
        foreach (object e in Topology(part, r.Trimmed, "Edge"))
        {
            try  // along Pra, not one of the short edges from the guide (those touch A)
            {
                dynamic m = ComDispatch.For((object)spa.GetMeasurable(e));
                if (Convert.ToDouble(m.GetMinimumDistance(praRef)) <= 0.001 && Convert.ToDouble(m.GetMinimumDistance(panelRef)) > 0.001)
                    r.Edges.Add(e);
            }
            catch (Exception) { if (MiddleOn(part, cons, e, r.Parallel)) r.Edges.Add(e); }
        }
        if (r.Edges.Count == 0) throw new KbeException("切出的翻边在平行曲线上没有边：检查分割结果，切点可能在翻边圆弧的端部");
        string boundary;
        r.Extensions.Add(ExtrapolateAlong(part, cons, r.Parallel, r.Edges, r.Trimmed, lengthMm, name + "_D", out boundary));
        r.ExtrapolateBoundary = boundary;
        if (boundary == "edges") r.Warnings.Add("不能一次外插，改为逐段外插后接合");
        var all = new System.Collections.Generic.List<object>(r.Extensions);
        all.Add(r.Trimmed);
        r.Result = Join(part, geoSet, all.ToArray(), name);
        foreach (double end in new[] { 0.0, 1.0 })
        {
            try
            {
                string how;
                dynamic t = TangentPoint(part, cons, guide, panel, flange, end, null, out how, r.Sides.Strip);
                r.CheckMm.Add(MeasureInPart(part, r.Parallel, t));
            }
            catch (Exception) { r.CheckMm.Add(double.NaN); }
        }
        if (r.DeviationMm > 0.01)
        {
            Log("FlangeSupport: 平行曲线距切点 " + r.DeviationMm.ToString("0.####") + " mm");
            r.Warnings.Add("平行曲线距切点 " + r.DeviationMm.ToString("0.####") + " mm（超过 0.01 mm）");
        }
        foreach (object h in new object[] { guide, panel, flange, cons }) HideQuietly(part, h);
        return r;
    }

    // One extrapolation along the whole cut (task 36: C has one edge per flange face; extrapolating them one by one left
    // short pieces that CATIA could not update, e.g. _D8). The cut is the parallel curve itself, so it is the boundary;
    // else the edges joined into one curve; only then edge by edge (_D1.., failing on the first piece that cannot be built).
    static dynamic ExtrapolateAlong(dynamic part, dynamic cons, object cut, System.Collections.Generic.List<object> edges,
        object surface, double lengthMm, string name, out string boundary)
    {
        string why = "";
        foreach (int how in new[] { 0, 1 })
        {
            dynamic edge = cut, joined = null, d = null;
            try
            {
                if (how == 1)
                {
                    if (edges.Count < 2) continue;
                    joined = Built(part, Join(part, cons, edges.ToArray(), name + "_Edge"));
                    edge = joined;
                }
                d = Built(part, Extrapolate(part, cons, edge, surface, lengthMm, name));
                Log("FlangeSupport: 外插一次完成（边界：" + (how == 0 ? "平行曲线" : "接合的 " + edges.Count + " 段边") + "）");
                boundary = how == 0 ? "parallel" : "joined";
                return d;
            }
            catch (Exception e)
            {
                why += (how == 0 ? "平行曲线作边界：" : "接合边作边界：") + e.Message + "；";
                // designer 12-23: nothing is deleted; a failed attempt stays in the tree (Finish deactivates what CATIA
                // refused), hidden, for the designer to see why
                if (d != null) HideQuietly(part, d);
                if (joined != null) HideQuietly(part, joined);
            }
        }
        Log("FlangeSupport: 不能一次外插（" + why + "），改为逐段外插 " + edges.Count + " 段");
        boundary = "edges";
        var pieces = new System.Collections.Generic.List<object>();
        for (int i = 0; i < edges.Count; i++)
            pieces.Add(Built(part, Extrapolate(part, cons, edges[i], surface, lengthMm, name + (i + 1)),
                "第 " + (i + 1) + "/" + edges.Count + " 段外插（" + name + (i + 1) + "）"));
        return Built(part, Join(part, cons, pieces.ToArray(), name), "逐段外插的接合");
    }

    /// <summary>整车坐标系（当前装配顶层产品）中的方向换算到零件坐标系：零件在装配中编辑时按各级实例的位置换算；
    /// 单独打开零件时零件坐标系就是整车坐标系，原样返回。如加厚、拉伸方向“整车 X+”：VehicleDirection(part, 1, 0, 0)。</summary>
    public static double[] VehicleDirection(dynamic part, double dx, double dy, double dz)
    {
        double[] d = { dx, dy, dz };
        dynamic doc = ActiveDocument();
        if (!Convert.ToString(doc.Name).EndsWith(".CATProduct", StringComparison.OrdinalIgnoreCase)) return d;
        string target = Convert.ToString(part.Parent.FullName);
        var path = new System.Collections.Generic.List<object>();
        if (!FindInstance(doc.Product, target, path, 0)) throw new KbeException("当前装配中找不到零件 " + target);
        foreach (object c in path)
        {
            dynamic pos = ComDispatch.For((object)((dynamic)c).Position);
            object[] m = new object[12];
            pos.GetComponents(m);
            double[] r = Doubles(m);
            d = new double[] { r[0] * d[0] + r[1] * d[1] + r[2] * d[2], r[3] * d[0] + r[4] * d[1] + r[5] * d[2], r[6] * d[0] + r[7] * d[1] + r[8] * d[2] };
        }
        return d;
    }

    static bool FindInstance(dynamic product, string target, System.Collections.Generic.List<object> path, int depth)
    {
        int n;
        dynamic items;
        try { items = product.Products; n = (int)items.Count; }
        catch (Exception) { return false; }
        for (int i = 1; i <= n; i++)
        {
            dynamic c = items.Item(i);
            path.Add(c);
            string full = null;
            try { full = Convert.ToString(c.ReferenceProduct.Parent.FullName); }
            catch (Exception) { }
            if (string.Equals(full, target, StringComparison.OrdinalIgnoreCase)) return true;
            if (depth < 20 && FindInstance(c, target, path, depth + 1)) return true;
            path.RemoveAt(path.Count - 1);
        }
        return false;
    }

    /// <summary>相接面中位于方向 (dx, dy, dz) 一侧的（中心连线与方向夹角 60° 以内），最对齐的排在前面。
    /// 例：(0, 0, 1) 取选中面上方的相邻面。</summary>
    public static System.Collections.Generic.List<object> AdjacentFacesToward(dynamic part, dynamic body, object face, double dx, double dy, double dz)
    {
        double n = Math.Sqrt(dx * dx + dy * dy + dz * dz);
        if (n == 0) throw new KbeException("方向不能是 (0, 0, 0)");
        dynamic spa = part.Parent.GetWorkbench("SPAWorkbench");
        dynamic src = face is string ? Ref(part, face) : face;
        double[] c0 = Cog(ComDispatch.For((object)spa.GetMeasurable(src)));
        var scored = new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<double, object>>();
        foreach (object f in AdjacentFaces(part, body, src))
        {
            double[] c = Cog(ComDispatch.For((object)spa.GetMeasurable(f)));
            double len = Dist(c, c0);
            if (len == 0) continue;
            double cos = ((c[0] - c0[0]) * dx + (c[1] - c0[1]) * dy + (c[2] - c0[2]) * dz) / (len * n);
            if (cos >= 0.5) scored.Add(new System.Collections.Generic.KeyValuePair<double, object>(cos, f));
        }
        scored.Sort(delegate(System.Collections.Generic.KeyValuePair<double, object> a, System.Collections.Generic.KeyValuePair<double, object> b) { return b.Key.CompareTo(a.Key); });
        var r = new System.Collections.Generic.List<object>();
        foreach (var kv in scored) r.Add(kv.Value);
        return r;
    }

    /// <summary>在 CATIA 中选中这些元素（高亮给设计师确认），elements 为 Reference 或对象。</summary>
    public static void Highlight(dynamic part, System.Collections.Generic.IEnumerable<object> elements)
    {
        dynamic sel = Selection(part);
        sel.Clear();
        foreach (object e in elements) sel.Add(e);
    }

    // ---------- 检具：字母（实体）在后盖上的投影框 ----------

    const double FrameFar = 5000.0;  // 测量平面离中心的距离（mm），在任何字母之外

    static double Dot3(double[] a, double[] b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

    static double[] Unit3(double[] a)
    {
        double n = Math.Sqrt(Dot3(a, a));
        if (n < 1e-12) throw new KbeException("方向为零（参考方向与后盖法向平行？请选沿字母排列方向的曲线或直线）");
        return new double[] { a[0] / n, a[1] / n, a[2] / n };
    }

    /// <summary>字母实体在后盖上的范围（查询）：返回 {cx,cy,cz, nx,ny,nz, ux,uy,uz, vx,vy,vz, uMin,uMax,vMin,vMax}。
    /// c 为各字母重心的平均值投影到后盖 panel 上的点，n 为该点处后盖法向；u 为参考曲线 reference（后盖上沿字母排列方向
    /// 的曲线 / 直线，取离 c 最近处的切向）去掉法向分量，v = n × u；范围是字母整个实体沿 ±u、±v 离 c 最远的距离
    /// （用远处平面到实体的最小距离求得，精确，不取样）。临时元素放在 geoSet 中并在返回前删除。
    /// 字母必须和后盖在同一个零件里（装配中先复制过来）。</summary>
    public static double[] LettersExtent(dynamic part, dynamic geoSet, object[] solids, object panel, object reference)
    {
        return LettersExtent(part, geoSet, solids, panel, reference, null);
    }

    /// <summary>同上；normal 为垂直于文字的方向（直线、平面或 double[3]）时先做平面：经过字母重心、垂直于 normal，
    /// 框只在这个平面上算，不把重心投影到后盖（后盖由选中的面接合、缺面时投影会失败，任务 43/44）；panel 可为 null。</summary>
    public static double[] LettersExtent(dynamic part, dynamic geoSet, object[] solids, object panel, object reference, object normal)
    {
        solids = SolidBodies(part, solids);
        var temp = new System.Collections.Generic.List<object>();
        bool ok = false;
        try
        {
            double[] r = FrameAxes(part, geoSet, solids, panel, reference, temp, normal);
            double[] c = { r[0], r[1], r[2] }, u = { r[6], r[7], r[8] }, v = { r[9], r[10], r[11] };
            double[] e = FrameExtent(part, geoSet, solids, c, u, v);
            double[] all = new double[16];
            Array.Copy(r, all, 12);
            Array.Copy(e, 0, all, 12, 4);
            ok = true;
            return all;
        }
        finally
        {
            // a query: its temporary elements go when it succeeds; after a failure they stay, hidden, for the designer
            for (int i = temp.Count - 1; i >= 0; i--)
            {
                if (ok) { try { DeleteObject(part, temp[i]); } catch (Exception) { } }
                else HideQuietly(part, temp[i]);
            }
        }
    }

    /// <summary>检具：包含所有字母实体的最小框，投影到后盖 panel 上，返回 4 条曲线 {U1, V2, U2, V1}
    /// （U1 / U2 沿 u，在 -v / +v 侧；V1 / V2 沿 v，在 -u / +u 侧）。框在字母中心处后盖的切平面内，方向见 LettersExtent，
    /// 四边各外扩 marginMm，再沿该处后盖法向投影到后盖上。曲线命名 name_U1 等；构造元素（中心点、法线 name_N、
    /// 轴线 name_U / name_V，可作平移方向）放在 constructionSet。</summary>
    public static dynamic[] ProjectedFrame(dynamic part, dynamic geoSet, dynamic constructionSet, object[] solids, object panel,
        object reference, double marginMm, string name)
    {
        return ProjectedFrame(part, geoSet, constructionSet, solids, panel, reference, null, marginMm, name);
    }

    /// <summary>同上；给了垂直于文字的方向 normal 时，框所在平面先按它做出来（见 LettersExtent），再沿 normal 投影到后盖。</summary>
    public static dynamic[] ProjectedFrame(dynamic part, dynamic geoSet, dynamic constructionSet, object[] solids, object panel,
        object reference, object normal, double marginMm, string name)
    {
        solids = SolidBodies(part, solids);
        var keep = new System.Collections.Generic.List<object>();
        double[] r = FrameAxes(part, constructionSet, solids, panel, reference, keep, normal);
        double[] c = { r[0], r[1], r[2] }, n = { r[3], r[4], r[5] }, u = { r[6], r[7], r[8] }, v = { r[9], r[10], r[11] };
        double[] e = FrameExtent(part, constructionSet, solids, c, u, v);
        double u0 = e[0] - marginMm, u1 = e[1] + marginMm, v0 = e[2] - marginMm, v1 = e[3] + marginMm;
        Func<double, double, string, dynamic> pt = (a, b, label) => Built(part, AddPoint(part, constructionSet,
            c[0] + a * u[0] + b * v[0], c[1] + a * u[1] + b * v[1], c[2] + a * u[2] + b * v[2], name + "_" + label));
        dynamic p1 = pt(u0, v0, "P1"), p2 = pt(u1, v0, "P2"), p3 = pt(u1, v1, "P3"), p4 = pt(u0, v1, "P4");
        dynamic o = pt(0, 0, "O");
        Built(part, AddLine(part, constructionSet, o, pt(1, 0, "OU"), name + "_U"));
        Built(part, AddLine(part, constructionSet, o, pt(0, 1, "OV"), name + "_V"));
        dynamic[][] sides = { new dynamic[] { p1, p2 }, new dynamic[] { p2, p3 }, new dynamic[] { p4, p3 }, new dynamic[] { p1, p4 } };
        string[] labels = { "U1", "V2", "U2", "V1" };
        dynamic f = part.HybridShapeFactory;
        var curves = new dynamic[4];
        for (int i = 0; i < 4; i++)
        {
            dynamic line = Built(part, AddLine(part, constructionSet, sides[i][0], sides[i][1], name + "_" + labels[i] + "_Plane"));
            dynamic pr = f.AddNewProject(Ref(part, line), Ref(part, panel));
            pr.Normal = false;
            pr.Direction = f.AddNewDirectionByCoord(n[0], n[1], n[2]);
            curves[i] = Built(part, Finish(part, geoSet, pr, name + "_" + labels[i]));
        }
        HideQuietly(part, constructionSet);  // process data (centre, normal, corners, axis lines) is kept, hidden
        return curves;
    }

    /// <summary>旧签名（兼容还没有第二个外扩距离的生成程序）。</summary>
    public static dynamic[] FrameSketch(dynamic part, dynamic constructionSet, dynamic body, object[] solids, object panel,
        object reference, double marginMm, double offsetMm, string name)
    {
        return FrameSketch(part, constructionSet, body, solids, panel, reference, marginMm, offsetMm, 0.0, name);
    }

    /// <summary>检具：同 ProjectedFrame 的字母框，画在平面上（不投影到后盖）：草图 1 name_Sketch1 为框（四边各外扩 marginMm，通常 0），
    /// 草图 2 name_Sketch2 为草图 1 四边再外扩 offsetMm（工具输入默认 5；0 时只建草图 1）；给了第二个外扩 offset2Mm 时，
    /// 草图 3 name_Sketch3 为草图 2 四边再外扩 offset2Mm（0 时只建前两个；offset2Mm > 0 时 offsetMm 必须 > 0）。草图都建在 body 中、
    /// 同一个草图平面 name_Plane 上（过字母中心、垂直于后盖法向，放在 constructionSet 并隐藏）。返回按配置的 [草图 1, 草图 2, 草图 3]。
    /// 同名前缀已有框线时，旧的草图和平面改名为 name_Old&lt;k&gt;_... 并隐藏（不删除），再建新的一组。
    /// 查询用 LettersExtent / 读草图几何。</summary>
    public static dynamic[] FrameSketch(dynamic part, dynamic constructionSet, dynamic body, object[] solids, object panel,
        object reference, double marginMm, double offsetMm, double offset2Mm, string name)
    {
        return FrameSketch(part, constructionSet, body, solids, panel, reference, null, marginMm, offsetMm, offset2Mm, name);
    }

    /// <summary>同上；normal 为垂直于文字的方向（直线、平面或 double[3]）：先做平面（经过字母重心、垂直于 normal），
    /// 框和三个草图都在这个平面上，不用后盖（panel 可为 null）。设计师给了文字法向时优先用这个（任务 43/44）。</summary>
    public static dynamic[] FrameSketch(dynamic part, dynamic constructionSet, dynamic body, object[] solids, object panel,
        object reference, object normal, double marginMm, double offsetMm, double offset2Mm, string name)
    {
        solids = SolidBodies(part, solids);
        string label = string.IsNullOrEmpty(name) ? "FrameSketch" : name;
        KeepOldFrame(part, constructionSet, body, label);
        label = FreePrefix(part, label);
        var keep = new System.Collections.Generic.List<object>();
        double[] r = FrameAxes(part, constructionSet, solids, panel, reference, keep, normal);
        double[] c = { r[0], r[1], r[2] }, n = { r[3], r[4], r[5] }, u = { r[6], r[7], r[8] }, v = { r[9], r[10], r[11] };
        double[] e = FrameExtent(part, constructionSet, solids, c, u, v);
        dynamic pl = Built(part, AddPlaneEquation(part, constructionSet, n[0], n[1], n[2], Dot3(n, c), label + "_Plane"), "草图平面");
        var margins = new System.Collections.Generic.List<double> { marginMm };
        if (offsetMm > 0)
        {
            margins.Add(marginMm + offsetMm);
            if (offset2Mm > 0) margins.Add(marginMm + offsetMm + offset2Mm);
        }
        else if (offset2Mm > 0)
        {
            throw new KbeException("外扩草图 3 需要先有草图 2：offsetMm 必须大于 0");
        }
        var result = new dynamic[margins.Count];
        for (int k = 0; k < margins.Count; k++)
        {
            double m = margins[k];
            double[][] uv = { new[] { e[0] - m, e[2] - m }, new[] { e[1] + m, e[2] - m },
                new[] { e[1] + m, e[3] + m }, new[] { e[0] - m, e[3] + m } };
            double[] a;
            dynamic sk = SketchBeginAt(part, body, pl, c, n, u, out a);
            sk.Name = label + "_Sketch" + (k + 1);
            var xy = new double[4][];
            for (int i = 0; i < 4; i++)
            {
                double[] p = { c[0] + uv[i][0] * u[0] + uv[i][1] * v[0], c[1] + uv[i][0] * u[1] + uv[i][1] * v[1],
                    c[2] + uv[i][0] * u[2] + uv[i][1] * v[2] };
                double[] rel = { p[0] - a[0], p[1] - a[1], p[2] - a[2] };
                xy[i] = new[] { Dot3(rel, new[] { a[3], a[4], a[5] }), Dot3(rel, new[] { a[6], a[7], a[8] }) };
            }
            for (int i = 0; i < 4; i++) SketchLine(sk, xy[i][0], xy[i][1], xy[(i + 1) % 4][0], xy[(i + 1) % 4][1]);
            SketchEnd(part, sk);
            CheckSketchAxis(sk, a);
            result[k] = sk;
        }
        HideQuietly(part, constructionSet);
        return result;
    }

    // A feature inside a body (e.g. "Solid.1" of Body.3, assistant log 12-20) stands for its body: projecting or measuring
    // the feature alone fails. Body names become the body objects.
    static object[] SolidBodies(dynamic part, object[] solids)
    {
        if (solids == null) return null;
        var out1 = new System.Collections.Generic.List<object>();
        var seen = new System.Collections.Generic.HashSet<string>();
        foreach (object x in solids)
        {
            string name = x as string;
            object y = x;
            if (name != null) y = SolidOwner(part, name.Trim(), true);
            string key = y is string ? (string)y : Describe(y);
            if (seen.Add(key)) out1.Add(y);
        }
        return out1.ToArray();
    }

    static double[] FrameAxes(dynamic part, dynamic geoSet, object[] solids, object panel, object reference,
        System.Collections.Generic.List<object> made, object normalDir)
    {
        if (solids == null || solids.Length == 0) throw new KbeException("没有给字母实体");
        double[] c0 = new double[3];
        foreach (object x in solids)
        {
            double[] g = Cog(Measurable(part, x));
            for (int k = 0; k < 3; k++) c0[k] += g[k] / solids.Length;
        }
        dynamic raw = Built(part, AddPoint(part, geoSet, c0[0], c0[1], c0[2], null), "字母重心点");
        made.Add(raw);
        dynamic centre;
        double[] n, t;
        double[] hit = null;
        if (normalDir != null)  // the plane first (tasks 43/44): no projection of the centre onto the panel
        {
            n = DirectionOf(part, normalDir);
            centre = raw;
            if (panel != null)
            {
                // designer 12-23: the text normal through the letters' centre meets the panel at the frame's centre; the
                // text normal alone sets the plane's orientation (the panel normal is not used)
                try
                {
                    dynamic axis = AddLineInfinite(part, geoSet, raw, n, "TextNormalAxis");  // task 51: infinite
                    made.Add(axis);
                    dynamic p = Built(part, Intersect(part, geoSet, axis, panel, "TextNormalOnPanel"), "文字法线与后盖的交点");
                    made.Add(p);
                    hit = GetPointCoords(part, p);
                    Log("文字框平面：文字法线与后盖交于 (" + Math.Round(hit[0], 3) + ", " + Math.Round(hit[1], 3) + ", "
                        + Math.Round(hit[2], 3) + ")，平面经过该点、垂直于文字法向");
                    centre = p;
                }
                catch (Exception e)
                {
                    hit = null;
                    Log("文字框平面：文字法线与后盖的交点做不出来（" + e.Message + "），改用经过字母重心、垂直于文字法向的平面");
                }
            }
            double[] on = hit ?? c0;
            made.Add(Built(part, AddPlaneEquation(part, geoSet, n[0], n[1], n[2], Dot3(n, on), "TextFramePlane"), "文字框平面"));
        }
        else
        {
            if (panel == null) throw new KbeException("没有给后盖曲面，也没有给垂直于文字的方向");
            centre = Built(part, Project(part, geoSet, raw, panel, null), "字母重心投影到后盖曲面（" + Describe(panel) + "）的点"
                + "（失败时可改为给出垂直于文字的方向，先做平面）");
            made.Add(centre);
            dynamic normal = Built(part, AddLineNormal(part, geoSet, panel, centre, 50.0, null), "后盖在字母中心处的法线");
            made.Add(normal);
            n = GetLineDirection(part, normal);
        }
        double[] vec = reference as double[];
        if (vec != null) t = vec;
        else if (normalDir != null) t = RunOnPlane(part, geoSet, reference, n, hit ?? c0, made);
        else
        {
            t = ReferenceDirection(part, geoSet, centre, reference, made);
        }
        double k0 = Dot3(t, n);
        double[] u = Unit3(new double[] { t[0] - k0 * n[0], t[1] - k0 * n[1], t[2] - k0 * n[2] });
        double[] v = Unit3(Cross(n, u));
        double[] c = hit ?? (normalDir != null ? c0 : GetPointCoords(part, centre));
        return new double[] { c[0], c[1], c[2], n[0], n[1], n[2], u[0], u[1], u[2], v[0], v[1], v[2] };
    }

    // A direction from a vector double[3], a line or curve (start to end), or a plane (its normal).
    static double[] DirectionOf(dynamic part, object x)
    {
        var vec = x as double[];
        if (vec != null) return Unit3(vec);
        try { return Unit3(GetLineDirection(part, x)); }
        catch (Exception) { }
        try { return Unit3(GetPlaneNormal(part, x)); }
        catch (Exception) { }
        try
        {
            double[] e = GetCurveEnds(part, x);
            return Unit3(new double[] { e[6] - e[0], e[7] - e[1], e[8] - e[2] });
        }
        catch (Exception e)
        {
            throw new KbeException("垂直于文字的方向（" + Describe(x) + "）取不出方向：请选一条直线或平面，或给出方向向量（" + e.Message + "）");
        }
    }

    // Direction of the letters' run at the point of 'reference' nearest the centre. Task 40: the run was picked as an edge
    // of the solid (Selection_REdge ... ThickSurface.1 ...): projecting a point onto that edge does not update. So: the
    // edge itself, then a curve extracted from it, then the direction from its start to its end (a straight or gently
    // curved run).
    static double[] ReferenceDirection(dynamic part, dynamic geoSet, dynamic centre, object reference,
        System.Collections.Generic.List<object> made)
    {
        double[] straight = StraightDirection(part, reference);
        if (straight != null) return straight;  // task 51: a straight run needs no projection (failed on a solid's edge)
        string why = "";
        foreach (int how in new[] { 0, 1 })
        {
            dynamic curve = reference, copy = null, near = null, tan = null;
            try
            {
                if (how == 1)
                {
                    copy = Built(part, Extract(part, geoSet, reference, 3, null));
                    made.Add(copy);
                    curve = copy;
                }
                near = Built(part, Project(part, geoSet, centre, curve, null));
                made.Add(near);
                tan = Built(part, AddLineTangent(part, geoSet, curve, near, 50.0, null));
                made.Add(tan);
                return GetLineDirection(part, tan);
            }
            catch (Exception e)
            {
                why += (how == 0 ? "直接投影：" : "提取后投影：") + e.Message + "；";
                foreach (object x in new object[] { tan, near })  // kept (deactivated) for the designer to see why
                    if (x != null) made.Remove(x);
            }
        }
        try
        {
            double[] e = GetCurveEnds(part, reference);
            Log("文字走向：投影到走向参考失败（" + why + "），改用它起点到终点的方向");
            return Unit3(new double[] { e[6] - e[0], e[7] - e[1], e[8] - e[2] });
        }
        catch (Exception e)
        {
            throw new KbeException("文字走向参考（" + Describe(reference) + "）取不出方向（" + why + e.Message
                + "）：请选一条曲线或直线，或给出方向向量");
        }
    }

    // Designer 12-23: the run's start and end projected onto the frame plane; the line between them is the long side.
    // No projection onto the run itself (task 64: it failed when the run did not reach past the letters).
    static double[] RunOnPlane(dynamic part, dynamic geoSet, object reference, double[] n, double[] on,
        System.Collections.Generic.List<object> made)
    {
        double[] e;
        try { e = GetCurveEnds(part, reference); }
        catch (Exception x)
        {
            throw new KbeException("文字走向参考（" + Describe(reference) + "）取不到起点和终点（" + x.Message + "）：请选一条曲线或直线");
        }
        var ends = new double[2][];
        for (int k = 0; k < 2; k++)
        {
            double[] q = { e[6 * k], e[6 * k + 1], e[6 * k + 2] };
            double d = Dot3(new double[] { q[0] - on[0], q[1] - on[1], q[2] - on[2] }, n);
            ends[k] = new double[] { q[0] - d * n[0], q[1] - d * n[1], q[2] - d * n[2] };
            made.Add(Built(part, AddPoint(part, geoSet, ends[k][0], ends[k][1], ends[k][2], "TextRun" + (k == 0 ? "Start" : "End")),
                "文字走向" + (k == 0 ? "起点" : "终点") + "在文字框平面上的投影"));
        }
        double[] t = { ends[1][0] - ends[0][0], ends[1][1] - ends[0][1], ends[1][2] - ends[0][2] };
        if (Math.Sqrt(Dot3(t, t)) < 1e-6) throw new KbeException("文字走向参考与文字法向平行：请选一条沿字母排列方向的曲线或直线");
        Log("文字走向：参考曲线起点、终点投影到文字框平面，连线为框的长边方向");
        return t;
    }

    // Start-to-end direction of a straight curve or edge (its middle point on the chord), else null.
    static double[] StraightDirection(dynamic part, object curve)
    {
        double[] e;
        try { e = GetCurveEnds(part, curve); }
        catch (Exception) { return null; }
        double[] t = { e[6] - e[0], e[7] - e[1], e[8] - e[2] };
        double len = Math.Sqrt(Dot3(t, t));
        if (len < 1e-6) return null;
        t = new double[] { t[0] / len, t[1] / len, t[2] / len };
        double[] rel = { e[3] - e[0], e[4] - e[1], e[5] - e[2] };
        double k = Dot3(rel, t);
        double[] off = { rel[0] - k * t[0], rel[1] - k * t[1], rel[2] - k * t[2] };
        return Math.Sqrt(Dot3(off, off)) <= 1e-3 * len ? t : null;
    }

    static double[] FrameExtent(dynamic part, dynamic geoSet, object[] solids, double[] c, double[] u, double[] v)
    {
        Func<double[], double> reach = d =>
        {
            dynamic pl = Built(part, AddPlaneEquation(part, geoSet, d[0], d[1], d[2], Dot3(d, c) + FrameFar, null));
            try
            {
                double best = double.MinValue;
                foreach (object x in solids) best = Math.Max(best, FrameFar - MeasureInPart(part, pl, x));
                return best;
            }
            finally { DeleteObject(part, pl); }
        };
        return new double[] {
            -reach(new double[] { -u[0], -u[1], -u[2] }), reach(u),
            -reach(new double[] { -v[0], -v[1], -v[2] }), reach(v) };
    }

    // ---------- 检具：曲面整体曲率（翻边 / 外板）、按坐标轴截断、曲面上布圆 ----------

    /// <summary>查询：曲面整体曲率，用于判断是否翻边区域。在曲面边界一圈取 samples 个点（再加中心和对边中点投影到曲面上的点），
    /// 取各点处曲面法向；对每两个点按“法向转过的角度 / 两点距离”求圆弧半径 R = d / (2 sin(角/2))。
    /// 返回 {最小半径 mm（平面为 -1）, 中位半径 mm（平面为 -1）, 法向最大夹角（度）, 取样点数}。
    /// 翻边（包边圆角）半径小，外板半径大；可与阈值（如 50 mm）比较，或用 MostCurved 在几个曲面中找翻边。
    /// 是取样估算（比取样间距窄的圆角可能漏掉）；临时元素在 geoSet 中建，返回前删除。</summary>
    public static double[] SurfaceCurvature(dynamic part, dynamic geoSet, object surface, int samples)
    {
        if (samples < 6) samples = 6;
        var temp = new System.Collections.Generic.List<object>();
        try
        {
            surface = AsSurface(part, geoSet, surface, temp);
            var pts = new System.Collections.Generic.List<double[]>();
            var nrm = new System.Collections.Generic.List<double[]>();
            dynamic bnd = Built(part, Boundary(part, geoSet, surface, null));
            temp.Add(bnd);
            double[] g = Cog(Measurable(part, surface));
            dynamic cog = Built(part, AddPoint(part, geoSet, g[0], g[1], g[2], null));
            temp.Add(cog);
            var names = new System.Collections.Generic.List<dynamic>();
            dynamic start = Built(part, Project(part, geoSet, cog, bnd, null));
            temp.Add(start);
            names.Add(start);
            for (int k = 1; k < samples; k++)
            {
                dynamic p = Built(part, AddPointOnCurveFrom(part, geoSet, bnd, start, (double)k / samples, null));
                temp.Add(p);
                names.Add(p);
            }
            var xyz = new System.Collections.Generic.List<double[]>();
            foreach (dynamic p in names) xyz.Add(GetPointCoords(part, p));
            var inner = new System.Collections.Generic.List<dynamic> { cog };
            int half = samples / 2;
            for (int k = 0; k < half; k++)
            {
                double[] a = xyz[k], b = xyz[k + half];
                dynamic m = Built(part, AddPoint(part, geoSet, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2, null));
                temp.Add(m);
                inner.Add(m);
            }
            foreach (dynamic raw in inner)
            {
                try
                {
                    dynamic on = Built(part, Project(part, geoSet, raw, surface, null));
                    temp.Add(on);
                    names.Add(on);
                    xyz.Add(GetPointCoords(part, on));
                }
                catch (Exception) { }  // off the surface (a strongly curved strip): no inner point there
            }
            for (int i = 0; i < names.Count; i++)
            {
                dynamic ln = Built(part, AddLineNormal(part, geoSet, surface, names[i], 10.0, null));
                temp.Add(ln);
                pts.Add(xyz[i]);
                nrm.Add(GetLineDirection(part, ln));
            }
            var radii = new System.Collections.Generic.List<double>();
            double spread = 0;
            for (int i = 0; i < pts.Count; i++)
                for (int j = i + 1; j < pts.Count; j++)
                {
                    double d = Dist(pts[i], pts[j]);
                    if (d < 1e-6) continue;
                    double ang = Math.Acos(Math.Max(-1.0, Math.Min(1.0, Dot3(nrm[i], nrm[j]))));
                    spread = Math.Max(spread, ang);
                    if (ang > 1e-4) radii.Add(d / (2 * Math.Sin(ang / 2)));
                }
            radii.Sort();
            double min = radii.Count > 0 ? radii[0] : -1, median = radii.Count > 0 ? radii[radii.Count / 2] : -1;
            return new double[] { min, median, spread * 180 / Math.PI, pts.Count };
        }
        finally
        {
            for (int i = temp.Count - 1; i >= 0; i--) { try { DeleteObject(part, temp[i]); } catch (Exception) { } }
        }
    }

    /// <summary>查询：几个曲面中弯得最厉害（最小半径最小）的一个的下标（0 起），用于在引导线两侧的曲面中找出翻边。
    /// 都是平面时返回 -1。</summary>
    public static int MostCurved(dynamic part, dynamic geoSet, object[] surfaces, int samples)
    {
        int best = -1;
        double r = double.MaxValue;
        for (int i = 0; i < surfaces.Length; i++)
        {
            double m = SurfaceCurvature(part, geoSet, surfaces[i], samples)[0];
            if (m > 0 && m < r) { r = m; best = i; }
        }
        return best;
    }

    // a face of a solid (selected face "Selection_RSur:(Face:...", or a face Reference) is extracted first: Boundary,
    // Split, Parallel curve... refuse it ("Selected element(s) not allowed for this operation")
    static object AsSurface(dynamic part, dynamic geoSet, object element, System.Collections.Generic.List<object> made)
    {
        string text = element as string;
        if (text == null && element != null)
        {
            try { text = Convert.ToString(((dynamic)element).DisplayName); } catch (Exception) { text = null; }
        }
        if (text == null || text.IndexOf("RSur:", StringComparison.Ordinal) < 0 || text.IndexOf("Face:", StringComparison.Ordinal) < 0)
            return element;
        dynamic ex = Built(part, Extract(part, geoSet, element, 3, null));
        if (made != null) made.Add(ex);
        return ex;
    }

    // origin and unit direction of axis "X" / "Y" / "Z" of an axis system (null or "": the absolute axes)
    static double[][] AxisOf(dynamic part, string axisSystem, string axis)
    {
        axis = (axis ?? "").Trim().ToUpperInvariant();
        int k = "XYZ".IndexOf(axis, StringComparison.Ordinal);
        if (axis.Length != 1 || k < 0) throw new KbeException("坐标轴只能是 X、Y 或 Z：" + axis);
        if (string.IsNullOrEmpty(axisSystem))
        {
            double[] d0 = new double[3];
            d0[k] = 1;
            return new double[][] { new double[3], d0 };
        }
        dynamic ax;
        try { ax = part.AxisSystems.Item(axisSystem); }
        catch (Exception) { throw new KbeException("零件中没有轴系 " + axisSystem + "（不给轴系时用绝对坐标轴）"); }
        object[] o = new object[3], d = new object[3];
        ax.GetOrigin(o);
        if (k == 0) ax.GetXAxis(d); else if (k == 1) ax.GetYAxis(d); else ax.GetZAxis(d);
        return new double[][] { Doubles(o), Unit3(Doubles(d)) };
    }

    /// <summary>查询：元素沿轴系 axisSystem（null 为绝对坐标）的 axis 轴（"X" / "Y" / "Z"）的范围，
    /// 返回 {最小坐标, 最大坐标}（mm，从轴系原点起算；用远处平面到元素的最小距离求得，精确）。
    /// 最小 ≥ 0 在正侧，最大 ≤ 0 在负侧，否则被该轴的平面截断。临时元素在 geoSet 中建并删除。</summary>
    public static double[] ExtentAlongAxis(dynamic part, dynamic geoSet, object element, string axisSystem, string axis)
    {
        double[][] od = AxisOf(part, axisSystem, axis);
        double[] o = od[0], d = od[1], c = Cog(Measurable(part, element));
        double baseAt = Dot3(new double[] { c[0] - o[0], c[1] - o[1], c[2] - o[2] }, d);
        Func<double[], double> reach = dir =>
        {
            dynamic pl = Built(part, AddPlaneEquation(part, geoSet, dir[0], dir[1], dir[2], Dot3(dir, c) + FrameFar, null));
            try { return FrameFar - MeasureInPart(part, pl, element); }
            finally { DeleteObject(part, pl); }
        };
        return new double[] { baseAt - reach(new double[] { -d[0], -d[1], -d[2] }), baseAt + reach(d) };
    }

    /// <summary>用过轴系原点、垂直于 axis 轴（"X" / "Y" / "Z"）的平面截断曲线或曲面 element。keep 为保留的一侧：
    /// "negative"（与坐标轴方向相反的部分）或 "positive"（沿坐标轴方向的部分）；null 或空时保留元素重心所在的一侧（主体部分）。
    /// axisSystem 为 null 时用绝对坐标轴。截断平面放在 constructionSet（分割依赖它，不能删）；结果按重心检查保留的一侧，
    /// CATIA 留反了会自动翻转。元素不与平面相交时报错（先用 ExtentAlongAxis 查）。</summary>
    public static dynamic CutByAxis(dynamic part, dynamic geoSet, dynamic constructionSet, object element, string axisSystem,
        string axis, string keep, string name)
    {
        double[][] od = AxisOf(part, axisSystem, axis);
        double[] o = od[0], d = od[1];
        element = AsSurface(part, constructionSet, element, null);
        bool keepPositive;
        keep = (keep ?? "").Trim().ToLowerInvariant();
        if (keep == "positive") keepPositive = true;
        else if (keep == "negative") keepPositive = false;
        else if (keep.Length == 0)
        {
            double[] c0 = Cog(Measurable(part, element));
            double at = Dot3(new double[] { c0[0] - o[0], c0[1] - o[1], c0[2] - o[2] }, d);
            if (Math.Abs(at) < 1e-6) throw new KbeException("元素重心在截断平面上，请指定保留哪一侧（negative / positive）");
            keepPositive = at > 0;
        }
        else throw new KbeException("keep 只能是 negative、positive 或空：" + keep);
        dynamic pl = Built(part, AddPlaneEquation(part, constructionSet, d[0], d[1], d[2], Dot3(d, o), (name ?? "Cut") + "_" + axis.Trim().ToUpperInvariant() + "Plane"));
        double sign = keepPositive ? 1 : -1;
        Func<dynamic, double> side = r =>
        {
            double[] c = Cog(Measurable(part, r));
            return Dot3(new double[] { c[0] - o[0], c[1] - o[1], c[2] - o[2] }, d);
        };
        dynamic res;
        try
        {
            res = Built(part, Split(part, geoSet, element, pl, false, name));
            if (side(res) * sign < 0)
            {
                DeleteObject(part, res);
                res = Built(part, Split(part, geoSet, element, pl, true, name));
            }
        }
        catch (KbeException) { HideQuietly(part, constructionSet); throw; }
        catch (Exception e)
        {
            HideQuietly(part, constructionSet);
            throw new KbeException("用 " + axis + " 轴平面截断失败（元素可能不与平面相交，用 ExtentAlongAxis 查看在哪一侧）：" + e.Message);
        }
        if (side(res) * sign < 0) Message("截断后保留部分的重心仍在另一侧，请在 CATIA 中检查 " + Convert.ToString(res.Name));
        HideQuietly(part, constructionSet);  // process data (plane, extracted face) is kept, hidden
        return res;
    }

    /// <summary>查询：曲面 surface（可以有孔）上放直径 diameter 的圆的圆心（检查后），每 5 个数一组 {x,y,z, 圆到边界距离, 状态}
    /// （圆到边界距离 = 圆心到边界距离 − 半径，已经减过半径，不要再减），
    /// 状态 0 = 满足建议边距，1 = 只满足最小边距。centres 为 null 时沿曲面外轮廓布一排：在曲面内与外轮廓平行、距离为
    /// edgePreferred（不大于 edgeMin 时用 edgeMin）+ 半径的曲线上，按相邻圆心直线距离相等且不小于 diameter + gap 取点（闭合一排时首尾也一样，拐角不留空缺）；也可以给 centres
    /// （x,y,z 依次排列，如 AI 或设计师给出的点），投影到曲面上。每个点检查：到曲面边界（含孔）的距离 − 半径 ≥ edgeMin，
    /// 两圆边到边（直线距离 − 直径）≥ gap − spacingTolerance（默认 0 为严格），最多 maxCount 个（≤ 0 为不限）。contour 为外轮廓曲线
    /// （null 时从边界中自动找最外的一圈）。spacingTolerance 默认 10 mm。过程元素（圆心点、采样点、被剔除的点、CATIA 建不出来的元素）
    /// 都保留在 geoSet 中并隐藏，不删除。innerBoundaries 为曲面上的封闭曲线（已投影到曲面上，如文字框线），当作内部边界（孔）：
    /// 先校验（封闭、在曲面上、不碰外边界），再用它们把曲面挖空（保留与原外边界相连的部分），圆到它们的距离同样要满足 edgeMin，
    /// 圆心落在曲线内的剔除。</summary>
    public static double[] CircleCentres(dynamic part, dynamic geoSet, object surface, double diameter, double gap,
        double edgeMin, double edgePreferred, double[] centres, object contour, int maxCount, double spacingTolerance = 10.0,
        object[] innerBoundaries = null)
    {
        var temp = new System.Collections.Generic.List<object>();
        try
        {
            double[] ax;
            surface = AsSurface(part, geoSet, surface, temp);
            var rows = PlaceCircles(part, geoSet, surface, diameter, gap, edgeMin, edgePreferred, centres, contour, maxCount, spacingTolerance, innerBoundaries, temp, out ax);
            var r = new System.Collections.Generic.List<double>();
            foreach (object[] x in rows)
            {
                double[] p = (double[])x[1];
                r.AddRange(new double[] { p[0], p[1], p[2], (double)x[2], (double)x[3] });
            }
            return r.ToArray();
        }
        finally
        {
            HideAll(part, temp);  // designer 12-23: the process (points, rejected ones, failed elements) is kept, hidden
        }
    }

    static void HideAll(dynamic part, System.Collections.Generic.List<object> items)
    {
        if (items.Count == 0) return;
        dynamic sel = Selection(part);
        try
        {
            sel.Clear();
            foreach (object o in items) { try { sel.Add(o); } catch (Exception) { } }
            sel.VisProperties.SetShow(1);
        }
        catch (Exception) { foreach (object o in items) HideQuietly(part, o); }
        finally { try { sel.Clear(); } catch (Exception) { } }
    }

    /// <summary>在曲面 surface（可以有孔）上画直径 diameter 的圆，所有圆在一个草图中：先按 CircleCentres 的方法生成圆心点并检查，
    /// 再在过曲面中心、垂直于 direction（double[3]；null 为曲面中心处的法向）的平面上建草图 name_Sketch（body 为 null 时建在 KBE_Sketch 中），
    /// 在每个满足要求的圆心处（沿 direction 看）画圆，返回草图。圆心点（含不满足要求的）和草图平面留在 constructionSet 并隐藏，不删除。
    /// 一个都放不下时报错。</summary>
    public static dynamic CirclesOnSurface(dynamic part, dynamic constructionSet, dynamic body, object surface, double diameter,
        double gap, double edgeMin, double edgePreferred, double[] direction, double[] centres, object contour, int maxCount, string name,
        object[] innerBoundaries = null)
    {
        var temp = new System.Collections.Generic.List<object>();
        double[] ax;
        surface = AsSurface(part, constructionSet, surface, null);  // kept: the centre points depend on it
        var rows = PlaceCircles(part, constructionSet, surface, diameter, gap, edgeMin, edgePreferred, centres, contour, maxCount, 0.0, innerBoundaries, temp, out ax);
        // process data (centres, rejected ones too, contour row, plane) is kept in constructionSet, hidden
        if (rows.Count == 0) { HideQuietly(part, constructionSet); throw new KbeException("曲面上一个圆都放不下：减小边距 / 间距，或给出圆心（CircleCentres 可先查看）"); }
        double[] c = { ax[0], ax[1], ax[2] };
        double[] d = direction != null ? Unit3(direction) : new double[] { ax[3], ax[4], ax[5] };
        string label = string.IsNullOrEmpty(name) ? "Circle" : name;
        dynamic pl = Built(part, AddPlaneEquation(part, constructionSet, d[0], d[1], d[2], Dot3(d, c), label + "_Plane"));
        double[] a;
        dynamic sk = SketchBeginAt(part, body, pl, c, d, null, out a);
        sk.Name = label + "_Sketch";
        foreach (object[] x in rows)
        {
            double[] p = (double[])x[1], rel = { p[0] - a[0], p[1] - a[1], p[2] - a[2] };
            SketchCircle(sk, Dot3(rel, new double[] { a[3], a[4], a[5] }), Dot3(rel, new double[] { a[6], a[7], a[8] }), diameter / 2);
        }
        SketchEnd(part, sk);
        HideQuietly(part, constructionSet);
        return sk;
    }

    /// <summary>在曲面 surface 上按 CircleCentres 的规则取圆心，每个圆心单独一个草图：圆心沿该处曲面法向向外偏离 offset（mm，
    /// 默认 0 即在曲面上；负值为反方向），草图平面过偏离后的圆心、垂直于该处的曲面法向（offset 为 0 时就是该处的切平面）。
    /// direction 只用来确定哪一侧是“外”（法向取与 direction 同侧；传 null 时用 CATIA 切平面的法向，日志中写出每个法向）。
    /// 草图内以圆心为原点画半径 radius 的圆。spacing 是圆边到边的建议间距，允许少 spacingTolerance（mm）；
    /// edgeMin 是严格最小边距。返回草图数组，名字 name_Sketch1..N；平面为 name_Plane1..N（偏离时另有切平面 name_TangentN、圆心点 name_CentreN），过程数据都在 name_Construction
    /// 并隐藏，被剔除的圆心和 CATIA 建不出来的元素也保留。replace=true 时同名前缀的旧草图和 name_Construction 改名为
    /// name_Old&lt;k&gt;_... 并隐藏（不删除），再建新的一组。body 为 null 时草图建在 KBE_Sketch 中。
    /// 圆心和间距按圆心距离近似检查（不精确到两圆的真实最近点）。查询用 CircleCentres。</summary>
    public static dynamic[] CircleSketches(dynamic part, dynamic body, object surface, double radius, double spacing,
        double spacingTolerance, double edgeMin, double edgePreferred, double[] direction, double[] centres,
        object contour, int maxCount, bool replace, string name, object[] innerBoundaries = null, double offset = 0)
    {
        if (radius <= 0) throw new KbeException("圆半径必须大于 0");
        if (spacing < 0 || spacingTolerance < 0) throw new KbeException("间距和间距容差不能为负");
        if (direction != null && direction.Length != 3) throw new KbeException("方向向量要 3 个数（或传 null）");
        double dn = direction == null ? 0 : Math.Sqrt(Dot3(direction, direction));
        if (direction != null && dn < 1e-12) throw new KbeException("方向向量为零");
        string label = string.IsNullOrEmpty(name) ? "Circle" : name;
        string setName = label + "_Construction";
        dynamic process = ProcessSet(part, null), cons = SubSet(process, setName);
        var old = new System.Collections.Generic.List<dynamic>();
        dynamic sketches = SketchesOf(part, body);
        for (int i = 1; i <= (int)sketches.Count; i++)
        {
            dynamic sk = sketches.Item(i);
            if (IsNumbered(Convert.ToString(sk.Name), label + "_Sketch")) old.Add(sk);
        }
        // tasks 61 / 62: CircleCentres had just built its points in label_Construction (the recipe's query step), so a
        // construction set without sketches is the query's process data and is reused; only earlier sketches conflict
        if (old.Count > 0 && !replace)
            throw new KbeException("已存在同名前缀的圆草图 " + label + "_SketchN；请换名称，或 replace=true（旧结果改名保留）");
        if (old.Count == 0) { cons = null; label = FreePrefix(part, label); }
        string tag = label;
        if (replace && old.Count > 0)
        {
            // designer 12-23: nothing is deleted; the earlier result is renamed label_Old<k>_... and hidden
            int k = 1;
            while (SubSet(process, label + "_Old" + k + "_Construction") != null || SketchNamed(sketches, label + "_Old" + k + "_Sketch1")) k++;
            string prefix = label + "_Old" + k;
            foreach (dynamic sk in old)
            {
                sk.Name = prefix + Convert.ToString(sk.Name).Substring(label.Length);
                HideQuietly(part, sk);
            }
            if (cons != null) { cons.Name = prefix + "_Construction"; HideQuietly(part, cons); }
            Log("同名前缀的旧结果已改名为 " + prefix + "_... 并隐藏（不删除）");
            tag = prefix + "_New";  // the kept old planes still hold label_PlaneN
        }
        dynamic geoSet = ProcessSet(part, setName);
        var temp = new System.Collections.Generic.List<object>();
        double[] ax;
        surface = AsSurface(part, geoSet, surface, null);
        var rows = PlaceCircles(part, geoSet, surface, radius * 2, spacing, edgeMin, edgePreferred, centres, contour,
            maxCount, spacingTolerance, innerBoundaries, temp, out ax);
        if (rows.Count == 0)
        {
            HideQuietly(part, geoSet);
            throw new KbeException("曲面上一个圆都放不下：减小边距 / 间距，加大间距容差，或给出圆心（CircleCentres 可先查看）");
        }
        // designer 12-25: each sketch plane is normal to the surface normal at its centre, and the centre is moved off
        // the surface along that normal by 'offset' (0 = on the surface); 'direction' only says which side is outward
        double[] side = direction == null ? null : new double[] { direction[0] / dn, direction[1] / dn, direction[2] / dn };
        var result = new dynamic[rows.Count];
        for (int k = 0; k < rows.Count; k++)
        {
            double[] q = (double[])rows[k][1];
            dynamic tangent = Built(part, AddPlaneTangent(part, geoSet, surface, rows[k][0],
                tag + (offset == 0 ? "_Plane" : "_Tangent") + (k + 1)));
            double[] d = GetPlaneNormal(part, tangent);
            if (side != null && Dot3(d, side) < 0) d = new double[] { -d[0], -d[1], -d[2] };
            double[] p = { q[0] + offset * d[0], q[1] + offset * d[1], q[2] + offset * d[2] };
            dynamic pl = offset == 0 ? tangent
                : Built(part, AddPlaneEquation(part, geoSet, d[0], d[1], d[2], Dot3(d, p), tag + "_Plane" + (k + 1)));
            if (offset != 0) AddPoint(part, geoSet, p[0], p[1], p[2], tag + "_Centre" + (k + 1));
            Log("圆 " + (k + 1) + "：曲面法向 (" + d[0].ToString("0.###") + ", " + d[1].ToString("0.###") + ", "
                + d[2].ToString("0.###") + ")，圆心沿法向偏离 " + offset.ToString("0.###") + " mm");
            double[] a;
            dynamic sk = SketchBeginAt(part, body, pl, p, d, null, out a);  // the sketch origin is the centre itself
            sk.Name = label + "_Sketch" + (k + 1);
            double[] rel = { p[0] - a[0], p[1] - a[1], p[2] - a[2] };
            SketchCircle(sk, Dot3(rel, new double[] { a[3], a[4], a[5] }), Dot3(rel, new double[] { a[6], a[7], a[8] }), radius);
            SketchEnd(part, sk);
            CheckSketchAxis(sk, a);
            result[k] = sk;
        }
        HideQuietly(part, geoSet);
        return result;
    }

    // Designer 12-23: a rerun with the same name keeps the earlier frame: its sketches and plane are renamed
    // label_Old<k>_... and hidden (nothing is deleted), then the new frame takes the plain names.
    static void KeepOldFrame(dynamic part, dynamic constructionSet, dynamic body, string label)
    {
        dynamic sketches = SketchesOf(part, body);
        var old = new System.Collections.Generic.List<dynamic>();
        for (int i = 1; i <= (int)sketches.Count; i++)
        {
            dynamic sk = sketches.Item(i);
            string n = Convert.ToString(sk.Name);
            if (n == label + "_Sketch1" || n == label + "_Sketch2" || n == label + "_Sketch3") old.Add(sk);
        }
        dynamic plane = IsNothing(constructionSet) ? null : FindIn(constructionSet, label + "_Plane");
        if (old.Count == 0 && plane == null) return;
        int k = 1;
        while (SketchNamed(sketches, label + "_Old" + k + "_Sketch1")
            || (!IsNothing(constructionSet) && FindIn(constructionSet, label + "_Old" + k + "_Plane") != null)) k++;
        string prefix = label + "_Old" + k;
        foreach (dynamic sk in old)
        {
            sk.Name = prefix + Convert.ToString(sk.Name).Substring(label.Length);
            HideQuietly(part, sk);
        }
        if (plane != null) plane.Name = prefix + "_Plane";
        Log("同名前缀的旧框线草图已改名为 " + prefix + "_... 并隐藏（不删除）");
    }

    static bool SketchNamed(dynamic sketches, string name)
    {
        for (int i = 1; i <= (int)sketches.Count; i++)
            if (Convert.ToString(sketches.Item(i).Name) == name) return true;
        return false;
    }

    static bool IsNumbered(string text, string prefix)
    {
        if (text == null || !text.StartsWith(prefix, StringComparison.Ordinal)) return false;
        string tail = text.Substring(prefix.Length);
        if (tail.Length == 0) return false;
        int n;
        return int.TryParse(tail, out n);
    }

    // accepted centres, each {point on the surface, xyz, gap to the boundary, 0 ok / 1 below preferred, raw point or null};
    // every element made goes into 'made'; ax = the surface centre, normal, u, v (FrameAxes)
    // m + 1 points at ratio j/m along the row from 'start' (kept as process data, in 'made'); null when CATIA refuses.
    static System.Collections.Generic.List<double[]> RowSamples(dynamic part, dynamic geoSet, object row, object start, int m,
        System.Collections.Generic.List<object> made)
    {
        var pts = new System.Collections.Generic.List<double[]>();
        for (int j = 0; j <= m; j++)
        {
            try
            {
                dynamic p = Built(part, AddPointOnCurveFrom(part, geoSet, row, start, (double)j / m, null));
                made.Add(p);
                pts.Add(GetPointCoords(part, p));
            }
            catch (Exception e) { Log("排布采样点 " + j + " 建不出来，改用等比例取点：" + e.Message); return null; }
        }
        return pts;
    }

    // Ratios of n points on a closed row (sampled as the polyline pts, first = last = the start) whose straight
    // distances to the next point, the last one back to the start included, are all equal and at least pitch, n as
    // large as fits. Spacing by arc length leaves corners short (chord < arc) and their circles get rejected; equal
    // chords keep the gaps even. Null for an open row or too few samples. Same as catia-mcp _even_ratios.
    static double[] EvenRatios(System.Collections.Generic.List<double[]> pts, double pitch)
    {
        if (pts == null || pts.Count < 4) return null;
        int m = pts.Count - 1;
        double[] cum = new double[pts.Count];
        for (int i = 1; i < pts.Count; i++) cum[i] = cum[i - 1] + Dist(pts[i - 1], pts[i]);
        double total = cum[m];
        if (total <= 0 || Dist(pts[m], pts[0]) > Math.Max(0.01, 1e-4 * total)) return null;
        int n = Math.Max(1, (int)Math.Floor(total / pitch));
        while (n > 1 && EvenWalk(pts, cum, n, pitch) == null) n--;
        if (n == 1) return new double[] { 0.0 };
        double lo = pitch, hi = total / n + pitch;
        for (int it = 0; it < 50; it++)
        {
            double mid = (lo + hi) / 2;
            if (EvenWalk(pts, cum, n, mid) != null) lo = mid; else hi = mid;
        }
        double[] ts = EvenWalk(pts, cum, n, lo) ?? EvenWalk(pts, cum, n, pitch);
        if (ts == null) return null;
        double[] r = new double[ts.Length];
        for (int i = 0; i < ts.Length; i++)  // sample j is at ratio j/m of the real curve: map back by sample index
        {
            int k = SegmentAt(cum, ts[i]);
            double seg = cum[k + 1] - cum[k];
            r[i] = (k + (seg <= 0 ? 0.0 : (ts[i] - cum[k]) / seg)) / m;
        }
        return r;
    }

    static int SegmentAt(double[] cum, double t)
    {
        int k = Array.BinarySearch(cum, t);
        if (k < 0) k = ~k - 1;
        else while (k + 1 < cum.Length && cum[k + 1] <= t) k++;
        return Math.Min(cum.Length - 2, Math.Max(0, k));
    }

    static double[] PolyAt(System.Collections.Generic.List<double[]> pts, double[] cum, double t)
    {
        int k = SegmentAt(cum, t);
        double seg = cum[k + 1] - cum[k], u = seg <= 0 ? 0.0 : (t - cum[k]) / seg;
        double[] a = pts[k], b = pts[k + 1];
        return new[] { a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u };
    }

    // n parameters spaced d apart (straight distance), or null when they do not fit with the closing distance >= d.
    static double[] EvenWalk(System.Collections.Generic.List<double[]> pts, double[] cum, int n, double d)
    {
        double[] ts = new double[n];
        for (int i = 1; i < n; i++)
        {
            double t = ts[i - 1];
            double[] q = PolyAt(pts, cum, t), p0 = q;
            double next = -1;
            for (int k = SegmentAt(cum, t); k < pts.Count - 1 && next < 0; k++)
            {
                double t0 = Math.Max(t, cum[k]);
                double[] b = pts[k + 1];
                double[] a = { p0[0] - q[0], p0[1] - q[1], p0[2] - q[2] }, w = { b[0] - p0[0], b[1] - p0[1], b[2] - p0[2] };
                double aa = a[0] * a[0] + a[1] * a[1] + a[2] * a[2], ab = a[0] * w[0] + a[1] * w[1] + a[2] * w[2];
                double ww = w[0] * w[0] + w[1] * w[1] + w[2] * w[2], disc = ab * ab - ww * (aa - d * d);
                if (ww > 0 && disc >= 0)
                {
                    double u = (-ab + Math.Sqrt(disc)) / ww;  // leaving the sphere of radius d around q
                    if (u >= 0 && u <= 1) next = t0 + u * (cum[k + 1] - t0);
                }
                p0 = b;
            }
            if (next < 0) return null;
            ts[i] = next;
        }
        return Dist(PolyAt(pts, cum, ts[n - 1]), pts[0]) >= d - 1e-9 ? ts : null;
    }

    // Centre, normal, u, v of a surface (as FrameAxes): its centre of gravity projected onto it; when that does not
    // project (task 57: a hollow or strongly curved surface, the centre of gravity off it), the nearest point of its
    // boundary and the surface normal there. The user's direction line only gives a direction, it need not meet it.
    static double[] SurfaceAxes(dynamic part, dynamic geoSet, object surface, object boundary,
        System.Collections.Generic.List<object> made)
    {
        object[] one = { surface };
        string why = "";
        foreach (double[] t0 in new[] { new double[] { 1, 0, 0 }, new double[] { 0, 1, 0 } })
        {
            try { return FrameAxes(part, geoSet, one, surface, t0, made, null); }
            catch (Exception e) { why = e.Message; }
        }
        Log("曲面中心：重心投影不到曲面上（" + why + "），改用曲面边界上离重心最近的点和该处法向");
        double[] g = Cog(Measurable(part, surface));
        dynamic raw = Built(part, AddPoint(part, geoSet, g[0], g[1], g[2], null), "曲面重心点");
        made.Add(raw);
        dynamic on = Built(part, Project(part, geoSet, raw, boundary, null), "重心在曲面边界上的最近点");
        made.Add(on);
        dynamic nl = Built(part, AddLineNormal(part, geoSet, surface, on, 50.0, null), "曲面在边界点处的法线");
        made.Add(nl);
        double[] n = Unit3(GetLineDirection(part, nl));
        double[] u = null;
        foreach (double[] t in new[] { new double[] { 1, 0, 0 }, new double[] { 0, 1, 0 } })
        {
            double k = Dot3(t, n);
            double[] w = { t[0] - k * n[0], t[1] - k * n[1], t[2] - k * n[2] };
            if (Math.Sqrt(Dot3(w, w)) > 1e-6) { u = Unit3(w); break; }
        }
        double[] v = Unit3(Cross(n, u));
        double[] c = GetPointCoords(part, on);
        return new double[] { c[0], c[1], c[2], n[0], n[1], n[2], u[0], u[1], u[2], v[0], v[1], v[2] };
    }

    // Designer 12-23: a whole surface and closed curves on it as inner boundaries. Each curve trims a hole: the surface
    // is split by it and the piece still touching the original outer boundary is kept (flipped when CATIA kept the
    // inside). The trimmed surfaces stay in geoSet (process data).
    static object CutHoles(dynamic part, dynamic geoSet, object surface, object[] inner,
        System.Collections.Generic.List<object> made)
    {
        dynamic outer = Built(part, Boundary(part, geoSet, surface, null), "曲面外边界");
        made.Add(outer);
        foreach (object curve in inner)  // designer 12-23: each inner boundary is checked before it cuts
        {
            string label = curve as string;
            if (label == null) { try { label = Convert.ToString(((dynamic)curve).Name); } catch (Exception) { label = "?"; } }
            try
            {
                double[] e = GetCurveEnds(part, curve);
                double gapEnds = Dist(new double[] { e[0], e[1], e[2] }, new double[] { e[6], e[7], e[8] });
                if (gapEnds > 0.01) throw new KbeException("内部边界 " + label + " 不封闭（首尾相距 " + gapEnds.ToString("0.###") + " mm），请先接合成一条封闭曲线");
            }
            catch (KbeException) { throw; }
            catch (Exception) { }  // ends not readable: the split below still tells
            double off = MeasureInPart(part, curve, surface);
            if (off > 0.01) throw new KbeException("内部边界 " + label + " 不在曲面上（相距 " + off.ToString("0.###") + " mm），请先投影到曲面上");
            if (MeasureInPart(part, curve, outer) < 0.01) throw new KbeException("内部边界 " + label + " 碰到了曲面外边界，内部边界要在曲面里面");
        }
        foreach (object curve in inner)
        {
            dynamic cut;
            try
            {
                cut = Built(part, Split(part, geoSet, surface, curve, false, null));
                if (MeasureInPart(part, cut, outer) > 0.01)
                {
                    DeleteObject(part, cut);
                    cut = Built(part, Split(part, geoSet, surface, curve, true, null));
                }
            }
            catch (Exception e)
            {
                throw new KbeException("内部边界 " + Convert.ToString(curve) + " 切不开曲面：要求是曲面上的封闭曲线（先投影到曲面上），"
                    + "并且在曲面内、不碰外边界：" + e.Message);
            }
            made.Add(cut);
            surface = cut;
        }
        return surface;
    }

    static System.Collections.Generic.List<object[]> PlaceCircles(dynamic part, dynamic geoSet, object surface, double diameter,
        double gap, double edgeMin, double edgePreferred, double[] centres, object contour, int maxCount,
        double spacingTolerance, object[] inner, System.Collections.Generic.List<object> made, out double[] ax)
    {
        if (diameter <= 0) throw new KbeException("圆直径必须大于 0");
        double r = diameter / 2, pref = Math.Max(edgePreferred, edgeMin);
        string given = surface as string;
        if (given != null && FindGeoSet(part, given) != null)  // task 61: the geometrical set was still selected
            throw new KbeException("曲面输入 " + given + " 是几何图形集，不是曲面：请在 CATIA 中选曲面（或实体上的面）");
        bool holes = inner != null && inner.Length > 0;
        if (holes) surface = CutHoles(part, geoSet, surface, inner, made);
        dynamic bnd = Built(part, Boundary(part, geoSet, surface, null));
        made.Add(bnd);
        ax = SurfaceAxes(part, geoSet, surface, bnd, made);
        var cands = new System.Collections.Generic.List<object[]>();  // {point on the surface, raw point or null}
        dynamic f = part.HybridShapeFactory;
        if (centres != null && centres.Length > 0)
        {
            if (centres.Length % 3 != 0) throw new KbeException("centres 要按 x,y,z 依次给出（长度是 3 的倍数）");
            for (int k = 0; k < centres.Length; k += 3)
            {
                dynamic raw = Built(part, AddPoint(part, geoSet, centres[k], centres[k + 1], centres[k + 2], null));
                made.Add(raw);
                dynamic on = Built(part, Project(part, geoSet, raw, surface, null));
                made.Add(on);
                cands.Add(new object[] { on, raw });
            }
        }
        else
        {
            object outer = contour;
            if (outer == null)
            {
                outer = bnd;
                try  // a boundary with holes: the loop through its furthest point along u is the outer contour
                {
                    dynamic far = Built(part, Extremum(part, geoSet, bnd, ax[6], ax[7], ax[8], true, null));
                    made.Add(far);
                    dynamic near = Built(part, Near(part, geoSet, bnd, far, null));
                    made.Add(near);
                    outer = near;
                }
                catch (Exception) { }
            }
            dynamic row = null;
            double rowLength = double.MaxValue;
            foreach (bool invert in new[] { false, true })  // the inner side is the shorter one that works
            {
                try
                {
                    dynamic pc = Built(part, Finish(part, geoSet, f.AddNewCurvePar(Ref(part, outer), Ref(part, surface), pref + r, invert, false), null));
                    made.Add(pc);
                    double len = GetLength(part, pc);
                    if (len < rowLength) { row = pc; rowLength = len; }
                }
                catch (Exception) { }
            }
            if (row == null) throw new KbeException("在曲面内做不出与外轮廓距离 " + (pref + r) + " mm 的平行曲线：曲面太窄，减小边距或给出圆心");
            int n = Math.Max(1, (int)Math.Floor(rowLength / (diameter + gap)));
            dynamic centre = Built(part, AddPoint(part, geoSet, ax[0], ax[1], ax[2], null));
            made.Add(centre);
            dynamic start = Built(part, Project(part, geoSet, centre, row, null));
            made.Add(start);
            cands.Add(new object[] { start, null });
            double pitch = diameter + gap;
            int m = Math.Min(160, Math.Max(48, (int)Math.Ceiling(3 * rowLength / pitch)));
            double[] ratios = EvenRatios(RowSamples(part, geoSet, row, start, m, made), pitch);
            if (ratios == null)
            {
                ratios = new double[n];
                for (int i = 0; i < n; i++) ratios[i] = (double)i / n;
            }
            for (int i = 1; i < ratios.Length; i++)
            {
                dynamic p = Built(part, AddPointOnCurveFrom(part, geoSet, row, start, ratios[i], null));
                made.Add(p);
                cands.Add(new object[] { p, null });
            }
        }
        // task 58: MaxCount "不限" came as 0 and every centre was dropped without a word; 0 or less = no limit
        int limit = maxCount > 0 ? maxCount : int.MaxValue;
        var accepted = new System.Collections.Generic.List<object[]>();
        int no = 0;
        foreach (object[] cd in cands)
        {
            no++;
            double[] p = GetPointCoords(part, cd[0]);
            string at = "圆心 " + no + " (" + p[0].ToString("0.##") + ", " + p[1].ToString("0.##") + ", " + p[2].ToString("0.##") + ")";
            if (holes && MeasureInPart(part, cd[0], surface) > 0.01) { Log(at + " 剔除：在内部边界里面"); continue; }
            if (holes)
            {
                double gi = double.MaxValue;
                foreach (object c in inner) gi = Math.Min(gi, MeasureInPart(part, cd[0], c) - r);
                if (gi < edgeMin) { Log(at + " 剔除：到内部边界 " + gi.ToString("0.##") + " mm < 最小边距 " + edgeMin); continue; }
                Log(at + " 到内部边界 " + gi.ToString("0.##") + " mm");
            }
            double edge = MeasureInPart(part, cd[0], bnd) - r;  // to every boundary (holes included) minus the radius
            if (edge < edgeMin) { Log(at + " 剔除：到边界 " + edge.ToString("0.##") + " mm < 最小边距 " + edgeMin); continue; }
            if (accepted.Count >= limit) { Log(at + " 剔除：已达最大数量 " + maxCount); continue; }
            bool clear = true;
            foreach (object[] a in accepted)
                if (Dist(p, (double[])a[1]) - diameter < gap - spacingTolerance) { clear = false; break; }
            if (clear) accepted.Add(new object[] { cd[0], p, edge, edge < pref - 1e-3 ? 1.0 : 0.0, cd[1] });
            else Log(at + " 剔除：离已保留的圆太近（间距 < " + (gap - spacingTolerance).ToString("0.##") + " mm）");
        }
        Log("曲面布圆：候选圆心 " + cands.Count + " 个，保留 " + accepted.Count + " 个");
        return accepted;
    }

    /// <summary>拉伸曲面，限制可以是“直到元素”：轮廓沿方向 (dx, dy, dz) 拉伸，第一侧（沿方向）到 upTo1 为止（null 时按 length1 mm），
    /// 第二侧（反方向）到 upTo2 为止（null 时按 length2 mm）。如翻边切线双向拉伸、一侧直到外延面。</summary>
    public static dynamic ExtrudeUpTo(dynamic part, dynamic geoSet, object profile, double dx, double dy, double dz,
        object upTo1, double length1, object upTo2, double length2, string name)
    {
        dynamic f = part.HybridShapeFactory;
        dynamic ex = f.AddNewExtrude(Ref(part, profile), length1, length2, f.AddNewDirectionByCoord(dx, dy, dz));
        if (upTo1 != null) { ex.FirstLimitType = 2; ex.FirstUptoElement = Ref(part, upTo1); }
        if (upTo2 != null) { ex.SecondLimitType = 2; ex.SecondUptoElement = Ref(part, upTo2); }
        return Finish(part, geoSet, ex, name);
    }

    static double[] Cog(dynamic m)
    {
        object[] p = new object[3];
        m.GetCOG(p);
        return Doubles(p);
    }

    static double Dist(double[] a, double[] b)
    {
        return Math.Sqrt((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2]));
    }

    /// <summary>几何体实体的所有面（Reference 列表）；body 为 null 时取主几何体。抽壳、拔模、加厚、打孔用。</summary>
    public static System.Collections.Generic.List<object> Faces(dynamic part, dynamic body)
    {
        return Topology(part, body, "Face");
    }

    /// <summary>草图凸台，长度 lengthMm（建在当前工作几何体中）。</summary>
    public static dynamic Pad(dynamic part, dynamic sketch, double lengthMm, string name)
    {
        return Solid(part, RunShapes(part).AddNewPad(sketch, lengthMm), name);
    }

    /// <summary>草图凹槽，深度 depthMm（First Limit）。secondDepthMm（可选，默认 0）为 Second Limit 的长度，可以为负：
    /// 负值表示凹槽从草图平面往第一方向退后这么多才开始（设计师 12-25）；两者之和必须大于 0。</summary>
    public static dynamic Pocket(dynamic part, dynamic sketch, double depthMm, string name, double secondDepthMm = 0)
    {
        if (depthMm + secondDepthMm <= 0)
            throw new KbeException("凹槽的 First Limit（" + depthMm + " mm）与 Second Limit（" + secondDepthMm
                + " mm）之和必须大于 0，否则没有要切的材料");
        dynamic pocket = RunShapes(part).AddNewPocket(sketch, depthMm);
        if (secondDepthMm != 0)
        {
            pocket.SecondLimit.LimitMode = 0;  // catOffsetLimit: a length
            pocket.SecondLimit.Dimension.Value = secondDepthMm;
            Log("凹槽 Second Limit = " + secondDepthMm.ToString("0.###") + " mm");
        }
        return Solid(part, pocket, name);
    }

    /// <summary>旋转体：草图轮廓绕 axis（直线对象或名称）转 angleDeg 度。</summary>
    public static dynamic Shaft(dynamic part, dynamic sketch, object axis, double angleDeg, string name)
    {
        dynamic s = RunShapes(part).AddNewShaft(sketch);
        s.RevoluteAxis = Ref(part, axis);
        s.FirstAngle.Value = angleDeg;
        return Solid(part, s, name);
    }

    /// <summary>旋转槽：草图轮廓绕 axis 转 angleDeg 度去除材料。</summary>
    public static dynamic Groove(dynamic part, dynamic sketch, object axis, double angleDeg, string name)
    {
        dynamic g = RunShapes(part).AddNewGroove(sketch);
        g.RevoluteAxis = Ref(part, axis);
        g.FirstAngle.Value = angleDeg;
        return Solid(part, g, name);
    }

    /// <summary>等半径倒圆角：edges 为 Edges() 中选出的边（Reference）。</summary>
    public static dynamic Fillet(dynamic part, object[] edges, double radiusMm, string name)
    {
        if (edges == null || edges.Length == 0) throw new KbeException("倒圆角至少要一条边（用 Kbe.Edges 取边）");
        dynamic f = RunShapes(part).AddNewSolidEdgeFilletWithConstantRadius(edges[0], 1, radiusMm);
        for (int i = 1; i < edges.Length; i++) f.AddObjectToFillet(edges[i]);
        return Solid(part, f, name);
    }

    /// <summary>倒角：长度 lengthMm、角度 angleDeg（常用 45）。</summary>
    public static dynamic Chamfer(dynamic part, object[] edges, double lengthMm, double angleDeg, string name)
    {
        if (edges == null || edges.Length == 0) throw new KbeException("倒角至少要一条边（用 Kbe.Edges 取边）");
        dynamic c = RunShapes(part).AddNewChamfer(edges[0], 0, 1, 0, lengthMm, angleDeg);
        for (int i = 1; i < edges.Length; i++) c.AddElementToChamfer(edges[i]);
        return Solid(part, c, name);
    }

    /// <summary>在平面 face（Faces() 中的面）上点 (x, y, z) 处打孔：直径 diameterMm、深度 depthMm，垂直于面。</summary>
    public static dynamic Hole(dynamic part, object face, double x, double y, double z, double diameterMm, double depthMm, string name)
    {
        dynamic h = RunShapes(part).AddNewHoleFromPoint(x, y, z, face, depthMm);
        h.Diameter.Value = diameterMm;
        return Solid(part, h, name);
    }

    /// <summary>矩形阵列：特征 feature 沿 dir1 / dir2（直线、边或平面，对象或名称）各 n1 / n2 个（含原特征），间距 step1 / step2 mm。</summary>
    public static dynamic RectPattern(dynamic part, dynamic feature, int n1, double step1, object dir1, int n2, double step2, object dir2, string name)
    {
        dynamic p = RunShapes(part).AddNewRectPattern(feature, n1, n2, step1, step2, 1, 1,
            Ref(part, dir1), dir2 == null ? Ref(part, dir1) : Ref(part, dir2), false, false, 0.0);
        return Solid(part, p, name);
    }

    /// <summary>圆形阵列：特征绕 axis 均布 count 个（含原特征），角度间隔 stepDeg。</summary>
    public static dynamic CircPattern(dynamic part, dynamic feature, object axis, int count, double stepDeg, string name)
    {
        dynamic r = Ref(part, axis);
        dynamic p = RunShapes(part).AddNewCircPattern(feature, 1, count, 0.0, stepDeg, 1, 1, r, r, false, 0.0, true);
        return Solid(part, p, name);
    }

    /// <summary>用户阵列：特征复制到草图 pointsSketch 中的每个点上（孔位、螺栓布置）。</summary>
    public static dynamic UserPattern(dynamic part, dynamic feature, dynamic pointsSketch, string name)
    {
        dynamic p = RunShapes(part).AddNewUserPattern(feature, 1);
        p.AddFeatureToLocatePositions(pointsSketch);
        return Solid(part, p, name);
    }

    /// <summary>以平面为镜像面镜像当前工作几何体（保留原几何）。</summary>
    public static dynamic Mirror(dynamic part, object plane, string name)
    {
        return Solid(part, RunShapes(part).AddNewMirror(Ref(part, plane)), name);
    }

    /// <summary>抽壳：去掉面 removeFaces，壁厚 insideMm（向内）/ outsideMm（向外）。</summary>
    public static dynamic Shell(dynamic part, object[] removeFaces, double insideMm, double outsideMm, string name)
    {
        if (removeFaces == null || removeFaces.Length == 0) throw new KbeException("抽壳至少要去掉一个面（用 Kbe.Faces 取面）");
        dynamic s = RunShapes(part).AddNewShell(removeFaces[0], insideMm, outsideMm);
        for (int i = 1; i < removeFaces.Length; i++) s.AddFaceToRemove(removeFaces[i]);
        return Solid(part, s, name);
    }

    /// <summary>拔模：面 faces 以中性面 neutral 为基准，沿拔模方向 (dx, dy, dz) 拔 angleDeg 度。</summary>
    public static dynamic Draft(dynamic part, object[] faces, object neutral, double dx, double dy, double dz, double angleDeg, string name)
    {
        if (faces == null || faces.Length == 0) throw new KbeException("拔模至少要一个面（用 Kbe.Faces 取面）");
        dynamic d = RunShapes(part).AddNewDraft(faces[0], Ref(part, neutral), 0, Nothing, dx, dy, dz, 0, angleDeg, 0);
        for (int i = 1; i < faces.Length; i++) d.DraftDomains.Item(1).AddFaceToDraft(faces[i]);
        return Solid(part, d, name);
    }

    /// <summary>加厚（offsetMm 为正）或减薄（为负）实体的面。</summary>
    public static dynamic Thickness(dynamic part, object face, double offsetMm, string name)
    {
        return Solid(part, RunShapes(part).AddNewThickness(face, offsetMm), name);
    }

    /// <summary>用平面或曲面 cutter 分割当前实体，keepPositiveSide 决定保留哪一侧（不对时取反）。</summary>
    public static dynamic SplitSolid(dynamic part, object cutter, bool keepPositiveSide, string name)
    {
        return Solid(part, RunShapes(part).AddNewSplit(Ref(part, cutter), keepPositiveSide ? 0 : 1), name);
    }

    /// <summary>曲面加厚成实体（第一 / 第二方向厚度 mm）。</summary>
    public static dynamic ThickSurface(dynamic part, object surface, double thickness1, double thickness2, string name)
    {
        return Solid(part, SeparateShapes(part, string.IsNullOrEmpty(name) ? "Thick" : name).AddNewThickSurface(Ref(part, surface), 0, thickness1, thickness2), name);
    }

    /// <summary>曲面加厚成实体，第一厚度朝方向 (dx, dy, dz) 一侧（如 1, 0, 0 为 X+）：在曲面上的点 point 处取法线与方向比较，
    /// 不用关心曲面自身朝向。临时法线建在 geoSet 后删除。方向与曲面相切时报错。先判断方向再加厚（设计师 12-28）：沿法线在给定方向一侧
    /// 1 mm 处建参考点（name_Toward，隐藏），再与 ThickSurfaceSideOf 一样先试 0.1 mm 定下哪一侧，然后设成要求的厚度，见 OrientThick。
    /// 建在本次运行的几何体中，不与 PartBody 中的后盖实体做布尔运算（task 82：建在 PartBody 里与后盖实体相切，更新失败并弹出
    /// “Tangent configurations” 警告）。与 catia-mcp 的 catia_thick_surface(direction=..., point=...) 方法相同。</summary>
    public static dynamic ThickSurfaceToward(dynamic part, dynamic geoSet, object surface, object point, double dx, double dy, double dz, double thickness1, double thickness2, string name)
    {
        dynamic n = Built(part, AddLineNormal(part, geoSet, surface, point, 10.0, null));
        double[] d;
        try { d = GetLineDirection(part, n); }
        finally { try { DeleteObject(part, n); } catch (Exception) { HideQuietly(part, n); } }
        double dot = d[0] * dx + d[1] * dy + d[2] * dz;
        if (Math.Abs(dot) < 1e-6) throw new KbeException("加厚方向在点 " + Describe(point) + " 处与曲面相切，请给一个穿过曲面的方向");
        Kbe.Log("ThickSurfaceToward: 曲面法线 (" + d[0].ToString("0.###") + ", " + d[1].ToString("0.###") + ", " + d[2].ToString("0.###") + ")" + (dot < 0 ? "，给定方向在它的反侧" : ""));
        string label = string.IsNullOrEmpty(name) ? "Thick" : name;
        if (thickness1 == thickness2) return BuildThick(part, surface, null, null, thickness1, thickness2, null, label, name);
        // a point just off the surface on the side of the direction; further when point itself is off the surface
        double[] p = GetPointCoords(part, point);
        double h = (MeasureInPart(part, surface, point) + 1.0) * (dot > 0 ? 1 : -1);
        // updated at once: a point CATIA has not built yet cannot be measured (site 12-28, "GetMinimumDistance failed")
        dynamic target = Built(part, AddPoint(part, ProcessSet(part, "ThickConstruction"), p[0] + h * d[0], p[1] + h * d[1], p[2] + h * d[2], label + "_Toward"));
        HideQuietly(part, target);
        string who = "给定方向 (" + dx.ToString("0.###") + ", " + dy.ToString("0.###") + ", " + dz.ToString("0.###") + ") 一侧的参考点";
        return BuildThick(part, surface, target, who, thickness1, thickness2, p, label, name);
    }

    /// <summary>曲面加厚成实体，第一厚度朝点 toward 所在的一侧（设计师 12-26）；要朝它的反方向加厚时 thickness1 给 0、thickness2 给厚度。toward 不是点时取重心（name_Toward，隐藏）；
    /// 请给文字附近、在文字一侧的点，不要给很大的实体（重心可能落在别处）。先判断方向再加厚（设计师 12-28）：同一个加厚特征先只给 0.1 mm，
    /// 量实体到该点比曲面到该点近了没有，定下哪一侧，再设成要求的厚度并按预期距离核对，见 OrientThick。做不出来时报错停止，特征停用保留。
    /// 不用偏移探针。建在本次运行的几何体中。
    /// 与 catia-mcp 的 catia_thick_surface(toward=...) 方法相同。</summary>
    public static dynamic ThickSurfaceSideOf(dynamic part, dynamic geoSet, object surface, object toward, double thickness1, double thickness2, string name)
    {
        string label = string.IsNullOrEmpty(name) ? "Thick" : name;
        object target = toward;
        try { GetPointCoords(part, toward); }
        catch (Exception)
        {
            double[] at = PointOrCog(part, toward);
            target = Built(part, AddPoint(part, ProcessSet(part, "ThickConstruction"), at[0], at[1], at[2], label + "_Toward"));
            HideQuietly(part, target);
        }
        double[] foot = thickness1 != thickness2 ? TowardFoot(part, target, surface, toward) : null;  // before building
        return BuildThick(part, surface, target, toward, thickness1, thickness2, foot, label, name);
    }

    static dynamic BuildThick(dynamic part, object surface, object target, object toward, double thickness1, double thickness2, double[] foot, string label, string name)
    {
        bool sided = thickness1 != thickness2;
        dynamic sf = SeparateShapes(part, label);
        dynamic thick = Solid(part, sf.AddNewThickSurface(Ref(part, surface), 0, sided ? TrialThickness : thickness1, sided ? 0.0 : thickness2), name);
        if (sided) OrientThick(part, thick, surface, target, toward, thickness1, thickness2, foot, true);
        else SetThick(part, thick, thickness1, thickness2, "两侧各加厚 " + thickness1.ToString("0.###") + " mm 做不出来", null);
        return thick;
    }

    /// <summary>把已有的特征转向点 toward 所在的一侧（设计师 12-26：判断方向做成通用功能）。toward 不是点时取重心（放在 geoSet，
    /// 名称 name_Toward，隐藏）。按特征类型：
    /// 加厚（ThickSurface）：先试 0.1 mm 判断哪一侧朝该点，再设第一、第二厚度（OrientThick）；
    /// 凸台 / 凹槽（Pad / Pocket）：把该点投影到草图平面，按方向对照测试得出的规则（SideValue）直接设方向，再用增加 / 去除的材料
    /// （特征停用前后几何体体积和重心之差）核对一次；实体分割（Split，平面切割）同样设保留侧，保留该点一侧；
    /// 曲面 / 曲线分割（HybridShapeSplit）：与 SplitKeepingSideOf 相同（保留该点一侧）。
    /// 改了之后再测一次，日志写明依据和结果。与 catia-mcp 的 catia_orient_toward 方法相同。</summary>
    public static void OrientToward(dynamic part, dynamic geoSet, object feature, object toward, string name)
    {
        dynamic f = feature is string ? FindElement(part, (string)feature) : feature;
        string fn = Convert.ToString(f.Name);
        if (Has(f, "TopOffset"))
        {
            double t1 = Convert.ToDouble(f.TopOffset.Value), t2 = Convert.ToDouble(f.BotOffset.Value);
            if (t1 == t2) { Log(fn + "：两个厚度相同，没有方向可调"); return; }
            object target = toward;
            try { GetPointCoords(part, toward); }
            catch (Exception)
            {
                double[] at = PointOrCog(part, toward);
                target = Built(part, AddPoint(part, ProcessSet(part, "ThickConstruction"), at[0], at[1], at[2], (string.IsNullOrEmpty(name) ? fn : name) + "_Toward"));
                HideQuietly(part, target);
            }
            OrientThick(part, f, f.Surface, target, toward, t1, t2, TowardFoot(part, target, f.Surface, toward), false);
            return;
        }
        if (Has(f, "CuttingElem")) { KeepSideOf(part, f, f.CuttingElem, toward); return; }
        double[] xyz = PointOrCog(part, toward);
        if (Has(f, "DirectionOrientation")) { SetAndCheck(part, f, true, SketchPlane(f.Sketch), xyz, toward); return; }
        if (Has(f, "SplittingSide"))
        {
            double[] plane = PlaneOf(part, f.Surface);
            if (plane == null) throw new KbeException(fn + " 的切割面不是平面，无法按平面判断保留哪一侧");
            SetAndCheck(part, f, false, plane, xyz, toward);
            return;
        }
        throw new KbeException(fn + " 不是加厚、凸台、凹槽或分割，无法转向");
    }

    // the kind is told by its members (no type name through late binding), as in FlipSide
    static bool Has(dynamic o, string member)
    {
        try
        {
            object v;
            switch (member)
            {
                case "TopOffset": v = o.TopOffset; break;
                case "CuttingElem": v = o.CuttingElem; break;
                case "DirectionOrientation": v = o.DirectionOrientation; break;
                case "SplittingSide": v = o.SplittingSide; break;
                default: return false;
            }
            return v != null;
        }
        catch (Exception) { return false; }
    }

    // The toward point projected onto the surface, checked before the thick is built (assistant log 12-27: the centre of
    // gravity of a large solid lay beside the surface, the thick and its direction line failed). The projection
    // "<point>_DirFoot" stays in KBE_Directions, hidden, also when it fails. Same as catia-mcp _toward_foot.
    static double[] TowardFoot(dynamic part, object target, object surface, object toward)
    {
        dynamic set = ProcessSet(part, DirSet);
        dynamic foot = part.HybridShapeFactory.AddNewProject(Ref(part, target), Ref(part, surface));
        string tn = target is string ? (string)target : Convert.ToString(((dynamic)target).Name);
        foot.Name = tn + "_DirFoot";
        set.AppendHybridShape(foot);
        try
        {
            part.UpdateObject(foot);
            return GetPointCoords(part, foot);
        }
        catch (Exception e)
        {
            throw new KbeException(Describe(toward) + "（参考点 " + tn + "）沿法向投影不到曲面上（" + e.Message + "）：它在曲面旁边，不在曲面上方或下方，"
                + "判断不了加厚方向；大实体的重心常常如此。投影 " + DirSet + "/" + tn + "_DirFoot 已保留供查看。请给曲面上方、目标一侧的点（如文字上位于曲面上方的点）");
        }
        finally { HideQuietly(part, foot); }
    }

    // Update the whole part after a feature was edited in place: UpdateObject(feature) alone leaves its body and the part
    // marked "to update" in the tree (designer 12-27, cleared by Local Update). Same as catia-mcp's _refresh.
    static void Refresh(dynamic part)
    {
        try { part.Update(); }
        catch (Exception e) { Log("警告：零件没有全部更新成功：" + e.Message); }
    }

    const double TrialThickness = 0.1;  // mm

    // The side first, then the thickness (designer 12-28; task 87: 15 mm on the surface's own side could not be built, so
    // the side was never told). With d the point's distance to the surface, a trial of 0.1 mm (less when the point is
    // nearer) on the First Offset leaves it at d - trial when that side faces the point, at d when not; then the trial on
    // the Second Offset must bring it nearer, else the point lies beside the surface. The normal line is not used: its
    // direction need not match the side CATIA thickens to (tasks 82, assistant log 12-26). Then t1 is set on the side
    // facing the point, t2 on the other, and the distance checked: max(d - t1, 0) (designer 12-26, expected distances).
    // Same as catia-mcp _orient_thick.
    internal static void OrientThick(dynamic part, dynamic thick, object surface, object target, object toward, double t1, double t2,
        double[] foot, bool isNew)
    {
        string tn = Convert.ToString(thick.Name), who = Describe(toward);
        double[] back = isNew ? null : new double[] { t1, t2 };
        double d = MeasureInPart(part, surface, target);
        if (d < 0.02)
        {
            SetThick(part, thick, t1, t2, "加厚 " + tn + " 做不出来", back);
            Log("警告：" + who + " 在曲面上（距离 " + d.ToString("0.###") + " mm），无法判断加厚方向，按曲面自身方向加厚");
            return;
        }
        if (foot != null)  // direction line: from the point's projection on the surface to the point
        {
            double[] b = GetPointCoords(part, target);
            DirectionLine(part, tn, foot, new double[] { b[0] - foot[0], b[1] - foot[1], b[2] - foot[2] });
        }
        double trial = Math.Min(TrialThickness, d / 2), tol = trial / 4;
        string thin = trial.ToString("0.###"), cannot = "曲面试加厚 " + thin + " mm 就做不出来，曲面本身有问题（接合处有缝、重叠或尖角）";
        SetThick(part, thick, trial, 0, cannot, back);
        double first = ThickGap(part, thick, target), second = first;
        bool same = Math.Abs(first - (d - trial)) <= tol;
        if (!same)
        {
            SetThick(part, thick, 0, trial, cannot, back);
            second = ThickGap(part, thick, target);
            if (Math.Abs(first - d) > tol || Math.Abs(second - (d - trial)) > tol)
            {
                SetThick(part, thick, t1, t2, "加厚 " + tn + " 做不出来，也判断不了方向", back);
                Refresh(part);
                throw new KbeException("加厚 " + tn + " 判断不了方向：曲面到 " + who + " " + d.ToString("0.###") + " mm，两侧各试加厚 " + thin + " mm 后为 "
                    + first.ToString("0.###") + " / " + second.ToString("0.###") + " mm，应有一侧为 " + (d - trial).ToString("0.###")
                    + "：参考点在曲面旁边（曲面上离它最近的是边界），不在曲面上方或下方；加厚已按曲面自身方向保留供查看。"
                    + "请给曲面上方、目标一侧的点，不要给重心在曲面旁边的大实体");
            }
        }
        Log("加厚方向已判断：" + (same ? "曲面自身方向" : "曲面自身方向的反侧") + "朝 " + who + "（曲面到它 " + d.ToString("0.###") + " mm，试加厚 "
            + thin + " mm 后 " + (same ? first : second).ToString("0.###") + " mm）");
        SetThick(part, thick, same ? t1 : t2, same ? t2 : t1, "加厚方向已判断好，但朝 " + who + " 一侧 " + t1.ToString("0.###") + " mm、反侧 "
            + t2.ToString("0.###") + " mm 做不出来（厚度可能大于曲面急弯处的半径），请减小厚度或调整曲面", back);
        Refresh(part);
        double good = Math.Max(d - t1, 0), bad = Math.Max(d - t2, 0), got;
        try { got = good > 0 ? ThickGap(part, thick, target) : MeasureInPart(part, thick, target); }
        catch (KbeException e)  // the side is told already: only the check is missing
        {
            Log("警告：加厚已按判断好的方向做出，但没有核对成：" + e.Message);
            return;
        }
        if (Math.Abs(got - good) > Math.Max(0.02, Math.Abs(good - bad) / 4))
            throw new KbeException("加厚 " + tn + " 到 " + who + " 实测 " + got.ToString("0.###") + " mm，朝向它时应为 " + good.ToString("0.###")
                + " mm：请在 CATIA 中检查");
        Log("加厚方向已核对：朝 " + who + "，实测 " + got.ToString("0.###") + " mm，应为 " + good.ToString("0.###") + " mm");
    }

    // Distance from a point outside the thick to it. When CATIA does not measure the solid as a whole, the nearest of its faces: the same for a point outside. Same as catia-mcp _thick_gap.
    static double ThickGap(dynamic part, dynamic thick, object target)
    {
        try { return MeasureInPart(part, thick, target); }
        catch (KbeException e)
        {
            double best = double.MaxValue;
            int n = 0;
            System.Collections.Generic.List<object> faces = Topology(part, thick, "Face");
            foreach (object f in faces)
            {
                try { best = Math.Min(best, Gap(part, target, f)); n++; } catch (Exception) { }
            }
            if (n == 0) throw new KbeException(e.Message + "；它的 " + faces.Count + " 个面也都量不出");
            Log("测距：" + Describe((object)thick) + " 整体量不出，改为逐面量（" + n + " / " + faces.Count + " 个面），最近 " + best.ToString("0.####") + " mm");
            return best;
        }
    }

    // Set both offsets and update. A failure stops the program (task 87: a warning only, and the program reported the
    // thick as done): a new thick is kept, deactivated; an existing one gets its offsets (back) again.
    static void SetThick(dynamic part, dynamic thick, double top, double bottom, string what, double[] back)
    {
        thick.TopOffset.Value = top;
        thick.BotOffset.Value = bottom;
        try { part.UpdateObject(thick); }
        catch (Exception e)
        {
            if (back == null) throw (KbeException)ThickFailed(part, thick, what, e);  // cast: a call with dynamic arguments is dynamic (CS0155)
            thick.TopOffset.Value = back[0];
            thick.BotOffset.Value = back[1];
            Refresh(part);
            throw new KbeException(what + "（CATIA：" + e.Message + "）；" + Convert.ToString(thick.Name) + " 已恢复原来的厚度");
        }
    }

    static KbeException ThickFailed(dynamic part, dynamic thick, string what, Exception e)
    {
        try { part.Inactivate(thick); } catch (Exception) { }
        return new KbeException(what + "（CATIA：" + e.Message + "）；" + Convert.ToString(thick.Name) + " 已停用保留，双击它点 Preview 可看到原因");
    }

    // Centre of gravity of the material a solid feature adds or removes: its body with the feature inactive and active.
    static double[] MaterialCog(dynamic part, dynamic feature)
    {
        string fn = Convert.ToString(feature.Name);
        dynamic body = null;
        foreach (dynamic b in part.Bodies)
        {
            try { b.Shapes.Item(fn); body = b; break; } catch (Exception) { }
        }
        if (body == null) throw new KbeException(fn + " 不在任何几何体中");
        part.Inactivate(feature);
        part.Update();
        double[] a = VolumeCog(part, body);
        part.Activate(feature);
        part.Update();
        double[] b2 = VolumeCog(part, body);
        double dv = b2[0] - a[0];
        if (Math.Abs(dv) < 1e-12) throw new KbeException(fn + " 没有改变体积，判断不了方向");
        return new double[] { (b2[0] * b2[1] - a[0] * a[1]) / dv, (b2[0] * b2[2] - a[0] * a[2]) / dv, (b2[0] * b2[3] - a[0] * a[3]) / dv };
    }

    const string DirSet = "KBE_Directions";  // geometrical set of the direction lines (designer 12-26)
    const double DirLength = 20.0;  // mm

    /// <summary>方向线（代替 CATIA 的 Preview 箭头，设计师 12-26，各种方向判断共用）：从 start 沿 (dx, dy, dz) 长 20 mm 的直线
    /// “name_Dir”，端点“name_DirStart / name_DirEnd”，放在 KBE_Process 下的 KBE_Directions 中，全部隐藏（过程数据，需要时显示）。
    /// 建不出来只写警告。与 catia-mcp 的 _direction_line 方法相同。</summary>
    public static dynamic DirectionLine(dynamic part, string name, double[] start, double[] vector)
    {
        try
        {
            double n = Math.Sqrt(vector[0] * vector[0] + vector[1] * vector[1] + vector[2] * vector[2]);
            if (n < 1e-9) throw new KbeException("方向为零");
            dynamic set = ProcessSet(part, DirSet);
            dynamic p1 = AddPoint(part, set, start[0], start[1], start[2], name + "_DirStart");
            dynamic p2 = AddPoint(part, set, start[0] + DirLength * vector[0] / n, start[1] + DirLength * vector[1] / n,
                start[2] + DirLength * vector[2] / n, name + "_DirEnd");
            dynamic line = AddLine(part, set, p1, p2, name + "_Dir");
            part.UpdateObject(line);
            HideQuietly(part, p1);
            HideQuietly(part, p2);
            HideQuietly(part, line);
            Log("方向线：" + DirSet + "/" + name + "_Dir（已隐藏，需要时显示）");
            return line;
        }
        catch (Exception e)
        {
            Log("警告：方向线 " + name + "_Dir 没有建出来：" + e.Message);
            return null;
        }
    }

    // Direction line of a side rule: from the point's projection onto the plane, along the normal for value 0 and
    // against it for 1. Same as catia-mcp _plane_line.
    static void PlaneLine(dynamic part, string name, double[] plane, double[] xyz, int value)
    {
        double n = Math.Sqrt(plane[3] * plane[3] + plane[4] * plane[4] + plane[5] * plane[5]);
        if (n < 1e-12) n = 1;
        double[] u = { plane[3] / n, plane[4] / n, plane[5] / n };
        double h = (xyz[0] - plane[0]) * u[0] + (xyz[1] - plane[1]) * u[1] + (xyz[2] - plane[2]) * u[2];
        double sign = value == 0 ? 1 : -1;
        DirectionLine(part, name, new double[] { xyz[0] - h * u[0], xyz[1] - h * u[1], xyz[2] - h * u[2] },
            new double[] { sign * u[0], sign * u[1], sign * u[2] });
    }

    static double[] SketchPlane(dynamic sketch)
    {
        // through SketchAxis: read directly the values come back all zeros on R34 (task 66), and a zero normal made every
        // point "lie on the plane" (task 87)
        double[] v = SketchAxis(sketch);
        return new double[] { v[0], v[1], v[2], v[4] * v[8] - v[5] * v[7], v[5] * v[6] - v[3] * v[8], v[3] * v[7] - v[4] * v[6] };
    }

    // The direction value pointing to the side of xyz, by the direction probe (designer 12-26, V5R32 SP6): Pad / Pocket
    // DirectionOrientation 0 grows / cuts along the sketch normal (H x V), 1 against it; solid Split SplittingSide 0 keeps
    // the side the plane's normal points to. So 0 when the point projects onto the plane from the normal's side, else 1.
    // Same rule as catia-mcp _side_value.
    static int SideValue(double[] plane, double[] xyz, object toward)
    {
        double hp = (xyz[0] - plane[0]) * plane[3] + (xyz[1] - plane[1]) * plane[4] + (xyz[2] - plane[2]) * plane[5];
        if (Math.Abs(hp) < 0.001) throw new KbeException(Describe(toward) + " 在平面上，判断不了方向：请给平面外的点");
        return hp > 0 ? 0 : 1;
    }

    // Set the value by the rule, then check it on the built material; a flip there means the rule did not hold. Same as
    // catia-mcp _set_and_check.
    static void SetAndCheck(dynamic part, dynamic f, bool prism, double[] plane, double[] xyz, object toward)
    {
        int value = SideValue(plane, xyz, toward);
        int before = prism ? Convert.ToInt32(f.DirectionOrientation) : Convert.ToInt32(f.SplittingSide);
        string attr = prism ? "DirectionOrientation" : "SplittingSide";
        if (before != value)
        {
            if (prism) f.DirectionOrientation = value; else f.SplittingSide = value;
            part.UpdateObject(f);
        }
        Log(Convert.ToString(f.Name) + "：按 " + Describe(toward) + " 在平面哪一侧设 " + attr + " = " + value + (before != value ? "（原为 " + before + "）" : ""));
        Action flip = () => { if (prism) f.DirectionOrientation = 1 - Convert.ToInt32(f.DirectionOrientation); else f.SplittingSide = 1 - Convert.ToInt32(f.SplittingSide); };
        if (CheckMaterialSide(part, f, plane, xyz, prism, flip, toward))
            Log("警告：按规则设的 " + attr + " = " + value + " 与实测材料方向不符，已反转，请把这条日志反馈给开发者");
        PlaneLine(part, Convert.ToString(f.Name), plane, xyz, prism ? Convert.ToInt32(f.DirectionOrientation) : Convert.ToInt32(f.SplittingSide));
        Refresh(part);
    }

    /// <summary>草图凸台，朝点 toward 所在一侧拉伸（非点取重心）：把该点投影到草图平面，按方向对照测试的规则建之前设好方向，
    /// 建好后再核对一次（不对就反转并写警告）。与 catia-mcp 的 catia_pad(toward=...) 方法相同。</summary>
    public static dynamic PadToward(dynamic part, dynamic sketch, double lengthMm, object toward, string name)
    {
        double[] plane = SketchPlane(sketch), xyz = PointOrCog(part, toward);
        dynamic pad = RunShapes(part).AddNewPad(sketch, lengthMm);
        pad.DirectionOrientation = SideValue(plane, xyz, toward);
        Solid(part, pad, name);
        part.UpdateObject(pad);
        SetAndCheck(part, pad, true, plane, xyz, toward);
        return pad;
    }

    /// <summary>草图凹槽，朝点 toward 所在一侧切（非点取重心）：方法同 PadToward。secondDepthMm 同 Pocket。
    /// 与 catia-mcp 的 catia_pocket(toward=...) 方法相同。</summary>
    public static dynamic PocketToward(dynamic part, dynamic sketch, double depthMm, object toward, string name, double secondDepthMm = 0)
    {
        double[] plane = SketchPlane(sketch), xyz = PointOrCog(part, toward);
        int value = SideValue(plane, xyz, toward);
        dynamic pocket = Pocket(part, sketch, depthMm, name, secondDepthMm);
        pocket.DirectionOrientation = value;
        part.UpdateObject(pocket);
        SetAndCheck(part, pocket, true, plane, xyz, toward);
        return pocket;
    }

    /// <summary>用平面 cutter 分割当前实体，保留点 toward 所在一侧（非点取重心）：按方向对照测试的规则建之前设保留侧，建好后核对。
    /// cutter 不是平面时报错（改用 SplitSolid）。与 catia-mcp 的 catia_split_solid(toward=...) 方法相同。</summary>
    public static dynamic SplitSolidKeepingSideOf(dynamic part, object cutter, object toward, string name)
    {
        double[] plane = PlaneOf(part, cutter);
        if (plane == null) throw new KbeException(Describe(cutter) + " 不是平面，无法按点保留一侧（改用 SplitSolid）");
        double[] xyz = PointOrCog(part, toward);
        dynamic split = Solid(part, RunShapes(part).AddNewSplit(Ref(part, cutter), SideValue(plane, xyz, toward)), name);
        part.UpdateObject(split);
        SetAndCheck(part, split, false, plane, xyz, toward);
        return split;
    }

    // same = true: the added / removed material must be on the point's side of the plane (pad grows, pocket cuts toward
    // it); false: on the other side (a split removes the far side, keeping the point's side)
    static bool CheckMaterialSide(dynamic part, dynamic f, double[] plane, double[] xyz, bool same, Action flip, object toward)
    {
        string fn = Convert.ToString(f.Name);
        Func<double[], double> side = q => (q[0] - plane[0]) * plane[3] + (q[1] - plane[1]) * plane[4] + (q[2] - plane[2]) * plane[5];
        double hp = side(xyz);
        if (Math.Abs(hp) < 0.001) throw new KbeException(Describe(toward) + " 在平面上，判断不了方向");
        int want = same ? 1 : -1;
        double first = side(MaterialCog(part, f));
        if (Math.Abs(first) < 0.001) { Log("警告：" + fn + " 的材料在平面两侧，没有方向可调"); return false; }
        if (first * hp * want > 0) { Log(fn + "：方向已核对，朝 " + Describe(toward) + (same ? "" : "（保留其所在一侧）")); return false; }
        flip();
        part.UpdateObject(f);
        if (side(MaterialCog(part, f)) * hp * want > 0) Log(fn + "：方向已反转，朝 " + Describe(toward) + (same ? "" : "（保留其所在一侧）"));
        else Log("警告：" + fn + " 反转后仍不朝 " + Describe(toward) + "，请在 CATIA 中检查");
        return true;
    }

    // {volume, cog x, y, z} of a body; {0, 0, 0, 0} for an empty one
    static double[] VolumeCog(dynamic part, dynamic body)
    {
        try
        {
            dynamic m = Measurable(part, body);
            double v = Convert.ToDouble(m.Volume);
            if (v <= 0) return new double[4];
            double[] c = Cog(m);
            return new double[] { v, c[0], c[1], c[2] };
        }
        catch (Exception) { return new double[4]; }
    }

    /// <summary>缝合曲面：把搭在实体上的曲面 surface 缝到当前几何体，增 / 减材料到曲面；flip 换保留侧。</summary>
    public static dynamic SewSurface(dynamic part, object surface, bool flip, string name)
    {
        return Solid(part, RunShapes(part).AddNewSewSurface(Ref(part, surface), flip ? 1 : 0), name);
    }

    /// <summary>面与面圆角：两个不共边的面 face1、face2 之间半径 radiusMm 的圆角（方法名各版本不同，依次尝试）。</summary>
    public static dynamic FaceFillet(dynamic part, object face1, object face2, double radiusMm, string name)
    {
        dynamic sf = RunShapes(part);
        dynamic a = Ref(part, face1), b = Ref(part, face2);
        try { return Solid(part, sf.AddNewSolidFaceFillet(a, b, radiusMm), name); }
        catch (Microsoft.CSharp.RuntimeBinder.RuntimeBinderException) { }
        catch (System.Reflection.TargetInvocationException) { }
        catch (MissingMethodException) { }
        catch (System.Runtime.InteropServices.COMException e)
        {
            if ((uint)e.ErrorCode != 0x80020006) throw;  // DISP_E_UNKNOWNNAME：没有这个方法名
        }
        return Solid(part, sf.AddNewFaceFillet(a, b, radiusMm), name);
    }

    /// <summary>封闭曲面（无缝隙）转为实体。</summary>
    public static dynamic CloseSurface(dynamic part, object surface, string name)
    {
        return Solid(part, RunShapes(part).AddNewCloseSurface(Ref(part, surface)), name);
    }

    public sealed class PocketOverlapResult
    {
        public bool Overlap;        // 两个凹槽切掉的材料有重叠
        public double VolumeMm3;    // 重叠部分的体积（mm³），不重叠为 0
        public double DistanceMm;   // 不重叠时两块切除材料之间的最小距离（mm，测不出为 NaN）；重叠时为 0
        public dynamic CutA, CutB, Common;  // 切除材料几何体 name_CutA / name_CutB、相交结果 name_Common
    }

    /// <summary>判断两个凹槽（Pocket）切掉的材料是否重叠（设计师 12-25）。凹槽本身不能做布尔运算，所以先把每个凹槽切掉的材料
    /// 用它的草图和限制（First / Second Limit、对称、直到元素）做成凸台，各放在新几何体 name_CutA / name_CutB 中；再把 A 的一份
    /// （name_Common）与 B 的一份相交，name_Common 的体积就是重叠体积。相交结果为空（CATIA 更新失败）按不重叠处理，相交特征停用保留，
    /// 并测两块切除材料之间的最小距离。凹槽所在几何体不改动；新几何体保留并隐藏（有重叠时 name_Common 保持显示），工作对象恢复原样。
    /// 凸台方向取凹槽的反向（同一草图上凹槽默认逆草图法向切、凸台默认顺法向长）。对应 catia-mcp 的 catia_pocket_overlap。</summary>
    public static PocketOverlapResult PocketOverlap(dynamic part, object pocket1, object pocket2, string name)
    {
        string label = string.IsNullOrEmpty(name) ? "PocketOverlap" : name;
        dynamic p1 = pocket1 is string ? FindElement(part, (string)pocket1) : pocket1;
        dynamic p2 = pocket2 is string ? FindElement(part, (string)pocket2) : pocket2;
        dynamic work = null, last = Run(part).LastBody;
        try { work = part.InWorkObject; } catch (Exception) { }
        var r = new PocketOverlapResult();
        try
        {
            r.CutA = CutterBody(part, p1, label + "_CutA");
            r.CutB = CutterBody(part, p2, label + "_CutB");
            r.Common = CutterBody(part, p1, label + "_Common");
            dynamic toolB = CutterBody(part, p2, label + "_CutB_Tool");
            part.InWorkObject = r.Common;
            dynamic inter = part.ShapeFactory.AddNewIntersect(toolB);
            inter.Name = label + "_Intersect";
            try
            {
                part.UpdateObject(inter);
                r.VolumeMm3 = Convert.ToDouble(Measurable(part, r.Common).Volume) * 1e9;
            }
            catch (Exception e)
            {
                r.VolumeMm3 = 0;
                Log("PocketOverlap: 相交没有结果（" + e.Message + "），按不重叠处理；相交特征停用保留");
                try { part.Inactivate(inter); } catch (Exception) { }
            }
            r.Overlap = r.VolumeMm3 > 1e-6;
            r.DistanceMm = 0;
            if (!r.Overlap)
            {
                try { r.DistanceMm = MeasureInPart(part, r.CutA, r.CutB); }
                catch (Exception e) { r.DistanceMm = double.NaN; Log("PocketOverlap: 测不出两块切除材料的距离：" + e.Message); }
            }
            HideQuietly(part, r.CutA);
            HideQuietly(part, r.CutB);
            HideQuietly(part, toolB);
            if (!r.Overlap) HideQuietly(part, r.Common);
            Log("PocketOverlap: " + Describe(p1) + " 与 " + Describe(p2) + (r.Overlap
                ? " 有重叠，重叠体积 " + r.VolumeMm3.ToString("0.###") + " mm³（几何体 " + label + "_Common）"
                : " 不重叠，最小距离 " + r.DistanceMm.ToString("0.###") + " mm"));
        }
        finally
        {
            Run(part).LastBody = last;  // the cutter bodies are only for the check
            if (work != null) { try { part.InWorkObject = work; } catch (Exception) { } }
        }
        return r;
    }

    // a new body with a pad that has the pocket's sketch, limits and direction: the removed material
    static dynamic CutterBody(dynamic part, dynamic pocket, string name)
    {
        dynamic sketch;
        try { sketch = pocket.Sketch; }
        catch (Exception) { throw new KbeException(Describe(pocket) + " 不是凹槽（Pocket），没有草图"); }
        dynamic body = NewBody(part, name);
        dynamic pad = part.ShapeFactory.AddNewPad(sketch, 1.0);
        pad.Name = name + "_Pad";
        CopyLimit(pocket.FirstLimit, pad.FirstLimit);
        CopyLimit(pocket.SecondLimit, pad.SecondLimit);
        try { pad.IsSymmetric = pocket.IsSymmetric; } catch (Exception) { }
        // the same value is the same side for a pad and a pocket (direction probe, V5R32, 12-27); set, their defaults differ
        pad.DirectionOrientation = Convert.ToInt32(pocket.DirectionOrientation);
        try { part.UpdateObject(pad); }
        catch (Exception e)
        {
            try { part.Inactivate(pad); } catch (Exception) { }
            throw new KbeException("按 " + Describe(pocket) + " 做切除材料 " + name + "_Pad 没有更新成功（已停用保留）：" + e.Message);
        }
        return body;
    }

    static void CopyLimit(dynamic from, dynamic to)
    {
        int mode = Convert.ToInt32(from.LimitMode);
        to.LimitMode = mode;
        if (mode == 0) to.Dimension.Value = Convert.ToDouble(from.Dimension.Value);
        else { try { to.LimitingElement = from.LimitingElement; } catch (Exception) { } }
    }

    /// <summary>几何体之间的布尔运算：tool 并入 target。operation：add / remove / intersect / assemble / union_trim。</summary>
    public static dynamic Boolean(dynamic part, dynamic target, dynamic tool, string operation)
    {
        if (IsMainBody(part, target))
            throw new KbeException("PartBody 是设计师的模型，只读不改：布尔运算的目标请用本次运行的几何体（Kbe.RunBody）或 Kbe.NewBody 建的几何体");
        part.InWorkObject = target;
        dynamic f = part.ShapeFactory;
        switch ((operation ?? "").ToLowerInvariant())
        {
            case "add": return f.AddNewAdd(tool);
            case "remove": return f.AddNewRemove(tool);
            case "intersect": return f.AddNewIntersect(tool);
            case "assemble": return f.AddNewAssemble(tool);
            case "union_trim": return f.AddNewUnionTrim(tool);
        }
        throw new KbeException("布尔运算只能是 add / remove / intersect / assemble / union_trim：" + operation);
    }

    // ---------- 草图 ----------

    static readonly System.Collections.Generic.Dictionary<object, object> _sketchFactories =
        new System.Collections.Generic.Dictionary<object, object>();

    static dynamic Factory2D(dynamic sketch)
    {
        object f;
        if (!_sketchFactories.TryGetValue((object)sketch, out f))
            throw new KbeException("草图没有处于编辑状态：先用 Kbe.SketchBegin 新建草图，画完后 Kbe.SketchEnd");
        return f;
    }

    /// <summary>在平面 plane（"xy plane" 等名称或平面对象）上新建草图并打开编辑，body 为 null 时建在本次运行的草图集 KBE_Sketch 中，给了自己建的几何体时建在其中。
    /// 之后用 SketchLine / SketchRectangle / SketchCircle ... 画图（坐标为草图 H/V 方向的 mm），最后 SketchEnd。</summary>
    // Designer 12-24: circles were drawn away from their centres. The sketch's axis was read (GetAbsoluteAxisData) right
    // after Sketches.Add, before CATIA had computed it. Like a recorded macro, the axis is now set first: origin on
    // the plane, H (or any direction) in the plane, V = normal x H; a = { origin, H, V } as set.
    static dynamic SketchBeginAt(dynamic part, dynamic body, object plane, double[] origin, double[] normal, double[] h,
        out double[] a)
    {
        double[] n = Unit3(normal);
        if (h == null) h = Math.Abs(n[2]) < 0.9 ? new double[] { 0, 0, 1 } : new double[] { 1, 0, 0 };
        double k = Dot3(h, n);
        h = Unit3(new double[] { h[0] - k * n[0], h[1] - k * n[1], h[2] - k * n[2] });
        double[] v = Cross(n, h);
        a = new double[] { origin[0], origin[1], origin[2], h[0], h[1], h[2], v[0], v[1], v[2] };
        dynamic sk = NewSketch(part, body, plane);
        try
        {
            object[] data = new object[9];
            for (int i = 0; i < 9; i++) data[i] = a[i];
            sk.SetAbsoluteAxisData(data);
        }
        catch (Exception e)
        {
            Log("草图轴设不上（" + e.Message + "），改读草图自己的轴");
            a = null;
        }
        _sketchFactories[(object)sk] = sk.OpenEdition();
        if (a == null) a = SketchAxis(sk);
        else _sketchAxes[(object)sk] = a;
        return sk;
    }

    // After the sketch is closed: its axis as CATIA reports it should be the one set; a difference is logged (the
    // geometry would then be off by that much).
    static void CheckSketchAxis(dynamic sk, double[] a)
    {
        try
        {
            double[] b = FilledByScript(sk, "GetAbsoluteAxisData", 9);
            if (!ValidAxis(b)) { Log("草图 " + Convert.ToString(sk.Name) + " 的轴读不回来，未核对"); return; }
            double off = Math.Sqrt((b[0] - a[0]) * (b[0] - a[0]) + (b[1] - a[1]) * (b[1] - a[1]) + (b[2] - a[2]) * (b[2] - a[2]));
            double turn = Math.Max(1 - Dot3(new[] { b[3], b[4], b[5] }, new[] { a[3], a[4], a[5] }),
                1 - Dot3(new[] { b[6], b[7], b[8] }, new[] { a[6], a[7], a[8] }));
            if (off > 1e-3 || turn > 1e-6)
                Log("草图 " + Convert.ToString(sk.Name) + " 的轴与设定的不一致：原点差 " + off.ToString("0.###") + " mm，"
                    + "读回 (" + string.Join(", ", Array.ConvertAll(b, x => x.ToString("0.###"))) + ")，草图中的几何可能偏离预定位置");
        }
        catch (Exception e) { Log("草图 " + Convert.ToString(sk.Name) + " 的轴读不回来（" + e.Message + "）"); }
    }

    // Task 66: sk.GetAbsoluteAxisData(arr) called through the dynamic wrapper came back all zeros on R34, so every
    // corner of a frame sketch mapped to the origin and its 3D lines could not be built (zero length); the frame
    // sketches themselves were right (their axis is set, not read). The axis is now taken from what was set in this
    // run, else read through CATIA's VBScript (as catia-mcp does), else the direct call; all zeros stops the step.
    static readonly System.Collections.Generic.Dictionary<object, double[]> _sketchAxes =
        new System.Collections.Generic.Dictionary<object, double[]>();

    static double[] SketchAxis(dynamic sk)
    {
        double[] a;
        if (_sketchAxes.TryGetValue((object)sk, out a)) return a;
        a = FilledByScript(sk, "GetAbsoluteAxisData", 9);
        if (!ValidAxis(a))
        {
            try { object[] o = new object[9]; sk.GetAbsoluteAxisData(o); a = Doubles(o); } catch (Exception) { a = null; }
        }
        if (!ValidAxis(a))
            throw new KbeException("读不到草图 " + Convert.ToString(sk.Name) + " 的平面位置和方向（GetAbsoluteAxisData 返回全 0）");
        _sketchAxes[(object)sk] = a;
        return a;
    }

    static bool ValidAxis(double[] a)
    {
        return a != null && a.Length == 9 && Math.Abs(Dot3(new[] { a[3], a[4], a[5] }, new[] { a[3], a[4], a[5] }) - 1) < 1e-3
            && Math.Abs(Dot3(new[] { a[6], a[7], a[8] }, new[] { a[6], a[7], a[8] }) - 1) < 1e-3;
    }

    static bool AllZero(double[] v)
    {
        foreach (double x in v) if (x != 0) return false;
        return true;
    }

    // obj.method(arr), CATIA filling arr (size values), run as VBScript inside CATIA (SystemService.Evaluate); null when
    // that fails.
    static double[] FilledByScript(object obj, string method, int size)
    {
        try
        {
            string code = "Function CATMain(obj)\r\n  Dim c(" + (size - 1) + ")\r\n  obj." + method + " c\r\n  CATMain = c\r\nEnd Function\r\n";
            Array r = Catia.SystemService.Evaluate(code, 0, "CATMain", new object[] { obj }) as Array;
            if (r == null || r.Length != size) return null;
            var v = new double[size];
            for (int i = 0; i < size; i++) v[i] = Convert.ToDouble(r.GetValue(r.GetLowerBound(0) + i), System.Globalization.CultureInfo.InvariantCulture);
            return v;
        }
        catch (Exception) { return null; }
    }

    public static dynamic SketchBegin(dynamic part, dynamic body, object plane)
    {
        dynamic sk = NewSketch(part, body, plane);
        _sketchFactories[(object)sk] = sk.OpenEdition();
        return sk;
    }

    /// <summary>结束草图编辑并更新零件。</summary>
    public static void SketchEnd(dynamic part, dynamic sketch)
    {
        _sketchFactories.Remove((object)sketch);
        sketch.CloseEdition();
        // the sketch only: a whole-part update fails on any broken feature elsewhere (task 36: a failed extrapolation
        // of the flange support stopped the letter frame sketches, which do not depend on it)
        try { part.UpdateObject(sketch); }
        catch (Exception e) { throw new KbeException("草图 " + Describe(sketch) + " 更新失败：" + e.Message); }
    }

    /// <summary>草图直线（坐标为草图 H/V 方向的 mm）。</summary>
    public static dynamic SketchLine(dynamic sketch, double x1, double y1, double x2, double y2)
    {
        return Factory2D(sketch).CreateLine(x1, y1, x2, y2);
    }

    /// <summary>两个对角点的矩形（四条线首尾相接），返回四条线。</summary>
    public static dynamic[] SketchRectangle(dynamic sketch, double x1, double y1, double x2, double y2)
    {
        dynamic f = Factory2D(sketch);
        return new dynamic[] {
            f.CreateLine(x1, y1, x2, y1), f.CreateLine(x2, y1, x2, y2), f.CreateLine(x2, y2, x1, y2), f.CreateLine(x1, y2, x1, y1) };
    }

    /// <summary>中心 (cx, cy)、宽 width、高 height 的矩形。</summary>
    public static dynamic[] SketchCenteredRectangle(dynamic sketch, double cx, double cy, double width, double height)
    {
        return SketchRectangle(sketch, cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2);
    }

    /// <summary>草图整圆：圆心 (cx, cy)、半径 mm。</summary>
    public static dynamic SketchCircle(dynamic sketch, double cx, double cy, double radius)
    {
        return Factory2D(sketch).CreateClosedCircle(cx, cy, radius);
    }

    /// <summary>圆弧：圆心、半径、起止角（度，从 H 轴逆时针）。</summary>
    public static dynamic SketchArc(dynamic sketch, double cx, double cy, double radius, double startDeg, double endDeg)
    {
        return Factory2D(sketch).CreateCircle(cx, cy, radius, startDeg * Math.PI / 180, endDeg * Math.PI / 180);
    }

    /// <summary>草图点（用户阵列的定位点、样条控制点等）。</summary>
    public static dynamic SketchPoint(dynamic sketch, double x, double y)
    {
        return Factory2D(sketch).CreatePoint(x, y);
    }

    /// <summary>过 xy（x1, y1, x2, y2, ...）各点的草图样条。</summary>
    public static dynamic SketchSpline(dynamic sketch, double[] xy)
    {
        if (xy == null || xy.Length < 4 || xy.Length % 2 != 0) throw new KbeException("草图样条要至少两个点（x1, y1, x2, y2 ...）");
        dynamic f = Factory2D(sketch);
        object[] ctl = new object[xy.Length / 2];
        for (int i = 0; i < ctl.Length; i++) ctl[i] = f.CreateControlPoint(xy[2 * i], xy[2 * i + 1]);
        return f.CreateSpline(ctl);
    }

    /// <summary>草图约束。type：fix / coincidence / distance / length / radius / angle / horizontal / vertical / parallel / perpendicular / tangent；
    /// 单元素约束 element2 传 null；有尺寸的约束 value 为 mm 或度（否则传 0）。返回约束。</summary>
    public static dynamic SketchConstraint(dynamic part, dynamic sketch, string type, dynamic element1, dynamic element2, double value)
    {
        int t;
        switch ((type ?? "").ToLowerInvariant())
        {
            case "fix": t = 0; break;
            case "distance": t = 1; break;
            case "coincidence": t = 2; break;
            case "tangent": t = 4; break;
            case "length": t = 5; break;
            case "angle": t = 6; break;
            case "parallel": t = 8; break;
            case "horizontal": t = 10; break;
            case "perpendicular": t = 11; break;
            case "vertical": t = 13; break;
            case "radius": t = 14; break;
            default: throw new KbeException("草图约束类型不支持：" + type);
        }
        dynamic csts = sketch.Constraints;
        dynamic c = element2 == null
            ? csts.AddMonoEltCst(t, part.CreateReferenceFromObject(element1))
            : csts.AddBiEltCst(t, part.CreateReferenceFromObject(element1), part.CreateReferenceFromObject(element2));
        if (t == 1 || t == 5 || t == 6 || t == 14) c.Dimension.Value = value;
        return c;
    }

    /// <summary>草图中几何元素的名称（不含草图自带的绝对轴：矩形草图返回 4 条线，一个圆的草图返回 1 个圆）。</summary>
    public static System.Collections.Generic.List<string> ListSketchGeometry(dynamic sketch)
    {
        // task 74: GeometricElements also holds the sketch's AbsoluteAxis, so a rectangle read as 5 elements and a
        // circle sketch as 2, and the generated checks warned on every sketch
        var r = new System.Collections.Generic.List<string>();
        dynamic g = sketch.GeometricElements;
        for (int i = 1; i <= (int)g.Count; i++)
        {
            dynamic e = g.Item(i);
            bool axis = false;
            try { object h = e.HorizontalReference; axis = h != null; } catch (Exception) { }
            if (!axis) r.Add(Convert.ToString(e.Name));
        }
        return r;
    }

    // ---------- 视图与截图 ----------

    /// <summary>当前窗口全屏显示（Fit All）。</summary>
    public static void FitAll()
    {
        Catia.ActiveWindow.ActiveViewer.Reframe();
    }

    /// <summary>标准视角：front / back / top / bottom / left / right / iso，然后全屏显示。</summary>
    public static void SetView(string view)
    {
        double[] sight, up;
        switch ((view ?? "").ToLowerInvariant())
        {
            case "front": sight = new double[] { 0, 1, 0 }; up = new double[] { 0, 0, 1 }; break;
            case "back": sight = new double[] { 0, -1, 0 }; up = new double[] { 0, 0, 1 }; break;
            case "top": sight = new double[] { 0, 0, -1 }; up = new double[] { 0, 1, 0 }; break;
            case "bottom": sight = new double[] { 0, 0, 1 }; up = new double[] { 0, 1, 0 }; break;
            case "left": sight = new double[] { 1, 0, 0 }; up = new double[] { 0, 0, 1 }; break;
            case "right": sight = new double[] { -1, 0, 0 }; up = new double[] { 0, 0, 1 }; break;
            case "iso": sight = new double[] { -1, -1, -1 }; up = new double[] { -1, -1, 2 }; break;
            default: throw new KbeException("视角只能是 front / back / top / bottom / left / right / iso：" + view);
        }
        dynamic viewer = Catia.ActiveWindow.ActiveViewer;
        dynamic vp = viewer.Viewpoint3D;
        vp.PutSightDirection(new object[] { sight[0], sight[1], sight[2] });
        vp.PutUpDirection(new object[] { up[0], up[1], up[2] });
        viewer.Reframe();
    }

    /// <summary>把当前 3D 窗口截图存为 path（.jpg / .bmp / .tif；CATIA V5 不能存 PNG）。</summary>
    public static void CaptureImage(string path)
    {
        string ext = System.IO.Path.GetExtension(path).ToLowerInvariant();
        int fmt = ext == ".bmp" ? 4 : (ext == ".tif" || ext == ".tiff") ? 2 : (ext == ".jpg" || ext == ".jpeg") ? 5 : -1;
        if (fmt < 0) throw new KbeException("截图只能存为 .jpg / .bmp / .tif：" + path);
        string dir = System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(path));
        if (!System.IO.Directory.Exists(dir)) System.IO.Directory.CreateDirectory(dir);
        Catia.ActiveWindow.ActiveViewer.CaptureToFile(fmt, path);
    }

    // ---------- 工程图 ----------

    /// <summary>新建工程图文档（空白图纸），返回工程图文档。</summary>
    public static dynamic NewDrawing()
    {
        return Catia.Documents.Add("Drawing");
    }

    static dynamic ActiveSheet(dynamic drawing) { return drawing.Sheets.ActiveSheet; }

    /// <summary>在当前图纸上为零件 / 装配文档 source 生成视图：plane 为 "xy" / "yz" / "zx"（投影平面），位置 (x, y) mm、比例 scale。
    /// 返回视图，作为投影视图、剖视图、局部放大图的父视图。</summary>
    public static dynamic AddView(dynamic drawing, dynamic source, string plane, double x, double y, double scale, string name)
    {
        dynamic v = ActiveSheet(drawing).Views.Add(string.IsNullOrEmpty(name) ? "Front view" : name);
        v.x = x; v.y = y; v.Scale = scale;
        dynamic gb = v.GenerativeBehavior;
        try { gb.Document = source.Product; } catch (Exception) { gb.Document = source.Part; }
        switch ((plane ?? "").ToLowerInvariant())
        {
            case "xy": gb.DefineFrontView(1, 0, 0, 0, 1, 0); break;
            case "yz": gb.DefineFrontView(0, 1, 0, 0, 0, 1); break;
            case "zx": gb.DefineFrontView(1, 0, 0, 0, 0, 1); break;
            default: throw new KbeException("视图平面只能是 xy / yz / zx：" + plane);
        }
        gb.Update();
        return v;
    }

    /// <summary>由父视图生成投影视图：direction 为 left / right / top / bottom / rear，放在 (x, y) mm。</summary>
    public static dynamic AddProjectionView(dynamic drawing, dynamic parent, string direction, double x, double y, string name)
    {
        int t;
        switch ((direction ?? "").ToLowerInvariant())
        {
            case "left": t = 0; break;
            case "right": t = 1; break;
            case "top": t = 2; break;
            case "bottom": t = 3; break;
            case "rear": t = 4; break;
            default: throw new KbeException("投影方向只能是 left / right / top / bottom / rear：" + direction);
        }
        dynamic v = ActiveSheet(drawing).Views.Add(string.IsNullOrEmpty(name) ? direction + " view" : name);
        v.x = x; v.y = y;
        dynamic gb = v.GenerativeBehavior;
        gb.Document = parent.GenerativeBehavior.Document;
        gb.DefineProjectionView(parent.GenerativeBehavior, t);
        gb.Update();
        return v;
    }

    /// <summary>剖视图：剖切线为父视图坐标系中的折线 profile（x1, y1, x2, y2, ...，mm），放在 (x, y)。cutOnly 为 true 时只要断面（Section Cut）。</summary>
    public static dynamic AddSectionView(dynamic drawing, dynamic parent, double[] profile, double x, double y, bool cutOnly, string name)
    {
        if (profile == null || profile.Length < 4 || profile.Length % 2 != 0) throw new KbeException("剖切线至少两个点（x1, y1, x2, y2 ...）");
        dynamic v = ActiveSheet(drawing).Views.Add(string.IsNullOrEmpty(name) ? "Section view" : name);
        v.x = x; v.y = y;
        dynamic gb = v.GenerativeBehavior;
        gb.Document = parent.GenerativeBehavior.Document;
        object[] p = new object[profile.Length];
        for (int i = 0; i < p.Length; i++) p[i] = profile[i];
        gb.DefineSectionView(p, cutOnly ? "SectionCut" : "SectionView", "Offset", 0, parent.GenerativeBehavior);
        gb.Update();
        return v;
    }

    /// <summary>圆形局部放大图：父视图中圆心 (cx, cy)、半径 radius 的区域，放在 (x, y)，比例 scale。</summary>
    public static dynamic AddDetailView(dynamic drawing, dynamic parent, double cx, double cy, double radius, double x, double y, double scale, string name)
    {
        dynamic v = ActiveSheet(drawing).Views.Add(string.IsNullOrEmpty(name) ? "Detail view" : name);
        v.x = x; v.y = y; v.Scale = scale;
        dynamic gb = v.GenerativeBehavior;
        gb.Document = parent.GenerativeBehavior.Document;
        gb.DefineCircularDetailView(cx, cy, radius, parent.GenerativeBehavior);
        gb.Update();
        return v;
    }

    /// <summary>按零件 3D 约束自动生成当前图纸各视图的尺寸。</summary>
    public static void GenerateDimensions(dynamic drawing)
    {
        try { ActiveSheet(drawing).GenerateDimensions(); }
        catch (Exception e) { throw new KbeException("自动生成尺寸失败：" + e.Message); }
    }

    public sealed class DimensionInfo
    {
        public string Name;
        public double Value;  // mm 或度
    }

    /// <summary>视图中的尺寸（名称、数值）。</summary>
    public static System.Collections.Generic.List<DimensionInfo> ListDimensions(dynamic view)
    {
        var r = new System.Collections.Generic.List<DimensionInfo>();
        dynamic ds = view.Dimensions;
        for (int i = 1; i <= (int)ds.Count; i++)
        {
            dynamic d = ds.Item(i);
            var di = new DimensionInfo { Name = Convert.ToString(d.Name), Value = double.NaN };
            try { di.Value = Convert.ToDouble(d.GetValue().Value); } catch (Exception) { }
            r.Add(di);
        }
        return r;
    }

    /// <summary>视图中手工绘制的 2D 几何元素（AddDimension 的输入），不含生成的投影几何。</summary>
    public static System.Collections.Generic.List<dynamic> ViewGeometry(dynamic view)
    {
        var r = new System.Collections.Generic.List<dynamic>();
        dynamic g = view.GeometricElements;
        for (int i = 1; i <= (int)g.Count; i++) r.Add(g.Item(i));
        return r;
    }

    /// <summary>在视图中给 2D 元素标尺寸：type 为 distance / length / angle / radius / diameter；element2 可以为 null；尺寸线放在 (x, y)。</summary>
    public static dynamic AddDimension(dynamic view, string type, dynamic element1, dynamic element2, double x, double y)
    {
        int t;
        switch ((type ?? "").ToLowerInvariant())
        {
            case "distance": t = 0; break;
            case "length": t = 1; break;
            case "angle": t = 2; break;
            case "radius": t = 3; break;
            case "diameter": t = 4; break;
            default: throw new KbeException("尺寸类型只能是 distance / length / angle / radius / diameter：" + type);
        }
        object[] geoms = element2 == null ? new object[] { element1 } : new object[] { element1, element2 };
        object[] pts = element2 == null ? new object[] { x, y } : new object[] { x, y, x, y };
        try { return view.Dimensions.Add(t, geoms, pts, 0); }
        catch (Exception e) { throw new KbeException("标尺寸失败（只能标手工绘制的 2D 元素）：" + e.Message); }
    }

    /// <summary>在视图中 (x, y) mm 处加文字（标题栏文字加在图纸的 Background 视图中）。</summary>
    public static dynamic AddText(dynamic view, string text, double x, double y)
    {
        return view.Texts.Add(text, x, y);
    }

    /// <summary>在视图中 (x, y) 处加表格并填入 cells（行、列从 0 开始），行高 / 列宽 mm。标题栏、明细表用。</summary>
    public static dynamic AddTable(dynamic view, double x, double y, string[,] cells, double rowHeight, double columnWidth)
    {
        int rows = cells.GetLength(0), cols = cells.GetLength(1);
        dynamic t = view.Tables.Add(x, y, rows, cols, rowHeight, columnWidth);
        for (int r = 0; r < rows; r++)
            for (int c = 0; c < cols; c++)
                if (!string.IsNullOrEmpty(cells[r, c])) t.SetCellString(r + 1, c + 1, cells[r, c]);
        return t;
    }

    /// <summary>更新工程图（3D 模型改动后刷新各视图）。</summary>
    public static void UpdateDrawing(dynamic drawing)
    {
        try { drawing.Update(); }
        catch (Exception e) { throw new KbeException("工程图更新失败：" + e.Message); }
    }
}
