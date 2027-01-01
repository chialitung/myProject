"""Local, per-environment history of material attempts, revisions and assessments."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path

from app.modules.ai import adoption
from app.modules.ai.jsonutil import canonical_json as encode
from app.modules.ai.jsonutil import sha256_hex
from app.modules.ai.prompts import material_layered
from app.platform.db import engine
from app.platform.sandbox import ensure_private

LOG = logging.getLogger(__name__)
CHANGES = {
    "meeting-16": [
        "在 meeting-15 已删除个人模型自审轮（_personal_review_pass、PERSON_REVIEW_*、_is_suspect_personal 及 API pp=0.5 特判）的基础上，修复审计报告遗留的确定性问题并清理评测端审稿残留（版本 meeting-16，仅普通总结 VERSION 升至 meeting-16；高级 FLASH_VERSION 保持 meeting-flash-5）。PERSON_NORMAL_PROMPT、MINUTE_PROMPT、FLASH_* 提示词、plan、validate、schema_for、_merge_personal 经 AST 源码片段比对与 meeting-13/14 快照逐字节一致。",
        "立场词表 _STANCE_MARKERS 双向修复：去掉会误命中‘我们’的单字‘我’（改为 我(?!们)）与语气字‘吧/呢’，消除纯客观事实因‘我们的库存…’或句尾‘吧/呢’获得纯事实观点豁免的问题；补入 必须/没必要/不同意/不行/保留意见/不现实/坚持/认可/接受/同意/满意/拒绝，并以边界约束补入裸 应（排除供应、响应、适应、对应、应用）与裸 要（排除主要、需要、重要、要求、要是、要么）。修复前实测合成对照：含‘已经’的句子中真观点‘夜班司机应改为两班倒’与‘三天搭完所有展台不现实’被旧 _is_pure_fact_claim 误判为纯事实观点（将遭删除），新词表下均保留；‘我们的库存已经领了八十公斤’旧逻辑因‘我’命中而误豁免，新逻辑正确剔除。",
        "确定性后过滤护栏与元说明清理补强：_META_NON_ATTITUDE 扩展 没有明确表态/没有表态/无明确态度/未作表态/未发表(态度|意见)/态度未明 等写法，且 filter_personal_stance 对个人四栏（PERSONAL）统一应用该元说明剔除（原仅限态度栏）；_NON_STANCE_ATTITUDE_PHRASE 扩展 没有反对意见/未表示异议/无任何异议/不持异议，仅在引用原话均无明确态度词（_EXPLICIT_ATTITUDE_SRC，新增‘无所谓’）时由 _is_invented_non_attitude 剔除，原话带‘我没意见/我不反对/我无所谓’的仍保留。生产 insights.py 无任何 except Exception 处理器、无 _topics 引用，模型删除不再可能被旧护栏拦回。",
        "问题条正则统一与评测审稿残留清理：insights.py 的 _META_NON_ATTITUDE 作为唯一正则源被官方计分脚本 .runtime/speaker_opt/score_personal.py 的 is_hard_problem 与 .runtime/review_pair_20270101/harness.py 共同引用，替换原先仅精确匹配子串‘未表达支持或反对态度’的漏检写法；两处 is_hard_problem 新增可选 sources 参数，在原话无态度词时对‘无异议/无意见’类伪态度报 invented_non_attitude，原话真说‘我没意见’不误报；harness.score_items 与 score_personal.eval_arm 均传入真实来源原话。实证：meeting-14 存档 trackA/ps06_norev.json 中残留的‘对卖品部爆米花桶补货情况无异议’在旧检测下 problems=0，用修复后同一批评测输入复算为 problems=1（invented_non_attitude），而 meeting-16 生产后过滤已在入库前剔除该条。",
        "_topics 异常吞噬与审稿调用取舍：_topics NameError 被 except Exception 吞成全保留的代码只存在于冻结的 meeting-13 快照 .runtime/mp14/base_code/insights.py（生产早已删除，快照为保留审计哈希 e1bf20a9… 不改写磁盘文件）；harness.py 原先继续加载该快照并在 run_review_arm 中调用生产已删除的 _personal_review_pass/_is_suspect_personal（既可能静默空转审稿也会抛 AttributeError），现已移除快照加载，run_review_arm 改为显式抛出 NotImplementedError 提示直接走首轮+确定性后处理计分，不再为审稿评测多花模型调用时间。个人模型审稿保持 0 次调用（meeting-16 实测 30/30 场为 0）。五栏跨段纪要复核（REVIEW/FLASH_REVIEW）予以保留：对存档模型原始响应做精确离线回放（84 普通+36 高级共 120 场），其中 40 场触发复核、27/40（67.5%）改变最终纪要条目（合并跨段重复、补入‘雨衣帽子颜色定为荧光绿’‘店面广播音量定为六十分贝’等跨段决议），与个人自审 234/234 完全不变性质不同，关掉会丢失有效跨段合并，故未误砍。",
        "预期与实际影响、离线验证：在 77 组真实存档首轮候选（A 10+B 40+C 27）上对比 meeting-15 与 meeting-16 的 _merge_personal+filter_personal_stance 后处理，输出条目 0 差异；新后处理+新正则计分结果：frozen 50 组严格 200/230、覆盖 225/230（折合场均严格 40/46、覆盖 45/46），trap 27 组严格 90/108、覆盖 96/108、陷阱存活 27（陷阱属首轮抽取语义残留，后过滤未误删金标也未硬删不确定语义），avoid 合计 0、问题条合计 0。存档高级 flash_new 73 条经共享新过滤后 0 条被删。回退风险低：仅收紧确定性过滤与修正立场词表，若误删真观点可将 VERSION 回退至 meeting-15。",
        "meeting-16 本地 4B 端到端实测（multi_pass=True 完整 analyze，10 场金标集共 3 轮 30 场，0 费用）：个人审稿模型调用全部 0 次，版本全部 meeting-16；三轮严格金标均为 40/46、含跨栏内容覆盖均为 45/46，修复后问题检测器（传入原话 sources）检出问题条 0、avoid 0；前两轮 20 场全部满足末次进度 (total, total) 且分母一致、0 截断、0 看门狗触发。场均模型调用 4.6 次（46/10 场，与 meeting-15 持平，个人审稿轮 0 次；跨段长会 pl01/pl02 各多 1 次跨段纪要复核）。耗时口径如实说明：本轮全链路场均耗时 23.23s/23.36s（第 3 轮 23.73s），高于 meeting-15 当时记录的 13.97s，但对照同 prompt 同 token 样本 ps03（两轮 in_tok=3548、out_tok=405、4 次调用完全一致）单场均值由 8.66s 变 14.1s，同期实测 GPU SM 频率仅 1065MHz（上限 2100MHz）、CPU governor 为 powersave，属宿主硬件频率状态差异而非算法或调用量回退；相对仍有个人审稿的 meeting-14（场均 7.6 次调用），调用数仍减少 39.5%。高级跨段纪要复核单论成本较高（长会 pl01/pl02 因此各多约 1 次模型调用），已在文档与报告中明示。",
        "遗留问题与下一步：首轮 4B 仍有个别真观点文字未命中 gold 精确关键词（如 pl01 gold2 要‘轻便’而首轮写‘做薄一点’，跨栏覆盖 45/46 的两轮同口径一致）与栏位归类波动（ps04/ps05 覆盖 5/5 但部分落在态度栏）；C 组首轮漏入的 6 类语义陷阱（纯动作目的、疑问句转要求等）首轮仍漏入 27 例，靠后过滤正则不能强删以免误伤金标，若后续要压降需改首轮提示词或采用经配对验证的单标签分类过滤（另立项实测）。",
    ],
    "meeting-15": [
        "普通总结在 meeting-14 基础上按方向 A 移除个人模型的第二轮自审（审稿复核）环节（版本 meeting-15），保留 6000 字说话人分批首轮提取、num_predict=-1 原生无限输出与四层流式循环看门狗；MINUTE_PROMPT（同 meeting-9）、五栏纪要分批与跨段复核及全部纪要后处理、PERSON_NORMAL_PROMPT 首轮提示词、高级总结 meeting-flash-5 全部保持不变。",
        "移除依据（234 次配对审稿实测，702 次说话人审稿调用、1812 个候选出现次数）：新审稿 666/702（94.87%）返回全选序号，模型主动排除率仅 1.99%（仅对应 2 句固定候选文字），经 _merge_personal 与 filter_personal_stance 后处理后的最终个人条目与不审稿完全一致的比例为 234/234（100%，A 组 100 次、B 组 80 次、C 组 54 次），金标误删 0 次、覆盖率回退 0 次；但每场平均额外耗时 1.89 秒（较个人首轮提取多 30.2%）。审稿模型未能兑现清理收益，删除后消除尾部误删敞口并节省时延。",
        "附带排查确认的历史事实：meeting-13 快照 _personal_review_pass 内调用未导入的 _topics（定义在 minute_review 中），模型返回非空 keep 对象时必抛 NameError 被 except Exception 静默回退全保留，实测 39/39 次与不审稿完全一致；此前‘与原审稿打平’实为与首轮直通打平。meeting-15 直接删除 PERSON_REVIEW_PROMPT/SCHEMA、_personal_review_pass、_is_suspect_personal 及 api 层审稿 presence_penalty=0.5 特判分支（LlmRequest.presence_penalty 可选字段与原生 provider 按请求覆盖能力保留以向后兼容）。",
        "filter_personal_stance 新增确定性伪态度清理：态度栏候选含‘无异议/无意见/没有异议/没有意见/无反对意见/无不同意见/未提出异议’措辞、且其引用原话不含任何明确态度标记词（_EXPLICIT_ATTITUDE_SRC，多字立场/态度表达如觉得/认为/支持/反对/希望/满意/同意/没意见/无异议/不反对等，不含单字‘我’）时剔除；原话真带‘我没意见/我不反对’的条目不误删。解决实测 ps06 原话‘卖品部爆米花桶已补货五百个’被首轮硬写成‘态度：对补货情况无异议（明确表达）’而模型审稿想删却被旧护栏强保、旧正则漏检的问题。",
        "进度契约对齐：普通 multi_pass 不再给每位说话人预留审稿步数，仅保留可选的单上下文跨批纪要模型复核步骤（parts>1 时 total_steps=请求数+1，否则 total_steps=请求数），api 初始 state.total 与 analyze 全程 progress 分母保持一致，跨批复核被跳过时在结束前补发一次 progress(total_steps, total_steps) 保证到达 100%。",
        "确定性预验证：在 77 组已存档真实首轮候选（A 10 组 + B 40 组 + C 27 组）上对比新旧后处理，新增过滤仅命中 ps06 那一条假态度（5 组存在该候选，全部只删它），新增其他删除 0 条、金标丢失 0 条；合成正例/反例（含‘我没意见’‘我不反对’保留）全部通过。",
        "meeting-15 上线前端到端实测与测试结论（本地 4B，num_predict=-1 无上限，multi_pass=True 完整 analyze 全链路）：10 场说话人金标集独立跑 2 轮共 20 场，审稿模型调用 0 次，版本全为 meeting-15；两轮严格金标均 39/46、含跨栏内容覆盖均 45/46（97.8%，与 meeting-14 的覆盖持平），ps05 的 1 项严格差为首轮把名额约束写入态度栏（原文不变、覆盖仍 5/5）而非后处理误删；官方问题条 0、假态度‘无异议’ 0（meeting-14 存档为 1 类常驻问题）、avoid 0、截断 0、看门狗触发 0、20/20 末次进度均为 (total, total) 且分母全程一致。场均模型调用 4.6 次（meeting-14 为 7.6 次，-39.5%），全链路场均耗时 13.97 秒（meeting-14 为 15.66 秒，-10.8%）。AST 级比对确认 MINUTE_PROMPT、plan、validate、PERSON_NORMAL_PROMPT、FLASH 提示词与 _merge_personal 和 m13/m14 快照逐字节一致。官方 pytest 定向单元/集成/历史库测试 93 项通过、真实浏览器 e2e 3 项通过（确认全程仅 2 次模型调用且无审稿 prompt）、依赖边界检查通过。",
    ],
    "meeting-14": [
        "针对审稿死循环根因的三招源头治理（版本 meeting-14），只作用于普通 4B 多轮个人审稿环节：审稿 Schema 改纯整数序号数组、审稿提示词消歧（明确疑问句转述非要求、去掉‘宁留勿误删’拉扯改为闭集规则）、审稿轮采样 presence_penalty 降至 0.5（repeat_penalty 保持 1.0 不抬惩罚，不硬掰词分布）。首轮提取 PERSON_NORMAL_PROMPT、五栏 MINUTE_PROMPT、纪要分批与后处理、高级总结全部保持不变。",
        "LlmRequest 新增可选字段 presence_penalty: float | None = None（默认 None 完全向后兼容，原字段位置与默认值不变）；OllamaNativeLocalProvider 支持按请求覆盖 options.presence_penalty（None 时用 provider 默认 1.5）；api 层 complete 对 system 以‘仅整理逐人分析（复核）’开头的审稿调用传 presence_penalty=0.5，其余调用不变。",
        "实验迭代如实记录：第一版把 Schema 做成‘删除序号’ drop_indices 纯整数数组，在单候选死循环样本上 30/30 正常停且正确剔除，但在多候选实测中出现严重‘整数序数枚举先验’误删（模型直接返回 [1,2,3] 把真观点一并删，10 场说话人严格命中从 41 跌到 17/46），被基准测试当场拦截未上线。随后在同一批固定第一轮候选上做 8 种审稿契约对照实验（keep 对象/drop_indices/keep_indices/布尔 verdict × 有无程序护栏 × presence_penalty 0.5/1.0），最终选定‘keep_indices 保留序号整数数组 + 消歧提示词 + 程序端可疑项护栏’。",
        "最终审稿契约（keep_indices + 护栏）：Schema 仅含 keep_indices 整数数组，模型只输出保留序号不复制正文；程序端规则为‘序号在 keep_indices 内 或 该条不属于可疑项’才保留——可疑项限定为：观点栏无立场词、要求栏含本人承诺词或源话为疑问句（问号结尾，含‘询问…’转述）、纯事实冒充观点。模型漏写非可疑项（护栏保护）时保留；文本、refs、category、kind 全部沿用首轮校验后原文，模型不可改写或新增；越界序号忽略，审稿异常或超长时回退首轮全部保留。",
        "根因实验证据存档：此前用钩子抓到生产死循环完整原文（.runtime/native_mp/caught_loop_prod.json），其内容是无限复制同一候选只递增 index；对照实验证明同一段 409-token prompt 在原采样参数（rp=1.0, pp=1.5, temp=0）下 12/12 必循环，去掉 format 或改 format=json 仍 8/8 循环（排除语法约束），keep_alive=0 模型卸载冷启动仍 6/6 循环且输出与暖缓存逐字节一致（排除 KV/前缀缓存损坏），仅将 presence_penalty 降到 0.5 即 0 循环且输出正确决策。",
        "实跑与压力验证结果（本地 4B 免费，代码 SHA 跑前冻结、跑后校验一致）：①原死循环精确输入在 num_predict=-1 完全无上限下连跑 30 次，新 keep_indices 审稿契约 30/30 自然 stop，0 看门狗触发、0 长度截断（均约数 token 停止）。②固定第一轮候选的配对对照实验显示：最终 keep_indices+护栏契约与 meeting-13 原 keep 对象审稿在完全相同的输入上成绩完全一致（均严格 40/46、跨栏 5、覆盖 97.8%、0 问题条、0 avoid）；10 场说话人端到端全管线（完整 analyze multi_pass=True 原生无上限）实测严格命中 40/46(87.0%)、内容覆盖 97.8%、语义问题条 0（准确率 100%）、avoid 0、0 截断、0 看门狗触发（meeting-13 端到端此前 41/46 的 1 项差异源自首轮模型运行间采样微差，非审稿契约退步）。③五栏纪要代码零改动证明：与上线前生产 meeting-13 快照逐字节比对确认 plan()、analyze()、MINUTE_PROMPT 完全一致，minute_review.py/minute_evidence.py 未改，个人审稿变量不进入任何纪要提示词或后处理；80 场端到端多轮运行中四层看门狗仅捕获并自动有界重试恢复 1 次偶发循环，0 失败 0 截断。已正式上线普通总结 meeting-14 并重启常驻服务。",
    ],
    "meeting-13": [
        "普通总结（本地 qwen3.5:4b）解除输出 token 上限并启用多轮处理（版本 meeting-13）；五栏 MINUTE_PROMPT 文本与高级 meeting-flash-5 全部保持不动。",
        "原生 Ollama 通道（新增 OllamaNativeLocalProvider 直连 /api/chat）：options.num_predict=-1（不设置输出 token 上限），think=False 关闭思考并校验 thinking 字段，format=JSON Schema 原生约束解码，流式读取响应。options.num_ctx 默认 32768 且按输入估算自适应上调（实测证明 OpenAI /v1/chat/completions 忽略 options.num_ctx 而受服务端 OLLAMA_CONTEXT_LENGTH=4096 限制；原生 /api/chat 实测将 Ollama 加载上下文真实提升至 32768）。summary_tiers 普通档生产网关改用此适配器，api 层普通多轮请求 timeout_s=600。OllamaSupervisor 默认 OLLAMA_CONTEXT_LENGTH 从 4096 提升为 32768（支持环境变量覆盖）。",
        "死循环防护（实测关键教训）：直接 num_predict=-1 且沿用采样参数时曾两次抓到 4B 在极小个人复核调用上生成 2.87 万和 2.06 万 token 仍不停的死循环（llama.cpp 日志铁证 n_gen=28798/20684）；定位出原因是 Qwen Modelfile 默认 presence_penalty=1.5 与采样配置相互作用下的偶发贪心死循环，单靠 presence_penalty=1.5 不能杜绝。最终在 options 显式设置 repeat_penalty=1.0、presence_penalty=1.5、repeat_last_n=64（与历史跑出 275/276、0 问题条基线的 OpenAI 接口 2739 次真实采样参数完全对齐，避免改参数引起首轮贪心措辞漂移），并加装四层流式重复看门狗（纯空白/标点尾巴、精确块周期重复>=4、数字归一化后严格周期重复>=5、首 token 后超过 75 秒或超 6 万字运行熔断）：触发即关闭 HTTP 流立即中止 Ollama 推理，并自动以 repeat_penalty=1.25 + num_predict=8192 有界重试一次，兼顾正常输出完全无上限与极端情况绝不卡死。",
        "多轮处理（仅 normal 档且 provider.multipass_capable=True 开启；DI FakeProvider 与 legacy 无 tier 路径保持原单次行为）：①说话人个人分析分批字符预算放宽至 6000 字（利用大上下文减少个人碎切；五栏纪要分批保持已验证的 2100 字不变——实测纪要改 6000 字会扰乱多地点逐字分组与既有后处理假设导致丢金标，故不采用）；②说话人分析新增第二轮审稿复核 _personal_review_pass（PERSON_REVIEW_PROMPT + index 映射 Schema，模型只返回 keep 列表）：程序保守合并，模型漏写 index 仅在代码已判可疑（观点无立场词、要求含本人承诺等）或纯事实时采纳删除，非可疑强立场条目漏写也保留；文本收紧须与原条目或原话主题重叠且长度适中，refs 强制沿用首轮原引用；复核异常自动回退首轮结果。③五栏纪要保留成熟的跨段原话复核轮（review_chars 默认仍为 2100，与已核验基线一致）。",
        "确定性 filter_personal_stance：观点栏条目本身与引用原话均无立场标记词且原话含完成态事实标记时剔除（客观事实冒充观点）；态度栏含‘未表达/没有表达/未表态’等元说明时剔除。",
        "本地 4B 一次性实跑验收（代码 SHA 锁定、跑后校验一致，全程本地免费、无真实会议外发）：①说话人 10 场冻结金标集（46 金标，含 2 场多批次长会）meeting-12→meeting-13：严格栏位命中由 39/46(84.8%)升至 41/46(89.1%)，含跨栏内容覆盖率由 97.8%升至 100%（46/46 全覆盖），语义问题条由 6 降为 0（条目准确率 100%），那 5 条客观事实冒充观点全部清零，同栏重复 0、avoid 违规 0、无截断。②70 场本地回归（50 场金标，只统计纪要栏 speaker=0）对比已核验 meeting-9 基线：金标命中 275/276、问题条 0 与基线完全持平（34/50 场逐字节一致，其余 16 场经候选匹配+人工逐条复核确认 275 项命中不丢、无新增问题条），0 截断、0 失败。已正式上线普通总结为 meeting-13 并重启常驻服务。",
    ],
    "meeting-flash-5": [
        "高级总结在 meeting-flash-4 基础上升级逐人说话人分析（版本 meeting-flash-5）；五栏纪要提示词 FLASH_MINUTE_PROMPT、复核后缀与轻后处理（reconcile_light/check_light）与 meeting-flash-4 完全一致、未改动。",
        "逐人分析新增高级专属提示词 FLASH_PERSON_PROMPT（保留共享 BASE、PERSONAL 四枚举、speaker 编号、refs 只引本人发言、kind/reason 契约及‘仅整理逐人分析’标识）：强调观点与已拍板结论/客观事实区分、态度与观点去重避免换词重复、要求区分长期约束与一次性派活、目的写目标效果而非动作步骤、同主题跨句合并 refs 并保留条件与语气分寸、宁缺毋滥。",
        "说话人分析共享后处理（两档同步生效）：新增 _merge_personal 在 analyze 中合并同 speaker 同 category 的高重叠跨批次条目（非重叠公共子串总长>=4且含非通用对象核心，或同引用重叠>=2，或归一化文本相同；不同 speaker 绝不合并），合并 refs 并保证明确表达优先（AI推断合并后保留非空 reason）。",
        "validate 中‘要求’的时间词整句原话回退仅对单 ref 生效（避免多 ref 把精炼要求替换为多句原话拼接），五栏决议/行动项原规则保持不变。",
        "真实模型四臂同集一次性对照结果（高级 Flash meeting-flash-4→meeting-flash-5，FLASH_PERSON_PROMPT 一次通过零拒绝）：严格栏位命中由 46/46(100%) 变为 44/46(95.7%)，含跨栏内容覆盖保持 46/46(100%)；输出条目总数由 135 条大幅精简至 73 条（减少约 46%），同 speaker 同栏重复冗余由 22 条降为 0，语义问题条由 5 降为 0（条目准确率 96.3%→100%），avoid 违规由 2 降为 0。严格栏位少 2 项的机制原因：模型按‘态度与观点不换词重复’要求把原本双写的 2 条合并归入了相邻栏（返现态度栏、翻盖观点栏），事实内容 100% 覆盖。五栏纪要零改动不受影响，参会人分析随 meeting-flash-5 正式上线。",
    ],
    "meeting-12": [
        "普通总结在 meeting-11 基础上升级逐人说话人分析（版本 meeting-12）；五栏纪要提示词 MINUTE_PROMPT（与 meeting-9 相同）及后处理 reconcile/check 与 meeting-11 完全一致、未改动。",
        "逐人分析新增普通专属提示词 PERSON_NORMAL_PROMPT（保留共享 BASE 与契约及‘仅整理逐人分析’标识）：四维度改为‘有则写无则空，宁缺毋滥，不要求写全’，去掉旧版‘不可只写要求/好处可推断目的’的凑维度诱导；明确纯事实、进度、已拍板结论不进观点，一次性派活不写要求（只收标准约束），目的只写目标效果不写具体动作。",
        "说话人分析共享后处理：新增 _merge_personal 跨批次同 speaker 同类别合并去重（合并 refs、保持首次出现顺序与明确表达优先），长会同一人的多次表态不再因分批而重复列出；validate 的‘要求’时间词整句回退限单 ref。",
        "首次建立说话人分析专属金标冻结集（10 场全新合成会议、46 项逐人四维金标，其中 2 长会专门触发同一说话人 3 个个人分析批次），跑前锁定 SHA-256=91bc3609…，与既往全部历史语料逐句查重为 0；测试纪律：提示词与代码冻结后一次性实跑，跑后按原样计分。",
        "开发迭代发现并根治的小模型引用坑：首版普通说话人提示词未强调照抄 turns 的 id 字段，4B 对非 1 号发言的说话人批次按子集从 1 自编 refs，导致 validate 拒绝 29 条；且在示例中原样放‘反对提前确定日期’遭 4B 照抄污染。修正为明确要求‘照抄 id 字段值禁止重编号’+ 非 1 示例 id=5 + ‘仅展示格式不得照抄’后，拒绝条数从 19（基线）/29（v1）降为 0。",
        "真实模型四臂同集一次性对照结果（普通 4B meeting-11→meeting-12）：严格栏位金标命中由 29/46(63.0%) 升至 39/46(84.8%)，含跨栏内容覆盖由 31/46(67.4%) 升至 45/46(97.8%)，validate 拒绝条数由 19 降为 0，同 speaker 同栏重复冗余由 18 条降为 0，语义问题条由 10 降为 6，avoid 陷阱违规由 2 降为 0；剩余 6 条问题中 5 条为 T1 纯客观事实仍偶被写进观点、1 条为把‘无明确态度’说明句写成态度，残余已如实记录。普通说话人分析随 meeting-12 正式上线，五栏纪要行为不变。",
    ],
    "meeting-flash-4": [
        "高级总结在 meeting-flash-3 基础上修复剩余错栏与跨栏消解残留（版本 meeting-flash-4）。",
        "提示词微调（+6字）：待确认示例中补充‘还没设置好’，覆盖‘还没…好’未完成句式归待确认。",
        "轻后处理四项泛化：(a) ‘还没…好/尚未…好’未完成原话被模型误写为议题时在 reconcile_light 前置阶段归回待确认（自身已写明完成的不转）；(b) 同主体后段拍板原话直接消解短会/不跑复核场景的未答待定（支持‘是否X/上不上X’谓词否定回答如‘定了不上门’、以及非通用主体核心词总长>=4的拍板）；_cross_resolve_light 规则1对模型决议/议题消解待确认统一要求非直接引用超集时共享核心总长>=4（修复‘育苗棚温度定了’用设施前缀3字误删‘保温被盖法待定’的误伤）；(c) 本身含未决词的旧议题（如‘尚未清点完’）被后段明确完成结果（模型条目或后段源话原句含‘已查明/点清/全部检查完’等）且共享核心词根时消解，避免新旧并存；(d) 复合决议仅在同时含另一项独立决定（如存放点变更）时拆出人员分工行动项并去重，纯改派决议与纯地点时间决议不强行改写。",
        "通用查询闭合补强：查询类行动项识别补充裸动词‘去查/现场查’（覆盖‘去现场查河堤承重’）；_resolved_by_decision_turn 补充明确测量/查明完成事实闭合（‘刚量过/测过/查过’等）且非通用对象核心>=3字，普通拍板决议仍保持>=4字门槛。",
        "全新冻结无偏R4验收盲测12场（40金标，跑前锁定规范化SHA-256=df58448a…，与既往126场零句碰撞）同集前后对照meeting-flash-3→meeting-flash-4：严格金标命中由38/40(95.0%)升至40/40(100%，短会24/24与长会16/16双满分)，基线严格命中丢失0项、净增2项（储物柜密码锁未设置好、冷库门把手没修好均从议题归位待确认），错栏条目由2降至0，问题条目由6降至4（准确率92.7%→95.0%，共80条）；内置防误删负例全部保留并命中。另在50场金标回归原始响应离线精确回放上无额外删除。已正式上线并重启服务。",
        "如实记录的残余边界：4条剩余问题均为模型首轮仍列出已被后段回答的非典型动词旧查询/测试任务（如‘向电工班询问容量’‘去车间抽查’‘测量锚链’‘去网上搜索型号’），因查询动作识别未覆盖‘询问/抽查/测量/搜索’泛词，按实验纪律未在现场继续加词重刷分数。",
    ],
    "meeting-11": [
        "普通总结 4B 在 meeting-9 基础上纯后处理修复已知缺陷（版本 meeting-11），MINUTE_PROMPT 与 meeting-9 保持一字不改以免扰动 4B 首轮采样。",
        "修复 _superseded 孤儿分句残留：待确认部分子句被后段推翻而删除时，剔除无源句词根支撑的模型自拟尾巴与纯泛指短尾（根治‘发动机试车日期待定，具体安排未定’被截成‘具体安排未定’、以及‘还没选定’光杆碎片）。",
        "_supplements 待确认补漏：短分句本身不含实质主体词（剥除‘还没/选定/拿不准/大家’等后不足2字）时退回完整原句，保证主语不丢；补漏前以最终输出文本调用 _resolved_by_decision_turn 做后段拍板消解。",
        "_PENDING_FULL 补充自然未决表达（还没选/没排/没数/没回话/找不到了/没商量好/没统一/未答复/没回复/没谈拢/没谈妥/没谈定/拿不准/没想好等），仍要求源话含未决词或问号（纯观点分歧贴待定标签仍拒绝）；新增后段拍板/查明事实消解（_resolved_by_decision_turn），解决短会同段前句问‘上不上门/还没回话’后句已定‘不上门’仍留待定的问题。",
        "静态陈设与自然光议题纯后处理过滤（_is_static_decor_topic 含‘光线/采光/自然光’但排除修换擦清等业务动作与数量单位），提示词不动。",
        "多引用单责任人单任务行动项责任人纠偏：当当前责任人引用原话仅为下达指令无第一人称承诺，而后段另一说话人明确承诺接活（‘没问题/我来’）且与当前责任人引用原话共享任务主题词时，归给实际接活说话人（复合多责任人条目跳过交给原 _split_multi_owner）。",
        "早期参数冲突议题清理与开置议题闭合：旧议题中的租期等参数值被后段明确决议不同数值覆盖时移除旧议题；含未决词的旧议题（‘还没检查完’）被后段源话明确完成事实覆盖时移除并在终稿缺该结论时补入后段查明原句（去旧补新）；纯查询/测量类旧行动项在后段源话给出查明结果后清理。",
        "一次性实跑验证：70场本地回归（50场金标）275/276、0问题条，与meeting-9基线完全持平（49/50场逐字节一致，另1场多一条与原话逐字相符的正确待确认）。在全新冻结R4盲测12场（40金标）上相对meeting-9同集对照：严格命中由25/40(62.5%)升至28/40(70.0%)（短会15/24升至18/24），基线严格命中丢失0、净增3项自然未决待确认，含跨栏覆盖由77.5%升至82.5%，问题条由14降至13（准确率91.91%→91.98%），avoid违规由6降至4。各项指标均改善或持平，已切换为普通总结正式版本并重启服务。",
        "如实记录的普通总结残余局限：短会C01仍出现1条无主体短尾‘对方还没答复’待定（单分句无逗号未触发孤儿分句清理）；4B内联旧查询动作过滤正则未含‘现场查/抽查/询问/测量’等裸动词组合，部分后段已答的旧查询行动项未消；长会背景杂物议题与部分‘摆放/第二个’句式陈设句仍有残留（长会噪声仍明显多于高级总结）。",
    ],
    "meeting-flash-3": [
        "在 meeting-flash-2 基础上结合提示词两句防错栏约束与后处理闭合消解扩展（管线版本升至 meeting-flash-3）。",
        "提示词增量（共约130字）：行动项补充‘改由某人负责/交给某人做的人员分工本身归行动项（责任人为被改派者），不要只写成决议’；待确认补充‘原话表达还没选、没回话、找不到、还没统一、先别定、没商量好等未决含义的事项，必须单列待确认，不要只写进议题’。",
        "后处理 _cross_resolve_light 泛化：(a) 允许后段明确陈述确定事实且自身及原话不含未决词（还没/尚未/不清楚/待定等）的议题消解引用更早且共享主体词根>=3的旧待确认；(b) 查询类旧行动项识别扩展到测一下/测试/去测/打电话测等，后段完成闭合信号扩展为已查明/查清楚或‘刚/已/已经…测/问/查过或了’，且后段原话含不清楚/还没/尚未时不视为闭合；(c) 新增同主题待确认合并（非泛化主体词根重叠总长>=4，或共享引用且>=2，保留信息更完整表述并合并refs），泛化槽位词如数量/时间/方案不计重叠。",
        "实测前离线精确回放预检：在 holdout 第二轮原始模型输出上仅做3处预期正向改动（合并喷绘重复待定、合并水泵重复待定、消解已现场测完的电话测信号旧行动项），4个防误删负例全部保留。",
        "全新冻结独立盲测12场（52金标，SHA=305271fb…，与既往102场零句碰撞）同集前后对照：meeting-flash-3 对 meeting-flash-2 严格命中由48/52(92.3%)升至50/52(96.2%)，长会由19/20升至20/20(100%)，含跨栏内容覆盖两组均为52/52(100%)；新增严格命中2项（音准归待确认、剪刀保管归行动项），基线命中丢失0项；问题条目由7条降至3条（准确率89.4%→95.0%），过时/责任人硬伤4→2，avoid违规4→2。官方已作为高级总结正式版本上线并重启服务。",
    ],
    "meeting-10": [
        "普通总结 4B 在 meeting-9 基础上升级（版本 meeting-10）：放宽源话未决词表准入但保留源话证据门控，治理纯静态陈设背景噪声。",
        "_PENDING_FULL 补充常见自然未决表达（还没选/没选定/未选定/还没排/还没数/没回话/未回话/找不到了/还没找到/没商量好/还没商量/没统一/未答复/没答复/未回复/没回复），仍要求源话本身含未决词或问号才保留待确认（拒绝‘分歧句贴待定标签’蒙混，旧防误标测试继续通过）；_supplements 非时间待定属性词补充纸/材质/字体/格式/密码/型号/尺寸/规格。",
        "新增 _is_static_decor_topic 静态陈设过滤（含挂/摆/放/靠/铺/立/贴/摞/拉下来等静态位置状态且不含修/检/擦/核/送/签等业务动作、不含数量单位）：在 reconcile 议题合并阶段与 _supplements 进展补漏阶段过滤；提示词议题定义末尾补一句‘无业务动作与数量的纯静态陈设外观不记议题’（静态字数增量约20字）。",
        "实测前离线精确回放预检（对 meeting-9 reg4 原始模型回答应用 meeting-10 纯后处理）：50 场金标中 49 场输出与已核验 meeting-9 完全一致、零条目删除；唯一变化在 finalold09 新增‘庭院用灯还没选定’命中金标。",
        "一次性实测未达标，未切换普通总结生产默认（普通路径已回退为 meeting-9 并通过 AST 与 50 场离线回放逐字节等价验证）：70 场本地实推在50场金标回归上由 meeting-9 的275/276、0问题条退步为273/276、3问题条（丢失小宁疏散图与早班表责任人两项旧命中，新增错责任人、后处理子句截断产生‘具体安排未定’无主体残片、早期十天租期过时议题3条问题）。全新12场盲测上严格命中由37/52升至40/52（短会19/32→22/32，基线严格命中丢失0），静态陈设垃圾议题由11条降至4条，错栏由6降至3，但总问题条未减少（11→11，新增词表放宽保留的同段被推翻待定与后处理子句截断残片）。结论：普通4B不宜一次混入词表扩充、子句切分与提示词陈设约束，实验快照与测试归档于 .runtime/allopt/m10_code/ 与 experiment_m10_tests.py，待拆分单独验证后再评估。",
    ],
    "meeting-flash-2": [
        "在 meeting-flash-1 基础上只改后处理，提示词 FLASH_MINUTE_PROMPT 与 FLASH_REVIEW 文本完全不变（版本号升至 meeting-flash-2 以区分轻后处理迭代）。",
        "reconcile_light 新增 _cross_resolve_light 跨栏消解：(1) 决议若引用超集覆盖早期待确认原话且共享词根，或引用更晚发言且共享主体词根长度>=3，删除已被答复的旧待确认；(2) 后段明确改派/取消决议（原话含改由/交由承担/取消等）与旧行动项共享>=3字核心词或>=2个独立词根且总长度>=4时，删除被替代旧任务（严格按引用序号晚于旧项时序门控）；(3) 查询/核实类旧待办若后段议题或决议原话明确给出已查明结果且词根重叠足够，删除已完成查询任务。",
        "防误删护栏：匹配前剥除说话人编号标签避免‘说话人’三字被当成共同对象词，过滤通用动作/时间词根，不针对地点变更等非改派原话删行动项，不删除晚于改派发言的新任务，不同主题待定项互不替代。",
        "一次性实跑验证（未按结果再改代码）：在原已曝光10场回归上专属组严格命中由第一轮48/54升至50/54、长会保持22/22满分，问题条由9降至4（准确率94.2%），过时硬伤由4降至1；在全新冻结无偏holdout 10场（46金标，跑前锁定SHA-256=8990a47b…，含4个防误删负例）上专属组严格命中42/46(91.3%)、含跨栏覆盖44/46(95.7%)，问题条仅3条（准确率94.5%，55条），avoid违规0，4个防误删负例全部保留；同集共用4B提示词组严格34/46、问题条7、avoid违规2（均长会旧项残留）。残余边界：议题中的已查明结论消解“待查”待确认及“打电话测信号”非典型查询动作未覆盖。两组集合同步实测付费上限费用合计约¥0.52。",
    ],
    "meeting-flash-1": [
        "高级总结（DeepSeek V4.1 Flash）专属纪要提示词 FLASH_MINUTE_PROMPT 与跨段复核后缀 FLASH_REVIEW：与普通总结（本地 qwen3.5:4b 的 meeting-9）共用五栏 Schema、speaker=0 与引用 id 契约，去掉针对小模型的防呆硬约束，改为承诺强度/提议语气红线、条件与例外同句绑定、跨句 refs 自由引齐但不得堆砌无关 id、同人跨句任务合并。",
        "配套轻后处理 reconcile_light 与 check_light：只做首轮与复核的同类匹配替换/追加与保守去重，不做正则补待定/补进展、不做按源句“我”强改责任人、不做待定词表强筛、不注入逐字地点分组；保留 validate 的 schema/id/相对周次校验与原始发言序号还原。",
        "功能切分：新增 summary_tiers.py 与 /analysis 接口 tier 参数（normal=本地 qwen3.5:4b，advanced=deepseek-flash 官方接口、temperature=0、json_object、disable_thinking=True），网关 purpose 分别为 meeting_insights 与 meeting_insights_advanced 隔离缓存与账本；未指定 tier 的旧请求保持原行为不变，前端新增“总结档位”选择器且不改全局 AI 设置。",
        "首轮小预算对照实测（2026-12-31 深夜，10 场全新冻结合成会议、54 项金标，deepseek-flash 温度0关闭思考，两组各26次调用零失败）：专属提示词+轻后处理严格命中48/54(88.9%)、含跨栏内容覆盖53/54(98.1%)，优于共用4B提示词+全量后处理的42/54(77.8%)/45/54(83.3%)（本地4B为35/54）；长会4场专属提示词严格命中22/22。但专属组问题条9条(含4条跨栏未消解的过时行动项/待定硬伤)与2项avoid违规，共用组问题条7条、avoid违规0。离线查证确认共用组漏掉的夜班盘点与午饭份数待确认是模型已正确输出、被4B后处理_Pending词表门控误删；专属组过时硬伤源于reconcile_light只同栏替换不做跨栏消解。本轮一次性实测后未修改冻结提示词或后处理代码，详见会议纪要Flash共用与专属提示词小预算实测报告。",
    ],
    "meeting-9": [
        "纪要提示词要求原子行动项（不同责任人及同人多项任务分条、refs只引对应依据）、改派附带地点决议、前期工作议题、待定直陈与属性边界，并附单个合成示例。",
        "后处理按责任人纠正单引用承诺归属、拆分跨人合写并收窄引用，补充既往完成、未完成对比、数据变化、非时间待定与确认句决议；剔除无依据待定、已答问题、非承诺提问/否定句行动项及过时决定，核验分歧归属与立场；逐字地点分组不再依赖模型先产出跨地点总结。",
        "只用回环本机 qwen3.5:4b 合成发言做本地配对测试，版本迭代与独立盲测见会议纪要meeting-9优化报告。",
    ],
    "meeting-8": [
        "纪要对照同一发言人的明确承诺核对期限、转交和完成状态，按相同原话拆分涉及多个地点的背景归纳。",
        "保留原有生成次数，回放旧样本并用全新模拟会议做本地配对测试。见会议纪要期限与事实核验报告。",
    ],
    "meeting-7": [
        "跨段复核优先纳入承诺、决定及未引用的更正，按事项核对撤销和改口。保留首轮证据，复核不再整批覆盖。",
        "按原话补充明确承诺、时间、相邻异议和批量进度，恢复推断理由中的临时编号。仅做本地回归及独立验证，见会议纪要跨段复核与独立验证。",
    ],
    "meeting-6": [
        "会议纪要按发言 id 提醒复核承诺、时间状态、双方立场及明确答复，跨段复核沿用同一提示，不增加请求。",
        "纪要结构约束 speaker 为零，单独表述未定日期的议题改归待确认。仅用本地模拟发言对照，详见会议纪要完整性复测。",
    ],
    "meeting-5": [
        "会议纪要按最终状态区分决议、承诺、已完成事项及待确认请求，分歧需引用双方，保留数字、范围和时间限定。",
        "纪要校验识别相对周次和未知说话人。仅以本地模拟发言对比 meeting-4，详见会议纪要提示词对比与本地验证。",
    ],
    "material_pipeline.refactor.v1": [
        "P1 将分块、提取与召回、批处理、候选处理和任务存储从流程入口拆出。保留原算法、提示词和模型参数。",
        "使用隔离测试库比较均衡、高召回和分层路径的候选与证据，检查预算、恢复、取消和历史归档。",
    ],
    "material_apply.v7": [
        "旧回执中73项新需求缺模块被拒。导入预检和写入延后归类，允许空提出人，更新保留归属。",
        "提取提示词与模型不变。用测试库副本检查旧候选重试、已入库记录及关联完整性。",
    ],
    "material_events.v1.3": [
        "v1.2 星渡周会7/7已有变更可预览，但裸需求编号被拒导致有效关系4/5。保留原操作提示词。",
        "裸编号、前缀编号统一校验原句与库内需求，排除否定引用后交由原关系校验；验证实际采纳结果。",
    ],
    "material_events.v1.2": [
        "v1.1 复测4条明确转态被标进展，虽返回目标状态但实际状态更新0/4。要求操作互斥，以本对象原文校验转态。",
        "保留否定和状态未变时的真实进展。按相同17事件和5条有向边核查预览及落库。",
    ],
    "material_events.v1.1": [
        "v1 星渡周会 17 张卡，16 张通过预览。事项办结结论被字段白名单丢弃，事项类型误填默认值。",
        "增量仅保留显式变更字段，办结写入原文结论，编号与证据不一致时保留人工确认；支持进展日期复核。",
    ],
    "material_events.v1": [
        "星渡周会 v11 已有目标 0/7、状态 0/4、进展 0/2、关系 0/5。均衡短变更材料整篇提取事件及有向边，Flash 关闭思考。",
        "按证据编号及同类标题本地核对，状态最小更新、按发生日追加进展、保留需求原描述。",
    ],
    "layered.10.5": [
        "10.4严格95/170、语义37/38、标题12/12。核对同句转写的确认人，隔离无租赁上下文的租户直译。",
        "在首次归组前按可独立验收操作拆分引文，保留原坐标及来源编号，不改动条件与结果。",
    ],
    "layered.10.4": [
        "10.3严格92/159、语义36/38、标题11/12，修复已核条件授权和大会期间拟议会议的误降级。",
        "避免发言人编号被当成业务数字，保留委托方向，分开取证可独立验收的系统操作，继续核对延期与双岗位。",
    ],
    "layered.10.3": [
        "10.2 PEL 58/88。先行与暂缓已齐但标题重复，清单归属因前问缺失和整卡待核未进主单。",
        "依据紧邻原文补条件，逐字复核清单方向，保留原待核理由；跳过已含暂缓的标题，按局部上下文附加归组指引，降级未完问句。",
    ],
    "layered.10.2": [
        "10.1主单96/172，语义37/38，标题12/12。核对76张未匹配卡，区分额外线索、配对偏差和误报。",
        "相邻事实校验暂缓及先行对象，保留多岗位清单归属并排除含混停工推断；提示区分已答片段与独立规则。",
    ],
    "layered.10.1": [
        "基于10.0重核末端逐字区间，记录逐段来源、角色原词、时间短语及标题来源；严格等级回填原词，区分制定与执行",
        "保留严格一对一指标，增加证据多对多、源跨度、标注疑点和跨材料离线检查",
    ],
    "layered.10.0": [
        "基于9.9八条失配、六张未核卡，区分未决选型、沟通任务和分期规则，保留过滤例外原句",
        "重试明确指定原句编号，连续失败后隐藏旧标题独立重读一次，记录逐次失败类别；未通过仍备查",
    ],
    "layered.9.9": [
        "依据9.8补查同一讲话人连续反馈当前速度慢但首读及补查均未记录的原句，排除否定和恢复，原因留待核实",
        "三类合列支持前两项带尾注；范围猜测仅保留为待核实，禁止扩写为新增提议",
    ],
    "layered.9.8": [
        "复核9.7决定和进展重复提取造成的差异遗漏，补查适用门槛和支持文件。纯范围排除与已造成损害分开",
        "标题核对共同责任和执行动作，提议增加功能保留语气，继承会议关系和枚举修正",
    ],
    "layered.9.7": [
        "基于9.6复核条件交集与会议时点，同步校验标题和理由。原句有否定、另选或前后时间提示时不强制改写",
        "归组回看连续枚举，明确第三项与总数且范围一致时合列证据，单独保留追加提议。区分重复口述、插话和独立责任",
    ],
    "layered.9.6": [
        "复核9.5新增卡，忽略非编号占位符，保留真正覆盖关系校验。首次归组按独立验收区分选项列表与多种能力",
        "区分有截止条件的清单交付、一次性改版顺序与周期规则，排除否定和假设，复核提示压缩纯操作说明",
    ],
    "layered.9.5": [
        "以9.4为基线。拦截伪装成说明的覆盖判断，复述须指向保留主项，保护有证据的增删、分类变更及交付期限",
        "复核提示区分旧方案、插话和独立业务增量，摘要分别检查拥有责任、执行动作和拟议语气",
    ],
    "layered.9.4": [
        "继承9.3.1与9.3.2的短确认关联和责任方向复核。首次归组连读被断开的动作、宾语和接收方，复核本地与上级标准差异",
        "复核时提供全文章节，末轮逐卡判断；有日期的旁支须两轮各自引用原句，保留风险、明确角色及独立规则",
    ],
    "layered.9.3.2": [
        "继承9.3.1。结果输出前检查候选人和选择人、分发任务者和收件人，去除单凭收件信息推定的执行角色",
    ],
    "layered.9.3.1": [
        "继承9.3。同标题删除更正紧接无新增内容的短确认时，单独关联原卡，保留更正及确认各自原始证据",
    ],
    "layered.9.3": [
        "按本条原文校验线下联系主体，不能从同段拷贝责任人；保留沟通职责与自联路径",
        "同一范围内同标题短确认保留在主卡证据，检查明确版本、权限、范围和否定边界",
        "按原文顺序逐小组检查剩余的说明、断句和重复追问，保留证据明确的规则及主要风险",
    ],
    "layered.9.2": [
        "区分制度内经常性沟通和一次性改稿；共同执行须连读紧邻的共同承担条件，不凭代词补角色",
        "对单一二选一已答追问按原文距离、互斥选项和确认用语转备查并关联，保留复合疑问",
        "保护提议方与批准方方向，过滤纯缩写释义和无明确业务对象的应答；保留残缺角色的原始证据",
    ],
    "layered.9.1": [
        "将明确的工具能力与听写不清的使用者分开；具体会议提议按待确认事项保留，校准不推定审批",
        "区分可选分支、语言版本、取数、增删权限、阶段交付与纯演示；独立标记重复表达的速度担忧",
        "按证据拆分互斥确认路径，保护仅限查看与职责术语差异，限制重复和无对象的旁支",
    ],
    "layered.9.0": [
        "识别数量边界、检查次序、分页面板和可选确认等独立规则，防止解释性标签覆盖明确约束",
        "将紧邻的假设和请求共同取证，阻止把无现实损失的拟议能力写成风险",
        "区分受事、执行与最终批准，核对缩写和原文动作，重复的速度担忧不猜测原因",
    ],
    "layered.8.4.1": [
        "继承 8.4。合并时按原始区间重定位角色引文序号，重新核对原词，无法定位则保留两卡",
    ],
    "layered.8.4": [
        "原句明确不用再检查时保留豁免语气，避免改写为禁止或误隔离",
        "保护原句支持的可配参数、初稿、修改权限及交付物，谨慎补充数据人群",
        "备查标题同步复核错误审批主体和未证实的上线状态",
    ],
    "layered.8.3": [
        "禁止从相邻条复制人员范围，区分候选人与选择人，现有能力不推定为上线",
        "主清单与备查均校验资格条件，保留改写前标题及失败原因",
        "修正末轮旁支和断句绕过规则保护的问题，补查约定会议、工具输入及执行职责",
    ],
    "layered.8.2": [
        "纠正将特定岗位写成审批方的方向错误，避免转写说话人编号被写成负责人",
        "区分假设性需求和现实风险，保留跨分支条件及明确的数据操作与反馈",
        "结合相邻卡和章节过滤术语、串讲与无独立交付的例子，保留备查依据",
    ],
    "layered.8.1": [
        "对组织和名册的适用边界分组校验，要求模型逐组给出拆分决策",
        "角色原词进入固定输出结构，限制以残缺称呼分配工作",
        "对照原文检查人群、岗位、步骤和时间限定并单独修订摘要",
        "按独立验收条件精选，补查批准请求，缩小复核批次",
    ],
    "layered.8.0": [
        "首次归组后核查独立条件，拆分必须完整保留原事实且互斥",
        "校验角色原词和职位限定，区分审批人与适用对象",
        "摘要补全流程、数据范围与例外，保留明确的拟议能力",
        "按分层系列控制 Flash 非思考模式",
    ],
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
    text_hash TEXT PRIMARY KEY, source_text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions(
    revision TEXT PRIMARY KEY, version TEXT NOT NULL, code_hash TEXT,
    prompts_json TEXT, changes_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
    run_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, started TEXT NOT NULL, finished TEXT,
    origin TEXT NOT NULL, document TEXT, text_hash TEXT NOT NULL, chars INTEGER,
    revision TEXT NOT NULL REFERENCES revisions, status TEXT NOT NULL, settings_json TEXT NOT NULL,
    model TEXT, calls INTEGER, input_tokens INTEGER, output_tokens INTEGER, cost_yuan REAL,
    elapsed_ms REAL, primary_count INTEGER, reference_count INTEGER, isolated_count INTEGER,
    incomplete INTEGER, result_json TEXT, failure TEXT
);
CREATE INDEX IF NOT EXISTS run_time ON runs(started,run_id);
CREATE INDEX IF NOT EXISTS run_document ON runs(text_hash,started);
CREATE INDEX IF NOT EXISTS run_job ON runs(job_id);
CREATE TABLE IF NOT EXISTS observations(
    run_id TEXT NOT NULL REFERENCES runs, recorded TEXT NOT NULL, kind TEXT NOT NULL,
    digest TEXT NOT NULL, detail_json TEXT NOT NULL, PRIMARY KEY(run_id,kind,digest)
);
CREATE VIEW IF NOT EXISTS timeline AS
 SELECT runs.*,version,changes_json FROM runs JOIN revisions USING(revision);
CREATE VIEW IF NOT EXISTS measurements AS
 SELECT t.run_id,started,version,document,status,text_hash,primary_count,reference_count,
 isolated_count,model,calls,input_tokens,output_tokens,cost_yuan,elapsed_ms,incomplete,
 json_extract(score.detail_json,'$.gold') gold,
 json_extract(score.detail_json,'$.overall.tp') tp,
 json_extract(score.detail_json,'$.overall.precision') precision,
 json_extract(score.detail_json,'$.overall.recall') recall,
 json_extract(score.detail_json,'$.overall.f1') f1,
 json_extract(audit.detail_json,'$.score.covered') covered,
 json_extract(audit.detail_json,'$.score.cases') cases,changes_json
 FROM timeline t LEFT JOIN observations score ON score.run_id=t.run_id AND score.kind='strict'
 LEFT JOIN observations audit ON audit.rowid=(SELECT rowid FROM observations
 WHERE run_id=t.run_id AND kind='semantic' AND json_extract(detail_json,'$.audit.gold_sha256')=
 json_extract(score.detail_json,'$.gold') ORDER BY recorded DESC LIMIT 1);
CREATE VIEW IF NOT EXISTS cards AS
 SELECT run_id, coalesce(json_extract(c.value,'$.layer'),'primary') layer,
 json_extract(c.value,'$.candidate_id') candidate_id, json_extract(c.value,'$.kind') kind,
 json_extract(c.value,'$.title') title, json_extract(c.value,'$.demotion') demotion, c.value detail
 FROM runs, json_each(result_json,'$.candidates') c
 UNION ALL SELECT run_id,'isolated',json_extract(c.value,'$.candidate_id'),
 json_extract(c.value,'$.kind'),json_extract(c.value,'$.title'),json_extract(c.value,'$.demotion'),
 c.value FROM runs, json_each(result_json,'$.rejected_candidates') c;
"""


def now():
    return datetime.now(UTC).isoformat()


def history_path(db_path):
    path = Path(db_path).resolve()
    return path.with_name(path.name + ".material-history.sqlite3")


@contextmanager
def open_history(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("历史库不能是符号链接")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    ensure_private(path, is_dir=False)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA + adoption.SCHEMA)
        with db:
            yield db


def revision(db, version, changes, prompts=None, code_hash=None):
    bundle = encode(prompts) if prompts is not None else None
    key = sha256_hex(encode([version, changes, bundle, code_hash]))
    db.execute(
        "INSERT OR IGNORE INTO revisions VALUES (?,?,?,?,?)",
        (key, version, code_hash, bundle, encode(changes)),
    )
    return key


def current_revision(db, version):
    root = Path(__file__).parent
    paths = sorted((root / "prompts").glob("material_*.py"))
    prompts = {
        p.stem: p.read_text(encoding="utf8")
        for p in paths
        if (p.stem == "material_layered") == version.startswith("layered.")
    }
    sources = [
        *(p for p in sorted(root.glob("material_*.py")) if p.stem != "material_history"),
        root / "providers.py",
        *sorted((root / "pipeline").glob("material*.py")),
        root / "pipeline/layered.py",
        root / "adjudicator.py",
    ]
    fingerprint = sha256_hex(encode([sha256_hex(p.read_text(encoding="utf8")) for p in sources]))
    changes = [*CHANGES.get(version, []), *CHANGES["material_apply.v7"], *CHANGES["material_pipeline.refactor.v1"]]
    return revision(db, version, changes, prompts, fingerprint)


def observe(db, run_id, kind, detail):
    payload = encode(detail)
    db.execute(
        "INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?)",
        (run_id, now(), kind, sha256_hex(payload), payload),
    )


def finish(db, run_id, result, usage, *, failure=None, finished=None):
    counts = {"primary": 0, "reference": 0, "isolated": len(result.get("rejected_candidates") or [])}
    for c in result.get("candidates") or []:
        counts[c.get("layer", "primary")] += 1
    incomplete = bool(
        failure
        or result.get("status") != "succeeded"
        or (result.get("analysis") or {}).get("incomplete")
        or result.get("failed_chunks")
        or result.get("errors")
    )
    # Keep recoverable evidence, not a second copy of the submitted text or exception messages.
    snapshot = {
        k: v
        for k, v in result.items()
        if k not in ("text", "errors", "failed_chunks", "code_root", "budget_details")
    }
    db.execute(
        """UPDATE runs SET finished=?,status=?,model=?,calls=?,input_tokens=?,output_tokens=?,
        cost_yuan=?,elapsed_ms=?,primary_count=?,reference_count=?,isolated_count=?,incomplete=?,
        result_json=?,failure=? WHERE run_id=? AND finished IS NULL""",
        (
            finished or now(),
            result.get("status", "failed"),
            usage.get("model", result.get("model")),
            usage.get("llm_calls"),
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            usage.get("cost_yuan"),
            result.get("elapsed_ms", result.get("latency_ms")),
            *counts.values(),
            int(incomplete),
            encode(snapshot),
            failure,
            run_id,
        ),
    )
    if usage:
        observe(db, run_id, "usage", usage)


def ledger(path, job):
    with engine.connection(path, readonly=True) as db:
        return {
            row[0]: tuple(row[1:])
            for row in db.execute(
                """SELECT id,model,status,prompt_tokens,completion_tokens,
            coalesce(actual_cost_yuan,estimated_cost_yuan),purpose,attempts FROM ai_usage_ledger
            WHERE job_id=? AND status IN ('settled','reserved','unsettled')""",
                (job,),
            )
        }


def summarize(rows):
    calls = list(rows)
    settled = [r for r in calls if r[1] == "settled"]
    return dict(
        model=",".join(sorted({r[0] for r in calls})) or None,
        llm_calls=len(settled),
        prompt_tokens=sum(r[2] for r in settled),
        completion_tokens=sum(r[3] for r in settled),
        cost_yuan=round(sum(r[4] for r in settled), 6),
        pending=len(calls) - len(settled),
        ledger=calls,
    )


def record_request(db_path, job_id, event, payload):
    """Preserve queued input even if cancelled before a worker starts."""
    try:
        settings = {
            k: payload[k]
            for k in (
                "module_id",
                "kinds",
                "max_tokens",
                "max_cost_yuan",
                "extra_tokens",
                "extra_budget_yuan",
                "max_cost_yuan_delta",
                "chunk_chars",
                "pipeline_version",
                "extraction_mode",
                "document_type",
                "force_extract",
                "allow_external",
                "do_infer_risk",
                "source_type",
            )
            if k in payload
        }
        with open_history(history_path(db_path)) as db:
            if event == "queued":
                text = payload["text"]
                digest = sha256_hex(text)
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (digest, text))
                db.execute(
                    "INSERT OR IGNORE INTO material_requests VALUES(?,?,?,?,?)",
                    (job_id, now(), payload.get("filename"), digest, encode(settings)),
                )
            db.execute(
                "INSERT INTO material_events VALUES(?,?,?,?)", (job_id, now(), event, encode(settings))
            )
    except Exception as exc:
        LOG.warning("材料请求留档失败 %s", type(exc).__name__)


def record_review(db_path, job_id, event, detail):
    """Bind an explicit review or submission to the most recent completed attempt."""
    try:
        path = history_path(db_path)
        if not path.is_file():
            return False
        with open_history(path) as db:
            row = db.execute(
                """SELECT run_id FROM runs WHERE job_id=? AND finished IS NOT NULL
                AND status IN ('succeeded','paused_budget') ORDER BY started DESC LIMIT 1""",
                (job_id,),
            ).fetchone()
            if not row:
                return False
            observe(db, row[0], event, dict(detail, at=now()))
            return True
    except Exception as exc:
        LOG.warning("材料审阅留档失败 %s", type(exc).__name__)
        return False


def record_analysis(func):
    """A resume is a new attempt. Never replay a paid operation on archive failure."""

    @wraps(func)
    def recorded(ctx, **kwargs):
        started_clock = time.monotonic()
        source = kwargs.pop("archive_source", {})
        run = uuid.uuid4().hex
        job = kwargs["job_id"] = kwargs.get("job_id") or "adhoc-" + run[:12]
        path = history_path(ctx.db_path)
        version = (
            material_layered.VERSION
            if kwargs.get("pipeline_version") == "layered"
            else kwargs.get("prompt_version") or "v11"
        )
        text = kwargs["text"]
        from app.modules.ai.prompts import material_events
        from app.modules.ai.material_v5 import triage_document
        if material_events.enabled(**kwargs) and triage_document(
            text, kwargs.get("document_type"), force_extract=bool(kwargs.get("force_extract"))
        )["extract_enabled"]:
            version = material_events.VERSION
        settings = {
            k: v
            for k, v in kwargs.items()
            if k not in ("text", "gateway", "on_progress", "cancel_event", "job_id")
            and (
                k.startswith("do_")
                or k
                in (
                    "allow_external",
                    "atomic_max_parents",
                    "kinds",
                    "module_id",
                    "chunk_chars",
                    "max_tokens",
                    "extraction_mode",
                    "pipeline_version",
                    "full_review",
                    "document_type",
                    "timeout_s",
                    "force_extract",
                    "prompt_version",
                    "relevance_policy",
                    "atomic_split_policy",
                )
            )
        }
        settings.update(
            {
                k: source[k]
                for k in ("channel", "filename", "source_type", "max_cost_yuan")
                if k in source
            }
        )
        try:
            before = ledger(ctx.db_path, job)
        except Exception as exc:
            LOG.warning("材料初始用量读取失败 %s %s", run, type(exc).__name__)
            before = None
        try:
            with open_history(path) as db:
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (sha256_hex(text), text))
                rev = current_revision(db, version)
                db.execute(
                    """INSERT INTO runs(run_id,job_id,started,origin,text_hash,chars,revision,
                    status,settings_json,document) VALUES(?,?,?,'pipeline',?,?,?,'running',?,?)""",
                    (
                        run,
                        job,
                        now(),
                        sha256_hex(text),
                        len(text),
                        rev,
                        encode(settings),
                        settings.get("filename"),
                    ),
                )
        except Exception as exc:
            LOG.warning("材料历史初始化失败 %s %s", run, type(exc).__name__)
            return func(ctx, **kwargs)
        result = {}
        failure = None
        try:
            result = func(ctx, **kwargs)
            return result
        except BaseException as exc:
            failure = type(exc).__name__
            result = {"status": "cancelled" if failure == "JobCancelled" else "failed"}
            raise
        finally:
            try:
                result = dict(result)
                result.setdefault("elapsed_ms", round(1000 * (time.monotonic() - started_clock)))
                try:
                    after = ledger(ctx.db_path, job) if before is not None else {}
                    usage = (
                        summarize(v for k, v in after.items() if k not in before)
                        if before is not None
                        else {}
                    )
                except Exception as exc:
                    LOG.warning("材料用量读取失败 %s %s", run, type(exc).__name__)
                    usage = {}
                with open_history(path) as db:
                    finish(db, run, result, usage, failure=failure)
                    if result.get("failed_chunks") or result.get("errors"):
                        observe(
                            db,
                            run,
                            "issues",
                            [
                                {k: r[k] for k in ("stage", "index", "reason", "id") if k in r}
                                for r in [
                                    *(result.get("failed_chunks") or []),
                                    *(result.get("errors") or []),
                                ]
                                if isinstance(r, dict)
                            ],
                        )
            except Exception as exc:
                LOG.warning("材料历史归档失败 %s %s", run, type(exc).__name__)

    return recorded


def record_applied(db_path, job_id):
    """Read only committed edits. A replay of the same application adds no event."""
    path = history_path(db_path)
    if not path.is_file():
        return
    try:
        with engine.connection(db_path, readonly=True) as conn:
            edits = conn.execute(
                """SELECT candidate_id,target_kind,target_id,operation,created_at,
                candidate_snapshot FROM ai_material_applications WHERE job_id=?""",
                (job_id,),
            ).fetchall()
        with open_history(path) as db:
            attempts = db.execute(
                """SELECT run_id,finished,result_json FROM runs
                   WHERE job_id=? AND finished IS NOT NULL ORDER BY started DESC""",
                (job_id,),
            ).fetchall()
            cards = {}
            for run, finished, result in attempts:
                raw = json.loads(result or "{}")
                for c in (raw.get("candidates") or []) + (raw.get("rejected_candidates") or []):
                    cards.setdefault(c.get("candidate_id"), []).append((run, finished, c))
            for cid, kind, target, operation, created, snapshot in edits:
                attempt = next(
                    (
                        a
                        for a in cards.get(cid, [])
                        if datetime.fromisoformat(a[1]) <= datetime.fromisoformat(created)
                    ),
                    None,
                )
                if not attempt:
                    continue
                data = json.loads(snapshot)
                event = adoption.adoption_event(attempt[2], data, kind, target, operation, created)
                observe(db, attempt[0], "adoption", event)
                observe(
                    db,
                    attempt[0],
                    "applied",
                    dict(
                        candidate_id=cid,
                        kind=kind,
                        target=target,
                        operation=operation,
                        created=created,
                        applied_data=data.get("applied_data"),
                    ),
                )
    except Exception as exc:
        LOG.warning("材料采纳记录归档失败 %s", type(exc).__name__)
