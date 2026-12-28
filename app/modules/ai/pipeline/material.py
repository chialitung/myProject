"""Long-text material pipeline: semantic chunks, bounded asyncio, resplit, merge, clusters, gaps."""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.adjudicator import KINDS as EXTRACT_KINDS
from app.modules.ai.adjudicator import (
    adjudicate_item,
    counts_by_status,
    is_existing_capability_quote,
    load_whitelist,
)
from app.modules.ai.config import redact_secret
from app.modules.ai.errors import AiOutputInvalid, AiProviderError, BudgetExceededError
from app.modules.ai.evidence import find_deadline_words, make_evidence_id
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.material_atomic import (
    evaluate_atomic_group,
    is_suspected_compound,
    normalize_atomic_results,
    selective_parent_policy,
)
from app.modules.ai.material_history import record_analysis
from app.modules.ai.material_links import extract_material_links_with_llm
from app.modules.ai.material_precision import apply_precision_review, normalize_precision_decisions
from app.modules.ai.material_risk import infer_material_risks
from app.modules.ai.material_v5 import (
    EXTRACT_RELEVANCE_CATEGORIES,
    RELEVANCE_CATEGORIES,
    apply_chunk_relevance,
    apply_material_enrich,
    apply_semantic_merge_review,
    deduplicate_candidates,
    deduplicate_with_stats,
    deterministic_dedup,
    enrich_candidates,
    evidence_or_fact_related,
    has_high_signal,
    normalize_document_type,
    normalize_extraction_mode,
    normalize_relevance_category,
    normalize_relevance_policy,
    rule_classify_chunk,
    same_atomic_group,
    select_compact_recall_chunks,
    triage_document,
)
from app.modules.ai.precision_rules import apply_precision_rules
from app.modules.ai.prompts import (
    material_atomic_split,
    material_enrich,
    material_extract,
    material_gap_fill,
    material_merge_review,
    material_name_cluster,
    material_precision_review,
    material_recall,
    material_relevance,
)
from app.platform.db import engine

DEFAULT_MAX_TOKENS = 4096
MAX_TOKENS_CAP = 8192
SPLIT_SIMILARITY_THRESHOLD = 0.78

__all__ = [
    "Chunk", "chunk_material", "run_material_pipeline", "merge_canonical", "assign_clusters",
    "apply_merge_review", "deterministic_dedup", "deduplicate_candidates", "enrich_candidates",
    "triage_document", "apply_chunk_relevance", "select_compact_recall_chunks", "rule_classify_chunk", "has_high_signal",
    "RELEVANCE_CATEGORIES", "EXTRACT_RELEVANCE_CATEGORIES",
]

_ACTION_VERB_RE = re.compile(r"完成|上线|交付|发布|评审|验收|修复|推进|确认|提交|跟进|排查|部署|联调|回归")
_PARA_SPLIT_RE = re.compile(r"\n\s*\n")
_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]*|[。！？!?；;]+")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    context_before: str
    context_after: str
    start_offset: int
    end_offset: int
    heading_path: str = ""

    @property
    def step_key(self) -> str:
        return sha256_hex(self.text)


_HEADING_RE = re.compile(r"(?m)^(#{1,6})[ \t]+([^\n]+?)[ \t]*$")


def _heading_path_at(headings: list[tuple[int, int, str]], pos: int) -> str:
    stack: list[tuple[int, str]] = []
    for hpos, level, title in headings:
        if hpos > pos:
            break
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
    return " > ".join(t for _lvl, t in stack)


def _paragraph_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    cur_start: int | None = None
    cur_end: int = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        line_end = pos + len(line)
        is_break = not stripped or (stripped.startswith("#") and cur_start is not None)
        if is_break and cur_start is not None:
            spans.append((cur_start, cur_end))
            cur_start = None
        if stripped and cur_start is None:
            start = pos + (len(line) - len(line.lstrip()))
            cur_start = start
        if stripped:
            cur_end = pos + len(line.rstrip())
        pos = line_end
    if cur_start is not None and cur_end > cur_start:
        spans.append((cur_start, cur_end))
    return spans or [(0, len(text))] if text else []


def _sentence_spans(text: str, base: int) -> list[tuple[int, int]]:
    out = []
    for m in _SENTENCE_RE.finditer(text):
        s, e = base + m.start(), base + m.end()
        if text[m.start() : m.end()].strip():
            out.append((s, e))
    return out or [(base, base + len(text))]


def chunk_material(text: str, max_chars: int = 1200, *, hard_limit: bool = False) -> list[Chunk]:
    """V11 uses a sentence target. Layered extraction also bounds single unbroken sentences."""
    max_chars = max(20, int(max_chars))
    paras = _paragraph_spans(text)
    units: list[tuple[int, int]] = []
    for s, e in paras:
        if e - s > max_chars:
            sub = _sentence_spans(text[s:e], s)
            for left, right in sub:
                while hard_limit and right - left > max_chars:
                    end = left + max_chars
                    soft = list(re.finditer(r"[，,:：、\s]", text[left:end]))
                    if soft and soft[-1].end() >= max_chars // 3:
                        end = left + soft[-1].end()
                    units.append((left, end))
                    left = end
                units.append((left, right))
        else:
            units.append((s, e))
    # Pack units into main chunks (target size max_chars) while tracking individual paragraph windows
    groups: list[tuple[int, int]] = []
    gs: int | None = None
    ge: int = 0
    for s, e in units:
        if gs is None:
            gs, ge = s, e
        elif (e - gs) <= max_chars:
            ge = e
        else:
            groups.append((gs, ge))
            gs, ge = s, e
    if gs is not None and ge > gs:
        groups.append((gs, ge))

    headings = [(m.start(), len(m.group(1)), m.group(2).strip()) for m in _HEADING_RE.finditer(text)]
    chunks: list[Chunk] = []
    for idx, (s, e) in enumerate(groups):
        before = text[max(0, s - 300):s].rstrip()
        after = text[e:e + 300].lstrip()
        chunks.append(
            Chunk(
                index=idx,
                text=text[s:e],
                context_before=before,
                context_after=after,
                start_offset=s,
                end_offset=e,
                heading_path=_heading_path_at(headings, s),
            )
        )
    return chunks


def split_in_half_with_pos(text: str) -> tuple[tuple[str, int], tuple[str, int]] | None:
    if len(text.strip()) < 12:
        return None
    mid = len(text) // 2
    best_cut = None
    for m in re.finditer(r"\n+|[。！？!?；;]", text):
        cut = m.end()
        if abs(cut - mid) <= mid // 2 and (best_cut is None or abs(cut - mid) < abs(best_cut - mid)):
            best_cut = cut
    if best_cut is None:
        best_cut = mid
    if best_cut <= 0 or best_cut >= len(text):
        return None
    left = text[:best_cut]
    right = text[best_cut:]
    if not left.strip() or not right.strip():
        return None
    return (left, 0), (right, best_cut)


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


def find_uncovered_spans(text: str, candidates: list[dict[str, Any]], max_spans: int = 8) -> list[str]:
    spans: list[tuple[int, int]] = []
    for c in candidates:
        found_in_c = False
        for ev in c.get("evidences") or []:
            s, e = ev.get("start"), ev.get("end")
            if isinstance(s, int) and isinstance(e, int) and e > s:
                spans.append((s, e))
                found_in_c = True
        if not found_in_c:
            s, e = c.get("evidence_start"), c.get("evidence_end")
            if isinstance(s, int) and isinstance(e, int) and e > s:
                spans.append((s, e))
    uncovered: list[str] = []
    for m in _SENTENCE_RE.finditer(text):
        sent = m.group(0).strip()
        if len(sent) < 8:
            continue
        is_signal = (
            bool(re.search(r"\d", sent))
            or bool(find_deadline_words(sent))
            or bool(_ACTION_VERB_RE.search(sent))
            or any(w in sent for w in ("不得", "禁止", "暂缓", "风险", "需求"))
        )
        if not is_signal:
            continue
        s0, e0 = m.start(), m.end()
        overlap = sum(
            max(0, min(e0, be) - max(s0, bs)) for bs, be in spans
        )
        if overlap < (e0 - s0) * 0.5:
            uncovered.append(sent)
    return uncovered[:max_spans]


def emit_job_progress(
    db_path: str | Path,
    hub: Any,
    job_id: str,
    status: str,
    progress: float,
    message: str,
    *,
    persist_queue_progress: bool = True,
) -> None:
    now = datetime.now(UTC).isoformat()
    with engine.connection(db_path, readonly=True) as rconn:
        rev_row = rconn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()
        rev = int(rev_row[0]) if rev_row else 0
    payload = {
        "revision": rev,
        "scopes": ["job", "ai"],
        "ids": [job_id],
        "job_id": job_id,
        "status": status,
        "progress": round(max(0.0, min(1.0, float(progress))), 4),
        "progress_message": message,
        "message": message,
    }
    if hub is not None:
        hub.publish(payload, event="job", event_id=rev)
    conn = engine.connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if persist_queue_progress:
            conn.execute(
                "UPDATE job_queue SET progress = ?, progress_message = ?, updated_at = ? WHERE id = ?",
                (max(0.0, min(1.0, float(progress))), message, now, job_id),
            )
        conn.execute(
            "INSERT INTO outbox_events (topic, payload_json, created_at) VALUES ('job.changed', ?, ?)",
            (json.dumps(payload, ensure_ascii=False), now),
        )
        conn.commit()
    finally:
        conn.close()


def _read_step(db_path: str | Path, job_id: str, step_key: str, input_hash: str) -> dict | None:
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT status, input_hash, result_json FROM ai_job_steps WHERE job_id = ? AND step_key = ?",
            (job_id, step_key),
        ).fetchone()
    if row and row[0] == "succeeded" and row[1] == input_hash and row[2]:
        try:
            return json.loads(row[2])
        except ValueError:
            return None
    return None


def _write_step(
    db_path: str | Path,
    job_id: str,
    step_key: str,
    status: str,
    input_hash: str,
    result: dict | None = None,
    error: dict | None = None,
) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO ai_job_steps "
            "(job_id, step_key, status, input_hash, attempt, result_json, error_json, updated_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT(job_id, step_key) DO UPDATE SET status = excluded.status, "
            "input_hash = excluded.input_hash, attempt = ai_job_steps.attempt + 1, "
            "result_json = excluded.result_json, error_json = excluded.error_json, updated_at = excluded.updated_at",
            (
                job_id, step_key, status, input_hash,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                json.dumps(error, ensure_ascii=False) if error is not None else None,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _parse_relevance_labels(data: Any, batch: list[Chunk]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    if not isinstance(data, dict):
        return out
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raw_items = next(
            (data[k] for k in ("chunks", "results") if isinstance(data.get(k), list)),
            [],
        )
    valid_indices = {c.index for c in batch}
    for pos, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            continue
        categories: list[str] = []
        raw_cats = entry.get("categories")
        if isinstance(raw_cats, list):
            for item in raw_cats:
                cat = normalize_relevance_category(item)
                if cat in RELEVANCE_CATEGORIES and cat not in categories:
                    categories.append(cat)
        legacy_cat = normalize_relevance_category(entry.get("category") or entry.get("label") or entry.get("type"))
        if legacy_cat in RELEVANCE_CATEGORIES and legacy_cat not in categories:
            categories.append(legacy_cat)
        raw_pip = entry.get("project_item_present")
        has_pip = type(raw_pip) is bool
        if not categories and not has_pip:
            continue
        raw_idx = None
        has_id = False
        for key in ("chunk_index", "index", "id", "chunk_id"):
            if key in entry:
                raw_idx = entry[key]
                has_id = True
                break
        if not has_id:
            idx = batch[pos].index if pos < len(batch) else -1
        else:
            try:
                idx = int(raw_idx)
            except (TypeError, ValueError):
                continue
        if idx not in valid_indices:
            continue
        label: dict[str, Any] = {"categories": categories, "category": categories[0] if categories else None}
        if has_pip:
            label["project_item_present"] = raw_pip
        if "confidence" in entry:
            label["confidence"] = entry["confidence"]
        out[idx] = label
    return out


def _relevance_llm_labels(
    chunks: list[Chunk],
    *,
    gateway: AiGateway,
    job_id: str,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
    budget_state: dict[str, Any],
) -> tuple[dict[int, Any], dict[str, Any]]:
    labels: dict[int, dict[str, Any]] = {}
    info: dict[str, Any] = {
        "attempted": bool(chunks), "batches": 0, "llm_calls": 0, "failed_batches": 0,
        "batch_size": max(1, int(batch_size or 8)), "retries": 0, "retry_errors": 0,
        "length_responses": 0, "incomplete_before_retry": 0,
    }
    bs = info["batch_size"]
    timeout = max(30.0, float(timeout_s or 30.0))

    def tokens_for(count: int) -> int:
        return min(MAX_TOKENS_CAP, max(2048, int(count) * 256))

    def invoke(targets: list[Chunk], cur_tokens: int, is_retry: bool):
        payload_items = [
            {"chunk_index": c.index, "heading_path": c.heading_path, "text": c.text[:220]}
            for c in targets
        ]
        req = LlmRequest(
            purpose="material_relevance",
            prompt_version=material_relevance.PROMPT_VERSION,
            system_prompt=material_relevance.SYSTEM_PROMPT + (
                "\n上次输出被截断或不完整，本次只输出每个指定 chunk_index 的一行分类。" if is_retry else ""
            ),
            user_payload={"items": payload_items, "format_retry": True} if is_retry else {"items": payload_items},
            response_schema=material_relevance.SCHEMA,
            max_tokens=max(2048, int(cur_tokens)),
            timeout_s=timeout,
            job_id=job_id,
            step_key=sha256_hex(canonical_json({"items": payload_items, "retry": is_retry}))[:20],
            allow_external=allow_external,
        )
        return gateway.complete_structured(req)

    for start in range(0, len(chunks), bs):
        if budget_state["paused"]:
            break
        batch = chunks[start:start + bs]
        info["batches"] += 1
        batch_labels: dict[int, dict[str, Any]] = {}
        initial_failed = False
        length_hit = False
        try:
            res = invoke(batch, tokens_for(len(batch)), False)
            info["llm_calls"] += 1
            length_hit = res.finish_reason == "length"
            if length_hit:
                info["length_responses"] += 1
            batch_labels.update(_parse_relevance_labels(res.data, batch))
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            info["failed_batches"] += 1
            info["error"] = "BudgetExceededError"
            labels.update(batch_labels)
            break
        except Exception as exc:
            initial_failed = True
            info.setdefault("errors", []).append(type(exc).__name__)

        missing = [c for c in batch if c.index not in batch_labels]
        info["incomplete_before_retry"] += len(missing)
        need_retry = initial_failed or length_hit or bool(missing)
        retry_failed = False
        if need_retry and not budget_state["paused"]:
            targets = missing or batch
            retry_tokens = min(MAX_TOKENS_CAP, max(2048, tokens_for(len(targets)) * 2))
            info["retries"] += 1
            try:
                rres = invoke(targets, retry_tokens, True)
                info["llm_calls"] += 1
                if rres.finish_reason == "length":
                    info["length_responses"] += 1
                batch_labels.update(_parse_relevance_labels(rres.data, targets))
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                retry_failed = True
                info["error"] = "BudgetExceededError"
            except Exception as exc:
                retry_failed = True
                info["retry_errors"] += 1
                info.setdefault("errors", []).append(type(exc).__name__)

        final_missing = [c for c in batch if c.index not in batch_labels]
        if final_missing and (initial_failed or retry_failed):
            info["failed_batches"] += 1
        labels.update(batch_labels)

    return labels, info


def _enrich_tokens_for(count: int) -> int:
    return min(MAX_TOKENS_CAP, max(3072, int(count) * 1024))


def _enrich_batches(
    candidates: list[dict[str, Any]],
    *,
    source_text: str,
    gateway: AiGateway,
    whitelist: dict[str, Any],
    job_id: str,
    max_tokens: int,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from app.modules.ai.material_v5 import ENRICH_FIELDS_BY_KIND

    targets = [
        c for c in candidates
        if str((c.get("data") or {}).get("kind") or c.get("kind") or "") in ENRICH_FIELDS_BY_KIND
        and c.get("status") != "rejected"
        and bool(c.get("evidence_quote") or c.get("evidences"))
        and "evidence_not_found" not in (c.get("reason_codes") or [])
    ]
    bs = max(1, min(20, int(batch_size or 5)))
    timeout = max(60.0, float(timeout_s or 60.0))
    stats: dict[str, Any] = {
        "enabled": True, "attempted": bool(targets), "batch_size": bs,
        "max_tokens": _enrich_tokens_for(min(bs, max(1, len(targets)))),
        "batches": 0, "retry_calls": 0, "failed_batches": 0,
        "candidates_total": len(targets), "eligible": len(targets),
        "received": 0, "matched_candidates": 0, "candidates_enriched": 0,
        "fields_applied": 0, "fields_rejected": 0, "needs_review": 0,
        "length_responses": 0, "retries": 0, "incomplete": 0,
        "incomplete_before_retry": 0, "failed": 0,
    }
    work = list(candidates)
    pos_by_id = {c.get("candidate_id"): i for i, c in enumerate(work)}
    returned_ids: set[str] = set()
    budget_paused = False
    all_props = material_enrich.SCHEMA["properties"]["items"]["items"]["properties"]

    def call_and_apply(sub: list[dict[str, Any]], is_retry: bool, tag: str) -> tuple[set[str], bool, bool]:
        nonlocal budget_paused
        if not sub or budget_paused:
            return set(), False, False
        payload_candidates = []
        for c in sub:
            data = c.get("data") or {}
            quotes = [
                ev.get("quote") for ev in (c.get("evidences") or [])
                if isinstance(ev, dict) and ev.get("quote")
            ]
            if not quotes and c.get("evidence_quote"):
                quotes = [c["evidence_quote"]]
            entry_payload: dict[str, Any] = {
                "candidate_id": c.get("candidate_id"),
                "kind": data.get("kind") or c.get("kind"),
                "title": str(data.get("title") or c.get("title") or "")[:40],
                "evidence_quotes": list(dict.fromkeys(quotes))[:3],
            }
            current_fields = {
                k: v for k, v in data.items()
                if k in ("owner", "due_date", "requester", "priority", "status") and v is not None
            }
            if current_fields:
                entry_payload["current_fields"] = current_fields
            payload_candidates.append(entry_payload)
        allowed_props: set[str] = set()
        for item in payload_candidates:
            allowed_props |= ENRICH_FIELDS_BY_KIND.get(str(item.get("kind") or ""), frozenset())
        item_props = {"candidate_id": all_props["candidate_id"]}
        item_props.update({k: all_props[k] for k in sorted(allowed_props) if k in all_props})
        batch_schema = {
            "type": "object", "required": ["items"],
            "properties": {
                "items": {
                    "type": "array",
                    "items": {"type": "object", "required": ["candidate_id"], "properties": item_props},
                }
            },
        }
        req = LlmRequest(
            purpose="material_enrich",
            prompt_version=material_enrich.PROMPT_VERSION,
            system_prompt=material_enrich.SYSTEM_PROMPT + (
                "\n仅补指定缺失 candidate_id，直接输出字段。" if is_retry else ""
            ),
            user_payload={"candidates": payload_candidates, "format_retry": True} if is_retry else {"candidates": payload_candidates},
            response_schema=batch_schema,
            max_tokens=_enrich_tokens_for(len(sub)),
            timeout_s=timeout,
            job_id=job_id,
            step_key=f"enrich_{tag}",
            allow_external=allow_external,
        )
        try:
            res = gateway.complete_structured(req)
        except BudgetExceededError as exc:
            budget_paused = True
            stats["budget_paused"] = True
            stats["budget_details"] = exc.details
            stats.setdefault("errors", []).append("BudgetExceededError")
            return set(), False, False
        except Exception as exc:
            stats.setdefault("errors", []).append(type(exc).__name__)
            return set(), False, True

        length_hit = res.finish_reason == "length"
        if length_hit:
            stats["length_responses"] += 1
        data = res.data if isinstance(res.data, dict) else {}
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            raw_items = data.get("results") if isinstance(data.get("results"), list) else []
        wanted_ids = {str(c.get("candidate_id")) for c in sub}
        merged_entries: dict[str, dict[str, Any]] = {}
        for entry in raw_items:
            if not isinstance(entry, dict) or entry.get("candidate_id") not in wanted_ids:
                continue
            cid = str(entry["candidate_id"])
            dest = merged_entries.setdefault(cid, {"candidate_id": cid})
            for k, v in entry.items():
                if k != "candidate_id" and v not in (None, "", []) and k not in dest:
                    dest[k] = v

        current_sub = [work[pos_by_id[str(c["candidate_id"])]] for c in sub]
        updated, part = apply_material_enrich(
            current_sub, {"items": list(merged_entries.values())},
            source_text=source_text, whitelist=whitelist,
        )
        for idx_in_sub, c in enumerate(sub):
            work[pos_by_id[str(c["candidate_id"])]] = updated[idx_in_sub]
        for key in ("matched_candidates", "candidates_enriched", "fields_applied", "fields_rejected", "needs_review"):
            stats[key] += int(part.get(key) or 0)
        now_ids = set(merged_entries.keys())
        returned_ids.update(now_ids)
        return now_ids, True, length_hit

    for start in range(0, len(targets), bs):
        if budget_paused:
            break
        batch = targets[start:start + bs]
        stats["batches"] += 1
        tag_base = sha256_hex(canonical_json([c.get("candidate_id") for c in batch]))[:12]
        _now_ids, initial_ok, initial_len = call_and_apply(batch, False, tag_base)
        missing = [c for c in batch if str(c.get("candidate_id")) not in returned_ids]
        stats["incomplete_before_retry"] += len(missing)
        retry_bs = max(1, (len(batch) + 1) // 2)
        if (initial_len or missing) and not budget_paused:
            for r_start in range(0, len(missing), retry_bs):
                sub = missing[r_start:r_start + retry_bs]
                stats["retries"] += 1
                stats["retry_calls"] += 1
                __ids, ok, _len = call_and_apply(sub, True, f"{tag_base}_r{stats['retries']}")
                if not ok and budget_paused:
                    break
        final_missing = [c for c in batch if str(c.get("candidate_id")) not in returned_ids]
        if final_missing or not initial_ok:
            stats["failed_batches"] += 1

    remaining_missing = [c for c in targets if str(c.get("candidate_id")) not in returned_ids]
    stats["received"] = len(returned_ids)
    stats["incomplete"] = len(remaining_missing)
    stats["failed"] = len(remaining_missing)
    if remaining_missing and stats["failed_batches"] == 0:
        stats["failed_batches"] = 1
    return work, stats


def _atomic_split_batches(
    candidates: list[dict[str, Any]],
    *,
    source_text: str,
    document_type: str,
    whitelist: dict[str, Any],
    precheck_fn: Callable[[str, dict], dict] | None,
    requested_kinds: list[str],
    db_path: Path,
    gateway: AiGateway,
    job_id: str,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
    budget_state: dict[str, Any],
    check_cancel: Callable[[], None],
    policy: str = "all",
    max_parents: int = 8,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import inspect

    from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
    from app.platform.jobs.runner import JobCancelled

    bs = max(1, min(5, int(batch_size or 4)))
    suspected: list[tuple[int, dict[str, Any]]] = []
    non_compound_reasons: dict[str, str] = {}
    policy_priorities: dict[str, int] = {}
    skipped_by_policy = 0
    for idx, c in enumerate(candidates):
        cid = str(c.get("candidate_id") or "")
        if policy == "selective":
            eligible, p_reason, prio = selective_parent_policy(c)
            if not eligible:
                if cid:
                    non_compound_reasons[cid] = p_reason
                skipped_by_policy += 1
                continue
            policy_priorities[cid] = prio
        is_comp, reason = is_suspected_compound(c)
        if is_comp and cid:
            suspected.append((idx, c))
        elif cid:
            non_compound_reasons[cid] = reason

    run_stats: dict[str, Any] = {
        "batches": 0, "llm_calls": 0, "retries": 0, "cache_hits": 0,
        "errors": 0, "budget_paused": False, "errors_by_type": {},
    }
    groups_by_parent: dict[str, dict[str, Any]] = {}
    try:
        supports_attempts = "max_attempts" in inspect.signature(gateway.complete_structured).parameters
    except (TypeError, ValueError):
        supports_attempts = False
    control_errors = (JobCancelled, AiDisabledError, ExternalConsentRequired)

    def summaries_for(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in items:
            data = c.get("data") or {}
            quotes = [str(ev.get("quote")) for ev in (c.get("evidences") or []) if isinstance(ev, dict) and ev.get("quote")][:6]
            if not quotes and c.get("evidence_quote"):
                quotes = [str(c["evidence_quote"])]
            out.append({
                "candidate_id": str(c.get("candidate_id")),
                "title": str(data.get("title") or c.get("title") or "")[:120],
                "kind": str(data.get("kind") or c.get("kind") or ""),
                "evidence_quotes": quotes,
                "document_type": document_type,
            })
        return out

    def invoke(sub_summaries: list[dict[str, Any]], is_retry: bool, step_key: str):
        payload: dict[str, Any] = {
            "document_type": document_type, "requested_kinds": requested_kinds,
            "split_policy": policy, "candidates": sub_summaries,
        }
        if is_retry:
            payload["format_retry"] = True
            payload["retry_id"] = uuid.uuid4().hex[:12]
        req = LlmRequest(
            purpose="material_atomic_split",
            prompt_version=material_atomic_split.PROMPT_VERSION,
            system_prompt=material_atomic_split.SYSTEM_PROMPT + (
                "\n上次缺候选或格式错误，本次仅为指定 candidate_id 输出合法 results JSON。" if is_retry else ""
            ),
            user_payload=payload,
            response_schema=material_atomic_split.SCHEMA,
            max_tokens=min(MAX_TOKENS_CAP, max(2048, len(sub_summaries) * 1024)),
            timeout_s=max(60.0, float(timeout_s or 60.0)),
            job_id=job_id,
            step_key=step_key,
            allow_external=allow_external,
        )
        if supports_attempts:
            return gateway.complete_structured(req, max_attempts=1)
        return gateway.complete_structured(req)

    for start in range(0, len(suspected), bs):
        check_cancel()
        if budget_state["paused"]:
            break
        batch = [c for _idx, c in suspected[start:start + bs]]
        run_stats["batches"] += 1
        summaries = summaries_for(batch)
        parent_ids = [s["candidate_id"] for s in summaries]
        expected = set(parent_ids)
        step_key = sha256_hex(canonical_json({"atomic_parent_ids": parent_ids}))
        in_hash = sha256_hex(canonical_json({
            "pv": material_atomic_split.PROMPT_VERSION, "document_type": document_type,
            "requested_kinds": requested_kinds, "policy": policy, "candidates": summaries,
        }))
        cached = _read_step(db_path, job_id, step_key, in_hash)
        if cached is not None and isinstance(cached.get("results"), list):
            for g in normalize_atomic_results({"results": cached["results"]}):
                if g["candidate_id"] in expected:
                    groups_by_parent[g["candidate_id"]] = g
            run_stats["cache_hits"] += 1
            continue

        batch_map: dict[str, dict[str, Any]] = {}
        initial_failed = False
        try:
            res = invoke(summaries, False, step_key)
            run_stats["llm_calls"] += 1
            for g in normalize_atomic_results(res.data):
                if g["candidate_id"] in expected:
                    batch_map[g["candidate_id"]] = g
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            run_stats["budget_paused"] = True
            break
        except control_errors:
            raise
        except Exception as exc:
            initial_failed = True
            run_stats["errors"] += 1
            name = type(exc).__name__
            run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        missing_ids = [pid for pid in parent_ids if pid not in batch_map]
        summary_by_id = {s["candidate_id"]: s for s in summaries}
        if (missing_ids or initial_failed) and missing_ids and not budget_state["paused"]:
            run_stats["retries"] += 1
            try:
                rres = invoke([summary_by_id[pid] for pid in missing_ids], True, step_key)
                run_stats["llm_calls"] += 1
                for g in normalize_atomic_results(rres.data):
                    if g["candidate_id"] in expected:
                        batch_map[g["candidate_id"]] = g
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                run_stats["budget_paused"] = True
            except control_errors:
                raise
            except Exception as exc:
                run_stats["errors"] += 1
                name = type(exc).__name__
                run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        for pid, g in batch_map.items():
            groups_by_parent[pid] = g
        missing_after = [pid for pid in parent_ids if pid not in batch_map]
        if missing_after:
            _write_step(
                db_path, job_id, step_key, "failed", in_hash, None,
                {"code": "incomplete_atomic_split_response", "type": "MissingGroup", "missing": len(missing_after)},
            )
        else:
            raw_results = [{"candidate_id": pid, "confidence": batch_map[pid]["confidence"], "items": batch_map[pid]["items"]} for pid in parent_ids]
            _write_step(db_path, job_id, step_key, "succeeded", in_hash, {"results": raw_results})
        if budget_state["paused"]:
            break

    by_index_children: dict[int, list[dict[str, Any]]] = {}
    reason_by_parent: dict[str, str] = dict(non_compound_reasons)
    groups_trace: list[dict[str, Any]] = []
    by_reason: dict[str, int] = {}
    errors = int(run_stats["errors"])
    invalid_groups = 0
    evaluated: list[dict[str, Any]] = []

    for idx, c in suspected:
        pid = str(c["candidate_id"])
        group = groups_by_parent.get(pid)
        if group is None:
            children = None
            reason = "budget_skipped" if run_stats["budget_paused"] and pid not in groups_by_parent else "missing_response"
            if reason == "missing_response":
                errors += 1
            meta = {"children_filtered": 0, "value_score": 0.0, "priority_score": policy_priorities.get(pid, 0)}
        else:
            children, reason, meta = evaluate_atomic_group(
                c, group, source_text=source_text, whitelist=whitelist, precheck_fn=precheck_fn,
                requested_kinds=requested_kinds, document_type=document_type,
                policy=policy, priority_score=policy_priorities.get(pid, 0),
            )
        evaluated.append({"idx": idx, "pid": pid, "children": children, "reason": reason, "meta": meta})

    valid_entries = [e for e in evaluated if e["children"] is not None]
    invalid_groups = sum(1 for e in evaluated if e["children"] is None and e["reason"] not in ("missing_response", "budget_skipped"))
    if policy == "selective":
        cap = max(1, int(max_parents or 8))
        ordered_valid = sorted(
            valid_entries,
            key=lambda e: (-float(e["meta"].get("value_score") or 0.0), -int(e["meta"].get("priority_score") or 0), e["idx"]),
        )
        selected_indices = {e["idx"] for e in ordered_valid[:cap]}
        value_groups = [
            {
                "parent_id": e["pid"], "rank": rank + 1,
                "value_score": e["meta"].get("value_score"), "priority_score": e["meta"].get("priority_score"),
                "selected": e["idx"] in selected_indices,
            }
            for rank, e in enumerate(ordered_valid)
        ]
    else:
        cap = max(1, int(max_parents or 8))
        selected_indices = {e["idx"] for e in valid_entries}
        value_groups = [
            {"parent_id": e["pid"], "rank": rank + 1, "value_score": e["meta"].get("value_score"), "selected": True}
            for rank, e in enumerate(valid_entries)
        ]

    skipped_by_cap = 0
    for e in evaluated:
        if e["children"] is not None and e["idx"] in selected_indices:
            children = e["children"]
            by_index_children[e["idx"]] = children
            groups_trace.append({
                "atomic_parent_id": e["pid"], "atomic_group_id": children[0]["atomic_group_id"],
                "atomic_child_ids": [x["candidate_id"] for x in children],
                "confidence": groups_by_parent[e["pid"]].get("confidence"),
            })
            by_reason["split"] = by_reason.get("split", 0) + 1
        else:
            if e["children"] is not None:
                e["reason"] = "cap_skipped" if policy == "selective" else e["reason"]
                if policy == "selective":
                    skipped_by_cap += 1
            reason_by_parent[e["pid"]] = e["reason"]

    out: list[dict[str, Any]] = []
    for idx, c in enumerate(candidates):
        if idx in by_index_children:
            out.extend(by_index_children[idx])
        else:
            out.append(c)
            if c.get("candidate_id"):
                r = reason_by_parent.get(str(c["candidate_id"]), "not_compound")
                by_reason[r] = by_reason.get(r, 0) + 1

    split_candidates = len(by_index_children)
    atomic_children = sum(len(children) for children in by_index_children.values())
    children_filtered = sum(int(e["meta"].get("children_filtered") or 0) for e in evaluated)
    stats = {
        **run_stats,
        "enabled": True, "attempted": run_stats["batches"] > 0, "policy": policy, "atomic_max_parents": cap,
        "reviewed": len(suspected), "split_candidates": split_candidates,
        "atomic_children": atomic_children, "skipped": len(candidates) - split_candidates,
        "errors": errors, "by_reason": by_reason, "invalid_groups": invalid_groups,
        "skipped_by_policy": skipped_by_policy, "skipped_by_cap": skipped_by_cap,
        "children_filtered": children_filtered, "value_groups": value_groups,
        "value_group_count": len(value_groups), "groups": groups_trace,
    }
    return out, stats


def _precision_review_batches(
    candidates: list[dict[str, Any]],
    *,
    document_type: str,
    gateway: AiGateway,
    job_id: str,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
    budget_state: dict[str, Any],
    check_cancel: Callable[[], None],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
    from app.platform.jobs.runner import JobCancelled

    bs = max(1, min(8, int(batch_size or 8)))
    run_stats: dict[str, Any] = {
        "llm_calls": 0, "batches": 0, "retries": 0, "cache_hits": 0,
        "errors": 0, "errors_by_type": {}, "incomplete": 0, "incomplete_batches": 0,
        "budget_paused": False, "batch_size": bs, "confidence_threshold": 0.9,
    }
    collected: dict[str, dict[str, Any]] = {}
    control_errors = (JobCancelled, AiDisabledError, ExternalConsentRequired)
    timeout = max(60.0, float(timeout_s or 60.0))

    def summaries_for(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in items:
            data = c.get("data") or {}
            quote = next(
                (str(ev.get("quote")) for ev in (c.get("evidences") or []) if isinstance(ev, dict) and ev.get("quote")),
                str(c.get("evidence_quote") or ""),
            )
            out.append({
                "candidate_id": str(c.get("candidate_id")),
                "title": str(data.get("title") or c.get("title") or "")[:100],
                "kind": str(data.get("kind") or c.get("kind") or ""),
                "fact_role": c.get("fact_role") or data.get("fact_role"),
                "temporal": c.get("temporal") or data.get("temporal"),
                "quote": quote[:160],
            })
        return out

    def tokens_for(n: int) -> int:
        return min(MAX_TOKENS_CAP, max(2048, int(n) * 512))

    def invoke(items: list[dict[str, Any]], is_retry: bool, step_key: str):
        user_payload: dict[str, Any] = {"document_type": document_type, "candidates": items}
        if is_retry:
            user_payload["format_retry"] = True
            user_payload["retry_id"] = uuid.uuid4().hex[:12]
        req = LlmRequest(
            purpose="material_precision_review",
            prompt_version=material_precision_review.PROMPT_VERSION,
            system_prompt=material_precision_review.SYSTEM_PROMPT + (
                "\n上次复核缺失候选或格式非法，本次只为指定候选输出合法 decisions JSON。" if is_retry else ""
            ),
            user_payload=user_payload,
            response_schema=material_precision_review.SCHEMA,
            max_tokens=tokens_for(len(items)),
            timeout_s=timeout,
            job_id=job_id,
            step_key=step_key,
            allow_external=allow_external,
        )
        return gateway.complete_structured(req, max_attempts=1)

    for start in range(0, len(candidates), bs):
        check_cancel()
        if budget_state["paused"]:
            break
        batch = candidates[start:start + bs]
        run_stats["batches"] += 1
        summaries = summaries_for(batch)
        ordered_ids: list[str] = []
        for s in summaries:
            if s["candidate_id"] not in ordered_ids:
                ordered_ids.append(s["candidate_id"])
        expected_ids = set(ordered_ids)
        step_key = sha256_hex(canonical_json({"precision_ids": ordered_ids}))
        in_hash = sha256_hex(canonical_json({
            "pv": material_precision_review.PROMPT_VERSION, "document_type": document_type,
            "candidates": summaries,
        }))
        cached = _read_step(Path(gateway.db_path), job_id, step_key, in_hash)
        if cached is not None and isinstance(cached.get("decisions"), list):
            for d in normalize_precision_decisions({"decisions": cached["decisions"]}):
                if d["candidate_id"] in expected_ids:
                    collected[d["candidate_id"]] = d
            run_stats["cache_hits"] += 1
            continue

        batch_map: dict[str, dict[str, Any]] = {}
        length_hit = False
        initial_failed = False
        explicit_list = False
        try:
            res = invoke(summaries, False, step_key)
            run_stats["llm_calls"] += 1
            length_hit = res.finish_reason == "length"
            explicit_list = isinstance(res.data, dict) and any(
                isinstance(res.data.get(k), list) for k in ("decisions", "items", "results")
            )
            for d in normalize_precision_decisions(res.data):
                if d["candidate_id"] in expected_ids:
                    batch_map[d["candidate_id"]] = d
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            run_stats["budget_paused"] = True
            break
        except control_errors:
            raise
        except Exception as exc:
            initial_failed = True
            run_stats["errors"] += 1
            name = type(exc).__name__
            run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        summary_by_id = {s["candidate_id"]: s for s in summaries}
        missing_ids = [cid for cid in ordered_ids if cid not in batch_map]
        missing = [summary_by_id[cid] for cid in missing_ids]
        final_length = length_hit
        retry_missing = bool(missing) and not (explicit_list and not batch_map and not length_hit)
        if (retry_missing or (length_hit and missing) or (initial_failed and missing)) and not budget_state["paused"]:
            run_stats["retries"] += 1
            try:
                rres = invoke(missing, True, step_key)
                run_stats["llm_calls"] += 1
                if rres.finish_reason == "length":
                    final_length = True
                for d in normalize_precision_decisions(rres.data):
                    if d["candidate_id"] in expected_ids:
                        batch_map[d["candidate_id"]] = d
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                run_stats["budget_paused"] = True
            except control_errors:
                raise
            except Exception as exc:
                run_stats["errors"] += 1
                name = type(exc).__name__
                run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        batch_valid = [batch_map[cid] for cid in ordered_ids if cid in batch_map]
        for d in batch_valid:
            collected[d["candidate_id"]] = d
        missing_after = [cid for cid in ordered_ids if cid not in batch_map]
        if missing_after or final_length:
            run_stats["incomplete"] += len(missing_after)
            run_stats["incomplete_batches"] += 1
            run_stats["errors"] += len(missing_after)
            run_stats["errors_by_type"]["MissingDecision"] = run_stats["errors_by_type"].get("MissingDecision", 0) + len(missing_after)
            _write_step(
                Path(gateway.db_path), job_id, step_key, "failed", in_hash, None,
                {"code": "incomplete_precision_response", "type": "MissingDecision", "missing": len(missing_after)},
            )
        else:
            _write_step(
                Path(gateway.db_path), job_id, step_key, "succeeded", in_hash,
                {"decisions": batch_valid},
            )
        if budget_state["paused"]:
            break

    input_ids = [str(c.get("candidate_id")) for c in candidates if c.get("candidate_id")]
    ordered_decisions = [collected[cid] for cid in dict.fromkeys(input_ids) if cid in collected]
    kept, pure_stats = apply_precision_review(candidates, {"decisions": ordered_decisions})
    dropped_items = pure_stats.pop("dropped_items")
    for key in ("llm_calls", "batches", "retries", "cache_hits", "incomplete", "incomplete_batches", "budget_paused", "batch_size", "confidence_threshold"):
        pure_stats[key] = run_stats[key]
    pure_stats["errors"] = int(pure_stats.get("errors") or 0) + int(run_stats["errors"])
    pure_stats["errors_by_type"] = run_stats["errors_by_type"]
    pure_stats["unreviewed"] = len({cid for cid in input_ids if cid not in collected})
    pure_stats["enabled"] = True
    pure_stats["attempted"] = run_stats["batches"] > 0
    return kept, dropped_items, pure_stats


@record_analysis
def run_material_pipeline(
    ctx: Any,
    *,
    text: str,
    job_id: str | None = None,
    gateway: AiGateway | None = None,
    allow_external: bool = False,
    kinds: list[str] | None = None,
    module_id: int | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    chunk_chars: int = 1200,
    cancel_event: Any = None,
    timeout_s: float = 60.0,
    do_gap_fill: bool | None = None,
    do_compact_recall: bool | None = None,
    recall_coverage_threshold: float = 0.35,
    do_precision_review: bool | None = None,
    precision_batch_size: int = 8,
    do_atomic_split: bool | None = None,
    atomic_batch_size: int = 4,
    do_cluster_naming: bool = True,
    do_merge_review: bool = True,
    do_link_extract: bool = True,
    extraction_mode: str = "balanced",
    relevance_policy: str = "advisory",
    document_type: str | None = None,
    force_extract: bool = False,
    do_infer_risk: bool = False,
    prompt_version: str | None = None,
    do_enrich: bool = True,
    relevance_batch_size: int = 8,
    enrich_batch_size: int = 5,
    on_progress: Callable[[float, str], None] | None = None,
    **extra_options: Any,
) -> dict[str, Any]:
    from app.modules.ai.gateway import get_ai_gateway

    atomic_split_policy = str(extra_options.pop("atomic_split_policy", "selective") or "selective")
    atomic_max_parents = int(extra_options.pop("atomic_max_parents", 8) or 8)
    raw_precision_rules = extra_options.pop("do_precision_rules", None)
    do_precision_rules = bool(raw_precision_rules) if type(raw_precision_rules) is bool else None

    db_path = Path(ctx.db_path)
    gateway = gateway or get_ai_gateway(ctx)
    job_id = job_id or "adhoc-" + uuid.uuid4().hex[:12]
    from app.modules.ai.prompts import material_events
    use_events = material_events.enabled(
        text, pipeline_version=extra_options.get("pipeline_version", "v11"),
        extraction_mode=extraction_mode, prompt_version=prompt_version, do_infer_risk=do_infer_risk,
    )
    legacy_v4_prompt = str(prompt_version or "") in ("v4", material_extract.V4_PROMPT_VERSION)
    prompt_version = material_extract.V4_PROMPT_VERSION if legacy_v4_prompt else material_extract.PROMPT_VERSION
    schema = material_extract.V4_SCHEMA if legacy_v4_prompt else material_extract.SCHEMA
    requested_kinds = list(
        dict.fromkeys(
            k for k in (kinds if kinds is not None else list(EXTRACT_KINDS)) if k in EXTRACT_KINDS
        )
    )

    with engine.connection(db_path, readonly=True) as conn:
        whitelist = load_whitelist(conn)
        module_name = None
        if module_id is not None:
            row = conn.execute("SELECT name FROM modules WHERE id = ?", (module_id,)).fetchone()
            module_name = row[0] if row else None

    def precheck_fn(kind: str, data: dict) -> dict:
        from app.modules.records.application.precheck_local import precheck_import

        candidate = {k: v for k, v in data.items() if v is not None}
        if kind == "task":
            candidate["detail"] = candidate.get("detail") or candidate.get("title") or ""
            if not candidate.get("owner") or not candidate.get("due_date"):
                candidate["need_info"] = 1
        elif kind == "risk":
            candidate["desc"] = candidate.get("desc") or candidate.get("description") or candidate.get("title") or ""
        return precheck_import(db_path, kind, candidate)

    mode = normalize_extraction_mode(extraction_mode)
    relevance_policy = normalize_relevance_policy(relevance_policy)
    if document_type not in (None, "") and normalize_document_type(document_type) is None:
        raise ValueError(f"不支持的 document_type: {document_type!r}")
    triage_info = triage_document(
        text, document_type, force_extract=bool(force_extract), extraction_mode=mode,
    )
    doc_type_code = triage_info["document_type"]
    gap_fill_enabled = bool(do_gap_fill) if do_gap_fill is not None else (mode == "high_recall" or legacy_v4_prompt)
    force_keep_chunks = legacy_v4_prompt or mode == "high_recall" or bool(force_extract) or bool(triage_info["explicit_non_knowledge_override"])

    chunks = chunk_material(text, max_chars=chunk_chars, hard_limit=extra_options.get("pipeline_version") == "layered")
    relevance_context_by_chunk: dict[int, dict[str, Any]] = {}
    stats: dict[str, Any] = {"truncations": 0, "resplits": 0, "boosted_retries": 0, "chunks_done": 0}
    failed_chunks: list[dict[str, Any]] = []
    budget_state = {"paused": False, "details": None}
    sem = asyncio.Semaphore(4)

    def check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            from app.platform.jobs.runner import JobCancelled

            raise JobCancelled()

    version = extra_options.get("pipeline_version", "v11")
    if version == "layered":
        from app.modules.ai.pipeline.layered import run_layered

        return run_layered(
            db_path=db_path, gateway=gateway, job_id=job_id, text=text, chunks=chunks,
            allow_external=allow_external, kinds=requested_kinds, module_id=module_id,
            triage=triage_info, mode=mode, whitelist=whitelist, precheck=precheck_fn,
            max_tokens=max_tokens, timeout_s=timeout_s, check_cancel=check_cancel,
            gap=do_gap_fill is not False, review=do_precision_review is not False,
            full_review=extra_options.get("full_review", len(chunks) > 1),
            infer=do_infer_risk, links=do_link_extract, on_progress=on_progress,
        )
    if version != "v11":
        raise ValueError("不支持的材料分析版本")

    if use_events and triage_info["extract_enabled"]:
        from app.modules.ai.material_events import extract

        started = time.perf_counter()
        result = extract(
            db_path=db_path, gateway=gateway, job_id=job_id, text=text, kinds=requested_kinds,
            module=module_id, whitelist=whitelist, precheck=precheck_fn, timeout_s=timeout_s,
            allow_external=allow_external, check_cancel=check_cancel, on_progress=on_progress,
            links=do_link_extract,
        )
        result.update(status="succeeded", job_id=job_id, prompt_version=material_events.VERSION,
                      extraction_mode=mode, relevance_policy=relevance_policy, document_type=doc_type_code,
                      triage=triage_info, text=text, text_hash=sha256_hex(text), requested_kinds=requested_kinds,
                      elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
        if not job_id.startswith("adhoc-"):
            _save_job_result_json(db_path, job_id, result)
        return result

    async def extract_block(
        block_text: str,
        context_before: str,
        context_after: str,
        abs_offset: int,
        *,
        depth: int = 0,
        cur_max_tokens: int = max_tokens,
        boosted: bool = False,
        input_hash: str | None = None,
        heading_path: str = "",
        chunk_index: int | None = None,
    ) -> tuple[list[dict], float]:
        check_cancel()
        if budget_state["paused"]:
            raise BudgetExceededError()
        step_key = sha256_hex(block_text)
        rel_hint = relevance_context_by_chunk.get(chunk_index) if chunk_index is not None else None
        rel_hint = rel_hint or {}
        in_hash = input_hash or sha256_hex(
            canonical_json({
                "text": block_text, "before": context_before, "after": context_after,
                "heading_path": heading_path, "pv": prompt_version,
                "kinds": requested_kinds, "module_id": module_id, "mt": cur_max_tokens,
                "extraction_mode": mode, "relevance_policy": relevance_policy,
                "document_type": doc_type_code, "rel_hint": rel_hint,
            })
        )
        # Root-level resume check (sub-blocks also cached by step_key)
        existing = await asyncio.to_thread(_read_step, db_path, job_id, step_key, in_hash)
        if existing is not None:
            if isinstance(existing.get("candidates"), list):
                cached_cands = json.loads(json.dumps(existing["candidates"], ensure_ascii=False))
                return [
                    {**c, "origin": "explicit" if not legacy_v4_prompt else c.get("origin", "explicit")}
                    for c in cached_cands
                    if not c.get("filtered_out")
                    and (c.get("kind") is None or c.get("kind") in requested_kinds)
                ], 0.0
            raw_items = existing.get("items") or []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, block_text, whitelist, precheck_fn, abs_offset,
                requested_kinds=requested_kinds, chunk_index=chunk_index,
                force_explicit_origin=not legacy_v4_prompt, document_type=doc_type_code,
            )
            return cands, 0.0

        doc_context: dict[str, Any] = {
            "heading_path": heading_path,
            "document_type": doc_type_code,
            "document_type_label": triage_info["label"],
            "extraction_mode": mode,
            "relevance_policy": relevance_policy,
        }
        if rel_hint:
            doc_context["relevance"] = rel_hint
        payload: dict[str, Any] = {
            "text": block_text,
            "context_before": context_before[-120:],
            "context_after": context_after[:120],
            "kinds": requested_kinds,
            "requested_kinds": requested_kinds,
            "module_id": module_id,
            "module_name": module_name,
            "allowed_requirement_ids": sorted(whitelist["requirement_ids"])[:50],
            "document_type": doc_type_code,
            "extraction_mode": mode,
            "document_context": doc_context,
        }
        system_prompt = material_extract.SYSTEM_PROMPT
        if legacy_v4_prompt:
            payload = {
                "text": block_text, "context_before": context_before, "context_after": context_after,
                "kinds": requested_kinds, "requested_kinds": requested_kinds,
                "module_id": module_id, "module_name": module_name,
                "allowed_requirement_ids": sorted(whitelist["requirement_ids"])[:50],
                "document_context": {"heading_path": heading_path},
            }
            system_prompt = material_extract.V4_SYSTEM_PROMPT

        for json_attempt in range(2):
            if json_attempt == 1:
                payload["format_retry"] = True
                system_prompt = system_prompt + "\n注意：上次输出非法，本次只输出合法 JSON 对象，禁止 Markdown 围栏和解释文字。"
            req = LlmRequest(
                purpose="material_extract",
                prompt_version=prompt_version,
                system_prompt=system_prompt,
                user_payload=payload,
                response_schema=schema,
                max_tokens=int(cur_max_tokens),
                timeout_s=timeout_s,
                job_id=job_id,
                step_key=step_key,
                allow_external=allow_external,
            )
            try:
                async with sem:
                    check_cancel()
                    if budget_state["paused"]:
                        raise BudgetExceededError()
                    result = await asyncio.to_thread(gateway.complete_structured, req)
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                raise
            except AiOutputInvalid as exc:
                if json_attempt == 0:
                    continue
                await asyncio.to_thread(
                    _write_step, db_path, job_id, step_key, "failed", in_hash, None,
                    {"code": "failed_chunk", "reason": "invalid_json", "message": exc.message},
                )
                failed_chunks.append({"text": block_text[:200], "reason": "failed_chunk"})
                return [], 0.0

            if result.finish_reason == "length":
                stats["truncations"] += 1
                halves = split_in_half_with_pos(block_text)
                if halves is not None and depth < 12:
                    (left_t, left_off), (right_t, right_off) = halves
                    stats["resplits"] += 1
                    left_res, left_tok = await extract_block(
                        left_t, context_before, (right_t + context_after)[:300], abs_offset + left_off,
                        depth=depth + 1, cur_max_tokens=cur_max_tokens, boosted=boosted,
                        heading_path=heading_path, chunk_index=chunk_index,
                    )
                    right_res, right_tok = await extract_block(
                        right_t, (context_before + left_t)[-300:], context_after, abs_offset + right_off,
                        depth=depth + 1, cur_max_tokens=cur_max_tokens, boosted=boosted,
                        heading_path=heading_path, chunk_index=chunk_index,
                    )
                    combined_cands = left_res + right_res
                    # Persist raw-like normalized candidates so root resume reuses directly without re-calls
                    await asyncio.to_thread(
                        _write_step, db_path, job_id, step_key, "succeeded", in_hash,
                        {"items": [], "candidates": combined_cands, "resplit": True},
                    )
                    return combined_cands, float(result.prompt_tokens + result.completion_tokens)
                if not boosted and cur_max_tokens < MAX_TOKENS_CAP:
                    stats["boosted_retries"] += 1
                    return await extract_block(
                        block_text, context_before, context_after, abs_offset,
                        depth=depth + 1, cur_max_tokens=min(MAX_TOKENS_CAP, cur_max_tokens * 2), boosted=True,
                        input_hash=sha256_hex(in_hash + "|boost"),
                        heading_path=heading_path, chunk_index=chunk_index,
                    )
                await asyncio.to_thread(
                    _write_step, db_path, job_id, step_key, "failed", in_hash, None,
                    {"code": "truncated_length", "reason": "length"},
                )
                failed_chunks.append({"text": block_text[:200], "reason": "length"})
                return [], float(result.prompt_tokens + result.completion_tokens)

            data = result.data if isinstance(result.data, dict) else {}
            raw_items = data.get("items")
            if not isinstance(raw_items, list):
                raw_items = []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, block_text, whitelist, precheck_fn, abs_offset,
                requested_kinds=requested_kinds, chunk_index=chunk_index,
                force_explicit_origin=not legacy_v4_prompt, document_type=doc_type_code,
            )
            await asyncio.to_thread(
                _write_step, db_path, job_id, step_key, "succeeded", in_hash,
                {"items": [], "candidates": cands},
            )
            return cands, float(result.prompt_tokens + result.completion_tokens)

        return [], 0.0

    async def run_all(target_chunks: list[Chunk]) -> list[dict]:
        total = max(1, len(target_chunks))
        completed_count = 0

        async def task_for(chunk: Chunk) -> list[dict]:
            nonlocal completed_count
            cands, _tok = await extract_block(
                chunk.text, chunk.context_before, chunk.context_after, chunk.start_offset,
                heading_path=chunk.heading_path, chunk_index=chunk.index,
            )
            completed_count += 1
            if on_progress:
                on_progress(0.05 + 0.8 * completed_count / total, f"已完成 {completed_count}/{total} 块解析")
            return cands

        raw_results = await asyncio.gather(*(task_for(c) for c in target_chunks), return_exceptions=True)
        out: list[dict] = []
        for chunk_obj, r in zip(target_chunks, raw_results):
            if isinstance(r, BudgetExceededError):
                budget_state["paused"] = True
            elif isinstance(r, BaseException):
                from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
                from app.platform.jobs.runner import JobCancelled

                if isinstance(r, (JobCancelled, AiDisabledError, ExternalConsentRequired)):
                    raise r
                failed_chunks.append({
                    "text": chunk_obj.text[:200],
                    "reason": "chunk_exception",
                    "error": type(r).__name__,
                })
            elif isinstance(r, list):
                out.extend(r)
        return out

    async def run_recall_pass(
        recall_chunks: list[Chunk], existing_by_chunk: dict[int, list[dict[str, Any]]],
    ) -> tuple[list[dict], dict[str, Any]]:
        import inspect

        import httpx

        from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
        from app.platform.jobs.runner import JobCancelled

        counters: dict[str, Any] = {
            "llm_calls": 0, "provider_attempts": 0, "truncations": 0, "failed_chunks": 0,
            "invalid_evidence": 0, "cache_hits": 0, "retries": 0, "provider_retries": 0,
            "format_retries": 0, "retry_errors": 0, "errors": {}, "failed_error_types": {},
            "failures": [], "concurrency": 2, "max_concurrency_seen": 0,
        }
        recall_sem = asyncio.Semaphore(2)
        recall_max_tokens = min(MAX_TOKENS_CAP, max(2048, int(max_tokens or 4096)))
        recall_timeout = max(90.0, float(timeout_s or 90.0))
        secret_values = tuple(
            v for v in (os.environ.get("TM_BOARD2_DEEPSEEK_API_KEY"), os.environ.get("DEEPSEEK_API_KEY")) if v
        )
        try:
            supports_max_attempts = "max_attempts" in inspect.signature(gateway.complete_structured).parameters
        except (TypeError, ValueError):
            supports_max_attempts = False
        control_errors = (JobCancelled, AiDisabledError, ExternalConsentRequired)
        retryable_errors = (AiProviderError, TimeoutError, ConnectionError, httpx.TimeoutException, httpx.NetworkError)
        active_calls = 0

        def safe_message(exc: BaseException) -> str:
            raw = str(getattr(exc, "message", "") or exc or type(exc).__name__)
            safe = redact_secret(raw, *secret_values)
            safe = re.sub(r"sk-[A-Za-z0-9_\-]{4,}", "***REDACTED***", safe)
            safe = re.sub(r"(?i)bearer\s+\S+", "Bearer ***REDACTED***", safe)
            return safe[:200]

        def note_error(exc: BaseException) -> None:
            name = type(exc).__name__
            errors = counters["errors"]
            errors[name] = int(errors.get(name) or 0) + 1

        async def record_failure(chunk: Chunk, exc: BaseException, attempts: int, in_hash: str = "") -> list:
            name = type(exc).__name__
            code = str(getattr(exc, "code", "") or name.lower())
            msg = safe_message(exc)
            failed_types = counters["failed_error_types"]
            failed_types[name] = int(failed_types.get(name) or 0) + 1
            counters["failed_chunks"] += 1
            info: dict[str, Any] = {
                "chunk_index": chunk.index, "reason": "compact_recall_failed",
                "error_code": code, "error_type": name, "code": code, "type": name,
                "message": msg, "error": msg, "attempts": attempts,
            }
            details = getattr(exc, "details", None)
            if isinstance(details, dict) and details.get("http_status") is not None:
                info["http_status"] = details["http_status"]
            counters["failures"].append(info)
            await asyncio.to_thread(
                _write_step, db_path, job_id,
                sha256_hex(f"compact_recall|{chunk.text}"), "failed",
                in_hash or sha256_hex(canonical_json({"chunk": chunk.text, "failure": info})), None,
                {"code": code, "error_code": code, "type": name, "error_type": name, "message": msg},
            )
            return []

        async def task_for(chunk: Chunk) -> list[dict]:
            nonlocal active_calls
            check_cancel()
            if budget_state["paused"]:
                raise BudgetExceededError()
            existing = existing_by_chunk.get(chunk.index, [])
            existing_summary = [
                {
                    "title": str((c.get("data") or {}).get("title") or c.get("title") or "")[:120],
                    "quotes": [ev.get("quote") for ev in (c.get("evidences") or []) if isinstance(ev, dict) and ev.get("quote")][:4],
                }
                for c in existing[:40]
            ]
            doc_context: dict[str, Any] = {
                "heading_path": chunk.heading_path,
                "document_type": doc_type_code,
                "document_type_label": triage_info["label"],
                "extraction_mode": mode,
                "relevance_policy": relevance_policy,
            }
            if relevance_context_by_chunk.get(chunk.index):
                doc_context["relevance"] = relevance_context_by_chunk[chunk.index]
            base_payload: dict[str, Any] = {
                "text": chunk.text,
                "context_before": chunk.context_before[-120:],
                "context_after": chunk.context_after[:120],
                "existing_candidates": existing_summary,
                "requested_kinds": requested_kinds,
                "kinds": requested_kinds,
                "document_context": doc_context,
            }
            step_key = sha256_hex(f"compact_recall|{chunk.text}")
            in_hash = sha256_hex(
                canonical_json({
                    "pv": material_recall.PROMPT_VERSION, "text": chunk.text,
                    "existing": existing_summary, "kinds": requested_kinds,
                    "module_id": module_id, "mt": recall_max_tokens, "doc_context": doc_context,
                })
            )
            existing_step = await asyncio.to_thread(_read_step, db_path, job_id, step_key, in_hash)
            if existing_step is not None and isinstance(existing_step.get("candidates"), list):
                counters["cache_hits"] += 1
                return [
                    {**c, "origin": "explicit"} for c in json.loads(json.dumps(existing_step["candidates"], ensure_ascii=False))
                    if not c.get("filtered_out") and (c.get("kind") in requested_kinds)
                ]

            provider_retries = 0
            format_retries = 0
            attempt_num = 0
            was_retry = False
            cur_tokens = recall_max_tokens
            cur_payload = dict(base_payload)
            cur_system = material_recall.SYSTEM_PROMPT
            result = None
            while True:
                attempt_num += 1
                req = LlmRequest(
                    purpose="material_recall",
                    prompt_version=material_recall.PROMPT_VERSION,
                    system_prompt=cur_system,
                    user_payload=cur_payload,
                    response_schema=material_recall.SCHEMA,
                    max_tokens=cur_tokens,
                    timeout_s=recall_timeout,
                    job_id=job_id,
                    step_key=step_key,
                    allow_external=allow_external,
                )
                try:
                    async with recall_sem:
                        check_cancel()
                        if budget_state["paused"]:
                            raise BudgetExceededError()
                        active_calls += 1
                        counters["max_concurrency_seen"] = max(int(counters["max_concurrency_seen"]), active_calls)
                        counters["provider_attempts"] += 1
                        try:
                            if supports_max_attempts:
                                res = await asyncio.to_thread(gateway.complete_structured, req, max_attempts=1)
                            else:
                                res = await asyncio.to_thread(gateway.complete_structured, req)
                        finally:
                            active_calls -= 1
                    if res.finish_reason == "length":
                        counters["truncations"] += 1
                        raise AiOutputInvalid("补漏输出达到 length 上限，按格式重试一次")
                    result = res
                    counters["llm_calls"] += 1
                    break
                except BudgetExceededError as exc:
                    budget_state["paused"] = True
                    budget_state["details"] = exc.details
                    raise
                except control_errors:
                    raise
                except AiOutputInvalid as exc:
                    note_error(exc)
                    if was_retry:
                        counters["retry_errors"] += 1
                    if format_retries >= 1:
                        return await record_failure(chunk, exc, attempt_num, in_hash)
                    format_retries += 1
                    counters["format_retries"] += 1
                    counters["retries"] += 1
                    was_retry = True
                    cur_payload = {**base_payload, "format_retry": True, "retry_id": uuid.uuid4().hex[:12]}
                    cur_system = material_recall.SYSTEM_PROMPT + "\n上次输出非法或被截断，只输出合法 JSON items 对象，禁止解释。"
                    cur_tokens = min(MAX_TOKENS_CAP, max(recall_max_tokens, cur_tokens * 2))
                    await asyncio.sleep(0)
                except Exception as exc:
                    note_error(exc)
                    if was_retry:
                        counters["retry_errors"] += 1
                    if isinstance(exc, retryable_errors) and provider_retries < 3 and not budget_state["paused"]:
                        provider_retries += 1
                        counters["provider_retries"] += 1
                        counters["retries"] += 1
                        was_retry = True
                        await asyncio.sleep(min(1.0, 0.1 * (2 ** (provider_retries - 1))))
                        continue
                    return await record_failure(chunk, exc, attempt_num, in_hash)

            data = result.data if isinstance(result.data, dict) else {}
            raw_items = data.get("items") if isinstance(data.get("items"), list) else []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, chunk.text, whitelist, precheck_fn, chunk.start_offset,
                requested_kinds=requested_kinds, chunk_index=chunk.index,
                force_explicit_origin=True, document_type=doc_type_code,
            )
            valid_cands: list[dict] = []
            for c in cands:
                evs = c.get("evidences") or []
                if (
                    c.get("status") == "rejected" or not evs
                    or not all(ev.get("verified") for ev in evs)
                    or "evidence_not_found" in (c.get("reason_codes") or [])
                ):
                    counters["invalid_evidence"] += 1
                    continue
                c["origin"] = "explicit"
                valid_cands.append(c)
            await asyncio.to_thread(
                _write_step, db_path, job_id, step_key, "succeeded", in_hash,
                {"items": [], "candidates": valid_cands},
            )
            return valid_cands

        results = await asyncio.gather(*(task_for(c) for c in recall_chunks), return_exceptions=True)
        out: list[dict] = []
        for chunk_obj, r in zip(recall_chunks, results):
            if isinstance(r, BudgetExceededError):
                budget_state["paused"] = True
            elif isinstance(r, BaseException):
                if isinstance(r, (JobCancelled, AiDisabledError, ExternalConsentRequired)):
                    raise r
                note_error(r)
                await record_failure(chunk_obj, r, 1)
            elif isinstance(r, list):
                out.extend(r)
        return out, counters

    started = time.perf_counter()
    check_cancel()
    if on_progress:
        on_progress(0.02, f"开始解析材料，共 {len(chunks)} 个分块")

    if job_id and not job_id.startswith("adhoc-"):
        _prepare_budget_row(db_path, job_id)

    relevance_info: dict[str, Any]
    selected_chunks: list[Chunk] = []
    if (triage_info["extract_enabled"] or legacy_v4_prompt) and not budget_state["paused"]:
        labels: dict[int, Any] = {}
        strict_relevance = mode == "balanced" and relevance_policy == "strict" and not force_keep_chunks
        rel_run_info: dict[str, Any] = {
            "attempted": strict_relevance, "batches": 0,
            "llm_calls": 0, "failed_batches": 0, "retries": 0,
        }
        if strict_relevance:
            labels, rel_run_info = _relevance_llm_labels(
                chunks, gateway=gateway, job_id=job_id, timeout_s=timeout_s,
                allow_external=allow_external, batch_size=relevance_batch_size,
                budget_state=budget_state,
            )
        selected_chunks, rel_filter_info = apply_chunk_relevance(
            chunks, labels, extraction_mode=mode, force_keep=force_keep_chunks,
            relevance_policy=relevance_policy,
        )
        relevance_info = {**rel_run_info, **rel_filter_info}
        relevance_info["batches"] = rel_run_info.get("batches", 0)
        relevance_info["llm_calls"] = rel_run_info.get("llm_calls", 0)
        relevance_info["failed_batches"] = rel_run_info.get("failed_batches", 0)
        relevance_info["errors"] = rel_run_info.get("errors", [])
        if budget_state["paused"]:
            selected_chunks = selected_chunks or chunks
    else:
        relevance_info = {
            "policy": relevance_policy, "relevance_policy": relevance_policy,
            "advisory": relevance_policy == "advisory" and mode == "balanced", "advisory_kept": 0,
            "enabled": False, "skipped": True, "skip_reason": triage_info["skip_reason"],
            "total": len(chunks), "kept": 0, "filtered_out": 0, "categories": {}, "chunks": [],
            "unclassified_kept": 0, "retries": 0, "incomplete": 0, "llm_calls": 0,
        }

    for entry in relevance_info.get("chunks") or []:
        hint: dict[str, Any] = {}
        if entry.get("categories"):
            hint["categories"] = list(entry["categories"])
        if entry.get("project_item_present") is not None:
            hint["project_item_present"] = entry["project_item_present"]
        if entry.get("confidence") is not None:
            hint["confidence"] = entry["confidence"]
        if hint and isinstance(entry.get("chunk_index"), int):
            relevance_context_by_chunk[entry["chunk_index"]] = hint

    stats["chunks_selected"] = len(selected_chunks)
    candidates_raw = (
        asyncio.run(run_all(selected_chunks)) if not _has_running_loop() else _run_coro_sync(run_all(selected_chunks))
    ) if selected_chunks and not budget_state["paused"] else []

    check_cancel()
    if on_progress:
        on_progress(0.88, "候选合并与聚类中")

    kind_kept = [
        c for c in candidates_raw
        if not c.get("filtered_out") and (c.get("kind") is None or c.get("kind") in requested_kinds)
    ]
    non_rejected = [c for c in kind_kept if c.get("status") != "rejected"]
    rejected_cands = [c for c in kind_kept if c.get("status") == "rejected"]

    default_compact_recall = mode == "balanced" and not legacy_v4_prompt
    compact_recall_requested = bool(do_compact_recall) if do_compact_recall is not None else default_compact_recall
    compact_recall_active = (
        compact_recall_requested and mode == "balanced" and not legacy_v4_prompt
        and bool(triage_info["extract_enabled"]) and not budget_state["paused"]
    )
    recall_info: dict[str, Any] = {
        "enabled": compact_recall_active, "selected": 0,
        "skipped": len(chunks) if compact_recall_active else len(selected_chunks or chunks),
        "llm_calls": 0, "added": 0, "after_dedup": 0, "raw_added": 0, "total_after_dedup": 0,
        "truncations": 0, "failed_chunks": 0, "invalid_evidence": 0, "cache_hits": 0,
        "retries": 0, "retry_errors": 0, "errors": {}, "failures": [], "concurrency": 2,
        "coverage_threshold": float(recall_coverage_threshold),
    }
    if not compact_recall_active:
        recall_info["skip_reason"] = (
            "disabled" if not compact_recall_requested else
            ("budget_paused" if budget_state["paused"] else "triage_or_mode")
        )

    base_non_rejected = non_rejected
    recall_added_pool: list[dict[str, Any]] = []
    if compact_recall_active:
        recall_chunks, sel_info = select_compact_recall_chunks(
            selected_chunks, base_non_rejected, coverage_threshold=float(recall_coverage_threshold),
        )
        recall_info.update({
            "selected": sel_info["selected"], "skipped": sel_info["skipped"],
            "coverage_threshold": sel_info["coverage_threshold"], "chunks": sel_info["chunks"],
        })
        existing_by_chunk: dict[int, list[dict[str, Any]]] = {}
        for c in base_non_rejected:
            if isinstance(c.get("chunk_index"), int):
                existing_by_chunk.setdefault(c["chunk_index"], []).append(c)
        if recall_chunks:
            if on_progress:
                on_progress(0.86, f"补漏解析 {len(recall_chunks)} 个低覆盖分块")
            recall_cands, recall_counts = (
                asyncio.run(run_recall_pass(recall_chunks, existing_by_chunk))
                if not _has_running_loop() else _run_coro_sync(run_recall_pass(recall_chunks, existing_by_chunk))
            )
            recall_info.update(recall_counts)
            failed_chunks.extend(recall_info.get("failures") or [])
            recall_info["raw_added"] = len(recall_cands)
            recall_added_pool = recall_cands
            non_rejected = base_non_rejected + recall_added_pool

    dedup_input_count = len(non_rejected)
    baseline_pool_count = 0
    if recall_added_pool:
        base_dedup, _base_det = deduplicate_with_stats(base_non_rejected)
        baseline_pool_count = len(merge_canonical(base_dedup))
    deduped, det_stats = deduplicate_with_stats(non_rejected)
    candidates = merge_canonical(deduped)
    recall_info["total_after_dedup"] = len(candidates)
    if compact_recall_active:
        net_added = max(0, len(candidates) - baseline_pool_count) if recall_added_pool else 0
        recall_info["added"] = net_added
        recall_info["after_dedup"] = net_added

    default_atomic_split = mode == "balanced" and not legacy_v4_prompt
    atomic_requested = bool(do_atomic_split) if do_atomic_split is not None else default_atomic_split
    if atomic_split_policy not in ("all", "selective"):
        raise ValueError(f"atomic_split_policy 仅支持 all 或 selective（收到 {atomic_split_policy!r}）")
    atomic_active = (
        atomic_requested and bool(triage_info["extract_enabled"])
        and bool(candidates) and not budget_state["paused"]
    )
    if atomic_active:
        atomic_candidates, atomic_info = _atomic_split_batches(
            candidates, source_text=text, document_type=doc_type_code, whitelist=whitelist,
            precheck_fn=precheck_fn, requested_kinds=requested_kinds, db_path=db_path,
            gateway=gateway, job_id=job_id, timeout_s=timeout_s, allow_external=allow_external,
            batch_size=atomic_batch_size, budget_state=budget_state, check_cancel=check_cancel,
            policy=atomic_split_policy, max_parents=atomic_max_parents,
        )
        atomic_dedup, _atomic_det = deduplicate_with_stats(atomic_candidates)
        candidates = merge_canonical(atomic_dedup)
        atomic_info["after_dedup"] = len(candidates)
    else:
        atomic_info = {
            "enabled": False, "attempted": False, "policy": atomic_split_policy, "atomic_max_parents": atomic_max_parents,
            "reviewed": 0, "split_candidates": 0,
            "atomic_children": 0, "skipped": len(candidates), "errors": 0, "by_reason": {},
            "skipped_by_policy": 0, "skipped_by_cap": 0, "children_filtered": 0, "value_groups": [],
            "groups": [], "after_dedup": len(candidates), "llm_calls": 0, "retries": 0,
            "skip_reason": "disabled" if not atomic_requested else ("budget_paused" if budget_state["paused"] else "triage_or_empty"),
        }

    default_precision_rules = mode == "balanced" and not legacy_v4_prompt
    precision_rules_requested = (
        bool(do_precision_rules) if do_precision_rules is not None else default_precision_rules
    )
    precision_rules_info: dict[str, Any] = {
        "enabled": False, "reviewed": 0, "dropped": 0, "kept": len(candidates),
        "by_reason": {}, "llm_calls": 0,
    }
    precision_rules_active = (
        precision_rules_requested and bool(triage_info["extract_enabled"])
        and not budget_state["paused"]
    )
    if precision_rules_active and candidates:
        precision_rules_kept, precision_rules_dropped, precision_rules_info = apply_precision_rules(candidates)
        rejected_cands.extend(precision_rules_dropped)
        candidates = precision_rules_kept
    elif precision_rules_active:
        precision_rules_info["enabled"] = True
        precision_rules_info["reviewed"] = 0
    else:
        precision_rules_info["skip_reason"] = "disabled" if not precision_rules_requested else "triage_or_budget"

    # Gap fill on high-signal uncovered spans (at most 1 targeted round, only new items, non-blocking on failure)
    gap_fill_info: dict[str, Any] = {"attempted": False, "missing_spans": 0, "added": 0}
    if gap_fill_enabled and not budget_state["paused"] and requested_kinds:
        gaps = find_uncovered_spans(text, candidates)
        if gaps:
            gap_fill_info["attempted"] = True
            gap_fill_info["missing_spans"] = len(gaps)
            try:
                summaries = [
                    {
                        "title": str((c.get("data") or {}).get("title") or c.get("title") or ""),
                        "kind": (c.get("data") or {}).get("kind") or c.get("kind"),
                    }
                    for c in candidates[:80]
                ]
                req = LlmRequest(
                    purpose="material_gap_fill",
                    prompt_version=material_gap_fill.PROMPT_VERSION,
                    system_prompt=material_gap_fill.SYSTEM_PROMPT,
                    user_payload={
                        "missing_spans": gaps,
                        "requested_kinds": requested_kinds,
                        "existing_candidate_summaries": summaries,
                    },
                    response_schema=material_gap_fill.SCHEMA,
                    max_tokens=min(2048, max_tokens),
                    timeout_s=timeout_s,
                    job_id=job_id,
                    step_key="gap_fill_1",
                    allow_external=allow_external,
                )
                gres = gateway.complete_structured(req)
                graw = (gres.data or {}).get("items") if isinstance(gres.data, dict) else []
                if isinstance(graw, list):
                    raw_gap_items = [
                        x for x in graw
                        if not (isinstance(x, dict) and x.get("origin") == "inferred")
                    ]
                    gcands = _adjudicate_batch(
                        raw_gap_items, text, whitelist, precheck_fn, 0,
                        requested_kinds=requested_kinds,
                        force_explicit_origin=True, document_type=doc_type_code,
                        defer_requester_check=False,
                    )
                    existing_ids = {
                        _candidate_fact_key(c) for c in candidates
                    }
                    existing_canon = {canonical_key(c) for c in candidates}
                    new_gcands: list[dict] = []
                    seen_new: set[tuple] = set()
                    for gc in gcands:
                        if gc.get("status") == "rejected":
                            continue
                        fk = _candidate_fact_key(gc)
                        ck = canonical_key(gc)
                        if fk in existing_ids or ck in existing_canon or fk in seen_new:
                            continue
                        seen_new.add(fk)
                        new_gcands.append(gc)
                    before_n = len(candidates)
                    candidates = merge_canonical(candidates + new_gcands)
                    gap_fill_info["added"] = max(0, len(candidates) - before_n)
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                gap_fill_info["error"] = "BudgetExceededError"
            except Exception as exc:
                gap_fill_info["error"] = type(exc).__name__

    if gap_fill_info["added"]:
        deduped, det_after_gap = deduplicate_with_stats(candidates)
        candidates = merge_canonical(deduped)
        det_stats["after_gap_after"] = len(candidates)
        det_stats["conflicts"] = max(int(det_stats.get("conflicts") or 0), int(det_after_gap.get("conflicts") or 0))
    cluster_map = assign_clusters(candidates)
    merge_review_info: dict[str, Any] = {
        "triggered_groups": len(cluster_map), "attempted": False, "applied": 0,
        "duplicates": 0, "related": 0, "conflicts": 0, "ignored": 0,
        "merged": 0, "merged_groups": 0, "before": len(candidates), "after": len(candidates),
        "reduction": 0.0, "reduction_ratio": 0.0,
        "evidence_groups": sum(
            1 for members in cluster_map.values()
            if any(evidence_or_fact_related(candidates[i], candidates[j]) for pos, i in enumerate(members) for j in members[pos + 1:])
        ),
    }
    if do_merge_review and cluster_map and not budget_state["paused"]:
        try:
            groups_payload = [
                {
                    "cluster_id": cid,
                    "candidates": [
                        {
                            "candidate_id": candidates[i].get("candidate_id"),
                            "kind": (candidates[i].get("data") or {}).get("kind") or candidates[i].get("kind"),
                            "title": str((candidates[i].get("data") or {}).get("title") or candidates[i].get("title") or ""),
                            "owner": (candidates[i].get("data") or {}).get("owner"),
                            "due_date": (candidates[i].get("data") or {}).get("due_date"),
                            "status": (candidates[i].get("data") or {}).get("status"),
                            "priority": (candidates[i].get("data") or {}).get("priority"),
                            "evidences": [
                                {"quote": ev.get("quote"), "start": ev.get("start"), "end": ev.get("end")}
                                for ev in (candidates[i].get("evidences") or [])[:6]
                                if isinstance(ev, dict)
                            ],
                            "detail": str(
                                (candidates[i].get("data") or {}).get("detail")
                                or (candidates[i].get("data") or {}).get("desc")
                                or (candidates[i].get("data") or {}).get("statement")
                                or ""
                            )[:160],
                        }
                        for i in members[:10]
                    ],
                }
                for cid, members in list(cluster_map.items())[:20]
                if len(members) >= 2
            ]
            if groups_payload:
                merge_review_info["attempted"] = True
                mreq = LlmRequest(
                    purpose="material_merge_review",
                    prompt_version=material_merge_review.PROMPT_VERSION,
                    system_prompt=material_merge_review.SYSTEM_PROMPT,
                    user_payload={"groups": groups_payload},
                    response_schema=material_merge_review.SCHEMA,
                    max_tokens=min(1536, max_tokens),
                    timeout_s=min(20.0, timeout_s),
                    job_id=job_id,
                    step_key="merge_review_v5_1",
                    allow_external=allow_external,
                )
                mres = gateway.complete_structured(mreq)
                candidates, applied_info = apply_semantic_merge_review(candidates, cluster_map, mres.data)
                merge_review_info.update(applied_info)
                merge_review_info["triggered_groups"] = len(groups_payload)
                merge_review_info["attempted"] = True
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            merge_review_info["error"] = "BudgetExceededError"
        except Exception as exc:
            merge_review_info["error"] = type(exc).__name__
    else:
        merge_review_info["after"] = len(candidates)

    default_precision_review = mode == "balanced" and not legacy_v4_prompt
    precision_requested = bool(do_precision_review) if do_precision_review is not None else default_precision_review
    precision_info: dict[str, Any] = {
        "enabled": False, "attempted": False, "reviewed": 0, "dropped": 0, "merged": 0,
        "kept": len(candidates), "errors": 0, "by_reason": {}, "retries": 0, "llm_calls": 0,
        "batch_size": max(1, min(8, int(precision_batch_size or 8))), "confidence_threshold": 0.9,
        "after_dedup": len(candidates),
    }
    precision_active = (
        precision_requested and bool(triage_info["extract_enabled"])
        and bool(candidates) and not budget_state["paused"]
    )
    if precision_active:
        precision_kept, precision_dropped, precision_info = _precision_review_batches(
            candidates, document_type=doc_type_code, gateway=gateway, job_id=job_id,
            timeout_s=timeout_s, allow_external=allow_external, batch_size=precision_batch_size,
            budget_state=budget_state, check_cancel=check_cancel,
        )
        rejected_cands.extend(precision_dropped)
        post_review_dedup, _post_review_det = deduplicate_with_stats(precision_kept)
        candidates = merge_canonical(post_review_dedup)
        precision_info["after_dedup"] = len(candidates)
    else:
        precision_info["skip_reason"] = (
            "disabled" if not precision_requested else
            ("budget_paused" if budget_state["paused"] else "triage_or_empty")
        )

    enrich_info: dict[str, Any] = {
        "enabled": bool(do_enrich), "attempted": False, "batch_size": enrich_batch_size,
        "batches": 0, "failed_batches": 0, "candidates_total": 0, "candidates_enriched": 0,
        "fields_applied": 0, "fields_rejected": 0, "needs_review": 0,
        "length_responses": 0, "retries": 0, "incomplete": 0, "failed": 0, "received": 0,
    }
    if do_enrich and candidates and not budget_state["paused"]:
        candidates, enrich_info = _enrich_batches(
            candidates, source_text=text, gateway=gateway, whitelist=whitelist, job_id=job_id,
            max_tokens=max_tokens, timeout_s=timeout_s, allow_external=allow_external,
            batch_size=enrich_batch_size,
        )
        if enrich_info.get("budget_paused"):
            budget_state["paused"] = True
            budget_state["details"] = enrich_info.get("budget_details") or budget_state["details"]

    for c in candidates:
        if (c.get("data") or {}).get("kind") != "requirement" or c.get("operation", "create") != "create":
            continue
        reasons = list(c.get("reasons") or [])
        codes = set(c.get("reason_codes") or [])
        if (c["data"].get("requester") or "").strip():
            reasons = [r for r in reasons if r.get("code") != "missing_requester"]
            codes.discard("missing_requester")
            c["reasons"] = reasons
            c["reason_codes"] = sorted(codes)
            if c.get("status") == "needs_review" and not codes and not c.get("conflict_fields"):
                c["status"] = "accepted"
                c["default_selected"] = True
        else:
            if "missing_requester" not in codes:
                reasons.append({"code": "missing_requester", "severity": "warning", "message": "需求缺少提出人 requester，须人工补充确认"})
            c["reasons"] = reasons
            c["reason_codes"] = sorted(codes | {"missing_requester"})
            c["status"] = "needs_review"
            c["default_selected"] = False

    dedup_info = {
        "before": dedup_input_count,
        "after": len(candidates),
        "merged": max(0, dedup_input_count - len(candidates)),
        "merged_groups": det_stats.get("merged_groups", 0),
        "conflicts": det_stats.get("conflicts", 0),
        "reduction": round(max(0, dedup_input_count - len(candidates)) / dedup_input_count, 4) if dedup_input_count else 0.0,
        "reduction_ratio": round(max(0, dedup_input_count - len(candidates)) / dedup_input_count, 4) if dedup_input_count else 0.0,
        "attempted": True,
        "triggered_groups": merge_review_info.get("triggered_groups", 0),
        "semantic_merged": merge_review_info.get("merged", 0),
        "semantic": {
            k: merge_review_info.get(k)
            for k in ("triggered_groups", "attempted", "merged", "reduction", "evidence_groups")
        },
        "deterministic": det_stats,
    }
    infer_info: dict[str, Any] = {
        "enabled": bool(do_infer_risk), "attempted": False, "llm_calls": 0,
        "proposed": 0, "added": 0, "count": 0, "duplicates_removed": 0,
        "invalid_evidence": 0, "invalid_shape": 0, "over_limit": 0, "max_risks": 5,
    }
    if do_infer_risk and not budget_state["paused"]:
        candidates, infer_info = infer_material_risks(
            gateway, candidates, source_text=text, whitelist=whitelist, job_id=job_id,
            max_tokens=max_tokens, timeout_s=timeout_s, allow_external=allow_external,
            budget_state=budget_state,
        )
    dedup_info["after_infer_risk"] = len(candidates)
    triage_info["llm_calls"] = 0
    triage_info["candidates"] = len(candidates)

    cluster_map = assign_clusters(candidates)

    cluster_names: dict[str, str] = {}
    if cluster_map:
        for cid, members in cluster_map.items():
            first_title = (candidates[members[0]].get("data") or {}).get("title") or candidates[members[0]].get("title") or ""
            cluster_names[cid] = str(first_title)
        if do_cluster_naming and not budget_state["paused"]:
            try:
                groups_payload = [
                    {"cluster_id": cid, "titles": [str((candidates[i].get("data") or {}).get("title") or candidates[i].get("title") or "") for i in members[:6]]}
                    for cid, members in list(cluster_map.items())[:20]
                ]
                nreq = LlmRequest(
                    purpose="material_name_cluster",
                    prompt_version=material_name_cluster.PROMPT_VERSION,
                    system_prompt=material_name_cluster.SYSTEM_PROMPT,
                    user_payload={"groups": groups_payload},
                    response_schema=material_name_cluster.SCHEMA,
                    max_tokens=512,
                    timeout_s=min(20.0, timeout_s),
                    job_id=job_id,
                    step_key="cluster_naming",
                    allow_external=allow_external,
                )
                nres = gateway.complete_structured(nreq)
                named = nres.data.get("groups") if isinstance(nres.data, dict) else None
                if isinstance(named, list):
                    valid_names = {
                        str(g.get("cluster_id")): str(g.get("name")).strip()
                        for g in named if isinstance(g, dict) and g.get("cluster_id") and str(g.get("name") or "").strip()
                    }
                    for cid in cluster_names:
                        if valid_names.get(cid):
                            cluster_names[cid] = valid_names[cid]
            except Exception:
                pass
    for cid, members in cluster_map.items():
        for idx in members:
            candidates[idx]["cluster_name"] = cluster_names.get(cid)

    relations: list[dict[str, Any]] = []
    rejected_relations: list[dict[str, Any]] = []
    relation_conflicts_preview: list[dict[str, Any]] = []
    link_extract_info: dict[str, Any] = {
        "attempted": False, "count": 0, "direct": 0, "pair_candidates": 0,
        "llm": 0, "rejected": 0, "llm_calls": 0, "length_responses": 0, "retries": 0,
    }
    if do_link_extract and candidates and not budget_state["paused"]:
        link_extract_info["attempted"] = True
        try:
            link_out = extract_material_links_with_llm(
                gateway,
                candidates,
                whitelist,
                job_id=job_id,
                timeout_s=min(20.0, timeout_s),
                allow_external=allow_external,
                max_tokens=max(2048, min(4096, max_tokens)),
            )
            relations = link_out["relations"]
            rejected_relations = link_out["rejected"]
            relation_conflicts_preview = link_out["conflicts_preview"]
            link_extract_info.update(link_out.get("stats") or {})
            link_extract_info["attempted"] = True
            if link_extract_info.get("budget_paused"):
                budget_state["paused"] = True
                if link_extract_info.get("budget_details"):
                    budget_state["details"] = link_extract_info["budget_details"]
        except Exception as exc:
            link_extract_info["error"] = type(exc).__name__

    counts = counts_by_status(candidates)
    new_tokens = 0
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM ai_usage_ledger "
            "WHERE job_id = ? AND status = 'settled'",
            (job_id,),
        ).fetchone()
        new_tokens = int(row[0] or 0)

    status_str = "paused_budget" if budget_state["paused"] else "succeeded"
    result = {
        "status": status_str,
        "job_id": job_id,
        "prompt_version": prompt_version,
        "extraction_mode": mode,
        "relevance_policy": relevance_policy,
        "document_type": doc_type_code,
        "force_extract": bool(force_extract),
        "do_infer_risk": bool(do_infer_risk),
        "do_compact_recall": compact_recall_requested,
        "do_precision_review": precision_requested,
        "precision_review": precision_info,
        "do_atomic_split": atomic_requested,
        "atomic_split_policy": atomic_split_policy,
        "atomic_max_parents": int(atomic_max_parents),
        "atomic_split": atomic_info,
        "do_precision_rules": precision_rules_requested,
        "precision_rules": precision_rules_info,
        "recall_pass": recall_info,
        "document_summary": triage_info.get("document_summary") or "",
        "triage": triage_info,
        "relevance": relevance_info,
        "dedup": dedup_info,
        "enrich": enrich_info,
        "infer_risk": infer_info,
        "text": text,
        "text_hash": sha256_hex(text),
        "candidates": candidates,
        "rejected_candidates": rejected_cands,
        "counts": counts,
        "failed_chunks": failed_chunks,
        "stats": {
            **stats, "chunks_total": len(chunks), "tokens": new_tokens,
            "triage": {"document_type": doc_type_code, "extract_enabled": triage_info["extract_enabled"]},
            "relevance": {
                k: relevance_info.get(k)
                for k in ("policy", "enabled", "kept", "advisory_kept", "filtered_out", "high_signal_kept", "batches", "llm_calls", "unclassified_kept", "retries", "incomplete", "mixed_chunks", "soft_kept")
            },
            "dedup": {k: dedup_info.get(k) for k in ("before", "after", "merged", "reduction", "triggered_groups")},
            "enrich": {k: enrich_info.get(k) for k in ("attempted", "batches", "received", "candidates_enriched", "fields_applied", "fields_rejected", "length_responses", "retries", "incomplete", "failed")},
            "infer_risk": {k: infer_info.get(k) for k in ("enabled", "attempted", "llm_calls", "added", "duplicates_removed")},
            "link_extract": {k: link_extract_info.get(k) for k in ("direct", "pair_candidates", "llm", "rejected", "length_responses", "retries")},
            "recall_pass": {k: recall_info.get(k) for k in ("enabled", "selected", "skipped", "llm_calls", "added", "after_dedup", "truncations", "coverage_threshold", "failed_chunks", "retries", "retry_errors")},
            "precision_review": {k: precision_info.get(k) for k in ("reviewed", "dropped", "merged", "kept", "errors", "by_reason")},
            "atomic_split": {k: atomic_info.get(k) for k in ("reviewed", "split_candidates", "atomic_children", "skipped", "errors", "by_reason", "skipped_by_policy", "skipped_by_cap", "children_filtered")},
            "precision_rules": {k: precision_rules_info.get(k) for k in ("enabled", "reviewed", "dropped", "kept", "by_reason")},
        },
        "clusters": [
            {"cluster_id": cid, "name": cluster_names.get(cid, ""), "candidate_ids": [candidates[i]["candidate_id"] for i in idxs]}
            for cid, idxs in cluster_map.items()
        ],
        "gap_fill": gap_fill_info,
        "merge_review": merge_review_info,
        "requested_kinds": requested_kinds,
        "relations": relations,
        "rejected_relations": rejected_relations,
        "relation_conflicts_preview": relation_conflicts_preview,
        "link_extract": link_extract_info,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
    if budget_state["details"]:
        result["budget_details"] = budget_state["details"]

    if job_id and not job_id.startswith("adhoc-"):
        _save_job_result_json(db_path, job_id, result)

    return result


def _has_running_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _run_coro_sync(coro):
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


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


def _prepare_budget_row(db_path: Path, job_id: str) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO ai_job_budgets (job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
            "SELECT id, json_extract(payload_json, '$.max_tokens'), json_extract(payload_json, '$.max_cost_yuan'), 0, 0, ? "
            "FROM job_queue WHERE id = ?",
            (now, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _save_job_result_json(db_path: Path, job_id: str, result: dict) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "UPDATE job_queue SET result_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(result, ensure_ascii=False), now, job_id),
        )
        conn.commit()
    finally:
        conn.close()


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
