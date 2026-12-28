# 项目进展看板 2.0

AI 原生的本机项目管理与复杂视图工作台。后端 FastAPI + SQLite（标准库 `sqlite3` 持久层，WAL），前端 Vue 3 + Vite 预编译产物。自更新默认关闭（`update_enabled=false`），升级仅通过离线整包完成。

## 与 1.0 的隔离红线

- 2.0 默认只监听回环地址 `127.0.0.1:18765`（`TM_BOARD2_PORT` 或 `--port` 可改）。**禁止**使用 1.0 端口 `8765`，禁止绑定非回环 IP。
- 2.0 的所有数据库、配置、日志、备份、导出、锁、XDG 与临时文件默认都在本目录 `.runtime/` 下。
- 启动器与 `start-linux.sh` 启动子进程前会剥离 1.0 环境变量（`TM_BOARD_DB`、`TM_BOARD_*`（非 2.0）、`DEEPSEEK_API_KEY`、`TM_SMTP_*`），并把 `XDG_STATE_HOME` / `XDG_CONFIG_HOME` / `XDG_CACHE_HOME` 和 `TMPDIR` 指向沙箱子目录。
- `app/platform/sandbox.py` 硬编码黑名单拦截 1.0 的 `~/.local/state/tm-board/`、`.archive/`、`.tm-board-update/` 等路径。
- 从 1.0 迁移数据只接受用户手工导出的离线 SQLite 备份或 JSON 快照；硬守卫拒绝直接读取 1.0 运行库（含 `~/.local/state/tm-board/` 下任何文件），源库以 SQLite URI `mode=ro&immutable=1` 只读打开。

## 默认目录说明

| 路径 | 用途 |
|---|---|
| `.runtime/db/` | 默认 2.0 SQLite 数据库（默认库 `.runtime/db/board.sqlite3`） |
| `.runtime/logs/` | `service.log`（按 5MB×3 轮转）、运行日志 |
| `.runtime/backups/` | 每日备份 `backup-YYYY-MM-DD.sqlite3`（保留最近 7 份成功备份）、在线备份 `backup-*.sqlite3`、导入/迁移前自动备份 `pre-import-*` / `pre-migrate-*` |
| `.runtime/config/` | AI 配置（`ai.json`，0600）、proof HMAC 密钥（0600） |
| `.runtime/exports/` | JSON / XLSX 导出与下载目录 |
| `.runtime/locks/` | 服务互斥锁 `service.lock` |
| `.runtime/xdg/` 与 `.runtime/tmp/` | 沙箱内 XDG 目录与临时目录 |
| `app/static/dist/` | 预构建前端产物（离线包直接携带，无需 Node） |

若数据库不在 `.../db/` 目录命名结构下，`paths_for_db` 会在其所在目录的 `sandbox_runtime/` 下建立上述隔离子目录（测试隔离依赖此行为）。

## 工具链路径（本机开发环境）

- Python 虚拟环境（原生 ext4）：`/home/chialitung/.local/share/tm-board2-dev/venv`（解释器 `bin/python`，Python 3.12）。
- Node 22：`/home/chialitung/.workbuddy/binaries/node/versions/22.22.2/bin`（仅前端构建需要，运行整包不需要 Node）。
- Chrome：`/usr/bin/google-chrome`（Playwright 测试使用，`--no-sandbox`）。
- 前端原生盘构建沙箱：`~/.cache/tm-board2-build/web`（由 `scripts/build_web.py` 同步源码并构建后拷回 `app/static/dist/`）。

## 启动命令

Linux（推荐入口，纯 Bash，支持含中文/空格路径）：

```bash
./start-linux.sh
# 自定义端口：TM_BOARD2_PORT=18780 ./start-linux.sh
```

或直接使用 Python 监督器（守护、探活、退避重启、日志轮转、锁互斥）：

```bash
python3 start_board2.py --port 18765
# 调试单进程（子进程异常退出不自动拉起）：
python3 start_board2.py --once
```

Windows 11 入口：`start-windows.bat`（双击或命令行运行，读取 `TM_BOARD2_VENV` 或 `.venv\Scripts\python.exe`）。**注意：Windows 11 真机未验证**（仅做了 CRLF 与静态结构检查）。

## 开发、测试与前端构建

先加载统一环境（设置 `TM_BOARD2_ROOT`、`TM_BOARD2_VENV`、`XDG_*`、`TMPDIR` 并清洗 1.0 环境变量）：

```bash
source scripts/env.sh
"$TM_BOARD2_VENV/bin/python" -m pytest --basetemp="$TMPDIR/pytest" tests/ -q
"$TM_BOARD2_VENV/bin/python" scripts/check_boundaries.py
"$TM_BOARD2_VENV/bin/ruff" check app tools release tests

# 前端类型检查 + 单测 + vite 构建（在原生盘沙箱执行）
"$TM_BOARD2_VENV/bin/python" scripts/build_web.py
```

## CLI 命令

统一入口：`python -m app [--db <sqlite路径>] <子命令>`。

- `serve --host 127.0.0.1 --port 18765 [--no-jobs]`：启动 API 服务（拒绝 8765 与非回环地址）。
- `backup <目标文件>` / `restore-check <备份文件>`：在线备份与只读恢复校验。
- `daily-backup [--keep 7]`：生产库每日备份（`--db` 显式指定生产库绝对路径）。按本地日期生成 `backup-YYYY-MM-DD.sqlite3` 到 `<runtime>/backups/`（兼容网页备份列表、下载与校验接口）。同日已存在且校验通过则跳过重备并复验；新备份通过完整性与外键校验后才原子发布，随后按日期倒序只保留最近 7 份成功的每日备份（不触碰手动备份与 `pre-*` 快照），失败时不删除任何旧备份。
- 宿主机每日定时器：`~/.config/systemd/user/tm-board2-production-backup.timer` + `.service`（每天 03:00 本地时间，`Persistent=true` 错过补跑），`ExecStart` 固定指向 2.0 生产库绝对路径，不随网页环境切换变化。与 1.0 的 `tm-board-production-backup.timer` 相互独立。
- `jobs-tick [--send]`：手动触发一次到期提醒扫描（默认不真实发信）。
- `export-json <目标.json>`：导出 2.0 snake_case 全量快照（含 `schema_version`、模块/阶段/三类记录/关系/需求池）。
- `migrate-from-backup`：1.0 离线备份或 JSON 迁移到 2.0 目标库。默认即 dry-run，只有加 `--execute` 才真正写入。

```bash
# 1.0 离线备份 dry-run（只输出报告，不创建/修改目标库）
python -m app --db /path/to/target.sqlite3 migrate-from-backup --from-backup /path/to/v1-backup.sqlite3

# 正式执行（写入全新 .importing-<pid> 临时库，全部校验通过后原子替换目标；既有目标先备份）
python -m app --db /path/to/target.sqlite3 migrate-from-backup --file /path/to/v1-backup.sqlite3 --execute --report report.json

# 1.0 camelCase JSON 或 2.0 snake_case 导出包迁移
python -m app --db /path/to/target.sqlite3 migrate-from-backup --from-json /path/to/export.json --execute
```

### 迁移字段与 ID 映射策略

- 字段映射遵循 `docs/重构方案.md` §4.1（初版迁移设计基线）：`stageKey→stage_key`、`moduleId→module_id`、`dueDate→due_date`、`proposedAt→proposed_at` 等；风险 `description/desc` 统一为 `desc`，事项 `type` 映射 `agenda_type`，`target_version` 映射 `version`。
- 1.0 的 `shape` 列是字段存在性元数据（`fields/bool/blank`），真实值在各列、`legacy_extra` 和子表中；迁移器按 1.0 `mapper.py` 的 `pack/unpack` 语义还原 camelCase 行，同时兼容 `shape` 存完整 JSON 的合成备份。
- **跨 kind ID 冲突**：2.0 的 `records.id` 是 task/risk/agenda 共享的全局整数命名空间。1.0 各表独立编号（如 `task:1` 与 `risk:1` 都是 1）。迁移器为每条记录维护 `id_map[(kind, old_id)] -> new_id`：不冲突且不在墓碑/现有 ID 中的原 ID 优先保留；冲突或已退役的分配高于全部原 ID 与 `id_alloc` 的单调新 ID。所有外键（`module_id`、`stage_id`、`task_id`、`completion_task_id`、`task_ids`、`risk_ids`）、关系边 `from/to`、`sourceProgress.record` 端点全部经 `id_map` 重写，关系两端类型严格一致（无孤儿、无跨 kind 误指）。
- 模块和阶段分别使用各自的 ID 空间映射（报告键为 `module:<old>`、`stage:<old>`）。同时把 1.0 `sequences` 高水位纳入 `id_alloc.next_id` 下限，保证后续自增不复用 1.0 已分配过的序号。
- **历史数据校验与 issue 报告**：先用 2.0 领域校验器 `validate_record` / `validate_stage` / `validate_item` / `validate_link` 校验。仅违反「新增/编辑校验规则」而 SQLite DDL 允许保留的历史行（如历史阶段缺排期、历史任务缺完成结果等）按**原值保留**写入并在 `data_issues` 逐条报告 `{kind, old_id, field, reason, action: "preserved_legacy_value"}`，绝不伪造完成日期或结果；触发 DDL CHECK/NOT NULL/引用硬约束的行（如非法状态枚举、未知 `stage_key`）显式剔除并报告 `action: "excluded"`，计数对比满足 `imported + excluded == source`。历史缺日期进展保留正文、原日期字符串或空串写入 `entry_date` 并报告 issue（不编造日期）。
- API 导入：`POST /api/v2/import/preview`（纯内存预检，不写业务表）与 `POST /api/v2/import/apply`（需 `If-Match`，支持 `Idempotency-Key`）。`merge` 按「名称+code」复用已有模块、按「模块+名称」复用阶段、记录追加新 ID；`replace` 需 `confirm_replace=true`，先把现有全部 ID 写入 `tombstones` 再清空业务表导入，新旧 ID 不会冒充。每次 apply 前自动在线备份当前库。

## 数据管理 API

路由位于 `app/api/data_mgmt.py`（`router` 自带 `/api/v2` 前缀，由组合根挂载）：

- `POST /api/v2/import/preview`、`POST /api/v2/import/apply`
- `POST /api/v2/backups`（在线备份并校验、算 SHA-256）、`GET /api/v2/backups`
- `POST /api/v2/backups/restore-check`（`{file_name}`，严格正则校验拒绝 `/`、`\`、`..`）
- `GET /api/v2/backups/{file_name}/download`（同正则 + 非软链 + 单链接数校验，`application/octet-stream`）

## 离线整包与发布核验

白名单与核验工具：

```bash
# 白名单清单（含 app/static/dist 预构建产物显式枚举；.gitignore 本地忽略 dist 但整包包含它）
python tools/verify_release.py --list

# 核验本地文件存在性、UTF-8/LF、大小、敏感正则、反向完整性（磁盘上所有 app/**.py 与 migrations/**.py 必须在 GROUPS 中）
python tools/verify_release.py --files

# 打包并解包到全新原生 ext4 临时目录做冷启动冒烟（/readyz、首页 HTML、主 JS、建模块/阶段/记录并读回、在线备份）
python release/build_package.py --verify-unpack
```

- 产物：`release/tm-board2-2.0.0.tar.gz` 与 `release/package-report.json`。压缩包采用**平铺根目录**（`app/...`、`start_board2.py`、`SHA256SUMS` 等直接在归档根下），解压到任意全新空目录即可直接运行。
- 包内自带 `SHA256SUMS`（逐文件原始字节 SHA-256），可用 `sha256sum -c SHA256SUMS` 或 `python tools/verify_release.py --files` 核验。硬排除 `.runtime`、`.artifacts`、`tests`、缓存、数据库、私钥和配置文件。
- 目标机器首次运行：`tar -xzf tm-board2-2.0.0.tar.gz -C /path/to/empty-dir`，准备依赖虚拟环境（可用 `uv venv` + `uv pip install -r requirements.lock` 或指定已有 `TM_BOARD2_VENV`），然后 `./start-linux.sh` 或 `python3 start_board2.py`。

### RSA 签名清单（可选，用于离线完整性签名而非联网自更新）

离线整包默认使用包内 `SHA256SUMS` 做完整性校验。如需对运行文件清单做 RSA 签名（PKCS#1 v1.5 + SHA-256，调用系统 `openssl dgst`），使用 **2.0 专用密钥**（存放于项目目录外，权限 `0600`）：

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out /path/outside/project/v2-signing.pem
chmod 600 /path/outside/project/v2-signing.pem
python tools/make_update_manifest.py --version 2.0.0 --key /path/outside/project/v2-signing.pem

# 验签（从私钥导出公钥后）
openssl pkey -in /path/outside/project/v2-signing.pem -pubout -out /path/outside/v2-public.pem
python tools/verify_release.py --verify-manifest release-update.json --pubkey /path/outside/v2-public.pem --check-runtime-hashes
```

`RUNTIME` 签名范围为全部运行代码、迁移、静态产物、锁文件和启动器（不含 README、`tools/` 工具自身与 manifest 自身）。工具**不会**自动使用 1.0 正式签名私钥，避免信任混淆；2.0 运行期不联网自更新。


## 运行状态与验收报告补充（2026-12-22）

- 2.0 初版建设验收总报告见 `docs/2.0验收总报告.md`（2026-12-22 时点快照，含实测性能、AI 离线评测、安全矩阵、打包核验与未验证边界清单）。报告成稿时 2.0 位于子目录 `myProject2/`，现已平移至项目根目录，文中 `myProject2/` 路径对应现根目录。
- 浏览器测试注意：Chrome 的 `--user-data-dir` 不能放在本数据盘 FUSE 目录上（会触发浏览器 SIGTRAP）。直接手写 Playwright 脚本时请设 `TMPDIR=/tmp`（或使用 `tests/e2e/conftest.py` 的 `browser` fixture，它已处理此问题）；业务数据库和项目运行状态保存在项目根目录 `.runtime/` 内。
- 停止本机常驻的 2.0 守护服务：读取 `.runtime/locks/service.lock` 中的守护进程 PID（flock 锁文件首行写入守护 PID）与 `/readyz` 返回的 `pid`（业务进程 PID），向守护 PID 发 `SIGTERM`（守护进程会清理子进程并释放锁）；切勿向 1.0 的 8765 端口进程发信号。
