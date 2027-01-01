# 可访问性、实现映射与例外

> 本文件是根目录 [UI标准.md](../../UI标准.md) 的分片，遵循其「规范优先级与 macOS 桌面原则」与「设计原则与任务体验」。验收项目与改动范围矩阵见 [UI验收清单.md](../../UI验收清单.md)。

## 可访问性

- **执行目标**：可访问性按本规范明确的项目条款验收。macOS HIG 作为桌面 Web 布局、密度、材质层级与交互方式的设计参考；项目条款提供直接验收口径。
- **核心条款映射**：

| 项目可访问性主题 | 本项目执行要求 |
|---|---|
| 信息与关系、有意义顺序 | 每页一个 `main` landmark、一个 H1（首页可用视觉隐藏 `.sr-only`）、标题层级不跳级；侧栏 `<nav>` 带 `aria-label`；DOM 顺序与视觉顺序一致（Drawer 左上关闭在 DOM 最前） |
| 对比度 | 正文与普通文字 ≥4.5∶1（含全部材质与背景合成），非文字控件边界、焦点环与状态图形 ≥3∶1；状态不只靠颜色 |
| 缩放与回流 | 200% 文字放大不重叠、不丢功能；320 CSS px 宽非二维区域无横向溢出 |
| 键盘与无陷阱 | 页面导航、记录打开、表单和浮层操作键盘可达；看板卡片移动按拖拽契约执行。模态内 Tab 循环有 Escape 可退出，非模态 Popover 按 Tab 顺序自然进出 |
| 焦点 | 焦点顺序符合视觉顺序；2 px 可见焦点环（与相邻色对比 ≥3∶1）；吸顶壳、底栏与浮层不遮挡焦点 |
| 标签与名称一致 | 图标+文字按钮（如「图例与工具」）的可访问名称包含可见文字 |
| 目标尺寸 | 独立指针目标 ≥24×24 CSS px（行内文本链接除外）；项目常规控件保持 28–32 px |
| 焦点与输入时不意外改变 | 聚焦元素不自动触发页面跳转；改变下拉/开关不自动提交或打开弹窗（有明确「应用」动作或用户预期内筛选除外并保持一致） |
| 错误识别、标签、建议 | 错误文字指出具体字段与原因，关联 `aria-invalid` + `aria-describedby`；提交失败聚焦首错；可给出修正建议时一并显示 |
| 名称角色值与状态消息 | `aria-expanded`、`aria-controls`、`aria-activedescendant`、`aria-modal`、`aria-busy` 与视觉状态同步；异步状态经 `role="status"` / `role="alert"` 播报而不移动焦点 |
| 焦点外观增强 | 组件处于 `focus-visible` 时，焦点指示器的轮廓面积不小于围绕未聚焦组件外周 2 CSS px 宽描边的面积，且同一像素在聚焦与未聚焦两种状态之间的对比度变化 ≥3∶1；未改变组件形状或大小，浏览器默认焦点样式除外 |

- 装饰性 SVG 与图标容器设 `aria-hidden="true"`；纯图标按钮必须有明确中文 `aria-label`（如「关闭抽屉」「缩小时间轴」）。不使用 `aria-hidden="true"` 包裹可聚焦元素。
- 隐藏或离屏内容（窄屏抽屉导航、未激活 Tab 面板、隐藏编辑器）不得留在 Tab 顺序或可访问性树中（使用 `inert`、`hidden` 或卸载）。
- 系统辅助显示：Reduce Motion、Reduce Transparency、Increase Contrast 和 `forced-colors` 的样式要求见「材质颜色与背景」及本节对应条款。辅助显示下页面功能与信息完整。
- Web 验收边界：无障碍验收以 Web 层 DOM/ARIA、键盘事件、焦点几何、axe-core、合成对比度计算与媒体查询模拟为准。VoiceOver 实机朗读、macOS Accessibility Inspector 审计与 macOS 原生菜单栏属于原生平台能力，不属于本标准的交付与验收范围；macOS 原生专有的界面形态与功能（如原生 AppKit 菜单栏、原生 Sheet 外观）不写入本标准。

## 实现映射与例外

### 组件与代码映射

| 能力 / 页面 | 目标实现入口与约束 |
|---|---|
| 裸页与壳路由判定 | `web/src/App.vue` 读取 `router.ts` 路由 `meta.bare`；`features/shell/AppShell.vue` 承载非裸页 |
| AI 模型调用等待遮罩 | `components/ui/UiAiLoadingOverlay.vue` + `composables/aiBusyOverlay.ts`，在 `App.vue` 根层挂载一次；`role="dialog" aria-modal="true" aria-busy="true"`，背景 `inert`、Tab 困于遮罩容器、Escape 不穿透底层浮层、Reduce Motion 下 SMIL `pauseAnimations()`，详见 [components.md](components.md)「AI 模型调用等待遮罩」 |
| 二级独立页页头 | `components/ui/UiPageHeader.vue`（`.ui-page-header`、`.ui-page-header-main`、`.ui-page-header-icon`、`.ui-page-header-shell` 位于 `ui.css`）；`UiBackLink.vue` |
| 看板 `/board` | `pages/BoardPage.vue` + `features/kanban/KanbanView.vue`：`UiPageHeader` `main-class="kanban-topbar kanban-title-row"`，H1「工作看板」，context `.group-switch`；`.kanban-filters` 在玻璃壳外，左侧 `.kind-toggles` 为五个单选笔记本标签（`role="tablist"` / `role="tab"`，默认「工作」），右侧搜索与按钮组右对齐；搜索 `[data-testid="board-search"]`（类名 `.board-search`），新建 `[data-testid="kanban-new-btn"]`。抽屉由 `DrawerStack.vue`、`RecordDrawerShell.vue` 与 `BoardCreateDrawer.vue` 承载 |
| 需求 `/requirements` | `pages/RequirementsPage.vue`：`.ui-page-header-shell.req-header-shell` 在 `<main>` 外，`UiPageHeader` `main-class="heading"`，仅 icon+H1+back；`.panel` 内 `.req-tabs-bar` 含 `nav#tabs` 与 `.req-header-actions`（仅 `#add` / `req-new-btn`） |
| 周报 `/reports` | `features/reports/ReportsCenter.vue`：`.ui-page-header-shell` 在 `<main>` 外，`UiPageHeader` `main-class="rep-titlebar"`，H1「周报中心」；正文 `<main class="rep-shell rep-main">` |
| 配置 `/settings` | `pages/SettingsPage.vue`：`.ui-page-header-shell.settings-header`，`main-class="settings-header-inner"`，图标 `.ui-page-header-icon.settings-brand-mark`，`actions` 为 `#environment-switch`（外框高 32 px，保留 `settings-env-switch`、`env-btn-production`、`env-btn-test` testid）；正文 `.settings-width` |
| 抽屉与弹窗 | `components/ui/UiDrawer.vue`、`UiDialog.vue`、`UiCloseButton.vue`、`ui.css`、`styles/motion.css`；共享焦点与锁逻辑在 `components/ui/shared.ts`（`useOverlayFocus`、`lockBodyScroll`、`unlockBodyScroll`、`hasOpenModal`、`hasOpenDrawerOrModal`、`getFocusable`） |
| 记录抽屉栈 | `features/shell/DrawerStack.vue` 与 `useDrawerStack.ts`：自管栈、引用计数 `lockBodyScroll`、下层 `inert`、栈顶 `aria-modal` 与焦点回退 |
| 自绘业务抽屉结构 | `features/records/RecordDrawerShell.vue`、`pages/RequirementsPage.vue` 需求抽屉、`features/kanban/BoardCreateDrawer.vue` 复用 `.ui-drawer-panel` 尺寸类、`.ui-drawer-header`、`.ui-drawer-title`、`.ui-drawer-body`、`.ui-drawer-footer`、左上关闭与底栏尺寸；同时保留各自外层栈/表单/生命周期管理（见例外表） |
| 首页工作区抽屉 | `pages/V1HomePage.vue`（`#workspace` 与 `stack` 栈、未保存三选 `#leave-dialog`）+ `features/home-v1/V1RecordEditor.vue`（阅读/编辑双态、`.record-base[data-mode]`、`.read-field[data-read-field]`、底栏 `[data-ws-edit]`/`[data-form-cancel]`/`[data-ws-save]`）；详情阅读默认规则见上文「记录详情抽屉阅读 / 编辑双态」 |
| 状态与通知 | `components/ui/UiSyncStatus.vue`、`components/ui/UiToast.vue`、`composables/useToast.ts`、`components/ui/UiSkeleton.vue`、`UiEmptyState.vue` |
| 材质与偏好 | `stores/materials.ts`、`styles/materials.css`、`stores/session.ts`、`composables/useMotion.ts`、`styles/tokens.css`、`themes.css`、`motion.css` |
| 首页指标与甘特 | `pages/V1HomePage.vue`（`#stats`、`.stat`、`#metric-details`）与 `features/home-v1/V1Gantt.vue`（`#gantt-toggle`、`#gantt-actions`、`#gantt-scroll`、`#zoom-out`、`#zoom-reset`、`#zoom-in`） |
| 组件示例页 | `/dev/components`（`pages/DevComponentsPage.vue`） |

**稳定 testid 语义表**（验收脚本与业务代码必须一致，不得改名误用）：

| testid / 选择器 | 元素与真实用途 |
|---|---|
| `[data-testid="board-search"]`（`.board-search`） | 工作看板搜索输入框（不是关闭按钮；不要写成 `kanban-search` testid） |
| `[data-testid="kanban-new-btn"]` | 工作看板「新建」按钮 |
| `[data-testid="req-new-btn"]`（`#add`） | 需求管理「新增需求」按钮，位于 `.req-tabs-bar .req-header-actions` |
| `[data-testid="req-drawer-close"]` | 需求详情/编辑抽屉左上关闭按钮（`UiCloseButton`） |
| `[data-testid="req-save-btn"]`（`#save`） | 需求抽屉底栏「保存需求」提交按钮（`type="submit"`），**不是关闭按钮** |
| `[data-testid="form-save-btn"]`（`[data-ws-save]`） | 记录编辑底栏「保存」按钮，**不是关闭按钮**；首页阅读态不渲染该按钮 |
| `[data-ws-edit]`（首页 `[data-testid="drawer-edit-btn"]`） | 首页 `V1RecordEditor` 阅读态底栏「编辑」按钮，点击进入编辑态；看板 `RecordDrawerShell` 的阅读态编辑按钮同为 `drawer-edit-btn`（无 `data-ws-edit`） |
| `[data-form-cancel]`（`[data-testid="form-cancel-btn"]`） | 首页 `V1RecordEditor` 编辑态底栏「取消」按钮，放弃草稿返回阅读态 |
| `[data-ws-delete]`（`data-testid="drawer-delete-btn"`） | 记录详情抽屉底栏最左「删除…」按钮，只触发二次确认弹窗，不直接删除记录 |
| `[data-testid="form-owner"]`、`[data-testid="form-due-date"]` 等 `form-*` | 记录表单字段控件，用于首错焦点与错误关联检查 |

### 已登记项目定制与结构例外

以下偏离 Apple 默认习惯或共享组件默认形态的做法属于已批准项目例外。新增例外必须在本表补充场景、理由与验证方式：

| 例外项 | 适用场景与结构边界 | 理由与约束 |
|---|---|---|
| 返回入口位于右上角 | 四个二级独立页的 `UiPageHeader` | Apple 工具栏 Back 常在前缘；本项目统一右上角以固定肌肉记忆。遵循 HIG 低强调分组；链接文案必须与目标一致 |
| 抽屉左上关闭 | 除下条「首页记录抽屉无 X 按钮」以外的 Drawer（含自绘业务抽屉） | 项目统一定制；DOM 顺序必须为关闭 → 标题 → header-actions，视觉与阅读顺序一致 |
| 首页记录抽屉无 X 按钮、提醒标签居右 | `pages/V1HomePage.vue` `#workspace` 内 `V1RecordEditor` 的 `.dr-head` | 用户明确要求：头部不放 X 关闭按钮与「更多」菜单；状态提醒标签（如「已逾期 n 天」「应开工」「待补信息」）放在 head 右侧垂直居中，多个标签纵向排列。关闭由常显底栏「关闭」（`[data-form-back]`）和 Escape 提供，Escape 遵循原未保存脏检查；顶部不重复放 `[data-form-back]` 以免与底栏关闭混淆。验证：`v1EditorA11y.spec.ts`、`v1RecordReadMode.spec.ts`、`test_v1_record_read_mode.py` |
| 自绘业务抽屉根节点 | `RecordDrawerShell.vue`、需求抽屉、`BoardCreateDrawer.vue` 未替换为 `UiDrawer` 实例 | 三者分别接入 `DrawerStack` 栈式生命周期、需求页 `<form id="edit">` 原生 submit 与页面 Escape 路由、看板新建草稿守卫，避免双重滚动锁、双重 `inert` 或 Escape 被消费两次。例外仅限根节点挂载方式：视觉尺寸、DOM 顺序、底栏、模态白名单、`close` 时机、焦点返回与表单无障碍仍必须满足本文件规范 |
| 看板壳外工具行与窄屏筛选 Popover | `/board` 的 `.kanban-filters` 与 ≤1024 px 筛选 Popover | 保持看板全宽时间轴与列空间；壳外工具行纵向节奏为 16 px |
| 配置页品牌壳与正文限宽 | `/settings` 的 `.settings-header` 与 `.settings-width` | 保留 `.settings-header` 玻璃吸顶外壳（不例外标题字号与内边距）及正文 `min(1280px, 94%)` 限宽和分组侧栏；不显示额外项目名称行 |
| 配置页正文 22 px 上内边距（项目定制） | `/settings` 正文栅格 `.settings-layout` 位于玻璃壳 `.settings-header` 下方：桌面（>860 px）保留既有 `padding-top: 22px`；≤860 px 按既有媒体查询为 10 px。本定制仅适用配置页，看板、需求、周报正文首块与玻璃壳底缘间距仍为 16 px | 保留分组侧栏栅格既有纵向节奏的项目定制属性，不为凑 16 px 改变既有布局。验证方式与实测证据：`test_ui_page_shell_audit.py` `test_01` 的 16 px 断言明确只覆盖看板/需求/周报三页（实测均 16 px）；M10 在 1440×900 下补充实测配置页首个内容块顶缘距玻璃壳底缘 22 px（`UI验收/G01-G11/summary/evidence/r-supplement.json` 中 `first_block_gap_extra["/settings"]` = 22，`/reports` = 16，`shell_metrics` 看板与需求 16）；实测日志与汇总见 `UI验收/G01-G11/summary/验收报告.md` |
| `UiSyncStatus` 顶部居中胶囊 | 全局任务状态反馈 | 借鉴灵动岛式顶部胶囊形态，但它不是 Apple macOS HIG 原生组件或强制要求；必须满足本文三态、时长与对比度契约 |
| 测试环境横幅 flex 布局 | 非裸页存在 `.global-test-banner` 时 | 纵向 flex 共享 `100dvh`，保证横幅与 `AppShell` 合计不超视口高 |
| 首页 Spotlight 搜索弹窗无可见标题栏与 X 关闭按钮 | `features/home/HomeFuzzySearchDialog.vue`（复用 `UiDialog`，`#header` 仅放视觉隐藏的 `h2` 标题供 `aria-labelledby` 使用） | macOS 聚焦搜索（Spotlight）式单行搜索条：宽 `calc(560px + 4cm)`、18px macOS 风格圆角（`--radius-lg`）、1px 灰色细边（`--line-strong`）、半透明毛玻璃面板（接入 `--mat-dialog-opacity` / `--mat-dialog-blur`），主行左侧放大镜、20px 无边框输入框（提示文字 `calc(20px - 4pt)`）与右侧主题色填充胶囊「搜索」按钮，无底部键帽提示栏。关闭由 Escape 与点击遮罩承担，焦点返回 `#home-search-trigger`；空输入错误以 `UiInput` 的 `role="alert"` 文本呈现在输入行下方并保留 `aria-invalid` 与焦点留在输入框。减少透明、高对比与强制颜色回退实底 `--surface` / 系统色并恢复输入框 2px 焦点环。验证：`HomeFuzzySearchDialog.spec.ts`、Playwright 实测 Escape/遮罩关闭与回焦 |

`/dev/components` 示例页提供四种 `UiPageHeader`（基础、上下文+操作、第二工具行、图标+环境切换）、三档 Drawer、四档 Dialog、Alert、长正文固定底栏抽屉、未保存关闭确认和同步状态预览。示例页所有交互只修改本地示例状态，不调用生产写接口；业务验收不得只测示例页。
