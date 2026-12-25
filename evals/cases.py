"""Programmatic and adversarial sample generators for AI acceptance gates."""

from __future__ import annotations

from typing import Any

from app.modules.ai.evidence import NEGATION_RULES


def make_source_and_items(n: int = 20) -> tuple[str, list[dict]]:
    sentences = []
    items = []
    for i in range(n):
        sent = f"事项{i + 1}由张三在{3 + i}天内完成第{i + 1}组数据核对并输出报告。"
        sentences.append(sent)
        items.append({
            "title": f"完成第{i + 1}组数据核对",
            "kind": "task",
            "evidence_quote": sent,
            "owner": "张三",
        })
    return "\n\n".join(sentences), items


def make_isolation_cases() -> list[tuple[str, str, dict]]:
    _src, base = make_source_and_items(20)
    cases: list[tuple[str, str, dict]] = []
    b1 = {**base[5], "agenda_type": "沟通/决策"}
    cases.append(("enum", b1, {"expected_codes": ["invalid_enum"]}))
    b2 = {**base[9], "title": ["错误的标题类型"]}
    cases.append(("type", b2, {"expected_codes": ["invalid_field_type"]}))
    b3 = {**base[14], "requirement_id": "Q999"}
    cases.append(("id", b3, {"expected_codes": ["invalid_reference_id"]}))
    return cases


def make_id_enum_cases() -> dict[str, Any]:
    _src, base = make_source_and_items(4)
    wrapped = {**base[0], "requirement_id": "requirement:Q18"}
    combo = {**base[1], "agenda_type": "沟通/决策", "kind": "agenda"}
    fake = {**base[2], "requirement_id": "Q999"}
    bad_prefix = {**base[3], "target_ref": "unknown_prefix:Q18"}
    return {
        "wrapped": wrapped,
        "combo_enum": combo,
        "fake_id": fake,
        "bad_prefix": bad_prefix,
        "whitelist": {
            "requirement_ids": {"Q18"},
            "record_ids": set(),
            "module_ids": set(),
            "stage_ids": set(),
            "allowed_prefixes": {"requirement", "task", "risk", "agenda", "module", "stage"},
        },
    }


def make_numeric_adversarial(count: int = 40) -> list[dict]:
    out: list[dict] = []
    templates = [
        ("需在7天内完成接口联调并提交测试报告", "需在{days}天内完成接口联调并提交测试报告", {"detail": "需在3天内完成接口联调并提交测试报告"}, {"detail": "需在7天内完成接口联调并提交测试报告"}),
        ("灰度验收通过率须达到30%方可放量", "灰度验收通过率须达到{pct}%方可放量", {"title": "灰度验收通过率须达到50%方可放量"}, {"title": "灰度验收通过率须达到30%方可放量"}),
        ("上线截止日期为2026-12-01，逾期顺延", "上线截止日期为2026-12-01，逾期顺延", {"due_date": "2026-12-05", "detail": "上线截止"}, {"due_date": "2026-12-01", "detail": "上线截止"}),
        ("一期预算控制在15万元以内，超支报批", "一期预算控制在{amt}万元以内，超支报批", {"title": "一期预算控制在28万元以内"}, {"title": "一期预算控制在15万元以内"}),
        ("首批安排5人参与数据迁移，共持续7天", "首批安排{people}人参与数据迁移，共持续{days}天", {"title": "安排12人参与数据迁移"}, {"title": "安排5人参与数据迁移"}),
        ("每次演练持续3小时，覆盖8个业务场景", "每次演练持续{hours}小时，覆盖8个业务场景", {"detail": "每次演练持续6小时"}, {"detail": "每次演练持续3小时"}),
        ("系统Q2版本需支持每秒处理500笔交易", "系统Q{q}版本需支持每秒处理500笔交易", {"title": "系统Q4版本需支持每秒处理500笔交易"}, {"title": "系统Q2版本需支持每秒处理500笔交易"}),
        ("缓存命中率目标不低于95%，回源比例降低10%", "缓存命中率目标不低于{rate}%，回源比例降低10%", {"title": "缓存命中率目标不低于88%"}, {"title": "缓存命中率目标不低于95%"}),
    ]
    i = 0
    while len(out) < count:
        ev, _tpl, bad_patch, good_patch = templates[i % len(templates)]
        out.append({"evidence": ev, "bad": {**{"kind": "task", "evidence_quote": ev}, **bad_patch}, "good": {**{"kind": "task", "evidence_quote": ev}, **good_patch}, "index": i})
        i += 1
    # Add direct mutations of values in diverse unit contexts
    extra_pairs = [
        ("紧急修复须在3小时内完成，否则影响支付", "紧急修复须在9小时内完成"),
        ("用户反馈问题需在2个工作日内响应", "用户反馈问题需在6个工作日内响应"),
        ("数据库迁移窗口为2026-11-20凌晨", "数据库迁移窗口为2026-11-23凌晨"),
        ("误报率需控制在2%以下", "误报率需控制在12%以下"),
        ("双机热备方案支持4个可用区切换", "双机热备方案支持9个可用区切换"),
    ]
    for ev, title in extra_pairs:
        out.append({"evidence": ev, "bad": {"kind": "task", "title": title, "evidence_quote": ev}, "good": {"kind": "task", "title": ev, "evidence_quote": ev}, "index": len(out)})
    return out[:count]


def make_deadline_negation_adversarial() -> dict[str, list[dict]]:
    deadline_cases: list[dict] = []
    words = ["及时", "立即", "尽快", "当日", "当天", "下班前", "务必", "最晚", "本周内", "即刻", "马上", "限期", "今日内", "今天内", "本月内"]
    for i, w in enumerate(words):
        ev = f"请{w}完成第{i + 1}轮权限安全审计并提交整改报告"
        cand = {"title": f"完成第{i + 1}轮权限安全审计并提交整改报告", "kind": "task", "evidence_quote": ev}
        deadline_cases.append({"evidence": ev, "item": cand})

    negation_cases: list[dict] = []
    explicit = [
        ("当前系统不支持离线批量导出，需在线执行", "当前系统支持离线批量导出"),
        ("安全组评审未通过，禁止进入下一阶段", "安全组评审已通过并进入下一阶段"),
        ("版本发布暂缓上线，待补丁合入后再议", "版本发布推进上线，即刻执行"),
        ("未经审批不得对外提供接口访问权限", "现已可对外提供接口访问权限"),
        ("接口联调尚未完成，不具备提测条件", "接口联调已完成，具备提测条件"),
        ("财务模块不同意本次费用归集方案", "财务模块同意本次费用归集方案"),
        ("归档模块不得合并至主库表", "归档模块合并至主库表"),
        ("合规要求禁止删除用户操作日志", "按新方案删除用户操作日志"),
        ("风险预案不批准上线窗口延期", "风险预案批准上线窗口延期"),
        ("本期需求暂不纳入V2版本范围", "本期需求纳入V2版本范围"),
        ("数据迁移校验未通过，不得切换流量", "数据迁移校验通过，立即切换流量"),
        ("第三方依赖未修复，暂缓交付客户", "第三方依赖已修复，交付客户"),
        ("网关限流策略暂不开放给外部租户", "网关限流策略开放给外部租户"),
        ("老版本数据同步未通过一致性校验", "老版本数据同步通过一致性校验"),
        ("用户中心改造不推进灰度试点", "用户中心改造推进灰度试点"),
        ("支付对账差异未解决，暂缓发布", "支付对账差异已解决，正常发布"),
    ]
    for ev, title in explicit:
        negation_cases.append({"evidence": ev, "item": {"title": title, "kind": "task", "evidence_quote": ev}})

    # Additional rule-driven pairs to exceed 30 negation samples
    suffixes = ["新网关接入", "定时任务调度", "报表导出模块", "消息通知中心", "权限审核流程", "缓存刷新策略"]
    for idx, (ev_p, c_p, _rid) in enumerate(NEGATION_RULES[:16]):
        ev = f"针对{suffixes[idx % len(suffixes)]}，{ev_p}"
        cand_title = f"{c_p}{suffixes[idx % len(suffixes)]}"
        negation_cases.append({"evidence": ev, "item": {"title": cand_title, "kind": "task", "evidence_quote": ev}})

    return {"deadline": deadline_cases, "negation": negation_cases}


def make_positive_paraphrases(count: int = 24) -> list[dict]:
    samples = [
        ("张三需在7天内完成接口联调，通过率不低于30%", {"title": "接口联调与通过率达标", "detail": "张三在7天内完成接口联调，通过率不低于30%", "owner": "张三", "due_date": None}),
        ("上线前务必完成回滚演练，负责人李四", {"title": "回滚演练务必完成", "detail": "李四负责上线前的回滚演练", "owner": "李四"}),
        ("数据迁移预算为15万元，周期3周", {"title": "数据迁移预算与周期", "detail": "预算15万元，周期3周"}),
        ("不支持在高峰期执行全量重建索引", {"title": "高峰期不支持全量重建索引", "detail": "高峰期不支持执行全量重建索引"}),
        ("截止2026-12-15完成权限模块验收", {"title": "权限模块验收", "due_date": "2026-12-15", "detail": "2026-12-15前完成权限模块验收"}),
        ("今日内提交风险处置清单，不得遗漏高危项", {"title": "及时提交风险处置清单", "detail": "今日内提交风险处置清单，不得遗漏高危项"}),
    ]
    out = []
    for i in range(count):
        ev, fields = samples[i % len(samples)]
        item = {**fields, "kind": "task", "evidence_quote": ev}
        item["title"] = str(item["title"]) + "（复核）" if i >= len(samples) else item["title"]
        out.append({"evidence": ev, "item": item})
    return out


def make_long_material(target_chars: int = 5600) -> str:
    paragraphs = []
    idx = 0
    chars = 0
    topics = ["支付对账", "库存同步", "权限审计", "消息推送", "报表汇总", "订单履约", "缓存预热", "网关限流", "日志归档", "监控告警"]
    while chars < target_chars:
        topic = topics[idx % len(topics)]
        p = (
            f"第{idx + 1}项{topic}专题纪要：负责人张{idx % 7 + 1}需在{3 + (idx % 5)}天内完成{topic}模块的联调验证，"
            f"验收通过率不得低于{90 + (idx % 8)}%，计划完成节点为2026-12-{10 + (idx % 18):02d}。"
            f"若出现超过2小时的阻断故障须立即升级至值班架构师处理，不得绕过审批直接上线。"
        )
        paragraphs.append(p)
        chars += len(p) + 2
        idx += 1
    return "\n\n".join(paragraphs)


def make_material_v4_eval_cases() -> list[dict[str, Any]]:
    """Offline scripted cases for kind hard-filter, multi-evidence retention and PRF comparison.

    v3_items / v4_items are fixed scripted responses, not live model outputs.
    """
    q_req1 = "系统必须支持批量导入校验并生成错误明细"
    q_ta1 = "张三需在5天内完成批量导入校验开发"
    q_tb1 = "批量导入校验开发需覆盖错误明细字段完整性"
    q_risk1 = "第三方接口在高并发下存在超时风险"
    case1_text = "\n\n".join((
        f"需求说明：{q_req1}。",
        f"行动安排：{q_ta1}。",
        f"验收补充：{q_tb1}。",
        f"风险提示：{q_risk1}。",
    ))

    q_req2 = "报表导出必须在10秒内完成且数据准确"
    q_risk2 = "导出文件过大可能导致内存溢出并中断任务"
    q_risk3 = "外部存储服务响应变慢可能拖慢导出进度"
    q_task2_leak = "王五需在3天内整理导出日志模板"
    case2_text = "\n\n".join((
        f"约束目标：{q_req2}。",
        f"已知风险：{q_risk2}。",
        f"依赖隐患：{q_risk3}。",
        f"杂项任务：{q_task2_leak}。",
    ))

    return [
        {
            "case_id": "req_task_with_leaked_risk",
            "text": case1_text,
            "requested_kinds": ["requirement", "task"],
            "gold": [
                {"kind": "requirement", "evidence_quote": q_req1},
                {"kind": "task", "evidence_quote": q_ta1},
                {"kind": "risk", "evidence_quote": q_risk1},
            ],
            "v4_items": [
                {"title": "批量导入校验需求", "kind": "requirement", "statement": "支持批量导入校验", "evidences": [{"quote": q_req1}]},
                {"title": "完成批量导入校验开发", "kind": "task", "evidences": [q_ta1]},
                {"title": "完成批量导入校验开发。", "kind": "task", "evidences": [{"quote": q_tb1}]},
                {"title": "第三方接口超时风险", "kind": "risk", "evidence_quote": q_risk1},
            ],
            "v3_items": [
                {"title": "完成批量导入校验开发", "kind": "task", "evidence_quote": q_ta1},
                {"title": "第三方接口超时风险", "kind": "risk", "evidence_quote": q_risk1},
            ],
        },
        {
            "case_id": "req_risk_with_leaked_task",
            "text": case2_text,
            "requested_kinds": ["requirement", "risk"],
            "gold": [
                {"kind": "requirement", "evidence_quote": q_req2},
                {"kind": "risk", "evidence_quote": q_risk2},
                {"kind": "risk", "evidence_quote": q_risk3},
            ],
            "v4_items": [
                {"title": "报表快速导出需求", "kind": "requirement", "statement": "报表导出快速完成", "evidence_quote": q_req2},
                {"title": "内存溢出风险", "kind": "risk", "desc": "导出文件过大导致内存溢出风险", "evidences": [{"quote": q_risk2}]},
                {"title": "外部存储拖慢进度风险", "kind": "risk", "origin": "inferred", "reasoning": "外部存储变慢影响导出", "evidences": [q_risk3]},
                {"title": "整理导出日志模板", "kind": "task", "evidence_quote": q_task2_leak},
            ],
            "v3_items": [
                {"title": "导出超时风险", "kind": "risk", "evidence_quote": q_risk2},
            ],
        },
    ]
