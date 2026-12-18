"""Mail calendar, separate from board dates. No I/O or guessed deadlines."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ReminderError(ValueError):
    """A message that may be safely displayed to the operator."""


MAIL_TIMEZONE = "Asia/Shanghai"


def mail_clock(instant=None):
    """One UTC instant, one Beijing mail day, independent of OS and board timezones."""
    if instant is None:
        instant = datetime.now(UTC)
    if instant.utcoffset() is None:
        raise ReminderError("时钟必须带有时区")
    return instant.astimezone(zone(MAIL_TIMEZONE))


TYPES = {"task": "工作项", "stage": "阶段", "risk": "风险", "agenda": "事项"}
LABELS = ("已逾期", "今日到期", "受阻", "即将到期", "应开工", "待补信息", "未决事项")
COLUMNS = {
    "task": ("tasks", "dueDate"),
    "stage": ("stages", "planEnd"),
    "risk": ("risks", "due"),
    "agenda": ("agenda", None),
}
LIVE = {
    "stage": {"blocked", "not_started", "in_progress"},
    "task": {"todo", "doing"},
    "risk": {"open"},
    "agenda": {"open"},
}
DEFAULTS = {
    "weekdays": [1, 2, 3, 4, 5, 6, 7],
    "start": "09:00",
    "end": "18:00",
    "task_lead": 3,
    "stage_lead": 7,
    "risk_lead": 3,
    "late_every": 3,
    "missing_every": 7,
    "weekly_agenda": False,
}


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def parse_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        raise ReminderError("日期必须是 YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ReminderError("日期无效") from None


def zone(tz):
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ReminderError("项目时区无效") from None


def addr(value):
    """Deliberately accept only a single bare ASCII mailbox; no groups or display names."""
    if (
        not isinstance(value, str)
        or len(value) > 254
        or not re.fullmatch(r"[A-Za-z0-9_+%.-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", value)
    ):
        raise ReminderError("邮箱必须是单个有效的纯地址")
    local, domain = value.split("@")
    if (
        local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or any(
            not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
            for label in domain.split(".")
        )
    ):
        raise ReminderError("邮箱地址格式错误")
    return local + "@" + domain.lower()


def recipient_tag(rid):
    """Stable display alias from a random internal ID, not a guessable hash of the email."""
    return digest(["recipient-display-v1", rid])[:10].upper()


def mask(a):
    return a[:1] + "***@***." + a.rsplit(".", 1)[-1]


def policy(settings):
    """Allowlist every option; reject 'enabled', credentials and unexpected switches."""
    allowed = {"timezone", "schedule_timezone", "recipients"}
    if not isinstance(settings, dict) or set(settings) - DEFAULTS.keys() - allowed:
        raise ReminderError("提醒配置存在未知字段")
    # Keep timezone as the project binding; the delivery calendar is separate.
    p = {**DEFAULTS, "schedule_timezone": MAIL_TIMEZONE, **settings}
    if p["schedule_timezone"] != MAIL_TIMEZONE:
        raise ReminderError("发信时区须为 Asia/Shanghai（北京时间）")
    zone(p.get("timezone"))
    for name in ("start", "end"):
        if not isinstance(p[name], str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", p[name]):
            raise ReminderError("发信窗口必须使用 HH:MM")
    if p["start"] >= p["end"]:
        raise ReminderError("发信窗口不得跨日")
    if (
        not isinstance(p["weekdays"], list)
        or not p["weekdays"]
        or any(type(day) is not int or not 1 <= day <= 7 for day in p["weekdays"])
    ):
        raise ReminderError("发送日须为 1 至 7")
    p["weekdays"] = sorted(set(p["weekdays"]))
    for k in ("task_lead", "stage_lead", "risk_lead", "late_every", "missing_every"):
        if type(p[k]) is not int or not 1 <= p[k] <= 365:
            raise ReminderError("提醒间隔须为 1 至 365 天")
    if type(p["weekly_agenda"]) is not bool:
        raise ReminderError("未决事项开关须为布尔值")
    if not isinstance(p.get("recipients"), list) or len(p["recipients"]) > 100:
        raise ReminderError("收件人须为最多 100 条的列表")
    targets = {}
    for row in p["recipients"]:
        if not isinstance(row, dict) or set(row) - {"email", "kinds", "allow_titles"}:
            raise ReminderError("收件人的配置字段无效")
        a = addr(row.get("email"))
        kinds = row.get("kinds", ["stage", "task", "risk"])
        allow = row.get("allow_titles", False)
        if (
            a.lower() in targets
            or type(allow) is not bool
            or not isinstance(kinds, list)
            or not kinds
            or any(not isinstance(k, str) or k not in TYPES for k in kinds)
        ):
            raise ReminderError("收件人重复、订阅范围或标题权限无效")
        targets[a.lower()] = {"email": a, "kinds": sorted(set(kinds)), "allow_titles": allow}
    p["recipients"] = list(targets.values())
    return p


def in_window(p, local):
    return local.isoweekday() in p["weekdays"] and p["start"] <= local.strftime("%H:%M") < p["end"]


def signals(board):
    """Only fields that affect eligibility identify a business cycle, never a title or DB revision."""
    for kind, (table, due_field) in COLUMNS.items():
        for r in board.get(table) or []:
            if r.get("status") not in LIVE[kind]:
                continue
            identity = (kind, str(r["id"]))
            due = r.get(due_field) if due_field else None
            if due:
                yield (*identity, "due"), parse_day(due).isoformat(), r
            if kind == "task":
                if r["status"] == "todo" and r.get("planStart"):
                    yield (*identity, "start"), parse_day(r["planStart"]).isoformat(), r
                if (r.get("sourceProgress") is not None or r.get("needInfo")) and (
                    not str(r.get("owner") or "").strip() or not due
                ):
                    yield (*identity, "missing"), "missing", r
            if kind == "agenda":
                yield (*identity, "weekly"), "open", r


def task_alerts(task, day):
    """Equivalent to the board’s three taskAlerts flags; delivery cadence is separate."""
    if isinstance(day, str):
        day = parse_day(day)
    values = {"lateDays": 0, "shouldStart": False, "pending": False}
    for (_, _, rule), value, _ in signals({"tasks": [task]}):
        if rule == "due":
            values["lateDays"] = max(0, (day - parse_day(value)).days)
        elif rule == "start":
            values["shouldStart"] = day >= parse_day(value)
        elif rule == "missing":
            values["pending"] = True
    return values


@dataclass(frozen=True)
class Hit:
    kind: str
    ident: str
    rule: str
    cycle: int
    window: str
    label: int
    record: dict

    @property
    def key(self):
        return (self.kind, self.ident, self.rule, self.cycle, self.window)


def hits(board, day, p, cycles):
    """Yield only the currently applicable reminder for each signal, never stale windows."""
    for key, sig, record in signals(board):
        kind, _, rule = key
        old_sig, cycle, anchor = cycles.get(key, (None, 0, None))
        if old_sig != sig:
            cycle, anchor = cycle + 1, None
        if rule == "due":
            delta = (day - parse_day(sig)).days
            if delta < -p[kind + "_lead"]:
                continue
            if delta < 0:
                window, label = "lead", 3
            elif not delta:
                window, label = "today", 1
            else:
                window, label = "late:" + str((delta - 1) // p["late_every"]), 0
        elif rule == "start":
            if day < parse_day(sig):
                continue
            window, label = "start", 4
        elif rule == "missing":
            days = max(0, (day - parse_day(anchor)).days) if anchor else 0
            window, label = "missing:" + str(days // p["missing_every"]), 5
        else:
            if not p["weekly_agenda"]:
                continue
            year, week, _ = day.isocalendar()
            window, label = f"{year}-W{week:02}", 6
        yield Hit(*key, cycle, window, label, record)


def summarize(candidates, day, allow_titles=False):
    groups = {}
    for hit in candidates:
        r, kind = hit.record, hit.kind
        due = r.get(COLUMNS[kind][1])
        title = str(r.get("title") or r.get("name") or "")
        item = groups.setdefault(
            (kind, hit.ident),
            {
                "kind": kind,
                "id": r["id"],
                "title": title,
                "labels": set(),
                "due": due,
                "late_days": max(0, (day - parse_day(due)).days) if due else 0,
            },
        )
        item["labels"].add(hit.label)
        if kind == "stage" and r.get("status") == "blocked":
            item["labels"].add(2)

    def sort_key(x):
        return (min(x["labels"]), x["due"] or "9999-12-31", x["kind"], str(x["id"]).zfill(20))

    items = sorted(groups.values(), key=sort_key)
    subject = f"项目进度提醒 · {day.isoformat()} · {len(items)} 项"
    lines = [subject, ""]
    for item in items:
        item["labels"] = [LABELS[i] for i in sorted(item["labels"])]
        row = [TYPES[item["kind"]] + " #" + str(item["id"])]
        if allow_titles and item["title"]:
            row.append(" ".join(item["title"].split())[:100])
        if item["due"]:
            row.append("时限 " + item["due"])
        row.extend((x + f" {item['late_days']} 天" if x == "已逾期" else x) for x in item["labels"])
        lines.append(" · ".join(row))
    lines.extend(["", "请在本机项目进展看板中核对最新状态。"] if items else ["无提醒事项，不发送。"])
    return {"count": len(items), "items": items, "subject": subject, "body": "\n".join(lines)}
