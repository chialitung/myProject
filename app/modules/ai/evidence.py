"""Evidence verbatim anchoring, numeric/date grounding, deadline and negation checks."""

from __future__ import annotations

import re
from typing import Any

from app.modules.ai.jsonutil import sha256_hex

STRONG_DEADLINE_WORDS = (
    "及时",
    "立即",
    "尽快",
    "当日",
    "当天",
    "下班前",
    "务必",
    "最晚",
    "本周内",
    "即刻",
    "马上",
    "限期",
    "今日内",
    "今天内",
    "本月内",
    "严禁拖延",
)

_TIME_EXPR_RE = re.compile(
    r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}月\d{1,2}[日号]?|\d{1,2}[点时]|今天|明天|今晚|今日|本周|下周|周内|月末|月底前)"
)

_DATE_FULL_RE = re.compile(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?")
_DATE_MD_RE = re.compile(r"(?<!\d)(\d{1,2})月(\d{1,2})[日号]?")

_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(%|％|个工作日|工作日|天|日|周|个月|月|小时|分钟|万元|元|万|人|项|条|次|个|台|套|件|版|轮|阶段)?"
)

_DURATION_UNITS = {"个工作日", "工作日", "天", "日"}
_COUNT_UNITS = {"人", "项", "条", "次", "个", "台", "套", "件", "版", "轮", "阶段"}

TEXT_CANDIDATE_FIELDS = (
    "title",
    "detail",
    "description",
    "desc",
    "action",
    "result",
    "note",
    "risk_action",
)

NEGATION_MARKERS = (
    "不",
    "未",
    "无",
    "非",
    "暂缓",
    "暂停",
    "不得",
    "禁止",
    "严禁",
    "不予",
    "拒绝",
    "取消",
    "停止",
    "推迟",
    "切勿",
    "尚未",
    "仅",
)


def _pos_entries(pairs: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    return [(a, b, f"NEG-{i + 1:02d}") for i, (a, b) in enumerate(pairs)]


_NEG_PAIRS_RAW = [
    ("不支持", "支持"),
    ("未支持", "支持"),
    ("不可支持", "支持"),
    ("未通过", "通过"),
    ("不通过", "通过"),
    ("暂缓上线", "上线"),
    ("不得上线", "上线"),
    ("禁止上线", "上线"),
    ("未上线", "上线"),
    ("尚未上线", "上线"),
    ("不上线", "上线"),
    ("暂缓发布", "发布"),
    ("不得发布", "发布"),
    ("禁止发布", "发布"),
    ("暂停发布", "发布"),
    ("暂缓推进", "推进"),
    ("不推进", "推进"),
    ("停止推进", "推进"),
    ("暂缓交付", "交付"),
    ("不得交付", "交付"),
    ("不交付", "交付"),
    ("尚未交付", "交付"),
    ("未完成", "完成"),
    ("尚未完成", "完成"),
    ("不能完成", "完成"),
    ("未完成验收", "验收"),
    ("不予通过", "通过"),
    ("不予批准", "批准"),
    ("不同意", "同意"),
    ("不批准", "批准"),
    ("不得批准", "批准"),
    ("未批准", "批准"),
    ("拒绝验收", "验收"),
    ("不验收", "验收"),
    ("不得合并", "合并"),
    ("禁止合并", "合并"),
    ("不得切换", "切换"),
    ("禁止切换", "切换"),
    ("暂不切换", "切换"),
    ("不得开放", "开放"),
    ("禁止开放", "开放"),
    ("不得修改", "修改"),
    ("禁止删除", "删除"),
    ("不得删除", "删除"),
    ("不得对外", "对外"),
    ("暂不纳入", "纳入"),
    ("不纳入", "纳入"),
    ("未解决", "解决"),
    ("未修复", "修复"),
    ("不得启动", "启动"),
    ("暂不启动", "启动"),
]

NEGATION_RULES = _pos_entries(_NEG_PAIRS_RAW)


def normalize_text(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = text.replace("　", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _normalized_char_map(text: str) -> tuple[str, list[tuple[int, int]]]:
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    for idx, ch in enumerate(text):
        norm_ch = " " if ch in ("　", "\xa0") or ch.isspace() else ch
        if norm_ch == " " and chars and chars[-1] == " ":
            spans[-1] = (spans[-1][0], idx + 1)
            continue
        chars.append(norm_ch)
        spans.append((idx, idx + 1))
    while chars and chars[0] == " ":
        chars.pop(0)
        spans.pop(0)
    while chars and chars[-1] == " ":
        chars.pop()
        spans.pop()
    return "".join(chars), spans


def find_evidence_span(source: str, quote: str) -> tuple[int, int] | None:
    if not isinstance(source, str) or not isinstance(quote, str) or not quote.strip():
        return None
    norm_source, spans = _normalized_char_map(source)
    norm_quote = normalize_text(quote)
    pos = norm_source.find(norm_quote)
    if pos < 0 or not norm_quote:
        return None
    start = spans[pos][0]
    end = spans[pos + len(norm_quote) - 1][1]
    return start, end


def evidence_in_text(source: str, quote: str) -> bool:
    return find_evidence_span(source, quote) is not None


def _unit_class(unit: str | None) -> str:
    if not unit:
        return "none"
    if unit in ("％", "%"):
        return "percent"
    if unit in _DURATION_UNITS:
        return "day"
    if unit == "周":
        return "week"
    if unit in ("个月", "月"):
        return "month"
    if unit in ("万元", "元", "万"):
        return "money"
    if unit in ("小时", "分钟"):
        return "hour"
    if unit in _COUNT_UNITS:
        return "count"
    return "none"


def extract_number_info(text: str) -> dict[str, Any]:
    src = (text or "").replace(",", "").replace("，", "")
    dates: set[tuple[int | None, int, int]] = set()
    for m in _DATE_FULL_RE.finditer(src):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        dates.add((y, mo, d))
    for m in _DATE_MD_RE.finditer(src):
        mo, d = int(m.group(1)), int(m.group(2))
        dates.add((None, mo, d))

    values: set[float] = set()
    by_unit: dict[str, set[float]] = {}
    for m in _UNIT_RE.finditer(src):
        val = float(m.group(1))
        ucls = _unit_class(m.group(2))
        values.add(val)
        by_unit.setdefault(ucls, set()).add(val)

    for m in re.finditer(r"[Vv](\d+(?:\.\d+)?)", src):
        val = float(m.group(1))
        values.add(val)
        by_unit.setdefault("version", set()).add(val)
    for m in re.finditer(r"[Qq]([1-4])", src):
        val = float(m.group(1))
        values.add(val)
        by_unit.setdefault("quarter", set()).add(val)

    years = {float(y) for (y, _m, _d) in dates if y is not None}
    years |= {v for v in by_unit.get("none", set()) if 1900 <= v <= 2100 and v.is_integer()}
    return {"values": values, "by_unit": by_unit, "dates": dates, "years": years}


def check_numeric_consistency(evidence: str, data: dict) -> dict | None:
    e_info = extract_number_info(evidence)
    c_text_parts = []
    for f in TEXT_CANDIDATE_FIELDS:
        val = data.get(f)
        if isinstance(val, str) and val:
            c_text_parts.append(val)
    c_text = "\n".join(c_text_parts).replace(",", "").replace("，", "")

    mismatches: list[str] = []
    for m in _UNIT_RE.finditer(c_text):
        raw_val = m.group(1)
        val = float(raw_val)
        unit = m.group(2)
        ucls = _unit_class(unit)
        if ucls == "none":
            if val not in e_info["values"]:
                mismatches.append(m.group(0).strip())
        else:
            allowed = e_info["by_unit"].get(ucls)
            if allowed:
                if val not in allowed:
                    mismatches.append(m.group(0).strip())
            elif val not in e_info["values"]:
                mismatches.append(m.group(0).strip())
    for m in re.finditer(r"[Vv](\d+(?:\.\d+)?)", c_text):
        if float(m.group(1)) not in e_info["by_unit"].get("version", set()):
            mismatches.append(m.group(0))
    for m in re.finditer(r"[Qq]([1-4])", c_text):
        if float(m.group(1)) not in e_info["by_unit"].get("quarter", set()):
            mismatches.append(m.group(0))

    due = data.get("due_date")
    if isinstance(due, str) and due.strip() and e_info["dates"]:
        from datetime import date

        try:
            dt = date.fromisoformat(due.strip()[:10])
            y, mo, d = dt.year, dt.month, dt.day
        except ValueError:
            y = mo = d = -1
        if y > 0:
            matched_date = any(
                ed == d and em == mo and (ey is None or ey == y) for (ey, em, ed) in e_info["dates"]
            )
            if not matched_date:
                mismatches.append(f"due_date={due}")

    if mismatches:
        unique = list(dict.fromkeys(mismatches))[:8]
        return {
            "code": "numeric_mismatch",
            "severity": "warning",
            "message": f"候选中的数字/日期（{'、'.join(unique)}）与证据原文不一致，请核对",
            "mismatched": unique,
        }
    return None


def find_deadline_words(text: str) -> list[str]:
    return [w for w in STRONG_DEADLINE_WORDS if w in (text or "")]


def check_deadline_preserved(evidence: str, data: dict) -> dict | None:
    ev_words = find_deadline_words(evidence)
    if not ev_words:
        return None
    c_text = " ".join(
        str(data.get(f) or "") for f in ("title", "detail", "description", "desc", "action")
    )
    if find_deadline_words(c_text) or _TIME_EXPR_RE.search(c_text):
        return None
    return {
        "code": "deadline_weakened",
        "severity": "warning",
        "message": f"原句含时限词『{'/'.join(ev_words[:4])}』，候选未保留时限约束，请确认是否保留",
        "missing_words": ev_words,
    }


def _has_negation_nearby(text: str, start: int) -> bool:
    prefix = text[max(0, start - 5) : start]
    return any(marker in prefix for marker in NEGATION_MARKERS)


def check_negation_flip(evidence: str, data: dict) -> dict | None:
    c_text = " ".join(
        str(data.get(f) or "") for f in ("title", "detail", "description", "desc", "action")
    )
    for ev_phrase, cand_phrase, rule_id in NEGATION_RULES:
        if ev_phrase not in evidence:
            continue
        for m in re.finditer(re.escape(cand_phrase), c_text):
            if _has_negation_nearby(c_text, m.start()):
                continue
            # Also reject if candidate directly attaches a negation char after a verb prefix like 不/未 in same word
            return {
                "code": "negation_flip_suspected",
                "severity": "warning",
                "message": f"证据为『{ev_phrase}』，候选表述疑似翻转为『{cand_phrase}』，请人工核对极性",
                "rule_id": rule_id,
                "evidence_phrase": ev_phrase,
                "candidate_phrase": cand_phrase,
            }

    action_words = ("上线", "发布", "交付", "推进", "通过", "完成", "开放", "合并", "切换", "验收", "批准", "启动", "支持")
    for action in action_words:
        ev_negated = any(
            _has_negation_nearby(evidence, m.start())
            for m in re.finditer(re.escape(action), evidence)
        )
        if not ev_negated:
            continue
        for m in re.finditer(re.escape(action), c_text):
            if not _has_negation_nearby(c_text, m.start()):
                return {
                    "code": "negation_flip_suspected",
                    "severity": "warning",
                    "message": f"证据对『{action}』含否定约束，候选疑似正向推进该动作，请人工核对",
                    "rule_id": "NEG-SCOPE",
                    "candidate_phrase": action,
                }
    return None


def verify_evidence(
    source_text: str,
    candidate: dict | None = None,
    evidence_quote: str | None = None,
) -> dict:
    data = candidate if isinstance(candidate, dict) else {}
    quote = evidence_quote if evidence_quote is not None else data.get("evidence_quote")
    issues: list[dict] = []
    span: tuple[int, int] | None = None

    if not isinstance(quote, str) or not quote.strip():
        issues.append({
            "code": "evidence_not_found",
            "severity": "warning",
            "message": "候选缺少有效的 evidence_quote 证据原文",
        })
    else:
        span = find_evidence_span(source_text, quote)
        if span is None:
            issues.append({
                "code": "evidence_not_found",
                "severity": "warning",
                "message": "evidence_quote 未在主块原文中逐字找到（可能编造或摘自上下文窗口）",
            })
        else:
            # Numeric/deadline/negation checks compare against the matched verbatim evidence
            matched_evidence = source_text[span[0] : span[1]]
            for checker in (
                lambda: check_numeric_consistency(matched_evidence, data),
                lambda: check_deadline_preserved(matched_evidence, data),
                lambda: check_negation_flip(matched_evidence, data),
            ):
                found = checker()
                if found is not None:
                    issues.append(found)

    codes = list(dict.fromkeys(i["code"] for i in issues))
    return {
        "ok": not issues,
        "issues": issues,
        "codes": codes,
        "evidence_start": span[0] if span else None,
        "evidence_end": span[1] if span else None,
    }


def make_evidence_id(start: int | None, end: int | None, quote: str) -> str | None:
    if start is None or end is None or not quote:
        return None
    return "ev_" + sha256_hex(f"{start}:{end}:{normalize_text(quote)}")[:16]


def verify_evidences(
    source_text: str,
    candidate: dict | None,
    quotes: list[str],
    *,
    abs_offset: int = 0,
) -> dict:
    """Locate each quote independently in source_text and ground all offsets absolutely."""
    data = candidate if isinstance(candidate, dict) else {}
    uniq_quotes: list[str] = []
    for q in quotes:
        if isinstance(q, str) and q.strip() and q not in uniq_quotes:
            uniq_quotes.append(q)

    issues: list[dict] = []
    evidences: list[dict] = []
    found_local: list[tuple[int, int]] = []

    if not uniq_quotes:
        issues.append({
            "code": "evidence_not_found",
            "severity": "warning",
            "message": "候选缺少有效的 evidences 或 evidence_quote 证据原文",
        })

    for quote in uniq_quotes:
        span = find_evidence_span(source_text, quote)
        if span is None:
            issues.append({
                "code": "evidence_not_found",
                "severity": "warning",
                "message": "证据引语未在主块原文中逐字找到（可能编造或摘自上下文窗口）",
            })
            evidences.append({
                "evidence_id": None,
                "quote": quote,
                "start": None,
                "end": None,
                "verified": False,
            })
            continue
        found_local.append(span)
        abs_start = span[0] + int(abs_offset or 0)
        abs_end = span[1] + int(abs_offset or 0)
        evidences.append({
            "evidence_id": make_evidence_id(abs_start, abs_end, quote),
            "quote": quote,
            "start": abs_start,
            "end": abs_end,
            "verified": True,
        })

    if found_local:
        matched_evidence = "\n".join(source_text[s:e] for s, e in found_local)
        for checker in (
            lambda: check_numeric_consistency(matched_evidence, data),
            lambda: check_deadline_preserved(matched_evidence, data),
            lambda: check_negation_flip(matched_evidence, data),
        ):
            found = checker()
            if found is not None:
                issues.append(found)

    primary = next((e for e in evidences if e["verified"]), None)
    if primary is None and evidences:
        primary = evidences[0]
    codes = list(dict.fromkeys(i["code"] for i in issues))
    return {
        "ok": not issues,
        "issues": issues,
        "codes": codes,
        "evidences": evidences,
        "evidence_quote": primary["quote"] if primary else "",
        "evidence_start": primary["start"] if primary else None,
        "evidence_end": primary["end"] if primary else None,
    }
