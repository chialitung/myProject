"""Compact single-pass recall prompt for missed project facts under coverage threshold."""

from __future__ import annotations

from app.modules.ai.prompts.material_extract import ITEM_SCHEMA

PROMPT_VERSION = "material_recall.v1"

SCHEMA = {
    "type": "object",
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": ITEM_SCHEMA}},
}
RESPONSE_SCHEMA = SCHEMA
response_schema = SCHEMA

SYSTEM_PROMPT = (
    "你是项目材料补漏器。text 为 chunk 原文，existing_candidates 是已抽到的标题与引语。只找 text 中遗漏、"
    "且未被 existing_candidates 覆盖的项目事实，禁止重复已有候选。\n"
    "仅输出 kind/title/quotes/temporal/certainty/fact_role，不输出详细字段或 origin，不做推断。"
    "kind 限 requested_kinds。quotes 为逐字摘自 text 的引语（1-4 条），不拼接、不改写、不取上下文。\n"
    "requirement 是项目适用的期望、功能、规则、约束或验收目标。特别强调：项目适用的现行政策、流程步骤、"
    "角色权限、审批链、运行频率、工具/数据约束都可以是 requirement，不要因它们描述既有政策或流程就漏掉。"
    "task 是未来行动，risk 是当前项目显式风险，agenda 是汇报/沟通/决策议题。\n"
    "述标文档只排除供应商产品既有能力（existing_capability）和一般知识/观点（general_information）；"
    "客户要求或项目约束不得排除。保留原文数字、日期、条件和否定。只返回遗漏项，无遗漏输出 {\"items\":[]}，只输出 JSON。"
)
