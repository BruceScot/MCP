# 架构

```
MCP 客户端 (Claude / Cursor / ...)
      │ stdio 或 Streamable HTTP (JSON-RPC)
      ▼
server.py ── MCPServer (mcp 2.x) / FastMCP (mcp 1.x)，经 compat.py 适配
      │  每个工具 = registry 里的函数去掉第一个参数 s: Session
      │  异常 → ToolError（含 COM EXCEPINFO 描述 + Hint）
      ▼
core/com.py: Apartment ── 单一 "catia-sta" 线程，CoInitialize，任务队列，超时
      │  断线 → 丢弃 Session，下次调用重连
      ▼
core/session.py: Session ── ComProxy(CATIA.Application)
      │  每次 getattr/setattr/call 都经过 RetryPolicy（忙碌重试）
      │  文档/对象查找、in-work body、临时点、VBScript 数组调用、路径安全
      ▼
tools/*.py ── 业务工具；core/features.py 统一负责命名、更新、体积校验、失败清理
      core/refs.py 负责几何 token → Reference
```

## 目录

| 路径 | 作用 |
|---|---|
| `src/catia_mcp/config.py` | 环境变量配置、安全等级、工具组 |
| `src/catia_mcp/registry.py` | `@tool(group, tier)` 注册；从函数签名生成 pydantic 参数模型（MCP schema 和 batch 校验共用） |
| `src/catia_mcp/server.py` | 组装 MCP 服务器、日志、运行入口 |
| `src/catia_mcp/core/com.py` | HRESULT 分类、`RetryPolicy`、`ComProxy`、`Apartment` |
| `src/catia_mcp/core/session.py` | 连接（后期绑定）、文档与对象工具方法、VBScript 桥、临时几何 |
| `src/catia_mcp/core/refs.py` | 几何引用 token 解析与解析到 Reference |
| `src/catia_mcp/core/sketcher.py` | 草图引擎：带 id 的几何绘制（共享端点）、草图元素引用、几何和尺寸约束（全部成功或全部撤销）、自由度估算 |
| `src/catia_mcp/core/features.py` | `FeatureBuilder`：创建特征的事务式封装 |
| `src/catia_mcp/core/enums.py` | 所有 CATIA 枚举常量集中定义 |
| `src/catia_mcp/tools/` | 各工作台工具 |
| `src/catia_mcp/runner.py` | `catia-mcp-run` 命令行执行 JSON 计划 |
| `tests/` | 基于内存模拟对象模型（`fake_catia.py`）的离线测试 |
| `scripts/smoke_test.py` | 真机验收 |

## 新增一个工具

```python
# src/catia_mcp/tools/part_design.py
@tool("part", tier="write")
def catia_thickness(s: Session, faces: RefList, thickness: float, name: NewName = None) -> dict:
    """一句话说明（第一行会显示在工具列表里）。"""
    doc, part = s.part_doc()
    face_refs = refs.resolve_many(s, doc, part, faces)
    with FeatureBuilder(s, doc, part, label="Thickness", name=name, expect="change") as fb:
        th = fb.track(part.ShapeFactory.AddNewThickness(face_refs[0], thickness))
        for r in face_refs[1:]:
            th.AddFaceToThicken(r)
        return fb.commit()
```

要点：

1. 第一个参数必须是 `s: Session`，其余参数用 `Annotated[..., Field(description=...)]` 写清单位和含义。
2. 几何参数一律接受 token，用 `refs.resolve` 解析，不要让模型传 BRep 名。
3. 创建特征一律放在 `FeatureBuilder` 里：`track()` 登记新对象，`commit()` 负责改名、更新、校验。
4. 新的枚举值加到 `core/enums.py`，并注明 CATIA 常量名。
5. 在 `tests/fake_catia.py` 补上对应的模拟方法，并写测试。

## 线程模型说明

- 同步工具函数由 MCP SDK 放到工作线程执行，handler 再把真正的 CATIA 操作提交到 STA 线程，并阻塞等待结果。
- `catia_batch` 已经运行在 STA 线程里，它直接调用其他工具函数，不会再次排队。
- 某次调用超时后，STA 线程可能仍在等 CATIA 返回，后续调用会排在它后面。这种情况下通常是 CATIA 弹出了对话框。
