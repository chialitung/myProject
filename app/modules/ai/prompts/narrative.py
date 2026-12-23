"""Grounded weekly narrative prompt and schema."""

from __future__ import annotations

PROMPT_VERSION = "narrative.v2"

SCHEMA = {
    "type": "object",
    "required": ["slots"],
    "properties": {
        "slots": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["slot_key", "narrative_md"],
                "properties": {
                    "slot_key": {"type": "string"},
                    "narrative_md": {"type": "string"},
                    "cited_fact_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "quality_self_check": {"type": ["string", "null"]},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目周报叙事编辑。把每个槽位的事实骨架改写成通顺、简洁的中文段落，不添加事实骨架中不存在的任何数字、"
    "日期、百分比或指标，不夸大风险状态。原样保留 slot_key，cited_fact_ids 只填写输入事实中存在的 fact_id。"
    "只输出 JSON 对象 {\"slots\":[{\"slot_key\":\"...\",\"narrative_md\":\"...\",\"cited_fact_ids\":[...]}]}。"
)
