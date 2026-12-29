# 材料候选裁决、分层复核与历史库（第 9.5–9.6 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 9. AI 门禁、预算、字段复核与材料整理应用（9.5–9.6）

### 9.5 材料候选裁决、证据与 v11 应用
- **短变更材料**。经典均衡、自动提示词、关闭风险预判、允许提取且正文不超过 5000 字符时，若同时包含项目编号或已有对象线索与进展或变更用语，按整篇提取新增、状态变化、进展、需求补充和有向关系。其余材料沿用原流程。此路径单次输出上限 8192 tokens，沿用任务预算，截断或格式错误须重试或分段。
- **目标与增量**。仅在本地按类型、模块范围、原文编号和原名核对已有记录。无编号时要求原文标题唯一匹配。无法核实须人工指定，不自动新增。未指定模块且仅有一个在用正式模块时预填该模块。状态变更以原文明确转态为先，保留无关字段，办结保留日期及结果或结论。已有需求补充追加在原描述后。所有写入仍须人工采纳。

- **资料导入**。首页与侧栏进入独立页 `/ai/material`。可粘贴或本机读取单个 TXT、MD、Word（DOCX、Word 97–2003 DOC）正文，文件及 DOCX 主文档各限 16 MiB。空白、损坏、加密或无正文时保留原输入。未提交正文暂存于当前标签页，按环境隔离。资料导入仅提供 AI 分析，默认全部模块、全部四类、经典均衡、自动判断文档类型、关闭风险预判，沿用服务预算。粘贴或选文件仅加载正文。点击开始分析或强制提取后，须在按钮旁确认分析才提交，取消、点外部或 Escape 均保留正文且不提交。提交时自动传 allow_external=true，不单独确认服务或费用。历史分层结果仍可续审。资料导入页沿用全局主题，不提供主题切换。
- **会议转录联动**。从[会议记录](meetings.md)导入时，正文为空则自动填入并保存当前标签页草稿。正文非空时可保留原草稿、追加或替换，完全相同的转录内容已在正文中时不重复追加。读取失败保留原稿并允许重试或取消。单独导入且未改动的转录稿保留会议来源文件名，合并正文不冒用单一文件名。确认处理后从地址栏移除会议编号。仅手动确认分析才创建资料任务，仍须审核采纳后才写入。任务失败或取消且原文可用时，允许「恢复正文」重新编辑。
- **后台与续审**。离开页面不取消任务。导入记录按创建时间倒序，每页 20 条，显示进度，可重新打开并在当前浏览器恢复草稿。打开记录后默认显示全部类型的待处理项。类型筛选分全部、工作、风险、汇报、沟通、决策、需求、进展。事项按子类型归类，进展线索与追加进展优先归入进展，缺少可识别类型的候选可在全部中查看。写入操作可按新建、完善已有记录、关联、待选目标、已关联筛选，可与类型、人工结论及搜索组合使用。人工结论分待处理、已采纳、不采纳，勾选与采纳分开。用户可逐项或批量采纳、不采纳，可以改判，不提供手动退回待处理或一键采纳高可信项。重新校验失效时仍可自动退回待处理。写入按钮提交本任务全部已采纳且未写入项及显式勾选的关系。已写入项可单独改判，保留业务记录和原写入凭证，不重复写入，不将改判等同于撤销。
- **追加进展**。经典分析中，已有工作项、风险、事项可选择仅关联、完善字段或追加进展。追加时须指定同类型目标及非空正文，按复核后的进展日期追加，日期留空使用当前业务日，保留原有进展及其他字段。进展线索来自分析返回的进展标识或已完成进展过滤原因，须人工核实。状态变化以已有记录预览差异为准。


- **逐条独立裁决**：Schema/字段类型 → 封闭枚举与白名单 ID → 证据核验。`kind:id` 引用仅在前缀合法且 ID 存在于白名单时解包；组合枚举、编造 ID 记原因码。仅 `status='accepted'` 且未过滤候选 `default_selected=True`；`needs_review` 和 `rejected` 默认不勾选。单条坏数据不影响整批。
- **硬过滤进 `rejected` 的典型情形**：非请求 `requested_kinds`、供应商/产品既有能力冒充新需求、已完成进展冒充未来任务、一般观点冒充风险。`operation=update/link` 或 `origin=inferred` 强制加 `manual_confirmation_required`，默认不勾选。
- **证据与 warning**：证据引语必须在主块原文中经空白归一后逐字找到（仅摘自前后 300 字上下文窗口判 `evidence_not_found`），并换算绝对偏移。数字/日期不符（`numeric_mismatch`）、强时限词丢失（`deadline_weakened`）、否定极性翻转（`negation_flip_suspected`）均为 warning，使候选进 `needs_review` 而非自动丢弃。新建需求缺 `requester` 也进 `needs_review`。
- **v11 应用规则**：
  - `selected` 非空且 `candidate_id` 属于该任务；支持 `overrides` 覆盖字段（值 `null` 删除该键）实现“修改后采纳”。
  - 非 `accepted` 项手动写入返回 `overridden_check=true` 并写审计 `ai_material.overridden_check`（`rejected` 也可被选，但须过本地预检）。导入新建记录不分配模块和阶段，更新和追加进展保留原归属。需求提出人可暂空。任务缺 `owner` 或 `due_date` 自动置 `need_info=1`。待归类记录在业务列表中可筛选，不进入模块甘特图。可批量将待归类需求分配至模块，将待归类工作、风险、事项分配至正式模块的阶段，同批全部成功才提交。
  - 强制 `If-Match`，支持 `Idempotency-Key` 防重。预检 `can_save=False` 的项先判失败；事务内每条用 SAVEPOINT 隔离，部分失败不回滚其他成功项。同一 `(job_id, candidate_id)` 已有映射时直接复用原目标，不重复创建。
  - 关系只写本次 `payload.relations` 中同时通过本地校验且与任务已验证关系完全一致的项；必须有已持久化 `evidence_id` 且禁止自环。类型限 `depends_on`（task→task 或 req→req）、`realizes`（task→req）、`affects`（risk→req）。
  - 每次首次写入保存 `ai_material_documents`（完整原文与 SHA-256）、`ai_material_applications`（合并值、overrides、实际写入值快照）与证据区间表，可按目标记录反查原文和证据。

### 9.6 分层复核预览与材料历史库

- **分层应用防篡改**：分层应用只允许 `test` 环境；任务必须仍为 `succeeded` 且结果 JSON 未变；必须显式传 `selected`，禁止用 `proposed_at` 覆盖原范围；每项须带 `preview_token`（SHA-256 规范化哈希，非 HMAC），覆盖 `job_id`、候选 ID、操作、目标、`target_version`（目标行哈希）、`before/after` 和原始 `overrides`。提交时事务内重算预览；`can_apply=false`、token 不等、任务变化、同候选/同目标重复提交均返回 409 `stale_preview` 或 422。
- **分层字段限制**：更新必须传非空 `selected_fields`，且只能取自各类型 `UPDATE` 白名单内有值的字段（task 限 `title/owner/detail/due_date` 等）；需求 `statement` 为追加合并到旧描述，不直接替换。隔离/拒绝候选须 `corrected=true`、新标题非空有变化、证据区间逐字匹配原文并显式指定操作；备查层须 `promoted=true`；冲突未决、已完成进展新建待办、跨模块、已关联来源均拒绝。
- **分析历史库隔离与不阻塞**：历史库固定为业务库同目录 `<业务库文件名>.material-history.sqlite3`（0600，拒绝符号链接）。每次真实分析（含失败、暂停、取消）自动记录原文哈希与原文、参数、代码/prompt 指纹、结果摘要与账本增量；续跑记为新 attempt。历史库初始化或归档失败只记 warning，绝不阻塞或重放付费分析。采纳记录只从已提交的 `ai_material_applications` 回读追加。评测历史库另放 `.runtime/live-material-eval/material-history.sqlite3`；生产原文禁止进 Git、普通日志或评测库（优化纪律详见 [app/modules/ai/AGENTS.md](../../app/modules/ai/AGENTS.md)）。
- **材料审阅与采纳**。后台任务入队时留存提交文本、来源及参数，取消请求和续跑另记事件。`POST /api/v2/ai/material/decisions` 记录本任务候选的采纳、不采纳、退回待处理和合并意向。改判保留历史事件，修改过的候选随决定留存复核字段，提交记录另列仅追加进展的候选编号。最终采纳只认已提交的写入，按运行和候选编号去重，区分直接、修改后、合并后采纳。主清单直接采纳率为直接写入数除以原主清单候选数，总采纳率包含三类成功写入。分母为零时无比率。参考及隔离项另存，未采纳不能直接判断为误报。详见[统计口径](../ai_enhance/项目材料整理-分析历史与优化记录使用说明.md#生产采纳复盘)。

源码依据：`app/modules/ai/config.py`、`gateway.py`（`preflight`/`_budget_precheck`/`complete_structured`/`recover_stale_reservations`/`compute_cache_key`）、`providers.py`、`field_review.py`、`adjudicator.py`、`evidence.py`、`pipeline/precheck.py`、`pipeline/copilot.py`、`pipeline/material.py`、`command_bus.py`、`app/api/ai.py`（`apply_material`/`material_review_preview`/`_require_material_test_db`）、`app/api/settings_ai.py`、`app/modules/ai/material_matching.py`（`preview_token`）、`app/modules/ai/material_history.py`、`app/platform/http/ssrf.py`。
