# 项目进展看板 2.0 UI 验收清单

本文件是 [UI标准.md](UI标准.md)（含 `docs/ui/` 主题分片，分片映射见 `UI标准.md`「分片目录」）的配套验收手册，从旧版「可执行验收清单 A–G」迁出并重构。设计原则与目标规范以 `UI标准.md` 及 `docs/ui/` 对应分片为准；本文件只规定如何测、用什么命令与选择器、怎样记录证据。查阅时先读第 3 节「改动范围矩阵」，再按需局部读取命中的 `R-*`、`S-*` 条目。

**结果真实性声明**：仅显式填写了「结果」状态词并附证据路径的条目代表已实际执行（初始文档修订时全部条目均为未执行）；未附执行记录与证据的条目仍为未执行，不得把历史报告中的通过结论复制为本次结果，也不得把整改目标写成当前已通过。最新整改证据批次保存在 `UI验收/G01-G11/`。

## 1. 验收分层、口径与环境纪律

### 1.1 两类验收与五种结果

| 层级 | 含义 | 当前代码预期 | 结果记录要求 |
|---|---|---|---|
| 当前回归验收（第 4 节，编号 `R-*`） | 保护当前已实现且不属于已知差距的行为（吸收旧 A–G 有效项并纠正口径） | 应全部通过；任一失败视为本次改动引入的回归缺陷 | 执行后填 `通过` 或 `失败`；未运行填 `未执行`；失败阻断提交并附证据 |
| P1/P2 整改专项（第 5 节，编号 `S-01`～`S-11`） | 对应 `docs/ui/gaps-process.md` 中 G-01～G-11 的整改规范 | G-01～G-11 整改代码已合并，按本次实测判定 | 实际执行且断言全过填 `通过`；运行未通过填 `失败` 并在差异列注明关联 G 编号与差异；未运行填 `未执行`；不得预填 `通过` |

结果状态取值只有五种状态词：`通过`、`失败`、`未执行`、`未验证`、`不适用`。第 6.2 节结果汇总表的「结果」列只填该状态词本身，所有括号补充、原因和差异说明写入「原因或差异说明」列，不留空白。第 4、5 节的 `R-*`/`S-*` 明细条目用复选框标记执行状态（`- [x]` 已执行、`- [ ]` 未执行），并在条目引用块或「整改验收结果」行写「结果：状态词（实测摘要与证据路径）」，证据细节也可放入单项证据模板或第 6 节字段。

- **通过**：在本次环境实际执行，全部量化断言满足，附命令、退出码、时间和证据路径。
- **失败**：实际执行但断言不满足，在原因/差异列记录期望值与实际值（附测量 JSON 或截图路径）及关联差距编号。
- **未执行**：属于适用范围的检查本次没有运行（如本次仅做文档修订未跑 UI 测试，或计划内某轮尚未执行该项）。在原因列写明未运行原因，不混入通过率分母当作已通过。
- **未验证**：需要或已经尝试验证，但因浏览器、驱动或测量工具能力限制在本环境无法得到有效结论。在原因列写明限制原因（macOS 原生实机项不属于验收范围，不使用本状态登记）。
- **不适用**：本次改动范围矩阵明确不要求该项，或前置业务对象在本场景不存在。在原因列写明不涉及理由。

区分要点：`未执行` 是「适用但本次没跑」，可以之后直接在本机补跑；`未验证` 是「受当前浏览器/工具能力限制得不出结论」；`不适用` 是「不在本次范围或场景不存在」。

### 1.2 数据库、服务与证据安全

- 所有写操作、截图、表单提交和抽屉保存测试只在独立测试库或 E2E 自动创建的临时库执行。`tests/e2e/conftest.py` 会在 `.runtime/e2e-state/<随机目录>/db/board.sqlite3` 创建独立临时 SQLite，自动选择非默认空闲端口启动服务、轮询 `/readyz` 就绪并在结束后清理。
- 使用浏览器手动验收时，先在「配置中心」确认当前为测试环境（页面存在测试环境标识/横幅），核对环境切换确认流程；未经用户明确授权不得切回生产环境做写入测试，不得写生产库。
- 生产环境若必须只读核对，禁止保存包含生产业务数据的截图；证据截图只用测试库示例数据。
- 测试执行前记录 `git rev-parse HEAD` 与 `git status --short`，区分被测代码版本与未提交改动。
- 代码或静态资源改动后，验收最后一步按 [docs/dev/环境与数据库规范.md](docs/dev/环境与数据库规范.md) 重启运行中的服务（仅在获授权的环境中执行）：确认新进程启动时间晚于本次改动、`GET /readyz` 返回 200、受影响页面加载的是新构建资源。`tests/e2e/conftest.py` 自行拉起的新进程天然加载当前源码，但不能替代对常驻服务的重启核对。纯文档改动不需要重启服务。
- 不在验收过程中把临时脚本、JSON 结果或截图散落在仓库根目录。需要留存为证据的文件放入 `UI验收/<批次名>/`（仅当任务要求留存证据时提交），临时文件放 `.runtime/tmp/` 或系统临时目录并在用完后清理。

### 1.3 验收平台边界

Web DOM、ARIA、键盘事件、`getComputedStyle`、axe-core、合成对比度计算和 Playwright 媒体模拟（`prefers-contrast`、`prefers-reduced-motion`、`prefers-reduced-transparency`、`forced-colors`）均可在 Linux Chromium 上完成验证，构成本清单无障碍与辅助显示验收的全部判据。macOS 原生 VoiceOver、macOS Accessibility Inspector 和 macOS 原生菜单栏实机验证已按用户决定取消，不属于本清单验收范围，不设对应验收条目，也不再要求填写「未验证」。快捷键平台提示（Mac 显示 `⌘K`、其他平台显示 `Ctrl K`）通过浏览器 UA 模拟在 Web 层验证。

### 1.4 真实选择器与常见错误纠正

以下选择器均已对照当前 Vue 模板核实。旧文档或旧报告中的错误叫法一律纠正：

| 正确选择器 / testid | 实际元素与用途 | 禁止的错误写法或理解 |
|---|---|---|
| `[data-testid="board-search"]`（类名 `.board-search`） | 工作看板 `/board` 搜索输入框 | 不要写成 `[data-testid="kanban-search"]`（代码中不存在该 testid） |
| `[data-testid="kanban-new-btn"]` | 工作看板 `/board`「新建」按钮 | 不要与 `.group-btn`（分组方式切换）混淆 |
| `.kanban-card[data-card-key]` 内 `.card-open`（或 `[data-card-key]` 下 `.card-open`） | 看板卡片上用于打开记录详情的原生按钮；卡片外层 `article` 承载拖拽 | 不要在可拖拽 `article` 上直接模拟键盘 Enter 代替按钮 |
| `.kanban-card .card-context` | 卡片标题前的归属信息；`.card-module` 在前，可选 `.card-stage` 在后 | 不得只在列名、`title` 或详情抽屉中提供模块与阶段 |
| `.kanban-card[data-card-key]` 与 `.kanban-drop-zone` | 卡片拖拽源与目标列放置区；卡片必须带 `draggable="true"` | 卡片不提供「移动到」下拉控件；移动测试使用真实拖拽，不恢复 `.card-move-select` |
| `[data-testid="kanban-horizontal-scrollbar"] .kanban-horizontal-scrollbar-track` | 模块模式底部固定横向滚动条；与 `.kanban-board-scroll` 双向同步 | 状态模式不得出现；不要只测看板内部已隐藏的原生滚动条 |
| `[data-testid="req-new-btn"]`（或 `#add`） | 需求页「＋ 新增需求」按钮，位于 `.req-tabs-bar .req-header-actions` | 不在 `UiPageHeader` 主行里找它 |
| `[data-testid="req-drawer-close"]` | 需求抽屉左上角 `UiCloseButton`（`label="关闭详情"`），**关闭按钮** | 关闭需求抽屉只能用它或 Escape/未保存确认，不用保存按钮 |
| `[data-testid="req-save-btn"]`（`id="save"`） | 需求抽屉底栏「保存需求」按钮，`type="submit"`，**保存按钮** | **不是关闭按钮**；旧清单把它列在关闭按钮 `data-testid` 中是错误的 |
| `[data-testid="form-save-btn"]`（首页同时带 `[data-ws-save]`） | 记录编辑表单底栏「保存」按钮，**保存按钮** | **不是关闭按钮**；点它会提交保存而不是退出抽屉；首页 `V1RecordEditor` 阅读态不渲染该按钮 |
| 首页 `[data-ws-edit]`（`data-testid="drawer-edit-btn"`，`#workspace` 内） | 首页 `V1RecordEditor` 阅读态底栏「编辑」按钮，**进入编辑按钮** | 不是关闭按钮；看板 `RecordDrawerShell` 的「编辑」按钮只有 `data-testid="drawer-edit-btn"`，没有 `data-ws-edit` |
| 首页 `[data-form-cancel]`（`data-testid="form-cancel-btn"`，`#workspace` 内） | 首页 `V1RecordEditor` 编辑态底栏「取消」按钮，放弃草稿返回阅读态 | 只放弃未保存草稿并回阅读态，不关闭抽屉 |
| 首页 `.dr-footer [data-ws-delete]`（`data-testid="drawer-delete-btn"`） | 首页抽屉底栏最左「删除」按钮（文案固定为「删除」），**触发删除二次确认** | 点它只弹 `[data-testid="v1-delete-dialog"]`，不能直接删除；取消按钮为 `[data-delete-cancel]`，最终确认按钮为 `v1-delete-confirm`（`[data-delete-confirm]`） |
| `.ui-drawer-panel .ui-close-btn` / `.ui-dialog-panel .ui-close-btn` | 共享 `UiDrawer` / `UiDialog` 的关闭按钮 | Alert（`variant="alert"`）没有 `.ui-close-btn`，不要用它关 Alert；首页 `#workspace` 内 `V1RecordEditor` 的 `.dr-head` 也无 X 关闭按钮（已登记项目例外），应用 `#workspace .dr-footer [data-form-back]`（阅读态）或 Escape 关闭 |
| `#editError`（`data-testid="req-error"`） | 需求表单整体错误横幅（`role="alert"`） | 它只是汇总横幅；不能代替字段级 `aria-describedby` |
| `report-date`（`[data-testid="report-date"]`） | 周报生成表单的汇报日期控件 | 不要用已废弃的项目名节点判断页头 |
| `#environment-switch`、`settings-env-switch`、`env-btn-production`、`env-btn-test` | 配置中心环境分段组与生产/测试选项按钮 | 切换环境会影响本机网页服务，测试取消确认时用取消按钮退出，不确认写入生产切换 |
| `[data-palette-trigger]`、`.ui-page-header-shell`、`.global-test-banner` | 命令面板触发器、独立页玻璃吸顶壳、测试环境横幅 | 测量吸顶遮挡时用实测高度，不写死 73 px |

### 1.5 标准视口、主题与媒体矩阵

- 视口矩阵（`viewport: {width, height}`，CSS px）：`1440×900`（桌面基准）、`1280×800`（小桌面）、`1024×768`（平板横屏/看板工具折叠阈值）、`800×600`（Header 窄屏断点临界）、`390×844`（窄屏临界，只验 Web 响应式，不改成 iOS 触控规范）。按需补 `700×800` 验侧栏抽屉。
- 主题矩阵：在浏览器上下文中用 `color_scheme` 模拟系统外观（`"light"` / `"dark"`），在 `context.add_init_script` 中设置品牌偏好 `localStorage.setItem('tm2.theme', 'jade')`（或 `'cranberry'`），打开页面后核对 `<html data-theme>`：
  - `jade` + `light` → `data-theme="jade"`；`jade` + `dark` → `data-theme="jade-dark"`
  - `cranberry` + `light` → `data-theme="cranberry"`；`cranberry` + `dark` → `data-theme="cranberry-dark"`
  - 注意写入 `jade-dark` 会被归一为 `jade`（外观跟随 `color_scheme`）；每次改 `localStorage` 后重新加载页面生效。
- 媒体与系统显示模拟：优先使用 Playwright `page.emulate_media(...)`；Playwright 版本或参数不支持时用 Chromium CDP 会话兜底：

  ```python
  # CDP 通用兜底示例（Chromium）：Increase Contrast / Reduce Transparency
  cdp = page.context.new_cdp_session(page)
  cdp.send("Emulation.setEmulatedMedia", {
      "features": [{"name": "prefers-contrast", "value": "more"}]
  })
  # 清除模拟恢复默认：
  cdp.send("Emulation.setEmulatedMedia", {"features": []})
  ```

## 2. 可移植命令与测量方法

### 2.1 环境初始化（不写死个人 Python 路径）

仓库通过 `scripts/env.sh` 统一环境变量与 `PATH`，通过 `scripts/test.sh` 统一 pytest 入口。执行前先阅读这两个脚本。要求：

- 不写 `/home/chialitung/.local/share/.../bin/python` 之类的个人绝对路径。默认环境统一先 `source scripts/env.sh`，再用 `python`、`"$TM_BOARD2_VENV/bin/python"` 或 `python3`。
- 虚拟环境路径不同时，在 source 前覆盖变量：`TM_BOARD2_VENV=/path/to/venv source scripts/env.sh`（`tests/e2e/conftest.py` 同样读取 `TM_BOARD2_VENV` 环境变量）。系统已有可用 Node/npm 时，直接调用 `npm` 脚本即可；`scripts/env.sh` 保留已有 `PATH`。

```bash
cd <仓库根目录或worktree根目录>
source scripts/env.sh
mkdir -p "$TMPDIR"   # env.sh 已导出指向项目 .runtime/tmp 的 TMPDIR
```

### 2.2 仓库支持的检查命令

先核对前端 `package.json` scripts 与 `scripts/build_web.py` 行为，按下表选择，不要混用副作用不明的命令：

| 目的 | 可移植命令（在仓库根目录执行） | 副作用与说明 |
|---|---|---|
| 前端类型检查 + Vitest（不发布静态产物） | `cd web && npm run typecheck && npm test`（或在根目录用子 shell `(cd web && npm run typecheck && npm test)`） | 对应 `web/package.json` 的 `typecheck`（`vue-tsc --noEmit`）与 `test`（`vitest run`）；依赖已安装（`web/node_modules` 存在），不写 `app/static/dist` |
| 前端生产构建（本地 dist） | `(cd web && npm run build)` | 执行 `vue-tsc --noEmit && vite build`，输出到 `web/dist/` |
| 沙箱非发布检查（ext4 环境推荐） | `python3 scripts/build_web.py typecheck` 或 `python3 scripts/build_web.py test` | 复制 `web/` 到沙箱执行 `npm ci`、类型检查或 Vitest；**不发布** `app/static/dist` |
| 完整发布构建（会改静态产物） | `python3 scripts/build_web.py build` | 执行类型检查、Vitest、Vite 构建并覆盖写入 `app/static/dist/`；只在准备发布/重启服务构建时使用，普通回归检查不要误跑 |
| 边界检查 | `python scripts/check_boundaries.py`（先 `source scripts/env.sh`）或 `python3 scripts/check_boundaries.py` | 检查模块边界约束 |
| 全量测试（非 E2E 与 E2E 分进程） | `bash scripts/test.sh` | `scripts/test.sh` 无参数时先跑非 E2E pytest（排除 `tests/e2e`），再单独进程跑 `tests/e2e`，最后跑 `check_boundaries.py` |
| 指定后端测试 | `bash scripts/test.sh tests/unit tests/integration` | 参数非空时脚本把所有参数直接传给一次 pytest 调用 |
| 指定 E2E 测试 | `bash scripts/test.sh tests/e2e/test_shell.py tests/e2e/test_ui_page_shell_audit.py` | 一次调用只放 E2E 文件（或只放非 E2E 文件）；不要把非 E2E 与 Playwright E2E 混在一次带参 pytest 中，避免同步 API 事件循环冲突 |
| 空白与冲突标记检查 | `git diff --check` | 提交前必跑，退出码必须为 0 |

按改动域选择的 Playwright E2E 文件（均位于 `tests/e2e/` 下，用 `bash scripts/test.sh <文件...>` 调用）：

- 壳与导航：`test_shell.py`、`test_ui_page_shell_audit.py`
- 看板与工作区：`test_m6_views.py`、`test_record_progress_actions.py`
- 需求抽屉与表单：`test_requirements_ui.py`、`test_requirements_drawer_upgrade.py`
- 首页与材质：`test_v1_home_restoration.py`、`test_matte_ui.py`、`test_material_decision_ui.py`

运行 `python3 scripts/build_web.py` 的前提：仓库 `pyproject.toml` 要求的 Python 与 pytest 依赖可用；若 `python3` 指向系统 Python 且未装后端依赖，改用 `"$TM_BOARD2_VENV/bin/python"` 运行 pytest 或先 `source scripts/env.sh` 后执行 `python -m pytest`。`scripts/build_web.py` 本身只用 Python 标准库，内部按 `node_modules/.bin` 和 `PATH` 调 `npm`/`vitest`/`vue-tsc`/`vite`。

### 2.3 axe 注入与三子树口径

`axe-core` 是 `web/package.json` 中的 devDependency。先确保已安装前端依赖，注入脚本路径解析为仓库相对路径 `web/node_modules/axe-core/axe.min.js`（若执行过沙箱构建，也可回退检查 `$HOME/.cache/tm-board2-build/web/node_modules/axe-core/axe.min.js` 是否存在，但首选仓库内文件，禁止把个人绝对路径写成唯一来源）：

```python
from pathlib import Path

AXE_FILE = Path("web/node_modules/axe-core/axe.min.js").resolve()
assert AXE_FILE.is_file(), "缺少 axe.min.js，请先安装 web/ 依赖"
page.add_script_tag(content=AXE_FILE.read_text(encoding="utf-8"))
```

**必须分三个上下文分别运行、分别记录结果**，不得只跑一次合并结果：

| 上下文名称 | 传给 `axe.run` 的 context | 目的与解读注意事项 |
|---|---|---|
| `document` | `document` | 检查整页 landmark、H1、html lang、阅读顺序、可访问性名冲突、页面级重复 id。模态打开时背景 `#app` 带 `inert`，axe 对不可访问背景的规则结果与无常驻模态时不同，需同时记录「无模态 document」与「模态打开 document」 |
| `header`（Header 子树） | `.ui-page-header-shell`（工作区页则取当前可见 Header 选择器） | 检查页头内按钮/链接名称、`aria-pressed`/`aria-expanded` 属性合法性、图标隐藏。子树扫描不做整页 landmark 充分性判断 |
| `panel`（浮层面板子树） | 当前打开的 `.ui-drawer-panel`、`.ui-dialog-panel` 或 `[role="alertdialog"]` 的实际元素句柄 | 检查浮层内部表单 label、字段关联、`aria-*` 合法性与按钮名称。在抽屉/弹窗内嵌套多层浮层时，栈顶与栈底面板分开测 |

参考执行代码（在页面 `page.evaluate` 中执行）：

```python
def run_axe_scope(page, scope_name, selector=None):
    return page.evaluate(
        """async ({ selector }) => {
            const ctx = selector === null
                ? document
                : (Array.isArray(selector)
                    ? Array.from(document.querySelectorAll(selector)).filter(el => el.offsetParent !== null || getComputedStyle(el).position === 'fixed')
                    : document.querySelector(selector));
            if (selector !== null && (!ctx || (Array.isArray(ctx) && ctx.length === 0))) {
                return { error: 'context-not-found:' + String(selector) };
            }
            const r = await window.axe.run(ctx, { resultTypes: ['violations'] });
            return r.violations.map(v => ({
                id: v.id, impact: v.impact, help: v.help,
                nodes: v.nodes.map(n => ({ target: n.target, summary: n.failureSummary }))
            }));
        }""",
        {"selector": selector},
    )
```

证据报告为每个场景保存结构化 JSON，至少包含 `scope`（`document` / `header` / `panel`）、`selector`、`total_violations`、`critical_serious_count`、`by_impact` 和完整 `violations` 列表（含 `targets` 与 `failureSummary`），不能只写「0 违规」而没有上下文名称。当前回归口径与仓库既有测试（`test_m7_ai_and_pages.py`）一致：critical/serious 为 0；本清单另要求核对 `aria-allowed-attr`、`label-content-name-mismatch`、`aria-valid-attr-value`、`label` 规则结果。axe 的 `color-contrast` 无法可靠穿透 `backdrop-filter` 与多层半透明叠加，**axe 零违规不能代替合成对比度验收**。

### 2.4 合成对比度计算方法

任何涉及玻璃材质、低不透明度底色、背景图或渐变背景的对比度检查，必须计算**合成后的实际比值**：

1. **sRGB alpha 逐层合成**：对每层颜色 `(R, G, B, α)`（通道归一到 0–1，`α` 取计算样式 `rgba(...)` 的 alpha 或解析 `color-mix` 后的 computed color），从背景图/画布像素向上逐层做 source-over：

   ```text
   C_out = α_fg × C_fg + (1 − α_fg) × C_under    （对每个 sRGB 通道分别计算）
   ```

   若元素背景为 `background-image: linear-gradient(...)` 或 `color-mix(...)`，先取 `getComputedStyle(el)` 的最终计算值或用 1×1 canvas 绘制该 CSS 颜色让浏览器完成解析（把颜色赋给 `ctx.fillStyle` 再读回，可规范化 `color-mix()` / 现代颜色函数），不要手写字符串解析猜 alpha。
2. **相对亮度与比值（项目统一算法）**：对合成后的不透明 sRGB 通道 `c`（0–1）做线性化 `c_lin = c/12.92`（当 `c ≤ 0.04045`）否则 `((c+0.055)/1.055)^2.4`，计算 `L = 0.2126·R_lin + 0.7152·G_lin + 0.0722·B_lin`，比值 `(L_light + 0.05) / (L_dark + 0.05)`（要求 ≥4.5 或 ≥3）。
3. **背景图明暗采样（无额外依赖做法）**：把当前首页背景图 URL（或测试用合成 `data:` PNG）画入页面内创建的 `<canvas>`，按 CSS `background-size: cover`、`background-position` 和模糊/遮罩近似计算每个文字元素 `getBoundingClientRect()` 覆盖区域的实际像素颜色，叠加该文字祖先链所有半透明背景层与 scrim，逐像素或分块求最小对比度比值。禁止只取画布四个角或取全图平均亮度。
4. **报告数值格式**：每个测量点记录 `选择器 + 文字片段 + 主题 + 材质 opacity/blur + 背景来源 + 合成前景 #RRGGBB + 合成背景 #RRGGBB + 比值（保留两位小数）`。结论按**全矩阵最小比值**判定（普通文字最小比值 ≥4.5，非文字/焦点环最小比值 ≥3.0），不得只报平均比值或挑最好看的一张截图。

## 3. 改动范围矩阵

按本次改动触及的文件与能力选择必做项。纯文档改动（仅改 `UI标准.md`、`docs/` 下的规范文档、`UI验收清单.md`、`AGENTS.md` 等 Markdown 规范文件）只执行 Markdown 链接检查（含文件存在性与章节锚点）与 `git diff --check`，不勾选 UI 基线通过。

| 改动范围（触发文件示例） | 必做当前回归基线 | 触及目标规范或整改该差距时追加的专项 | 建议自动化测试文件 / 检查 | 必须人工或浏览器实测的关键点 |
|---|---|---|---|---|
| 页面骨架与页头（`App.vue`、`UiPageHeader.vue`、`ui.css` Header 段、`KanbanView.vue`、`ReportsCenter.vue`、`SettingsPage.vue`） | R-A、R-B（含 R-B6「拖拽移动」与 R-B7「卡片归属」）、R-C、R-F（F5）、R-G（G4）、R-H（H1） | G-06（S-06）、G-07（S-07）、G-09（S-09）、G-11（S-11） | `test_shell.py`、`test_ui_page_shell_audit.py`、`KanbanView.spec.ts` | 四页 icon/H1/back 对齐、窄屏换行无重叠、测试横幅存在与否两种状态、卡片模块与阶段可见、无「移动到」控件且拖拽校验生效 |
| 材质、颜色与背景（`themes.css`、`materials.css`、`materials.ts`、`AppearanceTab.vue`、首页背景设置） | R-A、R-G（G1–G3）、R-B（玻璃壳回退） | **G-02（S-02 全量必做）**、G-09（S-09） | `contrast.spec.ts`（Vitest）、`test_matte_ui.py` | 4 主题 × 背景图 × 不透明度极值肉眼可读性 + 合成比值；减少透明/Increase Contrast 回退 |
| 浮层与图层栈（`UiDrawer.vue`、`UiDialog.vue`、`UiPopover.vue`、`UiDropdownMenu.vue`、`UiSelect.vue`、`UiAiLoadingOverlay.vue`、`aiBusyOverlay.ts`、`shared.ts`、`DrawerStack.vue`、三个自绘业务抽屉） | R-A、R-D、R-E、R-F（F1–F4）、R-G（G4 panel/header/document） | G-03（S-03）、G-05（S-05）、G-08（S-08）、G-11（S-11）；含 Popover/下拉菜单时必加 G-05 遮挡测量 | `test_m6_views.py`、`test_requirements_drawer_upgrade.py`、`test_ui_page_shell_audit.py` | **真实业务入口抽屉**（不只 `/dev/components`）的 Escape、遮罩、脏确认与焦点返回 |
| 表单与编辑（`UiInput.vue`、`UiTextarea.vue`、`UiSelect.vue`、`RecordForm.vue`、`RecordDrawerShell.vue`、`RequirementsPage.vue`、`V1RecordEditor.vue`） | R-A、R-D（D5）、R-E、R-G（G4）、**R-I（I1–I2、I5）** | G-04（S-04）、G-01（S-01）、G-03（S-03）、G-08（S-08） | `test_requirements_ui.py`、`test_requirements_drawer_upgrade.py`、`test_m6_views.py`、`v1RecordReadMode.spec.ts`、`test_v1_record_read_mode.py` | 首错焦点落在真实字段、错误文本能被读屏关联、保存 500 后输入保留与重试；首页已有记录默认阅读态、点字段进编辑并正确聚焦、取消还原草稿、底栏按钮顺序符合 R-E2 |
| 键盘、路由与导航（`AppShell.vue`、`TopContextBar.vue`、`CommandPalette.vue`、`shared.ts`、`UiPopover.vue`、快捷键 composables） | R-F（全部）、R-B（DOM 顺序）、R-G（G2、G4）、R-H | G-05（S-05）、G-11（S-11）、G-06（S-06） | `test_shell.py`、相关 Vitest（`components.spec.ts`、`useHotkeys.spec.ts`） | 纯键盘完成「打开抽屉 → 填表报错 → 关闭确认 → 焦点回原按钮」全链路 |
| 响应式、布局与底栏（`ui.css` 媒体查询、页面 scoped 样式、`.kanban-filters`、`.req-tabs-bar`） | R-C、R-B（B3）、R-E | G-07（S-07）、G-09（S-09） | `test_ui_page_shell_audit.py` | 5 视口 + 200% 放大下主操作不被挤出、互不重叠、Tab 焦点不被吸顶壳盖住 |
| 状态反馈与异步请求（`UiSyncStatus.vue`、`UiToast.vue`、`useToast.ts`、各页 `loading/saving/error` 逻辑） | R-A、R-B（B4 胶囊不挤压布局）、R-G（G2、G4）、**R-I（I3–I4）** | **G-01（S-01 必做）**、G-10（S-10） | `components.spec.ts` 及业务页单测 | 用路由拦截模拟 8 秒慢请求、首次 500 后 200 成功，肉眼与断言核对图标与文案 |
| 首页指标与甘特图表（`V1HomePage.vue`、`V1Gantt.vue`、首页指标/阶段逻辑） | R-A、R-C、R-G（G4）、R-H（全部） | G-10（S-10）、G-02（S-02 甘特与指标区域）、G-01（S-01） | `test_v1_home_restoration.py`、首页 Vitest | 指标明细对话框键盘进出、甘特缩放中心日期锚定、图例工具面板无键盘提示文案与排期表入口 |
| 首页工具栏（`V1HomePage.vue` `.board-actions`、`styles/v1/board.css` 工具栏规则） | R-A、R-C、R-G（G4）、R-H（含 R-H5） | G-02（S-02 菜单材质） | `test_v1_home_restoration.py`、`test_home_ai_modal.py`、`test_matte_ui.py` | 六个直达入口直接可见且顺序正确、最多两行、无重叠无横向溢出；资料导入首页弹窗与周报中心新标签页行为 |
| 设计令牌与主题文件（`tokens.css`、`themes.css`、`motion.css`、`v1/theme.css`） | R-A、R-G（G1–G3）、R-F（F1、F5） | G-09（S-09）、G-02（S-02）、G-07（S-07 若改尺寸令牌） | `web/src/styles/__tests__/` 下全部 Vitest | 四主题下全页面抽查无未定义变量导致的透明/黑块 |

每次提交前最低底线：执行 R-A 中与改动相关的自动化命令、`git diff --check`、边界检查；凡触及共享 `components/ui/` 组件，至少加做对应 `R-D`～`R-G` 与 `/dev/components` 冒烟；涉及业务抽屉必须追加 S-08 的真实入口用例。

## 4. 全量基线（当前回归验收）

> 本节条目为保护当前已实现行为的回归基线。本次合并后回归实测结果与证据见第 6.2 节汇总表及 `UI验收/G01-G11/summary/`。测量容差未注明时为 1 CSS px。每条结果在报告中逐项记录。

### R-A 自动化、构建与静态契约（迁自旧 A）

> 本次 M10 合并后实测结果：通过（4/4 子项；自动化与构建实测全过：typecheck 退出码 0、Vitest 399 通过、受影响 E2E 全过、`check_boundaries.py` 与 `git diff --check` 退出码 0、无像素 `width=` prop 且四页 H1 唯一返回为 `<a href="/">`。）

- [x] **R-A1 前端类型检查与单元测试**：执行 `(cd web && npm run typecheck && npm test)`，退出码为 0，`vue-tsc` 无类型错误，Vitest 全部用例通过。或执行 `python3 scripts/build_web.py test`（沙箱模式）。
- [x] **R-A2 受影响后端与 Playwright E2E**：后端改动跑 `bash scripts/test.sh <受影响非E2E路径>`；UI 改动至少运行 `bash scripts/test.sh tests/e2e/test_shell.py tests/e2e/test_m6_views.py tests/e2e/test_requirements_ui.py tests/e2e/test_requirements_drawer_upgrade.py tests/e2e/test_matte_ui.py tests/e2e/test_ui_page_shell_audit.py`，改动首页或材质决策时加 `tests/e2e/test_v1_home_restoration.py`、`tests/e2e/test_material_decision_ui.py`。退出码为 0，无失败与跳过原因不明项。E2E 使用临时测试库与临时端口。
- [x] **R-A3 边界与 diff 检查**：执行 `python3 scripts/check_boundaries.py`（或先 `source scripts/env.sh` 后 `python scripts/check_boundaries.py`）与 `git diff --check`，退出码均为 0，`git diff --check` 输出为空。
- [x] **R-A4 静态结构契约**：代码搜索 `UiDrawer` / `UiDialog` 的业务模板调用不含像素 `width=` 属性（组件无 `width` prop）；在 `/board`、`/requirements`、`/reports`、`/settings` 页面实测 `document.querySelectorAll('h1').length === 1`；`UiBackLink` 的 `RouterLink` `to` 属性解析目标与页面配置一致（默认 `/`），渲染为 `<a href="/...">` 而非 `<button>`。

### R-B 四页骨架与 DOM 顺序（迁自旧 B，修正选择器与文案口径）

> 本次 M10 合并后实测结果：通过（6/6 子项；页壳矩阵、壳外工具行与胶囊测试及补充实测全过（四页对齐误差 0 px、看板/需求/周报正文间距 16px（实测 16px），配置页按 UI标准 已登记项目例外桌面 22px（实测 22px）；R-B6 另经真实后端播种补充验证模块分组选项、完成确认零写入与 500 回滚）。）
> 本次卡片归属改动复测：通过（R-B7；`KanbanView.spec.ts` 8 项通过；测试库浏览器实测状态/模块两种分组与 1440×900、390×844 两种视口，模块和阶段均可见，无模块回退文案通过自动化断言，未见文字重叠或操作遮挡）。
> 本次拖拽交互改动复测：通过（R-B6；卡片不再提供「移动到」控件；`test_board_drag_move_and_responsive_toolbar_and_editor_axe` 与 `test_r1_completion_dialog_inline_ai_e2e_with_mock_model` 端到端测试通过；模块阶段取消零写入与 500 回滚由 `KanbanView.spec.ts` 覆盖）。

视口：`1440×900` 与 `390×844`，主题浅色 `jade`（深色与材质放 R-G 和 S-02）。

- [x] **R-B1 H1 与标题文案**：四个路由 H1 唯一且文案分别为：`/board`「工作看板」、`/requirements`「需求管理」、`/reports`「周报中心」、`/settings`「配置中心」。DOM 标题层级无跳级（无 H1 直接跳 H3 而无 H2）。
- [x] **R-B2 玻璃壳与主行 DOM**：四页均有 `.ui-page-header-shell`（配置页同时有 `.settings-header`）。计算样式 `position === 'sticky'`、`top === '0px'`、底边框宽度 `1px`、背景色非全透明（`rgba` alpha > 0）、`backdrop-filter` 非 `none`（支持模糊且未开减少透明时）。主行 `.ui-page-header-main` 直接子节点顺序依次为：`.ui-page-header-icon` → H1 元素 → 可选 `.group-switch`（看板）或 `#environment-switch`（配置）→ `.ui-back-link`。断言 `.ui-back-link === mainRow.lastElementChild`、`getComputedStyle(back).marginLeft !== '0px'`（桌面右对齐），链接 `new URL(a.href).pathname === '/'`。注意：此处只断言目标路由为 `/`，返回文案统一与否在 S-06 检查。
- [x] **R-B3 图标与交互 testid 完整性**：
  - 四页 `.ui-page-header-icon` 为 30×30 px，内嵌 SVG 为 18×18 px，图标容器 `aria-hidden="true"`。
  - 看板：`.group-switch`、`[data-testid="board-search"]`（`.board-search`）、`[data-testid="kanban-new-btn"]` 均存在且可见；`.kind-toggles` 内 `role="tab"` 文案依次为「工作、风险、汇报、沟通、决策」，仅一个 `aria-selected="true"`（默认「工作」），宽屏下右侧控件组右对齐；不使用 `[data-testid="kanban-search"]` 查找。
  - 需求：`#add[data-testid="req-new-btn"]` 位于 `.req-tabs-bar .req-header-actions` 内且可见；`.req-ai-link` 与 `#count` 数量均为 0。
  - 周报：`#report-date[data-testid="report-date"]` 存在且可见。
  - 配置：`.ui-page-header-icon.settings-brand-mark` 存在，`#environment-switch`（同时带 `data-testid="settings-env-switch"`）存在且内含 `[data-testid="env-btn-production"]`、`[data-testid="env-btn-test"]`；`#settings-project` 数量为 0。点击环境切换按钮会打开确认 Dialog（`variant="alert"` 或 `size="sm"`），点击取消/关闭后环境未改变。
- [x] **R-B4 全宽对齐与起止节奏**：玻璃壳与壳内 `.ui-page-header` 左右贴视口（`rect.left` 为 0，`rect.right` 等于 `window.innerWidth` 或含纵向滚动条宽度的视口宽，误差 ≤1 px），不带 `rep-shell`、`settings-width` 等限宽类。四页 `icon.left`、H1 `left`（若 icon 紧贴 H1 按插槽实际 x 记录四页一致性）与 `back.right` 彼此差值 ≤1 px（桌面左右内边距 24 px，窄屏 16 px）。390 px 下 `back` 与 H1 同行或按目标换行规则无重叠（当前基线：`back.top - h1.top` 绝对值 ≤4 px 且不遮挡 H1 文本）。正文首个内容块顶缘与玻璃壳底缘间距按 `docs/ui/layout.md`「对齐与节奏」条款与 `docs/ui/a11y-exceptions.md`「已登记项目定制与结构例外」统一判定：看板（`.kanban-filters`）、需求（`.panel`）、周报（`.gen-card`）三页为 `16px`（误差 ≤1.5 px，实测 16 px）；配置页属于标准已登记项目定制例外，桌面（>860 px）保留 `.settings-layout` 既有 `padding-top: 22px` 即判符合（实测视觉首块间距 22 px，证据 `UI验收/G01-G11/summary/evidence/r-supplement.json` 的 `first_block_gap_extra`），≤860 px 按既有 10 px 上内边距媒体查询记录实测值。
- [x] **R-B5 壳外工具行与胶囊位置**：看板 `.kanban-filters` 是 `.kanban-view` 的直接子节点且在 `.ui-page-header-shell` 外；需求玻璃壳在 `<main>` 元素外，需求 `<main>` 计算 `padding-top` 为 `16px`。触发一次 `UiSyncStatus`（如需求页刷新加载）时，`.ui-sync-status` 的 `offsetParent` 为 `body`（Teleport），`getBoundingClientRect()` 水平中心与 `window.innerWidth / 2` 差值 ≤1 px，出现前后 `.ui-page-header` 高度差为 0，文档 `scrollHeight` 不因胶囊增加。
- [x] **R-B6 看板卡片拖拽移动与业务校验**：在 `/board`（`1440×900`，测试库/隔离 mock 数据）分别在按状态与按模块分组下检查拖拽。用 `page.on("request")` 监听非 GET 的 `/api/` 写请求，并用 `page.route` 注入受控 500 检查回滚：
  1. **结构与拖拽入口**：可见卡片 `.kanban-card[data-card-key]` 为 `article[draggable="true"]`，卡片内不存在 `.card-move-select`、`[data-testid="card-move-select"]` 或「移动到」文案。列身份使用 `.kanban-column[data-column-key]`，目标放置区为 `.kanban-drop-zone`。
  2. **真实拖拽与业务入口**：把卡片拖到当前分组的其他合法列，断言卡片进入目标 `data-column-key` 对应列，并发出由 `moveCardTo` 发起的记录更新。源码确认 `drop` 经 `onDrop` 统一进入 `moveCardTo` 和 `buildKanbanMovePlan`，不可移动落点不写请求。
  3. **确认分支不静默绕过**：按状态分组拖入完成列时，先出现完成确认；按模块分组需要补选阶段时，先出现 `[data-testid="stage-pick-confirm"]` 所在对话框。确认前写请求计数为 0；取消后卡片仍在原列。
  4. **写失败回滚**：对直接写分支注入 HTTP 500，拖拽后断言卡片回到原 `data-column-key` 对应列，并出现 `.card-inline-error[role="alert"]` 或错误通知；测试结束清理路由拦截。
- [x] **R-B7 看板卡片归属可识别**：在 `/board` 的按状态与按模块两种分组下，逐张抽查可见卡片：标题前存在可见 `.card-context`，其中 `.card-module` 显示非空所属模块且位于可选 `.card-stage` 之前；模块缺失时显示「未分配模块」。模块与阶段为可见文本，不依赖列名、颜色、`title`、悬停或详情抽屉；1440×900 与 390×844 下文本不重叠、不遮挡标题和操作。自动化至少断言两种分组下的模块名、阶段名与 DOM 顺序。

### R-C 响应式与 Header 尺寸（迁自旧 C，去除魔法数实现绑定）

> 本次 M10 合并后实测结果：通过（4/4 子项；五视口尺寸、需求标签栏、横向溢出/折叠顺序与列头吸顶补充测量全过（正文限宽达标，桌面列头顶缘实测高于页壳底缘，800 px 非吸顶）。）
> 本次分组列宽与底部滚动条改动复测：通过（R-C5；`test_kanban_group_column_width_and_scroll_rules` 通过；桌面模块卡片达到状态卡片的 60%，窄屏宽度误差 1.59 px；模块滚动条固定于视口底部并调整为 8 px 高度，双向滚动同步通过，模块空白区横向拖拽平移通过，短内容模块列按首屏可用高度等高且无垂直滚动，状态模式无横向滚动且不显示底部滚动条，窄屏状态列为纵向排列）。

- [x] **R-C1 五视口尺寸**：在 `1440×900`、`1280×800`、`1024×768`、`800×600`、`390×844` 下逐页测量：>800 px 时 `.ui-page-header` 计算 `padding` 为 `24px 24px 16px`；≤800 px 为 `14px 16px 12px`。从玻璃壳顶（有 `.global-test-banner` 时从横幅底缘）到 `.ui-page-header-main` 顶缘距离为 24 px（≤800 px 为 14 px，误差 ≤1 px）。主行 `min-height` 计算值 `32px`、`column-gap` `8px`、`row-gap` `4px`；H1 `font-size: 20px`、`line-height: 28px`、`font-weight` 为 `600` 或 `700`（计算样式记录实际值，`600` 预期）、`margin: 0`。行内按钮与 `.ui-back-link` 高 32 px（未换行撑高时）、水平内边距 8 px；看板 `.group-switch` 与配置 `#environment-switch` 外框高 32 px。
- [x] **R-C2 需求标签栏**：桌面 `nav#tabs` 与 `.req-header-actions` 在 `.req-tabs-bar` 内同行且操作组右对齐（`actions.right - bar.right` 在 padding 内，且 `actions.top` 与 `nav.top` 差 ≤4 px）；≤800 px 操作组换行整行右对齐，`nav` 计算 `overflow-x` 为 `auto` 或 `scroll`，返回链接仍在主行且可见，`req-new-btn` 与 AI 录入链接不被遮挡（`elementFromPoint` 命中按钮或其子元素）。
- [x] **R-C3 横向溢出与折叠顺序**：所有 5 个视口下四页满足 `document.documentElement.scrollWidth <= window.innerWidth`（如考虑 1 px 亚像素四舍五入记录差值并确认 ≤1 px 且无可见横向滚动条）。状态模式的 `.kanban-board-scroll.is-status` 不得横向滚动，≤767 px 时计算 `flex-direction: column`；模块模式的 `.kanban-board-scroll.is-module` 可在容器内横向滚动，滚动容器计算 `min-width` 为 `0px`，页面 `documentElement` 不横滚。`1024×768` 与 `800×600` 下看板日期与隐藏归档收在「筛选」Popover 中（页面直接可见区域内无展开的内联日期输入），`board-search`、`kanban-new-btn`、`.ui-back-link` 直接可见；宽桌面（1440 px）内联日期与归档控件直接可见。正文最大宽度未失控：需求 `main` 内容宽 ≤1650 px、周报 `.rep-shell` 宽 ≤1040 px、配置 `.settings-width` 宽 ≤1280 px。
- [x] **R-C4 看板列头不遮挡**：桌面视口滚动 `.kanban-board-scroll` 后，列头吸附位置在玻璃页头底缘下方或与玻璃壳底衔接，不与页头文字重叠（列头 `rect.top >= headerBottom - 1` 或按页头内部实际吸附设计测量无遮挡）；≤800 px 下列头计算 `position` 不为 `sticky` 吸附于视口顶部（无固定 `top:0` 盖在 Header 下方重叠）。吸附测量基于 `getBoundingClientRect()` 实测值，不以固定 73 px 常量为判据。
- [x] **R-C5 看板分组列宽与滚动条**：在 `1440×900` 与 `390×844` 下分别测量状态和模块模式的首张 `.kanban-card` 宽度，模块宽度减去状态宽度的 60% 后绝对误差 ≤2 px。状态容器 `scrollWidth <= clientWidth + 1`；模块在足够列数下 `scrollWidth > clientWidth + 1`，两种模式页面本身均无横向溢出。模块 `.kanban-horizontal-scrollbar` 计算 `position: fixed`，底缘与视口底缘误差 ≤1 px，真实 DOM `.kanban-horizontal-scrollbar-thumb` 的 `role="scrollbar"`，实测高度与 `min-height` 均为 8 px 且四边边框为 0；从模块列非卡片空白区横向拖拽超过 6 px 后看板同步平移，纵向手势不触发平移，卡片与交互控件不触发空白区平移；实际鼠标拖拽 DOM 滑块后，滑块 `aria-valuenow` 与看板 `scrollLeft` 同步；反向设置看板 `scrollLeft` 后，滑块位置同步。状态模式不显示底部滚动条。列头与列顶偏移绝对值 ≤1 px；自然高度小于可用高度时，所有模块列 `min-height` 与实测高度均等于 `innerHeight - boardTop - 32px`（误差 ≤2 px），列底与底部滚动条外壳间距为 16 px，且 `document.documentElement.scrollHeight <= innerHeight + 1`；内容超高时允许自然高度。≤767 px 状态容器为纵向单列，模块仍按 60% 列宽横向滚动。

### R-D 浮层尺寸、DOM 顺序与关闭行为（迁自旧 D，修正 testid 误称）

> 本次 M10 合并后实测结果：通过（5/5 子项；页壳审计 `test_03`/`test_04` 覆盖的三档 Drawer、四档 Dialog、28×28 关闭按钮（`.ui-close-btn:focus-visible` 为 2 px outline）、Alert 行为与三入口脏确认全过。）

基础尺寸用 `/dev/components` 的以下真实 testid 打开：`open-drawer-sm` / `open-drawer-md` / `open-drawer-lg`、`open-dialog-sm` / `open-dialog-md` / `open-dialog-lg` / `open-dialog-xl`、`open-demo-alert`、`open-dirty-drawer`、`open-long-drawer`；或用对应共享组件单测挂载测量。业务抽屉的专门验证见 S-08。

- [x] **R-D1 Drawer 三档尺寸**：依次打开 `sm`、`md`、`lg` Drawer，`.ui-drawer-panel` 宽分别为 400、560、720 px（误差 ≤1 px），高等于 `window.innerHeight`（`100dvh` 解析值，误差 ≤1 px）。视口宽设为 390 px 时 Drawer 宽 ≤390 px 且不超出右边界。Header（`.ui-drawer-header`）`min-height` 计算值 `60px`、实测高 ≥60 px、水平 `padding-left/right` 均为 `20px`，标题 `font-size: 16px`、`line-height: 24px`、`font-weight: 600`。
- [x] **R-D2 Dialog 四档尺寸**：依次打开 `sm`、`md`、`lg`、`xl` Dialog，`.ui-dialog-panel` 宽分别为 400、560、720、880 px（误差 ≤1 px），最大高度不超过 `window.innerHeight - 48`（`max-height` 计算样式解析值对应 `100dvh - 48px`）。`390×844` 视口下各档面板左右边缘距视口左右各 ≥15 px（设计目标 16 px，容差 1 px），面板无超出屏幕。
- [x] **R-D3 关闭按钮位置与尺寸**：Drawer 的 `header.firstElementChild` 为 `button.ui-close-btn`，视觉在标题左侧；普通 Dialog 的 `header.lastElementChild` 为 `button.ui-close-btn`，标题在关闭按钮左侧。两者实测尺寸均为 28×28 px（窄屏 390 px 下仍为 28×28，不放大到 44 px），`type="button"`，`aria-label` 非空，SVG `aria-hidden="true"`。打开状态下 2 px 焦点环在 `:focus-visible` 时存在（`outline` 宽度 2 px 或等效 box-shadow 焦点环）。
- [x] **R-D4 Alert 行为**：点击 `open-demo-alert` 打开 `variant="alert"`：面板宽 400 px（390 px 视口宽下 ≤358 px，即留左右 16 px），`role="alertdialog"`、`aria-modal="true"`、有效 `aria-labelledby` 指向存在的标题元素且文本非空，`.ui-close-btn` 数量为 0。点击面板外遮罩区域后面板仍可见（不关闭）；点击 `demo-alert-cancel`（取消）记录 `lastDemoAction` 或本地结果提示为取消语义（未触发 `demo-alert-confirm` 结果动作），重新打开后按 Escape 同样关闭 Alert 且不执行确认结果动作；底部按钮分别为 `demo-alert-cancel`（取消）与 `demo-alert-confirm`（明确确认文案）。
- [x] **R-D5 关闭三入口与未保存检查（不混用保存按钮）**：在 `/dev/components` 点击 `open-dirty-drawer` 打开未保存示例抽屉，在 `dirty-draft-input` 中输入修改后分别用 (a) 关闭叉号 `.ui-close-btn`、(b) Escape、(c) 遮罩点击（仅当该抽屉 `closeOnOverlay` 允许时）触发关闭：三者都弹出未保存确认 `[role="alertdialog"]` 而不直接丢弃草稿；点击 `dirty-guard-cancel`（或按 Escape）关闭确认层后原抽屉仍打开、`dirty-draft-input` 的值不变。明确记录：本测试**禁止**点击 `dirty-save-btn`（保存草稿）或业务中的 `req-save-btn` / `form-save-btn` 当作关闭操作；它们是保存提交按钮，只能用于保存/保存失败测试。

### R-E 底栏、滚动与焦点不遮挡（迁自旧 E）

> 本次 M10 合并后实测结果：通过（3/3 子项；底栏几何与按钮顺序断言通过；补充测量长抽屉与长 Dialog 末尾字段均不被底栏遮挡（底缘 690.64/686.69 对应底栏顶 736/711），完成/取消本地结果符合预期。）

- [x] **R-E1 底栏样式与结构**：`.ui-drawer-footer` / `.ui-dialog-footer` 计算样式 `min-height: 64px`、实测高 ≥64 px、`padding-top/bottom` 为 `12px`、`padding-left/right` 为 `20px`、`column-gap` 为 `8px`、`flex-wrap` 为 `nowrap`、`flex-shrink` 为 `0`（或为 `none` 简写解析值）；`footer === panel.querySelector(':scope > footer')` 且是面板 flex 最后一个子元素（若 DOM 中有条件渲染的其他末节点，记录 `footer` 在所有可见子节点中的位置并确认位于最后）。背景色为不透明 `--surface`，有顶部分隔线。底栏不是 `.ui-drawer-body` / `.ui-dialog-body` 的后代（`!body.contains(footer)`）。
- [x] **R-E2 底栏按钮顺序**：在 `/dev/components` 标准三按钮底栏示例中，可见按钮 testid 顺序等于 `['drawer-danger-btn', 'drawer-cancel-btn', 'drawer-primary-btn']`，危险按钮与取消按钮之间间距大于普通相邻按钮间距（弹性分隔，参考既有 `test_ui_page_shell_audit.py` 的 `dangerLeftGap` 断言）。业务抽屉按语义核对：记录详情底栏左侧删除、右侧主操作「编辑」；记录编辑底栏右侧依次为「取消」、最右「保存」（`[data-testid="form-save-btn"]`）；需求抽屉最右保存主操作为 `req-save-btn`（文案「保存需求」）；看板新建最右为主操作「创建」。所有断言均通过文本或正确语义的 testid 定位，不把保存按钮当关闭按钮。
- [x] **R-E3 长正文滚动与最后字段可达**：在 `/dev/components` 点击 `open-long-drawer` 打开长正文抽屉（面板内 `[data-testid="long-body-content"]`），滚动 `.ui-drawer-body` 到底部，对最后一个可聚焦字段（`[data-testid="long-body-last-field"]`）执行 `focus()` 并 `scrollIntoView({block:'nearest'})`（下一帧测量）：该元素 `getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1`，且 `rect.top >= header.getBoundingClientRect().bottom - 1`（若因窗口过矮无法同时满足，记录视口高度与滚动区高度并保证在 `800×600` 及以上视口满足）。对话框长正文同理测 `.ui-dialog-body` 最后一个可聚焦元素。点击 `long-drawer-cancel` / `long-drawer-confirm` 的本地交互结果符合示例预期。

### R-F 共享浮层焦点、图层锁、动效与导航语义（迁自旧 F 并纳入已修复基线）

> 本次 M10 合并后实测结果：通过（5/5 子项；过渡时长/位移/属性与运行时 Web Animations 全过，主区宽度前后不变（1048→1048）；Tab/Shift+Tab 循环（`components.spec.ts`、`overlay-stack.spec.ts`）与 Escape 栈序、锁释放回焦、命令面板互斥与切换关闭、`aria-current`/窄屏 `inert`/`⌘K` 与 `Ctrl K` 提示均实测通过。）

- [x] **R-F1 过渡参数与布局稳定**：实测或读取计算样式：`.drawer-panel-enter-active` / `.drawer-panel-leave-active` 的 `transition-duration` 含 `0.2s`（enter）/ `0.16s`（leave），过渡属性为 `transform, opacity`（或分别两属性对应相同时间），进入前/离开目标位移为 `translateX(16px)`（矩阵 `matrix(1,0,0,1,16,0)` 或 computed transform 解析）；Dialog `.ui-dialog-enter-active .ui-dialog-panel` 面板 `transition-duration` 为 `0.2s`（leave `0.16s`），位移 `translateY(4px)`。打开与完全关闭（等 250 ms 过渡结束）后，周围正文容器的宽高变化为 0（锁滚动仅影响 `overflow`，不挤压内容宽度；若出现滚动条占位宽度差，记录数值并确认主区内容未被裁切）。
- [x] **R-F2 Tab 循环与 Escape 栈序**：打开共享 Drawer 或 Dialog，从面板内最后一个可聚焦元素按 Tab，焦点回到面板内第一个可聚焦元素；从第一个按 Shift+Tab 跳到面板内最后一个；连续 Tab 循环 2 倍可聚焦元素个数，每次 `activeElement` 都在当前面板内。在白名单允许的叠放场景（如抽屉上的 Alert 脏确认）中按一次 Escape：只关闭最上层 Alert，下层抽屉仍可见且其 `open` 仍为 true，焦点回到下层抽屉内元素；再按一次 Escape 才进入下层抽屉自己的关闭请求。
- [x] **R-F3 焦点返回与模态锁释放**：打开共享浮层前聚焦触发按钮；浮层可见期间 `document.body.style.overflow === 'hidden'` 且 `#app` 带 `inert` 属性；关闭并等待过渡结束后，`body` 的 `overflow` 恢复打开前原值、`#app` 的 `inert` 恢复打开前原值（原先没有则移除），焦点回到触发按钮（`document.activeElement === trigger`）。嵌套或栈叠场景引用计数不提前归零（底层抽屉还在时关闭顶层，`body` 仍为 `overflow: hidden`）。`DrawerStack` 有下钻两层抽屉时下层 `.record-drawer` 带 `inert`，`aria-modal="true"` 只在顶层记录抽屉上。
- [x] **R-F4 命令面板互斥**：在 `/gantt` 保存当前视图弹窗、看板新建抽屉（`kanban-new-btn`）、记录抽屉（点击 `.card-open`）分别打开时按 `Control+K` 与 `Meta+K`：页面不出现新的可见命令面板（可见 `[role="dialog"]` 数量不因命令面板增加 1，命令面板根节点不可见或未挂载）。无模态时从页面打开命令面板，再按一次对应 Mod+K 命令面板关闭且焦点回到命令面板触发按钮或原焦点元素。
- [x] **R-F5 路由与快捷键提示语义**：`AppShell` 顶栏视图切换链接为 `<a>` 标签，当前路由项带 `aria-current="page"` 且全导航只有 1 个，不存在伪装当前路由标签的 `tablist/tab`（若页面内真实标签组件使用 tablist 则不在此断言内，须另有 `aria-controls`/`tabpanel`）。模拟 `Macintosh` UA 上下文时快捷键提示文本含 `⌘K`，Linux/Windows UA 含 `Ctrl K`。窄屏（如 `700×800`）`AppShell` 侧栏关闭时侧栏带 `inert`、焦点 Tab 不进入侧栏链接；点击菜单触发按钮打开后焦点进入侧栏、触发按钮 `aria-expanded="true"`、Tab 在侧栏与关闭逻辑约束内不落入背后不可见区；按 Escape 关闭侧栏、侧栏恢复 `inert`、焦点返回菜单按钮（`aria-expanded="false"`）。

### R-G 双品牌色、辅助显示与当前 axe（迁自旧 G）

> 本次 M10 合并后实测结果：通过（4/4 子项；四主题令牌与对比度、Reduce Motion（含配置页手动勾选跨路由与系统优先补充实测）、Reduce Transparency 与 forced-colors 全过；51 次三范围 axe 扫描违规数为 0。）

- [x] **R-G1 四主题实底令牌与配色契约**：按 1.5 节主题矩阵切换 `jade`、`cranberry` × 系统 `light`/`dark`（共 4 组 `data-theme`）。在四个页面与打开的 Drawer / Dialog / Alert 中，对直接位于不透明 `--surface` / `--bg` 或软底 `--*-soft` 上的文字（标题、正文、辅助文字、底栏按钮、危险按钮、主按钮文字、`UiBackLink`）读取计算前景色与最近不透明背景合成色计算比值：普通文字 ≥4.5∶1、焦点环与控件边界色 ≥3∶1、主按钮 `--on-primary` 在 `--primary` 与 `--primary-hover` 上 ≥4.5∶1（Vitest `contrast.spec.ts` 也应全绿）。界面无应用内独立深浅色开关；写入旧存储值 `jade-dark` 后重新加载，存储值被归一为 `jade`，系统 `color_scheme="dark"` 时 `data-theme="jade-dark"`，`color_scheme="light"` 时为 `jade`。注意：玻璃壳在背景图/极低不透明度下的极值对比度属于 S-02 专项，不在本条冒称通过。
- [x] **R-G2 Reduce Motion**：两种方式分别验证：(a) 在配置中心勾选「减少动态效果」后离开设置页到其他路由，`<html>` 仍有 `reduce-motion` 类且 `data-reduced-motion` 属性存在；再取消勾选而模拟系统 `prefers-reduced-motion: reduce` 时也保持开启，手动 false 不覆盖系统 true；(b) `page.emulate_media(reduced_motion="reduce")`（或 CDP 等价模拟）。两种启用态下打开 Drawer/Dialog，过渡 `transition-duration` ≤1 ms（如 `0.001s` 或 `0s`）、位移 transform 为 `none`，打开和关闭后焦点返回与滚动锁释放均正确执行。Reduce Motion 下 `UiSyncStatus` 的 `translateX(-50%)` 水平居中保持，胶囊中心 X 与视口中心差 ≤1 px。
- [x] **R-G3 Reduce Transparency 与强制颜色**：
  - Reduce Transparency：用 CDP `Emulation.setEmulatedMedia` features 设置 `prefers-reduced-transparency: reduce`（或用 `page.emulate_media` 若当前版本支持）：`.ui-page-header-shell` 背景变为不透明 `var(--surface)`（`alpha === 1`），`backdrop-filter` 为 `none` 或空；抽屉与弹窗正文保持纸面底色可读，文字对比度 ≥4.5∶1。再用 `@supports` 等效回退检查（浏览器不支持 `backdrop-filter` 时 `.ui-page-header-shell` 背景回退不透明纸面）。
  - `forced-colors: active`：使用 `page.emulate_media(forced_colors="active")`（Playwright ≥1.50 支持）或 CDP `forced-colors: active`：分段控件选中项有 `Highlight` 相关样式或系统选中边框，焦点环可见、关闭叉号 SVG 可见，错误与成功状态有文字或图标而非只靠颜色；四个页面 `document.documentElement.scrollWidth <= window.innerWidth`。
- [x] **R-G4 当前 axe 三范围扫描**：在 `/board`、`/requirements`、`/reports`、`/settings` 四个页面分别执行 `document` 范围扫描（无模态状态）；在打开代表性共享 Drawer、普通 Dialog（`role="dialog"`、`aria-modal="true"`、有效 `aria-labelledby`）、Alert（`role="alertdialog"`）时分别执行 `document`、Header 子树（`.ui-page-header-shell`）与面板子树（当前打开面板）扫描。按 2.3 节输出独立 JSON。当前回归通过判据：各范围 `critical`/`serious` 违规数为 0，`aria-allowed-attr`、`aria-valid-attr-value`、`label-content-name-mismatch` 规则违规为 0。若 `heading-order` 或 landmark 规则在非四页业务路由（如 `/gantt`）出现已知非本次改动违规，单列记录实际节点，不混入四页结果冒充零违规。

### R-H 页面基础语义与首页/图表当前回归（保护已修复基线）

> 本次 M10 合并后实测结果：通过（4/4 子项；首页/看板 `landmark-one-main` 与 `page-has-heading-one` axe 检查 0 违规；甘特图例 `aria-labelledby`、键盘平移缩放、60%–300% 限幅、指标明细对话框 Escape 与 `planned` 为空显示「—」分支全部验证通过。）

- [x] **R-H1 首页与看板 landmark/标题**：`/` 存在至少 1 个 `<h1>`（视觉隐藏 `.sr-only` 也算）且包含非空文本；存在 `main` landmark。`/board` 内容容器在 `<main>` 内（`main` landmark 数量为 1），axe 无 `landmark-one-main` 与 `page-has-heading-one` 违规（首页）。
- [x] **R-H2 甘特工具与图例基础**：首页 `#gantt-toggle` 按钮存在，可访问名称（用 `get_by_role('button', name=...)` 匹配）包含可见文字「图例与工具」（label-in-name 检查）；点击后 `#gantt-actions` 可见且带 `aria-labelledby` 指向非空标题，图例容器 `[aria-label]` 存在；`#gantt-scroll` 存在、`tabindex="0"` 且可聚焦，聚焦后按 ArrowRight / ArrowLeft 或 PageDown 时 `scrollLeft` 或可视位置发生合理变化（若内容未超宽则记录 `scrollWidth === clientWidth` 原因）。
- [x] **R-H3 甘特时间缩放控件**：`#zoom-out`、`#zoom-reset`、`#zoom-in` 均为可聚焦按钮并有 `aria-label`（分别含「缩小」「重置」「放大」含义），`#zoom-reset` 初始文字含 `100%`。点击 `#zoom-in` 后百分比增大（如 `100%` → `125%`），点击 `#zoom-out` 回到原值，点击 `#zoom-reset` 恢复 `100%`；连续点击到边界时按钮按限幅禁用（`disabled` 属性存在，比例在 60%–300% 范围内）。
- [x] **R-H4 首页指标与明细对话框**：`#stats` 存在且包含多个 `.stat` 指标项，容器共享背景样式（`#stats` 或统一父层有背景/分隔线，而非依赖五个独立重阴影窗口——记录计算背景与 box-shadow 快照）。点击第一个可用指标按钮打开 `#metric-details`（原生 `<dialog open>`），有非空 `aria-labelledby` 指向标题；按 Escape 后对话框关闭。进度指标在 `planned` 为空时文字显示「—」（可用 mock 空计划数据或单测覆盖该分支）。指标区域文字在默认背景下对比度 ≥4.5∶1。
- [x] **R-H5 首页工具栏直达入口**：`#menu-project-mgmt`、`#menu-insights`、`#project-mgmt-panel`、`#insights-panel` 在 DOM 中数量为 0。`nav.board-actions` 直接子项（除 `.action-group` 内 `#board-messages` 外均为 `.action-direct`）依次为 `#board-messages`（工作项提醒）、`#board-page-link`（工作看板，`to=/board`）、`#requirements-link`（需求管理，`to=/requirements`）、`#ai-material`（可见文本为「资料导入」，点击在首页打开 `[data-testid="ai-material-dialog"]`，弹窗标题仍为「AI资料录入」）、`#report-center`（`href="/reports"`、`target="_blank"`）、`#settings-link`（配置），无需 hover 即可见可点击。在 `1440`、`1280`、`1024`、`390` 视口下，六个 `.board-actions .action-toggle` 排列不超过两行、`bounding_box` 两两不重叠、`height >= 24` 且不超出视口左右边界，`document.documentElement.scrollWidth <= innerWidth + 1`。自动化由 `test_v1_home_restoration.py`、`test_home_ai_modal.py`、`test_matte_ui.py` 覆盖。

### R-I 表单与状态反馈当前回归（保护共享控件现有正确行为）

> 本次 M10 合并后实测结果：通过（4/4 子项；补充单测 3/3 覆盖 `UiInput`/`UiTextarea`/`UiSelect` 错误关联与清除；R-I2 真实后端延迟 1.5 s 保存中按钮禁用显示「保存中…」且重复点击/Enter 后保存 POST 恰 1 次；胶囊位置/层级/`pointer-events: none`/ARIA（Teleport 在 `body` 内，`position: fixed` 下 `offsetParent` 按规范为 null）与 Toast 角色/手动关闭断言全过。）

- [x] **R-I1 共享输入控件的标签与错误属性关联**：对 `UiInput`、`UiTextarea`、`UiSelect` 在传入 `label` 与字符串 `error`（如记录表单中的 `form-owner`、`form-due-date` 或组件单测挂载）时断言：可见 `<label>` 的 `for` 等于控件 `id`；控件 `aria-invalid` 为 `'true'`；`aria-describedby` 非空且指向的 `id` 元素存在并含相同错误文本（`.ui-field-error`）。清除 `error` 后 `aria-invalid` 移除（或为 falsy 不存在属性），`aria-describedby` 不再指向已删除的错误节点。此条只验共享控件，`RecordForm` 原生 `<select>` 与汇总横幅的缺口在 S-04 判定，不在此冒称通过。
- [x] **R-I2 保存中按钮防重复提交**：在 `/requirements` 点击 `req-new-btn` 打开抽屉并填入合法必填内容，通过 `page.route` 拦截需求保存接口延迟 1500 ms 后返回 200 成功响应。点击 `req-save-btn`（保存提交按钮）后立刻测量：按钮 `disabled === true` 且文本去除首尾空白后为「保存中…」；在 1 秒时再次用脚本 `.click()` 或指针点击该按钮，拦截的保存请求总数仍为 1（未发出第二次保存请求）。返回成功后按钮禁用解除（若抽屉按成功流程已关闭，记录抽屉关闭事实并确认未重复发请求）。
- [x] **R-I5 首页记录抽屉阅读/编辑双态**：在独立测试库打开首页已有工作项、风险点、事项（点击首页条目或 `/?rec=<kind>:<id>`）：`section.record-base` 为 `data-mode="read"`，内部无 `.ProseMirror`、`.rich-tools`、`[data-ai-field]`、`b.req`、`input`、`select`，正文富文本与状态徽章可见；模块/阶段容器 `.record-category` 与点击「编辑」后编辑态的 `x`/`y`/`width` 偏差 ≤2 px。点击 `[data-read-field="detail"]` 进入编辑态并聚焦 `#tk-detail`（`.ProseMirror`），点击链接不进入编辑；点 `[data-ws-edit]` 进编辑改值后点 `[data-form-cancel]`（`form-cancel-btn`），草稿还原为原值、回到 `data-mode="read"`、`isDirty` 为 false 且焦点回到 `[data-ws-edit]`。底栏按钮顺序在已有记录阅读态为「删除 → 关闭 → 编辑」、编辑态为「删除 → 取消 → 保存」，删除在最左、保存按钮为最右 `[data-testid="form-save-btn"]`；点删除弹出 `v1-delete-dialog`，取消后记录仍在，点 `v1-delete-confirm` 才真正删除。新建按钮（`#kw-add` 等）与看板新建抽屉默认 `data-mode="edit"`。自动化：`v1RecordReadMode.spec.ts` 与 `test_v1_record_read_mode.py` 全过。
  - 本次实测结果：通过（`scripts/build_web.py build` 含 `vue-tsc` 与 52 文件 409 条 Vitest 全过并发布 `app/static/dist`；独立临时库实测 `test_v1_record_read_mode.py` 5 条及 `test_v1_home_restoration.py`、`test_markdown_fields.py` 共 19 条、`test_g03_close_contract.py`、`test_g04_forms.py`、`test_g08_drawers.py` 共 18 条 E2E 全过，实测 `.record-category` 两态位置差 0.2 px；本机 18765 浅/深色阅读→编辑→取消→关闭实测全程 0 写请求）。
- [x] **R-I3 `UiSyncStatus` 当前结构与可访问属性**：在 `/dev/components` 点击 `preview-sync-status` 触发预览（或在组件测试挂载 `UiSyncStatus`）：当 `text` 非空且 `busy=true` 时胶囊可见，显示 `.ui-sync-status-spinner` 旋转图标（`aria-hidden="true"`）而不显示成功勾；根节点为 `.ui-sync-status`，`role="status"`、`aria-live="polite"`、`aria-atomic="true"`；Teleport 到 `body`，`position: fixed`，水平中心对齐视口中心，`pointer-events` 计算为 `none`，不进 Tab 顺序；z-index 计算值小于测试环境横幅 z-index（1500），存在 `.global-test-banner` 时 `top` 为 `40px`、无横幅时为 `10px`；把 `text` 改为空字符串后胶囊消失（或开始退场）。本条**不**把「busy 5 秒后自动消失」写成正确基线（该行为列入 G-01 / S-01b 整改）。
- [x] **R-I4 `UiToast` 角色与手动关闭**：在测试页调用 `useToast().push` / `success` / `error`（或用单测挂载 `UiToast`）：`danger` 通知根节点 `role="alert"` 且带 `is-error` 类，非 `danger` 类型 `role="status"`；每条通知都有 `aria-label="关闭通知"` 的关闭按钮，点击后对应通知立即从 DOM 移除、其余通知不受影响。错误通知的自动消失时长问题在 S-01e 整改，本条只验角色与手动关闭。

## 5. P1/P2 整改专项

> 本节全部对应 `docs/ui/gaps-process.md`「已知实现差距与整改优先级」G-01～G-11 的整改目标规范。G-01～G-11 整改代码已合并；每项结果按本次合并后实际执行结果填写。没有执行的必须写「未执行」，不得预填「通过」，也不得在汇报中省略失败项。

### S-01（G-01，P1）状态反馈三态、慢请求持续 busy 与保存失败不报成功

整改验收结果：通过（2026-12-26 M10 合并后 HEAD 复测：S-01 E2E `test_g01_sync_feedback.py` 11 项与需求 UI/抽屉回归 12 项同批共 23 项全过，退出码 0；R1/R2 返修覆盖的 412 延迟/失败重载守卫、旧 Toast 目标隔离与真实重试计数一并验证。命令与日志见 `UI验收/G01-G11/summary/验收报告.md` 和 `summary/logs/b01_g01_req.log`，分项说明另见 `UI验收/G01-G11/G-01/验收记录.md`）。

前置：在测试库环境使用 Playwright `page.route` 拦截对应后端接口（如需求列表/保存接口），不改变服务端源码。通过状态胶囊（`#sync` 或 `.ui-sync-status`）与页面错误块共同观测。

- [x] **S-01a 保存失败不报成功（500 模拟）**：在 `/requirements` 点击 `req-new-btn` 打开抽屉，填写合法标题与必要字段，拦截保存请求返回 HTTP 500 与 JSON 错误信息 `{"detail":"模拟保存失败"}`。点击 `req-save-btn`（保存按钮，不是关闭按钮）。保存完成后断言：
  - 页面存在可见错误提示（`role="alert"` 或 `req-error`/`bannerError` 可见），文案含失败原因或「失败」字样；
  - **不出现**成功提示：无可见的成功勾 SVG（`.ui-sync-status-check` 不可见或不存在于显示中的胶囊内），胶囊文字不等于「已同步」「已保存」，不出现 `req-saved-notice` 成功播报；
  - 抽屉仍保持打开，标题和已填输入值与提交前完全一致；
  - 页面或抽屉内存在稳定可见、可 Tab 聚焦的重试入口（原位「重试」按钮，或保存主按钮重新可用且明确标识可重试），等待 10 秒后该重试入口和错误说明仍然可见、未自动消失。
- [x] **S-01b 慢请求持续 busy（不固定 5 秒消失）**：拦截列表加载或保存接口，延迟 8000 ms 再返回 200。触发请求后在第 1 秒、第 5.5 秒、第 7.5 秒分别断言：busy 状态提示仍可见（或区域持续 `aria-busy="true"`），加载旋转图标（`.ui-sync-status-spinner`）仍可见，成功勾未出现，按钮 busy 状态未提前解除。第 8 秒响应返回后，2 秒内 busy 状态消失，成功态（若有）与最终状态一致。
- [x] **S-01c 初始空闲与初始加载后不弹「已同步」**：首次打开 `/requirements`，从进入页面前开始观察直到初始列表加载完成（`loading` 结束、无 `bannerError`）后再等待 2 秒，期间不做任何保存、手动刷新或重试操作。唯一通过判据：全程未弹出文字含「已同步」的状态胶囊（`.ui-sync-status` 始终不可见或不存在），且未出现成功勾图标（`.ui-sync-status-check` 可见数量为 0）；初始加载只允许从 `busy` 状态静默结束并呈现列表。本判据唯一，不设「初始加载成功可弹一次」的确认例外。
- [x] **S-01d 保存重试闭环**：先让第一次保存请求返回 500，第二次（点击重试入口或重新点击保存按钮）返回 200 成功 JSON：断言第一次后输入保留且无成功提示；触发重试后进入 busy；第二次成功后错误提示清除、只在成功后出现成功反馈（或按流程关闭抽屉），网络请求计数正好为 2（无并发重复发送）。
- [x] **S-01e Toast 与首页局部错误通知**：触发一次 `toast.error('模拟失败')`（或在表单中触发走 `useToast` 的写失败）：`role="alert"` 的通知在 6 秒后仍可见（目标 `duration` 默认不自动消失），有关闭按钮且键盘可关闭；原位同时存在重试入口。首页触发错误 toast 时 `#toast.err` 的角色为 `role="alert"`（不是 `role="status"`），且不以 2.8 秒自动消失作为唯一错误反馈（页面内仍保留可重试入口）。

### S-02（G-02，P1）全材质极值、背景图与 Increase Contrast 对比度

整改验收结果：通过（2026-12-26 M10 合并后 HEAD 复测：`test_g02_contrast.py` 5 项 + `test_matte_ui.py` 4 项共 9 项全过，退出码 0；S-02a～S-02d 全部必测区域 count>0、fields 已输入值/占位符、IC 侧栏 A/B/C、IC 开启期间 Dialog 边框 D 与胶囊滚动穿过均实测通过；首页矩阵最小合成比值 5.07∶1。本次 JSON 见 `UI验收/G01-G11/summary/evidence/g02/` 与 `summary/logs/b02_g02_matte.log`）。

必须按 2.4 节计算合成后的实际比值。背景图覆盖纯色、「地球晨光」、「莓红渐变」以及一张测试用高对比自定义图片（在测试内用 canvas 生成 2×1 左黑 `#000000` 右白 `#FFFFFF` 或 50% 灰度棋盘 PNG 的 `data:` URL，转 Blob 后体积 <2 MB，通过背景设置界面上传，模拟最不利的极端明暗背景，不读取用户私人图片）。

- [x] **S-02a 材质不透明度与模糊极值矩阵**：在配置中心「区域不透明度与模糊度」对每类被测区域（至少测 `toolbar`、`stats`、`timeline`、`tasks`/`risks`/`agenda`、`fields`、`sidebar`、`topbar`、`menu`、`dialog`、`drawer`）分别设置不透明度 `{0, 25, 50, 100}%`（滑块范围 0–100 内的代表极值，外加默认档）与模糊 `{0, 48}px`（`fields` 默认无模糊也测 0）。组合维度：4 种 `data-theme`（jade、cranberry、jade-dark、cranberry-dark）× 上述背景选项（至少纯色、地球晨光、莓红渐变、黑白极端测试图各 1 组核心矩阵，其余背景在 P1 回归抽查）。用 localStorage `tm2.materials` 批量写入 + 同源 storage 事件同步方式加速矩阵遍历（每个组合重新加载页面确认样式真正应用，核对 `getComputedStyle` 中 `rgba` alpha 与设置值一致）。
  - 通过判据：每个区域标题、正文、辅助文字、按钮文字、输入框 placeholder/已输入值的最小合成对比度 ≥4.5∶1（大号文字 ≥3∶1 需先核实字号字重满足大号定义，默认按 4.5 更严格口径记录），焦点环与控件边界非文字对比度 ≥3∶1。输出 `min_ratio` 及最差组合的完整参数与截图。
  - 滚动测试：让正文长列表滚动到玻璃页头/菜单下方，文字穿过玻璃下方时正文的对比度仍达标（文字区有保底衬底或玻璃材质自身满足对比度），不出现滚动文字透出干扰。
- [x] **S-02b 浮层叠玻璃与状态胶囊极值**：在背景为黑白测试图、菜单不透明度设为 0% 与 72%、`menu` 模糊为 0 与 48 px 时，分别打开 `UiPopover`、下拉菜单、`UiSelect` 菜单、`UiToast` 与 `UiSyncStatus`（busy/success/error 三态），测量其文字在合成背景上的比值全部 ≥4.5∶1；状态胶囊在页面滚动、卡片滑到胶囊下方时依然可读。
- [x] **S-02c 自定义图片规格边界**：上传 >2 MB 的 JPG/PNG/WebP（代码生成 2.1 MB 假数据文件）被拒绝并给出可见大小提示；上传文本改后缀的伪图片（MIME 伪装但内容非图片）不显示破图（或提示无法读取），界面保留原背景且文字仍可读；合法的 2 MB 以内 PNG/JPG/WebP 可设置成功并写入 `tm2.homeBackground`，点击「移除自定义图片」恢复内置默认；切到「纯色」后原自定义图片数据保留（再切回图片设置可见），刷新后同源标签页同步。
- [x] **S-02d Increase Contrast（`prefers-contrast: more`）**：通过 `page.emulate_media(contrast="more")` 或 CDP `Emulation.setEmulatedMedia` features `{"name":"prefers-contrast","value":"more"}` 开启，覆盖 4 种主题与背景图（地球晨光、莓红渐变、黑白测试图）。对材质列表（`.ui-page-header-shell`、侧栏、菜单/Popover 面板、打开的弹窗面板、打开的抽屉面板，以及首页已开启对应材质的可见容器）按下列 A–E 分别独立断言，任一不通过即判 S-02d 失败，任何一项不得用另一项的结果豁免：
  - **A. 材质合成 alpha 必断言（独立）**：读取每个材质元素的计算 `background-color`（若为多层 rgba 背景或带伪元素玻璃层，解析并逐层合成材质层自身的背景不透明度），断言其 alpha **≥0.98**（实底 `--surface` 为 `1.0`）。此项只看背景不透明度数值，**不与对比度做「或」分支**，也不以「文字已经能读」放宽。
  - **B. 取消模糊必断言（独立）**：对 A 的同一批元素，断言 `getComputedStyle(el).backdropFilter === 'none'`（若样式使用 `-webkit-backdrop-filter` 且非空，其计算值也必须为 `'none'`）。不得用未定义的状态描述替代该严格相等断言。
  - **C. 文字对比度必断言（独立，在 A、B 测量后分别计算）**：按 2.4 节计算各页标题、正文、辅助信息、返回链接、输入框文字在最终背景上的合成对比度，断言普通文字与辅助文字均 **≥4.5∶1**（同时单独记录辅助文字是否达到 ≥7∶1 参考值）。文字对比度达标不能反向豁免 A 或 B 的失败。
  - **D. 非文字与焦点环对比度必断言（独立）**：断言焦点环、控件边界等非文字元素的合成对比度均 **≥3∶1**（焦点环宽度 ≥2 px）。同样不与 A、B 互替。
  - **E. 功能与还原断言**：Increase Contrast 开启期间，页面功能（打开抽屉、Tab 循环、Escape、表单提交校验提示、命令面板互斥）及与 Reduce Motion 组合开启时全部正常；关闭模拟（CDP `features: []` 或 `contrast: "no-preference"`）后界面恢复开启前的材质表现，且用户 `localStorage` 的 `tm2.materials` 原始字符串前后逐字相等（未被改写）。

### S-03（G-03，P1）浮层 `close` 事件时机与 dirty guard 拦截

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g03/、UI验收/G01-G11/summary/logs/b03_g03_g11.log；S 子项 3/3 全部实际执行通过，退出码 0）

结合 Vitest 组件测试（`web/src/components/ui/__tests__/` 中新增/更新测试挂载 `UiDialog` 与 `UiDrawer`）与浏览器 E2E：

- [x] **S-03a 父级拒绝关闭时不发 `close`**：以受控方式挂载 `:open="isOpen"`（初始 `true`）且不监听 `update:open` 更新 `isOpen`（模拟 dirty guard  veto），注册 `cancel`、`update:open`、`close` 事件计数器。分别点击关闭叉号、按 Escape（以及 `closeOnOverlay=true` 时的遮罩）：断言每次 `update:open` 收到 `false` 请求，`cancel` 按设计触发，**`close` 计数始终为 0**，`isOpen` 仍为 true，面板 DOM 仍可见，输入值未清空。
- [x] **S-03b 实际关闭后才发且仅一次 `close`**：父组件监听 `update:open` 将 `open` 响应式置 `false`（或直接改 `v-model:open`）。触发一次关闭：断言 `close` 事件累计恰好 1 次；在 `close` 回调执行瞬间或 `nextTick` 后断言父级 `open === false`、面板根节点不可见或已移除（若 `close` 定义在过渡完成后触发，则再断言遮罩 `opacity` 退场完成且面板不可交互）；`body` `overflow` 与 `#app` `inert` 已释放。紧接着快速连按 Escape 2 次或同时点叉号只产生 1 次关闭（不会发 2 次 `close`）。外部代码直接通过 `v-model` 把 `open` 从 `true` 改为 `false` 关闭时，也只发 1 次 `close`（或不发取消类请求但发一次关闭通知，按统一契约固定，不得重复）。
- [x] **S-03c 业务抽屉同样不提前通知**：在 `RecordDrawerShell`、需求抽屉、`BoardCreateDrawer` 上验证：未保存确认框选「继续编辑」或关闭确认框（取消放弃）后，抽屉保持打开，抽屉的关闭完成回调/父级 `close` 状态未被触发，草稿值不变；「保存并关闭」在保存请求 pending 期间抽屉不关闭，500 时不关闭。

### S-04（G-04，P1）表单错误关联、首错焦点与保存失败保留

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/G-04/验收记录.md、UI验收/G01-G11/summary/logs/b04_g04_g08.log；S 子项 4/4 全部实际执行通过，退出码 0）

- [x] **S-04a 记录表单（真实入口）**：从 `/board` 点击 `[data-testid="kanban-new-btn"]` 打开新建抽屉（或从卡片 `.card-open` 打开记录详情点击「编辑」）。清空必填标题（及触发阶段/日期校验），点击保存按钮（新建用其创建主按钮；编辑用 `form-save-btn`）。断言：
  - 抽屉未关闭，`document.activeElement` 是第一个按视觉/DOM 顺序的无效字段（标题 input 或其可聚焦输入元素），不是关闭按钮、不是页面 body、不是顶部错误横幅本身；
  - 该控件及所有无效控件 `getAttribute('aria-invalid') === 'true'`；
  - 每个 `aria-invalid="true"` 控件的 `aria-describedby` 非空，按空格拆出的每个 `id` 都能用 `document.getElementById(id)` 找到元素，且其中至少一个元素可见、包含具体非空错误文字（如「请填写标题」），而非只指向无关帮助文本；
  - 原生 `<select>`（如模块/阶段下拉，`#record-stage-select` 等）同样具备上述 `aria-invalid` 和 `aria-describedby`，错误 `<p>` 有唯一 `id`；
  - 首错字段不被遮挡：字段 `rect.top` 高于抽屉标题栏底缘、低于视口顶，字段 `rect.bottom` ≤ 固定底栏 `rect.top + 1`（或在抽屉滚动容器可视区内部完整可见，用 `elementFromPoint` 抽样字段中心与边缘命中该字段或其 label 包装内元素）。
- [x] **S-04b 需求抽屉字段级关联**：在 `/requirements` 点击 `req-new-btn`，不填标题与必填描述直接点击 `req-save-btn`：断言需求标题输入框、描述/富文本输入区对应可聚焦控件带 `aria-invalid="true"` 且 `aria-describedby` 指向各自可见错误文本元素（除全局 `#editError` 外存在字段级错误关联），焦点落在第一个无效字段输入控件上，输入其他字段后再提交错误状态逐项清除。新建关联子需求弹窗（`req-link-new-open`）提交空表单时，对应 `req-new-link-title` 等控件同样满足 `aria-invalid` + `aria-describedby`，而非只有合并文本 `childError`。
- [x] **S-04c `V1RecordEditor` 关联完整**：触发首页记录编辑器（如 `V1RecordEditor`）日期/阶段校验错误（如清空 `#tk-due` 或填冲突日期提交）：所有带 `aria-invalid="true"` 的控件（如 `#tk-plan-start`、`#tk-due`、`#tk-actual`、`#ag-date`、模块/阶段 select）的 `aria-describedby` 均指向对应可见 `.field-err` 元素 `id`，错误解除后 `aria-invalid` 与 `aria-describedby` 同步移除或更新。
- [x] **S-04d 保存失败草稿保护**：对已填多个字段（含 Markdown/富文本字段）的编辑抽屉注入保存 500：点击保存后所有输入值、富文本 HTML 文本、选中下拉值逐项与提交前一致，抽屉不关闭，不出现成功勾；按 Escape 或 `req-drawer-close` 时触发未保存确认而非直接丢弃这些输入。

### S-05（G-05，P1）Popover 键盘触发、Tab 顺序、焦点返回与遮挡

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g05/、UI验收/G01-G11/summary/logs/b05_g05_popover.log；S 子项 6/6 全部实际执行通过，退出码 0）

在真实使用 `UiPopover` 的位置（如 `/board` 视口 `1024×768` 下的「筛选」Popover）和 `/dev/components` 或组件测试中分别验证：

- [x] **S-05a 触发器 ARIA**：触发控件为 `<button>`（`tagName === 'BUTTON'` 或 role button 且原生可聚焦），`aria-controls` 指向的值等于浮层面板元素的 `id` 且非空，关闭时 `aria-expanded="false"`、打开后同步变为 `"true"`；浮层容器 `role="dialog"` 且无 `aria-modal="true"`，`document.body.style.overflow` 不因打开非模态 Popover 被锁为 `hidden`。
- [x] **S-05b Enter 打开与焦点移交**：用 Tab 将焦点停在触发按钮上，按 `Enter`：浮层可见，`aria-expanded="true"`，`document.activeElement` 位于浮层面板内部（为面板第一个可聚焦元素，或无可聚焦元素时为面板本身）。按 `Space` 再次切换时状态正确（从触发器聚焦时 Space 切换不触发页面滚动）。
- [x] **S-05c Tab / Shift+Tab 顺序与边界**：
  - 打开浮层后记录面板内 `getFocusable`（可见可聚焦控件）顺序列表。从第一项开始连续按 Tab 直到离开浮层：按下的前 `N-1` 步中，`activeElement` 依次严格等于浮层内第 2、第 3…第 `N` 个可聚焦元素（在 DOM 顺序数组中的索引逐一匹配，不跳到页头或中间无关按钮，也不因 Teleport 到 `body` 末尾而跳到页尾其他无关区域）。
  - 焦点在最后一个可聚焦项时按 Tab：浮层关闭，`activeElement` 等于预先在页面中算出的「触发器在文档 Tab 顺序中的下一个可聚焦元素」（在页面所有可见可聚焦元素列表中找到触发按钮的索引 `i`，比对索引 `i+1` 元素）。
  - 重新打开并聚焦第一项后按 Shift+Tab：焦点返回触发按钮本身；再次 Shift+Tab 焦点移到触发器在页面 Tab 顺序中的前一个元素。浮层内按 Tab 自然离开后检查浮层已关闭（focusout 离开即关）。
- [x] **S-05d Escape 与焦点返回精确目标**：从触发器 Enter 打开，在浮层第 2 个控件上按 Escape：浮层关闭，`aria-expanded` 变回 `false`，`document.activeElement === triggerButton`（严格等于触发按钮元素引用，不是外层 `<span>`、不是包装器内别的按钮）。在抽屉内部打开 Popover 后按一次 Escape：Popover 关闭、抽屉仍打开（Escape 不穿透）。
- [x] **S-05e 指针外部点击关闭且焦点不被抢回**：在看板「筛选」Popover（若面板外附近有输入框则直接用看板工具行，或在测试页将 Popover 放在两个输入框/按钮之间）执行三组指针测试：
  1. **点击外部可聚焦输入框**：打开 Popover 并把焦点移入面板内某个控件，用鼠标点击面板外部的输入框（如 `[data-testid="board-search"]`）：断言 Popover 关闭（`aria-expanded="false"`、面板不可见）；在点击后立即与 200 ms 后各测一次，`document.activeElement` 是**被点击的输入框**（`document.activeElement === clickedInput`），绝不等于触发按钮，也不等于 Popover 外层包装 `<span>`。
  2. **点击外部另一个按钮**：重新打开 Popover，鼠标点击面板外部另一个普通按钮（非 Popover 触发器）：断言 Popover 关闭，且 `document.activeElement !== triggerButton`（焦点在被点击按钮或浏览器默认焦点位置，不被组件主动拉回触发器）。
  3. **非聚焦空白处点击与再次触发**：重新打开 Popover，点击面板外部纯空白非交互区域：断言 Popover 关闭（若点击目标是 `body`，`activeElement` 为 `body` 或被点元素，但不得是触发按钮）；随后再次鼠标点击触发器按钮与键盘聚焦后按 Enter：Popover 均正常打开/切换（外部点击监听无残留、不吞下一次点击）。
- [x] **S-05f 抽屉/弹窗内 Popover 与下拉不被遮挡**：在 `z-drawer`（1100）抽屉内和 `z-dialog`（1200）弹窗内分别打开 `UiPopover`、`UiSelect` 下拉菜单或 `UiDropdownMenu`：取菜单内第一个可见菜单项中心的屏幕坐标 `(cx, cy)`，执行 `const hit = document.elementFromPoint(cx, cy)`，断言 `hit` 是该菜单项本身或是该菜单项的后代（即菜单浮在宿主面板之上，未被面板盖住）。菜单超出视口边缘时 `@floating-ui` flip/shift 生效，菜单框 `rect` 完全位于视口内（左右留边 ≥8 px 或按配置 shift padding）。

### S-06（G-06，P2）页面名称与返回标签统一

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g06/、UI验收/G01-G11/summary/logs/b06_g06_shell.log；S 子项 3/3 全部实际执行通过，退出码 0）

- [x] **S-06a 名称映射一致**：`/board`、`/requirements`、`/reports`、`/settings` 的 H1 分别为「工作看板」「需求管理」「周报中心」「配置中心」，各自 `.ui-back-link` 可见文本去除首尾空白后严格等于「返回」，文字前保留返回图标，`new URL(link.href).pathname === '/'`。首页 `/` 中 `.ui-back-link` 数量为 0。
- [x] **S-06b 组件不再硬编码歧义文案**：读取 `UiBackLink.vue` 源码或在 `/dev/components` 渲染传入不同目标属性的 `UiBackLink`：文案随目标名称配置生成（默认目标 `/` 为「返回」，其他目标格式「返回{目标名称}」），不存在写死单一「返回项目看板」字符串且无视 `to` 的情况。首页导航/品牌名称来源统一（侧栏 `/` 项、顶栏 `/` 项与首页规范名映射表一致，不再同时出现「首页看板」「总览」「项目看板」指代同一首页却与返回文案互不对应的混乱）。
- [x] **S-06c 返回行为是真实导航**：从 `/settings` 点击 `.ui-back-link`：浏览器路径变为 `/`，首页正常渲染，浏览器 `go_back()` 能回到 `/settings`（验证它是 `<a>` 链接历史行为而不是 JS 关图层）。404 页（访问不存在路由如 `/no-such-page`）返回入口文案为「返回」并对应 `/`。

### S-07（G-07，P2）200% 文字放大、横向重叠与焦点不被吸顶遮挡

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g07/、UI验收/G01-G11/summary/logs/b07_g07_reflow.log；S 子项 4/4 全部实际执行通过，退出码 0）

- [x] **S-07a 200% 文字放大不重叠**：在 `1440×900` 与 `800×600`（及 `390×844` 检查窄屏临界）下对四个独立页和打开的 Drawer/Dialog 执行文字放大模拟。因当前组件字号多为 `px`（不随根字号 rem 缩放），用页面内注入脚本把所有含直接文本节点的可见元素计算 `font-size` 乘 2（跳过 `svg`、`path`、`script`、`style`，保留元素布局由 CSS 自适应；同时另做一组浏览器页面缩放测试作交叉参考），运行示例：

  ```js
  // 页面内文字放大 2x 模拟（测试前保存引用以便移除 style 还原）
  window.__fontZoomBackup = [];
  for (const el of document.querySelectorAll('body *')) {
      if (el.closest('svg') || ['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(el.tagName)) continue;
      if (!Array.from(el.childNodes).some(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim())) continue;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      const px = parseFloat(cs.fontSize);
      if (!Number.isFinite(px)) continue;
      window.__fontZoomBackup.push([el, el.style.fontSize]);
      el.style.fontSize = (px * 2) + 'px';
  }
  ```

  注入后等待两帧渲染，测量互不包含（`!a.contains(b) && !b.contains(a)`）的可见叶子交互控件（`button`、`a`、`input`、`select`、`textarea`、`[role="button"]` 且自身不被内部子按钮包含）两两矩形的交集面积：交集宽高乘积必须为 0（或公共相邻边框亚像素重叠面积 ≤2 px² 且无文字覆盖）。断言：
  - 标题 H1 与返回按钮 `.ui-back-link` 矩形交集面积为 0；标题文字若截断（`scrollWidth > clientWidth + 1` 且祖先 `overflow` 为 `hidden`）判失败；
  - 每页至少一个主操作按钮、搜索/核心输入、返回链接可见且中心点 `elementFromPoint` 命中元素自身（未被其他浮层或按钮盖住）；
  - 非二维区域页面 `document.documentElement.scrollWidth <= window.innerWidth + 1`（看板列 `.kanban-board-scroll`、甘特 `#gantt-scroll`、标签 `nav` 等指定二维容器内部横向滚动不计入页面溢出）；
  - 固定底栏按钮（取消、主操作）两两不重叠、文字可读且右缘不超出面板右缘。恢复还原 `window.__fontZoomBackup` 后布局还原。
- [x] **S-07b 去 122 px 魔法数辅助核查**：静态搜索 `web/src/components/ui/ui.css`，确认 ≤800 px 下 `.ui-page-header-main` 不再依赖固定 `padding-right: 122px` 配合绝对定位返回链接作为防重叠手段（行为判据以 S-07a 无重叠为准，代码检查确认实现已改为自适应布局）。在 `1440 px` 宽放大文字后换行的 Header 下检查 `.ui-back-link` 仍为可点击 `<a>` 且不遮挡其他切换控件。
- [x] **S-07c 200% / 400% 页面缩放回流**：模拟 1280 px 物理宽在 200% 缩放下的 CSS 视口 `640×720` 与 400% 缩放下的 `320×720`：四个独立页除允许局部横向滚动的二维区域（时间轴、看板列、表格、标签 nav）外，`document.documentElement.scrollWidth <= 320 + 1`（320 视口下）或 `<= 640 + 1`（640 视口下），所有主操作仍可通过键盘到达。
- [x] **S-07d 焦点不被吸顶页头或底栏遮挡**：在四个二级独立页（未打开模态、页面分别滚动到中部与底部）使用 `page.keyboard.press('Tab')` 连续推进至少 60 个焦点步：跳过 `activeElement` 属于 `.ui-page-header-shell` 自身或 `.global-test-banner` 内部的元素，对其余每个可见非 body 焦点元素取 `rect = activeElement.getBoundingClientRect()`，断言 `rect.top >= headerBottom - 1`（`headerBottom` 为吸顶壳实测底缘，`.global-test-banner` 存在时与横幅底缘取较大者）且 `rect.bottom <= window.innerHeight + 1`。再单独在打开的抽屉/Dialog 内连续 Tab 30 步：跳过抽屉标题栏自身与固定底栏内元素，断言面板内每个被聚焦字段满足 `rect.top >= drawerHeaderBottom - 1` 且 `rect.bottom <= footerTop + 1`。每个采样点同时在焦点矩形内上边缘 `(rect.left + rect.width/2, rect.top + min(3, rect.height/2))` 调用 `document.elementFromPoint`，断言返回元素在 `activeElement` 内（或被 `activeElement` 包含，如 label 内 input 返回 label 时需改为在 input 可见文本/边框内侧无遮挡采样点核验，确保焦点控件未被其他浮层或吸顶玻璃壳盖住）。测试在测试环境横幅开启与关闭两种状态下各跑一次。

### S-08（G-08，P1）真实业务抽屉全契约验收（必须真实入口）

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g08/、UI验收/G01-G11/summary/logs/b04_g04_g08.log；S 子项 4/4 全部实际执行通过，退出码 0）

本专项严禁只在 `/dev/components` 打开示例抽屉交差。每条都在真实业务页面通过真实用户入口打开，截图命名标明业务入口、抽屉类型、视口与主题，且全程使用测试库。

- [x] **S-08a 看板卡片记录抽屉（`RecordDrawerShell` / `DrawerStack`）**：在 `/board` 点击第一张 `.kanban-card[data-card-key]` 内的 `.card-open`：
  - 抽屉可见，记录详情标题、字段内容与点击卡片一致；`role="dialog"` 或外层语义正确，栈顶 `aria-modal="true"`，背景 `#app` 或 `main` 背景交互被 `inert`/遮罩阻止；
  - DOM 顺序为左上关闭按钮（`.ui-close-btn` 或对应关闭按钮）在标题之前，底栏右侧主操作「编辑」；长内容下正文独立滚动、固定底栏不遮字段；
  - 点击「编辑」进入编辑模式后修改标题（不保存），点击关闭按钮：出现未保存/草稿保护提示（或按当前草稿保留流程处理，不得静默丢弃输入后无提示）；处理确认关闭后，焦点回到原 `data-card-key` 卡片的 `.card-open` 按钮；
  - 测试焦点回退链：通过筛选或删除模拟使原卡片从 DOM 消失后关闭抽屉，焦点落到规范回退元素（`kanban-new-btn` 或 `main`），而不是掉到 `<body>`。
- [x] **S-08b 看板新建抽屉（`BoardCreateDrawer`）**：在 `/board` 点击 `kanban-new-btn`：
  - 抽屉宽符合其档位（400/560/720 之一且与 `size` 对应，窄屏 ≤视口宽），左上关闭、底栏为「取消、创建」且主操作在最右；
  - 输入标题产生脏数据后，分别测试 (a) 左上关闭、(b) Escape、(c) 遮罩（若允许）：三者都进入未保存三选确认（原生 `<dialog>` 或等价 Alert，文案含继续编辑/放弃修改/保存并关闭语义），没有一次直接丢弃草稿；
  - 选「继续编辑」后抽屉仍开且输入值保留；选「保存并关闭」且 mock 保存接口 500 时抽屉不关闭、错误可见、输入保留；再触发保存 mock 200 后才关闭；
  - 抽屉和确认框打开时按 Mod+K 不叠开命令面板；按一次 Escape 只关闭当前最上层确认层。
- [x] **S-08c 需求抽屉（自绘 `<form id="edit">`）**：在 `/requirements` 点击 `req-new-btn` 打开新建抽屉：验证标题栏 `req-drawer-close` 为 `UiCloseButton`、位于标题左侧、尺寸 28×28 px。输入未提交内容后点 `req-drawer-close`：按未保存守卫弹确认或按既定草稿保护行为处理（断言不静默丢草稿；若当前产品定义为有修改时确认，则确认后放弃才关闭）；干净状态下点击 `req-drawer-close` 关闭抽屉，焦点返回 `req-new-btn`。
  - 打开已有需求详情/编辑，修改字段后点击 `req-save-btn`（保存提交）：断言它是 `type="submit"` 保存动作，点击触发保存请求而不是未保存直接退出；保存中按钮禁用显示「保存中…」，保存接口 mock 500 时抽屉保持打开且报错可见。
- [x] **S-08d 真实业务抽屉 axe 与焦点审计**：对上述三个真实入口抽屉（默认详情态 + 编辑/新建表单错误态）分别运行 `document`、`Header`（`.ui-page-header-shell`）和 `panel`（抽屉实际面板根节点）三范围 axe 扫描，按 2.3 节保存独立 JSON；panel 内 `label`、`aria-valid-attr-value`、`aria-allowed-attr` 违规为 0，浮层打开时 Escape 与 Tab 循环符合栈序。

### S-09（G-09，P2）共享组件脱离 v1 令牌别名

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g09/、UI验收/G01-G11/summary/logs/b08_g09_tokens.log；S 子项 2/2 全部实际执行通过，退出码 0）

- [x] **S-09a 静态引用检查**：检查 `web/src/components/ui/ui.css`（及共享 `components/ui/*.vue` 的样式块）中 `var(--theme-` 的出现次数为 0（所有玻璃、边框、阴影、模糊、尺寸、z-index 均引用 `tokens.css` / `themes.css` / `motion.css` 定义的正式令牌），不存在对 `--theme-z-sticky` 的引用；吸顶壳 `z-index` 使用 `--z-sticky` 或明确的正式层级令牌（计算值符合正式 z 层级设计，如 `500` 体系而非回退 `21`）。
- [x] **S-09b 无 v1 映射样式时渲染正确**：在浏览器 E2E 中拦截并置空 `styles/v1/theme.css` 对应的 CSS 响应（或移除该 `<style>`/`link` 节点后重新应用根主题属性，使用构建后 bundle 测试时用路由拦截 CSS 更可靠）或在组件单测中不加载 `v1/theme.css`，打开四页与 Drawer/Dialog/Popover：`.ui-page-header-shell` 背景色、`backdrop-filter`、边框色、阴影、z-index 与正常加载时一致（无色差），`.ui-back-link` 颜色/边框/背景正常（无黑色默认链接色或透明边框退化），不存在因未定义 CSS 变量导致的计算样式失效。同时确认 `--z-sticky` 在 `tokens.css` 中已定义且抽屉内 Popover 层级不被页头/面板盖压。

### S-10（G-10，P2）页面状态矩阵与首页图表辅助能力

整改验收结果：通过（2026-12-26 删除排期表与键盘提示文案后 Linux Chromium 复测；S-10g 已随排期表功能删除移除，现行 S 子项 7 项）

- [x] **S-10a 加载与空状态区分**：mock 接口延迟 1.5 秒返回空数组：加载期间看到骨架屏或 `aria-busy="true"` 容器且旧假数据不闪现；返回后进入「尚无数据」空态，有明确创建主按钮（如需求 `req-new-btn` 或空态内等价入口）并可键盘触发。再在有数据页面设置一个匹配不到任何记录的搜索词（如需求页 `#search` / `[data-testid="req-search"]` 输入 `zzz-不存在`）：显示「筛选无匹配」语义空态文案与「清除筛选」按钮（或清空搜索框即可恢复），点击后列表恢复。
- [x] **S-10b 部分失败分区隔离与重试**：在首页或工作区 mock 甘特/排期相关接口返回 500，其余指标、工作/风险列表接口返回正常 200 数据：断言成功分区完整渲染数据；甘特失败分区原位显示错误说明与「重试」按钮（`role="alert"` 或错误文字可读），甘特数据条**不显示为伪造的空计划或全 0 指标**，其他分区指标数值与全 200 基线完全一致（例如风险数不被错误清零）。点击该失败分区的「重试」按钮后第二次请求返回 200：只重新发起失败分区的请求（用 route 计数断言其他分区接口未被重新请求），成功后错误提示消失、甘特条正常渲染。
- [x] **S-10c 离线状态与恢复**：页面已加载数据后执行 `context.set_offline(True)` 并触发刷新/重新加载操作：出现可见的持续离线提示（`role="status"` 或 `role="alert"` 文本说明离线状态），等待 8 秒后提示仍存在（不是 5 秒即逝的 toast），已加载的关键信息或明确离线占位仍清晰；尝试触发服务器写操作时不会提示「已保存成功」，未提交草稿仍在。执行 `context.set_offline(False)` 后点击「重新连接/刷新/重试」入口，数据恢复刷新且离线提示消失。
- [x] **S-10d 无权限（401/403）**：mock 核心数据接口分别返回 403 与 401：页面显示可读的无权限/登录失效说明（非白屏、非无限旋转 spinner），不出现自动连续重发（统计 5 秒内该接口自动请求次数 ≤2 次，不含手动点击重试）；存在可键盘访问的安全去向链接（返回首页或登录入口）且聚焦可见。
- [x] **S-10e 过期与保存冲突（409 / rev 冲突）**：在编辑抽屉中修改标题，拦截保存接口返回 HTTP 409 或业务版本冲突响应：冲突处理界面（如 `ConflictDialog`）出现，用户当前输入的标题**不被重置**、不被服务端旧值静默覆盖；关闭冲突界面后仍可选择保留本地修改或查看新版本（按冲突框提供按钮逐项验证）；普通冲突不被当作保存成功显示「已保存」。
- [x] **S-10f 甘特键盘操作与可聚焦条目**：打开首页 `#gantt-actions`（点击 `#gantt-toggle`）：`#gantt-toggle` 的 `aria-expanded` 同步切换，面板内不存在键盘操作说明文案（`[data-testid="gantt-keyboard-help"]` 数量为 0），且不存在 `#gantt-table-toggle` 排期表入口。聚焦 `#gantt-scroll` 后用键盘方向键或缩放键执行平移/缩放，`scrollLeft` 或缩放百分比发生对应变化。每个可见阶段条（或里程碑）通过 Tab 可聚焦（原生 button 或 `tabindex="0"` + 键盘事件），其可访问名称（`aria-label` 或 `aria-labelledby`）包含阶段/模块名和日期信息，聚焦后按 `Enter` 打开对应详情（或等价详情动作），`Escape` 能关闭当前打开的提示框/特性面板且焦点不被固定左栏遮住。
- [x] **S-10h 缩放中心日期锚定**：将 `#gantt-scroll` 横向滚到中间位置，记录缩放前视口中心对应的日期（由中心点处 `.axis-m` 刻度元素的 `left`/`width` 插值计算，精度到月内天数）。点击 `#zoom-in` 放大一次：用同样方法计算缩放后视口中心日期，两次中心日期差值的绝对天数 ≤ 缩放前月宽对应天数的 5%（或 ±2 天内，取更严格合理值）；点击 `#zoom-reset` 恢复 `100%` 且中心日期偏差仍 ≤±2 天。同时核对正文字号与左栏宽度在缩放前后不变。

### S-11（G-11，P1）模态叠放白名单强制与层级一致性

整改验收结果：通过（2026-12-26 M10 合并后 Linux Chromium 临时测试库实测：UI验收/G01-G11/summary/evidence/g11/、UI验收/G01-G11/summary/logs/b03_g03_g11.log；S 子项 2/2 全部实际执行通过，退出码 0）

- [x] **S-11a 默认禁止非白名单模态叠开**：在已有一个普通 `UiDialog`（`role="dialog"`、`aria-modal="true"` 可见）打开时，通过页面按钮或业务路径尝试再打开另一个普通 `UiDialog` / `UiDrawer`（非白名单组合）：第二个普通模态不叠开（打开请求被拒绝、排队到当前模态关闭后或直接拦截并给提示），DOM 中可见且非 `inert` 的 `[aria-modal="true"]` 与 `dialog[open]` 模态总数保持为 1（抽屉栈同栈下钻场景按 `DrawerStack` 规则检查，非模态 Popover/Select 菜单不计入）。
- [x] **S-11b 白名单组合受控且 Escape 逐层关闭**：
  - 抽屉（记录抽屉/需求抽屉/看板新建抽屉）上触发未保存确认 Alert：DOM 中模态层数为 2，只有 Alert 顶层响应键盘；在 Alert 上按一次 Escape 只关 Alert，抽屉和草稿保留，焦点回到抽屉原触发控件（如 `req-drawer-close` 或取消按钮）；
  - 记录抽屉栈顶层打开删除确认（`DeletePreviewDialog`）或 `ConflictDialog`：栈深 ≤2 模态确认层，确认层内再触发 Escape 不会同时关掉下层抽屉；
  - 在任意两层允许组合下验证不存在第 3 层普通模态叠开（如删除确认内不能再弹另一个普通 Dialog 叠在顶层）。

## 6. 验收记录与报告模板

每次验收在报告（如 `UI验收/<批次>/验收报告.md` 或 PR 描述）顶部复制并填写下表。结果栏只能填五种状态词之一（`通过`、`失败`、`未执行`、`未验证`、`不适用`），原因写最后一列；未填写的行不属于有效验收结论，不算通过。

### 6.1 执行摘要

| 字段 | 填写内容 |
|---|---|
| 执行日期与时间 | YYYY-MM-DD HH:mm（本地时区） |
| 被测 Git 版本 / worktree | commit SHA（及是否含未提交改动说明） |
| 执行平台与浏览器 | OS 版本（如 Ubuntu xx / macOS xx）、Chromium 版本 |
| 测试数据库 | 临时库或测试库路径（必须非生产 `.runtime/db/board.sqlite3`）；E2E 自动临时库写明 `.runtime/e2e-state/...` |
| 执行命令与退出码 | 实际执行的完整命令列表及各自退出码（不写未执行的命令） |
| 常驻服务重启核对（若涉及代码上线） | 新进程 PID 与启动时间、旧启动时间对比、`/readyz` HTTP 状态码、验证页面 URL；纯测试库 E2E 或纯文档改动写明原因 |

### 6.2 结果汇总模板

下表已填入本次 M10 合并后实测结果（后续批次可复制表头按同一五种状态词口径替换为本批次数据；表中不再设 macOS 原生实机行）：

| 编号范围 | 层级 | 结果（仅填五种状态词之一） | 通过数 / 总数 | 证据文件路径（JSON、截图、日志） | 原因或差异说明（关联 G 编号） |
|---|---|---|---|---|---|
| R-A | 当前回归 | 通过 | 4 / 4 | UI验收/G01-G11/summary/logs/（15 批 b01～b15 E2E 日志）、UI验收/G01-G11/summary/logs/typecheck.log、UI验收/G01-G11/summary/logs/vitest.log、UI验收/G01-G11/summary/logs/boundaries-final.log、UI验收/G01-G11/summary/evidence/r-supplement.json | M10 合并后实测通过 |
| R-B | 当前回归 | 通过 | 6 / 6 | UI验收/G01-G11/summary/evidence/shell-audit/audit.json、UI验收/G01-G11/summary/evidence/r-supplement.json、UI验收/G01-G11/summary/logs/b06_g06_shell.log、UI验收/G01-G11/summary/logs/b01_g01_req.log | M10 实测通过；按 UI标准 已登记例外判定：看板/需求/周报间距 16px（实测 16px），配置页桌面间距 22px（实测 22px） |
| R-C | 当前回归 | 通过 | 4 / 4 | UI验收/G01-G11/summary/evidence/shell-audit/audit.json、UI验收/G01-G11/summary/evidence/r-supplement.json、UI验收/G01-G11/summary/logs/b06_g06_shell.log、UI验收/G01-G11/summary/logs/b01_g01_req.log | M10 合并后实测通过 |
| R-D | 当前回归 | 通过 | 5 / 5 | UI验收/G01-G11/summary/evidence/shell-audit/audit.json、UI验收/G01-G11/summary/logs/b06_g06_shell.log | M10 合并后实测通过 |
| R-E | 当前回归 | 通过 | 3 / 3 | UI验收/G01-G11/summary/evidence/shell-audit/audit.json、UI验收/G01-G11/summary/evidence/r-micro-extra.json | M10 合并后实测通过 |
| R-F | 当前回归 | 通过 | 5 / 5 | UI验收/G01-G11/summary/evidence/shell-audit/audit.json、UI验收/G01-G11/summary/evidence/r-supplement.json、UI验收/G01-G11/summary/evidence/r-micro-extra.json、UI验收/G01-G11/summary/logs/b06_g06_shell.log、UI验收/G01-G11/summary/logs/b03_g03_g11.log | M10 合并后实测通过 |
| R-G | 当前回归 | 通过 | 4 / 4 | UI验收/G01-G11/summary/evidence/shell-audit/accessibility.json、UI验收/G01-G11/summary/evidence/shell-audit/audit.json、UI验收/G01-G11/summary/evidence/r-supplement.json | M10 合并后实测通过 |
| R-H | 当前回归 | 通过 | 4 / 4 | UI验收/G01-G11/summary/evidence/r-supplement.json、UI验收/G01-G11/summary/logs/b09_g10_states.log、UI验收/G01-G11/summary/logs/b10_home_restoration.log | M10 合并后实测通过 |
| R-I | 当前回归（表单与状态反馈） | 通过 | 4 / 4 | UI验收/G01-G11/summary/logs/r_i1_vitest.log、UI验收/G01-G11/summary/evidence/r-supplement.json、UI验收/G01-G11/summary/logs/b01_g01_req.log | M10 合并后实测通过 |
| S-01 | P1 专项（G-01） | 通过 | 5 / 5 | UI验收/G01-G11/summary/logs/b01_g01_req.log、UI验收/G01-G11/G-01/验收记录.md | M10 合并后实测全部子项通过，无失败差异 |
| S-02 | P1 专项（G-02） | 通过 | 4 / 4 | UI验收/G01-G11/summary/evidence/g02/、UI验收/G01-G11/summary/logs/b02_g02_matte.log | M10 合并后实测全部子项通过，无失败差异 |
| S-03 | P1 专项（G-03） | 通过 | 3 / 3 | UI验收/G01-G11/summary/evidence/g03/、UI验收/G01-G11/summary/logs/b03_g03_g11.log | M10 合并后实测全部子项通过，无失败差异 |
| S-04 | P1 专项（G-04） | 通过 | 4 / 4 | UI验收/G01-G11/summary/logs/b04_g04_g08.log、UI验收/G01-G11/G-04/验收记录.md | M10 合并后实测全部子项通过，无失败差异 |
| S-05 | P1 专项（G-05） | 通过 | 6 / 6 | UI验收/G01-G11/summary/evidence/g05/、UI验收/G01-G11/summary/logs/b05_g05_popover.log | M10 合并后实测全部子项通过，无失败差异 |
| S-06 | P2 专项（G-06） | 通过 | 3 / 3 | UI验收/G01-G11/summary/evidence/g06/、UI验收/G01-G11/summary/logs/b06_g06_shell.log | M10 合并后实测全部子项通过，无失败差异 |
| S-07 | P2 专项（G-07） | 通过 | 4 / 4 | UI验收/G01-G11/summary/evidence/g07/、UI验收/G01-G11/summary/logs/b07_g07_reflow.log | M10 合并后实测全部子项通过，无失败差异 |
| S-08 | P1 专项（G-08） | 通过 | 4 / 4 | UI验收/G01-G11/summary/evidence/g08/（20 份 axe JSON 全 0）、UI验收/G01-G11/summary/logs/b04_g04_g08.log | M10 合并后实测全部子项通过，无失败差异 |
| S-09 | P2 专项（G-09） | 通过 | 2 / 2 | UI验收/G01-G11/summary/evidence/g09/、UI验收/G01-G11/summary/logs/b08_g09_tokens.log | M10 合并后实测全部子项通过，无失败差异 |
| S-10 | P2 专项（G-10） | 通过 | 8 / 8 | UI验收/G01-G11/summary/logs/b09_g10_states.log | M10 合并后实测全部子项通过，无失败差异 |
| S-11 | P1 专项（G-11） | 通过 | 2 / 2 | UI验收/G01-G11/summary/evidence/g11/、UI验收/G01-G11/summary/logs/b03_g03_g11.log | M10 合并后实测全部子项通过，无失败差异 |

### 6.3 单项证据明细模板（失败与关键场景必填）

每条需证据的检查按下列字段记录（对比度附最差比值，axe 附三范围分开的统计）：

```text
编号：R-D4 / S-01a / ...
结果：通过 | 失败 | 未执行 | 未验证 | 不适用（五选一，只填一个词）
原因/差异说明：通过可简述证据；失败写期望与实际值及 G 编号；未执行/未验证/不适用写具体原因
路由与入口：如 /board → 点击 kanban-new-btn → BoardCreateDrawer（非 /dev/components 示例）
视口与外观：1440×900，data-theme=jade（系统 light），测试环境横幅：有/无
材质/背景参数：如 tasks opacity=0%, blur=0；背景=自定义黑白测试图（或默认）
测量值：
  - 检查点 1：期望值 …；实测值 …（断言脚本或 DOM 测量 JSON 路径）
  - 合成对比度（如适用）：前景 #… / 背景 #… = x.xx:1（阈值 4.5:1），矩阵最小值 x.xx:1 出现于 …
axe 结果（如适用）：
  - document（无模态 / 有模态）：critical+serious = N，明细见 axe-document-*.json
  - header（.ui-page-header-shell）：critical+serious = N，明细见 axe-header-*.json
  - panel（.ui-drawer-panel 等具体选择器）：critical+serious = N，明细见 axe-panel-*.json
截图路径：仅测试库示例数据截图（相对路径）
```
