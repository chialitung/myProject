# 会议记录确定性 Bug 修复与审稿评测清理报告（普通 `meeting-16`）

- 日期：2027-01-01
- 任务：修 `_topics` 异常吞噬、护栏误保留逻辑、立场词表、问题条正则；砍掉实测不改最终结果的审稿调用，先省时间再测分。
- 前置状态核对：`meeting-15`（方向 A）已在本次任务前上线，个人模型自审轮、`_personal_review_pass`、`_is_suspect_personal` 与审稿 `presence_penalty=0.5` 特判已从生产删除。本次在 `meeting-15` 之上补齐剩余确定性修复、清理评测脚本里的坏快照与死审稿调用，并将普通总结升级为 **`meeting-16`**；高级总结保持 **`meeting-flash-5`**（共享的个人后过滤同步受益，已验证对高级存档输出 0 误删）。

## 一、四个确定性 Bug 的处置明细

### 1. `_topics` 异常吞噬
- **生产代码**：当前 `app/modules/meetings/insights.py` 已无 `_personal_review_pass`、无 `_topics` 引用，AST 扫描确认整个模块没有任何 `except Exception` / `except BaseException` 处理器，不存在静默回退全保留的路径。新增单元测试锁定这一约束。
- **评测脚本残留（本次修掉）**：`.runtime/review_pair_20270101/harness.py` 原先仍加载冻结的 `meeting-13` 快照 `.runtime/mp14/base_code/insights.py`（该快照非空 `keep` 必触发 `_topics` `NameError` 被 `except Exception` 吞掉），且 `run_review_arm` 对已不存在于 `meeting-15` 的 `insights._personal_review_pass` / `_is_suspect_personal` 的直接调用已失效。本次：
  - 从 `harness.py` 移除坏快照模块加载，删除死审稿追踪代码；`run_review_arm` 显式抛出 `NotImplementedError`，引导直接走首轮 + 确定性后处理计分。
  - 冻结快照文件本身不改写（保留历史审计 SHA-256 `e1bf20a9…` 的可追溯性）。

### 2. 护栏误保留逻辑
- **旧模型审稿护栏误保留**：随 `meeting-15` 移除个人审稿轮已根除——模型不再做删除提案，也就不存在“护栏把模型判删的坏条目拦回”。
- **确定性后过滤自身的误保留补强（`insights.py` `filter_personal_stance`）**：
  - 伪态度清理 `_NON_STANCE_ATTITUDE_PHRASE` 从 `无异议|无意见|没有异议|没有意见|无反对意见|无不同意见|未提出异议` 扩充至再含 `没有反对意见|未表示异议|无任何异议|不持异议`。
  - 原话态度保护词 `_EXPLICIT_ATTITUDE_SRC` 补入 `无所谓`；仍坚持“仅当引用原话均不含任何明确态度词时才删伪态度”，因此原话真说“我没意见/我不反对/我无所谓”的条目不会被误删。

### 3. 立场词表 `_STANCE_MARKERS` 双向缺陷
- 修复前（`meeting-15` 中 `_STANCE_MARKERS` 仅被 `_is_pure_fact_claim` 用于判断纯事实观点）：
  - 单字 `我` 命中 `我们的库存…`，`吧`/`呢` 命中客观陈述/疑问语气词 → 纯事实被豁免过滤。
  - 缺 `必须`、`没必要`、`不同意`、`不行`、`保留意见`、`不现实` 及裸 `应`、裸 `要` → 含 `已经` 的原话里，真观点 `夜班司机应改为两班倒`、`三天搭完所有展台不现实` 反被 `_is_pure_fact_claim` 判成纯事实观点而删掉（已用前后对照复现）。
- 修复后词表：
  - `我` 改为 `我(?!们)`，去掉 `吧|呢`。
  - 补入 `必须|没必要|不同意|不行|保留意见|不现实|坚持|认可|接受|同意|满意|拒绝`。
  - 带否定边界补入裸 `应`（`(?<![供响适对])应(?![用])`，排除供应/响应/适应/对应/应用）与裸 `要`（`(?<![主需重])要(?![求要是么])`，排除主要/需要/重要/要求/要是/要么）。

### 4. 问题条正则（生产与评测统一同源）
- 生产 `_META_NON_ATTITUDE` 扩充为：
  `未表达|没有表达|未明确表态|没有明确表态|没有明确态度|未表态|没有表态|无明显态度|无明确态度|未表明态度|未作表态|未发表(?:态度|意见)|态度未明`。
- `filter_personal_stance` 将该元说明过滤从仅 `态度` 栏扩展到全部个人四栏 `PERSONAL`。
- 评测端问题条检测（`.runtime/speaker_opt/score_personal.py` 的 `is_hard_problem` 与 `.runtime/review_pair_20270101/harness.py` 的同名函数）不再各自硬编码精确子串 `"未表达支持或反对态度"`，而是直接引用生产 `insights._META_NON_ATTITUDE`（同一正则源，避免再次漂移）；同时新增可选 `sources` 参数：对原话无态度词却写“无异议”类伪态度报 `invented_non_attitude`，原话有“我没意见”则不报。`score_items` 与 `eval_arm` 均已传入真实来源原话。
- **实证**：取 `meeting-14` 存档 `trackA/ps06_norev.json` 中残留的同一条坏输出 `对卖品部爆米花桶补货情况无异议`，原存档记录 `problems=0`；用修复后同一批评测函数复算为 `problems=1`（`invented_non_attitude`）。而在 `meeting-16` 生产链路里该条目已被后过滤提前删除，不会进入最终输出。

## 二、审稿调用的砍与留（基于实测，不按猜测砍）

1. **个人模型自审审稿轮：保持 0 次调用（已砍）**
   - 234 次配对实测中审稿后输出与不审稿 234/234 完全相同，4B 审稿 94.87% 全选序号，属于纯浪费时延且带误删尾部风险的调用；`meeting-15` 已彻底移除，`meeting-16` 继续为 **0 次**（30 场实跑全为 0）。
2. **评测脚本里的审稿执行：已砍掉并封死**
   - `harness.py` 不再加载/执行任何审稿轮，测后过滤分数无需再为每个说话人多发审稿模型请求（原先每场多花约 1.89s 个人审稿耗时与 3 次左右模型调用在评测端同样归零）。
3. **五栏跨段纪要模型复核（`REVIEW` / `FLASH_REVIEW`）：实测有效，未误砍**
   - 对 `.runtime/allopt` 存档模型原始响应做精确离线回放（同一批首轮响应分别跑“有跨段复核”与“无跨段复核”走完整 `reconcile`/`check`）：
     - 覆盖普通档 84 场（`r4_m9`、`r4_m11`、`blind_m9_base`、`blind_m10_new`、`fin_r3_m11`、`b3_m11`、`b3_m9`）与高级档 36 场（`b3_mf3`、`b3_mf4`、`blind_mf3_new`），共 **120 场**。
     - 其中 **40 场**实际触发了单上下文跨段复核；这 40 场里有 **27 场（67.5%）最终纪要条目发生实质变化**。
   - 变化示例：补入跨段决议 `雨衣帽子颜色定为荧光绿`、`店面广播音量定为六十分贝`，合并跨段重复项，更新跨段补齐后的状态（如防晒衣数量已够数）。虽然它也会偶发带入一条待核查旧项（如个别补防晒衣旧行动），但净效果不是“审稿不改结果”。
   - 决策：**保留**跨段纪要复核（规则文档 §13.4 已明确区分它与已删除的个人自审轮）。成本透明：它在跨段长会（本次 `pl01`、`pl02`）各追加 **1 次**模型调用（全场总调用从 6 次变 7 次）；短会 `parts==1` 时不触发（本次 `ps01–ps08` 复核调用均为 0）。

## 三、改前改后测分与实测结果

### 3.1 离线确定性对照（不改首轮、零模型调用）

| 验证集 | 口径 | 结果 |
|---|---|---|
| 77 组真实存档首轮候选（A 10 + B 40 + C 27） | `meeting-15` 与 `meeting-16` 后处理最终条目逐项对比 | **0 差异**（两组各组条目集合完全一致） |
| 上述 77 组过新后处理 + 新问题条正则 | frozen 50 组严格命中 | **200/230**（折合场均 40/46） |
| 同上 | frozen 50 组含跨栏覆盖 | **225/230**（折合场均 45/46） |
| 同上 | trap 27 组严格 / 覆盖 | **90/108 / 96/108**（与首轮基线一致，后过滤未误删金标） |
| 同上 | avoid 违规 / 新正则问题条 | **0 / 0** |
| 77 组（含 C 组首轮漏入陷阱） | 陷阱存活 | 27 例存活（陷阱是首轮语义抽取残留，非后过滤误放；未靠激进正则强删以免误伤金标） |
| 高级存档 `flash_new` 73 条 | 新共享 `filter_personal_stance` 过滤 | **0 条被删**（高级原分数不受影响） |
| AST 源码片段比对（vs `meeting-13/14` 快照） | `MINUTE_PROMPT`、`PERSON_NORMAL_PROMPT`、`FLASH_*`、`plan`、`validate`、`schema_for`、`_merge_personal` | **全部逐字节一致**（首轮提示词与分批零改动） |

### 3.2 本地 4B 真实端到端实测（`analyze(multi_pass=True)`，0 费用）

- 样本：冻结 10 场说话人金标集（`personal_bench_frozen.json`，46 金标/轮）。前两轮（r1/r2）共 20 场记录全契约指标，另跑第 3 轮 10 场复核分数稳定性，合计 **30 场**。
- 所有运行均校验：`version == "meeting-16"`、无任何个人审稿 prompt 调用。

| 指标 | `meeting-14`（带个人审稿轮存档） | `meeting-15`（上轮实测 r1/r2） | **`meeting-16`（本次实测）** |
|---|---:|---:|---:|
| 个人模型审稿调用 | 有（场均约 3 次） | 0 | **0**（30/30 场） |
| 场均模型调用总数（10 场每轮） | 7.6（合计 76） | 4.6（合计 46/轮） | **4.6**（46/轮；跨段复核只在 `pl01`/`pl02` 各触发 1 次） |
| 严格栏位金标命中（每轮 /46） | 40 | 39 / 39 | **40 / 40 / 40**（三轮均 40/46） |
| 含跨栏内容覆盖（每轮 /46） | 45 | 45 / 45 | **45 / 45 / 45**（三轮均 45/46） |
| 假态度“无异议”条数 | 常驻 1 类（旧正则不报） | 0 | **0** |
| 问题条（按本次修复后正则+原话复核） | 旧正则报 0（实际漏检） | 旧正则报 0 | **0（用修复后更严正则仍为 0）** |
| avoid 违规 | 0 | 0 | **0** |
| 进度一致性（分母不变、末次 `(total,total)`） | — | 20/20 | **20/20**（r1/r2 全满足） |
| 输出截断 / 看门狗触发（r1/r2 20 场） | 0 / 0 | 0 / 0 | **0 / 0** |
| 全链路场均耗时（本机当时环境） | 15.66s | 13.97s | 23.23s（r1）/ 23.36s（r2）/ 23.73s（r3）* |

\* **耗时口径诚实说明**：本次 r1–r3 场均墙钟时间高于 `meeting-15` 当时的 13.97s，但**不是算法或调用量回退**：
- 对照样本 `ps03` 在 `meeting-15` 与 `meeting-16` 两轮 prompt 完全相同，输入/输出 token 数逐项相同（`in_tok=3548`、`out_tok=405`、均为 4 次调用），单场均值却由 8.66s 变为 14.1s；三轮之间同样稳定复现该差值。
- 同期实测 GPU SM 频率为 **1065 MHz**（该卡上限 2100 MHz，性能状态未拉满），CPU 调速器为 `powersave`，导致每 token 解码速率下降。算法侧模型调用数与 token 量相对 `meeting-15` 未增加（`meeting-16` 三轮 `in_tok` 54,384/轮 对比 `meeting-15` 55,030/轮还略低 646 token），个人审稿轮保持 0 次调用。相对仍跑个人审稿的 `meeting-14`，场均模型调用仍少 **39.5%**（4.6 vs 7.6）。

## 四、测试、留档与上线验收

- **定向单元/集成测试**：全部 `test_meeting_*.py`、`test_minute*.py`、`test_material_history.py` 共 **141 项通过**（含本次新增的立场词表边界、扩充元说明/伪态度正反例、无审稿死代码与无 `except Exception` 吞噬的 AST 守护测试）。
- **浏览器 e2e**：`tests/e2e/test_meeting_insights.py`（loopback mock，隔离测试库）**3 项通过**，普通生成全程仅首轮个人 + 纪要模型调用。
- **依赖边界检查**：`scripts/check_boundaries.py` 通过。
- **全量非 e2e `scripts/test.sh` 说明**：1040 项通过、4 项失败，均与本次会议改动无关（2 项为既有 `verify_release.GROUPS` 清单缺 23 个历史模块文件及并行新增 `strain.py` 的反向清单检查；1 项为 `test_facts_perf_1500_modules` 高负载下 median 108.24ms 略超 100ms 阈值；1 项为 `test_xss_browser.py` 硬编码 `due_date=2026-12-20` 早于当前系统日期 2027-01-01 导致看板默认视图 0 卡片）。因 `set -e` 在该步中止，`check_boundaries.py` 与定向 e2e 已单独补跑并通过。
- **并行会话说明**：测试与运行期间有另一并行会话在改 `strain.py` 并执行 `build_web.py` / 重启服务，本次未改动其任何文件（`app/api/meetings.py`、`strain.py`、`web/` 的改动均属于对方）。
- **历史留档**：
  - `app/modules/ai/material_history.py` `CHANGES["meeting-16"]` 已登记完整改动、依据、数据与回退风险。
  - 实测库 `.runtime/live-material-eval/material-history.sqlite3` 新增运行 **`meeting-native16-20270101-personal-m16`**（`status=succeeded`、`version=meeting-16`、`cost_yuan=0`），已用官方 `python -m evals.material_history --run ... --review ... --action ...` 追加复核与优化动作并验证 `summary`/`usage`/`review`/`action` 四类记录齐全。
  - 业务规则同步：`docs/业务规则/meetings.md` §13.4 已更新至 `meeting-16` 词表/过滤规则与跨段纪要复核保留依据。
  - 原始实测存档：`.runtime/m16_bench/`（`live_summary.json`、`round3_summary.json`、逐场 `r*_*.json`、`test_full.log`）。
- **常驻服务重启与就绪核验（最后一步）**：完成代码、测试与文档后执行 `systemctl --user restart tm-board2.service`。
  - 服务 `active (running)`（启动时间 2027-01-01 04:49:03 PST，晚于本次代码修改），新主进程 PID `20413`、新 worker PID `20598`（旧 worker `17864` 已替换）。
  - `GET /readyz` 返回 200（`ready: true`），`revision=57` 与重启前完全一致，`schema_version=8` 正常，未触碰生产库数据或表结构。
  - 只读接口 `GET /api/v2/meetings` 与 `GET /api/v2/meetings/91f50eeaf13a4b73912c704d9f745ddc/analysis` 正常返回，该会议分析状态仍为 `idle`（未触发任何重算或生成）。集成测试与浏览器 e2e 已验证新代码生成的普通总结结果为 `meeting-16`。
