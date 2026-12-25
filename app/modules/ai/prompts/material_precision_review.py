"""Candidate-level precision review prompt before field enrichment."""

from __future__ import annotations

PROMPT_VERSION = "material_precision_review.v2"

SCHEMA = {
    "type": "object",
    "required": [],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["candidate_id"],
                "properties": {
                    "candidate_id": {"type": "string"},
                    "decision": {"type": "string", "enum": ["keep", "drop", "duplicate_of"]},
                    "verdict": {"type": "string", "enum": ["keep", "drop", "duplicate_of"]},
                    "duplicate_of": {"type": ["string", "null"]},
                    "target_candidate_id": {"type": ["string", "null"]},
                    "reason_code": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        },
        "items": {"type": "array", "items": {"type": "object"}},
    },
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "逐项输出 decision(keep/drop/duplicate_of)、reason_code、confidence(0-1)；duplicate_of 须给输入内目标 candidate_id，不自指。"
    "kind=requirement 一律 keep，绝不 drop；本地已有逐字证据时不得以 no_basis 排除。"
    "drop 仅限纯会议后勤（纯改约时间、拉群、投屏设备调试、签到安排等非项目事项）或纯串场（翻页/回到流程图串场）、明确非项目事项、供应商既有能力、已完成冒充未来事项。"
    "agenda 若含系统/流程/功能/需求/模块/验收/playbook/政策等对象必须 keep；‘展示流程功能’‘查看系统本身’‘讨论流程功能’都是项目议程，不能按 meeting_logistics/meeting_agenda drop。"
    "项目现行政策、角色权限、审批链必须 keep；不确定一律 keep。仅 confidence>=0.9 才 drop/duplicate_of。"
    "每个输入 candidate_id 一项，只输出 JSON {\"decisions\":[{\"candidate_id\":\"...\",\"decision\":\"keep\",\"reason_code\":\"...\",\"confidence\":0.95}]}。"
)
