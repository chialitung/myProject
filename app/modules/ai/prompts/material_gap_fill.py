"""High-signal missing span targeted extraction prompt."""

from __future__ import annotations

from app.modules.ai.prompts.material_extract import ITEM_SCHEMA

PROMPT_VERSION = "material_gap_fill.v1"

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
    "你是材料查漏提取器。输入 missing_spans 是此前分块提取遗漏的高信号原句列表。"
    "只针对这些原句提取任务(task)、风险(risk)或事项(agenda)，每条 evidence_quote 必须逐字摘自原句，"
    "保留数字、日期、时限与否定词，不编造 ID，枚举值不得用斜杠组合。只输出 {\"items\":[...]}，无遗漏则返回空数组。"
)
