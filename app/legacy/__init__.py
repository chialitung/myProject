"""Translate legacy JSON to the canonical board DTO before touching any persistent state."""

from copy import deepcopy

from app.domain.checks import (
    MAX_ROWS,
    REC,
    TABLES,
    check,
    check_exportable,
    ident,
    json_equal,
    nonempty,
    progress_ids,
    unique_ids,
    validate_row,
    verify_size,
)


def empty():
    return {
        "project": {"id": 1, "name": "项目进展看板"},
        "version": 2,
        **{name: [] for name in TABLES.values()},
        "recordLinks": [],
        "links": [],
        "_riskV2": 1,
        "_relV2": 1,
    }


def counts(board):
    pool = board.get("requirementPool", {})
    return (
        ({"requirements": len(pool["items"]), "requirementLinks": len(pool["links"])} if pool else {})
        | {k: len(board[k]) for k in (*TABLES.values(), "recordLinks", "links")}
        | {"progress": sum(len(r.get("progress", ())) for kind in REC for r in board[TABLES[kind]])}
    )


def signature(edge):
    a, b = edge.get("from"), edge.get("to")
    kind = edge.get("type")
    if kind == "related" and isinstance(a, str) and isinstance(b, str):
        a, b = sorted((a, b))
    return kind, a, b, edge.get("progressId") or ""


def next_projection(edges):
    result = []
    for e in edges:
        if e["type"] == "next" and e["from"].startswith("task:") and e["to"].startswith("task:"):
            result.append(
                {
                    **e.get("legacyLinkExtra", {}),
                    "id": len(result) + 1,
                    "from": int(e["from"][5:]),
                    "to": int(e["to"][5:]),
                }
            )
    return result


def _merge_extra(row, key, extra, path):
    if not extra:
        return
    original = row.setdefault(key, {})
    check(
        isinstance(original, dict)
        and all(k not in original or json_equal(original[k], v) for k, v in extra.items()),
        path,
        "旧数据中的附加字段冲突，请核对",
    )
    original.update(extra)


def _risks(d, ids, warnings):
    existing = (
        {
            (r["taskId"], r["desc"])
            for r in d["risks"]
            if ident(r.get("taskId")) and isinstance(r.get("desc"), str)
        }
        if not d.get("_riskV2")
        else set()
    )
    next_id = max(ids["risk"], default=0)
    for t in d["tasks"]:
        t.setdefault("isRisk", 0)
        if not d.get("_riskV2") and t["isRisk"] and t.get("riskDesc"):
            sid = t.get("stageId")
            check(
                sid is None or ident(sid) and sid in ids["stage"],
                f"task:{t['id']}.stageId",
                "风险来源阶段无效",
            )
            check(isinstance(t["riskDesc"], str), f"task:{t['id']}.riskDesc", "须为文字")
            if (t["id"], t["riskDesc"]) in existing:
                warnings.append(f"task:{t['id']} 已有同源风险，保留独立风险，请复核。")
                continue
            next_id += 1
            check(ident(next_id), "risks", "新风险 ID 超出可安全表示的范围")
            item = {
                "id": next_id,
                "taskId": t["id"],
                "stageId": sid,
                "moduleId": ids["stage"][sid].get("moduleId") if sid else None,
                "desc": t["riskDesc"],
                "action": t.get("riskAction") or "",
                "owner": t.get("riskOwner") or "",
                "due": t.get("riskDue") or None,
                "status": "open",
                "note": "",
                "createdAt": None,  # The task deadline is not a risk creation timestamp.
                "resolvedAt": None,
                "title": "",
            }
            d["risks"].append(item)
            ids["risk"][next_id] = item
            warnings.append(f"task:{t['id']} 内嵌风险迁移为 risk:{next_id}；原创建时间请复核。")
    d["_riskV2"] = 1


def normalize(raw, *, importing=True, prior=None, owned=False):
    check(isinstance(raw, dict), "$", "根须为对象")
    if not owned or not importing:
        verify_size(raw)  # owned imports already passed decode()
    check(
        type(raw.get("version", 1)) is int and raw.get("version", 1) in (1, 2),
        "version",
        "未支持的格式版本",
    )
    for key in ("_riskV2", "_relV2"):
        check(raw.get(key, 0) in (0, 1), key, "迁移标志仅支持 0 或 1")
    d = raw if owned else deepcopy(raw)
    warnings = []
    exported = d.pop("exportedAt", None)
    check(exported is None or isinstance(exported, str), "exportedAt", "须为文字")
    check(isinstance(d.get("project"), dict), "project", "缺少项目信息")
    d["project"].setdefault("id", 1)
    check(ident(d["project"]["id"]) and d["project"]["id"] == 1, "project.id", "仅支持项目 1")
    for key in ("agenda", "risks", "recordLinks", "links"):
        d.setdefault(key, [])
        check(isinstance(d[key], list), key, "须为数组")
    ids = {kind: unique_ids(d.get(table), table) for kind, table in TABLES.items()}
    if "requirementPool" in d:
        from app.domain.requirements import validate

        validate(d["requirementPool"], ids["module"])
        if not d["requirementPool"]["items"]:
            del d["requirementPool"]
    validate_row(d["project"], "project", "project", ids)
    for a in d["agenda"]:
        a.setdefault("taskIds", [])
        a.setdefault("riskIds", [])
    if prior and not importing:
        # A pre-classification client may leave prior extension fields behind
        # on module/stage deletion. Repair only a confirmed, removed parent, not
        # a new invalid assignment. Never infer an agenda's stage from a link.
        for kind, field in (("module", "moduleId"), ("stage", "stageId")):
            removed = {r["id"] for r in prior[TABLES[kind]]} - ids[kind].keys()
            if not removed:
                continue
            for table in ("agenda", "tasks") if kind == "module" else ("agenda",):
                previous = {r["id"]: r.get(field) for r in prior[table]}
                for row in d[table]:
                    value = row.get(field)
                    if ident(value) and value in removed and value == previous.get(row["id"]):
                        row[field] = None
    _risks(d, ids, warnings)
    check(sum(len(v) for v in ids.values()) <= MAX_ROWS, "$", "迁移后业务记录过多")
    records = {}
    progresses = {}
    for kind, table in TABLES.items():
        for n, r in enumerate(d[table]):
            path = f"{table}[{n}] (id={r['id']})"
            if kind == "risk":
                r.setdefault("title", "")
            validate_row(r, kind, path, ids)
            if kind in REC:
                key = f"{kind}:{r['id']}"
                records[key] = r
                progresses[key] = progress_ids(r, path)
            if kind == "task" and r["status"] == "done" and not r.get("actualDate"):
                warnings.append(path + " 已完成但缺少实际日，归周待确认。")
            if kind == "stage" and r["status"] == "done" and not r.get("actualEnd"):
                warnings.append(path + " 完成状态缺少实际结束日，不推断日期。")
            if kind == "stage" and bool(r.get("planStart")) != bool(r.get("planEnd")):
                warnings.append(path + " 计划日期不完整，请在看板中确认。")
    # 手动归档要求至少有一个阶段，且每个阶段都已完成。导入与交互保存共用此校验。
    completed = {s["moduleId"] for s in d["stages"] if s["status"] == "done"}
    incomplete = {s["moduleId"] for s in d["stages"] if s["status"] != "done"}
    for module in d["modules"]:
        path = f"module:{module['id']}.archived"
        archived = module.get("archived", False)
        check(isinstance(archived, bool), path, "归档状态须为布尔值")
        if archived:
            check(
                module["id"] in completed and module["id"] not in incomplete,
                path,
                "模块须至少有一个阶段且全部已完成才能归档。修改阶段前请先在管理模块中重新激活。",
            )
    migration = not d.get("_relV2")
    merged = {}
    note_sets = {}

    def add(e, path):
        check(isinstance(e, dict), path, "须为关系对象")
        a, b, k = e.get("from"), e.get("to"), e.get("type")
        check(isinstance(a, str) and a in records, path + ".from", "来源记录不存在")
        check(isinstance(b, str) and b in records and a != b, path + ".to", "目标记录不存在或自关联")
        check(
            isinstance(e.get("notes", []), list) and all(isinstance(n, str) for n in e.get("notes", [])),
            path + ".notes",
            "须为文字数组",
        )
        if migration and k in ("causes", "affects"):
            verb = "导致" if k == "causes" else "影响"
            note = f"原先，『{records[a].get('title') or a}』{verb}『{records[b].get('title') or b}』"
            e = {**e, "type": "related", "notes": [*e.get("notes", []), note]}
            k = "related"
        check(k in ("depends", "next", "related", "progress"), path + ".type", "未知关系类型")
        check(isinstance(e.get("legacyLinkExtra", {}), dict), path, "旧顺序关系附加字段须为对象")
        p = e.get("progressId")
        if k == "progress":
            check(isinstance(p, str) and p in progresses[a], path + ".progressId", "来源进展不存在")
        else:
            check(p in ("", None), path + ".progressId", "非进展关系不得带进展 ID")
        sig = signature(e)
        if sig in merged:
            existing = merged[sig]
            if e.get("notes"):
                notes = existing.setdefault("notes", [])
                if sig not in note_sets:
                    note_sets[sig] = set(notes)
                seen = note_sets[sig]
                for note in e["notes"]:
                    if note not in seen:
                        notes.append(note)
                        seen.add(note)
            for field, value in e.items():
                if field not in ("from", "to", "type", "progressId", "notes"):
                    check(
                        field not in existing or json_equal(value, existing[field]),
                        path,
                        "重复关系的附加字段冲突",
                    )
                    existing[field] = value
            if importing and path.startswith("recordLinks"):
                warnings.append(path + " 重复关系已去重，请复核。")
            return
        merged[sig] = e

    for i, e in enumerate(d["recordLinks"]):
        add(e, f"recordLinks[{i}]")
    if migration:
        for t in d["tasks"]:
            w = t.pop("wbs", None)
            if w is None:
                continue
            check(isinstance(w, dict), f"task:{t['id']}.wbs", "WBS 必须为对象")
            parent = w.get("parentId")
            if parent is not None:
                check(
                    ident(parent) and parent in ids["task"],
                    f"task:{t['id']}.wbs.parentId",
                    "上级工作项不存在",
                )
                note = f"原先，『{ids['task'][parent]['title']}』包含『{t['title']}』"
                add(
                    {
                        "type": "related",
                        "from": f"task:{parent}",
                        "to": f"task:{t['id']}",
                        "notes": [note],
                    },
                    "wbs",
                )
            vals = (("code", "WBS 编码"), ("deliverable", "交付物"), ("acceptanceCriteria", "验收标准"))
            for field, _ in vals:
                check(
                    w.get(field) is None
                    or isinstance(w[field], (str, int, float))
                    and not isinstance(w[field], bool),
                    f"task:{t['id']}.wbs.{field}",
                    "应为文字或数字",
                )
            block = "\n".join(
                f"{label}：{w[field]}" for field, label in vals if w.get(field) not in (None, "")
            )
            detail = t.get("detail") or ""
            if block and block not in detail:
                t["detail"] = (detail + "\n\n" + block).lstrip("\n")
            extra = {
                k: v
                for k, v in w.items()
                if k not in ("parentId", "code", "deliverable", "acceptanceCriteria")
            }
            _merge_extra(t, "legacyWbsExtra", extra, f"task:{t['id']}.wbs")
            warnings.append(f"task:{t['id']} 旧 WBS 已转关系和说明。")
    if importing:
        for i, link in enumerate(d["links"]):
            path = f"links[{i}]"
            check(
                isinstance(link, dict) and ident(link.get("from")) and ident(link.get("to")),
                path,
                "旧顺序关系无效",
            )
            edge = {"from": f"task:{link['from']}", "to": f"task:{link['to']}", "type": "next"}
            if not migration and signature(edge) not in merged:
                warnings.append(path + " 与 recordLinks 不一致，已合并补回顺序关系，请核对。")
            add(edge, path)
            extra = {k: v for k, v in link.items() if k not in ("id", "from", "to")}
            _merge_extra(merged[signature(edge)], "legacyLinkExtra", extra, path)
    old_sources = (
        {
            f"{k}:{r['id']}": r["sourceProgress"]
            for k in REC
            for r in prior[TABLES[k]]
            if r.get("sourceProgress")
        }
        if prior
        else {}
    )
    for key, r in records.items():
        source = r.get("sourceProgress")
        if source is None:
            continue
        path = key + ".sourceProgress"
        check(
            isinstance(source, dict)
            and nonempty(source.get("record"))
            and nonempty(source.get("progressId")),
            path,
            "来源进展字段无效",
        )
        source_key = source["record"]
        pid = source["progressId"]
        if pid not in progresses.get(source_key, set()) or key == source_key:
            # Only an existing, now-orphaned creation pointer may be removed automatically.
            check(
                not importing and json_equal(source, old_sources.get(key)),
                path,
                "来源进展不存在；请修复原引用后重新预检",
            )
            r.pop("sourceProgress")
            if key.startswith("task:") and (not nonempty(r.get("owner")) or not r.get("dueDate")):
                r["needInfo"] = 1
        elif migration:
            add({"from": source_key, "to": key, "type": "progress", "progressId": pid}, path)
    d["recordLinks"] = list(merged.values())
    d["links"] = next_projection(d["recordLinks"])
    d["_relV2"] = 1
    d["version"] = raw.get("version", 2)
    if importing or migration:
        verify_size(d)
    if importing:
        check_exportable(d)
    return d, warnings
