# Windows 部署

> **演示阶段**：只在一台 Windows 电脑上运行本地版 `kbe-local`，不需要服务器、数据库服务和反向代理，见 [LOCAL_MODE.md](LOCAL_MODE.md)。
> 本文是多人使用时的部署方式。

## 服务器（Windows Server 2019/2022）

| 组件 | 版本 | 说明 |
|---|---|---|
| Python | 3.11 / 3.12（64 位） | 平台后台 |
| PostgreSQL | 16 + pgvector | 业务数据、向量、工作流状态。pgvector 在 Windows 上需要用 VS Build Tools 执行 `nmake /F Makefile.win` 编译安装 |
| WinSW | 3.x | 把 kbe-server 注册为 Windows 服务 |
| nginx（可选） | — | 以后需要 HTTPS 或统一入口时再加，示例见 `deploy/nginx/kbe.conf`。内网试点可以不用：平台直接提供 HTTP |
| Node.js | 20+ | 只在构建前端时需要 |

步骤：

1. 创建数据库：
   ```sql
   CREATE DATABASE kbe;
   CREATE USER kbe WITH PASSWORD '...';
   GRANT ALL ON DATABASE kbe TO kbe;
   ```
   然后在 kbe 库中由超级用户执行 `CREATE EXTENSION vector;`。
2. 运行 `deploy\windows\install-server.ps1`，按提示编辑 `D:\KBE\server\.env`（模板见 `env.example`）。公司平台提供多种模型时，复制仓库根目录的 `models.example.toml` 为 `D:\KBE\server\models.toml` 填写 API Key（见 [MODELS.md](MODELS.md)）。
3. 把 `WinSW-x64.exe` 复制为 `D:\KBE\server\kbe-server.exe`，再次运行安装脚本完成服务注册。
4. 对外访问方式二选一：
   - **内网 HTTP（试点）**：`kbe-server.xml` 默认 `--host 0.0.0.0 --port 8080`，在防火墙放行 8080。设计师的 Bridge 配置为 `server_url = "ws://服务器IP:8080/ws/bridge"`。注意令牌和代码会在内网中明文传输。
   - **nginx + HTTPS（正式）**：参照 `deploy/nginx/kbe.conf`（必须配置 WebSocket 转发和长超时），平台改为 `--host 127.0.0.1`，Bridge 改用 `wss://`。
5. 导入正式的 API 库：`kbe-admin import-api D:\KBE\data\api_v5r34.json`（见 M0 清单第 3 节）。
6. 导入已有的 KBE 代码和规范：`kbe-admin ingest D:\KBE\corpus\code --kind code`、`kbe-admin ingest D:\KBE\corpus\rules --kind rule`。

备份：PostgreSQL 用 `pg_dump` 定时备份；同时备份 `D:\KBE\data`（发布的工具文件）。

## 设计师电脑

前提：已安装 CATIA V5R34，并已注册为 COM 服务器（`cnext.exe /regserver`）。

**推荐方式（IT 统一分发）**：打包成单个 exe，不需要在用户电脑上安装 Python。

```bat
pip install pyinstaller ..\..\catia-mcp .
pyinstaller --onefile --name kbe-bridge --exclude-module catia_mcp --collect-submodules mcp --collect-submodules pydantic pyinstaller_entry.py
```

exe 中**不包含 catia-mcp 的代码**（`--exclude-module catia_mcp`），只包含 catia-mcp 依赖的库（`pyinstaller_entry.py` 中列出，测试会检查是否齐全）。catia-mcp 由平台以编译包的形式下发，见下一节。Bridge 第一次连接平台时会自动安装已发布的版本；在此之前 catia-mcp 无法启动，节点页显示“无可用版本”。

### catia-mcp 编译包：构建、发布、不停机更新

设计师电脑上只有编译后的 catia-mcp（Nuitka 编译成 `.pyd`），没有源码。新增或修改 catia-mcp 功能的流程：

1. 管理员在 catia-mcp 源码中增加工具（`tools/` 下新建模块，并在 `tools/__init__.py` 中导入），跑 `pytest`。
2. 在一台 Windows 构建机上编译。Python 版本（主.次版本、64 位）必须和打包 kbe-bridge.exe 时用的一致；还需要 Visual Studio Build Tools（C++）：
   ```bat
   pip install nuitka
   python scripts\build_package.py --version 1.4.0
   ```
   生成 `dist\catia-mcp-1.4.0-cp313-win_amd64.zip`，内含编译模块和 `manifest.json`（版本、Python 标记、工具清单、文件校验值）。
3. 在平台“执行节点”页的“catia-mcp 版本”中上传，点“发布”。
4. 在线的 Bridge 会在 CATIA 空闲时（等正在运行的测试或助手调用结束）下载、校验，只重启 catia-mcp 子进程；平台和 Bridge 都不停。新 catia-mcp 启动失败时自动回滚到上一版本，节点页显示失败原因和 catia-mcp 的报错。离线的电脑下次连接时自动更新。
5. 平台读到新工具后，等待这些工具的能力需求自动标为“已发布”，并通知需求人。

说明：
- 编译包仍保留工具的名称、参数说明和文档字符串（它们本来就通过 MCP 公开），实现代码是机器码。反编译机器码非常困难，但不是做不到。
- 只有管理员能上传和发布。Bridge 用自己的令牌下载，并校验 SHA-256 和包内每个文件的校验值。生产环境请使用 `wss://` / HTTPS。
- 包保存在设计师电脑的 `%APPDATA%\KBE\mcp_packages`，保留最近 3 个版本。
- 使用模拟 CATIA（`fake_catia`）或自定义 `mcp_command` 的 Bridge 不接收下发。
- `build_package.py --source-for-testing` 打的是源码包，只用于测试和演示。

**在平台上开发 catia-mcp 工具**：提交语言为“Python（catia-mcp 工具）”的需求（或在能力需求上点“转为 MCP 开发需求”），和其他需求一样经过生成、检查、在执行节点的 CATIA 中测试（Bridge 临时加载新模块，测试后卸载）、管理员评审；发布后模块出现在“能力需求与通知 → AI 生成工具”（仅管理员），在那里构建包。需要：
- 服务器上有 catia-mcp 源码，`.env` 中设置 `KBE_CATIA_MCP_SRC=D:/KBE/src/MCP/catia-mcp`（生成、检查和构建都用它）；
- 执行节点的 Bridge 是本版本或更新（支持 `mcp_dev`）；使用 catia-mcp 编译包的节点，包也要是本版本或更新（支持 `CATIA_MCP_EXTRA_TOOLS`）；
- 编译包：平台所在的 Python 安装 `nuitka`，并安装 Visual Studio Build Tools；平台的 Python 版本必须和 kbe-bridge.exe 一致（否则只能下载生成的代码，按上面的步骤 1～3 在构建机上手工构建）。

配置文件位于 `%APPDATA%\KBE\bridge.toml`（用 `kbe-bridge init-config` 生成），令牌在平台“执行节点”页面创建。开机自启可以放入“启动”文件夹，或者由 IT 通过计划任务配置“用户登录时运行”。

**试点方式**：运行 `deploy\windows\install-bridge.ps1`。

## Teamcenter 执行节点

Teamcenter 程序不在设计师电脑上运行，而是在一台能访问 Teamcenter **测试环境**的电脑上（可以是平台服务器本身）运行一个 Bridge，`stack = "teamcenter"`。所有用户的 Teamcenter 任务都由它执行（如果用户自己有 Teamcenter 节点，优先用自己的）。

1. 安装 **JDK**（版本按 SOA jar 的要求，至少 11），确认 `java -version`、`javac -version`。
2. 编译 teamcenter-mcp：`teamcenter-mcp\build.cmd <SOA libs 目录>`，得到 `dist\teamcenter-mcp.jar`（详见 `teamcenter-mcp/README.md`）。
3. 登录信息只放在这台电脑上（平台和生成的代码里都没有密码）。以节点用户身份设置环境变量：
   - `TC_MCP_HOST`（如 `http://tcserver:7001/tc`）、`TC_MCP_USER`；
   - `TC_MCP_PASSWORD_FILE`：存密码的文本文件，只让节点用户可读；
   - `TC_MCP_TEST_FOLDER_UID`：测试环境中专用文件夹的 UID，生成程序新建的对象放在这里；
   - 可选：`TC_MCP_GROUP` / `TC_MCP_ROLE`、`TC_MCP_ITEM_QUERY` / `TC_MCP_ITEM_QUERY_ENTRY`（中文环境下查询名可能不同）。
4. `bridge.toml`（`kbe-bridge init-config` 生成的模板里有注释）：
   ```toml
   stack = "teamcenter"
   tc_mcp_jar = "D:/KBE/teamcenter-mcp/dist/teamcenter-mcp.jar"
   soa_libs = "D:/Siemens/Teamcenter/soa_client/java/libs"
   java_release = "11"      # 按 SOA jar 要求的 Java 版本
   ```
   没有 Teamcenter 时可以用模拟器演示：`fake_teamcenter = true`（`fake-soa.jar` 与 `teamcenter-mcp.jar` 放在同一目录，`build.cmd` 不带参数即生成）。
5. `kbe-bridge doctor` 检查 java / javac 和 teamcenter-mcp；然后启动 Bridge。平台“执行节点”页应显示技术栈 Teamcenter、`teamcenter-mcp · 9 个工具` 和 `javac · Java 版本`。

说明：teamcenter-mcp 的 `tc_delete_objects` 只能删除经它创建（或由它运行的程序报告 `CREATED`）的对象，测试结束后平台用它清理测试数据。
