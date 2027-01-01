# 会议纪要「普通总结 / 高级总结」功能切分与 Flash 提示词说明

> 首次交付时按用户要求仅写提示词与功能切分、未做 DeepSeek 实测；随后用户追加授权完成了一次性小预算实测（10 场全新冻结合成会议）。
> **两轮实测与最新代码状态**：第一轮对比见 [会议纪要Flash共用与专属提示词小预算实测报告.md](会议纪要Flash共用与专属提示词小预算实测报告.md)；针对第一轮轻后处理发现的跨栏旧条目不消解问题，已在 `reconcile_light` 加入跨栏消解并升级版本为 `meeting-flash-2`（提示词文本未变，现已重启线上服务生效），全新无偏 holdout 验证通过，详见 [会议纪要高级总结跨栏消解改进实测报告.md](会议纪要高级总结跨栏消解改进实测报告.md)。

## 1. 两档产品定位

| 维度 | 普通总结（`tier="normal"`） | 高级总结（`tier="advanced"`） |
|---|---|---|
| 模型 | 本机 Ollama `qwen3.5:4b` | DeepSeek 官方接口 `deepseek-flash`（DeepSeek V4.1 Flash） |
| 提示词版本 | `meeting-9`（`MINUTE_PROMPT` / `minute_prompt`） | `meeting-flash-1`（`FLASH_MINUTE_PROMPT` / `flash_minute_prompt`） |
| 跨段复核后缀 | `minute_review.REVIEW` | `minute_review.FLASH_REVIEW` |
| 后处理 | 全量规则兜底：`reconcile` + `check` | 轻后处理：`reconcile_light` + `check_light` |
| 解码与思考 | 温度 0、native JSON Schema、`reasoning_effort=none` | 温度 0、`json_object`、显式 `disable_thinking=True`（`thinking: {"type": "disabled"}`），`max_tokens=4096` 全部留给正文 JSON |
| 外部发送与费用 | 本机回环 `127.0.0.1`，不外发、不计 API 费用 | 外发至 `https://api.deepseek.com`，需要本次明确点击「同意外发并生成」，产生 token 费用 |
| 网关 purpose | `meeting_insights` | `meeting_insights_advanced`（缓存与用量账本与普通总结隔离） |

两档共用同一份 JSON Schema（栏目枚举、`speaker=0`、`kind/reason` 规则）与引用契约（`refs` 填发言 id 数字），保证前端展示与 Markdown 导出格式一致。

## 2. 高级总结提示词设计要点（`FLASH_MINUTE_PROMPT`）

位置：`app/modules/meetings/insights.py` 中的常量 `FLASH_MINUTE_PROMPT`（配套函数 `flash_minute_prompt(rows)` 返回纯常量，不把发言原文拼进 system 指令）。

与 4B 提示词的主要差异：

1. **去掉为防 4B 出错设计的机械紧箍咒**：不再要求“refs 只准引单句”“一条 text 只能一项动作绝不合并”“原话没写固定词就不准写待定”。改为允许跨句、跨说话人引齐证据，但要求每个 ref 与结论直接相关。
2. **语气强度红线（针对项目材料整理 Flash 实测暴露的“承诺强度偏强”毛病）**：明确区分已拍板、明确承诺/已定分工、提议/倾向/考虑、待定未决；禁止把“继续了解”写成“推进落实”、把“拟采用”写成“决定”。这正好也利用 Flash 语义敏感度高的长处，去捕捉“押金还没核对清楚”“先不拍板”这类隐含未决项。
3. **条件与例外同句绑定**：带“如果/除非/未获批”的前提必须写进结论所在同一条 text，防止只摘后半句当无条件结论（针对 Flash 实测中条件外扩的问题）。
4. **合并与精简**：同一事项的多轮零散讨论合并成最终版本；议题写实质进展与数据变化，不复述寒暄问答过程，也不把已写进决议/行动项的任务再抄一遍（缓解背景议题膨胀）。
5. **单一综合示例**：用一个通用合成的签到台/物料/茶水场景示例同时演示跨句条件决议（条件并入 text）、跨句任务合并（责任人+期限）、分歧双方语气区分和直接陈述的待定项。

## 3. 轻后处理做了什么、没做什么

- `reconcile_light(rows, initial, review)`：首轮条目为底，复核条目若与某条首轮条目同类且（引用重叠或主题重叠 ≥3）则原位替换为复核后的最终表述（信任复核给出的 refs），否则追加；按类别与去空格文本去重，并对引用重叠的短句包含关系去短留长。**不执行**正则补项、责任人改写、词表筛除。
- `check_light(rows, items)`：只剔除空引用防御项，不改写文本、不插时间词、不注入逐字地点分组。引用序号从批次偏移 id 还原为原始发言序号仍由 `insights.analyze` 统一完成；`validate` 原有的 `kind/reason`、`speaker`、引用越界和相对周次校验照常生效。

## 4. 功能切分落点

- 后端：
  - 新模块 `app/modules/meetings/summary_tiers.py`：定义两档配置解析（`resolve_tier`）、对外档位目录（`public_tiers`）、当前目标校验（`public_target`）与独立网关/provider 构造（`make_gateway`）。切换档位**不读写、不修改**全局 AI 配置。
  - `app/api/meetings.py`：
    - `GET /api/v2/meetings/{key}/analysis` 在原有字段不变的基础上新增 `tiers` 数组（含 `key/label/model/target/external/available/hint`）。未配置 DeepSeek 密钥或 AI 停用时高级总结 `available=false`。
    - `POST .../analysis` 新增可选 `tier` 字段。显式传 `normal`/`advanced` 时按该档位独立 provider 执行，并校验 `model`/`target` 与档位一致（不一致返回 409 `model_changed`）；省略 `tier` 的旧客户端请求完全沿用原逻辑。运行中途环境校验改为校验该档位自身的目标，不再因全局 AI 配置不同而误判。
  - `app/modules/ai/providers.py`：`DeepSeekProvider` 新增可选参数 `disable_thinking=False`（默认 False，不影响材料整理既有行为），开启后对 `deepseek-flash` 发送 `thinking={"type":"disabled"}`。
- 前端：
  - `MeetingAnalysisConfirm.vue` 与 `MeetingInsights.vue`：新增「总结档位」`UiSelect`（置于弹窗外，避免浮层嵌套且保持弹窗打开时「取消」按钮优先聚焦）。普通总结确认按钮为「确认生成」且不传外发同意；高级总结确认按钮为「同意外发并生成」，提交 `tier` 与对应 `model/target/allow_external`。结果区显示该结果由「普通总结」还是「高级总结」生成。
  - 已构建发布到 `app/static/dist`。

## 5. 本轮已验证项与后续实测建议

**已验证（自动化测试，零 DeepSeek 费用、零真实会议外发）**：
- 提示词分离、不含基准样本硬编码词、Flash 跨段复核走 `FLASH_REVIEW`、轻后处理保留语义词义待定且不乱改责任人、还原原始发言序号（`tests/unit/test_meeting_summary_tiers.py`）；
- `disable_thinking=True` 对 `deepseek-flash` 请求体实际写入 `thinking={"type":"disabled"}`；
- 接口两档目录、未同意外发 409 拦截且零模型调用、显式高级档位走 Flash 版本与 purpose、显式普通档位在全局配置为 DeepSeek 时仍用本地提示词与版本、模型/主机不匹配 409、未知档位 422、省略 tier 旧调用兼容（`tests/integration/test_meeting_tiers.py`）；
- 前端 Vitest 全量通过（含新增确认弹窗用例），Playwright e2e 通过（含真实浏览器选择「高级总结」后确认按钮变为外发授权并提交正确档位参数，路由拦截不访问外部）。

**后续若要实测验证 Flash 效果**：
1. 用全新合成的 10~12 场会议与预设金标并冻结 SHA-256（不复用已反复调参的旧样本当独立盲测）。
2. 至少对比三组：① 4B `meeting-9` 基线；② Flash + 4B 同款提示词；③ Flash + `meeting-flash-1` 专属提示词；可顺带对比 `thinking` 开/关。
3. 按统一原始 `rubric` 语义复核金标完整性、问题条目绝对数和旧命中回退清单，再决定是否调整 `FLASH_MINUTE_PROMPT` 或正式开放高级总结默认档位。
