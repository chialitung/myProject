"""Per-item three-stage adjudicator: schema/types -> domain/ID/enum -> evidence."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Callable

from app.modules.ai.evidence import verify_evidence

KINDS = ("task", "risk", "agenda")
STATUS_BY_KIND = {
    "task": ("todo", "doing", "done"),
    "risk": ("open", "resolved", "ignored"),
    "agenda": ("open", "done"),
}
AGENDA_TYPES = ("report", "communicate", "decide")
LINK_TYPES = ("related", "depends", "progress", "next")

_STRING_FIELDS = {
    "title", "detail", "description", "desc", "owner", "due_date", "plan_start",
    "plan_end", "actual_date", "done_date", "result", "action", "note", "conclusion",
    "status", "agenda_type", "requirement_id", "target_ref", "ref_id", "related_id",
}
_REF_FIELDS = ("requirement_id", "target_ref", "ref_id", "related_id")
_PREFIX_TYPES = ("requirement", "task", "risk", "agenda", "module", "stage")


def load_whitelist(conn: sqlite3.Connection) -> dict[str, Any]:
    req_ids = {str(r[0]) for r in conn.execute("SELECT id FROM requirements").fetchall()}
    record_ids = {
        (str(r[0]), int(r[1]))
        for r in conn.execute("SELECT kind, id FROM records").fetchall()
    }
    module_ids = {int(r[0]) for r in conn.execute("SELECT id FROM modules").fetchall()}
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
) -> dict[str, Any]:
    wl = whitelist or empty_whitelist()
    reasons: list[dict] = []
    codes: set[str] = set()
    has_error_level = False

    def add_reason(code: str, message: str, severity: str = "warning", **extra: Any) -> None:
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
        }

    data: dict[str, Any] = {}
    for k in (
        "title", "kind", "detail", "description", "desc", "owner", "due_date",
        "plan_start", "plan_end", "actual_date", "done_date", "result", "action",
        "module_id", "stage_id", "status", "agenda_type", "need_info", "task_ids",
        "risk_ids", "requirement_id", "target_ref", "ref_id", "related_id",
    ):
        if k in raw_item:
            data[k] = raw_item[k]

    # Stage 1: field JSON types
    for f in _STRING_FIELDS:
        if f in data and data[f] is not None and not isinstance(data[f], str):
            add_reason("invalid_field_type", f"字段 {f} 类型非法（应为字符串）", "warning")
            data[f] = None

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

    # Stage 2: closed enums (never guess slash-combined values)
    kind_val = data.get("kind")
    if kind_val is None or kind_val not in KINDS:
        add_reason("invalid_enum", f"kind 枚举值非法（{kind_val!r}，仅允许 task/risk/agenda）", "warning")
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

    evidence_quote = raw_item.get("evidence_quote") if isinstance(raw_item.get("evidence_quote"), str) else ""

    # Domain defaults/mapping from verbatim evidence (lossless, non-guessing)
    if data.get("kind") == "agenda" and data.get("agenda_type") is None and "agenda_type" not in raw_item:
        data["agenda_type"] = "communicate"
    if data.get("kind") == "risk" and not data.get("desc") and data.get("description"):
        data["desc"] = data["description"]

    # Evidence verification against main chunk text only
    ev = verify_evidence(source_text, data, evidence_quote)
    for issue in ev["issues"]:
        add_reason(issue["code"], issue["message"], issue.get("severity", "warning"))

    # Optional local domain precheck (DB-backed when provided by caller)
    kind_for_check = data.get("kind") or kind_val
    if precheck_fn is not None and kind_for_check in KINDS and data.get("title"):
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
    title_display = data.get("title") or (evidence_quote[:40] if evidence_quote else "待确认候选")
    if has_error_level:
        status = "rejected"
    elif codes:
        status = "needs_review"
    else:
        status = "accepted"

    local_start = ev["evidence_start"]
    local_end = ev["evidence_end"]
    evidences = []
    if evidence_quote:
        evidences.append({"quote": evidence_quote, "start": local_start, "end": local_end})

    return {
        "candidate_id": cid,
        "status": status,
        "default_selected": status == "accepted",
        "kind": data.get("kind"),
        "title": title_display,
        "data": data,
        "evidence_quote": evidence_quote,
        "evidences": evidences,
        "evidence_start": local_start,
        "evidence_end": local_end,
        "reasons": reasons,
        "reason_codes": sorted(codes),
        "normalized": normalized,
        "cluster_id": None,
        "chunk_index": chunk_index,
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
