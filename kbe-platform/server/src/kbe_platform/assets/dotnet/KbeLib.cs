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

    /// <summary>按名称找零件中的几何元素：基准面 "xy plane" / "yz plane" / "zx plane"，或几何图形集（含子集）中的元素。找不到时报错。</summary>
    public static dynamic FindElement(dynamic part, string name)
    {
        string key = (name ?? "").Trim();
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
        throw new KbeException("零件中找不到几何元素：" + name + "（只查基准面和几何图形集；名称要和特征树一致）");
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
