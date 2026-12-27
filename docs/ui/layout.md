# 布局导航与响应式

> 本文件是根目录 [UI标准.md](../../UI标准.md) 的分片，遵循其「规范优先级与 macOS 桌面原则」与「设计原则与任务体验」。验收项目与改动范围矩阵见 [UI验收清单.md](../../UI验收清单.md)。

## 布局导航与响应式

### 页面骨架与页面名称

`App.vue` 按路由 `meta.bare` 决定是否包一层 `AppShell`：`/`（首页）、`/board`（工作看板）、`/requirements`（需求管理）、`/reports`（周报中心）、`/settings`（配置中心）为 `meta.bare: true` 裸页，不使用 `AppShell`；`/gantt`、`/ai/material`、`/dev/components` 等其余路由默认渲染在 `AppShell` 内。

- 首页 `/` 保留自身首页工具栏、`#stats` 指标条、甘特图与三栏工作区，不强套 `UiPageHeader`。
- 首页 `.board-actions` 直接平铺工作项提醒、工作看板、需求管理、资料导入、周报中心和配置（使用 `action-toggle action-direct`），不再显示「项目管理」「项目分析」下拉菜单；「资料导入」（原 AI资料录入菜单）在首页打开原 AI 资料弹窗（弹窗标题仍为「AI资料录入」），「周报中心」保持新标签页打开；空间不足时允许换为两行，窄屏（含 390 px）按钮不重叠、不截断且无页面级横向溢出。
- 四个二级独立页统一使用 `.ui-page-header-shell` 包裹共享 `UiPageHeader` 与 `UiBackLink`，每页只有一个 H1。
- `AppShell` 侧栏展开宽 232 px、折叠宽 56 px；窗口低于 1280 px 默认折叠，低于 768 px 改为抽屉导航（关闭时 `inert`，打开时焦点进入并循环 Tab，Escape 关闭并返回菜单按钮，触发器带 `aria-expanded` 与 `aria-controls`）。

**页面名称规则**：页面规范名是唯一权威名称，H1、面包屑、导航项与返回文案均从同一名称映射派生：

| 路由 | 目标页面规范名（H1） | 从该页返回 `/` 时的目标返回文案 | 目标 `href` |
|---|---|---|---|
| `/` | 项目进展总览 | —（首页不显示返回链接） | — |
| `/board` | 工作看板 | 返回 | `/` |
| `/requirements` | 需求管理 | 返回 | `/` |
| `/reports` | 周报中心 | 返回 | `/` |
| `/settings` | 配置中心 | 返回 | `/` |

返回标签在未指定 `label` 覆盖时，目标为 `/` 统一为「返回」，目标为其他页面时格式为「返回{目标页面规范名}」；指定 `label` 时按「返回{label}」生成。文案必须与 `to` 指向的目标一致，并保留文字前的返回图标；禁止在 `/board` 工作看板页显示文案为「返回项目看板」却跳往 `/` 的歧义链接，也禁止硬编码文案与 `to` 脱钩。若产品后续调整规范名，只改名称映射表并同步全部引用处。

### UiPageHeader 结构、尺寸与间距

共享组件为 `components/ui/UiPageHeader.vue`，样式在 `components/ui/ui.css`，从 `components/ui/index.ts` 导出。主行 DOM 与视觉顺序为 `icon` → `title`（唯一 `<h1>`）→ 可选 `context` / `actions` 切换项 → `back`（`.ui-back-link` 是主行最后一个直接子元素，`margin-left: auto` 右对齐）。四页主行不使用 `#toolbar` 插槽承载正文筛选（第二工具行插槽能力保留给确有需要的页面，改动时按例外登记）。

| 项目 | 桌面（>800 px） | 窄屏（≤800 px） |
|---|---|---|
| `.ui-page-header` 内边距 | `24px 24px 16px` | `14px 16px 12px`（上 14 / 左右 16 / 下 12 px） |
| 主行 `.ui-page-header-main` | 最小高 32 px，`column-gap: 8px`、`row-gap: 4px`，允许换行，子项垂直居中 | 同桌面 |
| H1 | `20px / 28px`、字重 600、`margin: 0` | 同桌面 |
| 上下文信息 | `13px / 20px` | 同桌面 |
| 行内按钮、链接与返回控件 | 高 32 px、水平内边距 8 px；分段控件组外框高 32 px | 同桌面（文字放大时允许增高） |
| `.ui-page-header-toolbar`（如启用） | `margin-top: 16px`、最小高 32 px、可换行 | 同桌面 |

- `.ui-page-header-shell` 全宽（100%）、`position: sticky; top: 0`、`z-index: var(--z-sticky)`、背景 `var(--glass-bg)`、底边线 `1px solid var(--glass-border)`、阴影 `var(--shadow-card)` 与模糊 `var(--glass-blur)`；减少透明、不支持模糊或强制颜色时回退实底。玻璃壳与壳内 `UiPageHeader` 均不绑定正文限宽类。
- `.ui-page-header-icon` 为 30×30 px、圆角 9 px、内嵌 SVG 18×18 px（`stroke: currentColor`），图标容器 `aria-hidden="true"`。
- 对齐与节奏：1440 px 与 390 px 视口下四页图标左缘、H1 左缘与返回右缘一致（左右内边距分别为 24 px 与 16 px，误差 ≤1 px）。存在全局测试环境横幅 `.global-test-banner` 时，横幅在玻璃壳上方文档流中，页头从横幅下方起算。正文首个内容块顶缘与玻璃壳底缘间距按页面区分：看板、需求、周报三页保持 16 px（误差 ≤1.5 px）；配置页按已登记项目例外保留桌面 `.settings-layout` `padding-top: 22px` 布局（>860 px 实测视觉首块间距 22 px，≤860 px 既有上内边距为 10 px），规则与验证见「已登记项目定制与结构例外」。
- 正文宽度由各页任务决定，不设单一容器模板：看板内容区全宽（桌面水平边距 20 px，≤767 px 为 16 px）；需求 `.req-v1-page main` `max-width: 1650px`、水平内边距 `clamp(14px, 3vw, 54px)`；周报 `.rep-shell` `min(1040px, calc(100% - 32px))`；配置 `.settings-width` `min(1280px, 94%)` 加分组侧栏栅格。
- 看板 `.kanban-filters` 位于玻璃壳外，是 `.kanban-view` 的直接子节点，包含记录类型、搜索（`data-testid="board-search"`）、日期与隐藏归档、刷新和新建（`data-testid="kanban-new-btn"`）。需求标签与操作位于 `.panel` 内的 `.req-tabs-bar`（`nav#tabs` 与 `.req-header-actions`，含 `#add` 即 `data-testid="req-new-btn"` 和 `.req-ai-link`）。看板与需求不在标签或按钮旁保留重复计数徽标式冗余标题。
- **看板卡片结构与拖拽契约**：卡片用 `<article draggable="true">` 承载拖拽，打开详情由卡片内原生 `.card-open` 按钮触发，不在按钮内嵌套其他交互控件。卡片标题前必须显示 `.card-context`，按「模块 → 阶段」顺序提供可见文字；`.card-module` 始终显示所属模块，缺失时显示「未分配模块」，`.card-stage` 在存在阶段时显示阶段。两种分组方式均保留该归属信息，不得只靠列名、颜色、悬停提示或打开详情表达。卡片通过拖拽调整当前分组下的列，不提供「移动到」下拉控件。拖拽落点统一进入 `moveCardTo(card, fromCol, targetCol)` 业务入口，并经 `buildKanbanMovePlan` 校验：不可移动的落点给出提示且不发出写请求；需要补选阶段时打开目标阶段选择对话框（`stagePick`，确认按钮 `data-testid="stage-pick-confirm"`）；在按状态分组移向完成列时走完成确认流程，不静默写入完成状态。写请求失败时回滚乐观移动并在卡片内显示 `.card-inline-error[role="alert"]` 错误提示。当前产品决策仅保留拖拽移动，按上述拖拽契约验收。
- 顶部状态胶囊 `UiSyncStatus` 通过 Teleport 挂在视口顶部水平居中，不占用 Header 文档流空间，打开或刷新状态时不改变 Header 高度。

### 响应式与防遮挡规则

- **禁止魔法像素预留**：不得以固定 `padding-right: 122px` 加绝对定位作为窄屏返回按钮的目标布局规范。窄屏主行使用自适应 flex/grid 布局：空间足够时图标、H1、可选切换项与返回同行；不足时按 DOM 顺序自然换行，`back` 保持右对齐（`margin-left: auto`）且不隐藏、不与标题或切换项重叠。
- **折叠与局部滚动顺序**：空间不足时先把低优先级工具收入「筛选」Popover（看板在 ≤1024 px 将日期与隐藏归档收入筛选，搜索、新建、返回保持可见），再折叠侧栏或让标签栏 `nav` 在 `.req-tabs-bar` 内局部横向滚动，最后才让看板列（`.kanban-board-scroll`）和时间轴（`#gantt-scroll`）在各自容器内横向滚动。滚动容器必须设 `min-width: 0`（flex 子项）。任何视口下 `document.documentElement.scrollWidth <= window.innerWidth`。
- **看板列头与吸顶**：列头在桌面可吸附在玻璃页头下方，吸附偏移按页头实测高度计算（不得写死 73 px 而不随换行更新）；≤800 px 时列头不吸顶，避免遮挡列头与拖拽落点。
- **看板分组列宽与滚动**：同一视口下，模块模式的卡片宽度为状态模式的 60%。桌面状态模式为三列等宽并禁止看板容器横向滚动；模块模式按卡片宽度比例补偿固定列内边距，桌面列宽为 `calc(20% + 5.6px)`，容器允许横向滚动，并通过 `.kanban-horizontal-scrollbar` 将同步滚动条固定在视口底部。滚动条下方无留白，外壳高 16 px，真实 DOM 滑块高度为 8 px。模块列的非卡片空白区支持横向拖拽平移，排除卡片、按钮、链接与表单控件；横向位移超过 6 px 且大于纵向位移时启动，使用 Pointer Capture，移动端保留纵向页面滚动，卡片拖放与底部滚动条继续可用。底部滚动条与看板双向同步，状态模式不显示。当最高模块列的自然高度不足首屏可用高度（视口高度减去模块列顶位置、16 px 底部间距与 16 px 滚动条外壳高度）时，所有模块列以该可用高度作为最小高度；否则保持自然高度。列底与滚动条外壳之间保留 16 px 间距，看板容器底部内边距为 32 px，根元素不再追加底部留白，内容不超过可用高度时不产生垂直滚动条。≤767 px 时状态模式改为纵向单列且不横向滚动；模块模式保持横向滚动，列宽为 `calc(60% + 12px)`。横向滚动只发生在 `.kanban-board-scroll.is-module` 内，页面本身不得横向溢出。模块列头保持列顶，不使用状态模式的视口吸顶偏移。
- **焦点不被吸顶区遮挡**：可聚焦元素设置 `scroll-margin-top`（不小于吸顶壳实测高度 + 8 px）与 `scroll-margin-bottom`（不小于固定底栏高度 + 8 px），滚动容器设置对应 `scroll-padding`。Tab 或脚本聚焦、`scrollIntoView` 后，焦点环与控件完整落在可视区域内，不被吸顶 Header、列头或底栏覆盖。
- **200% 文字放大与缩放**：浏览器文本缩放至 200% 时，标题、返回、分段控件、工具栏和底栏按钮不得重叠、截断关键文案或把主操作挤出视口；允许控件增高、换行或将低频按钮收进「更多」菜单。页面缩放至 200%（1440 px 视口等效 720 CSS px 宽；320 CSS px 宽时检查 400% 等效回流）除时间轴、看板列等二维布局外不得出现页面级横向溢出，二维内容在自身容器内滚动且所有命令仍可达。固定单行底栏在放大空间不足时优先收纳左侧低频动作到菜单，保持「取消」与主操作可见且互不重叠。
