# 项目进展看板 2.0 界面标准

本文件定义项目进展看板 2.0 的界面规范。为控制上下文体积，「规范优先级与 macOS 桌面原则」「设计原则与任务体验」常驻本文件；其余规范按主题拆分到 `docs/ui/`，按任务类型按需读取。Agent 按需读取指引见根目录 [AGENTS.md](AGENTS.md)。可执行的验收项目、改动范围矩阵与执行命令见 [UI验收清单.md](UI验收清单.md)。

## 分片目录

| 分片文件 | 包含章节 | 主要适用任务 |
|---|---|---|
| [docs/ui/tokens-material.md](docs/ui/tokens-material.md) | 设计令牌；材质颜色与背景 | 颜色、字体、间距、圆角、动效、z-index、双品牌深浅色、玻璃材质、背景与对比度规则 |
| [docs/ui/layout.md](docs/ui/layout.md) | 布局导航与响应式 | 页面骨架、页面名称、UiPageHeader、UiBackLink、对齐与节奏、响应式与防遮挡 |
| [docs/ui/components.md](docs/ui/components.md) | 组件与交互 | 返回控件、Dialog/Drawer/Alert 浮层、close 契约、焦点与图层锁、Popover/菜单键盘、表单校验、路由交互 |
| [docs/ui/states-pages.md](docs/ui/states-pages.md) | 页面状态与数据可视化 | 页面状态矩阵、UiSyncStatus 与 UiToast 契约、首页指标（#stats）、首页甘特图（V1Gantt.vue） |
| [docs/ui/a11y-exceptions.md](docs/ui/a11y-exceptions.md) | 可访问性；实现映射与例外 | 对比度/键盘/焦点/ARIA/缩放回流、组件与代码文件映射、已登记项目定制与结构例外判定 |
| [docs/ui/gaps-process.md](docs/ui/gaps-process.md) | 已知实现差距与整改优先级；开发与验收；证据附录 | G-01～G-11 差距定义与实测状态、开发规则、验收组织与证据留存、历史证据索引 |

G-01～G-11 原差距与整改验收状态登记在 [docs/ui/gaps-process.md](docs/ui/gaps-process.md)「已知实现差距与整改优先级」，引用时以该节实测状态为准，不得把未通过项当作已实现事实引用。

阅读与维护规则：

- 禁止一次性通读全部 `docs/ui/` 分片。先按上表选定 1～3 个相关分片，用 `Grep` 定位章节标题或组件名，再用 `Read` 的 `line_offset`/`n_lines` 局部读取。
- 引用规范时写「文件路径 + 章节标题」，不写行号，避免文件调整后引用失效。
- 修改通用设计参数、组件行为或设计规范时，同步更新对应分片；新增或移动章节时同步更新本表。

## 规范优先级与 macOS 桌面原则

本项目是面向 macOS 桌面体验的 Web 应用，交付物为浏览器内运行的 Web 界面，不是 iOS 移动端、原生 AppKit 应用或 SwiftUI 项目。设计规则按以下顺序执行：

1. [Apple macOS Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines/) 作为桌面 Web 体验与交互的设计参考依据；仅采纳可在 Web 实现的布局、密度、材质、键盘与无障碍原则，不要求原生控件或 macOS 实机交付。
2. 本文件及 `docs/ui/` 分片是项目设计令牌、组件和业务流程的直接执行标准。像素值、断点与尺寸档位属于项目定制，不冒充 Apple 官方数值。
3. ui-ux-pro-max 本地规则是辅助建议。与 Apple HIG 桌面 Web 适用条款冲突时以 Apple HIG 设计参考为准；无法确认的条款标注「条款未确认」，不得写成已验证要求。

可访问性按本规范明确的项目条款执行，包括对比度、键盘、焦点、语义、缩放回流与辅助显示。外部可访问性标准不作为项目设计或验收的约束。

| 范围 | 项目执行规则 | Apple 官方依据 |
|---|---|---|
| 窗口与内容层级 | 侧栏负责模块和视图导航，顶栏提供当前上下文命令，主区承载记录和时间轴。路由切换使用链接和 `aria-current="page"`。 | [Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars)、[Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars) |
| 桌面密度 | 保持桌面信息密度。控件沿用 28/32 px 尺寸体系，不套用 iOS 44 pt 触控规范；独立指针目标不小于 24×24 CSS px（行内文本链接除外），不靠缩小点击区换取密度。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |
| 字体、颜色与材质 | 使用系统字体、语义令牌和品牌色。材质服务层级，内容阅读区保持高不透明度纸面或实底。 | [Color](https://developer.apple.com/design/human-interface-guidelines/color)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials) |
| 键盘与焦点 | 页面导航、记录打开、表单和浮层操作可用键盘完成；看板卡片移动按拖拽契约执行。焦点顺序与视觉顺序一致，焦点环清晰可见；模态支持 Escape、焦点约束和焦点返回，不覆盖系统快捷键。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility)、[Keyboards](https://developer.apple.com/design/human-interface-guidelines/keyboards) |
| 菜单与命令 | 高频命令留在工具栏，低频命令进入菜单或命令面板。保留浏览器原生右键菜单；新增右键入口时只放与当前对象直接相关的命令，并同时提供可见入口。 | [Menus](https://developer.apple.com/design/human-interface-guidelines/menus)、[Context menus](https://developer.apple.com/design/human-interface-guidelines/context-menus) |
| 指针反馈 | 可点击元素使用 `cursor: pointer`，并提供悬停、按下、焦点和禁用状态。主要操作不能只靠悬停暴露。 | [Pointing devices](https://developer.apple.com/design/human-interface-guidelines/pointing-devices) |
| 弹窗、表单与撤销 | 模态只用于明确任务，按白名单约束叠放。保留输入、就近显示错误并提供稳定重试；危险操作说明后果，已有撤销入口不得移除。 | [Modality](https://developer.apple.com/design/human-interface-guidelines/modality)、[Sheets](https://developer.apple.com/design/human-interface-guidelines/sheets)、[Alerts](https://developer.apple.com/design/human-interface-guidelines/alerts) |
| 窗口缩放 | 窗口变窄时先折叠侧栏和低优先级工具，再使用局部滚动。保持主要命令可见，不产生页面级横向溢出或控件重叠。 | [Layout](https://developer.apple.com/design/human-interface-guidelines/layout) |
| 深色与辅助显示 | 品牌色由用户选择，深浅色跟随系统。所有材质设置组合均检查对比度；Increase Contrast、Reduce Motion、Reduce Transparency 和强制颜色均提供等效体验。 | [Dark Mode](https://developer.apple.com/design/human-interface-guidelines/dark-mode)、[Motion](https://developer.apple.com/design/human-interface-guidelines/motion)、[Materials](https://developer.apple.com/design/human-interface-guidelines/materials) |
| 辅助技术语义（Web） | 提供正确名称、角色、状态、标题层级和 landmark。阅读顺序与视觉顺序一致，装饰图标不进入辅助技术阅读流。 | [Accessibility](https://developer.apple.com/design/human-interface-guidelines/accessibility) |

## 设计原则与任务体验

- **任务优先**：核心任务是查看进度、定位偏差、打开记录。先让用户看清项目时间、模块、阶段与责任人，再呈现操作工具。
- **用户视角与防阻塞**：设计页面、控件和元素时，必须从用户完成任务和作出判断的视角检查信息是否充分。缺少必要的归属、层级、状态或下一步入口，导致用户必须猜测、反复打开详情或切换视图才能继续判断，属于阻塞式困扰。设计必须消除这类阻碍，不能只保证控件可操作或视觉完整。
- **布局承担解释**：通过分组、位置、对齐、留白和命名表达含义。不添加重复标签或按钮作用的「提示」「说明」「注」文字块；仅在防止不可逆误操作、说明外部系统限制或法规/无障碍要求时保留必要辅助文字。
- **单一主操作**：每组操作只保留一个主要动作。危险操作使用明确动词（如「确认删除」）和后果说明，不用模糊文案。
- **语义区分返回、关闭与取消**：
  - 返回（Back）：离开当前独立页面、进入明确的目标页面，使用链接（`<a>` / `RouterLink`），参与浏览器历史，不用于退出浮层。
  - 关闭（Close）：退出当前弹窗、抽屉或浮层，使用 `<button type="button">`，不改变浏览器历史；关闭不等于删除，有未保存修改时先进入未保存确认。
  - 取消（Cancel）：放弃当前浮层内尚未提交的输入并退出，不删除已保存数据，也不执行结果动作。
- **诚实反馈**：异步操作严格区分进行中、成功与失败。保存或同步失败不得显示成功勾或「已同步」；进行中状态持续到任务结束，不按固定秒数伪装完成。
- **业务连续性**：保留现有路由、数据结构、品牌识别、草稿保留、同步冲突防护、撤销入口和测试环境标识，不为了视觉改动改变业务流程。
