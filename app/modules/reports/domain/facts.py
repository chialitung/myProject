"""Pure weekly-report fact helpers: skeletons, scope hash and grounded number checks."""

from __future__ import annotations

import hashlib
import json
import re

SLOT_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("overview", "总体概览"),
    ("progress", "模块进展"),
    ("risks", "风险与阻塞"),
    ("next_plan", "下周计划"),
)

_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_scope_hash(facts: dict) -> str:
    return hashlib.sha256(canonical_json(facts).encode("utf-8")).hexdigest()


def _norm_num(token: str) -> str:
    if "." in token:
        trimmed = token.rstrip("0").rstrip(".")
        return trimmed if trimmed else "0"
    return token.lstrip("0") or "0"


def allowed_numbers(facts: dict) -> set[str]:
    raw = json.dumps(facts, ensure_ascii=False, sort_keys=True)
    nums = {_norm_num(tok) for tok in _NUM_RE.findall(raw)}
    nums.update(str(n) for n in range(0, 32))
    return nums


def find_ungrounded_numbers(text: str, facts: dict) -> list[str]:
    allowed = allowed_numbers(facts)
    found: list[str] = []
    for tok in _NUM_RE.findall(text or ""):
        norm = _norm_num(tok)
        if norm not in allowed and norm not in found:
            found.append(norm)
    return found


def _metric_value(facts: dict, fact_id: str, default=0):
    for item in facts.get("metrics", []):
        if item.get("fact_id") == fact_id:
            return item.get("value", default)
    return default


def build_slot_skeleton(slot_key: str, facts: dict) -> str:
    biz = facts.get("business_date") or facts.get("report_date") or ""
    mod_count = _metric_value(facts, "F-MODULE-COUNT")
    stage_count = _metric_value(facts, "F-STAGE-COUNT")
    stage_done = _metric_value(facts, "F-STAGE-DONE")
    stage_blocked = _metric_value(facts, "F-STAGE-BLOCKED")
    avg_progress = _metric_value(facts, "F-AVG-PROGRESS")
    task_total = _metric_value(facts, "F-TASK-TOTAL")
    task_done = _metric_value(facts, "F-TASK-DONE")
    overdue = _metric_value(facts, "F-OVERDUE-COUNT")

    if slot_key == "overview":
        return (
            f"截至 {biz}，项目共 {mod_count} 个模块、{stage_count} 个阶段；"
            f"已完成阶段 {stage_done} 个，阻塞阶段 {stage_blocked} 个，平均进度 {avg_progress}%。"
            f"工作项共 {task_total} 项，已完成 {task_done} 项，逾期未关闭 {overdue} 项。"
        )
    if slot_key == "progress":
        lines = [
            f"据本期记录，{mod_count} 个模块的阶段平均进度为 {avg_progress}%，"
            f"已完成 {stage_done}/{stage_count} 个阶段。"
        ]
        ranked = sorted(
            facts.get("modules", []),
            key=lambda m: (-int(m.get("stage_blocked", 0)), -float(m.get("avg_progress", 0)), m.get("id", 0)),
        )[:8]
        for m in ranked:
            lines.append(
                f"- {m.get('name')}：阶段 {m.get('stage_done')}/{m.get('stage_count')} 已完成，"
                f"平均进度 {m.get('avg_progress')}%，阻塞 {m.get('stage_blocked')} 个。"
            )
        return "\n".join(lines)
    if slot_key == "risks":
        open_risks = facts.get("open_risks", [])
        risk_total = facts.get("open_risk_total", len(open_risks))
        lines = [f"当前未关闭风险 {risk_total} 项，逾期未关闭工作项 {overdue} 项，阻塞阶段 {stage_blocked} 个。"]
        for r in open_risks[:8]:
            due = r.get("due_date") or "未定"
            lines.append(f"- 风险 #{r.get('id')}「{r.get('title')}」负责人 {r.get('owner') or '未指定'}，期限 {due}。")
        if not open_risks:
            lines.append("- 当前无未关闭风险登记，继续关注逾期工作项与阻塞阶段。")
        return "\n".join(lines)
    if slot_key == "next_plan":
        upcoming = facts.get("next_tasks", [])
        due_stages = facts.get("upcoming_stages", [])
        next_total = facts.get("next_task_total", len(upcoming))
        up_stage_total = facts.get("upcoming_stage_total", len(due_stages))
        lines = [
            f"未来 7 天到期工作项 {next_total} 项，未来 14 天计划到期阶段 {up_stage_total} 个，"
            f"建议优先清理逾期项 {overdue} 项。"
        ]
        for t in upcoming[:8]:
            lines.append(f"- 工作项 #{t.get('id')}「{t.get('title')}」期限 {t.get('due_date')}，负责人 {t.get('owner') or '未指定'}。")
        return "\n".join(lines)
    return f"槽位 {slot_key}：参考指标模块 {mod_count} 个、阶段 {stage_count} 个。"


def build_slot_facts(slot_key: str, facts: dict) -> dict:
    skeleton = build_slot_skeleton(slot_key, facts)
    if slot_key == "overview":
        subset = {"metrics": facts.get("metrics", []), "business_date": facts.get("business_date")}
        fact_ids = [m["fact_id"] for m in facts.get("metrics", [])]
    elif slot_key == "progress":
        subset = {
            "modules": facts.get("modules", [])[:50],
            "metrics": [m for m in facts.get("metrics", []) if m.get("fact_id", "").startswith(("F-STAGE", "F-AVG", "F-MODULE"))],
        }
        fact_ids = [m["fact_id"] for m in subset["metrics"]]
    elif slot_key == "risks":
        subset = {
            "open_risks": facts.get("open_risks", [])[:20],
            "metrics": [m for m in facts.get("metrics", []) if m.get("fact_id") in ("F-RISK-OPEN", "F-OVERDUE-COUNT", "F-STAGE-BLOCKED")],
        }
        fact_ids = [m["fact_id"] for m in subset["metrics"]]
    else:
        subset = {
            "next_tasks": facts.get("next_tasks", [])[:20],
            "upcoming_stages": facts.get("upcoming_stages", [])[:20],
        }
        fact_ids = ["F-STAGE-COUNT", "F-OVERDUE-COUNT"]
    return {"slot_key": slot_key, "fact_ids": fact_ids, "facts": subset, "skeleton": skeleton}
