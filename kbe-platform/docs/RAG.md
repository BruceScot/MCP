# KBE 平台 RAG（检索增强生成）设计与实施

> 版本：R0（单机 Windows + 本机 NVIDIA 显卡，不依赖公司 AI 资源）
> 本文是后续迭代的基线：每次调整检索方案时，更新第 7 节"迭代记录"，并附上评测结果。

## 1. 目标与原则

平台在生成规格、方案、代码，以及修复代码时，需要从知识库中找到**正确的 CATIA API 用法、函数库、设计规范和历史代码**。RAG 的效果直接决定代码的一次通过率和修复轮数。

设计原则：

1. **自主可控**：所有模型都在本机或内网部署，资料不出内网。当前不依赖公司 MaaS 或 Agent 平台；它们上线后通过配置接入（MCP / OpenAI 兼容接口）。
2. **在平台内置知识库上演进，而不是另建一套系统**：精确 API 查找、按阶段检索、自动沉淀新知识，这些是本项目特有的需求，通用 RAG 产品覆盖不了。
3. **每一层都可以单独开关**：没有向量模型时退化为关键词检索加大模型查询扩展；没有重排模型时退化为融合排序。功能不会因为缺少某个组件而失效。
4. **用评测驱动**：每次修改都用评测集比较前后效果，不凭感觉调参。

## 2. 总体架构

```
                       ┌───────────────────────── 入库（离线 / 后台任务）─────────────────────────┐
  类型库导出 JSON ──────┤ import-api：每个 API 成员一条记录（精确查询、静态检查、检索）              │
  CATIA CHM 帮助 ──────┤ ingest-chm：hh.exe 解包 → 按“对象.成员”切分 → 补全成员说明               │
  历史代码 / 规范 ─────┤ ingest：md/txt/html/docx/pdf/bas/CATScript/cs/vb；按 SHA-256 增量导入      │
  平台运行沉淀 ────────┤ 案例、修复经验（发布时自动写入）                                            │
                       │        ↓ 切分（按类型）→ 分词（jieba，存入 terms 字段）→ 向量化（BGE-M3）       │
                       │        ↓ 离线增强（大模型生成：中文摘要 / 可能的提问 / 关键词 / 用到的 API）   │
                       └──────────────────────────────────────────────────────────────────────────┘
                                                   │
               knowledge_docs / knowledge_chunks（SQLite → PostgreSQL + pgvector）+ api_interfaces / api_members
                                                   │
  ┌──────────────────────────────── 检索（在线）─────────────────────────────────────────────────┐
  │ 查询理解：大模型查询扩展（每个任务一次）+ 中英文领域词表（assets/glossary.json）                  │
  │ 多路召回：① API 名称精确匹配  ② BM25（jieba）  ③ 向量（BGE-M3）  ④ 公司 RAG（MCP，可选）          │
  │ 融合：RRF；查询中写明的 API 名称优先                                                           │
  │ 重排：bge-reranker-v2-m3（或大模型重排）；重排后精确 API 命中仍然排在最前                         │
  │ 组装：按模型档案控制条数和长度，按阶段选择资料类型                                                │
  └──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 资料类型（kind）

| kind | 内容 | 来源 | 切分方式 |
|---|---|---|---|
| `api` | CATIA API 成员，以及 CHM 中的官方说明 | `import-api`、`ingest-chm` | 一个成员一条 |
| `funclib` | KBE 函数库与运行时 | 内置 | 一个函数一条 |
| `rule` | 编码约定、设计规范 | 内置、导入 | 按标题或条款 |
| `doc` | 一般文档、CHM 中的概述页 | 导入 | 按标题和段落 |
| `code` | 历史 KBE 代码 | 导入 | 按过程（Sub/Function） |
| `case` | 成功案例（需求 + 规格 + 代码） | 发布时自动沉淀 | 整条 |
| `errorfix` | 修复经验（错误 → 原因与修复） | 发布时自动沉淀 | 整条 |

### 各阶段的检索策略（`workflow/stages.py`）

| 阶段 | 资料类型 | 查询内容 |
|---|---|---|
| 需求规格 | rule、case、doc | 需求文本 + 扩展关键词 |
| 实现方案 | api（精确 + 检索）、case、code | 规格摘要和功能 + 扩展关键词 + 候选 API |
| 代码生成 | 方案中列出的 api（精确）+ api 检索、case、code | 同上 |
| 自动修复 | 报错中的成员（精确）+ api、errorfix | 错误摘要 + 规格 |

## 3. 关键设计

### 3.1 关键词检索：jieba + 内存 BM25（`kb/textindex.py`）
- 分词：中文用 jieba 的搜索模式，并加入 CATIA 领域词；英文标识符既保留整体，又按驼峰和下划线拆分（`AddNewPointCoord` → `addnewpointcoord`、`add`、`new`、`point`、`coord`）。去掉停用词。
- 每个片段的分词结果存在 `knowledge_chunks.terms` 字段中。BM25 索引在服务进程内存中构建，知识变化后在下次检索时重建。10 万个片段重建大约需要数秒。
- **为什么不用数据库的全文索引**：Windows 上的 PostgreSQL 很难编译中文分词扩展；内存索引在 SQLite 和 PostgreSQL 上行为一致。规模超过约 50 万个片段时，再改用 PostgreSQL `tsvector`：用 `simple` 配置，存储预先分好的词。
- **中英文领域词表**（`assets/glossary.json`）：查询中的中文术语自动补充对应的英文检索词，权重 0.7。这一项不调用模型，结果确定，是中文问题检索英文 API 的第一道桥。词表可以随时扩充。

### 3.2 向量检索：BGE-M3（`kbe-embed` 服务）
- 独立的服务进程，提供 OpenAI 兼容的 `/v1/embeddings` 和 `/v1/rerank` 接口。平台通过 HTTP 调用，**不需要改代码**，以后也可以替换成 TEI、vLLM 或公司提供的服务。
- 模型：`BAAI/bge-m3`，1024 维，支持中英文和代码，最长 8192 token，GPU 上使用 FP16。
- 片段的向量 = 片段原文 + 增强内容（摘要、提问、关键词、API）。
- **模型版本管理**：`system_meta.embedding` 记录生成向量时所用的模型。配置变化时自动全部重建（后台任务）；新增片段缺少向量时自动补全。
- SQLite 上在进程内计算余弦相似度（适合几万个片段）；PostgreSQL 上用 pgvector（建议建 HNSW 索引，见第 6 节）。

### 3.3 重排：bge-reranker-v2-m3
- 对融合后的约 30 个候选逐一计算相关度。
- **查询中明确写出的 API 名称**（如 `AddNewPointCoord`）优先：重排之后，包含该名称的片段仍然排在前面，避免被语义相近的内容挤掉。

### 3.4 离线增强（`kb/enrich.py`）
- 对每个片段调用一次大模型，生成：中文摘要、3 个可能的提问、中英文关键词、用到的 API。其中 API 会到 API 库中核对，只保留真实存在的。
- 增强结果写入 `knowledge_chunks.enrichment`，同时进入 BM25 索引和向量。**这是中文需求检索英文代码和文档时提升最大的一项**。
- 使用平台当前配置的大模型（可以是本地模型），可以中断后继续（只处理尚未增强的片段），控制并发数。
- 建议优先增强 `code` 和 `rule`。`api` 片段数量很大（约 2 万），等 CHM 说明导入后再按需增强。

### 3.5 CHM 帮助导入（`kb/chm.py`）
- 用 Windows 自带的 `hh.exe -decompile` 解包，逐页解析。对象页面中的 `o Func/Sub/Property 成员(...)` 条目按成员切分，生成"CATIA 文档 接口.成员"片段。
- 如果类型库成员没有说明，就用 CHM 中的第一句说明补上，这样平台展示给模型的 API 签名也会带有官方解释。
- 重复导入会替换上一次的结果。

### 3.6 数据库自动升级
新增的可空字段（`terms`、`enrichment`）在启动时自动补上（`db._add_missing_columns`）；旧片段的检索词在启动时补全。**已有数据库可以直接升级，不需要重建。**

## 4. 部署（Windows 单机，NVIDIA 显卡）

### 4.1 安装向量服务

```powershell
# 1. 安装带 CUDA 的 PyTorch（按显卡驱动选择 CUDA 版本，见 pytorch.org；以 CUDA 12.1 为例）
%USERPROFILE%\KBE\venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu121
# 2. 安装向量服务和模型依赖
%USERPROFILE%\KBE\venv\Scripts\pip install -e "kbe-platform\embed[models]"
# 3. 检查 CUDA
%USERPROFILE%\KBE\venv\Scripts\kbe-embed check
```

### 4.2 准备模型（内网环境）
在能联网的电脑上下载以下两个模型目录，然后拷贝到演示机，例如 `D:\models\bge-m3`、`D:\models\bge-reranker-v2-m3`：
- `BAAI/bge-m3`（约 2.3 GB）
- `BAAI/bge-reranker-v2-m3`（约 2.3 GB）

下载方式：`huggingface-cli download BAAI/bge-m3 --local-dir D:\models\bge-m3`。国内网络可以从 ModelScope 下载同名模型。

### 4.3 配置 `kbe-local.toml`

```toml
[rag]
embed_service = "start"                          # kbe-local 启动时自动拉起向量服务，并等待模型加载完成
embed_model = "D:/models/bge-m3"
rerank_model = "D:/models/bge-reranker-v2-m3"
device = "cuda"
embed_port = 8002
```

启动后，"知识库 → 检索管道"面板会显示向量模型和"缺少向量"的数量。首次启动时，平台在后台为已有片段生成向量，期间检索照常可用。

也可以单独运行服务：`kbe-embed serve --embed-model D:/models/bge-m3 --rerank-model D:/models/bge-reranker-v2-m3 --device cuda`，然后把 `[rag]` 改为 `embed_service = "url"` 并填写 `embed_url`。

### 4.4 资源估算

| 项目 | 估算 |
|---|---|
| 显存 | BGE-M3 加重排模型，FP16 约 3～5 GB（8 GB 显卡即可） |
| 内存 | 约 4 GB（服务和模型） |
| 全量向量化 | 10 万个片段：GPU 约 10～20 分钟 |
| 在线检索 | 向量化查询 10～50 ms，重排 30 个候选约 50～100 ms（GPU） |
| 离线增强 | 每个片段一次大模型调用，耗时取决于所用模型 |

### 4.5 导入资料

```powershell
set CFG=--local-config %USERPROFILE%\KBE\kbe-local.toml
kbe-admin %CFG% import-api D:\KBE\api_v5r34.json            # R34 类型库（kbe-admin export-typelib 导出）
kbe-admin %CFG% ingest-chm "C:\Program Files\Dassault Systemes\B34\win_b64\code\bin\V5Automation.chm"
kbe-admin %CFG% ingest D:\KBE\corpus\code --kind code       # 历史代码（.bas .CATScript .cs .vb），增量导入
kbe-admin %CFG% ingest D:\KBE\corpus\rules --kind rule      # 规范（.docx .pdf .md），PDF 需 pip install pypdf
kbe-admin %CFG% enrich --kinds code,rule --limit 200        # 离线增强（先小批量试一下效果）
kbe-admin %CFG% embed                                       # 补全向量
kbe-admin %CFG% rag-status
```

上面的操作也可以在网页"知识库"页面完成：上传文件、导入 CHM、离线增强、补全或重建向量。后台任务会显示进度。

> CHM 文件的位置和名称因安装而异，请在 CATIA 安装目录中搜索 `*.chm`。如果文档结构与解析规则不一致，导入结果中的 `members` 会是 0，需要按实际页面结构调整 `kb/chm.py` 中的 `_MEMBER` 规则（见第 8 节）。

## 5. 评测

### 5.1 检索评测（`eval/rag_eval.py`）

```powershell
python eval\rag_eval.py --server http://127.0.0.1:8080 --cases eval\rag_cases.json --k 5 --out eval\rag_r0.json
python eval\rag_eval.py ... --baseline eval\rag_r0.json      # 修改后与基线对比
```

- 用例格式：`{"id", "query", "kinds", "expect": ["正确结果中应包含的文字"]}`。
- 指标：Recall@1、Recall@3、Recall@k、MRR，以及平均耗时。
- **请尽快把用例扩充到 100～200 条**，用真实的设计师提问，覆盖 API、函数库、规范和历史代码。

### 5.2 当前基线（内置样例知识库，单元测试 `test_rag_eval.py`）

| 配置 | Recall@1 | Recall@3 | Recall@5 | MRR |
|---|---|---|---|---|
| jieba BM25（未加领域词表） | 0.40 | 0.53 | 0.53 | 0.46 |
| jieba BM25 + 中英文领域词表 | 0.67 | 0.80 | **0.87** | 0.75 |
| + BGE-M3 + 重排 + 离线增强 | 待在 GPU 机器上测试 | | | |

剩下没有命中的用例，原因是内置样例的 API 没有说明文字。导入 CHM 帮助和做离线增强之后再测。

### 5.3 端到端评测
用 `eval/run_eval.py` 观察 RAG 调整对一次通过率、修复轮数和 token 消耗的影响。

## 6. 规模扩展与正式部署（R2 以后）

| 项目 | 做法 |
|---|---|
| 数据库 | PostgreSQL 16 + pgvector。建索引：`CREATE INDEX ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);` |
| 关键词 | 片段超过约 50 万时，改用 PostgreSQL `tsvector`（`simple` 配置，存储预先分好的词），替换内存 BM25 |
| 向量服务 | 部署到 GPU 服务器（Linux 申请下来后可以改用 TEI / vLLM，接口不变）；平台改为 `embed_service = "url"` |
| 入库 | 用计划任务定时运行 `kbe-admin ingest`（增量），数据源为 Git 仓库或共享目录 |
| 对外服务 | kb-mcp（`python -m kbe_platform.mcp_servers.kb --transport streamable-http`）供公司 Agent 平台调用 |
| 公司资源上线后 | 增强和查询扩展可以改用 MaaS；公司 RAG 通过 `KBE_RAG_MCP_SERVER` 接入，结果与本地检索合并 |

## 7. 迭代记录

| 版本 | 日期 | 内容 | 评测 |
|---|---|---|---|
| R0 | 2026-12 | jieba BM25、中英文词表、kbe-embed（BGE-M3 / bge-reranker-v2-m3）、离线增强、CHM 导入、docx/pdf 增量导入、后台任务与检索管道面板、检索评测 | 样例库 Recall@5：0.53（BM25）→ 0.87（BM25 + 领域词表） |

## 8. 待办与已知限制

- [ ] **在 GPU 机器上验证** `kbe-embed`：模型加载、FP16、显存占用、吞吐量。这里只用替身模型测试了接口和链路。
- [ ] **CHM 解析规则**：`o Func/Sub/Property` 是按 V5 Automation 帮助的常见格式写的，需要用实际的 CHM 验证。
- [ ] 扩充检索评测集到 100～200 条真实问题，并记录 GPU 配置下的基线。
- [ ] 审核流程：自动沉淀和离线增强的内容先标记为"待审核"，在页面中复核。
- [ ] 使用反馈：利用追踪记录统计被引用并且任务成功的片段，提升其权重。
- [ ] 密级与权限过滤（接入 SSO 之后）。
- [ ] Excel 规范导入、代码仓库定时同步。
- [ ] 内存 BM25 只适用于单进程部署；以后多实例部署时改用数据库全文索引。
