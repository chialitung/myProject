# 已知差距、开发与验收

> 本文件是根目录 [UI标准.md](../../UI标准.md) 的分片，遵循其「规范优先级与 macOS 桌面原则」与「设计原则与任务体验」。验收项目与改动范围矩阵见 [UI验收清单.md](../../UI验收清单.md)。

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
| G-10 | 通过 | 2026-12-26 移除排期表与键盘提示文案后复测：`test_g10_states_gantt.py` 与 `test_v1_home_restoration.py` 共 24 项全过（退出码 0），Vitest 51 文件 402 项全过；现行覆盖 S-10a～S-10f、S-10h（S-10g 表格替代已按需求移除，不再作为验收要求），历史记录见 `UI验收/G01-G11/G-10/验收记录.md` |
| G-11 | 通过 | R1 与合并后 M10 复测：`test_g11_modal_whitelist.py` 3 项 + `test_g11_strict_and_tab.py` 3 项全过（b03 合批 10 项退出码 0），叠加 G-03、G-05 与 axe 三范围零违规复核；严格白名单负例、Tab 顺序、AI 单层内联与命令面板互斥全过；`UI验收/G01-G11/G-11/验收记录.md`、`UI验收/G01-G11/summary/evidence/g11/` |

抽屉/弹窗内浮层遮挡问题已随 G-05/G-11 整改：新增正式令牌 `--z-popover: 1250`（高于抽屉 1101 与弹窗 1200、低于 Toast 1300），由 S-05f 与 S-11 专项实测覆盖。

## 开发与验收

### 开发规则

- 路由 `meta.bare: true` 的二级独立页使用共享 `UiPageHeader`、`UiBackLink` 与 `components/ui` 组件；未标 `meta.bare` 的业务视图默认由 `AppShell` 承载；首页 `/` 保留首页布局。
- 浮层优先使用 `UiDrawer` / `UiDialog` 的 `size` 档位，Alert 用 `variant="alert"`，不传像素 `width`。例外自绘外壳按「实现映射与例外」登记的结构契约对齐。
- 样式只从 `styles/tokens.css`、`themes.css`、`motion.css` 取令牌；材质变量映射遵循 `materials.css` 与 `materials.ts`；`styles/v1/theme.css` 只用于旧页面兼容映射，不作为共享组件令牌来源。正文阅读区使用实底 `surface` 类材质，允许的浮层与玻璃区域使用玻璃令牌并保证合成对比度。
- 新增或调整通用设计参数、组件行为、令牌或本规范条款时，同步检查组件示例页 `/dev/components` 是否需要补示例（示例只改本地状态）。新增组件能力或整改差距时，同步更新本规范对应分片的实现映射、差距状态和 [UI验收清单.md](../../UI验收清单.md)。
- 使用 `UiInput` / `UiSelect` / `UiTextarea` 或原生控件时，必须同步传递错误文本并保证 `aria-invalid`、`aria-describedby`、label 关联完整；原生 `<select>` 不得省略错误 `id` 关联。
- 环境、数据库与重启纪律遵循根目录 `AGENTS.md` 与 `docs/dev/环境与数据库规范.md`：开发、调试、截图与 E2E 一律使用测试库；未经明确授权不得写生产库。代码改动通过测试后，在获授权的环境中以重启服务作为验收最后一步，核对新进程启动时间、`/readyz` 和受影响页面；文档-only 改动不需要重启服务。

### 验收组织与证据留存

- 验收清单与改动范围矩阵统一放在 [UI验收清单.md](../../UI验收清单.md)。提交涉及页面骨架、材质背景、浮层、表单、键盘、响应式、状态反馈或图表的改动前，按改动范围矩阵执行对应的「全量基线」与「P1/P2 整改专项」。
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

以下文件与截图来自历史验收批次，保存于仓库中供对照参考。它们记录了当时测试库、示例数据与视口下的结果，**不证明当前代码满足本文新目标规范**，也不替代按 [UI验收清单.md](../../UI验收清单.md) 重新执行的结果。历史报告内若存在与本文冲突的旧口径（如 `kanban-search` 选择器、把 `req-save-btn` 与关闭按钮并列、写死个人 Python 绝对路径），以本文与 [UI验收清单.md](../../UI验收清单.md) 为准。

- 区域材质配置与窄屏证据：
  - [首页配置](../../UI验收/区域材质/首页配置.png) · [导航与浮层配置](../../UI验收/区域材质/导航与浮层.png) · [窄屏配置](../../UI验收/区域材质/窄屏配置.png)
- 配色与材质历史截图（1440×900 浅色为主，含深色与窄屏对照）：

| 页面 | 浅色证据 | 深色/对照证据 |
|---|---|---|
| 甘特工作区与弹窗 | [浅色工作区](../../UI验收/配色调整/工作区-浅色.png) · [浅色弹窗](../../UI验收/配色调整/工作区弹窗-浅色.png) | [深色工作区](../../UI验收/配色调整/工作区-深色.png) · [深色弹窗](../../UI验收/配色调整/工作区弹窗-深色.png) |
| 首页与窄屏 | [浅色首页](../../UI验收/配色调整/首页-浅色.png) · [窄屏 390 px](../../UI验收/配色调整/窄屏-浅色.png) | [深色首页](../../UI验收/配色调整/首页-深色.png) · [窄屏深色](../../UI验收/配色调整/窄屏-深色.png) |
| 独立看板 | [浅色看板](../../UI验收/配色调整/看板-浅色.png) | [深色看板](../../UI验收/配色调整/看板-深色.png) |
| 首页背景设置与菜单 | [浅色配置](../../UI验收/配色调整/配置-浅色.png) · [首页菜单](../../UI验收/配色调整/首页菜单.png) | [深色配置](../../UI验收/配色调整/配置-深色.png) |

  - `首页菜单.png` 展示菜单通过独立伪元素或自身模糊下方背景的材质采样方式。避免在菜单的父容器上添加 `backdrop-filter`，以免形成包含块并裁掉菜单需要采样的背景。
- macOS HIG 前期审核与整改报告（2026-12-25，覆盖模态互斥、窄屏侧栏 `inert`、深色令牌、路由链接语义、手动减少动态全局生效、首页/看板 H1 与 landmark、`UiSelect`/`UiDropdownMenu` ARIA、测试横幅 100dvh 布局）：
  - [问题清单](../../UI验收/macOS-HIG/问题清单.md) · [验收报告](../../UI验收/macOS-HIG/验收报告.md)
- 工作看板 UI 标准检查历史记录（含抽屉、底栏、返回与品牌截图）：
  - [检查报告](../../UI验收/工作看板-UI标准检查/检查报告.md) · [修正验收报告](../../UI验收/工作看板-UI标准检查/修正验收报告.md)
