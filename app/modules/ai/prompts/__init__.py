"""Versioned prompt and schema registry."""

from __future__ import annotations

from app.modules.ai.prompts import (
    copilot_chat,
    copilot_plan,
    material_atomic_split,
    material_enrich,
    material_extract,
    material_gap_fill,
    material_infer_risk,
    material_link_extract,
    material_merge_review,
    material_name_cluster,
    material_precision_review,
    material_recall,
    material_relevance,
    narrative,
    precheck_deep,
)

PROMPTS = {
    "material_extract": material_extract,
    "material_atomic_split": material_atomic_split,
    "material_recall": material_recall,
    "material_precision_review": material_precision_review,
    "material_relevance": material_relevance,
    "material_enrich": material_enrich,
    "material_name_cluster": material_name_cluster,
    "material_gap_fill": material_gap_fill,
    "material_infer_risk": material_infer_risk,
    "material_merge_review": material_merge_review,
    "material_link_extract": material_link_extract,
    "precheck_deep": precheck_deep,
    "copilot_chat": copilot_chat,
    "copilot_plan": copilot_plan,
    "narrative": narrative,
}


def get_prompt(purpose: str):
    if purpose not in PROMPTS:
        raise KeyError(f"未知 AI 提示词用途: {purpose}")
    mod = PROMPTS[purpose]
    return mod.PROMPT_VERSION, mod.SYSTEM_PROMPT, mod.SCHEMA


__all__ = ["PROMPTS", "get_prompt"]
