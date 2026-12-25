# 项目材料整理：AI Agent 项目调研与适配方案

- 调研日期：2026-12-24
- 调研对象：使用 AI 处理长文本、生成需求或计划、抽取实体关系与风险信号、保留来源证据的 GitHub 项目。
- 选择口径：优先高星、源码和提示词可核查、处理机制与项目材料整理直接相关的项目。星数是社区热度，不代表抽取质量。
- 核查方式：星数和许可证通过 GitHub REST API 核实；流程和提示词核对固定 commit 的仓库原文。下文星数均为约数。
- 本文结构：第一部分保存调研记录；第二部分分析本项目差距；第三部分给出适配方案。

## 一、GitHub 项目调研记录

### 1. 总览

| 项目 | 约星数 | 许可证 | 最值得学习的机制 | 主要限制 |
|---|---:|---|---|---|
| [RAGFlow](https://github.com/infiniflow/ragflow) | [95.9k](https://api.github.com/repos/infiniflow/ragflow) | Apache-2.0 | 文档解析、页码与坐标、结构化节点/边、原文证据门、冲突保留 | 完整系统较大，不宜整体引入 |
| [MetaGPT](https://github.com/FoundationAgents/MetaGPT) | [71.9k](https://api.github.com/repos/FoundationAgents/MetaGPT) | MIT | 类型化 PRD 字段树、用户故事、需求优先级、新旧需求关联 | 长文分块和逐条证据不足 |
| [gpt-engineer](https://github.com/AntonOsika/gpt-engineer) | [54.9k](https://api.github.com/repos/AntonOsika/gpt-engineer) | MIT | 单问题澄清、显式假设、人工确认 | 已归档，输出主要面向代码文件 |
| [LightRAG](https://github.com/HKUDS/LightRAG) | [41.3k](https://api.github.com/repos/HKUDS/LightRAG) | MIT | 带标题上下文切块、多轮补抽、实体关系合并、保留全部 chunk 来源 | 溯源停在 chunk，不能保证句级定位 |
| [GraphRAG](https://github.com/microsoft/graphrag) | [37.2k](https://api.github.com/repos/microsoft/graphrag) | MIT | 实体/关系/主张抽取、多轮补漏、来源 ID 聚合、跨文档汇总 | 全图索引和社区报告成本较高 |
| [ChatDev](https://github.com/OpenBMB/ChatDev) | [35.0k](https://api.github.com/repos/OpenBMB/ChatDev) | Apache-2.0 | 显式 Human 节点、条件回退、需求分析到计划的工作流 | 当前主流程偏代码生成，结构化需求抽取较弱 |
| [STORM](https://github.com/stanford-oval/storm) | [32.1k](https://api.github.com/repos/stanford-oval/storm) | MIT | 多视角提问、先大纲后写作、逐主张引用、检索结果去重 | 适合开放研究，不适合直接生成可入库工作项 |
| [GPT Researcher](https://github.com/assafelovic/gpt-researcher) | [31.3k](https://api.github.com/repos/assafelovic/gpt-researcher) | Apache-2.0 | 子查询拆解、上下文压缩、信源策展、跨子主题去重、逐主张引用 | 默认报告上下文未完整保留 PDF 页级引用 |

### 2. RAGFlow：证据定位和后置验收

**仓库事实**

处理链路为：DeepDoc 版面/OCR/表格解析 → 文档切块 → 节点和关系两阶段抽取 → 证据校验 → 判重合并 → 引用生成。

- 切块保留页码和页面坐标矩阵，可将文本命中映射回原 PDF 页面位置：[positions_slice.go](https://github.com/infiniflow/ragflow/blob/1b5bc247798ffbc07a191ded6bae27900ad8b8d2/internal/ingestion/component/chunker/positions_slice.go#L25-L36)。
- 结构化提示词先抽节点，再只允许在 `Known Entities` 中创建关系。每个节点和关系都带 `source_chunk_ids`：[prompt.go](https://github.com/infiniflow/ragflow/blob/1b5bc247798ffbc07a191ded6bae27900ad8b8d2/internal/ingestion/component/knowledge_compiler/structure/prompt.go#L180-L315)。
- 提示词把输入组织为 `[CHUNK_ID: ...] ... [END_CHUNK]`，要求模型只返回支持该条目的 chunk ID。
- `required` 不直接渲染成模型的必填要求，而在落库时验收。源码说明其目的是避免模型为了填满字段而编造值。
- 证据门会在引用 chunk 中归一化查找引语，并回填 `start/end`；hard 模式丢弃没有证据的条目：[evidence.go](https://github.com/infiniflow/ragflow/blob/1b5bc247798ffbc07a191ded6bae27900ad8b8d2/internal/ingestion/component/knowledge_compiler/structure/evidence.go#L264-L309)。
- 合并时由 LLM 判断候选是否重复；冲突数值和日期并列保留，不强行合成一个答案：[merge.go](https://github.com/infiniflow/ragflow/blob/1b5bc247798ffbc07a191ded6bae27900ad8b8d2/internal/ingestion/component/knowledge_compiler/structure/merge.go#L46-L80)。
- 报告引用采用 `[ID:i]`，限制句均引用数量，并过滤非法 ID：[citation_prompt.md](https://github.com/infiniflow/ragflow/blob/1b5bc247798ffbc07a191ded6bae27900ad8b8d2/internal/rag/prompts/citation_prompt.md#L1-L34)。

**提示词机制摘要**

1. 把目标、全局规则、实体规则、关系规则、时间规则分节。
2. 字段定义同时给出类型、说明、枚举和输出骨架。
3. 关系抽取只引用第一阶段已经确定的实体。
4. 每个对象必须返回支持它的来源 chunk ID。
5. 模型负责提出候选，程序负责字段验收和证据验收。

**对本项目的价值**

最值得借鉴的是“多来源证据 + 原文定位 + 冲突保留 + 后置验收”。这些机制能直接补强现有流水线，无需引入完整 RAGFlow。

### 3. MetaGPT：需求字段树和增量更新

**仓库事实**

处理链路为：用户原始需求 → `PrepareDocuments` 保存原始材料 → `WritePRD` 判断新需求/Bug/旧需求关联 → 新建或合并 PRD → 结构化产品目标、用户故事、需求池和待澄清问题。

- 原始需求先完整保存为 `docs/requirement.txt`：[prepare_documents.py](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/prepare_documents.py)。
- `WritePRD` 根据新需求与旧 PRD 的关系选择新建或增量更新：[write_prd.py](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/write_prd.py)。
- `ActionNode` 用 `key + expected_type + instruction + example` 定义字段树：[write_prd_an.py](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/write_prd_an.py)。
- 需求输出包括最多三个产品目标、3–5 个场景化用户故事、P0/P1/P2 需求池、需求分析和 `Anything UNCLEAR`。
- 增量提示要求同时保留旧需求和新需求，避免新需求覆盖无关旧内容。
- `ActionNode` 提供 `HUMAN`/`HUMAN_REVIEW`，但 `WritePRD` 默认没有强制调用：[action_node.py](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/action_node.py)。

**提示词机制摘要**

- 每个字段都有独立语义、类型和示例，优于只给一个宽泛的“生成 PRD”指令。
- 用户故事要求场景化；需求池要求明确优先级；不清晰内容进入专门字段。
- 新旧材料合并时，要求保留与本次增量无关的旧内容。

**对本项目的价值**

适合借鉴需求候选字段和“新建/更新/关联已有需求”的候选操作。优先级和验收标准必须有原文依据；原文未给出时应留空或进入待澄清项。

### 4. LightRAG：标题上下文、多轮补抽和全量来源合并

**仓库事实**

- 切块时保留 `h1 → h2 → h3` 标题路径，标题用于消歧，不作为正文事实抽取。
- 抽取提示要求把多元关系拆成二元关系，记录关系关键词，并限制输出行数：[prompt.py](https://github.com/HKUDS/LightRAG/blob/b0ca8a0e2af907561d347cca3b789fed0900b97f/lightrag/prompt.py#L56-L161)。
- 续抽提示只补充遗漏和纠错，避免每次从头重写结果。
- 描述先精确去重，过长或过多时再让 LLM 汇总。
- 实体和关系分别持久化全量 `chunk_ids`，支持来源数量上限策略：[operate.py](https://github.com/HKUDS/LightRAG/blob/b0ca8a0e2af907561d347cca3b789fed0900b97f/lightrag/operate.py#L3034-L3185)。

**对本项目的价值**

现有切块可加入标题路径；合并时必须保留每条证据的 chunk 和 offset，不能只保留合并后首条证据的定位。

### 5. GraphRAG：主张、关系、补漏和跨块聚合

**仓库事实**

处理链路为：文本切块 → 实体和关系抽取 → 多轮 gleanings 补漏 → 同名实体/关系聚合 → 社区报告 → 局部或全局查询。

- 图抽取提示使用固定分隔格式，并为关系输出强度分：[extract_graph.py](https://github.com/microsoft/graphrag/blob/9f837908c0cac04e3673f52db5f64800ac1cadb9/packages/graphrag/graphrag/prompts/index/extract_graph.py#L6-L27)。
- 主张抽取包含主体、客体、类型、`TRUE/FALSE/SUSPECTED` 状态、ISO 日期和全部相关原文引语：[extract_claims.py](https://github.com/microsoft/graphrag/blob/9f837908c0cac04e3673f52db5f64800ac1cadb9/packages/graphrag/graphrag/prompts/index/extract_claims.py#L6-L29)。
- 主张提示明确要求：“Claim Source Text”包含原文中所有相关引语。
- 补漏流程先要求增加遗漏项，再用只回答 `Y/N` 的提示判断是否继续。
- 聚合按名称类型或关系端点分组，累计 `text_unit_ids`、频次和权重，再汇总描述：[extract_graph.py](https://github.com/microsoft/graphrag/blob/9f837908c0cac04e3673f52db5f64800ac1cadb9/packages/graphrag/graphrag/index/operations/extract_graph/extract_graph.py#L104-L129)。
- 社区报告要求 Pydantic JSON，并使用 `[Data: 来源(记录id)]` 标注来源：[community_report_text_units.py](https://github.com/microsoft/graphrag/blob/9f837908c0cac04e3673f52db5f64800ac1cadb9/packages/graphrag/graphrag/prompts/index/community_report_text_units.py#L25-L46)。

**对本项目的价值**

“显式事实/否定事实/待证实主张”的区分适合风险抽取；全部引语和来源 ID 聚合适合跨会议纪要合并。完整知识图谱和社区报告不是当前前置条件。

### 6. ChatDev：显式人工节点和条件回退

**仓库事实**

- 当前主分支采用 YAML 图工作流，默认流程从用户任务进入编码、补全、评审和测试循环：[ChatDev_v1.yaml](https://github.com/OpenBMB/ChatDev/blob/464a681ba7bda869db97a50c5fa707c9a0fb57a0/yaml_instance/ChatDev_v1.yaml)。
- 提示词位于节点的角色和消息对中，公共上下文通过变量注入；以关键词边、上下文清理和循环计数控制流程。
- `deep_research_v1.yaml` 中的 `Demand Analyst` 会抽取核心意图、隐含维度、受众和信息边界，`Planner` 再形成分章计划：[deep_research_v1.yaml](https://github.com/OpenBMB/ChatDev/blob/464a681ba7bda869db97a50c5fa707c9a0fb57a0/yaml_instance/deep_research_v1.yaml)。
- Human 节点会阻塞流程，接收用户文本和附件，再通过条件边继续或回退重写：[human.md](https://github.com/OpenBMB/ChatDev/blob/464a681ba7bda869db97a50c5fa707c9a0fb57a0/docs/user_guide/zh/nodes/human.md)。

**对本项目的价值**

把人工确认做成明确状态：证据不足、字段冲突、预测风险和需求更新都进入待确认；用户可修改后重验，而不是让所有候选直接入库。

### 7. STORM：多视角拆解和逐主张引用

**仓库事实**

处理链路为：参考相近主题目录 → 生成多视角 persona → 模拟提问与专家回答 → 检索 → 修订大纲 → 分节检索和写作。

- 问答提示要求回答有依据；无法依据材料回答时明确说明：[knowledge_curation.py](https://github.com/stanford-oval/storm/blob/fb951af7744dab086e34962e9bc6fe878e145f83/knowledge_storm/storm_wiki/modules/knowledge_curation.py#L128-L244)。
- 查询集合去重，检索 snippets 编号；按 URL 聚合 snippets 并去重：[storm_dataclass.py](https://github.com/stanford-oval/storm/blob/fb951af7744dab086e34962e9bc6fe878e145f83/knowledge_storm/storm_wiki/modules/storm_dataclass.py#L61-L145)。
- 写作提示使用 `[1]` 等编号引用，引用可映射回 URL：[article_generation.py](https://github.com/stanford-oval/storm/blob/fb951af7744dab086e34962e9bc6fe878e145f83/knowledge_storm/storm_wiki/modules/article_generation.py#L136-L176)。

**对本项目的价值**

多视角适合生成“待澄清问题”，例如业务、验收、资源、进度、安全五个视角。它不应直接生成无原文依据的任务或风险。

### 8. GPT Researcher：子问题、上下文压缩和信源策展

**仓库事实**

处理链路为：选择研究角色 → 拆子查询 → 本地/网页/混合检索 → 相似度压缩 → 信源策展 → 分主题报告。

- 信源策展重视可信度、时效性和量化数据，并要求不改写检索原文：[prompts.py](https://github.com/assafelovic/gpt-researcher/blob/972de01cdb27dd5008f165d54cf813189b2a2d2e/gpt_researcher/prompts.py#L319-L350)。
- 报告提示要求逐主张引用 APA 超链接，禁止引用输入之外的来源：[prompts.py](https://github.com/assafelovic/gpt-researcher/blob/972de01cdb27dd5008f165d54cf813189b2a2d2e/gpt_researcher/prompts.py#L262-L316)。
- `visited_urls` 跨子主题去重：[researcher.py](https://github.com/assafelovic/gpt-researcher/blob/972de01cdb27dd5008f165d54cf813189b2a2d2e/gpt_researcher/skills/researcher.py#L147-L151)。
- PDF 加载器保留页码，但默认报告上下文主要拼来源与标题，页级追溯还需补接：[pdf_loader.py](https://github.com/assafelovic/gpt-researcher/blob/972de01cdb27dd5008f165d54cf813189b2a2d2e/gpt_researcher/document/pdf_loader.py#L82-L90)。

**对本项目的价值**

跨文档整理可先按“需求、工作项、风险、决策”形成子问题，再检索相关块并压缩上下文；每个汇总主张仍需回到具体文档和原文证据。

### 9. gpt-engineer：低成本澄清和显式假设

**仓库事实**

- 仓库已归档，适合研究机制，不建议作为新依赖。
- `clarify` 每次只问一个问题；没有问题时返回 `Nothing to clarify`：[clarify](https://github.com/AntonOsika/gpt-engineer/blob/a90fcd543eedcc0ff2c34561bc0785d2ba83c47e/gpt_engineer/preprompts/clarify)。
- 用户可授权模型继续，但模型需要显式声明假设。
- 后续步骤将生成结果解析为文件集，执行脚本前要求人工确认：[steps.py](https://github.com/AntonOsika/gpt-engineer/blob/a90fcd543eedcc0ff2c34561bc0785d2ba83c47e/gpt_engineer/core/default/steps.py)。

**对本项目的价值**

待澄清问题应逐条、可回答、可跳过。用户跳过之后，系统只能把内容标成假设或待确认，不能把假设写成事实。

## 二、本项目现状核查

### 1. 已有能力

当前 2.0 项目已经具备一条可复用的材料抽取流水线：

1. `.txt/.md` 前端读取，创建材料任务：`web/src/features/ai/MaterialStudio.vue:280`、`app/api/ai.py:245`。
2. 按段落和 Markdown 标题切块，默认 1200 字，带前后各 300 字上下文：`app/modules/ai/pipeline/material.py:81`。
3. 输出截断时二分重切；按块哈希复用断点结果：`app/modules/ai/pipeline/material.py:347`、`app/modules/ai/pipeline/material.py:529`。
4. 当前提示词 `material_extract.v3` 抽取 `task/risk/agenda`，要求逐字证据，保留数字、日期、时限、否定和合法 ID：`app/modules/ai/prompts/material_extract.py:5`。
5. 后处理包括规范化键合并、相似度聚类、最多八句高信号漏句补抽和聚类命名：`app/modules/ai/pipeline/material.py:170`、`app/modules/ai/pipeline/material.py:234`、`app/modules/ai/pipeline/material.py:276`。
6. 本地裁决包含字段类型、封闭枚举、ID 白名单、证据定位、数字/日期一致性、时限保留和否定翻转检查：`app/modules/ai/adjudicator.py:144`、`app/modules/ai/evidence.py:229`、`app/modules/ai/evidence.py:292`、`app/modules/ai/evidence.py:314`。
7. 默认只选择 `accepted` 候选，人工确认后通过 UoW、`If-Match`、幂等键和 SAVEPOINT 入库：`app/api/ai.py:357`。

因此，本项目已有“分块抽取 + 本地证据校验 + 人工确认”，不需要从零照搬外部 Agent 框架。

### 2. 主要差距

| 差距 | 当前表现 | 影响 |
|---|---|---|
| 需求不能形成候选 | `kind` 只有 `task/risk/agenda` | 材料中的新需求只能变成任务或事项 |
| 需求关联未落到结果 | `requirement_id/target_ref/ref_id/related_id` 在结果整理时删除 | 无法形成需求—任务—风险链路 |
| 长期证据追溯不足 | 原文主要在 `job_queue.result_json`，入库记录没有稳定证据外键 | 任务清理后难以复核出处 |
| 合并后定位不完整 | 多条引语会保留，但主 offset 只取首条 | 跨块证据不能逐条稳定定位 |
| 风险字段过浅 | 主要是标题、描述和证据 | 无法区分风险事件、原因、影响、触发条件和应对措施 |
| 显式风险与预测风险未分开 | 没有来源类型和确定性字段 | AI 推断可能与原文事实混淆 |
| 选择类型缺少本地硬过滤 | 用户勾选的 `kinds` 主要进入提示词 payload | 未选类型仍可能进入结果 |
| 人工编辑字段不足 | 前端主要编辑标题、模块和阶段 | 负责人、日期、风险信息只能入库后再改 |
| 输入格式有限 | 仅 `.txt/.md` | PDF、DOCX 和扫描材料无法进入同一证据链 |

## 三、调研结论摘要

最适合本项目的不是某一个完整仓库，而是以下组合：

1. **保留现有主流水线**，继续使用分块、断点复用、并发、证据校验、人工确认和事务入库。
2. **采用 RAGFlow 的证据模型**：一个候选对应多条证据，每条证据独立保存文档、chunk、引语和 offset。
3. **采用 MetaGPT 的需求字段树**：需求、用户故事、验收标准、优先级和待澄清问题分别建模；支持新建、更新和关联已有需求。
4. **采用 GraphRAG 的主张与补漏思想**：区分已确认、被否定和待证实内容；对高信号漏句做有限补抽。
5. **采用 LightRAG 的标题上下文和全量来源合并**：提高跨段消歧能力，合并时保留所有来源。
6. **采用 ChatDev 的人工状态路由**：预测、冲突、更新已有记录必须人工确认。
7. **只把 STORM 和 GPT Researcher 用于开放问题与跨文档汇总**，不让其直接生成可自动入库的记录。

## 四、推荐方案：证据优先的两遍抽取与关系组装

### 1. 核心决策

推荐在现有 `run_material_pipeline` 上演进，不引入新的多 Agent 框架，也不先建设完整知识图谱。

目标链路如下：

```text
材料接收与原文持久化
  → 带标题路径的稳定切块
  → 第一遍：需求 / 工作项 / 风险 / 事项候选抽取
  → 字段、枚举、ID、证据硬校验
  → 第二遍：只补漏，不重写已有候选
  → 规范化预分组 + LLM 判重 + 冲突保留
  → 基于已知候选 ID 的关系抽取
  → 人工处理冲突、预测和更新操作
  → 复用现有事务、幂等、审计机制入库
  → 从记录反查文档、引语和位置
```

“两遍”是逻辑阶段，不要求每次对所有 chunk 调用两轮模型。默认只对高信号漏句、低覆盖块和失败块补抽，以控制成本。

### 2. 统一候选模型

所有候选共用以下字段：

| 字段 | 含义 | 验收规则 |
|---|---|---|
| `candidate_id` | 本次任务的稳定候选 ID | 程序生成，模型不能指定数据库主键 |
| `kind` | `requirement/task/risk/agenda` | 必须在用户本次选择范围内，本地硬过滤 |
| `operation` | `create/update/link` | 更新和关联已有记录必须人工确认 |
| `data` | 类型专属字段 | 严格类型校验，未知字段不直接进入入库数据 |
| `evidences` | 一条或多条原文证据 | 每条独立保存 quote、chunk、offset；逐条验证 |
| `certainty` | `confirmed/suspected/negated` | 区分事实、待证实和被否定内容 |
| `origin` | `explicit/inferred` | 推断内容默认不自动选中 |
| `review_reasons` | 冲突、缺字段、证据异常等原因 | 由程序校验产生，不使用模型自报置信度代替 |

类型专属字段建议：

- **需求**：`title`、`statement`、`user_story`、`acceptance_criteria[]`、`priority`、`target_requirement_id`、`open_questions[]`。
- **工作项**：沿用 `task`，包含 `action`、`deliverable`、`owner`、`due_date`、`requirement_id`。
- **风险**：`event`、`cause`、`impact`、`trigger`、`mitigation`、`owner`、`review_date`、`origin`。
- **事项**：保留现有 `agenda_type` 和状态约束。

`priority`、概率、影响程度、负责人和日期只能来自原文或用户修改。原文没有时留空。不要用模型常识自动补成 P0、高概率或具体日期。

### 3. 显式风险与风险预判分开

风险建议分成两条路径：

1. **显式风险**：原文已经说明问题、可能性、影响或担忧。证据充分时可进入普通候选。
2. **推断风险**：模型根据依赖、延期、资源冲突等事实推导出的风险。必须同时保存事实证据和推理说明，`origin=inferred`，默认进入人工确认。

推断风险的输出必须能拆成：

```text
已知事实（逐字证据）
→ 触发逻辑（简短说明）
→ 可能发生的风险事件
→ 可能影响
→ 建议核查的问题
```

这样既能获得风险预判能力，又不会把模型推测伪装成材料事实。

### 4. 关系抽取放在候选稳定之后

第一阶段只抽条目，第二阶段再抽关系。模型只能引用当前已知候选 ID 和白名单中的已有记录 ID。

优先支持五种关系：

| 关系 | 示例 |
|---|---|
| `realizes` | 工作项实现某需求 |
| `depends_on` | 工作项依赖另一工作项 |
| `affects` | 风险影响某需求或工作项 |
| `mitigates` | 工作项缓解某风险 |
| `conflicts_with` | 两条材料中的日期、数值或结论冲突 |

关系也需要证据。跨块关系必须保存两端各自证据，不能只引用合并后的一段描述。

完整 GraphRAG 社区报告适合后续跨项目趋势分析，不是单份材料整理的前置依赖。

### 5. 合并策略

采用“程序缩小范围，模型只做语义判断”的方式：

1. 先按类型、模块、规范化标题、需求 ID 和日期分组。
2. 相似标题只生成疑似重复组，不直接删除候选。
3. LLM 只在组内判断“同一事项/相关但不同/冲突”。
4. 同一事项合并全部证据，不去重掉不同文档的独立来源。
5. 日期、数值、负责人和结论冲突时并列保存，状态改为 `needs_review`。
6. 不用一条无来源的 LLM 摘要覆盖原始字段。

这能修复当前合并后只有首条主 offset 的问题，同时避免相似度聚类误合并。

### 6. 持久化与入库

需要把“任务结果 JSON 中的证据”升级为稳定证据关系。建议最小化新增以下持久化对象：

- 材料原文：文档 ID、内容哈希、文件名、媒体类型、原文、解析版本。
- 材料块：文档 ID、chunk 序号、标题路径、start/end、页码和坐标（若有）。
- 候选证据：candidate ID、chunk ID、逐字 quote、quote start/end。
- 候选关系：源候选/记录、目标候选/记录、关系类型、状态和证据。

候选入库后继续保留 candidate ID 与记录 ID 的映射。记录页面才能反查材料原文。

现有入库纪律保持不变：`ctx.uow`、本地领域预检、`create_record`、`If-Match`、`Idempotency-Key`、SAVEPOINT 部分成功语义和 `audit_log`。需求更新应先产生候选操作，不能直接覆盖已有需求。

涉及表结构变化时，新增迁移并先在测试库演练；不能直接修改既有迁移，也不能未经授权写生产库。

## 五、适配本项目的提示词骨架

以下是设计草案，不是任何外部仓库的原文。实现时应版本化为 `material_extract.v4`，并用现有 replay 和测试集比较 v3/v4。

### 1. 第一遍抽取提示词

```text
你是项目材料的证据抽取器。你的任务是提出候选，不是补全材料。

输入包括：
- requested_kinds：本次允许的类型。
- document_context：文档标题、章节路径和材料日期，仅用于消歧。
- existing_ids：可关联的需求和记录白名单。
- main_chunk：允许抽取事实和证据的正文。
- context_before/context_after：仅用于理解指代，禁止作为证据来源。

规则：
1. 只输出 requested_kinds 中的 requirement、task、risk、agenda。
2. 每条候选必须给出 evidences。每条 evidence_quote 必须逐字摘自 main_chunk。
3. 同一候选可有多条证据。不得把多个不相邻句子拼成一条引语。
4. 保留原文数字、单位、日期、时限词、条件、否定和不确定性措辞。
5. 原文未提供的负责人、日期、优先级、验收标准、概率和影响等级填 null 或空数组。
6. requirement 表示期望、约束或验收目标；task 表示可执行行动；risk 表示不确定事件及其影响；agenda 表示汇报、沟通或决策事项。
7. 明确陈述与模型推断分开。推断风险设置 origin=inferred，并给出简短推理和待核查问题。
8. 被否定或仅被提议但未确认的内容不能改写成已决定事实。
9. 只能使用 existing_ids 中的 ID。不能确定关联时填 null。
10. 更新已有需求时设置 operation=update，并给出目标 ID 和证据；否则使用 create。
11. 没有合格候选时返回空 items。不要为填满字段而生成内容。

只返回符合 RESPONSE_SCHEMA 的 JSON。
```

### 2. 第二遍补漏提示词

```text
检查 main_chunk 是否还有符合 requested_kinds、但未被 existing_candidate_summaries 覆盖的陈述。

只返回新增候选，不解释已有候选，不重写已有候选，不重复相同事实。
新增候选仍须满足逐字证据、字段和 ID 白名单规则。
重点检查：条件句、否定句、延期与依赖、验收口径、责任人、日期、未解决问题。
如果没有遗漏，返回 {"items": []}。
```

第二遍的“重点检查”用于召回，不应成为编造风险的理由。输出仍走同一个本地裁决器。

### 3. 判重与冲突提示词

```text
比较同一预分组中的候选，只判断：
- duplicate：同一类型、同一对象、同一行动或约束，可以合并。
- related：相关但对象、时间、范围或行动不同，必须分开。
- conflict：日期、数值、状态、负责人或结论不能同时成立。

合并 duplicate 时保留全部 evidence_id，不得新增事实。
发现 conflict 时保留双方字段值和证据，不选择“看起来合理”的一方。
只返回候选 ID、判断和冲突字段。
```

### 4. 关系提示词

```text
仅在提供的 known_candidate_ids 和 existing_record_ids 中建立关系。
支持 realizes、depends_on、affects、mitigates、conflicts_with。
每条关系必须给出支持该关系的 evidence_id。
不得创建新实体，不得猜测未给出的 ID，不得仅凭词语相似建立依赖。
证据不足时不输出关系。
```

### 5. 待澄清问题提示词

只在候选存在实际缺口时生成问题，并按业务、验收、资源、进度、安全分类。每次优先显示最能改变入库结果的问题，允许跳过。跳过之后保留 `needs_review` 或空字段，不把假设自动转为事实。

## 六、实施顺序

### P0：先修正确性和可追溯性

1. 对 `requested_kinds` 做本地硬过滤。
2. 把单条 `evidence_quote` 扩展为多条独立证据及 offset，合并时全部保留。
3. 原文和证据建立稳定持久化关系，入库记录可反查。
4. 预览允许编辑负责人、日期、描述、类型、状态和风险字段。
5. 严格校验每个条目的 JSON 字段和枚举，不只校验根节点。

这是后续扩展需求与风险预判的基础。

### P1：增加需求和关系能力

1. 新增 `requirement` 候选，支持 `create/update/link`。
2. 增加需求字段、风险专属字段和 `origin/certainty`。
3. 在候选稳定后抽取 `realizes/depends_on/affects/mitigates/conflicts_with`。
4. 更新已有需求、推断风险和冲突项一律人工确认。
5. 将确认后的关系写入现有关系模型，并保留证据。

### P2：提高召回和跨文档整理能力

1. 在切块上下文中加入标题路径。
2. 对高信号漏句和低覆盖块执行一次有限补抽。
3. 使用“程序预分组 + LLM 判重 + 冲突保留”替代单纯相似度合并。
4. 增加 PDF/DOCX 解析，并保留页码；扫描件再增加 OCR 和坐标。
5. 跨文档汇总按需求、工作项、风险和决策组织，所有汇总主张回链原文。

多角色 Agent、完整知识图谱和社区报告放在确有跨项目分析需求之后。

## 七、验收方案与指标

### 1. 数据集

复用 `evals/runner.py`、`tests/unit/test_ai_material.py`、`tests/ai_replay/test_replay.py` 的现有回放机制，增加人工标注集。

建议覆盖至少 30 份真实或脱敏材料，包括会议纪要、需求说明、周报、邮件和混合长文。标注需求、工作项、风险、事项、证据、关系、冲突和不应抽取的干扰句。

### 2. 必过指标

以下是本方案的验收目标，不是当前系统已经达到的结果：

| 指标 | 目标 |
|---|---|
| 自动接受候选的证据可定位率 | 100% |
| 自动接受候选的数字、日期、否定一致性 | 测试集错误为 0 |
| 未选择类型进入结果或入库 | 0 条 |
| 合并候选的全部证据保留率 | 100% |
| 已入库记录的证据反查率 | 100% |
| 推断风险自动入库 | 0 条 |
| 更新已有需求未经确认直接生效 | 0 条 |
| 关系引用不存在 ID | 0 条 |
| 冲突字段被静默覆盖 | 0 条 |

### 3. 对比指标

对同一批材料运行 v3 和 v4，比较：

- 各类型精确率、召回率和 F1，尤其关注需求与风险的召回。
- 证据支持率：人工判断引语是否真正支持整个候选。
- 重复率、误合并率和冲突检出率。
- 需求—工作项—风险关系的人工验收通过率。
- 每千字模型 token、费用、耗时和补抽收益。
- 人工每个候选的平均修改字段数和最终采纳率。

若 v4 召回提高但证据支持率下降，应收紧提示词或默认接受规则，不能只用候选数量判断效果。

## 八、最终建议

优先落地“多证据持久化 + 需求候选 + 类型化风险 + 本地硬校验 + 人工确认关系”。这组改动与本项目现有架构最匹配，也直接解决需求缺失、关系丢失、风险浅表和证据难追溯四个核心问题。

第二优先级是有限补抽和语义判重。它们能提高长文召回和跨块合并质量，但必须复用同一证据门。

PDF/DOCX、多角色提问、完整图谱和跨项目社区报告属于后续扩展。每项扩展都应保持同一条原则：原文事实、模型推断和人工决定分别记录，任何入库结论都能回到证据。
