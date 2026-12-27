# catia-mcp

面向工程使用的 **CATIA V5 MCP 服务器**（Python）。它通过 Windows COM Automation 驱动 CATIA，让 Claude Code、Claude Desktop、Cursor 等 MCP 客户端用自然语言完成草图、零件设计、曲面、装配、测量、参数化、导出等操作。

目标版本是 **CATIA V5R34（V5-6R2024）**。代码只用 V5 长期稳定的自动化接口，理论上兼容 R2x–R3x。不过不同版本之间确实有差异，所以第一次在新版本上部署时，请先跑一遍 [R34 验收流程](docs/R34_VALIDATION.md)。

> CATIA 是 Dassault Systèmes 的注册商标。本项目与其无关，需要自备正版 CATIA V5 许可，不绕过也不模拟任何许可机制。

## 为什么这样设计

我们参考了几个开源 CATIA MCP 项目（daiemon12/catia-v5-mcp-server、rutwikg/catia-mcp、AstroQuestStudio/catia-v5-mcp、wudahua/MCP_CATIA_MechDog）踩过的坑，在架构层面逐一处理。本项目的代码全部独立编写。

| 问题 | 本项目的机制 |
|---|---|
| COM 是单线程套间（STA），而 MCP SDK 在线程池里执行工具 | 所有 CATIA 调用都封送到**同一个专用 STA 线程**（`core/com.py: Apartment`） |
| CATIA 弹出模态对话框或忙碌时会拒绝调用（`RPC_E_CALL_REJECTED`） | `ComProxy` 对**每一次**属性读写和方法调用做有界指数退避重试。被拒绝的调用并没有执行，所以重试是安全的。超时后提示用户去关闭对话框 |
| pywin32 的 `gen_py` 缓存过期后，方法"消失" | 始终使用**后期绑定**（`win32com.client.dynamic`），完全不碰 gen_py |
| `GetCOG`、`GetComponents` 这类"输入数组"方法在 Python 里返回全 0 | 改由 CATIA 内的 **VBScript（SystemService.Evaluate）** 按引用传数组 |
| 让模型猜 BRep 名字，结果选错了边 | 用**几何引用 token** 指定几何：`face@X,Y,Z`、`edge@X,Y,Z`、`edge#N`、`xy`、`Pad.1`。没有命中或有歧义时都会明确报错，而不是悄悄选错 |
| 调用"成功"了，但特征其实是空操作 | 每个实体特征都报告**体积前后变化**，并按预期校验（凸台必须增加、切除必须减少），给出 `verified` 标志和警告 |
| 失败的特征留在树里 | 创建或更新失败时**自动删除残留特征**，然后报错 |
| 树里全是 `Pad.1` 这类默认名 | 每个创建工具都有 `name` 参数：创建前检查重名，改名后回读确认 |
| 40 次工具调用 = 40 次模型往返 | `catia_batch`：**先对所有步骤做 schema 校验**，全部通过后一次执行完；也可以用 CLI `catia-mcp-run` 离线执行 |
| 工具太多，小模型被淹没 | `CATIA_MCP_TOOLSETS` 按需暴露工具组 |
| 误操作风险 | 四级安全模式 `read` / `write`（默认）/ `macro` / `dangerous`；文件读写限制在 `CATIA_MCP_WORKDIR` 内；覆盖文件和丢弃未保存修改需要 `dangerous` |
| mcp SDK 2.x 只把 `ToolError` 的内容转给客户端 | 所有 COM 异常（包括 EXCEPINFO 里的 CATIA 错误描述）都转换成可读的 `ToolError`，并附带修正建议 |

## 环境要求

- Windows x64，已安装并获得许可的 CATIA V5（目标 R34）
- Python 3.10 以上（64 位）
- CATIA 已注册为 COM 服务器。如果没有，请用**管理员身份**在 `...\win_b64\code\bin` 下执行一次：
  ```bat
  cnext.exe /regserver
  ```

## 安装

```bat
cd MCP\catia-mcp
python -m venv .venv
.venv\Scripts\pip install -e .
```

开发和测试（不需要 CATIA）：

```bat
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

## 接入 MCP 客户端

**Claude Code**

```bat
claude mcp add catia -- C:\path\to\MCP\catia-mcp\.venv\Scripts\python.exe -m catia_mcp
```

**Claude Desktop / Cursor**（`claude_desktop_config.json` 或 `.cursor/mcp.json`），完整示例见 [examples/claude_desktop_config.json](examples/claude_desktop_config.json)：

```json
{
  "mcpServers": {
    "catia": {
      "command": "C:\\path\\to\\MCP\\catia-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-m", "catia_mcp"],
      "env": { "CATIA_MCP_WORKDIR": "D:\\CATIA_Work", "CATIA_MCP_SAFETY": "write" }
    }
  }
}
```

**远程 Agent（Streamable HTTP）**：`python -m catia_mcp --transport streamable-http --port 8000`，地址为 `http://<host>:8000/mcp`。默认只监听 127.0.0.1；如果要对外暴露，请自行加反向代理和鉴权。

查看当前配置下暴露了哪些工具：`python -m catia_mcp --list-tools`

## 配置（环境变量）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `CATIA_MCP_SAFETY` | `write` | `read`：只读，适合审查型 Agent；`write`：建模；`macro`：额外允许运行工作目录内的宏文件（`catia_run_macro`）；`dangerous`：允许 VBScript、覆盖文件、丢弃未保存修改 |
| `CATIA_MCP_TOOLSETS` | `all` | 逗号分隔：`sketch,part,gsd,assembly,measure,parameters,properties,export,view,drawing,script`。`session,documents,batch` 始终开启。被隐藏的工具仍可以在 `catia_batch` 里调用 |
| `CATIA_MCP_WORKDIR` | 无 | 设置后，所有打开、保存、导出的路径都必须在此目录内，相对路径也以它为基准 |
| `CATIA_MCP_START_CATIA` | `1` | 没有运行中的 CATIA 时自动启动 |
| `CATIA_MCP_HIDE_DIALOGS` | `1` | 设置 `DisplayFileAlerts=False`，减少会阻塞调用的提示框 |
| `CATIA_MCP_BUSY_TIMEOUT` | `60` | CATIA 忙碌时重试的总时长（秒） |
| `CATIA_MCP_CALL_TIMEOUT` | `600` | 单次工具调用的最长等待时间（秒） |
| `CATIA_MCP_TOPO_TOL` | `0.05` | `edge@` / `face@` token 的匹配容差（mm） |
| `CATIA_MCP_VOLUME_SCALE` / `CATIA_MCP_AREA_SCALE` | `1e9` / `1e6` | `Measurable.Volume/Area`（m³/m²）换算到 mm³/mm²。用冒烟测试确认 |
| `CATIA_MCP_LOG_LEVEL` / `CATIA_MCP_LOG_FILE` | `INFO` / 无 | 日志输出到 stderr 和文件（stdout 留给 MCP 协议） |
| `CATIA_MCP_OFFLINE` | `0` | 设为 `1` 时不连接 CATIA（用于测试、CI） |
| `CATIA_MCP_PYTHON` | 无 | `catia_run_program` 运行 `.py` 脚本（KBE 平台生成的 Python Automation 程序）用的 python.exe（需装 pywin32）。不设时用运行 catia-mcp 的 Python；打包版（exe）必须设置 |
| `CATIA_MCP_EXTRA_TOOLS` | 无 | 额外加载该目录下的 `gen_*.py` 工具模块（作为 `catia_mcp.tools.<文件名>`）。KBE 平台测试新生成的工具时由 Bridge 临时设置，平时不用 |

## 工具一览（共 189 个；默认 `write` 模式暴露 186 个：只读 42 个 + 修改模型 144 个）

| 组 | 工具 |
|---|---|
| session | `catia_status` `catia_get_selection`（设计师在 CATIA 中选中的对象，按选择顺序，组件给出实例名）`catia_pick_in_order`（提示设计师按顺序逐个点选）`catia_read_dialogs`（读取 / 关闭 CATIA 弹出的报错框；每个工具的结果和报错也会自动带上当时打开的报错框文字）`catia_diagnose` `catia_get_tree` `catia_new_elements`（运行前 mark=true 记下零件中的元素，运行后列出新增的元素及其所在几何集、类型、是否停用或没更新成功；暂未接入流水线）`catia_update` `catia_rename` `catia_delete` |
| documents | `catia_new_part` `catia_new_product` `catia_open_document` `catia_list_documents` `catia_activate_document` `catia_save` `catia_save_as` `catia_save_to_folder`（另存到设计师选的文件夹，装配连同零件）`catia_close_document` |
| sketch | `catia_create_sketch`（一次调用完成画图和约束；元素有直线、圆、圆弧、矩形、折线、长圆孔、点、样条）`catia_sketch_add` `catia_sketch_constrain` `catia_sketch_set_dimension` `catia_sketch_delete` `catia_sketch_info`（几何、约束、自由度）`catia_sketch_project`（投影 / 相交三维元素到草图）`catia_sketch_translate`（在草图平面内整体平移草图，基于它的凸台等特征随之移动，如只移动一个圆柱） |
| part | `catia_pad` `catia_pocket`（toward=某一侧的点：投影到草图平面定方向） `catia_shaft` `catia_groove` `catia_hole` `catia_fillet` `catia_chamfer` `catia_shell` `catia_mirror` `catia_rect_pattern` `catia_circ_pattern` `catia_user_pattern`（按草图点阵列）`catia_draft`（拔模）`catia_thickness`（加厚 / 减薄面）`catia_split_solid`（用面分割实体；toward=要保留一侧的点，仅平面）`catia_thick_surface`（toward=某一侧的点：先建再按预期距离核对（朝向时点到实体 = max(d − 厚度, 0)，背向时 = d），背向就对调两个厚度，都不符时报错；也可按方向 direction + point，axes="vehicle" 为整车坐标系）`catia_direction_probe`（方向对照测试：在新零件里建凸台、凹槽、实体分割、加厚，记录每个方向值对应材料在哪一侧）方向判断（toward）都会在几何图形集 KBE_Directions 中留一条隐藏的方向线 `特征名_Dir`（20 mm，代替 Preview 箭头）；`catia_orient_toward`（通用方向判断：已有的加厚、凸台、凹槽、实体分割、曲面分割转向 / 保留某个点所在一侧）`catia_close_surface`（曲面加厚 / 封闭成实体）`catia_sew_surface`（缝合曲面到实体）`catia_face_fillet`（面面圆角）`catia_new_body` `catia_set_in_work` `catia_boolean` `catia_pocket_overlap`（两个凹槽切掉的材料是否重叠：各做成凸台再布尔相交，给出重叠体积或最小距离）（加、减、交、装配、联合修剪）；实体变换：`catia_translate_body` `catia_rotate_body` |
| gsd | 点线面：`catia_gsd_point` `catia_gsd_point_on_curve` `catia_gsd_line` `catia_gsd_line_pt_dir` `catia_gsd_plane_offset` `catia_gsd_plane_3points` `catia_gsd_plane_angle` `catia_gsd_plane_normal`；曲线：`catia_gsd_spline` `catia_gsd_circle` `catia_gsd_project` `catia_gsd_intersection`；曲面：`catia_gsd_extrude` `catia_gsd_revolve` `catia_gsd_offset` `catia_gsd_sweep` `catia_gsd_loft` `catia_gsd_fill` `catia_gsd_blend`（桥接）；操作：`catia_gsd_join` `catia_gsd_split`（`keep_touching`：保留与指定元素相接的一侧，留反了自动翻转） `catia_gsd_split_keep_side`（根据曲面外的点判断截断后保留哪一侧：截断元素是平面时按平面同侧判断，否则保留离点较近的一侧） `catia_surface_normal_toward`（根据曲面外的点判断曲面方向：投影得垂足，取垂足处切平面法向并翻到点所在一侧） `catia_point_on_element`（在任意元素上取一点：曲线取中点，曲面取中点，实体先提取最大的面再取点，点在同处复制） `catia_gsd_edit`（编辑已建元素：翻转分割 / 修剪的保留侧、拉伸方向，改拉伸长度和直到元素，后续元素随更新改变） `catia_gsd_trim` `catia_gsd_symmetry` `catia_gsd_translate` `catia_gsd_rotate`；`catia_new_geometrical_set`。线框（补充）：`catia_gsd_point_on_plane` `catia_gsd_point_on_surface` `catia_gsd_point_center` `catia_gsd_point_between` `catia_gsd_point_tangent` `catia_gsd_extremum` `catia_gsd_line_angle` `catia_gsd_line_normal` `catia_gsd_line_tangent` `catia_gsd_polyline` `catia_gsd_plane_tangent` `catia_gsd_plane_through` `catia_gsd_plane_equation` `catia_gsd_combine` `catia_gsd_reflect_line` `catia_gsd_parallel_curve`（可给通过点，自动求偏置）`catia_gsd_corner` `catia_gsd_connect_curve` `catia_gsd_helix` `catia_gsd_spine`；曲面（补充）：`catia_gsd_sphere` `catia_gsd_cylinder` `catia_gsd_sweep_line`（直线扫掠：参考曲面 / 相切曲面）；操作（补充）：`catia_gsd_healing` `catia_gsd_curve_smooth` `catia_gsd_boundary` `catia_gsd_extract` `catia_gsd_shape_fillet` `catia_gsd_tritangent_fillet` `catia_gsd_edge_fillet` `catia_gsd_scaling` `catia_gsd_affinity` `catia_gsd_axis_to_axis` `catia_gsd_extrapolate` `catia_gsd_invert_orientation` `catia_gsd_near`；`catia_gsd_inspect`（读回元素的参数和输入）`catia_instantiate_template`（实例化 PowerCopy / UDF，模板须在 WORKDIR 内）；检具支撑：`catia_tangent_point` `catia_tangent_curve`（包边上与 A 的法向面相切的曲线）；检具字母框：`catia_projected_frame`（包含所有字母实体的最小框，在字母中心处后盖切平面内沿参考曲线方向，投影到后盖上得 4 条曲线）`catia_frame_sketch`（同一个框画在平面上：草图 1 为框本身（+ margin），草图 2 为四边再外扩 offset（默认 5 mm），给 offset2 时再建草图 3（在草图 2 基础上再外扩 offset2），同一草图平面，可拉伸成框板）；字母可以给实体中的特征（如 Solid.1），自动取所在的 Body；构造元素保留并隐藏；检具其它：`catia_cut_by_axis`（用轴系某轴的平面截断曲线 / 曲面，保留用户指定的一侧，不指定时保留重心所在一侧）`catia_flange_sides`（翻边支撑输入：引导线副本、外板、翻边，每侧多个面接合；引导线不合适时提示调整） `catia_flange_support`（翻边曲面支撑一次完成：几段引导线先接合，只做一组截面）`catia_circles_on_surface`（曲面（可有孔）上沿外轮廓布圆：先生成圆心点并检查边距、圆间距，再在垂直于给定方向的平面上建一个草图画所有圆）；`catia_gsd_extrude` 的两侧限制可为“直到元素”（`up_to1` / `up_to2`） |
| assembly | `catia_list_components` `catia_add_components` `catia_add_new_part`（之后零件工具建在这个新零件里）`catia_copy_to_component`（把元素复制到另一个零件组件）`catia_edit_component`（切换到另一个零件组件中建模，活动文档仍是产品）`catia_set_position`（绝对定位）`catia_move_component`（相对移动 / 绕轴转动）`catia_add_constraint` `catia_check_interference`（干涉 / 接触 / 间隙检查，需 DMU Space Analysis 许可证；临时的干涉对象用完即删）`catia_rotation_sweep`（旋转校核：部件绕轴按步长转动，每个角度测与另一部件的最小距离，距离为 0 时再用干涉分析取穿透深度；给出最小距离、最大穿透、二分细化后的接触角度范围，结束后放回原位；轴可取部件中的直线 / 轴线）`catia_list_clashes` `catia_list_distances`（产品中保存的干涉对象及其上次计算结果）`catia_list_mechanisms`（DMU Kinematics 机构：固定件、运动副、命令及当前值；只读，用于核对工具建的机构）`catia_list_constraints`（装配约束：类型、状态、数值、连接的元素）；运动机构（需 KIN 许可证）：`catia_kin_create_mechanism` `catia_kin_add_joint`（旋转副 / 移动副，两个部件各一条线和一个面，自动加角度 / 长度命令）`catia_kin_drive`（按命令顺序给角度 / 长度并移动部件） |
| measure | 零件：`catia_measure`（含点坐标）`catia_measure_body` `catia_measure_distance` `catia_measure_angle` `catia_list_edges` `catia_list_faces` `catia_adjacent_faces`（选中面某一侧的相邻面）`catia_edge_faces`（引导线两侧的面：一条或首尾相连的几条，沿线取点，每侧可有多个面）`catia_analyze_part`（零件设计一次读全：特征、草图、几何集、参数、依赖关系、建模顺序）`catia_letters_extent`（字母实体在后盖切平面内的范围，只读）`catia_surface_curvature`（曲面整体曲率，区分翻边 / 外板）`catia_extent_along_axis`（元素沿某轴的范围和所在侧）`catia_circle_centres`（布圆的圆心及检查结果） `catia_circle_sketches`（每个圆心一个草图：过圆心的平面垂直于方向，支持 replace 重建） `catia_list_points`（按几何集 / 名称前缀一次读出所有点的坐标，另给 x / y / z 列表，便于验证顺序和数量）；装配：`catia_measure_components`（部件或部件中元素之间的最小距离 / 角度）`catia_measure_component`（部件的体积、面积、质量、重心、惯性矩阵）；`catia_bounding_box`（实体的包围盒和外形尺寸） |
| parameters | `catia_list_parameters` `catia_set_parameter`（更新失败时自动回滚）`catia_create_parameter`（长度、角度、实数、整数、字符串、布尔）`catia_create_formula` `catia_list_relations` `catia_delete_relation` `catia_create_design_table`（设计表：表格列驱动参数，选行即换配置） |
| properties | `catia_get_properties` `catia_set_properties`（零件号、版本、定义、名称、来源、描述、自定义属性；当前零件 / 产品或装配中的部件）`catia_apply_material`（从材料库应用到零件或实体） |
| export / view | `catia_export`（STEP/IGES/STL/3DXML/CGR/VRML，工程图导出 PDF/DXF/DWG）`catia_set_view` `catia_set_visibility`（显示 / 隐藏）`catia_fit_all` `catia_screenshot`（直接返回图片） |
| drawing | `catia_create_drawing`（一次建几个独立视图）；逐步出图：`catia_new_drawing` `catia_drawing_add_view`（主视图）`catia_drawing_projection_view` `catia_drawing_section_view` `catia_drawing_detail_view` `catia_drawing_generate_dimensions`（按 3D 约束生成尺寸）`catia_drawing_add_dimension` `catia_drawing_list_dimensions` `catia_drawing_list_view_geometry` `catia_drawing_add_text` `catia_drawing_add_table`（标题栏、明细表）——均为实验性，只用模拟对象测过 |
| batch | `catia_batch` |
| script | `catia_run_macro`（运行 WORKDIR 内的 .CATScript/.catvbs/.catvba）`catia_run_program`（运行 WORKDIR 内编译好的 KBE 程序 .exe）——均需 `macro` 模式，失败以 `ok:false` 返回错误和日志；`catia_run_vbscript`（仅限 `dangerous` 模式） |

## 几何引用 token

| 写法 | 含义 |
|---|---|
| `xy` / `yz` / `zx` | 原点平面（与 CATIA 界面语言无关） |
| `Pad.1`、`Plane.2`、`Sketch.3` | 树上的对象名 |
| `face@X,Y,Z` | 经过该点的面（点必须在面上）。在编辑后依然有效 |
| `edge@X,Y,Z` | 经过该点的边。`catia_list_edges` 会直接给出每条边的中点 token |
| `edge#N` / `face#N` | `catia_list_edges` / `catia_list_faces` 列表里的第 N 个。任何修改后都会重新编号 |
| 后缀 `@Scope` | 在指定的实体或特征内搜索，例如 `edge@40,0,20@Body.2` |

在容差内没有命中，或者命中了多个，都会明确报错并附上最近距离，不会悄悄选错几何。

## 草图约束

`catia_create_sketch` / `catia_sketch_add` 可以在**同一次调用**里画几何、加约束。给元素一个 `id`，约束就可以引用它和它的组成部分：

| 引用 | 含义 |
|---|---|
| `H` / `V` / `O` | 草图的绝对 H 轴、V 轴、原点 |
| `l`、`l.start`、`l.end` | 直线及其端点 |
| `c`、`c.center` | 圆及其圆心；圆弧还有 `.start` / `.end` |
| `r.bottom` / `r.right` / `r.top` / `r.left`，`r.p1`…`r.p4` | 矩形的四条边和四个角点（p1 为左下角，逆时针编号） |
| `p.seg1…`、`p.p1…` | 折线的各段和各顶点 |
| `s.side1` / `s.side2`，`s.arc1` / `s.arc2`，`s.c1` / `s.c2` | 长圆孔（`slot`：两端圆心 x1,y1 / x2,y2 和半径 r）的两条直边、两段端弧和两个圆心；自动加 4 个相切约束，两端半径需要自己约束 |
| `Line.3`、`Circle.2.center` | 草图中已有元素的 CATIA 名字（见 `catia_sketch_info`） |

约束类型：

- **几何约束**：`coincident`（点-点或点-线）、`horizontal`、`vertical`、`parallel`、`perpendicular`、`tangent`、`concentric`、`symmetric`（a, b, 对称轴）、`midpoint`（点, 线）、`fix`
- **尺寸约束**（需要 `value`）：`distance`、`length`、`radius`、`diameter`（mm），`angle`（度）；`driven: true` 表示参考尺寸
- 给约束起名（`name`），之后可以用 `catia_sketch_set_dimension` 修改，或在公式里引用它的参数

各工具的行为：

- **矩形**默认自带水平和垂直约束（与 CATIA 的矩形命令一致），不要再重复添加。
- **校验在先**：元素数量、是否需要数值、数值范围、重复 id 等问题在调用 CATIA 之前就会报错。
- **全部成功或全部撤销**：任一约束创建失败，或加完约束后零件更新失败，本次调用创建的约束（在 `create_sketch` 中是整个草图）都会被撤销，并指出是第几个约束出错。
- **自由度报告**：返回 `dof_estimate`，0 表示完全约束，>0 表示约束不足，<0 表示可能有冗余；同时返回 CATIA 判定为未满足的约束（`problem_constraints`）。

完全约束、并且始终居中的 80×50 矩形：

```json
{
  "support": "xy", "name": "PlateSketch",
  "elements": [
    {"type": "rectangle", "id": "r", "x": 0, "y": 0, "width": 80, "height": 50, "centered": true},
    {"type": "line", "id": "diag", "x1": -40, "y1": -25, "x2": 40, "y2": 25, "construction": true}
  ],
  "constraints": [
    {"type": "length", "elements": ["r.bottom"], "value": 80, "name": "Width"},
    {"type": "length", "elements": ["r.left"], "value": 50, "name": "Height"},
    {"type": "midpoint", "elements": ["O", "diag"]}
  ]
}
```

返回结果里有 `dof_estimate: 0`、`constraint_state: "fully constrained"`，以及 id 到 CATIA 名称的映射。之后执行 `catia_sketch_set_dimension(sketch="PlateSketch", constraint="Width", value=100)`，矩形会保持居中变宽，基于它的凸台也会随之更新。

## 典型工作流

```
catia_status
catia_new_part(part_number="Block")
catia_create_sketch(support="xy", name="Base",
    elements=[{"type":"rectangle","x":0,"y":0,"width":80,"height":50,"centered":true}])
catia_pad(sketch="Base", length=20, name="Block")      → volume_mm3.after = 80000, verified = true
catia_list_edges()                                     → 每条边的 token，例如 "edge@40,0,20"
catia_fillet(edges=["edge@40,0,20"], radius=3, name="R3")
catia_hole(face="face@0,0,20", point=[20,10,20], diameter=10, name="Bore")
catia_screenshot(view="iso")
catia_save_as(path="D:\\CATIA_Work\\Block.CATPart")
```

固定流程可以写成 JSON 计划，示例见 [examples/bracket_plan.json](examples/bracket_plan.json)：

```bat
catia-mcp-run examples\bracket_plan.json --dry-run   :: 只校验，不需要 CATIA
catia-mcp-run examples\bracket_plan.json             :: 执行；有失败步骤时退出码为 1
```

## 在 R34 上验收

```bat
.venv\Scripts\python scripts\smoke_test.py --out D:\catia_mcp_smoke
```

脚本会建一个尺寸已知的零件，校验体积换算系数、`face@` 和 `edge@` token、孔、圆角、偏移平面、参数和公式、STEP 导出、截图，并生成 `report.json`。详细说明和问题排查见 [docs/R34_VALIDATION.md](docs/R34_VALIDATION.md)。

## 已知限制

- 只能在 Windows 本机运行（COM），必须有真实的 CATIA 和许可。
- 工程图（视图、尺寸、文字、表格）均为实验性，只用模拟对象测过。
- 装配约束要求引用元素有名字（平面、轴、点或发布元素），暂不支持直接引用 BRep 面。
- 草图约束暂不支持"等长"（等价尺寸）：可以用 `catia_create_formula` 让一个尺寸参数等于另一个。
- 草图自由度是根据几何与约束**估算**的（CATIA V5 自动化不提供求解器状态），冗余约束要看 CATIA 返回的约束状态。
- 多截面曲面、扫掠、直线扫掠已封装（`catia_gsd_loft` `catia_gsd_sweep` `catia_gsd_sweep_line`），在 R2022 上曾有不稳定的报告，以目标版本实测为准；自适应扫掠不在 Automation 接口中，用 `catia_instantiate_template` 实例化 PowerCopy 代替。
- `Measurable` 的单位换算系数和枚举值按 V5 Automation 文档设置，必须用冒烟测试在目标版本上确认。

架构说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
