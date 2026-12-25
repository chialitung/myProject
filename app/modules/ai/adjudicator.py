"""Per-item three-stage adjudicator: schema/types -> domain/ID/enum -> evidence."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Callable

from app.modules.ai.evidence import verify_evidences
from app.modules.ai.jsonutil import validate_schema

EXISTING_CAPABILITY_ROLES = frozenset({
    "existing_capability", "vendor_capability", "vendor_existing_capability", "existing", "capability",
})
COMPLETED_PROGRESS_ROLES = frozenset({"completed_progress", "completed", "done_progress", "progress_completed"})
GENERAL_INFORMATION_ROLES = frozenset({"general_information", "general_opinion", "opinion", "background"})
FACT_ROLE_ALIASES = {
    "client_new_requirement": "new_requirement",
    "customer_requirement": "new_requirement",
    "new_req": "new_requirement",
    "vendor_capability": "existing_capability",
    "vendor_existing_capability": "existing_capability",
    "future_action": "action",
    "todo": "action",
    "risk": "explicit_risk",
    "completed": "completed_progress",
    "general_opinion": "general_information",
}
_VENDOR_CAPABILITY_RE_WORDS = (
    "已支持", "已经支持", "已具备", "已经具备", "现有能力", "既有能力", "成熟能力", "内置支持",
    "产品内置", "开箱即用", "产品已", "我方已", "我们已", "我方支持", "我们支持", "已有成熟", "已落地案例",
)
KINDS = ("requirement", "task", "risk", "agenda")
RECORD_KINDS = ("task", "risk", "agenda")
STATUS_BY_KIND = {
    "task": ("todo", "doing", "done"),
    "risk": ("open", "resolved", "ignored"),
    "agenda": ("open", "done"),
    "requirement": ("review", "scheduled", "deferred", "discarded"),
}
AGENDA_TYPES = ("report", "communicate", "decide")
OPERATIONS = ("create", "update", "link")
ORIGINS = ("explicit", "inferred")
CERTAINTIES = ("confirmed", "suspected", "negated")
LINK_TYPES = ("related", "depends", "progress", "next")

_STRING_FIELDS = {
    "title", "kind", "detail", "description", "desc", "owner", "due_date", "plan_start",
    "plan_end", "actual_date", "done_date", "result", "action", "deliverable", "note",
    "conclusion", "status", "agenda_type", "requirement_id", "target_ref", "ref_id",
    "related_id", "statement", "user_story", "priority", "target_requirement_id",
    "requirement_type", "req_type", "event", "cause", "impact", "trigger", "mitigation",
    "review_date", "probability", "impact_level", "risk_type", "reasoning",
    "requester", "proposed_at",
}
_LIST_STR_FIELDS = ("acceptance_criteria", "open_questions")
_REF_FIELDS = ("requirement_id", "target_ref", "ref_id", "related_id")
_PREFIX_TYPES = ("requirement", "task", "risk", "agenda", "module", "stage")

_DATA_KEYS = (
    "title", "kind", "detail", "description", "desc", "owner", "due_date",
    "plan_start", "plan_end", "actual_date", "done_date", "result", "action",
    "deliverable", "note", "module_id", "stage_id", "status", "agenda_type",
    "need_info", "task_ids", "risk_ids", "requirement_id", "target_ref", "ref_id",
    "related_id", "statement", "user_story", "acceptance_criteria", "priority",
    "target_requirement_id", "open_questions", "requirement_type", "req_type",
    "event", "cause", "impact", "trigger", "mitigation", "review_date",
    "probability", "impact_level", "risk_type", "reasoning",
    "requester", "proposed_at",
)


def load_whitelist(conn: sqlite3.Connection) -> dict[str, Any]:
    req_ids = {str(r[0]) for r in conn.execute("SELECT id FROM requirements").fetchall()}
    record_ids = {
        (str(r[0]), int(r[1]))
        for r in conn.execute("SELECT kind, id FROM records").fetchall()
    }
    module_ids = {int(r[0]) for r in conn.execute("SELECT id FROM modules WHERE kind = 'formal'").fetchall()}
    stage_ids = {int(r[0]) for r in conn.execute("SELECT id FROM stages").fetchall()}
    return {
        "requirement_ids": req_ids,
        "record_ids": record_ids,
        "module_ids": module_ids,
        "stage_ids": stage_ids,
        "allowed_prefixes": set(_PREFIX_TYPES),
    }


def empty_whitelist() -> dict[str, Any]:
    return {
        "requirement_ids": set(),
        "record_ids": set(),
        "module_ids": set(),
        "stage_ids": set(),
        "allowed_prefixes": set(_PREFIX_TYPES),
    }


def _valid_iso_date(value: str) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def normalize_fact_role(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    key = value.strip().lower()
    return FACT_ROLE_ALIASES.get(key, key)


def is_existing_capability_quote(text: str) -> bool:
    s = str(text or "")
    if not s or not any(w in s for w in _VENDOR_CAPABILITY_RE_WORDS):
        return False
    return not any(w in s for w in ("要求", "客户需要", "客户提出", "希望", "期望", "需支持", "需要支持", "须支持", "必须支持"))


def _resolve_ref_value(
    raw: Any,
    field: str,
    wl: dict[str, Any],
) -> tuple[Any, dict | None, bool]:
    if raw is None or raw == "":
        return None, None, False
    req_ids = wl.get("requirement_ids") or set()
    rec_ids = wl.get("record_ids") or set()
    allowed_prefixes = wl.get("allowed_prefixes") or set(_PREFIX_TYPES)

    if isinstance(raw, int) and not isinstance(raw, bool):
        if field in _REF_FIELDS and any(rid == raw for (_k, rid) in rec_ids):
            return str(raw), None, False
        return None, {
            "code": "invalid_reference_id",
            "severity": "warning",
            "message": f"{field} 引用格式无效（{raw!r}）",
        }, False
    if not isinstance(raw, str):
        return None, {
            "code": "invalid_field_type",
            "severity": "warning",
            "message": f"{field} 字段类型非法（须为字符串引用）",
        }, False

    s = raw.strip()
    if not s:
        return None, None, False
    if ":" in s:
        prefix, tail = s.split(":", 1)
        prefix = prefix.strip().lower()
        tail = tail.strip()
        if prefix not in allowed_prefixes:
            return None, {
                "code": "invalid_reference_id",
                "severity": "warning",
                "message": f"{field} 引用前缀 {prefix!r} 不在允许对象类型内",
            }, False
        if prefix == "requirement":
            ok = tail in req_ids
        elif prefix in ("task", "risk", "agenda"):
            ok = tail.isdigit() and (prefix, int(tail)) in rec_ids
        elif prefix == "module":
            ok = tail.isdigit() and int(tail) in (wl.get("module_ids") or set())
        else:
            ok = tail.isdigit() and int(tail) in (wl.get("stage_ids") or set())
        if ok:
            unwrapped: Any = tail
            return unwrapped, {
                "code": "id_normalized",
                "severity": "info",
                "message": f"已将带前缀引用 {raw} 解包为 {tail}",
            }, True
        return None, {
            "code": "invalid_reference_id",
            "severity": "warning",
            "message": f"{field} 引用的 ID 不存在或不在白名单：{raw}",
        }, False

    # Bare string ID
    if field == "requirement_id":
        if s in req_ids:
            return s, None, False
        return None, {
            "code": "invalid_reference_id",
            "severity": "warning",
            "message": f"需求引用 ID 不存在或不在白名单：{s}",
        }, False

    if s in req_ids:
        return s, None, False
    if s.isdigit() and any(rid == int(s) for (_k, rid) in rec_ids):
        return s, None, False
    return None, {
        "code": "invalid_reference_id",
        "severity": "warning",
        "message": f"{field} 引用的 ID 不存在或不在白名单：{s}",
    }, False


def adjudicate_item(
    raw_item: Any,
    *,
    source_text: str,
    whitelist: dict[str, Any] | None = None,
    candidate_id: str | None = None,
    precheck_fn: Callable[[str, dict], dict] | None = None,
    chunk_index: int | None = None,
    requested_kinds: list[str] | tuple[str, ...] | set[str] | None = None,
    abs_offset: int = 0,
    item_schema: dict | None = None,
    force_explicit_origin: bool = False,
    document_type: str | None = None,
    defer_requester_check: bool = False,
) -> dict[str, Any]:
    wl = whitelist or empty_whitelist()
    reasons: list[dict] = []
    codes: set[str] = set()
    seen_reasons: set[tuple[str, str]] = set()
    has_error_level = False

    def add_reason(code: str, message: str, severity: str = "warning", **extra: Any) -> None:
        nonlocal has_error_level
        key = (code, message)
        if key in seen_reasons:
            return
        seen_reasons.add(key)
        item = {"code": code, "severity": severity, "message": message, **extra}
        reasons.append(item)
        if severity != "info":
            codes.add(code)
            if severity == "error":
                has_error_level = True

    if not isinstance(raw_item, dict):
        cid = candidate_id or _candidate_id(None, raw_item)
        return {
            "candidate_id": cid,
            "status": "needs_review",
            "default_selected": False,
            "kind": None,
            "operation": "create",
            "origin": "explicit",
            "certainty": "confirmed",
            "title": f"无法解析的候选（{type(raw_item).__name__}）",
            "data": {},
            "evidence_quote": "",
            "evidences": [],
            "evidence_start": None,
            "evidence_end": None,
            "reasons": [{"code": "invalid_item_type", "severity": "warning", "message": "候选条目不是 JSON 对象"}],
            "reason_codes": ["invalid_item_type"],
            "normalized": False,
            "cluster_id": None,
            "chunk_index": chunk_index,
            "filtered_out": False,
        }

    from app.modules.ai.prompts.material_extract import ITEM_VALIDATION_SCHEMA

    schema_errors = validate_schema(raw_item, item_schema or ITEM_VALIDATION_SCHEMA)
    for err in schema_errors:
        code = "invalid_enum" if "枚举" in err else "invalid_field_type"
        add_reason(code, f"条目 schema 校验未通过：{err}", "warning")

    data: dict[str, Any] = {}
    for k in _DATA_KEYS:
        if k in raw_item:
            data[k] = raw_item[k]

    # Stage 1: field JSON types (including nested list element types)
    for f in _STRING_FIELDS:
        if f in data and data[f] is not None and not isinstance(data[f], str):
            add_reason("invalid_field_type", f"字段 {f} 类型非法（应为字符串）", "warning")
            data[f] = None

    for f in _LIST_STR_FIELDS:
        if f in data and data[f] is not None:
            v = data[f]
            if not isinstance(v, list):
                add_reason("invalid_field_type", f"字段 {f} 须为字符串数组", "warning")
                data[f] = None
            else:
                clean_list = [x for x in v if isinstance(x, str)]
                if len(clean_list) != len(v):
                    add_reason("invalid_field_type", f"字段 {f} 含非字符串元素，已剔除", "warning")
                data[f] = clean_list

    for f in ("module_id", "stage_id"):
        if f in data and data[f] is not None:
            v = data[f]
            if isinstance(v, str) and v.strip().isdigit():
                data[f] = int(v.strip())
            elif type(v) is not int:
                add_reason("invalid_field_type", f"字段 {f} 须为整数 ID", "warning")
                data[f] = None

    for f in ("due_date", "plan_start", "plan_end", "actual_date", "done_date"):
        v = data.get(f)
        if isinstance(v, str):
            if not v.strip():
                data[f] = None
            elif not _valid_iso_date(v.strip()):
                add_reason("invalid_date", f"字段 {f} 日期格式无效（须为真实 YYYY-MM-DD）：{v}", "warning")
                data[f] = None
            else:
                data[f] = v.strip()

    if "proposed_at" in data:
        pv = data["proposed_at"]
        if pv is None or (isinstance(pv, str) and not pv.strip()):
            data["proposed_at"] = None
        elif isinstance(pv, str):
            s = pv.strip()
            if _valid_iso_date(s[:10]) and (len(s) == 10 or s[10] in ("T", " ")):
                data["proposed_at"] = s[:10]
            else:
                add_reason("invalid_date", f"字段 proposed_at 日期格式无效（须为真实 YYYY-MM-DD）：{pv}", "warning")
                data["proposed_at"] = None

    # Stage 2: closed enums (never guess slash-combined values)
    kind_val = data.get("kind")
    if kind_val is None or kind_val not in KINDS:
        add_reason("invalid_enum", f"kind 枚举值非法（{kind_val!r}，仅允许 requirement/task/risk/agenda）", "warning")
        data["kind"] = None
    status_val = data.get("status")
    if status_val is not None:
        allowed_status = STATUS_BY_KIND.get(kind_val or "", ())
        if not isinstance(status_val, str) or status_val not in allowed_status:
            add_reason("invalid_enum", f"status 枚举值非法（{status_val!r}）", "warning")
            data["status"] = None
    agenda_val = data.get("agenda_type")
    if agenda_val is not None and (not isinstance(agenda_val, str) or agenda_val not in AGENDA_TYPES):
        add_reason("invalid_enum", f"agenda_type 枚举值非法（{agenda_val!r}，禁止组合值）", "warning")
        data["agenda_type"] = None

    def _closed_enum_field(field: str, allowed: tuple[str, ...], default: str) -> str:
        val = raw_item.get(field)
        if val is None or val == "":
            return default
        if not isinstance(val, str) or val not in allowed:
            add_reason("invalid_enum", f"{field} 枚举值非法（{val!r}）", "warning")
            return default
        return val

    operation = _closed_enum_field("operation", OPERATIONS, "create")
    origin = "explicit" if force_explicit_origin else _closed_enum_field("origin", ORIGINS, "explicit")
    certainty = _closed_enum_field("certainty", CERTAINTIES, "confirmed")
    if data.get("kind") == "requirement" and operation == "create" and not defer_requester_check:
        req_name = data.get("requester")
        if not isinstance(req_name, str) or not req_name.strip():
            add_reason("missing_requester", "需求创建缺少提出人 requester，须人工补充确认", "warning")

    filtered_out = False
    fact_role = normalize_fact_role(raw_item.get("fact_role"))
    temporal = raw_item.get("temporal") if isinstance(raw_item.get("temporal"), str) else ""
    if requested_kinds is not None and data.get("kind") is not None:
        if data["kind"] not in set(requested_kinds):
            add_reason(
                "kind_not_requested",
                f"kind={data['kind']} 不在本次请求的 requested_kinds 内，已硬过滤",
                "warning",
            )
            filtered_out = True

    if data.get("kind") == "requirement" and (fact_role in EXISTING_CAPABILITY_ROLES or (
        document_type == "bid" and is_existing_capability_quote(str(raw_item.get("title") or ""))
    )):
        add_reason("existing_capability_filtered", "供应商/产品既有能力不是新需求，已过滤", "warning")
        filtered_out = True
    if data.get("kind") == "task" and fact_role in COMPLETED_PROGRESS_ROLES:
        add_reason("completed_progress_filtered", "已完成进展不是未来任务，已过滤", "warning")
        filtered_out = True
    if data.get("kind") == "risk" and fact_role in GENERAL_INFORMATION_ROLES:
        add_reason("general_opinion_risk_filtered", "一般观点或背景信息不是项目显式风险，已过滤", "warning")
        filtered_out = True

    # ID whitelist checks & unwrapping
    normalized = False
    for f in _REF_FIELDS:
        if f in data and data[f] is not None:
            clean, issue, was_norm = _resolve_ref_value(data[f], f, wl)
            data[f] = clean
            if was_norm:
                normalized = True
            if issue is not None:
                if issue["severity"] == "info":
                    reasons.append(issue)
                else:
                    add_reason(issue["code"], issue["message"], issue["severity"])

    if "target_requirement_id" in data and data["target_requirement_id"] is not None:
        clean, issue, was_norm = _resolve_ref_value(
            data["target_requirement_id"], "requirement_id", wl
        )
        data["target_requirement_id"] = clean
        if was_norm:
            normalized = True
        if issue is not None:
            if issue["severity"] == "info":
                reasons.append(issue)
            else:
                add_reason(issue["code"], issue["message"], issue["severity"])

    for list_field, expected_kind in (("task_ids", "task"), ("risk_ids", "risk")):
        if list_field in data and data[list_field] is not None:
            raw_list = data[list_field]
            if not isinstance(raw_list, list):
                add_reason("invalid_field_type", f"{list_field} 须为数组", "warning")
                data[list_field] = None
            else:
                clean_ids: list[int] = []
                for elem in raw_list:
                    if type(elem) is int and (expected_kind, elem) in (wl.get("record_ids") or set()):
                        clean_ids.append(elem)
                    elif isinstance(elem, str) and elem.startswith(expected_kind + ":"):
                        tail = elem.split(":", 1)[1]
                        if tail.isdigit() and (expected_kind, int(tail)) in (wl.get("record_ids") or set()):
                            clean_ids.append(int(tail))
                            normalized = True
                            continue
                        add_reason("invalid_reference_id", f"{list_field} 引用不存在：{elem}", "warning")
                    else:
                        add_reason("invalid_reference_id", f"{list_field} 引用非法：{elem}", "warning")
                data[list_field] = clean_ids

    # Collect quotes: v5 minimal quotes plus legacy multi-evidence and evidence_quote
    quotes: list[str] = []
    raw_quotes = raw_item.get("quotes")
    if raw_quotes is not None:
        if isinstance(raw_quotes, list):
            for entry in raw_quotes:
                if isinstance(entry, str) and entry.strip():
                    quotes.append(entry)
                else:
                    add_reason("invalid_field_type", "quotes 元素须为逐字引语字符串", "warning")
        else:
            add_reason("invalid_field_type", "quotes 字段须为数组", "warning")
    raw_evidences = raw_item.get("evidences")
    if raw_evidences is not None:
        if isinstance(raw_evidences, list):
            for entry in raw_evidences:
                if isinstance(entry, str):
                    if entry.strip():
                        quotes.append(entry)
                elif isinstance(entry, dict) and isinstance(entry.get("quote"), str):
                    if entry["quote"].strip():
                        quotes.append(entry["quote"])
                else:
                    add_reason("invalid_field_type", "evidences 元素须为引语字符串或含 quote 的对象", "warning")
        else:
            add_reason("invalid_field_type", "evidences 字段须为数组", "warning")
    evidence_quote_legacy = raw_item.get("evidence_quote")
    if isinstance(evidence_quote_legacy, str) and evidence_quote_legacy.strip():
        quotes.append(evidence_quote_legacy)

    joined_quotes = "\n".join(dict.fromkeys(quotes))
    if data.get("kind") == "requirement" and fact_role != "new_requirement" and is_existing_capability_quote(joined_quotes):
        add_reason("existing_capability_filtered", "原文描述既有/产品能力，不作为新需求，已过滤", "warning")
        filtered_out = True
    if data.get("kind") == "task" and fact_role not in ("action", "new_requirement"):
        has_done_phrase = any(w in joined_quotes for w in ("已完成", "已经上线", "已上线", "已交付", "已经交付"))
        has_future_marker = any(w in joined_quotes for w in ("下一步", "待", "需", "计划", "后续将"))
        if (temporal.lower() in ("past", "completed") and has_done_phrase) or (has_done_phrase and not has_future_marker):
            add_reason("completed_progress_filtered", "原文为已完成进展，不作为未来任务，已过滤", "warning")
            filtered_out = True
    if data.get("kind") == "risk" and not fact_role and any(
        w in joined_quotes for w in ("一般认为", "通常认为", "行业观点", "有人认为", "最佳实践建议")
    ):
        add_reason("general_opinion_risk_filtered", "原文为一般观点，不作为项目显式风险，已过滤", "warning")
        filtered_out = True

    # Domain defaults/mapping from verbatim evidence (lossless, non-guessing)
    if data.get("kind") == "agenda" and data.get("agenda_type") is None and "agenda_type" not in raw_item:
        data["agenda_type"] = "communicate"
    if data.get("kind") == "risk" and not data.get("desc") and data.get("description"):
        data["desc"] = data["description"]

    # Independent evidence verification with absolute offsets and stable evidence_id
    ev = verify_evidences(source_text, data, quotes, abs_offset=int(abs_offset or 0))
    for issue in ev["issues"]:
        add_reason(issue["code"], issue["message"], issue.get("severity", "warning"))

    if origin == "inferred":
        add_reason("manual_confirmation_required", "模型推断内容（origin=inferred）须人工确认，默认不勾选", "warning")
    if operation in ("update", "link"):
        add_reason(
            "manual_confirmation_required",
            f"关联或更新已有对象（operation={operation}）须人工确认，默认不勾选",
            "warning",
        )

    # Optional local domain precheck (DB-backed records only; requirements are not records)
    kind_for_check = data.get("kind") or kind_val
    if precheck_fn is not None and kind_for_check in RECORD_KINDS and data.get("title"):
        try:
            pc = precheck_fn(kind_for_check, data)
            for iss in pc.get("issues") or []:
                if iss.get("severity") == "error":
                    add_reason(
                        "domain_validation",
                        f"领域校验：{iss.get('message', '')}",
                        "warning",
                        field=iss.get("field"),
                        domain_code=iss.get("code"),
                    )
        except Exception as exc:
            add_reason("domain_validation", f"领域预检失败：{type(exc).__name__}", "warning")

    cid = candidate_id or _candidate_id(raw_item, source_text)
    evidence_quote = ev["evidence_quote"]
    title_display = data.get("title") or (evidence_quote[:40] if evidence_quote else "待确认候选")
    if filtered_out or has_error_level:
        status = "rejected"
    elif codes:
        status = "needs_review"
    else:
        status = "accepted"

    default_selected = status == "accepted" and not filtered_out
    return {
        "candidate_id": cid,
        "status": status,
        "default_selected": default_selected,
        "kind": data.get("kind"),
        "operation": operation,
        "origin": origin,
        "certainty": certainty,
        "fact_role": fact_role or None,
        "temporal": temporal or None,
        "title": title_display,
        "data": data,
        "evidence_quote": evidence_quote,
        "evidences": ev["evidences"],
        "evidence_start": ev["evidence_start"],
        "evidence_end": ev["evidence_end"],
        "reasons": reasons,
        "reason_codes": sorted(codes),
        "normalized": normalized,
        "cluster_id": None,
        "chunk_index": chunk_index,
        "filtered_out": filtered_out,
    }


def _candidate_id(item: Any, source_text: Any) -> str:
    from app.modules.ai.jsonutil import canonical_json, sha256_hex

    return "cand_" + sha256_hex(canonical_json(item) + "|" + str(source_text)[:120])[:20]


def counts_by_status(candidates: list[dict]) -> dict[str, int]:
    out = {"accepted": 0, "needs_review": 0, "rejected": 0, "total": len(candidates)}
    for c in candidates:
        st = c.get("status")
        if st in ("accepted", "needs_review", "rejected"):
            out[st] += 1
    return out
