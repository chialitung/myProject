# 全局通用规则（第 1 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 1. 全局通用规则（ID、并发、幂等、删除、错误与沙箱）

- **ID 与基础标量**：业务整数 ID 须为 `int`（不含 bool）且在 `1..2^53-1`；项目固定 `id=1`。布尔标志只收 bool 或整数 `0/1`。日期严格 `YYYY-MM-DD`（需求 `proposed_at` 与 `created_at` 允许带时间并归一前 10 位）。请求 `Content-Length > 8 MiB`（8×1024×1024 字节）直接返回 413。
- **命名与字段别名**：常规 v2 API 使用 snake_case；`/home-board` 快照返回 camelCase。输入别名兼容：risk `description→desc`，agenda `type→agenda_type`，进展 `entry_date→date`。标题经过去 Markdown 标记/前缀清洗为纯文本。
- **单位工作（UoW）与 revision**：写操作走 `BEGIN IMMEDIATE`。只有发生业务写入、审计、outbox 或幂等记录时才提交一次，并将工作区级 `workspace_meta.revision` 加 1；纯只读事务不增 revision。任一异常整体回滚且 revision 不变。普通响应返回 `{"data":..., "revision":N}` 与 `ETag: "rev-N"`。乐观锁比对的是工作区 `revision`，不是单行记录版本。
- **`If-Match` 规则**：接受 `N`、`rev-N`、`"rev-N"`、`W/"rev-N"`。缺失返回 428 `precondition_required`；格式错误返回 400 `invalid_if_match`；与当前 revision 不一致返回 412 `revision_conflict`（响应带 `current_revision`）。记录/模块/阶段/视图 PATCH、删除、关系变更、重排、需求保存均强制；POST 新建不要求 `If-Match`，改用 `Idempotency-Key`。少数接口（如周报 run、看板偏好）比对各自 run/配置自身的 `revision`。
- **`Idempotency-Key` 规则**：长度 1–128 字符。请求哈希为规范化 JSON 请求体的 SHA-256。同键同体重放首次缓存响应及原 revision/ETag，不重复写库；同键不同体返回 409 `idempotency_key_reused`。导入 `apply` 中该键可选，传了才校验。
- **批量命令 `/commands`**：每批 1–20000 个 `ops`，整批原子提交（任一失败全回滚，无逐条失败明细），支持 `$临时ID` 别名引用同批新建实体。`save_requirement` 必须单独成批提交，不能与其他 op 混批。
- **删除、墓碑与归档**：删除默认是物理删行而非软删，并写 `tombstones(kind, entity_id, deleted_at, label)`、审计和 outbox；被删整数 ID 再次使用返回 409 `retired_id`，`id_alloc` 高水位只增不减。模块/阶段另有 `archived`（0/1）归档标志，归档保留数据、与删除独立。系统无通用回收站/恢复接口；仅 AI Copilot 提供对自身操作的补偿撤销。
- **审计与 Outbox**：`audit_log` 记录 `workspace_revision`、`actor`（默认 `user`）、`source`（默认 `ui`）、命令类型、实体与 `before_json/after_json`（UTC ISO 时间），与业务写同事务提交。`outbox_events` 与业务同事务落库，后台发布器默认每 0.2 秒拉取最多 200 条广播到 SSE 并标记 `published_at`；投递语义为至少一次，崩溃未标记会重发。
- **后台任务队列 `job_queue`**：入队幂等键命中直接返回已有 job id。默认 `max_attempts=3`，worker 默认总并发 8，AI 任务并发硬封顶 4（`min(4, job_ai_workers)`）。租约默认 15 秒、每 2 秒续期，续期失败触发取消事件。可重试失败按 `min(60, 2×2^(attempts-1))` 秒退避重排，超次数置 `failed`；启动时恢复过期租约（未超次数重排，超次数判失败）。未知 job 类型不重试直接失败。
- **统一错误与 CSRF**：错误包络固定为 `{"error":{"code","message","details","request_id"}}`；`details` 含 `current_revision` 时顶层附带 `revision`。FastAPI 参数校验错误统一为 422 `validation_error`（`details.fields[{field,code,message}]`）。常见 HTTP 映射：400 `bad_request`、404 `not_found`、405 `method_not_allowed`、413 `payload_too_large`、500 `internal_error`（不外泄堆栈）。非安全方法 `/api/` 请求必须同时带与 `tm2_csrf` Cookie 相等的 `x-csrf-token` 和 `X-Requested-With: XMLHttpRequest`，且 Origin（若有）host 与请求 Host 一致，否则 403 `csrf_failed`（`/healthz`、`/readyz` 豁免）。敏感 AI 接口默认按客户端 IP 使用内存令牌桶（容量 20、每秒补 1），耗尽返回 429 `rate_limited`。
- **沙箱、权限与绑定安全**：拒绝读取或写入 1.0 状态目录（`~/.local/state/tm-board/` 等）、项目 `.archive`、`.tm-board-update` 及根级旧库文件（403 `sandbox_violation`）。路径检查拒绝 `..` 段和符号链接路径段；私有目录 0700、文件 0600（FUSE/NTFS/exFAT 等视为权限不生效的文件系统可放宽检查）。`atomic_write` 使用同目录临时文件 + fsync + `os.replace`。CLI 仅允许绑定回环地址或 `localhost`、端口 1–65535，且禁用 1.0 端口 `8765`（默认 `18765`）。`/readyz` 要求 schema 版本 ≥ 代码最新版本且 `workspace_meta` 存在，否则 503。

- **AI 模型调用全屏等待遮罩**：前端在用户主动触发模型推理任务（会议分析、高级转写文本清理、材料提取任务、AI 深度预检、AI 字段审查、AI Copilot 计划与流式问答首段生成前、周报 AI 叙述生成）等待模型期间显示全屏遮罩（方案 H 神经网络自绘动画），并显示对应场景说明与已有进度/已等待时长。任务全部完成后遮罩自动消失，期间不关闭底层抽屉或编辑内容、不改变任何业务数据与提交流程；Escape 只被遮罩拦截而不关闭底层弹窗。快速完成（<350 ms）不弹遮罩；材料预算暂停、用户离开页面时遮罩关闭且后台任务不取消。纯本地计算、模型列表查询、资料库自动模糊搜索与内联流式正文已输出后的问答过程不弹该全屏遮罩，以保持「返回资料浏览」等既有控件可用。视觉、层级与无障碍契约见 [docs/ui/components.md](../ui/components.md)「AI 模型调用等待遮罩」。

源码依据：`app/domain_common.py`、`app/platform/db/uow.py`（`UnitOfWork`）、`app/platform/security/concurrency.py`（`parse_if_match`/`verify_if_match`）、`app/platform/security/idempotency.py`、`app/platform/security/csrf.py`、`app/platform/security/headers.py`、`app/platform/outbox.py`（`publish_pending`）、`app/platform/jobs/queue.py` 与 `runner.py`、`app/platform/sandbox.py`、`app/api/errors.py`、`app/errors.py`。
