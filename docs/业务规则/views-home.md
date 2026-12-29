# 看板、甘特、图谱、仪表盘、保存视图与首页口径（第 5 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 5. 看板、甘特、图谱、仪表盘、保存视图与首页口径

- **当前前端路由边界**：已注册主路由为 `/`（V1HomePage）、`/board`（KanbanView）、`/requirements`、`/reports`、`/settings`、`/gantt` 等（完整定义见 `web/src/router.ts`）。`/table`、`/dashboard`、`/graph` 未注册前端路由（访问进 NotFound），但对应组件与后端接口仍存在。后端裸页约定（`meta.bare`）见 [layout.md](../ui/layout.md)。

### 5.1 看板（Kanban）

- 分组仅支持 `status`（默认）或 `module`（未实现按 stage/owner 分组列）。类型筛选为「工作 / 风险 / 汇报 / 沟通 / 决策」五个单选标签，默认选中「工作」只查 `task`，隐藏归档（`archived=0`），默认日期窗为本周一 -7 天至 +13 天，列内按 `order_no asc` 每次加载 100 条。「汇报 / 沟通 / 决策」分别查询 `kind=agenda` 且 `agenda_type=report / communicate / decide`，由后端按子类过滤后分页返回。
- 状态列归类：`risk` 的 `resolved/ignored` 归 done 列、`open` 归 todo 列；其余 kind 的 `done` 归 done 列，非 done 按 `doing` 或 `todo/open` 归类。
- 拖入 done 列先弹补全框（task 填 `actual_date+result`；agenda 填 `done_date+conclusion`；risk 选 `resolved/ignored`），提交确认前不写库；非 done 跨列先乐观移动再 PATCH，失败还原快照。跨模块列若原阶段不在目标模块（只列未归档阶段）须先选阶段，确认后提交 `module_id + stage_id`。

### 5.2 甘特（`/gantt`）

- 默认时间窗为服务器 `date.today()` -7 天至 +28 天。排除归档模块和阶段，可按 `module_id/status` 过滤 task。
- task 命中窗口条件：`COALESCE(plan_start, due_date, actual_date) <= end` 且 `COALESCE(due_date, actual_date, plan_start) >= start`。
- 模块行起止取未归档子阶段 min `plan_start` / max `plan_end`（缺省用窗口边界）；task 行 start/end 取 `plan_start/due_date/actual_date` 非空值的最小/最大；progress 为 done=100 否则 0。依赖线只画两端都在结果集内的 task→task `depends`。
- 前端拖拽只针对 task 条：按天四舍五入平移 `plan_start/due_date`，确认后 PATCH 提交。

### 5.3 图谱、全局搜索与本地过滤

- 图谱 `/graph`：节点按 `id DESC`，limit 默认 600（1–2000）；只保留两端都在结果集的边，最多 1500 条边，超出标 `truncated=true`。
- 邻域 `/graph/neighborhood`：根参数 `kind:id`（不存在返回 404），`depth` 限 1–2，`types` 限 4 类关系；按 src/dst 双向 BFS，上限 600 节点 / 1500 边。
- 搜索 `/search`：默认 limit=20（1–100），空词返回空。≥3 字用 FTS `bm25(record_fts, 10.0, 1.0, 0.5)` 排序，返回的 `score` 按标题命中程度赋 `1.0`（标题完全相等）/`0.8`（标题包含关键词）/`0.6`（仅正文命中）；1–2 字短词用 LIKE 匹配标题/正文，另 LIKE 搜模块、阶段、需求。
- 表格视图过滤参数换算（组件内规则）：`overdue=1` 转 `kind=task, status=todo,doing, due_date<=本地今天-1`；`status_ne=done` 转 `status=todo,doing`。内联编辑乐观更新、失败回滚；批量改/删走 `/commands`，失败整批回滚。

### 5.4 仪表盘摘要与保存视图

- `/dashboard-summary` 的 `today` 用服务器 `date.today()`（非业务日期）：`total` 为全部记录数；`task_count/done_task_count/doing_count` 只统计 task；`completion_rate = done/task`（保留 4 位小数，无 task 为 0）；`overdue_count` 为 `task status!=done 且 due_date<today`；`open_risk_count` 和 `open_agenda_count` 只数 `status='open'`（不含 `doing`）。
- `stage_status` 统计全部阶段（不受 `module_id` 过滤、含归档）；`risk_status` 按模块过滤；`owner_load` 为 `status!=done` 的 task 按 owner 聚合（空归“未分配”）取前 10；`due_trend` 为今天到 +13 天共 14 天未完成 task 到期分布；`recent_audit` 取最新 20 条。
- 保存视图 `view_kind` 限 `workbench/kanban/table/gantt/graph/dashboard`；`name` 非空且 ≤200 字符；`config` 必填且序列化 ≤64 KiB；`is_default` 为 0/1，设某类默认会清掉该类其他默认。列表按 `updated_at DESC, id ASC`，删除为硬删。

### 5.5 首页 `/home-board` 快照、5 张指标卡与三栏队列

- 接口一次返回全量 camelCase 快照（不分页）：未删 formal 模块、全部阶段、全部记录（含归档项）；`today` 按项目 timezone（默认 UTC）计算。`links` 由 `recordLinks` 派生为 task→task `next` 整数边。前端 `visibleOnHome` 只排除所属（或推导）模块已归档的行，不排除仅阶段归档本身。
- **计入指标阶段**（`metricStage`）：`planEnd` 非空且 `status != 'na'`。
- **5 张指标卡**：
  1. 整体进度：`round(done*100/planned)`（`planned=0` 显示“—”）。
  2. 已完成阶段：`status='done'`（显示 `done/planned`）。
  3. 逾期阶段：`status!='done' 且 planEnd<today`。
  4. 7 天内到期：`status!='done' 且 today<=planEnd<=today+7`。
  5. 待解决风险：仅 `status='open'` 且模块可见（不含 `doing`）。
  - 逾期/7 天弹窗按 `planEnd`、`id` 升序，每次显示/追加 24 条。
- **三栏队列**：均排除归档模块，按到期日升序（空日期排最后）：工作项为 `task status!='done'`，风险与事项均为 `status in (open, doing)`；初始各显示 12 条。
- **预警 task**（模块可见）：逾期=`status!='done' 且 dueDate<today`（`lateDays` 为逾期天数）；应开工=`status='todo' 且 planStart<=today`；待补信息=`status!='done' 且 (sourceProgress 或 needInfo 真值) 且 (!owner 或 !dueDate)`。排序按 `lateDays` 降序、`planStart` 升序（空值最后）、`id` 升序；all/late/start/pending 计数分别按各条件计算，一条任务可同时计入多类。
- **看板偏好**：存独立 JSON 配置，`workScope` 限 `all/late/week/next`（默认 `all`），`agendaOrder` 限 `new/due`（默认 `new`），时区 `Asia/Shanghai`；PUT 可选校验 `If-Match` 或 body revision（传了且不符返回 412），成功后配置自身 revision +1。

### 5.6 首页右上「文档管理」下拉菜单

- 首页 `/` 右上 `.board-actions` 工具栏中，原单独的「资料导入」直达按钮归入「文档管理」下拉菜单；菜单组位于「需求管理」之后、「周报中心」之前。触发器为原生 `<button>`「文档管理」（`id="doc-management-trigger"`，`aria-haspopup="menu"`，`aria-expanded` 与展开状态同步）。
- 子菜单固定包含三项路由链接：`资料导入`（`/ai/material`，`id="ai-material"`）、`档案仓库`（`/library`，`id="archive-warehouse-link"`）和 `会议记录`（`/meetings`，`id="meeting-link"`），均为 `<a>`/`RouterLink` 渲染的 `role="menuitem"`。
- 悬停展开与收起：鼠标进入菜单组（触发按钮或下拉面板）立即展开并取消待执行的收起定时器；鼠标移出菜单组后不立即收起，等待 **200ms** 后在定时器回调里再次判断指针是否已回到菜单组区域内（或处于固定展开态），确认不在区域且未固定展开才收起；200ms 内移回则取消收起。
- 点击与键盘补充：点击触发按钮切换固定展开/关闭（固定展开时鼠标移出不自动收起，点击外部区域关闭）；Escape 关闭并把焦点交回「文档管理」触发按钮；触发按钮上按 ArrowDown 展开并把焦点移到首个子菜单项；Tab 焦点离开菜单组即关闭；点击任一子菜单链接立即关闭并跳转对应路由。

- **首页工具栏「搜索」入口**：「搜索」按钮（`id="home-search-trigger"`）放在独立分区 `.home-search-zone` 内并**水平居中**（桌面分区宽 `calc(108px + 1cm)` 使分区左缘分隔线较原位置左移 1cm，921–1079px 区间宽 `calc(84px + 1cm)` 并沿用紧凑按钮内边距与 40% 左栏宽保持单行，`margin-left: auto` 推到菜单栏最右侧），左侧菜单组（工作项提醒至配置）在分隔线左侧区域内**水平居中**：桌面 ≥1000px 时首个菜单项与 `.home-search-zone` 各设 `margin-left: auto` 平分剩余空间（容器 `justify-content: flex-start`）；<1000px 区间及窄屏 4 列网格首项取消自动左外边距，保持左对齐或网格对齐。分区左侧用 `::before` 渲染一条宽 1px、高约 20px、半透明淡色（`opacity: 0.65`）的垂直居中分隔线，把菜单栏视觉上分成两部分但**不上下顶边贯通隔断**；窄屏 4 列网格中分区放在 `grid-row: 2; grid-column: 4`（宽 100%），按钮仍在分区内水平居中。点击后用 `UiDialog` 在屏幕上方（顶部间距 `clamp(60px, 13vh, 132px)`）弹出 Spotlight 风格半透明毛玻璃搜索框（宽 `calc(560px + 4cm)`、18px macOS 圆角、常态面板总高约 58px（40px 输入行高 + 8px 上下内边距），面板带 1px 灰色细边 `1px solid var(--line-strong)`、接入弹窗材质不透明度/模糊令牌并加饱和度与纸面补偿衬底及轻量柔和阴影，无可见标题栏但保留 `aria-labelledby` 标题；左侧放大镜 + 20px 无边框输入框（提示文字字号减小 4pt，为 `calc(20px - 4pt)`）+ 非空时清空圆钮 + 右侧**主题色填充**胶囊「搜索」按钮（`--primary` 填充、`--on-primary` 文字），**无底部键帽提示栏**，空输入错误显示在输入行下方，输入自动带品牌色光标与选区色；减少透明/高对比/强制颜色回退实底）并聚焦输入；空输入点击「搜索」或回车只在输入框显示「请输入要搜索的内容」错误且不跳转；非空输入点击「搜索」或回车后关闭弹窗、`router.push` 跳转到 `/library?q=<trim后的关键词>`，资料库页挂载时自动以该词执行模糊搜索并直接展示搜索结果。弹窗打开期间按 Escape 只关闭该弹窗（不触发首页下层抽屉返回）。

源码依据：`web/src/features/home/DocManagementMenu.vue`、`web/src/pages/V1HomePage.vue`（`.board-actions` 内 `<DocManagementMenu />`）。

源码依据：`app/modules/views/queries.py`（`gantt_data`/`graph_data`/`neighborhood_data`/`search_data`/`dashboard_summary`）、`app/modules/views/application/saved_views.py`、`app/modules/views/application/home_board.py`（`home_board_data`）、`web/src/router.ts`、`web/src/features/kanban/kanbanLogic.ts` 与 `KanbanView.vue`、`web/src/features/records/useCompletionDialog.ts`、`web/src/features/gantt/GanttView.vue` 与 `ganttLogic.ts`、`web/src/features/table/filterCodec.ts`、`web/src/stores/homeBoard.ts`、`web/src/features/home-v1/v1Utils.ts`、`web/src/pages/V1HomePage.vue`、`app/api/board_extras.py`。
