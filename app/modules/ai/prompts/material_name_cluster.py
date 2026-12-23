"""Lightweight cluster naming prompt."""

from __future__ import annotations

PROMPT_VERSION = "material_name_cluster.v1"

SCHEMA = {
    "type": "object",
    "required": ["groups"],
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["cluster_id", "name"],
                "properties": {
                    "cluster_id": {"type": "string"},
                    "name": {"type": "string"},
                },
            },
        }
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是主题归纳助手。根据输入 groups 中每组已有候选标题，用不超过 20 字的中文短语为该组命名。"
    "只返回 JSON 对象 {\"groups\":[{\"cluster_id\":\"...\",\"name\":\"...\"}]}，cluster_id 必须原样返回，不要新增组。"
)
