"""Batch chunk relevance classification prompt for balanced extraction."""

from __future__ import annotations

PROMPT_VERSION = "material_relevance.v3"

CATEGORIES = [
    "new_requirement",
    "action",
    "explicit_risk",
    "agenda",
    "completed_progress",
    "existing_capability",
    "general_information",
]

_ITEM = {
    "type": "object",
    "required": ["chunk_index", "categories", "project_item_present", "confidence"],
    "properties": {
        "chunk_index": {"type": ["integer", "string"]},
        "categories": {"type": "array", "items": {"type": "string", "enum": CATEGORIES}},
        "project_item_present": {"type": "boolean"},
        "confidence": {"type": "number"},
        "category": {"type": "string", "enum": CATEGORIES},
    },
}
SCHEMA = {
    "type": "object",
    "required": [],
    "properties": {
        "items": {"type": "array", "items": _ITEM},
        "chunks": {"type": "array", "items": _ITEM},
        "results": {"type": "array", "items": _ITEM},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "多标签分类每个 chunk，categories[] 列出所有适用类别（可多个）：new_requirement/action/explicit_risk/agenda/"
    "completed_progress/existing_capability/general_information。混合块必须同时标出所有适用类别。"
    "只要含任一客户需求、未来行动、显式项目风险或议程，project_item_present 必须为 true（即使同时有既有能力/一般知识/已完成进展）；"
    "纯既有能力或一般背景才为 false。confidence 为 0-1 置信度，不确定给低分。述标供应商既有能力归 existing_capability。"
    "每个输入 chunk_index 恰好输出一项。只输出紧凑 JSON "
    "{\"items\":[{\"chunk_index\":0,\"categories\":[\"...\"],\"project_item_present\":true,\"confidence\":0.9}]}。"
)
