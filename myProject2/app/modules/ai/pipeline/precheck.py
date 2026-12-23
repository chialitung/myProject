"""AI deep precheck: local-first Top suspicious batching, caching and patch classification."""

from __future__ import annotations

import re
from typing import Any

from app.modules.ai.evidence import extract_number_info
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.prompts.precheck_deep import (
    BATCH_SCHEMA,
    PROMPT_VERSION,
    SCHEMA,
    SYSTEM_PROMPT,
)
from app.modules.records.application.precheck_local import local_precheck
from app.modules.records.queries import get_record_detail
from app.platform.db import engine

_QUOTED_RE = re.compile(r"《[^》]+》|「[^」]+」|【[^】]+】")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.+-]*")


def _numbers_of(value: Any) -> set[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {float(value)}
    if isinstance(value, str):
        return extract_number_info(value)["values"]
    return set()


def _proper_tokens(value: Any) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {m.group(0) for m in _QUOTED_RE.finditer(value)} | {
        m.group(0) for m in _LATIN_RE.finditer(value)
    }


def is_polish_only(before: dict[str, Any], patch: dict[str, Any]) -> bool:
    if not isinstance(patch, dict) or not patch:
        return False
    for field, after_val in patch.items():
        before_val = before.get(field)
        if before_val == after_val:
            continue
        if _numbers_of(before_val) != _numbers_of(after_val):
            return False
        if _proper_tokens(before_val) != _proper_tokens(after_val):
            return False
        # Non-string scalar/list structural changes are business changes
        if not isinstance(before_val, (str, type(None))) or not isinstance(after_val, (str, type(None))):
            return False
    return True


def classify_patch_kind(before: dict[str, Any], patch: dict[str, Any]) -> str:
    return "polish_only" if is_polish_only(before, patch) else "business_change"


def enforce_action_kind(action_kind: str, before: dict, changes_or_diff: Any) -> tuple[str, bool]:
    if action_kind != "polish_only":
        return action_kind, False
    if isinstance(changes_or_diff, list):
        bmap = {d.get("field"): d.get("before") for d in changes_or_diff if isinstance(d, dict)}
        pmap = {d.get("field"): d.get("after") for d in changes_or_diff if isinstance(d, dict)}
    else:
        bmap = {k: before.get(k) for k in (changes_or_diff or {})}
        pmap = changes_or_diff or {}
    if not is_polish_only(bmap, pmap):
        return "business_change", True
    return action_kind, False


def _normalize_finding(candidate: dict, finding: Any) -> dict | None:
    if not isinstance(finding, dict):
        return None
    f = dict(finding)
    patch = f.get("field_patch")
    if isinstance(patch, dict) and patch:
        f["change_kind"] = classify_patch_kind(candidate, patch)
        f["polish_only"] = f["change_kind"] == "polish_only"
    else:
        ck = f.get("change_kind")
        f["change_kind"] = ck if ck in ("polish_only", "business_change") else "business_change"
        f.setdefault("polish_only", f["change_kind"] == "polish_only")
    return f


def _normalize_ai_payload(candidate: dict, raw_data: dict) -> dict:
    out = dict(raw_data or {})
    verdict = out.get("verdict")
    if verdict not in ("ok", "warning", "risk"):
        verdict = "warning"
    out["verdict"] = verdict
    findings = []
    for item in out.get("findings") or []:
        nf = _normalize_finding(candidate, item)
        if nf is not None:
            findings.append(nf)
    out["findings"] = findings
    if isinstance(out.get("field_patch"), dict) and out["field_patch"]:
        out["change_kind"] = classify_patch_kind(candidate, out["field_patch"])
    elif out.get("change_kind") not in ("polish_only", "business_change"):
        out["change_kind"] = (
            "polish_only"
            if findings and all(f.get("change_kind") == "polish_only" for f in findings)
            else ("business_change" if findings else "polish_only")
        )
    return out


def _similar_summaries(db_path: Any, local: dict, limit: int = 8) -> list[dict]:
    out = []
    with engine.connection(db_path, readonly=True) as conn:
        for dup in (local.get("duplicates") or [])[:limit]:
            detail = get_record_detail(conn, dup["kind"], dup["id"])
            if detail is None:
                continue
            out.append({
                "ref": f"{detail['kind']}:{detail['id']}",
                "kind": detail["kind"],
                "id": detail["id"],
                "title": detail["title"],
                "status": detail.get("status"),
                "owner": detail.get("owner"),
                "due_date": detail.get("due_date"),
                "similarity": dup.get("score"),
            })
    return out


def deep_precheck_one(
    ctx: Any,
    kind: str,
    candidate: dict,
    *,
    gateway: AiGateway | None = None,
    exclude_id: int | None = None,
    use_ai: bool = True,
    allow_external: bool = False,
) -> dict[str, Any]:
    from app.modules.ai.gateway import get_ai_gateway

    local = local_precheck(ctx.db_path, kind, candidate, exclude_id)
    if not use_ai:
        return {"local": local, "ai": None, "cached": False}
    gateway = gateway or get_ai_gateway(ctx)
    neighbors = _similar_summaries(ctx.db_path, local)
    user_payload = {
        "kind": kind,
        "candidate": candidate,
        "local_issues": local.get("issues") or [],
        "similar_records": neighbors,
    }
    req = LlmRequest(
        purpose="precheck_deep",
        prompt_version=PROMPT_VERSION,
        system_prompt=SYSTEM_PROMPT,
        user_payload=user_payload,
        response_schema=SCHEMA,
        max_tokens=2048,
        timeout_s=45.0,
        allow_external=allow_external,
    )
    res = gateway.complete_structured(req)
    ai = _normalize_ai_payload(candidate, res.data)
    return {"local": local, "ai": ai, "cached": res.cache_hit}


def batch_precheck_with_local_first(
    ctx: Any,
    items: list[dict[str, Any]],
    *,
    gateway: AiGateway | None = None,
    allow_external: bool = False,
    top_k: int = 8,
) -> dict[str, Any]:
    """Run local precheck on all; send only Top suspicious subset in ONE merged LLM call."""
    from app.modules.ai.gateway import get_ai_gateway

    top_k = max(1, min(10, int(top_k)))
    prepared = []
    for idx, raw in enumerate(items):
        if isinstance(raw, dict) and "candidate" in raw and isinstance(raw["candidate"], dict):
            kind = raw.get("kind") or raw["candidate"].get("kind") or "task"
            cand = raw["candidate"]
            exclude_id = raw.get("exclude_id")
        else:
            cand = raw if isinstance(raw, dict) else {}
            kind = cand.get("kind") or "task"
            exclude_id = cand.get("id") if type(cand.get("id")) is int else None
        local = local_precheck(ctx.db_path, kind, cand, exclude_id)
        err_n = sum(1 for i in (local.get("issues") or []) if i.get("severity") == "error")
        warn_n = sum(1 for i in (local.get("issues") or []) if i.get("severity") == "warning")
        max_dup = max((float(d.get("score") or 0) for d in local.get("duplicates") or []), default=0.0)
        is_suspicious = (not local.get("can_save")) or warn_n > 0 or err_n > 0 or bool(local.get("duplicates"))
        prepared.append({
            "index": idx,
            "kind": kind,
            "candidate": cand,
            "local": local,
            "suspicious": is_suspicious,
            "rank_key": (-err_n, -warn_n, -max_dup, idx),
        })

    suspicious = sorted((p for p in prepared if p["suspicious"]), key=lambda p: p["rank_key"])
    selected = suspicious[:top_k]
    ai_results_by_idx: dict[int, dict] = {}
    http_llm_calls = 0

    if selected:
        gateway = gateway or get_ai_gateway(ctx)
        payload_items = [
            {
                "index": p["index"],
                "kind": p["kind"],
                "candidate": p["candidate"],
                "local_issues": p["local"].get("issues") or [],
                "similar_records": _similar_summaries(ctx.db_path, p["local"], limit=5),
            }
            for p in selected
        ]
        req = LlmRequest(
            purpose="precheck_deep",
            prompt_version=PROMPT_VERSION,
            system_prompt=SYSTEM_PROMPT + "\n批量模式：只返回 results 数组，每项含输入 index 对应的核对结果。",
            user_payload={"items": payload_items},
            response_schema=BATCH_SCHEMA,
            max_tokens=4096,
            timeout_s=60.0,
            allow_external=allow_external,
        )
        res = gateway.complete_structured(req)
        http_llm_calls = 0 if res.cache_hit else 1
        data = res.data if isinstance(res.data, dict) else {}
        raw_rows = data.get("results")
        if not isinstance(raw_rows, list):
            raw_rows = data.get("items") if isinstance(data.get("items"), list) else []
        selected_map = {p["index"]: p for p in selected}
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            ridx = row.get("index", row.get("candidate_index"))
            if ridx not in selected_map:
                continue
            p = selected_map[ridx]
            verdict = row.get("verdict") if row.get("verdict") in ("ok", "warning", "risk") else "warning"
            findings = [
                nf for f in (row.get("findings") or [])
                if (nf := _normalize_finding(p["candidate"], f)) is not None
            ]
            entry = {"verdict": verdict, "findings": findings, "change_kind": "polish_only" if findings and all(f["change_kind"] == "polish_only" for f in findings) else ("business_change" if findings else "polish_only")}
            if isinstance(row.get("field_patch"), dict) and row["field_patch"]:
                entry["field_patch"] = row["field_patch"]
                entry["change_kind"] = classify_patch_kind(p["candidate"], row["field_patch"])
            ai_results_by_idx[ridx] = entry

    out_items = []
    for p in prepared:
        idx = p["index"]
        sent_to_ai = any(s["index"] == idx for s in selected)
        out_items.append({
            "index": idx,
            "kind": p["kind"],
            "candidate": p["candidate"],
            "local": p["local"],
            "suspicious": p["suspicious"],
            "sent_to_ai": sent_to_ai,
            "ai": ai_results_by_idx.get(idx),
        })
    return {
        "items": out_items,
        "total": len(prepared),
        "suspicious_total": len(suspicious),
        "sent_to_ai_count": len(selected),
        "ai_llm_requests": http_llm_calls,
        "ai_batches": http_llm_calls,
    }
