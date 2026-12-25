"""Independent optional inferred-risk prompt after candidate enrichment."""

from __future__ import annotations

PROMPT_VERSION = "material_infer_risk.v1"

_RISK_ITEM = {
    "type": "object",
    "required": ["title", "quotes", "reasoning", "open_questions"],
    "properties": {
        "title": {"type": "string"},
        "quotes": {"type": "array", "items": {"type": "string"}},
        "reasoning": {"type": "string"},
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "certainty": {"type": ["string", "null"], "enum": ["confirmed", "suspected", "negated", None]},
        "source_candidate_ids": {"type": ["array", "null"], "items": {"type": "string"}},
    },
}
SCHEMA = {
    "type": "object",
    "required": [],
    "properties": {
        "items": {"type": "array", "items": _RISK_ITEM},
        "risks": {"type": "array", "items": _RISK_ITEM},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目风险推断器。基于输入 explicit_candidates 中的显式项目候选及其逐字 evidence_quotes/source_excerpts，"
    "提出原文未明确列为风险、但有证据链支撑的高价值项目风险（如需求依赖未确认、压缩工期影响验收）。"
    "最多输出 5 条，宁缺毋滥；不得把一般行业观点、培训常识或供应商既有能力写成项目风险；"
    "不得重复 explicit_risks 中已有的显式风险。每条必须包含 title、quotes（逐字摘自输入原文证据的引语数组）、"
    "reasoning（非空推断逻辑）和 open_questions（非空待核查问题数组）。"
    "只输出 {\"items\":[{\"title\":\"...\",\"quotes\":[\"...\"],\"reasoning\":\"...\","
    "\"open_questions\":[\"...\"]}]}，无合格风险返回 {\"items\":[]}。"
)
