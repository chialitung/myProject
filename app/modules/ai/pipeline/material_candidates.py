"""Candidate comparison, merging, evidence adjudication and application mapping."""

from __future__ import annotations

import difflib
import json
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.adjudicator import (
    adjudicate_item,
    is_existing_capability_quote,
)
from app.modules.ai.evidence import make_evidence_id
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.material_v5 import (
    evidence_or_fact_related,
    same_atomic_group,
)

SPLIT_SIMILARITY_THRESHOLD = 0.78


def normalize_title_key(title: str) -> str:
    s = unicodedata.normalize("NFKC", str(title or "")).lower()
    for mod in ("请尽快", "请", "务必", "需要", "需", "尽快", "及时", "后续"):
        if s.startswith(mod):
            s = s[len(mod) :]
            break
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat.startswith("P") or cat.startswith("Z") or ch.isspace():
            continue
        out.append(ch)
    return "".join(out)


def canonical_key(cand: dict[str, Any]) -> str:
    data = cand.get("data") or {}
    title = data.get("title") or cand.get("title") or ""
    kind = data.get("kind") or cand.get("kind") or ""
    module_id = data.get("module_id")
    due_date = data.get("due_date")
    return f"{normalize_title_key(title)}|{kind}|{module_id or ''}|{due_date or ''}"


def merge_canonical(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: list[tuple[str, list[dict[str, Any]]]] = []
    for cand in candidates:
        if cand.get("status") == "rejected":
            continue
        key = canonical_key(cand)
        target = next(
            (
                i for i, (_k, bucket) in enumerate(buckets)
                if _k == key and all(not same_atomic_group(existing, cand) for existing in bucket)
            ),
            None,
        )
        if target is None:
            buckets.append((key, [cand]))
        else:
            buckets[target][1].append(cand)

    merged: list[dict[str, Any]] = []
    for _key, items in buckets:
        base = next((c for c in items if c.get("status") == "accepted"), items[0])
        out = dict(base)
        out["data"] = dict(base.get("data") or {})
        ev_list: list[dict] = []
        seen_ev_keys: set[Any] = set()
        reason_map: dict[str, dict] = {}
        for item in items:
            raw_evs = item.get("evidences") or [
                {"quote": item.get("evidence_quote"), "start": item.get("evidence_start"), "end": item.get("evidence_end")}
            ]
            for ev in raw_evs:
                q = ev.get("quote") if isinstance(ev, dict) else None
                if not q:
                    continue
                s, e = ev.get("start"), ev.get("end")
                ev_key = ev.get("evidence_id") or ("span", q, s, e)
                if ev_key in seen_ev_keys:
                    continue
                seen_ev_keys.add(ev_key)
                entry = dict(ev)
                if not entry.get("evidence_id") and isinstance(s, int) and isinstance(e, int):
                    entry["evidence_id"] = make_evidence_id(s, e, q)
                ev_list.append(entry)
            for r in item.get("reasons") or []:
                rc = r.get("code")
                if rc not in reason_map:
                    reason_map[rc] = dict(r)
        conflict_fields: list[str] = []
        for field in ("owner", "due_date", "plan_start", "plan_end", "status", "priority", "module_id", "requester"):
            vals = {json.dumps(c.get("data", {}).get(field), ensure_ascii=False, sort_keys=True)
                    for c in items if (c.get("data") or {}).get(field) is not None}
            if len(vals) > 1:
                conflict_fields.append(field)
        if conflict_fields:
            out["conflict_fields"] = sorted(set(out.get("conflict_fields") or []) | set(conflict_fields))
            rc = "fact_conflict"
            if rc not in reason_map:
                reason_map[rc] = {
                    "code": rc,
                    "severity": "warning",
                    "message": f"同标题候选存在字段冲突（{'、'.join(conflict_fields)}），请人工核对",
                }
        any_review = any(c.get("status") == "needs_review" for c in items) or bool(conflict_fields)
        grounded = {e["quote"] for e in ev_list if e.get("evidence_id")}
        ev_list = [e for e in ev_list if e.get("evidence_id") or e["quote"] not in grounded]
        out["evidences"] = ev_list
        out["evidence_quotes"] = [e["quote"] for e in ev_list]
        out["evidence_quote"] = ev_list[0]["quote"] if ev_list else out.get("evidence_quote")
        out["evidence_start"] = ev_list[0]["start"] if ev_list else out.get("evidence_start")
        out["evidence_end"] = ev_list[0]["end"] if ev_list else out.get("evidence_end")
        out["merged_count"] = len(items)
        out["reasons"] = list(reason_map.values())
        out["reason_codes"] = sorted({c for c in reason_map if c != "id_normalized"})
        if any_review and base.get("status") != "accepted":
            out["status"] = "needs_review"
            out["default_selected"] = False
        elif any_review and base.get("status") == "accepted":
            non_info_codes = [c for c in out["reason_codes"] if c != "id_normalized"]
            out["status"] = "needs_review" if non_info_codes else "accepted"
            out["default_selected"] = out["status"] == "accepted"
        if out.get("origin") == "inferred" or out.get("operation") in ("update", "link") or "manual_confirmation_required" in out["reason_codes"]:
            out["default_selected"] = False
            if out.get("status") == "accepted":
                out["status"] = "needs_review"
        if out.get("status") != "accepted":
            out["default_selected"] = False
        merged.append(out)
    return merged


_MERGE_VERDICT_RANK = {"related": 1, "duplicate": 2, "conflict": 3}


def apply_merge_review(
    candidates: list[dict[str, Any]],
    cluster_map: dict[str, list[int]],
    review_data: Any,
) -> dict[str, Any]:
    """Apply LLM duplicate/related/conflict verdicts strictly within existing clusters."""
    info: dict[str, Any] = {"applied": 0, "duplicates": 0, "related": 0, "conflicts": 0, "ignored": 0}
    if not isinstance(review_data, dict) or not isinstance(review_data.get("decisions"), list):
        return info

    assigned_rank: dict[int, int] = {}

    for decision in review_data["decisions"]:
        if not isinstance(decision, dict):
            info["ignored"] += 1
            continue
        cid = decision.get("cluster_id")
        verdict = decision.get("verdict") or decision.get("relation")
        if cid not in cluster_map or verdict not in _MERGE_VERDICT_RANK:
            info["ignored"] += 1
            continue
        member_indices = [i for i in cluster_map[cid] if 0 <= i < len(candidates)]
        raw_ids = decision.get("candidate_ids")
        if isinstance(raw_ids, list) and raw_ids:
            wanted = {x for x in raw_ids if isinstance(x, str)}
            targets = [i for i in member_indices if candidates[i].get("candidate_id") in wanted]
        else:
            targets = member_indices
        if len(targets) < 2 and verdict != "related":
            info["ignored"] += 1
            continue

        rank = _MERGE_VERDICT_RANK[verdict]
        applied_targets = [
            i for i in targets
            if assigned_rank.get(i, 0) < rank or (verdict == "duplicate" and assigned_rank.get(i, 0) == rank)
        ]
        if not applied_targets:
            continue

        if verdict == "duplicate":
            combined_evs: list[dict] = []
            seen_ev: set[Any] = set()
            for i in targets:
                for ev in candidates[i].get("evidences") or []:
                    q = ev.get("quote")
                    if not q:
                        continue
                    key = ev.get("evidence_id") or ("span", q, ev.get("start"), ev.get("end"))
                    if key not in seen_ev:
                        seen_ev.add(key)
                        combined_evs.append(dict(ev))
            for i in applied_targets:
                c = candidates[i]
                if assigned_rank.get(i, 0) <= rank:
                    c["merge_review"] = "duplicate"
                    assigned_rank[i] = max(assigned_rank.get(i, 0), rank)
                # Always union evidences on duplicate groups, never dropping existing ones
                existing_keys = {
                    (ev.get("evidence_id") or ("span", ev.get("quote"), ev.get("start"), ev.get("end")))
                    for ev in (c.get("evidences") or [])
                }
                merged_evs = list(c.get("evidences") or [])
                for ev in combined_evs:
                    k = ev.get("evidence_id") or ("span", ev.get("quote"), ev.get("start"), ev.get("end"))
                    if k not in existing_keys:
                        existing_keys.add(k)
                        merged_evs.append(dict(ev))
                c["evidences"] = merged_evs
                c["evidence_quotes"] = [ev["quote"] for ev in merged_evs if ev.get("quote")]
            info["duplicates"] += 1
        elif verdict == "related":
            for i in applied_targets:
                c = candidates[i]
                c["merge_review"] = "related"
                c["related_candidate_ids"] = [
                    candidates[j].get("candidate_id") for j in targets if j != i
                ]
                assigned_rank[i] = max(assigned_rank.get(i, 0), rank)
            info["related"] += 1
        else:
            cfields = [f for f in (decision.get("conflict_fields") or []) if isinstance(f, str)][:12]
            for i in applied_targets:
                c = candidates[i]
                if assigned_rank.get(i, 0) < rank:
                    c["merge_review"] = "conflict"
                    c["conflict_fields"] = list(dict.fromkeys(list(c.get("conflict_fields") or []) + cfields))
                    reasons = list(c.get("reasons") or [])
                    if not any(r.get("code") == "merge_conflict" for r in reasons):
                        reasons.append({
                            "code": "merge_conflict",
                            "severity": "warning",
                            "message": f"聚类内候选存在冲突字段（{ '、'.join(cfields) or '未指明' }），双方字段与证据均已保留，请人工核对",
                            "fields": cfields,
                        })
                    c["reasons"] = reasons
                    c["reason_codes"] = sorted(set(c.get("reason_codes") or []) | {"merge_conflict"})
                    assigned_rank[i] = rank
                c["status"] = "needs_review"
                c["default_selected"] = False
            info["conflicts"] += 1
        info["applied"] += 1
    return info


def _bigrams(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(max(1, len(text) - 1))} if text else set()


def title_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    seq = difflib.SequenceMatcher(None, a, b).ratio()
    ga, gb = _bigrams(a), _bigrams(b)
    jac = len(ga & gb) / len(ga | gb) if (ga or gb) else 0.0
    return max(seq, jac)


def assign_clusters(candidates: list[dict[str, Any]]) -> dict[str, list[int]]:
    n = len(candidates)
    for c in candidates:
        c["cluster_id"] = None
        c.pop("cluster_hint", None)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    keys = [normalize_title_key((c.get("data") or {}).get("title") or c.get("title") or "") for c in candidates]
    for i in range(n):
        for j in range(i + 1, n):
            ci, cj = candidates[i], candidates[j]
            if (ci.get("data") or {}).get("kind") != (cj.get("data") or {}).get("kind"):
                continue
            mi, mj = (ci.get("data") or {}).get("module_id"), (cj.get("data") or {}).get("module_id")
            if mi is not None and mj is not None and mi != mj:
                continue
            if same_atomic_group(ci, cj):
                continue
            if title_similarity(keys[i], keys[j]) >= SPLIT_SIMILARITY_THRESHOLD or evidence_or_fact_related(ci, cj):
                union(i, j)
    groups: dict[int, list[int]] = {}
    for idx in range(n):
        groups.setdefault(find(idx), []).append(idx)
    cluster_map: dict[str, list[int]] = {}
    cid_seq = 1
    for members in groups.values():
        if len(members) >= 2:
            cid = f"CL{cid_seq}"
            cid_seq += 1
            cluster_map[cid] = members
            for idx in members:
                candidates[idx]["cluster_id"] = cid
                candidates[idx]["cluster_hint"] = "疑似重复/相关候选，可在预览中合并"
    return cluster_map


def _candidate_fact_key(cand: dict[str, Any]) -> tuple:
    data = cand.get("data") or {}
    kind = data.get("kind") or cand.get("kind") or ""
    title = data.get("title") or cand.get("title") or ""
    return (str(kind), normalize_title_key(str(title)))


def _adjudicate_batch(
    raw_items: list,
    source_text: str,
    whitelist: dict,
    precheck_fn: Callable[[str, dict], dict] | None,
    abs_offset: int,
    *,
    requested_kinds: list[str] | None = None,
    chunk_index: int | None = None,
    force_explicit_origin: bool = True,
    document_type: str | None = None,
    defer_requester_check: bool = True,
) -> list[dict]:
    out = []
    for idx, item in enumerate(raw_items):
        try:
            cid_seed = f"{abs_offset}|{chunk_index}|{idx}|{canonical_json(item)}"
            cand = adjudicate_item(
                item,
                source_text=source_text,
                whitelist=whitelist,
                candidate_id=f"cand_{sha256_hex(cid_seed)[:20]}",
                precheck_fn=precheck_fn,
                chunk_index=chunk_index,
                requested_kinds=requested_kinds,
                abs_offset=abs_offset,
                force_explicit_origin=force_explicit_origin,
                document_type=document_type,
                defer_requester_check=defer_requester_check,
            )
            if cand.get("filtered_out"):
                continue
            ev_quotes = [ev.get("quote") for ev in (cand.get("evidences") or []) if isinstance(ev, dict)]
            if (
                cand.get("kind") == "requirement"
                and cand.get("fact_role") != "new_requirement"
                and any(is_existing_capability_quote(str(q or "")) for q in ev_quotes)
            ):
                continue
            out.append(cand)
        except Exception as exc:
            out.append({
                "candidate_id": f"cand_{uuid.uuid4().hex[:16]}",
                "status": "needs_review",
                "default_selected": False,
                "kind": None,
                "operation": "create",
                "origin": "explicit",
                "certainty": "confirmed",
                "title": f"候选解析异常 {type(exc).__name__}",
                "data": {},
                "evidence_quote": "",
                "evidences": [],
                "evidence_start": None,
                "evidence_end": None,
                "reasons": [{"code": "item_exception", "severity": "warning", "message": str(exc)[:120]}],
                "reason_codes": ["item_exception"],
                "normalized": False,
                "cluster_id": None,
                "chunk_index": chunk_index,
                "filtered_out": False,
            })
    return out


def _is_iso_day(value: Any) -> bool:
    if not isinstance(value, str) or len(value.strip()) < 10:
        return False
    from datetime import date

    try:
        date.fromisoformat(value.strip()[:10])
        return True
    except ValueError:
        return False


def compose_risk_description(data: dict[str, Any], fallback: str = "") -> str:
    lines: list[str] = []
    base = data.get("desc") or data.get("description")
    if isinstance(base, str) and base.strip():
        lines.append(base.strip())
    for label, key in (("风险事件", "event"), ("原因", "cause"), ("影响", "impact"), ("触发条件", "trigger")):
        val = data.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in "\n".join(lines):
            lines.append(f"{label}：{val.strip()}")
    return "\n".join(lines) if lines else fallback


def prepare_candidate_for_apply(candidate: dict, overrides: dict | None = None, db_path: Path | None = None) -> tuple[str, dict]:
    data = {k: v for k, v in (candidate.get("data") or {}).items() if v is not None}
    if overrides:
        for k, v in overrides.items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
    kind = data.get("kind") or candidate.get("kind")
    # Import decisions do not assign new items or move existing ones, even for old drafts.
    data.pop("module_id", None)
    data.pop("stage_id", None)
    if candidate.get("change_type") and data.get("operation", candidate.get("operation")) == "update":
        if "title" not in (overrides or {}):
            data.pop("title", None)
        return kind, data
    data.pop("evidence_quote", None)
    data.pop("cluster_id", None)
    data.pop("id", None)
    data.pop("target_ref", None)
    data.pop("ref_id", None)
    data.pop("related_id", None)
    if kind != "requirement":
        data.pop("requirement_id", None)
        data.pop("target_requirement_id", None)
    if kind == "risk":
        desc = compose_risk_description(data, str(data.get("title") or candidate.get("evidence_quote") or ""))
        data["desc"] = desc
        data.pop("description", None)
        if not data.get("action") and data.get("mitigation"):
            data["action"] = data["mitigation"]
        due = data.get("due") or data.get("review_date") or data.get("due_date")
        if _is_iso_day(due):
            data["due"] = due.strip()[:10]
        for k in ("event", "cause", "impact", "trigger", "mitigation", "review_date", "probability", "impact_level", "risk_type", "reasoning"):
            data.pop(k, None)
    if kind == "task":
        if not data.get("detail"):
            data["detail"] = str(candidate.get("evidence_quote") or data.get("title") or "")[:500]
        if not data.get("owner") or not data.get("due_date"):
            data.setdefault("need_info", 1)
        if not data.get("due_date"):
            data.pop("due_date", None)
    return str(kind or ""), data
