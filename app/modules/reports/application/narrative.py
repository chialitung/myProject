"""Grounded weekly-report narrative orchestration (local template or LLM with 1 retry)."""

from __future__ import annotations

from collections.abc import Callable

from app.modules.ai.errors import AiDisabledError
from app.modules.reports.domain.facts import (
    SLOT_DEFINITIONS,
    build_slot_skeleton,
    find_ungrounded_numbers,
)

PROMPT_VERSION = "weekly-narrative-v1"
SLOT_OUTPUT_INSTRUCTIONS: dict[str, str] = {
    "overview": (
        "生成一句中文周报摘要标题，聚焦本期关键交付/待决策/风险，"
        "不超过80个汉字，不用Markdown/列表，不罗列全部KPI。"
    ),
    "progress": (
        "生成一句甘特图下方排期点评，概括阶段进展与后续重点，"
        "不超过80个汉字，不用Markdown/列表，不逐模块罗列。"
    ),
    "risks": "沿用原有风险与阻塞摘要行为（可含要点列表），不新增数字。",
    "next_plan": "沿用原有下周计划摘要行为（可含要点列表），不新增数字。",
}
SYSTEM_PROMPT = (
    "你是项目周报编辑。只能把输入事实骨架改写为流畅中文，不得新增或修改任何数字、日期、比例或事实。"
    "每个槽位必须严格遵循其 output_instruction 的句式、篇幅与排版要求。"
    "输出 JSON：{slots:[{slot_key, narrative_md, cited_fact_ids:[...]}]}。保留槽位原有含义，手改槽位不输出。"
)

RESPONSE_SCHEMA = {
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
        }
    },
}


def generate_narratives(
    facts: dict,
    slots: list[dict],
    llm_call: Callable[[str, dict, dict], dict] | None = None,
    *,
    model: str = "",
) -> dict:
    """Generate slot narratives. Skips edited_by_user slots; enforces grounded numbers.

    Returns {slots: [...], quality_review, ungrounded_numbers, model, prompt_version}.
    """
    ordered = list(slots)
    facts = {key: value for key, value in facts.items() if key != "gantt"}
    skeletons = {s["slot_key"]: build_slot_skeleton(s["slot_key"], facts) for s in ordered}
    for s in ordered:
        if "skeleton" in s and s["skeleton"]:
            skeletons[s["slot_key"]] = s["skeleton"]

    result_by_key: dict[str, dict] = {}
    for s in ordered:
        key = s["slot_key"]
        if s.get("edited_by_user"):
            result_by_key[key] = {
                "slot_key": key,
                "title": s.get("title") or dict(SLOT_DEFINITIONS).get(key, key),
                "narrative_md": s.get("narrative_md") or s.get("existing_narrative_md") or skeletons[key],
                "cited_fact_ids": s.get("cited_fact_ids") or [],
                "preserved_user_edit": True,
            }

    targets = [s for s in ordered if not s.get("edited_by_user")]
    if llm_call is None or not targets:
        for s in targets:
            key = s["slot_key"]
            result_by_key[key] = {
                "slot_key": key,
                "title": s.get("title") or dict(SLOT_DEFINITIONS).get(key, key),
                "narrative_md": skeletons[key],
                "cited_fact_ids": s.get("fact_ids") or [],
                "preserved_user_edit": False,
            }
        return {
            "slots": [result_by_key[s["slot_key"]] for s in ordered],
            "quality_review": "passed",
            "ungrounded_numbers": [],
            "model": model if llm_call is not None else "",
            "prompt_version": PROMPT_VERSION,
        }

    def payload_for(target_slots: list[dict], feedback: dict | None = None) -> dict:
        body = {
            "report_date": facts.get("report_date"),
            "business_date": facts.get("business_date"),
            "background": facts.get("report_context") or {},
            "metrics": facts.get("metrics", []),
            "slots": [
                {
                    "slot_key": s["slot_key"],
                    "title": s.get("title") or dict(SLOT_DEFINITIONS).get(s["slot_key"], s["slot_key"]),
                    "facts": s.get("facts") or facts,
                    "skeleton": skeletons[s["slot_key"]],
                    "output_instruction": SLOT_OUTPUT_INSTRUCTIONS.get(s["slot_key"], ""),
                }
                for s in target_slots
            ],
        }
        if feedback:
            body["correction_feedback"] = feedback
        return body

    def index_response(resp) -> dict[str, dict]:
        items = resp.get("slots") if isinstance(resp, dict) else None
        if not isinstance(items, list):
            return {}
        out: dict[str, dict] = {}
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("slot_key"), str) and isinstance(item.get("narrative_md"), str):
                out[item["slot_key"]] = item
        return out

    def check_slots(target_slots: list[dict], mapping: dict[str, dict]) -> tuple[dict[str, dict], dict[str, list[str]]]:
        ok: dict[str, dict] = {}
        bad: dict[str, list[str]] = {}
        for s in target_slots:
            key = s["slot_key"]
            cand = mapping.get(key)
            text = (cand or {}).get("narrative_md", "").strip()
            ungrounded = find_ungrounded_numbers(text, facts) if text else ["<empty_or_missing>"]
            if ungrounded:
                bad[key] = ungrounded
            else:
                ok[key] = {
                    "slot_key": key,
                    "title": s.get("title") or dict(SLOT_DEFINITIONS).get(key, key),
                    "narrative_md": text,
                    "cited_fact_ids": list((cand or {}).get("cited_fact_ids") or []),
                    "preserved_user_edit": False,
                }
        return ok, bad

    try:
        first_resp = llm_call(SYSTEM_PROMPT, payload_for(targets), RESPONSE_SCHEMA)
        first_ok, bad = check_slots(targets, index_response(first_resp))
    except AiDisabledError:
        raise
    except Exception:
        first_ok, bad = {}, {s["slot_key"]: ["<llm_error>"] for s in targets}

    ungrounded_summary: list[str] = []
    if bad:
        retry_targets = [s for s in targets if s["slot_key"] in bad]
        feedback = {k: v for k, v in bad.items()}
        try:
            second_resp = llm_call(SYSTEM_PROMPT, payload_for(retry_targets, feedback), RESPONSE_SCHEMA)
            retry_ok, still_bad = check_slots(retry_targets, index_response(second_resp))
        except AiDisabledError:
            raise
        except Exception:
            retry_ok, still_bad = {}, {s["slot_key"]: ["<llm_error>"] for s in retry_targets}
        for s in retry_targets:
            key = s["slot_key"]
            if key in retry_ok:
                first_ok[key] = retry_ok[key]
            else:
                for num in still_bad.get(key, bad[key]):
                    if num not in ungrounded_summary and num != "<llm_error>":
                        ungrounded_summary.append(num)
        bad = still_bad

    review = "review_required" if bad else "passed"
    for s in targets:
        key = s["slot_key"]
        if key in first_ok:
            result_by_key[key] = first_ok[key]
        else:
            result_by_key[key] = {
                "slot_key": key,
                "title": s.get("title") or dict(SLOT_DEFINITIONS).get(key, key),
                "narrative_md": skeletons[key],
                "cited_fact_ids": s.get("fact_ids") or [],
                "preserved_user_edit": False,
            }

    return {
        "slots": [result_by_key[s["slot_key"]] for s in ordered],
        "quality_review": review,
        "ungrounded_numbers": sorted(ungrounded_summary),
        "model": model,
        "prompt_version": PROMPT_VERSION,
    }
