"""Reproducible offline export. All raw text passes through Jinja autoescaping."""

from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .domain import STAGES, day

ROOT = Path(__file__).parent
ENV = Environment(
    loader=FileSystemLoader([ROOT, ROOT.parent / "static" / "css"]),
    autoescape=True,
    undefined=StrictUndefined,
)
TEMPLATE_VERSION = "weekly-5"
# Existing snapshots carry abbreviations, not stage keys. Never interpolate a user
# string into a CSS variable name; map through the fixed stage dictionary.
STAGE_STYLES = {
    abbr: f"var(--theme-stage-{key},{color})" for key, (abbr, color) in STAGES.items()
}
# The template sets the same track width in the 1600 × 900 design coordinate system.
TRACK = 1265


def month_after(dt):
    return date(dt.year + int(dt.month == 12), dt.month % 12 + 1, 1)


def _ticks(start, end):
    """Month and quarter headings with enough room at partial quarter/year edges."""
    span = (end.year - start.year) * 12 + end.month - start.month
    step = (span + 23) // 24
    if step > 1:
        step = next((k for k in (3, 6, 12) if k >= step), ((step + 11) // 12) * 12)
    ticks = []
    for offset in range(0, span, step):
        years, month = divmod(start.month - 1 + offset, 12)
        dt = date(start.year + years, month + 1, 1)
        position = (dt - start).days * TRACK / (end - start).days
        group = str(dt.year) if step > 1 else f"{dt.year} Q{month // 3 + 1}"
        ticks.append({"left": position, "month": f"{dt.month}月" if step < 12 else "", "group": group})
    last = -100
    for i, tick in enumerate(ticks):
        right = ticks[i + 1]["left"] if i + 1 < len(ticks) else TRACK
        tick["center"] = (right + tick["left"]) / 2
        if right - tick["left"] < 38:
            tick["month"] = ""
        if i == 0 or tick["group"] != ticks[i - 1]["group"]:
            edge = next((t["left"] for t in ticks[i + 1 :] if t["group"] != tick["group"]), TRACK)
            x = max(44, min(TRACK - 44, (edge + tick["left"]) / 2))
            if x - last >= 90:
                tick.update(quarter=tick["group"], quarter_x=x)
                last = x
    return ticks


def _place_labels(bars, markers):
    """Place labels, never move dates. All fills keep the same horizontal baseline.

    Use the unshared part of the stage, then free space next to it. For completely
    covered or tightly clustered stages pack clickable labels above/below the rail.
    """
    strips = []
    previous_end = 0
    for i, bar in enumerate(bars):
        x = bar["left"]
        right = x + bar["width"]
        next_start = bars[i + 1]["left"] if i + 1 < len(bars) else TRACK
        # Allow for variations across local KaiTi and CJK serif fonts.
        size = {2: 30, 3: 44, 7: 68}.get(len(bar["abbr"]), 32)
        lo, hi = max(x, previous_end), min(right, next_start)
        for mark in markers:
            if lo <= mark <= hi:
                if mark - lo > hi - mark:
                    hi = mark - 2
                else:
                    lo = mark + 3
        bar["outside"] = hi - lo < size
        if not bar["outside"]:
            bar["label_x"] = (lo + hi) / 2 - x
        elif (
            right + size + 4 <= next_start
            and not any(right <= m <= right + size + 4 for m in markers)
            and previous_end <= right
        ):
            bar["label_x"] = bar["width"] + size / 2 + 3
            right += size + 4
        elif x - size - 4 >= previous_end and not any(x - size - 4 <= m <= x for m in markers):
            bar["label_x"] = -size / 2 - 3
        else:
            # Reserve extra annotation space only for exceptionally dense imports.
            for level, strip in enumerate(strips):
                if strip["size"] + size <= TRACK:
                    break
            else:
                level = len(strips)
                strips.append({"size": 0, "labels": []})
            if level % 2 == 0:
                if len(strips) <= level + 1:
                    strips.append({"size": 0, "labels": []})
                if strips[level + 1]["size"] < strips[level]["size"]:
                    level += 1
            strips[level]["size"] += size
            strips[level]["labels"].append((bar, size))
            bar["lift"] = (level // 2 + 1) * (21 if level % 2 else -21)
        previous_end = max(previous_end, right)
    for strip in strips:
        left, remaining = 0, strip["size"]
        for bar, size in sorted(strip["labels"], key=lambda t: t[0]["left"] + t[0]["width"] / 2):
            desired = bar["left"] + (bar["width"] - size) / 2
            left = max(left, min(desired, TRACK - remaining))
            bar["label_x"] = left + size / 2 - bar["left"]
            left += size
            remaining -= size
    return 60 + max(0, (len(strips) - 1) // 2) * 42


def chart(facts):
    monday = day(facts["week_start"])
    reference = day(facts["marker_date"])
    bars = [bar for row in facts["modules"] for bar in row["bars"]]
    start = min([monday - timedelta(days=7)] + [day(b["start"]) for b in bars]).replace(day=1)
    end = month_after(max([monday + timedelta(days=7)] + [day(b["end"]) for b in bars]))
    scale = TRACK / (end - start).days
    marker = (monday - start).days * scale
    markers = [marker]
    if reference != monday:
        markers.append((reference - start).days * scale)
    rows = []
    for module in facts["modules"]:
        row = {**module, "bars": []}
        for bar in sorted(module["bars"], key=lambda x: x["start"]):
            # Inclusive dates. A subpixel stage gets a visible hit mark, never a different tooltip.
            left = min(TRACK - 2, (day(bar["start"]) - start).days * scale)
            width = max(2, bar["duration"] * scale)
            row["bars"].append({**bar, "left": left, "width": width})
        row["height"] = _place_labels(row["bars"], markers)
        # Keep the public chart positions in percentages; label offsets use design pixels.
        for bar in row["bars"]:
            bar["left"] = round(bar["left"] * 100 / TRACK, 7)
            bar["width"] = round(bar["width"] * 100 / TRACK, 7)
        rows.append(row)
    return {
        "track": TRACK,
        "marker": marker * 100 / TRACK,
        "reference": markers[1] * 100 / TRACK if len(markers) > 1 else None,
        "months": _ticks(start, end),
        "rows": rows,
    }


def render(facts, selected, narrative, *, theme="default"):
    if theme not in ("default", "cranberry"):
        raise ValueError("不支持的周报主题")
    entries = {e["ref"]: e for e in narrative["items"] + narrative["risks"]}
    weeks = defaultdict(list)
    risks = {}
    for c in selected:
        item = {**c, **entries[c["ref"]]}
        if c["kind"] == "risk":
            risks[c["group"]] = item
        else:
            notes = ["已逾期"] if item.get("overdue") else []
            state = item.get("status_label")
            if state and state != item["label"] and (notes or item["label"] == "持续跟进"):
                notes.append(state)
            item["context"] = " · ".join(notes)
            weeks[c["group"]].append(item)
    w = day(facts["week_start"])
    week_label = f"{w:%Y.%m.%d}–{w + timedelta(days=6):%Y.%m.%d}"
    return (
        ENV.get_template("weekly.html")
        .render(
            facts=facts,
            theme=theme,
            stage_styles=STAGE_STYLES,
            chart=chart(facts),
            narrative=narrative,
            weeks=weeks,
            risks=risks,
            week_label=week_label,
        )
        .encode("utf-8")
    )
