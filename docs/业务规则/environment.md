# 环境切换业务行为（第 8 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 8. 环境切换业务行为

- **可切换条件**：默认生产库为 `.runtime/db/board.sqlite3`（可被 `TM_BOARD2_DB` 或 `--db` 覆盖）。`start_board2.py` 固定以 `--env-managed` 启动。显式 `--db` 且未开 `--env-managed` 的实例 `switchable=false`，POST 环境切换返回 409 `environment_not_switchable`。
- **选择持久化**：环境选择原子写入生产库旁 `<生产库文件名>.environment`（内容 `production` 或 `test`，fsync 后替换，权限 0600）；文件缺失、软链或内容非法时回落 `production`。重启网页服务后仍生效。
- **测试库克隆规则**：测试库路径为 `<runtime根>/test-env/db/<生产库名>`（默认 `.runtime/test-env/db/board.sqlite3`），配置/备份等子目录按测试库位置隔离。首次切到测试库时在线复制生产库并校验；已有测试库仅复验、不重新覆盖。复制后给 task/risk/agenda 标题加 `T` 前缀（首字符非 `T` 时），清空 `job_queue`，把未发布 outbox 标记为已发布。
- **切换并发与原子替换**：`POST /api/v2/environment` 受 CSRF 校验（无额外口令），仅接受 `production`/`test`。有未完成 `/api/` 请求（不含 SSE `/events` 与环境接口自身）或正在切换时返回 409 `environment_busy`；切换期间普通 API 返回 409 `environment_switching`。成功后原子替换 `app.state.ctx` 并停止旧上下文服务。
- **生效范围**：切换只影响当前网页服务进程；CLI、独立进程和测试脚本不读 `.environment` 文件，仍按 `--db`、`TM_BOARD2_DB` 或默认库连接。响应带 `X-Board-Environment` 头，前端测试环境显示全局横幅。

源码依据：`app/bootstrap/environments.py`（`EnvironmentManager`/`clone_test_database`/`EnvironmentSwitchMiddleware`）、`app/api/environment.py`、`app/cli.py`（`_serve_env_managed`/`main`）、`start_board2.py`、`app/main.py`（`lifespan`）。
