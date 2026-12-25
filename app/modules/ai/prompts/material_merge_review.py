"""In-cluster semantic duplicate/related/conflict review prompt."""

from __future__ import annotations

PROMPT_VERSION = "material_merge_review.v2"

VERDICTS = ["duplicate", "related", "conflict"]

SCHEMA = {
    "type": "object",
    "required": ["decisions"],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["cluster_id", "verdict"],
                "properties": {
                    "cluster_id": {"type": "string"},
                    "verdict": {"type": "string", "enum": VERDICTS},
                    "candidate_ids": {"type": ["array", "null"], "items": {"type": "string"}},
                    "conflict_fields": {"type": ["array", "null"], "items": {"type": "string"}},
                },
            },
        }
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "比较输入 groups 中同一 cluster_id 预分组内的候选，只在该组内部判断：\n"
    "- duplicate：同一类型、同一对象、同一行动或约束，可以合并。\n"
    "- related：相关但对象、时间、范围或行动不同，必须分开。\n"
    "- conflict：日期、数值、状态、负责人或结论不能同时成立。\n"
    "预分组已结合证据重叠、引语包含、共同事实和标题相似度，并提供 evidences 供核对。"
    "duplicate 时本地程序会把同一组候选坍缩为一条并保留全部 evidence_id，模型不得新增事实或改写原文字段。"
    "发现 conflict 时保留双方字段值和证据，不选择任何一方，并在 conflict_fields 列出冲突字段名"
    "（如 due_date/owner/status/priority/结论等）。不得跨 cluster_id 比较或合并。\n"
    "只返回 JSON 对象 {\"decisions\":[{\"cluster_id\":\"...\",\"verdict\":\"duplicate|related|conflict\","
    "\"candidate_ids\":[\"...\"],\"conflict_fields\":[\"...\"]}]}。无法判断的组可不返回。"
)
