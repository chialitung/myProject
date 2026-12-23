"""Pure reminder schedule rules: daily, weekdays and custom ISO weekdays (Mon=1..Sun=7)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.domain_common import field_error

SCHEDULE_KINDS = ("daily", "weekdays", "custom")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def validate_schedule(schedule) -> dict:
    if isinstance(schedule, str):
        import json

        try:
            schedule = json.loads(schedule)
        except ValueError:
            raise field_error("schedule", "schedule 须为 JSON 对象") from None
    if not isinstance(schedule, dict):
        raise field_error("schedule", "schedule 须为 JSON 对象")
    kind = schedule.get("kind")
    if kind not in SCHEDULE_KINDS:
        raise field_error("schedule.kind", "支持的调度类型为 daily、weekdays 或 custom")
    hhmm = schedule.get("time")
    if not isinstance(hhmm, str) or not TIME_RE.fullmatch(hhmm):
        raise field_error("schedule.time", "schedule.time 须为 HH:MM 格式")
    tz_name = schedule.get("timezone") or "Asia/Shanghai"
    if not isinstance(tz_name, str):
        raise field_error("schedule.timezone", "timezone 须为字符串")
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise field_error("schedule.timezone", "无效的 IANA 时区名称") from None
    out = {"kind": kind, "time": hhmm, "timezone": tz_name}
    if kind == "custom":
        days = schedule.get("days")
        if not isinstance(days, list) or not days:
            raise field_error("schedule.days", "custom 调度须提供非空 days 数组（周一=1..周日=7）")
        if any(type(d) is not int or not 1 <= d <= 7 for d in days):
            raise field_error("schedule.days", "days 元素须为 1-7 整数（周一=1..周日=7）")
        out["days"] = sorted(set(days))
    return out


def schedule_matches_date(schedule: dict, target: date) -> bool:
    sched = validate_schedule(schedule)
    if sched["kind"] == "daily":
        return True
    if sched["kind"] == "weekdays":
        return target.weekday() < 5
    return (target.weekday() + 1) in sched["days"]


def validate_hhmm(value: str) -> str:
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        raise field_error("time", "time 须为 HH:MM 格式")
    return value


def is_due_now(
    schedule: dict,
    now: datetime | None = None,
    business_date: str | None = None,
    force_time: str | None = None,
) -> tuple[bool, str]:
    sched = validate_schedule(schedule)
    dt = now or datetime.now(UTC)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    local = dt.astimezone(ZoneInfo(sched["timezone"]))
    slot_date = business_date or local.date().isoformat()
    try:
        d = date.fromisoformat(slot_date)
    except ValueError:
        raise field_error("slot_date", "slot_date 须为真实 YYYY-MM-DD") from None
    if slot_date != d.isoformat():
        raise field_error("slot_date", "slot_date 须为真实 YYYY-MM-DD")
    if not schedule_matches_date(sched, d):
        return False, slot_date
    hhmm = validate_hhmm(force_time) if force_time else local.strftime("%H:%M")
    time_ok = hhmm >= sched["time"]
    if business_date and business_date != local.date().isoformat() and force_time is None:
        time_ok = True
    return time_ok, slot_date
