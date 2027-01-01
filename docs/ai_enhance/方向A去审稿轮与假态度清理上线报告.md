# 方向 A：去掉零收益个人审稿轮 + 确定性假态度清理上线报告（普通 `meeting-15`）

- 日期：2027-01-01
- 用户指令：在《审稿配对复测与漏项审计报告》给出 A/B/C 三个方向后，明确选择 **方向 A**（去掉/关闭零收益个人审稿轮，保留首轮 6000 字分批与现有确定性后过滤；加确定性规则清理“无异议”类假态度；质量一分不掉并节省每轮开销）。
- 上线状态：普通总结版本升级为 **`meeting-15`** 并已重启常驻服务上线；高级总结保持 **`meeting-flash-5`** 不变。

## 一、落地改动明细

1. **彻底移除个人模型审稿轮**（`app/modules/meetings/insights.py`）
   - 删除 `analyze` 中调用 `_personal_review_pass` 的分支，以及已无调用方的 `PERSON_REVIEW_SCHEMA`、`PERSON_REVIEW_PROMPT`、`_is_suspect_personal`、`_personal_review_pass`。
   - 保留 `multi_pass=True` 下的 **6000 字说话人首轮分批**、`num_predict=-1` 原生无输出上限、`num_ctx` 自适应、四层流式看门狗、`PERSON_NORMAL_PROMPT`（一字未改）、`_merge_personal` 合并、`filter_personal_stance` 后过滤，以及五栏 2100 字分批、跨段纪要复核和全部既有纪要后处理。
2. **新增“无异议/无意见”类假态度的确定性清理**（`filter_personal_stance` 内新增 `_is_invented_non_attitude`）
   - 触发条件（同时满足才删）：① `category == "态度"`；② 候选文本含 `无异议/无意见/没有异议/没有意见/无反对意见/无不同意见/未提出异议`；③ 引用原话均不含任何明确态度表达词（`_EXPLICIT_ATTITUDE_SRC`：多字立场/态度词，如觉得、认为、主张、倾向、支持、反对、希望、满意、认可、同意、保留意见、没意见、无异议、不反对等，**不含单字“我”**）。
   - 典型命中：原话“卖品部的爆米花桶已经补货五百个了”被首轮硬写成 `态度：对卖品部爆米花桶补货情况无异议（明确表达）`——直接由后过滤删除，不再依赖模型审稿。
   - 防误伤保护：原话为“我没意见，就按这个方案办”“这个方案我不反对”等真态度表达时保留；“不满意”等非目标词不受影响。
3. **API 与进度契约清理对齐**（`app/api/meetings.py`）
   - 删除 `presence_penalty=0.5` 的审稿请求特判（所有调用统一使用 provider 默认 `presence_penalty=1.5`、`repeat_penalty=1.0`；`LlmRequest.presence_penalty` 可选字段与 provider 覆盖能力保留作向后兼容）。
   - 进度 `extra_steps` 不再按说话人数预留审稿步数：普通 `multi_pass` 仅在 `minute_part_count > 1` 时多 1 步（对应可选的单上下文跨段纪要复核），`analyze` 初始与全程 `progress` 使用统一分母 `total_steps`，并在成功返回前兜底补发一次 `progress(total_steps, total_steps)`，保证跨段复核被跳过时也能到 100%。
4. **版本与文档/留档**
   - `insights.VERSION = "meeting-15"`；`material_history.py` 新增 `CHANGES["meeting-15"]` 完整记录依据与数据；`docs/业务规则/meetings.md` §13.4 同步更新；历史库 `.runtime/live-material-eval/material-history.sqlite3` 新增记录 **`meeting-native15-20270101-personal-m15`**（`version=meeting-15`、`status=succeeded`、0 费用），已用官方 `python -m evals.material_history` CLI 验证读取正常。

## 二、改前改后效果对比

### 2.1 确定性与配对证据（证明“质量不掉”来自逻辑本身，而非单次手气）

| 验证项 | 方法 | 结果 |
|---|---|---|
| 后过滤精准度 | 在 **77 组真实存档首轮候选**（A 10 + B 40 + C 27）上分别跑旧后处理与新后处理 | 新旧差异**只出现在 5 组含假态度的 `ps06` 样本**，删除内容全部是那一条 `对卖品部爆米花桶补货情况无异议`；其他条目删除 0、新增 0、**金标丢失 0** |
| 真态度保护 | 合成反例：原话含“我没意见”“我不反对” | 对应 `无异议/无反对意见` 条目全部保留 |
| 五栏与首轮代码零改动 | AST 源码片段与 m13/m14 快照逐字节比对 | `MINUTE_PROMPT`、`PERSON_NORMAL_PROMPT`、`FLASH_*` 提示词、`plan`、`validate`、`schema_for`、`_merge_personal`、`_is_pure_fact_claim` **全部一致** |
| 审稿调用归零 | 20 场完整 `analyze(multi_pass=True)` 端到端实跑 | 审稿 prompt 调用 **0 次**，`keep_indices` Schema 不再出现 |

### 2.2 真实本地 4B 全链路端到端实测（10 场说话人金标集 × 独立 2 轮 = 20 场）

| 指标 | `meeting-14`（改前线上存档/实测） | **`meeting-15`（本次上线）** |
|---|---:|---:|
| 个人模型审稿调用 | 有（场均约 3 次审稿） | **0 次** |
| 场均模型调用总数（10 场均值） | 7.6 次（10 场合计 76 次） | **4.6 次**（两轮均 46 次，**-39.5%**） |
| 10 场输入 token 合计 | 68,502 | **55,030**（**-19.7%**） |
| 10 场输出 token 合计 | 6,428 | 6,067 / 6,067（-5.6%） |
| 完整 `analyze` 全链路场均耗时（含五栏与后处理） | 15.66 秒（总 156.6s） | **14.02 秒 / 13.92 秒（均值 13.97s，约 -10.8%）**；短会由 10–12s 降至约 8.4–8.7s |
| 严格栏位金标命中 | 40/46 | 39/46 / 39/46（差 1 项为首轮归类变化，见下方说明） |
| 含跨栏内容覆盖 | 45/46（97.8%） | **45/46（97.8%）/ 45/46（97.8%）——持平** |
| “无异议”假态度条数（人工口径） | 常驻 1 类（`ps06` 每轮出现） | **0** |
| 官方问题条 / avoid 违规 | 0 / 0（但漏检上述“无异议”） | **0 / 0** |
| 输出截断 / 看门狗触发 / 失败 | 0 / 0 / 0 | **0 / 0 / 0** |
| 进度一致性（末次 `part == total` 且分母全程不变） | 旧逻辑预留大量审稿步数 | **20/20 全部满足** |

**诚实说明 `39/46` 与 `40/46` 的 1 项差异**：`ps05` 金标 3（说话人1要求名额不被削减）在 `meeting-15` 两轮首轮里被首轮模型直接写成了 `态度：反对削减会员约课名额`（带“名额”关键词，所以覆盖命中，5/5 覆盖满分），而 `meeting-14` 存档首轮写的是 `要求：课程调整不得削减会员约课名额`。首轮 `PERSON_NORMAL_PROMPT` 与 `plan()` 逐字节未变，且 77 组同首轮配对已证明新后处理相比旧后处理**不会删任何金标**；上一轮 234 次配对也已证明审稿轮本身对最终条目影响为 0。因此这 1 项属于本地 4B 首轮固有的跨栏归类微差，不是去审稿导致的质量损失。含跨栏内容覆盖率两轮均为 **45/46（97.8%）**，问题条、假态度、avoid 均为 0。

## 三、测试与上线验收

- **官方 pytest**：
  - 定向单元/集成（`test_meeting_multipass.py` 等 8 个文件）：**68 项通过**；其中新增覆盖：去审稿后零 `（复核）` 调用、`无异议` 假态度剔除与“我没意见/我不反对”保留、跨段复核执行与跳过两种分支下 `progress` 分母一致且收尾 `(total, total)`、API `multi_pass` 初始 `total=3` 与 3 次模型调用全链路验证。
  - `test_material_history.py`（16 项）与 `test_meetings.py`（9 项）：**25 项通过**。
- **浏览器 e2e**：`tests/e2e/test_meeting_insights.py` **3 项通过**；真实 loopback mock 端到端确认普通生成全程仅 **2 次模型调用**（首轮个人 + 五栏，无任何审稿调用），所有请求 `num_predict=-1`、`num_ctx>=32768`，页面展示、切换 tab、导出 Markdown 正常。
- **依赖边界检查**：`scripts/check_boundaries.py` 通过。
- **常驻服务重启**：`systemctl --user restart tm-board2.service` 后 **5 秒**恢复 `ready`：
  - 服务 `active (running)`，新主进程 PID `1692948`，新 worker PID **`1693143`**，配套 Ollama 子进程 `1692967` ready；
  - `/readyz`：`revision=57`（与重启前一致）、`schema_version=8` 正常；
  - 只读核验代码版本：普通总结 `meeting-15`、高级 `meeting-flash-5`；板面原有会议分析状态重启前后均为 `idle`（该会议原本就无已存结果），未在页面上触发任何生成或重算。
