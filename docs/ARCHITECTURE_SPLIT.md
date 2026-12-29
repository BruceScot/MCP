# 目录拆分与模块边界

本文说明仓库怎么按人拆分：哪些文件夹归谁、模块之间允许怎样调用、怎么新增技术栈。

目标：三个人各改各的顶层文件夹，通过 git 合并时很少冲突。

## 1. 目录和负责人

| 文件夹 | 内容 | 负责 |
|---|---|---|
| `platform/server` | 账号、执行节点、工具发布、安装包、系统设置、程序启动（`kbe-server`、`kbe-admin`、`kbe-local`） | 平台 |
| `platform/web` | 网页框架，登录、用户、节点、工具库、系统设置页面；打包整个网站 | 平台 |
| `platform/bridge`、`platform/deploy` | 设计师电脑上的 KBE Bridge；安装和部署脚本 | 平台 |
| `shared/server`、`shared/web` | 两边共用：配置、数据库表、大模型调用、技术栈接口；网页公共部分 | 平台 |
| `pipeline/server` | 需求流水线、知识库（RAG）、代码检查、提示词、设计助手 | 流水线和知识库 |
| `pipeline/web` | 需求、任务、评审、知识库、设计助手、提示词等页面 | 流水线和知识库 |
| `pipeline/embed`、`pipeline/eval` | 向量和重排服务；检索与流程评测 | 流水线和知识库 |
| `pipeline/ontology`（以后） | 本体的读取、查询和校验；本体内容放在 `stacks` | 流水线和知识库 |
| `stacks/catia` | `mcp/` catia-mcp；`stack/` KBE 函数库、运行时、规则、配方、术语表；`poc/` 现场验证脚本 | 专业内容 |
| `stacks/teamcenter` | `mcp/` teamcenter-mcp；`stack/` Java 运行库和规则；`poc/` SOA 接口清单 | 专业内容 |
| `docs` | 全部文档 | 谁的功能谁维护 |

`shared` 里有三处改动要先告诉其他两人：`models.py`（数据库表）、`sdk.py`（技术栈接口）、`llm/`（大模型调用）。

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

平台读取这些文件时用 `kbe_shared.stacks.asset("dotnet/KbeLib.cs")`，按技术栈依次查找，不写死路径。

## 3. 调用规则

```
stacks/*/stack (kbe_stack_*)          只能 import kbe_shared.sdk
pipeline/server (kbe_pipeline)        可以用 kbe_shared；平台只能用 kbe_platform.interface
platform/server (kbe_platform)        可以用 kbe_shared；不 import kbe_pipeline，启动时自动加载
shared/server (kbe_shared)            不 import 上面任何一个
catia-mcp、KBE Bridge                 独立运行在设计师电脑上，不 import 以上任何包
```

三个后台包运行时仍是同一个进程、同一个数据库。

**跨文件夹的约定只写在这几个文件里**，改它们之前先告诉对方：

| 文件 | 内容 |
|---|---|
| `platform/server/src/kbe_platform/interface.py` | 流水线可以使用的平台功能（登录检查、节点连接、工具目录、安装包） |
| `platform/server/src/kbe_platform/plugin.py` | 平台会调用流水线的哪些方法（启动、停止、网页接口、管理命令、运行工具） |
| `shared/server/src/kbe_shared/sdk.py` | 技术栈包可以使用的接口 |
| `shared/web/plugin.ts` | 各部分向网页框架提供的页面和菜单 |

- **权限**：流水线和网页只说明需要哪个功能权限（后台 `require("kb.manage")`、`can(user, svc, "code.view")`，网页 `can("kb.manage")`），不判断角色。哪个角色有哪些权限，只写在平台的 `permissions.py` 里。流水线需要新的权限时，请平台在表里加一行。`platform/server/tests/test_permissions.py` 检查。
- **改约定时先加后删**：先增加新的写法，等对方换完再删旧的，避免一方更新后另一方立刻不能用。
- **平台 → 流水线**：流水线在 `pyproject.toml` 的 entry point 组 `kbe_platform.plugins` 中登记，实现在 `kbe_pipeline/plugin.py`。没有安装流水线时，平台仍能启动，只是没有对应的接口。
- **平台、流水线 → 技术栈**：不 import 技术栈包，也不 import catia-mcp。技术栈包在 entry point 组 `kbe.stacks` 中登记，由 `kbe_shared/stacks.py` 自动发现。
- **网页**：平台只在 `platform/web/src/plugins.ts` 引入 `pipeline/web`；公共部分写成 `@shared/…`。流水线新增页面只改 `pipeline/web/index.ts`。网页依赖包统一写在 `platform/web/package.json`。

这些规则由 `shared/server/tests/test_boundaries.py` 检查。违反时测试失败，并列出具体文件和 import 语句。

## 4. 新功能放在哪里

| 要做的事 | 放在 |
|---|---|
| 新的流水线阶段、检索方法、提示词、知识库页面 | `pipeline/` |
| 用户权限、节点管理、安装更新、服务器部署 | `platform/` |
| 新的数据库表或配置项 | `shared/server`，由平台负责人改 |
| KBE 函数、配方、规则、catia-mcp 工具 | `stacks/` |

下面几处还含有 CATIA 专业逻辑，但和流水线耦合较深，暂时留在 `pipeline/server`，改动时两位技术栈同事互相通知：`codecheck/`、`kb/chm.py`、`kb/typelib_export.py`、`kb/modules.py`、`kb/candidates.py`、`workflow/failures.py`。

## 5. 安装

**本地版**：拉取代码后双击 `install-local.bat`。它会安装全部包、重新构建网页，并把旧 `kbe-local.toml` 中的路径改成新位置。

**服务器版**：`platform/deploy/windows/install-server.ps1`。

**开发环境**（在仓库根目录）：

```bash
pip install -e stacks/catia/mcp -e "shared/server[dev]" -e platform/server -e pipeline/server -e stacks/catia/stack -e stacks/teamcenter/stack -e "platform/bridge[dev]"
```

没有安装任何技术栈包时，日志会报 `no technology stack installed`，流水线无法运行。

## 6. 新增一个技术栈

1. 复制 `stacks/teamcenter/stack` 为 `stacks/<名称>/stack`，改包名 `kbe_stack_<名称>` 和 `pyproject.toml` 中的 entry point。
2. 在 `__init__.py` 中用 `kbe_shared.sdk.Stack` 定义 MCP 服务名、运行工具和状态工具。
3. 把函数库、运行时、规则放进 `assets/`，文件名不要和其他技术栈重复（平台按技术栈顺序查找，CATIA 优先）。
4. 在安装脚本里加上这个包。

## 7. 验证

```bash
cd shared/server && ruff check src tests && ruff format --check src tests && pytest -q    # 含 test_boundaries.py
cd platform/server && ruff check src tests && ruff format --check src tests && pytest -q
cd pipeline/server && ruff check src tests && ruff format --check src tests && pytest -q  # 含端到端测试
cd platform/bridge && pytest -q
cd pipeline/embed && pytest -q
cd stacks/catia/mcp && pytest -q
cd stacks/catia/stack && ruff check . && ruff format --check .
cd stacks/teamcenter/stack && ruff check . && ruff format --check .
cd platform/web && npm run build
```
