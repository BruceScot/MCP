# 两台服务器的部署步骤

A 只运行向量和重排模型，B 运行其他全部功能。命令都在**管理员 PowerShell** 中执行，路径以 `D:\KBE` 为例。

> 本文的步骤还没有在真实服务器上完整走过一遍，第一次部署时请把遇到的问题记下来。

| 机器 | 运行什么 | 需要的代码 | 对外端口 |
|---|---|---|---|
| A（RTX A2000 12 GB） | 向量服务 kbe-embed：BGE-M3、bge-reranker-v2-m3 | 只需 `pipeline/embed` 和 `platform/deploy/windows/kbe-embed.xml` | 8002，只允许 B 访问 |
| B | 平台后台和网页、流水线、知识库检索、PostgreSQL | 整个仓库（打包 Bridge 和 catia-mcp 也要用） | 8080，内网电脑访问；5432 不对外开放 |
| 设计师电脑 | CATIA、KBE Bridge、catia-mcp | 不需要代码，从 B 的网页下载安装包 | 无，主动连接 B |
| 开发电脑 | 本地版，自己的数据库 | 整个仓库 | 无 |

安装顺序：A → B → 设计师电脑。

## 1. 哪些内容放进公司 git

放进去：

| 内容 | 说明 |
|---|---|
| `platform/`、`shared/`、`pipeline/`、`stacks/`、`docs/` | 全部代码和文档 |
| `.gitignore`、`.github/` | `.gitignore` 必须带上，它挡住下面“不要放”的内容 |
| `AGENTS.md`、`CLAUDE.md`、`README.md` | 开发规则和说明 |
| `install-local.*`、`check-local.bat`、`start-local.bat`、`models.example.toml` | 本地版脚本和模型配置模板 |

不要放：

| 内容 | 原因 |
|---|---|
| `kbe-local.toml`、`models.toml`、`.env` | 含 API Key、数据库密码 |
| `data/`、`work/`、`logs/` | 数据库、上传的资料（含 CATIA 官方 CHM）、运行记录 |
| `venv/`、`models/`、`interop/`、各处的 `node_modules/`、`dist/`、`__pycache__/` | 可以重新安装、下载或生成 |
| 旧的 `kbe-platform/` | 整理前留下的构建结果和缓存 |

## 2. 服务器 A：向量服务

**先装好**：NVIDIA 驱动（`nvidia-smi` 能看到显卡）、Python 3.12（64 位）、[WinSW](https://github.com/winsw/winsw/releases) 的 `WinSW-x64.exe`。代码放在 `D:\KBE\src\MCP`。

1. 安装 PyTorch 和向量服务（CUDA 版本按驱动选择，见 [RAG.md](RAG.md) 4.1）：

   ```powershell
   mkdir D:\KBE\embed, D:\KBE\models, D:\KBE\logs
   python -m venv D:\KBE\venv
   D:\KBE\venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu126
   D:\KBE\venv\Scripts\pip install "D:\KBE\src\MCP\pipeline\embed[models]"
   ```

2. 把 `bge-m3`、`bge-reranker-v2-m3` 两个模型文件夹拷贝到 `D:\KBE\models`（可以直接从现在的电脑拷贝）。

3. 检查显卡，要看到 `GPU test: OK`：

   ```powershell
   D:\KBE\venv\Scripts\kbe-embed check --embed-model D:/KBE/models/bge-m3
   ```

4. 只允许 B 访问 8002 端口（换成 B 的 IP）。向量服务目前**没有访问密码**，这一步不能省；再确认没有其他规则对所有电脑放行 8002 或 Python：

   ```powershell
   New-NetFirewallRule -DisplayName "KBE Embed" -Direction Inbound -Protocol TCP -LocalPort 8002 -RemoteAddress B的IP -Action Allow
   ```

5. 注册为开机自动启动的服务：

   ```powershell
   copy D:\KBE\src\MCP\platform\deploy\windows\kbe-embed.xml D:\KBE\embed\
   copy WinSW-x64.exe D:\KBE\embed\kbe-embed.exe
   D:\KBE\embed\kbe-embed.exe install
   D:\KBE\embed\kbe-embed.exe start
   ```

6. **检查**：在 B 上打开 `http://A的IP:8002/health`，能看到两个模型的名称；换一台其他电脑打开，应当打不开。日志在 `D:\KBE\logs`。

**更新**：`kbe-embed.exe stop` → 更新代码 → 重复第 1 步的最后一条命令 → `kbe-embed.exe start`。只有 `pipeline/embed` 有改动时才需要。

## 3. 服务器 B：平台

**先装好**：Python 3.12（64 位）、Node.js 20 以上、PostgreSQL 和对应版本的 pgvector（建议和现在电脑上一样：18 + 0.8.6）、`WinSW-x64.exe`。安装和打包时要能访问 PyPI 和 npm，或公司内部的镜像。代码放在 `D:\KBE\src\MCP`。

1. 建空数据库。用 `postgres` 用户执行：

   ```sql
   CREATE USER kbe WITH PASSWORD '自己设定的密码';
   CREATE DATABASE kbe OWNER kbe;
   ```

   再连接到 `kbe` 库，仍用 `postgres` 用户执行：

   ```sql
   CREATE EXTENSION vector;
   ```

2. 第一次运行安装脚本。它安装程序、构建网页、生成配置文件，然后停下来等待填写：

   ```powershell
   powershell -ExecutionPolicy Bypass -File D:\KBE\src\MCP\platform\deploy\windows\install-server.ps1
   ```

3. 填写 `D:\KBE\server` 中的配置：

   - `.env`：`KBE_DATABASE_URL` 中的数据库密码；大模型的 `KBE_LLM_BASE_URL`、`KBE_LLM_API_KEY`、`KBE_LLM_MODEL`；连接 A 的几行（替换原来的 `none`）：

     ```ini
     KBE_EMBED_PROVIDER=openai
     KBE_EMBED_BASE_URL=http://A的IP:8002/v1
     KBE_EMBED_MODEL=bge-m3
     KBE_EMBED_DIM=1024
     KBE_RERANK_PROVIDER=openai
     KBE_RERANK_BASE_URL=http://A的IP:8002/v1
     KBE_RERANK_MODEL=bge-reranker-v2-m3
     ```

   - 有多个大模型时改用 `models.toml`（见 [MODELS.md](MODELS.md)）。有这个文件时，`.env` 里的大模型和向量设置不再起作用，A 的地址也要写在 `models.toml` 里。
   - `KBE_API_DB_PATH`：类型库文件还没有时，在行首加 `#`。
   - `kbe-server.xml`：把 `postgresql-x64-16` 改成实际的 PostgreSQL 服务名。

4. 把 `WinSW-x64.exe` 复制为 `D:\KBE\server\kbe-server.exe`，**再运行一次**第 2 步的脚本。它会建表并注册、启动服务。

5. 放行 8080 端口，创建第一个管理员：

   ```powershell
   New-NetFirewallRule -DisplayName "KBE Platform" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
   cd D:\KBE\server
   D:\KBE\venv\Scripts\kbe-admin user-add admin --role admin --display 平台管理员
   ```

6. 打开 `http://B的IP:8080` 登录，依次完成：

   - “知识库”：导入 V5R34 的类型库和 CHM 帮助，上传其他资料。规则、配方、函数说明会自动入库。
   - “知识库 → 检索管道”：向量模型和重排模型都可用，缺少向量的数量降到 0。
   - “执行节点 → 程序发布”：打包并发布 catia-mcp 和 KBE Bridge。

7. **备份**：用“任务计划程序”每天执行，并把结果存到另一台机器。数据库和 `D:\KBE\data` 要在相近的时间备份；`D:\KBE\server` 中的配置单独保管。

   ```powershell
   pg_dump -U kbe -h 127.0.0.1 -Fc -f D:\backup\kbe.dump kbe
   robocopy D:\KBE\data D:\backup\data /MIR
   ```

**更新**：更新 `D:\KBE\src\MCP` 中的代码 → 再运行一次安装脚本。脚本会停止服务、安装、启动服务，不改动 `.env` 和 `kbe-server.xml`。

## 4. 设计师电脑

1. 用**自己的账号**登录 `http://B的IP:8080`，在“执行节点”下载安装包。
2. 解压到非 C 盘的文件夹，例如 `D:\KBE-Bridge`，双击 `install.cmd`。
3. 用普通权限启动 CATIA，“执行节点”页应显示这台电脑在线。

以后 Bridge 和 catia-mcp 由平台自动更新。连不上时的排查方法见 [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md)。

## 5. 开发电脑

取公司 git 的代码后双击 `install-local.bat`，见 [LOCAL_MODE.md](LOCAL_MODE.md)。每个人用自己的本地数据库，不连接 B 的数据库。要用 A 测试检索时，在 A 的防火墙规则里加上这台电脑的 IP，并在 `kbe-local.toml` 的 `[rag]` 中设置 `embed_service = "url"` 和 `embed_url`。

## 6. Teamcenter 节点（需要时）

放在一台能访问 Teamcenter 测试环境的电脑上，可以就是 B。步骤见 [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md) 的“Teamcenter 执行节点”。
