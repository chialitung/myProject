# 周报生成、定稿、Proof 与邮件发送（第 6 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 6. 周报生成、定稿、Proof 与邮件发送

### 6.1 周口径、事实快照与自动选取

- **周口径**：周一为一周起点（`week_start = d - timedelta(days=d.weekday())`），窗口为 `[周一, 周一+6天]`。以 `report_date` 所在周为“本周”，输出上周/本周/下周三个 7 天窗口（共覆盖 report_date -7 至 +14 天）。
- **业务日期与回看标记**：`business_date` 优先取入参，其次取 `workspace_meta.business_date`，再回退 `report_date`。当本周早于业务日期所在周时标记 `retrospective=True`（回看当前数据重算，非历史快照）。
- **事实来源与统计**：`build_facts` 汇总未归档模块/阶段、全部记录及进展、`depends/next` 关系与报告上下文。模块进度为各非 `na` 阶段 `progress` 均值。未来 7 天到期任务取 `report_date <= due_date <= report_date+7` 且非 `done`（最多列 50 条）；未来 14 天到期未完成阶段同理。逾期未关闭指 `due_date < business_date` 且状态不在 `done/resolved/ignored`。
- **归周与自动选取**：未完成任务按计划完成日归周（逾期或早于业务基准日的未完成项归入“本周”持续跟进）；已完成任务按 `actual_date` 且须 ≤ 业务日期；无有效日期或完成日未到的已完成任务只告警不选取。每个时间组最多自动选 3 条工作项（优先里程碑、待决策、干净交付，受阻/逾期各保底 1 条）及每类风险（已解决/未解决）各最多 1 条。风险优先级从 `extra_json` 的 `priority/impact/severity` 读取映射：`high/critical/高/紧急→0`、`medium/中→1`、`low/低→2`（非独立校验列）。

### 6.2 Run、槽位、手改保护、定稿与产物

- **运行与 4 槽位**：每次 `create_run` 生成独立 UUID 的 `report_runs`（初始状态 `draft`），固定 4 个槽位：`overview`（总体概览）、`progress`（模块进展）、`risks`（风险与阻塞）、`next_plan`（下周计划），初始文本为本地骨架。同一 `report_date` 可建多个 run，不覆盖旧 run。创建接口支持 `Idempotency-Key`。
- **重新生成**：要求 `If-Match` 匹配 run 自身 `revision` 且状态非 `finalized`（定稿后返回 409）。重新读取最新事实重算 `scope_hash`，状态置 `ready`、`revision+1`；只有 `edited_by_user=0` 的槽位正文会被重写，手改槽位原文保留。
- **AI 外发与数字核对**：`use_ai=true` 必须同时传 `approve_external=true`，否则返回 409。LLM 只改写未手改槽位；输出若含事实集及允许范围（`0..31` 日期或比例百分数等白名单规则，见源码 `find_ungrounded_numbers`）之外的数字，对失败槽位重试 1 次，仍失败则回退本地骨架并把 `quality_review` 置 `review_required`（其余通过时 `passed`）。引用 ID 过滤为事实集子集。
- **手动编辑**：`PATCH slots/{slot_key}` 要求 `If-Match` 及 `narrative_md` 字符串（上限 20 万字符），写后 `edited_by_user=1`、槽位 `version+1`、run `revision+1`。`finalized` 后禁止 PATCH 和 generate（409）。
- **定稿与不可变产物**：要求 `If-Match` 且 `quality_review=='passed'`；传 `scope_hash` 不符返回 409；若 run 带 `model`（AI 生成过），用当前库数据重算事实比对 `scope_hash`，变化则返回 409 要求重新生成。通过后渲染自包含 HTML（CSP 限制脚本为内联哈希、禁默认源）并写同名 `.md`、`.json`（权限 `0600`），落盘后校验 SHA-256。文件名含新 `revision`（`v{n}`），产物按 `(run_id, artifact_sha)` 去重入库，初始 `send_status='not_sent'`。重复 finalize 已定稿 run（`If-Match` 相符时）幂等返回已有产物。
- **预览、下载与删除**：`/html` 优先返回最新产物文件，否则用当前槽位实时渲染预览（不覆盖手改）；下载产物校验 SHA-256 与账本一致。删除 run 删库行并清理 reports 目录下对应 `report-` 开头的 `.html/.md/.json/.eml` 文件。

### 6.3 Proof 令牌、导出与一键发送

- **Proof 令牌**：HMAC-SHA256 签名（`base64url(payload).base64url(sig)`，总长 ≤8192），密钥为沙箱 `config/proof-secret`（首次生成 32 随机字节，`0600`）。有效期 15 分钟（900 秒），过期返回 403 `proof_expired`；签名错误返回 403 `invalid_proof`；绑定范围不符返回 409 `proof_scope_mismatch`。
  - `eml` 绑定 `run_id`、签发时报告 `revision` 和 `artifact_sha`；`send` 额外绑定 `smtp_policy_hash` 和 `recipients_hash`。
  - 签发 proof 不要求 `If-Match`，而是把当时最新 revision 写入令牌；定稿或重新生成后旧 proof 因 revision 变化失效。令牌无一次性消费记录，防重靠产物 `send_status`。
- **导出 `.eml`**：必须 `confirm_send=false`（传 `true` 返回 422 提示走 `/send`），报告须 `finalized`，校验 `kind=eml` proof 和附件 SHA-256。收件人优先级：请求显式 `recipients` → `weekly_mail.json` 的 `recipients` → 产物 `recipient_snapshot` → SMTP `authorized_recipients` → 发件人自身。**导出 `.eml` 不校验授权白名单，也不改 `send_status`**。
- **一键发送前置**：必须周报邮件配置 `enabled=true`（否则 409）且 `confirm_send=true`。在 UoW 内校验：
  - 产物 `send_status` 必须为 `not_sent`（`sending/sent/failed/unknown` 一律返回 409 拒重发）。
  - run 已 `finalized` 且 `quality_review=='passed'`。
  - 收件人非空，`To+Cc` 去重并集（大小写不敏感）全部属于 SMTP `authorized_recipients`（否则 403 `recipient_not_authorized`）；若过滤 Cc 后 `To` 为空返回 422（至少 1 个非 Cc 收件人）。
  - `send` proof 校验通过。随后以条件 UPDATE 原子占位为 `sending` 并提交事务后才连接 SMTP。
- **发送前后复核与结果分类**：
  - 触网 DATA 前复查磁盘文件 SHA-256、`send_status` 仍为 `sending`、收件人快照及授权名单哈希、SMTP 指纹未变；任一不符置 `failed` 并返回 409 `pre_send_check_failed`。
  - `dry_run=true` 不发信，但也会把产物 `send_status` 置为 `sent`。SMTP 未配置置 `failed`（502）。
  - `SmtpMailer` 单次发送、从不自动重试。认证失败、明确 4xx/5xx 拒收、部分收件人拒收归为 `failed`；`SMTPDataError`、超时、断连、`OSError` 等未确认结果归为 `unknown`。SMTP 已接受但 DATA 后复核发现快照变化也置 `unknown`（`post_send_snapshot_changed`）。
  - **永阻塞规则**：`failed` 和 `unknown` 都不能重发；代码没有把它们复位为 `not_sent` 的接口，只能重新定稿或用新 run 产生产物再发。

### 6.4 SMTP 与周报邮件配置

- **邮箱规范化**：仅接受 ASCII 邮箱正则，长度 ≤254，禁止 `\r`、`\n`、`\x00`；统一转小写、去重并排序。支持逗号/分号/空白（含中文逗号分号）分隔字符串。无域名白名单，只按完整地址比对 `authorized_recipients`。
- **SMTP 配置**：存于当前库沙箱 `config/smtp.json`（`0600`）。`security` 限 `ssl/starttls/none`，端口 1–65535，主机名格式校验；密码可用环境变量 `TM_BOARD2_SMTP_PASSWORD` 覆盖（host/port/security/user/from 也有对应 `TM_BOARD2_SMTP_*` 环境变量优先）。密码与 `clear_password=true` 不能同时传。`smtp_policy_hash` 只由 `host(小写)`、`port`、`security(小写)`、`user`、`from_addr(小写)` 计算，改密码或改授权名单不改变该指纹。
- **SMTP 保存联动暂停提醒**：`PUT /settings/smtp` 保存时，仅当连接字段或密码实际变化，才把所有 `enabled=1` 的提醒计划批量置 `authorized=0` 并写暂停原因（已禁用的计划不处理；仅改 `authorized_recipients` 不触发此批量暂停）。
- **周报邮件单独设置**：存于 `config/weekly_mail.json`（`recipients`、`cc`、`enabled` 默认 `true`、自增 `revision`、保存时 SMTP 指纹）。`recipients` 为空时查询展示的 `effective_recipients` 回退 SMTP 授权名单；SMTP 指纹不同标 `smtp_changed=true`（仅提示，不直接阻止发送）。
- **当前实现注意（边界差异）**：`SmtpMailer.test_connection()` 只做握手/登录不发邮件，但当前 `app/api` 没有任何路由调用它（无对外测试连接接口）。提醒投递处理器 `handle_deliver` 只校验邮箱格式，**不检查 SMTP `authorized_recipients`**；授权名单强制校验只在一键发送周报处执行。

源码依据：`app/modules/reports/domain/weekly.py`、`app/modules/reports/application/facts.py`、`app/modules/reports/application/service.py`（`create_run`/`patch_slot`/`generate_run`/`finalize_run`/`issue_run_proof`/`export_eml`/`send_artifact`/`save_smtp_and_pause` 所在 plans 联动）、`app/modules/reports/application/narrative.py`、`app/modules/reports/application/proof.py`、`app/modules/reports/application/render.py`、`app/platform/mail/mailer.py`（`validate_email_address`/`normalize_recipients`/`smtp_policy_hash`/`classify_smtp_error`）、`app/modules/reminders/application/plans.py`（`save_smtp_and_pause`）。
