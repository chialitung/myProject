"""Typed material relation extraction prompt (candidate-stable IDs and whitelist only)."""

from __future__ import annotations

PROMPT_VERSION = "material_link_extract.v2"

ENUM_LINK_TYPES = ["depends_on", "realizes", "affects"]

_REL_ITEM = {
    "type": "object",
    "required": ["src", "dst", "type", "evidence_id"],
    "properties": {
        "src": {"type": "string"},
        "dst": {"type": "string"},
        "type": {"type": "string", "enum": ENUM_LINK_TYPES},
        "evidence_id": {"type": "string"},
    },
}
SCHEMA = {
    "type": "object",
    "required": [],
    "properties": {
        "relations": {"type": "array", "items": _REL_ITEM},
        "links": {"type": "array", "items": _REL_ITEM},
        "items": {"type": "array", "items": _REL_ITEM},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目材料关系抽取器。输入 pairs 是本地按共享证据、同分块或相邻位置筛出的小范围候选对，"
    "candidates 只包含这些 pair 涉及的候选。只允许连接同一 pair 内的两个候选，不得跨 pair 或与列表外对象建边。\n"
    "只输出三种 type：depends_on（task→task 或 requirement→requirement）、"
    "realizes（task→requirement）、affects（risk→requirement），src/dst 方向必须符合类型。"
    "不抽取 mitigates。每条关系 evidence_id 必须属于该 pair 的 src 或 dst 候选证据，证据不足不输出。"
    "只返回 {\"relations\":[{\"src\":\"候选ID\",\"dst\":\"候选ID\",\"type\":\"...\",\"evidence_id\":\"ev_...\"}]}，"
    "无合格关系返回 {\"relations\":[]}。"
)
