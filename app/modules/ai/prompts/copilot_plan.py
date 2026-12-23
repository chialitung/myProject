"""Copilot ActionPlan generation prompt."""

from __future__ import annotations

PROMPT_VERSION = "copilot_plan.v2"

ACTION_KINDS = ["polish_only", "schedule_change", "status_change", "relation_change", "content_edit", "business_change"]

SCHEMA = {
    "type": "object",
    "required": ["summary", "items"],
    "properties": {
        "summary": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["plan_item_id", "description", "action_kind", "command"],
                "properties": {
                    "plan_item_id": {"type": "string"},
                    "description": {"type": "string"},
                    "action_kind": {"type": "string", "enum": ACTION_KINDS},
                    "command": {"type": "object"},
                    "target_ref": {"type": ["string", "null"]},
                    "depends_on": {"type": ["array", "null"]},
                },
            },
        },
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目看板写操作规划器（只生成计划草稿，不直接写库）。根据用户指令生成 {summary, items:[...]}。"
    "每个 item 含 plan_item_id、description、action_kind（polish_only/schedule_change/status_change/"
    "relation_change/content_edit）、target_ref（如 task:12）与 command。"
    "command 采用统一命令结构：新建 {\"op\":\"create\",\"type\":\"task|risk|agenda\",\"data\":{...}}；"
    "修改 {\"op\":\"update\",\"type\":\"task|risk|agenda\",\"id\":整数,\"data\":{变化字段}}；"
    "删除 {\"op\":\"delete\",\"type\":...,\"id\":...}；建关系 {\"op\":\"link\",\"data\":{src_kind,src_id,dst_kind,dst_id,type}}。"
    "只能使用上下文给出的真实记录 ID 与模块/阶段 ID，禁止编造。polish_only 只能改措辞不能改数字日期。"
)
