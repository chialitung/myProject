"""Pure v5 material helpers: triage, relevance filtering, dedup, semantic collapse, enrichment."""

from __future__ import annotations

import copy
import difflib
import json
import re
from collections import Counter
from typing import Any, Mapping

from app.modules.ai.adjudicator import STATUS_BY_KIND
from app.modules.ai.evidence import (
    check_negation_flip,
    check_numeric_consistency,
    extract_number_info,
    find_deadline_words,
    make_evidence_id,
    normalize_text,
)

EXTRACTION_MODES = ("balanced", "high_recall")
RELEVANCE_POLICIES = ("advisory", "strict")
DOCUMENT_TYPE_LABELS = {
    "requirement": "需求",
    "advance": "推进",
    "progress": "进度",
    "bid": "述标",
    "knowledge_sharing": "知识分享",
    "general": "通用",
}
DOCUMENT_TYPE_ALIASES = {
    "requirement": "requirement",
    "需求": "requirement",
    "需求文档": "requirement",
    "req": "requirement",
    "advance": "advance",
    "coordination": "advance",
    "推进": "advance",
    "推进沟通": "advance",
    "progress": "progress",
    "进度": "progress",
    "进度汇报": "progress",
    "bid": "bid",
    "述标": "bid",
    "投标": "bid",
    "proposal": "bid",
    "knowledge_sharing": "knowledge_sharing",
    "knowledge-sharing": "knowledge_sharing",
    "knowledge": "knowledge_sharing",
    "知识分享": "knowledge_sharing",
    "general": "general",
    "通用": "general",
}

RELEVANCE_CATEGORIES = (
    "new_requirement",
    "action",
    "explicit_risk",
    "agenda",
    "completed_progress",
    "existing_capability",
    "general_information",
)
EXTRACT_RELEVANCE_CATEGORIES = frozenset(RELEVANCE_CATEGORIES[:4])
CATEGORY_LABEL_ALIASES = {
    "新需求": "new_requirement",
    "需求": "new_requirement",
    "行动": "action",
    "待办": "action",
    "风险": "explicit_risk",
    "议程": "agenda",
    "已完成进展": "completed_progress",
    "既有能力": "existing_capability",
    "供应商既有能力": "existing_capability",
    "一般信息": "general_information",
    "一般观点": "general_information",
}

_ACTION_VERB_RE = re.compile(r"完成|上线|交付|发布|评审|验收|修复|推进|确认|提交|跟进|排查|部署|联调|回归|落实|整改|输出")
_NEW_REQ_RE = re.compile(r"需求|客户要求|客户提出|客户希望|须支持|需支持|必须支持|必须实现|要求系统|期望|验收标准|验收口径")
_RISK_RE = re.compile(r"风险|隐患|可能导致|可能引发|可能拖慢|可能超时|延期风险|延期|瓶颈|依赖阻塞|不确定能否")
_AGENDA_RE = re.compile(r"议程|议题|汇报事项|待决策|请决策|需决策|讨论事项|决策点")
_COMPLETED_RE = re.compile(r"已完成|已经完?成|已上线|已交付|已发布|已通过验收|已完成验收|已实现|目前已经|已经上线")
_EXISTING_RE = re.compile(r"已支持|已经支持|已具备|已经具备|现有能力|既有能力|成熟能力|内置|开箱即用|平台支持|产品能力")
_FUTURE_ACTION_RE = re.compile(r"需在|须在|需要在|计划在|将于|下周|本周内|月底前|前完成|截止|待办|下一步|责任人|负责.*(?:完成|跟进|推进)")


def normalize_extraction_mode(value: Any) -> str:
    mode = str(value or "balanced").strip().lower()
    if mode not in EXTRACTION_MODES:
        raise ValueError(f"extraction_mode 仅支持 balanced 或 high_recall（收到 {value!r}）")
    return mode


def normalize_relevance_policy(value: Any) -> str:
    policy = str(value or "advisory").strip().lower()
    if policy not in RELEVANCE_POLICIES:
        raise ValueError(f"relevance_policy 仅支持 advisory 或 strict（收到 {value!r}）")
    return policy


def normalize_document_type(value: Any) -> str | None:
    if value is None or value == "":
        return None
    key = str(value).strip()
    return DOCUMENT_TYPE_ALIASES.get(key) or DOCUMENT_TYPE_ALIASES.get(key.lower())


def _clean_transcript_text(text: str) -> str:
    s = re.sub(r"\[\d{1,2}:\d{2}(?::\d{2})?\]", " ", str(text or ""))
    s = re.sub(r"讲话人\d+[:：]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _document_summary(text: str, limit: int = 420) -> str:
    clean = _clean_transcript_text(text)
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?])|\n", clean) if len(p.strip()) >= 12]
    chosen: list[str] = []
    total = 0
    for p in parts:
        if p in chosen:
            continue
        chosen.append(p)
        total += len(p)
        if len(chosen) >= 4 or total >= limit:
            break
    summary = "".join(chosen).strip() if chosen else clean[:limit]
    return summary[:limit]


def triage_document(
    text: str,
    document_type: str | None = None,
    *,
    force_extract: bool = False,
    extraction_mode: str = "balanced",
) -> dict[str, Any]:
    mode = normalize_extraction_mode(extraction_mode)
    explicit_code = normalize_document_type(document_type)
    if document_type not in (None, "") and explicit_code is None:
        raise ValueError(f"不支持的 document_type: {document_type!r}")

    head = text[:5000]
    full_sample = text[:24000]
    ks_strong = re.findall(
        r"知识分享|经验分享|实战分享|专家分享|培训分享|带来分享|掌声有请|讲师|沙龙活动|培训课程|最佳实践|方法论",
        full_sample,
    )
    ks_soft = re.findall(r"培训|课程|嘉宾|各位.{0,6}朋友|案例|主讲|授课", head)
    project_hard = re.findall(r"客户提出|客户要求|项目风险|需求变更|里程碑延期|项目推进会|述标要求", head)
    ks_score = len(set(ks_strong)) * 2 + min(3, len(ks_soft))
    auto_code = "general"
    signals: list[str] = []

    if ks_score >= 6 and len(ks_strong) >= 2 and (not project_hard or ks_score >= 10):
        auto_code = "knowledge_sharing"
        signals = sorted(set(ks_strong))[:5]
    else:
        bid_strong = re.findall(r"述标|投标|评标|标书|应标", full_sample)
        req_hits = re.findall(r"需求规格|需求说明|功能需求|需求清单|用户故事|验收标准|需求讨论", full_sample)
        progress_hits = re.findall(r"项目进度|项目进展|进度汇报|进展汇报|周报|里程碑进度", full_sample)
        advance_hits = re.findall(r"项目推进|推进会议|推进会|推进计划|下一步安排", full_sample)
        if len(bid_strong) >= 1:
            auto_code, signals = "bid", sorted(set(bid_strong))[:5]
        elif len(req_hits) >= 1:
            auto_code, signals = "requirement", sorted(set(req_hits))[:5]
        elif len(advance_hits) >= 1:
            auto_code, signals = "advance", sorted(set(advance_hits))[:5]
        elif len(progress_hits) >= 1:
            auto_code, signals = "progress", sorted(set(progress_hits))[:5]

    if auto_code == "knowledge_sharing" and re.search(
        r"(?:本项目|会后|客户(?:要求|提出)|下一步安排|项目组|项目行动|会议决定|落实事项)"
        r"[^。！？\n]{0,100}(?:负责|交付|提交|必须|上线|截止|评审|改为|延期|完成)", text
    ):
        auto_code, signals = "advance", ["分享中包含项目行动"]
    code = explicit_code or auto_code
    label = DOCUMENT_TYPE_LABELS[code]
    explicit_non_ks_override = explicit_code is not None and code != "knowledge_sharing" and auto_code == "knowledge_sharing"
    extract_enabled = True
    skip_reason = None
    if code == "knowledge_sharing" and not force_extract:
        extract_enabled = False
        skip_reason = "knowledge_sharing_summary_only"

    summary = _document_summary(text)
    confidence = 0.95 if explicit_code else (0.9 if code == auto_code and code != "general" else (0.65 if code != "general" else 0.55))
    return {
        "document_type": code,
        "type": code,
        "label": label,
        "document_type_label": label,
        "auto_document_type": auto_code,
        "auto_label": DOCUMENT_TYPE_LABELS[auto_code],
        "method": "explicit" if explicit_code else "rule",
        "explicit": explicit_code is not None,
        "explicit_non_knowledge_override": explicit_non_ks_override,
        "force_extract": bool(force_extract),
        "extraction_mode": mode,
        "confidence": confidence,
        "signals": signals,
        "extract_enabled": extract_enabled,
        "skip_reason": skip_reason,
        "document_summary": summary,
        "summary": summary,
    }


def has_high_signal(text: str) -> bool:
    s = str(text or "")
    if not s.strip():
        return False
    if _EXISTING_RE.search(s) and not _NEW_REQ_RE.search(s) and not _FUTURE_ACTION_RE.search(s):
        return False
    if _COMPLETED_RE.search(s) and not _FUTURE_ACTION_RE.search(s):
        return False
    if find_deadline_words(s) and (_ACTION_VERB_RE.search(s) or _NEW_REQ_RE.search(s)):
        return True
    if _NEW_REQ_RE.search(s):
        return True
    if _RISK_RE.search(s) and re.search(r"影响|导致|无法|延期|超时|中断|风险|隐患", s):
        return True
    if re.search(r"(?:不得|禁止|必须|务必)", s) and not _COMPLETED_RE.search(s):
        return True
    if _FUTURE_ACTION_RE.search(s) and _ACTION_VERB_RE.search(s):
        return True
    return bool(re.search(r"\d+(?:\.\d+)?\s*(?:天|个工作日|周|个月|月|%)", s) and _ACTION_VERB_RE.search(s))


def rule_classify_chunk(text: str) -> str:
    s = str(text or "")
    if not s.strip():
        return "general_information"
    has_demand = bool(_NEW_REQ_RE.search(s))
    has_future = bool(_FUTURE_ACTION_RE.search(s) and _ACTION_VERB_RE.search(s))
    if _EXISTING_RE.search(s) and not has_demand and not has_future:
        return "existing_capability"
    if _COMPLETED_RE.search(s) and not has_future and not has_demand:
        return "completed_progress"
    if _RISK_RE.search(s) and re.search(r"风险|隐患|可能|延期|超时|中断|依赖", s):
        return "explicit_risk"
    if has_demand or ("不得" in s or "禁止" in s or "必须" in s):
        return "new_requirement"
    if _AGENDA_RE.search(s):
        return "agenda"
    if has_future or (_ACTION_VERB_RE.search(s) and re.search(r"负责|跟进|提交|安排|落实|推进|整改|联调", s)):
        return "action"
    return "general_information"


def _chunk_attr(chunk: Any, key: str, default: Any = None) -> Any:
    return chunk.get(key, default) if isinstance(chunk, dict) else getattr(chunk, key, default)


def normalize_relevance_category(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip()
    if v == "unclassified":
        return v
    if v in RELEVANCE_CATEGORIES:
        return v
    return CATEGORY_LABEL_ALIASES.get(v)


def _canonical_category(value: Any) -> str | None:
    return normalize_relevance_category(value)


RELEVANCE_MIN_CONFIDENCE = 0.6


def _relevance_confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if 0.0 <= val <= 1.0 else None


def apply_chunk_relevance(
    chunks: list[Any],
    labels_by_index: Mapping[Any, Any] | None,
    *,
    extraction_mode: str = "balanced",
    force_keep: bool = False,
    relevance_policy: str = "advisory",
) -> tuple[list[Any], dict[str, Any]]:
    mode = normalize_extraction_mode(extraction_mode)
    policy = normalize_relevance_policy(relevance_policy)
    advisory_mode = policy == "advisory" and mode == "balanced"
    labels = labels_by_index or {}
    kept: list[Any] = []
    entries: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    llm_count = 0
    high_signal_kept = 0
    unclassified_count = 0
    unclassified_kept = 0
    mixed_chunks = 0
    soft_kept = 0

    for pos, chunk in enumerate(chunks):
        idx = int(_chunk_attr(chunk, "index", pos))
        raw_label = labels.get(idx, labels.get(str(idx)))
        categories: list[str] = []
        pip: bool | None = None
        confidence: float | None = None
        if isinstance(raw_label, dict):
            raw_cats = raw_label.get("categories")
            if isinstance(raw_cats, list):
                for item in raw_cats:
                    c = normalize_relevance_category(item)
                    if c in RELEVANCE_CATEGORIES and c not in categories:
                        categories.append(c)
            legacy_cat = normalize_relevance_category(
                raw_label.get("category") or raw_label.get("label") or raw_label.get("type")
            )
            if legacy_cat in RELEVANCE_CATEGORIES and legacy_cat not in categories:
                categories.append(legacy_cat)
            raw_pip = raw_label.get("project_item_present")
            if type(raw_pip) is bool:
                pip = raw_pip
            confidence = _relevance_confidence(raw_label.get("confidence"))
        else:
            legacy_cat = normalize_relevance_category(raw_label)
            if legacy_cat in RELEVANCE_CATEGORIES:
                categories = [legacy_cat]

        rule_derived = False
        if advisory_mode and not categories and pip is None:
            rule_cat = rule_classify_chunk(str(_chunk_attr(chunk, "text", "") or ""))
            categories = [rule_cat]
            pip = rule_cat in EXTRACT_RELEVANCE_CATEGORIES
            rule_derived = True

        relevant_cats = [c for c in categories if c in EXTRACT_RELEVANCE_CATEGORIES]
        negative_cats = [c for c in categories if c not in EXTRACT_RELEVANCE_CATEGORIES]
        has_usable_label = bool(categories) or pip is not None
        is_unclassified = not has_usable_label
        is_mixed = bool(negative_cats and (relevant_cats or pip is True))
        if is_mixed:
            mixed_chunks += 1

        primary_cat = relevant_cats[0] if relevant_cats else (categories[0] if categories else "unclassified")
        counts[primary_cat] += 1
        if is_unclassified:
            unclassified_count += 1
        else:
            llm_count += 1

        text = str(_chunk_attr(chunk, "text", "") or "")
        high_signal = has_high_signal(text)
        bypass = mode == "high_recall" or force_keep
        positive_keep = pip is True or bool(relevant_cats)
        explicit_negative = pip is False and not relevant_cats and confidence is not None and confidence >= RELEVANCE_MIN_CONFIDENCE
        keep = True if (bypass or advisory_mode) else (positive_keep or not explicit_negative or high_signal)
        fallback = keep and not positive_keep and high_signal and not bypass
        if fallback:
            high_signal_kept += 1
        elif keep and not bypass and not advisory_mode and not positive_keep and not high_signal:
            soft_kept += 1
        if keep:
            kept.append(chunk)
            if is_unclassified:
                unclassified_kept += 1
        entry = {
            "chunk_index": idx,
            "category": primary_cat,
            "categories": list(categories),
            "project_item_present": pip,
            "confidence": raw_label.get("confidence") if isinstance(raw_label, dict) and "confidence" in raw_label else confidence,
            "keep": keep,
            "high_signal": high_signal,
            "high_signal_fallback": fallback,
            "mixed": is_mixed,
            "source": "rule_advisory" if rule_derived else ("unclassified" if is_unclassified else "llm"),
        }
        entries.append(entry)

    info = {
        "policy": policy,
        "relevance_policy": policy,
        "advisory": advisory_mode,
        "advisory_kept": len(kept) if advisory_mode else 0,
        "enabled": mode == "balanced" and policy == "strict" and not force_keep,
        "skipped": mode == "high_recall" or force_keep or advisory_mode,
        "extraction_mode": mode,
        "min_confidence": RELEVANCE_MIN_CONFIDENCE,
        "total": len(chunks),
        "classified": llm_count,
        "rule_fallback": sum(1 for e in entries if e["source"] == "rule_advisory"),
        "unclassified": unclassified_count,
        "unclassified_kept": unclassified_kept,
        "mixed_chunks": mixed_chunks,
        "soft_kept": soft_kept,
        "incomplete": 0 if (bypass or advisory_mode) else unclassified_count,
        "kept": len(kept),
        "filtered_out": len(chunks) - len(kept),
        "high_signal_kept": high_signal_kept,
        "categories": dict(counts),
        "chunks": entries,
    }
    return kept, info


def _chunk_bounds(chunk: Any) -> tuple[int, int]:
    start = int(_chunk_attr(chunk, "start_offset", 0) or 0)
    end_val = _chunk_attr(chunk, "end_offset", None)
    end = int(end_val) if type(end_val) is int else start + len(str(_chunk_attr(chunk, "text", "") or ""))
    return start, max(start, end)


def _chunk_ev_intervals(cand: dict[str, Any], start: int, end: int) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for ev in cand.get("evidences") or []:
        if isinstance(ev, dict) and type(ev.get("start")) is int and type(ev.get("end")) is int:
            s, e = max(start, ev["start"]), min(end, ev["end"])
            if e > s:
                intervals.append((s, e))
    if not intervals and type(cand.get("evidence_start")) is int and type(cand.get("evidence_end")) is int:
        s = max(start, int(cand["evidence_start"]))
        e = min(end, int(cand["evidence_end"]))
        if e > s:
            intervals.append((s, e))
    return intervals


def chunk_evidence_coverage(chunk: Any, candidates: list[dict[str, Any]]) -> float:
    start, end = _chunk_bounds(chunk)
    if end <= start:
        return 0.0
    intervals = sorted(
        iv for c in candidates if isinstance(c, dict)
        for iv in _chunk_ev_intervals(c, start, end)
    )
    covered = 0
    cur_s: int | None = None
    cur_e = 0
    for s, e in intervals:
        if cur_s is None:
            cur_s, cur_e = s, e
        elif s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            covered += cur_e - cur_s
            cur_s, cur_e = s, e
    if cur_s is not None:
        covered += cur_e - cur_s
    return round(min(1.0, covered / (end - start)), 4)


def select_compact_recall_chunks(
    chunks: list[Any],
    first_pass_candidates: list[dict[str, Any]],
    *,
    coverage_threshold: float = 0.35,
    max_existing_candidates: int = 1,
) -> tuple[list[Any], dict[str, Any]]:
    threshold = float(coverage_threshold)
    active_cands = [c for c in first_pass_candidates if isinstance(c, dict) and c.get("status") != "rejected" and not c.get("filtered_out")]
    selected: list[Any] = []
    details: list[dict[str, Any]] = []
    for pos, chunk in enumerate(chunks):
        idx = int(_chunk_attr(chunk, "index", pos))
        start, end = _chunk_bounds(chunk)
        local: list[dict[str, Any]] = []
        for c in active_cands:
            c_chunk = c.get("chunk_index")
            if c_chunk == idx or (c_chunk is None and _chunk_ev_intervals(c, start, end)):
                local.append(c)
        cov = chunk_evidence_coverage(chunk, local)
        reasons: list[str] = []
        if cov < threshold:
            reasons.append("low_coverage")
        if len(local) <= max_existing_candidates:
            reasons.append("few_candidates")
        is_selected = bool(reasons)
        if is_selected:
            selected.append(chunk)
        details.append({
            "chunk_index": idx, "coverage": cov, "candidates": len(local),
            "selected": is_selected, "reasons": reasons,
        })
    return selected, {
        "coverage_threshold": threshold,
        "selected": len(selected),
        "skipped": len(chunks) - len(selected),
        "chunks": details,
    }


def _candidate_kind(cand: dict[str, Any]) -> str:
    return str((cand.get("data") or {}).get("kind") or cand.get("kind") or "")


def _candidate_quotes(cand: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for ev in cand.get("evidences") or []:
        if isinstance(ev, dict) and isinstance(ev.get("quote"), str) and ev["quote"].strip():
            out.append(ev["quote"])
        elif isinstance(ev, str) and ev.strip():
            out.append(ev)
    q = cand.get("evidence_quote")
    if isinstance(q, str) and q.strip():
        out.append(q)
    return list(dict.fromkeys(out))


def _evidence_spans(cand: dict[str, Any]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for ev in cand.get("evidences") or []:
        if isinstance(ev, dict) and type(ev.get("start")) is int and type(ev.get("end")) is int:
            if ev["end"] > ev["start"]:
                spans.append((ev["start"], ev["end"]))
    if not spans and type(cand.get("evidence_start")) is int and type(cand.get("evidence_end")) is int:
        if cand["evidence_end"] > cand["evidence_start"]:
            spans.append((cand["evidence_start"], cand["evidence_end"]))
    return spans


def span_overlap_ratio(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    shorter = min(a[1] - a[0], b[1] - b[0])
    return inter / shorter if shorter > 0 else 0.0


def evidence_related(a: dict[str, Any], b: dict[str, Any], *, min_quote_chars: int = 1) -> bool:
    for qa in _candidate_quotes(a):
        na = normalize_text(qa)
        for qb in _candidate_quotes(b):
            nb = normalize_text(qb)
            if not na or not nb:
                continue
            if na == nb or (min(len(na), len(nb)) >= min_quote_chars and (na in nb or nb in na)):
                return True
    for sa in _evidence_spans(a):
        for sb in _evidence_spans(b):
            if span_overlap_ratio(sa, sb) >= 0.5:
                return True
    return False


def _text_sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def evidence_or_fact_related(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if not _candidate_kind(a) or _candidate_kind(a) != _candidate_kind(b):
        return False
    if evidence_related(a, b):
        return True
    da, db = a.get("data") or {}, b.get("data") or {}
    for field in ("action", "statement", "user_story"):
        va, vb = normalize_text(str(da.get(field) or "")), normalize_text(str(db.get(field) or ""))
        if len(va) >= 6 and len(vb) >= 6 and (va == vb or _text_sim(va, vb) >= 0.78):
            return True
    for field in ("requirement_id", "target_requirement_id"):
        if da.get(field) and da.get(field) == db.get(field):
            return True
    sa, sb = _evidence_spans(a), _evidence_spans(b)
    if sa and sb:
        dist = min(max(0, max(x[0], y[0]) - min(x[1], y[1])) for x in sa for y in sb)
        ta = normalize_text(str(da.get("title") or a.get("title") or ""))
        tb = normalize_text(str(db.get("title") or b.get("title") or ""))
        if dist <= 120 and (ta and tb and _text_sim(ta, tb) >= 0.45):
            return True
    return False


_DEDUP_FACT_FIELDS = (
    "owner", "due_date", "plan_start", "plan_end", "status", "priority", "agenda_type",
    "module_id", "stage_id", "requester", "proposed_at", "review_date",
)


def _field_value_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _merge_evidence_list(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ev_out: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for item in items:
        evs = item.get("evidences") or []
        if not evs and item.get("evidence_quote"):
            evs = [{
                "quote": item.get("evidence_quote"),
                "start": item.get("evidence_start"),
                "end": item.get("evidence_end"),
            }]
        for ev in evs:
            if isinstance(ev, str):
                ev = {"quote": ev, "start": None, "end": None}
            if not isinstance(ev, dict) or not ev.get("quote"):
                continue
            s, e = ev.get("start"), ev.get("end")
            key = (s, e, normalize_text(str(ev["quote"])))
            if key in seen:
                continue
            seen.add(key)
            entry = dict(ev)
            if not entry.get("evidence_id") and type(s) is int and type(e) is int:
                entry["evidence_id"] = make_evidence_id(s, e, str(ev["quote"]))
            ev_out.append(entry)
    return ev_out


def _append_reason(cand: dict[str, Any], code: str, message: str, *, severity: str = "warning", fields: list[str] | None = None) -> None:
    reasons = list(cand.get("reasons") or [])
    if not any(r.get("code") == code for r in reasons):
        reason: dict[str, Any] = {"code": code, "severity": severity, "message": message}
        if fields:
            reason["fields"] = fields
        reasons.append(reason)
    cand["reasons"] = reasons
    codes = set(cand.get("reason_codes") or []) | {r["code"] for r in reasons if r.get("severity") != "info"}
    cand["reason_codes"] = sorted(codes)


def _combine_candidate_group(items: list[dict[str, Any]]) -> dict[str, Any]:
    base = copy.deepcopy(next((c for c in items if c.get("status") == "accepted"), items[0]))
    data = dict(base.get("data") or {})
    conflicts: dict[str, list[Any]] = {}
    for field in _DEDUP_FACT_FIELDS:
        vals = [c["data"][field] for c in items if isinstance(c.get("data"), dict) and c["data"].get(field) is not None]
        unique: dict[str, Any] = {}
        for v in vals:
            unique.setdefault(_field_value_key(v), v)
        if len(unique) > 1:
            conflicts[field] = list(unique.values())
            first_val = next(c["data"].get(field) for c in items if c.get("data", {}).get(field) is not None)
            data[field] = first_val
        elif not data.get(field) and vals:
            data[field] = vals[0]
    for item in items[1:]:
        for k, v in (item.get("data") or {}).items():
            if k not in data or data[k] in (None, "", []):
                data[k] = copy.deepcopy(v)

    all_reasons: list[dict] = []
    seen_r: set[tuple[str, str]] = set()
    for item in items:
        for r in item.get("reasons") or []:
            key = (str(r.get("code")), str(r.get("message")))
            if key not in seen_r:
                seen_r.add(key)
                all_reasons.append(dict(r))
    base["data"] = data
    base["title"] = data.get("title") or base.get("title")
    base["reasons"] = all_reasons
    base["reason_codes"] = sorted({r["code"] for r in all_reasons if r.get("severity") != "info"})

    ev_list = _merge_evidence_list(items)
    base["evidences"] = ev_list
    base["evidence_quotes"] = [e["quote"] for e in ev_list]
    primary = next((e for e in ev_list if e.get("start") is not None), ev_list[0] if ev_list else {})
    base["evidence_quote"] = primary.get("quote") or base.get("evidence_quote") or ""
    base["evidence_start"] = primary.get("start") if ev_list else base.get("evidence_start")
    base["evidence_end"] = primary.get("end") if ev_list else base.get("evidence_end")
    base["merged_count"] = sum(int(c.get("merged_count") or 1) for c in items)
    base["fact_role"] = base.get("fact_role") or next((c.get("fact_role") for c in items if c.get("fact_role")), None)

    any_review = any(c.get("status") == "needs_review" for c in items)
    if conflicts:
        base["conflict_fields"] = sorted(conflicts)
        base["conflict_values"] = conflicts
        _append_reason(
            base,
            "fact_conflict",
            f"去重候选的字段值冲突（{'、'.join(sorted(conflicts))}），已保留首值并转人工复核",
            fields=sorted(conflicts),
        )
    if conflicts or any_review:
        base["status"] = "needs_review"
        base["default_selected"] = False
    elif all(c.get("status") == "accepted" for c in items):
        base["status"] = "accepted"
        base["default_selected"] = True
    if base.get("origin") == "inferred" or base.get("operation") in ("update", "link"):
        base["default_selected"] = False
        if base.get("status") == "accepted":
            base["status"] = "needs_review"
    return base


def deduplicate_with_stats(candidates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    passthrough = [copy.deepcopy(c) for c in candidates if c.get("status") == "rejected" or c.get("filtered_out")]
    items = [c for c in candidates if c.get("status") != "rejected" and not c.get("filtered_out")]
    n = len(items)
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

    for i in range(n):
        for j in range(i + 1, n):
            if (
                _candidate_kind(items[i]) == _candidate_kind(items[j])
                and not same_atomic_group(items[i], items[j])
                and evidence_related(items[i], items[j])
            ):
                union(i, j)

    groups: dict[int, list[int]] = {}
    for idx in range(n):
        groups.setdefault(find(idx), []).append(idx)
    merged_active = [_combine_candidate_group([items[i] for i in members]) for members in groups.values()]
    out = merged_active + passthrough
    multi_groups = sum(1 for members in groups.values() if len(members) >= 2)
    conflicts = sum(1 for c in merged_active if c.get("conflict_fields"))
    merged_away = n - len(merged_active)
    return out, {
        "before": len(candidates),
        "after": len(out),
        "merged": merged_away,
        "merged_groups": multi_groups,
        "conflicts": conflicts,
        "reduction": round(merged_away / n, 4) if n else 0.0,
        "reduction_ratio": round(merged_away / n, 4) if n else 0.0,
    }


def same_atomic_group(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ga, gb = a.get("atomic_group_id"), b.get("atomic_group_id")
    return bool(ga and gb and ga == gb)


def deterministic_dedup(candidates: list[dict[str, Any]], *, return_stats: bool = False):
    out, stats = deduplicate_with_stats(candidates)
    return (out, stats) if return_stats else out


deduplicate_candidates = deterministic_dedup


def apply_semantic_merge_review(
    candidates: list[dict[str, Any]],
    cluster_map: dict[str, list[int]],
    review_data: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    info: dict[str, Any] = {
        "triggered_groups": sum(1 for members in cluster_map.values() if len(members) >= 2),
        "attempted": False,
        "applied": 0,
        "duplicates": 0,
        "related": 0,
        "conflicts": 0,
        "ignored": 0,
        "merged": 0,
        "merged_groups": 0,
        "before": len(candidates),
        "after": len(candidates),
        "reduction": 0.0,
        "reduction_ratio": 0.0,
    }
    if not isinstance(review_data, dict) or not isinstance(review_data.get("decisions"), list):
        return copy.deepcopy(candidates), info

    work = copy.deepcopy(candidates)
    removed: set[int] = set()
    info["attempted"] = True
    ranks: dict[int, int] = {}
    rank_map = {"related": 1, "duplicate": 2, "conflict": 3}

    for decision in review_data["decisions"]:
        if not isinstance(decision, dict):
            info["ignored"] += 1
            continue
        cid = decision.get("cluster_id")
        verdict = decision.get("verdict") or decision.get("relation")
        if cid not in cluster_map or verdict not in rank_map:
            info["ignored"] += 1
            continue
        member_indices = [i for i in cluster_map[cid] if 0 <= i < len(work) and i not in removed]
        raw_ids = decision.get("candidate_ids")
        if isinstance(raw_ids, list) and raw_ids:
            wanted = {str(x) for x in raw_ids}
            targets = [i for i in member_indices if work[i].get("candidate_id") in wanted]
        else:
            targets = list(member_indices)
        if verdict != "related" and len(targets) < 2:
            info["ignored"] += 1
            continue

        if verdict == "duplicate":
            seen_atomic_groups: set[str] = set()
            filtered_targets: list[int] = []
            for idx in targets:
                ag = work[idx].get("atomic_group_id")
                if ag and ag in seen_atomic_groups:
                    continue
                if ag:
                    seen_atomic_groups.add(str(ag))
                filtered_targets.append(idx)
            targets = filtered_targets
            if len(targets) < 2:
                info["ignored"] += 1
                continue
            primary = targets[0]
            collapsed = _combine_candidate_group([work[i] for i in targets])
            collapsed["merge_review"] = "duplicate"
            collapsed["semantic_merged"] = True
            work[primary] = collapsed
            for idx in targets[1:]:
                removed.add(idx)
                ranks[idx] = 2
            ranks[primary] = 2
            info["duplicates"] += 1
            info["merged"] += len(targets) - 1
            info["merged_groups"] += 1
            info["applied"] += 1
        elif verdict == "conflict":
            cfields = [str(f) for f in (decision.get("conflict_fields") or []) if isinstance(f, str)][:12]
            for idx in targets:
                c = work[idx]
                c["merge_review"] = "conflict"
                c["conflict_fields"] = sorted(set(c.get("conflict_fields") or []) | set(cfields))
                _append_reason(c, "merge_conflict", f"语义复核发现字段冲突（{'、'.join(cfields) or '未指明'}）", fields=cfields)
                c["status"] = "needs_review"
                c["default_selected"] = False
                ranks[idx] = 3
            info["conflicts"] += 1
            info["applied"] += 1
        else:
            for idx in targets:
                if ranks.get(idx, 0) >= 1:
                    continue
                work[idx]["merge_review"] = "related"
                work[idx]["related_candidate_ids"] = [work[j].get("candidate_id") for j in targets if j != idx]
                ranks[idx] = 1
            info["related"] += 1
            info["applied"] += 1

    survivors = [c for i, c in enumerate(work) if i not in removed]
    info["after"] = len(survivors)
    info["reduction"] = round(info["merged"] / info["before"], 4) if info["before"] else 0.0
    info["reduction_ratio"] = info["reduction"]
    return survivors, info


ENRICH_FIELDS_BY_KIND = {
    "requirement": frozenset({
        "statement", "user_story", "description", "acceptance_criteria", "priority", "requester",
        "proposed_at", "requirement_id", "target_requirement_id", "open_questions", "requirement_type",
    }),
    "task": frozenset({
        "detail", "action", "deliverable", "owner", "due_date", "plan_start", "plan_end",
        "module_id", "stage_id", "status", "requirement_id",
    }),
    "risk": frozenset({
        "desc", "description", "event", "cause", "impact", "trigger", "mitigation", "review_date",
        "probability", "impact_level", "risk_type", "action", "status", "requirement_id",
    }),
}
_STRING_ENRICH_FIELDS = frozenset({
    "statement", "user_story", "description", "priority", "requester", "detail", "action",
    "deliverable", "owner", "status", "desc", "event", "cause", "impact", "trigger", "mitigation",
    "probability", "impact_level", "risk_type", "requirement_id", "target_requirement_id", "requirement_type",
})
_LIST_ENRICH_FIELDS = frozenset({"acceptance_criteria", "open_questions"})
_DATE_ENRICH_FIELDS = frozenset({"due_date", "plan_start", "plan_end", "review_date", "proposed_at"})
_REF_ENRICH_FIELDS = frozenset({"requirement_id", "target_requirement_id"})
_PROTECTED_ENRICH_KEYS = frozenset({
    "evidences", "evidence_quote", "evidence_quotes", "quotes", "evidence_start", "evidence_end",
    "start", "end", "evidence_id", "kind", "origin", "operation", "candidate_id",
})


def _is_valid_date_string(value: str) -> bool:
    from datetime import date

    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _date_grounded(value: str, evidence_text: str) -> bool:
    if not _is_valid_date_string(value[:10]):
        return False
    y, m, d = (int(x) for x in value[:10].split("-"))
    info = extract_number_info(evidence_text)
    dates = info.get("dates") or set()
    if any(ed == d and em == m and (ey is None or ey == y) for ey, em, ed in dates):
        return True
    compact_prefixes = (f"{y}-{m:02d}-{d:02d}", f"{y}/{m}/{d}", f"{m}月{d}日", f"{m}月{d}号")
    return any(token in evidence_text for token in compact_prefixes)


def _field_grounded(field: str, value: Any, evidence_text: str) -> dict | None:
    if field in _DATE_ENRICH_FIELDS:
        v = value.strip()[:10] if isinstance(value, str) else ""
        if not _date_grounded(v, evidence_text):
            return {"code": "numeric_mismatch" if _is_valid_date_string(v) else "invalid_date",
                    "message": f"补全日期 {value!r} 未在证据原文中找到对应日期"}
        return None
    texts = [x for x in value if isinstance(x, str)] if isinstance(value, list) else [value]
    for text in texts:
        if not isinstance(text, str):
            return {"code": "invalid_field_type", "message": f"字段 {field} 含非字符串值"}
        issue = check_numeric_consistency(evidence_text, {"title": "", "detail": text, "desc": ""})
        if issue is not None:
            return issue
        neg = check_negation_flip(evidence_text, {"title": text, "detail": text, "desc": ""})
        if neg is not None:
            return neg
    return None


def _evidence_text_for_candidate(cand: dict[str, Any], source_text: str) -> str:
    chunks: list[str] = []
    for ev in cand.get("evidences") or []:
        if not isinstance(ev, dict):
            continue
        q = ev.get("quote")
        s, e = ev.get("start"), ev.get("end")
        if isinstance(q, str) and q:
            if source_text and type(s) is int and type(e) is int and source_text[s:e].strip():
                chunks.append(source_text[s:e])
            else:
                chunks.append(q)
    if not chunks and cand.get("evidence_quote"):
        chunks.append(str(cand["evidence_quote"]))
    return "\n".join(dict.fromkeys(chunks))


def apply_material_enrich(
    candidates: list[dict[str, Any]],
    enrich_data: Any,
    *,
    source_text: str = "",
    whitelist: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    entries = enrich_data.get("items") if isinstance(enrich_data, dict) else enrich_data
    if not isinstance(entries, list):
        entries = []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("candidate_id"), str):
            grouped.setdefault(entry["candidate_id"], []).append(entry)

    out = copy.deepcopy(candidates)
    stats: dict[str, Any] = {
        "received": len(entries),
        "matched_candidates": 0,
        "candidates_enriched": 0,
        "fields_applied": 0,
        "fields_rejected": 0,
        "needs_review": 0,
        "rejected_details": [],
    }
    for cand in out:
        cid = cand.get("candidate_id")
        raw_entries = grouped.get(str(cid)) if cid else None
        if not raw_entries or cand.get("status") == "rejected":
            continue
        stats["matched_candidates"] += 1
        kind = _candidate_kind(cand)
        allowed = ENRICH_FIELDS_BY_KIND.get(kind, frozenset())
        evidence_text = _evidence_text_for_candidate(cand, source_text)
        data = dict(cand.get("data") or {})
        valid_updates: dict[str, Any] = {}
        invalid: list[tuple[str, str, str]] = []

        for raw in raw_entries:
            inner = raw.get("fields") if isinstance(raw.get("fields"), dict) else (
                raw.get("data") if isinstance(raw.get("data"), dict) else {}
            )
            merged_input = dict(inner)
            for key, value in raw.items():
                if key not in ("candidate_id", "fields", "data") and key not in merged_input:
                    merged_input[key] = value
            for field, value in merged_input.items():
                if value is None or value == "" or value == []:
                    continue
                if field not in allowed or field in _PROTECTED_ENRICH_KEYS:
                    invalid.append((field, "enrich_field_not_allowed", f"字段 {field} 不属于 {kind} 补全范围"))
                    continue
                cleaned: Any = value
                if field in _STRING_ENRICH_FIELDS or field in _DATE_ENRICH_FIELDS:
                    if not isinstance(value, str):
                        invalid.append((field, "invalid_field_type", f"字段 {field} 须为字符串"))
                        continue
                    cleaned = value.strip()
                    if field in _DATE_ENRICH_FIELDS:
                        cleaned = cleaned[:10] if _is_valid_date_string(cleaned[:10]) else cleaned
                    if field == "status":
                        if cleaned not in STATUS_BY_KIND.get(kind, ()):
                            invalid.append((field, "invalid_enum", f"status={cleaned} 不适用于 {kind}"))
                            continue
                    if field in _REF_ENRICH_FIELDS and whitelist is not None:
                        req_ids = whitelist.get("requirement_ids") or set()
                        if cleaned not in req_ids:
                            invalid.append((field, "invalid_reference_id", f"需求引用 {cleaned} 不在白名单"))
                            continue
                elif field in _LIST_ENRICH_FIELDS:
                    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                        invalid.append((field, "invalid_field_type", f"字段 {field} 须为字符串数组"))
                        continue
                    cleaned = [x.strip() for x in value if x.strip()]
                elif field in ("module_id", "stage_id"):
                    if isinstance(value, str) and value.strip().isdigit():
                        cleaned = int(value.strip())
                    elif type(value) is int:
                        cleaned = value
                    else:
                        invalid.append((field, "invalid_field_type", f"字段 {field} 须为整数"))
                        continue
                else:
                    invalid.append((field, "enrich_field_not_allowed", f"未支持的补全字段 {field}"))
                    continue

                issue = _field_grounded(field, cleaned, evidence_text)
                if issue is not None and evidence_text:
                    invalid.append((field, str(issue.get("code") or "numeric_mismatch"), str(issue.get("message") or "补全字段与证据不一致")))
                    continue
                valid_updates[field] = cleaned

        old_codes = set(cand.get("reason_codes") or [])
        data.update(valid_updates)
        cand["data"] = data
        for field, code, message in invalid:
            _append_reason(cand, code, message, fields=[field])
            _append_reason(cand, "enrich_invalid_field", f"字段补全未通过校验，已保留原字段并转人工复核（{field}）", fields=[field])
        cand["reason_codes"] = sorted(set(cand.get("reason_codes") or []) | old_codes)
        if invalid:
            cand["status"] = "needs_review"
            cand["default_selected"] = False
            stats["needs_review"] += 1
            stats["fields_rejected"] += len({x[0] for x in invalid})
            stats["rejected_details"].append({"candidate_id": cid, "fields": sorted({x[0] for x in invalid})})
        if valid_updates:
            stats["fields_applied"] += len(valid_updates)
            stats["candidates_enriched"] += 1

    # Evidence fields are never replaced by payload values; restore them from originals explicitly.
    orig_by_id = {c.get("candidate_id"): c for c in candidates}
    for cand in out:
        orig = orig_by_id.get(cand.get("candidate_id"))
        if orig is None:
            continue
        for key in ("evidences", "evidence_quote", "evidence_quotes", "evidence_start", "evidence_end"):
            if key in orig:
                cand[key] = copy.deepcopy(orig[key])
    return out, stats


enrich_candidates = apply_material_enrich
