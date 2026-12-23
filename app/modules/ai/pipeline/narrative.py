"""Grounded weekly narrative orchestration (decoupled from AiGateway via llm_call)."""

from __future__ import annotations

import math
import re
from typing import Any, Callable

from app.modules.ai.prompts.narrative import PROMPT_VERSION, SCHEMA, SYSTEM_PROMPT

_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _walk_collect_numbers(obj: Any, out: set[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        val = float(obj)
        out.add(val)
        if 0.0 < val <= 1.0:
            out.add(round(val * 100.0, 6))
        return
    if isinstance(obj, str):
        for m in _NUM_RE.finditer(obj):
            try:
                out.add(float(m.group(0)))
            except ValueError:
                continue
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _walk_collect_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk_collect_numbers(v, out)


def _walk_fact_ids(obj: Any, out: set[str]) -> None:
    if isinstance(obj, dict):
        fid = obj.get("fact_id")
        if isinstance(fid, str) and fid:
            out.add(fid)
        for v in obj.values():
            _walk_fact_ids(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk_fact_ids(v, out)


def _ungrounded_numbers(text: str, allowed: set[float]) -> list[str]:
    if not isinstance(text, str):
        return []
    out: list[str] = []
    for m in _NUM_RE.finditer(text):
        token = m.group(0)
        val = float(token)
        nxt = text[m.end() : m.end() + 1]
        if nxt in ("日", "号") and 1 <= val <= 31:
            continue
        if not any(math.isclose(val, a, rel_tol=1e-6, abs_tol=1e-6) for a in allowed):
            if token not in out:
                out.append(token)
    return out


def _skeleton_of(slot: dict, facts: dict) -> str:
    for key in ("skeleton", "narrative_md", "fact_skeleton", "text"):
        val = slot.get(key)
        if isinstance(val, str) and val.strip():
            return val
    sfacts = slot.get("facts")
    if isinstance(sfacts, list) and sfacts:
        parts = []
        for f in sfacts[:10]:
            if isinstance(f, str):
                parts.append(f)
            elif isinstance(f, dict) and isinstance(f.get("text") or f.get("label"), str):
                parts.append(str(f.get("text") or f.get("label")))
        if parts:
            return "；".join(parts) + "。"
    return str(slot.get("title") or slot.get("slot_key") or "")


def _call_llm(llm_call: Callable[[str, dict, dict], dict], payload: dict) -> dict:
    data = llm_call(SYSTEM_PROMPT, payload, SCHEMA)
    return data if isinstance(data, dict) else {}


def build_narrative_with_llm(
    facts: dict,
    slots: list[dict],
    llm_call: Callable[[str, dict, dict], dict],
) -> dict:
    allowed: set[float] = set()
    _walk_collect_numbers(facts or {}, allowed)
    fact_ids: set[str] = set()
    _walk_fact_ids(facts or {}, fact_ids)

    targets: list[tuple[int, dict, str]] = []
    out_slots: list[dict] = []
    for idx, slot in enumerate(slots or []):
        s = dict(slot or {})
        s.setdefault("narrative_md", _skeleton_of(s, facts or {}))
        out_slots.append(s)
        if s.get("edited_by_user"):
            continue
        targets.append((idx, s, _skeleton_of(s, facts or {})))

    if not targets:
        return {"slots": out_slots, "quality_review": "passed", "prompt_version": PROMPT_VERSION}

    def slot_input(s: dict, sk: str) -> dict:
        return {
            "slot_key": s.get("slot_key"),
            "title": s.get("title"),
            "skeleton": sk,
            "cited_fact_ids": [f for f in (s.get("cited_fact_ids") or []) if f in fact_ids],
        }

    base_payload = {
        "facts": facts or {},
        "slots": [slot_input(s, sk) for _i, s, sk in targets],
        "allowed_numbers_note": "成稿只能使用 facts 中出现的数字或日期号数，不得新增数字",
    }

    try:
        first = _call_llm(llm_call, base_payload)
    except Exception:
        first = {}

    returned_by_key = {
        str(row["slot_key"]): row
        for row in (first.get("slots") or [])
        if isinstance(row, dict) and row.get("slot_key") is not None
    }

    need_retry: list[tuple[int, dict, str, list[str], str]] = []
    draft_texts: dict[int, str] = {}
    draft_cites: dict[int, list[str]] = {}
    captured_bad: dict[int, list[str]] = {}

    for idx, s, sk in targets:
        skey = str(s.get("slot_key"))
        row = returned_by_key.get(skey) or {}
        txt = row.get("narrative_md")
        if not isinstance(txt, str) or not txt.strip():
            txt = sk
        cites = row.get("cited_fact_ids")
        clean_cites = [c for c in cites if isinstance(c, str) and c in fact_ids] if isinstance(cites, list) else []
        if not clean_cites:
            clean_cites = [c for c in (s.get("cited_fact_ids") or []) if c in fact_ids]
        bad_nums = _ungrounded_numbers(txt, allowed)
        draft_texts[idx] = txt
        draft_cites[idx] = clean_cites
        if bad_nums:
            need_retry.append((idx, s, sk, bad_nums, txt))
            captured_bad[idx] = list(bad_nums)

    fallback_slots: set[int] = set()
    if need_retry:
        fix_payload = {
            "facts": facts or {},
            "slots": [
                {
                    **slot_input(s, sk),
                    "previous_draft": prev,
                    "forbidden_ungrounded_numbers": nums,
                    "fix_instruction": "删除或修正 forbidden_ungrounded_numbers 中的数字，只保留事实骨架与 facts 中存在的数值",
                }
                for _i, s, sk, nums, prev in need_retry
            ],
        }
        try:
            second = _call_llm(llm_call, fix_payload)
        except Exception:
            second = {}
        second_by_key = {
            str(r["slot_key"]): r
            for r in (second.get("slots") or [])
            if isinstance(r, dict) and r.get("slot_key") is not None
        }
        for idx, s, sk, _nums, _prev in need_retry:
            row = second_by_key.get(str(s.get("slot_key"))) or {}
            txt = row.get("narrative_md")
            still_bad = _ungrounded_numbers(txt, allowed) if isinstance(txt, str) and txt.strip() else ["missing"]
            if still_bad:
                draft_texts[idx] = sk
                fallback_slots.add(idx)
            else:
                draft_texts[idx] = txt
                cites = row.get("cited_fact_ids")
                if isinstance(cites, list):
                    draft_cites[idx] = [c for c in cites if isinstance(c, str) and c in fact_ids] or draft_cites[idx]

    overall = "passed"
    for idx, s, sk in targets:
        s_out = out_slots[idx]
        s_out["narrative_md"] = draft_texts[idx]
        s_out["cited_fact_ids"] = draft_cites.get(idx, [])
        if idx in fallback_slots:
            s_out["narrative_md"] = sk
            s_out["ungrounded_numbers"] = captured_bad.get(idx, [])
            s_out["quality_review"] = "review_required"
            overall = "review_required"
        else:
            s_out["ungrounded_numbers"] = []
            s_out["quality_review"] = "passed"

    for s in out_slots:
        if s.get("edited_by_user"):
            s.setdefault("ungrounded_numbers", [])
            s.setdefault("quality_review", "passed")

    return {
        "slots": out_slots,
        "quality_review": overall,
        "prompt_version": PROMPT_VERSION,
    }
