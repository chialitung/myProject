"""Batch field enrichment prompt after evidence-grounded candidate deduplication."""

from __future__ import annotations

PROMPT_VERSION = "material_enrich.v2"

_STR_NULL = {"type": ["string", "null"]}
_STR_LIST = {"type": ["array", "null"], "items": {"type": "string"}}

ENRICH_PROPERTIES = {
    "candidate_id": {"type": "string"},
    "statement": _STR_NULL,
    "user_story": _STR_NULL,
    "description": _STR_NULL,
    "acceptance_criteria": _STR_LIST,
    "priority": _STR_NULL,
    "requester": _STR_NULL,
    "proposed_at": _STR_NULL,
    "requirement_id": _STR_NULL,
    "target_requirement_id": _STR_NULL,
    "open_questions": _STR_LIST,
    "requirement_type": _STR_NULL,
    "detail": _STR_NULL,
    "action": _STR_NULL,
    "deliverable": _STR_NULL,
    "owner": _STR_NULL,
    "due_date": _STR_NULL,
    "plan_start": _STR_NULL,
    "plan_end": _STR_NULL,
    "module_id": {"type": ["integer", "string", "null"]},
    "stage_id": {"type": ["integer", "string", "null"]},
    "status": _STR_NULL,
    "desc": _STR_NULL,
    "event": _STR_NULL,
    "cause": _STR_NULL,
    "impact": _STR_NULL,
    "trigger": _STR_NULL,
    "mitigation": _STR_NULL,
    "review_date": _STR_NULL,
    "probability": _STR_NULL,
    "impact_level": _STR_NULL,
    "risk_type": _STR_NULL,
}

SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["candidate_id"],
                "properties": ENRICH_PROPERTIES,
            },
        }
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "按 kind 补全字段，直接输出不做长推理。数字/日期/负责人须出自 evidence_quotes，未给出则省略，不改证据。"
    "每个输入 candidate_id 各返回一项（无新增字段也只返回 id）。只输出 {\"items\":[{\"candidate_id\":\"...\",...}]}。"
)
