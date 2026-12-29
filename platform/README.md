# KBE 智能开发平台

面向汽车设计行业的 CATIA V5R34 KBE 工具开发平台。设计师提交需求后，平台借助大模型自动完成以下工作：需求规格、代码生成（CATScript / VBA / C# / VB.NET / Python Automation 程序，以及 catia-mcp 新工具（Python））、静态检查或编译、**在设计师本机的 CATIA 中运行和验证**、自动修复，最后经人工评审发布到工具库。

- 本地版与正式方案的切换：[docs/LOCAL_MODE.md](../docs/LOCAL_MODE.md)
- 架构说明：[docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md)
- RAG（检索增强）设计、部署与评测：[docs/RAG.md](../docs/RAG.md)
- 需要哪些大模型、如何在根目录 `models.toml` 中配置：[docs/MODELS.md](../docs/MODELS.md)
- 语义理解与传递的方案评审：[docs/SEMANTICS.md](../docs/SEMANTICS.md)
- 知识库管理手册（按类型说明逻辑、操作和注意事项）：[docs/KB_GUIDE.md](../docs/KB_GUIDE.md)
- 知识库检索原理（embedding、稀疏向量、增量与重建、CHM 导入）：[docs/KB_PRINCIPLES.md](../docs/KB_PRINCIPLES.md)
- 现场验证清单（真实 CATIA）：[docs/M0_POC.md](../docs/M0_POC.md)
- 两台服务器（显卡 + 平台）部署步骤：[docs/DEPLOY_SERVERS.md](../docs/DEPLOY_SERVERS.md)
- Windows 服务器部署：[docs/DEPLOY_WINDOWS.md](../docs/DEPLOY_WINDOWS.md)

本文件夹是平台部分；流水线和知识库在 [`../pipeline`](../pipeline)，两边共用的代码在 [`../shared`](../shared)，CATIA / Teamcenter 专业内容在 [`../stacks`](../stacks)。分工和调用规则见 [docs/ARCHITECTURE_SPLIT.md](../docs/ARCHITECTURE_SPLIT.md)。

| 目录（相对仓库根目录） | 内容 |
|---|---|
| `platform/server/` | 账号、节点网关、工具发布、安装包、系统设置、外部 MCP 客户端、`kbe-server` / `kbe-admin` / `kbe-local` |
| `platform/web/` | 网页框架和平台页面（Vue 3 + TypeScript + Element Plus），打包时并入 `pipeline/web`、`shared/web` |
| `platform/bridge/` | KBE Bridge：设计师电脑上的桥接程序（连接平台与 catia-mcp，并负责 C#/VB.NET 编译），内置 CATIA 模拟器 |
| `platform/deploy/` | Windows Server 和设计师电脑的部署脚本 |
| `pipeline/server/` | 工作流引擎、知识库、静态检查与 .NET 预检查、提示词、设计助手 |
| `pipeline/web/` | 需求、任务、知识库、设计助手等页面（Monaco 编辑器） |
| `pipeline/embed/` | 向量 + 重排服务 kbe-embed（BGE-M3 / bge-reranker-v2-m3，NVIDIA 显卡，OpenAI 兼容接口） |
| `pipeline/eval/` | 回归评测 |
| `shared/server/`、`shared/web/` | 配置、数据库表、模型网关（含工具调用模拟）、技术栈接口；网页公共部分 |

## 本地版：只需要一个大模型 API

平台对大模型的唯一要求是 **OpenAI 兼容的 `/chat/completions` 接口**，不需要 function calling、guided decoding、Embedding 或 Rerank。

Windows 上在项目文件夹（仓库根目录）中双击 `install-local.bat`，然后用 `check-local.bat`、`start-local.bat`；`venv`、配置、数据、日志（`logs\`）都在项目文件夹里，见 [docs/LOCAL_MODE.md](../docs/LOCAL_MODE.md)。开发环境的通用步骤如下（在仓库根目录运行 `kbe-local`，相对路径都相对于 `kbe-local.toml` 所在的文件夹）：

```bash
python -m venv .venv && . .venv/bin/activate        # Windows：.venv\Scripts\activate
pip install -e stacks/catia/mcp -e "shared/server[dev]" -e platform/server -e pipeline/server -e stacks/catia/stack -e stacks/teamcenter/stack -e "platform/bridge[dev]"
(cd platform/web && npm install && npm run build)
kbe-local init                      # 生成 kbe-local.toml，填写 [llm] 的 base_url / api_key / model
kbe-local check                     # 检查大模型：对话、JSON 输出、工具调用协议
kbe-local run                       # 启动平台 + Bridge，并打开浏览器（请先启动 CATIA）
kbe-local run --fake-catia          # 没有 CATIA 时使用模拟器
```

不接任何模型也可以体验完整流程：在 `kbe-local.toml` 的 `[llm]` 中加一行 `provider = "fake"`，平台会改用内置的 Fake 模型，再配合 `--fake-catia` 运行。

在“提交需求”页面选择交付形式（CATScript / VBA / C# / VB.NET / Python 程序（Automation）/ Python（catia-mcp 工具）），点击“填入示例”并提交，然后确认规格，等待自动测试通过，最后评审发布。用 Fake 模型和模拟 CATIA 运行时，可以看到以下过程：
- **VBA**：第 1 版代码因为“对象赋值缺少 Set”没有通过静态检查，第 2 版自动修复后通过。
- **C#**：第 1 版代码被编译器拦下（CS0266，double 不能隐式转换为 int），第 2 版修复后编译通过。
- 两种语言的测试都在模拟 CATIA 中运行，断言全部通过。

## 测试

```bash
(cd shared/server && pytest)
(cd platform/server && pytest)
(cd pipeline/server && pytest)      # 单元测试 + 端到端测试（真实 HTTP、WebSocket、Bridge、模拟 CATIA；装有 mcs 时会真实编译 C#）
(cd platform/bridge && pytest)
(cd stacks/catia/mcp && pytest)
```

## 常用命令

| 命令 | 作用 |
|---|---|
| `kbe-local init / check / run` | 本地版：生成配置 / 检查模型 / 启动 |
| `kbe-server --host 127.0.0.1 --port 8080` | 正式方案：启动平台服务 |
| `kbe-bridge run` | 正式方案：在设计师电脑上连接平台 |
| `kbe-bridge doctor` | 查看本机的编译器、互操作程序集和 catia-mcp 状态 |
| `kbe-bridge gen-interop --catia <win_b64> --out <目录>` | 生成 CATIA 互操作程序集（启用 C# 强类型检查） |
| `kbe-admin init-db` | 建表并初始化知识库 |
| `kbe-admin export-typelib --catia <win_b64> --out api.json` | 在装有 CATIA 的电脑上导出 R34 类型库 |
| `kbe-admin import-api api.json` | 用导出的类型库替换 API 库（启用严格的 API 校验） |
| `kbe-admin ingest <目录> --kind code` | 批量导入历史 KBE 代码（.bas / .CATScript / .cs / .vb）或文档 |
| `kbe-admin ingest-chm <file.chm>` | 导入 CATIA V5 Automation 帮助（按"对象.成员"切分，补全 API 说明） |
| `kbe-admin enrich --kinds code,rule` | 离线增强（中文摘要、提问、关键词、API） |
| `kbe-admin embed` / `reembed` | 补全缺少的向量 / 重建全部向量（模型变更时启动也会自动进行） |
| `kbe-admin rag-status` | 检索管道状态 |
| `kbe-embed serve --embed-model <dir> --rerank-model <dir> --device cuda` | 单独运行向量 + 重排服务 |
| `python eval/rag_eval.py --server <url>` | 检索评测（Recall@k、MRR，按组统计，可与基线对比） |
| `python eval/mine_cases.py --local-config <toml>` | 从已完成的任务中挖掘检索评测用例 |
| `kbe-admin search "创建偏移平面"` | 在命令行中检索知识库 |
| `python -m kbe_pipeline.mcp_servers.kb [--transport streamable-http]` | 以 MCP 形式提供知识库 |
| `python -m kbe_pipeline.mcp_servers.code [--transport streamable-http]` | 以 MCP 形式提供代码检查 |
| `python eval/run_eval.py --user <有节点的用户>` | 回归评测（没有 CATIA 时加 `--no-catia`） |
