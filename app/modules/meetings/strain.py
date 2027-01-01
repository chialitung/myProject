"""Strain signals for normal-tier meeting summaries.

Pure read-only heuristics over validated analysis output and source turns.
Does not mutate prompts, model parameters, or stored analysis results.
Only normal-tier results are evaluated; advanced-tier results never trigger
an upgrade suggestion back to themselves.
"""

from __future__ import annotations

import re

from app.modules.meetings import insights

MIN_REJECTED = 2
MIN_TIME_FALLBACKS = 1
MIN_CROSS_BATCH_ITEMS = 3
MIN_INFERRED_RATIO = 0.25
MIN_INFERRED_ITEMS = 4
MIN_REVISION_MARKERS = 5
MIN_UNASSIGNED_RATIO = 0.2
MIN_UNASSIGNED_TURNS = 5
MIN_LONG_PARTS_FOR_SPEAKERS = 3
MIN_SPEAKERS_FOR_LONG = 5

_TIME_RE = re.compile(
    r"(?:[上下本这]*周[一二三四五六日天]|今天|明天|后天|昨天|[0-9]+[月号日点])"
    r"(?:早上|上午|中午|下午|晚上|晚|早)?[前后内]?"
)
_REVISION_RE = re.compile(r"改成|改为|取消|撤销|算了|刚说错|说错了|推迟|延期|提前")


def _row_map(rows: list[dict]) -> dict[int, dict]:
    return {r["id"]: r for r in rows if isinstance(r.get("id"), int)}


def _time_mismatch_count(items: list[dict], sources: dict[int, dict]) -> int:
    count = 0
    for claim in items:
        if claim.get("category") not in ("决议", "行动项"):
            continue
        refs = sorted({r for r in claim.get("refs", []) if r in sources})
        if not refs:
            continue
        words = " ".join(sources[r]["text"].strip() for r in refs)
        text = str(claim.get("text") or "").strip()
        src_times = set(_TIME_RE.findall(words))
        dst_times = set(_TIME_RE.findall(text))
        # Verbatim fallback inside validate() joins source sentences verbatim;
        # unexpected time tokens in text indicate altered time boundaries.
        if (text and text == words.strip()) or (dst_times - src_times):
            count += 1
    return count


def _cross_batch_count(items: list[dict], rows: list[dict]) -> int:
    batch_of: dict[int, int] = {}
    for idx, part in enumerate(insights.batches(rows)):
        for row in part:
            batch_of[row["id"]] = idx
    count = 0
    for claim in items:
        if claim.get("speaker"):
            continue
        batches_hit = {batch_of[r] for r in claim.get("refs", []) if r in batch_of}
        if len(batches_hit) > 1:
            count += 1
    return count


def compute_strain(result: dict | None, rows: list[dict]) -> dict:
    """Return {triggered, reasons, signals} for a saved analysis result."""
    items = list((result or {}).get("items") or [])
    sources = _row_map(rows)
    rejected = int((result or {}).get("rejected") or 0)
    parts = int((result or {}).get("parts") or 1)
    time_fallbacks = _time_mismatch_count(items, sources)
    cross_batch_items = _cross_batch_count(items, rows)
    inferred = sum(1 for c in items if c.get("kind") == "AI推断")
    inferred_ratio = round(inferred / len(items), 3) if items else 0.0
    total_turns = len(rows)
    unassigned = sum(1 for r in rows if not r.get("speaker"))
    unassigned_ratio = round(unassigned / total_turns, 3) if total_turns else 0.0
    revision_markers = sum(len(_REVISION_RE.findall(r.get("text") or "")) for r in rows)
    speaker_count = len({r["speaker"] for r in rows if r.get("speaker")})
    signals = {
        "rejected": rejected,
        "time_fallbacks": time_fallbacks,
        "cross_batch_items": cross_batch_items,
        "inferred_ratio": inferred_ratio,
        "unassigned_ratio": unassigned_ratio,
        "revision_markers": revision_markers,
        "parts": parts,
        "speaker_count": speaker_count,
    }
    tier = (result or {}).get("tier") or "normal"
    if not result or tier == "advanced":
        return dict(triggered=False, reasons=[], signals=signals)

    hard_reasons: list[str] = []
    if rejected >= MIN_REJECTED:
        hard_reasons.append(f"{rejected} 条结果未通过原文引用或说话人归属校验，已被剔除")
    if time_fallbacks >= MIN_TIME_FALLBACKS:
        hard_reasons.append(f"{time_fallbacks} 条决议或行动项的期限未能准确转述，已回退原话")

    soft_hits: list[str] = []
    if cross_batch_items >= MIN_CROSS_BATCH_ITEMS:
        soft_hits.append(f"{cross_batch_items} 条纪要拼接了跨批次发言，跨段合并负担较重")
    if len(items) >= MIN_INFERRED_ITEMS and inferred_ratio >= MIN_INFERRED_RATIO:
        soft_hits.append(f"AI 推断条目占 {inferred_ratio * 100:.0f}%，推断成分偏高")
    if revision_markers >= MIN_REVISION_MARKERS:
        soft_hits.append(f"原文出现 {revision_markers} 处改口、延期或取消表述，需核对最新口径")
    if total_turns >= MIN_UNASSIGNED_TURNS and unassigned_ratio > MIN_UNASSIGNED_RATIO:
        soft_hits.append(f"{unassigned_ratio * 100:.0f}% 的发言尚未确认说话人归属")
    if parts >= MIN_LONG_PARTS_FOR_SPEAKERS and speaker_count >= MIN_SPEAKERS_FOR_LONG:
        soft_hits.append(f"内容跨 {parts} 批且涉及 {speaker_count} 位说话人，归属关系复杂")

    triggered = bool(hard_reasons) or len(soft_hits) >= 2
    reasons = (hard_reasons + soft_hits)[:4] if triggered else []
    return dict(triggered=triggered, reasons=reasons, signals=signals)
