"""Apply validated commands to a detached candidate before committing it atomically."""

import re
from copy import deepcopy

from app.domain.checks import (
    MAX_BYTES,
    REC,
    STAGE_NAMES,
    TABLES,
    BoardError,
    check,
    check_exportable,
    dump,
    ident,
    json_equal,
    nonempty,
    valid_creation,
    verify_size,
)
from app.legacy import normalize, signature


def rows(d, kind):
    return {r["id"]: r for r in d[TABLES[kind]]}


def label(r, kind):
    if kind in ("module", "stage"):
        s = r.get("name") or STAGE_NAMES.get(str(r.get("stageKey")), "")
    else:
        s = r.get("title")
        if kind == "risk" and not nonempty(s):
            desc = r.get("desc") or ""
            check(isinstance(desc, str), "target", "风险描述须为文字")
            s = next((line for line in desc.splitlines() if line.strip()), "未命名风险点")
    check(isinstance(s, str), "target", "删除对象名称须为文字")
    s = " ".join(s.split())
    return re.sub(
        r"\[([^\]]+)\]\([^)]+\)", r"\1", re.sub(r"(\*\*|__|~~|" + chr(96) + r")(.+?)\1", r"\2", s)
    )


def deletion(d, kind, uid):
    check(kind in tuple(TABLES) and ident(uid), "target", "删除对象无效")
    entity = rows(d, kind).get(uid)
    if not entity:
        raise BoardError("not_found", "目标记录不存在", 404)
    requirements = [r["id"] for r in d.get("requirementPool", {}).get("items", []) if kind == "module" and r["moduleId"] == uid]
    removed = {k: set() for k in TABLES}
    removed[kind].add(uid)
    removed["stage"].update(s["id"] for s in d["stages"] if s.get("moduleId") in removed["module"])
    removed["task"].update(t["id"] for t in d["tasks"] if t.get("stageId") in removed["stage"])
    keys = {f"{k}:{n}" for k, lst in removed.items() for n in lst}
    deleted = {k: sorted(v) for k, v in removed.items() if v}
    # Imported tasks may have just moduleId but no stage. Keep those records
    # unassigned instead of deleting them as if they belonged to a known stage.
    tasks = [
        t["id"]
        for t in d["tasks"]
        if t["id"] not in removed["task"] and t.get("moduleId") in removed["module"]
    ]
    risks = [
        r["id"]
        for r in d["risks"]
        if any(r.get(k + "Id") in removed[k] for k in ("module", "stage", "task"))
    ]
    agenda = [
        r["id"]
        for r in d["agenda"]
        if any(r.get(k + "Id") in removed[k] for k in ("module", "stage"))
        or r.get("completionTaskId") in removed["task"]
        or any(removed[k].intersection(r[k + "Ids"]) for k in ("task", "risk"))
    ]
    links = [e for e in d["recordLinks"] if e["from"] in keys or e["to"] in keys]
    sources = [
        f"{k}:{r['id']}"
        for k in REC
        for r in d[TABLES[k]]
        if r["id"] not in removed[k] and (r.get("sourceProgress") or {}).get("record") in keys
    ]
    return dict(
        type=kind,
        id=uid,
        name=label(entity, kind),
        deleted=deleted,
        **({"requirements":requirements} if requirements else {}),
        unlinked=dict(
            tasks=tasks, risks=risks, agenda=agenda, recordLinks=links, sourceProgress=sources
        ),
    )


def drop(d, kind, uid):
    impact = deletion(d, kind, uid)
    ids = {k: set(v) for k, v in impact["deleted"].items()}
    for k, nums in ids.items():
        d[TABLES[k]] = [r for r in d[TABLES[k]] if r["id"] not in nums]
    for t in d["tasks"]:
        if t.get("moduleId") in ids.get("module", []):
            t["moduleId"] = None
    for r in d["risks"]:
        for k in ("module", "stage", "task"):
            if r.get(k + "Id") in ids.get(k, []):
                r[k + "Id"] = None
    for a in d["agenda"]:
        for k in ("module", "stage"):
            if a.get(k + "Id") in ids.get(k, []):
                a[k + "Id"] = None
        for k in ("task", "risk"):
            a[k + "Ids"] = [i for i in a[k + "Ids"] if i not in ids.get(k, [])]
        if a.get("completionTaskId") in ids.get("task", []):
            a.pop("completionTaskId")
    removed = {signature(e) for e in impact["unlinked"]["recordLinks"]}
    d["recordLinks"] = [e for e in d["recordLinks"] if signature(e) not in removed]


def complete_work(task):
    return (
        task["status"] == "done"
        and nonempty(task.get("owner"))
        and nonempty(task.get("result"))
        and task.get("actualDate")
        and task["actualDate"] == task.get("dueDate")
    )


def confirm_and_validate(before, after, acks, *, business_date=None, legacy_snapshot=False):
    check(isinstance(acks, list), "acknowledgements", "确认须为对象列表")
    confirmed = {}
    for a in acks:
        check(
            isinstance(a, dict)
            and a.get("type") in ("module", "stage", "dependencies")
            and ident(a.get("id")),
            "acknowledgements",
            "请确认有效的对象及 ID",
        )
        confirmed[a["type"], a["id"]] = a.get("name")
    changed = {}
    old = {k: rows(before, k) for k in TABLES}
    new = {k: rows(after, k) for k in TABLES}
    deps = {}
    for edge in after["recordLinks"]:
        if edge["type"] == "depends":
            kind, uid = edge["to"].split(":")
            if new[kind][int(uid)]["status"] not in ("done", "resolved", "ignored"):
                deps.setdefault(edge["from"], []).append(edge["to"])
    for k in TABLES:
        removed = old[k].keys() - new[k].keys()
        for uid in removed if k in ("module", "stage") else ():
            r = old[k][uid]
            if k == "stage" and r["moduleId"] not in new["module"]:
                continue
            name = label(r, k)
            if confirmed.get((k, uid)) not in (name, r.get("name") or name):
                raise BoardError(
                    "confirm_deletion",
                    "请确认删除影响并输入当前完整名称",
                    409,
                    fields=[{"type": k, "id": uid, "name": name}],
                )
        written = []
        for uid, r in new[k].items():
            prev = old[k].get(uid)
            loc = f"{k}:{uid}"
            if k == "agenda" and (ref := r.get("completionTaskId")):
                task = new["task"][ref]
                if not prev or prev.get("completionTaskId") != ref:
                    check(
                        r["status"] == "done" and complete_work(task),
                        loc,
                        "补录工作须完成、经办人和结果齐全、实际与计划完成日期相同",
                    )
                elif complete_work(old["task"][ref]) and not complete_work(task):
                    # Reopening a linked task must not erase it, nor count it as completed work.
                    r.pop("completionTaskId")
            if json_equal(r, prev):
                continue
            if k in REC:
                # No backfill on import, old-row edits, or loading a backup. The
                # project calendar (not the browser clock) dates new records only.
                if not prev and business_date and r.get("createdAt") in (None, ""):
                    r["createdAt"] = business_date
                if k == "task" and not json_equal((prev or {}).get("createdAt"), r.get("createdAt")):
                    # This was an opaque extension field in older task JSON.
                    valid_creation(r.get("createdAt"), loc + ".createdAt")
                old_progress = {p["id"]: p for p in (prev or {}).get("progress", [])}
                for entry in r.get("progress", []):
                    prior = old_progress.get(entry["id"])
                    if json_equal(entry, prior):
                        continue
                    # The full-snapshot bridge also represents legacy, undated
                    # rows. Typed edits must supply a real date for new entries.
                    if not legacy_snapshot or "date" in entry:
                        check(nonempty(entry.get("date")), loc + ".progress.date", "请选择进展日期")
            if k == "stage":
                dates = (r.get("planStart"), r.get("planEnd"))
                if not prev or dates != (prev.get("planStart"), prev.get("planEnd")):
                    check(
                        all(dates) or (prev and not any(dates)),
                        loc,
                        "新增阶段须填写完整排期；编辑时可同时清空",
                    )
                    if prev:
                        r["isEstimated"] = 0
            elif k == "task":
                if not prev or prev.get("stageId"):
                    check(ident(r.get("stageId")), loc + ".stageId", "请选择所属阶段")
                for field in ("detail", "owner", "dueDate"):
                    if field != "detail" and (r.get("needInfo") or r.get("sourceProgress")):
                        continue
                    if not prev or prev.get(field):
                        check(nonempty(r.get(field)), loc + "." + field, "请补充工作项信息")
                if nonempty(r.get("owner")) and r.get("dueDate") and r.get("needInfo"):
                    r.pop("needInfo")
                if (
                    r["status"] == "done"
                    and (not prev or prev["status"] != "done")
                    and loc in deps
                    and ("dependencies", uid) not in confirmed
                ):
                    raise BoardError(
                        "unfinished_dependencies",
                        "仍有未完成依赖，请确认是否继续",
                        409,
                        fields=[{"type": "dependencies", "id": uid, "pending": deps[loc]}],
                    )
            elif k == "risk":
                if not prev or prev.get("title"):
                    check(nonempty(r.get("title")), loc, "请填写风险标题")
                if not prev or prev.get("desc"):
                    check(nonempty(r.get("desc")), loc, "请填写风险描述")
            elif k == "agenda":
                if r["status"] == "done":
                    if ref := r.get("completionTaskId"):
                        r["completionTaskPending"] = False
                        if ref not in r["taskIds"]:
                            r["taskIds"].append(ref)
                    elif not prev or prev["status"] != "done" or prev.get("completionTaskId"):
                        r["completionTaskPending"] = True
                elif (prev and prev["status"] == "done") or r.get("completionTaskPending"):
                    r.pop("completionTaskId", None)
                    r["completionTaskPending"] = False
            if k in ("task", "agenda") and r["status"] == "done":
                # Old incomplete records may be unlinked; never invent a completion date.
                fields = ("actualDate", "result") if k == "task" else ("doneDate", "conclusion")
                if not prev or prev["status"] != "done" or any(r.get(f) != prev.get(f) for f in fields):
                    check(
                        all(nonempty(r.get(f)) for f in fields),
                        loc,
                        "完成时须填写完成日期和结果"
                        if k == "task"
                        else "已完成事项须填写完成日期与结论",
                    )
            if not json_equal(r, prev):
                written.append(uid)
        changed[k] = {"deleted": sorted(removed), "written": sorted(written)}
    changed["links_changed"] = not json_equal(after["recordLinks"], before["recordLinks"])
    changed["project_changed"] = not json_equal(after["project"], before["project"])
    return changed


def _text_patch(before, op, byte_bound):
    """A validated non-structural text edit cannot change references, dates or workflow state."""
    uid, data = op.get("id"), op.get("data")
    if not (
        op.get("op") == "update"
        and op.get("type") == "task"
        and ident(uid)
        and isinstance(data, dict)
        and data
        and data.keys() <= {"title", "detail", "owner", "result"}
        and all(nonempty(v) for v in data.values())
    ):
        return
    verify_size(data)
    for pos, task in enumerate(before["tasks"]):
        if task["id"] != uid:
            continue
        if (
            task.get("needInfo")
            or not all(nonempty(task.get(key)) for key in data)
            or ("result" in data and task["status"] == "done" and not task.get("actualDate"))
        ):
            return
        updated = {**task, **data}
        candidate = {**before, "tasks": before["tasks"].copy()}
        candidate["tasks"][pos] = updated
        if byte_bound is None or byte_bound + len(dump(data).encode()) + 128 > MAX_BYTES:
            check_exportable(candidate)
        changes = {k: {"deleted": [], "written": []} for k in TABLES}
        if updated != task:
            changes["task"]["written"].append(uid)
        changes.update(text_patch=True, links_changed=False, project_changed=False)
        return candidate, {}, changes


def apply(before, body, next_ids, *, byte_bound=None, business_date=None):
    ops = body.get("ops")
    check(isinstance(ops, list) and 0 < len(ops) <= 1000, "ops", "请提交 1–1000 个操作")
    check(isinstance(ops[0], dict), "ops[0]", "须为命令对象")
    if (
        len(ops) == 1
        and body.get("acknowledgements", []) == []
        and (result := _text_patch(before, ops[0], byte_bound))
    ):
        return result
    d = deepcopy(before) if ops[0].get("op") != "replace_board" else None
    aliases = {}
    index = {}

    def ref(v, kind):
        if isinstance(v, str) and v.startswith("$"):
            check(v in aliases and aliases[v][0] == kind, "temp_id", "临时 ID 须先创建且对象类型一致")
            return aliases[v][1]
        check(ident(v), path + ".id", "ID 无效")
        return v

    def endpoint(v):
        check(isinstance(v, str), path, "无效关系端点")
        k, _, value = v.partition(":")
        return f"{k}:{ref(value, k)}" if value.startswith("$") else v

    for i, op in enumerate(ops):
        path = f"ops[{i}]"
        check(isinstance(op, dict), path, "须为命令对象")
        act = op.get("op")
        kind = op.get("type")
        data = deepcopy(op.get("data", {}))
        check(isinstance(data, dict), path + ".data", "须为对象")
        if act == "replace_board":
            check(
                len(ops) == 1 and all(k in data for k in (*TABLES.values(), "recordLinks")),
                path,
                "整板写入须为完整且唯一的命令",
            )
            for k, t in TABLES.items():
                check(isinstance(data[t], list), t, "须为数组")
                existing = rows(before, k)
                for r in data[t]:
                    if (
                        isinstance(r, dict)
                        and ident(r.get("id"))
                        and r["id"] not in existing
                        and r["id"] < next_ids[k]
                    ):
                        raise BoardError(
                            "retired_id", "不能复用已删除的 ID；请使用最新快照分配新 ID。", 409
                        )
            check(json_equal(data.get("requirementPool"), before.get("requirementPool")), "requirementPool", "请刷新后通过需求池修改需求")
            d = data
        elif act == "save_requirement":
            from app.domain.requirements import save
            check(len(ops) == 1, path, "请单独提交需求")
            save(d, data)
        elif act in ("link", "unlink"):
            for key in ("from", "to"):
                data[key] = endpoint(data.get(key))
            check(
                data.get("type") in ("related", "depends", "progress", "next")
                and (data.get("progressId") is None or isinstance(data["progressId"], str)),
                path,
                "未知或无效的关系类型",
            )
            if act == "link":
                d["recordLinks"].append(data)
            else:
                d["recordLinks"] = [e for e in d["recordLinks"] if signature(e) != signature(data)]
        elif kind == "project" and act == "update":
            check(ident(op.get("id", 1)) and op.get("id", 1) == 1, path, "仅支持项目 1")
            d["project"].update(data)
        else:
            check(kind in tuple(TABLES), path + ".type", "未知对象")
            table = TABLES[kind]
            for key, target in (
                ("moduleId", "module"),
                ("stageId", "stage"),
                ("taskId", "task"),
                ("completionTaskId", "task"),
            ):
                if data.get(key) is not None:
                    data[key] = ref(data[key], target)
            if kind == "agenda":
                for key in ("taskIds", "riskIds"):
                    if act == "create":
                        data.setdefault(key, [])
                    if key in data:
                        check(isinstance(data[key], list), path + "." + key, "须为数组")
                        data[key] = [ref(v, key[:-3]) for v in data[key]]
            if kind in REC and data.get("sourceProgress") is not None:
                source = data["sourceProgress"]
                check(isinstance(source, dict), path, "来源进展字段无效")
                source["record"] = endpoint(source.get("record"))
            if act == "create":
                uid = next_ids[kind]
                next_ids[kind] += 1
                tmp = op.get("temp_id")
                if tmp is not None:
                    check(
                        isinstance(tmp, str) and tmp.startswith("$") and tmp not in aliases,
                        path,
                        "临时 ID 须唯一且以 $ 开头",
                    )
                    aliases[tmp] = (kind, uid)
                data["id"] = uid
                d[table].append(data)
                if kind in index:
                    index[kind][uid] = data
            elif act == "reorder":
                check(isinstance(data.get("ids"), list), path, "顺序须为数组")
                keys = [ref(v, kind) for v in data["ids"]]
                mapping = rows(d, kind)
                check(
                    kind in ("module", "task", "stage")
                    and set(keys) == mapping.keys()
                    and len(keys) == len(mapping),
                    path,
                    "顺序须覆盖所有 ID 且不重复",
                )
                d[table] = [mapping[x] for x in keys]
                for j, row in enumerate(d[table], 1):
                    row["seq" if kind == "stage" else "orderNo"] = j
            else:
                uid = ref(op.get("id"), kind)
                if act == "delete":
                    if kind == "module":
                        affected = [
                            r for r in d.get("requirementPool", {}).get("items", [])
                            if r["moduleId"] == uid
                        ]
                        if affected:
                            target = op.get("transferTo")
                            check(
                                ident(target) and target != uid and target in rows(d, "module"),
                                "transferTo", "请先选择接收需求的其他模块",
                            )
                            for requirement in affected:
                                requirement["moduleId"] = target
                    drop(d, kind, uid)
                    index.clear()
                elif act in ("update", "resolve"):
                    if kind not in index:
                        index[kind] = rows(d, kind)
                    row = index[kind].get(uid)
                    if row is None:
                        raise BoardError("not_found", "目标记录不存在", 404)
                    check(
                        ident(data.get("id", uid)) and data.get("id", uid) == uid,
                        path + ".data.id",
                        "不能更改记录 ID",
                    )
                    if (kind == "stage" and "actualEnd" in data and data["actualEnd"] != row.get("actualEnd")
                        and "actualEndSource" not in data):
                        row.pop("actualEndSource", None)
                    row.update(data, id=uid)
                    if act == "resolve":
                        check(kind in ("agenda", "risk", "task"), path, "无法对该类型执行完成操作")
                        row["status"] = "resolved" if kind == "risk" else "done"
                else:
                    check(False, path + ".op", "未知操作")
    candidate, _ = normalize(d, importing=False, prior=before, owned=True)
    changes = confirm_and_validate(
        before,
        candidate,
        body.get("acknowledgements", []),
        business_date=business_date,
        legacy_snapshot=ops[0]["op"] == "replace_board",
    )
    check_exportable(candidate)
    surviving = {k: set(changes[k]["written"]) for k in TABLES}
    check(
        all(uid in surviving[k] for k, uid in aliases.values()),
        "temp_id",
        "同一批次不能删除需返回 ID 的新增对象",
    )
    return candidate, {name: uid for name, (_, uid) in aliases.items()}, changes
