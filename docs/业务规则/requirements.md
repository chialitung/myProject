# 需求池（第 4 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 4. 需求池（requirements）

- **需求池独立于任务体系**：需求存于 `requirements` 表，不使用 task/risk/agenda 的状态规则；没有 `parent_id` 父子列或嵌套深度限制，包含/层级由关系边表达。没有“一键转任务”接口；与任务的联系通过 `requirement_record_links` 或 AI 材料落库建立。
- **字段与编号**：`id` 匹配 `^[A-Za-z0-9_-]{1,64}$`，创建后不可改。`module_id` 可空，填写时须为有效模块（已软删的未来模块仅允许保留原值）。`requester` 可空，缺失保存为空文本。`title`、`description` 非空；`proposed_at` 为有效日期（带时间时归一为 `YYYY-MM-DD`）。
- **四状态与字段互斥**：`review`（评审）、`scheduled`（已排期）、`deferred`（延期）、`discarded`（废弃）。四态之间无强制流转顺序，可直接切换。仅 `scheduled` 允许且必须填非空 `version`；仅 `discarded` 允许且必须填非空 `reason`；其余状态下对应字段必须为空字符串。
- **需求进展 `progress`**：创建时客户端不得传非空 `progress`，系统自动生成首条 `{"id":"initial", "date":proposed_day, "body":description}`。后续编辑必须保留 1 条以上进展（上限 `MAX_ROWS`），首条 `id` 固定为 `initial`，各条 `id` 合规且不重复，`date` 有效、`body` 非空。导入无进展需求时，用提出日期（无则用当天）与描述生成 `initial` 进展。
- **需求关系 `requirement_links`**：类型限 `contains / depends / evolves / replaces / duplicate`。两端必须是已存在需求且不能自连，`(from, to, type)` 三元组不重复。每种类型各自构成有向图并做拓扑环检测：同类型成环返回 422（跨不同类型组合成环不拦截）。
- **整池保存与并发**：`save_requirement` 接收整池完整 `links` 列表并原子全量替换 `requirement_links`（写前校验全池）。`create=True` 遇已存在 ID 报 409；更新不存在报 404。接口与 `/commands` 均要求 `If-Match`，且 `save_requirement` 在批量命令中必须单独成批。删除需求直接删行（进展与关系外键级联清理）并发 outbox。
- **AI/材料写入需求关联**：AI 材料落库可新建需求（自动分配 `Q<n>` 编号，默认 `review`）或按 `target_requirement_id` 更新。关系表 `requirement_record_links` 类型限制：`realizes` 仅限 `task→requirement`，`affects` 仅限 `risk→requirement`，重复关联按唯一键忽略；材料侧关系类型 `depends_on`（task→task 或 req→req）、`realizes`（task→req）、`affects`（risk→req），详见 [AI 门禁与材料规则](ai-material.md) 第 9 节。

源码依据：`app/modules/requirements/domain/validators.py`（`validate_item`/`validate_pool`/`STATUSES`）、`app/modules/requirements/application/service.py`（`save_requirement`/`delete_requirement`）、`app/api/requirements.py`、`app/api/commands.py`（`run_commands`）、`app/modules/ai/material_store.py`。
