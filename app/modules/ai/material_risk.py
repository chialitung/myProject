"""Independent optional inferred-risk stage after deduplication and enrichment."""

from __future__ import annotations

import difflib
import unicodedata
from typing import Any

from app.modules.ai.adjudicator import adjudicate_item, empty_whitelist
from app.modules.ai.errors import BudgetExceededError
from app.modules.ai.evidence import normalize_text
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.prompts import material_infer_risk

MAX_INFERRED_RISKS = 5
MAX_EXPLICIT_INPUTS = 40


def _kind(cand: dict[str, Any]) -> str:
    return str((cand.get("data") or {}).get("kind") or cand.get("kind") or "")


def _norm_title(value: Any) -> str:
    s = unicodedata.normalize("NFKC", str(value or "")).lower()
    return "".join(ch for ch in s if not unicodedata.category(ch).startswith(("P", "Z")) and not ch.isspace())


def _quotes(cand: dict[str, Any]) -> list[str]:
    out = [
        str(ev.get("quote")) for ev in (cand.get("evidences") or [])
        if isinstance(ev, dict) and ev.get("quote")
    ]
    if cand.get("evidence_quote"):
        out.append(str(cand["evidence_quote"]))
    return list(dict.fromkeys(out))


def _quote_key(value: Any) -> str:
    return normalize_text(str(value or ""))


def is_duplicate_risk(cand: dict[str, Any], existing_risks: list[dict[str, Any]]) -> bool:
    title = _norm_title((cand.get("data") or {}).get("title") or cand.get("title"))
    c_quotes = {_quote_key(q) for q in _quotes(cand) if _quote_key(q)}
    for other in existing_risks:
        o_title = _norm_title((other.get("data") or {}).get("title") or other.get("title"))
        title_match = bool(
            title and o_title and (
                title == o_title
                or (min(len(title), len(o_title)) >= 3 and (title in o_title or o_title in title))
                or difflib.SequenceMatcher(None, title, o_title).ratio() >= 0.72
            )
        )
        if title_match:
            return True
        o_quotes = {_quote_key(q) for q in _quotes(other) if _quote_key(q)}
        shared_quote = bool(c_quotes & o_quotes)
        if shared_quote and other.get("origin") != "inferred":
            return True
        if shared_quote and title and o_title and difflib.SequenceMatcher(None, title, o_title).ratio() >= 0.4:
            return True
    return False


def _excerpt_for_candidate(cand: dict[str, Any], source_text: str, radius: int = 60) -> str:
    spans = [
        (ev["start"], ev["end"]) for ev in (cand.get("evidences") or [])
        if isinstance(ev, dict) and type(ev.get("start")) is int and type(ev.get("end")) is int
    ]
    if not spans or not source_text:
        return ""
    start, end = min(s for s, _ in spans), max(e for _, e in spans)
    return source_text[max(0, start - radius):min(len(source_text), end + radius)]


def explicit_risk_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        c for c in candidates
        if isinstance(c, dict) and c.get("status") != "rejected"
        and _kind(c) == "risk" and c.get("origin") != "inferred"
    ]


def validate_inferred_risks(
    raw_items: Any,
    *,
    source_text: str,
    existing_candidates: list[dict[str, Any]],
    whitelist: dict[str, Any] | None = None,
    max_risks: int = MAX_INFERRED_RISKS,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_list = list(raw_items) if isinstance(raw_items, list) else []
    limit = max(0, min(MAX_INFERRED_RISKS, int(max_risks or MAX_INFERRED_RISKS)))
    stats: dict[str, Any] = {
        "proposed": len(raw_list), "added": 0, "duplicates_removed": 0,
        "invalid_evidence": 0, "invalid_shape": 0, "over_limit": 0,
        "max_risks": limit,
    }
    explicit_risks = explicit_risk_candidates(existing_candidates)
    existing_ids = {
        str(c.get("candidate_id")) for c in existing_candidates if isinstance(c, dict) and c.get("candidate_id")
    }
    added: list[dict[str, Any]] = []
    wl = whitelist or empty_whitelist()

    for raw in raw_list:
        if len(added) >= limit:
            stats["over_limit"] += 1
            continue
        if not isinstance(raw, dict):
            stats["invalid_shape"] += 1
            continue
        title = raw.get("title")
        reasoning = raw.get("reasoning")
        open_questions = raw.get("open_questions")
        quotes = raw.get("quotes")
        clean_questions = [q.strip() for q in open_questions if isinstance(q, str) and q.strip()] if isinstance(open_questions, list) else []
        clean_quotes = [q for q in quotes if isinstance(q, str) and q.strip()][:4] if isinstance(quotes, list) else []
        if (
            not isinstance(title, str) or not title.strip()
            or not isinstance(reasoning, str) or not reasoning.strip()
            or not clean_questions or not clean_quotes
        ):
            stats["invalid_shape"] += 1
            continue

        certainty = raw.get("certainty")
        item = {
            "kind": "risk",
            "title": title.strip(),
            "quotes": clean_quotes,
            "temporal": "future",
            "certainty": certainty if certainty in ("confirmed", "suspected", "negated") else "suspected",
            "fact_role": "inferred_risk",
            "origin": "inferred",
            "reasoning": reasoning.strip(),
            "open_questions": clean_questions,
        }
        cand = adjudicate_item(
            item, source_text=source_text, whitelist=wl, precheck_fn=None,
            force_explicit_origin=False,
        )
        evs = cand.get("evidences") or []
        if not evs or not all(ev.get("verified") for ev in evs) or "evidence_not_found" in (cand.get("reason_codes") or []):
            stats["invalid_evidence"] += 1
            continue
        if is_duplicate_risk(cand, explicit_risks + added):
            stats["duplicates_removed"] += 1
            continue

        seed = f"inferred|{item['title']}|{clean_quotes[0]}"
        cid = "cand_" + sha256_hex(seed)[:20]
        suffix = 1
        while cid in existing_ids:
            cid = "cand_" + sha256_hex(f"{seed}|{suffix}")[:20]
            suffix += 1
        existing_ids.add(cid)
        cand["candidate_id"] = cid
        cand["kind"] = "risk"
        cand["origin"] = "inferred"
        cand["status"] = "needs_review"
        cand["default_selected"] = False
        cand["reasoning"] = item["reasoning"]
        cand["open_questions"] = list(item["open_questions"])
        cand["data"]["kind"] = "risk"
        cand["data"]["reasoning"] = item["reasoning"]
        cand["data"]["open_questions"] = list(item["open_questions"])
        raw_sources = raw.get("source_candidate_ids")
        if isinstance(raw_sources, list):
            allowed_sources = {
                str(c.get("candidate_id")) for c in existing_candidates
                if isinstance(c, dict) and c.get("candidate_id") and c.get("origin") != "inferred"
            }
            cand["related_candidate_ids"] = [
                str(x) for x in raw_sources if isinstance(x, str) and x in allowed_sources
            ]
        added.append(cand)

    stats["added"] = len(added)
    return added, stats


def infer_material_risks(
    gateway: AiGateway,
    candidates: list[dict[str, Any]],
    *,
    source_text: str,
    whitelist: dict[str, Any],
    job_id: str | None,
    max_tokens: int,
    timeout_s: float,
    allow_external: bool,
    budget_state: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    explicit_inputs = [
        c for c in candidates
        if isinstance(c, dict) and c.get("status") != "rejected"
        and c.get("origin", "explicit") == "explicit"
        and bool(_quotes(c))
    ][:MAX_EXPLICIT_INPUTS]
    info: dict[str, Any] = {
        "enabled": True, "attempted": False, "llm_calls": 0,
        "explicit_candidates": len(explicit_inputs),
        "proposed": 0, "added": 0, "count": 0, "duplicates_removed": 0,
        "invalid_evidence": 0, "invalid_shape": 0, "over_limit": 0,
        "max_risks": MAX_INFERRED_RISKS,
    }
    if not explicit_inputs:
        info["skipped_reason"] = "no_explicit_candidates"
        return candidates, info

    payload_candidates = []
    for c in explicit_inputs:
        data = c.get("data") or {}
        payload_candidates.append({
            "candidate_id": c.get("candidate_id"),
            "kind": _kind(c),
            "title": data.get("title") or c.get("title"),
            "summary": str(data.get("detail") or data.get("desc") or data.get("statement") or "")[:120],
            "evidence_quotes": _quotes(c)[:4],
            "source_excerpt": _excerpt_for_candidate(c, source_text),
        })
    payload_risks = [
        {"title": (c.get("data") or {}).get("title") or c.get("title"), "evidence_quotes": _quotes(c)[:3]}
        for c in explicit_risk_candidates(candidates)[:30]
    ]
    req = LlmRequest(
        purpose="material_infer_risk",
        prompt_version=material_infer_risk.PROMPT_VERSION,
        system_prompt=material_infer_risk.SYSTEM_PROMPT,
        user_payload={
            "explicit_candidates": payload_candidates,
            "explicit_risks": payload_risks,
            "max_risks": MAX_INFERRED_RISKS,
        },
        response_schema=material_infer_risk.SCHEMA,
        max_tokens=min(2048, max(1, int(max_tokens or 2048))),
        timeout_s=min(30.0, float(timeout_s)),
        job_id=job_id,
        step_key=sha256_hex(canonical_json({"pv": material_infer_risk.PROMPT_VERSION, "n": len(payload_candidates)}))[:20],
        allow_external=allow_external,
    )
    info["attempted"] = True
    try:
        res = gateway.complete_structured(req)
        info["llm_calls"] = 1
    except BudgetExceededError as exc:
        info["error"] = "BudgetExceededError"
        info["budget_details"] = exc.details
        if budget_state is not None:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
        return candidates, info
    except Exception as exc:
        info["error"] = type(exc).__name__
        return candidates, info

    data = res.data if isinstance(res.data, dict) else {}
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raw_items = data.get("risks") if isinstance(data.get("risks"), list) else []
    added, stats = validate_inferred_risks(
        raw_items, source_text=source_text, existing_candidates=candidates, whitelist=whitelist,
        max_risks=MAX_INFERRED_RISKS,
    )
    info.update(stats)
    info["count"] = len(added)
    return [*candidates, *added], info
