# 目录拆分与模块边界

本文说明仓库怎么按团队拆分：哪些文件夹归谁、模块之间允许怎样依赖、怎么新增技术栈。

目标：三个人在同一个仓库里各改各的文件夹，平台和 CATIA 专业内容互不干扰。

## 1. 目录和负责人

| 文件夹 | 内容 | 负责 |
|---|---|---|
| `kbe-platform/server` | 平台后台：账号、流水线引擎、知识库引擎、大模型调用、执行节点、发布 | 平台组（1 人） |
| `kbe-platform/web` | 前端 | 平台组 |
| `kbe-platform/bridge` | KBE Bridge（设计师电脑上的桥接程序） | 平台组 |
| `kbe-platform/embed` | 向量、重排服务 | 平台组 |
| `kbe-platform/deploy`、`eval`、`docs` | 部署脚本、评测、文档 | 平台组（评测用例和 CATIA 相关文档由 CATIA 组维护内容） |
| `stacks/catia/mcp` | catia-mcp：CATIA V5 的 MCP 服务（原 `catia-mcp/`） | CATIA 专业组（2 人） |
| `stacks/catia/stack` | CATIA 技术栈包 `kbe-stack-catia`：KBE 函数库、运行时、编码规则、术语表、模块卡片、示例 API 模型 | CATIA 专业组 |
| `stacks/catia/poc` | 现场验证脚本（原 `kbe-platform/poc/catia/`） | CATIA 专业组 |
| `stacks/teamcenter/mcp` | teamcenter-mcp（原 `teamcenter-mcp/`） | 暂由平台组代管 |
| `stacks/teamcenter/stack` | Teamcenter 技术栈包 `kbe-stack-teamcenter`：Java 运行库和规则 | 暂由平台组代管 |
| `stacks/teamcenter/poc` | SOA 接口清单程序（原 `kbe-platform/poc/teamcenter/`） | 暂由平台组代管 |

GitHub 上的审核分工可以用 `.github/CODEOWNERS` 配置：文件里已经按上表写好了路径，填上各人的 GitHub 账号即可生效。

## 2. CATIA 技术栈包里有什么

`stacks/catia/stack/src/kbe_stack_catia/`：

| 文件 | 作用 |
|---|---|
| `__init__.py` | 技术栈定义（名称、MCP 服务名、运行和状态工具、默认可验证量） |
| `assets/dotnet/KbeLib.cs`、`KbeRuntime.cs`、`kbe_lib.json`、`rules_*.md` | C# / VB.NET 的 KBE 函数库、运行时、函数表、编码规则 |
| `assets/kbe_lib.bas`、`kbe_runtime.bas`、`kbe_lib.json` | CATScript / VBA 的函数库、运行时、函数表 |
| `assets/python/` | Python Automation 程序的运行时、函数表、规则 |
| `assets/mcp/rules_mcp.md` | 生成 catia-mcp 新工具时的规则 |
| `assets/rules/rules_catia.md` | CATIA KBE 通用规则，所有语言的程序和设计助手共用（知识架构见根目录 `AGENTS.md`） |
| `assets/coding_rules.md` | VBA / CATScript 的语法约定 |
| `assets/glossary.json` | 中英文领域词表（检索用） |
| `assets/module_cards.md` | 模块卡片（首次启动时导入知识库） |
| `assets/sample_api_v5r34.json` | 示例 API 模型（没有导入 CHM 时使用） |

其他文档里写的 `assets/...`，都是指这个文件夹（Java 的文件在 `stacks/teamcenter/stack/src/kbe_stack_teamcenter/assets/java/`）。

平台读取这些文件时用 `kbe_platform.stacks.asset("dotnet/KbeLib.cs")`，按技术栈依次查找，不写死路径。

## 3. 依赖规则

```
kbe-platform/server (kbe_platform)
   │  只通过 entry point 发现技术栈，不 import 技术栈包
   ▼
kbe_platform.sdk  ◄── stacks/*/stack（kbe_stack_*）只能 import 这一个模块
                       
stacks/catia/mcp (catia_mcp)、kbe-platform/bridge (kbe_bridge)：不 import 平台，也不 import 技术栈包
```

- **平台 → 技术栈**：平台不 import 技术栈包，也不 import catia-mcp。技术栈包在 `pyproject.toml` 的 entry point 组 `kbe_platform.stacks` 中登记，平台启动时自动发现（`kbe_platform/stacks.py`）。
- **技术栈 → 平台**：只能 import `kbe_platform.sdk`。`sdk` 是平台对技术栈的公开接口，改动它要通知 CATIA 组；平台其他代码都是内部实现，可以随时调整。
- **catia-mcp、Bridge**：独立运行在设计师电脑上，不依赖平台代码，只通过 MCP 协议和 WebSocket 通信。

这些规则由 `kbe-platform/server/tests/test_boundaries.py` 检查。违反时测试失败，并列出具体文件和 import 语句。

## 4. 第一步做了什么、没做什么

**已做（不改功能）**：
- `catia-mcp/` → `stacks/catia/mcp/`，`teamcenter-mcp/` → `stacks/teamcenter/mcp/`，`kbe-platform/poc/*` → `stacks/*/poc/`。
- 原 `kbe-platform/server/src/kbe_platform/assets/` 拆成两个技术栈包：CATIA 的文件进 `kbe-stack-catia`，Java 的文件进 `kbe-stack-teamcenter`。
- 技术栈定义（原 `stacks.py` 中写死的 CATIA、Teamcenter）移到各自的技术栈包，平台通过 entry point 加载。
- 新增 `kbe_platform.sdk`、依赖规则测试、`.github/CODEOWNERS` 模板。
- 安装脚本（`install-local.ps1`、`deploy/windows/install-*.ps1`、`build-bridge.ps1`）、测试和文档中的路径都已同步更新。

**暂未移动（留在平台里，以后逐步迁移）**：下面这些代码含有 CATIA 专业逻辑，但和平台引擎耦合较深，第一步不动。改这些文件时，平台组和 CATIA 组要互相审核。
- 提示词：`kbe-platform/server/src/kbe_platform/prompts/*.md`。在网页“提示词”页面编辑、发布，不用改代码。
- 代码检查：`codecheck/`（VBA 静态检查、.NET 预检查、API 模型、语言注册表）。
- 知识库中的 CATIA 资料处理：`kb/chm.py`（CHM 解析）、`kb/typelib_export.py`、`kb/modules.py`、`kb/candidates.py`。
- 失败分析：`workflow/failures.py`（读 KbeLib.cs 识别函数库错误）。
- 模拟大模型：`llm/fake.py`（测试用）。

后续每迁移一块，就把它的扩展点加进 `sdk`，再把代码移到 `stacks/catia/stack`。

## 5. 安装

**本地版**：拉取代码后照常双击 `install-local.bat`。它会额外安装 `stacks\catia\stack` 和 `stacks\teamcenter\stack`。如果 `kbe-local.toml` 里写了 `catia_mcp_src = "catia-mcp"`，会自动改成 `stacks/catia/mcp`。

**服务器版**：`deploy/windows/install-server.ps1` 已经包含技术栈包。

**开发环境**（在 `kbe-platform/` 下）：

```bash
pip install -e ../stacks/catia/mcp -e "server[dev]" -e ../stacks/catia/stack -e ../stacks/teamcenter/stack -e "bridge[dev]"
```

没有安装任何技术栈包时，平台日志会报 `no technology stack installed`，流水线无法运行。

## 6. 新增一个技术栈

1. 复制 `stacks/teamcenter/stack` 为 `stacks/<名称>/stack`，改包名 `kbe_stack_<名称>` 和 `pyproject.toml` 中的 entry point。
2. 在 `__init__.py` 中用 `kbe_platform.sdk.Stack` 定义 MCP 服务名、运行工具和状态工具。
3. 把函数库、运行时、规则放进 `assets/`，文件名不要和其他技术栈重复（平台按技术栈顺序查找，CATIA 优先）。
4. 在安装脚本里加上这个包。

## 7. 验证

```bash
cd kbe-platform/server && ruff check src tests && ruff format --check src tests && pytest -q   # 含 test_boundaries.py
cd kbe-platform/bridge && pytest -q
cd kbe-platform/embed && pytest -q
cd stacks/catia/mcp && pytest -q
cd stacks/catia/stack && ruff check . && ruff format --check .
cd stacks/teamcenter/stack && ruff check . && ruff format --check .
cd kbe-platform/web && npm run build
```
