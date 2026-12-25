"""Pure weekly-report domain logic (1.0 two-page template port, no DB or clock access)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache
from heapq import nsmallest

STAGES = {
    "product": ("PD", "#2F6BEA"),
    "ui": ("UI", "#7C4DE0"),
    "fs": ("FS", "#C93C8E"),
    "dev": ("DEV", "#0E8F7E"),
    "st": ("ST", "#B7791F"),
    "uat": ("UAT", "#D64045"),
    "deploy": ("Go-Live", "#1F7A43"),
}
STAGE_COLORS = frozenset(color for _, color in STAGES.values()) | {"#556578"}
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
TRACK = 1265

_RE_IMG = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_RE_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_MD_HEAD = re.compile(r"(?m)^\s*(?:#{1,6}|[-*+])\s+")
_RE_MD_TOKEN = re.compile(r"\*{1,2}|__|~~|\x60+")
_RE_MD_TRIGGER = re.compile(r"[\[!*_~`#]|\s\s|[^\S ]|^\s*[-+]")
_RE_MILESTONE_STAGE = re.compile(r"go-?live|上线|发布|里程碑", re.I)
_RE_MILESTONE_TEXT = re.compile(r"评审|交付|验收|上线|发布|定稿|里程碑|联调|原型|go-?live", re.I)
_RE_PENDING_CONCL = re.compile(r"^(?:仍|尚|暂)?未(?:完成|解决|闭环|通过)(?:$|[，。；、：\s])")
_RE_COMPLETE_PREFIX = re.compile(r"^(?:已)?完成(?=.+)")


def day(value):
    """A missing date is never inferred from another field."""
    if not value:
        return None
    if isinstance(value, date):
        return value if 1900 <= value.year <= 9997 else None
    if type(value) is str:
        return _iso_day(value)
    try:
        result = date.fromisoformat(str(value)[:10])
        return result if 1900 <= result.year <= 9997 else None
    except ValueError:
        return None


@lru_cache(maxsize=16384)
def _iso_day(value: str) -> date | None:
    try:
        result = date.fromisoformat(value if len(value) == 10 else value[:10])
        return result if 1900 <= result.year <= 9997 else None
    except ValueError:
        return None


def _clip_plain(txt: str, limit: int) -> str:
    return txt if len(txt) <= limit else txt[: limit - 1] + "…"


def plain(text):
    s = str(text or "")
    if not _RE_MD_TRIGGER.search(s):
        return s.strip()
    text = _RE_IMG.sub("", s)
    text = _RE_LINK.sub(r"\1", text)
    text = _RE_MD_HEAD.sub("", text)
    text = _RE_MD_TOKEN.sub("", text)
    return " ".join(text.split())


def clipped(value, limit):
    txt = plain(value)
    return txt if len(txt) <= limit else txt[: limit - 1] + "…"


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _latest_progress(task: dict, today: date) -> str:
    entries = (
        (dt, p.get("created_seq") or p.get("createdSeq") or 0, i, p)
        for i, p in enumerate(task.get("progress", []))
        if (dt := day(p.get("date"))) and dt <= today and p.get("body")
    )
    latest = max(entries, default=None)
    if latest:
        dt, _, _, p = latest
        return f"{dt:%m.%d} 进展：{plain(p['body'])}"
    return ""


def _pending_conclusion(text: str) -> bool:
    return bool(_RE_PENDING_CONCL.match(text or ""))


def _same_issue(task: dict, risk: dict) -> bool:
    resolved = risk["status"] == "resolved"
    dt = day(risk.get("resolved_at") or risk.get("resolvedAt")) if resolved else day(risk.get("due"))
    if resolved != (task["status"] == "done") or not dt or str(dt) != task["date"]:
        return False
    return task["title"] in (plain(risk.get("title")), plain(risk.get("desc")))


def _risk_priority(risk: dict) -> int:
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


def _dependencies(candidates: list[dict], links: list[dict]) -> None:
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


def _milestone(c: dict) -> bool:
    cached = c.get("_m")
    if cached is not None:
        return cached
    return bool(c.get("milestone")) or bool(_RE_MILESTONE_TEXT.search(c["title"]))


def priority(c: dict):
    if c["kind"] == "risk":
        if c["status"] == "resolved":
            return (
                bool(c.get("review")),
                not c.get("delivery_related"),
                -day(c["date"]).toordinal(),
                c["ref"],
            )
        return (not c.get("delivery_dependency"), c["priority"], c["date"] or "9999", c["ref"])
    dt_ord = c.get("_do")
    if dt_ord is None:
        dt = day(c["date"])
        dt_ord = dt.toordinal() if dt else None
    newest = c.get("overdue") or c["status"] == "done"
    m_flag = c.get("_m")
    if m_flag is None:
        m_flag = _milestone(c)
    return (
        not c.get("milestone"),
        bool(c.get("review")),
        c["status"] not in ("decide", "blocked"),
        not c.get("delivery_dependency"),
        c["kind"] == "stage",
        c["status"] in ("report", "communicate"),
        not m_flag,
        c["status"] != "done",
        -dt_ord if dt_ord and newest else dt_ord if dt_ord else 10**9,
        c["ref"],
    )


def _work_selection(records) -> list[dict]:
    chosen: list[dict] = []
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


def _stage_selected_dict(s: dict, ref: str, group: int, flags: int, today: date, w: date, module_names: dict) -> dict:
    state = s.get("status")
    estimated = bool(s.get("is_estimated"))
    review = "实际结束日与状态不符，按计划展示" if (state != "done" and s.get("actual_end")) else ""
    if state in ("not_started", "in_progress", "blocked"):
        dt = date.fromisoformat(str(s.get("plan_end"))[:10])
        detail_text = "预计阶段结束" if estimated else "计划阶段结束"
        overdue = dt < today
        carry = overdue or (group == 2 and state == "in_progress")
        label = "持续跟进" if carry else LABELS.get(state, state)
    else:
        actual = day(s.get("actual_end"))
        verified = (
            actual is not None and actual <= today
            and s.get("actual_end_source") != "plan_substitute"
        )
        dt = actual if verified else date.fromisoformat(str(s.get("plan_end"))[:10])
        detail_text = plain(s.get("note")) or ("阶段已完成" if verified else "按计划节点完成")
        label = LABELS["done"]
        overdue = False
    mid = s.get("module_id")
    code, _ = STAGES.get(s.get("stage_key"), ("—", "#556578"))
    sname = _clip_plain(plain(s.get("name")), 80) or code
    mod_name = module_names.get(mid, "") if mid is not None else ""
    title = mod_name + " · " + sname
    pdetail = plain(detail_text)
    dt_str = dt.isoformat()
    joined = (review + "；" + pdetail) if (review and pdetail) else (review or pdetail)
    d = {
        "ref": ref,
        "kind": "stage",
        "id": s["id"],
        "status": state,
        "label": label,
        "status_label": "未开始" if state == "not_started" else LABELS.get(state, state),
        "date": dt_str,
        "group": group,
        "title": title,
        "detail": joined,
        "source": mod_name,
        "module": mod_name,
        "stage": code,
        "target_date": dt_str,
        "target_label": "完成日期" if state == "done" else "计划完成日期",
        "review": review,
        "overdue": overdue,
        "estimated": estimated,
        "_m": bool(flags & 32),
        "_do": dt.toordinal(),
    }
    if flags & 1:
        d["milestone"] = True
    if flags & 64:
        d["delivery_dependency"] = True
    return d


def _select_entry_group(
    entries: list[tuple], rec_by_ref: dict, stage_by_id: dict, today: date, w: date, module_names: dict
) -> list[dict]:
    """Pick winners equivalent to priority-sorted _work_selection, materializing <=12 items.

    Flat atomic-only tuple (untracked by cyclic GC):
    indices 0..9 = priority key fields (index 9 is unique ref string), 10 = flags bitmask,
    11 = stage_id (or None for record dict), 12 = group. Flags: 1=milestone, 2=decide,
    4=clean dated deliverable, 8=blocked/overdue, 32=m_flag, 64=delivery_dependency.
    """
    pool = nsmallest(8, entries)
    pool_refs = {e[9] for e in pool}
    for bit in (1, 2, 4, 8):
        best = None
        for e in entries:
            if e[10] & bit and (best is None or e < best):
                best = e
        if best is not None and best[9] not in pool_refs:
            pool.append(best)
            pool_refs.add(best[9])
    pool.sort()
    dicts = []
    for e in pool:
        if e[11] is None:
            dicts.append(rec_by_ref[e[9]])
        else:
            dicts.append(_stage_selected_dict(stage_by_id[e[11]], e[9], e[12], e[10], today, w, module_names))
    return _work_selection(dicts)


def choose(facts: dict, refs: list[str] | None = None) -> list[dict]:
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


def _headline(selected: list[dict]) -> str:
    decision = next((c for c in selected if c["status"] == "decide" and not c.get("review")), None)
    risk = next((c for c in selected if c["group"] == "open"), None)
    work = [
        c for c in selected if c["kind"] != "risk" and not c.get("review") and c["status"] != "decide"
    ]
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
            title = _RE_COMPLETE_PREFIX.sub("", title)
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


def _gantt_comment(selected: list[dict], facts: dict) -> str:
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
            for b in _module_bars(m)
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


def narrative(selected: list[dict], facts: dict) -> dict:
    return {
        "headline": _headline(selected),
        "gantt_comment": _gantt_comment(selected, facts),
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


def _full_dict_entry(c: dict) -> tuple:
    pk = priority(c)
    flags = 0
    if c.get("milestone"):
        flags |= 1
    if c["status"] == "decide":
        flags |= 2
    if (c["date"] and not c.get("overdue") and not c.get("review")
            and (c["kind"] in ("task", "stage") or c["status"] == "done")):
        flags |= 4
    if c["status"] == "blocked" or c.get("overdue"):
        flags |= 8
    if c.get("delivery_dependency"):
        flags |= 64
    return (*pk, flags, None, c["group"])


def build_weekly(view: dict, report_date: str, business_date: str, agg: dict | None = None) -> dict:
    """Build Gantt rows, weekly selection and local narrative from 2.0 rows (1.0 rules).

    Optional agg carries preallocated stage aggregates from facts builder so module
    stats are computed in this single pass over stages.
    """
    today = day(business_date)
    target = day(report_date)
    if not today or not target:
        raise ValueError("汇报日期无效")
    w = week_start(target)
    marker = day(business_date) or target
    project = plain(view.get("project_name")) or "项目进展"
    retrospective = w < week_start(today)
    warnings: list[str] = []
    if retrospective:
        warnings.append("基于当前数据回看，不代表历史周当时的状态。")
    weeks = []
    for k, label in enumerate(("上周", "本周", "下周")):
        start_d = w + timedelta(days=(k - 1) * 7)
        weeks.append({"label": label, "start": str(start_d), "end": str(start_d + timedelta(days=6))})

    mods = sorted(view.get("modules", []), key=lambda x: (x.get("order_no") or 0, x["id"]))
    valid_mod_ids = {m["id"] for m in mods}
    stages = [s for s in view.get("stages", []) if s.get("module_id") in valid_mod_ids]
    if len(mods) > 9 or any(len(str(m.get("name") or "")) > 15 for m in mods):
        warnings.append("甘特图较密：投屏时会等比缩小以保留全部模块，请在定稿前预览。")
    links = view.get("links") or []
    dep_stage_ids: set[int] = set()
    if links:
        stage_ids_set = {s["id"] for s in stages}
        cand_status = {f"stage:{s['id']}": s.get("status") for s in stages}
        for r in view.get("records", []):
            cand_status[f"{r.get('kind')}:{r.get('id')}"] = r.get("status")
        for edge in links:
            etype = edge.get("type")
            if etype not in ("depends", "next"):
                continue
            current, previous = edge.get("from"), edge.get("to")
            if etype == "next":
                current, previous = previous, current
            if (
                previous and previous.startswith("stage:")
                and cand_status.get(previous) not in (None, "done", "resolved")
                and current and current.startswith("task:")
                and cand_status.get(current) not in (None, "done")
            ):
                try:
                    sid = int(previous.split(":", 1)[1])
                except ValueError:
                    continue
                if sid in stage_ids_set:
                    dep_stage_ids.add(sid)
    today_ord = today.toordinal()
    w_ord = w.toordinal()
    lo_ord = w_ord - 7
    hi_ord = w_ord + 14
    min_today_ord = min(w_ord, today_ord)

    bars_by_mid: dict[int, list] = {m["id"]: [] for m in mods}
    missing_by_mid: dict[int, list] = {m["id"]: [] for m in mods}
    module_display: dict[int, str] = {}
    module_names: dict[int, str] = {}
    for m in mods:
        rn = plain(m.get("name")) or "未命名模块"
        module_display[m["id"]] = rn
        module_names[m["id"]] = _clip_plain(rn, 80)
    stage_groups: dict[int, list[tuple]] = {0: [], 1: [], 2: []}
    labels = LABELS
    stage_seq = 0
    fromiso = date.fromisoformat
    stg_get = STAGES.get

    if agg is not None:
        a_mods = agg["mods"]
        a_tot = agg["totals"]  # [progress_sum, active_count, upcoming_total]
        a_up = agg["upcoming"]  # list of tuples (plan_end, id, name, status, module_name)
        a_pend_end = agg["window_end"]
        a_win_start = agg["win_start"]
    for s in stages:
        mid = s.get("module_id")
        state = s.get("status")
        if state == "na" or mid not in bars_by_mid:
            continue
        sk = s.get("stage_key")
        if agg is not None:
            st_slot = a_mods[mid]
            st_slot[0] += 1
            if state == "done":
                st_slot[1] += 1
            elif state == "blocked":
                st_slot[2] += 1
            sc_d = st_slot[4]
            sc_d[state] = sc_d.get(state, 0) + 1
            prog = s.get("progress") or 0
            st_slot[3] += prog
            a_tot[0] += prog
            a_tot[1] += 1
            pend_s = s.get("plan_end")
            if state != "done" and isinstance(pend_s, str) and a_win_start <= pend_s <= a_pend_end:
                a_tot[2] += 1
                a_up.append((pend_s, s["id"], s.get("name") or "", state, agg["mod_names"][mid]))
        code, color = stg_get(sk, ("—", "#556578"))
        first_s = s.get("plan_start")
        last_s = s.get("plan_end")
        if not first_s or not last_s or first_s > last_s:
            missing_by_mid[mid].append(code)
            warnings.append(f"{module_names[mid]} {code}：待补有效排期。")
            continue
        try:
            a = fromiso(first_s)
            b = fromiso(last_s)
        except ValueError:
            missing_by_mid[mid].append(code)
            warnings.append(f"{module_names[mid]} {code}：待补有效排期。")
            continue
        a_ord = a.toordinal()
        b_ord = b.toordinal()
        if b_ord < a_ord:
            missing_by_mid[mid].append(code)
            warnings.append(f"{module_names[mid]} {code}：待补有效排期。")
            continue
        actual_end = s.get("actual_end")
        if (state != "done" and actual_end) or (
            state == "done" and (day(actual_end) or today).toordinal() > today_ord
        ):
            warnings.append(f"{module_names[mid]} {code}：状态与实际结束日冲突，图中仅使用计划日期。")
        estimated = bool(s.get("is_estimated"))
        bars_by_mid[mid].extend((
            first_s if (isinstance(first_s, str) and len(first_s) == 10) else a.isoformat(),
            last_s if (isinstance(last_s, str) and len(last_s) == 10) else b.isoformat(),
            b_ord - a_ord + 1, code, color, state == "done", estimated,
        ))

        if state not in ("not_started", "in_progress", "blocked") and state != "done":
            continue
        raw_sname = s.get("name") or ""
        milestone = sk == "deploy" or _RE_MILESTONE_STAGE.search(raw_sname) is not None
        if state == "done" and not milestone:
            continue
        m_flag = False
        if state in ("not_started", "in_progress", "blocked"):
            group = 1 if b_ord < min_today_ord else (
                (b_ord - w_ord) // 7 + 1 if lo_ord <= b_ord < hi_ord else None
            )
            if group is None and state != "blocked":
                continue
            g_val = group if group is not None else 1
            overdue = b_ord < today_ord
            review_bool = bool(actual_end)
            m_flag = milestone or _RE_MILESTONE_TEXT.search(module_names[mid] + " · " + raw_sname) is not None
        elif milestone and state == "done":
            actual = day(actual_end)
            verified = (
                actual is not None and actual <= today
                and s.get("actual_end_source") != "plan_substitute"
            )
            dt = actual if verified else b
            b_ord = dt.toordinal()
            g_val = (b_ord - w_ord) // 7 + 1 if lo_ord <= b_ord < hi_ord else None
            if g_val is None:
                continue
            overdue = False
            review_bool = False
            m_flag = True
        else:
            continue

        stage_seq += 1
        ref = f"S{stage_seq:02d}"
        dep = s["id"] in dep_stage_ids
        newest = overdue or state == "done"
        flags = (1 if milestone else 0) | (4 if (not overdue and not review_bool) else 0) | (
            8 if (state == "blocked" or overdue) else 0
        ) | (32 if m_flag else 0) | (64 if dep else 0)
        stage_groups[g_val].append((
            not milestone, review_bool, state != "blocked", not dep, True, False,
            not m_flag, state != "done", -b_ord if newest else b_ord, ref,
            flags, s["id"], g_val,
        ))

    modules: list[dict] = [
        {"name": module_display[m["id"]], "bars": bars_by_mid[m["id"]], "missing": "、".join(missing_by_mid[m["id"]])}
        for m in mods
    ]
    stage_by_id = {s["id"]: s for s in stages}
    raw_records = view.get("records", [])
    rec_by_ref: dict[str, dict] = {}
    record_entries: dict[int, list[tuple]] = {0: [], 1: [], 2: []}
    risk_candidates: list[dict] = []

    if raw_records:
        def group_for(dt: date | None) -> int | None:
            if dt is None:
                return None
            o = dt.toordinal()
            return (o - w_ord) // 7 + 1 if lo_ord <= o < hi_ord else None

        def pending_group(dt: date | None) -> int | None:
            if dt is None or dt.toordinal() < min_today_ord:
                return 1
            return group_for(dt)

        def location(rec: dict) -> dict:
            stage = stage_by_id.get(rec.get("stage_id")) or {}
            module_id = stage.get("module_id") or rec.get("module_id")
            return {
                "module": module_names.get(module_id, "") if module_id is not None else "",
                "stage": STAGES.get(stage.get("stage_key"), ("", ""))[0],
            }

        def source(rec: dict) -> str:
            st = stage_by_id.get(rec.get("stage_id"))
            if st is not None:
                code0 = STAGES.get(st.get("stage_key"), ("—", "#556578"))[0]
                sname = _clip_plain(plain(st.get("name")), 80) or code0
                return module_names.get(st.get("module_id"), "") + " · " + sname
            return module_names.get(rec.get("module_id"), "")

        rec_candidates: list[dict] = []

        def add(ref, kind, rec, state, dt, group, title, detail, *, review="", **extra) -> dict:
            overdue = bool(dt and dt < today and state not in ("done", "resolved"))
            carry = (overdue and state in ("todo", "doing", "not_started", "in_progress")) or (
                group == 2 and state in ("doing", "in_progress")
            )
            label = "持续跟进" if carry else labels.get(state, state)
            if review and state == "done" and "不符" in review:
                label = "待确认"
            plain_title = plain(title)
            pdetail = plain(detail)
            if review:
                warnings.append(f"{ref} {_clip_plain(plain_title, 30)}：{review}。")
            dt_str2 = dt.isoformat() if dt else ""
            c = {
                "ref": ref, "kind": kind, "id": rec["id"], "status": state, "label": label,
                "status_label": "待开始" if state == "todo" else "未开始" if state == "not_started" else labels.get(state, state),
                "date": dt_str2, "group": group, "title": plain_title or "未命名",
                "detail": (review + "；" + pdetail) if (review and pdetail) else (review or pdetail),
                "source": source(rec), **location(rec),
                "target_date": dt_str2,
                "target_label": "完成日期" if state in ("done", "resolved") else "计划完成日期",
                "review": review, "overdue": overdue,
            }
            if extra:
                c.update(extra)
            rec_candidates.append(c)
            return c

        task_list = sorted(
            (r for r in raw_records if r.get("kind") == "task"), key=lambda r: (r.get("order_no") or 0, r["id"])
        )
        agenda = sorted(
            (r for r in raw_records if r.get("kind") == "agenda"), key=lambda r: (r.get("order_no") or 0, r["id"])
        )
        risk_list = sorted(
            (r for r in raw_records if r.get("kind") == "risk"), key=lambda r: (r.get("order_no") or 0, r["id"])
        )
        tasks = {t["id"]: t for t in task_list}
        by_task = defaultdict(list)
        for item in agenda:
            task = tasks.get(item.get("completion_task_id"))
            if item.get("status") != "done" or item.get("completion_task_pending") or not task:
                continue
            dt = day(task.get("actual_date"))
            same_day = not item.get("done_date") or day(item["done_date"]) == dt
            if task.get("status") == "done" and dt and dt <= today and same_day:
                by_task[task["id"]].append(item["id"])
        merged_agenda = {uid for ids in by_task.values() for uid in ids}
        work = {}

        for i, t in enumerate(task_list, 1):
            ref = f"T{i:02d}"
            state, title = t.get("status"), t.get("title")
            done = state == "done"
            dt = day(t.get("actual_date") if done else t.get("due_date"))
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
                if t.get("actual_date") or result:
                    review = "未完成但已有实际日期或结果，按未完成状态展示"
                if not dt:
                    review = "；".join(filter(None, (review, "计划完成日待确认")))
                    start_d = day(t.get("plan_start"))
                    if start_d and group_for(start_d) == 2:
                        group = 2
                        detail = f"计划 {start_d:%m.%d} 启动" + ("；" + plain(detail) if detail else "")
            work[t["id"]] = add(ref, "task", t, state, dt, group, title, detail, review=review)

        for i, item in enumerate(agenda, 1):
            ref = f"A{i:02d}"
            title = item.get("title")
            atype = item.get("type") or item.get("agenda_type")
            if item.get("status") == "done":
                linked = item.get("completion_task_id")
                if item["id"] in merged_agenda:
                    continue
                resolved = day(item.get("done_date"))
                if not resolved or resolved > today:
                    warnings.append(f"{ref} {clipped(title, 30)}：事项完成日期待确认，不按计划日归周。")
                    continue
                group = group_for(resolved)
                if group is None:
                    continue
                review = ""
                if linked or item.get("completion_task_pending"):
                    review = "补录工作待核对，仅按事项完成日展示"
                conclusion = plain(item.get("conclusion"))
                if _pending_conclusion(conclusion):
                    review, conclusion = "结论与完成状态不符，待确认", ""
                add(ref, "agenda", item, "done", resolved, group, title,
                    conclusion or "事项结论待确认", review=review)
            elif item.get("status") == "open" and atype in ("report", "decide", "communicate"):
                dt = day(item.get("due_date"))
                group = pending_group(dt)
                if group is not None:
                    review = (
                        "已有完成日或结论，仍按待处理展示"
                        if item.get("done_date") or plain(item.get("conclusion"))
                        else ""
                    )
                    add(ref, "agenda", item, atype, dt, group, title, item.get("detail"), review=review)

        for i, r in enumerate(risk_list, 1):
            ref = f"R{i:02d}"
            state = r.get("status")
            if state not in ("open", "resolved"):
                continue
            resolved = state == "resolved"
            dt = day(r.get("resolved_at") if resolved else r.get("due"))
            title = plain(r.get("title")) or clipped(r.get("desc"), 24) or "项目风险"
            if resolved and (not dt or dt > today):
                warnings.append(f"{ref} {clipped(title, 30)}：解决日期待确认，未计入。")
                continue
            if resolved and group_for(dt) not in (0, 1):
                continue
            task = work.get(r.get("task_id"))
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
            elif r.get("resolved_at"):
                review = "已有解决日，仍按待解决展示"
            risk = add(
                ref, "risk", r, state, dt, state, title, r.get("desc"), review=review,
                owner=plain(r.get("owner")), action=action,
                source=source(r) or (task["source"] if task else ""),
                priority=_risk_priority(r), delivery_related=bool(task),
                urgent=not resolved and bool(dt and dt <= w + timedelta(days=6)),
            )
            if same and not review and not task["review"]:
                risk["same_issue_ref"] = task["ref"]
                if task["detail"] and task["detail"] not in (risk["action"], risk["detail"]):
                    risk["detail"] = "；".join(filter(None, (risk["detail"], "关联工作：" + task["detail"])))

        if links:
            _dependencies(rec_candidates, links)
        for c in rec_candidates:
            if c["kind"] == "risk":
                risk_candidates.append(c)
            elif isinstance(c.get("group"), int):
                rec_by_ref[c["ref"]] = c
                record_entries[c["group"]].append(_full_dict_entry(c))

    risks = []
    for rgroup in ("resolved", "open"):
        rs = sorted((c for c in risk_candidates if c["status"] == rgroup), key=priority)
        if rs:
            risks.append(rs[0])
    merged = {r.get("same_issue_ref") for r in risks if r.get("same_issue_ref")}

    selected: list[dict] = []
    for group in (0, 1, 2):
        entries = stage_groups[group] + record_entries[group]
        if merged:
            entries = [e for e in entries if e[9] not in merged]
        selected.extend(_select_entry_group(entries, rec_by_ref, stage_by_id, today, w, module_names))
    selected.extend(risks)
    del stage_groups, record_entries

    clean_selected = [{k: v for k, v in c.items() if not k.startswith("_")} for c in selected]
    facts_core = {"modules": modules, "week_start": str(w), "business_date": str(today)}
    narr = narrative(selected, facts_core)
    if any(len(c["title"]) > 42 or len(c.get("owner", "")) > 30 for c in clean_selected):
        warnings.append("存在较长标题或负责人字段，第二页已自动缩放。")
    sel_counts = Counter(c["title"] for c in clean_selected if not c.get("same_issue_ref"))
    if any(n > 1 for n in sel_counts.values()):
        warnings.append("存在同名选取记录，请核对是否重复。")

    return {
        "project": project,
        "report_date": str(target),
        "business_date": str(today),
        "marker_date": str(marker),
        "week_start": str(w),
        "retrospective": retrospective,
        "weeks": weeks,
        "modules": modules,
        "selected": clean_selected,
        "selected_refs": [c["ref"] for c in clean_selected],
        "narrative": narr,
        "warnings": warnings,
    }


def month_after(dt: date) -> date:
    return date(dt.year + int(dt.month == 12), dt.month % 12 + 1, 1)


def _ticks(start: date, end: date) -> list[dict]:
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
    last = -100.0
    for i, tick in enumerate(ticks):
        right = ticks[i + 1]["left"] if i + 1 < len(ticks) else TRACK
        tick["center"] = (right + tick["left"]) / 2
        if right - tick["left"] < 38:
            tick["month"] = ""
        if i == 0 or tick["group"] != ticks[i - 1]["group"]:
            edge = next((t["left"] for t in ticks[i + 1 :] if t["group"] != tick["group"]), TRACK)
            x = max(44.0, min(TRACK - 44.0, (edge + tick["left"]) / 2))
            if x - last >= 90:
                tick.update(quarter=tick["group"], quarter_x=x)
                last = x
    return ticks


def _place_labels(bars: list[dict], markers: list[float]) -> int:
    strips: list[dict] = []
    previous_end = 0.0
    for i, bar in enumerate(bars):
        x = bar["left"]
        right = x + bar["width"]
        next_start = bars[i + 1]["left"] if i + 1 < len(bars) else TRACK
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
        left, remaining = 0.0, strip["size"]
        for bar, size in sorted(strip["labels"], key=lambda t: t[0]["left"] + t[0]["width"] / 2):
            desired = bar["left"] + (bar["width"] - size) / 2
            left = max(left, min(desired, TRACK - remaining))
            bar["label_x"] = left + size / 2 - bar["left"]
            left += size
            remaining -= size
    return 60 + max(0, (len(strips) - 1) // 2) * 42


def _module_bars(m: dict) -> list[dict]:
    bars = m["bars"]
    if not bars:
        return []
    if isinstance(bars[0], dict):
        return bars
    return _bar_dicts(bars)


def _bar_dicts(flat: list) -> list[dict]:
    out = []
    for i in range(0, len(flat), 7):
        out.append(
            {
                "start": flat[i], "end": flat[i + 1], "duration": flat[i + 2],
                "abbr": flat[i + 3], "color": flat[i + 4], "done": flat[i + 5],
                "estimated": flat[i + 6],
            }
        )
    return out


def chart(weekly: dict) -> dict:
    monday = day(weekly["week_start"])
    report_day = day(weekly.get("marker_date")) or day(weekly["business_date"]) or monday
    bars_lists = [_bar_dicts(m["bars"]) for m in weekly["modules"]]
    all_bars = [b for bl in bars_lists for b in bl]
    start = min([monday - timedelta(days=7)] + [day(b["start"]) for b in all_bars]).replace(day=1)
    end = month_after(max([monday + timedelta(days=7)] + [day(b["end"]) for b in all_bars]))
    scale = TRACK / (end - start).days
    marker_px = max(0.0, min(float(TRACK), (report_day - start).days * scale))
    rows = []
    for module, bl in zip(weekly["modules"], bars_lists):
        row = {"name": module["name"], "missing": module["missing"].split("、") if module["missing"] else [], "bars": []}
        for bar in sorted(bl, key=lambda x: x["start"]):
            left = min(TRACK - 2.0, (day(bar["start"]) - start).days * scale)
            left = max(0.0, left)
            width = max(2.0, bar["duration"] * scale)
            row["bars"].append({**bar, "left": left, "width": width})
        row["height"] = _place_labels(row["bars"], [marker_px])
        for bar in row["bars"]:
            bar["left"] = bar["left"] * 100 / TRACK
            bar["width"] = bar["width"] * 100 / TRACK
        rows.append(row)
    return {
        "track": TRACK,
        "marker": marker_px * 100 / TRACK,
        "months": _ticks(start, end),
        "rows": rows,
    }
