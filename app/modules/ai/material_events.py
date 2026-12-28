"""Resolve event references against the local board, without sending its contents."""
import re
from datetime import date

from app.modules.ai.adjudicator import adjudicate_item, counts_by_status
from app.modules.ai.errors import AiOutputInvalid
from app.modules.ai.gateway import LlmRequest
from app.modules.ai.jsonutil import sha256_hex
from app.modules.ai.material_links import validate_material_relations
from app.modules.ai.prompts import material_events as prompt
from app.platform.db import engine


def target_for(conn, kind, ref, title, quote, module):
    req = kind == "requirement"
    sql = "SELECT id,title FROM requirements WHERE 1" if req else "SELECT id,title FROM records WHERE kind=?"
    args = [] if req else [kind]
    if module is not None:
        sql += " AND module_id=?"
        args.append(module)
    if ref:
        ref = ref.lstrip("#＃")
        if not ref or (not req and not ref.isdecimal()):
            return None
        marker = r"(?<![A-Za-z0-9])" + ("" if req else r"[#＃]\s*") + re.escape(ref) + r"(?![A-Za-z0-9])"
        hit = re.search(marker, quote)
        if not hit or title not in quote or re.search(r"(?:不是|不涉及|不改|排除|不关联|不要改)\s*$", quote[:hit.start()]):
            return None
        quoted = re.match(r'\s*[「“《]([^」”》]+)', quote[hit.end():])
        if quoted and quoted[1] != title:
            return None
        sql += " AND id=?"
        args.append(ref)
    elif title not in quote or re.search(r"[#＃]\s*\d+|(?<![a-zA-Z])[A-Z]+\d+", quote):
        return None
    rows = conn.execute(sql + " AND title=? LIMIT 2", [*args, title]).fetchall()
    return rows[0][0] if len(rows) == 1 else None


def _day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        return None


TRANSITIONS = {
    "doing": r"进行中|处理中|跟进中|已开工",
    "done": r"已?完成|已?办结",
    "resolved": r"已?解决",
    "ignored": r"已?忽略",
    "todo": r"未开始",
    "open": r"开放|待处理",
}


def event_action(action, status, quote, title):
    """Reconcile contradictory action/status fields only with explicit local evidence."""
    if action not in ("progress", "status"):
        return action, status
    subject = quote.partition(title)[2] if title in quote else quote
    subject = re.split(r"[#＃]\s*\d+", subject, 1)[0]
    for clause in re.split(r"[。；，！？]", subject):
        if re.search(r"不(?:能|要|可|予|再)?(?:把|将|改|标|转|设)|尚未|禁止|取消|计划|暂缓", clause):
            continue
        match = re.search(r"(?:改为|改成|转为|设为|变更为|标为|标记为|→)\s*[「“]?(.+)", clause)
        if match:
            for key, pattern in TRANSITIONS.items():
                if re.match(pattern, match[1]):
                    return "status", key
    if action == "status" and re.search(r"状态(?:仍|不变|保持)|不(?:能|要|可|予|再)?(?:改|标|转|设)|不调整状态|暂不办结", subject):
        return "progress", ""
    return action, status


def _candidate(conn, item, quote, text, kinds, whitelist, module, precheck):
    def field(key):
        v = item.get(key)
        return v.strip() if isinstance(v, str) else ""

    kind, action, title = field("kind"), field("action"), field("title")
    body, person, day = field("body"), field("person"), _day(item.get("date"))
    action, status = event_action(action, field("status"), quote, title)
    create = action == "create"
    if not title or kind not in kinds or action not in ("create", "status", "progress", "improve"):
        raise AiOutputInvalid("事件类型或标题缺失")
    if not create and (kind == "requirement") != (action == "improve"):
        raise AiOutputInvalid("事件操作与对象类型不符")
    raw = dict(kind=kind, title=title, quotes=[quote], operation="create" if create else "update",
               origin="explicit", certainty="confirmed", fact_role="action")
    if create:
        if module:
            raw["module_id"] = module
        if person and person in text:
            raw["requester" if kind == "requirement" else "owner"] = person
        raw[{"risk": "desc", "requirement": "statement"}.get(kind, "detail")] = body or title
        if kind == "requirement":
            raw["fact_role"] = "new_requirement"
        if kind == "agenda":
            raw["agenda_type"] = field("agenda_type")
        if day and kind in ("task", "agenda"):
            raw["due_date"] = day
    elif action == "status":
        raw["status"] = status
        if raw["status"] not in {
            "task": {"todo", "doing", "done"}, "risk": {"open", "doing", "resolved", "ignored"},
            "agenda": {"open", "doing", "done"},
        }[kind]:
            raise AiOutputInvalid("状态变更缺少目标状态")
        if raw["status"] == "done":
            raw["done_date" if kind == "agenda" else "actual_date"] = day
            raw["conclusion" if kind == "agenda" else "result"] = body
    elif not body:
        raise AiOutputInvalid("增量内容为空")
    elif action == "improve":
        if item.get("acceptance") is True:
            raw["acceptance_criteria"] = [body]
        else:
            raw["statement"] = body

    cand = adjudicate_item(raw, source_text=text, requested_kinds=kinds, whitelist=whitelist,
                           precheck_fn=precheck if create else None, chunk_index=0,
                           candidate_id="ev_" + sha256_hex(str([quote, kind, title, action, body]))[:20])
    cand["change_type"] = action
    data = cand["data"]
    if not create:
        # Adjudication fills creation defaults. An update must retain the existing subtype.
        data.pop("agenda_type", None)
        if kind == "agenda" and raw.get("status") == "done":
            data["conclusion"] = body
        target = target_for(conn, kind, str(item.get("target") or "").strip(), title, quote, module)
        if target is not None:
            data["target_requirement_id" if kind == "requirement" else "target_id"] = target
        else:
            cand["reason_codes"].append("target_unconfirmed")
            cand["reasons"].append(dict(code="target_unconfirmed", severity="warning", message="请核对并选择已有记录"))
    if action == "progress":
        cand.update(progress_only=True, fact_role="completed_progress")
        data.update(progress_note=body, progress_date=day)
    return cand


def requirement_endpoint(ref, quote, whitelist):
    rid = ref.removeprefix("requirement:")
    if rid not in whitelist["requirement_ids"]:
        return None
    match = re.search(r"(?<![a-zA-Z0-9])" + re.escape(rid) + r"(?![a-zA-Z0-9])", quote)
    if not match or re.search(r"(?:不涉及|不关联|无关|不是|排除)\s*$", quote[:match.start()]):
        return None
    return "requirement:" + rid


def extract(*, db_path, gateway, job_id, text, kinds, module, whitelist, precheck, timeout_s,
            allow_external, check_cancel, on_progress, links):
    lines = {i: s.strip() for i, s in enumerate(text.splitlines(), 1) if s.strip()}
    check_cancel()
    if on_progress:
        on_progress(0.15, "识别新增、变更与依赖")
    response = gateway.complete_structured(LlmRequest(
        purpose="material_extract", prompt_version=prompt.VERSION, system_prompt=prompt.SYSTEM,
        user_payload={"lines": {str(k): v for k, v in lines.items()}, "kinds": kinds},
        response_schema=prompt.SCHEMA, max_tokens=8192, timeout_s=timeout_s,
        job_id=job_id, step_key=sha256_hex(text), allow_external=allow_external))
    check_cancel()
    if on_progress:
        on_progress(0.85, "核对已有记录与原文")
    output = response.data
    if response.finish_reason == "length" or not isinstance(output, dict) or not all(
        isinstance(output.get(k), list) for k in ("items", "relations")
    ):
        raise AiOutputInvalid("事件列表不完整，请分段分析")
    by_key, unique = {}, {}
    with engine.connection(db_path, readonly=True) as conn:
        if module is None:
            active = conn.execute("SELECT id FROM modules WHERE deleted=0 AND kind='formal' LIMIT 2").fetchall()
            if len(active) == 1:
                module = active[0][0]
        for item in output["items"]:
            if not isinstance(item, dict) or not isinstance(item.get("key"), str) or item["key"] in by_key:
                raise AiOutputInvalid("事件编号无效或重复")
            n = item.get("line")
            if type(n) is not int or n not in lines:
                raise AiOutputInvalid("找不到事件对应的原文")
            cand = _candidate(conn, item, lines[n], text, kinds, whitelist, module, precheck)
            data = cand["data"]
            identity = (cand["kind"], cand["change_type"], data.get("target_id") or
                        data.get("target_requirement_id") or cand["title"], data.get("progress_date"),
                        data.get("progress_note"), data.get("statement"), str(data.get("acceptance_criteria")))
            by_key[item["key"]] = unique.setdefault(identity, cand)

    cards = [c for c in unique.values() if c["status"] != "rejected"]
    rejected = [c for c in unique.values() if c["status"] == "rejected"]
    edges = []
    for edge in output["relations"] if links else []:
        if not isinstance(edge, dict) or not isinstance(edge.get("type"), str):
            raise AiOutputInvalid("关系格式错误")
        src = by_key.get(str(edge.get("src")))
        dst = by_key.get(str(edge.get("dst")))
        ref = str(edge.get("dst"))
        if dst:
            ref = dst["candidate_id"]
        else:
            ref = requirement_endpoint(ref, (src or {}).get("evidence_quote", ""), whitelist)
        evidence = (src or {}).get("evidences") or [{}]
        edges.append(dict(src=src and src["candidate_id"], dst=ref, type=edge.get("type"),
                          evidence_id=evidence[0].get("evidence_id")))
    checked = validate_material_relations(edges, cards, whitelist)
    return dict(candidates=cards, rejected_candidates=rejected, counts=counts_by_status(cards),
                relations=checked["relations"], rejected_relations=checked["rejected"],
                relation_conflicts_preview=checked["conflicts_preview"], failed_chunks=[],
                link_extract={"enabled": links, "llm": len(edges)}, clusters=[],
                stats=dict(chunks_total=1, chunks_done=1, cache_hits=int(response.cache_hit),
                           tokens=response.prompt_tokens + response.completion_tokens,
                           dedup={"before": len(by_key), "after": len(unique)}))
