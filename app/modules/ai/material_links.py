"""Material link extraction and local endpoint/type/evidence validation."""

from __future__ import annotations

from typing import Any

from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.prompts import material_link_extract

CREATE_LINK_TYPES = ("depends_on", "realizes", "affects")
PREVIEW_ONLY_TYPES = ("conflicts_with", "conflict")


def _candidate_kind(cand: dict[str, Any]) -> str | None:
    data = cand.get("data") or {}
    return data.get("kind") or cand.get("kind")


def candidate_evidence_ids(cand: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for ev in cand.get("evidences") or []:
        if isinstance(ev, dict) and isinstance(ev.get("evidence_id"), str) and ev["evidence_id"]:
            out.add(ev["evidence_id"])
    return out


def _resolve_ref(ref: Any, cand_by_id: dict[str, dict], whitelist: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(ref, str) or not ref.strip():
        return None
    s = ref.strip()
    if s in cand_by_id:
        cand = cand_by_id[s]
        tk = _candidate_kind(cand)
        if tk not in ("requirement", "task", "risk", "agenda"):
            return None
        return {"ref": s, "candidate_id": s, "target_kind": tk, "target_id": None}
    req_ids = {str(x) for x in (whitelist.get("requirement_ids") or set())}
    rec_ids = set(whitelist.get("record_ids") or set())
    if ":" in s:
        prefix, tail = s.split(":", 1)
        prefix = prefix.strip().lower()
        tail = tail.strip()
        if prefix == "requirement" and tail in req_ids:
            return {"ref": f"requirement:{tail}", "candidate_id": None, "target_kind": "requirement", "target_id": tail}
        if prefix in ("task", "risk", "agenda") and tail.isdigit() and (prefix, int(tail)) in rec_ids:
            return {"ref": f"{prefix}:{int(tail)}", "candidate_id": None, "target_kind": prefix, "target_id": str(int(tail))}
        return None
    if s in req_ids:
        return {"ref": f"requirement:{s}", "candidate_id": None, "target_kind": "requirement", "target_id": s}
    return None


def _same_endpoint(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["candidate_id"] and b["candidate_id"]:
        return a["candidate_id"] == b["candidate_id"]
    if a["target_kind"] == b["target_kind"] and a["target_id"] is not None and b["target_id"] is not None:
        return a["target_id"] == b["target_id"]
    return False


def _pair_allowed(rtype: str, sk: str, dk: str) -> bool:
    if rtype == "depends_on":
        return (sk, dk) in (("task", "task"), ("requirement", "requirement"))
    if rtype == "realizes":
        return (sk, dk) == ("task", "requirement")
    if rtype == "affects":
        return (sk, dk) == ("risk", "requirement")
    return False


def validate_material_relations(
    raw_relations: Any,
    candidates: list[dict[str, Any]],
    whitelist: dict[str, Any],
) -> dict[str, Any]:
    """Validate semantic links locally; mitigates never becomes an edge and conflicts stay preview-only."""
    cand_by_id = {
        str(c["candidate_id"]): c
        for c in (candidates or [])
        if isinstance(c, dict) and c.get("candidate_id") and c.get("status") != "rejected"
    }
    ev_owners: dict[str, set[str]] = {}
    for cid, c in cand_by_id.items():
        for eid in candidate_evidence_ids(c):
            ev_owners.setdefault(eid, set()).add(cid)

    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    conflicts_preview: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def reject(src: Any, dst: Any, rtype: Any, code: str, message: str) -> None:
        rejected.append({
            "src": src if isinstance(src, str) else None,
            "dst": dst if isinstance(dst, str) else None,
            "type": rtype if isinstance(rtype, str) else None,
            "code": code,
            "error_code": code,
            "message": message,
            "error": message,
        })

    items = raw_relations if isinstance(raw_relations, list) else []
    for entry in items:
        if not isinstance(entry, dict):
            reject(None, None, None, "invalid_relation_type", "关系条目不是 JSON 对象")
            continue
        src_raw = entry.get("src", entry.get("src_id", entry.get("source")))
        dst_raw = entry.get("dst", entry.get("dst_id", entry.get("target")))
        rtype = entry.get("type")
        eid = entry.get("evidence_id")

        if rtype in PREVIEW_ONLY_TYPES:
            conflicts_preview.append({
                "src": src_raw if isinstance(src_raw, str) else None,
                "dst": dst_raw if isinstance(dst_raw, str) else None,
                "type": str(rtype),
                "evidence_id": eid if isinstance(eid, str) else None,
            })
            continue
        if rtype == "mitigates":
            reject(src_raw, dst_raw, rtype, "mitigates_not_supported", "mitigates 关系仅作候选参考，不建边")
            continue
        if rtype not in CREATE_LINK_TYPES:
            reject(src_raw, dst_raw, rtype, "invalid_relation_type", f"不支持的关系类型 {rtype!r}")
            continue

        a = _resolve_ref(src_raw, cand_by_id, whitelist)
        b = _resolve_ref(dst_raw, cand_by_id, whitelist)
        if a is None or b is None:
            reject(src_raw, dst_raw, rtype, "invalid_relation_endpoint", "关系端点不在稳定候选 ID 或数据库白名单内")
            continue
        if a["candidate_id"] is None and b["candidate_id"] is None:
            reject(src_raw, dst_raw, rtype, "existing_only_relation", "纯已有对象之间的关系缺少候选端点支撑，本地拒绝建边")
            continue
        if _same_endpoint(a, b):
            reject(src_raw, dst_raw, rtype, "self_relation", "关系不允许指向同一对象自身")
            continue
        if not _pair_allowed(rtype, a["target_kind"], b["target_kind"]):
            reject(
                src_raw, dst_raw, rtype, "invalid_relation_kind_pair",
                f"{rtype} 不支持 {a['target_kind']}→{b['target_kind']} 的端点类型组合",
            )
            continue
        endpoint_cids = {x for x in (a["candidate_id"], b["candidate_id"]) if x}
        if not isinstance(eid, str) or not eid or not (ev_owners.get(eid, set()) & endpoint_cids):
            reject(src_raw, dst_raw, rtype, "invalid_evidence_id", f"关系 evidence_id 无效或不属于 src/dst 候选端点证据：{eid!r}")
            continue
        dedupe_key = (a["ref"], b["ref"], rtype)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        valid.append({
            "src": a["ref"],
            "dst": b["ref"],
            "type": rtype,
            "evidence_id": eid,
        })

    return {"relations": valid, "rejected": rejected, "conflicts_preview": conflicts_preview}


def _norm_quote(value: Any) -> str:
    return "".join(str(value or "").split())


def _shared_evidence(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if candidate_evidence_ids(a) & candidate_evidence_ids(b):
        return True
    qa = [_norm_quote(x) for x in _candidate_quote_list(a)]
    qb = [_norm_quote(x) for x in _candidate_quote_list(b)]
    for x in qa:
        for y in qb:
            if x and y and (x == y or (min(len(x), len(y)) >= 6 and (x in y or y in x))):
                return True
    return False


def _candidate_quote_list(cand: dict[str, Any]) -> list[str]:
    out = [
        str(ev.get("quote")) for ev in (cand.get("evidences") or [])
        if isinstance(ev, dict) and ev.get("quote")
    ]
    if cand.get("evidence_quote"):
        out.append(str(cand["evidence_quote"]))
    return out


def _span_distance(a: dict[str, Any], b: dict[str, Any]) -> float:
    spans_a = [
        (ev["start"], ev["end"]) for ev in (a.get("evidences") or [])
        if isinstance(ev, dict) and type(ev.get("start")) is int and type(ev.get("end")) is int
    ]
    spans_b = [
        (ev["start"], ev["end"]) for ev in (b.get("evidences") or [])
        if isinstance(ev, dict) and type(ev.get("start")) is int and type(ev.get("end")) is int
    ]
    if not spans_a or not spans_b:
        return 0.0
    return min(max(0, max(x[0], y[0]) - min(x[1], y[1])) for x in spans_a for y in spans_b)


def _oriented_pair(a: dict[str, Any], b: dict[str, Any]) -> tuple[str, str, str] | None:
    ka, kb = _candidate_kind(a), _candidate_kind(b)
    ca, cb = str(a.get("candidate_id")), str(b.get("candidate_id"))
    if (ka, kb) == ("task", "requirement"):
        return ca, cb, "realizes"
    if (ka, kb) == ("requirement", "task"):
        return cb, ca, "realizes"
    if (ka, kb) == ("risk", "requirement"):
        return ca, cb, "affects"
    if (ka, kb) == ("requirement", "risk"):
        return cb, ca, "affects"
    if ka == kb and ka in ("task", "requirement"):
        return ca, cb, "depends_on"
    return None


def select_relation_candidate_pairs(
    candidates: list[dict[str, Any]],
    *,
    max_pairs: int = 40,
    max_pair_candidates: int = 32,
    neighbor_window: int = 2,
    max_offset_distance: int = 600,
) -> list[dict[str, Any]]:
    """Select small same-chunk/shared-evidence/adjacent candidate pairs with compatible kinds."""
    stable = [
        c for c in candidates
        if isinstance(c, dict) and c.get("candidate_id") and c.get("status") != "rejected"
    ]
    scored: list[tuple[int, int, int, dict[str, Any], dict[str, Any], str]] = []
    for i, a in enumerate(stable):
        for j in range(i + 1, len(stable)):
            b = stable[j]
            if _oriented_pair(a, b) is None:
                continue
            if _shared_evidence(a, b):
                scored.append((3, i, j, a, b, "shared_evidence"))
                continue
            ca, cb = a.get("chunk_index"), b.get("chunk_index")
            if ca is not None and ca == cb:
                scored.append((2, i, j, a, b, "same_chunk"))
                continue
            if j - i <= max(0, neighbor_window) and _span_distance(a, b) <= max_offset_distance:
                scored.append((1, i, j, a, b, "adjacent"))

    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    out: list[dict[str, Any]] = []
    involved: set[str] = set()
    pair_limit = max(0, int(max_pairs))
    cand_limit = max(2, int(max_pair_candidates))
    for _score, _i, _j, a, b, reason in scored:
        if len(out) >= pair_limit:
            break
        src, dst, rtype = _oriented_pair(a, b)
        next_involved = involved | {src, dst}
        if len(next_involved) > cand_limit:
            continue
        involved = next_involved
        out.append({
            "pair_id": f"P{len(out) + 1}",
            "src": src,
            "dst": dst,
            "candidate_ids": [str(a["candidate_id"]), str(b["candidate_id"])],
            "type": rtype,
            "allowed_types": [rtype],
            "reason": reason,
        })
    return out


def direct_requirement_relations(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build raw realizes/affects edges from explicit candidate requirement_id fields."""
    raw: list[dict[str, Any]] = []
    for c in candidates or []:
        if not isinstance(c, dict) or not c.get("candidate_id") or c.get("status") == "rejected":
            continue
        data = c.get("data") or {}
        kind = _candidate_kind(c)
        req_ref = (
            data.get("requirement_id") or data.get("target_requirement_id")
            or c.get("requirement_id") or c.get("target_requirement_id")
        )
        if kind not in ("task", "risk") or not isinstance(req_ref, str) or not req_ref.strip():
            continue
        eid = next(
            (ev.get("evidence_id") for ev in (c.get("evidences") or [])
             if isinstance(ev, dict) and ev.get("evidence_id")),
            None,
        )
        raw.append({
            "src": str(c["candidate_id"]),
            "dst": req_ref.strip(),
            "type": "realizes" if kind == "task" else "affects",
            "evidence_id": eid,
        })
    return raw


def extract_material_links_with_llm(
    gateway: AiGateway,
    candidates: list[dict[str, Any]],
    whitelist: dict[str, Any],
    *,
    job_id: str | None = None,
    timeout_s: float = 20.0,
    allow_external: bool = False,
    max_tokens: int = 2048,
    max_pairs: int = 40,
    max_pair_candidates: int = 32,
) -> dict[str, Any]:
    from app.modules.ai.errors import BudgetExceededError

    pairs = select_relation_candidate_pairs(
        candidates, max_pairs=max_pairs, max_pair_candidates=max_pair_candidates,
    )
    involved_ids = sorted({cid for p in pairs for cid in p["candidate_ids"]})
    cand_by_id = {str(c["candidate_id"]): c for c in candidates if isinstance(c, dict) and c.get("candidate_id")}
    cand_summaries = []
    for cid in involved_ids:
        c = cand_by_id[cid]
        evs = [
            {"evidence_id": ev.get("evidence_id"), "quote": str(ev.get("quote") or "")[:160]}
            for ev in (c.get("evidences") or [])[:6]
            if isinstance(ev, dict) and ev.get("evidence_id")
        ]
        data = c.get("data") or {}
        cand_summaries.append({
            "candidate_id": cid,
            "kind": _candidate_kind(c),
            "title": str(data.get("title") or c.get("title") or ""),
            "detail": str(data.get("detail") or data.get("desc") or data.get("statement") or "")[:120],
            "evidences": evs,
        })

    base_tokens = min(4096, max(2048, int(max_tokens or 2048)))
    stats: dict[str, Any] = {
        "attempted": False, "llm_calls": 0, "direct": 0, "pair_candidates": len(pairs),
        "paired_candidates": len(involved_ids), "llm": 0, "llm_raw": 0,
        "rejected": 0, "count": 0, "max_pairs": int(max_pairs),
        "max_pair_candidates": int(max_pair_candidates), "max_tokens": base_tokens,
        "length_responses": 0, "retries": 0,
    }
    raw_llm: list[Any] = []
    if pairs and gateway is not None:
        pair_payload = [
            {
                "pair_id": p["pair_id"], "src": p["src"], "dst": p["dst"],
                "type": p["type"], "reason": p["reason"],
            }
            for p in pairs
        ]
        base_user = {
            "pairs": pair_payload,
            "candidates": cand_summaries,
            "allowed_types": list(CREATE_LINK_TYPES),
        }

        def call_links(tokens: int, is_retry: bool):
            req = LlmRequest(
                purpose="material_link_extract",
                prompt_version=material_link_extract.PROMPT_VERSION,
                system_prompt=material_link_extract.SYSTEM_PROMPT + (
                    "\n上次响应为空或截断，只输出紧凑 relations JSON；无关系返回空数组。" if is_retry else ""
                ),
                user_payload={**base_user, "format_retry": True} if is_retry else base_user,
                response_schema=material_link_extract.SCHEMA,
                max_tokens=max(2048, int(tokens)),
                timeout_s=max(30.0, float(timeout_s or 30.0)),
                job_id=job_id,
                step_key="material_link_pairs_v2_retry" if is_retry else "material_link_pairs_v2",
                allow_external=allow_external,
            )
            return gateway.complete_structured(req)

        def parse_links(data: Any) -> tuple[list[Any], bool]:
            if not isinstance(data, dict):
                return [], False
            for key in ("relations", "links", "items"):
                if isinstance(data.get(key), list):
                    return list(data[key]), True
            return [], False

        stats["attempted"] = True
        need_retry = False
        budget_hit = False
        try:
            res = call_links(base_tokens, False)
            stats["llm_calls"] += 1
            if res.finish_reason == "length":
                stats["length_responses"] += 1
                need_retry = True
            raw_llm, has_list = parse_links(res.data)
            if not has_list:
                need_retry = True
        except BudgetExceededError as exc:
            budget_hit = True
            stats["error"] = "BudgetExceededError"
            stats["budget_paused"] = True
            stats["budget_details"] = exc.details
        except Exception as exc:
            need_retry = True
            stats["error"] = type(exc).__name__

        if need_retry and not budget_hit:
            stats["retries"] += 1
            retry_tokens = min(8192, max(4096, base_tokens * 2))
            stats["retry_max_tokens"] = retry_tokens
            try:
                rres = call_links(retry_tokens, True)
                stats["llm_calls"] += 1
                if rres.finish_reason == "length":
                    stats["length_responses"] += 1
                retry_raw, retry_has_list = parse_links(rres.data)
                if retry_has_list and retry_raw:
                    raw_llm = retry_raw
            except BudgetExceededError as exc:
                stats["error"] = "BudgetExceededError"
                stats["budget_paused"] = True
                stats["budget_details"] = exc.details
            except Exception as exc:
                stats["error"] = type(exc).__name__

    direct_raw = direct_requirement_relations(candidates)
    checked = validate_material_relations(direct_raw + raw_llm, candidates, whitelist)
    direct_checked = validate_material_relations(direct_raw, candidates, whitelist)
    direct_keys = {(r["src"], r["dst"], r["type"]) for r in direct_checked["relations"]}
    pair_member_sets = {frozenset(p["candidate_ids"]) for p in pairs}
    valid: list[dict[str, Any]] = []
    extra_rejected: list[dict[str, Any]] = []
    for r in checked["relations"]:
        key = (r["src"], r["dst"], r["type"])
        if key in direct_keys:
            stats["direct"] += 1
            valid.append(r)
        elif frozenset({r["src"], r["dst"]}) in pair_member_sets:
            stats["llm"] += 1
            valid.append(r)
        else:
            extra_rejected.append({
                "src": r.get("src"), "dst": r.get("dst"), "type": r.get("type"),
                "code": "pair_not_requested", "error_code": "pair_not_requested",
                "message": "LLM 返回了未在允许 pair 中列出的端点组合",
                "error": "LLM 返回了未在允许 pair 中列出的端点组合",
            })

    stats["llm_raw"] = len(raw_llm)
    rejected = list(checked["rejected"]) + extra_rejected
    stats["rejected"] = len(rejected)
    stats["count"] = len(valid)
    return {
        "relations": valid,
        "rejected": rejected,
        "conflicts_preview": checked["conflicts_preview"],
        "stats": stats,
    }
