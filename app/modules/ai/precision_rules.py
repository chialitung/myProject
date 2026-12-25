"""High-confidence deterministic precision rules (no LLM, narrow allowlist patterns)."""

from __future__ import annotations

import copy
import re
from typing import Any

OUTCOME_KEEP_RE = re.compile(r"确保方向|决策|批准|验收|确认需求")
AGENDA_NARRATION_RE = re.compile(
    r"(快速过|目标与整体设计|五个步骤|五步流程|英语.{0,8}演示|英文.{0,8}演示|用英语.{0,6}演示|"
    r"playbook.{0,8}概览|介绍.{0,10}playbook.{0,10}目标|介绍.{0,6}playbook概览|"
    r"(今天|今日|本次|接下来|现在).{0,12}(介绍|讲解|演示|快速过|过一遍))",
    re.IGNORECASE,
)
EXPLICIT_LOGISTICS_RE = re.compile(r"(是否.{0,3}在忙|在不在忙|先投屏|踢掉|踢人)")
GENERIC_REQUIREMENT_RE = re.compile(
    r"(更科学地评估人员|确保关键岗位.{0,4}合适人选|完善人才发展计划.{0,4}IDP|"
    r"完善日常运营手册|人才理念嵌入|部门定位是)"
)


def _candidate_text(cand: dict[str, Any]) -> str:
    data = cand.get("data") or {}
    parts = [str(data.get("title") or cand.get("title") or ""), str(cand.get("evidence_quote") or "")]
    for ev in cand.get("evidences") or []:
        if isinstance(ev, dict) and ev.get("quote"):
            parts.append(str(ev["quote"]))
    return " ".join(parts)


def match_precision_rule(cand: dict[str, Any]) -> str | None:
    kind = str((cand.get("data") or {}).get("kind") or cand.get("kind") or "")
    text = _candidate_text(cand)
    if kind == "agenda" and not OUTCOME_KEEP_RE.search(text) and AGENDA_NARRATION_RE.search(text):
        return "agenda_current_meeting_narration"
    if kind in ("task", "agenda") and not OUTCOME_KEEP_RE.search(text) and EXPLICIT_LOGISTICS_RE.search(text):
        return "task_agenda_explicit_logistics"
    if kind == "requirement" and GENERIC_REQUIREMENT_RE.search(text):
        return "requirement_generic_non_deliverable_goal"
    return None


def apply_precision_rules(
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    by_reason: dict[str, int] = {}
    for c in candidates:
        rule = match_precision_rule(c)
        if rule is None:
            kept.append(c)
            continue
        item = copy.deepcopy(c)
        item["status"] = "rejected"
        item["default_selected"] = False
        item["filtered_out"] = True
        item["precision_rule"] = rule
        reasons = list(item.get("reasons") or [])
        reasons.append({
            "code": "precision_rule_drop",
            "rule_code": rule,
            "severity": "warning",
            "message": f"高置信确定性精度规则排除（{rule}），原文证据保留供人工追溯",
        })
        item["reasons"] = reasons
        item["reason_codes"] = sorted(set(item.get("reason_codes") or []) | {"precision_rule_drop"})
        dropped.append(item)
        by_reason[rule] = by_reason.get(rule, 0) + 1
    stats = {
        "enabled": True, "reviewed": len(candidates), "dropped": len(dropped),
        "kept": len(kept), "by_reason": by_reason, "llm_calls": 0,
    }
    return kept, dropped, stats
