"""Pure compound detection, selective policy and all-or-nothing atomic child validation."""

from __future__ import annotations

import re
from typing import Any

from app.modules.ai.adjudicator import KINDS, adjudicate_item
from app.modules.ai.evidence import find_evidence_span, normalize_text
from app.modules.ai.jsonutil import sha256_hex
from app.modules.ai.material_v5 import span_overlap_ratio
from app.modules.ai.prompts import material_atomic_split

_CONJ_RE = re.compile(r"同时|另外|并且|以及|分别|两项|两个|多个|并(?:完成|提交|支持|提供|确保|遵循|审批|核对|上线|通过)")
_VERB_RE = re.compile(r"完成|提交|支持|提供|确保|遵循|审批|核对|上线|通过|保留|归档|导出|校验")
_PROJECT_OBJECT_RE = re.compile(r"系统|工具|dashboard|playbook|功能|流程|模块|角色|权限", re.IGNORECASE)
_TASK_OBJECT_RE = re.compile(r"系统|工具|dashboard|playbook|功能|流程", re.IGNORECASE)
_NOISE_PARENT_RE = re.compile(
    r"投屏|建群|拉群|翻译|串场|翻页|下一页|演示|会议|已批准|已经批准|获批|已汇报|已经汇报|汇报过了|"
    r"保密提醒|保密宣贯|注意保密|强调保密|define阶段|开发排期",
    re.IGNORECASE,
)


def _confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if 0.0 <= val <= 1.0 else None


def _kind(cand: dict[str, Any]) -> str:
    return str((cand.get("data") or {}).get("kind") or cand.get("kind") or "")


def _parent_quotes_spans(parent: dict[str, Any]) -> tuple[list[str], list[tuple[int, int]]]:
    quotes: list[str] = []
    spans: list[tuple[int, int]] = []
    for ev in parent.get("evidences") or []:
        if not isinstance(ev, dict) or ev.get("verified") is False:
            continue
        q = ev.get("quote")
        if isinstance(q, str) and q.strip():
            quotes.append(q)
            if type(ev.get("start")) is int and type(ev.get("end")) is int:
                spans.append((ev["start"], ev["end"]))
    if not quotes and isinstance(parent.get("evidence_quote"), str) and parent["evidence_quote"]:
        quotes.append(parent["evidence_quote"])
    if not spans and type(parent.get("evidence_start")) is int and type(parent.get("evidence_end")) is int:
        spans.append((int(parent["evidence_start"]), int(parent["evidence_end"])))
    return list(dict.fromkeys(quotes)), spans


def is_suspected_compound(parent: dict[str, Any]) -> tuple[bool, str]:
    data = parent.get("data") or {}
    title = str(data.get("title") or parent.get("title") or "")
    quotes, _spans = _parent_quotes_spans(parent)
    if len(quotes) >= 2:
        return True, "multi_quote"
    joined = " ".join([title] + quotes)
    if ";" in joined or "；" in joined or any(q.count("。") >= 2 for q in quotes):
        return True, "separator_or_multi_sentence"
    if _CONJ_RE.search(joined) or len(_VERB_RE.findall(title)) >= 2:
        return True, "conjunction_or_multi_action"
    return False, "not_compound"


def selective_parent_policy(parent: dict[str, Any]) -> tuple[bool, str, int]:
    kind = _kind(parent)
    data = parent.get("data") or {}
    role = str(parent.get("fact_role") or data.get("fact_role") or "").strip().lower()
    text = f"{data.get('title') or parent.get('title') or ''} " + " ".join(_parent_quotes_spans(parent)[0])
    if role in ("completed_progress", "existing_capability"):
        return False, "completed_or_capability", 0
    if kind in ("agenda", "risk"):
        return False, "policy_agenda_or_risk", 0
    if kind not in ("requirement", "task"):
        return False, "policy_kind", 0
    if _NOISE_PARENT_RE.search(text):
        return False, "policy_noise", 0
    if kind == "task" and not _TASK_OBJECT_RE.search(text):
        return False, "policy_task_object", 0
    object_bonus = min(10, len(set(_PROJECT_OBJECT_RE.findall(text))) * 2)
    kind_score = 20 if kind == "requirement" else 10
    return True, "eligible", kind_score + object_bonus


def normalize_atomic_results(data: Any) -> list[dict[str, Any]]:
    raw_list = data if isinstance(data, list) else None
    if raw_list is None and isinstance(data, dict):
        for key in ("results", "groups", "items"):
            if isinstance(data.get(key), list):
                raw_list = data[key]
                break
    out: list[dict[str, Any]] = []
    for entry in raw_list or []:
        if not isinstance(entry, dict):
            continue
        cid = entry.get("candidate_id") or entry.get("parent_candidate_id")
        items = entry.get("items")
        if items is None:
            items = entry.get("atomic_items") if isinstance(entry.get("atomic_items"), list) else entry.get("children")
        if not isinstance(cid, str) or not cid.strip() or not isinstance(items, list):
            continue
        out.append({"candidate_id": cid.strip(), "confidence": entry.get("confidence"), "items": items})
    return out


def _child_project_signal(child: dict[str, Any]) -> bool:
    text = f"{child.get('title') or ''} " + " ".join(str(q) for q in (child.get("quotes") or []) if isinstance(q, str))
    return bool(_PROJECT_OBJECT_RE.search(text) or child.get("kind") == "requirement" and re.search(r"政策|权限|审批|约束|规则|流程", text))


def evaluate_atomic_group(
    parent: dict[str, Any],
    group: dict[str, Any],
    *,
    source_text: str,
    whitelist: dict[str, Any],
    precheck_fn: Any = None,
    requested_kinds: list[str] | None = None,
    document_type: str | None = None,
    policy: str = "all",
    priority_score: int = 0,
) -> tuple[list[dict[str, Any]] | None, str, dict[str, Any]]:
    meta: dict[str, Any] = {"children_filtered": 0, "value_score": 0.0, "priority_score": priority_score}
    conf = _confidence(group.get("confidence"))
    if conf is None or conf < 0.9:
        return None, "low_confidence", meta
    items = group.get("items") if isinstance(group.get("items"), list) else []
    if not 2 <= len(items) <= 5:
        return None, "count_out_of_range", meta

    kept_raw: list[dict[str, Any]] = []
    child_values: list[float] = []
    if policy == "selective":
        for raw in items:
            if not isinstance(raw, dict):
                return None, "invalid_child_shape", meta
            rel = raw.get("project_relevant")
            c_conf = _confidence(raw.get("child_confidence"))
            if rel is False and c_conf is not None and c_conf >= 0.9:
                meta["children_filtered"] += 1
                continue
            kept_raw.append(raw)
            base_val = c_conf if c_conf is not None else (0.75 if rel is True else 0.6)
            signal_bonus = 0.25 if rel is True else 0.0
            object_bonus = 0.15 if _child_project_signal(raw) else 0.0
            child_values.append(round(base_val + signal_bonus + object_bonus, 4))
        if len(kept_raw) < 2:
            return None, "only_one_high_value_child", meta
        if len(kept_raw) > 5:
            return None, "count_out_of_range", meta
        if len(kept_raw) >= 4 and not all(r.get("project_relevant") is True and _child_project_signal(r) for r in kept_raw):
            return None, "four_plus_without_clear_signal", meta
        meta["value_score"] = round(sum(child_values) / len(child_values) + priority_score / 100.0, 4)
    else:
        kept_raw = list(items)

    allowed_kinds = set(KINDS) & (set(requested_kinds) if requested_kinds is not None else set(KINDS))
    p_quotes, p_spans = _parent_quotes_spans(parent)
    if not p_quotes or not p_spans:
        return None, "unverified_parent", meta
    parent_norm_quotes = [normalize_text(q) for q in p_quotes]
    parent_id = str(parent.get("candidate_id") or "")
    group_id = "ag_" + sha256_hex(f"{parent_id}|{material_atomic_split.PROMPT_VERSION}")[:16]

    children: list[dict[str, Any]] = []
    for idx, raw in enumerate(kept_raw):
        kind = raw.get("kind")
        title = raw.get("title")
        quotes = raw.get("quotes")
        if kind not in allowed_kinds or not isinstance(title, str) or not title.strip():
            return None, "unknown_kind", meta
        if not isinstance(quotes, list) or not quotes or not all(isinstance(q, str) and q.strip() for q in quotes):
            return None, "invalid_child_evidence", meta
        clean_quotes = list(dict.fromkeys(quotes))[:4]
        for q in clean_quotes:
            span = find_evidence_span(source_text, q)
            if span is None:
                return None, "invalid_child_evidence", meta
            nq = normalize_text(q)
            in_parent_quote = any(nq and nq in pq for pq in parent_norm_quotes)
            overlaps_parent = any(span_overlap_ratio(span, ps) >= 0.5 for ps in p_spans)
            if not in_parent_quote and not overlaps_parent:
                return None, "quote_outside_parent", meta
        minimal = {
            "kind": kind, "title": title.strip(), "quotes": clean_quotes,
            "temporal": raw.get("temporal") if isinstance(raw.get("temporal"), str) else None,
            "certainty": raw.get("certainty") if raw.get("certainty") in ("confirmed", "suspected", "negated") else "confirmed",
            "fact_role": raw.get("fact_role") if isinstance(raw.get("fact_role"), str) else None,
        }
        cand = adjudicate_item(
            minimal, source_text=source_text, whitelist=whitelist, precheck_fn=precheck_fn,
            chunk_index=parent.get("chunk_index"), requested_kinds=sorted(allowed_kinds),
            abs_offset=0, force_explicit_origin=True, document_type=document_type,
            defer_requester_check=True,
        )
        evs = cand.get("evidences") or []
        if (
            cand.get("status") == "rejected" or cand.get("filtered_out")
            or cand.get("kind") not in allowed_kinds
            or not evs or not all(ev.get("verified") for ev in evs)
            or "evidence_not_found" in (cand.get("reason_codes") or [])
        ):
            return None, "invalid_child_evidence", meta
        cid = "cand_" + sha256_hex(f"{group_id}|{idx}|{title}|{clean_quotes[0]}")[:20]
        cand["candidate_id"] = cid
        cand["origin"] = "explicit"
        cand["atomic_parent_id"] = parent_id
        cand["atomic_group_id"] = group_id
        cand["atomic_index"] = idx
        children.append(cand)
    return children, "split", meta


def validate_atomic_group(
    parent: dict[str, Any],
    group: dict[str, Any],
    *,
    source_text: str,
    whitelist: dict[str, Any],
    precheck_fn: Any = None,
    requested_kinds: list[str] | None = None,
    document_type: str | None = None,
) -> tuple[list[dict[str, Any]] | None, str]:
    children, reason, _meta = evaluate_atomic_group(
        parent, group, source_text=source_text, whitelist=whitelist, precheck_fn=precheck_fn,
        requested_kinds=requested_kinds, document_type=document_type, policy="all",
    )
    return children, reason
