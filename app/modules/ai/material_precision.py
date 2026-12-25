"""Pure candidate precision review decisions, safety guards and evidence-union merge."""

from __future__ import annotations

import copy
import re
from typing import Any

from app.modules.ai.material_v5 import _combine_candidate_group

PRECISION_CONFIDENCE_THRESHOLD = 0.9
AGENDA_DROP_REASONS = frozenset({"meeting_logistics", "meeting_agenda"})
PROJECT_OBJECT_RE = re.compile(r"系统|流程|功能|需求|模块|验收|playbook|政策", re.IGNORECASE)
TRANSITION_PHRASE_RE = re.compile(r"串场|回到流程图|翻页|下一页|返回PPT|继续演示", re.IGNORECASE)
NO_BASIS_REASONS = frozenset({"no_basis", "no_evidence", "evidence_missing", "missing_basis", "ungrounded"})


def _has_valid_local_evidence(cand: dict[str, Any]) -> bool:
    if "evidence_not_found" in set(cand.get("reason_codes") or []):
        return False
    for ev in cand.get("evidences") or []:
        if isinstance(ev, dict) and ev.get("quote") and ev.get("verified") is not False:
            return True
    return False


def _drop_block_code(cand: dict[str, Any], entry: dict[str, Any]) -> str | None:
    data = cand.get("data") or {}
    kind = data.get("kind") or cand.get("kind")
    reason = str(entry.get("reason_code") or "").strip().lower()
    text = f"{data.get('title') or cand.get('title') or ''} {cand.get('evidence_quote') or ''} " + " ".join(
        str(ev.get("quote") or "") for ev in (cand.get("evidences") or []) if isinstance(ev, dict)
    )
    if (reason in NO_BASIS_REASONS or "no_basis" in reason) and _has_valid_local_evidence(cand):
        return "precision_no_basis_blocked"
    if kind == "requirement":
        return "precision_requirement_keep"
    if kind == "agenda" and reason in AGENDA_DROP_REASONS:
        if PROJECT_OBJECT_RE.search(text) and not TRANSITION_PHRASE_RE.search(text):
            return "precision_project_agenda_keep"
    return None


def _confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if 0.0 <= val <= 1.0 else None


def _raw_entries(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("decisions", "items", "results"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def normalize_precision_decisions(data: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in _raw_entries(data):
        if not isinstance(entry, dict):
            continue
        cid = entry.get("candidate_id")
        if not isinstance(cid, str) or not cid.strip():
            continue
        raw_dec = entry.get("decision", entry.get("verdict", entry.get("action")))
        dup_target = entry.get("duplicate_of") or entry.get("target_candidate_id") or entry.get("merge_into")
        dec = str(raw_dec or "").strip().lower()
        dec = {"merge": "duplicate_of", "duplicate": "duplicate_of", "retain": "keep"}.get(dec, dec)
        if not dec and isinstance(dup_target, str) and dup_target.strip():
            dec = "duplicate_of"
        if dec not in ("keep", "drop", "duplicate_of"):
            continue
        if dec == "duplicate_of" and (not isinstance(dup_target, str) or not dup_target.strip()):
            continue
        item: dict[str, Any] = {
            "candidate_id": cid.strip(),
            "decision": dec,
            "reason_code": str(entry.get("reason_code") or entry.get("reason") or f"precision_{dec}")[:80],
            "confidence": entry.get("confidence"),
        }
        if dec == "duplicate_of":
            item["duplicate_of"] = str(dup_target).strip()
        out.append(item)
    return out


def _append_reason(cand: dict[str, Any], code: str, message: str) -> None:
    reasons = list(cand.get("reasons") or [])
    if not any(r.get("code") == code for r in reasons):
        reasons.append({"code": code, "severity": "warning", "message": message})
    cand["reasons"] = reasons
    cand["reason_codes"] = sorted(set(cand.get("reason_codes") or []) | {code})


def _break_cycles(graph: dict[int, int]) -> tuple[dict[int, int], int]:
    g = dict(graph)
    removed = 0
    while True:
        cycle_nodes: set[int] = set()
        for start in sorted(g):
            path: list[int] = []
            pos_map: dict[int, int] = {}
            cur = start
            while cur in g and cur not in pos_map:
                pos_map[cur] = len(path)
                path.append(cur)
                cur = g[cur]
            if cur in pos_map:
                cycle_nodes = set(path[pos_map[cur]:])
                break
        if not cycle_nodes:
            return g, removed
        for node in cycle_nodes:
            if node in g:
                del g[node]
                removed += 1


def apply_precision_review(
    candidates: list[dict[str, Any]],
    review_data: Any,
    *,
    confidence_threshold: float = PRECISION_CONFIDENCE_THRESHOLD,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    threshold = float(confidence_threshold)
    entries = normalize_precision_decisions(review_data)
    cid_to_idx: dict[str, int] = {}
    for idx, c in enumerate(candidates):
        if isinstance(c, dict) and c.get("candidate_id") and str(c["candidate_id"]) not in cid_to_idx:
            cid_to_idx[str(c["candidate_id"])] = idx

    decisions: dict[int, dict[str, Any]] = {}
    errors = 0
    by_reason: dict[str, int] = {}
    for entry in entries:
        idx = cid_to_idx.get(entry["candidate_id"])
        if idx is None:
            errors += 1
            continue
        decisions[idx] = entry

    drop_indices: set[int] = set()
    protected_drops: dict[int, tuple[str, str]] = {}
    raw_edges: dict[int, int] = {}
    invalid_targets = 0
    for idx, entry in decisions.items():
        dec = entry["decision"]
        conf = _confidence(entry.get("confidence"))
        if conf is None or conf < threshold:
            continue
        if dec == "drop":
            block_code = _drop_block_code(candidates[idx], entry)
            if block_code:
                protected_drops[idx] = (block_code, str(entry["reason_code"]))
            else:
                drop_indices.add(idx)
        elif dec == "duplicate_of":
            tgt_idx = cid_to_idx.get(str(entry.get("duplicate_of") or ""))
            if tgt_idx is None or tgt_idx == idx or tgt_idx in drop_indices:
                invalid_targets += 1
                errors += 1
                by_reason["invalid_duplicate_target"] = by_reason.get("invalid_duplicate_target", 0) + 1
                continue
            raw_edges[idx] = tgt_idx

    # Remove targets scheduled for drop after building all edges, then break any cycles.
    for src in list(raw_edges):
        if raw_edges[src] in drop_indices or src in drop_indices:
            del raw_edges[src]
            invalid_targets += 1
            errors += 1
    graph, cycle_removed = _break_cycles(raw_edges)
    if cycle_removed:
        errors += cycle_removed
        by_reason["merge_cycle"] = by_reason.get("merge_cycle", 0) + cycle_removed

    parent = list(range(len(candidates)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for src, tgt in graph.items():
        union(src, tgt)

    components: dict[int, list[int]] = {}
    for idx in sorted(set(graph) | set(graph.values())):
        components.setdefault(find(idx), []).append(idx)
    rep_combined: dict[int, dict[str, Any]] = {}
    removed_nonrep: set[int] = set()
    merged_away = 0
    for members in components.values():
        if len(members) < 2:
            continue
        ordered = sorted(set(members), key=lambda i: (candidates[i].get("status") != "accepted", i))
        rep = ordered[0]
        merged_cand = _combine_candidate_group([candidates[i] for i in ordered])
        merged_cand["merge_review"] = "precision_duplicate"
        rep_combined[rep] = merged_cand
        for nonrep in ordered[1:]:
            removed_nonrep.add(nonrep)
        merged_away += len(ordered) - 1

    out: list[dict[str, Any]] = []
    dropped_items: list[dict[str, Any]] = []
    low_conf_kept = 0
    protected_kept = 0
    for idx, orig in enumerate(candidates):
        if idx in drop_indices:
            item = copy.deepcopy(orig)
            item["status"] = "rejected"
            item["default_selected"] = False
            item["precision_review"] = "drop"
            _append_reason(item, "precision_drop", f"精确率复核排除：{decisions[idx]['reason_code']}")
            dropped_items.append(item)
            by_reason[decisions[idx]["reason_code"]] = by_reason.get(decisions[idx]["reason_code"], 0) + 1
            continue
        if idx in removed_nonrep:
            if idx in decisions:
                rc = decisions[idx]["reason_code"]
                by_reason[rc] = by_reason.get(rc, 0) + 1
            continue
        if idx in rep_combined:
            item = rep_combined[idx]
        else:
            item = copy.deepcopy(orig)
        if idx in decisions:
            entry = decisions[idx]
            if entry["decision"] in ("drop", "duplicate_of"):
                conf = _confidence(entry.get("confidence"))
                if conf is None or conf < threshold:
                    item["status"] = "needs_review"
                    item["default_selected"] = False
                    item["precision_review"] = "low_confidence_keep"
                    _append_reason(item, "precision_low_confidence", f"精确率判断置信度不足，保留人工复核：{entry['reason_code']}")
                    low_conf_kept += 1
                    by_reason[entry["reason_code"]] = by_reason.get(entry["reason_code"], 0) + 1
        if idx in protected_drops:
            block_code, orig_reason = protected_drops[idx]
            item["status"] = "needs_review"
            item["default_selected"] = False
            item["precision_review"] = "protected_keep"
            _append_reason(item, block_code, f"安全规则拦截自动 drop，保留人工复核：{orig_reason}")
            protected_kept += 1
            by_reason[orig_reason] = by_reason.get(orig_reason, 0) + 1
        out.append(item)

    dropped_count = len(dropped_items)
    return out, {
        "reviewed": len(candidates),
        "dropped": dropped_count,
        "merged": merged_away,
        "kept": len(out),
        "errors": errors,
        "by_reason": by_reason,
        "low_confidence_kept": low_conf_kept,
        "protected_kept": protected_kept,
        "invalid_targets": invalid_targets,
        "dropped_items": dropped_items,
    }
