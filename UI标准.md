# 项目进展看板 2.0 界面标准

本文件定义项目进展看板 2.0 的设计原则、设计令牌与目标执行规范，适用于现有功能与新增页面。可执行的验收项目、改动范围矩阵与执行命令见 [UI验收清单.md](UI验收清单.md)。G-01～G-11 原差距与整改验收状态登记在「已知实现差距与整改优先级」，引用时以该节实测状态为准，不得把未通过项当作已实现事实引用。

## 规范优先级与 macOS 桌面原则

本项目是面向 macOS 桌面体验的 Web 应用，交付物为浏览器内运行的 Web 界面，不是 iOS 移动端、原生 AppKit 应用或 SwiftUI 项目。设计规则按以下顺序执行：

1. [Apple macOS Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines/) 作为桌面 Web 体验与交互的设计参考依据；仅采纳可在 Web 实现的布局、密度、材质、键盘与无障碍原则，不要求原生控件或 macOS 实机交付。
2. 本文件是项目设计令牌、组件和业务流程的直接执行标准。像素值、断点与尺寸档位属于项目定制，不冒充 Apple 官方数值。
3. ui-ux-pro-max 本地规则是辅助建议。与 Apple HIG 桌面 Web 适用条款冲突时以 Apple HIG 设计参考为准；无法确认的条款标注「条款未确认」，不得写成已验证要求。

可访问性采用双锚点：桌面交互与视觉密度遵循 Apple macOS HIG；Web 可访问性合规目标为 [WCAG 2.2 AA](https://www.w3.org/TR/WCAG22/)。两者同时适用，不得以「遵循 macOS 桌面」为由豁免 WCAG 2.2 AA 的对比度、键盘、焦点或语义要求。

| 范围 | 项目执行规则 | Apple 官方依据 |
|---|---|---|
| 窗口与内容层级 | 侧栏负责模块和视图导航，顶栏提供当前上下文命令，主区承载记录和时间轴。路由切换使用链接和 `aria-current="page"`。 | [Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars)、[Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) |
| 桌面密度 | 保持桌面信息密度。控件沿用 28/32 px 尺寸体系，不套用 iOS 44 pt 触控规范；独立指针目标不小于 24×24 CSS px（WCAG 2.2 AA 2.5.8，行内文本链接等豁免项除外），不靠缩小点击区换取密度。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |
| 字体、颜色与材质 | 使用系统字体、语义令牌和品牌色。材质服务层级，内容阅读区保持高不透明度纸面或实底。 | [Color](https://developer.apple.com/design/human-interface-guidelines/color)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials) |
| 键盘与焦点 | 所有主要操作可用键盘完成。焦点顺序与视觉顺序一致，焦点环清晰可见；模态支持 Escape、焦点约束和焦点返回，不覆盖系统快捷键。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility)、[Keyboards](https://developer.apple.com/design/human-interface-guidelines/keyboards) |
| 菜单与命令 | 高频命令留在工具栏，低频命令进入菜单或命令面板。保留浏览器原生右键菜单；新增右键入口时只放与当前对象直接相关的命令，并同时提供可见入口。 | [Menus](https://developer.apple.com/design/human-interface-guidelines/menus)、[Context menus](https://developer.apple.com/design/human-interface-guidelines/context-menus) |
| 指针反馈 | 可点击元素使用 `cursor: pointer`，并提供悬停、按下、焦点和禁用状态。主要操作不能只靠悬停暴露。 | [Pointing devices](https://developer.apple.com/design/human-interface-guidelines/pointing-devices) |
| 弹窗、表单与撤销 | 模态只用于明确任务，按白名单约束叠放。保留输入、就近显示错误并提供稳定重试；危险操作说明后果，已有撤销入口不得移除。 | [Modality](https://developer.apple.com/design/human-interface-guidelines/modality)、[Sheets](https://developer.apple.com/design/human-interface-guidelines/sheets)、[Alerts](https://developer.apple.com/design/human-interface-guidelines/alerts) |
| 窗口缩放 | 窗口变窄时先折叠侧栏和低优先级工具，再使用局部滚动。保持主要命令可见，不产生页面级横向溢出或控件重叠。 | [Layout](https://developer.apple.com/design/human-interface-guidelines/layout) |
| 深色与辅助显示 | 品牌色由用户选择，深浅色跟随系统。所有材质设置组合均检查对比度；Increase Contrast、Reduce Motion、Reduce Transparency 和强制颜色均提供等效体验。 | [Dark Mode](https://developer.apple.com/design/human-interface-guidelines/dark-mode)、[Motion](https://developer.apple.com/design/human-interface-guidelines/motion)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials) |
| 辅助技术语义（Web） | 提供正确名称、角色、状态、标题层级和 landmark。阅读顺序与视觉顺序一致，装饰图标不进入辅助技术阅读流。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |

## 设计原则与任务体验

- **任务优先**：核心任务是查看进度、定位偏差、打开记录。先让用户看清项目时间、阶段与责任人，再呈现操作工具。
- **布局承担解释**：通过分组、位置、对齐、留白和命名表达含义。不添加重复标签或按钮作用的「提示」「说明」「注」文字块；仅在防止不可逆误操作、说明外部系统限制或法规/无障碍要求时保留必要辅助文字。
- **单一主操作**：每组操作只保留一个主要动作。危险操作使用明确动词（如「确认删除」）和后果说明，不用模糊文案。
- **语义区分返回、关闭与取消**：
  - 返回（Back）：离开当前独立页面、进入明确的目标页面，使用链接（`<a>` / `RouterLink`），参与浏览器历史，不用于退出浮层。
  - 关闭（Close）：退出当前弹窗、抽屉或浮层，使用 `<button type="button">`，不改变浏览器历史；关闭不等于删除，有未保存修改时先进入未保存确认。
  - 取消（Cancel）：放弃当前浮层内尚未提交的输入并退出，不删除已保存数据，也不执行结果动作。
- **诚实反馈**：异步操作严格区分进行中、成功与失败。保存或同步失败不得显示成功勾或「已同步」；进行中状态持续到任务结束，不按固定秒数伪装完成。
- **业务连续性**：保留现有路由、数据结构、品牌识别、草稿保留、同步冲突防护、撤销入口和测试环境标识，不为了视觉改动改变业务流程。

## 设计令牌

令牌的目标来源只有以下三个文件，新增样式与组件必须从这里取语义令牌，不硬编码颜色或时长：

| 文件 | 职责 |
|---|---|
| `web/src/styles/tokens.css` | 字号、间距、圆角、字体族、阶段色、z-index 层级令牌 |
| `web/src/styles/themes.css` | 浅色/深色语义色、双品牌色、玻璃材质、边框、阴影、焦点环、状态软底色 |
| `web/src/styles/motion.css` | 动效时长、缓动曲线、出入场过渡与 Reduce Motion 降级规则 |

`web/src/styles/v1/theme.css` 只承担旧页面变量的兼容映射，不是新增样式的令牌来源；共享组件不得依赖 `--theme-*` 别名（G-09 整改后共享组件样式已全面使用正式令牌）。

### 字体、间距、圆角与动效

| 令牌 | 值 | 用途 |
|---|---|---|
| `--fs-xs` / `--fs-sm` | 12px / 13px | 辅助信息、标签、紧凑按钮与返回文字 |
| `--fs-md` / `--fs-lg` | 14px / 16px | 正文、按钮；浮层标题（16px / 24px，字重 600） |
| `--fs-xl` / `--fs-2xl` | 20px / 24px | 二级独立页 H1（20px / 28px，字重 600）与大标题 |
| `--space-1` 至 `--space-9` | 2、4、6、8、12、16、20、24、32px | 布局与组件间距（主间距步进 4、8、12、16、20、24、32px） |
| `--radius-xs` / `--radius-sm` / `--radius-md` | 4px / 10px / 10px | 小标签、返回控件、按钮与输入框（按钮与输入框圆角 10–12px） |
| `--radius-card` / `--radius-lg` / `--radius-pill` | 16px / 18px / 999px | 正文面板 16px、弹窗 18px、胶囊全圆角 |
| `--font-sans` | `-apple-system, BlinkMacSystemFont, system-ui, 'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif` | 全局系统无衬线字体 |
| `--motion-fast` / `--motion-base` / `--motion-slide` | 150ms / 200ms / 180ms | 悬停与微交互 / 标准出入场 / 菜单与 Popover 淡入 |
| `--ease-standard` / `--ease-enter` / `--ease-exit` | `cubic-bezier(0.2,0,0,1)` / `(0.16,1,0.3,1)` / `(0.4,0,1,1)` | 标准、进入与退出缓动 |
| `--z-sticky` / `--z-dropdown` / `--z-drawer` / `--z-dialog` / `--z-popover` / `--z-toast` | 500 / 1000 / 1100 / 1200 / 1250 / 1300 | 吸顶、普通下拉基础、抽屉、弹窗、跨宿主 Popover/菜单与通知层级；`UiPopover`/`UiDropdownMenu`/`UiSelect` 浮层面板使用 `--z-popover: 1250`，高于抽屉（1101）与弹窗遮罩（1200），低于 Toast（1300） |

面板标题字号为 16–18px、字重 600；正文行高 1.5–1.6；日期、百分比与计数使用 `font-variant-numeric: tabular-nums`（等宽数字）。贴边导航保留直边，表格按行分隔，避免逐行卡片化。

### 语义颜色与阶段色

浅色与深色背景/文字令牌在青绿与莓红下共用；品牌主色随品牌变化：

| 令牌 / 用途 | 浅色（jade、cranberry 共用） | 深色（jade-dark、cranberry-dark 共用） |
|---|---|---|
| 画布 `--bg` | `#F2F4F5` | `#191B1D` |
| 正文纸面 `--surface` / 次纸面 `--surface-subtle` | `#FFFFFF` / `#F7F8F9` | `#252729` / `#2C2F32` |
| 标题与正文 `--text` / `--ink` | `#20262B` | `#EFF1F2` |
| 辅助信息 `--secondary` / 弱提示 `--muted` | `#505A62` / `#606970` | `#C2C8CC` / `#ACB4BA` |
| 分隔线 `--line` / 控件边界 `--line-strong` | `#DEE3E6` / `#7D878E` | `#3E4347` / `#788288` |
| 完成 `--ok`（软底 `--ok-soft`） | `#187342`（`#DDF5E7`） | `#77D99B`（`#1E4030`） |
| 提醒 `--warn`（软底 `--warn-soft`） | `#935007`（`#FFF0D6`） | `#F9BD63`（`#48331B`） |
| 逾期与错误 `--danger`（软底 `--danger-soft`） | `#BA3038`（`#FFE6E7`） | `#FF9598`（`#51292F`） |
| 信息 `--info`（软底 `--info-soft`） | `#295F9F`（`#E2EEFF`） | `#8DC1FF`（`#223B58`） |
| 玻璃基色 `--glass-rgb` / 玻璃边线 `--glass-border` | `255,255,255` / `rgba(30,43,50,.11)` | `28,28,30` / `rgba(255,255,255,.13)` |
| 浮层阴影 `--shadow-pop` / 卡片阴影 `--shadow-card` | `0 12px 40px rgba(23,34,42,.12)` / `0 1px 3px rgba(23,34,42,.035)` | `0 12px 40px rgba(0,0,0,.24)` / 无 |

| 品牌与主题 | `data-theme` | `--primary` | `--primary-hover` | `--on-primary`（主按钮文字） | `--accent-soft` |
|---|---|---|---|---|---|
| 青绿（默认浅色） | `jade` | `#126F62` | `#09594F` | `#FFFFFF` | primary 12% 混入 surface |
| 青绿深色 | `jade-dark` | `#73D8BF` | `#95E6D1` | `#192420` | 同规则随深色 surface 合成 |
| 莓红浅色 | `cranberry` | `#AA3F62` | `#8D2C4D` | `#FFFFFF` | 同规则随品牌色合成 |
| 莓红深色 | `cranberry-dark` | `#F597B5` | `#FCB4C9` | `#192420` | 同规则随品牌色合成 |

阶段条七色令牌位于 `tokens.css`：产品 `--stage-product` `#356BB1`、设计 `--stage-ui` `#7855AE`、FS `--stage-fs` `#AE4678`、开发 `--stage-dev` `#10796B`、测试 `--stage-st` `#A36117`、验收 `--stage-uat` `#B64349`、上线 `--stage-deploy` `#34804E`。阶段条上的白色缩写与底色对比度必须 ≥4.5∶1。

## 布局导航与响应式

### 页面骨架与页面名称

`App.vue` 按路由 `meta.bare` 决定是否包一层 `AppShell`：`/`（首页）、`/board`（工作看板）、`/requirements`（需求管理）、`/reports`（周报中心）、`/settings`（配置中心）为 `meta.bare: true` 裸页，不使用 `AppShell`；`/gantt`、`/ai/material`、`/dev/components` 等其余路由默认渲染在 `AppShell` 内。

- 首页 `/` 保留自身首页工具栏、`#stats` 指标条、甘特图与三栏工作区，不强套 `UiPageHeader`。
- 四个二级独立页统一使用 `.ui-page-header-shell` 包裹共享 `UiPageHeader` 与 `UiBackLink`，每页只有一个 H1。
- `AppShell` 侧栏展开宽 232 px、折叠宽 56 px；窗口低于 1280 px 默认折叠，低于 768 px 改为抽屉导航（关闭时 `inert`，打开时焦点进入并循环 Tab，Escape 关闭并返回菜单按钮，触发器带 `aria-expanded` 与 `aria-controls`）。

**页面名称规则**：页面规范名是唯一权威名称，H1、面包屑、导航项与返回文案均从同一名称映射派生：

| 路由 | 目标页面规范名（H1） | 从该页返回 `/` 时的目标返回文案 | 目标 `href` |
|---|---|---|---|
| `/` | 项目进展总览 | —（首页不显示返回链接） | — |
| `/board` | 工作看板 | 返回项目进展总览 | `/` |
| `/requirements` | 需求管理 | 返回项目进展总览 | `/` |
| `/reports` | 周报中心 | 返回项目进展总览 | `/` |
| `/settings` | 配置中心 | 返回项目进展总览 | `/` |

返回标签格式统一为「返回{目标页面规范名}」，文案必须与 `to` 指向的目标页规范名一致；禁止在 `/board` 工作看板页显示文案为「返回项目看板」却跳往 `/` 的歧义链接，也禁止硬编码文案与 `to` 脱钩。若产品后续调整规范名，只改名称映射表并同步全部引用处。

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
- **看板卡片结构与「移动到」契约**：卡片用 `<article draggable="true">` 承载拖拽，打开详情由卡片内原生 `.card-open` 按钮触发，不在按钮内嵌套其他交互控件。每张卡片在 `.card-actions` 中提供原生 `<select class="card-move-select" data-testid="card-move-select">` 作为键盘可达的「移动到」入口：`aria-label` 为「移动到：{卡片标题}」，首项为禁用的占位 `<option value="" disabled>移动到…</option>`，其余选项只列出当前分组下**当前列以外**的目标列（与当前可见看板列集合对应，排除当前列，选项 `value` 为目标列 `key`、文案为目标列名称）。选择后 `select` 立即复位为空值，并进入与拖拽 `drop` 完全相同的 `moveCardTo(card, fromCol, targetCol)` 业务入口，共用 `buildKanbanMovePlan` 业务校验：不可移动的落点给出提示且不发出写请求；需要补选阶段时打开目标阶段选择对话框（`stagePick`，确认按钮 `data-testid="stage-pick-confirm"`）；在按状态分组移向完成列时走完成确认流程，不静默写入完成状态。写请求失败时回滚乐观移动并在卡片内显示 `.card-inline-error[role="alert"]` 错误提示。不得让「移动到」绕过拖拽所用的业务校验或确认流程。
- 顶部状态胶囊 `UiSyncStatus` 通过 Teleport 挂在视口顶部水平居中，不占用 Header 文档流空间，打开或刷新状态时不改变 Header 高度。

### 响应式与防遮挡规则

- **禁止魔法像素预留**：不得以固定 `padding-right: 122px` 加绝对定位作为窄屏返回按钮的目标布局规范。窄屏主行使用自适应 flex/grid 布局：空间足够时图标、H1、可选切换项与返回同行；不足时按 DOM 顺序自然换行，`back` 保持右对齐（`margin-left: auto`）且不隐藏、不与标题或切换项重叠。
- **折叠与局部滚动顺序**：空间不足时先把低优先级工具收入「筛选」Popover（看板在 ≤1024 px 将日期与隐藏归档收入筛选，搜索、新建、返回保持可见），再折叠侧栏或让标签栏 `nav` 在 `.req-tabs-bar` 内局部横向滚动，最后才让看板列（`.kanban-board-scroll`）和时间轴（`#gantt-scroll`）在各自容器内横向滚动。滚动容器必须设 `min-width: 0`（flex 子项）。任何视口下 `document.documentElement.scrollWidth <= window.innerWidth`。
- **看板列头与吸顶**：列头在桌面可吸附在玻璃页头下方，吸附偏移按页头实测高度计算（不得写死 73 px 而不随换行更新）；≤800 px 时列头不吸顶，避免遮挡列头与拖拽落点。
- **焦点不被吸顶区遮挡（WCAG 2.2 AA 2.4.11）**：可聚焦元素设置 `scroll-margin-top`（不小于吸顶壳实测高度 + 8 px）与 `scroll-margin-bottom`（不小于固定底栏高度 + 8 px），滚动容器设置对应 `scroll-padding`。Tab 或脚本聚焦、`scrollIntoView` 后，焦点环与控件完整落在可视区域内，不被吸顶 Header、列头或底栏覆盖。
- **200% 文字放大与缩放（WCAG 2.2 AA 1.4.4、1.4.10）**：浏览器文本缩放至 200% 时，标题、返回、分段控件、工具栏和底栏按钮不得重叠、截断关键文案或把主操作挤出视口；允许控件增高、换行或将低频按钮收进「更多」菜单。页面缩放至 200%（1440 px 视口等效 720 CSS px 宽；320 CSS px 宽时检查 400% 等效回流）除时间轴、看板列等二维布局外不得出现页面级横向溢出，二维内容在自身容器内滚动且所有命令仍可达。固定单行底栏在放大空间不足时优先收纳左侧低频动作到菜单，保持「取消」与主操作可见且互不重叠。

## 材质颜色与背景

### 品牌与深浅色外观

- 用户在界面手选「青绿」（`jade`）或「莓红」（`cranberry`）两种品牌色，不提供应用内独立的深浅色开关。
- 深浅色跟随系统 `prefers-color-scheme`：浅色应用 `jade` / `cranberry`，深色应用 `jade-dark` / `cranberry-dark` 令牌（`data-theme` 同步设置）。
- 浏览器存储中旧的 `jade-dark` / `cranberry-dark` 偏好读取时归一为品牌色 `jade` / `cranberry` 并写回存储；存储中只保存品牌色。
- 一次只显示一种品牌色，限主动作、选中、焦点及进度。完成、警告、逾期、信息色和阶段色用于编码数据，必须同时提供文字或图形，不仅靠颜色区分。

### 材质使用范围与默认参数

侧栏、顶栏、悬浮工具栏、菜单、弹窗、抽屉和首页指定区域可使用雾面材质。材质沿导航方向缓慢变化，不做发光边缘、镜面高光叠加或厚重阴影。

| 材质区域（`web/src/stores/materials.ts` 键） | 默认不透明度（浅色） | 默认模糊 | 说明 |
|---|---|---|---|
| 首页顶部工具栏 `toolbar` | 64% | 30 px | 首页工具栏玻璃层 |
| 首页统计指标 `stats` | 78% | 28 px | 多项指标共享一层底与分隔线 |
| 首页甘特图滚动区 `timeline` | 85% | 24 px | 固定表头与左栏保留实底 |
| 首页工作 `tasks` / 风险 `risks` / 汇报沟通决策 `agenda` | 82% / 82% / 82% | 28 px / 28 px / 28 px | 三栏面板底色 |
| 首页表单输入框区域 `fields` | 96% | 0 px（无模糊） | 输入控件本身使用实底 `--surface` |
| 侧栏 `sidebar` | 58%（深色默认 60%） | 30 px | 共享侧栏 |
| 顶部导航 `topbar` / 悬浮工具栏 `floating` | 64% / 64% | 30 px / 30 px | 顶部导航与悬浮工具 |
| 菜单 `menu`（含 Popover、下拉菜单） | 72% | 30 px | 菜单直接模糊下方背景，不在父容器加 `backdrop-filter` 裁切采样背景 |
| 弹窗 `dialog` / 抽屉 `drawer` | 72% / 72% | 32 px / 32 px | 调节外层材质；内部正文阅读区叠加纸面 |

- 常规模糊 30 px，小工具 28 px，大窗口 32 px，饱和度 120%。独立工作区的编辑器、表格、时间轴固定表头和输入控件使用实底或高不透明度纸面。
- 弹窗正文在 72% 窗口底色上叠加 86% 纸面（合成不透明度约 `0.86 + 0.14×0.72 ≈ 96%`）。正文阅读区不叠加第二层玻璃模糊。
- 「配置中心 → 外观与偏好 → 区域不透明度与模糊度」支持按区域调节：底色不透明度 0–100%、背景模糊 0–48 px，步长均为 1。点击区域名或拖动滑块即时预览；文字、图标与进度条本身不参与透明度调整。
- 设置保存在当前浏览器 `localStorage` 键 `tm2.materials`，同源标签页同步，浅色主题间共用；新增区域在 `web/src/stores/materials.ts` 注册默认值，经根元素 `--mat-区域键-opacity` 和 `--mat-区域键-blur` 接入样式。「重置」单行只清除该区域设置，「全部恢复默认」同时恢复首页与共享两组，不改变背景图片、品牌色或看板偏好。
- 首页概览、工具栏、甘特图和三栏之间统一留 16 px 间距，不为背景图额外留白；窄屏与纯色背景沿用同一间距。

### 材质与背景组合的全量对比度规则

- 所有允许的设置组合都必须满足文字与控件对比度，不得只验默认值：任意区域不透明度（含 0%、50%、100% 与默认极值区间）、任意模糊值（0–48 px）、四种品牌×深浅色主题、纯色或任意内置背景图（含「地球晨光」「莓红渐变」）以及用户上传的合法自定义图片、菜单/Popover 叠在玻璃页头或弹窗上。
- 量化阈值：普通文本与图标文字 ≥4.5∶1；大字号文本（≥24px，或 ≥18.66px 且字重 ≥700/粗体）≥3∶1；焦点环、控件边界、状态图形等非文字关键视觉信息 ≥3∶1（WCAG 1.4.3、1.4.11）。
- 对比度必须按浏览器最终渲染的合成色计算：对半透明前景与多层半透明背景逐层做 sRGB alpha 合成，并在背景图明暗不同区域取局部最不利采样点计算相对亮度比值；不得直接拿 `rgba(...)` 的原始 RGB 或不透明令牌表 hex 充当合成结果。
- 材质透明度降低时，文字直接承载面必须有保底衬底（高不透明度纸面 scrim、局部实底标签底或随不透明度下降自动补偿的遮罩层），保证背景图再亮或再暗时合成后的文字对比度仍达标。不得通过限制用户可用不透明度区间来回避文字可读性；滚动内容经过玻璃下方时也不能让滚动文字直接透过低不透明度材质干扰阅读。
- `UiSyncStatus`、菜单、Popover、Tooltip 等浮层在任意背景上都必须自带满足对比度的实底或高不透明度衬底，不能依赖背后碰巧是浅色或深色。

### 首页背景与系统辅助显示

- 「配置中心 → 外观与偏好 → 首页背景」提供内置「地球晨光」「莓红渐变」、纯色和自定义图片。「莓红渐变」以 `#D31145` 为底色多向渐白、居中铺满；默认原图桌面端向上取景、窄屏减少顶部留白；自定义图片居中铺满并裁切超出视口部分。
- 首页背景模糊可调 0–16 px，默认 1 px，独立于区域材质模糊。设置保存在 `tm2.homeBackground`，同源标签页同步。自定义图片仅保存在本地，限 2 MB 以内的 JPG、PNG 和 WebP；切换纯色保留已选图片，「移除自定义图片」清除它。保持背景图原有的色彩处理，不用全局滤镜把深图漂白。
- **Increase Contrast（`@media (prefers-contrast: more)`）**：启用后，玻璃/雾面材质（页头壳、侧栏、顶栏、菜单、Popover、弹窗、抽屉外层与首页各区）回退为实底 `--surface` 或合成不透明度 ≥98% 的材质并取消 `backdrop-filter`；正文优先使用 `--text`，辅助文字对比度提升至 ≥7∶1（或对比度不低于默认且满足 4.5∶1 的基础上使用更高对比令牌），边框使用 `--line-strong` 或 `--text`，焦点环保持 ≥2 px 且与相邻颜色对比度 ≥3∶1，状态色同时配合图标或文字。
- **Reduce Transparency 与不支持模糊**：`@media (prefers-reduced-transparency: reduce)` 或 `@supports not (backdrop-filter: ...)` 时保留用户存储设置但界面使用实底（`--surface` / `--sidebar` 实色），不显示透明文字叠加。
- **强制颜色 `forced-colors: active`**：使用系统色 `Canvas`、`CanvasText`、`ButtonText`、`Highlight`、`LinkText`；背景图与玻璃透明效果退出，分段选中项有 `Highlight` 外框，焦点环与关闭按钮清晰可见，状态区分不依赖颜色。

## 组件与交互

### 独立页面返回控件（UiBackLink）

- 返回使用链接 `RouterLink`，放在页面标题栏右上角，与 H1 垂直居中并位于主行最末端；DOM 顺序与视觉顺序一致。将返回放在右上角属于项目定制（Apple 通常将 Back 放在工具栏前缘），视觉与交互遵循 [Apple Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) 的低强调与清晰分组原则。
- 组件契约：`UiBackLink` 接收 `to` 与可配置的目标名称（如 `label` 或 `backLabel`），文案按「返回{目标页面规范名}」生成，不硬编码固定单一文案；首页 `/` 不显示返回链接。
- 视觉规格：左箭头 16 px SVG（线宽 2 px，`aria-hidden="true"`）+ 文字 13–14 px；高 32 px、水平内边距 8 px、圆角 `var(--radius-sm)`。默认 `1px solid var(--line)` 边框、`var(--surface)` 背景、`var(--shadow-card)` 轻阴影、`var(--primary)` 文字，不用品牌色填充或危险色。
- 状态：悬停背景 `var(--accent-soft)`、边框为 primary 与 line 的 `color-mix`、箭头 SVG 左移 2 px；按下按钮下移 1 px 并去阴影（布局外尺寸不变）；焦点使用 2 px 焦点环与 2 px 偏移；强制颜色模式使用 `ButtonText` 边框并去阴影。过渡仅含背景色、边框色、阴影与位移，时长 `var(--motion-fast)`（150 ms）、缓动 `var(--ease-standard)`；Reduce Motion 时取消位移。

### 浮层类型、尺寸与结构

共享组件为 `UiDrawer.vue`、`UiDialog.vue`、`UiCloseButton.vue`、`UiPopover.vue`、`UiDropdownMenu.vue`，从 `components/ui/index.ts` 导出，样式在 `ui.css`，过渡在 `styles/motion.css`。业务调用只传 `size` 档位，不得传像素 `width`（组件不提供 `width` prop）。

| 类型 | 组件与参数 | 适用任务 | 尺寸与关闭规则（项目定制像素） |
|---|---|---|---|
| Drawer（抽屉） | `UiDrawer`，`size="sm\|md\|lg"` | 详情查看、连续编辑、长表单与分段配置 | 宽 `sm` 400 px、`md`（默认）560 px、`lg` 720 px；高 `100dvh`，`max-width: 100vw`；右侧停靠，左上角关闭 |
| Dialog（普通弹窗） | `UiDialog`，`variant="default"`，`size="sm\|md\|lg\|xl"` | 短任务、局部表单、创建或生成确认 | 宽 `sm` 400、`md`（默认）560、`lg` 720、`xl` 880 px（`xl` 仅限并排复杂内容）；`max-height: calc(100dvh - 48px)`，右上关闭 |
| Alert（警示确认） | `UiDialog`，`variant="alert"` | 明确或危险的简短决策（删除、放弃修改、覆盖、环境切换确认） | 固定 400 px（强制 `sm` 面板类）；`role="alertdialog"`；不显示叉号；遮罩点击不关闭；Escape 等同取消 |
| Popover / Menu | `UiPopover`、`UiDropdownMenu`、`UiSelect` 菜单 | 轻量上下文命令、筛选补充或少量选项 | 非模态锚点浮层（面板 z-index 为 `--z-popover: 1250`）；点击外部或 Escape 关闭；键盘模型见下文；不被宿主面板裁切或压在面板下 |

- `.ui-overlay` 上下内边距 24 px、左右各 16 px，Dialog 面板 `max-width: 100%`，390 px 等窄视口下距左右边缘至少 16 px，最大高度不超过视口高度减 48 px。
- 标题栏（`.ui-drawer-header` / `.ui-dialog-header`）：最小高 60 px、水平内边距 20 px、垂直居中且不随正文滚动；标题 `.ui-drawer-title` / `.ui-dialog-title` 为 `16px / 24px`、字重 600、`margin: 0`。
- Drawer DOM 与视觉顺序：`header.firstElementChild` 为 `UiCloseButton`，依次为「关闭 → 标题 → 其他操作（`#header-actions`）」。普通 Dialog 标题左对齐（`flex: 1`），`UiCloseButton` 为标题栏最后一个子元素（右上角）。
- `UiCloseButton` 规格：原生 `<button type="button">`，28×28 CSS px 点击区（不放大为 44 pt）、16 px 叉号 SVG、2 px 线宽、图标 `var(--secondary)`、默认透明背景、悬停 `var(--accent-soft)`、圆角 `var(--radius-sm)`；SVG `aria-hidden="true"`，`aria-label` 为「关闭」「关闭详情」或「关闭抽屉」；焦点环 2 px。不用红色或品牌色填充，不用「关闭」文字。Alert 不渲染 `UiCloseButton`。
- 固定底栏（`.ui-drawer-footer` / `.ui-dialog-footer`，`#footer` 插槽）：`min-height: 64px`、内边距 `12px 20px`、`column-gap: 8px`、默认单行 `nowrap`、作为面板 flex 末项不收缩（`flex: none`）、实底 `var(--surface)`、顶部分隔线 `1px solid var(--line)` 与轻量上向阴影。空间不足时按「响应式与防遮挡规则」收纳低频按钮，禁止按钮互相覆盖。按钮顺序：危险或低频操作在最左（`.ui-footer-start` 加 `margin-right: auto`），取消紧挨主动作左侧，主动作在最右且为最后一个按钮。
- 正文与滚动：`.ui-dialog-body` / `.ui-drawer-body` 是正文主滚动容器（`flex: 1 1 auto; min-height: 0; overflow-y: auto`），底栏是滚动容器的兄弟节点而非后代，绝不覆盖字段或焦点；正文内可聚焦元素设 `scroll-margin-bottom`，长正文滚到底后最后一个输入框聚焦时其底缘不高于底栏顶缘 +1 px。
- Alert 行为：底部提供明确「取消」按钮（文字「取消」或明确的保留修改文案）与结果按钮（如「确认删除」）。点击「取消」或按 Escape 只走取消/关闭语义，不执行结果回调。Alert 只承载简短决策；需要输入名称等多字段确认（如输入名称确认删除）使用 `size="sm"` 普通 Dialog。

```text
┌ ×  抽屉标题                 上下文操作 ┐        ┌ 普通弹窗标题                       × ┐
├────────────────────────────────────────┤        ├──────────────────────────────────────┤
│ 可滚动正文（抽屉主滚动区）               │        │ 正文（独立滚动）                     │
├────────────────────────────────────────┤        ├──────────────────────────────────────┤
│ 危险操作          取消  主要操作         │        │                    取消  主要操作    │
└────────────────────────────────────────┘        └──────────────────────────────────────┘
```

### 模态叠放白名单与 `close` 契约

**模态叠放白名单**：默认不叠开模态。除下表明确允许的组合外，存在可见 `dialog[open]` 或 `[aria-modal="true"]`（排除 `hidden`、`display:none`、`visibility:hidden` 或祖先隐藏的节点）时，不得再打开新的普通 Drawer、Dialog 或命令面板。共享白名单判断应集中在浮层管理逻辑中，业务页面不得绕过。

| 底层已打开图层 | 允许叠开的顶层 | 约束 |
|---|---|---|
| 抽屉或普通 Dialog（含记录抽屉栈顶层、需求抽屉、看板新建抽屉） | 未保存修改/放弃草稿确认：`UiDialog` `variant="alert"`；看板新建抽屉的三选未保存确认为原生 `<dialog>`（继续编辑 / 放弃修改 / 保存并关闭） | 模态总层数 ≤2；Alert 的 Escape 只关闭 Alert 并返回原抽屉触发控件；Alert 遮罩不关闭 |
| 记录抽屉栈顶层抽屉（`DrawerStack`） | 由该抽屉直接发起的删除/冲突确认（`DeletePreviewDialog` `size="sm"`、删除进展 `Alert`、`ConflictDialog`） | 只允许一层确认浮层；结果只返回原抽屉；不得再叠第三层模态 |
| 页面或任意模态/非模态层 | 非模态锚点浮层：`UiPopover`、`UiDropdownMenu`、`UiSelect` 菜单 | 不计入模态叠放；z-index 必须高于所在抽屉/弹层面板且不被裁切；Escape 只关最上层锚点浮层，不穿透关闭下层模态 |
| 记录抽屉栈（下钻查看下一记录） | `DrawerStack` 内部下一层记录抽屉 | 属于同栈推进；下层抽屉设 `inert`、移出 Tab 顺序，`aria-modal="true"` 仅栈顶保留 |

- **命令面板互斥**：任何可见模态或抽屉打开时按 Mod+K（Mac `⌘K`，其他平台 `Ctrl K`）不叠开命令面板；命令面板自身已打开时 Mod+K 只关闭命令面板。命令面板关闭后焦点返回触发按钮或 `[data-palette-trigger]`。
- **原生 `<dialog>` 与非共享浮层**：原生 `dialog.showModal()` 打开的对话框同样受可见模态检测约束；自绘浮层若声明 `aria-modal="true"` 必须真正执行背景 `inert`、焦点约束和栈顶 Escape，不得只声明语义而不拦截交互。

**`requestClose` 与 `close` 事件契约**：

1. 共享浮层的关闭叉号、Escape、允许的遮罩点击和底部「取消」全部进入同一 `requestClose(reason)` 入口，`reason` 为 `'close-button' | 'escape' | 'overlay' | 'cancel'`。
2. `requestClose` 只发出关闭请求（`cancel` 与 `update:open(false)`，或使用 `defineModel` 的对应写请求），**不在发出请求时同步发出 `close`**。
3. 父级通过不更新 `open`（如未保存 dirty guard 拦截、异步保存未完成）拒绝关闭时，`open` 保持 `true`，浮层保持可见，**不得发出 `close`**，也不得丢失输入或草稿。
4. 只有当 `open` 实际变为 `false` 且浮层完成退出（`v-if` 移除或关闭过渡结束，至少保证面板已从可交互树移除且模态锁已释放）后，组件才向父级发出一次 `close`。组件内部通过监听 `open` 的 `true → false` 迁移统一发出 `close`，避免手动 emit 与 watch 重复发送；一次实际关闭只发一次 `close`。
5. 父级销毁整棵组件（`v-if` 卸载）而未经过关闭流程时，可在卸载清理中按业务约定补发或视为销毁，但不得产生「关闭被拒绝却收到 `close`」的情况。抽屉栈、自绘需求抽屉与看板新建抽屉遵循同一外部可观察语义：`close` / 关闭完成回调只在真正关闭后触发。
6. 选择「保存并关闭」时必须先执行保存，保存成功后才把 `open` 置 `false` 并触发后续 `close`；保存失败保持打开、保留草稿并显示错误与稳定重试入口。选择「放弃修改」由业务显式丢弃草稿并设置 `open=false`。

### 焦点、图层锁与动效

- `useOverlayFocus`（`components/ui/shared.ts`）：打开时压入模块级 `overlayStack`，引用计数锁定 `body` 滚动（`overflow: hidden`），首次锁定时给 Teleport 外的 `#app` 设置 `inert`；下一个 tick 聚焦面板内首个可聚焦元素或面板本身（`tabindex="-1"`）。Tab / Shift+Tab 在栈顶面板内循环，跳过 `hidden`、`inert`、`disabled`、`aria-hidden="true"` 和不可见元素。
- 只有 `overlayStack` 栈顶响应 Escape 和 Tab（并 `stopPropagation` / `preventDefault`）；下层共享浮层由栈顶遮罩拦截指针，不响应键盘。关闭或卸载时先弹出栈标记、移除监听、释放引用计数（恢复 `body` 原 `overflow` 和 `#app` 原 `inert` 属性值），再把焦点还给打开前的 `previousActive`（仅当其仍连接在文档中且可见）。
- 焦点回退链：触发元素已失效（如卡片被筛选移除或删除）时，记录抽屉栈优先按 `data-card-key` 找回原卡片的 `.card-open` 按钮，再回退到 `[data-palette-trigger]`、`[data-testid="kanban-new-btn"]`、`.app-main` 或 `main`。自绘业务抽屉复用同一回退优先级，不与 `DrawerStack` 或 `useOverlayFocus` 双重抢焦点。
- 过渡参数（位于 `motion.css`）：Drawer 面板 `.drawer-panel-*` enter 200 ms、leave 160 ms，位移 `translateX(16px)` + 透明度，仅动画 `transform` 与 `opacity`；遮罩 `.drawer-overlay-*` opacity 200 ms / 160 ms。Dialog `.ui-dialog-*` 面板 enter 200 ms、leave 160 ms，位移 `translateY(4px)` + 透明度，遮罩 opacity 200 ms / 160 ms。菜单与 Popover 淡入 180 ms（`--motion-slide`），悬停过渡 150 ms（`--motion-fast`）。展开与关闭不改变周围正文布局宽高。
- Reduce Motion：根元素 `.reduce-motion` 或属性 `data-reduced-motion="1"`（由 `useMotion` 同步设置）或系统 `prefers-reduced-motion: reduce` 命中时，过渡时长压至 ≤1 ms，Drawer/Dialog 出入场位移与叠层位移为 `transform: none !important`；居中胶囊保留水平居中所需的 `translateX(-50%)`。打开、关闭、焦点约束、锁释放和焦点返回仍完整执行。

### Popover 与菜单键盘模型

`UiPopover` 与菜单类非模态浮层必须满足以下键盘契约：

- **触发器语义**：触发器是原生可聚焦 `<button type="button">`（或由组件渲染真实 button），带 `aria-expanded`（与 `open` 同步）与 `aria-controls`（指向浮层面板唯一 `id`）。禁止只用 `<span @click>` 充当交互触发器。浮层容器为 `role="dialog"`（非模态，不设 `aria-modal="true"`），有 `aria-label` 或 `aria-labelledby` 指向标题。非模态 Popover 不锁 `body` 滚动、不给 `#app` 设 `inert`。
- **打开与 Enter**：鼠标点击触发器切换开关；键盘聚焦触发器时按 `Enter`（或 `Space`）切换开关。通过键盘打开后，下一个 tick 焦点进入浮层内第一个可聚焦控件；浮层内无可聚焦控件时聚焦浮层容器本身（`tabindex="-1"`）。
- **Tab 与 Shift+Tab 顺序**：
  - 焦点在浮层内时，Tab 按浮层内 DOM 顺序前进；Shift+Tab 按 DOM 逆序后退。顺序与视觉阅读顺序一致，不因 Teleport 位置跳到无关页面元素或先跳回远处触发器。
  - 焦点在浮层最后一个可聚焦项时按 Tab：关闭浮层，焦点自然落到触发器在页面中的下一个可聚焦兄弟/后续元素（与阅读顺序一致），不陷入死循环。
  - 焦点在浮层第一个可聚焦项时按 Shift+Tab：焦点返回触发器按钮（再按 Shift+Tab 继续向页面前方移动）。
  - 因 Tab 移动导致焦点离开浮层与触发器范围时（`focusout` 到外部），浮层随之关闭；指针点击外部同样关闭，但不执行主动回焦。
- **Escape**：焦点在浮层内或触发器上按 Escape，关闭浮层，`preventDefault()` 并 `stopPropagation()`（不连带关闭下层抽屉或弹窗），焦点返回触发按钮。
- **焦点返回**：只有以下关闭路径把焦点送回**该浮层对应的触发按钮本身**：键盘或再次激活触发器关闭（Enter/Space 或触发器按钮上的激活点击）、按 Escape 关闭、键盘选中选项后关闭（Enter/Space），以及从浮层首项 Shift+Tab 返回触发器。执行回焦时目标必须是触发按钮本身，不得返回包装 `<span>` 或包装器内其他按钮；若触发按钮已移除或不可见，回退到其所属工具栏或最近的 `main` landmark。以下两条路径**不得主动把焦点拉回触发器**：Tab 顺序自然离开（焦点交给触发器之后的下一个页面元素）；**指针点击外部关闭**（点击外部输入框、按钮、链接时，焦点按浏览器对点击目标的自然处理放置在被点击目标或文档默认焦点上，组件代码不得调用 `focus()` 把焦点抢回触发器或包装元素）。`UiDropdownMenu` 与 `UiSelect` 保持方向键上下移动、Home/End（如支持）、Enter 选中、Escape 关闭返回触发器，跳过禁用项；`UiDropdownMenu` 触发器提供 `aria-expanded` 与 `aria-controls`，`UiSelect` 高亮项通过 `aria-activedescendant` 关联。

### 表单与校验

- **标签与必填**：每个表单控件有程序化关联标签（优先可见 `<label for="...">` 与控件 `id` 对应，其次 `aria-label` 或 `aria-labelledby`）。必填项同时有可见必填标识与 `aria-required="true"` 或原生 `required`。占位符不能替代标签。
- **错误关联**：校验失败字段设置 `aria-invalid="true"`（无错误时移除属性或设为 `false`），边框使用危险色并保留文字错误。错误文本放在字段附近、拥有唯一 `id`，控件通过 `aria-describedby` 引用该 `id`（如已有提示文本 id 则一并保留，空格分隔）。页面或浮层顶部的 `role="alert"` 错误横幅用于整体说明，不能替代字段级 `aria-describedby`。原生 `<select>`、自定义下拉、Markdown 富文本输入与弹窗内小表单全部适用，不得只对 `UiInput` 生效。
- **首错焦点**：提交或保存触发校验失败时，保持浮层打开与全部输入，待错误属性渲染完成后，按 DOM/视觉顺序找到第一个无效控件并执行聚焦与滚动进入视口（`focus({ preventScroll: true })` 后 `scrollIntoView({ block: 'center' })` 或等效平滑策略，同时确保不被吸顶 Header 与固定底栏遮挡）。错误汇总横幅中的错误项可提供锚点链接跳转至对应字段。
- **提交中状态**：异步保存期间主动作按钮禁用重复提交，按钮文案显示「保存中…」并在表单或浮层上设 `aria-busy="true"`（或字段级 busy）。保存中不得提前触发成功反馈或 `close`。
- **成功与失败**：只有服务端确认写入成功后才清除脏标记、关闭浮层（若流程为保存即关闭）或显示成功状态。保存失败保留所有输入与草稿、聚焦或播报错误摘要（`role="alert"`），并提供稳定、可键盘聚焦的「重试」按钮；重试按钮不自动消失，重复点击幂等安全（使用当前版本号/冲突令牌，防重复创建）。冲突（版本过期）走冲突对话框或显式刷新重载流程而非普通失败重试；保存返回 412 时禁用保存按钮、隐藏普通保存重试并拦截未确认二次提交，胶囊/页面重试入口转入重新加载与冲突解决，`lastWas412` 一直保持到重载成功，重载中及失败后均禁止保存。
- **dirty guard**：有未保存修改时，关闭叉号、Escape、遮罩和路由离开都进入未保存确认（Alert 或看板新建原生三选 `<dialog>`），提供继续编辑、放弃修改（或保存并关闭）的明确选择，不绕开守卫直接清空状态。

### 路由、菜单与全局交互细节

- 路由切换使用 `<a>` / `RouterLink` 并标注 `aria-current="page"`，不伪装为 `tablist/tab`。同一页面内真正的标签页若使用 `tablist`，必须实现 `tab`、`aria-selected`、`aria-controls` 对应 `tabpanel` 与方向键切换模型。
- 快捷键提示按平台显示：Mac（用户代理含 `Macintosh`/`Mac OS X` 且非移动设备）显示 `⌘K`，其他平台显示 `Ctrl K`。不劫持浏览器和系统保留快捷键。
- 测试环境横幅与 `AppShell` 用纵向 flex 共享 `100dvh`：横幅保持自身高度，主区占剩余高度，横幅不压缩内容也不让工作区文档超出视口高度。裸页首页和看板保持自身布局。
- 减少动态偏好：应用根部统一初始化 `tm2.reducedMotion.manual` 与密度设置；手动勾选或系统 `prefers-reduced-motion: reduce` 任一启用即设置根元素 `.reduce-motion` 与 `data-reduced-motion`，离开设置页继续生效；手动 false 不覆盖系统 true。

## 页面状态与数据可视化

### 页面状态矩阵

页面与独立数据分区（如首页指标、甘特图、三栏列表、需求列表）必须按状态矩阵呈现。未知或失败的数据不得显示为 `0` 冒充正常值。

| 状态 | 触发条件 | 呈现方式 | 恢复入口与键盘/ARIA | 禁止行为 |
|---|---|---|---|---|
| 加载 loading | 首次进入拉取或刷新请求未完成 | 首次加载用骨架屏（`UiSkeleton` 等）保留布局轮廓；局部刷新保留已渲染内容，局部容器 `aria-busy="true"`，配 busy 状态提示 | 请求完成自动更新；加载超 5 秒仍持续显示 busy，不假装完成 | 整页闪烁空白；超过固定秒数自动把未完成加载改成「已同步」 |
| 空 empty | 请求成功但数据集为空 | 区分「尚无业务数据」（`UiEmptyState` + 创建主操作，如「新增需求」）与「筛选无匹配」（说明筛选条件过窄 + 「清除筛选」按钮） | 创建按钮与清除筛选按钮键盘可达，有可见焦点环 | 把空态显示成报错红字或技术异常 |
| 部分失败 partial | 多数据源/多分区页面中部分接口失败（如指标成功、甘特失败） | 成功分区正常显示；失败分区原位显示错误摘要（原因可读）与重试按钮，保留该分区上次成功数据时明确标注「上次更新数据」 | 每个失败分区有独立「重试」按钮，只重新请求该分区，不重置其他分区筛选与滚动位置；错误容器 `role="alert"` 或文字可读 | 把一个分区失败渲染成整页空白；把失败分区的指标显示为 0；让错误提示 5 秒自动消失且无处可重试 |
| 离线 offline | `navigator.onLine === false` 或请求因网络不可达失败 | 顶部或内容上方持续显示离线提示条，说明当前展示的是已加载/缓存数据；保留本地草稿编辑能力 | 恢复在线（`online` 事件）后提供「重新连接 / 刷新数据」或自动拉取并明确告知结果；写操作提交在离线时明确阻止并提示原因（不静默丢弃提交内容）；离线提示持续到恢复，不自动消失 | 离线时提示「已保存到服务器」；自动清空未提交表单 |
| 无权限 forbidden | 接口返回 401 未认证或 403 权限不足 | 401 提示登录状态失效并给登录/重新认证入口（带当前路径回跳）；403 原位显示无权限说明与可返回的安全页面链接 | 链接键盘可达；说明需要何种权限或联系管理员，不暴露内部堆栈 | 无限自动重试 401/403；循环弹出对话框；白屏 |
| 过期 / 冲突 stale / conflict | 数据版本落后于服务端（`rev` 不匹配、409 冲突）或同源标签页数据已更新 | 保存冲突时保留用户当前编辑内容，打开冲突处理界面（如 `ConflictDialog`）说明他人已修改；浏览中的陈旧数据给非阻塞「数据已有更新，点击刷新」提示 | 冲突界面提供明确的重载最新版本/对比后重新编辑路径；关闭冲突框不丢弃本地未保存输入；键盘可操作并有焦点约束与返回 | 静默用本地旧版本覆盖他人新数据；冲突后自动关闭表单清空输入；把冲突当作普通成功保存 |

### 状态反馈组件契约（`UiSyncStatus` 与 `UiToast`）

**职责划分**：`UiSyncStatus` 用于载入、刷新、保存等任务进度的顶部居中胶囊反馈；`UiToast` 用于离散操作结果的轻量通知。持续需要用户处理或重试的错误，除状态提示外还必须在页面、分区或表单内提供常驻错误说明与「重试」按钮（或让错误胶囊本身包含可聚焦重试按钮），瞬时胶囊与自动消失 Toast 不得作为错误的唯一承载。

`UiSyncStatus` 契约：

- API：接收 `text: string` 与状态 `status: 'busy' | 'success' | 'error'`（兼容迁移期可保留 `busy` / 错误标志映射，但组件内部三态互斥，不再把「非 busy 且 text 非空」一律当作成功）。`text` 为空时隐藏；组件卸载时清理计时器。业务只传状态与文案，不在页面重复实现隐藏计时逻辑。
- 三态行为：
  - `busy`：显示旋转加载图标（`var(--primary)`，`aria-hidden="true"`）与进行中文案。只要任务未完成就持续显示，禁止固定 5 秒隐藏 `busy`。同一任务 `busy` 文案细微变化不重置可见性；慢请求持续 10 秒、30 秒也保持可见。
  - `success`：仅在确认用户触发的保存/写入或明确手动同步成功后进入。显示成功勾图标（`var(--ok)`，`aria-hidden="true"`），可在 3000–5000 ms 后通过退场动效隐藏；若 `text` 更新为新一次任务则立即响应新状态。初始进入页面（包括初始数据加载刚完成）或页面空闲、未发生用户触发写操作时，不得弹出「已同步」或成功勾（初始加载只结束 `busy` 状态）。
  - `error`：显示错误图标（`var(--danger)` 的感叹号/叉号图形，`aria-hidden="true"`），严禁显示成功勾或 `--ok` 图标。不自动消失（不挂 5 秒隐藏计时器），直到进入新的 `busy`、手动关闭（若提供可聚焦关闭按钮）或业务确认恢复。错误文案直接说明失败对象（如「保存失败」），重试入口稳定可达。
- 位置与外观：Teleport 到 `body`，`position: fixed`、水平居中（`left: 50%` + `translateX(-50%)`）、`top: 10px`；存在 `.global-test-banner`（z-index 1500）时 `top: 40px` 避免遮挡与被遮挡。胶囊高约 32 px、水平内边距 12 px、圆角 `var(--radius-pill)`、字号 `var(--fs-sm)`（13 px），背景使用满足文字对比度的 `--glass-strong` 或实底 `--surface`、`--glass-blur`（减少透明时关闭）、`--glass-border` 与 `--shadow-pop`。
- 交互与图层：纯状态展示时整层 `pointer-events: none`，不进入 Tab 顺序、不抢焦点、不接管抽屉/弹窗的模态锁。若 `error` 态内置「重试」或关闭按钮，则按钮单独 `pointer-events: auto`、可 Tab 聚焦、有 ≥24×24 CSS px 点击区与可见焦点环；焦点不在胶囊上时不得因鼠标经过打扰用户当前操作。z-index 使用 `--z-toast`（1300），低于全局测试环境横幅。
- 播报语义：胶囊根节点 `aria-atomic="true"`。`busy` 与 `success` 使用 `role="status"`、`aria-live="polite"`；`error` 使用 `role="alert"`（或 `aria-live="assertive"`），若同屏已有常驻 `role="alert"` 错误块则避免双重重复播报。`status` 变化（含 `busy → error` 文案不变但图标/角色变化）也要正确触发辅助技术状态感知。
- 动效与 Reduce Motion：入退场用 Vue `Transition`，时长 `var(--motion-base)`（200 ms，允许 180–220 ms），含透明度、约 8 px 位移（`translateY(-8px)`）与约 `scale(0.96)`，全程保留 `translateX(-50%)`；只过渡 `opacity` 与 `transform`，不动画 `width`。Reduce Motion 或 `.reduce-motion` / `data-reduced-motion="1"` 下取消位移、缩放与旋转（保留居中变换），状态展示、三态切换与 `success` 定时退场仍正常。

`UiToast` 与局部通知（`composables/useToast.ts`、`UiToast.vue`）契约：

- 类型与角色：`ok` / `info` / `warn` 根节点用 `role="status"`，`danger` 用 `role="alert"`。图标或颜色与类型严格对应，错误不得复用成功勾。
- 时长与重试：`info` 默认 3000 ms、`ok` 默认 3000 ms、`warn` 默认 4000 ms 可自动消失（悬停或聚焦到关闭按钮时暂停计时为佳）；`danger` 错误通知默认不自动消失（`duration` 默认 0），带可键盘聚焦的「关闭通知」按钮（28×28 px 或满足 24×24 px 最小目标尺寸，点击区与样式协调）。触发失败的原位表单/页面必须另有稳定「重试」入口，不能只靠 Toast；Toast 仅在绑定真实重试回调时显示「重试」按钮，且重试闭包必须捕获不可变的原目标 ID/行与原请求参数（重发原异步操作请求，不读取后来选择的新目标）；破坏性删除不在 Toast 提供重试，重试留在原确认层/原位按钮，无回调或输入校验/状态提示不得渲染假重试按钮。
- 首页旧局部 `#toast`：错误态（`.err`）同样使用 `role="alert"`，且错误说明同时保留在页面内可重试位置，不以 2.8 秒自动消失作为唯一错误反馈。

### 首页指标规范（`#stats`）

- 结构：首页「进度 / 已完成 / 逾期 / 临期 / 风险」等指标共享一层雾面底色与分隔线，不做五个悬浮卡片争夺视线。数字使用等宽数字与清晰层级，标签文字左对齐，计数与百分比按现有版式对齐。
- 数值编码：百分比带 `%`、计数带总数分母（如适用）；逾期与风险同时用文字标签与色调表达，不仅靠颜色。无计划项时分母为 0，进度显示「—」而非误导性的 `0%` 或 `100%`；某指标加载失败时该项显示「—」并给重试，不显示 `0`。
- 交互与键盘：可点击指标使用原生 `<button type="button">`（或内部主按钮），`Enter`/`Space` 触发打开对应明细对话框（`#metric-details`，原生 `<dialog>`，`aria-labelledby="metric-title"`）。明细列表支持方向键上下移动与 Escape 关闭；关闭后焦点返回原来点击的指标按钮（风险类明细若切换视图，焦点落到新视图标题或首个条目）。指标按钮有 2 px 可见焦点环，在默认与自定义背景下文字对比度 ≥4.5∶1。

### 首页甘特图规范（`V1Gantt.vue`）

- **坐标与表头**：顶部时间坐标为季度（`.axis-q`）与月份（`.axis-m`）双层刻度，月份标签显示如「1月」，标签不重叠；表头与左侧模块/阶段名称栏固定（sticky）并使用实底 `--surface`（或不低于 96% 合成不透明度的纸面），滚动时进度条与文字不透过表头重叠。今天位置有明确标记线，并在图例或提示中说明「今天」含义；今天超出范围时「今天」定位按钮禁用并说明原因。
- **图形与对比度**：阶段条使用 `--stage-*` 七色令牌，白色阶段缩写与底色对比度 ≥4.5∶1；状态图形（完成勾、里程碑标记）使用内联 SVG 而非纯字符拼凑且 `aria-hidden="true"`。条外文字、模块名、计数对比度 ≥4.5∶1；左侧名称与计数栏不被时间条覆盖。横向内容超宽时只在 `#gantt-scroll` 内滚动。
- **图例与工具**：工具触发按钮 `#gantt-toggle` 有可访问名称且包含可见文本「图例与工具」（满足 WCAG 2.5.3 Label in Name），带 `aria-expanded` 与 `aria-controls="gantt-actions"`。图例面板 `#gantt-actions`（`role="group"`，`aria-labelledby="timeline-title"`）与浮动提示框独立于 `#gantt-scroll` 滚动容器（不放在会被 `overflow` 裁切的滚动后代内，或用定位/Teleport 保证完整可见）。图例项同时给出颜色样本与文字含义（状态/阶段），不仅靠色块。
- **键盘提示与键盘操作**：`#gantt-scroll` 保持 `tabindex="0"`、`aria-label="甘特图，可滚动查看排期"`，聚焦时有 2 px 可见焦点环。必须在 `#gantt-actions` 图例面板或工具提示中提供可见的键盘操作说明（如方向键平移时间轴、`+`/`-` 缩放时间轴），不能只放在鼠标悬停才出现的 `title` 属性里。键盘支持：容器聚焦时左右方向键平移可视窗口（阻止页面默认横向/纵向跳动冲突），缩放键等价于点击缩放按钮；每个模块展开按钮（带 `aria-expanded`、`aria-controls`）与阶段条/里程碑使用原生 `<button>` 或等效键盘可激活控件，`Enter`/`Space` 触发与点击相同的详情打开，`Escape` 关闭当前提示框或特性面板，焦点可见且不被固定左栏/表头遮挡。条目的 `aria-label` 包含名称、阶段、计划起止日期与状态，不能只靠 `title` 提示文字。
- **时间缩放**：缩放控件为 `#zoom-out`（`aria-label="缩小时间轴"`，比例 ≤60% 时禁用）、`#zoom-reset`（`aria-label="重置时间轴缩放"`，按钮文字实时显示当前百分比如 `100%`）、`#zoom-in`（`aria-label="放大时间轴"`，比例 ≥300% 时禁用）。缩放下限 60%、上限 300%，步进按比例（现有 `1.25` 倍率）。缩放围绕当前视口中心日期锚定（缩放前后视口中心对应日期基本不变，不跳回时间轴起点），不改变正文字号、行高或左栏宽度；固定表头与左栏实底保持完整。三个按钮均可 Tab 聚焦并有 ≥24×24 CSS px 目标尺寸与 2 px 焦点环。
- **表格替代**：甘特图必须提供与当前排期数据范围一致的等价数据表格或列表替代，入口位于甘特工具区或紧邻的视图切换中（如「表格 / 甘特」视图切换或「查看排期表格」入口）。替代表格使用原生 `<table>`，含可访问名称（`<caption>` 或 `aria-label`）、列头 `<th scope="col">`，至少包含模块名称、阶段名称、状态、计划开始日期、计划完成日期（及业务已有的负责人/进度）；内容与甘特条一一对应，使无法阅读时间轴图形的用户与辅助技术获得同等排期信息。

## 可访问性

- **合规目标**：Web WCAG 2.2 AA。macOS HIG 作为桌面 Web 布局、密度、材质层级与交互方式的设计参考；WCAG 2.2 AA 提供可量化验收底线，冲突时按更严格且服务桌面任务可达性的要求执行并记录理由。
- **核心条款映射**：

| WCAG 2.2 AA 条款 | 本项目执行要求 |
|---|---|
| 1.3.1 信息与关系、1.3.2 有意义顺序 | 每页一个 `main` landmark、一个 H1（首页可用视觉隐藏 `.sr-only`）、标题层级不跳级；侧栏 `<nav>` 带 `aria-label`；DOM 顺序与视觉顺序一致（Drawer 左上关闭在 DOM 最前） |
| 1.4.3 / 1.4.11 对比度 | 正文与普通文字 ≥4.5∶1（含全部材质与背景合成），非文字控件边界、焦点环与状态图形 ≥3∶1；状态不只靠颜色 |
| 1.4.4 / 1.4.10 缩放与回流 | 200% 文字放大不重叠、不丢功能；320 CSS px 宽非二维区域无横向溢出 |
| 2.1.1 / 2.1.2 键盘与无陷阱 | 全部功能键盘可达；模态内 Tab 循环有 Escape 可退出，不构成无出口键盘陷阱；非模态 Popover 按 Tab 顺序自然进出 |
| 2.4.3 / 2.4.7 / 2.4.11 焦点 | 焦点顺序符合视觉顺序；2 px 可见焦点环（与相邻色对比 ≥3∶1）；吸顶壳、底栏与浮层不遮挡焦点 |
| 2.5.3 标签与名称一致 | 图标+文字按钮（如「图例与工具」）的可访问名称包含可见文字 |
| 2.5.8 目标尺寸 | 独立指针目标 ≥24×24 CSS px（WCAG 豁免除外）；项目常规控件保持 28–32 px |
| 3.2.1 / 3.2.2 焦点与输入时不意外改变 | 聚焦元素不自动触发页面跳转；改变下拉/开关不自动提交或打开弹窗（有明确「应用」动作或用户预期内筛选除外并保持一致） |
| 3.3.1 / 3.3.2 / 3.3.3 错误识别、标签、建议 | 错误文字指出具体字段与原因，关联 `aria-invalid` + `aria-describedby`；提交失败聚焦首错；可给出修正建议时一并显示 |
| 4.1.2 / 4.1.3 名称角色值与状态消息 | `aria-expanded`、`aria-controls`、`aria-activedescendant`、`aria-modal`、`aria-busy` 与视觉状态同步；异步状态经 `role="status"` / `role="alert"` 播报而不移动焦点 |

- **项目自愿采用的 AAA 增强目标（不属于 WCAG 2.2 AA 必达条款）**：焦点外观在 2.4.7（AA 焦点可见，2 px 可见焦点环）基础上，自愿参照 WCAG 2.2 AAA [2.4.13 Focus Appearance](https://www.w3.org/TR/WCAG22/#focus-appearance) 作为增强目标：组件处于 `focus-visible` 时，焦点指示器的轮廓面积不小于围绕未聚焦组件外周 2 CSS px 宽描边的面积（等效闭合 2 px 外框），且同一像素在聚焦与未聚焦两种状态之间的对比度变化 ≥3∶1（未改变组件形状/大小，排除非作者修改的浏览器默认焦点样式豁免情形）。本项目 AA 合规判定以表内 AA 条款为准；2.4.13 在验收报告中单列为「AAA 增强参考」测量，未达 2.4.13 不判为 AA 失败。

- 装饰性 SVG 与图标容器设 `aria-hidden="true"`；纯图标按钮必须有明确中文 `aria-label`（如「关闭抽屉」「缩小时间轴」）。不使用 `aria-hidden="true"` 包裹可聚焦元素。
- 隐藏或离屏内容（窄屏抽屉导航、未激活 Tab 面板、隐藏编辑器）不得留在 Tab 顺序或可访问性树中（使用 `inert`、`hidden` 或卸载）。
- 系统辅助显示：Reduce Motion、Reduce Transparency、Increase Contrast 和 `forced-colors` 的样式要求见「材质颜色与背景」及本节对应条款。辅助显示下页面功能与信息完整。
- Web 验收边界：无障碍验收以 Web 层 DOM/ARIA、键盘事件、焦点几何、axe-core、合成对比度计算与媒体查询模拟为准。VoiceOver 实机朗读、macOS Accessibility Inspector 审计与 macOS 原生菜单栏属于原生平台能力，不属于本标准的交付与验收范围；macOS 原生专有的界面形态与功能（如原生 AppKit 菜单栏、原生 Sheet 外观）不写入本标准。

## 实现映射与例外

### 组件与代码映射

| 能力 / 页面 | 目标实现入口与约束 |
|---|---|
| 裸页与壳路由判定 | `web/src/App.vue` 读取 `router.ts` 路由 `meta.bare`；`components/layout/AppShell.vue` 承载非裸页 |
| 二级独立页页头 | `components/ui/UiPageHeader.vue`（`.ui-page-header`、`.ui-page-header-main`、`.ui-page-header-icon`、`.ui-page-header-shell` 位于 `ui.css`）；`UiBackLink.vue` |
| 看板 `/board` | `pages/BoardPage.vue` + `features/kanban/KanbanView.vue`：`UiPageHeader` `main-class="kanban-topbar kanban-title-row"`，H1「工作看板」，context `.group-switch`；`.kanban-filters` 在玻璃壳外；搜索 `[data-testid="board-search"]`（类名 `.board-search`），新建 `[data-testid="kanban-new-btn"]`。抽屉由 `DrawerStack.vue`、`RecordDrawerShell.vue` 与 `BoardCreateDrawer.vue` 承载 |
| 需求 `/requirements` | `pages/RequirementsPage.vue`：`.ui-page-header-shell.req-header-shell` 在 `<main>` 外，`UiPageHeader` `main-class="heading"`，仅 icon+H1+back；`.panel` 内 `.req-tabs-bar` 含 `nav#tabs` 与 `.req-header-actions`（`#add` / `req-new-btn`、`.req-ai-link`） |
| 周报 `/reports` | `features/reports/ReportsCenter.vue`：`.ui-page-header-shell` 在 `<main>` 外，`UiPageHeader` `main-class="rep-titlebar"`，H1「周报中心」；正文 `<main class="rep-shell rep-main">` |
| 配置 `/settings` | `pages/SettingsPage.vue`：`.ui-page-header-shell.settings-header`，`main-class="settings-header-inner"`，图标 `.ui-page-header-icon.settings-brand-mark`，`actions` 为 `#environment-switch`（外框高 32 px，保留 `settings-env-switch`、`env-btn-production`、`env-btn-test` testid）；正文 `.settings-width` |
| 抽屉与弹窗 | `components/ui/UiDrawer.vue`、`UiDialog.vue`、`UiCloseButton.vue`、`ui.css`、`styles/motion.css`；共享焦点与锁逻辑在 `components/ui/shared.ts`（`useOverlayFocus`、`lockBodyScroll`、`unlockBodyScroll`、`hasOpenModal`、`hasOpenDrawerOrModal`、`getFocusable`） |
| 记录抽屉栈 | `components/layout/DrawerStack.vue` 与 `useDrawerStack.ts`：自管栈、引用计数 `lockBodyScroll`、下层 `inert`、栈顶 `aria-modal` 与焦点回退 |
| 自绘业务抽屉结构 | `components/record/RecordDrawerShell.vue`、`pages/RequirementsPage.vue` 需求抽屉、`features/kanban/BoardCreateDrawer.vue` 复用 `.ui-drawer-panel` 尺寸类、`.ui-drawer-header`、`.ui-drawer-title`、`.ui-drawer-body`、`.ui-drawer-footer`、左上关闭与底栏尺寸；同时保留各自外层栈/表单/生命周期管理（见例外表） |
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
| `[data-testid="form-save-btn"]` | 记录编辑底栏「保存」按钮，**不是关闭按钮** |
| `[data-testid="form-owner"]`、`[data-testid="form-due-date"]` 等 `form-*` | 记录表单字段控件，用于首错焦点与错误关联检查 |

### 已登记项目定制与结构例外

以下偏离 Apple 默认习惯或共享组件默认形态的做法属于已批准项目例外。新增例外必须在本表补充场景、理由与验证方式：

| 例外项 | 适用场景与结构边界 | 理由与约束 |
|---|---|---|
| 返回入口位于右上角 | 四个二级独立页的 `UiPageHeader` | Apple 工具栏 Back 常在前缘；本项目统一右上角以固定肌肉记忆。遵循 HIG 低强调分组；链接文案必须与目标一致 |
| 抽屉左上关闭 | 所有 Drawer（含自绘业务抽屉） | 项目统一定制；DOM 顺序必须为关闭 → 标题 → header-actions，视觉与阅读顺序一致 |
| 自绘业务抽屉根节点 | `RecordDrawerShell.vue`、需求抽屉、`BoardCreateDrawer.vue` 未替换为 `UiDrawer` 实例 | 三者分别接入 `DrawerStack` 栈式生命周期、需求页 `<form id="edit">` 原生 submit 与页面 Escape 路由、看板新建草稿守卫，避免双重滚动锁、双重 `inert` 或 Escape 被消费两次。例外仅限根节点挂载方式：视觉尺寸、DOM 顺序、底栏、模态白名单、`close` 时机、焦点返回与表单无障碍仍必须满足本文件规范 |
| 看板壳外工具行与窄屏筛选 Popover | `/board` 的 `.kanban-filters` 与 ≤1024 px 筛选 Popover | 保持看板全宽时间轴与列空间；壳外工具行纵向节奏为 16 px |
| 配置页品牌壳与正文限宽 | `/settings` 的 `.settings-header` 与 `.settings-width` | 保留 `.settings-header` 玻璃吸顶外壳（不例外标题字号与内边距）及正文 `min(1280px, 94%)` 限宽和分组侧栏；不显示额外项目名称行 |
| 配置页正文 22 px 上内边距（项目定制） | `/settings` 正文栅格 `.settings-layout` 位于玻璃壳 `.settings-header` 下方：桌面（>860 px）保留既有 `padding-top: 22px`；≤860 px 按既有媒体查询为 10 px。本定制仅适用配置页，看板、需求、周报正文首块与玻璃壳底缘间距仍为 16 px | 保留分组侧栏栅格既有纵向节奏的项目定制属性，不为凑 16 px 改变既有布局。验证方式与实测证据：`test_ui_page_shell_audit.py` `test_01` 的 16 px 断言明确只覆盖看板/需求/周报三页（实测均 16 px）；M10 在 1440×900 下补充实测配置页首个内容块顶缘距玻璃壳底缘 22 px（`UI验收/G01-G11/summary/evidence/r-supplement.json` 中 `first_block_gap_extra["/settings"]` = 22，`/reports` = 16，`shell_metrics` 看板与需求 16）；实测日志与汇总见 `UI验收/G01-G11/summary/验收报告.md` |
| `UiSyncStatus` 顶部居中胶囊 | 全局任务状态反馈 | 借鉴灵动岛式顶部胶囊形态，但它不是 Apple macOS HIG 原生组件或强制要求；必须满足本文三态、时长与对比度契约 |
| 测试环境横幅 flex 布局 | 非裸页存在 `.global-test-banner` 时 | 纵向 flex 共享 `100dvh`，保证横幅与 `AppShell` 合计不超视口高 |

`/dev/components` 示例页提供四种 `UiPageHeader`（基础、上下文+操作、第二工具行、图标+环境切换）、三档 Drawer、四档 Dialog、Alert、长正文固定底栏抽屉、未保存关闭确认和同步状态预览。示例页所有交互只修改本地示例状态，不调用生产写接口；业务验收不得只测示例页。

## 已知实现差距与整改优先级

本节登记 2026-12-25 对照源码核查出的目标规范与原实现差距（下表「原实现证据」与「目标结果」保留作整改对照）。G-01～G-11 整改代码已全部合并入当前分支，合并后实测状态与证据见本节末「整改状态记录」及 `UI验收/G01-G11/summary/`；只有本次复测实际通过的条目才标为「通过」。

优先级定义：

- **P1**：导致错误状态或数据误导、数据丢失风险、关键任务/辅助技术/键盘用户受阻，或文字在允许设置下不可读。优先整改并阻断相关发布。
- **P2**：布局鲁棒性、命名一致性、令牌架构、状态矩阵完整性与图表辅助能力不足，影响长期一致性与部分场景体验。

| 编号 | 优先级 | 差距项 | 原实现证据（2026-12-25 整改前代码） | 目标结果与验收口径 |
|---|---|---|---|---|
| G-01 | P1 | 同步状态误报、`busy` 5 秒消失、错误反馈无稳定重试 | `UiSyncStatus.vue` 只接收 `text`/`busy`，`busy=false` 一律渲染成功勾 SVG，并对任何非空 `text` 启动固定 5000 ms 隐藏计时器。`RequirementsPage.vue` 中 `syncText` 为 `loading ? '正在加载…' : saving ? '保存中…' : '已同步'`，不看 `bannerError`：加载或保存失败后 `saving/loading` 结束也会显示「已同步」+ 成功勾；初始未操作也会显示「已同步」。慢请求超过 5 秒时 busy 胶囊自动消失。`useToast.ts` 的 `danger` 默认 5000 ms 自动消失且无重试按钮；首页 `#toast` 在 `.err` 错误态仍为 `role="status"` 且 2800 ms 消失 | `UiSyncStatus` 区分 busy/success/error；busy 持续到请求结束；error 用错误图标与 `role="alert"`、不自动消失、有稳定键盘可达重试入口；保存失败不报成功、不显示成功勾；初始进入及初始加载完成、空闲未做写操作时均不弹「已同步」；Toast 错误默认不自动消失并配原位重试 |
| G-02 | P1 | 材质对比度只验默认/不透明令牌，缺 Increase Contrast | `styles/__tests__/contrast.spec.ts` 只检查不透明 `--bg`、`--surface`、`--*-soft` 令牌组合，未按 `--mat-*-opacity`（0–100%）和玻璃 alpha 在背景图/纯色/渐变及多层玻璃叠加下计算合成比值；`materials.css` 与 `ui.css` 无 `@media (prefers-contrast: more)` 样式；低不透明度材质在复杂背景图明暗处可能低于 4.5∶1 | 全材质设置×背景图×4 品牌深浅主题矩阵计算合成后实际比值并全部达标；低不透明度有保底纸面衬底；实现 `prefers-contrast: more` 实底与高对比回退并实测 |
| G-03 | P1 | 浮层 `close` 事件契约在真正关闭前发出 | `UiDialog.vue` 与 `UiDrawer.vue` 的 `requestClose()` 同步依次执行 `emit('cancel')`、`emit('update:open', false)`、`emit('close')`。父级在 `update:open` 或 `:open` 绑定中做 dirty guard 拦截（不把 `open` 置 false）时，`close` 已经发出 | `requestClose` 只发关闭请求；`close` 在 `open` 实际变为 false 且完成退出（或节点移除）后发出且仅一次；关闭被拦截时绝不发出 `close`、不丢草稿 |
| G-04 | P1 | 表单错误关联与首错焦点不完整 | `RecordForm.vue` 原生 `<select>`（如 `#record-stage-select`、`form-module` 对应 select）只有 `.has-error` 类与外置 `<p class="ui-field-error">`，错误 `<p>` 无 `id`、select 缺 `aria-invalid` 与 `aria-describedby`；提交失败仅拼接 `errorBanner` 字符串，未聚焦首错。`V1RecordEditor.vue` 多个 input/select 设了 `aria-invalid` 但缺 `aria-describedby` 指向 `.field-err`。`RequirementsPage.vue` 主表单错误汇总到 `#editError` 横幅文本，未关联到对应字段 `aria-describedby` 与首错聚焦；`#childForm` 子需求弹窗仅显示合并文本 `childError` | 所有失败控件（含原生 select、自定义 select、富文本）具备 `aria-invalid="true"` 和指向错误元素 `id` 的 `aria-describedby`；提交失败自动聚焦第一个无效字段且不被吸顶区遮挡；保存失败保留输入并提供重试 |
| G-05 | P1 | Popover 键盘触发与 Tab 顺序不符合契约 | `UiPopover.vue` 触发器插槽外包 `<span class="ui-popover-reference" @click="toggle">`，未给内部触发按钮自动补 `aria-expanded` / `aria-controls`；键盘只有 document 级 Escape 处理，无 Enter 打开后焦点移交、无 Tab/Shift+Tab 顺序与离开后关闭逻辑；关闭焦点返回执行 `reference.querySelector('button, [tabindex]')`，当包装器内含有多个按钮或非触发可聚焦元素时可能返回错误目标；`.ui-floating-panel` z-index 为 `--z-dropdown: 1000`，低于抽屉面板（1101）与 Dialog（1200） | 触发按钮 `aria-expanded`/`aria-controls` 正确；支持 Enter/Space 打开并聚焦首项、Tab/Shift+Tab 按序移动与边界退出、Escape 返回触发器且不穿透、外部点击关闭；抽屉/弹窗内 Popover 不被面板遮挡 |
| G-06 | P2 | 页面名称与返回标签未统一 | 首页隐藏 H1 为「项目进展总览」，`SidebarNav.vue` 对应 `/` 标签为「首页看板」，`TopContextBar.vue` 标签为「总览」；`UiBackLink.vue` 硬编码 `<span>返回项目看板</span>` 且 `UiPageHeader` `backTo` 默认 `'/'`，导致 `/board`（本身标题为「工作看板」）及全部四个二级独立页都显示「返回项目看板」指向 `/`；`NotFoundPage.vue` 使用「返回工作台」 | 按「页面名称规则」统一名称映射：首页规范名「项目进展总览」，返回文案「返回项目进展总览」与 `href="/"` 一致，`UiBackLink` 不再硬编码固定文案；四页 H1 保持「工作看板 / 需求管理 / 周报中心 / 配置中心」 |
| G-07 | P2 | 窄屏 122 px 魔法数、200% 放大与焦点防遮挡未达标 | `ui.css` ≤800 px 媒体查询对 `.ui-page-header-main` 设 `padding-right: 122px`，`.ui-back-link:last-child` 设 `position: absolute; top: 0; right: 0`；固定底栏 `flex-wrap: nowrap` 在多按钮 + 200% 文字放大下缺少收纳策略；未系统设置吸顶壳高度对应的 `scroll-margin-top` | 移除 122 px 固定预留与绝对定位目标方案，改自适应 flex/grid 换行；200% 文字放大与 200%/400% 缩放下无重叠、无页面级横向溢出（二维滚动除外）、主命令可达；Tab 聚焦不被吸顶页头或固定底栏遮挡 |
| G-08 | P1 | 真实业务抽屉缺少完整契约验收与统一 `close` 语义 | `RecordDrawerShell.vue`、`RequirementsPage.vue` 自绘需求抽屉（`req-drawer-close` 调页面 `closeDrawer`，保存按钮为 `req-save-btn`）、`BoardCreateDrawer.vue`（未保存时弹原生 `<dialog>` 三选）各自管理 Escape、焦点恢复与关闭事件，未直接走 `UiDrawer` 的 `requestClose`；既有自动化与截图大量在 `/dev/components` 打开示例抽屉，真实入口（看板卡片 `.card-open`、`kanban-new-btn`、需求 `req-new-btn`）的叠放白名单、Escape 单次关闭、脏检查拦截、焦点返回、长表单不遮挡与保存失败路径证据不全 | 三处真实业务抽屉从真实入口触发，全部满足白名单、`close` 后于实际关闭、dirty guard 不丢草稿、首错焦点、固定底栏不遮挡与焦点回退链；补齐对应业务 E2E，示例页仅作组件补充 |
| G-09 | P2 | 共享组件仍依赖 v1 令牌别名且 z 令牌回退异常 | `components/ui/ui.css` 使用 `--theme-glass-subtle`、`--theme-glass-border`、`--theme-shadow-sm`、`--theme-blur-md`、`--theme-accent-border`、`--theme-glass-solid`、`--theme-z-sticky` 及 `--tint` 等别名；这些 `--theme-*` 来自 `styles/v1/theme.css`（由 `main.ts` 全局引入）。`--theme-z-sticky` 仅在 `v1/theme.css` 中定义为 `10`，`ui.css` 的 `.ui-page-header-shell` 写 `z-index: calc(var(--theme-z-sticky, 20) + 1)`，未使用 `tokens.css` 的 `--z-sticky: 500` | 共享组件样式只引用 `tokens.css`/`themes.css`/`motion.css` 正式令牌（如 `--glass-bg`、`--glass-border`、`--shadow-card`、`--surface`、`--accent-soft`、`--line`、`--z-sticky`）；`v1/theme.css` 不再作为共享组件令牌来源；吸顶壳 z-index 与层级体系一致 |
| G-10 | P2 | 页面状态矩阵与图表辅助能力不完整 | 首页/列表的部分失败缺少分区级错误+独立重试与「失败不显示 0」保障；离线、无权限、数据过期提示未统一按矩阵实现；`V1Gantt.vue` 工具面板未展示完整的键盘平移/缩放提示，甘特区缺少紧邻的等价排期数据表格替代入口（现有列表/记录视图与甘特时间轴数据列未形成直接对应的 `<table>` 替代） | 六类页面状态按矩阵实现并可测；甘特提供可见键盘提示、完整键盘操作与原生 `<table>` 等价排期替代入口，缩放中心锚定与图例定位保持正确 |
| G-11 | P1 | 模态叠放白名单未在共享层强制、错误通知缺少约束 | 目前仅命令面板通过 `hasOpenModal` 检查模态存在，`UiDialog` / `UiDrawer` 组件本身不阻止业务同时把多个普通 `open` 置 true（非白名单组合可在 DOM 中同时存在多个 `[aria-modal="true"]`）；多个非白名单弹窗同时打开时 `overlayStack` 只约束 Tab/Escape，不阻止叠放本身 | 在共享浮层管理或打开入口处强制「默认不叠模态 + 白名单（Alert 脏确认等）」；非白名单叠开请求被拒绝或排队提示；白名单内组合 Escape 逐层正确关闭；Axe 按 document 与子树分别核查 |

整改状态记录（「结果」列只填五种状态词之一；详细证据见 `UI验收/G01-G11/`）：

| 编号 | 结果 | 验证与证据 |
|---|---|---|
| G-01 | 通过 | R1/R2 与合并后 M10 复测（2026-12-26 Linux Chromium 临时测试库）：全量 Vitest 51 文件 399 通过；S-01 E2E 11 项与需求回归合批 23 项全过（退出码 0），覆盖三态、慢请求 busy、初始不报「已同步」、Toast 真实重试请求计数与 412 冲突守卫；`UI验收/G01-G11/G-01/验收记录.md`、`UI验收/G01-G11/summary/logs/b01_g01_req.log` |
| G-02 | 通过 | R1 与合并后 M10 复测：`test_g02_contrast.py` 5 项 + `test_matte_ui.py` 4 项共 9 项全过（退出码 0），材质极值矩阵、fields 已输入值/占位符、IC 侧栏 A/B/C、IC 期间 Dialog 边框 D 与胶囊滚动穿过全部实测；首页最小合成文字比值 5.07∶1；`UI验收/G01-G11/G-02/验收记录.md`、`UI验收/G01-G11/summary/evidence/g02/` |
| G-03 | 通过 | 合并后 M10 复测：`test_g03_close_contract.py` 4 项全过（b03 合批 10 项退出码 0）；Vitest `overlay-close.spec.ts` 与 `DrawerCloseCompletion.spec.ts` 覆盖共享与业务抽屉栈在拒绝关闭时不发 `close`、实际移除与锁释放后恰发一次；`UI验收/G01-G11/G-03/验收记录.md`、`UI验收/G01-G11/summary/evidence/g03/` |
| G-04 | 通过 | R1/R2 与合并后 M10 复测：`test_g04_forms.py` 10 项全过（b04 合批 14 项退出码 0），覆盖原生 select、富文本、需求字段与子需求内联、`V1RecordEditor` 错误关联与首错焦点、保存 500 草稿保留及行内进展错误拆分；`UI验收/G01-G11/G-04/验收记录.md`、`UI验收/G01-G11/summary/logs/b04_g04_g08.log` |
| G-05 | 通过 | 合并后 M10 复测：`test_g05_popover.py` 6 项全过（退出码 0）+ Vitest `popover.spec.ts` 通过；触发器 ARIA、Enter/Space 焦点移交、Tab/Shift+Tab 顺序边界、精确回焦、外部点击不抢焦与 `--z-popover: 1250` 宿主层级测量全过；`UI验收/G01-G11/G-05/验收记录.md`、`UI验收/G01-G11/summary/evidence/g05/` |
| G-06 | 通过 | 合并后 M10 复测：`test_g06_navigation.py` 3 项全过，`test_shell.py` 与页壳审计合批 23 项全过（退出码 0）；页面名称单一来源、「返回项目进展总览」文案与 `href="/"` 一致、真实链接历史与 404 返回全过；`UI验收/G01-G11/G-06/验收记录.md`、`UI验收/G01-G11/summary/evidence/g06/` |
| G-07 | 通过 | 合并后 M10 复测：`test_g07_reflow.py` 4 项全过（退出码 0）：五视口基线、12 组 2x 文字放大零重叠、无 122px 魔法数、640/320 回流、横幅开关两态 60 步 Tab 与抽屉/弹窗 30 步 Tab 焦点无遮挡；`UI验收/G01-G11/G-07/验收记录.md`、`UI验收/G01-G11/summary/evidence/g07/` |
| G-08 | 通过 | R1/R2 与合并后 M10 复测：`test_g08_drawers.py` 4 项全过（退出码 0），全部经 `.card-open`、`kanban-new-btn`、`req-new-btn` 真实入口验证守卫/焦点/保存契约；20 份 axe JSON 全部 `total_violations=0`；`UI验收/G01-G11/G-08/验收记录.md`、`UI验收/G01-G11/summary/evidence/g08/` |
| G-09 | 通过 | 合并后 M10 复测：`test_g09_tokens.py` 2 项全过（退出码 0）+ `tokens.spec.ts` 通过；`ui.css` 与共享组件样式 `var(--theme-` 为 0 处、`--z-sticky` 计算为 500，拦截 v1 样式后计算样式一致；`UI验收/G01-G11/G-09/验收记录.md`、`UI验收/G01-G11/summary/evidence/g09/` |
| G-10 | 通过 | R1 与合并后 M10 复测：`test_g10_states_gantt.py` 14 项（含 401/403 参数化）全过、首页恢复 11 项全过（退出码均 0），覆盖 S-10a～S-10h 六类状态、甘特可见键盘提示与条目键盘激活、原生 `<table>` 等价替代与中心缩放；`UI验收/G01-G11/G-10/验收记录.md`、`UI验收/G01-G11/summary/logs/b09_g10_states.log` |
| G-11 | 通过 | R1 与合并后 M10 复测：`test_g11_modal_whitelist.py` 3 项 + `test_g11_strict_and_tab.py` 3 项全过（b03 合批 10 项退出码 0），叠加 G-03、G-05 与 axe 三范围零违规复核；严格白名单负例、Tab 顺序、AI 单层内联与命令面板互斥全过；`UI验收/G01-G11/G-11/验收记录.md`、`UI验收/G01-G11/summary/evidence/g11/` |

抽屉/弹窗内浮层遮挡问题已随 G-05/G-11 整改：新增正式令牌 `--z-popover: 1250`（高于抽屉 1101 与弹窗 1200、低于 Toast 1300），由 S-05f 与 S-11 专项实测覆盖。

## 开发与验收

### 开发规则

- 路由 `meta.bare: true` 的二级独立页使用共享 `UiPageHeader`、`UiBackLink` 与 `components/ui` 组件；未标 `meta.bare` 的业务视图默认由 `AppShell` 承载；首页 `/` 保留首页布局。
- 浮层优先使用 `UiDrawer` / `UiDialog` 的 `size` 档位，Alert 用 `variant="alert"`，不传像素 `width`。例外自绘外壳按「实现映射与例外」登记的结构契约对齐。
- 样式只从 `styles/tokens.css`、`themes.css`、`motion.css` 取令牌；材质变量映射遵循 `materials.css` 与 `materials.ts`；`styles/v1/theme.css` 只用于旧页面兼容映射，不作为共享组件令牌来源。正文阅读区使用实底 `surface` 类材质，允许的浮层与玻璃区域使用玻璃令牌并保证合成对比度。
- 新增或调整通用设计参数、组件行为、令牌或本文件条款时，同步检查组件示例页 `/dev/components` 是否需要补示例（示例只改本地状态）。新增组件能力或整改差距时，同步更新本文件的实现映射、差距状态和 [UI验收清单.md](UI验收清单.md)。
- 使用 `UiInput` / `UiSelect` / `UiTextarea` 或原生控件时，必须同步传递错误文本并保证 `aria-invalid`、`aria-describedby`、label 关联完整；原生 `<select>` 不得省略错误 `id` 关联。
- 环境、数据库与重启纪律遵循根目录 `AGENTS.md`：开发、调试、截图与 E2E 一律使用测试库；未经明确授权不得写生产库。代码改动通过测试后，在获授权的环境中以重启服务作为验收最后一步，核对新进程启动时间、`/readyz` 和受影响页面；文档-only 改动不需要重启服务。

### 验收组织与证据留存

- 验收清单与改动范围矩阵统一放在 [UI验收清单.md](UI验收清单.md)。提交涉及页面骨架、材质背景、浮层、表单、键盘、响应式、状态反馈或图表的改动前，按改动范围矩阵执行对应的「全量基线」与「P1/P2 整改专项」。
- 结果口径统一为以下五种状态。结果栏只填 `通过`、`失败`、`未执行`、`未验证`、`不适用` 五者之一（括号原因或文字说明统一写在备注/原因列，不写进状态词），不留空白冒充通过：
  - **通过**：实际执行且全部断言满足；附命令、时间、环境、截图或 JSON 证据路径。
  - **失败**：实际执行但未满足断言；在原因/差异列记录实际值与期望值及关联差距编号（G-01～G-11）。
  - **未执行**：该项属于适用检查范围但本次根本没有运行（例如本次仅做文档修订未运行 UI 检查，或某轮验收计划暂未轮到该项）；在原因列写明未运行原因。
  - **未验证**：需要验证或已尝试验证，但因浏览器、驱动或测量工具能力限制无法在本环境得到有效结论；在原因列写明限制原因（macOS 原生实机项不属于验收范围，不使用本状态登记）。
  - **不适用**：改动范围矩阵明确不涉及该项，或业务前置对象在本场景不存在（如无该组件或该数据分支）；在原因列写明不涉及理由。
- 区分两类验收目标：
  - **当前回归验收**：用于保护当前已实现行为的基线（如尺寸档位、Header 尺寸与对齐、Alert 基础行为、焦点循环、双品牌深浅色、Reduce Motion、基础 axe 规则等）。任一子项失败不得用其他通过项掩盖。
  - **P1/P2 整改专项**：对应 G-01～G-11 的整改规范断言。按本次实际执行结果填「通过」「失败」或「未执行」；未通过项在差异列注明关联 G 编号与实测差异，不得写成已通过。
- 截图与交互证据只使用独立测试库和示例数据。生产环境如需核对只做只读检查且不保存生产业务数据截图。截图文件名包含路由/组件、主题、背景或材质配置、视口尺寸；对比度记录合成后的前景、背景与比值数值。
- 证据报告中的 axe 结果必须分开记录 `document`（整文档）、页头子树（`.ui-page-header-shell` 或对应 Header）和浮层面板子树（`.ui-drawer-panel` / `.ui-dialog-panel` / `[role="alertdialog"]`）的违规列表与数量，不得只给一个合并后的空数组。axe 的 `color-contrast` 规则无法可靠穿透 `backdrop-filter` 和多层 rgba 合成，必须辅以合成比值计算，不能以 axe 零违规宣称材质对比度达标。

## 证据附录

以下文件与截图来自历史验收批次，保存于仓库中供对照参考。它们记录了当时测试库、示例数据与视口下的结果，**不证明当前代码满足本文新目标规范**，也不替代按 [UI验收清单.md](UI验收清单.md) 重新执行的结果。历史报告内若存在与本文冲突的旧口径（如 `kanban-search` 选择器、把 `req-save-btn` 与关闭按钮并列、写死个人 Python 绝对路径），以本文与 [UI验收清单.md](UI验收清单.md) 为准。

- 区域材质配置与窄屏证据：
  - [首页配置](UI验收/区域材质/首页配置.png) · [导航与浮层配置](UI验收/区域材质/导航与浮层.png) · [窄屏配置](UI验收/区域材质/窄屏配置.png)
- 配色与材质历史截图（1440×900 浅色为主，含深色与窄屏对照）：

| 页面 | 浅色证据 | 深色/对照证据 |
|---|---|---|
| 甘特工作区与弹窗 | [浅色工作区](UI验收/配色调整/工作区-浅色.png) · [浅色弹窗](UI验收/配色调整/工作区弹窗-浅色.png) | [深色工作区](UI验收/配色调整/工作区-深色.png) · [深色弹窗](UI验收/配色调整/工作区弹窗-深色.png) |
| 首页与窄屏 | [浅色首页](UI验收/配色调整/首页-浅色.png) · [窄屏 390 px](UI验收/配色调整/窄屏-浅色.png) | [深色首页](UI验收/配色调整/首页-深色.png) · [窄屏深色](UI验收/配色调整/窄屏-深色.png) |
| 独立看板 | [浅色看板](UI验收/配色调整/看板-浅色.png) | [深色看板](UI验收/配色调整/看板-深色.png) |
| 首页背景设置与菜单 | [浅色配置](UI验收/配色调整/配置-浅色.png) · [首页菜单](UI验收/配色调整/首页菜单.png) | [深色配置](UI验收/配色调整/配置-深色.png) |

  - `首页菜单.png` 展示菜单通过独立伪元素或自身模糊下方背景的材质采样方式。避免在菜单的父容器上添加 `backdrop-filter`，以免形成包含块并裁掉菜单需要采样的背景。
- macOS HIG 前期审核与整改报告（2026-12-25，覆盖模态互斥、窄屏侧栏 `inert`、深色令牌、路由链接语义、手动减少动态全局生效、首页/看板 H1 与 landmark、`UiSelect`/`UiDropdownMenu` ARIA、测试横幅 100dvh 布局）：
  - [问题清单](UI验收/macOS-HIG/问题清单.md) · [验收报告](UI验收/macOS-HIG/验收报告.md)
- 工作看板 UI 标准检查历史记录（含抽屉、底栏、返回与品牌截图）：
  - [检查报告](UI验收/工作看板-UI标准检查/检查报告.md) · [修正验收报告](UI验收/工作看板-UI标准检查/修正验收报告.md)
