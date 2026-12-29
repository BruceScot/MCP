# CATIA 知识库构建手册（从零开始）

本手册说明怎样为平台的 CATIA 技术栈建立 RAG 知识库：去哪里取资料（含官方下载地址）、按什么顺序导入、怎样检查效果。导入命令的细节和日常维护见 [KB_GUIDE.md](KB_GUIDE.md)，检索原理见 [RAG.md](RAG.md)。

适用：CATIA V5R34（即 **V5-6R2024**）。其他版本把下文的 `B34` / `R2024` 换成对应版本即可。

---

## 0. 总体顺序

| 步骤 | 内容 | 收益 | 必做 |
|---|---|---|---|
| 1 | 准备环境、测一次基线 | 能判断后面每一步是否有效 | 是 |
| 2 | 下载官方资料 | 资料来源 | 是 |
| 3 | 导出 R34 类型库，替换 API 表 | **最大**：静态检查和代码生成都依赖它 | 是 |
| 4 | 导入 Automation 帮助（V5Automation.chm） | API 有了中文需求能匹配到的说明 | 是 |
| 5 | 导入企业规范、历史代码、案例 | 生成的代码符合公司习惯 | 是 |
| 6 | （可选）导入官方用户手册的部分章节 | 补充业务概念 | 否 |
| 7 | 术语表、离线增强、向量 | 中文叫法 ↔ API 名对上 | 推荐 |
| 8 | 再测一次评测，记录数字 | 验证 | 是 |

### 0.1 哪些自动有，哪些要导入

| 知识 | 新知识库里怎么来 |
|---|---|
| CATIA KBE 规则、配方、代码约定、KBE 函数说明 | **自动**：随代码库，启动时同步。不要再手工上传一份，否则内容会重复 |
| API 类型库、`V5Automation.chm` | **必须导入**（第 3、4 步） |
| 企业规范、历史代码、案例、修复经验 | 自己的资料，挑选后导入（第 5 步） |
| 教材、CAA 示例、用户手册 | 只作为“文档”，少量导入。**不批量整理成配方**：只有多步、在 CATIA 中测试通过的做法才做成配方 |

原则：**少而准**。官方用户手册有上万页，全部导入只会增加噪声，见第 6 步。

---

## 1. 准备环境

1. 平台（本地版 `kbe-local` 或服务器版）已能启动，网页“知识库”页面可以打开。
2. 在项目文件夹打开命令行，设置命令行参数（本地版；服务器版去掉 `%CFG%`）：
   ```bat
   venv\Scripts\activate
   set CFG=--local-config kbe-local.toml
   ```
3. 建一个固定的资料目录，以后修改后重新运行同一条命令即可增量更新：
   ```text
   D:\KBE\corpus\
     official\      官方资料（类型库导出、CHM、选取的用户手册章节）
     rules\         企业设计规范、编码规范
     code\          历史 KBE 代码（.bas .cls .CATScript .catvbs .vbs .cs .vb）
     cases\         手工整理的案例（.md）
     fixes\         修复经验（.md）
   ```
4. 测基线（导入前先记录，后面对比用）：
   ```bat
   python eval\rag_eval.py --server http://127.0.0.1:8080 --out D:\KBE\eval_before.json
   ```

---

## 2. 官方资料与下载地址

> 达索的下载和文档门户**需要登录**，账号要关联公司的 CATIA 许可证（由公司的许可证管理员或 CATIA 代理商开通）。下面的地址经公开检索确认存在，但登录后的页面结构可能变化，请以现场看到的为准。

| 资料 | 获取方式 | 用途 |
|---|---|---|
| **CATIA 安装介质和文档包** | 达索软件下载平台：<https://www.3ds.com/support/download>。在 V5-6R2024 下有单独的文档包（名称类似 `V5-6R2024.DOC_...`，约 1 GB 以上），与 CATIA 本体、许可证服务器分开下载 | 安装本地帮助（用户手册 HTML） |
| **官方用户手册（在线）** | 达索文档中心：<https://www.3ds.com/support/documentation/user-guides>，选 “V5 Products”；开发者文档在 <https://www.3ds.com/support/documentation/> | 查阅、选取章节导入 |
| **安装指南（CATIA V5 + CAA API）** | <https://www.3ds.com/support/documentation/resource-library/installation-catia-v5-and-caa-api> | 安装文档包、确认安装目录 |
| **Program Directory（版本说明、软硬件要求）** | <https://media.3ds.com/support/progdir/> | 确认 R2024 各 SP 的变化 |
| **许可证产品说明（LPS）** | <https://www.3ds.com/assets/Terms/LicensedProgramSpecifications/V5%20PLM/V5-6R2024.pdf> | 确认公司有哪些产品（工作台） |
| **Automation 帮助 `V5Automation.chm`** | **不需要下载**，随 CATIA 安装：`C:\Program Files\Dassault Systemes\B34\win_b64\code\bin\V5Automation.chm`。CATIA 中也可从“帮助 → Infrastructure → Automation Documentation Home Page”打开 | 第 4 步导入 |
| **类型库（.tlb）** | **不需要下载**，随 CATIA 安装，`win_b64\code\bin\*.tlb`，由 `kbe-admin export-typelib` 读取 | 第 3 步导出 |

不要使用的来源：网上流传的“破解版”“合集”下载站、来源不明的文档镜像。它们的内容版本不明，也有版权问题。第三方论坛、博客的代码片段可以参考，但**不要作为 `rule` 或 `api` 导入**。

---

## 3. 导出 R34 类型库，替换 API 表（最重要）

内置 API 表只是 75 个接口的样例。不替换时，静态检查只能把 API 问题当警告，生成的代码也容易用错成员。

在**装有 CATIA V5R34 的 Windows 电脑**上执行（不需要启动 CATIA）：

```bat
kbe-admin export-typelib --catia "C:\Program Files\Dassault Systemes\B34\win_b64" --out D:\KBE\corpus\official\api_v5r34.json
kbe-admin %CFG% import-api D:\KBE\corpus\official\api_v5r34.json
```

- 这是**整体替换**，不是追加。
- 平台正在运行时，导入改在网页上做：“知识库 → 文件”中“API 类型库”一行点“替换”，选这个 JSON。用命令行导入后要重启平台，运行中的平台不会读到新表。
- 两者不能同时导入：CHM 正在导入时替换类型库会提示“知识库文件夹正在同步”，等同步完成再试。CHM 导入中断（报错、关闭平台）后，下一次同步会从头重新导入。导入进度（已导入 / 总页数）显示在“立即同步”旁边；在 CHM 一行点“替换”总是重新导入，即使文件没变。
- 先导入 CHM、后导入类型库也可以：放在知识库文件夹里的 CHM 会在下一次同步时自动重新导入，用来补全新 API 表的说明。
- 安装目录不是默认位置时，找到含 `code\bin` 的 `win_b64` 目录填进去。
- 检查：网页“知识库”中搜索 `AddNewPointCoord`、`HybridShapeFactory`，应能看到 API 片段。

---

## 4. 导入 Automation 帮助（V5Automation.chm）

类型库只有名称和签名，没有说明文字。CHM 给每个成员补上说明，中文需求更容易匹配到正确的 API。

```bat
kbe-admin %CFG% ingest-chm "C:\Program Files\Dassault Systemes\B34\win_b64\code\bin\V5Automation.chm"
```

也可以直接把 CHM 放进知识库文件夹（或在网页“知识库 → 文件”中上传）：平台识别出这是自动化帮助后按 API 说明导入。普通的 CHM 手册（企业规范、培训资料）按文档入库，每一页成为一节。

- 找不到文件时，在安装目录中搜索 `*.chm`。有些安装方式没有带这个文件，可以从同版本的其他电脑复制。
- 平台在 Windows 上用 `hh.exe -decompile` 解压，失败时改用 7-Zip（装在默认位置即可）；也可以先手工解压，再把解压出的文件夹传给 `ingest-chm`。
- 重新导入会替换上一次的 CHM 内容。
- **检查输出中的 `members`**：为 0 说明 CHM 的页面结构和解析规则不一致，需要按实际页面调整 `pipeline/server/src/kbe_pipeline/kb/chm.py` 中的 `_MEMBER` 规则。这一项尚未用真实的 R34 CHM 验证（见 [RAG.md](RAG.md) 第 8 节）。

---

## 5. 导入企业资料

这一步决定生成的代码是否“像公司的人写的”。分类和写法要求详见 [KB_GUIDE.md](KB_GUIDE.md) 第 2 节，这里只列命令：

```bat
kbe-admin %CFG% ingest D:\KBE\corpus\rules --kind rule
kbe-admin %CFG% ingest D:\KBE\corpus\code  --kind code
kbe-admin %CFG% ingest D:\KBE\corpus\cases --kind case
kbe-admin %CFG% ingest D:\KBE\corpus\fixes --kind errorfix
```

要点：

- `rule` 的权威度最高，Prompt 中标注为“必须遵守”。**只放现行、确认过的规范**，草稿放 `doc`。
- 代码语言由扩展名决定：`.bas` / `.cls` 是 VBA，`.CATScript` / `.catvbs` / `.vbs` 是 CATScript，`.cs` 是 C#，`.vb` 是 VB.NET。
- 只导入能运行、写法值得模仿的代码。
- PDF 需要 `pip install pypdf`；扫描版 PDF 没有文字，导入后是空的。Excel 不支持，先另存为 Markdown 表格或 .docx。
- `.md` 案例导入后，在“知识库”页面设置语言，否则得不到语言加权。

---

## 6. （可选）导入官方用户手册的部分章节

官方用户手册（文档包安装后是 HTML，或在线版）讲的是交互操作，对写代码的帮助有限，篇幅却很大。只在需要补充业务概念时，**挑选与 KBE 需求相关的工作台**导入，例如：

- Part Design、Generative Shape Design（零件、曲面、几何集）
- Assembly Design（装配、约束）
- Knowledgeware（参数、公式、规则）
- Infrastructure（文档、选择、属性）

做法：把选中的章节（`.htm` / `.html`）复制到 `D:\KBE\corpus\official\userguide\<工作台>\`，然后：

```bat
kbe-admin %CFG% ingest D:\KBE\corpus\official\userguide --kind doc
```

- 导入的类型用 `doc`（权威度 1），**不要用 `rule` 或 `api`**。
- 导入前后各跑一次评测（第 8 步）。如果 API 组的指标下降，说明用户手册的内容在干扰 API 检索，应停用这部分资料。
- 英文手册对中文需求的帮助取决于术语表和向量检索，见第 7 步。
- 文档包安装后的 HTML 目录结构、页面编码尚未在现场确认，导入后先在“知识库”中检查片段内容是否正常（有无乱码、导航栏文字）。

---

## 7. 术语表、离线增强、向量

1. **术语表**（“知识库 → 术语表”）：把公司内部叫法和 CATIA 英文名对上，例如 焊点 → spot weld、几何集 → HybridBody、草图 → Sketch。也可以先运行离线增强，再在“候选术语”中采纳。**修改后运行一次“重新分词”。**
2. **离线增强**（推荐用于代码和规范）：大模型为每个片段生成中文摘要、可能的提问和用到的 API。先小批量试：
   ```bat
   kbe-admin %CFG% enrich --kinds code,rule --limit 50
   ```
3. **向量**（启用了 kbe-embed、有 GPU 时）：配置见 [RAG.md](RAG.md) 第 4 节，然后：
   ```bat
   kbe-admin %CFG% embed
   kbe-admin %CFG% rag-status
   ```

---

## 8. 验证并记录

```bat
python eval\rag_eval.py --server http://127.0.0.1:8080 --baseline D:\KBE\eval_before.json
```

1. 把 R@1、R@5、MRR 和各分组的数字记到 [RAG.md](RAG.md) 第 7 节。对着评测用例补的资料或术语，提升要注明“偏乐观”。
2. 用几条真实需求的说法在“知识库”页面检索，看前 5 条是否是想要的资料。
3. 积累一批已完成的任务后，从任务中挖掘用例，以真实用例为准：
   ```bat
   python eval\mine_cases.py %CFG% --out eval\rag_cases_trace.json
   python eval\rag_eval.py --server http://127.0.0.1:8080 --cases eval\rag_cases_trace.json
   ```

---

## 9. 检查清单

- [ ] 达索账号可以登录下载平台，能看到 V5-6R2024 的文档包
- [ ] 基线评测已保存
- [ ] R34 类型库已导出并替换（搜索 `HybridShapeFactory` 能找到）
- [ ] `V5Automation.chm` 已导入，`members` 不为 0
- [ ] 企业规范（`rule`）只包含现行版本
- [ ] 历史代码、案例已导入，案例已设置语言
- [ ] 术语表已补充公司内部叫法，并已“重新分词”
- [ ] 导入后评测已运行，数字已记入 RAG.md 第 7 节

## 10. 待现场确认

- [ ] 达索下载平台中 V5-6R2024 文档包的准确名称、大小，以及公司账号是否有下载权限。
- [ ] R34 的 `V5Automation.chm` 是否在 `win_b64\code\bin` 下；`kb/chm.py` 的解析规则是否适用（`members` 是否为 0）。
- [ ] 文档包安装后用户手册 HTML 的目录结构和编码，导入后是否有导航栏噪声。
- [ ] 导入用户手册章节对评测指标的影响（可能下降）。
