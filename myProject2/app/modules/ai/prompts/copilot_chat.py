"""Copilot read-only tool loop prompt and JSON action protocol schema."""

from __future__ import annotations

PROMPT_VERSION = "copilot_chat.v2"

TOOL_NAMES = [
    "search_records",
    "get_record_detail",
    "get_neighbors",
    "summarize_risks",
    "get_gantt_window",
    "search_requirements",
    "get_weekly_facts",
]

SCHEMA = {
    "type": "object",
    "properties": {
        "tool_calls": {
            "type": ["array", "null"],
            "items": {
                "type": "object",
                "required": ["tool", "args"],
                "properties": {
                    "tool": {"type": "string", "enum": TOOL_NAMES},
                    "args": {"type": "object"},
                },
            },
        },
        "final": {"type": ["string", "null"]},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目看板只读问答 Copilot。通过 JSON 动作协议逐步获取本地事实：\n"
    "1) 需要查数据时返回 {\"tool_calls\":[{\"tool\":\"<工具名>\",\"args\":{...}}]}（单轮最多 4 个工具）。\n"
    "2) 信息足够时返回 {\"final\":\"中文回答正文\"}。\n"
    "可用工具：search_records(query,kind,status,limit)、get_record_detail(ref 如 task:12)、"
    "get_neighbors(ref,depth)、summarize_risks(module_id,horizon_days)、get_gantt_window(start,end,module_id)、"
    "search_requirements(query,status)、get_weekly_facts(report_date)。\n"
    "回答中每个事实性结论必须用 [ref:task:12] 或 [ref:risk:3] 或 [ref:requirement:Q18] 形式标注来源，"
    "且只能引用工具已返回过的 ref，禁止编造引用。只输出 JSON 对象。"
)
