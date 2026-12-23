"""Build an Excel workbook from an ordered selection in one board snapshot."""

from collections import defaultdict
from io import BytesIO

from xlsxwriter import Workbook

from app.domain.checks import BoardError
from app.domain.requirements import valid_id

STATES = {"review": "待评估", "deferred": "暂缓", "scheduled": "已进版", "discarded": "已废弃"}
RELATIONS = {
    "contains": ("包含子功能", "隶属于"),
    "depends": ("依赖", "被依赖"),
    "evolves": ("演进自", "后续演进"),
    "replaces": ("取代", "被取代"),
    "duplicate": ("重复于", "有重复提报"),
}


def export_requirements(snapshot, selection):
    ids = selection.get("ids")
    if not isinstance(ids, list) or not ids or not all(map(valid_id, ids)) or len(set(ids)) != len(ids):
        raise BoardError("invalid_selection", "请选择有效且不重复的需求。")
    if snapshot["board_key"] != selection.get("boardKey"):
        raise BoardError("stale_selection", "看板已更新，请刷新后重新选择需求。", 409)
    board = snapshot["data"]
    pool = board.get("requirementPool", {})
    items = {r["id"]: r for r in pool.get("items", [])}
    if not set(ids).issubset(items):
        raise BoardError("unknown_requirement", "需求不存在，请刷新后重新选择。")
    modules = {
        m["id"]: m["name"] + ("（已归档）" if m.get("archived") else "") for m in board["modules"]
    }
    relations = defaultdict(list)
    for edge in pool.get("links", []):
        source, target = edge["from"], edge["to"]
        forward, reverse = RELATIONS[edge["type"]]
        relations[source].append((forward, target))
        relations[target].append((reverse, source))

    output = BytesIO()
    with Workbook(output, {"in_memory": True}) as book:
        header = book.add_format(
            {"bold": True, "font_color": "white", "bg_color": "#215567", "valign": "vcenter"}
        )
        body = book.add_format({"text_wrap": True, "valign": "top"})
        long_text = {}

        def sheet(name, titles, widths):
            page = book.add_worksheet(name)
            page.freeze_panes(1, 1)
            page.set_row(0, 25)
            page.write_row(0, 0, titles, header)
            for col, width in enumerate(widths):
                page.set_column(col, col, width)
            return page

        def append(page, values):
            row = page.dim_rowmax + 1
            for col, value in enumerate(values):
                if isinstance(value, int):
                    page.write_number(row, col, value, body)
                    continue
                # Keep user input literal, including leading "=" and URLs.
                if len(value) > 32767:
                    ref = long_text.setdefault(value, str(len(long_text) + 1))
                    value = f"见「长文本」编号 {ref}"
                page.write_string(row, col, value, body)

        main = sheet(
            "需求清单",
            [
                "需求标题",
                "所属模块",
                "需求状态",
                "目标版本",
                "提出人",
                "提出日期",
                "废弃原因",
                "最新需求描述",
                "需求进展（条）",
                "关联需求（条）",
                "需求编号",
            ],
            [36, 22, 14, 16, 16, 16, 32, 66, 18, 18, 40],
        )
        history = sheet(
            "需求进展",
            ["需求标题", "记录日期", "类型", "进展内容", "需求编号", "进展编号"],
            [36, 16, 12, 76, 40, 40],
        )
        links = sheet(
            "关联需求",
            ["需求标题", "关系", "关联需求所属模块", "关联需求标题", "需求编号", "关联需求编号"],
            [36, 16, 24, 36, 40, 40],
        )
        for uid in ids:
            r = items[uid]
            title = r["title"]
            append(
                main,
                [
                    title,
                    modules[r["moduleId"]],
                    STATES[r["status"]],
                    r["version"],
                    r["requester"],
                    r["proposedAt"][:10],
                    r["reason"],
                    r["description"],
                    len(r["progress"]),
                    len(relations[uid]),
                    uid,
                ],
            )
            for p in reversed(r["progress"]):
                kind = "初版" if p["id"] == "initial" else "进展"
                append(history, [title, p["date"], kind, p["body"], uid, p["id"]])
            for relation, other_id in relations[uid]:
                other = items[other_id]
                append(
                    links, [title, relation, modules[other["moduleId"]], other["title"], uid, other_id]
                )

        if long_text:
            extra = sheet("长文本", ["编号", "分段序号", "内容（按序拼接）"], [12, 14, 92])
            for value, ref in long_text.items():
                for start in range(0, len(value), 16000):
                    append(extra, [ref, start // 16000 + 1, value[start : start + 16000]])
        for page in book.worksheets():
            page.autofilter(0, 0, page.dim_rowmax, page.dim_colmax)
    return output.getvalue()
