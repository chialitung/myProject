# AI 门禁、预算与 Copilot（第 9.1–9.4 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 9. AI 门禁、预算、字段复核与材料整理应用（9.1–9.4）

### 9.1 配置、密钥与地址安全（SSRF）

- 配置存于各数据库沙箱 `config/ai.json`（0600）。默认 `enabled=True`、`provider=deepseek`、`model=deepseek-flash`、`base_url=https://api.deepseek.com`，输入/输出费率 2/8 元/百万 token。可选 provider 名称：`deepseek/local/openai_compatible/custom/fake/replay`。
- API Key 优先取配置文件，其次环境变量 `TM_BOARD2_DEEPSEEK_API_KEY`（`scripts/env.sh` 会清理非 2.0 前缀的同名旧变量）；接口只返回是否已配及来源，不回显明文。网关要求 `enabled=True` 且模型名非空；非回环地址必须有 Key，否则返回 409 `ai_not_configured`。
- `local` provider 的 `base_url` 仅允许回环地址。URL 只允许 http/https，禁止内嵌账号密码；非 IP 域名须在 `api.deepseek.com` 与用户 `allowed_hosts` 并集白名单内（`allowed_hosts` 只收纯域名）；解析结果及 IP 字面量拒绝私有、链路本地、保留、组播地址（允许回环）。
- **当前实现注意（provider 分支）**：`get_ai_provider` 只区分 `local` 与其余分支；`openai_compatible/custom` 以及配置里的 `fake/replay` 都会构造 `DeepSeekProvider`（空 model 回退 `deepseek-flash`）。仅在 `ai.json` 里写 `provider=fake/replay` 不会切换离线适配器。离线 `FakeProvider`/`ReplayProvider` 通过代码注入 `ctx._ai_provider`/`AiGateway(provider=...)` 或设置环境变量 `TM_BOARD2_AI_SCRIPT_FILE` 生效（二者 `is_network_provider=False`，不发网络请求）。

### 9.2 外发许可与分层测试库门禁

- **外发默认拒绝**：外部目标（非回环 URL 或适配器声明外发）要求请求显式 `allow_external=True`，否则抛 409 `external_consent_required`。该检查在缓存读取和 HTTP 之前执行，缓存命中也不能绕过；创建材料任务先 `preflight`，失败不入队。回环模型不需要外发许可。设置页连接测试单独要求 `confirm_external=true`（未传返回 403）。字段复核、预检、Copilot、材料任务默认均为 `allow_external=False`。
- **分层分析（layered）额外门禁**：仅限环境管理器为 `test` 且数据库路径不是默认 `.runtime/db/board.sqlite3`（`_require_material_test_db`）；模型字面量必须为 `deepseek-flash`，地址必须为 `https://api.deepseek.com`（可带 `/v1`），联网调用要求输入/输出费率均为正有限数。普通 v11 同步分析（`run-sync`）不走分层测试库限制，但同样先过网关 `preflight` 与外发许可。

### 9.3 预算、并发、限流、暂停/恢复/取消与账本

- **预算预估与超支**：任务级 `max_tokens`、`max_cost_yuan` 可空（不限）。预检按字符数 `ceil(len/1.5)` 估输入 token，加 `req.max_tokens` 与配置费率估费用；已用量含 `settled` 实际值与 `reserved/unsettled` 的预留/估算值。预估超 token 上限，或费用超上限/已用费用已达上限时：在事务内将任务改为 `paused_budget`、清租约、发 `job.changed`，抛 409 `budget_exceeded`，不发本次 HTTP。
- 工作线程退出时只能取消仍由本次租约持有的运行中任务。预算暂停释放租约后，旧线程的退出信号不得覆盖暂停状态。用户仍可主动取消暂停任务。
- **恢复与取消**：`resume` 对任何非 `running` 状态（运行中返回 409）重新置 `queued`、`attempts=0`、清租约和错误；可累加 `extra_budget_yuan/extra_tokens`，也可重设 `max_cost_yuan/max_tokens`。`cancel` 可将 `queued/running/paused_budget` 置 `cancelled` 并触发取消事件；重试前发现已取消/暂停即停止。
- **并发、限流与重试**：`JobRunner` 总线程默认 8，`ai.*` 并发限 1～4（默认 4）；材料分块 asyncio 信号量 4、补漏信号量 2。外部模型令牌桶容量 30、每秒补 0.5（持续 30 次/分钟），超限视为可重试错误。材料任务创建接口限流容量 20、每秒补 1。网关默认可重试错误（429、5xx、超时）最多尝试 2 次；分层分析遇网络/超时错误直接把预占改 `unsettled` 且不自动重试。
- **账本与缓存**：每次 HTTP 前先提交 `reserved` 账本；成功按实际 token 结算并写 `ai_cache`；失败最终释放为 `released`。`finish_reason=length` 或根结构非法仍结算账本但不写正常响应缓存。启动恢复把非运行任务的 `reserved` 改为 `unsettled`、对应 `running` 步骤改为 `needs_review`，不自动重复发起付费调用。缓存命中不发 HTTP、不记新预占；缓存键包含模型、地址、采样参数、prompt 版本与正文、Schema、输入和 `max_tokens`，任一变化即失效。已完成块 `ai_job_steps` 按块哈希复用。

### 9.4 字段复核、保存前预检与 Copilot

- **字段复核只给建议不写库**：支持 task/risk/agenda/requirement 固定字段矩阵。标题输入 ≤200 字（可空但须带非空参考上下文），正文字段非空且 ≤8000 字，每个参考字段 ≤2000 字。标题建议清洗为单行纯文本且 ≤40 字；空标题最多生成重试 2 次，其余 1 次。建议 `issue` 限措辞/逻辑/歧义/缺失，由用户决定是否替换。
- **保存前预检与润色判定**：本地预检始终纯本地；`use_ai=False` 只返回本地结果。单条深检只附 Top 8 相似记录摘要；批量预检先本地排序存疑项，仅取 Top `top_k`（默认 8，限 1～10）合并为 1 次模型调用，无存疑项 0 次调用。返回的 `field_patch` 仅为建议，不自动落库。`polish_only` 要求仅改字符串，且数字集合、书名号/引号/方括号短语、英文标识集合完全不变；否则强制改标 `business_change` 并记 `forced_change_kind`。
- **Copilot 问答与计划**：问答只用只读工具，最多 5 轮、每轮最多 4 个工具调用（达上限用已有结果作答并注明）；`[ref:...]` 未在本次工具返回中出现的会被移除。ActionPlan 先逐项 SAVEPOINT dry-run 后整体回滚，标 `ready/conflict/invalid`；可执行目标限 task/risk/agenda/module/stage 的增改删及 link/unlink。
- **ActionPlan 应用与撤销**：计划只缓存在进程内存（按库路径隔离，TTL 1800 秒、上限 256 份，重启即失）。应用须 `If-Match`、幂等键且只执行 `selected_item_ids`；更新字段若在计划生成后已被改动则跳过（`revision_conflict`），单项失败用 SAVEPOINT 隔离，审计 `source='ai_copilot'`。撤销是补偿操作：恢复变更前字段；新建撤销对 task/risk/agenda 做删除，module/stage 新建撤销拒绝并提示人工处理。**后端无“5 分钟撤销时限”校验**，5 分钟仅为前端/设计约束。

源码依据：`app/modules/ai/config.py`、`gateway.py`（`preflight`/`_budget_precheck`/`complete_structured`/`recover_stale_reservations`/`compute_cache_key`）、`providers.py`、`field_review.py`、`adjudicator.py`、`evidence.py`、`pipeline/precheck.py`、`pipeline/copilot.py`、`pipeline/material.py`、`command_bus.py`、`app/api/ai.py`（`apply_material`/`material_review_preview`/`_require_material_test_db`）、`app/api/settings_ai.py`、`app/modules/ai/material_matching.py`（`preview_token`）、`app/modules/ai/material_history.py`、`app/platform/http/ssrf.py`。
