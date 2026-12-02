# 本地版（kbe-local）与正式方案的切换

## 1. 本地版是什么

在公司平台上线之前，平台可以在一台电脑上独立运行，**只需要一个 OpenAI 兼容的大模型对话接口**：

| 能力 | 本地版的做法 | 依赖 |
|---|---|---|
| 平台服务 | `kbe-local` 在一个进程里同时运行后台、工作流引擎和 Bridge，只监听 127.0.0.1 | Python |
| 数据库 | SQLite（`data_dir/kbe.db`） | 无 |
| 用户 | 自动使用本机登录名，不需要登录 | 无 |
| 执行节点 | 内置的 Bridge 自动连接，自动创建令牌，连接用户已打开的 CATIA | catia-mcp |
| 结构化输出 | Prompt 约束 + Pydantic 校验 + 把错误反馈给模型重试（`maas` 档案） | **不需要** guided decoding |
| 工具调用 | 平台模拟：把工具清单和 JSON 回复协议写进 Prompt，由平台解析、校验参数、执行、回传结果（`llm/tools.py`） | **不需要**模型支持 function calling |
| 检索 | 内置知识库关键词检索 + API 名称精确匹配 + **大模型查询扩展**（把中文需求转成中英文检索词和候选 API 名）；可选由大模型重排 | **不需要** Embedding / Rerank 模型 |
| C# / VB.NET | 用 Windows 自带的 .NET Framework 编译器（C# 5 / VB 11）编译；有 Visual Studio 时自动使用 Roslyn | Windows 自带 |

工作流、静态检查、编译检查、CATIA 运行验证、自动修复、评审发布、知识沉淀，这些功能与正式方案完全一样。

## 2. 安装与启动（Windows）

```powershell
# 在仓库根目录
powershell -ExecutionPolicy Bypass -File kbe-platform\deploy\local\install-local.ps1
```

1. 编辑 `%USERPROFILE%\KBE\kbe-local.toml` 中的 `[llm]`：`base_url`（以 `/v1` 结尾）、`api_key`、`model`。
2. 运行 `kbe-local check --config %USERPROFILE%\KBE\kbe-local.toml`，检查大模型能否完成三件事：对话、JSON 结构化输出、按协议调用工具。
3. 启动 CATIA，然后双击 `%USERPROFILE%\KBE\start-local.bat`，浏览器会自动打开平台页面。

没有 CATIA 时，可以运行 `kbe-local run --fake-catia`，用 CATIA 模拟器演示完整流程。

可选配置：
- **C# 强类型编译检查**：运行 `kbe-bridge gen-interop --catia "C:\Program Files\Dassault Systemes\B34\win_b64" --out %USERPROFILE%\KBE\interop`（需要 Windows SDK 中的 TlbImp），然后在 `[bridge]` 中设置 `dotnet_interop_dir`。
- **正式 API 库**：用 `kbe-admin export-typelib` 导出 R34 类型库，然后在 `[platform]` 中设置 `api_db_path`。

## 3. 切换到正式方案

切换只需要修改配置，**代码不用改**。数据可以迁移，也可以重新开始。

| 项目 | 本地版 | 正式方案 | 怎么切换 |
|---|---|---|---|
| 部署 | `kbe-local`，单机 | `kbe-server`（Windows Server 服务）+ 各设计师电脑上的 `kbe-bridge` | 见 [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md) |
| 数据库 | SQLite | PostgreSQL + pgvector | `KBE_DATABASE_URL`。原始资料用 `kbe-admin ingest` 重新导入。自动沉淀的案例和修复经验目前没有导出功能，需要迁移时可以直接迁移 SQLite 中的 `knowledge_docs` 和 `knowledge_chunks` 两张表，或者在正式环境中重新积累 |
| 大模型 | 任意 OpenAI 兼容接口 | 公司 MaaS | `KBE_LLM_BASE_URL` / `KBE_LLM_MODEL`，档案保持 `maas` |
| 工具调用 | 平台模拟 | MaaS 不支持 function calling，**仍由平台模拟** | 不变。将来 MaaS 支持后，把档案的 `native_tools` 改为 `true` |
| guided decoding | 不使用 | MaaS 不支持，不使用 | 不变。将来支持后，把档案的 `structured_output` 改为 `json_schema` 或 `guided_json` |
| 检索 | 关键词检索 + 大模型查询扩展 | 公司 Agent 平台以 MCP 提供 RAG，结果与内置知识库合并 | 配置 `KBE_EXTERNAL_MCP` 和 `KBE_RAG_MCP_SERVER`（见 `deploy/windows/env.example` 中的方案 C） |
| 向量 / 重排 | 无 | 如果公司提供 `/embeddings`、`/rerank` 服务 | `KBE_EMBED_PROVIDER=openai` 等配置项，然后运行 `kbe-admin reembed` |
| 其他公司服务 | 无 | 以 MCP 形式提供的工具（如 PLM 查询） | `KBE_EXTERNAL_MCP` 中的 `assistant_tools` 列出允许设计助手调用的工具 |
| 认证 | 本机用户 | SSO | 计划中（`api/deps.py: current_user`） |

### 为什么正式方案也保留"平台模拟工具调用"

公司 MaaS 只提供大模型的直连调用，所以 function calling 必须由本项目实现。平台的主流程本身不依赖模型自主调用工具：每个阶段调用哪些工具是固定的，模型只负责生成规格、方案、代码和测试规格。需要模型自主选择工具的只有“设计助手”。模拟方案对能力中等的模型更稳：

- 一次只调用一个工具；
- 每次调用的参数都按工具的 JSON Schema 校验，不合格会把具体错误反馈给模型；
- 模型直接用纯文本回答时，也能被正确识别为最终答案。

### 公司 RAG 以 MCP 接入时的约定

平台调用 `KBE_RAG_MCP_TOOL`（默认工具名为 `search`），参数由 `KBE_RAG_MCP_ARGS` 模板生成（`{query}`、`{k}`、`{kinds}` 会被替换）。返回结果可以是以下任一形式：
- 文本列表；
- `{"results" | "items" | "documents" | "hits" | "data" | "chunks": [...]}`；

每一条的字段取 `text/content/chunk/page_content/snippet`、`title/source/name`、`score/relevance`。CATIA API 库、KBE 函数库和自动沉淀的案例始终使用平台内置的知识库，因为平台需要精确查询这些内容，并且要往里写入新知识。
