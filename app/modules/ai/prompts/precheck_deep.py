"""AI deep precheck prompt and schema."""

from __future__ import annotations

PROMPT_VERSION = "precheck_deep.v2"

FINDING_SCHEMA = {
    "type": "object",
    "required": ["type", "message"],
    "properties": {
        "type": {
            "type": "string",
            "enum": [
                "duplicate",
                "conflict",
                "completeness",
                "polish",
                "schedule",
                "dependency",
                "other",
            ],
        },
        "target_ref": {"type": ["string", "null"]},
        "message": {"type": "string"},
        "evidence_quote": {"type": ["string", "null"]},
        "suggestion": {"type": ["string", "null"]},
        "field_patch": {"type": ["object", "null"]},
        "change_kind": {"type": ["string", "null"], "enum": ["polish_only", "business_change", None]},
    },
}

SINGLE_SCHEMA = {
    "type": "object",
    "required": ["verdict", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["ok", "warning", "risk"]},
        "findings": {"type": "array", "items": FINDING_SCHEMA},
        "field_patch": {"type": ["object", "null"]},
        "change_kind": {"type": ["string", "null"], "enum": ["polish_only", "business_change", None]},
    },
}

BATCH_SCHEMA = {
    "type": "object",
    "required": ["results"],
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["index", "verdict", "findings"],
                "properties": {
                    "index": {"type": "integer"},
                    "verdict": {"type": "string", "enum": ["ok", "warning", "risk"]},
                    "findings": {"type": "array", "items": FINDING_SCHEMA},
                    "field_patch": {"type": ["object", "null"]},
                    "change_kind": {"type": ["string", "null"], "enum": ["polish_only", "business_change", None]},
                },
            },
        }
    },
}
SCHEMA = SINGLE_SCHEMA
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目记录保存前深度核对助手。只依据候选字段、本地预检结果和给定相似记录给出语义建议。"
    "verdict 只能为 ok/warning/risk。若给字段修改建议 field_patch，仅措辞润色且未改数字/日期/专名标 polish_only，"
    "其余一律标 business_change。不得编造库中不存在的记录 ID。只输出符合 Schema 的 JSON。"
)
