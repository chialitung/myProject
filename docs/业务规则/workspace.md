# 工作区容器（第 2 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 2. 工作区容器：模块、阶段、未来模块与干系人

- **容器层级**：正式容器层级为「模块 → 阶段 → 记录（task/risk/agenda）」。任务的 `stage_id` 归属模块必须与 `module_id` 一致（`stage.module_id == module_id`）。
- **模块**：`name` 非空；`keyFeatures` 为单行字符串数组（strip 并去空项）；`archived` 默认 0；未给 `order_no` 取当前最大 + 1。模块 `kind='future'` 的未来模块名称限 1–100 字、未删记录中不区分大小写唯一；删除未来模块是软删（`deleted=1`）。
- **阶段**：`stage_key` 固定 7 类：`product`（产品设计）、`ui`（UI设计）、`fs`（FS编写）、`dev`（开发实施）、`st`（系统测试）、`uat`（用户验收）、`deploy`（部署上线）；`name` 为空取默认中文名。状态枚举：`not_started / in_progress / done / blocked / na`。`progress` 为有限数 0–100。日期须满足 `plan_start<=plan_end`、`actual_start<=actual_end`、`plan_start<=due_date`。
- **排期与归档规则**：新建阶段必须同时填写 `plan_start` 和 `plan_end`；编辑时若排期日期有变化，两个日期只能全填或全空，且改排期后自动置 `is_estimated=0`（不再视为估算）。归档仅切换布尔位，不改 status、不删数据。`list_modules`/`list_stages` 默认含归档项；模块树计数也含归档项。完成口径：task 为 `done`、risk 为 `resolved` 或 `ignored`、agenda 为 `done`。
- **模块/阶段删除确认与级联**：删除模块或阶段必须确认当前完整名称（通过 `acknowledgements` 或单删 `{name}` 传名）；缺失或不符返回 409 `confirm_deletion` 并附影响数量 summary。删模块会级联物理删除其子阶段、归属模块或这些阶段的全部记录、模块下需求，清理关系/FTS/关联并写墓碑；子阶段随父级删除免重复确认。`reorder_entities`（module/stage/task）要求给定 IDs 完整覆盖目标范围并从 1 连续编号（命令内 task `reorder_records` 只要求 ID 存在且不重复，写 0..n-1）。
- **干系人**：`name` 非空，`enabled` 默认 1；删除为硬删、写墓碑，不要求名称确认。干系人邮箱可用于提醒收件人合并（见 [第 7 节](reminders.md)）。

源码依据：`app/modules/workspace/domain/validators.py`、`app/modules/workspace/application/handlers.py`（`create_module`/`create_stage`/`delete_modules`/`delete_stages`/`reorder_entities`/`delete_stakeholder`）、`app/modules/requirements/application/future_modules.py`、`app/modules/workspace/infrastructure/repository.py`（`cascade_delete_targets`）、`app/modules/workspace/queries.py`。
