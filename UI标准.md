# 项目进展看板 2.0 界面标准

适用于现有功能与新增页面。查看进度、定位偏差、打开记录是主要操作。先让用户看清项目时间和责任人，再呈现操作工具。

## 规范优先级与 macOS 桌面原则

本项目是面向 macOS 桌面体验的 Web 应用，不是 iOS 移动端或 SwiftUI 项目。规范按以下顺序执行：

1. [Apple macOS Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines/) 是首要依据。
2. 本文件是项目设计令牌、组件和业务流程的直接执行标准。
3. ui-ux-pro-max 本地规则是辅助建议。与 Apple HIG 冲突时，以 Apple HIG 为准；无法确认的条款必须标注，不得写成已验证要求。

| 范围 | 项目执行规则 | Apple 官方依据 |
|---|---|---|
| 窗口与内容层级 | 侧栏负责模块和视图导航，顶栏提供当前上下文命令，主区承载记录和时间轴。路由切换使用链接和 `aria-current="page"`。 | [Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars)、[Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) |
| 桌面密度 | 保持桌面信息密度。控件沿用项目尺寸，不套用 44 pt 触控规范；macOS 控件默认 28×28 pt、最小 20×20 pt，不能用缩小点击区换取密度。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |
| 字体、颜色与材质 | 使用系统字体、语义令牌和品牌色。正文对比度至少 4.5∶1，不能只靠颜色表达状态。材质服务层级，内容阅读区保持实底。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility)、[Color](https://developer.apple.com/design/human-interface-guidelines/color)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials) |
| 键盘与焦点 | 所有主要操作可用键盘完成。焦点顺序与视觉顺序一致，焦点清晰可见；弹层支持 Escape、焦点约束和焦点返回。不得覆盖系统快捷键。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility)、[Keyboards](https://developer.apple.com/design/human-interface-guidelines/keyboards) |
| 菜单与命令 | 高频命令留在工具栏，低频命令进入菜单或命令面板。保留浏览器原生右键菜单；新增右键入口时只放与当前对象直接相关的命令，并同时提供可见入口。 | [Menus](https://developer.apple.com/design/human-interface-guidelines/menus)、[Context menus](https://developer.apple.com/design/human-interface-guidelines/context-menus) |
| 指针反馈 | 可点击元素使用 pointer，并提供悬停、按下、焦点和禁用状态。主要操作不能只靠悬停暴露。 | [Pointing devices](https://developer.apple.com/design/human-interface-guidelines/pointing-devices)、[Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |
| 弹窗、表单与撤销 | 模态只用于明确任务，不叠开普通模态。保留输入、就近显示错误并提供重试；危险操作说明后果，已有撤销入口不得移除。 | [Modality](https://developer.apple.com/design/human-interface-guidelines/modality)、[Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |
| 窗口缩放 | 窗口变窄时先折叠侧栏和低优先级工具，再使用局部滚动。保持主要命令可见，不产生页面级横向溢出。 | [Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars)、[Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) |
| 深色与辅助显示 | 品牌色由用户选择，深浅色跟随系统。两种外观都检查对比度；Reduce Motion、Reduce Transparency 和强制颜色必须提供等效体验。 | [Dark Mode](https://developer.apple.com/design/human-interface-guidelines/dark-mode)、[Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility)、[Motion](https://developer.apple.com/design/human-interface-guidelines/motion)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials) |
| VoiceOver 语义 | 提供正确名称、角色、状态、标题层级和 landmark。阅读顺序与视觉顺序一致，装饰图标不进入辅助技术阅读流。 | [VoiceOver](https://developer.apple.com/design/human-interface-guidelines/voiceover)、[Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |

## 桌面布局

`App.vue` 按路由 `meta.bare` 决定是否包一层 `AppShell`：首页 `/`、看板 `/board`、需求 `/requirements`、周报 `/reports`、配置 `/settings` 均为 `meta.bare: true` 裸页，不使用 `AppShell`；其余业务视图路由（如 `/gantt`、`/ai/material`、`/dev/components`）默认渲染在 `AppShell` 内。四个二级独立页使用共享 `UiPageHeader`；首页 `/` 保留自身首页工具栏与单工作区布局，不强套 `UiPageHeader`。

工作区按模块定位，右侧切换同一批记录的视图。首页和独立看板保留全宽，给长时间轴和并排任务列留空间。配置中心采用分组侧栏。

独立看板使用全宽玻璃页头，主行包含图标、H1、分组方式和右上角返回；记录类型、搜索、筛选、刷新和新建位于页头下方的正文工具行。宽桌面内联日期与归档设置，1024 px 及以下将这些设置收进「筛选」弹层，搜索、新建和返回保持可见。看板列只在自身区域内横向滚动，滚动容器必须设置 `min-width: 0` 和 `max-width: 100%`，不得撑大文档。桌面列头吸附在 73 px 玻璃页头下方，800 px 及以下不吸顶，避免页头遮挡列头与拖拽落点。

卡片使用 `article` 承载拖拽，用原生 `.card-open` 按钮承载打开操作，避免在交互角色内嵌套其他控件。每张卡片提供紧凑的「移动到」选择器，列出当前列以外的合法目标，并复用拖拽的业务校验。卡片重渲染后，抽屉关闭焦点按 `data-card-key` 找回原卡片；卡片不存在时回退到看板新建按钮或主区。

```text
┌ 项目名称 ┬ 视图切换         搜索  保存视图  同步  主题 ┐
│ 模块树   │ 页面标题                         筛选条件 │
│    阶段  │ 模块 / 工作项 │ 时间轴                     │
│          │              │ ┌ 保存当前视图          × ┐ │
│ 工作视图 │              │ │ 视图名称               │ │
│ 工具     │              │ └            取消  保存 ┘ │
└──────────┴───────────────────────────────────────────┘

┌ 进度  已完成  逾期  临期  风险  ┬ 提醒  项目管理  项目分析  配置 ┐
│ 模块 / 阶段                     │ 时间轴                         │
├──────────────────────┬───────────────────┬──────────────────────┤
│ 工作                 │ 风险              │ 议题                 │
└──────────────────────┴───────────────────┴──────────────────────┘
```

标题、标签和正文左对齐，计数靠右，日期与数字使用等宽数字。相邻指标共享一层雾面底色和分隔线，避免五个悬浮窗口争夺视线。侧栏展开 232 px，折叠 56 px。低于 1280 px 默认折叠，低于 768 px 使用抽屉。窄屏允许表格、时间轴和视图选项在各自区域内滚动。

## 材质和颜色

| 用途 | 浅色 | 深色 |
|---|---|---|
| 画布 --bg | #F2F4F5 | #191B1D |
| 正文纸面 --surface | #FFFFFF | #252729 |
| 标题与正文 --text | #20262B | #EFF1F2 |
| 辅助信息 --secondary | #505A62 | #C2C8CC |
| 分隔线 --line | #DEE3E6 | #3E4347 |
| 默认强调 --primary | #126F62 | #73D8BF |
| 可选莓红偏好 | #AA3F62 | #F597B5 |
| 完成 --ok | #187342 | #77D99B |
| 提醒 --warn | #935007 | #F9BD63 |
| 逾期与错误 --danger | #BA3038 | #FF9598 |
| 信息 --info | #295F9F | #8DC1FF |
| 侧栏 --sidebar-glass | rgba(255,255,255,.58) | rgba(28,28,30,.60) |
| 顶栏 --glass-bg | rgba(255,255,255,.64) | rgba(28,28,30,.64) |
| 弹窗与菜单 --glass-strong | rgba(255,255,255,.72) | rgba(28,28,30,.72) |
| 玻璃边线 1 px | rgba(30,43,50,.11) | rgba(255,255,255,.13) |
| 浮层 --shadow-pop | 0 12px 40px rgba(23,34,42,.12) | 0 12px 40px rgba(0,0,0,.24) |

侧栏、顶栏、悬浮工具、弹窗、菜单和首页指定栏目可用雾面。底色沿导航方向缓慢变化。常规模糊 30 px，小工具 28 px，大窗口 32 px，饱和度 120%。工作区内容可滚入顶栏下方。禁用透明效果或不支持模糊时用实底。独立工作区的编辑器、表格、时间轴和输入框用实底。弹窗正文在 72% 的窗口底色上叠加 86% 纸面，合成后约 96%。禁止叠加玻璃、镜面高光、发光边缘和厚重阴影。

一次只显示一种品牌色，限主动作、选中、焦点及进度。风险、警告、完成和阶段色用于编码数据，须同时提供文字或图形。正文对比度目标至少 4.5∶1。

界面手选「青绿」（jade）或「莓红」（cranberry）两种品牌色，不提供应用内独立的深浅色开关。深浅色外观跟随系统 `prefers-color-scheme`：系统深色时应用现有 `jade-dark` / `cranberry-dark` 令牌，系统浅色时应用 `jade` / `cranberry`。浏览器中旧的 `jade-dark` / `cranberry-dark` 偏好读取时分别归一为品牌色 `jade` / `cranberry` 并写回存储，存储中始终只保存品牌色。

阶段条使用较鲜明的色彩。产品、设计、FS、开发、测试、验收和上线依次使用 #356BB1、#7855AE、#AE4678、#10796B、#A36117、#B64349、#34804E。白色阶段缩写与底色的对比度至少为 4.5∶1。保持灰白底色和背景图片原有的色彩处理。

## 区域不透明度与模糊度

在「配置中心 → 外观与偏好 → 区域不透明度与模糊度」中选择分组。点击区域名或操作滑块即可预览。底色不透明度为 0–100%，背景模糊为 0–48 px，步长均为 1。预览展示当前主题和背景图下的材质样本。文字、图标、进度条不参与透明度调整。

- 首页可分别设置顶部工具栏、统计指标、甘特图、工作、风险、汇报 / 沟通 / 决策、表单输入框。默认值见下表。
- 导航与浮层的默认值为侧栏 58% 和 30 px，顶部导航、悬浮工具栏 64% 和 30 px，菜单 72% 和 30 px，弹窗、抽屉 72% 和 32 px。弹窗与抽屉调节外层，内部阅读区保留纸面底色。
- 自定义值按字段自动保存在当前浏览器的 tm2.materials，同源标签页同步，浅色主题间共用。重置一行只清除该区域的设置。「全部恢复默认」同时恢复两组，不改变背景图片、主题或看板偏好。
- 系统启用减少透明效果、强制颜色或浏览器不支持背景模糊时保留设置，界面使用实底。颜色对比度按默认值验收，低不透明度下应检查文字是否清晰。

[首页配置](UI验收/区域材质/首页配置.png) · [导航与浮层配置](UI验收/区域材质/导航与浮层.png) · [窄屏配置](UI验收/区域材质/窄屏配置.png)

新增区域在 web/src/stores/materials.ts 中注册默认值，通过根元素的 `--mat-区域键-opacity` 和 `--mat-区域键-blur` 接入样式。共享组件沿用已有区域。新增或变更映射时验证实际渲染、跨页同步与重置。

## 首页间距和材质

首页的概览、工具栏、甘特图和三栏之间统一留 16 px，不为背景图额外留白。窄屏和纯色模式沿用同一间距。只对底色设置不透明度，文字和图表保持清晰。

| 区域 | 底色不透明度 | 背景模糊 |
|---|---|---|
| 顶部工具栏 | 64% | 30 px |
| 统计指标 | 78% | 28 px |
| 甘特图滚动区 | 85% | 24 px |
| 工作、风险、汇报 / 沟通 / 决策 | 82% | 28 px |
| 首页表单输入框 | 96% | 无 |

甘特图的固定表头和左栏保留实底，防止滚动时文字与进度条重叠。图例菜单与提示框独立于滚动区。

## 首页背景

在「配置中心 → 外观与偏好 → 首页背景」选择内置的「地球晨光」、「莓红渐变」、纯色或自定义图片。默认使用随应用打包的原图，桌面端向上取景，窄屏减少顶部留白；「莓红渐变」以 #D31145 为底色多向渐白，居中铺满。自定义图片居中铺满，超出视口的部分会裁切。背景模糊可调 0–16 px，默认 1 px，独立于工具栏的材质模糊。

设置保存在当前浏览器的 tm2.homeBackground，跨同源标签页同步。图片仅保存在本地，支持 2 MB 以内的 JPG、PNG 和 WebP。切换纯色会保留已选图片，点击「移除自定义图片」可清除它。

## 组件与交互

- 使用系统无衬线字体，中文优先苹方、微软雅黑、Noto Sans CJK SC。二级独立页 H1 统一 `20px / 28px`，浮层标题统一 `16px / 24px`，面板标题 16–18 px，字重均为 600。正文 14 px，辅助信息 12–13 px，常规行高 1.5–1.6。
- 使用 4、8、12、16、20、24、32 px 间距。正文面板 16 px 圆角，弹窗 18 px，按钮与输入框 10–12 px。贴边导航保留直边。表格按行分隔，避免逐行卡片化。
- 每组操作保留一个主要动作。危险操作用明确动词和确认。缺失数据给出可用入口，失败保留输入并给出重试。保留测试环境标识、草稿和同步反馈。
- 焦点轮廓 2 px，浮层支持 Escape 和焦点返回。悬停反馈 150 ms；菜单与 Popover 沿用 `window-in` 180 ms 淡入；Drawer 与 Dialog 动效按浮层章节执行（enter 200 ms、leave 160 ms）。
- 键盘与路由语义：路由切换使用链接并标注 `aria-current="page"`，不伪装为 `tablist/tab`；窄屏抽屉导航关闭时设 `inert`，打开后焦点进入并循环 Tab，Escape 关闭后焦点返回触发按钮；菜单按钮提供 `aria-expanded` 与 `aria-controls`；Mac 平台快捷键提示显示 `⌘K`，其他平台显示 `Ctrl K`。
- 模态与浮层锁：存在可见的 `dialog[open]` 或 `[aria-modal="true"]` 时不再叠开命令面板；命令面板打开时 Mod+K 关闭面板。共享浮层锁按引用计数锁定 `body` 滚动，并在首次锁定时给 Teleport 浮层外的 `#app` 设置 `inert`，最后释放时恢复原值后再恢复焦点。
- 测试环境横幅与 AppShell 使用纵向 flex 共享 `100dvh`，横幅不压缩内容且页面不产生额外纵向溢出；裸页首页和看板保持原布局。
- 减少动态效果：应用根部统一初始化 `tm2.reducedMotion.manual` 与 `tm2.density`。手动勾选或系统 `prefers-reduced-motion: reduce` 任一启用时即设置 `session.reducedMotion` 和根元素 `.reduce-motion` / `data-reduced-motion`，离开设置页继续生效；手动 false 不覆盖系统 true。

### 独立页面返回与图层关闭

返回用于离开独立页面并进入明确目标页面，使用链接。关闭用于退出当前弹窗、抽屉或浮层，使用按钮，不改变浏览器历史。关闭不等于删除或放弃修改。

Apple 通常将 Back 放在工具栏前缘。本项目将独立页面返回入口统一放在右上角，属于项目定制；视觉和交互遵循 [Apple Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) 的低强调、清晰分组和一致交互原则。

#### 独立页面返回按钮

- 放在页面标题栏右上角，与 H1 垂直居中，并位于标题栏最末端。存在其他操作时，返回按钮仍放最后。DOM 顺序与视觉顺序一致。
- 使用左箭头加目标名称，文案统一为「返回项目看板」。使用 `RouterLink`，目标保持 `/`，不得改写为关闭图层行为。
- 图标使用 16 px SVG，线宽 2 px；文字使用 13–14 px；控件高度 32 px，水平内边距 8 px，圆角使用 `var(--radius-sm)`。
- 默认使用 `1px solid var(--line)` 边框、`var(--surface)` 纸面背景、`var(--shadow-card)` 轻阴影和 `var(--primary)` 文字，不使用品牌色填充或危险色。悬停使用 `var(--accent-soft)` 背景、边框用 primary 与 line 的 `color-mix`、箭头 SVG 左移 2 px；按下时按钮下移 1 px 并去阴影，不改变布局尺寸；焦点使用 2 px 焦点环和 2 px 偏移。强制颜色模式下使用 `ButtonText` 边框并去阴影。
- 缩窗时允许标题栏换行，返回入口保持右对齐且不得消失。过渡沿用 `var(--motion-fast)`（150 ms）与 `var(--ease-standard)`，仅过渡背景色、边框色、阴影与位移；系统 `prefers-reduced-motion` 或 `html.reduce-motion` 减少动态时取消按钮与 SVG 位移。

```text
┌ 页面标题                  其他操作  ‹ 返回项目看板 ┐
```

#### 二级独立页页面 Header（UiPageHeader）

适用于 `/board`（工作看板）、`/requirements`（需求管理）、`/reports`（周报中心）、`/settings`（配置中心）及后续 `meta.bare: true` 的二级独立页，统一使用共享组件 `UiPageHeader`（`components/ui/UiPageHeader.vue`，从 `components/ui/index.ts` 导出，样式位于 `components/ui/ui.css`）。四个二级独立页不使用 `AppShell` 标题栏，也不另写页面标题行尺寸体系；配置中心已取消原 62 px 标题尺寸例外，纳入同一结构。路由未标 `meta.bare` 的工作区视图使用 `AppShell`；首页 `/` 为裸页并保留自身首页工具栏。

**Apple 官方原则**：遵循 [Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) 与 [Typography](https://developer.apple.com/design/human-interface-guidelines/typography) 的清晰层级、标题与工具栏对齐、一致控件分组、名称与阅读顺序一致原则。Apple HIG 不规定本项目的具体像素值。

**项目定制**：以下结构、插槽顺序、像素、内边距、返回位置和响应式断点均为项目自定义令牌与组件契约。

- 共享外壳与图标：`/board`、`/requirements`、`/reports`、`/settings` 四页统一使用 `ui.css` 的 `.ui-page-header-shell` 包裹 `UiPageHeader`，为全宽（100%）、`position: sticky; top: 0`、玻璃背景 `var(--theme-glass-subtle)`、底边线 `1px solid var(--theme-glass-border)`、阴影 `var(--theme-shadow-sm)`、模糊 `blur(var(--theme-blur-md))`（减少透明/不支持 backdrop-filter/强制颜色时回退实底）。共享 `.ui-page-header-icon` 为 30×30 px、9 px 圆角、内嵌 SVG 18×18 px（`stroke: currentColor`），图标容器 `aria-hidden="true"`。配置中心外壳同时保留 `settings-header` 类，图标同时保留 `.settings-brand-mark` 兼容类。
- 固定结构：`<div class="ui-page-header">` 内包含主行 `.ui-page-header-main`（`main-class` 可附加既有页面主行类名）与可选第二工具行 `.ui-page-header-toolbar`。四页主行 DOM 与视觉顺序统一为：`icon`（共享图标）→ `title`（`<h1>`）→ 可选影响页面的切换项（Board 分组 `context`、Settings 环境 `actions`）→ `back`（`a.ui-back-link` 为主行 `lastElementChild` 直接子元素，`margin-left: auto` 右对齐，`href` 为 `/`）。第二工具行插槽组件能力保留，但四页主行不再使用 `#toolbar` 承载正文筛选。每页只有一个 H1。
- 尺寸与内边距令牌：

| 项目 | 桌面 | `max-width: 800px` 及以下 |
|---|---|---|
| Header 容器内边距（`.ui-page-header`） | `24px 24px 16px`（`--space-8` / `--space-8` / `--space-6`） | `14px 16px 12px`（`14px` / `--space-6` / `--space-5`） |
| 主标题行（`.ui-page-header-main`） | 最小高 32 px，允许换行 | 同桌面 |
| H1 | `20px / 28px`，字重 600，`margin: 0` | 同桌面 |
| 上下文信息 | `13px / 20px` | 同桌面 |
| 行内按钮、链接与返回控件 | 高 32 px、水平内边距 8 px（`--space-4`）；分段控件组外框高 32 px | 同桌面 |
| 列间距 / 换行行距 | `8px`（`--space-4`）/ `4px`（`--space-2`） | 同桌面 |
| 第二工具行（`.ui-page-header-toolbar`） | `margin-top: 16px`（`--space-6`），最小高 32 px，可换行 | 同桌面 |

- 页面起点与下方内容：玻璃壳内的 `UiPageHeader` 一律全宽（不绑定各页正文限宽类），左右内边距统一桌面（>800 px）`24px`、窄屏（≤800 px）`16px`，因此四页 `icon.x`、H1 `x` 与返回按钮右缘一致（误差 ≤1 px）。`.ui-page-header` 在玻璃壳内提供顶部内边距 24 px（窄屏 14 px）与底部内边距 16 px（窄屏 12 px）；存在全局测试环境横幅时，横幅位于玻璃壳上方文档流，主行从横幅下方 24 px（窄屏 14 px）处起算。正文与玻璃壳之间保持 16 px 间距，正文原有最大宽度不变（如 `.kanban-board-scroll`、`.req-v1-page main` 的 `max-width: 1650px`、`.rep-shell` 的 `min(1040px, calc(100% - 32px))`、配置正文的 `.settings-width`）。
- 窄屏与操作组：空间不足时先换行，行内子项垂直居中，返回入口保持主行 DOM 最末直接子节点（DOM 顺序不变、不隐藏）。`≤800 px` 时 `.ui-page-header-main` 设 `position: relative` 并预留右侧空间（`padding-right: 122px`），`.ui-back-link:last-child` 绝对定位 `top: 0; right: 0; margin-left: 0`，使 icon、H1、返回始终在同一第一行（返回右上且右缘与其余页一致），可选切换项（Board 分组、Settings 环境切换）空间不足时换到下一行。`margin-left: auto` 只用于桌面右对齐项或正文操作组，窄屏返回不再叠加 auto 外边距。
- 各页映射：
  - 看板：外层 `<header class="ui-page-header-shell">` 为 `.kanban-view` 直接子节点，内部 `UiPageHeader` 主行类名 `.kanban-topbar.kanban-title-row`，`#icon` 共享图标、`#context` 状态/模块分组 `.group-switch`、`#back` 带 `.board-back` 的 `UiBackLink`。`.kanban-filters` 移出玻璃壳成为正文工具行（`.kanban-view` 直接子节点），保留类型、搜索、日期/隐藏归档（窄屏 Popover）、刷新、新建及响应式 Popover；水平边距 20 px（≤767 px 为 16 px），与玻璃壳及下方内容的纵向节奏为 16 px。
  - 需求：外层 `<header class="ui-page-header-shell req-header-shell">` 位于 `<main>` 外，`UiPageHeader` 全宽不加正文限宽类，主行类名 `.heading`，仅含图标、H1、返回。原 `#count` 删除（标签已有计数）。`.panel` 内使用 `.req-tabs-bar` 包裹 `nav#tabs` 与 `.req-header-actions`（含 `#add` 与 `.req-ai-link`）：桌面同行且操作组右对齐；≤800 px 操作组整行右对齐，`nav` 局部横向滚动（`overflow: auto`），页面不横向溢出。`<main>` 顶部内边距 16 px。
  - 周报：外层 `<header class="ui-page-header-shell">` 位于 `<main>` 外，`UiPageHeader` 直接放入壳内全宽（不用 `rep-shell` 限宽），主行类名 `rep-titlebar`，仅含图标、H1、返回；`<main class="rep-shell rep-main">` 保留正文原宽度且顶部内边距 16 px。
  - 配置：外层 `<header class="ui-page-header-shell settings-header">`（保留类名），内部 `UiPageHeader` 全宽不加 `settings-width`（`settings-width` 仅保留在正文容器）、主行类名 `settings-header-inner`，`#icon` 放 `.ui-page-header-icon.settings-brand-mark` 品牌图标，`#actions` 放 `#environment-switch`（外框 32 px）并保留全部 testid；删除 `#settings-project` 与 `projectName`，不显示“项目进展看板”文字。
- 顶部状态胶囊：`UiSyncStatus` 继续通过 Teleport 固定定位在视口顶部水平居中，不占用 Header 文档流空间；桌面与窄屏均保持顶部行为（`top: 10px`，存在 `.global-test-banner` 时 `top: 40px`）。

#### Header 下方内容（宽松边界）

**Apple 官方原则**：遵循 [Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Typography](https://developer.apple.com/design/human-interface-guidelines/typography) 与 [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) 的对齐、留白分组、渐进披露、可读行宽和可访问性原则，不限制正文使用单一容器模板。

**项目定制**：只约束边界，不规定内部布局模板。

- 明确允许按任务选择看板列、表格、表单、分组侧栏、时间轴、居中文本栏及不同内容最大宽度。当前各页最大宽度与内边距保持原样：看板内容区全宽（桌面水平边距 20 px）、需求 `.req-v1-page main` `max-width: 1650px` 且水平内边距 `clamp(14px, 3vw, 54px)`、周报 `.rep-shell` `min(1040px, calc(100% - 32px))`、配置 `.settings-width` `min(1280px, 94%)` 加分组侧栏栅格。
- 使用系统字体和语义颜色、间距、圆角、阴影、动效令牌（`styles/tokens.css`、`themes.css`、`motion.css`）。通过分组、留白、对齐和层级表达含义，不增加解释布局或按钮作用的辅助文字。
- 桌面信息密度沿用现有 28/32 px 控件体系，不套用 44 pt 触控规范；触控目标与点击区满足本标准组件约定。
- 窗口缩小时先折叠低优先级工具和侧栏（如看板 ≤1024 px 将日期与归档收进筛选 Popover），再使用局部滚动（看板列横向滚动限制在滚动区内）。页面级不得横向溢出（`document.documentElement.scrollWidth <= window.innerWidth`）。
- 保留标题层级（每个二级独立页只有一个 H1）、landmark、键盘操作、可见的 2 px 焦点环、正文 4.5∶1 对比度和非颜色状态表达（图标或文字）。
- 偏离共享规则的例外须在本文登记适用场景、理由和验收证据。当前已登记项：看板保留第二工具行与窄屏筛选弹层；配置中心保留外层 `.settings-header` 吸顶玻璃材质与 `min(1280px, 94%)` 限宽，但标题尺寸与内边距不例外。

#### 浮层类型、尺寸、标题栏、底栏与关闭

共享浮层组件为 `UiDrawer.vue` 与 `UiDialog.vue`（`components/ui/`，从 `components/ui/index.ts` 导出，样式位于 `ui.css`，过渡位于 `styles/motion.css`）。

**类型选择表（项目定制入口，遵循 Apple 分层原则）**

| 类型 | 组件与参数 | 适用任务 | 尺寸与关闭规则 |
|---|---|---|---|
| Drawer（抽屉） | `UiDrawer`，`size="sm\|md\|lg"` | 详情查看、连续编辑、长表单与分段配置 | 右侧停靠抽屉，左上角关闭；高 `100dvh` |
| Dialog（普通弹窗） | `UiDialog`，`variant="default"`（默认） | 短任务、局部表单、创建或生成确认 | 居中弹窗，右上角关闭 |
| Alert（警示确认） | `UiDialog`，`variant="alert"` | 明确或危险的简短决策（删除、覆盖、切换确认） | 固定 400 px，不显示叉号；遮罩不关闭，Escape 等同取消 |
| Popover / Menu（轻量浮层） | `UiPopover`、`UiDropdownMenu` | 轻量上下文命令、筛选补充或少量选项 | 非模态锚点浮层，点击外部或 Escape 关闭，支持键盘导航 |

选择原则来自 [Apple Modality](https://developer.apple.com/design/human-interface-guidelines/modality) 与 [Alerts](https://developer.apple.com/design/human-interface-guidelines/alerts)：模态只用于需要专注完成的明确任务，不把长表单塞进 Alert，不叠开普通模态。具体宽度档位与像素为「项目定制」。

**尺寸与最大视口约束表（项目定制令牌）**

| 类型 / 档位 | 宽度 | 高度与最大视口约束 |
|---|---|---|
| Drawer `sm` | 400 px | 高 `100dvh`；`max-width: 100vw`，不超过视口 |
| Drawer `md`（默认） | 560 px | 同 Drawer `sm` |
| Drawer `lg` | 720 px | 同 Drawer `sm` |
| Dialog `sm` | 400 px | `max-height: calc(100dvh - 48px)`；`.ui-overlay` 上下内边距 24 px、左右各 16 px，面板 `max-width: 100%`，距视口左右至少 16 px |
| Dialog `md`（默认） | 560 px | 同 Dialog `sm` |
| Dialog `lg` | 720 px | 同 Dialog `sm` |
| Dialog `xl` | 880 px | 同 Dialog `sm`；仅确有并排内容的复杂弹窗使用 |
| Alert | 固定 400 px（强制 `sm` 面板类） | 同 Dialog `sm` 的最大高度与左右 16 px 约束 |

业务页面和组件调用只传 `size` 档位，不得传任意像素 `width` 属性（`UiDrawer` 与 `UiDialog` 已无 `width` prop）。Drawer 与 Dialog 尺寸表引用 [Apple Sheets](https://developer.apple.com/design/human-interface-guidelines/sheets)、[Panels](https://developer.apple.com/design/human-interface-guidelines/panels) 与 [Alerts](https://developer.apple.com/design/human-interface-guidelines/alerts) 的用途原则；像素值不是 Apple 官方规定。

**标题栏、底栏与正文（项目定制尺寸，Apple 对齐与密度原则）**

- 标题栏（`.ui-drawer-header` / `.ui-dialog-header`）：最小高 `60px`，水平内边距 `20px`（`--space-7`），垂直居中，flex 首项固定不随正文滚动；标题 `.ui-drawer-title` / `.ui-dialog-title` 为 `16px / 24px`（`--fs-lg`）、字重 600、`margin: 0`。
- 抽屉关闭位置与 DOM 顺序：关闭按钮 `UiCloseButton` 固定在标题栏左上角，是标题栏 DOM 首子项；DOM 与视觉顺序严格为「关闭 → 标题 → 其他操作（`header-actions` 插槽）」。
- 普通 Dialog 关闭位置：标题左对齐，`UiCloseButton` 在标题栏右上末端（标题后最后子项，标题 `flex: 1` 推至右侧）。
- `UiCloseButton` 规格：原生 `<button type="button">`，28×28 CSS px 点击区（任何断点不放大为 44 pt）、16 px SVG 叉号和 2 px 线宽；图标 `var(--secondary)`，默认背景透明，悬停 `var(--accent-soft)`，圆角 `var(--radius-sm)`；SVG `aria-hidden="true"`，`aria-label` 为「关闭」「关闭详情」或「关闭抽屉」；焦点环 2 px。不使用红色填充、品牌色填充或「关闭」文字。
- 固定底部操作区（`.ui-drawer-footer` / `.ui-dialog-footer`，经 `#footer` 插槽渲染）：`min-height: 64px`、内边距 `12px 20px`（`--space-5` `--space-7`）、`gap: 8px`（`--space-4`）、`flex-wrap: nowrap` 单行、`flex: none` 作为面板 flex 固定末项、实底 `var(--surface)`、顶部分隔线 `1px solid var(--line)` 与轻量上向阴影。操作顺序：危险或低频操作在最左（加 `.ui-footer-start` 的 `margin-right: auto` 或置于左组容器），取消在主动作左侧，主动作在最右。空间不足时低频动作应收进菜单，不在底栏换行堆叠。
- 正文与焦点不遮挡：`.ui-dialog-body` / `.ui-drawer-body` 是正文滚动容器（`flex: 1 1 auto; min-height: 0; overflow-y: auto`），底栏在滚动容器外的兄弟节点位置，不会覆盖字段或焦点；可聚焦元素设底部 `scroll-margin` 与 `scroll-padding-bottom`。
- Alert 行为（`variant="alert"`）：`role="alertdialog"`、固定 400 px、无关闭叉号；`@mousedown.self` 遮罩关闭被禁用；Escape 调用与取消语义一致的 `requestClose`（不执行结果动作）；底部提供明确「取消」按钮（文字「取消」或明确的保留修改文案）与结果按钮（如「确认删除」）。Alert 仅承载简短决策；带名称输入等多字段确认（如删除预览输入确认名称）使用 `size="sm"` 普通 Dialog。

```text
┌ ×  抽屉标题                 上下文操作 ┐
├────────────────────────────────────────┤
│ 可滚动正文（抽屉主滚动区）               │
├────────────────────────────────────────┤
│ 危险操作          取消  主要操作 │  ← 固定单行底栏
└────────────────────────────────────────┘

┌ 普通弹窗标题                          × ┐
├────────────────────────────────────────┤
│ 正文                                   │
├────────────────────────────────────────┤
│                     取消  主要操作      │
└────────────────────────────────────────┘
```

**自绘抽屉接入共享结构的范围（已实现行为）**

- `RecordDrawerShell.vue`（记录详情/编辑）、`RequirementsPage.vue` 自绘需求抽屉、`BoardCreateDrawer.vue`（看板新建）均复用 `.ui-drawer-panel` 尺寸档位、`.ui-drawer-header`、`.ui-drawer-title`、`.ui-drawer-body`、`.ui-drawer-footer` 结构、左上关闭与固定底栏尺寸。
- 三者保留各自根节点直接管理（未直接替换为 `UiDrawer` 实例），原因是它们已有外层生命周期守卫：记录抽屉与看板新建抽屉的 `hidden`/栈挂载与焦点恢复由 `DrawerStack` 和未保存守卫统一控制；需求抽屉保留 `<form id="edit">` 原生 submit 与页面窗口 Escape 路由。避免二次锁定滚动、双重 `inert` 或 Escape 被消费两次。它们的视觉、DOM 顺序、尺寸与底栏和共享组件一致，并保留 `req-drawer-close`、`req-save-btn`、`form-save-btn`、`drawer-edit-btn`、`drawer-delete-btn` 等 testid。
- 记录详情底栏为「左：删除；右：编辑（主操作）」，编辑模式底栏为「左：删除与保存反馈；右：取消、保存（`form-save-btn`）」。看板新建底栏为「取消、创建（最右主操作）」，看板新建未保存时关闭先弹出确认 `<dialog>`（继续编辑 / 放弃修改 / 保存并关闭）。

**动效、Reduce Motion、焦点与图层栈（项目实现参数）**

- 过渡组件与时长：Drawer 面板使用 `<Transition name="drawer-panel">`、遮罩使用 `drawer-overlay`：面板从 `translateX(16px)` + `opacity: 0` 进入，离开时回到 `translateX(16px)` + `opacity: 0`，enter 200 ms、leave 160 ms，仅动画 `transform` 和 `opacity`；遮罩 opacity 200 ms / 160 ms。Dialog 使用 `<Transition name="ui-dialog">`：面板从 `translateY(4px)` + `opacity: 0` 进入（上移 4 px 落位），离开时同样 `translateY(4px)` + `opacity: 0`，面板 enter 200 ms、leave 160 ms，遮罩 opacity 200 ms / 160 ms。展开与关闭不改变正文布局尺寸。遵循 [Apple Motion](https://developer.apple.com/design/human-interface-guidelines/motion) 的简洁、非干扰和尊重减少动态原则；具体毫秒数为项目定制。
- Reduce Motion：根元素 `.reduce-motion`（由 `useMotion` 与 `data-reduced-motion="1"` 同步设置）或系统 `prefers-reduced-motion: reduce` 命中时，`motion.css` 将过渡时长压至 1 ms 并对 Drawer/Dialog 出入场位移与叠层位移设置 `transform: none !important`。展开与关闭仍正常完成并释放锁。
- 统一关闭入口：共享 `UiDrawer` / `UiDialog` 的关闭按钮、Escape 和（允许时的）遮罩点击全部调用同一 `requestClose()`，依次发出 `cancel`、`update:open=false`、`close`。组件由父级 `open` prop 驱动：父级不更新 `open` 时组件保持打开，因此业务可直接在 `update:open` 拦截实现未保存确认，或用 `:open` 绑定把关闭请求交给 dirty guard 函数。Alert 点击「取消」按钮同样只更新 `open` 为 false 并关闭，不执行结果回调。
- 焦点与模态锁（`useOverlayFocus` 在 `components/ui/shared.ts`）：打开时压入模块级 `overlayStack` 栈顶、引用计数 `lockBodyScroll()` 锁定 `body` 滚动并在首次锁定给 Teleport 外的 `#app` 设置 `inert`、在下一个 tick 聚焦面板内首个可聚焦元素或面板本身（`tabindex="-1"`）；Tab / Shift+Tab 在面板内循环（跳过 hidden、`inert`、disabled、`aria-hidden` 和不可见元素）。仅 `overlayStack` 栈顶响应 Escape 和 Tab（`stopPropagation`），下层共享浮层由栈顶遮罩遮挡指针、不响应键盘。关闭或卸载时先弹出栈标记、移除监听、`unlockBodyScroll()`（恢复 `body` overflow 和 `#app` 原 `inert`），再把焦点还给打开前的 `previousActive`（仅当其仍连接在文档中时）。
- `DrawerStack` 记录抽屉栈：由自身维护焦点与滚动锁（调用同一引用计数 `lockBodyScroll`），下层 `.record-drawer` 设 `:inert="stackedUnder"`，`aria-modal` 仅顶层为 true；Escape 调用 `closeTop`；关闭后焦点优先还给触发元素，触发元素失效时按 `data-card-key` 找回看板卡片，再回退到 `[data-palette-trigger]`、`[data-testid="kanban-new-btn"]`、`.app-main` 或 `main`。命令面板打开时不叠开普通模态。
- 未保存检查接入：共享浮层的统一关闭流程已把关闭按钮、Escape、遮罩收敛到 `requestClose`。业务 dirty guard 在 `update:open(false)` 或底部取消中打开 `variant="alert"` 确认框（栈顶 Alert 的 Escape 只关闭 Alert 并把焦点还给抽屉原焦点）；看板新建通过原生 `<dialog>` 三选确认（继续编辑 / 放弃修改 / 保存并关闭）；记录栈抽屉保留草稿本地保留提示。不得绕开 dirty guard 直接清空状态。

关闭位置、退出方式、键盘和对比度同时遵循 [Apple Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) 与 [Apple VoiceOver](https://developer.apple.com/design/human-interface-guidelines/voiceover) 的名称、角色和阅读顺序原则。独立页面统一使用 `UiBackLink`，非 Alert 共享图层统一使用 `UiCloseButton`（Alert 不显示关闭按钮）。组件示例见 `/dev/components`。

组件示例 `/dev/components` 提供四种 `UiPageHeader`（基础、上下文+操作、第二工具行、图标+环境切换，其中图标+环境示例使用共享 `.ui-page-header-shell` 与 `.ui-page-header-icon`）、三档 Drawer、四档 Dialog、Alert、长正文固定底栏抽屉和未保存关闭确认示例；全部仅修改本地示例状态，不调用生产写接口。

### 页面载入与刷新状态

页面或局部数据的载入、保存与刷新进度使用共享组件 `UiSyncStatus`（`components/ui/UiSyncStatus.vue`，样式位于 `components/ui/ui.css`，从 `components/ui/index.ts` 导出）。这是本项目的定制状态反馈模式，借鉴胶囊式浮层的状态反馈思路；Apple [Motion](https://developer.apple.com/design/human-interface-guidelines/motion) 与 [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) 原则用于约束动效时长、减少动态与辅助功能，但「灵动岛」并非 Apple macOS HIG 规定的原生组件或强制要求。

- API 与职责：接收 `text: string` 与可选 `busy?: boolean`。`text` 为空时不显示；初始非空 `text` 或每次 `text` 变化时立即重新展示并重启固定 5000 ms 计时，5 秒后通过退场动效隐藏，组件卸载时清理计时器。业务页面只传入 `text` 与 `busy`，不在页面内重复实现计时逻辑。
- 位置与外观：通过 Teleport 挂到 `body`，`position: fixed` 固定在视口顶部水平居中（`left: 50%` 配合 `translateX(-50%)`，`top: 10px`），所有视口宽度保持一致。胶囊浮于既有页面上方，不占用文档流，不新增标题行或状态行，也不挤压页面内容。胶囊高约 32 px、水平内边距 12 px、圆角 `var(--radius-pill)`、字号 `var(--fs-sm)`（13 px），使用玻璃背景 `var(--glass-strong)`、`var(--glass-blur)`、`var(--glass-border)` 与阴影 `var(--shadow-pop)`。整层 `pointer-events: none`，不阻挡鼠标操作，不进入 Tab 顺序、不抢焦点。
- 状态图标：`busy` 为 true 时显示旋转加载图标（颜色 `var(--primary)`），否则显示成功勾选图标（颜色 `var(--ok)`）。装饰 SVG 均设 `aria-hidden="true"`。
- 动效：入场与退场使用 Vue `Transition`，时长 `var(--motion-base)`（200 ms，允许 180–220 ms 区间），包含透明度、向上约 8 px 位移（`translateY(-8px)`）与轻微缩放（约 `scale(0.96)`），全程保留 `translateX(-50%)` 使水平中心不变；只对 `opacity` 与 `transform` 过渡，不动画 `width`。`busy` 图标可循环旋转。
- 减少动态：根元素 `.reduce-motion`、根属性 `data-reduced-motion="1"` 或 `prefers-reduced-motion: reduce` 任一命中时，取消位移、缩放、旋转动画与过渡（保留居中所需的 `translateX(-50%)`），仍正常展示状态并在 5 秒后隐藏。
- 可访问性：状态根节点使用 `role="status"`、`aria-live="polite"`、`aria-atomic="true"`，组件 `id` 等属性透传到该状态根节点。
- 图层与横幅关系：z-index 使用 `var(--z-toast)`，低于全局测试环境横幅（z-index 1500）。存在 `.global-test-banner` 时自动将胶囊 `top` 调整为 40 px（横幅下方），所有视口宽度保持顶部定位；不得遮挡或被横幅遮挡。胶囊不接管抽屉或弹窗的模态锁与焦点管理。
- 错误边界：仅用于载入、刷新、保存中等短时状态（如「正在加载…」「保存中…」「已同步」）。数据错误仍使用页面内可见的错误提示与重试操作，不得用瞬时胶囊替代。组件示例见 `/dev/components` 的「预览同步状态」按钮（点击进入 busy → 成功 → 5 秒退出预览）。

## 开发与验收
路由 `meta.bare: true` 的二级独立页不使用 `AppShell`，使用共享 `UiPageHeader`、`UiBackLink` 和 components/ui；未标 `meta.bare` 的业务视图默认由 `AppShell` 承载。浮层使用 `UiDrawer` / `UiDialog` 的 `size` 档位（Alert 用 `variant="alert"`），不再传像素 `width`。使用 `styles/tokens.css`、`themes.css` 和 `motion.css`。正文使用 `surface-card`，允许的浮层使用 `glass-surface`。`styles/v1/theme.css` 只做已有页面的变量映射。新增业务样式不得重复定义全局颜色。外观调整同步更新本文件和组件示例 `/dev/components`（示例不得调用生产写接口）。

### 可执行验收清单

提交涉及页面骨架、浮层或通用组件的改动前，逐项执行并记录结果；使用独立测试库，截图与检查只用示例数据，不修改生产库，验收最后一步再按仓库约定重启服务并核对 `/readyz` 与新进程启动时间。

#### A. 自动化检查

- [ ] 运行 `/home/chialitung/.local/share/tm-board2-dev/venv/bin/python scripts/build_web.py`（类型检查、Vitest、生产构建）或等效命令 `cd web && npm run typecheck && npm test`；运行 `scripts/check_boundaries.py` 与 `bash scripts/test.sh`。
- [ ] 运行受影响 Playwright E2E（至少覆盖 `tests/e2e/test_shell.py`、`test_m6_views.py`、`test_requirements_ui.py`、`test_requirements_drawer_upgrade.py`、`test_material_decision_ui.py`、`test_matte_ui.py`），全部通过后执行 `git diff --check` 与边界检查。
- [ ] 核对代码搜索：业务 `UiDrawer` / `UiDialog` 调用无 `width=` 属性；四个二级独立页均只有一个 `h1`；`UiBackLink` 指向 `/`。

#### B. 四页骨架与 DOM 顺序（视口逐项核对）

- [ ] 覆盖路由与页面：`/board`（工作看板）、`/requirements`（需求管理）、`/reports`（周报中心）、`/settings`（配置中心）；每页仅 1 个 H1，标题文案分别为「工作看板」「需求管理」「周报中心」「配置中心」，DOM 标题层级无跳级错误。
- [ ] 四页均有外层 `.ui-page-header-shell`（配置同时有 `.settings-header`），计算样式 `position: sticky; top: 0`、底边线 `1px`、非透明玻璃背景与模糊；DOM 顺序与主行插槽顺序一致：`icon`（`.ui-page-header-icon`，30×30 px、SVG 18×18 px、`aria-hidden="true"`）→ `title` → 可选切换项（Board `.group-switch`、Settings `#environment-switch`）→ `back`（`.ui-back-link` 为主行 `lastElementChild` 直接子元素，`href` 为 `/`）。
- [ ] 各页既有元素与 testid 未丢失：看板 `.group-switch`、`kanban-search`（`board-search`）、`kanban-new-btn`；需求 `#add`（`req-new-btn`）、`.req-ai-link`（均位于 `.req-tabs-bar .req-header-actions`，不在主行，且不存在 `#count`）；周报生成表单 `report-date`；配置 `.ui-page-header-icon.settings-brand-mark` 品牌图标、`#environment-switch`（`settings-env-switch`、`env-btn-production`、`env-btn-test`）与环境切换取消确认流程，且不存在 `#settings-project`。
- [ ] 四页玻璃壳与壳内 `UiPageHeader` 均全宽（左右贴视口边缘，不绑定正文限宽类），在 1440 px 与 390 px 下四页 `icon.x`、H1 `x`、返回按钮右缘彼此一致（误差 ≤1 px，左右内边距分别为 24 px 与 16 px），390 px 下返回与 H1 同在第一行（`back.top - h1.top` 四页一致且绝对值 ≤4 px）；看板 `.kanban-filters` 在玻璃壳外作为 `.kanban-view` 直接子节点；需求外层玻璃壳在 `<main>` 外；`UiSyncStatus` 通过 Teleport 顶部水平居中定位，打开/刷新状态时不改变 Header 高度与文档流。

#### C. 响应式与 Header 尺寸

- [ ] 在 `1440×900`、`1280×800`、`1024×768`、`800×600`、`390×844` 下逐页测量：桌面（>800 px）`.ui-page-header` 计算样式 `padding` 为 `24px 24px 16px`，≤800 px 为 `14px 16px 12px`；从玻璃壳顶部（或测试环境横幅底部）到主行顶部的距离为 24 px（≤800 px 为 14 px）；正文首个内容块与玻璃壳底部间距为 16 px（看板 `.kanban-filters`、需求 `.panel`、周报首张卡片）。
- [ ] 主行 `min-height: 32px`、`column-gap: 8px`、`row-gap: 4px`；H1 计算样式 `20px / 28px`、字重 `600`、`margin: 0`；主行按钮与 `.ui-back-link` 高度 32 px、水平内边距 8 px；看板 `.group-switch` 与配置 `#environment-switch` 分段组外框高度 32 px。
- [ ] 需求标签栏 `.req-tabs-bar` 桌面 nav 与 `.req-header-actions` 同行右对齐；≤800 px 操作组整行右对齐，`nav` 局部横向滚动，返回入口在主行 DOM 最末且右对齐不消失，AI 资料录入按钮可见。
- [ ] 各视口下 `document.documentElement.scrollWidth <= window.innerWidth`；看板横向滚动限制在 `.kanban-board-scroll` 内部；≤1024 px 看板日期与隐藏归档收进「筛选」Popover，搜索、新建、返回保持可见；Header 下方内容最大宽度保持原值（看板全宽、需求 ≤1650 px、周报 ≤1040 px、配置 ≤1280 px）。

#### D. 浮层尺寸、DOM 顺序与关闭行为

- [ ] 在 `/dev/components` 或业务页实测打开三档 Drawer：宽度分别为 400、560、720 px，高度 `100dvh`（容差 ≤1 px），窄于档位时不超过视口宽（390 px 视口宽时宽 ≤390 px）；Header 最小高 ≥60 px、`padding-left/right` 为 20 px、标题 `16px / 24px`。
- [ ] 在 `/dev/components` 或业务页实测四档 Dialog：宽度分别为 400、560、720、880 px；最大高不超过 `innerHeight - 48px`（`max-height` 计算为 `calc(100dvh - 48px)` 解析值）；390 px 视口下左右各留 ≥16 px 边距且面板不超出屏幕。
- [ ] Drawer DOM 顺序：`header.firstElementChild` 为 `button.ui-close-btn`（28×28 px），DOM 为关闭 → 标题 → `header-actions`；普通 Dialog `header.lastElementChild` 为 `.ui-close-btn`（28×28 px，不随窄屏放大为 44 px），标题在关闭按钮之前。
- [ ] Alert（`variant="alert"`）：宽 400 px，`role="alertdialog"`，`.ui-close-btn` 数量为 0；点击遮罩（面板外）不关闭；按 Escape 后 Alert 关闭且不执行结果动作，效果等同底部「取消」按钮；结果按钮文案明确。
- [ ] 关闭三入口一致性：抽屉/弹窗的左上或右上关闭叉号、Escape、允许关闭时的遮罩点击均进入同一未保存检查；有未保存修改时三者都先弹出确认而不是直接丢弃草稿；关闭按钮 `data-testid`（`req-drawer-close`、`req-save-btn`、`form-save-btn` 等）保持原值。

#### E. 底栏、滚动与焦点不遮挡

- [ ] 底栏 `.ui-drawer-footer` / `.ui-dialog-footer`：`min-height: 64px`、`padding-top/bottom: 12px`、`padding-left/right: 20px`、`column-gap: 8px`、`flex-wrap: nowrap`（`getComputedStyle` 为 `nowrap`）、`flex` 不收缩且为面板 flex 末项；有顶部分隔线和轻量阴影。
- [ ] 底栏按钮顺序：危险/删除按钮在最左（与右侧按钮间有 `margin-right: auto` 弹性分隔），取消紧挨主动作左侧，主动作是最末子元素（记录详情为「编辑」、需求为「保存需求」、看板新建为「创建…」、记录编辑为「保存」）。
- [ ] 正文唯一主滚动：底栏是滚动容器的兄弟节点而非后代；长正文抽屉/弹窗滚到底部后，最后一个输入框执行 `focus()` 和 `scrollIntoView` 后其 `getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1`，不被固定底栏遮挡；实测保存、删除、编辑、新建流程结果正确。

#### F. 动效、图层栈与焦点管理

- [ ] 过渡类验证：Drawer 面板 `.drawer-panel-enter-active` / `.drawer-panel-leave-active` 过渡时长为 `0.2s` / `0.16s` 且仅含 `transform`、`opacity`，起止位移 `translateX(16px)`；Dialog `.ui-dialog-enter-active .ui-dialog-panel` 时长 `0.2s`、leave `0.16s`，起止位移 `translateY(4px)`；实测打开/关闭不改变周围正文布局宽度与高度。
- [ ] Tab 与 Shift+Tab 在当前弹窗/抽屉内循环，焦点不落到背后页面；打开两个叠放共享浮层时按一次 Escape 只关闭最上层，下层保持打开；点击下层被遮罩拦截。
- [ ] 关闭后焦点返回触发按钮（若触发按钮已被移除，记录栈抽屉回退到原卡片 `.card-open` 或看板新建按钮/主区）；浮层打开期间 `body` `overflow: hidden` 且 `#app` 有 `inert`，全部共享浮层关闭后 `body` `overflow` 与 `#app` 原 `inert` 状态恢复原值；记录栈下层抽屉带 `inert`。
- [ ] 命令面板与模态守卫：存在可见 `[role="dialog"][aria-modal="true"]` / `[role="alertdialog"][aria-modal="true"]` 时按 Mod+K / Ctrl+K 不叠开命令面板（看板新建、记录抽屉均通过）。

#### G. 双品牌色、深浅色与辅助显示

- [ ] 品牌色与外观矩阵：「青绿（jade）」与「莓红（cranberry）」分别配合系统浅色（`jade` / `cranberry`）和系统深色（`jade-dark` / `cranberry-dark` 令牌）共 4 组，检查四个页面与 Drawer / Dialog / Alert 的标题、正文、底栏、危险按钮、主按钮和 `UiBackLink` 对比度（正文 ≥4.5∶1，焦点环与非文字控件 ≥3∶1）；确认界面无应用内独立深浅色开关、存储值只保留品牌色。
- [ ] Reduce Motion：手动开启减少动态（`html.reduce-motion` 与 `data-reduced-motion="1"`）与浏览器模拟 `prefers-reduced-motion: reduce` 两种方式下，Drawer 位移为 none、Dialog 位移为 none，过渡时长 ≤1 ms，打开/关闭后焦点与滚动锁仍正确释放；`UiSyncStatus` 无位移缩放仍按时显示。
- [ ] Reduce Transparency 与降级材质：系统减少透明或模拟 `backdrop-filter` 不支持时，`.ui-page-header-shell`（含 `.settings-header`）、抽屉与弹窗回退到实底/玻璃实色令牌（不出现透明文字叠加不可读）；`UiDialog` 面板保留玻璃材质而正文区域保持高不透明度纸面。
- [ ] 强制颜色 `forced-colors: active`：环境分段控件选中项有 `Highlight` 外框，焦点环与关闭叉号可见，危险与成功状态不只靠颜色区分；辅助显示下页面仍无横向溢出。
- [ ] axe 与语义：在四个页面、打开的代表性 Drawer、Dialog、Alert 上运行 axe（`aria-allowed-attr`、`heading-order`、`label-content-name-mismatch` 等）结果为空；`UiDialog` 普通弹窗为 `role="dialog"`、Alert 为 `role="alertdialog"` 且均有 `aria-modal="true"` 与有效 `aria-labelledby` 指向标题。Linux 环境无法运行原生 VoiceOver、Accessibility Inspector 或原生菜单栏时，在验收报告中明确标为「未验证」，不得写成已通过。

提交前仍需按仓库 `AGENTS.md` 完成代码检查与服务重启验证（本清单中的服务重启仅在用户授权环境执行；未经指示不得写生产库）。


以下截图来自独立测试库，桌面视口为 1440 × 900 px，均为浅色主题。使用同一视图打开「保存当前视图」，可比较侧栏、时间轴、弹窗边缘与输入区的材质。

| 页面 | 浅色 |
|---|---|
| 甘特与弹窗 | [浅色弹窗](UI验收/配色调整/工作区弹窗-浅色.png) |
| 甘特工作区 | [浅色工作区](UI验收/配色调整/工作区-浅色.png) |
| 进展首页 | [浅色首页](UI验收/配色调整/首页-浅色.png) |
| 独立看板 | [浅色看板](UI验收/配色调整/看板-浅色.png) |
| 首页背景设置 | [浅色配置](UI验收/配色调整/配置-浅色.png) |
| 窄屏首页（390 px） | [浅色窄屏](UI验收/配色调整/窄屏-浅色.png) |

[首页菜单示例](UI验收/配色调整/首页菜单.png) 中，工具栏通过独立的伪元素绘制玻璃，菜单直接模糊下方背景。避免在菜单的父容器上添加 backdrop-filter，以免裁掉菜单需要采样的背景。
