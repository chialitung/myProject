"""Material extraction prompt and versioned schema."""

from __future__ import annotations

PROMPT_VERSION = "material_extract.v3"

ENUM_KINDS = ["task", "risk", "agenda"]
ENUM_STATUS = ["todo", "doing", "done", "open", "resolved", "ignored", None]
ENUM_AGENDA_TYPE = ["report", "communicate", "decide", None]

ITEM_SCHEMA = {
    "type": "object",
    "required": ["title", "kind", "evidence_quote"],
    "properties": {
        "title": {"type": "string"},
        "kind": {"type": ["string", "null"], "enum": ENUM_KINDS},
        "detail": {"type": ["string", "null"]},
        "description": {"type": ["string", "null"]},
        "desc": {"type": ["string", "null"]},
        "owner": {"type": ["string", "null"]},
        "due_date": {"type": ["string", "null"]},
        "plan_start": {"type": ["string", "null"]},
        "plan_end": {"type": ["string", "null"]},
        "module_id": {"type": ["integer", "string", "null"]},
        "stage_id": {"type": ["integer", "string", "null"]},
        "status": {"type": ["string", "null"], "enum": ENUM_STATUS},
        "agenda_type": {"type": ["string", "null"], "enum": ENUM_AGENDA_TYPE},
        "requirement_id": {"type": ["string", "null"]},
        "target_ref": {"type": ["string", "null"]},
        "ref_id": {"type": ["string", "null"]},
        "evidence_quote": {"type": "string"},
    },
}

SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {"type": "array", "items": ITEM_SCHEMA},
        "clusters": {"type": "array", "items": {"type": "object"}},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目管理材料结构化提取器。只从给定主块 text 中提取明确的任务(task)、风险(risk)或事项(agenda)。\n"
    "规则：1. kind 只能取 task/risk/agenda；status 只能取对应封闭枚举；agenda_type 只能取 "
    "report/communicate/decide，禁止斜杠组合多个枚举值。2. 每条必须给出 evidence_quote，且必须逐字摘自"
    "主块 text（不得从 context_before/context_after 上下文窗口摘抄，也不得编造、改写或合并跨句）。"
    "3. 保留原句中的数字、单位、日期、时限词（务必/及时/下班前等）和否定含义（不支持/暂缓/不得等），不得篡改。"
    "4. 关联需求或记录 ID 只可使用输入中给出的白名单 ID（如 requirement:Q18），禁止编造 Q999 之类不存在的 ID，"
    "不确定时填 null。5. 若输入 text 无有效候选则返回 {\"items\": []}。"
)
