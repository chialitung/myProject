"""Offline HTML/Markdown rendering for finalized weekly reports (no external assets, strict CSP)."""

from __future__ import annotations

import html
import json

CSP_META = "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:"

CSS = """
:root { color-scheme: light; --bg:#f4f6fb; --ink:#182235; --muted:#5b667a; --accent:#2457d6; --warn:#b54708; --ok:#067647; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: var(--bg); color: var(--ink); font-family: "PingFang SC","Microsoft YaHei",system-ui,sans-serif; }
.deck { width: 100%; max-width: 1600px; min-height: 900px; aspect-ratio: 16 / 9; margin: 0 auto; padding: 36px 44px; display: grid; grid-template-rows: auto auto minmax(260px, 1fr) auto auto; gap: 18px; }
header { display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #dce3f2; padding-bottom: 16px; }
h1 { font-size: 32px; margin: 0 0 6px; letter-spacing: 0.5px; }
.sub { color: var(--muted); font-size: 15px; }
.badge { padding: 6px 14px; border-radius: 999px; background: #e7efff; color: var(--accent); font-weight: 600; font-size: 14px; }
.kpis { display: grid; grid-template-columns: repeat(6, 1fr); gap: 14px; }
.kpi { background: #fff; border: 1px solid #e4e9f4; border-radius: 14px; padding: 14px 16px; }
.kpi .v { font-size: 28px; font-weight: 700; color: var(--accent); }
.kpi .l { font-size: 13px; color: var(--muted); margin-top: 4px; }
.grid { display: grid; grid-template-columns: 1.2fr 1fr; grid-template-rows: 1fr 1fr; gap: 16px; min-height: 0; }
.card { background: #fff; border: 1px solid #e4e9f4; border-radius: 16px; padding: 18px 22px; overflow: hidden; }
.card h2 { font-size: 19px; margin: 0 0 10px; color: var(--accent); }
.body-text { font-size: 15px; line-height: 1.68; white-space: pre-wrap; word-break: break-word; }
.overview-card { grid-row: span 1; }
.wide { grid-column: 1 / -1; }
footer { display: flex; justify-content: space-between; color: var(--muted); font-size: 12px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 5px 6px; border-bottom: 1px solid #eef2f8; }
th { color: var(--muted); font-weight: 600; }
"""


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_report_html(run: dict, slots: list[dict], facts: dict) -> bytes:
    metrics = facts.get("metrics", [])[:6]
    kpi_html = "".join(
        f'<div class="kpi"><div class="v">{_esc(m.get("value"))}</div><div class="l">{_esc(m.get("label"))}</div></div>'
        for m in metrics
    )
    slot_map = {s["slot_key"]: s for s in slots}
    overview = slot_map.get("overview", {})
    progress = slot_map.get("progress", {})
    risks = slot_map.get("risks", {})
    nxt = slot_map.get("next_plan", {})

    top_mods = sorted(facts.get("modules", []), key=lambda m: (-float(m.get("avg_progress", 0)), m.get("id", 0)))[:8]
    rows_html = "".join(
        "<tr>"
        f"<td>{_esc(m.get('name'))}</td><td>{_esc(m.get('stage_done'))}/{_esc(m.get('stage_count'))}</td>"
        f"<td>{_esc(m.get('avg_progress'))}%</td><td>{_esc(m.get('stage_blocked'))}</td>"
        "</tr>"
        for m in top_mods
    )
    table_html = (
        '<table><thead><tr><th>模块</th><th>完成阶段</th><th>平均进度</th><th>阻塞</th></tr></thead>'
        f"<tbody>{rows_html}</tbody></table>"
    )

    review_label = "质量核对通过" if run.get("quality_review") == "passed" else "需人工复核"
    body = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP_META}">
<title>项目周报 {_esc(run.get('report_date'))}</title>
<style>{CSS}</style>
</head>
<body>
<main class="deck">
<header>
<div><h1>项目进展周报</h1><div class="sub">报告日期 {_esc(run.get('report_date'))} · 事实截止 {_esc(facts.get('business_date'))} · {_esc(facts.get('project_name'))}</div></div>
<div class="badge">{_esc(review_label)} · 版本 v{_esc(run.get('revision'))}</div>
</header>
<section class="kpis">{kpi_html}</section>
<section class="grid">
<div class="card overview-card"><h2>{_esc(overview.get('title', '总体概览'))}</h2><div class="body-text">{_esc(overview.get('narrative_md', ''))}</div></div>
<div class="card"><h2>{_esc(progress.get('title', '模块进展'))}</h2><div class="body-text">{_esc(progress.get('narrative_md', ''))}</div></div>
<div class="card"><h2>{_esc(risks.get('title', '风险与阻塞'))}</h2><div class="body-text">{_esc(risks.get('narrative_md', ''))}</div></div>
<div class="card"><h2>{_esc(nxt.get('title', '下周计划'))}</h2><div class="body-text">{_esc(nxt.get('narrative_md', ''))}</div></div>
</section>
<section class="card wide"><h2>重点模块进度明细</h2>{table_html}</section>
<footer><span>离线报告 · 无任何外部资源 · 内容已定稿不可变</span><span>run {_esc(run.get('id'))}</span></footer>
</main>
</body>
</html>
"""
    return body.encode("utf-8")


def render_report_markdown(run: dict, slots: list[dict], facts: dict) -> str:
    lines = [
        f"# 项目进展周报 {facts.get('report_date')}",
        "",
        f"- 事实截止日期：{facts.get('business_date')}",
        f"- 质量核对：{run.get('quality_review')}",
        "",
    ]
    for s in slots:
        lines.extend([f"## {s.get('title', s['slot_key'])}", "", str(s.get("narrative_md", "")), ""])
    return "\n".join(lines)


def render_report_json(run: dict, slots: list[dict], facts: dict) -> bytes:
    payload = {
        "id": run.get("id"),
        "report_date": run.get("report_date"),
        "scope_hash": run.get("scope_hash"),
        "revision": run.get("revision"),
        "quality_review": run.get("quality_review"),
        "facts": facts,
        "slots": [
            {"slot_key": s["slot_key"], "title": s["title"], "narrative_md": s["narrative_md"], "edited_by_user": s["edited_by_user"]}
            for s in slots
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
