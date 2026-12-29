# catia-v5-mcp-server 工具对照：本项目缺什么

参考项目：[daiemon12/catia-v5-mcp-server](https://github.com/daiemon12/catia-v5-mcp-server)（MIT，111 个工具，在 V5R20 / R2020 上实测过一部分）。
对照日期：2026-12-10，本项目提交 `32730d2` 之后。

## 补齐结果（2026-12-10，第二次更新）

下文对照表里标 ✗ 和 ◐ 的项都已补上（标“—”的两项不需要，没有加）。**全部只用模拟对象测过，没有在真实 CATIA 上跑过**，待验证的枚举和参数顺序见 `M0_POC.md`。

| 类别 | catia-mcp 新增 / 扩充 | Kbe 函数库新增 |
|---|---|---|
| 装配 | `catia_list_constraints` | `TranslateComponent` `ListComponents` `ListConstraints` |
| 文档 / 视图 | — | `NewPart` `NewProduct` `Save` `CloseDocument` `ListDocuments` `FitAll` `SetView` `CaptureImage` |
| 工程图 | `catia_new_drawing` `catia_drawing_add_view` `catia_drawing_projection_view` `catia_drawing_section_view` `catia_drawing_detail_view` `catia_drawing_generate_dimensions` `catia_drawing_add_dimension` `catia_drawing_list_dimensions` `catia_drawing_list_view_geometry` `catia_drawing_add_text` `catia_drawing_add_table` | `NewDrawing` `AddView` `AddProjectionView` `AddSectionView` `AddDetailView` `GenerateDimensions` `ListDimensions` `ViewGeometry` `AddDimension` `AddText` `AddTable` `UpdateDrawing` |
| 曲面 | `catia_gsd_blend` | `AddLinePtDir` `AddPlane3Points` `AddSpline` `AddCircle` `Project` `Intersect` `AddLoft` `AddSweep` `Extrude` `Revolve` `Fill` `Blend` `OffsetSurface` `Join` `Split` `Trim` `Symmetry` |
| 运动机构 | `catia_kin_create_mechanism` `catia_kin_add_joint`（旋转副 / 移动副）`catia_kin_drive`（角度 / 长度） | `AddPrismaticJoint` `DriveLength` `DriveCommands` `ListJoints` |
| 知识工程 | `catia_list_relations` `catia_delete_relation` `catia_create_design_table`（`catia_create_parameter` 原来就支持整数 / 字符串 / 布尔，对照表写错了） | `SetInteger` `SetString` `SetBoolean` `ListRelations` `DeleteRelation` `AddDesignTable` `SetDesignTableRow` |
| 测量 | `catia_bounding_box`；`catia_measure_component` 加惯性矩阵 | `MeasureInPart` `BoundingBox`；`MassProps.InertiaMatrix` |
| 零件设计 | `catia_user_pattern` `catia_draft` `catia_thickness` `catia_split_solid` `catia_thick_surface` `catia_close_surface`；`catia_boolean` 加 assemble / union_trim | `NewBody` `SetInWork` `ListFeatures` `DeleteObject` `Edges` `Faces` `Pad` `Pocket` `Shaft` `Groove` `Fillet` `Chamfer` `Hole` `RectPattern` `CircPattern` `UserPattern` `Mirror` `Shell` `Draft` `Thickness` `SplitSolid` `ThickSurface` `CloseSurface` `Boolean` |
| 草图 | 草图元素加 `spline` | `SketchBegin` `SketchEnd` `SketchLine` `SketchRectangle` `SketchCenteredRectangle` `SketchCircle` `SketchArc` `SketchPoint` `SketchSpline` `SketchConstraint` `ListSketchGeometry` |

现在 catia-mcp 共 127 个工具，Kbe 函数库目录共 146 项（每项标了所属模块 `module`）。

下面是补齐前的对照，保留作记录。

本项目有两层，分开对照：

- **catia-mcp**：平台测试、设计助手直接操作 CATIA 用的工具（现有 101 个）。
- **Kbe 函数库**：生成的 C# / VB.NET 程序调用的函数（`stacks/catia/stack/src/kbe_stack_catia/assets/dotnet/KbeLib.cs`，现有 55 项）。函数库没有的操作，生成的代码仍可以直接调用 CATIA API，只是没有平台封装好的写法和报错提示。

符号：✅ 有；◐ 部分有；✗ 没有；— 不需要。

## 汇总

| | ✅ 有 | ◐ 部分 | ✗ 没有 |
|---|---|---|---|
| catia-mcp | 78 | 8 | 23 |
| Kbe 函数库 | 18 | 8 | 81（另有 2 项不需要） |

（111 个工具中有 2 组合并成一行，共 109 行。）

**两边都没有的 23 个**（参考项目有、本项目完全没有）：

| 类别 | 工具 |
|---|---|
| 装配 | 列出装配约束 |
| 工程图（8） | 剖视图、局部放大图、标尺寸、由 3D 约束生成尺寸、列出尺寸、列出视图 2D 元素、加文字、加表格 |
| 曲面（3） | 桥接曲面、曲面加厚成实体、封闭曲面成实体 |
| 运动机构 | 移动副（直线运动） |
| 知识工程（2） | 列出关系（公式 / 规则 / 检查 / 设计表）、设计表 |
| 测量 | 包围盒 |
| 零件设计（6） | 用户阵列、拔模、加厚、用面分割实体、布尔装配、布尔联合修剪 |
| 草图 | 草图样条 |

**Kbe 函数库缺、catia-mcp 已有的**主要是三大块：零件设计（凸台、凹槽、孔、阵列、倒角等）、草图、曲面。
这些在 catia-mcp 中已经有经过测试的写法，要加进函数库时可以直接照着改写成 C#，成本比从零写低。

## 选择建议

按你们现在的需求方向（装配校核、参数化、出图），建议的优先顺序：

1. **运动与校核**：移动副 + 长度驱动、包围盒、列出装配约束。
2. **参数化**：设计表、列出关系，参数补上整数 / 字符串 / 布尔类型。
3. **出图**：新建工程图、视图、剖视图、标尺寸、文字、表格（标题栏和明细表）。这一组工作量最大，要在真实 CATIA 上逐个验证。
4. **建模**：草图 + 凸台 / 凹槽 / 孔 / 阵列。只有需求里要程序自动建模时才需要。

勾选方法：在下表的“说明”列旁边写上要加的项，发回给我即可。

## 逐项对照

### 装配

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_add_component` | 插入已有零件 / 装配文件 | ✅ catia_add_components | ✅ AddComponent |  |
| `catia_add_new_part` | 装配中新建零件 | ✅ catia_add_new_part | ✅ AddNewPart |  |
| `catia_fix_constraint` | 固定组件 | ✅ catia_add_constraint(fix) | ✅ FixComponent |  |
| `catia_coincidence_constraint` | 相合约束 | ✅ catia_add_constraint | ✅ AddConstraint |  |
| `catia_offset_constraint` | 偏移约束 | ✅ catia_add_constraint | ✅ AddConstraint |  |
| `catia_angle_constraint` | 角度约束 | ✅ catia_add_constraint | ✅ AddConstraint |  |
| `catia_move_component` | 平移 / 旋转组件 | ✅ catia_move_component、catia_set_position | ◐ GetPosition / SetPosition / Rotated（没有直接平移） | Kbe 可加 Translate，小 |
| `catia_list_components` | 列出组件和位置 | ✅ catia_list_components | ✗  | 生成的代码一般自己遍历 Products，不必加 |
| `catia_list_constraints` | 列出装配约束 | ✗  | ✗  | **两边都没有**：检查装配约束是否建对时有用 |

### 诊断

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_diagnose` | 探测 CATIA 版本和可用接口 | ✅ catia_diagnose | —  | 函数库不需要 |

### 文档

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_connect / catia_disconnect` | 连接 / 断开 CATIA | ✅ catia_status（自动连接） | ✅ Kbe.Catia（自动连接） |  |
| `catia_new_part` | 新建零件文档 | ✅ catia_new_part | ✗  | Kbe 可加 NewPart，小 |
| `catia_new_product` | 新建装配文档 | ✅ catia_new_product | ✗  | Kbe 可加 NewProduct，小 |
| `catia_open_document` | 打开文件 | ✅ catia_open_document | ✅ OpenDocument |  |
| `catia_save_document` | 保存 / 另存为 | ✅ catia_save、catia_save_as | ◐ SaveAs（普通保存直接 doc.Save()） |  |
| `catia_close_document` | 关闭文档 | ✅ catia_close_document | ✗  | Kbe 可加 CloseDocument（处理未保存提示），小 |
| `catia_list_documents` | 列出打开的文档 | ✅ catia_list_documents | ✗  | 不必加 |
| `catia_get_active_document_info` | 当前文档信息 | ✅ catia_status、catia_get_tree | ◐ ActiveDocument / ActivePart / ActiveProduct |  |

### 工程图

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_new_drawing` | 新建工程图 | ◐ catia_create_drawing（试验，同时建视图） | ✗  | 出图类需求要做 |
| `catia_drawing_add_view` | 生成主视图 | ◐ catia_create_drawing（固定的前 / 顶 / 侧 / 轴测） | ✗  | 出图类需求要做 |
| `catia_drawing_projection_view` | 投影视图 | ◐ catia_create_drawing（固定视图） | ✗  | 出图类需求要做 |
| `catia_drawing_section_view` | 剖视图 | ✗  | ✗  | **两边都没有** |
| `catia_drawing_detail_view` | 局部放大图 | ✗  | ✗  | **两边都没有** |
| `catia_drawing_add_dimension` | 在视图中标尺寸 | ✗  | ✗  | **两边都没有** |
| `catia_drawing_generate_dimensions` | 由 3D 约束自动生成尺寸 | ✗  | ✗  | **两边都没有** |
| `catia_drawing_list_dimensions` | 列出视图尺寸 | ✗  | ✗  | **两边都没有**（测试核对用） |
| `catia_drawing_list_view_geometry` | 列出视图中的 2D 元素 | ✗  | ✗  | **两边都没有** |
| `catia_drawing_add_text` | 视图中加文字 | ✗  | ✗  | **两边都没有**：标题栏、说明文字 |
| `catia_drawing_add_table` | 视图中加表格 | ✗  | ✗  | **两边都没有**：标题栏、明细表 |

### 导出与视图

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_export` | 导出 STEP / IGES / STL / 3DXML / PDF | ✅ catia_export | ✅ Export |  |
| `catia_screenshot` | 截图 | ✅ catia_screenshot | ✗  | Kbe 可加 CaptureImage（报告里放截图），小 |
| `catia_set_view` | 标准视角 | ✅ catia_set_view | ✗  | 配合截图时再加 |
| `catia_fit_all` | 全屏显示 | ✅ catia_fit_all | ✗  | 配合截图时再加 |

### 线框与曲面（GSD）

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_gsd_create_geoset` | 新建几何图形集 | ✅ catia_new_geometrical_set | ✅ GetOrCreateGeoSet |  |
| `catia_gsd_set_active_geoset` | 设定工作的几何图形集 | ✅ catia_set_in_work | — Kbe 函数直接传 geoSet |  |
| `catia_gsd_list_elements` | 列出几何元素 | ✅ catia_get_tree | ◐ FindElement（按名找一个） |  |
| `catia_gsd_point` | 坐标点 | ✅ catia_gsd_point | ✅ AddPoint |  |
| `catia_gsd_line` | 两点直线 | ✅ catia_gsd_line、catia_gsd_line_pt_dir | ✅ AddLine | Kbe 可加 点+方向 直线 |
| `catia_gsd_plane_offset` | 偏移平面 | ✅ catia_gsd_plane_offset | ✅ AddPlaneOffset |  |
| `catia_gsd_plane_3points` | 三点平面 | ✅ catia_gsd_plane_3points | ✗  | Kbe 可加 |
| `catia_gsd_spline` | 样条线 | ✅ catia_gsd_spline | ✗  | 曲面类需求再加 |
| `catia_gsd_circle` | 空间圆 | ✅ catia_gsd_circle | ✗  | 曲面类需求再加 |
| `catia_gsd_project` | 投影 | ✅ catia_gsd_project | ✗  | 曲面类需求再加 |
| `catia_gsd_intersection` | 相交 | ✅ catia_gsd_intersection | ✗  | 曲面类需求再加 |
| `catia_gsd_multi_section_surface` | 多截面曲面 | ✅ catia_gsd_loft | ✗  | 曲面类需求再加 |
| `catia_gsd_sweep` | 扫掠 | ✅ catia_gsd_sweep | ✗  | 曲面类需求再加 |
| `catia_gsd_extrude` | 拉伸曲面 | ✅ catia_gsd_extrude | ✗  | 曲面类需求再加 |
| `catia_gsd_revolve` | 旋转曲面 | ✅ catia_gsd_revolve | ✗  | 曲面类需求再加 |
| `catia_gsd_fill` | 填充 | ✅ catia_gsd_fill | ✗  | 曲面类需求再加 |
| `catia_gsd_blend` | 桥接曲面 | ✗  | ✗  | **两边都没有** |
| `catia_gsd_offset_surface` | 偏移曲面 | ✅ catia_gsd_offset | ✗  | 曲面类需求再加 |
| `catia_gsd_join` | 接合 | ✅ catia_gsd_join | ✗  | 曲面类需求再加 |
| `catia_gsd_split` | 分割 | ✅ catia_gsd_split | ✗  | 曲面类需求再加 |
| `catia_gsd_trim` | 修剪 | ✅ catia_gsd_trim | ✗  | 曲面类需求再加 |
| `catia_gsd_symmetry` | 对称 | ✅ catia_gsd_symmetry | ✗  | 曲面类需求再加 |
| `catia_gsd_thick_surface` | 曲面加厚成实体 | ✗  | ✗  | **两边都没有** |
| `catia_gsd_close_surface` | 封闭曲面成实体 | ✗  | ✗  | **两边都没有** |

### 运动机构（DMU Kinematics）

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_kin_create_revolute_joint` | 建旋转副 | ◐ catia_rotation_sweep 内部建，不单独提供 | ✅ AddMechanism + AddRevoluteJoint |  |
| `catia_kin_create_prismatic_joint` | 建移动副 | ✗  | ✗  | **两边都没有**：直线运动校核要用 |
| `catia_kin_get_mechanism_info` | 读机构信息 | ✅ catia_list_mechanisms | ✗  | 不必加 |
| `catia_kin_drive_mechanism` | 驱动机构（角度 / 长度） | ◐ catia_rotation_sweep（只有角度） | ◐ DriveAngle（只有角度） | 加移动副时一起加长度驱动 |

### 知识工程（参数、公式、设计表）

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_create_parameter` | 新建参数（长度 / 角度 / 实数 / 整数 / 字符串 / 布尔） | ◐ catia_create_parameter（长度、角度） | ◐ SetLength / SetReal / SetAngle | 整数、字符串、布尔两边都没有，小 |
| `catia_set_formula` | 公式 | ✅ catia_create_formula | ✅ AddFormula |  |
| `catia_list_relations` | 列出公式 / 规则 / 检查 / 设计表 | ✗  | ✗  | **两边都没有**：测试核对公式是否建好 |
| `catia_delete_relation` | 删除关系 | ◐ catia_delete（按特征树名称） | ✗  | 小 |
| `catia_create_design_table` | 设计表（Excel 驱动参数） | ✗  | ✗  | **两边都没有**：系列化零件常用 |

### 测量

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_measure_distance` | 两元素最小距离 | ✅ catia_measure_distance、catia_measure_components | ✅ MeasureBetween、MinDistance | 零件内元素距离 Kbe 还没有 |
| `catia_get_inertia` | 体积、面积、重心、质量、惯性矩阵 | ◐ catia_measure_body、catia_measure_component（无惯性矩阵） | ◐ GetMassProps（无惯性矩阵） | 惯性矩阵两边都没有 |
| `catia_get_bounding_box` | 包围盒 | ✗  | ✗  | **两边都没有**：外形尺寸、包装空间检查 |
| `catia_get_parameters` | 列出参数 | ✅ catia_list_parameters | ◐ FindParam / GetParam（按名取） |  |
| `catia_set_parameter` | 改参数 | ✅ catia_set_parameter | ✅ SetLength / SetParamText |  |
| `catia_update_part` | 更新零件 | ✅ catia_update | ✅ Update |  |

### 零件设计（Part Design）

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_pad` | 凸台 | ✅ catia_pad | ✗  | 建模类需求要做 |
| `catia_pocket` | 凹槽 | ✅ catia_pocket | ✗  | 建模类需求要做 |
| `catia_shaft` | 旋转体 | ✅ catia_shaft | ✗  | 建模类需求要做 |
| `catia_groove` | 旋转槽 | ✅ catia_groove | ✗  | 建模类需求要做 |
| `catia_fillet` | 倒圆角 | ✅ catia_fillet | ✗  | 建模类需求要做 |
| `catia_chamfer` | 倒角 | ✅ catia_chamfer | ✗  | 建模类需求要做 |
| `catia_hole` | 孔 | ✅ catia_hole | ✗  | 建模类需求要做 |
| `catia_rect_pattern` | 矩形阵列 | ✅ catia_rect_pattern | ✗  | 建模类需求要做 |
| `catia_circ_pattern` | 圆形阵列 | ✅ catia_circ_pattern | ✗  | 建模类需求要做 |
| `catia_user_pattern` | 用户阵列（按草图点） | ✗  | ✗  | **两边都没有**：孔位、螺栓布置常用 |
| `catia_mirror` | 镜像 | ✅ catia_mirror（整个几何体） | ✗  | 镜像单个特征两边都没有 |
| `catia_shell` | 抽壳 | ✅ catia_shell | ✗  |  |
| `catia_draft` | 拔模 | ✗  | ✗  | **两边都没有** |
| `catia_thickness` | 加厚 / 减薄面 | ✗  | ✗  | **两边都没有** |
| `catia_split_solid` | 用面分割实体 | ✗  | ✗  | **两边都没有** |
| `catia_delete_feature` | 删除特征 | ✅ catia_delete | ✗  | 小 |
| `catia_list_features` | 列出特征 | ✅ catia_get_tree | ✗  | 不必加 |
| `catia_list_edges` | 列出边 | ✅ catia_list_edges | ✗  | 倒角 / 圆角选边要用 |
| `catia_list_faces` | 列出面 | ✅ catia_list_faces | ✗  | 抽壳 / 拔模选面要用 |
| `catia_boolean_add` | 布尔 加 | ✅ catia_boolean(add) | ✗  |  |
| `catia_boolean_remove` | 布尔 减 | ✅ catia_boolean(remove) | ✗  |  |
| `catia_boolean_intersect` | 布尔 交 | ✅ catia_boolean(intersect) | ✗  |  |
| `catia_boolean_assemble` | 布尔 装配 | ✗  | ✗  | **两边都没有** |
| `catia_boolean_union_trim` | 布尔 联合修剪 | ✗  | ✗  | **两边都没有** |
| `catia_create_body` | 新建几何体 | ✅ catia_new_body | ✗  |  |
| `catia_set_active_body` | 设定工作几何体 | ✅ catia_set_in_work | ✗  |  |
| `catia_list_bodies` | 列出几何体 | ✅ catia_get_tree | ✗  | 不必加 |

### 草图

| 参考工具 | 作用 | catia-mcp | Kbe 函数库 | 说明 |
|---|---|---|---|---|
| `catia_create_sketch / catia_close_sketch` | 新建 / 关闭草图 | ✅ catia_create_sketch（一次建好并关闭） | ✗  | 建模类需求要做 |
| `catia_sketch_line` | 直线 | ✅ catia_sketch_add(line) | ✗  |  |
| `catia_sketch_rectangle` | 矩形 | ✅ catia_sketch_add(rectangle) | ✗  |  |
| `catia_sketch_centered_rectangle` | 中心矩形 | ✅ catia_sketch_add(rectangle, centered) | ✗  |  |
| `catia_sketch_circle` | 圆 | ✅ catia_sketch_add(circle) | ✗  |  |
| `catia_sketch_arc` | 圆弧 | ✅ catia_sketch_add(arc) | ✗  |  |
| `catia_sketch_spline` | 草图样条 | ✗  | ✗  | **两边都没有** |
| `catia_sketch_point` | 草图点 | ✅ catia_sketch_add(point) | ✗  |  |
| `catia_sketch_constraint` | 草图约束 | ✅ catia_sketch_constrain | ✗  |  |
| `catia_sketch_get_geometry` | 列出草图元素 | ✅ catia_sketch_info | ✗  |  |
