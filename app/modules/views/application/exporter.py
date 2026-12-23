"""JSON and XLSX export builder publishing atomically into .runtime/exports/."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from xlsxwriter import Workbook

from app.platform.db import engine
from app.platform.fs.atomic import atomic_write
from app.platform.sandbox import RUNTIME_DIR, ensure_writable
from app.modules.views.infrastructure.export_repo import load_export_snapshot

EXPORTS_DIR = RUNTIME_DIR / "exports"


def _archived_label(row: dict, field: str = "name") -> str:
    name = str(row.get(field) or "")
    return f"{name}（已归档）" if row.get("archived") else name


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _write_sheet(book, name: str, headers: list[str], rows: list[list]) -> None:
    header_fmt = book.add_format(
        {"bold": True, "font_color": "#FFFFFF", "bg_color": "#215567", "valign": "vcenter"}
    )
    body_fmt = book.add_format({"text_wrap": True, "valign": "top"})
    ws = book.add_worksheet(name)
    ws.freeze_panes(1, 1)
    ws.set_row(0, 24)
    ws.write_row(0, 0, headers, header_fmt)
    for col in range(len(headers)):
        ws.set_column(col, col, 18 if col else 10)
    for r_idx, row in enumerate(rows, start=1):
        for c_idx, value in enumerate(row):
            if isinstance(value, bool):
                ws.write_number(r_idx, c_idx, int(value), body_fmt)
            elif type(value) is int:
                ws.write_number(r_idx, c_idx, value, body_fmt)
            elif type(value) is float:
                ws.write_number(r_idx, c_idx, value, body_fmt)
            else:
                text = _cell_text(value)
                if len(text) > 32767:
                    text = text[:32700] + "…（超长截断）"
                ws.write_string(r_idx, c_idx, text, body_fmt)


def build_xlsx(snapshot: dict) -> bytes:
    buf = BytesIO()
    with Workbook(buf, {"in_memory": True}) as book:
        project = snapshot.get("project") or {}
        _write_sheet(
            book,
            "项目",
            ["ID", "名称", "描述", "状态", "开始日期", "结束日期"],
            [[
                project.get("id", 1), project.get("name", ""), project.get("description", ""),
                project.get("status", ""), project.get("start_date"), project.get("end_date"),
            ]],
        )
        mod_map = {m["id"]: _archived_label(m) for m in snapshot["modules"]}
        _write_sheet(
            book,
            "模块",
            ["ID", "编码", "名称", "已归档", "排序", "来源", "备注"],
            [[m["id"], m.get("code"), _archived_label(m), m["archived"], m["order_no"], m.get("source"), m.get("note")] for m in snapshot["modules"]],
        )
        _write_sheet(
            book,
            "阶段",
            ["ID", "模块", "模块ID", "阶段类型", "名称", "状态", "计划开始", "计划结束", "进度"],
            [[
                s["id"], mod_map.get(s["module_id"], s["module_id"]), s["module_id"], s["stage_key"],
                _archived_label(s), s["status"], s.get("plan_start"), s.get("plan_end"), s["progress"],
            ] for s in snapshot["stages"]],
        )
        _write_sheet(
            book,
            "工作项",
            ["ID", "模块ID", "阶段ID", "标题", "状态", "负责人", "计划开始", "截止日期", "完成日期", "详情", "结果"],
            [[
                t["id"], t["module_id"], t["stage_id"], t["title"], t["status"], t.get("owner"),
                t.get("plan_start"), t.get("due_date"), t.get("actual_date"), t.get("detail"), t.get("result"),
            ] for t in snapshot["tasks"]],
        )
        _write_sheet(
            book,
            "风险",
            ["ID", "模块ID", "阶段ID", "标题", "状态", "负责人", "描述", "措施", "期限"],
            [[
                r["id"], r["module_id"], r["stage_id"], r["title"], r["status"], r.get("owner"),
                r.get("description"), r.get("action"), r.get("due") or r.get("due_date"),
            ] for r in snapshot["risks"]],
        )
        _write_sheet(
            book,
            "事项",
            ["ID", "模块ID", "阶段ID", "标题", "类型", "状态", "截止日期", "完成日期", "结论"],
            [[
                a["id"], a["module_id"], a["stage_id"], a["title"], a.get("agenda_type"), a["status"],
                a.get("due_date"), a.get("done_date"), a.get("conclusion"),
            ] for a in snapshot["agenda"]],
        )
        _write_sheet(
            book,
            "记录关系",
            ["ID", "来源", "目标", "类型", "进展ID"],
            [[l["id"], l["from"], l["to"], l["type"], l.get("progress_id")] for l in snapshot["record_links"]],
        )
        pool = snapshot["requirement_pool"]
        _write_sheet(
            book,
            "需求",
            ["编号", "标题", "模块ID", "提出人", "提出日期", "状态", "版本", "废弃原因", "描述"],
            [[
                r["id"], r["title"], r["module_id"], r["requester"], r["proposed_at"],
                r["status"], r["version"], r["reason"], r["description"],
            ] for r in pool["items"]],
        )
        _write_sheet(
            book,
            "需求关系",
            ["来源", "目标", "类型"],
            [[l["from"], l["to"], l["type"]] for l in pool["links"]],
        )
    return buf.getvalue()


def export_to_file(db_path: str | Path, fmt: str) -> tuple[dict, int]:
    if fmt not in ("json", "xlsx"):
        raise ValueError(f"不支持的导出格式: {fmt}")
    with engine.connection(db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
        snapshot = load_export_snapshot(conn, rev)

    if fmt == "json":
        payload = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
    else:
        payload = build_xlsx(snapshot)

    exports_dir = ensure_writable(EXPORTS_DIR, RUNTIME_DIR)
    exports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    file_name = f"export-{stamp}-{uuid4().hex[:6]}.{fmt}"
    target = ensure_writable(exports_dir / file_name, RUNTIME_DIR)
    atomic_write(target, payload, root=RUNTIME_DIR)
    return {
        "file_name": file_name,
        "download_url": f"/api/v2/exports/download/{file_name}",
        "size": len(payload),
    }, rev
