# 三类业务记录、进展与关系（第 3 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 3. 三类业务记录（task/risk/agenda）、进展与记录关系

- **状态枚举**（以代码与 v006 迁移为准，比旧方案多出 `doing`）：
  - 工作项 `task`：`todo / doing / done`
  - 风险 `risk`：`open / doing / resolved / ignored`
  - 事项 `agenda`：`open / doing / done`，且 `agenda_type` 限 `report / communicate / decide`；`GET /api/v2/records` 支持 `agenda_type` 查询参数（支持逗号分隔多个值，仅白名单内的值生效，其他值返回空集）
- **通用字段校验**：工作项手动新建或原 `stage_id` 非空时，`stage_id` 必填且存在，资料导入新建可暂空；未给 `module_id` 时由阶段反推，给了但不一致返回 422。`title` 非空。`created_at` 非空后不可改；新建为空时填业务日期（`workspace_meta.business_date`，缺省 UTC 今日）。
- **task 特有约束**：
  - 新建或原值非空时要求 `detail`、`owner`、`due_date` 非空。例外：`need_info=1` 或 `source_progress` 非空时，`owner` 和 `due_date` 可暂空。
  - 补齐非空 `owner` + `due_date` 时自动置 `need_info=0`。
  - 校验 `plan_start<=due_date`。
  - 进入 `done` 或修改 `actual_date`/`result` 时，`actual_date` 与 `result` 必须非空。
- **risk 特有约束**：新建或原值非空时 `title`、`desc`（描述）非空；`due`（风险期限字段，若传）须为合法日期。若填写 `task_id`，该 task 必须存在；已填 `stage_id` 须等于任务阶段，未填则继承任务阶段/模块。
- **agenda 与任务完成联动**：
  - `task_ids`、`risk_ids` 为不重复且存在的对应 ID 数组。
  - `complete_work(task)` 定义：task 为 `done`，且 `owner`、`result`、`actual_date` 非空且 `actual_date==due_date`。
  - 新设 `completion_task_id` 要求本条 agenda 为 `done` 且被引任务满足 `complete_work`；有效引用置 `completion_task_pending=0` 并并入 `task_ids`。
  - agenda 为 `done` 且无有效完成引用时：首次进入 done、刚清引用或改动完成字段须非空 `done_date + conclusion`，并置 `completion_task_pending=1`。离开 `done` 清空引用和 pending。
  - 关联任务被重开（非 done）时：清除该任务引用、置 `completion_task_pending=1`，但 agenda 的 `status` 仍保持 `done`（当前实现不自动把 agenda 改回 open）。
- **进展（progress）**：`id` 长 1–160 字符且同记录内唯一，`body` 非空，`created_seq` 可整数。新增或修改进展须带有效非空 `date`；只有与历史完全一致的旧条目可保留空日期。
- **记录删除与重排**：通过 `/commands` 删 task/risk/agenda 不校验名称确认，直接物理删除并清关系、FTS、agenda 关联、写墓碑（与模块/阶段的名称确认规则不同）。
- **记录关系 `record_links`**：
  - 类型限 `related / depends / progress / next`。
  - 端点可写 `kind:id`、`from/to`（或 `src/dst`）、`src_kind` 等四字段；禁止自关联，端点必须存在。按 `(src_kind,src_id,dst_kind,dst_id,type,progress_id或'')` 去重。
  - 普通 `record_links` **不做环检测**（环检测只用于需求关系与导入时的需求边过滤）。
  - `progress_id` 只能为 null 或字符串；非空时须属于来源端的进展。
  - `depends` 语义为 src 依赖 dst：task 从非 done 转为 `done` 时，若前置依赖状态不在 `done/resolved/ignored`，且请求未带 `{type:'dependencies', id:task_id}` 确认，返回 409 `unfinished_dependencies`（`details` 含未完成依赖明细）。
- **列表查询 `/records`**：默认 `sort=order_no, order=asc, limit=50`（limit 范围 1–200），7 个白名单排序字段并附 `id` 同向次序；游标非法返回 400。`kind/status` 支持逗号多值；`date_from/date_to` 过滤 `due_date`。`archived` 不传不过滤；`0` 要求模块与阶段都未归档，`1` 表示任一归档。`q` 长度 ≥3 字走 FTS（标题/正文/owner），1–2 字仅 LIKE 标题。`include_facets=true` 才返回 facets；`group_by` 支持 `module/stage/status/owner`。（`filter_dsl.py` 编译器当前未被 `/records` 调用。）
- **本地保存前预检 `/precheck/local`**：领域硬校验错误为 `error`（`can_save=False`）；依赖未确认和完全同名标题仅为 `warning`（可保存）。相似记录相似度阈值 `≥0.55` 入选，最多返回 8 条。

源码依据：`app/domain_common.py`、`app/modules/records/domain/validators.py`（`validate_record`/`TASK_STATUSES`/`RISK_STATUSES`/`AGENDA_STATUSES`）、`app/modules/records/domain/agenda.py`（`complete_work`/`reconcile_agendas_for_task`）、`app/modules/records/domain/relations.py`（`validate_link`）、`app/modules/records/application/handlers.py`（`_reconcile_linked_agendas`/`delete_records`/`reorder_records`）、`app/modules/records/application/precheck_local.py`（`local_precheck`）、`app/modules/records/infrastructure/query.py`、`migrations/versions/v006_record_doing_status.py`。
