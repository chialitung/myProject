# 导入导出、备份恢复与离线升级（第 11 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 11. 导入导出、备份恢复与离线升级

### 11.1 导出与导入格式映射

- **导出**：网页 `POST /api/v2/exports/json|xlsx` 读一致 revision 快照并原子写入全局 `.runtime/exports/`（不走各库独立 exports_dir，生产/测试导出共用该目录）；下载文件名限 `[A-Za-z0-9][A-Za-z0-9_.-]*.(json|xlsx)` 且拒绝软链。CLI `export-json` 限 `.json` 后缀，fsync 后原子替换并设 0600。
- **JSON 快照与格式识别**：快照含 `schema_version=1`、`revision`、项目、模块、阶段、干系人、三类记录、关系与需求池（同时输出 snake_case 与部分 camelCase 键）。含 `schema_version/requirement_pool/record_links/saved_views` 或 snake_case 字段判为 v2，否则判为 1.0 camelCase。`modules`、`stages` 必须是数组，且 `tasks/risks/agenda` 至少一个为数组，否则 422 `validation_error`。
- **字段映射**：`moduleId→module_id`、`stageKey→stage_key`、`dueDate→due_date`、`target_version/targetVersion→version`、`orderNo→order_no`；risk `description` 补 `desc`、agenda `type` 补 `agenda_type`；项目固定 `id=1`。
- **1.0 SQLite 离线备份源安全**：源必须是普通文件、非软链、硬链接数为 1、16 字节 SQLite 头匹配，且禁止位于 `~/.local/state/tm-board` 等 live 路径（403 `live_backup_forbidden`）；以 `mode=ro&immutable=1` 只读打开，读取前后 SHA-256 变化返回 409 `source_changed`。目标不能是软链或与源相同；JSON 源同样拒绝软链。

### 11.2 API 导入 merge/replace 与 CLI 离线迁移

- **预览与模式**：`preview` 不写库、不建备份，返回计数、ID 复用、冲突（最多 200 条 detail）与最多 100 条 diff。`apply` 支持 `merge`（默认）/`replace`；`replace` 必须 `confirm_replace=true`（否则 409 `replace_confirmation_required`）。
- **merge 与 replace 规则**：
  - `merge` 按 `(name, code)` 复用正式模块、按 `(映射后 module_id, name)` 复用阶段；记录总是分配新 ID 追加（不复用原记录 ID）。
  - `replace` 先把现有模块、阶段、记录 ID 写入 `tombstones` 再物理删行业务行；源记录/模块/阶段若撞上现有或墓碑 ID 则分配新 ID。
  - `replace` **不清 `stakeholders` 和 `saved_views`**；导入写入也不落这两类数据（只更新项目名/描述/起止日期并插入模块、阶段、记录、关系、需求）。
- **ID 命名空间**：`records.id` 由三类记录共享命名空间。`id_map` 键为 `module:<old>`、`stage:<old>`、`task/risk/agenda:<old>`、`requirement:<old>`。新 ID 大于当前最大值、`id_alloc` 高水位、墓碑与源最大 ID，并吸收源 `sequences` 下限；需求 ID 冲突加 `-m<N>` 后缀。外键、`from/to`、进展引用均按 `id_map` 重写。
- **脏数据处置**：仅违反领域编辑规则但 DDL 可存的行原值保留并记 `preserved_legacy_value`；非法状态、`stage_key`、进度越界（非 0–100）、缺所属模块、源内重复 ID 等记 `excluded` 剔除。关系端点无效/重复/自环记 `skipped_link`（需求关系额外做成环边过滤，见 `_filter_req_cycles`）。历史记录进展非法日期保留原字符串或空串、不编造日期。
- **原子提交**：`apply` 在同一 UoW 内完成清表/插入、`id_alloc` 更新、审计、outbox 和幂等结果保存，异常整体回滚。导入在 UoW 外先做缓存命中和 `If-Match` 检查、再建导入前备份、进 UoW 后复查；因此并发竞态或后续导入失败时可能已留下一份 `pre-import` 备份文件。
- **CLI `migrate-from-backup`**：必须二选一指定 `--from-backup` 或 `--from-json`。默认 dry-run（`--dry-run` 优先于 `--execute`）：仍会建临时库 `<target>.importing-<pid>.sqlite3` 导入并做完整性、外键、孤儿关系、行数（`imported+excluded==source`）、canonical SHA-256、`id_alloc.next_id > MAX(id)` 校验，最后删临时文件且保证目标 SHA 不变。`--execute` 校验全过才执行：既有目标先备份 `pre-migrate-*` 并复验，再 `os.replace` 原子替换；失败不改既有目标。

### 11.3 备份、保留与恢复校验

- **手动与导入前备份**：`POST /api/v2/backups` 生成 `backup-YYYYMMDD-HHMMSS-<8hex>.sqlite3`（UTC）；导入前生成 `pre-import-<同格式>-<6hex>.sqlite3`，均存 `<对应库 runtime>/backups/`。用 SQLite backup API（源只读连接）创建，必须通过 `integrity_check='ok'` 且 `foreign_key_check` 为 0（`verify_database`）；导入前备份校验失败直接中止导入。网页手动备份**不做自动份数清理**。
- **每日备份**：文件名 `backup-YYYY-MM-DD.sqlite3`（本地日期），`keep` 默认 7 且必须 ≥1。同日已有文件校验通过且 `schema_version` 与源一致则跳过重备（`verified-existing`）但仍执行清理；否则写临时文件、校验后原子替换。仅在成功或复用已验证文件后按日期倒序保留最近 `keep` 份；清理只匹配 `backup-YYYY-MM-DD` 常规文件，不动手动备份与 `pre-*`。应用内无定时触发器，由 CLI `daily-backup` 或外部定时器触发。
- **网页列表与 `restore-check` 限制**：网页备份列表/下载/`restore-check` 仅接受 `^backup-[A-Za-z0-9-]+\.sqlite3$`、非软链、解析后父目录等于 backups 目录且硬链接数为 1。因此 `pre-import-*`、`pre-migrate-*` 不在网页列表，也不能用网页 `restore-check`/下载（可用 CLI `restore-check <任意路径>`）。`restore-check` 只做只读校验并返回 `ok/integrity_check/foreign_key_errors/schema_version`；**代码没有网页原地恢复接口**。
- **Schema 迁移保护**：`migrate()` 在已有用户表且存在待执行迁移时自动写 `pre-migrate-*`；每个迁移版本单独 `BEGIN IMMEDIATE` 事务并记录 SHA-256 checksum；已应用 checksum 不符或库版本高于代码已知最高版本时拒绝启动。**当前实现注意**：`migrate.py` 对非 `db/` 目录库的默认备份目录是 `库目录/backups/`，与 `paths_for_db()` 的 `库目录/sandbox_runtime/backups/` 存在路径口径差异。

### 11.4 自更新与离线整包升级

- **自更新固定关闭**：`AppConfig.update_enabled=False`，`/api/v2/session` 与 `/api/v2/database/version-info` 均硬编码 `update_enabled=False`、`update_mode="offline_package"`；启动器与子进程环境强制 `TM_BOARD2_UPDATE_ENABLED="false"`，代码无在线下载或自更新执行路径。
- **离线包内容边界**：升级包为平铺根目录 `tar.gz` 并内置逐文件 `SHA256SUMS`。按白名单打包并硬排除 `.runtime`、`.artifacts`、`tests`、`node_modules`、缓存、`.sqlite3/.sqlite`、`.pem/.key`、`smtp.json`、`deepseek.json`，因此升级包不携带数据库、运行配置和业务数据。
- **完整性核验与升级路径**：默认用 `SHA256SUMS`（或 `tools/verify_release.py --files`）核验；可选 RSA PKCS#1 v1.5 + SHA-256 签名清单（`make_update_manifest.py` 签名、`verify_release.py` 验签）。私钥须在项目外（0600）且不自动复用 1.0 密钥。升级后首次启动经 `migrate()` 自动做迁移前备份与 checksum 校验。运行数据与配置通过保留目标环境 `.runtime` 延续（推荐解包到全新空目录，再保留/接入原 `.runtime`；代码未提供自动搬迁旧目录 `.runtime` 的升级器）。

源码依据：`app/modules/views/application/exporter.py`、`app/modules/migration/from_backup.py`、`app/api/data_mgmt.py`、`app/modules/migration/import_apply.py`（`plan_import`/`replace_clear_business`/`apply_plan_to_uow`/`_filter_req_cycles`）、`app/modules/migration/service.py`、`app/modules/migration/daily_backup.py`、`app/platform/db/migrate.py`、`app/platform/config.py`、`release/build_package.py`、`app/api/core.py`、`app/api/database_admin.py`。
