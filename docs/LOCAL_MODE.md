# 本地版（kbe-local）与正式方案的切换

## 1. 本地版是什么

在公司平台上线之前，平台可以在一台电脑上独立运行，**只需要一个 OpenAI 兼容的大模型对话接口**：

| 能力 | 本地版的做法 | 依赖 |
|---|---|---|
| 平台服务 | `kbe-local` 在一个进程里同时运行后台、工作流引擎和 Bridge，只监听 127.0.0.1 | Python |
| 数据库 | SQLite（`data_dir/kbe.db`）；也可以改用 PostgreSQL + pgvector（2.6 节） | 无 |
| 用户 | 自动使用本机登录名，不需要登录；本机用户拥有管理员权限（`KBE_LOCAL_MODE=1`，由 kbe-local 设置：忽略请求头 `X-KBE-User`，页面上不能切换用户） | 无 |
| 执行节点 | 内置的 Bridge 自动连接，自动创建令牌，连接用户已打开的 CATIA | catia-mcp |
| 结构化输出 | Prompt 约束 + Pydantic 校验 + 把错误反馈给模型重试（`maas` 档案） | **不需要** guided decoding |
| 工具调用 | 平台模拟：把工具清单和 JSON 回复协议写进 Prompt，由平台解析、校验参数、执行、回传结果（`llm/tools.py`） | **不需要**模型支持 function calling |
| 检索 | 内置知识库关键词检索 + API 名称精确匹配 + **大模型查询扩展**（把中文需求转成中英文检索词和候选 API 名）；可选由大模型重排 | **不需要** Embedding / Rerank 模型 |
| C# / VB.NET | 用 Windows 自带的 .NET Framework 编译器（C# 5 / VB 11）编译；有 Visual Studio 时自动使用 Roslyn | Windows 自带 |

工作流、静态检查、编译检查、CATIA 运行验证、自动修复、评审发布、知识沉淀，这些功能与正式方案完全一样。

## 2. 单台 Windows 电脑演示

演示阶段的所有组件都在一台电脑上：浏览器、平台、Bridge、catia-mcp、CATIA。平台只监听 `127.0.0.1`，使用 HTTP，不需要反向代理、证书或数据库服务。

### 2.1 前提条件

| 项目 | 要求 | 检查方法 |
|---|---|---|
| 操作系统 | Windows 10/11 64 位 | — |
| Python | 3.11 或 3.12，64 位，安装时勾选 “Add python.exe to PATH” | `python --version` |
| Node.js | 20 及以上，只在构建前端时需要。也可以在其他电脑上构建好 `platform\web\dist` 后拷贝过来 | `npm --version` |
| CATIA | V5R34，已注册为 COM 服务器（以管理员身份在 `...\win_b64\code\bin` 下运行一次 `cnext.exe /regserver`） | — |
| 大模型 | 一个 OpenAI 兼容的接口地址、密钥和模型名，本机可以访问到 | 安装后运行 `kbe-local check` |
| 网络 | 安装 Python 包和 npm 包时需要访问 PyPI / npm（或公司镜像源） | — |
| C#/VB.NET（可选） | Windows 自带 .NET Framework 4.x 编译器即可 | 安装后运行 `kbe-bridge doctor` |

### 2.2 步骤

**所有操作都在项目文件夹（包含 platform、pipeline、shared、stacks 的目录）里完成**，安装后它的内容是：

| 位置 | 内容 |
|---|---|
| `install-local.bat`（调用 `install-local.ps1`） | 安装：在项目文件夹中建 `venv`、安装平台、构建前端、生成 `kbe-local.toml` |
| `check-local.bat` | 检查大模型接口 |
| `start-local.bat` | 启动平台 + Bridge + 浏览器；额外参数会传下去，例如 `start-local.bat --fake-catia` |
| `kbe-local.toml` | 本地版配置（安装时生成，不提交到 Git）。其中的相对路径都相对于项目文件夹 |
| `models.toml` | 多模型配置（可选，复制 `models.example.toml`） |
| `venv\` | Python 环境 |
| `data\` | 数据库、发布的工具、catia-mcp 包 |
| `work\` | 生成的宏和程序、测试日志、测试模型 |
| `logs\` | 日志：`kbe-local.log`（平台、Bridge、catia-mcp，单个 10 MB，保留 5 个）、`kbe-embed.log`（向量服务） |

双击 `install-local.bat`（或在项目文件夹中运行 `powershell -ExecutionPolicy Bypass -File install-local.ps1`）。

1. （公司平台提供多种模型时，改为复制项目文件夹中的 `models.example.toml` 为 `models.toml` 并填写，它代替 `[llm]`，见 [MODELS.md](MODELS.md)。）编辑项目文件夹中 `kbe-local.toml` 的 `[llm]` 部分：`base_url`（以 `/v1` 结尾）、`api_key`、`model`。也可启动后在网页「系统 → 设置」中填写：大模型连接、超时/最大输出 Token、修复轮数、宏编码、检索参数保存后立即生效，且优先于配置文件；「恢复配置文件默认值」可清除网页设置。
2. 检查大模型：双击 `check-local.bat`。三项结果分别是对话、JSON 输出、工具调用：
   - 前两项必须通过；
   - 第三项是“警告”时，只影响设计助手，不影响主流程。
3. 先用模拟器走一遍，确认平台本身正常：在项目文件夹中运行 `start-local.bat --fake-catia`。
4. 启动 CATIA，然后双击 `start-local.bat`，浏览器会自动打开 `http://127.0.0.1:8080`。
5. 在“执行节点”页面确认本机节点显示“在线”，catia-mcp 显示工具数量。
6. 在“提交需求”页面点“填入示例”，选择交付形式后提交。之后按页面提示确认规格；测试运行前，本机会弹窗请你确认（`consent = "ask"`）；最后评审并发布。

演示时可以展示的内容：
- 任务页的 11 步流程；
- “代码”页的版本对比和检查结果；
- “测试”页的断言和 CATIA 日志；
- “追踪”页中每一次大模型调用的输入和输出；
- “知识审核”页中自动沉淀的案例和修复经验：管理员采纳后才参与检索（本地版中，本机用户就是管理员）。

### 2.3 常见问题

| 现象 | 原因与处理 |
|---|---|
| 改了模型 / Key 不想重启 | 在网页「系统 → 设置」里修改并保存，立即生效；设置存于平台数据库，重启后依然优先于 `kbe-local.toml`。端口、数据目录、数据库、向量服务、Bridge 等启动参数在同一页的“启动配置”中修改（写回 `kbe-local.toml`，保留原注释，旧文件存为 `kbe-local.toml.bak`），重启平台后生效 |
| `kbe-local check` 对话失败 | 检查 `base_url`（是否以 `/v1` 结尾）、`api_key` 和 `model`，以及本机能否访问该地址（代理设置） |
| JSON 输出失败 | 模型不能稳定输出 JSON：换用更强的模型；或者使用自定义档案增加重试次数，例如 `profile = "C:/KBE/profile.json"`，文件内容为 `{"name": "maas5", "structured_output": "prompt", "native_tools": false, "json_retries": 5}` |
| 节点一直显示“启动中” / 任务停在“等待执行节点” | catia-mcp 连不上 CATIA：确认 CATIA 已启动并完成 COM 注册；查看 `logs\kbe-local.log`（或 `start-local.bat` 窗口）中 `[catia-mcp]` 开头的日志 |
| 测试一直不结束 | CATIA 中弹出了对话框（宏中有 MsgBox，或 CATIA 自身的提示）：在 CATIA 中关闭对话框。C#/VB.NET 程序运行超过 600 秒会被自动终止；宏在 600 秒后被判定失败，但需要手动关闭对话框，CATIA 才能恢复 |
| 宏中的中文变成乱码 | 宏文件编码与 CATIA 不匹配：在 `[platform]` 中设置 `macro_encoding`（`ansi` / `utf-8-sig` / `utf-16`），见 M0 清单 |
| 端口 8080 被占用 | 修改 `[platform] port` |
| 页面空白 / 提示找不到前端 | 前端没有构建：在 `platform\web` 下运行 `npm install`、`npm run build`，或在 `[platform]` 中用 `web_dist` 指定构建产物所在目录 |
| C# 任务停在“检查/编译” | 本机没有找到编译器：运行 `kbe-bridge doctor` 查看 |

数据位置：数据库和发布的工具在项目文件夹的 `data`；生成的宏和程序、测试日志、测试模型在 `work`；日志在 `logs`。删除 `data` 和 `work` 即可从头开始。

以前安装在 `%USERPROFILE%\KBE` 的环境：运行一次 `install-local.bat`，再把旧的 `kbe-local.toml` 中改过的设置抄到项目文件夹的 `kbe-local.toml`；要保留数据，把 `%USERPROFILE%\KBE\data` 复制到项目文件夹的 `data`（或在 `kbe-local.toml` 中把 `data_dir` 指向旧目录）。

### 2.4 启用向量检索与重排（可选）

本机有 NVIDIA 显卡时，可以启用 BGE-M3 向量检索和 bge-reranker 重排：安装 `pipeline/embed`，准备模型，然后在 `kbe-local.toml` 的 `[rag]` 中设置 `embed_service = "start"`。步骤见 [RAG.md](RAG.md) 第 4 节。不启用时，平台使用 jieba BM25 + 中英文领域词表 + 大模型查询扩展。

### 2.5 多人使用（局域网，本机继续用 start-local.bat）

本地版默认只监听 `127.0.0.1`，而且不需要登录（本机用户就是管理员），所以别的电脑访问 `http://本机IP:8080` 不通。要让同事登录使用：

1. 用记事本打开 `kbe-local.toml`，在 `[platform]` 下加一行（或把已有的改成）：
   ```toml
   multi_user = true
   ```
2. 重新运行 `start-local.bat`。平台改为监听所有网卡，并开启注册 / 登录：
   - 第一次启动时，窗口里会要求为本机账号（Windows 用户名，窗口中会显示）设置登录密码，输入两次；之后启动不再询问；
   - 窗口里会打印同事访问的地址，例如 `http://10.1.2.3:8080`。
3. **Windows 防火墙放行端口**（只需一次）：第一次启动时如果弹出“Windows 安全中心警报”，勾选“专用网络”和“域网络”后点“允许访问”。没有弹出、同事仍访问不了时，用**管理员身份**打开命令提示符运行：
   ```bat
   netsh advfirewall firewall add rule name="KBE 8080" dir=in action=allow protocol=TCP localport=8080
   ```
   端口改过的，把 8080 换成 `[platform] port` 的值。
4. 你在本机浏览器用 Windows 用户名和刚设置的密码登录（是管理员）。同事打开 `http://本机IP:8080` 自行注册，默认是普通用户；你在“管理 → 用户管理”中把需要开发工具的人改成“开发人员”，也可以直接在那里新建账号。

注意：

- **本机的 CATIA 只给你自己用。** 平台在每个人自己的电脑上运行测试和工具（同事的任务不会占用你的 CATIA）。同事要测试或运行工具，需要在自己电脑上装 KBE Bridge：
  1. 你在“执行节点 → 程序发布”中，先给 **catia-mcp 包** 点“打包并发布”，再给 **KBE Bridge 安装包** 点“打包并发布”（每个几分钟，页面显示日志）。打包用本机的 Python，需要能访问 PyPI；
  2. 同事在“执行节点”页点“下载安装包”，解压到要安装的文件夹，双击其中的 `install.cmd`。

  只看任务、提交需求、用知识库不需要 Bridge。
- 多人模式下不能从浏览器上传包，只能用上面的“打包并发布”，或命令 `venv\Scripts\kbe-admin --local-config kbe-local.toml release mcp|bridge 包.zip`。其他 `kbe-admin` 命令同样加 `--local-config kbe-local.toml`（如 `user-list`、`user-password 用户名`）。
- 忘记自己的密码：`venv\Scripts\kbe-admin --local-config kbe-local.toml user-password 你的用户名`。
- 你这台电脑关机或关掉 start-local.bat 窗口，大家都用不了。长期多人使用建议部署到服务器（Windows 服务、PostgreSQL、nginx + HTTPS），见 [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md)。
- 改回 `multi_user = false` 即恢复单人免登录。

### 2.6 改用 PostgreSQL + pgvector（可选）

整个平台共用一个数据库（任务、知识库、向量都在里面），不能只把 RAG 单独放到 PostgreSQL。切换步骤：

1. **建库**（用 postgres 超级用户执行；pgvector 扩展需要超级用户创建，平台使用的普通用户没有这个权限）：
   ```sql
   CREATE ROLE kbe LOGIN PASSWORD '你的密码';
   CREATE DATABASE kbe OWNER kbe ENCODING 'UTF8';
   \c kbe
   CREATE EXTENSION vector;
   ```
2. **驱动**：`install-local.ps1` 已经安装 `asyncpg` 和 `pgvector`。如果是以前装的环境，补装：
   在项目文件夹中运行 `venv\Scripts\pip install "shared\server[postgres]" "platform\server" "pipeline\server" "stacks\catia\stack" "stacks\teamcenter\stack"`
3. **配置**：在 `kbe-local.toml` 的 `[platform]` 中填写
   `database_url = "postgresql+asyncpg://kbe:你的密码@127.0.0.1:5432/kbe"`。
   密码中的 `@ : / # %` 等字符要做 URL 编码（例如 `@` 写成 `%40`）。
4. **复制已有数据**（可选）：停止平台后在项目文件夹中运行 `venv\Scripts\kbe-local copy-db`。它会把 `data_dir\kbe.db` 中的全部数据复制到新库（包括知识库、向量、已审核和待审核的知识、任务历史、发布记录、网页设置），保持原来的编号；目标库必须是空的。原 SQLite 文件不会改动，删掉 `database_url` 就能切回去。不复制的话，首次启动会自动建表并写入内置知识，之前导入的资料需要重新导入。
5. 双击 `start-local.bat`。网页“系统”页的数据库一项显示 `postgresql` 即为成功。

说明：
- 向量列是 `vector(embed_dim)`，在首次建表时确定。以后更换维度不同的向量模型，需要清空这一列后重建（`kbe-admin reembed`），并修改列类型。
- 关键词检索（BM25）仍在平台进程内存中，与数据库无关；向量检索在 PostgreSQL 上由 pgvector 计算。片段数量在几万以内时不需要建索引；超过约 10 万时再建 HNSW 索引（见 [RAG.md](RAG.md) 第 6 节）。
- 备份改用 `pg_dump`；`data_dir` 中的发布文件仍需一起备份。

## 3. 切换到正式方案

切换只需要修改配置，**代码不用改**。数据可以迁移，也可以重新开始。

| 项目 | 本地版 | 正式方案 | 怎么切换 |
|---|---|---|---|
| 部署 | `kbe-local`，单机 | `kbe-server`（Windows Server 服务）+ 各设计师电脑上的 `kbe-bridge` | 见 [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md) |
| 数据库 | SQLite（或 PostgreSQL，见 2.6 节） | PostgreSQL + pgvector | `KBE_DATABASE_URL`。本地版数据可以用 `kbe-local copy-db` 复制到新库（目标库必须为空），也可以在正式环境中重新导入资料、重新积累 |
| 大模型 | 任意 OpenAI 兼容接口 | 公司 MaaS | `KBE_LLM_BASE_URL` / `KBE_LLM_MODEL`，档案保持 `maas`；多个模型按角色分配时用 `models.toml`（见 [MODELS.md](MODELS.md)） |
| 工具调用 | 平台模拟 | MaaS 不支持 function calling，**仍由平台模拟** | 不变。将来 MaaS 支持后，把档案的 `native_tools` 改为 `true` |
| guided decoding | 不使用 | MaaS 不支持，不使用 | 不变。将来支持后，把档案的 `structured_output` 改为 `json_schema` 或 `guided_json` |
| 检索 | 关键词检索 + 大模型查询扩展 | 公司 Agent 平台以 MCP 提供 RAG，结果与内置知识库合并 | 配置 `KBE_EXTERNAL_MCP` 和 `KBE_RAG_MCP_SERVER`（见 `platform/deploy/windows/env.example` 中的方案 C） |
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
