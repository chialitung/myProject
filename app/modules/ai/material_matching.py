"""Local-only, scope-first material matching and explicit sparse changes."""

from __future__ import annotations

import re
import unicodedata

from app.domain_common import field_error
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.pipeline.material import prepare_candidate_for_apply, title_similarity
from app.modules.records.queries import get_record_detail

UPDATE = {
    "task": {"title", "owner", "detail", "due_date"},
    "risk": {"title", "owner", "desc", "action", "due"},
    "agenda": {"title", "detail", "agenda_type"},
    "requirement": {"title", "requester", "statement", "proposed_at"},
}
CREATE = {
    "task": {"stage_id", "status"},
    "risk": {"status", "cause", "event", "impact", "trigger", "mitigation", "review_date"},
    "agenda": {"status"},
    "requirement": {"status", "user_story", "acceptance_criteria", "open_questions"},
}


def _key(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s).casefold())


def scoped_rows(conn, kind, module):
    sql = (
        "SELECT r.id,r.title,r.module_id,r.updated_at,r.status,r.requester,r.description,r.proposed_at "
        "FROM requirements r "
        if kind == "requirement"
        else "SELECT r.id,r.title,r.module_id,r.updated_at,r.status,r.owner,r.due_date,r.revision FROM records r "
    )
    sql += (
        "LEFT JOIN modules m ON m.id=r.module_id WHERE (r.module_id IS NULL OR "
        "(m.deleted=0 AND m.archived=0 AND m.kind='formal')) "
    )
    params = []
    if kind != "requirement":
        sql += "AND r.kind=? "
        params.append(kind)
    if module is not None:
        sql += "AND r.module_id=? "
        params.append(module)
    return [dict(r) for r in conn.execute(sql + "ORDER BY r.id", params)]


def already_attached(conn, result, cand, target_id):
    quotes = {e["quote"] for e in cand.get("evidences", [])}
    if not quotes or not result.get("text_hash"):
        return False
    seen = {
        r[0]
        for r in conn.execute(
            "SELECT e.quote FROM ai_material_evidences e JOIN ai_material_documents d ON d.id=e.document_id "
            "WHERE e.target_kind=? AND e.target_id=? AND d.text_hash=?",
            (cand["kind"], str(target_id), result["text_hash"]),
        )
    }
    return quotes <= seen


def match_candidate(conn, result, cand, rows):
    kind = cand["kind"]
    title = _key(cand["title"])
    ref = cand.get("explicit_target") or ""
    matches = []
    for r in rows:
        key = _key(r["title"])
        exact = bool(ref and ref in (str(r["id"]), f"{kind}:{r['id']}", f"#{r['id']}"))
        score = 2.0 if exact else 1.0 if key == title else min(0.99, title_similarity(key, title))
        if min(len(key), len(title)) >= 4 and (key in title or title in key):
            score = max(score, 0.72)
        if score >= 0.42:
            matches.append((score, r))
    matches.sort(key=lambda pair: -pair[0])
    options = [{k: r[k] for k in ("id", "title", "module_id", "status")} for _, r in matches[:16]]
    decision = dict(
        options=options,
        truncated=len(matches) > 16,
        total=len(matches),
        target_id=None,
        suggested_fields=[],
        operation="choose",
        reason="存在相似记录，请核对目标",
    )
    if ref and (not matches or matches[0][0] < 2):
        decision.update(reason="原文编号与类型或模块不符，须核实")
    elif not matches:
        if cand.get("progress_only") or cand.get("is_change"):
            decision.update(reason="进展或变更缺少可靠目标，请选择已有记录")
        else:
            decision.update(operation="create", reason="范围内未找到相近记录")
    elif matches[0][0] == 2 or (
        not decision["truncated"] and matches[0][0] == 1 and sum(s == 1 for s, _ in matches) == 1
    ):
        score, target = matches[0]
        if score == 2 and title_similarity(title, _key(target["title"])) < 0.3:
            decision.update(reason="原文编号与候选标题不一致，请核实目标")
            return decision
        data = cand.get("data", {})
        fields = [
            k
            for k in UPDATE[kind]
            if k in cand.get("field_evidence", {})
            and data.get(k)
            and k in target
            and data[k] != target[k]
        ]
        if (
            kind == "requirement"
            and cand.get("is_change")
            and data.get("statement")
            and data["statement"] not in target["description"]
        ):
            fields.append("statement")
        why = "原文编号匹配" if score == 2 else "同类型标题唯一匹配"
        decision.update(target_id=target["id"], reason=why, operation="link")
        if already_attached(conn, result, cand, target["id"]):
            decision.update(operation="duplicate", reason="同一材料及引文已经关联")
        elif fields and cand.get("is_change") and not cand.get("progress_only"):
            decision.update(
                operation="update", suggested_fields=sorted(fields), reason=why + "，原文有明确变更"
            )
        else:
            decision["reason"] += "，仅补充材料来源"
    return decision


def prepare_layered(conn, result, cand, ov, db_path, item, cache):
    kind = cand["kind"]
    module = result.get("module_id")
    if kind not in UPDATE or kind not in result.get("requested_kinds", []):
        raise field_error("kind", "候选不在原任务类型范围内")
    if kind not in cache:
        cache[kind] = scoped_rows(conn, kind, module)
    rows = cache[kind]
    match = item["match"] = match_candidate(conn, result, cand, rows)
    item["kind"] = kind
    op = item["operation"] = ov.get("operation", match["operation"])
    if cand.get("layer") == "isolated" or cand.get("status") == "rejected":
        revised = ov.get("title")
        evidence = cand.get("evidences", [])
        if (
            ov.get("corrected") is not True
            or not isinstance(revised, str)
            or not revised.strip()
            or revised.strip() == cand.get("title")
            or not evidence
            or not all(
                type(e.get("start")) is int
                and type(e.get("end")) is int
                and 0 <= e["start"] < e["end"] <= len(result.get("text", ""))
                and result["text"][e["start"] : e["end"]] == e.get("quote")
                for e in evidence
            )
        ):
            raise field_error("candidate_id", "请核对原文、改正标题并明确确认；无有效依据不可写入")
        if "operation" not in ov:
            raise field_error("operation", "人工纠正后请明确指定操作")
        cand = {**cand, "data": {"title": revised.strip(), "kind": kind}}
    if cand.get("layer") == "reference" and ov.get("promoted") is not True:
        raise field_error("promoted", "请先将备查事项移入主清单")
    if cand.get("review") == "conflict":
        raise field_error("candidate_id", "仍有冲突，请先核对原文")
    if match["operation"] == "duplicate":
        raise field_error("target_id", "该来源已关联，无须重复处理")
    if op not in ("create", "link", "update"):
        raise field_error("operation", "请明确操作及目标")
    if cand.get("progress_only") and op == "create":
        raise field_error("operation", "已完成进展不能新建待办")
    if module is not None and ov.get("module_id", module) != module:
        raise field_error("module_id", "不可修改原任务范围")
    if op == "create":
        allowed = UPDATE[kind] | CREATE[kind] | {"module_id"}
        changes = {k: v for k, v in ov.items() if k in allowed}
        _, data = prepare_candidate_for_apply(cand, changes, db_path, module)
        if module is not None and data.get("module_id", module) != module:
            raise field_error("module_id", "所选阶段与原模块不一致")
        return kind, data, {"operation": op}
    target = ov.get("target_id", match["target_id"])
    target_row = next((r for r in rows if str(r["id"]) == str(target)), None)
    if not target_row:
        raise field_error("target_id", "请指定当前模块内有效的同类目标")
    if target_row["id"] != match["target_id"] and already_attached(conn, result, cand, target_row["id"]):
        raise field_error("target_id", "选择的记录已关联该来源")
    target_key = "target_requirement_id" if kind == "requirement" else "target_id"
    meta = {"operation": op, target_key: target_row["id"]}
    item["target_version"] = sha256_hex(canonical_json(target_row))
    data = dict(meta)
    item["target"] = {"kind": kind, "id": target_row["id"], "title": target_row["title"]}
    if op == "update":
        keys = ov.get("selected_fields", [])
        merged = {**cand.get("data", {}), **ov}
        if kind == "risk" and "mitigation" in ov:
            merged["action"] = ov["mitigation"]
        before = target_row if kind == "requirement" else get_record_detail(conn, kind, target_row["id"])
        item["available_fields"] = sorted(k for k in UPDATE[kind] if merged.get(k))
        item["field_options"] = {
            k: {"before": before.get("description" if k == "statement" else k), "value": merged[k]}
            for k in item["available_fields"]
        }
        if (
            not isinstance(keys, list)
            or not keys
            or not all(isinstance(k, str) and k in item["available_fields"] for k in keys)
        ):
            raise field_error("selected_fields", "更新前请逐项确认需要变更的字段")
        for k in keys:
            value = merged[k]
            if not isinstance(value, str) or not value.strip():
                raise field_error(k, "变更值为空或格式错误")
            if k == "statement":
                old = target_row["description"] or ""
                value = old if value in old else (old + "\n\n" + value).strip()
            data[k] = value
    return kind, data, meta


def preview_token(job_id, item, overrides):
    return sha256_hex(
        canonical_json(
            [
                "layered.1",
                job_id,
                item["candidate_id"],
                item["operation"],
                item["target"],
                item.get("target_version"),
                item["before"],
                item["after"],
                overrides or {},
            ]
        )
    )
