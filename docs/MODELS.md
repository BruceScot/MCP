# 大模型配置：需要哪些模型、怎么配置

公司平台开放后可以提供多种模型。本文说明 KBE 平台的每一步需要什么能力、对应哪一类模型，以及如何用仓库根目录的 `models.toml` 配置（API Key 只写在这个文件里）。

## 1. 结论

| 角色 | 模型类型 | 是否必需 | 用在哪里 | 调用量 |
|---|---|---|---|---|
| `reasoning` | **逻辑推理强的文本模型**（不需要看图） | **必需** | 需求理解与规格、规格讨论与修订、计划、代码生成、自动修复、测试设计、能力判断、设计助手 | 每个任务 10～30 次，Prompt 长（检索资料 + 代码） |
| `general` | **普通模型**（性价比高） | 建议配置 | 检索词扩展（中文需求 → 中英文检索词和 API 名）、知识库离线增强（批量）、大模型重排 | 量大、任务简单 |
| `embedding` | **Embedding 模型**（中英文混合，建议 BGE-M3 同类，1024 维） | 建议配置 | 知识库向量检索，弥补中文需求与英文 API 文档之间的差异 | 导入资料时批量；每次检索 1 次 |
| `rerank` | Rerank 模型 | 可选 | 检索结果重排 | 每次检索 1 次 |
| `vision` | **图片理解模型** | 可选 | 设计助手中 CATIA 截图转成文字描述，交给推理模型判断 | 每张截图 1 次 |
| `premium` | 推理和图片都擅长、成本更高的模型 | 可选 | 推理模型自动修复多轮仍失败后，接手后面的修复 | 少（只在难题上） |

**视频模型不需要**：平台处理的对象是需求文本、代码、CATIA 模型数据（通过 catia-mcp 读成结构化数据）和截图，没有视频输入。

### 选型理由

- 平台的核心价值是“把设计师的中文意图准确地变成能运行的 CATIA 程序并验证”。规格、代码、修复、测试设计都是长上下文的推理和代码任务，**reasoning 的质量直接决定任务成功率**，不要用普通模型代替。
- CATIA 验证靠 catia-mcp 读回的**结构化数据**（坐标、数量、参数值、更新状态），不是看图；所以视觉模型是增强项，不是必需项。截图只在设计助手里有用：设计师问“现在模型是什么样”“为什么红了”时，视觉模型把截图描述成文字，推理模型据此回答。
- 检索词扩展、离线增强这类简单而频繁的调用交给普通模型，可以明显降低成本，对效果影响很小。
- 高端模型只在“推理模型已经修了 N 轮还没过”时使用，花钱花在难题上。
- 公司平台的模型同样只按“只有 `/chat/completions`”使用：**不依赖 function calling、guided decoding**（`profile = "maas"`）。如果某个模型支持，可以在档案里打开，但不是必需。

## 2. 配置方法

**推荐：在网页「系统 → 大模型」中配置**（仅管理员）。页面上每个角色、每个用途都有说明：

- 接口：地址、API Key 和**模型名称**，每个模型一行（Key 只写不显示，留空表示不变；同一地址下新加的模型，Key 留空即沿用该地址已保存的 Key）；
- 模型：四个角色各自选用哪个接口（模型名称来自接口，只显示），以及档案和最大输出 Token，可选角色用开关启用；
- 知识库模型：向量 / 重排各自选用哪个接口（模型名称同样来自接口；修改后需要重启平台）；
- 分工：每个用途（需求理解、代码生成、测试设计、检索词扩展、截图理解……）交给哪个角色；
- 修复升级：第几轮之后的修复改用高端模型。

点“保存并生效”后，配置写入 `models.toml`（带注释，仍可手工编辑），对话模型立即切换；“测试连接”逐个角色测一次。
文件位置：`KBE_MODELS_FILE` 指定的路径；否则使用已有的 `models.toml`；都没有时，源码目录下保存到仓库根目录，安装版保存到数据目录（`data_dir`）。
还没有 `models.toml` 时，页面会以当前使用的单个模型（`kbe-local.toml` / 环境变量）为起点。

也可以手工编辑文件：

1. 复制仓库根目录的 `models.example.toml` 为 `models.toml`（同一目录；已在 `.gitignore` 中，不会提交）。
2. 在 `[providers.xxx]` 中填接口地址（以 `/v1` 结尾）、API Key 和 `model`（这个接口的模型名称）；不同模型写成多个 provider。
3. 在 `[models.reasoning]`（必填）、`[models.general]`、`[models.vision]`、`[models.premium]`、`[embedding]`、`[rerank]` 中填 `provider`；没写 `model` 时用接口的模型名称（旧文件里各角色自己写的 `model` 仍然有效）。不用的角色删掉或注释掉即可。网页打开旧文件时，一个接口被几个模型共用的，会显示成每个模型一行（地址和 Key 相同），保存后写回文件。
4. 启动平台（`kbe-local run` 或 `kbe-server`）。已在运行时：在「系统 → 设置」点 **重新加载模型配置**，对话类模型（四个角色）不用重启即生效；再点 **测试大模型连接**，每个角色各测一次。`[embedding]` / `[rerank]` 的修改需要重启平台。

查找顺序：环境变量 `KBE_MODELS_FILE` → 工作目录下的 `models.toml` → 仓库根目录下的 `models.toml`。服务器部署可在 `.env` 中设置 `KBE_MODELS_FILE=D:/KBE/server/models.toml`。

有这个文件时：

- 它代替 `kbe-local.toml` 的 `[llm]`、`KBE_LLM_*`、以及网页上的大模型连接设置（网页上这几项变成只读，显示各角色）；工作流和检索的其他网页设置照常可改。
- `[embedding]` / `[rerank]` 代替 `KBE_EMBED_*` / `KBE_RERANK_*`（以及本机 kbe-embed）。**更换向量模型后**，平台启动时会发现模型变了，自动在后台重新向量化；`dim` 必须与模型实际维度一致。
- 没有配置的角色自动由 `reasoning` 承担（视觉角色除外：没有就不做截图描述）。
- 文件写错时，启动会报出文件路径和原因；运行中“重新加载”失败则继续使用之前的模型。

### 调整分工（可选）

设计助手和 KBE 程序中的 AI（Kbe.Ask / Kbe.Agent）**固定使用推理模型**，`[routes]` 中写了这些用途也会被忽略；需要看图时（设计助手的截图、Kbe.Look、数模整理的截图）才交给视觉模型。

流水线各阶段**可以改用高端模型**（12-23 设计师允许）。代码生成 `generate` 和修复 `repair` 默认就用高端模型（12-23 设计师选定）；没有配置高端模型时由推理模型承担；高端模型答不出代码时这一次改由推理模型回答。其他阶段默认用推理模型，例如测试设计也改用高端模型：

```toml
[routes]
testspec = "premium"
```

要让生成、修复回到推理模型：`generate = "reasoning"`、`repair = "reasoning"`（修复仍按 `[escalation]` 在多轮失败后升级）。

改了以后，同一做法在设计助手（推理模型）和流水线（高端模型）中的结果可能不同；比较两边时注意这一点。

可调整的用途：
- 流水线：`generate` `repair`（默认 premium），`spec` `spec_chat` `spec_revise` `manual_ops` `approach` `approach_check` `plan` `code_review` `testspec` `investigate` `capability_check` `task_chat`（默认 reasoning）；
- 知识库管理：`recipe` `model_knowledge` `learn_fix`（默认 premium）；
- 检索辅助：`expand` `enrich` `rerank`（默认 general）；
- 看图：`vision`（默认 vision）。

选了没有配置的角色时，由推理模型承担。网页“系统 → 大模型 → 4. 分工”中可以逐项选择。

修复升级：第几轮之后的修复改用高端模型。

点“保存并生效”后，配置写入 `models.toml`（带注释，仍可手工编辑），对话模型立即切换；“测试连接”逐个角色测一次。
文件位置：`KBE_MODELS_FILE` 指定的路径；否则使用已有的 `models.toml`；都没有时，源码目录下保存到仓库根目录，安装版保存到数据目录（`data_dir`）。
还没有 `models.toml` 时，页面会以当前使用的单个模型（`kbe-local.toml` / 环境变量）为起点。

也可以手工编辑文件：

1. 复制仓库根目录的 `models.example.toml` 为 `models.toml`（同一目录；已在 `.gitignore` 中，不会提交）。
2. 在 `[providers.xxx]` 中填接口地址（以 `/v1` 结尾）、API Key 和 `model`（这个接口的模型名称）；不同模型写成多个 provider。
3. 在 `[models.reasoning]`（必填）、`[models.general]`、`[models.vision]`、`[models.premium]`、`[embedding]`、`[rerank]` 中填 `provider`；没写 `model` 时用接口的模型名称（旧文件里各角色自己写的 `model` 仍然有效）。不用的角色删掉或注释掉即可。网页打开旧文件时，一个接口被几个模型共用的，会显示成每个模型一行（地址和 Key 相同），保存后写回文件。
4. 启动平台（`kbe-local run` 或 `kbe-server`）。已在运行时：在「系统 → 设置」点 **重新加载模型配置**，对话类模型（四个角色）不用重启即生效；再点 **测试大模型连接**，每个角色各测一次。`[embedding]` / `[rerank]` 的修改需要重启平台。

查找顺序：环境变量 `KBE_MODELS_FILE` → 工作目录下的 `models.toml` → 仓库根目录下的 `models.toml`。服务器部署可在 `.env` 中设置 `KBE_MODELS_FILE=D:/KBE/server/models.toml`。

有这个文件时：

- 它代替 `kbe-local.toml` 的 `[llm]`、`KBE_LLM_*`、以及网页上的大模型连接设置（网页上这几项变成只读，显示各角色）；工作流和检索的其他网页设置照常可改。
- `[embedding]` / `[rerank]` 代替 `KBE_EMBED_*` / `KBE_RERANK_*`（以及本机 kbe-embed）。**更换向量模型后**，平台启动时会发现模型变了，自动在后台重新向量化；`dim` 必须与模型实际维度一致。
- 没有配置的角色自动由 `reasoning` 承担（视觉角色除外：没有就不做截图描述）。
- 文件写错时，启动会报出文件路径和原因；运行中“重新加载”失败则继续使用之前的模型。

### 调整分工（可选）

`[routes]` 可以把某个用途改给另一个角色，例如测试设计也用高端模型：

```toml
[routes]
testspec = "premium"
```

用途名：`spec` `spec_revise` `spec_chat` `manual_ops` `plan` `generate` `repair` `code_review` `recipe` `testspec` `capability_check` `assistant` `task_chat` `requirement_draft`（默认 reasoning），`expand` `enrich` `rerank`（默认 general），`vision`（默认 vision）。

修复升级：`[escalation] repair_after_rounds = 2` 表示第 3 轮起的修复用 premium（自动修复和测试设计修正都不限次数，修复后仍出现同样的错误时停下）。“追踪”页中每次调用都记录了实际使用的模型名，升级时还有一条 `escalation` 记录。

## 3. 安全

- API Key 只写在 `models.toml`；页面和接口只显示“已设置 / 未设置”，不会返回 Key。
- 文件是明文，放在只有管理员能读的目录；不要提交到 Git（已忽略），也不要发到聊天工具里。

## 4. 待验证（本环境无法验证）

- 公司平台各模型的接口是否完全兼容 OpenAI 格式：`/chat/completions`、`/embeddings`、`/rerank`（Jina / Cohere 格式），以及图片输入格式（`image_url` + `data:image/png;base64,...`）。
- `native_tools`：可选，`true` = 这个模型的接口支持 OpenAI `tools`（function calling），设计助手、过程讨论等需要调用工具的对话改用原生工具调用；不写时按档案（`maas` 由平台在提示词中模拟）。只影响工具调用，流水线各阶段的结构化输出不变。网页“系统 → 大模型”中每个角色后的“原生工具调用”复选框就是它。打开前先确认接口确实返回 `tool_calls`（请求带 `tools`，回答的 `finish_reason` 为 `tool_calls`）。
- `max_output_tokens`：可选，不写时平台不设上限（请求中不带 `max_tokens`，由模型服务决定，网页上显示“不限”）。个别服务不带 `max_tokens` 时默认值很小；回复被截断时再写一个足够大的数。思考型模型的思考也计入上限。
- Embedding 模型的维度和中英文混合检索效果：接入后用 `pipeline/eval/rag_eval.py` 跑一次检索评测，记录到 [RAG.md](RAG.md) 第 7 节。
- 本次实现只用替身模型（fake）验证了路由、升级、截图描述和页面；真实公司模型未验证。
