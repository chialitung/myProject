"""Interpret explicit lifecycle declarations; never infer a date from file metadata."""
from __future__ import annotations

import re
from datetime import date


def parse_day(value: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("日期须为 YYYY-MM-DD")
    return date.fromisoformat(value)


def _interval(row: dict, earlier: dict[int, dict]) -> dict:
    fields = {}
    for tag in row["tags"]:
        name, sep, value = tag.partition("=")
        if name not in {"生效日", "失效日", "替代版本ID", "效力"}:
            continue
        if not sep or not value or name in fields:
            raise ValueError("登记项不完整或重复")
        fields[name] = value
    if not fields:
        return {"state": "unknown"}
    if "效力" in fields:
        if len(fields) != 1 or fields["效力"] not in {"草案", "已撤回", "已否决"}:
            raise ValueError("非生效状态与日期或替代登记冲突")
        return {"state": {"草案": "draft", "已撤回": "withdrawn", "已否决": "rejected"}[fields["效力"]]}
    start = parse_day(fields.get("生效日"))
    end = parse_day(fields["失效日"]) if "失效日" in fields else None
    if end and end <= start:
        raise ValueError("失效日必须晚于生效日")
    data = {"start": start.isoformat(), "end": end.isoformat() if end else None}
    if "替代版本ID" in fields:
        target = fields["替代版本ID"]
        if not re.fullmatch(r"[1-9][0-9]{0,18}", target) or int(target) not in earlier:
            raise ValueError("找不到范围内的同资料前序版本")
        old = earlier[int(target)]
        if not old.get("start") or old["start"] > data["start"]:
            raise ValueError("被替代版本的生效时点不明确或晚于新版本")
        data["supersedes"] = old["ref"]
    return data


def timeline(versions: list[dict], day: date) -> dict:
    """Versions must have stable ids and ordinals. A superseded rule never auto-revives."""
    rows = {}
    at = day.isoformat()
    for v in sorted(versions, key=lambda item: (item["seq"], item["id"])):
        row = {k: v[k] for k in ("id", "seq", "label", "recorded", "final") if k in v}
        row["ref"] = f"file_version:{v['id']}"
        try:
            row.update(_interval(v, rows))
        except ValueError as exc:
            row.update(state="invalid", error=str(exc))
        if "start" in row:
            row["state"] = ("scheduled" if at < row["start"] else
                            "expired" if row["end"] and at >= row["end"] else "active")
        rows[v["id"]] = row
    by_ref = {r["ref"]: r for r in rows.values()}
    for row in rows.values():
        if row.get("supersedes") and row["start"] <= at:
            old = by_ref[row["supersedes"]]
            old.setdefault("superseded_by", []).append(row["ref"])
            if old["state"] == "active":
                old["state"] = "superseded"
    states = {r["state"] for r in rows.values()}
    active = [r["ref"] for r in rows.values() if r["state"] == "active"]
    outcome = ("invalid" if "invalid" in states else "conflict" if len(active) > 1 else
               "unknown" if "unknown" in states or not rows else "active" if active else "none")
    return {"as_of": at, "state": outcome, "effective_ref": active[0] if outcome == "active" else None,
            "versions": list(rows.values()), "basis": "material_version.tags"}
