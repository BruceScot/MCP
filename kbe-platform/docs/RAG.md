# KBE 平台 RAG（检索增强生成）设计与实施

> 版本：R1（单机 Windows + 本机 NVIDIA 显卡，不依赖公司 AI 资源）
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
  平台运行沉淀 ────────┤ 案例、修复经验（发布时自动写入，状态“待审核”，管理员采纳后才参与检索）        │
  录制宏 / 教材 ───────┤ 操作配方：大模型整理成与语言无关的调用链（待审核，C# / Python 程序参考）     │
                       │        ↓ 切分（按类型；代码附带文件、模块声明和调用关系）→ 分词（jieba + API 名反向中文标注）│
                       │        ↓ 向量化（BGE-M3 稠密向量；可选稀疏向量）                                 │
                       │        ↓ 离线增强（大模型生成：中文摘要 / 可能的提问 / 关键词 / 用到的 API）   │
                       └──────────────────────────────────────────────────────────────────────────┘
                                                   │
               knowledge_docs / knowledge_chunks（SQLite → PostgreSQL + pgvector）+ api_interfaces / api_members
                                                   │
  ┌──────────────────────────────── 检索（在线）─────────────────────────────────────────────────┐
  │ 查询理解：大模型查询扩展（每个任务一次）+ 中英文领域词表（assets/glossary.json）                  │
  │ 多路召回：① API 名称精确匹配  ② BM25（jieba）  ③ 稠密向量  ④ 稀疏向量（可选）  ⑤ 公司 RAG（MCP，可选）│
  │ 融合：RRF × 片段先验（文档权威度 × 使用反馈）× 语言权重；查询中写明的 API 名称优先                  │
  │ 合并：同一个“接口.成员”的多条 API 片段合并成一张 API 卡片                                         │
  │ 重排：bge-reranker-v2-m3（或大模型重排）；重排后精确 API 命中仍然排在最前                         │
  │ 组装：按模型档案控制条数和长度，按阶段选择资料类型；每条资料标注来源（【规范｜必须遵守】等）        │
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
| `recipe` | 操作配方：完成一项 CATIA 操作的调用链（对象.成员 → 得到什么）和要点，与语言无关 | 设计助手“录制宏 → 配方”；知识库勾选文档“整理成配方”；C# / Python 工具发布时自动整理（均为待审核） | 整条 |

### 各阶段的检索策略（`workflow/stages.py`）

| 阶段 | 资料类型 | 查询内容 |
|---|---|---|
| 需求规格 | rule、case、doc | 需求文本 + 扩展关键词 |
| 选型 | api（精确 + 检索）、rule、case、code；C# / Python 另取 recipe | 规格摘要和功能 + 扩展关键词 + 候选 API |
| 技术方案 | api（选型列出的函数 + 精确 + 检索）、case、code；C# / Python 另取 recipe | 同上 |
| 代码生成 | 方案中列出的 api（精确）+ api 检索、case、code | 同上 |
| 自动修复 | 按失败类型选择（见 3.12） | 按失败类型选择 |

所有检索都带上任务的目标语言（CATScript / VBA / C# / VB.NET），见 3.8。按一个任务串起来的完整链路、各类型在 Prompt 中的顺序，见 [KB_PRINCIPLES.md](KB_PRINCIPLES.md) 第 7、8 节。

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
- **向量服务不可用时自动降级**（`kb/service.py: _vectors / _sparse_weights`）：
  - 检索只用关键词（BM25），不报错。检索时的向量请求最多等 10 秒。
  - 新入库的资料照常保存，只是先不带向量。
  - 失败后 60 秒内不再请求向量服务，避免每次检索都等超时；60 秒后自动重试，成功即恢复。
  - 知识库页面顶部显示黄色提示和失败原因（`/api/kb/rag` 的 `degraded`）。服务恢复后点“补全向量”（或“补全稀疏向量”）补上缺的向量。
  - 稀疏向量同样处理。
  - 重排失败本来就会退回融合后的顺序。

### 3.3 重排：bge-reranker-v2-m3
- 对融合后的约 30 个候选逐一计算相关度。
- **查询中明确写出的 API 名称**（如 `AddNewPointCoord`）优先：重排之后，包含该名称的片段仍然排在前面，避免被语义相近的内容挤掉。

### 3.4 离线增强（`kb/enrich.py`）
- 对每个片段调用一次大模型，生成：中文摘要、3 个可能的提问、中英文关键词、用到的 API。其中 API 会到 API 库中核对，只保留真实存在的。
- 增强结果写入 `knowledge_chunks.enrichment`，同时进入 BM25 索引和向量。**这是中文需求检索英文代码和文档时提升最大的一项**。
- 使用平台当前配置的大模型（可以是本地模型），可以中断后继续（只处理尚未增强的片段），控制并发数。
- 建议优先增强 `code` 和 `rule`。`api` 片段数量很大（约 2 万），等 CHM 说明导入后再按需增强。

### 3.5 CHM 帮助导入（`kb/chm.py`）
- 用 Windows 自带的 `hh.exe -decompile` 解包，逐页解析，按成员切分，生成"CATIA 文档 接口.成员"片段。
- 成员的两种写法都能识别：
  - V5Automation.chm（2026-12-07 用现场真实页面验证）：每个成员是一个 `<dt class='dtmethod'>`，名称在 `objname` 中，参数和返回类型由 `activateLink('类型',…)` 脚本写出（解析时还原成类型名）；页面标题形如 `CATGSMIDLItf HybridShapeBlend (Object)`。
  - 旧格式：文本 `o Func/Sub/Property 成员(...)`。
- 页面上的接口不在类型库中时，用页面自己声明的对象名（`getCurrentObjectName`）。
- 如果类型库成员没有说明，就用 CHM 中的第一句说明补上，这样平台展示给模型的 API 签名也会带有官方解释。
- 重复导入会替换上一次的结果。

### 3.6 数据库自动升级
新增的可空字段（`terms`、`enrichment`）在启动时自动补上（`db._add_missing_columns`）；旧片段的检索词在启动时补全。**已有数据库可以直接升级，不需要重建。**

### 3.7 自动沉淀知识的审核（R1）

任务发布时，平台把成功案例和修复经验写入知识库，**状态为“待审核”，不参与检索**。侧边栏“知识审核”显示待审核数量；管理员（`KBE_ADMIN_USERS` 或 admin 角色）在该页面：

- 查看全文、来源任务（可跳转），以及**已在使用的相似知识**（用于发现重复）；
- **采纳**（可先修改标题和内容），文档权威度变为“已审核”，立即参与检索；
- **驳回**，文档保留但不参与检索，可在“已驳回”中重新采纳。

审核记录（谁、何时、意见、是否修改过）保存在文档的 `review` 字段。

### 3.8 按任务语言加权（R1）

文档有 `language` 字段（catscript / vba / csharp / vbnet / tcjava / pyauto，空 = 不区分；操作配方不区分语言）。自动沉淀的案例和修复经验、导入的代码文件（按扩展名）会自动设置语言，也可以在知识库表格中修改。检索时：

| 资料语言与任务语言的关系 | 权重 |
|---|---|
| 相同，或资料不区分语言 | 1.0 |
| CATScript 与 VBA（写法接近） | 0.85 |
| 其他 | 0.5 |

采用降权而不是过滤：没有同语言案例时，其他语言的案例仍可作为参考。评测中“语言”组的 Recall@1 从 0.50 提升到 1.00。

### 3.9 权威度与使用反馈（R1）

每个片段的融合分数乘以一个**先验系数** = 权威度系数 × 使用反馈系数。

| 权威度 | 默认适用 | 系数 |
|---|---|---|
| 3 官方规范 | `rule` | 1.2 |
| 2 已审核 / 已发布 | `api`、`funclib`、管理员采纳的自动沉淀知识 | 1.1 |
| 1 一般资料 | 手工添加、导入的资料 | 1.0 |
| 0 自动沉淀（未审核） | — | 0.9 |

权威度可以在知识库表格中逐个文档修改。

**使用反馈**：任务结束时（完成 / 需人工 / 失败），平台根据追踪记录找出该任务检索到的片段，记录在片段的 `stats`（used / ok / fail）中。反馈系数 = 0.9 + 0.2 × 平滑成功率，范围在 0.9 到 1.1 之间。一个任务先“需人工”、后来完成时，会把它的那一票从失败改为成功。被引用 4 次以上且成功率不超过 35% 的片段会出现在“知识审核 → 需复核”中。

### 3.10 API 卡片合并与代码上下文（R1）

- **API 卡片**：同一个“接口.成员”可能有类型库签名、CHM 说明等多个片段。检索结果中把它们合并成一条（`Hit.merged` 记录被合并的片段），不再互相挤占名额。
- **代码上下文**：代码按过程切分（VBA / CATScript / VB.NET 的 Sub、Function，以及 C# 方法）。每个片段附带“所在文件、模块声明（Option / Dim / Const / using / class）、调用了哪些过程、被哪些过程调用”。

### 3.11 术语表维护、API 反向标注与稀疏向量（R1）

- **术语表可编辑**：“知识库 → 术语表…”中可以添加术语、停用内置术语。自定义部分保存在数据库（`system_meta.glossary`），优先于 `assets/glossary.json`。修改后，新入库的资料立即生效；已有资料需要点击“重新分词”（后台任务 `retokenize`）。
- **候选术语挖掘**：统计离线增强结果（中文摘要、关键词 ↔ 用到的 API）和 API 中文说明（说明 ↔ 接口 / 成员名）中的共现，计算关联度，列出候选，由管理员采纳。整个过程不调用大模型。
- **API 名反向标注**：类型库导出的成员没有中文说明。分词时用术语表反向给 API 片段加上中文词（如 `AddNewPointCoord` → 新建 / 创建 / 点 / 坐标），只写入检索词，不改变正文。仅此一项，样例库的 API 组 Recall@5 就从 0.60 提升到 0.70。
- **稀疏向量（可选）**：BGE-M3 同时输出词级权重，可以作为第三路召回，对专有名词更敏感。设置 `[rag] sparse = true`；kbe-embed 需要安装 `pip install -e kbe-platform/embed[sparse]`（FlagEmbedding），启动时会以 `--sparse` 参数运行。之后在知识库页面点击“补全稀疏向量”。这一项**尚未在 GPU 上验证效果**，先保持关闭，用评测比较后再决定是否启用。

### 3.12 修复阶段按失败类型检索（R1，`workflow/context.py: repair_queries`）

| 失败类型 | API 查询 | 修复经验查询 | 额外 |
|---|---|---|---|
| 静态检查 / 编译 | 报错中的成员（精确）+ 报错文字 | 错误类型 + 报错 | — |
| CATIA 运行 | 失败步骤 + 报错 + 提到的 API | “运行错误” + 报错 | — |
| 自动验证（断言） | 规格 + 断言 | “验证失败” + 断言 | 检索相同功能的案例 |
| 人工评审 | 规格 + 评审意见 | 评审意见 | — |

### 3.12.1 操作配方（R3，`kb/recipes.py`，Prompt `recipe.md`）

CHM 和类型库只告诉模型“有哪些成员”，不告诉它“做一件事要按什么顺序调用哪些成员”；教材和概述页以前只在需求规格阶段检索得到。配方把这部分知识整理成调用链，只给 Automation 程序（C# `csharp`、Python `pyauto`）用：

- **来源**（都由大模型 `recipe` 用途整理，状态“待审核”，在“知识审核”中采纳后才参与检索）：
  - 设计助手“录制宏 → 配方”：设计师在 CATIA 中录制一遍操作，选入或粘贴宏文件，可写操作说明。去掉界面残留和固定对象名。宏文件按 BOM 判断 UTF-8 / UTF-16，否则按 GBK 读取（`/api/kb/recipes/from-macro`）。
  - 知识库“全部条目”勾选文档类条目（教材、手册章节），点“整理成配方”，每条最多生成一份（管理员，`/api/kb/recipes/from-docs`）。没有调用链的章节不生成。
    勾选“自动采纳”（适合 Dassault 官方示例等可靠资料）时，配方调用链中用到的成员（`.` 后面的名称）都能在原资料中逐字找到，就直接采纳（审核记录写“自动采纳”）；有原资料中没有的成员时，说明模型补了 API，仍留在“知识审核”，返回结果列出这些成员。这只核对名称，不核对参数顺序和用法。
  - “全部条目”可以按标题搜索（空格分隔多个词，都要包含），例如搜 `CAAKii` 列出 DMU 运动机构的官方示例。
  - C# / Python 工具发布时：已在 CATIA 中测试通过的代码整理成配方，标题注明“已发布工具”。
- **批量整理**：“资料与配方”筛选可选“示例宏”（片段含 `CATMain` 的文档）、“已做配方”“未做配方”；“选择当前筛选的全部”可一次选中全部筛选结果。超过 10 份时在后台作业中整理（`/api/kb/recipes/from-docs/job`，作业类型 `recipe`，进度显示在表格上方和“检索管道”中）。由某文档整理出的配方 `source` 为 `doc:<id>`，文档标题后显示“已做配方”；整理时默认跳过已做过的文档，勾选“重做”才重新整理。
- **去重**：两份配方调用链中的成员集合 Jaccard ≥ 0.8（成员少于 2 个时按调用链文本相似度）视为重复。新配方与已有配方重复时记 `meta.duplicate_of`，不自动采纳；“配方去重”按组列出，建议保留已采纳、CATIA 中验证过、引用多、较早的一条（`/api/kb/recipes/duplicates`）。
- **批量删除**：“全部条目”勾选后“删除所选”（管理员，`/api/kb/docs/delete`，API 条目除外）。
- **模型**：整理配方（`recipe`）和总结修复经验（`learn_fix`）默认路由到高端模型，没有配置时由推理模型承担。
- **检索**：C# / Python 任务的选型、方案、生成在检索案例时另取最多 `rag_recipe_k` 条（默认 5，`KBE_RAG_RECIPE_K` / 本地版 `rag_recipe_k`）配方放在案例前面；修复时按失败的 API 查询也取配方。标签 `【操作配方｜调用链参考】`。其他语言不检索配方。
- **引用记录**：任务各阶段检索到的知识（所有类型，公司 RAG 的结果除外）记在 `context.knowledge_used`（类型、标题、用于哪些阶段；旧任务的 `recipes_used` 仍能显示），任务页“命中的知识”按类型优先级分组列出，点击打开原文。引用次数（`knowledge_docs.ref_count`，可空列）是检索到它的任务数：同一任务多次检索只算一次。知识库“全部条目”显示“引用”列，可按“引用次数最多”排序。
- 配方不改变 `kb.search`，检索评测前后数字相同（见第 7 节 R3）。配方是否真的减少了试错，要用现场任务对比（见第 8 节）。

### 3.13 Prompt 中的资料标注、公司 RAG 合并（R1）

- 资料按“规范 → 函数库 → API → 修复经验 → 操作配方 → 案例 → 代码 → 文档”的顺序排列，每条前面有标签，例如 `【规范｜必须遵守】`、`【案例｜C#｜已审核】`、`【企业知识库｜参考】`，让模型知道哪些必须遵守、哪些只是参考。
- 公司 RAG（MCP）的结果：启用重排模型时，与本地结果一起交给重排模型统一排序；没有重排模型时，两边的分数不可比，公司 RAG 固定占约 40% 的名额，一方不足时由另一方补齐。

## 4. 部署（Windows 单机，NVIDIA 显卡）

### 4.1 安装向量服务

```powershell
# 1. 安装带 CUDA 的 PyTorch（按显卡驱动选择 CUDA 版本，见 pytorch.org；以 CUDA 12.1 为例）
venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu121
# 2. 安装向量服务和模型依赖
venv\Scripts\pip install -e "kbe-platform\embed[models]"
# 3. 检查 CUDA
venv\Scripts\kbe-embed check
```

**Python 版本**：建议 3.12 或 3.13。刚发布的 Python 版本（例如 3.15）上，PyTorch / transformers 的支持可能还不成熟，现场在 3.15 上遇到过 torch 在工作线程里崩溃（见 4.4.1）。

**Pascal 显卡（Quadro P4000、GTX 10xx 等，计算能力 6.x）**：PyTorch 的 CUDA 12.8 及以后的版本（包括 CUDA 13）已经不带 Pascal 的 GPU 代码，装了能 import，但一用显卡就报 “no kernel image is available”。这类显卡要装 **CUDA 12.6 版本、且低于 2.15** 的 PyTorch（2.15 起不再发布 CUDA 12.6 版本）：

```powershell
venv\Scripts\pip install "torch<2.15" --index-url https://download.pytorch.org/whl/cu126
```

`nvidia-smi` 显示的 “CUDA Version”（例如 13.0）是驱动最高支持的版本，驱动向下兼容，可以运行 CUDA 12.6 版本的 PyTorch，不用降级驱动。

`kbe-embed check` 会列出显卡的计算能力（P4000 为 `sm_61`），并在显卡上实际跑一次运算，看到 `GPU test: OK` 才算装好。计算能力低于 7.0 的显卡做 FP16 运算很慢，kbe-embed 会自动改用 FP32（两个模型约占 5 GB 显存，8 GB 显卡够用）。

### 4.2 准备模型（内网环境）
在能联网的电脑上下载以下两个模型目录，然后拷贝到演示机。建议放在项目文件夹的 `models` 子文件夹（已在 `.gitignore` 中，不会被提交），例如项目文件夹是 `G:\work\MCP` 时：
- `BAAI/bge-m3`（约 2.3 GB）→ `G:\work\MCP\models\bge-m3`
- `BAAI/bge-reranker-v2-m3`（约 2.3 GB）→ `G:\work\MCP\models\bge-reranker-v2-m3`

下载方式（`pip install -U huggingface_hub` 之后）：

```powershell
hf download BAAI/bge-m3 --local-dir G:\work\MCP\models\bge-m3 --exclude "onnx/*" "imgs/*"
hf download BAAI/bge-reranker-v2-m3 --local-dir G:\work\MCP\models\bge-reranker-v2-m3
```

旧版 huggingface_hub 用 `huggingface-cli download`，参数相同。`onnx`、`imgs` 两个目录本平台用不到，可以不下载。国内网络可以从 ModelScope 下载同名模型。

下载后，模型目录里应该有 `config.json`、`tokenizer.json` 和权重文件（`model.safetensors` 或 `pytorch_model.bin`）。

### 4.3 配置 `kbe-local.toml`

```toml
[rag]
embed_service = "start"                          # kbe-local 启动时自动拉起向量服务，并等待模型加载完成
embed_model = "G:/work/MCP/models/bge-m3"      # 路径用 / 或 \\，不要用单个 \
rerank_model = "G:/work/MCP/models/bge-reranker-v2-m3"
device = "cuda"
embed_port = 8002
sparse = false                                   # true：同时启用 BGE-M3 稀疏向量（见 3.11）
```

启动后，"知识库 → 检索管道"面板会显示向量模型和"缺少向量"的数量。首次启动时，平台在后台为已有片段生成向量，期间检索照常可用。

也可以单独运行服务：`kbe-embed serve --embed-model G:/work/MCP/models/bge-m3 --rerank-model G:/work/MCP/models/bge-reranker-v2-m3 --device cuda`，然后把 `[rag]` 改为 `embed_service = "url"` 并填写 `embed_url`。

### 4.4 资源估算

| 项目 | 估算 |
|---|---|
| 显存 | BGE-M3 加重排模型，FP16 约 3～5 GB（8 GB 显卡即可）；Pascal 显卡用 FP32，约 5～6 GB |
| 内存 | 约 4 GB（服务和模型） |
| 全量向量化 | 10 万个片段：GPU 约 10～20 分钟 |
| 在线检索 | 向量化查询 10～50 ms，重排 30 个候选约 50～100 ms（GPU） |
| 离线增强 | 每个片段一次大模型调用，耗时取决于所用模型 |

### 4.4.1 向量服务崩溃时

- 平台不受影响：检索自动退回关键词（加大模型查询扩展），重排服务连不上时保留融合后的顺序，任务阶段不会因此失败。“检索管道”面板显示哪一项不可用。
- 本地版命令行会提示“向量服务已退出：退出码 …”。退出码 `0xC0000005`、`0xC0000409` 表示原生代码（PyTorch / CUDA）崩溃，通常是 PyTorch 与显卡或 Python 版本不匹配。
- 原因看 `logs\kbe-embed.log`：开头一行列出 Python、torch、transformers、sentence-transformers、CUDA 版本，显卡型号、计算能力，以及这个 torch 带了哪些显卡的代码（`built for …`，Pascal 显卡要包含 `sm_61` 或 `sm_60`）；原生崩溃时日志末尾有 “Fatal Python error” 和当时的调用栈。
- 先单独运行 `kbe-embed check`；再单独运行 `kbe-embed serve …`（参数见 4.3），用 `curl` 或浏览器打开 `http://127.0.0.1:8002/health`，确认能否稳定处理请求。
- 现场遇到过（P4000，Python 3.15，torch 2.14.1+cu126）：torch 在**工作线程**里做前向计算时 access violation，同样的计算在主线程里正常；transformers 用多线程加载权重时也这样崩溃，kbe-embed 默认设置 `HF_DEACTIVATE_ASYNC_LOAD=1` 关掉它（环境变量里已有设置时以环境变量为准）。因此 `kbe-embed serve` 让全部模型计算都在主线程执行，HTTP 服务在单独线程里运行（`MainThreadRunner`）。
- `kbe-embed check --embed-model <模型目录>` 会分别在主线程和工作线程里向量化一批文本，用来确认一台机器有没有这个问题。

### 4.5 导入资料

完整步骤和官方资料下载地址见 [CATIA_KB_BUILD.md](CATIA_KB_BUILD.md)。

```powershell
# 在项目文件夹中运行（venv\Scripts\activate 之后）
set CFG=--local-config kbe-local.toml
kbe-admin %CFG% import-api D:\KBE\api_v5r34.json            # R34 类型库（kbe-admin export-typelib 导出）
kbe-admin %CFG% ingest-chm "C:\Program Files\Dassault Systemes\B34\win_b64\code\bin\V5Automation.chm"
kbe-admin %CFG% ingest D:\KBE\corpus\code --kind code       # 历史代码（.bas .CATScript .cs .vb），增量导入
kbe-admin %CFG% ingest D:\KBE\corpus\rules --kind rule      # 规范（.docx .pdf .md），PDF 需 pip install pypdf
kbe-admin %CFG% enrich --kinds code,rule --limit 200        # 离线增强（先小批量试一下效果）
kbe-admin %CFG% embed                                       # 补全向量
kbe-admin %CFG% rag-status
```

上面的操作也可以在网页"知识库"页面完成：上传文件、导入 CHM、离线增强、补全或重建向量。后台任务会显示进度。

知识库页面分为四个标签：

- **文件**：按来源文件列出知识库的内容（`kb/files.py`，接口 `/api/kb/files`）。来源分四类：
  - 上传或 `ingest` 导入的文件：一个文件对应一条知识；
  - CHM 帮助：最近一次导入的全部页面算作一个文件；
  - API 类型库：只能用新的导出文件替换，不能删除；
  - 内置资料：可以停用，不能删除。

  每个文件可以查看切分后的片段、启用或停用、替换、下载原文件（仅上传和导入的文件）、删除（可多选）。
  - 替换上传的文件时，保留原来的类型、技术栈、权威度和启用状态；新文件名与原文件不同时，旧文件的知识和服务器上保存的副本一并删除。
  - 新文件名与知识库中另一个文件相同时，拒绝替换。
  - 删除 CHM 帮助需要管理员。
  - 手工添加的文本和从任务中沉淀的经验不属于任何文件。
- **全部条目**：每一条知识，包括它属于哪个文件；可以改技术栈、语言、权威度。
- **检索测试**：检索测试和 API 查询。
- **检索管道**：索引、向量、重排和离线增强的状态和后台任务。

> CHM 文件的位置和名称因安装而异，请在 CATIA 安装目录中搜索 `*.chm`。如果文档结构与解析规则不一致，导入结果中的 `members` 会是 0，需要按实际页面结构调整 `kb/chm.py` 中的解析规则（`_DT` / `_MEMBER`，见第 8 节）。

## 5. 评测

### 5.1 检索评测（`eval/rag_eval.py`）

```powershell
python eval\rag_eval.py --server http://127.0.0.1:8080 --cases eval\rag_cases.json --k 5 --out eval\rag_r0.json
python eval\rag_eval.py ... --baseline eval\rag_r0.json      # 修改后与基线对比
```

- 用例格式：`{"id", "query", "kinds", "language"（可选）, "expect": ["正确结果中应包含的文字"]}`。
- 指标：Recall@1、Recall@3、Recall@k、MRR、平均耗时，以及按 id 前缀分组（api / lib / rule / lang / trace）的结果。
- 当前 134 条：API 100、函数库 16、规范 10、按语言检索案例 8（需要 `--fixtures eval/rag_fixtures.json`，只能用于测试库）。
- **从实际任务中挖掘用例**：`python eval/mine_cases.py --local-config <kbe-local.toml> --out eval/rag_cases_trace.json`。对每个已完成的任务，以需求文本为查询，以最终代码实际用到的 API 为期望结果。检查后合并进评测集。目前的用例是根据样例 API 编写的，**有了真实任务后应以挖掘出的用例为主**。

### 5.2 当前基线（内置样例知识库，134 条用例，单元测试 `test_rag_eval.py`）

| 配置 | R@1 | R@3 | R@5 | MRR | API 组 R@5 | 语言组 R@1 |
|---|---|---|---|---|---|---|
| R0 代码（BM25 + 领域词表） | 0.38 | 0.60 | 0.70 | 0.50 | 0.60 | 0.50 |
| + API 名反向中文标注 + 语言加权 | 0.49 | 0.71 | 0.78 | 0.60 | 0.70 | 1.00 |
| + 领域词表补充 32 个通用词（R1 当前） | **0.61** | **0.82** | **0.90** | **0.72** | 0.86 | 1.00 |
| + BGE-M3 + 重排 + 离线增强 + CHM | 待在 GPU 机器上测试 | | | | | |

说明：
- 补充的 32 个词（如 当前 / 激活 → active，获取 → get）是通用的 CATIA 词汇，但它们是对着评测中未命中的用例补充的，第三行的提升**偏乐观**。判断真实效果要用从实际任务中挖掘的用例。
- 用替身向量（`hash`）测试时，各项指标反而下降，因为替身向量只用于验证链路，不代表语义。真实效果需要用 BGE-M3 测试。
- 还有 14 条 API 用例没有命中，主要原因是查询中的场景词（如“在几何集中……”）抢走了权重，而样例 API 没有说明文字。可以通过离线增强、导入 CHM 帮助或向量检索来改善。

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
| R1 | 2026-12 | 自动沉淀知识需管理员审核；按任务语言加权；权威度与使用反馈；API 卡片合并；代码片段附带上下文；修复阶段按失败类型检索；Prompt 资料标注；公司 RAG 按配额合并；术语表可编辑、候选术语挖掘、API 名反向中文标注；BGE-M3 稀疏向量（可选）；BM25 增量更新；评测集扩充到 134 条，并支持从任务中挖掘用例 | 新评测集（134 条）：R@5 0.70 → 0.90，MRR 0.50 → 0.72；语言组 R@1 0.50 → 1.00（见 5.2，偏乐观的部分已注明） |
| R1.1 | 2026-12 | 术语表补充 半径→radius、干涉→clash/interference、间隙→clearance/gap、重心→gravity（主要为 catia-mcp 工具目录的中英文对照，见 `nodes/catalog.py`） | 134 条：R@1 0.612 → 0.619，MRR 0.719 → 0.723，R@5 0.896 不变 |
| R1.2 | 2026-12 | 术语表补充 移动、平移、转动、属性、材料（设计助手按问题选工具用） | 134 条：前后不变（R@1 0.619，R@5 0.896，MRR 0.723） |
| R2 | 2026-12 | 知识库按技术栈分片：`knowledge_docs.stack`（空 = catia，`common` = 各技术栈通用）；检索、上下文组装、自动沉淀都带技术栈；加入 Teamcenter 样例资料（Kbe Java 运行库、SOA 规则）；`/api/kb/search` 和 `eval/rag_eval.py` 增加 `stack` 参数（评测默认 catia）；评测集增加 4 条 tc-* 用例 | 改动前 134 条：R@1 0.619 / R@3 0.821 / R@5 0.896 / MRR 0.723。加入 TC 资料后若不按技术栈过滤：R@1 0.597、MRR 0.712（API 组 R@1 0.812），说明必须分片。按技术栈过滤后 134 条：0.619 / 0.821 / 0.896 / 0.724（与改动前一致）。加上 4 条 TC 用例共 138 条：0.623 / 0.826 / 0.899 / 0.728，其中 tc 组 R@1 0.75、R@5 1.00——这 4 条是对着自己写的样例资料编写的，**偏乐观** |
| R2.1 | 2026-12 | 向量 / 稀疏向量服务不可用时降级为关键词检索，入库不失败（见 3.2）；正常情况下检索逻辑不变 | 138 条：前后不变（R@1 0.623 / R@3 0.826 / R@5 0.899 / MRR 0.728） |
| R3 | 2026-12 | 新增知识类型 `recipe`（操作配方，见 3.12.1）；C# / Python 任务在选型、方案、生成、修复中另取配方；新语言 `pyauto` 的语言权重归为单独一族 | 138 条：前后不变（R@1 0.623 / R@3 0.826 / R@5 0.899 / MRR 0.728）。评测集里还没有配方用例 |

## 8. 待办与已知限制

- [ ] **P4000 现场：kbe-embed 第一次向量化时进程退出**。日志确认：access violation 发生在工作线程里的 XLM-RoBERTa 前向计算（Python 3.15.0、torch 2.14.1+cu126 带 sm_61、transformers 5.26.0、驱动 582.78）；同一模型在主线程里 CPU 和 CUDA 都正常。已改为模型计算全在主线程，待现场确认不再崩溃。根本原因（Python 3.15 与 torch 的线程问题？）未确认。
- [ ] **在 Quadro P4000（Pascal，sm_61，8 GB）上验证**：CUDA 12.6 版本的 PyTorch 能否运行、FP32 下两个模型的显存占用和全量向量化耗时（上表的耗时按较新的显卡估算，P4000 可能慢数倍）。
- [ ] **在 GPU 机器上验证** `kbe-embed`：模型加载、FP16、显存占用、吞吐量。这里只用替身模型测试了接口和链路。
- [x] **CHM 解析规则**（2026-12-07）：用现场的 3 个真实页面验证（HybridShapeFactory 135 个成员、HybridShapeBlend 35 个、HybridShapeAssemble 34 个，签名和说明正确）。待确认：整本 V5Automation.chm 在现场重新导入后的 `members` 数量，以及检索 `AddNewSpline` 能否命中。
- [ ] **示例宏的识别**：“示例宏”筛选按片段中是否含 `CATMain` 判断。待确认：现场导入的 V5Automation.chm 中 CAA 示例页是否都含有 `CATMain`（有的示例可能只给代码片段），以及会不会把含 `CATMain` 的普通教材页也算进来。
- [ ] **配方条数 5 条的效果**：`rag_recipe_k` 从 2 改为 5 后，Prompt 变长；需要用现场任务看修复轮数和 token 是否合算。
- [ ] 用真实任务挖掘评测用例（`eval/mine_cases.py`），并记录 GPU 配置下的基线。
- [ ] **操作配方的效果**：现场录制 3～5 个常用操作（建点 / 线、几何集、参数、装配约束、测量）整理成配方并采纳，对比同一批 C# 需求在有无配方时的修复轮数；同时检查大模型整理录制宏时是否引入了宏里没有的 API。为评测集补充配方用例。
- [ ] 稀疏向量：在 GPU 上验证 FlagEmbedding 加载和效果，用评测决定是否启用。
- [ ] 离线增强的结果目前不经审核直接生效（结果会按 API 表校验）；如果发现质量问题，再增加审核。
- [ ] 使用反馈只按任务结果计分，没有区分“检索到了但没用上”；数据多了以后可以考虑结合代码中实际用到的 API。
- [ ] 密级与权限过滤（接入 SSO 之后）。
- [ ] Excel 规范导入、代码仓库定时同步。
- [ ] 内存 BM25（R1 起支持增量更新）只适用于单进程部署；以后多实例部署时改用数据库全文索引。
- [ ] **术语表还没有按技术栈分开**：目前 Teamcenter 共用 CATIA 的术语表（加了少量 PLM 词）。导入 Teamcenter 资料、积累用例后再拆分。
- [ ] Teamcenter 知识资料：用现场导出的 `tc_soa_api.json`（`TcSoaInventory`）替换样例；用真实需求建立 Teamcenter 评测集（当前 4 条偏乐观）。
- [ ] 设计助手、catia-mcp 工具需求和智能体里的知识库工具（`kb_tools`）暂时只按 CATIA 检索。
- [ ] **知识库文件夹与 CHM**（2026-12-07）：CHM 用 `hh.exe -decompile` 解压，失败时用 7-Zip。待确认：路径带空格或中文时 hh.exe 是否能解压；企业 CHM 手册的编码（GBK / UTF-8）是否都能正确识别；本地版点击路径时资源管理器能否正常打开并选中文件；资源管理器中复制大文件时，同步会不会读到写了一半的文件（按大小和修改时间判断，下一轮同步会补上）。

