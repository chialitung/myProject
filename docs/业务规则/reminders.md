# 提醒计划、模板与投递防重（第 7 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 7. 提醒计划、模板与投递防重

- **调度计划**：`kind ∈ {daily, weekdays, custom}`；`time` 严格 `HH:MM`；`timezone` 为合法 IANA 时区（默认 `Asia/Shanghai`）；`custom` 须给非空 `days`（整数 1–7，周一=1），`weekdays` 为周一至周五。
- **自动执行授权条件**：只有 `enabled=1 AND authorized=1 AND pause_reason=''` 的计划进入自动 `tick`。`enabled` 或授权变化走 `PATCH`。修改收件人范围字段（`recipients/emails/recipient_stakeholder_ids/roles`）若未同时传 `reauthorize=true` 会自动暂停授权；仅改模板/时间/类型不会暂停。恢复授权须显式 `reauthorize`（或 PATCH 传 `reauthorize=true`）。`If-Match` 校验针对工作区 revision。
- **到期判定与 tick**：`is_due_now` 把 UTC 当前时间换算到计划时区，取本地日期为 `slot_date`；当天匹配调度星期且本地 `HH:MM >= schedule.time` 即到期（到期后当天内重扫仍算到期，靠幂等键防重）。后台守护线程默认每 15 秒执行一次 `tick_reminders`。手动 `/tick` 可传 `business_date/slot_date`、`time` 覆盖判定；若指定 `business_date` 与本地今天不同且未指定 `force_time`，视为整天到期。
- **收件人与匹配记录**：收件人由 `scope.recipients` + `scope.emails` + 启用状态干系人（按 `recipient_stakeholder_ids` 或 `roles`）邮箱合并去重排序；无有效收件人跳过。匹配记录按 `scope.kinds`（默认 `task/risk`，不含 `agenda`）排除 `done/resolved/ignored`；仅当 `scope.due=="overdue"` 时追加过滤 `due_date IS NOT NULL 且非空 且 due_date < slot_date`，非 overdue 分支不额外限制 `due_date`；统一按 `COALESCE(due_date,'9999') ASC, id ASC` 排序，最多取 50 条。**当前没有“提前 N 天提醒”参数**。
- **幂等去重 vs 手动立即运行**：自动 tick 用确定性幂等键 `sha256(plan_id|slot_date|recipient)`，`INSERT OR IGNORE` 写入 `reminder_deliveries` 与 `job_queue`，同一计划同一日期同一收件人最多自动入队一次。手动 `run-now` 须 `confirm=true` 且计划已授权未暂停（不要求 `enabled=1`），幂等键额外拼 UUID，因此**手动立即运行不受同日去重限制**。`preview` 只读渲染不发信。
- **模板变量与限制**：支持 `{{var}}` 和 `{var}` 两种写法，未识别变量原样保留。变量有 `project`、`date`/`slot_date`、`count`、`items`（前 50 条列表文本，空则“无匹配条目”）、`plan_name`、`open_tasks`（`todo/doing` 任务数）、`open_risks`（`open` 风险数）、`overdue`（逾期数）。标题禁换行并截断至 200 字；正文禁 NUL、换行归一为 `\n`、截断至 8000 字；正文模板为空用内置摘要模板。内置 3 个预设模板（近期到期：工作日 09:00；逾期：daily 09:30 带 `due=overdue`；风险：周一/三/五 16:00）不可改/删（可 `clone=true` 另存）。
- **投递状态机与崩溃恢复**：处理器按 `idem_key` 查 `reminder_deliveries`：
  - 已为 `sent`、`unknown`、`skipped_unauthorized`、`failed_no_smtp`、`failed` 时直接短路返回，绝不重复发信。
  - 发现上次遗留状态为 `sending`（进程中断或租约过期重投）：立即改为 `unknown` 并记“上次投递中断，发送结果未知”，**绝不再发**。
  - 正常路径在 UoW 内复核计划仍授权未暂停（非手动任务还要求 `enabled=1`），不符置 `skipped_unauthorized`；否则先置 `sending` 提交，再读最新数据渲染并发信。
  - 无 SMTP 置 `failed_no_smtp`；发送异常按 `classify_smtp_error` 置 `unknown` 或 `failed`，同样不自动重发（尽管 job 层写 `max_attempts=3`，业务 handler 对已非 queued 终态幂等短路）。成功才置 `sent` 并写 `sent_at` 和正文 SHA-256。展示用投递元数据存 `delivery_meta.json`（最多保留 600 条，不作防重依据）。
- **当前实现注意（测试环境调度差异）**：网页切换进测试库时 `start_scheduler` 强制为 `False`（仅生产库启动定时扫描，但 outbox 发布器与 job runner 仍启动）；但若在测试环境重启整个服务且 `start_background=True`，lifespan 也会启动提醒扫描（发信仍受投递授权与 `enabled` 约束）。周报发送会校验授权名单，而提醒投递不校验授权名单。

源码依据：`app/modules/reminders/application/schedule.py`（`validate_schedule`/`is_due_now`）、`app/modules/reminders/application/delivery.py`（`tick_reminders`/`run_plan_now`/`handle_deliver`/`delivery_idempotency_key`）、`app/modules/reminders/application/plans.py`（`update_plan`/`reauthorize_plan`/`validate_template`）、`app/modules/reminders/integration.py`（`register_reminder_jobs`）、`app/api/reminders.py`、`app/api/reminder_templates.py`、`app/main.py`。
