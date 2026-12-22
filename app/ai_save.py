"""Compile only human-reviewed choices inside the existing board write transaction."""

import json
from graphlib import CycleError, TopologicalSorter
from typing import Literal
from uuid import uuid4

from pydantic import Field

from app.ai_analysis import Strict, allowed_actions
from app.ai_sources import epoch, lineage, records, snapshot, valid_day
from app.db import extract
from app.domain.checks import BoardError, check, digest
from app.stakeholders import directory


class Choice(Strict):
    index: int = Field(ge=0)
    facts: list[str] = Field(min_length=1)
    kind: Literal["task", "risk", "communicate", "decide", "report", "requirement"]
    action: Literal["append", "create", "update", "fusion", "note"]
    target: str = ""
    title: str = ""
    body: str = ""
    field: Literal["", "owner", "due", "dueDate"] = ""
    value: str = ""
    day: str = ""
    stage: int = 0
    moduleId: int = Field(default=0, strict=True, ge=0)
    requester: str = Field(default="", max_length=200)
    owner: str = ""
    due: str = ""
    parent: str = ""
    description: str = Field(default="", max_length=16000)

    @property
    def table(self):
        return "agenda" if self.kind in ("communicate", "decide", "report") else self.kind


def review(batch, uid, body):
    check(uid not in batch.receipts, "建议", "已经保存")
    choice = Choice.model_validate(body["choice"])
    check(
        choice.index < len(batch.results)
        and set(choice.facts) <= batch.facts.keys()
        and set(choice.facts) & set(batch.results[choice.index]["facts"]),
        "证据",
        "须引用有效事实",
    )
    status = body.get("status")
    check(status in ("pending", "confirmed", "skip"), "确认", "状态无效")
    source = batch.results[choice.index] if choice.index < len(batch.results) else {}
    merged = body.get("merged", [])
    if batch.automatic:
        check(isinstance(merged, list) and all(isinstance(k, str) for k in merged), "合并", "来源编号无效")
        check(source["uid"] == uid or uid.startswith(source["uid"] + "-split-"), "建议", "建议编号已变化")
        if status == "confirmed":
            check(not source["blocked"] and source["action"] != "note", "建议", "待核实项不能执行")
            others = [x for x in batch.results if x["uid"] in merged]
            check(len(others) == len(merged) and all(
                not x["blocked"] and x["uid"] != uid and x["uid"] not in batch.receipts
                and all(x[k] == source[k] for k in ("action", "kind", "target", "day"))
                and x["action"] != "update" for x in others
            ), "合并", "只能合并同类、同目标、同日期且未执行的建议")
            check({f for x in [source, *others] for f in x["facts"]} == set(choice.facts),
                  "证据", "必须保留完整来源")
            check(all(source[k] == getattr(choice, k) for k in ("target", "action", "kind", "field")),
                  "建议", "请保留核查过的目标和动作")
    if status == "confirmed" and batch.candidate:
        for fid in choice.facts:
            check(
                batch.fact_status.get(fid) == "已核对",
                "检查未完成",
                "该事实检查未完成，不能确认写入；请先重试或重新核对",
            )
        if source.get("verdict") in ("疑似重复", "存在冲突"):
            check(choice.action == "note", "判断", "疑似重复或存在冲突项须先核实，不能直接确认写入")
        if source.get("relation") and source.get("increment"):
            check(
                choice.action in allowed_actions(source["relation"], source["increment"]),
                "判断",
                "建议动作与对象关系或信息增量不一致，请重新核对",
            )
    if status == "confirmed":
        check(choice.action != "note", "建议", "待核实项不能直接确认")
        if choice.table == "requirement" and choice.action == "create":
            check(batch.automatic and batch.mode == "material" and not choice.parent
                  and not choice.stage and not choice.owner and not choice.due, "需求", "新需求须独立创建")
            module = batch.current.get(f"module:{choice.moduleId}")
            check(module and not module.get("archived"), "需求", "请选择有效的所属模块")
            check(choice.requester.strip() and valid_day(choice.day), "需求", "请填写提出人和有效提出日期")
            check(choice.title.strip() and choice.body.strip(), "需求", "请填写标题和需求描述")
        else:
            check((choice.table == "requirement") == (choice.action == "fusion"), "需求", "需求动作无效")
        if choice.description:
            check(
                choice.action == "fusion" and choice.description.strip(),
                "需求",
                "候选描述仅适用于需求融合",
            )
            if batch.candidate:
                check(
                    body.get("descriptionConfirmed") is True,
                    "需求",
                    "修改需求描述须先核对候选描述并单独确认",
                )
        if choice.action != "create":
            check(
                choice.target.startswith(choice.table + ":") and choice.target in batch.current,
                "目标",
                "请选择有效目标",
            )
        else:
            check(not choice.target, "新建", "请清空旧目标")
        if choice.table == "agenda" and choice.target:
            check(
                batch.current[choice.target].get("type") == choice.kind, "事项", "事项类型与目标不一致"
            )
        if choice.parent:
            check(choice.action == "create" and choice.parent != uid, "关联", "只允许关联其他父项")
    entry = {"choice": choice.model_dump(), "status": status, "token": uuid4().hex}
    if batch.automatic:
        entry["merged"] = merged
    if choice.description and batch.candidate and body.get("descriptionConfirmed") is True:
        entry["description_confirmed"] = True
    if choice.target and choice.action == "update":
        entry["base"] = batch.bases.get(uid, {}).get((choice.target, choice.field))
    if choice.parent and status == "confirmed":
        parent = batch.reviews.get(choice.parent)
        check(
            choice.parent in batch.receipts
            or (parent is not None and parent["status"] == "confirmed"),
            "关联",
            "请先确认父项",
        )
        entry["parent_token"] = parent["token"] if parent else ""
    if uid in batch.reviews:
        affected = {uid}
        for _ in range(len(batch.reviews)):
            children = {
                key
                for key, item in batch.reviews.items()
                if item["choice"]["parent"] in affected and key not in affected
            }
            if not children:
                break
            affected.update(children)
            for key in children:
                if key not in batch.receipts and batch.reviews[key]["status"] == "confirmed":
                    batch.reviews[key].update(status="pending", token=uuid4().hex)
    batch.reviews[uid] = entry
    return entry


def history(c, stamp):
    for r in c.execute("SELECT id_map FROM idempotency_keys WHERE request_key GLOB 'ai.*'"):
        group = json.loads(r[0]).get("review", {})
        if isinstance(group, dict) and group.get("epoch") == stamp:
            yield from group["items"].values()


class Group:
    def __init__(self, store, batch, items):
        self.store, self.batch, self.items = store, batch, items
        self.result = {}

    def commands(self, c, old):
        b = self.batch
        stamp = epoch(c, self.store)
        check(stamp == b.meta["epoch"], "项目", "项目已替换，请重新分析")
        if getattr(b, "recheck", None):
            check(
                b.recheck.get("batchVersion") == b.version,
                "复查",
                "保存前复查版本已变化，请重新确认",
            )
        people = directory(c)
        current = dict(records(old))
        if "context:1" in b.meta["versions"]:
            context = c.execute(
                "SELECT revision,purpose,scope,focus FROM report_context WHERE id=1"
            ).fetchone()
            check(
                context and digest(dict(context)) == b.meta["versions"]["context:1"],
                "项目背景",
                "项目背景发生变化，请重新分析",
            )
        check(people == b.people, "干系人", "项目人员发生变化，请重新分析")
        previous = {e["fingerprint"] for e in history(c, lineage(c))}
        ops = []
        targets = {}
        for uid, x in self.items.items():
            k = x.table
            row = current.get(x.target)
            base = b.reviews[uid].get("base") or b.current.get(x.target)
            if x.parent:
                parent_entry = b.reviews.get(x.parent)
                if parent_entry is not None:
                    check(
                        b.reviews[uid].get("parent_token") == parent_entry.get("token"),
                        "关联",
                        "父项已变化，请重新核对",
                    )
                else:
                    check(x.parent in b.receipts, "关联", "父项尚未保存")
            pid = ""
            fingerprint = digest(
                [
                    k,
                    x.action,
                    x.target,
                    x.field,
                    x.value,
                    x.body.strip() if x.action != "update" else b.version,
                    x.title.strip() if x.action == "create" else "",
                    x.day if x.action in ("append", "fusion") else "",
                    x.stage,
                    x.owner,
                    x.due,
                ]
            )
            check(fingerprint not in previous, "重复", "相同内容已保存，请查看来源记录")
            previous.add(fingerprint)
            owner = (
                x.value
                if x.field == "owner" and x.action == "update"
                else x.owner
                if x.action == "create"
                else ""
            )
            if x.action == "update" and x.field == "owner":
                check(owner.strip(), "经办人", "请选择有效干系人")
            if owner:
                check(
                    any(p["active"] and p["name"] == owner and p in b.people for p in people),
                    "经办人",
                    "请重新核对有效干系人",
                )
            if x.action == "create" and k == "requirement":
                module = current.get(f"module:{x.moduleId}")
                check(module and not module.get("archived") and module == b.current.get(f"module:{x.moduleId}"),
                      "模块", "所属模块已变化，请重新核对")
                for existing in old["requirementPool"]["items"]:
                    check(_norm_text(existing["title"]) != _norm_text(x.title)
                          and _norm_text(existing["description"]) != _norm_text(x.body),
                          "重复", "相同需求已存在，请核对需求池")
                item = dict(id=uuid4().hex, moduleId=x.moduleId, title=x.title.strip(),
                            description=x.body.strip(), requester=x.requester.strip(), proposedAt=x.day,
                            status="review", version="", reason="")
                ops.append({"op": "save_requirement", "data": {"item": item, "links": [], "create": True}})
                targets[uid] = "requirement:" + item["id"]
                pid = "initial"
            elif x.action == "create":
                stage = current.get(f"stage:{x.stage}")
                check(
                    stage and stage == b.current.get(f"stage:{x.stage}"),
                    "阶段",
                    "请选择未发生变化的阶段",
                )
                check(x.title.strip() and x.body.strip(), "新建", "请填写标题和说明")
                check(not x.due or valid_day(x.due), "日期", "截止日期无效")
                if getattr(b, "candidate", False):
                    wanted = " ".join(x.title.split())
                    same_title = [
                        key
                        for key, row in current.items()
                        if key.startswith(k + ":")
                        and " ".join(str(row.get("title", "")).split()) == wanted
                    ]
                    check(not same_title, "重复", "同名记录已存在，请重新核对：" + "、".join(same_title[:3]))
                data = {
                    "stageId": x.stage,
                    "title": x.title,
                    "owner": x.owner,
                    "status": "todo" if k == "task" else "open",
                }
                data["desc" if k == "risk" else "detail"] = x.body
                if x.due:
                    data["due" if k == "risk" else "dueDate"] = x.due
                if k == "task":
                    if not x.owner or not x.due:
                        data["needInfo"] = 1
                else:
                    data["moduleId"] = stage["moduleId"]
                if k == "agenda":
                    data["type"] = x.kind
                targets[uid] = k + ":$" + uid
                ops.append({"op": "create", "type": k, "temp_id": "$" + uid, "data": data})
                if x.parent:
                    parent_target = targets.get(x.parent) or (
                        (b.receipts.get(x.parent) or {}).get("target")
                    )
                    check(parent_target, "关联", "父项尚未保存")
                    ops.append(
                        {
                            "op": "link",
                            "data": {"type": "related", "from": parent_target, "to": targets[uid]},
                        }
                    )
            else:
                check(row and base, "目标", "记录已移除")
                targets[uid] = x.target
                if x.action == "update":
                    f = x.field
                    check(
                        f in ("owner", "due" if k == "risk" else "dueDate")
                        and x.value
                        and (f == "owner" or valid_day(x.value)),
                        "字段",
                        "请选择经办人或有效截止日",
                    )
                    check(
                        base.get(f) == row.get(f),
                        "冲突",
                        f"原值 {base.get(f)}，当前 {row.get(f)}，建议 {x.value}，请重新核对",
                    )
                    check(x.value != row.get(f), "字段", "内容没有变化")
                    data = {f: x.value}
                else:
                    check(valid_day(x.day) and x.body.strip(), "进展", "请填写实际日期和进展")
                    entries = row.get("progress", [])
                    check(
                        not any(p["body"].strip() == x.body.strip() for p in entries),
                        "进展",
                        "相同进展已存在",
                    )
                    pid = uuid4().hex
                    data = {"progress": [*entries, {"id": pid, "date": x.day, "body": x.body}]}
                check(
                    all(
                        row.get(f) == base.get(f)
                        for f in (
                            "title",
                            "stageId",
                            "proposedAt",
                            "moduleId",
                            "status",
                            "description",
                            "version",
                            "type",
                        )
                    ),
                    "冲突",
                    "目标已变化，请重新核对",
                )
                if k == "requirement":
                    if x.description:
                        data["description"] = x.description
                    links = [
                        e for e in old["requirementPool"]["links"] if row["id"] in (e["from"], e["to"])
                    ]
                    ops.append(
                        {
                            "op": "save_requirement",
                            "data": {"item": {**row, **data}, "links": links, "create": False},
                        }
                    )
                else:
                    ops.append({"op": "update", "type": k, "id": row["id"], "data": data})
            self.result[uid] = {
                "target": targets[uid],
                "progress": pid,
                "action": x.action,
                "field": x.field if x.action == "update" else ("description" if x.description else ""),
                "before": base.get(x.field) if base and x.action == "update" else None,
                "after": x.value if x.action == "update" else "",
                "fingerprint": fingerprint,
                "source": b.args.source,
                "day": b.args.day,
                "version": b.version,
                "evidence": [
                    {k: b.local_facts[f][k] for k in ("segment", "quote", "start")} for f in x.facts
                ],
            }
        return {"ops": ops}

    def receipt(self, aliases, rev):
        for item in self.result.values():
            kind, uid = item["target"].split(":", 1)
            if uid.startswith("$"):
                item["target"] = f"{kind}:{aliases[uid]}"
            item["revision"] = rev
        return {
            "epoch": self.batch.meta["lineage"],
            "items": self.result,
            "recheckVersion": (getattr(self.batch, "recheck", None) or {}).get("version", ""),
        }


def _norm_text(value):
    return " ".join(str(value or "").split())


def _recheck_before_save(store, batch, choices, selected):
    """Recheck outside the write transaction; never calls a model or replaces base values."""
    errors = {}
    with store.transaction() as c:
        board, revision, _zone = extract(c)
        stamp = epoch(c, store)
        lineage_value = lineage(c)
    if stamp != batch.meta["epoch"]:
        for uid in choices:
            errors[uid] = "项目已替换，请重新分析"
        return errors, None
    snap_meta, current, people, rows, _names = snapshot(store, "material", "")
    if snap_meta["epoch"] != batch.meta["epoch"]:
        for uid in choices:
            errors[uid] = "项目已替换，请重新分析"
        return errors, None
    if people != batch.people:
        for uid in choices:
            errors[uid] = "干系人已变化，请重新核对"
        return errors, None
    batch_versions = batch.meta.get("versions") or {}
    current_versions = snap_meta.get("versions") or {}
    changed = sorted(
        key
        for key, value in current_versions.items()
        if batch_versions.get(key) != value
    )
    removed = sorted(key for key in batch_versions if key not in current_versions)
    changed_records = [
        key
        for key in changed
        if key.split(":", 1)[0] in ("task", "risk", "agenda", "requirement")
    ]
    # Validate evidence, fact completion, and same-batch duplicates.
    for uid, x in choices.items():
        if not set(x.facts) <= set(batch.local_facts):
            errors[uid] = "证据引用已失效，请重新核对"
            continue
        if batch.candidate:
            for fid in x.facts:
                if batch.fact_status.get(fid) != "已核对":
                    errors[uid] = "该事实检查未完成，不能保存"
                    break
        if uid in errors:
            continue
        if x.action == "create":
            wanted_title = _norm_text(x.title)
            wanted_body = _norm_text(x.body)
            for key, row in current.items():
                if not key.startswith(x.table + ":"):
                    continue
                if key not in current_versions:
                    continue
                if key not in batch_versions or batch_versions.get(key) != current_versions.get(key):
                    title = _norm_text(row.get("title"))
                    body = _norm_text(
                        row.get("description") or row.get("detail") or row.get("desc") or ""
                    )
                    if (wanted_title and title == wanted_title) or (
                        wanted_body and body and body == wanted_body
                    ):
                        errors[uid] = f"分析后新增或变化的同义记录 {key}，请重新核对后再保存"
                        break
    if not errors:
        items = list(choices.items())
        for i in range(len(items)):
            uid_a, a = items[i]
            if a.action != "create":
                continue
            for j in range(i + 1, len(items)):
                uid_b, b = items[j]
                if b.action != "create" or a.table != b.table:
                    continue
                same_title = _norm_text(a.title) and _norm_text(a.title) == _norm_text(b.title)
                same_body = _norm_text(a.body) and _norm_text(a.body) == _norm_text(b.body)
                if same_title or same_body:
                    errors[uid_a] = "同批存在重复新建建议，请合并或核对"
                    errors[uid_b] = "同批存在重复新建建议，请合并或核对"
        for uid, x in items:
            if x.action != "append":
                continue
            for other_uid, other in items:
                if other_uid == uid or other.action != "append":
                    continue
                if (
                    other.target == x.target
                    and _norm_text(other.body) == _norm_text(x.body)
                    and other.day == x.day
                ):
                    errors[uid] = "同批存在重复进展，请核对"
                    errors[other_uid] = "同批存在重复进展，请核对"
    # Propagate a parent error to its children so a dependent group is never written alone.
    for _ in range(len(choices)):
        changed_flag = False
        for uid, x in choices.items():
            if uid not in errors and x.parent and x.parent in errors:
                errors[uid] = "关联父项未通过复查，请重新核对"
                changed_flag = True
        if not changed_flag:
            break
    recheck = {
        "version": digest(
            [
                batch.version,
                selected,
                snap_meta["epoch"],
                changed,
                removed,
                [[uid, x.model_dump()] for uid, x in sorted(choices.items())],
            ]
        ),
        "batchVersion": batch.version,
        "epoch": snap_meta["epoch"],
        "revision": revision,
        "lineage": lineage_value,
        "changed": changed,
        "removed": removed,
        "changedRecords": changed_records,
        "at": __import__("time").time(),
    }
    return errors, recheck


def save(store, batch, body):
    selected = body.get("selected")
    check(isinstance(selected, dict) and selected, "确认", "请逐条确认")
    signature = digest([batch.version, selected])
    key = body["key"]
    if key in batch.requests:
        prior, result = batch.requests[key]
        check(prior == signature, "请求", "同一标识不能提交不同内容")
        return result
    choices = {}
    fields = set()
    occupied = {k for uid in batch.receipts for k in [uid, *batch.reviews.get(uid, {}).get("merged", [])]}
    for uid, token in selected.items():
        entry = batch.reviews.get(uid)
        check(
            entry and entry["token"] == token and entry["status"] == "confirmed",
            "确认",
            "确认无效或已过期",
        )
        if batch.automatic:
            members = {uid, *entry.get("merged", [])}
            check(not occupied.intersection(members), "选择", "合并来源重复选择或已经执行")
            occupied.update(members)
        x = choices[uid] = Choice.model_validate(entry["choice"])
        if batch.candidate and x.description:
            check(
                entry.get("description_confirmed") is True,
                "需求",
                "修改需求描述须先核对候选描述并单独确认",
            )
        if x.action == "update":
            check((x.target, x.field) not in fields, "冲突", "同一字段请只保留一项修改")
            fields.add((x.target, x.field))
        if x.parent:
            check(
                (x.parent in selected or x.parent in batch.receipts)
                and batch.reviews.get(x.parent, {}).get("choice", {}).get("kind") != "requirement",
                "关联",
                "请同时确认或先保存父项",
            )
    recheck_errors, recheck = _recheck_before_save(store, batch, choices, selected)
    batch.recheck = recheck
    try:
        order = TopologicalSorter(
            {
                u: ([x.parent] if x.parent in choices else [])
                for u, x in choices.items()
            }
        ).static_order()
        roots = {}
        groups = {}
        for uid in order:
            if uid not in choices:
                continue
            parent = choices[uid].parent
            root = roots[uid] = roots.get(parent, uid) if parent in choices else uid
            groups.setdefault(root, {})[uid] = choices[uid]
    except CycleError:
        raise BoardError("cycle", "关联不能成环") from None
    errors = dict(recheck_errors)
    for uid in recheck_errors:
        batch.reviews[uid]["status"] = "pending"
    for uid, items in groups.items():
        if any(item_id in recheck_errors for item_id in items):
            continue
        group = Group(store, batch, items)
        try:
            revision = store.read()["revision"]
            result = store._change(revision, "ai." + body["key"] + "." + uid, signature, review=group)
            batch.receipts.update(result["id_map"]["review"]["items"])
        except BoardError as exc:
            errors.update(dict.fromkeys(items, str(exc)))
            for item_id in items:
                batch.reviews[item_id]["status"] = "pending"
    result = {"errors": errors, "receipts": batch.receipts.copy()}
    batch.requests[key] = (signature, result)
    return result
