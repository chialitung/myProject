"""Material extraction prompts and schemas for v5 minimal extraction and v4 compatibility."""

from __future__ import annotations

PROMPT_VERSION = "material_extract.v5"
V4_PROMPT_VERSION = "material_extract.v4"

ENUM_KINDS = ["requirement", "task", "risk", "agenda"]
ENUM_STATUS = [
    "todo", "doing", "done", "open", "resolved", "ignored",
    "review", "scheduled", "deferred", "discarded", None,
]
ENUM_AGENDA_TYPE = ["report", "communicate", "decide", None]
ENUM_OPERATION = ["create", "update", "link", None]
ENUM_ORIGIN = ["explicit", "inferred", None]
ENUM_CERTAINTY = ["confirmed", "suspected", "negated", None]

_STR_NULL = {"type": ["string", "null"]}
_STR_LIST = {"type": ["array", "null"], "items": {"type": "string"}}

_EVIDENCE_ITEM_SCHEMA = {
    "anyOf": [
        {"type": "string"},
        {
            "type": "object",
            "required": ["quote"],
            "properties": {"quote": {"type": "string"}},
        },
    ]
}

V5_PROPERTIES = {
    "kind": {"type": ["string", "null"], "enum": ENUM_KINDS},
    "title": {"type": "string"},
    "quotes": {"type": "array", "items": {"type": "string"}},
    "temporal": {"type": ["string", "null"]},
    "certainty": {"type": ["string", "null"], "enum": ENUM_CERTAINTY},
    "fact_role": {"type": ["string", "null"]},
}

ITEM_SCHEMA = {
    "type": "object",
    "required": ["kind", "title", "quotes", "temporal", "certainty", "fact_role"],
    "properties": V5_PROPERTIES,
}

SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": ITEM_SCHEMA}},
}
V5_SCHEMA = SCHEMA
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "仅输出 kind/title/quotes/temporal/certainty/fact_role。仅据 text 取证，kind 限 requested_kinds。"
    "requirement 是项目适用的期望、功能、规则、约束或验收目标（含现有政策/流程中本项目必须遵循的约束）。"
    "relevance 标签仅供参考，不能覆盖原文事实。\n"
    "quotes 为 text 逐字引语（1-4 条），不拼接。temporal: past/present/future/unspecified；certainty 按 schema。"
    "fact_role: new_requirement/action/explicit_risk/agenda/completed_progress/existing_capability/general_information。\n"
    "仅述标(bid)中的供应商产品既有能力排除：客户明确要求或项目约束是需求，供应商已支持/已具备/内置能力归 existing_capability，"
    "不得把现行 OPR 政策规则当无关。保留数字日期否定；无候选返回 {\"items\":[]}，只输出 JSON。"
)

V4_ITEM_SCHEMA = {
    "type": "object",
    "required": ["title", "kind"],
    "properties": {
        "title": {"type": "string"},
        "kind": {"type": ["string", "null"], "enum": ENUM_KINDS},
        "operation": {"type": ["string", "null"], "enum": ENUM_OPERATION},
        "origin": {"type": ["string", "null"], "enum": ENUM_ORIGIN},
        "certainty": {"type": ["string", "null"], "enum": ENUM_CERTAINTY},
        "detail": _STR_NULL,
        "description": _STR_NULL,
        "desc": _STR_NULL,
        "action": _STR_NULL,
        "deliverable": _STR_NULL,
        "result": _STR_NULL,
        "note": _STR_NULL,
        "owner": _STR_NULL,
        "due_date": _STR_NULL,
        "plan_start": _STR_NULL,
        "plan_end": _STR_NULL,
        "actual_date": _STR_NULL,
        "done_date": _STR_NULL,
        "module_id": {"type": ["integer", "string", "null"]},
        "stage_id": {"type": ["integer", "string", "null"]},
        "status": {"type": ["string", "null"], "enum": ENUM_STATUS},
        "agenda_type": {"type": ["string", "null"], "enum": ENUM_AGENDA_TYPE},
        "need_info": {"type": ["integer", "boolean", "null"]},
        "task_ids": {"type": ["array", "null"], "items": {"type": ["integer", "string"]}},
        "risk_ids": {"type": ["array", "null"], "items": {"type": ["integer", "string"]}},
        "requirement_id": _STR_NULL,
        "target_requirement_id": _STR_NULL,
        "target_ref": _STR_NULL,
        "ref_id": _STR_NULL,
        "related_id": _STR_NULL,
        "statement": _STR_NULL,
        "user_story": _STR_NULL,
        "requester": _STR_NULL,
        "proposed_at": _STR_NULL,
        "acceptance_criteria": _STR_LIST,
        "priority": _STR_NULL,
        "open_questions": _STR_LIST,
        "requirement_type": _STR_NULL,
        "req_type": _STR_NULL,
        "event": _STR_NULL,
        "cause": _STR_NULL,
        "impact": _STR_NULL,
        "trigger": _STR_NULL,
        "mitigation": _STR_NULL,
        "review_date": _STR_NULL,
        "probability": _STR_NULL,
        "impact_level": _STR_NULL,
        "risk_type": _STR_NULL,
        "reasoning": _STR_NULL,
        "evidences": {"type": ["array", "null"], "items": _EVIDENCE_ITEM_SCHEMA},
        "evidence_quote": _STR_NULL,
    },
}
V4_SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": V4_ITEM_SCHEMA}},
}
V4_SYSTEM_PROMPT = (
    "你是项目材料的证据抽取器。你的任务是提出候选，不是补全材料。\n"
    "输入包括：requested_kinds（或 kinds，本次允许输出的类型）、document_context（标题路径等消歧上下文）、"
    "text（主块正文，唯一允许抽取证据的正文）、context_before/context_after（仅用于理解指代，禁止作为证据来源）、"
    "allowed_requirement_ids（可关联的需求白名单 ID）。\n"
    "规则：\n"
    "1. kind 只能取 requested_kinds 范围内的 requirement/task/risk/agenda，未请求的类型一律不输出。"
    "requirement 表示期望、约束或验收目标；task 表示可执行行动；risk 表示不确定事件及其影响；"
    "agenda 表示汇报(report)、沟通(communicate)或决策(decide)事项。禁止斜杠组合枚举值。\n"
    "2. 每条候选必须给出 evidences 数组（元素为 {\"quote\": \"...\"} 或直接引语字符串），"
    "每条 quote 必须逐字摘自主块 text，不得拼接不相邻句子，不得从上下文窗口摘抄。兼容单条时可用 evidence_quote。\n"
    "3. 保留原文数字、单位、日期、时限词（务必/及时/下班前等）、条件、否定（不支持/暂缓/不得等）和不确定性措辞，不得篡改。\n"
    "4. 原文未提供的负责人、日期、优先级、验收标准、概率和影响等级一律填 null 或空数组，禁止用常识补全。\n"
    "5. operation 取 create/update/link（更新已有需求时 operation=update 并给 target_requirement_id 或 requirement_id）；"
    "origin 取 explicit/inferred；certainty 取 confirmed/suspected/negated。\n"
    "6. 推断风险必须设置 origin=inferred，并在 reasoning 给出简短触发逻辑、在 open_questions 给出待核查问题；"
    "被否定或仅提议未确认的内容不得改写成已决定事实（certainty 标 negated/suspected）。\n"
    "7. requirement 可用 statement/user_story/acceptance_criteria/priority/target_requirement_id/open_questions；"
    "requester/proposed_at 仅在原文明确给出时填写；"
    "task 可用 action/deliverable/owner/due_date/requirement_id；"
    "risk 可用 event/cause/impact/trigger/mitigation/review_date/desc。\n"
    "8. 关联需求 ID 只能使用 allowed_requirement_ids 中的白名单 ID，不确定填 null。"
    "status 只能取对应 kind 的封闭枚举（task: todo/doing/done；risk: open/resolved/ignored；"
    "agenda: open/done；requirement: review/scheduled/deferred/discarded）。\n"
    "9. 没有合格候选时返回 {\"items\": []}。只返回符合 RESPONSE_SCHEMA 的 JSON 对象。"
)

ITEM_VALIDATION_SCHEMA = {
    "type": "object",
    "required": ["kind", "title"],
    "properties": {
        **V4_ITEM_SCHEMA["properties"],
        **V5_PROPERTIES,
        "quotes": {"type": ["array", "null"], "items": {"type": "string"}},
    },
}
