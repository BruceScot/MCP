# CATIA V5R34（V5-6R2024）验收流程

这个项目的离线测试用的是模拟对象模型，**不能代替真机验证**。第一次在 R34 上部署时，请按下面的步骤做一遍，并保留输出，便于以后对比。

## 1. 连接与能力探测

在 MCP 客户端里依次调用：

1. `catia_status`：`catia.label` 应为 `V5R34 SPx (V5-6R2024)`。
2. 新建零件后调用 `catia_diagnose`：
   - `vbscript_evaluate: true`：测量功能依赖这一项；
   - `spa_workbench: true`；
   - `ShapeFactory` / `HybridShapeFactory`：应为 `all present`，如果列出了 missing，说明该版本没有这些方法。

## 2. 冒烟测试

```bat
.venv\Scripts\python scripts\smoke_test.py --out D:\catia_mcp_smoke
```

| 检查项 | 期望 | 失败时的处理 |
|---|---|---|
| pad 80x50x20 | 体积 80000 mm³ | 输出里会给出应设置的 `CATIA_MCP_VOLUME_SCALE` 值 |
| through hole d10 | 体积变化 -1570.796 mm³ | 检查 `face@` 解析；调大 `CATIA_MCP_TOPO_TOL` 试试 |
| list edges + fillet | `verified: true` | `edge@` 失败通常是搜索字符串的问题，见第 3 节 |
| offset plane + pocket | 体积变化 -1000 mm³ | 若为 +1000 或 0，说明切除方向与预期相反，记录下来 |
| set parameter / formula | 新值生效 | 参数路径的分隔符和命名可能与模拟环境不同，用 `catia_list_parameters` 查看真实名称 |
| STEP export | 生成了文件 | 检查 STEP 接口许可 |
| screenshot | 图片大于 1 KB | 需要有活动的 3D 窗口 |
| fully constrained sketch | `dof_estimate` 为 0，没有 problem_constraints | 若 `dof_estimate` 为 null，看 `dof_note`：通常是 `Reference.DisplayName` 的格式与预期不同，需要调整 `core/sketcher.py` 里的 `_last_segment` |
| sketch dimension drives the pad | 凸台体积变化 1000，宽度 20→30 后体积再增加 500 | 检查约束类型枚举（`enums.CST_*`） |
| bad constraint is refused | 约束数量不变 | 检查 `Constraints.Remove` 是否可用 |

## 3. 已知风险点与排查

| 现象 | 可能原因 | 处理 |
|---|---|---|
| `CATIA rejected calls for 60s` | 有模态对话框 | 关闭对话框；必要时调大 `CATIA_MCP_BUSY_TIMEOUT` |
| `edge@` / `face@` 总是找不到 | 该版本的拓扑搜索字符串不同 | `core/refs.py` 里的 `_SEARCH` 依次尝试 `Topology.CGMEdge,sel` 和 `Topology.Edge,sel`，可以按实际情况补充 |
| 质心、位置全是 0 | VBScript 桥失效 | 检查 `catia_diagnose` 的 `vbscript_evaluate` |
| 圆角、倒角的传播方式不对 | 枚举值与该版本不一致 | 修改 `core/enums.py`，所有常量都集中在这里 |
| 约束类型不对（例如加的是平行，结果是垂直） | `CatConstraintType` 枚举与该版本不一致 | 修改 `core/enums.py` 中的 `CST_*` |
| 直径约束显示为半径 | 设计如此：V5 自动化里直径约束用半径约束（值为 d/2）实现 | 不影响几何 |
| 截图打不开 | 捕获格式枚举不符 | 把 `enums.CAPTURE_JPEG` 改成 BMP（4）试试 |
| 中文或法文界面下按名字找不到原点平面 | 名字被本地化了 | 用 `xy` / `yz` / `zx` token，与语言无关 |
| 升级 CATIA 后某些方法"不存在" | 旧的 gen_py 缓存 | 本项目不使用 gen_py；若其他脚本受影响，删除 `%LOCALAPPDATA%\Temp\gen_py` |

## 4. 记录结果

把 `report.json` 和 `catia_diagnose` 的输出保存到 `docs/validation/R34-<日期>.json`，以后升级 CATIA 或修改代码时拿来对比。
