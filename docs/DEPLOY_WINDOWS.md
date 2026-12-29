# Windows 部署

> 向量服务单独放一台服务器（A 显卡 + B 平台）时，按 [DEPLOY_SERVERS.md](DEPLOY_SERVERS.md) 一步步安装。

> **演示阶段**：只在一台 Windows 电脑上运行本地版 `kbe-local`，不需要服务器、数据库服务和反向代理，见 [LOCAL_MODE.md](LOCAL_MODE.md)。
> 本文是多人使用时的部署方式。

## 服务器（Windows Server 2019/2022）

| 组件 | 版本 | 说明 |
|---|---|---|
| Python | 3.11 / 3.12（64 位） | 平台后台 |
| PostgreSQL | 16 + pgvector | 业务数据、向量、工作流状态。pgvector 在 Windows 上需要用 VS Build Tools 执行 `nmake /F Makefile.win` 编译安装 |
| WinSW | 3.x | 把 kbe-server 注册为 Windows 服务 |
| nginx（可选） | — | 以后需要 HTTPS 或统一入口时再加，示例见 `platform/deploy/nginx/kbe.conf`。内网试点可以不用：平台直接提供 HTTP |
| Node.js | 20+ | 只在构建前端时需要 |

步骤：

1. 创建数据库：
   ```sql
   CREATE USER kbe WITH PASSWORD '...';
   CREATE DATABASE kbe OWNER kbe;   -- PostgreSQL 15 起，只有库的所有者能在其中建表
   ```
   然后在 kbe 库中由超级用户执行 `CREATE EXTENSION vector;`。
2. 运行 `deploy\windows\install-server.ps1`，按提示编辑 `D:\KBE\server\.env`（模板见 `env.example`）。公司平台提供多种模型时，复制仓库根目录的 `models.example.toml` 为 `D:\KBE\server\models.toml` 填写 API Key（见 [MODELS.md](MODELS.md)）。
3. 把 `WinSW-x64.exe` 复制为 `D:\KBE\server\kbe-server.exe`，再次运行安装脚本完成服务注册。
4. 对外访问方式二选一：
   - **内网 HTTP（试点）**：`kbe-server.xml` 默认 `--host 0.0.0.0 --port 8080`，在防火墙放行 8080。设计师的 Bridge 配置为 `server_url = "ws://服务器IP:8080/ws/bridge"`。注意令牌和代码会在内网中明文传输。
   - **nginx + HTTPS（正式）**：参照 `platform/deploy/nginx/kbe.conf`（必须配置 WebSocket 转发和长超时），平台改为 `--host 127.0.0.1`，Bridge 改用 `wss://`。
5. 创建第一个管理员（会提示输入两次密码）：`kbe-admin user-add admin --role admin --display 平台管理员`。其他人在登录页自行注册，管理员在“用户”页开通角色，见下文“账号、角色和权限”。
6. 导入正式的 API 库：`kbe-admin import-api D:\KBE\data\api_v5r34.json`（见 M0 清单第 3 节）。
7. 导入已有的 KBE 代码和规范：`kbe-admin ingest D:\KBE\corpus\code --kind code`、`kbe-admin ingest D:\KBE\corpus\rules --kind rule`。

备份：PostgreSQL 用 `pg_dump` 定时备份；同时备份 `D:\KBE\data`（发布的工具文件）。

## 账号、角色和权限

服务器版（`KBE_AUTH_MODE=password`，默认）要先登录才能使用，支持多人同时在线。登录状态保存在浏览器的 Cookie 中，7 天内有操作就一直有效。单机版 `kbe-local` 不需要登录（本机用户就是管理员）。

| 角色 | 能做什么 | 不能做什么 |
|---|---|---|
| 管理员 | 全部功能：知识库和知识审核、提示词、用户管理、系统设置；查看和修改代码、**人工评审**（评审通过并发布 / 驳回、跳过评审）；下载工具的源代码和程序、导出任务 | — |
| 开发人员 | 提交需求、确认规格、选型、查看测试设计和测试结果、在自己的 CATIA 中运行某一版程序、过程讨论、设计助手、能力需求；在工具库中运行工具 | **看不到代码**（接口不返回代码、测试宏和模型调用明细，讨论中的代码块显示为“代码只有管理员可见”）、知识库、人工评审、修改代码、下载源代码和程序、导出任务、管理功能 |
| 普通用户 | 在工具库中运行已发布的工具；安装自己电脑上的 KBE Bridge | 开发功能、知识库 |

角色和功能的对应关系集中在 `platform/server/src/kbe_platform/permissions.py` 的一张表里，每个功能权限一行（如 `kb.manage` 管理知识库）。新增角色、调整角色能做什么，只改这张表；新角色还要在 `auth.py` 的 `ROLES` 中加名称。

- **程序不下发到用户电脑**：C# / VB.NET 工具在服务器上编译（服务器自带的 .NET Framework 编译器，无需安装），用户电脑上的 KBE Bridge 只收到编译好的程序并在内存中运行，工作目录中没有源码和 `KbeTool.exe`。需要更新 Bridge 和 catia-mcp（“执行节点 → 程序发布”重新打包发布）后才生效；旧版本节点仍在本机编译。设置项 `KBE_DOTNET_COMPILER`（`auto` / `node` / csc.exe 路径），见 `env.example`。
- **用户管理**（管理 → 用户管理，仅管理员）：新建用户（用户名、显示名称、角色、初始密码），编辑用户名、显示名称、角色和状态，修改密码，删除用户。用户也可以在登录页自行注册，注册后是普通用户。
  - 至少要保留一个可用的管理员；管理员不能停用或删除自己。
  - **删除**：只能删除没有工作记录的用户（需求、任务、审批、工具发布、能力需求、提示词版本等），它的登录、电脑（Bridge 令牌）和通知一起删除。有记录的用户删除会丢失作者信息，页面会提示改为停用。
  - 修改密码或停用后，该用户在所有设备上的登录都会退出。
- **密码**：至少 8 位，要同时有字母和数字。同一用户名连续输错 5 次锁定 5 分钟。改密码或被重设密码后，其他设备上的登录会退出。
- **服务器命令**（忘记管理员密码时也用它）：
  ```bat
  kbe-admin user-add 用户名 --role admin|developer|user
  kbe-admin user-password 用户名
  kbe-admin user-role 用户名 developer
  kbe-admin user-list
  ```
  `user-add` 用在已经存在的用户上（例如以前开发模式下自动建的用户）时，会给它设置密码和角色。
- **工具库的“运行”**：程序在用户自己的电脑上编译并运行（经过 KBE Bridge），对话框出现在 CATIA 前面。网页不提供下载，但程序终究要在用户电脑上运行，所以这只是“不提供下载”，不是加密保护。目前只有 C# / VB.NET 工具能在网页上运行；CATScript、VBA、Python 工具由管理员下载后分发。用户运行的是工具的**当前版本**；工具优化后重新发布会成为新的当前版本，管理员可在工具库展开版本记录回退到旧版本。

## 设计师电脑：KBE Bridge

前提：已安装 CATIA V5R34，并已注册为 COM 服务器（`cnext.exe /regserver`）。

**用户不需要安装 Python。** Bridge 用 PyInstaller 打包，自带 Python 运行环境；catia-mcp 由平台以编译包下发，和 Bridge 自带的 Python 配套。只有 Python 语言的 KBE 工具需要另一个带 pywin32 的 Python：打包时加 `-WithPython` 会把嵌入式 Python 和 pywin32 一起放进安装包（`app\python`），Bridge 自动把它交给 catia-mcp（`CATIA_MCP_PYTHON`），用户也不用装。

**用户的安装步骤**（在平台“执行节点 / 我的电脑”页）：

1. 点“下载安装包”，得到 `KBE-Bridge-<版本>.zip`。它是已发布的安装包，里面另外放了这个用户的 `bridge.toml`（新的连接令牌和平台地址；每台电脑各下载一次，不要转发）。
2. **解压到要安装的文件夹**（例如 `D:\KBE-Bridge`，任何有写权限的文件夹，不需要管理员权限）。
3. 双击其中的 `install.cmd`：在桌面创建“KBE Bridge”，询问是否开机自动启动，然后以最小化窗口启动。
4. 启动 CATIA。页面列表中出现这台电脑即可使用。

安装不用 PowerShell，也不从网上下载任何东西：`install.cmd` 是普通的批处理，只写两个启动用的 .cmd 文件（桌面、可选的“启动”文件夹）。Bridge 原地运行，工作目录是安装文件夹下的 `work`（`bridge.toml` 中 `workdir = "work"`，相对路径指配置文件所在的文件夹）。

> 早期版本用一个 .cmd 安装程序（PowerShell 解出 base64 脚本、选文件夹、下载安装包），会被杀毒软件当成病毒拦截，已经去掉。

重装或换令牌：先关闭正在运行的 KBE Bridge 窗口，把新的 zip 解压覆盖到同一文件夹，再运行 `install.cmd`。只需要新令牌时，页面上可以单独下载 `bridge.toml`，放到 `install.cmd` 旁边。

**装不上或连不上时怎么查**：

- `install.cmd` 的窗口里会说明缺什么（没有解压完整、没有 `bridge.toml`）。
- Bridge 的窗口在任务栏中最小化，点开可以看到日志；同样的日志写在安装目录的 `logs\kbe-bridge.log`（每天一个文件，保留 30 天，UTF-8），排查问题时把它发给管理员。窗口和日志统一用 UTF-8，与电脑的代码页无关（启动脚本执行 `chcp 65001`）。正常时依次出现 `connected to ws://…`、`catia-mcp package … installed`、`catia-mcp … tools=…`。
- 也可以在命令提示符中手动运行，看完整的报错：
  ```bat
  cd /d 安装文件夹\KBE-Bridge
  app\kbe-bridge.exe run --config bridge.toml
  ```
- **连不上 CATIA 时运行自检**：在安装文件夹打开命令提示符（不要用管理员身份），运行 `app\kbe-bridge.exe doctor --config bridge.toml`。输出中：
  - `catia.ok` 为 true，并显示 `release`（如 34），说明 Bridge 能连上 CATIA；
  - `process` 显示 Bridge 的权限：`elevated`（是否以管理员身份运行）、`integrity`（完整性级别，正常是 `medium`）、`restricted`（是否被安全软件限制）、`session`。CATIA 只对同一用户、同一会话、同一完整性级别的程序可见。可在 PowerShell 中运行 `whoami /groups | findstr Mandatory` 对照（正常是 Medium Mandatory Level）。
- 安装位置：zip 解压到哪里就装在哪里（建议非 C 盘，例如 `D:\KBE-Bridge`）；工作目录 `work` 和 catia-mcp 包 `mcp_packages` 都在安装文件夹里，不写用户目录。
- 一直出现 `catia-mcp is not installed … waiting for the platform to push a package`：平台还没有发布适用的 catia-mcp 包（先在“程序发布”里打包并发布 catia-mcp 包）。
- 管理员在“执行节点”页底部的**操作记录**里能看到所有用户最近的操作：时间、用户、IP / 计算机名、内容（网页上的修改操作、Bridge 连接和断开、catia-mcp 就绪和退出、每次使用 CATIA 的开始、完成、失败和用时）。页面上的记录保存在平台内存中，最多 2000 条，平台重启后清空；同样的内容也写进服务器日志（本地版是 `logs\kbe-local.log`，记录器 `kbe.activity`），可以长期查。计算机名由 IP 反查 DNS 得到，查不到时只显示 IP。
- 管理员在同一页的“Bridge 令牌（所有用户）”里能看到每个令牌属于谁、最后一次是哪台电脑（计算机名和 IP）用它连接的。每次下载安装包或 `bridge.toml` 都会生成一个新令牌。令牌会自动作废：同一个人在同一台电脑上装了新的 Bridge 并连上平台后，这台电脑之前的令牌作废；下载后 7 天一直没有连接过的令牌自动过期（安装包下载后超过 7 天才安装，需要重新下载）。本地版内置 Bridge 的令牌（名称 local）不会自动作废。也可以手动吊销。**每个人要用自己的账号登录后下载安装包**：用管理员账号下载、拷到别人电脑上的 Bridge 会算作管理员的电脑，那个人在“我的电脑”里看不到它，他的任务也用不了这台电脑。
- Bridge 和 CATIA 谁先启动都可以：catia-mcp 每次用到 CATIA 时才去连接，CATIA 关掉重开后会自动重连。但两者**要以相同的权限启动**：一个“以管理员身份运行”、另一个不是时，Bridge 找不到 CATIA。
- 平台自带的 Bridge（本地版 `start-local.bat` 启动的那个）随平台代码一起更新，不需要安装包，也不下发 catia-mcp 包，节点页显示“平台自带的 Bridge”。

**自动更新**：桌面上的“KBE Bridge”通过启动器 `kbe-bridge.cmd` 运行 Bridge（启动器发现同一文件夹里有 `bridge.toml` 时使用它）。服务器发布新版本后，在线的 Bridge 等 CATIA 空闲时下载新版本、校验 SHA-256、解压到 `staged`，然后退出；启动器换上新版本（旧版本保留为 `app.old`）并重新启动。新版本一启动就出错时，启动器自动换回旧版本。文件暂时被杀毒软件占用时，启动器每秒重试一次，最多约 30 秒；仍换不上就继续用旧版本。离线的电脑下次连接时更新。**0.1.6 及更早的 Bridge** 自动更新可能报 `[WinError 5] 拒绝访问 … staged.part -> staged`，这些电脑需要手动重装一次新版本（见 M0_POC 4.2）。不是用启动器运行的 Bridge（Python 安装、开发环境）不会自动更新，节点页会提示“请重新下载安装”。

**打包和发布（管理员，在网页上）**：“执行节点”页顶部的“程序发布”：

- **KBE Bridge 安装包**：填版本号（默认比当前版本加一），按需勾选“含 Python 工具运行环境”（Python 语言的 KBE 工具需要），点“打包并发布”。平台在服务器上运行 `deploy\windows\build-bridge.ps1`（用平台自己的 Python 打包，并把版本号写进 Bridge），完成后立即发布。只能在 Windows 服务器上打包；打包要从 PyPI（勾选 Python 时还有 python.org）下载，服务器需要能访问。
- **catia-mcp 包**：填版本号，选“编译”（服务器装了 Nuitka 和 Visual Studio Build Tools）或“源码包（试用）”，点“打包并发布”。
- 打包几分钟，期间页面显示进度和日志（日志也保存在 `data_dir\builds`）。同一时间只打一个包。失败时看日志，不会发布。
- “KBE Bridge 历史版本”可以把以前的版本重新发布，用于退回。
- 命令行仍可用：在服务器上 `kbe-admin release bridge 安装包.zip`、`kbe-admin release mcp 包.zip`（本地版加 `--local-config kbe-local.toml`）。

两种包都用平台服务器的 Python 打包，Python 版本自然一致。Bridge 按版本号判断是否需要更新，所以每次打包版本号要变大（页面默认已加一）。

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
3. 发布：通常直接在网页“执行节点 → 程序发布”中点“打包并发布”（平台在服务器上完成第 2、3 步）。在别的构建机上打的包，拷到平台服务器后运行 `kbe-admin release mcp D:\KBE\dist\catia-mcp-1.4.0-cp313-win_amd64.zip`。服务器版不能从浏览器上传包（单机版和开发模式仍可上传）。
4. 在线的 Bridge 会在 CATIA 空闲时（等正在运行的测试或助手调用结束）下载、校验，只重启 catia-mcp 子进程；平台和 Bridge 都不停。新 catia-mcp 启动失败时自动回滚到上一版本，节点页显示失败原因和 catia-mcp 的报错。离线的电脑下次连接时自动更新。
5. 平台读到新工具后，等待这些工具的能力需求自动标为“已发布”，并通知需求人。

说明：
- 编译包仍保留工具的名称、参数说明和文档字符串（它们本来就通过 MCP 公开），实现代码是机器码。反编译机器码非常困难，但不是做不到。
- 包只在平台服务器上产生（网页打包或 `kbe-admin release`），不能从浏览器上传。Bridge 用自己的令牌下载，并校验 SHA-256 和包内每个文件的校验值。生产环境请使用 `wss://` / HTTPS。
- 包保存在设计师电脑的 `%APPDATA%\KBE\mcp_packages`，保留最近 3 个版本。
- 使用模拟 CATIA（`fake_catia`）或自定义 `mcp_command` 的 Bridge 不接收下发。
- `build_package.py --source-for-testing` 打的是源码包，只用于测试和演示。

**在平台上开发 catia-mcp 工具**：提交语言为“Python（catia-mcp 工具）”的需求（或在能力需求上点“转为 MCP 开发需求”），和其他需求一样经过生成、检查、在执行节点的 CATIA 中测试（Bridge 临时加载新模块，测试后卸载）、管理员评审；发布后模块出现在“能力需求与通知 → AI 生成工具”（仅管理员），在那里构建包；构建出的包在服务器上用 `kbe-admin release mcp --id 包编号` 发布。需要：
- 服务器上有 catia-mcp 源码，`.env` 中设置 `KBE_CATIA_MCP_SRC=D:/KBE/src/MCP/catia-mcp`（生成、检查和构建都用它）；
- 执行节点的 Bridge 是本版本或更新（支持 `mcp_dev`）；使用 catia-mcp 编译包的节点，包也要是本版本或更新（支持 `CATIA_MCP_EXTRA_TOOLS`）；
- 编译包：平台所在的 Python 安装 `nuitka`，并安装 Visual Studio Build Tools；平台的 Python 版本必须和 kbe-bridge.exe 一致（否则只能下载生成的代码，按上面的步骤 1～3 在构建机上手工构建）。

**开发 / 试点方式**（需要 Python）：运行 `deploy\windows\install-bridge.ps1`，配置文件 `%APPDATA%\KBE\bridge.toml` 用 `kbe-bridge init-config` 生成，令牌在“执行节点”页创建。这种方式不能自动更新。

## 发布与更新：只在服务器上

| 内容 | 怎么发布 | 用户怎么拿到 |
|---|---|---|
| 平台本身（后台、网页） | 在服务器上更新代码、构建网页、重启服务 | 已打开的网页提示“平台已更新，刷新页面”；登录后就是新版本 |
| KBE Bridge | 网页“执行节点 → 程序发布”点“打包并发布”（或 `kbe-admin release bridge 安装包.zip`） | 在线的 Bridge 在 CATIA 空闲时自动更新；新用户在“执行节点”页下载的就是新版本 |
| catia-mcp | 同上（或 `kbe-admin release mcp 包.zip` / `--id`） | 在线的 Bridge 在 CATIA 空闲时自动安装，失败自动回滚 |
| 提示词 | 管理员在网页“提示词”页发布 | 立即用于所有新的模型调用（进行中的任务从下一个阶段开始用），用户不需要任何操作 |

`kbe-admin` 和平台服务是两个进程：发布时写入数据库并把“发布序号”加 1，平台每 5 秒检查一次，发现变化就推送给在线的 Bridge，并重新读取提示词。`kbe-admin release-list` 列出已登记和已发布的包。

## 提示词

管理员在“提示词”页查看和修改流水线各阶段的提示词模板（`prompts/*.md`）：

- **草稿**：修改后先“保存草稿”，不影响流水线；可以和当前生效版本、内置版本对比。
- **发布**：写一句修改说明后发布，成为新版本，立即生效。花括号不配对时不能发布（正文中的 `{` `}` 要写成 `{{` `}}`）；删掉了内置模板中的变量（如 `{spec}`）时会提醒，因为这些信息就不会再交给模型。
- **版本**：每次发布都保留，可以对比、恢复任意一版，或“恢复内置版本”。两个管理员同时改同一个模板时，后发布的会被拒绝，要刷新后在新版本上改。
- **语言专用版本**：选一种语言建立专用版本（如 `csharp/generate.md`），只有这种语言的任务使用它。
- 优先级：网页发布的版本 > `KBE_PROMPT_DIR` 中的文件 > 内置文件。

## Teamcenter 执行节点

Teamcenter 程序不在设计师电脑上运行，而是在一台能访问 Teamcenter **测试环境**的电脑上（可以是平台服务器本身）运行一个 Bridge，`stack = "teamcenter"`。所有用户的 Teamcenter 任务都由它执行（如果用户自己有 Teamcenter 节点，优先用自己的）。

1. 安装 **JDK**（版本按 SOA jar 的要求，至少 11），确认 `java -version`、`javac -version`。
2. 编译 teamcenter-mcp：`stacks\teamcenter\mcp\build.cmd <SOA libs 目录>`，得到 `dist\teamcenter-mcp.jar`（详见 `stacks/teamcenter/mcp/README.md`）。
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
