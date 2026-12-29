"""Small, closed-form calculations for explicit facts in one short document."""
from __future__ import annotations

import re

from app.modules.knowledge.qa_grounding import comparison

_DURATION = r"([0-9]{1,5})天"
_PARALLEL = re.compile(
    r"(?:两项工作|两项任务|两个任务|两道工序)(?:同时开始|并行启动|同时启动)[，,]"
    r"(?:分别)?(?:耗时|需要|用时)" + _DURATION + r"(?:和|与|、|及)" + _DURATION +
    r"[。；，,](?:都|全部|两项均)(?:结束|完成)后(?:再|还)(?:用|需|需要)" + _DURATION +
    r"(?:收尾|验收|部署|联调)?[。.]?"
)
_DELAY = re.compile(
    r"唯一串行前置(?:任务|工作)?(?:延期|延后|推迟)" + _DURATION +
    r"[，,](?:原有|已有|有)" + _DURATION + r"(?:的)?缓冲[，,](?:没有其他变化|其他条件不变)[。.]?"
)
# Only explicit two-way policies are eligible. Never imply a waiver from silence.
_REVIEW = re.compile(
    r"(?:金额)?(?:超过|达到或超过|大于|大于等于|至少)[0-9.]+(?:万元|元)(?:必须|须|需要)(?:额外)?"
    r"(?P<action>复审|会签|复核|审批)[，,；](?:否则可免除|否则无需|未超过该金额无需)(?P=action)"
    r"[。；]本次(?:金额)?(?:恰好|刚好)?(?:为|是)?[0-9.]+(?:万元|元)[。.]?"
)


def calculate(question: str, items: list[dict]) -> dict[str, str] | None:
    if len(items) != 1 or not items[0].get("single_chunk"):
        return None
    it = items[0]
    title = it.get("title", "")
    if not (it.get("origin_kind") == "file" and it.get("is_latest") and len(title) >= 3 and title in question):
        return None
    text = str(it.get("text") or "")
    if len(text) >= 500:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip() and line.strip() != title]
    if len(lines) != 1:
        return None
    body = re.sub(r"\s+", "", lines[0].removeprefix(title + "："))
    query = question.replace(title, "", 1).strip("，,：:。？? ")
    ref = it["ref"]
    label = "情况说明"
    if (match := _PARALLEL.fullmatch(body)) and re.fullmatch(
        r"(?:全部|从开始到|最早|总共|总计|总工期|整体|两项任务)?(?:完成|结束|完工)?(?:最少|至少|一共)?(?:需要|需|用|要|为|是)?(?:多少|几)天", query
    ):
        a, b, tail = map(int, match.groups())
        answer = (f"最少需要 {max(a, b) + tail} 天。两项同时开始，取较长的 {max(a, b)} 天，"
                  f"再加上后续的 {tail} 天")
    elif (match := _DELAY.fullmatch(body)) and re.fullmatch(
        r"(?:最终|原定|交付)?(?:目标|交期|交付|上线)(?:预计|将|会)?(?:晚|延后|推迟|延期)(?:几|多少)天", query
    ):
        days, buffer = map(int, match.groups())
        answer = (f"预计延期 {max(0, days - buffer)} 天。前置延误 {days} 天，"
                  f"先用原有的 {buffer} 天缓冲抵扣，缓冲足够时延期按零计算")
    elif (match := _REVIEW.fullmatch(body)) and re.fullmatch(
        r"(?:本次|此次)?(?:能|可以|能否|是否可以|可否)(?:免于|免除|免去|不)(?:额外)?" + match["action"] + r"吗?", query
    ):
        values = comparison(body)
        if values is None:
            return None
        actual, limit, unit, op, met = values
        if op not in ("超过", "大于") and "未超过该金额" in body:
            return None
        label = "不可以" if met else "可以"
        answer = (f"按该条款，本次{label}免除{match['action']}。实际金额 {actual}{unit}，"
                  f"{'满足' if met else '不满足'}“{op}{limit}{unit}”这一触发条件")
    else:
        return None
    return {"answer": f"{answer} [ref:{ref}]。", "conclusion": label,
            "current_basis_ref": ref, "evolution_summary": ""}
