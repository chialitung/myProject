# 组件与交互

> 本文件是根目录 [UI标准.md](../../UI标准.md) 的分片，遵循其「规范优先级与 macOS 桌面原则」与「设计原则与任务体验」。验收项目与改动范围矩阵见 [UI验收清单.md](../../UI验收清单.md)。

## 组件与交互

### 独立页面返回控件（UiBackLink）

- 返回使用链接 `RouterLink`，放在页面标题栏右上角，与 H1 垂直居中并位于主行最末端；DOM 顺序与视觉顺序一致。将返回放在右上角属于项目定制（Apple 通常将 Back 放在工具栏前缘），视觉与交互遵循 [Apple Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) 的低强调与清晰分组原则。
- 组件契约：`UiBackLink` 接收 `to` 与可配置的目标名称（如 `label` 或 `backLabel`），文案按「返回{目标页面规范名}」生成，不硬编码固定单一文案；首页 `/` 不显示返回链接。
- 视觉规格：左箭头 16 px SVG（线宽 2 px，`aria-hidden="true"`）+ 文字 13–14 px；高 32 px、水平内边距 8 px、圆角 `var(--radius-sm)`。默认 `1px solid var(--line)` 边框、`var(--surface)` 背景、`var(--shadow-card)` 轻阴影、`var(--primary)` 文字，不用品牌色填充或危险色。
- 状态：悬停背景 `var(--accent-soft)`、边框为 primary 与 line 的 `color-mix`、箭头 SVG 左移 2 px；按下按钮下移 1 px 并去阴影（布局外尺寸不变）；焦点使用 2 px 焦点环与 2 px 偏移；强制颜色模式使用 `ButtonText` 边框并去阴影。过渡仅含背景色、边框色、阴影与位移，时长 `var(--motion-fast)`（150 ms）、缓动 `var(--ease-standard)`；Reduce Motion 时取消位移。

### 浮层类型、尺寸与结构

共享组件为 `UiDrawer.vue`、`UiDialog.vue`、`UiCloseButton.vue`、`UiPopover.vue`、`UiDropdownMenu.vue`、`UiAiLoadingOverlay.vue`（AI 模型等待遮罩，见下文专节），从 `components/ui/index.ts` 导出，样式在 `ui.css`，过渡在 `styles/motion.css`。业务调用只传 `size` 档位，不得传像素 `width`（组件不提供 `width` prop）。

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

**记录详情抽屉阅读 / 编辑双态**（`features/home-v1/V1RecordEditor.vue` 与 `RecordDrawerShell.vue`）：

- 首页抽屉头部（`V1RecordEditor` `.dr-head`）不设右上角 X 关闭按钮、不设「更多」菜单，也不放 `[data-form-back]`；头部左侧为类型标签与标题，右侧为 `.task-alerts.head-alerts`（仅在有提醒标签时渲染，`margin-left: auto; align-self: center` 垂直居中；多个标签用 `flex-direction: column`、`gap: 4px`、右对齐纵向排列，标签不折行）。关闭统一由常显底栏「关闭」（`[data-form-back]`）或 Escape 承担，未保存修改仍弹 `#leave-dialog` 三选确认。打开抽屉时初始焦点落在当前顶层页的阅读态「编辑」按钮或编辑态标题输入框（不再落在头部 X 或「记进展」按钮上）。关闭抽屉后焦点仍返回原触发按钮（键盘无障碍可达），但首页 `.panel-list .mini-row` 的行底色与左侧色条只响应 `:hover`、不再响应 `:focus-within`；若最后一次输入为鼠标点击（pointerdown 后未再按键），返回焦点加 `.pointer-focus-return` 临时抑制标题按钮外框（blur、下一次按键或指针按下即移除），避免关闭抽屉后原条目呈现「粉色底+红框」的伪选中态；键盘 Escape 关闭仍保留 `:focus-visible` 焦点环。

- 首页 `V1RecordEditor` 打开已有记录默认进入阅读态（`section.record-base[data-mode="read"]`）；新建记录（`recordId` 为空）、看板新建抽屉复用（`externalChrome=true`）以及显式 `initialMode="edit"` 直接进入编辑态（`data-mode="edit"`）。首页调用方也可通过 `openRecordDrawer(..., { mode: 'edit' })` 指定编辑指令。
- 阅读态只渲染真实阅读内容：不挂载字段富文本编辑器，不渲染 `.rich-tools`、`[data-ai-field]`、`b.req` 必填星号，以及 `.record-base` 内的 `input/select/textarea`。AI 计费披露（`.ai-disclosure`）在阅读态以 `visibility: hidden` + `aria-hidden="true"` 保留原高度占位（不进可访问性树、不可选中、视觉不可见），保证下方标题、分类、状态与日期行的纵向位置不漂移。描述与结论用 `.md-content.read-md` 渲染富文本，状态与类型用 `.pill.read-pill` 徽章展示，空值显示「—」或「待归类」。
- 位置骨架稳定：阅读字段 `.field.read-field[data-read-field]` 沿用编辑态的 `.row2`、`.record-category`、`.record-status` 容器与网格列宽，单行 `.read-value` 固定最小高度，切换模式不得造成上方字段横向或纵向跳动。鼠标悬停不加外环或光晕（仅用文本/指针光标提示可编辑），键盘 `:focus-visible` 焦点环保持 `2px solid var(--primary)`。
- 进入编辑通道：底栏「编辑」按钮（`[data-ws-edit]`，`data-testid="drawer-edit-btn"`）、鼠标点击任一 `.read-field`、键盘 Tab 聚焦 `.read-field`（`tabindex="0" role="group"`）后按 Enter/Space。进入后整个抽屉切到编辑态并聚焦被点中的对应真实控件；富文本编辑器异步挂载未完成时须等其挂载后聚焦（设超时兜底与取消令牌，取消或卸载后不得抢焦点）。点击阅读正文中的 `<a>` 链接或按钮只执行其自身行为，不切换编辑态；点击状态阅读字段只进入编辑态并聚焦当前选中分段，不直接修改状态值。
- 底栏顺序：最左为危险操作「删除」（文案固定为「删除」不带类型后缀，仅已有记录显示，`[data-ws-delete]`，`data-testid="drawer-delete-btn"`，`.btn.danger`，原头部 `.more-menu` 已移除不再重复放删除），「未保存」文本紧随删除右侧（为空时由全局规则隐藏），右侧动作统一包在 `.dr-footer-actions`（`margin-left: auto`）内靠右对齐：阅读态为「关闭 → 编辑」，在已有记录编辑态为「取消」（`[data-form-cancel]`，`data-testid="form-cancel-btn"`）→「保存」（`[data-ws-save]`，`data-testid="form-save-btn"`），主动作在最右且为最后一个按钮。已有记录点「取消」放弃草稿（还原字段与进展暂存、清除校验错误）并返回阅读态，焦点回到「编辑」按钮。新建记录无删除按钮，编辑态底栏为「关闭 / 创建工作项…」。底栏常显不隐藏。关闭未保存草稿仍走原未保存三选确认（`#leave-dialog`）。
- 删除二次确认：点底栏「删除」只发出 `delete-record` 事件，不直接删除；由 `V1HomePage.vue` 打开 `#delete-dialog`（`data-testid="v1-delete-dialog"`）确认弹窗，展示对象名称与不可撤销提示。点「确认删除」（`[data-delete-confirm]`，`data-testid="v1-delete-confirm"`，删除期间禁用防重复提交）才执行删除并关闭抽屉；点「取消」（`[data-delete-cancel]`）或按 Escape 只关闭确认弹窗，抽屉与记录均保留。
- 进展与关联区：进展列表和关联跳转按钮（`.record-jump`）在阅读态照常可读可跳转；点「＋ 记进展」（`[data-rel-add="progress"]`）或「＋ 关联记录」（`[data-add-related]`）自动切入编辑态并展开对应面板，保证暂存项可通过底栏保存或取消；解除关联按钮 `data-rel-remove` 仅在编辑态显示。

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
| 页面、抽屉、普通 Dialog 或内联 AI 审查浮层 | AI 模型调用等待遮罩：`UiAiLoadingOverlay`（`[data-ai-busy-overlay]`） | 临时阻塞态，同一时刻全局只渲染一个实例；可盖在已打开的抽屉/弹窗/内联审查层之上且不计入表单模态叠放层数；不提供关闭按钮，Escape 被拦截且不关闭底层浮层，Tab 焦点保持在遮罩容器；所有任务结束后立即从 DOM 移除（不走离场过渡），不遮挡随后自动打开的结果弹窗 |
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

### AI 模型调用等待遮罩（UiAiLoadingOverlay）

- **组件与挂载**：`components/ui/UiAiLoadingOverlay.vue`（从 `components/ui/index.ts` 导出），状态与任务计数在 `composables/aiBusyOverlay.ts`（`startAiBusy`/`updateAiBusy`/`endAiBusy`/`withAiBusy`/`clearAllAiBusyTasks`）。统一由 `App.vue` 在根层按 `aiBusyVisible` 挂载一次，Teleport 到 `body`，因此裸页与壳路由均覆盖，业务组件不各自重复挂载实例。
- **动画与视觉**：采用方案 H「神经网络自绘」纯 SMIL SVG（3→5→3 节点拓扑、连线逐层生长消退、信号粒子跨层传递），不使用 `<style>` 内嵌关键帧；描边与填充全部引用 `var(--primary)`、`var(--surface)` 令牌，自动跟随青绿/莓红与深浅色。遮罩底色使用玻璃令牌 `rgba(var(--glass-rgb), 0.72)` + `blur(32px) saturate(120%)`，层级为 `calc(var(--z-toast) + 100)`，高于抽屉、弹窗与通知。文案区显示标题（`--fs-lg`、字重 600）、说明（`--fs-md`、`--secondary`）、可选进度胶囊（`--accent-soft`/`--primary`）与等宽数字「已等待 N 秒」。
- **出现与消失时序**：默认延迟 350 ms 才显示遮罩，短于 350 ms 完成的调用不出现遮罩（防闪烁）；显示期间新任务并入现有实例并更新文案；最后一个任务结束时立即卸载（无离场动画延迟）。并发任务按 `Symbol` 令牌引用计数，任一任务结束不会提前关闭其他仍在进行的任务；路由路径变化与组件卸载会清理对应令牌。遮罩本身不提供关闭或取消按钮，也不中断后端请求。
- **键盘、焦点与可访问性**：外层为 `role="dialog"`、`aria-modal="true"`、`aria-busy="true"`、`tabindex="-1"`，绑定标题与说明 `id`。挂载时给 `body` 下除遮罩自身外的顶层元素补设 `inert`（卸载时只移除本次新增的 `inert`，保留原有 `inert`），并锁定 `body` 滚动。`window` 捕获阶段拦截 Escape 与 Tab（`stopImmediatePropagation`），不穿透关闭底层抽屉、Dialog 或内联 AI 审查浮层；Tab 焦点保持在遮罩容器。卸载后恢复 `body` 原 `overflow`；仅当当前无其他可见模态且原触发控件仍连接且无 `inert` 时才把焦点还给触发控件。辅助显示：`effectiveReducedMotion`（系统 `prefers-reduced-motion` 或手动减少动态）为真时调用 SVG `pauseAnimations()` 静止全部 SMIL 动画；`prefers-reduced-transparency: reduce` 回退实底 `--bg` 去模糊；`forced-colors: active` 回退 Canvas/CanvasText。
- **接入的模型推理场景**：会议分析（普通/高级档提交与分析轮询期间，含个人发言分析，显示 `part/total` 进度）、会议高级转写文本清理（`enhancement/text` 运行期间，显示百分比）、资料导入材料提取后台任务（`queued`/`running`/`pending` 或提交中，显示百分比与 `progress_message`；预算暂停 `paused_budget` 即关闭遮罩以便用户调整预算续跑；离开页面只关遮罩不取消任务）、AI 深度预检（`/ai/precheck`）、AI 字段优化与审查（`/ai/field-review`，含内联浮层模式）、AI Copilot 操作计划（`/ai/copilot/plan`）与流式问答（`/ai/copilot` 聊天流在首段正文 delta 到达即关闭遮罩露出流式文本，无正文时持续至流结束）、周报生成中的 AI 叙述生成（`generateReportRun`）。组件卸载、弹窗关闭或请求结束/报错/中止时均释放任务令牌。
- **明确不接入的场景**：纯本地处理接口（字段级预览 `/ai/material/review-preview`、本地预检、音频降噪等）；获取模型列表 `/settings/ai/models`（非模型推理调用）；资料库自动防抖模糊搜索 `/library/search`（业务规则 `library-qa.md` 要求 300 ms 防抖加载期间「返回资料浏览」按钮仍可点击，全屏模态会违反该规则，沿用其页面内加载态）；未在路由页面挂载的 `QaPanel.vue` 内部逻辑虽已预留兼容处理但不产生可见遮罩；`/dev/components` 仅提供 3 秒本地状态预览按钮，不发起真实模型请求。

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

- `UiSelect` 选项可用 `selectedLabel` 指定选中后的简短显示文字。展开列表仍使用 `label`，未指定简短文字时两处均使用 `label`。
- `UiSelect` 通过鼠标或键盘展开时触发一次 `open` 事件。移动高亮、选中和关闭不触发。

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
