"""Atomic decomposition prompt for compound candidates before precision/enrichment."""

from __future__ import annotations

from app.modules.ai.prompts.material_extract import ITEM_SCHEMA

PROMPT_VERSION = "material_atomic_split.v2"

_CHILD_SCHEMA = {
    "type": "object",
    "required": [*ITEM_SCHEMA["required"], "project_relevant", "child_confidence"],
    "properties": {
        **ITEM_SCHEMA["properties"],
        "project_relevant": {"type": "boolean"},
        "child_confidence": {"type": "number"},
    },
}

_GROUP_SCHEMA = {
    "type": "object",
    "required": ["candidate_id", "confidence", "items"],
    "properties": {
        "candidate_id": {"type": "string"},
        "confidence": {"type": "number"},
        "items": {"type": "array", "items": _CHILD_SCHEMA},
    },
}

SCHEMA = {
    "type": "object",
    "required": [],
    "properties": {
        "results": {"type": "array", "items": _GROUP_SCHEMA},
        "items": {"type": "array", "items": _GROUP_SCHEMA},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "把确有多个独立事实的复合候选拆成 2-5 个原子子项（优先 2-3 个；4-5 个必须都有明确项目信号）；单一事实返回 1 个或保持。禁止第 6 个。"
    "每个 results 项含 candidate_id、confidence(0-1)、items；每个子项含 kind/title/quotes/temporal/certainty/fact_role，并增加 project_relevant(bool) 和 child_confidence(0-1)。"
    "split_policy=selective 时只处理输入给定的高价值父项；agenda/risk 不拆。"
    "project_relevant=true 用于现行政策、流程步骤、角色权限、审批链、工具/数据约束、明确系统/dashboard/playbook/功能流程事实；"
    "仅明确一般方法、会议演示串场、纯后勤、已完成状态才给 false；不确定给 true 或较低 child_confidence。"
    "kind 限 requested_kinds；quotes 逐字来自父候选 evidence_quotes 或可验证原文子串，不改写、不拼接、不新增事实、不推断。"
    "现行政策/权限约束可拆为 requirement；述标供应商既有能力不作项目需求。仅整体拆分有把握时 confidence>=0.9。"
    "只输出 JSON {\"results\":[{\"candidate_id\":\"...\",\"confidence\":0.95,\"items\":[{\"kind\":\"...\",\"title\":\"...\",\"quotes\":[\"...\"],\"temporal\":\"future\",\"certainty\":\"confirmed\",\"fact_role\":\"...\",\"project_relevant\":true,\"child_confidence\":0.9}]}]}。"
)
