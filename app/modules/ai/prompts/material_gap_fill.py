"""High-signal missing span targeted extraction prompt."""

from __future__ import annotations

from app.modules.ai.prompts.material_extract import V4_ITEM_SCHEMA as ITEM_SCHEMA

PROMPT_VERSION = "material_gap_fill.v2"

SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {"type": "array", "items": ITEM_SCHEMA},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是材料查漏提取器。检查 missing_spans（此前分块遗漏的高信号原句）中是否还有符合 requested_kinds、"
    "且未被 existing_candidate_summaries 覆盖的新陈述。\n"
    "只返回新增候选，不解释、不重写、不重复 existing_candidate_summaries 中已有事实。"
    "每条必须给出逐字摘自 missing_spans 原句的 evidences（或 evidence_quote），保留数字、日期、时限、条件和否定词，"
    "不编造 ID，枚举值不得斜杠组合。重点核对条件句、否定句、延期与依赖、验收口径、责任人、日期、未解决问题。"
    "kind 只能取 requested_kinds 中的类型；推断风险标 origin=inferred；需求更新标 operation=update。"
    "只输出 {\"items\":[...]}，无遗漏则返回空数组。"
)
