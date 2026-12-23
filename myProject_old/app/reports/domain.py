"""Deterministic reporting facts. No database, network, or ambient clock access."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

STAGES = {
    "product": ("PD", "#2F6BEA"),
    "ui": ("UI", "#7C4DE0"),
    "fs": ("FS", "#C93C8E"),
    "dev": ("DEV", "#0E8F7E"),
    "st": ("ST", "#B7791F"),
    "uat": ("UAT", "#D64045"),
    "deploy": ("Go-Live", "#1F7A43"),
}
LABELS = {
    "done": "已完成",
    "doing": "进行中",
    "todo": "计划",
    "open": "待解决",
    "resolved": "已解决",
    "in_progress": "进行中",
    "blocked": "受阻",
    "na": "不适用",
    "not_started": "计划",
    "report": "待汇报",
    "communicate": "待沟通",
    "decide": "待决策",
}


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(data):
    return hashlib.sha256(canonical(data).encode("utf-8")).hexdigest()


def day(value):
    """A missing date is never inferred from another field."""
    try:
        result = date.fromisoformat(str(value)[:10])
        return result if 1900 <= result.year <= 9997 else None
    except ValueError:
        return None


def plain(text):
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", str(text or ""))
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|[-*+])\s+", "", text)
    text = re.sub(r"\*{1,2}|__|~~|\x60+", "", text)
    return " ".join(text.split())


def is_milestone_stage(stage):
    return stage.get("stageKey") == "deploy" or bool(
        re.search(r"go-?live|上线|发布|里程碑", plain(stage.get("name")), re.I)
    )


def week_start(d):
    return d - timedelta(days=d.weekday())


def build_facts(view: dict, report_date: str | None, marker_date: str | None) -> dict:
    today = day(view["business_date"])
    target = day(report_date) if report_date else today
    if not today or not target:
        raise ValueError("汇报日期无效")
    w = week_start(target)
    marker = day(marker_date) if marker_date else target
    if not marker or not w <= marker <= w + timedelta(days=6):
        raise ValueError("标线日期须在汇报周内")
    data = view["data"]
    warnings = []
    retrospective = w < week_start(today)
    if retrospective:
        warnings.append("基于当前数据回看，不代表历史周当时的状态。")
    facts = {
        "project": plain((data.get("project") or {}).get("name")) or "项目进展",
        "project_revision": view["revision"],
        "timezone": view["timezone"],
        "week_start": str(w),
        "marker_date": str(marker),
        "report_date": str(target),
        "business_date": str(today),
        "retrospective": retrospective,
        "weeks": [],
        "modules": [],
        "candidates": [],
        "warnings": warnings,
        "schema_version": 1,
    }
    for k, label in enumerate(("上周", "本周", "下周")):
        start = w + timedelta(days=(k - 1) * 7)
        facts["weeks"].append(
            {"label": label, "start": str(start), "end": str(start + timedelta(days=6))}
        )
    candidates = facts["candidates"]
    mods = sorted(data.get("modules", []), key=lambda x: (x.get("orderNo") or 0, x["id"]))
    stages = sorted(data.get("stages", []), key=lambda x: (x.get("seq") or 0, x["id"]))
    grouped = defaultdict(list)
    for stage in stages:
        grouped[stage.get("moduleId")].append(stage)
    if len(mods) > 9 or any(len(str(m.get("name") or "")) > 15 for m in mods):
        warnings.append(
            "甘特图较密：投屏时会等比缩小以保留全部模块，请在定稿前预览，必要时精简模块名称，或按 Z 放大阅读。"
        )
    if len(facts["project"]) > 42:
        warnings.append("项目名称较长，投屏页眉将缩略显示，悬停可查看全名。")
    module_names = {}
    stage_names = {}
    for module in mods:
        row = {"name": plain(module.get("name")) or "未命名模块", "bars": [], "missing": []}
        module_names[module["id"]] = clipped(row["name"], 80)
        facts["modules"].append(row)
        for s in grouped[module["id"]]:
            code, color = STAGES.get(s.get("stageKey"), ("—", "#556578"))
            stage_names[s["id"]] = (
                module_names[module["id"]] + " · " + (clipped(s.get("name"), 80) or code)
            )
            if s.get("status") == "na":
                continue
            a, b = day(s.get("planStart")), day(s.get("planEnd"))
            if not a or not b or a > b:
                row["missing"].append(code)
                warnings.append(f"{row['name']} {code}：待补有效排期。")
                continue
            state = s.get("status")
            if (state != "done" and s.get("actualEnd")) or (
                state == "done" and (day(s.get("actualEnd")) or today) > today
            ):
                warnings.append(f"{row['name']} {code}：状态与实际结束日冲突，图中仅使用计划日期。")
            bar = {
                "start": str(a),
                "end": str(b),
                "duration": (b - a).days + 1,
                "color": color,
                "abbr": code,
                "done": state == "done",
                "estimated": bool(s.get("isEstimated")),
            }
            row["bars"].append(bar)

    def group_for(dt):
        if dt and w - timedelta(days=7) <= dt < w + timedelta(days=14):
            return (dt - w).days // 7 + 1
        return None

    def pending_group(dt):
        # The current column also holds open follow-ups, never a new due date.
        if not dt or dt < min(w, today):
            return 1
        return group_for(dt)

    def source(rec):
        return stage_names.get(rec.get("stageId")) or module_names.get(rec.get("moduleId"), "")

    stage_by_id = {s["id"]: s for s in stages}

    def location(kind, rec):
        stage = rec if kind == "stage" else stage_by_id.get(rec.get("stageId"), {})
        stage = stage or {}
        module_id = stage.get("moduleId") or rec.get("moduleId")
        return {
            "module": module_names.get(module_id, "") if module_id is not None else "",
            "stage": STAGES.get(stage.get("stageKey"), ("", ""))[0],
        }

    def add(ref, kind, rec, state, dt, group, title, detail, *, review="", **extra):
        overdue = bool(dt and dt < today and state not in ("done", "resolved"))
        carry = (overdue and state in ("todo", "doing", "not_started", "in_progress")) or (
            group == 2 and state in ("doing", "in_progress")
        )
        label = "持续跟进" if carry else LABELS[state]
        if review and state == "done" and "不符" in review:
            label = "待确认"
        if review:
            warnings.append(f"{ref} {clipped(title, 30)}：{review}。")
        c = {
            "ref": ref,
            "kind": kind,
            "id": rec["id"],
            "status": state,
            "label": label,
            "status_label": {"todo": "待开始", "not_started": "未开始"}.get(state, LABELS[state]),
            "date": str(dt) if dt else "",
            "group": group,
            "title": plain(title) or "未命名",
            "detail": "；".join(filter(None, (review, plain(detail)))),
            "source": source(rec),
            **location(kind, rec),
            "target_date": str(dt) if dt else "",
            "target_label": "完成日期" if state in ("done", "resolved") else "计划完成日期",
            "review": review,
            "overdue": overdue,
            **extra,
        }
        candidates.append(c)
        return c

    # This snapshot has no historical status ledger. A planned end is not a delivery.
    for i, s in enumerate(stages, 1):
        a, b = day(s.get("planStart")), day(s.get("planEnd"))
        state = s.get("status")
        if not a or not b or a > b:
            continue
        milestone = is_milestone_stage(s)
        if state in ("not_started", "in_progress", "blocked"):
            group = pending_group(b)
            if group is None and state != "blocked":
                continue
            estimated = bool(s.get("isEstimated"))
            detail = "预计阶段结束" if estimated else "计划阶段结束"
            add(
                f"S{i:02d}",
                "stage",
                s,
                state,
                b,
                group if group is not None else 1,
                stage_names.get(s["id"], s.get("name")),
                detail,
                estimated=estimated,
                review="实际结束日与状态不符，按计划展示" if s.get("actualEnd") else "",
                **({"milestone": True} if milestone else {}),
            )
        elif milestone and state == "done":
            actual = day(s.get("actualEnd"))
            verified = (
                actual is not None
                and actual <= today
                and s.get("actualEndSource") != "plan_substitute"
            )
            if verified:
                group = group_for(actual)
                if group is None:
                    continue
                add(
                    f"S{i:02d}",
                    "stage",
                    s,
                    state,
                    actual,
                    group,
                    stage_names.get(s["id"], s.get("name")),
                    plain(s.get("note")) or "阶段已完成",
                    estimated=bool(s.get("isEstimated")),
                    milestone=True,
                )
                continue
            group = group_for(b)
            if group is None:
                continue
            add(
                f"S{i:02d}",
                "stage",
                s,
                state,
                b,
                group,
                stage_names.get(s["id"], s.get("name")),
                plain(s.get("note")) or "按计划节点完成",
                estimated=bool(s.get("isEstimated")),
                milestone=True,
            )

    # A generic link is not evidence that two records describe one outcome.
    tasks = {t["id"]: t for t in data.get("tasks", [])}
    agenda = data.get("agenda", [])
    by_task = defaultdict(list)
    for item in agenda:
        task = tasks.get(item.get("completionTaskId"))
        if item.get("status") != "done" or item.get("completionTaskPending") or not task:
            continue
        dt = day(task.get("actualDate"))
        same_day = not item.get("doneDate") or day(item["doneDate"]) == dt
        if task.get("status") == "done" and dt and dt <= today and same_day:
            by_task[task["id"]].append(item["id"])

    merged_agenda = {uid for ids in by_task.values() for uid in ids}
    work = {}
    for i, t in enumerate(tasks.values(), 1):
        ref = f"T{i:02d}"
        state, title = t.get("status"), t.get("title")
        done = state == "done"
        dt = day(t.get("actualDate" if done else "dueDate"))
        if state not in ("todo", "doing", "done") or (done and (not dt or dt > today)):
            warnings.append(f"{ref} {clipped(title, 30)}：状态或实际日期待确认，不按计划日归周。")
            continue
        group = group_for(dt) if done else pending_group(dt)
        if group is None:
            continue
        review = ""
        result = plain(t.get("result"))
        if done:
            detail = result or "交付结果待确认"
            if _pending_conclusion(result):
                review, detail = "实际日期已填，结果与完成状态不符，待确认", ""
        else:
            detail = _latest_progress(t, today) or t.get("detail")
            if t.get("actualDate") or result:
                review = "未完成但已有实际日期或结果，按未完成状态展示"
            if not dt:
                review = "；".join(filter(None, (review, "计划完成日待确认")))
                start = day(t.get("planStart"))
                if start and group_for(start) == 2:
                    group = 2
                    detail = f"计划 {start:%m.%d} 启动" + ("；" + plain(detail) if detail else "")
        work[t["id"]] = add(
            ref,
            "task",
            t,
            state,
            dt,
            group,
            title,
            detail,
            review=review,
            agenda_ids=by_task.get(t["id"], []),
        )

    for i, item in enumerate(agenda, 1):
        ref = f"A{i:02d}"
        title = item.get("title")
        if item.get("status") == "done":
            linked = item.get("completionTaskId")
            if item["id"] in merged_agenda:
                continue
            resolved = day(item.get("doneDate"))
            if not resolved or resolved > today:
                warnings.append(f"{ref} {clipped(title, 30)}：事项完成日期待确认，不按计划日归周。")
                continue
            group = group_for(resolved)
            if group is None:
                continue
            review = ""
            if linked or item.get("completionTaskPending"):
                review = "补录工作待核对，仅按事项完成日展示"
            conclusion = plain(item.get("conclusion"))
            if _pending_conclusion(conclusion):
                review, conclusion = "结论与完成状态不符，待确认", ""
            add(
                ref,
                "agenda",
                item,
                "done",
                resolved,
                group,
                title,
                conclusion or "事项结论待确认",
                review=review,
                agenda_type=item.get("type"),
            )
        elif item.get("status") == "open" and item.get("type") in ("report", "decide", "communicate"):
            dt = day(item.get("dueDate"))
            group = pending_group(dt)
            if group is not None:
                review = (
                    "已有完成日或结论，仍按待处理展示"
                    if item.get("doneDate") or plain(item.get("conclusion"))
                    else ""
                )
                add(
                    ref,
                    "agenda",
                    item,
                    item["type"],
                    dt,
                    group,
                    title,
                    item.get("detail"),
                    review=review,
                )

    for i, r in enumerate(data.get("risks", []), 1):
        ref = f"R{i:02d}"
        state = r.get("status")
        if state not in ("open", "resolved"):
            continue
        resolved = state == "resolved"
        dt = day(r.get("resolvedAt" if resolved else "due"))
        title = plain(r.get("title")) or clipped(r.get("desc"), 24) or "项目风险"
        if resolved and (not dt or dt > today):
            warnings.append(f"{ref} {clipped(title, 30)}：解决日期待确认，未计入。")
            continue
        if resolved and group_for(dt) not in (0, 1):
            continue
        task = work.get(r.get("taskId"))
        review = ""
        action = plain(r.get("action"))
        conclusion = plain(r.get("note"))
        same = task and _same_issue(task, r)
        if resolved:
            if _pending_conclusion(conclusion):
                review, action = "结论与解决状态不符，待确认", "处理结论待确认"
            elif conclusion:
                action = conclusion
            elif same and not task["review"] and task["detail"]:
                action = task["detail"]
            else:
                action = "结论待确认" + ("；原措施：" + action if action else "")
        elif r.get("resolvedAt"):
            review = "已有解决日，仍按待解决展示"
        risk = add(
            ref,
            "risk",
            r,
            state,
            dt,
            state,
            title,
            r.get("desc"),
            review=review,
            owner=plain(r.get("owner")),
            action=action,
            source=source(r) or (task["source"] if task else ""),
            priority=_risk_priority(r),
            delivery_related=bool(task),
            urgent=not resolved and bool(dt and dt <= w + timedelta(days=6)),
        )
        if same and not review and not task["review"]:
            risk["same_issue_ref"] = task["ref"]
            if task["detail"] and task["detail"] not in (risk["action"], risk["detail"]):
                combined = (risk["detail"], "关联工作：" + task["detail"])
                risk["detail"] = "；".join(filter(None, combined))

    _dependencies(candidates, data.get("recordLinks", []))
    if any(len(c["title"]) > 42 or len(c.get("owner", "")) > 30 for c in candidates):
        warnings.append("存在较长标题或负责人字段，请在定稿前检查第二页字号。")
    names = Counter(c["title"] for c in candidates if not c.get("same_issue_ref"))
    if any(n > 1 for n in names.values()):
        warnings.append(
            "有同名候选，请核对是否重复。仅同一补录结果或有明确归属且内容一致的风险会自动合并。"
        )
    return facts


def _latest_progress(task, today):
    entries = (
        (dt, p.get("createdSeq") or 0, i, p)
        for i, p in enumerate(task.get("progress", []))
        if (dt := day(p.get("date"))) and dt <= today and p.get("body")
    )
    latest = max(entries, default=None)
    if latest:
        dt, _, _, p = latest
        return f"{dt:%m.%d} 进展：{plain(p['body'])}"
    return ""


def _pending_conclusion(text):
    # Only explicit non-completion at the start of a conclusion counts as a conflict.
    return bool(re.match(r"^(?:仍|尚|暂)?未(?:完成|解决|闭环|通过)(?:$|[，。；、：\s])", text))


def _same_issue(task, risk):
    """Owning task, matching state, timing and text; a title/link alone is insufficient."""
    resolved = risk["status"] == "resolved"
    dt = day(risk.get("resolvedAt" if resolved else "due"))
    if resolved != (task["status"] == "done") or not dt or str(dt) != task["date"]:
        return False
    return task["title"] in (plain(risk.get("title")), plain(risk.get("desc")))


def _risk_priority(risk):
    value = risk.get("priority") or risk.get("impact") or risk.get("severity")
    return {
        "high": 0,
        "critical": 0,
        "高": 0,
        "紧急": 0,
        "middle": 1,
        "medium": 1,
        "中": 1,
        "low": 2,
        "低": 2,
    }.get(str(value).strip().lower(), 1)


def _dependencies(candidates, links):
    """Only explicit directional links count; never infer a dependency from a title."""
    records = {f"{c['kind']}:{c['id']}": c for c in candidates}
    for edge in links:
        if edge.get("type") not in ("depends", "next"):
            continue
        current, previous = records.get(edge.get("from")), records.get(edge.get("to"))
        if edge["type"] == "next":
            current, previous = previous, current
        if not current or not previous or previous["status"] in ("done", "resolved"):
            continue
        if current["kind"] == "task" and current["status"] != "done":
            previous["delivery_dependency"] = True
            current.setdefault("dependencies", []).append(previous["ref"])
    for c in candidates:
        if "dependencies" in c:
            c["dependencies"] = list(dict.fromkeys(c["dependencies"]))


def _milestone(c):
    return bool(c.get("milestone")) or bool(
        re.search(r"评审|交付|验收|上线|发布|定稿|里程碑|联调|原型|go-?live", c["title"], re.I)
    )


def priority(c):
    if c["kind"] == "risk":
        if c["status"] == "resolved":
            return (
                bool(c.get("review")),
                not c.get("delivery_related"),
                -day(c["date"]).toordinal(),
                c["ref"],
            )
        return (not c.get("delivery_dependency"), c["priority"], c["date"] or "9999", c["ref"])
    # Within a bucket favour recent delivery evidence over stale backlog.
    dt = day(c["date"])
    newest = c.get("overdue") or c["status"] == "done"
    return (
        not c.get("milestone"),
        bool(c.get("review")),
        c["status"] not in ("decide", "blocked"),
        not c.get("delivery_dependency"),
        c["kind"] == "stage",
        c["status"] in ("report", "communicate"),
        not _milestone(c),
        c["status"] != "done",
        -(dt.toordinal()) if dt and newest else dt.toordinal() if dt else 10**9,
        c["ref"],
    )


def _work_selection(records):
    # Keep a dated deliverable, a pending decision and a carry-over visible when present.
    chosen = []
    for bucket in (
        (c for c in records if c.get("milestone")),
        (c for c in records if c["status"] == "decide"),
        (
            c
            for c in records
            if c["date"]
            and not c.get("overdue")
            and not c.get("review")
            and (c["kind"] in ("task", "stage") or c["status"] == "done")
        ),
        (c for c in records if c["status"] == "blocked" or c.get("overdue")),
    ):
        pick = next(bucket, None)
        if pick and pick not in chosen:
            chosen.append(pick)
    for c in records:
        if len(chosen) == 3:
            break
        if c not in chosen:
            chosen.append(c)
    return sorted(chosen, key=priority)


def choose(facts, refs=None):
    by_ref = {c["ref"]: c for c in facts["candidates"]}
    if refs is not None:
        if len(set(refs)) != len(refs) or not set(refs) <= by_ref.keys():
            raise ValueError("候选引用无效或重复")
        selected = [by_ref[r] for r in refs]
    else:
        selected = list(by_ref.values())
    risks = []
    for group in ("resolved", "open"):
        records = sorted((c for c in selected if c["group"] == group), key=priority)
        if refs is not None and len(records) > 1:
            raise ValueError("每周最多选三条，每类风险最多选一条。")
        risks.extend(records[:1])
    merged = {r.get("same_issue_ref") for r in risks} if refs is None else set()
    result = []
    for group in (0, 1, 2):
        records = sorted(
            (c for c in selected if c["group"] == group and c["ref"] not in merged), key=priority
        )
        if refs is not None and len(records) > 3:
            raise ValueError("每周最多选三条，每类风险最多选一条。")
        result.extend(_work_selection(records) if refs is None else records)
    return result + risks


def permitted(selected):
    """No free text, titles, names, database IDs, notes, paths or inferred project fields."""
    return [
        {
            key: c[key]
            for key in ("ref", "kind", "status", "group", "date", "estimated", "overdue")
            if key in c
        }
        for c in selected
    ]


def clipped(value, limit):
    txt = plain(value)
    return txt if len(txt) <= limit else txt[: limit - 1] + "…"


def _headline(selected):
    decision = next((c for c in selected if c["status"] == "decide" and not c.get("review")), None)
    risk = next((c for c in selected if c["group"] == "open"), None)
    work = [
        c for c in selected if c["kind"] != "risk" and not c.get("review") and c["status"] != "decide"
    ]
    # A live, dated delivery is a better lead than an old issue or a routine message.
    focus = min(
        work,
        key=lambda c: (
            {1: 0, 2: 1, 0: 2}[c["group"]],
            c["status"] in ("communicate", "report"),
            bool(c.get("overdue")),
            priority(c),
        ),
        default=None,
    )
    parts = []
    if focus:
        period = ("上周", "本周", "下周")[focus["group"]]
        verb = {
            "done": "已完成",
            "todo": "计划完成",
            "doing": "推进中：",
            "not_started": "计划完成",
            "in_progress": "推进中：",
            "blocked": "受阻：",
            "report": "待汇报：",
            "communicate": "待沟通：",
        }[focus["status"]]
        if focus.get("overdue"):
            verb = "仍需跟进已逾期的"
        elif focus.get("estimated") and focus["status"] == "not_started":
            verb = "预计完成"
        elif focus["label"] == "持续跟进":
            verb = "持续跟进"
        title = focus["title"]
        if verb.endswith("完成"):
            title = re.sub(r"^(?:已)?完成(?=.+)", "", title)
        parts.append(period + verb + clipped(title, 22))
    if decision:
        parts.append("待决策：" + clipped(decision["title"], 14 if parts else 32))
    if risk and (
        not parts
        or risk.get("urgent")
        or risk.get("overdue")
        or risk.get("delivery_dependency")
        or risk.get("priority") == 0
    ):
        parts.append("需跟进" + clipped(risk["title"], 14 if parts else 32))
    if not parts:
        resolved = next((c for c in selected if c["group"] == "resolved" and not c.get("review")), None)
        if resolved:
            parts.append("近期已解决：" + clipped(resolved["title"], 32))
        elif selected:
            parts.append("本期工作状态或日期待确认")
        else:
            parts.append("本期未选取工作与风险记录")
    return clipped("，".join(parts), 60)


def _gantt_comment(selected, facts):
    modules = facts.get("modules", [])
    missing = [m["name"] for m in modules if m["missing"] or not m["bars"]]
    pending = [
        c
        for c in selected
        if c["kind"] != "risk"
        and c["status"] != "done"
        and c["date"]
        and not c.get("overdue")
        and not c.get("review")
    ]
    target = min(
        pending,
        key=lambda c: (c["group"] == 0, c["kind"] == "stage", not _milestone(c), c["date"], c["ref"]),
        default=None,
    )
    parts = []
    if target:
        when = day(target["date"]).strftime("%m.%d")
        title = clipped(target["title"], 23)
        if target["kind"] == "stage":
            basis = "预计" if target.get("estimated") else "计划"
            parts.append(f"{title}{basis}于 {when} 结束")
        else:
            module = target.get("module") or str(target.get("source") or "").split(" · ")[0]
            if module and module not in title:
                title = clipped(module + "：" + title, 30)
            parts.append(f"关注 {when} 的计划节点：{title}")
    elif modules:
        start = max(facts["week_start"], facts["business_date"])
        upcoming = [
            (b["end"], m["name"], b["abbr"], b["estimated"])
            for m in modules
            for b in m["bars"]
            if not b["done"] and b["end"] >= start
        ]
        if upcoming:
            dt, module, code, estimate = min(upcoming)
            basis = "预计" if estimate else "计划"
            parts.append(f"{clipped(module, 16)} {code} {basis}于 {day(dt):%m.%d} 结束")
    dependency = next((c for c in selected if c.get("delivery_dependency")), None)
    if dependency:
        parts.append("建议先确认前置条件：" + clipped(dependency["title"], 18))
    if missing:
        names = "、".join(clipped(name, 12) for name in missing[:2])
        parts.append("建议补齐" + names + ("等" if len(missing) > 2 else "") + "的阶段排期")
    if len(parts) < 2:
        follow = next(
            (
                c
                for c in selected
                if c is not dependency
                and (c["status"] in ("open", "blocked", "decide") or c.get("overdue"))
            ),
            None,
        )
        if follow and follow is not target:
            parts.append("建议跟进" + clipped(follow["title"], 28))
    if not parts:
        parts.append("近期没有可确认的计划节点，建议核对后续排期")
    return clipped("；".join(parts).rstrip("。") + "。", 100)


def narrative(selected, facts=None):
    """Derive copy only from chosen rows and the same snapshot's visible Gantt."""
    return {
        "headline": _headline(selected),
        "gantt_comment": _gantt_comment(selected, facts or {}),
        "items": [
            {
                "ref": c["ref"],
                "title": clipped(c["title"], 36),
                "detail": clipped(c["detail"] or c.get("source") or "具体内容待确认", 80),
            }
            for c in selected
            if c["kind"] != "risk"
        ],
        "risks": [
            {
                "ref": c["ref"],
                "summary": clipped(c["detail"] or "风险描述待确认", 65),
                "action": clipped(c["action"] or "下一步待确认", 65),
            }
            for c in selected
            if c["kind"] == "risk"
        ],
    }
